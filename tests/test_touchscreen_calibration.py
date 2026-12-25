"""The platform layer's touch calibration for the iPad Pro 3 (12.9-inch) touchscreen."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
RULE = ROOT / 'system/defaults/usr/lib/udev/rules.d/70-orchard-touchscreen.rules'


class Rule(unittest.TestCase):
    def test_calibrates_only_the_12_9_inch_ipad_pro_3_touchscreen(self):
        lines = [line for line in RULE.read_text().splitlines() if line and not line.startswith('#')]
        self.assertEqual(lines, [
            'ACTION=="add|change", SUBSYSTEM=="input", KERNEL=="event*", '
            'ATTRS{name}=="iPad Pro 3 (12.9-inch) Touchscreen", '
            'ENV{LIBINPUT_CALIBRATION_MATRIX}="0 1 0 -1 0 1"'])


if __name__ == '__main__':
    unittest.main()
