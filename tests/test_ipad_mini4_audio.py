"""The iPad mini 4's speaker and microphone cards have UCM profiles."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM = ROOT / 'system/defaults/usr/share/alsa/ucm2'
SPEAKER_CARD = UCM / 'conf.d/Mini4_Speakers/Mini4 Speakers.conf'
MIC_CARD = UCM / 'conf.d/simple-card/iPad mini 4 Microphones.conf'
SPEAKERS = UCM / 'Orchard/ipad-mini4/HiFi.conf'
MICS = UCM / 'Orchard/ipad-mini4/Microphones.conf'


class IpadMini4Audio(unittest.TestCase):
    def test_each_card_file_points_at_its_own_profile(self):
        self.assertIn('File "/Orchard/ipad-mini4/HiFi.conf"', SPEAKER_CARD.read_text())
        mic = MIC_CARD.read_text()
        self.assertIn('File "/Orchard/ipad-mini4/Microphones.conf"', mic)
        self.assertNotIn('ipad-mini4/HiFi.conf"', mic)

    def test_the_speakers_stop_at_the_amplifier_limit(self):
        text = SPEAKERS.read_text()
        enable = text.split('EnableSequence', 1)[1].split(']', 1)[0]
        disable = text.split('DisableSequence', 1)[1].split(']', 1)[0]
        for side in ('Left', 'Right'):
            with self.subTest(side=side):
                # 22 (0x16) is the gain in speaker-config and the control's maximum.
                self.assertIn(f'cset "name=\'{side} Speaker Volume\' 22"', enable)
                self.assertIn(f'cset "name=\'{side} Speaker Volume\' 0"', disable)
        self.assertIn('PlaybackPCM "hw:${CardId},0"', text)
        self.assertNotIn('CapturePCM', text)

    def test_the_microphones_are_capture_only(self):
        text = MICS.read_text()
        mic = text.split('SectionDevice."Mic"', 1)[1]
        self.assertIn('cset "name=\'Capture Volume\' 128"', mic)
        self.assertIn('cset "name=\'Capture Switch\' on"', mic)
        self.assertIn('CapturePCM "hw:${CardId},0"', mic)
        self.assertNotIn('PlaybackPCM', text)


if __name__ == '__main__':
    unittest.main()
