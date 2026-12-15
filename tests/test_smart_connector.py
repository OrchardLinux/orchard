"""orchard-smart-connector (boot/initramfs/recovery/orchard-smart-connector.c,
docs/keyboards.md, docs/bring-up/smart-connector.md): the Smart Connector keyboard service.

The program is compiled with this computer's compiler and run with --test: it reads commands on
standard input and prints what it would send or how it reads a reply, so the framing of the ID
bus, the bulk transport and iAP2 is checked on any computer. The byte strings are the ones a
Logitech Rugged Combo 3 exchanged with an iPad 8 (J171a).
"""
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

from orchard.hardware import ROOT

SOURCE = ROOT / 'boot/initramfs/recovery/orchard-smart-connector.c'

# The case's first iAP2 packet, a SYN with its link parameters, as it arrived on the iAP endpoint.
CASE_SYN = 'ff 5a 00 1a 80 01 00 00 0c 01 02 00 72 03 e8 00 32 1e 02 01 00 01 03 02 01 46'


def fake_sysfs(root, compatible, reset=(0x2a, 23, 1), irq=(0x2a, 22, 4)):
    """The parts of sysfs orchard-smart-connector reads, as an iPad 8 has them."""
    node = Path(root) / 'firmware/devicetree/base/soc/i2c@235018000/smart-connector@13'
    node.mkdir(parents=True)
    (node / 'compatible').write_bytes(compatible)
    (node / 'reset-gpios').write_bytes(struct.pack('>3I', *reset))
    (node / 'interrupts-extended').write_bytes(struct.pack('>3I', *irq))
    client = Path(root) / 'sys/bus/i2c/devices/0-0013'
    client.mkdir(parents=True)
    (client / 'of_node').symlink_to(node)
    (Path(root) / 'sys/bus/i2c/devices/i2c-0').mkdir()
    for n, phandle in ((0, 0x2a), (1, 0x27)):
        chip = Path(root) / f'firmware/devicetree/base/soc/pinctrl{n}'
        chip.mkdir(parents=True)
        (chip / 'phandle').write_bytes(struct.pack('>I', phandle))
        gpio = Path(root) / f'sys/bus/gpio/devices/gpiochip{n}'
        gpio.mkdir(parents=True)
        (gpio / 'of_node').symlink_to(chip)


