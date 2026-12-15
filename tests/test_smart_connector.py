"""orchard-smart-connector (boot/initramfs/recovery/orchard-smart-connector.c,
docs/keyboards.md, docs/bring-up/smart-connector.md): the Smart Connector keyboard service.

The program is compiled with this computer's compiler and run with --test: it reads commands on
standard input and prints what it would send or how it reads a reply, so the framing of the ID
bus, the bulk transport and iAP2 is checked on any computer. The byte strings are the ones a
Logitech Rugged Combo 3 exchanged with an iPad 8 (J171a).
"""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from orchard.hardware import ROOT

SOURCE = ROOT / 'boot/initramfs/recovery/orchard-smart-connector.c'

# The case's first iAP2 packet, a SYN with its link parameters, as it arrived on the iAP endpoint.
CASE_SYN = 'ff 5a 00 1a 80 01 00 00 0c 01 02 00 72 03 e8 00 32 1e 02 01 00 01 03 02 01 46'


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


if __name__ == '__main__':
    unittest.main()
