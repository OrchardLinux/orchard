"""The 2018 iPad Pros' speaker card has a UCM profile: one output of four
channels, whose volume is not a hardware control."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM = ROOT / 'system/defaults/usr/share/alsa/ucm2'
CARD = UCM / 'conf.d/t8020-speakers/iPad Pro 3 Speakers.conf'


class IpadPro3Audio(unittest.TestCase):
    def verb(self):
        return UCM / re.search(r'File "/([^"]+)"', CARD.read_text()).group(1)

    def code(self):
        return '\n'.join(line.split('#', 1)[0] for line in self.verb().read_text().splitlines())

    def test_the_card_file_names_a_verb_that_exists(self):
        self.assertTrue(self.verb().is_file())

    def test_the_speakers_are_one_output_of_four_channels(self):
        code = self.code()
        self.assertIn('PlaybackPCM "hw:${CardId},0"', code)
        self.assertIn('PlaybackChannels 4', code)

    def test_the_output_volume_is_not_a_hardware_control(self):
        code = self.code()
        self.assertNotIn('PlaybackMixerElem', code)
        self.assertNotIn('PlaybackVolume', code)

    def test_the_amplifier_volume_is_only_touched_where_the_driver_has_it(self):
        # One codec per amplifier has no such control; a profile that set it
        # without asking would fail to load there.
        code = self.code()
        guard, rest = code.split('True {', 1)
        self.assertIn('Type ControlExists', guard)
        self.assertIn('Control "name=\'Master Playback Volume\'"', guard)
        self.assertEqual(code.count('Master Playback Volume'), 3)
        self.assertIn('cset "name=\'Master Playback Volume\' 0"', rest.split('DisableSequence', 1)[1])


if __name__ == '__main__':
    unittest.main()