@unittest.skipUnless(shutil.which('cc'), 'no C compiler')
class Protocol(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.program = Path(cls.build.name) / 'orchard-smart-connector'
        subprocess.run(['cc', '-O1', '-Wall', '-Wextra', '-Werror', '-o', str(cls.program), str(SOURCE)],
                       check=True, timeout=120)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def run_test(self, *commands):
        result = subprocess.run([str(self.program), '--test'], input=''.join(c + '\n' for c in commands),
                                capture_output=True, text=True, timeout=10, check=True)
        return result.stdout.splitlines()

    def test_get_id_block(self):
        # Request reversed, then the RX length byte (lands in 0x60) and GO (lands in 0x61).
        self.assertEqual(self.run_test('idbus 7 74 00 00'), ['00 00 74 0c 05'])

    def test_hid_start_frame(self):
        self.assertEqual(self.run_test('bulk 1 0 3a 0c 00'), ['bd 01 00 3a 0c 00'])

    def test_a_frame_with_data_carries_its_length_and_the_more_bit(self):
        self.assertEqual(self.run_test('bulk 6 1 3a 71 01 10 00 00'), ['bd 06 83 3a 71 01 10 00 00'])

    def test_parse_continued_reply(self):
        self.assertEqual(self.run_test('parse be 01 ba 0d 00'), ['be 1 0d 0 1 58'])

    def test_parse_nothing(self):
        self.assertEqual(self.run_test('parse ba 00 00 00 00'), ['ba 0 00 0 0 0'])

    def test_parse_refuses_what_is_no_reply(self):
        self.assertEqual(self.run_test('parse 00 00 00 00 00', 'parse be 01'), ['bad', 'bad'])

    def test_case_syn_header_checksum(self):
        self.assertEqual(self.run_test('iap2 80 01 00 00'), ['ff 5a 00 09 80 01 00 00 1d'])

    def test_a_packet_with_payload_checks_it_too(self):
        self.assertEqual(self.run_test('iap2 40 2f 05 01 40 40 00 06 1d 02'),
                         ['ff 5a 00 10 40 2f 05 01 22 40 40 00 06 1d 02 5b'])

    def test_authentication_succeeded(self):
        self.assertEqual(self.run_test('control aa05'), ['40 40 00 06 aa 05'])

    def test_power_update_answers_only_what_was_asked(self):
        # StartPowerUpdates asking for parameters 0 and 6
        self.assertEqual(self.run_test('power 00 04 00 00 00 04 00 06'),
                         ['00 06 00 00 00 00 00 06 00 06 1b 58'])

    def test_power_update_leaves_out_what_it_does_not_know(self):
        self.assertEqual(self.run_test('power 00 04 00 03'), [''])

    def test_keyboard_power_report_is_dropped(self):
        self.assertEqual(self.run_test('forward 02 01', 'forward 01 00 04 00 00 00 00 00', 'forward'),
                         ['no', 'yes', 'no'])

    def test_feed_reassembles_a_split_packet(self):
        head, tail = CASE_SYN[:20], CASE_SYN[21:]
        self.assertEqual(self.run_test(f'feed {head} | {tail}'), ['packet 80 1 0 0 16'])

    def test_feed_drops_a_packet_with_a_bad_header_checksum(self):
        broken = CASE_SYN.replace('00 00 0c 01', '00 00 0d 01', 1)
        self.assertEqual(self.run_test(f'feed {broken} {CASE_SYN}'), ['packet 80 1 0 0 16'])

    def test_feed_drops_a_packet_with_a_bad_payload_checksum(self):
        broken = CASE_SYN[:-2] + '47'
        self.assertEqual(self.run_test(f'feed {broken}'), [])

    def test_find_chip_in_a_fake_sysfs(self):
        with tempfile.TemporaryDirectory() as root:
            fake_sysfs(root, b'apple,t8020-bellatrix\0apple,bellatrix-smart-connector\0')
            self.assertEqual(self.run_test(f'find {root}'), ['bus 0 addr 13 reset gpiochip0 23 low irq gpiochip0 22'])

    def test_find_chip_with_the_ipad_9_lines_and_an_active_high_reset(self):
        with tempfile.TemporaryDirectory() as root:
            fake_sysfs(root, b'apple,t8030-bellatrix\0apple,bellatrix-smart-connector\0',
                       reset=(0x27, 22, 0), irq=(0x2a, 23, 4))
            self.assertEqual(self.run_test(f'find {root}'), ['bus 0 addr 13 reset gpiochip1 22 high irq gpiochip0 23'])

    def test_find_chip_leaves_bellatrix_that_serves_usb_power_alone(self):
        with tempfile.TemporaryDirectory() as root:
            fake_sysfs(root, b'apple,bellatrix\0')
            self.assertEqual(self.run_test(f'find {root}'), ['none'])

    def test_the_chip_can_be_named_by_hand(self):
        self.assertEqual(
            self.run_test('args --bus 0 --address 0x13 --reset gpiochip0:23 --irq none',
                          'args --bus 3 --address 0x13 --reset none --irq gpiochip2:7'),
            ['bus 0 addr 13 reset gpiochip0 23 low irq none',
             'bus 3 addr 13 reset none irq gpiochip2 7'])

    def test_a_chip_named_by_hand_needs_bus_and_address(self):
        self.assertEqual(self.run_test('args --bus 0', 'args --address 0x13 --bus x'), ['bad', 'bad'])


if __name__ == '__main__':
    unittest.main()
