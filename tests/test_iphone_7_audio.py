"""The iPhone 7's sound card splits the speakers off the haptics layout."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM = ROOT / 'system/defaults/usr/share/alsa/ucm2'
PROFILE = 'Orchard/iphone7/HiFi.conf'


class Iphone7Audio(unittest.TestCase):
    def test_the_card_points_at_the_profile_with_a_syntax_that_has_macros(self):
        # SplitPCM uses DefineMacro, which needs UCM2 Syntax 6 or newer.
        text = (UCM / 'conf.d/simple-card/iPhone 7.conf').read_text()
        self.assertIn('Syntax 6', text)
        self.assertIn(f'File "/{PROFILE}"', text)

    def test_the_actuator_is_no_sound_output(self):
        text = (UCM / PROFILE).read_text()
        self.assertEqual(text.count('Needle "cfg-haptic-pcm:3"'), 2)
        split = text.split('Macro.pcm_split.SplitPCMDevice', 1)[1].split('False {', 1)[0]
        self.assertIn('HWChannels 3', split)
        self.assertIn('Channels 2', split)
        self.assertIn('Channel0 0', split)
        self.assertIn('Channel1 1', split)
        self.assertNotIn('Channel2', split)

    def test_other_kernels_keep_the_stereo_device(self):
        text = (UCM / PROFILE).read_text().split('False {', 1)[1]
        self.assertIn('PlaybackPCM "hw:${CardId},1"', text)
        self.assertIn('PlaybackChannels 2', text)

    def test_the_verb_turns_the_haptics_on_and_off(self):
        text = (UCM / PROFILE).read_text()
        for name in ('Haptics Switch', 'Taptic Haptics Switch'):
            for state in ('on', 'off'):
                with self.subTest(name=name, state=state):
                    self.assertIn(f"cset \"name='{name}' {state}\"", text)


if __name__ == '__main__':
    unittest.main()
