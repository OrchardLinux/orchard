"""The iPad 2's CS42L63 card has a UCM profile for its speaker, mic and jack."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM = ROOT / 'system/defaults/usr/share/alsa/ucm2'
# s5l-audio sets driver_name "s5l-audio" and these long names for K93 and K93a.
CARD = UCM / 'conf.d/s5l-audio/iPad 2 speaker, headphones and microphones.conf'
CARD_K93A = UCM / 'conf.d/s5l-audio/iPad 2 (Mid 2012) speaker, headphones and microphones.conf'
PROFILE = UCM / 'Orchard/ipad2/HiFi.conf'


def device(text, name):
    return text.split(f'SectionDevice."{name}"', 1)[1].split('SectionDevice.', 1)[0]


class Ipad2Audio(unittest.TestCase):
    def test_the_card_file_points_at_the_profile(self):
        self.assertIn('File "/Orchard/ipad2/HiFi.conf"', CARD.read_text())
        self.assertIn('File "/Orchard/ipad2/HiFi.conf"', CARD_K93A.read_text())

    def test_speaker_and_mic_use_pcm_0_at_the_tested_levels(self):
        text = PROFILE.read_text()
        speaker = device(text, 'Speaker')
        self.assertIn('cset "name=\'Speaker Playback Volume\' 62"', speaker)
        self.assertIn('cset "name=\'Master Playback Volume\' 48"', speaker)
        self.assertIn('PlaybackPCM "hw:${CardId},0"', speaker)
        # Hardware gain stays out of PipeWire's way: no mixer element.
        self.assertNotIn('PlaybackMixerElem', speaker)
        mic = device(text, 'Mic')
        self.assertIn('cset "name=\'Capture Source\' \'Internal Mic\'"', mic)
        self.assertIn('cset "name=\'Capture Volume\' 120"', mic)
        self.assertIn('CapturePCM "hw:${CardId},0"', mic)

    def test_the_jack_devices_follow_the_codecs_jack_controls(self):
        text = PROFILE.read_text()
        # Unavailable until the kernel reports a plug, then above the built-ins.
        self.assertIn('JackControl "Headphone Jack"', device(text, 'Headphones'))
        self.assertIn('PlaybackPriority 200', device(text, 'Headphones'))
        self.assertIn('JackControl "Headset Mic Jack"', device(text, 'Headset'))
        self.assertIn('CapturePriority 200', device(text, 'Headset'))
        self.assertNotIn('JackControl', device(text, 'Speaker') + device(text, 'Mic'))


if __name__ == '__main__':
    unittest.main()
