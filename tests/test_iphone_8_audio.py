"""The iPhone 8 and 8 Plus sound cards split the speakers off the haptics layout."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM = ROOT / 'system/defaults/usr/share/alsa/ucm2'
CARDS = UCM / 'conf.d/t8020-speakers'
PROFILE = 'Orchard/iphone-8plus/HiFi.conf'


class Iphone8Audio(unittest.TestCase):
    def test_each_iphone_8_card_points_at_the_profile_with_syntax_7(self):
        # SplitPCM uses DefineMacro, which requires UCM2 Syntax 6+.
        for card in ('iPhone 8', 'iPhone 8 Plus', 'iPhone X'):
            with self.subTest(card=card):
                text = (CARDS / f'{card}.conf').read_text()
                self.assertIn('Syntax 7', text)
                self.assertIn('SectionUseCase."HiFi"', text)
                self.assertIn(f'File "/{PROFILE}"', text)

    def test_the_speakers_stay_stereo_and_actuator_is_not_a_sound_device(self):
        text = (UCM / PROFILE).read_text()
        self.assertIn('Needle "cfg-haptic-pcm:4"', text)
        self.assertEqual(text.count('SectionDevice."Speaker"'), 2)
        self.assertIn('SectionDevice."Mic"', text)
        split = text.split('Macro.pcm_split.SplitPCMDevice', 1)[1]
        self.assertIn('HWChannels 4', split)
        self.assertIn('Channels 2', split)
        self.assertIn('Channel0 1', split)
        self.assertIn('Channel1 2', split)
        self.assertNotIn('Channel2', split)

    def test_the_verb_toggles_haptics_switch(self):
        verb = (UCM / PROFILE).read_text().split('Value.TQ', 1)[0]
        self.assertIn("cset \"name='Haptics Switch' on\"", verb)
        self.assertIn("cset \"name='Haptics Switch' off\"", verb)


if __name__ == '__main__':
    unittest.main()
