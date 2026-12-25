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
            described = tomllib.loads(descriptor.read_text())
            # Recipes read Apple's IPSWs: other makers' boards have none yet.
            if 'kernel' not in described or described['device'].get('maker', 'apple') != 'apple':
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

    def test_iphone_8_extracts_smartio_and_its_own_callan_firmware(self):
        for board in ('d20', 'd201'):
            with self.subTest(board=board):
                recipe = json.loads((ROOT / 'devices' / board / 'firmware.json').read_text())
                sio, = [out for out in recipe['outputs']
                        if out['destination'] == 'lib/firmware/apple/t8015-smartio.bin']
                self.assertEqual(sio['steps'], [{
                    'step': 'section-from-kernelcache@1', 'input': 'kernelcache',
                    'bundle': 'com.apple.driver.AppleT8015SmartIO',
                    'segment': '__DATA', 'section': '__firmware',
                }])
                name = f'{board.upper()}_CallanFirmware.im4p'
                self.assertEqual(recipe['inputs'][name]['ipsw']['zip'], f'Firmware/{name}')
                clp, = [out for out in recipe['outputs']
                        if out['destination'] == 'lib/firmware/apple/cs42l75-clp.bin']
                self.assertEqual(clp['steps'], [
                    {'step': 'im4p-payload@1', 'input': name},
                    {'step': 'cs42l75-clp@1'},
                ])

    def test_a7_reuses_the_gpu_kernelcache_for_vxd393(self):
        images = set()
        for path in RECIPES:
            board = tomllib.loads(path.with_name('device.toml').read_text())
            if board['match']['dfu']['chip'] != 0x8960:
                continue
            with self.subTest(board=path.parent.name):
                recipe = json.loads(path.read_text())
                decoder, = [output for output in recipe['outputs']
                            if output['destination'] == 'lib/firmware/apple/vxd-fsa.bin']
                step, = decoder['steps']
                self.assertEqual(step['step'], 'vxd393-firmware-from-kernelcache@1')
                gpu, = [s for output in recipe['outputs'] for s in output['steps']
                        if s['step'] == 'agx-g3-ldr-from-kernelcache@1']
                self.assertEqual(step['input'], gpu['input'])
                images.add((recipe['inputs'][step['input']]['sha256'], decoder['sha256']))
        self.assertEqual(len(images), 1)

    def test_a8_reuses_the_gpu_kernelcache_for_vxd393(self):
        digests = set()
        for path in RECIPES:
            board = tomllib.loads(path.with_name('device.toml').read_text())
            if board['match']['dfu']['chip'] != 0x7000:
                continue
            with self.subTest(board=path.parent.name):
                recipe = json.loads(path.read_text())
                decoder, = [output for output in recipe['outputs']
                            if output['destination'] == 'lib/firmware/apple/vxd-fsa.bin']
                step, = decoder['steps']
                self.assertEqual(step['step'], 'vxd393-firmware-from-kernelcache@1')
                gpu, = [s for output in recipe['outputs'] for s in output['steps']
                        if s['step'] == 'agx-g4p-ldr-from-kernelcache@1']
                self.assertEqual(step['input'], gpu['input'])
                digests.add(decoder['sha256'])
        self.assertEqual(len(digests), 1)

    def test_t7001_extracts_aveh7_encoder_firmware(self):
        boards = []
        for path in RECIPES:
            board = tomllib.loads(path.with_name('device.toml').read_text())
            if board['match']['dfu']['chip'] != 0x7001:
                continue
            boards.append(path.parent.name)
            with self.subTest(board=path.parent.name):
                recipe = json.loads(path.read_text())
                encoder, = [output for output in recipe['outputs']
                            if output['destination'] == 'lib/firmware/apple/ave-t7001.bin']
                self.assertEqual(
                    encoder['sha256'],
                    '7d95ed9528efaa408e28e3374b52338f121045c0bdf80133256fedf224376212',
                )
                self.assertEqual(encoder['steps'], [{
                    'step': 'aveh7-firmware-from-kernelcache@1',
                    'input': 'kernelcache',
                }])
                self.assertIn('kernelcache', recipe['inputs'])
        self.assertTrue(boards)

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

    def test_the_iphone_se_copies_its_own_modem_files_where_its_loader_reads_them(self):
        # cellular-mav10 --fw-dir reads these names (its mav10_load_from_dir); the files are the
        # phone's own, so the unit section copies them at install time and nothing pins them.
        names = {'bbticket.der', 'efs1.bin', 'bbcl.mbn', 'bbpv.mbn', 'sbl1.mbn', 'tz.mbn', 'rpm.mbn', 'acdb.mbn',
                 'mba.mbn', 'qdsp6sw.mbn', 'dsp3.mbn', 'apps.mbn', 'bbcfg.mbn'}
        sections = []
        for board in ('n69u', 'n69'):
            with self.subTest(board=board):
                recipe = json.loads((ROOT / 'devices' / board / 'firmware.json').read_text())
                unit = recipe['unit']
                sections.append(unit)
                dests = [output['destination'] for output in unit['outputs']]
                self.assertEqual({d.removeprefix('lib/firmware/apple/mav10/') for d in dests}, names)
                self.assertTrue(all(d.startswith('lib/firmware/apple/mav10/') for d in dests))
                self.assertFalse(any('sha256' in output or 'pending' in output for output in unit['outputs']))
                self.assertFalse(set(dests) & {output['destination'] for output in recipe['outputs']})
                self.assertTrue(all(input_['volume'] in ('Preboot', 'Baseband Data', 'Hardware')
                                    for input_ in unit['inputs'].values()))
        self.assertEqual(sections[0], sections[1])

    def test_the_intel_iphones_copy_their_own_modem_files_where_the_service_reads_them(self):
        # cellular-intel reads these names (its native/src/firmware.rs): the XMM7480's ticket and the images
        # signed for it, its NVM and the factory's calibration. The default settings are Apple's, the same on
        # every phone of a board, so they are pinned like any other firmware.
        names = {'bbticket.der', 'psi_ram.bin', 'ebl.bin', 'SYS_SW.elf', '2GFW.elf', '3GFW.elf', 'TDSFW.elf',
                 'LTEFW.elf', 'RFFW.elf', 'AudioFW.elf', 'Debug_info.elf', 'bbcfg.bin', 'static.nvm', 'dynamic.nvm',
                 'bbcl', 'bbpc', 'prov.der'}
        sections = []
        for board, overrides in (('d201', 'overrides_D201_D211'), ('d211', 'overrides_D201_D211'),
                                 ('d221', 'overrides_D221')):
            with self.subTest(board=board):
                recipe = json.loads((ROOT / 'devices' / board / 'firmware.json').read_text())
                unit = recipe['unit']
                sections.append(unit)
                dests = [output['destination'] for output in unit['outputs']
                         if output['destination'].startswith('lib/firmware/apple/ice17/')]
                self.assertEqual(sorted(dests), sorted('lib/firmware/apple/ice17/' + name for name in names))
                settings = {output['destination'].removeprefix('lib/firmware/apple/ice17-default/')
                            for output in recipe['outputs'] if '/ice17-default/' in output['destination']}
                self.assertEqual(settings, {'global_setting_B.gri', overrides + '.der.pri', 'signatures/common.plist',
                                            f'signatures/{overrides}.plist'})
        self.assertEqual(sections[0], sections[1])
        self.assertEqual(sections[1], sections[2])

    def test_the_a11_iphones_copy_their_light_sensors_calibration_where_the_driver_reads_it(self):
        # apple_aop_als loads apple/aop-als-cal.bin; its bytes are the phone's own, so nothing pins them.
        for board in ('d20', 'd201', 'd21', 'd211', 'd22', 'd221'):
            with self.subTest(board=board):
                recipe = json.loads((ROOT / 'devices' / board / 'firmware.json').read_text())
                dest = 'lib/firmware/apple/aop-als-cal.bin'
                output, = [o for o in recipe['unit']['outputs'] if o['destination'] == dest]
                self.assertEqual([step['step'] for step in output['steps']],
                                 ['img4-payload@1', 'aop-als-calibration@1'])
                self.assertEqual(recipe['unit']['inputs'][output['steps'][0]['input']]['volume'], 'Hardware')
                self.assertNotIn(dest, {o['destination'] for o in recipe['outputs']})

    def test_the_6s_and_6s_plus_copy_their_own_modem_files_where_the_loader_reads_them(self):
        # cellular-mav10 --fw-dir reads these names (its mav10_load_from_dir); a fused Mav13
        # needs the phone's own SBL1, ticket, EFS and calibration, so no restore image has them.
        names = {'bbticket.der', 'efs1.bin', 'sbl1.mbn', 'tz.mbn', 'rpm.mbn', 'acdb.mbn',
                 'mba.mbn', 'qdsp6sw.mbn', 'dsp3.mbn'}
        sections = []
        for board in ('n66', 'n66m', 'n71'):
            with self.subTest(board=board):
                recipe = json.loads((ROOT / 'devices' / board / 'firmware.json').read_text())
                unit = recipe['unit']
                sections.append(unit)
                self.assertFalse(any(output['destination'].startswith('lib/firmware/apple/mav13/')
                                     for output in recipe['outputs']))
                dests = [output['destination'] for output in unit['outputs']]
                self.assertEqual({d.removeprefix('lib/firmware/apple/mav13/') for d in dests}, names)
                self.assertTrue(all(d.startswith('lib/firmware/apple/mav13/') for d in dests))
                self.assertFalse(any(d.endswith(('bbcl.mbn', 'bbpv.mbn')) for d in dests))
                self.assertFalse(any('bbcl' in key or 'bbpv' in key for key in unit['inputs']))
                self.assertFalse(any('sha256' in output or 'pending' in output for output in unit['outputs']))
                self.assertTrue(all(input_['volume'] in ('Preboot', 'Baseband Data')
                                    for input_ in unit['inputs'].values()))
        self.assertEqual(sections[0], sections[1])
        self.assertEqual(sections[1], sections[2])

        # N71m's cellular was tested (2026-12-06) with the stock sbl1.mbn from
        # the restore image, so keep that output and leave its recipe unchanged.
        n71m = json.loads((ROOT / 'devices' / 'n71m' / 'firmware.json').read_text())
        self.assertNotIn('unit', n71m)
        stock, = [output for output in n71m['outputs']
                  if output['destination'] == 'lib/firmware/apple/mav13/sbl1.mbn']
        self.assertEqual(stock['sha256'], '0f301222f2e863b3cb367d3431a63404c112174890baecb85c18dc0075d9fe35')
        self.assertEqual(stock['steps'], [{
            'step': 'zip-member@1', 'input': 'Mav13.bbfw', 'member': 'sbl1.mbn',
        }])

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
