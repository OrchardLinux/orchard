"""The iPhone 6 and 6 Plus (CS42L67) get the 3.5 mm jack as a "HiFi Headphones"
verb of the shared "iPhone Headphones" profile; HiFi keeps only the built-in
microphone, so the loudspeaker card keeps the default sink."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM2 = ROOT / 'system/defaults/usr/share/alsa/ucm2'
CARD = UCM2 / 'conf.d/simple-card/iPhone Headphones.conf'
HIFI = UCM2 / 'Orchard/iphone-6s/HiFi.conf'
JACK = UCM2 / 'Orchard/iphone-6/Jack.conf'
PHONES = UCM2 / 'Orchard/iphone-6/Headphones.conf'


def device(text, name):
    return text.split(f'SectionDevice."{name}"', 1)[1].split('SectionDevice.', 1)[0]


class Iphone6Jack(unittest.TestCase):
    def test_only_the_cs42l67_with_a_jack_gets_the_headphones_verb(self):
        # The iPhone 6s card (CS42L71) has the same name but no "Mic PGA".
        card = CARD.read_text().split('If.cs42l67_jack', 1)[1]
        self.assertIn('Control "name=\'Mic PGA\'"', card)
        self.assertIn('Control "iface=CARD,name=\'Headphone Jack\'"', card)
        self.assertIn('SectionUseCase."HiFi Headphones"', card)
        self.assertIn('File "/Orchard/iphone-6/Headphones.conf"', card)

    def test_hifi_holds_only_the_microphone(self):
        # An output in HiFi that is unavailable with no plug makes every HiFi
        # profile unavailable; an always-available one takes the default sink.
        hifi = HIFI.read_text()
        self.assertEqual(hifi.count('SectionDevice.'), 1)
        self.assertNotIn('Include', hifi)
        self.assertIn('CapturePCM "iphone6s_mic:${CardId}"', device(hifi, 'Mic'))

    def test_no_verb_has_an_always_available_output(self):
        self.assertNotIn('Voice Call', CARD.read_text())
        self.assertFalse((UCM2 / 'Orchard/iphone-6/VoiceCall.conf').exists())
        for text in (JACK.read_text(), PHONES.read_text()):
            self.assertNotIn('SectionDevice."Earpiece"', text)
        for name in ('Headphones',):
            self.assertIn('JackControl', device(JACK.read_text(), name))

    def test_the_headphones_verb_ranks_above_hifi_with_the_same_mic(self):
        phones = PHONES.read_text()
        self.assertIn('Priority 9000', phones.split('SectionVerb', 1)[1].split('}', 2)[0] + '}')
        self.assertIn('Include.jack.File "/Orchard/iphone-6/Jack.conf"', phones)
        mic = device(phones, 'Mic')
        self.assertIn('CapturePCM "iphone6s_mic:${CardId}"', mic)
        self.assertIn('cset "name=\'Capture Source\' Auto"', mic)
        self.assertNotIn('JackControl', mic)

    def test_the_headphones_follow_the_jack_and_start_quiet(self):
        hp = device(JACK.read_text(), 'Headphones')
        self.assertIn('JackControl "Headphone Jack"', hp)
        self.assertIn('PlaybackPriority 200', hp)
        self.assertIn('PlaybackMixerElem "Headphone"', hp)
        # 30 of 0..50 in 1 dB steps from -50 dB: -20 dB, below the -12 dB cap.
        self.assertIn('cset "name=\'Headphone Playback Volume\' 30"', hp)
        self.assertIn('cset "name=\'Earpiece Switch\' off"', hp)

    def test_the_headset_mic_needs_a_headset_not_plain_headphones(self):
        hs = device(JACK.read_text(), 'Headset')
        self.assertIn('JackControl "Headset Mic Jack"', hs)
        self.assertIn('CapturePriority 200', hs)
        self.assertIn('cset "name=\'Capture Source\' Headset"', hs)
        self.assertIn('cset "name=\'Capture Source\' Auto"', hs)
        self.assertIn('"Mic"', hs.split('ConflictingDevice', 1)[1].split(']', 1)[0])


if __name__ == '__main__':
    unittest.main()
