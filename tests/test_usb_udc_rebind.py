"""The platform layer's step that binds the USB gadget to a new UDC after a cable replug."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / 'system/defaults'
HELPER = DEFAULTS / 'usr/lib/orchard/usb-udc-bind'
RULE = DEFAULTS / 'usr/lib/udev/rules.d/90-orchard-usb-udc.rules'
UDC = '25d010000.usb'


class Rule(unittest.TestCase):
    def test_the_rule_runs_the_helper_on_a_new_udc(self):
        self.assertEqual(RULE.read_text().strip().splitlines()[-1],
                         'ACTION=="add", SUBSYSTEM=="udc", RUN+="/usr/lib/orchard/usb-udc-bind"')

    def test_the_helper_is_executable(self):
        self.assertTrue(HELPER.stat().st_mode & 0o111)


class Helper(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work)
        self.gadgets, self.udcs = self.work / 'usb_gadget', self.work / 'udc'
        self.gadgets.mkdir()
        self.udcs.mkdir()

    def gadget(self, name, bound=''):
        gadget = self.gadgets / name
        gadget.mkdir(exist_ok=True)
        (gadget / 'UDC').write_text(bound + '\n' if bound else '')
        return gadget

    def run_helper(self):
        env = {**os.environ, 'ORCHARD_USB_GADGETS': str(self.gadgets), 'ORCHARD_USB_UDCS': str(self.udcs)}
        subprocess.run(['sh', str(HELPER)], env=env, check=True, timeout=10)

    def test_an_unbound_gadget_takes_the_new_udc(self):
        (self.udcs / UDC).mkdir()
        gadget = self.gadget('orchard-system')
        self.run_helper()
        self.assertEqual((gadget / 'UDC').read_text().strip(), UDC)

    def test_a_bound_gadget_is_left_alone(self):
        (self.udcs / UDC).mkdir()
        gadget = self.gadget('orchard-system', bound='other.usb')
        self.run_helper()
        self.assertEqual((gadget / 'UDC').read_text().strip(), 'other.usb')

    def test_no_udc_means_no_bind(self):
        gadget = self.gadget('orchard-system')
        self.run_helper()
        self.assertEqual((gadget / 'UDC').read_text().strip(), '')

    def test_no_gadget_means_nothing_to_do(self):
        (self.udcs / UDC).mkdir()
        self.run_helper()
        self.assertEqual(list(self.gadgets.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
