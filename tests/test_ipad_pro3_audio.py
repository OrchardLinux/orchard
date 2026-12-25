"""The 2018 iPad Pros' speaker card has a UCM profile: four channels, with the
amplifiers' volume held at the driver's start value."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM = ROOT / 'system/defaults/usr/share/alsa/ucm2'
CARD = UCM / 'conf.d/t8020-speakers/iPad Pro 3 Speakers.conf'


class IpadPro3Audio(unittest.TestCase):
    def verb(self):
        return UCM / re.search(r'File "/([^"]+)"', CARD.read_text()).group(1)

    def test_the_card_file_names_a_verb_that_exists(self):
        self.assertTrue(self.verb().is_file())

    def test_the_speakers_are_one_output_of_four_channels(self):
        text = self.verb().read_text()
        self.assertIn('PlaybackPCM "hw:${CardId},0"', text)
        self.assertIn('PlaybackChannels 4', text)

    def test_the_amplifier_volume_is_a_fixed_ceiling_not_the_output_volume(self):
        # No speaker protection: -18 dB (91 of 127) is the most the speakers get.
        text = self.verb().read_text()
        code = '\n'.join(line.split('#', 1)[0] for line in text.splitlines())
        self.assertIn('cset "name=\'Master Playback Volume\' 91"', code)
        self.assertNotIn('PlaybackMixerElem', code)
        self.assertNotIn('PlaybackVolume', code)


if __name__ == '__main__':
    unittest.main()
