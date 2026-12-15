"""orchard-smart-connector (boot/initramfs/recovery/orchard-smart-connector.c,
docs/keyboards.md, docs/bring-up/smart-connector.md): the Smart Connector keyboard service.

The program is compiled with this computer's compiler and run with --test: it reads commands on
standard input and prints what it would send or how it reads a reply, so the framing of the ID
bus, the bulk transport and iAP2 is checked on any computer. The byte strings are the ones a
Logitech Rugged Combo 3 exchanged with an iPad 8 (J171a).
"""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tarfile
import tempfile
import unittest

from orchard.hardware import ROOT
from orchard.image import platform

SOURCE = ROOT / 'boot/initramfs/recovery/orchard-smart-connector.c'
DEFAULTS = ROOT / 'system/defaults/usr/lib'
GENERATOR = DEFAULTS / 'systemd/system-generators/orchard-smart-connector-generator'

# The case's first iAP2 packet, a SYN with its link parameters, as it arrived on the iAP endpoint.
CASE_SYN = 'ff 5a 00 1a 80 01 00 00 0c 01 02 00 72 03 e8 00 32 1e 02 01 00 01 03 02 01 46'


def checksum(b):
    return -sum(b) & 0xff


def case_packet(ctl, seq, ack, session, payload=b''):
    """An iAP2 link packet as the case sends it, in the hex form --test reads."""
    length = 9 + (len(payload) + 1 if payload else 0)
    head = bytes([0xff, 0x5a, length >> 8, length & 0xff, ctl, seq, ack, session])
    packet = head + bytes([checksum(head)])
    if payload:
        packet += payload + bytes([checksum(payload)])
    return packet.hex(' ')


def control(msgid, params=b''):
    return bytes([0x40, 0x40, 0, 6 + len(params), msgid >> 8, msgid & 0xff]) + params


def param(pid, value):
    return bytes([0, 4 + len(value), 0, pid]) + value


SYN_PARAMS = '01 02 00 72 03 e8 00 32 1e 02 01 00 01 03 02 01'
IDENTIFICATION = control(0x1d01, param(0, b'Rugged Combo 3\0') + param(1, b'Y-U0073\0') + param(2, b'Logitech\0')
                         + param(4, b'21.01.0017\0'))


