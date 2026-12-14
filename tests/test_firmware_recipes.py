"""Every described board's firmware recipe keeps the format its consumers rely on.

Distributions read these recipes (their audits list every board's outputs),
so a recipe outside the schema breaks them without failing anything else here.
"""
import json
from pathlib import Path
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
RECIPES = sorted(ROOT.glob('devices/*/firmware.json'))


class FirmwareRecipes(unittest.TestCase):
    def test_every_board_orchard_builds_for_has_a_recipe(self):
        for descriptor in sorted(ROOT.glob('devices/*/device.toml')):
            if '[kernel]' not in descriptor.read_text():
                continue
            with self.subTest(board=descriptor.parent.name):
                self.assertTrue((descriptor.parent / 'firmware.json').is_file())

    def test_every_recipe_has_the_fields_consumers_read(self):
        for path in RECIPES:
            with self.subTest(board=path.parent.name):
                recipe = json.loads(path.read_text())
                self.assertEqual(recipe.get('schema'), 2)
                self.assertIsInstance(recipe.get('inputs'), dict)
                self.assertIsInstance(recipe.get('outputs'), list)
                for output in recipe['outputs']:
                    self.assertTrue(output['destination'].startswith('lib/firmware/'))

    def test_a11_extracts_the_same_decoder_section_alongside_the_encoder(self):
        sections = set()
        for path in RECIPES:
            board = tomllib.loads(path.with_name('device.toml').read_text())
            if board['match']['dfu']['chip'] != 0x8015:
                continue
            with self.subTest(board=path.parent.name):
                recipe = json.loads(path.read_text())
                files = {output['destination']: output for output in recipe['outputs']}
                decoder = files['lib/firmware/apple/avd-t8015.bin']
                encoder = files['lib/firmware/apple/ave-t8015.bin']
                self.assertNotEqual(decoder['sha256'], encoder['sha256'])
                sections.add(decoder['sha256'])
                step, = decoder['steps']
                self.assertEqual(step['step'], 'section-from-kernelcache@1')
                self.assertEqual((step['bundle'], step['segment'], step['section']),
                                 ('com.apple.driver.AppleAVD', '__TEXT', '__const'))
                source = recipe['inputs'][step['input']]
                self.assertIn('kernelcache', source['ipsw'])
                if 'restore' in source['ipsw']:
                    self.assertIn('sha256', source)
        self.assertEqual(len(sections), 1)

    def test_every_recipe_matches_the_schema(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest('jsonschema is an optional development dependency')
        schema = json.loads((ROOT / 'schemas/v1/firmware.schema.json').read_text())
        for path in RECIPES:
            with self.subTest(board=path.parent.name):
                jsonschema.validate(json.loads(path.read_text()), schema, cls=jsonschema.Draft202012Validator)


if __name__ == '__main__':
    unittest.main()
