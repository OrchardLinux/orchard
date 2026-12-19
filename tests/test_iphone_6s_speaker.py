"""The iPhone 6s speaker card splits the loudspeaker off the haptics layout."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM2 = ROOT / 'system/defaults/usr/share/alsa/ucm2'
CARD = UCM2 / 'conf.d/iPhone_Speaker/iPhone Speaker.conf'
VERB = UCM2 / 'Orchard/iphone-6s/Speaker.conf'


class Iphone6sSpeaker(unittest.TestCase):
    def test_the_card_file_points_at_the_profile(self):
        # audio-graph-card2 names the driver after the card: "iPhone_Speaker"
        text = CARD.read_text()
        self.assertIn('Syntax 7', text)
        self.assertIn('File "/Orchard/iphone-6s/Speaker.conf"', text)

    def test_the_speaker_stays_one_mono_device(self):
        text = VERB.read_text()
        self.assertEqual(text.count('SectionDevice."Speaker"'), 2)
        self.assertIn('PlaybackChannels 1', text)
        split = text.split('Macro.pcm_split.SplitPCMDevice', 1)[1]
        self.assertIn('Channels 1', split)
        self.assertIn('Channel0 1', split)

    def test_the_actuator_is_no_sound_output(self):
        # The last of the four channels is the actuator's: no device takes it,
        # so it stays on the internal node the force-feedback bridge finds.
        text = VERB.read_text()
        self.assertIn('Needle "cfg-haptic-pcm:4"', text)
        self.assertIn('HWChannels 4', text)
        self.assertNotIn('Channel0 3', text)
        self.assertNotIn('Channel1', text)

    def test_the_verb_offers_the_layout_and_opens_the_actuator_path(self):
        # The kernel offers four channels only with the MCA's switch on;
        # the amplifier's own switch passes the actuator's slot.
        verb = VERB.read_text().split('Value.TQ', 1)[0]
        self.assertIn("cset \"name='Haptics Switch' on\"", verb)
        self.assertIn("cset \"name='Taptic Haptics Switch' on\"", verb)

    def test_the_actuator_gain_stays_under_the_kernel_cap(self):
        text = VERB.read_text()
        line = next(l for l in text.splitlines()
                    if "Taptic Speaker Volume" in l and 'cset' in l)
        value = int(line.rsplit("'", 1)[1].strip().rstrip('"'))
        self.assertLessEqual(value, 192)


if __name__ == '__main__':
    unittest.main()
