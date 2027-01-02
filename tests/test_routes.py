"""routes.toml: every route names chips the catalog has and well-formed iOS ranges."""
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def version(text):
    return tuple(int(part) for part in text.split('.'))


class Routes(unittest.TestCase):
    def setUp(self):
        self.routes = tomllib.loads((ROOT / 'routes.toml').read_text())
        self.chips = {tomllib.loads(path.read_text())['soc'] for path in (ROOT / 'chips').glob('*.toml')}

    def test_kinds(self):
        self.assertEqual(self.routes['schema'], 1)
        self.assertEqual(set(self.routes) - {'schema'}, {'boot', 'access'})

    def test_every_route_fits_known_chips_and_cites_a_source(self):
        for kind in ('boot', 'access'):
            for name, route in self.routes[kind].items():
                with self.subTest(kind=kind, route=name):
                    self.assertTrue(route['source'])
                    self.assertTrue(route['fits'])
                    for fit in route['fits']:
                        self.assertTrue(fit['chips'])
                        self.assertLessEqual(set(fit['chips']), self.chips)
                        for first, last in fit.get('ios', []):
                            self.assertTrue(first)
                            if last:
                                self.assertLessEqual(version(first), version(last))

    def test_boot_routes_say_where_they_end(self):
        for name, route in self.routes['boot'].items():
            # zimage: the platform's own loader starts the kernel as it is
            # (mediatek-brom, platforms/generic-armv7.toml).
            self.assertIn(route['ends'], ('m1n1', 'zimage'), name)

    def test_ibss_is_the_first_boot_route_wherever_it_fits(self):
        # The default way in on every chip the ibss route reaches (A5 to A13);
        # palera1n and checkra1n stay behind it as alternatives.
        reached = {chip for fit in self.routes['boot']['ibss']['fits'] for chip in fit['chips']}
        self.assertLessEqual({'s5l8960x', 's8000', 't8010', 't8015'}, reached)
        for soc in sorted(reached):
            with self.subTest(chip=soc):
                fitting = [name for name, route in self.routes['boot'].items()
                           if not route.get('named') and any(soc in fit['chips'] for fit in route['fits'])]
                self.assertEqual(fitting[0], 'ibss')

    def test_every_32_bit_chip_boots_into_m1n1_first(self):
        # One boot chain for every board: the ibss route into the 32-bit m1n1
        # is the first route of every ARMv7 chip, and every board on one lists
        # its method first.
        chips = [tomllib.loads(path.read_text()) for path in (ROOT / 'chips').glob('*.toml')]
        # Apple's 32-bit chips (those with an Apple image format); a MediaTek
        # chip's boot ROM has a route of its own (mediatek-brom).
        arm = {chip['cpid']: chip['soc'] for chip in chips if chip['architecture'] == 'arm' and chip.get('image_format')}
        self.assertTrue(arm)
        for soc in sorted(arm.values()):
            with self.subTest(chip=soc):
                fitting = [name for name, route in self.routes['boot'].items()
                           if not route.get('named') and any(soc in fit['chips'] for fit in route['fits'])]
                self.assertEqual(fitting[:1], ['ibss'])
        for path in sorted((ROOT / 'devices').glob('*/device.toml')):
            device = tomllib.loads(path.read_text())
            if device['match']['dfu']['chip'] in arm:
                with self.subTest(board=path.parent.name):
                    self.assertEqual(device['boot']['methods'][0], 'ibss-m1n1')

    def test_the_ramdisk_route_is_the_first_access_route_of_a5_to_a10x(self):
        # The default there: it comes before every route that starts iOS and is not
        # marked `named`. The A11 is not among its chips: there it works only with no
        # passcode set since the last restore, so the tools offer it by name alone.
        self.assertEqual(list(self.routes['access'])[0], 'ramdisk')
        ramdisk = self.routes['access']['ramdisk']
        self.assertEqual([name for name, route in self.routes['access'].items() if route.get('named')], [])
        self.assertEqual(ramdisk['fits'], [
            {'chips': ['s5l8960x', 't7000', 't7001', 's8000', 's8001', 's8003',
                       't8010', 't8011'], 'ios': [['12.0', '']]},
            {'chips': ['s5l8940x', 's5l8942x', 's5l8945x', 's5l8947x', 's5l8950x', 's5l8955x'],
             'ios': [['1.0', '10.2.1']]}])

    def test_named_is_a_boolean_where_given(self):
        for kind in ('boot', 'access'):
            for name, route in self.routes[kind].items():
                for row in (route, *route['fits']):
                    self.assertIsInstance(row.get('named', False), bool, f'{kind}.{name}')

    def test_access_routes_need_an_ios_version(self):
        for name, route in self.routes['access'].items():
            self.assertTrue(all(fit.get('ios') for fit in route['fits']), name)


if __name__ == '__main__':
    unittest.main()
