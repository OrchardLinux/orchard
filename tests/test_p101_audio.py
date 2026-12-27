"""The iPad 4's speaker and microphone cards have UCM profiles at the tested gains."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM = ROOT / 'system/defaults/usr/share/alsa/ucm2'
SPEAKERS_CARD = UCM / 'conf.d/s5l-audio/iPad 4 speakers.conf'
MIC_CARD = UCM / 'conf.d/s5l-audio/iPad 4 microphone.conf'
SPEAKERS = UCM / 'Orchard/ipad4/Speakers.conf'
MIC = UCM / 'Orchard/ipad4/Microphones.conf'
HEADPHONES = UCM / 'Orchard/ipad4/Headphones.conf'
HEADSET = UCM / 'Orchard/ipad4/Headset.conf'


def device(text, name):
    return text.split(f'SectionDevice."{name}"', 1)[1].split('SectionDevice.', 1)[0]


class P101Audio(unittest.TestCase):
    def test_the_card_files_point_at_their_profiles(self):
        self.assertIn('File "/Orchard/ipad4/Speakers.conf"', SPEAKERS_CARD.read_text())
        self.assertIn('File "/Orchard/ipad4/Microphones.conf"', MIC_CARD.read_text())
        self.assertIn('File "/Orchard/ipad4/Headphones.conf"', MIC_CARD.read_text())
        self.assertIn('File "/Orchard/ipad4/Headset.conf"', MIC_CARD.read_text())

    def test_speakers_use_pcm_0_at_0db_with_software_volume(self):
        speaker = device(SPEAKERS.read_text(), 'Speaker')
        self.assertIn('cset "name=\'Left Speaker Volume\' 204"', speaker)
        self.assertIn('cset "name=\'Right Speaker Volume\' 204"', speaker)
        self.assertIn('PlaybackPCM "hw:${CardId},0"', speaker)
        # No hardware Playback Volume: platform_layer gives these speakers the
        # software volume, and the volume keys stay in PipeWire's way.
        self.assertNotIn('Playback Volume', speaker)

    def test_mic_uses_pcm_0_at_plus_32db(self):
        mic = device(MIC.read_text(), 'Mic')
        self.assertIn('cset "name=\'Capture Source\' \'Internal Mic\'"', mic)
        self.assertIn('cset "name=\'Capture Volume\' 128"', mic)
        self.assertIn('cset "name=\'Capture Switch\' on"', mic)
        self.assertIn('CapturePCM "hw:${CardId},0"', mic)

    def test_the_mic_verb_has_no_jack_gated_device(self):
        # A verb with an unplugged jack-gated output is unavailable as a
        # whole, which would take the internal microphone down with it.
        text = MIC.read_text()
        self.assertNotIn('SectionDevice."Headphones"', text)
        self.assertNotIn('SectionDevice."Headset"', text)
        self.assertNotIn('JackControl', text)

    def test_headphones_verb_outranks_the_mic_verb(self):
        text = HEADPHONES.read_text()
        priority = int(text.split('Value.Priority', 1)[1].splitlines()[0])
        self.assertGreater(priority, 8000)

    def test_headset_mic_uses_pcm_0_and_the_jack(self):
        headset = device(HEADSET.read_text(), 'Headset')
        self.assertIn('cset "name=\'Capture Source\' \'Headset Mic\'"', headset)
        self.assertIn('cset "name=\'Capture Volume\' 128"', headset)
        self.assertIn('cset "name=\'Capture Switch\' on"', headset)
        self.assertIn('CapturePCM "hw:${CardId},0"', headset)
        self.assertIn('JackControl "Headset Mic Jack"', headset)

    def test_headphones_use_pcm_0_at_minus_10db(self):
        for text in (HEADPHONES.read_text(), HEADSET.read_text()):
            hp = device(text, 'Headphones')
            self.assertIn('cset "name=\'Output Select\' Headphones"', hp)
            self.assertIn('cset "name=\'Headphone Playback Volume\' 80"', hp)
            self.assertIn('cset "name=\'Headphone Playback Switch\' on"', hp)
            self.assertIn('PlaybackPCM "hw:${CardId},0"', hp)
            self.assertIn('JackControl "Headphone Jack"', hp)

    def test_three_pole_headphones_keep_an_internal_mic_verb(self):
        # Headphones.conf must not leave only a jack-gated headset mic in a
        # verb that 3-pole headphones cannot make available.
        text = HEADPHONES.read_text()
        self.assertNotIn('SectionDevice."Headset"', text)
        mic = device(text, 'Mic')
        self.assertIn('cset "name=\'Capture Source\' \'Internal Mic\'"', mic)
        self.assertIn('CapturePCM "hw:${CardId},0"', mic)

    def test_headset_verb_outranks_headphones(self):
        hp_prio = int(HEADPHONES.read_text().split('Value.Priority', 1)[1].splitlines()[0])
        hs_prio = int(HEADSET.read_text().split('Value.Priority', 1)[1].splitlines()[0])
        self.assertGreater(hs_prio, hp_prio)


if __name__ == '__main__':
    unittest.main()
