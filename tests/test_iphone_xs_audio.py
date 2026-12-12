"""The iPhone XS and XS Max sound cards use the iPhone XR's UCM profile."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
UCM = ROOT / 'system/defaults/usr/share/alsa/ucm2'
CARDS = UCM / 'conf.d/t8020-speakers'
PROFILE = 'Orchard/iphone-xr/HiFi.conf'


class IphoneXsAudio(unittest.TestCase):
    def test_each_xs_card_points_at_the_xr_profile(self):
        # alsa-lib looks the file up by the card's long name, the model in
        # t8020-d321.dts, t8020-d331.dts and t8020-d331p.dts.
        for card in ('iPhone XS Speakers', 'iPhone XS Max Speakers'):
            with self.subTest(card=card):
                text = (CARDS / f'{card}.conf').read_text()
                self.assertIn('Syntax 7', text)
                self.assertIn('SectionUseCase."HiFi"', text)
                self.assertIn(f'File "/{PROFILE}"', text)

    def test_the_xr_profile_offers_speaker_and_mic(self):
        text = (UCM / PROFILE).read_text()
        self.assertIn('SectionDevice."Speaker"', text)
        self.assertIn('SectionDevice."Mic"', text)


if __name__ == '__main__':
    unittest.main()
