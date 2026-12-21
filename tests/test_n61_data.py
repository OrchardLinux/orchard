"""N61 identity, private touch firmware and descriptor contracts."""
import importlib.util
import json
from pathlib import Path
import re
import unittest

import kernel_source
from orchard import hardware as data

HARDWARE = Path(__file__).resolve().parents[1]


class N61Data(unittest.TestCase):
    def setUp(self):
        self.device = data.device('n61')

    def test_board_identity_and_platform(self):
        self.assertIn('n61', data.profiles())
        self.assertEqual(self.device['device']['apple_products'], ['iPhone7,2'])
        self.assertEqual(self.device['device']['dt_compatible'], ['apple,n61'])
        self.assertEqual(self.device['match']['dfu'], {'chip': 0x7000, 'board': 0x06})
        self.assertEqual(self.device['kernel'], {'platform': 'apple-4k', 'dtb': 't7000-n61'})
        self.assertEqual(self.device['boot'], {'methods': ['checkm8-pongo']})


    def test_touch_recipe_selects_the_pinned_n61_gen1_profile(self):
        path = data.firmware_path('n61')
        self.assertEqual(path, HARDWARE / 'devices/n61/firmware.json')
        recipe = json.loads(path.read_text())
        self.assertEqual((recipe['schema'], recipe['device']), (2, 'iPhone7,2'))
        output, = [o for o in recipe['outputs'] if o['destination'] == 'lib/firmware/apple/n61-fwstart.z2fw']
        self.assertEqual(output['sha256'], '51d2ef7b25c1d7e323fa703b531223312cb76f7183fbeb425f921dd6e5509294')
        self.assertEqual(output['steps'], [{'step': 'z2fw-from-mtprops@3', 'input': 'N61.mtprops',
            'profile': 'C1F59,1', 'packet': 'Z2', 'touch_maximum': 1024, 'prox_maximum': 128,
            'fll_mval': 6099, 'ref_clk_div': 2, 'clk32_clock_enable': 1}])


class DescriptorSchema(unittest.TestCase):
    def setUp(self):
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            self.skipTest('jsonschema is not a hardware dependency; the CLI validates descriptors')
        schema = json.loads((HARDWARE / 'schemas/v1/device.schema.json').read_text())
        Draft202012Validator.check_schema(schema)
        self.validator = Draft202012Validator(schema)

    def test_all_packaged_descriptors_validate(self):
        for profile in data.profiles():
            with self.subTest(profile=profile):
                self.validator.validate(data.device(profile))

    def test_firmware_is_required_for_every_board_with_a_kernel(self):
        for profile in data.profiles():
            candidate = data.device(profile)
            if 'kernel' not in candidate or candidate['device'].get('maker', 'apple') != 'apple':
                continue
            with self.subTest(profile=profile):
                del candidate['firmware']
                self.assertFalse(self.validator.is_valid(candidate))

    def test_firmware_declaration_still_requires_a_recipe(self):
        candidate = data.device('n61')
        candidate['firmware'] = {}
        self.assertFalse(self.validator.is_valid(candidate))
        candidate['firmware'] = {'recipe': ''}
        self.assertFalse(self.validator.is_valid(candidate))
        candidate['firmware'] = None
        self.assertFalse(self.validator.is_valid(candidate))
        candidate = data.device('j71b')
        del candidate['firmware']
        self.assertFalse(self.validator.is_valid(candidate))


class Apple4kKernelConfig(unittest.TestCase):
    # The defconfigs: options at their default (4 KiB pages, NAND off) have no line.
    def test_a8_granule_and_existing_platform_stay_distinct(self):
        small, large = kernel_source.defconfig('apple-4k'), kernel_source.defconfig('apple-16k')
        self.assertIn('CONFIG_ARM64_16K_PAGES=y', large)
        self.assertFalse([line for line in small if re.fullmatch(r'CONFIG_ARM64_\w+_PAGES=y', line)])

    def test_ram_console_drivers_are_built_in(self):
        settings = kernel_source.defconfig('apple-4k')
        for name in ('CONFIG_PHY_APPLE_AUSB', 'CONFIG_USB_DWC2', 'CONFIG_USB_GADGET', 'CONFIG_USB_CONFIGFS',
                     'CONFIG_USB_CONFIGFS_ACM', 'CONFIG_DRM_SIMPLEDRM'):
            with self.subTest(option=name):
                self.assertIn(name + '=y', settings)
        for name in ('CONFIG_MTD_RAW_NAND', 'CONFIG_USB_CONFIGFS_MASS_STORAGE'):
            self.assertFalse({name + '=y', name + '=m'} & set(settings), name)
        self.assertIn('CONFIG_USB_G_MULTI=m', settings)
        self.assertIn('CONFIG_USB_G_MULTI=m', kernel_source.defconfig('apple-16k'))

    def test_the_board_is_on_the_4k_platform(self):
        spec = importlib.util.spec_from_file_location('n61_kernel_series', HARDWARE / 'kernel/series.py')
        series = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(series)
        self.assertEqual(series.resolve('n61'), ('apple-4k', 't7000-n61'))
        self.assertEqual(series.platform('apple-4k')['upstream'], series.platform('apple-16k')['upstream'])


if __name__ == '__main__':
    unittest.main()
