"""The external display's sound card (apple-dispext) has a UCM profile, found by its driver name."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM = ROOT / 'system/defaults/usr/share/alsa/ucm2'


class DispextAudio(unittest.TestCase):
    def test_the_card_plays_stereo_as_hdmi(self):
        # Its long name "External display (HDMI / DisplayPort)" has a "/": the profile is the driver's file.
        card = (UCM / 'conf.d/apple-dispext/apple-dispext.conf').read_text()
        verb = (UCM / re.search(r'File "/([^"]+)"', card).group(1)).read_text()
        self.assertIn('SectionDevice."HDMI1"', verb)
        self.assertIn('PlaybackPCM "hw:${CardId}"', verb)
        self.assertIn('PlaybackChannels 2', verb)


if __name__ == '__main__':
    unittest.main()
