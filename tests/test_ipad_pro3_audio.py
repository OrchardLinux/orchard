"""The iPad Pro 3 (J320) speaker card has a UCM profile."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM = ROOT / 'system/defaults/usr/share/alsa/ucm2'
CARD = UCM / 'conf.d/t8020-speakers/iPad Pro 3 Speakers.conf'
PROFILE = 'Orchard/ipad-pro3/Speakers.conf'


class IpadPro3Audio(unittest.TestCase):
    def test_the_card_file_points_at_the_profile(self):
        text = CARD.read_text()
        self.assertIn('Syntax 7', text)
        self.assertIn('SectionUseCase."HiFi"', text)
        self.assertIn(f'File "/{PROFILE}"', text)

    def test_the_speakers_cap_hardware_gain_and_use_four_channels(self):
        text = (UCM / PROFILE).read_text()
        speaker = text.split('SectionDevice."Speaker"', 1)[1]
        enable = speaker.split('EnableSequence', 1)[1].split(']', 1)[0]
        disable = speaker.split('DisableSequence', 1)[1].split(']', 1)[0]
        # Master Playback Volume is 0..127 (-63.5..0.0 dB, 0.5 dB/step):
        # 103 = -12.0 dB cap, 0 = -63.5 dB mute.
        self.assertIn('cset "name=\'Master Playback Volume\' 103"', enable)
        self.assertIn('cset "name=\'Master Playback Volume\' 0"', disable)
        self.assertIn('PlaybackPCM "hw:${CardId},0"', speaker)
        self.assertIn('PlaybackChannels 4', speaker)
        self.assertIn('PlaybackRate 48000', speaker)
        # Hardware gain stays out of PipeWire's way: no mixer element.
        self.assertNotIn('PlaybackMixerElem', speaker)
        self.assertNotIn('CapturePCM', text)


if __name__ == '__main__':
    unittest.main()