# The Rugged Combo 3's HID report descriptor: keyboard (report 1), consumer keys (3), Keyboard Power (2).
RUGGED_DESCRIPTOR = (
    '05 01 09 06 a1 01 85 01 05 07 19 e0 29 e3 75 01 95 04 81 02 75 01 95 01 81 01 19 e5 29 e7 75 01 95 03 81 02 '
    '05 07 15 00 26 ff 00 19 00 2a ff 00 75 08 95 06 81 00 85 03 05 0c 15 00 25 01 09 40 09 70 09 6f 0a ae 01 '
    '0a 21 02 09 cf 09 65 09 b6 09 cd 09 b5 09 e2 09 ea 09 e9 09 30 0a 9d 02 75 01 95 0f 81 02 75 01 95 01 81 03 '
    '85 02 05 07 15 00 25 01 09 66 75 01 95 01 81 02 75 01 95 07 81 03 85 02 05 07 09 66 75 01 95 01 b1 02 75 01 '
    '95 07 b1 03 c0')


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
        # A second build that stops on any out-of-bounds access, for bytes a hostile case could send.
        cls.checked = Path(cls.build.name) / 'orchard-smart-connector-checked'
        built = subprocess.run(['cc', '-O1', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                                '-o', str(cls.checked), str(SOURCE)], capture_output=True, timeout=120)
        if built.returncode:
            cls.checked = None

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def run_test(self, *commands):
        result = subprocess.run([str(self.program), '--test'], input=''.join(c + '\n' for c in commands),
                                capture_output=True, text=True, timeout=10, check=True)
        return result.stdout.splitlines()

    def run_checked(self, *commands):
        """run_test with the sanitizer build: a write out of bounds fails the test."""
        if not self.checked:
            self.skipTest('no sanitizer build')
        result = subprocess.run([str(self.checked), '--test'], input=''.join(c + '\n' for c in commands),
                                capture_output=True, text=True, timeout=30,
                                env={**os.environ, 'ASAN_OPTIONS': 'detect_leaks=0'})
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        return result.stdout.splitlines()

    def test_get_id_block(self):
        # Request reversed, then the RX length byte (lands in 0x60) and GO (lands in 0x61).
        self.assertEqual(self.run_test('idbus 7 74 00 00'), ['00 00 74 0c 05'])

    def test_hid_start_frame(self):
        self.assertEqual(self.run_test('bulk 1 0 3a 0c 00'), ['bd 01 00 3a 0c 00'])

    def test_a_frame_with_data_carries_its_length_and_the_more_bit(self):
        self.assertEqual(self.run_test('bulk 6 1 3a 71 01 10 00 00'), ['bd 06 83 3a 71 01 10 00 00'])

    def test_a_frame_longer_than_the_tx_window_is_refused(self):
        # The TX block ends at 0x61 and must start at 0x20 or later: 6 header bytes and at most 58 of data.
        fits = ' '.join(['11'] * 58)
        self.assertEqual(len(self.run_test(f'bulk 05 00 3a 10 00 {fits}')[0].split()), 64)
        self.assertEqual(self.run_test('bulk 05 00 3a 10 00 ' + ' '.join(['11'] * 59)), [''])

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

    def test_power_update_answers_a_parameter_asked_for_again_and_again_once(self):
        self.assertEqual(self.run_checked('power ' + ' '.join(['00 04 00 06'] * 200)),
                         ['00 06 00 06 1b 58'])

    def test_the_keyboard_power_report_is_found_in_the_descriptor(self):
        # Report 1's key array spans usage 0x66 too: only a Usage item names Keyboard Power.
        unnumbered = '05 01 09 06 a1 01 05 07 19 e0 29 e7 75 01 95 08 81 02 19 00 29 ff 95 06 75 08 81 00 c0'
        data_not_an_item = '05 01 09 06 a1 01 26 85 02 05 07 09 66 75 01 95 01 81 02 c0'
        self.assertEqual(self.run_test(f'powerid {RUGGED_DESCRIPTOR}', f'powerid {unnumbered}',
                                       f'powerid {data_not_an_item}'), ['2', '0', '0'])

    def test_a_keyboard_power_usage_beside_keys_keeps_the_report(self):
        # Report 1 carries the modifiers, Keyboard Power and the key array: dropping it would drop every key.
        mixed = ('05 01 09 06 a1 01 85 01 05 07 19 e0 29 e7 75 01 95 08 81 02 09 66 75 01 95 01 81 02 '
                 '75 01 95 07 81 03 19 00 29 65 75 08 95 06 81 00 c0')
        self.assertEqual(self.run_test(f'powerid {mixed}'), ['0'])

    def test_keyboard_power_report_is_dropped(self):
        self.assertEqual(self.run_test('forward 2 02 01', 'forward 2 01 00 04 00 00 00 00 00', 'forward 2'),
                         ['no', 'yes', 'no'])

    def test_without_a_keyboard_power_report_left_shift_is_a_key(self):
        # An unnumbered keyboard report starts with its modifiers: 02 is Left Shift.
        self.assertEqual(self.run_test('forward 0 02 00 04 00 00 00 00 00'), ['yes'])

    def test_feed_reassembles_a_split_packet(self):
        head, tail = CASE_SYN[:20], CASE_SYN[21:]
        self.assertEqual(self.run_test(f'feed {head} | {tail}'), ['packet 80 1 0 0 16'])

    def test_feed_drops_a_packet_with_a_bad_header_checksum(self):
        broken = CASE_SYN.replace('00 00 0c 01', '00 00 0d 01', 1)
        self.assertEqual(self.run_test(f'feed {broken} {CASE_SYN}'), ['packet 80 1 0 0 16'])

    def test_feed_drops_a_packet_with_a_bad_payload_checksum(self):
        broken = CASE_SYN[:-2] + '47'
        self.assertEqual(self.run_test(f'feed {broken}'), [])

    def test_backoff_grows_to_five_minutes(self):
        self.assertEqual(self.run_test('backoff 0 5 10 160 300'), ['5 10 20 300 300'])

    def test_a_removed_case_ends_the_backoff(self):
        # pause REMOVED PAUSE_S RAN_MS: the next pause in seconds
        self.assertEqual(self.run_test('pause 1 300 1000', 'pause 0 10 1000', 'pause 0 300 70000', 'pause 0 0 0'),
                         ['0', '20', '5', '5'])

    def test_a_restart_is_ten_empty_answers_in_quick_succession(self):
        quick = ' '.join(str(t) for t in range(0, 1000, 100))
        self.assertEqual(self.run_test(f'restart {quick}')[-1].split()[-1], 'yes')

    def test_empty_answers_far_apart_are_no_restart(self):
        apart = ' '.join(str(t) for t in range(0, 40000, 2000))
        nine_twice = ' '.join(str(t) for t in [*range(0, 900, 100), *range(3000, 3900, 100)])
        self.assertEqual(self.run_test(f'restart {apart}', f'restart {nine_twice}'),
                         [' '.join(['no'] * 20), ' '.join(['no'] * 18)])

    def link(self, *packets):
        return self.run_test('link ' + ' | '.join(packets))

    def test_link_answers_syn_with_the_case_parameters(self):
        self.assertEqual(self.link(CASE_SYN), [f'send c0 2c 01 00 {SYN_PARAMS}'])

    def test_link_sends_authentication_succeeded_before_anything_else(self):
        self.assertEqual(self.link(CASE_SYN, case_packet(0x40, 1, 0x2c, 0), case_packet(0x40, 1, 0x2d, 0)), [
            f'send c0 2c 01 00 {SYN_PARAMS}',
            'send 40 2d 01 01 40 40 00 06 aa 05',
            'send 40 2e 01 01 40 40 00 06 1d 00',
        ])

    def test_link_waits_for_authentication_succeeded_to_be_acked(self):
        # The case acks the SYN (0x2c) twice: StartIdentification waits for the ack of 0x2d.
        repeated = [CASE_SYN, case_packet(0x40, 1, 0x2c, 0), case_packet(0x40, 1, 0x2c, 0)]
        self.assertEqual(self.link(*repeated), [
            f'send c0 2c 01 00 {SYN_PARAMS}',
            'send 40 2d 01 01 40 40 00 06 aa 05',
        ])
        self.assertEqual(self.link(*repeated, case_packet(0x40, 1, 0x2d, 0))[-1],
                         'send 40 2e 01 01 40 40 00 06 1d 00')

    def test_link_accepts_the_identification_and_names_the_keyboard(self):
        out = self.link(CASE_SYN, case_packet(0x40, 1, 0x2c, 0), case_packet(0x40, 1, 0x2d, 0),
                        case_packet(0x40, 2, 0x2e, 1, IDENTIFICATION))
        self.assertEqual(out[3:], [
            'ident Logitech Rugged Combo 3 (Y-U0073, firmware 21.01.0017)',
            'send 40 2f 02 01 40 40 00 06 1d 02',
            'send 40 2f 02 00',
        ])

    def test_link_takes_a_control_message_split_over_packets(self):
        first, second = IDENTIFICATION[:20], IDENTIFICATION[20:]
        out = self.link(CASE_SYN, case_packet(0x40, 1, 0x2c, 0), case_packet(0x40, 1, 0x2d, 0),
                        case_packet(0x40, 2, 0x2e, 1, first), case_packet(0x40, 3, 0x2e, 1, second))
        self.assertEqual(out[3:], [
            'send 40 2e 02 00',
            'ident Logitech Rugged Combo 3 (Y-U0073, firmware 21.01.0017)',
            'send 40 2f 03 01 40 40 00 06 1d 02',
            'send 40 2f 03 00',
        ])

    def test_link_answers_power_updates_and_is_ready(self):
        start_power = control(0xae00, param(0, b'') + param(6, b''))
        out = self.link(CASE_SYN, case_packet(0x40, 1, 0x2c, 0), case_packet(0x40, 1, 0x2d, 0),
                        case_packet(0x40, 2, 0x2e, 1, start_power))
        self.assertEqual(out[3:], [
            'send 40 2f 02 01 40 40 00 12 ae 01 00 06 00 00 00 00 00 06 00 06 1b 58',
            'ready',
            'send 40 2f 02 00',
        ])

    def test_link_drops_a_control_payload_larger_than_a_message_and_goes_on(self):
        huge = bytes([0x40, 0x40, 1090 >> 8, 1090 & 0xff, 0x1d, 0x01]) + bytes(1084)  # a 1100-byte packet
        out = self.run_checked('link ' + ' | '.join([
            CASE_SYN, case_packet(0x40, 1, 0x2c, 0), case_packet(0x40, 1, 0x2d, 0),
            case_packet(0x40, 2, 0x2e, 1, huge), case_packet(0x40, 3, 0x2e, 1, IDENTIFICATION)]))
        self.assertEqual(out[3:], [
            'send 40 2e 02 00',
            'ident Logitech Rugged Combo 3 (Y-U0073, firmware 21.01.0017)',
            'send 40 2f 03 01 40 40 00 06 1d 02',
            'send 40 2f 03 00',
        ])

    def test_link_reset_by_the_case_ends_the_session(self):
        self.assertEqual(self.link(CASE_SYN, case_packet(0x10, 2, 0x2c, 0)),
                         [f'send c0 2c 01 00 {SYN_PARAMS}', 'reset'])

    def test_a_name_without_the_maker_in_it_gets_the_maker(self):
        ident = control(0x1d01, param(0, b'Keyboard\0') + param(2, b'Acme\0'))
        out = self.link(CASE_SYN, case_packet(0x40, 1, 0x2c, 0), case_packet(0x40, 2, 0x2d, 1, ident))
        self.assertIn('ident Acme Keyboard', out)

    def test_a_case_without_a_name_is_a_smart_connector_keyboard(self):
        ident = control(0x1d01, param(1, b'X\0'))
        out = self.link(CASE_SYN, case_packet(0x40, 1, 0x2c, 0), case_packet(0x40, 2, 0x2d, 1, ident))
        self.assertIn('ident Smart Connector keyboard (X)', out)

    def test_find_chip_in_a_fake_sysfs(self):
        with tempfile.TemporaryDirectory() as root:
            fake_sysfs(root, b'apple,t8020-bellatrix\0apple,bellatrix-smart-connector\0')
            self.assertEqual(self.run_test(f'find {root}'), ['bus 0 addr 13 reset gpiochip0 23 low irq gpiochip0 22'])

    def test_find_chip_with_the_ipad_9_lines_and_an_active_high_reset(self):
        with tempfile.TemporaryDirectory() as root:
            fake_sysfs(root, b'apple,t8030-bellatrix\0apple,bellatrix-smart-connector\0',
                       reset=(0x27, 22, 0), irq=(0x2a, 23, 4))
            self.assertEqual(self.run_test(f'find {root}'), ['bus 0 addr 13 reset gpiochip1 22 high irq gpiochip0 23'])

    def test_a_node_whose_i2c_client_is_not_there_yet_is_still_in_the_device_tree(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as root:
            fake_sysfs(root, b'apple,t8020-bellatrix\0apple,bellatrix-smart-connector\0')
            shutil.rmtree(Path(root) / 'sys/bus/i2c/devices/0-0013')
            base = Path(root) / 'firmware/devicetree/base'
            self.assertEqual(self.run_test(f'find {root}', f'dtnode {base}'), ['none', 'yes'])

    def test_bellatrix_that_serves_usb_power_is_no_smart_connector_node(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as root:
            fake_sysfs(root, b'apple,bellatrix\0')
            self.assertEqual(self.run_test(f'dtnode {Path(root) / "firmware/devicetree/base"}'), ['no'])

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



def elf(machine, width):
    """The smallest ELF header platform_layer.elf_architecture reads: no program headers."""
    size = 64 if width == 2 else 52
    header = bytearray(size)
    header[:7] = b'\x7fELF' + bytes((width, 1, 1))
    struct.pack_into('<HH', header, 16, 2, machine)
    if width == 1:
        struct.pack_into('<I', header, 36, 0x05000400)   # EABI5, hard float
    return bytes(header)


class Layer(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        release = '6.18.0-orchard-apple-16k'
        self.bundle = self.work / 'kernel'
        modules = self.bundle / 'lib/modules' / release
        (modules / 'kernel/drivers/nvme/host').mkdir(parents=True)
        (modules / 'modules.dep').write_text('kernel/drivers/nvme/host/nvme.ko:\n')
        (modules / 'kernel/drivers/nvme/host/nvme.ko').write_bytes(b'nvme')
        (self.bundle / 'kernel.release').write_text(release + '\n')
        (self.bundle / 'Image.gz').write_bytes(b'kernel image')
        (self.bundle / 'dtbs').mkdir()
        for dtb in platform.boards('apple-16k').values():
            (self.bundle / 'dtbs' / (dtb + '.dtb')).write_bytes(dtb.encode())
        self.tools = self.work / 'tools'
        self.tools.mkdir()
        (self.tools / 'busybox').write_bytes(b'static busybox')

    def members(self, **options):
        output = self.work / 'out'
        output.mkdir(exist_ok=True)
        receipt = platform.build('apple-16k', output, bundle=self.bundle, busybox=self.tools / 'busybox', **options)
        with tarfile.open(output / receipt['file']) as archive:
            return {member.name: member for member in archive.getmembers()}

    def test_the_layer_carries_the_service_beside_busybox(self):
        (self.tools / 'orchard-smart-connector').write_bytes(elf(183, 2))
        members = self.members()
        self.assertEqual(members['usr/lib/orchard/orchard-smart-connector'].mode, 0o755)
        self.assertEqual(members['usr/lib/systemd/system-generators/orchard-smart-connector-generator'].mode, 0o755)
        self.assertEqual(members['usr/lib/orchard/openrc/orchard-smart-connector'].mode, 0o755)
        self.assertIn('usr/lib/systemd/system/orchard-smart-connector.service', members)

    def test_a_tool_of_another_architecture_is_refused(self):
        (self.tools / 'orchard-smart-connector').write_bytes(elf(40, 1))
        with self.assertRaisesRegex(ValueError, 'orchard-smart-connector is not of the arm64 platform'):
            self.members()

    def test_tools_from_before_it_give_a_layer_without_it(self):
        self.assertNotIn('usr/lib/orchard/orchard-smart-connector', self.members())


class Units(unittest.TestCase):
    def generate(self, compatible):
        """Runs the generator against a device tree holding one node with COMPATIBLE."""
        with tempfile.TemporaryDirectory() as directory:
            tree = Path(directory) / 'device-tree/soc/i2c@235018000/smart-connector@13'
            tree.mkdir(parents=True)
            (tree / 'compatible').write_bytes(compatible)
            out = Path(directory) / 'out'
            script = GENERATOR.read_text().replace('/proc/device-tree', str(Path(directory) / 'device-tree'))
            script = script.replace('[ -x /usr/lib/orchard/orchard-smart-connector ] || exit 0', ':')
            subprocess.run(['sh', '-c', script, 'generator', str(out)], check=True, timeout=10)
            link = out / 'multi-user.target.wants/orchard-smart-connector.service'
            return str(link.readlink()) if link.is_symlink() else None

    def test_the_generator_links_the_unit_only_with_the_controller(self):
        self.assertEqual(self.generate(b'apple,t8020-bellatrix\0apple,bellatrix-smart-connector\0'),
                         '/usr/lib/systemd/system/orchard-smart-connector.service')
        self.assertIsNone(self.generate(b'apple,bellatrix\0'))

    def test_the_unit_starts_the_layers_program_after_loading_its_modules(self):
        unit = (DEFAULTS / 'systemd/system/orchard-smart-connector.service').read_text()
        self.assertIn('ExecStart=/usr/lib/orchard/orchard-smart-connector\n', unit)
        self.assertIn('ConditionFileIsExecutable=/usr/lib/orchard/orchard-smart-connector\n', unit)
        self.assertIn('ExecStartPre=-/sbin/modprobe -a i2c-dev uhid\n', unit)
        # The program retries by itself; it ends cleanly only without a controller.
        self.assertIn('Restart=on-failure\n', unit)

    def test_the_openrc_script_starts_the_same_program_after_loading_its_modules(self):
        script = (DEFAULTS / 'orchard/openrc/orchard-smart-connector').read_text()
        self.assertTrue(script.startswith('#!/sbin/openrc-run\n'))
        self.assertIn('command="/usr/lib/orchard/orchard-smart-connector"\n', script)
        self.assertIn('modprobe -a i2c-dev uhid', script)


if __name__ == '__main__':
    unittest.main()
