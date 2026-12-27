"""The Galaxy S6's WM1840 card has a UCM profile for its speaker, headphones and microphone."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'producers'))
import platform_layer  # noqa: E402

UCM = ROOT / 'system/defaults/usr/share/alsa/ucm2'
# exynos7420_wm1840.c's driver_name, and the device tree's model as the long name.
CARD = UCM / 'conf.d/exynos-wm1840/Galaxy S6.conf'
PROFILE = UCM / 'Orchard/galaxy-s6/HiFi.conf'


def device(text, name):
    return text.split(f'SectionDevice."{name}"', 1)[1].split('SectionDevice.', 1)[0]


class GalaxyS6Audio(unittest.TestCase):
    def test_the_card_file_points_at_the_profile(self):
        self.assertIn('File "/Orchard/galaxy-s6/HiFi.conf"', CARD.read_text())

    def test_the_amplifier_keeps_its_safe_gain(self):
        self.assertIn('cset "name=\'Amplifier Volume\' 10"', device(PROFILE.read_text(), 'Speaker'))

    def test_the_speaker_gets_the_software_volume(self):
        rows = [row for row in platform_layer.speakers(ROOT / 'system') if row[0] == 'exynos-wm1840']
        self.assertEqual(rows, [('exynos-wm1840', 'Galaxy S6', platform_layer.SOFTWARE_VOLUME,
                                 platform_layer.SOFTWARE_VOLUME_MAX, 0)])

    def test_the_outputs_share_pcm_0_and_exclude_each_other(self):
        text = PROFILE.read_text()
        for name, other in (('Speaker', 'Headphones'), ('Headphones', 'Speaker')):
            self.assertIn('PlaybackPCM "hw:${CardId},0"', device(text, name))
            self.assertIn(f'"{other}"', device(text, name))


if __name__ == '__main__':
    unittest.main()
