"""The iPad 6 and 7 card (CS42L83 jack codec) has a UCM profile for its speakers,
headphones and headset microphone."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM = ROOT / 'system/defaults/usr/share/alsa/ucm2'
CARDS = [UCM / f'conf.d/simple-card/{board} Speakers.conf'
         for board in ('J71b', 'J72b', 'J171', 'J172')]
PROFILE = UCM / 'Orchard/ipad6/HiFi.conf'


def device(text, name):
    return text.split(f'SectionDevice."{name}"', 1)[1].split('SectionDevice.', 1)[0]


class Ipad6Audio(unittest.TestCase):
    def test_every_card_file_points_at_the_profile(self):
        for card in CARDS:
            self.assertIn('File "/Orchard/ipad6/HiFi.conf"', card.read_text(), card.name)

    def test_the_card_files_use_the_syntax_that_expands_the_gate_path(self):
        # A Path condition expands ${CardNumber} from Syntax 7 on; under Syntax 4
        # it stays literal and the headset source would never appear.
        for card in CARDS:
            self.assertIn('Syntax 7', card.read_text(), card.name)

    def test_the_headset_mic_records_on_pcm_1_with_the_tested_gain(self):
        headset = device(PROFILE.read_text(), 'Headset')
        self.assertIn('CapturePCM "hw:${CardId},1"', headset)
        self.assertIn('CaptureChannels 2', headset)
        # The boost (about +20 dB) and 109 = +12 dB, the levels measured on a J72b.
        self.assertIn('cset "name=\'Jack ADC Boost Switch\' on"', headset)
        self.assertIn('cset "name=\'Jack ADC Volume\' 109"', headset)
        # Disabling puts both back to the codec's defaults (0 dB, no boost).
        self.assertIn('cset "name=\'Jack ADC Boost Switch\' off"', headset)
        self.assertIn('cset "name=\'Jack ADC Volume\' 97"', headset)
        # Hardware gain stays out of PipeWire's way: no mixer element.
        self.assertNotIn('CaptureMixerElem', headset)

    def test_the_headset_follows_the_jack_and_needs_a_kernel_that_records_on_it(self):
        text = PROFILE.read_text()
        headset = device(text, 'Headset')
        # Unavailable until the codec reports a headset with a microphone, then
        # above the built-ins. The plain jack control is on for headphones too.
        self.assertIn('JackControl "Headset Mic Jack"', headset)
        self.assertNotIn('JackControl "cs42l83.0-0048-jack Jack"', headset)
        self.assertIn('CapturePriority 200', headset)
        # A kernel without the capture PCM must not get a source that cannot open.
        gate = text.split('If.headset_mic', 1)[1].split('SectionDevice', 1)[0]
        self.assertIn('Type Path', gate)
        self.assertIn('Mode exist', gate)
        self.assertIn('Path "/proc/asound/card${CardNumber}/pcm1c"', gate)

    def test_the_headset_needs_the_kernel_headset_mic_jack_control(self):
        text = PROFILE.read_text()
        # Only a kernel that adds "Headset Mic Jack" (on for a headset, off for
        # plain headphones) gets the Headset source.
        gate = text.split('If.headset_mic_jack', 1)[1].split('SectionDevice', 1)[0]
        self.assertIn('Type ControlExists', gate)
        # "Headset Mic Jack" is a card control (iface=CARD); without iface=CARD,
        # ControlExists looks for a mixer control and never finds it.
        self.assertIn('Control "iface=CARD,name=\'Headset Mic Jack\'"', gate)
        self.assertNotIn('Control "name=\'Headset Mic Jack\'"', gate)

    def test_the_playback_devices_are_unchanged(self):
        text = PROFILE.read_text()
        self.assertIn('PlaybackPCM "hw:${CardId},0"', device(text, 'Speaker'))
        headphones = device(text, 'Headphones')
        self.assertIn('PlaybackPCM "hw:${CardId},1"', headphones)
        self.assertIn('JackControl "cs42l83.0-0048-jack Jack"', headphones)
        self.assertNotIn('Capture', device(text, 'Speaker') + headphones)


if __name__ == '__main__':
    unittest.main()
