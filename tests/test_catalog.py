"""The catalog stays consistent: boards, chips, methods, boot recipes and the matrix."""
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import re
import struct
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
DESCRIPTORS = sorted(ROOT.glob('devices/*/device.toml'))
CHIPS = {chip['cpid']: chip for chip in (tomllib.loads(path.read_text()) for path in (ROOT / 'chips').glob('*.toml'))}
METHODS = tomllib.loads((ROOT / 'methods.toml').read_text())
# Every iPhone, iPod touch and iPad on palera1n's device list (https://palera.in).
# Not device data: USB sysfs paths, CLI subcommands and per-unit private state.
ALLOWED_MENTION = re.compile(r"sys/bus/usb/devices|add_parser\('devices'|action == 'devices'|private/devices|description")
PALERA1N = '''n71 n71m n66 n66m n69 n69u d10 d101 d11 d111 d20 d201 d21 d211 d22 d221
              j96 j97 j71s j71t j72s j72t j71b j72b j171 j172 j127 j128 j98a j99a
              j207 j208 j120 j121 j81 j82 n112'''


def tool():
    loader = importlib.machinery.SourceFileLoader('catalog_generate', str(ROOT / 'tools/catalog/generate'))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class Catalog(unittest.TestCase):
    def test_every_board_is_on_a_known_chip(self):
        for path in DESCRIPTORS:
            with self.subTest(board=path.parent.name):
                self.assertIn(tomllib.loads(path.read_text())['match']['dfu']['chip'], CHIPS)

    def test_a_board_uses_its_chips_platform(self):
        for path in DESCRIPTORS:
            described = tomllib.loads(path.read_text())
            if 'kernel' in described:
                with self.subTest(board=path.parent.name):
                    self.assertEqual(described['kernel']['platform'],
                                     CHIPS[described['match']['dfu']['chip']].get('platform'))

    def test_a_chip_name_is_another_name_of_the_same_chip(self):
        """chip_name is only for a chip Apple sells under two names: same generation, not the chip's own name."""
        for path in DESCRIPTORS:
            described = tomllib.loads(path.read_text())
            if 'chip_name' in described['device']:
                with self.subTest(board=path.parent.name):
                    chip = CHIPS[described['match']['dfu']['chip']]
                    self.assertNotEqual(described['device']['chip_name'], chip['name'])
                    generation = re.match(r'A\d+', chip['name'])[0]
                    self.assertRegex(described['device']['chip_name'], rf'^{generation}[A-Z]$')

    def test_the_a12z_ipad_pros_say_a12z(self):
        for board in ('j417', 'j418', 'j420', 'j421'):
            with self.subTest(board=board):
                described = tomllib.loads((ROOT / 'devices' / board / 'device.toml').read_text())
                self.assertEqual(described['device']['chip_name'], 'A12Z')

    def test_a_chip_names_a_platform_that_exists(self):
        for chip in CHIPS.values():
            if 'platform' in chip:
                with self.subTest(chip=chip['soc']):
                    self.assertTrue((ROOT / 'platforms' / f'{chip["platform"]}.toml').is_file())

    def test_the_file_name_is_the_soc(self):
        for path in (ROOT / 'chips').glob('*.toml'):
            with self.subTest(chip=path.stem):
                self.assertEqual(tomllib.loads(path.read_text())['soc'], path.stem)

    def test_a_board_lists_only_known_methods(self):
        for path in DESCRIPTORS:
            with self.subTest(board=path.parent.name):
                for method in tomllib.loads(path.read_text()).get('boot', {}).get('methods', []):
                    self.assertIn(method, METHODS)

    def test_a_method_that_needs_boot_json_has_one(self):
        for path in DESCRIPTORS:
            for method in tomllib.loads(path.read_text()).get('boot', {}).get('methods', []):
                if METHODS[method]['boot_json']:
                    with self.subTest(board=path.parent.name, method=method):
                        recipe = json.loads((path.parent / 'boot.json').read_text())
                        self.assertIn(method, recipe['methods'])

    def test_a_boot_recipe_belongs_to_its_board(self):
        for path in sorted(ROOT.glob('devices/*/boot.json')):
            with self.subTest(board=path.parent.name):
                recipe = json.loads(path.read_text())
                described = tomllib.loads((path.parent / 'device.toml').read_text())
                self.assertIn(recipe['device'], described['device']['apple_products'])
                builds = {entry['ipsw']['build'] for entry in recipe['firmware']}
                for method, data in recipe['methods'].items():
                    self.assertIn(method, METHODS)
                    if 'build' in data:
                        self.assertIn(data['build'], builds)

    def test_public_keys_name_exact_members_and_have_public_sources(self):
        for path in sorted(ROOT.glob('devices/*/boot.json')):
            for firmware in json.loads(path.read_text())['firmware']:
                members = {i['ipsw']['zip'] for i in firmware['inputs'].values()}
                for member, key in firmware.get('keys', {}).items():
                    with self.subTest(board=path.parent.name, member=member):
                        self.assertIn(member, members)
                        self.assertIn(key['kind'], ('img3', 'im4p'))
                        self.assertEqual(len(bytes.fromhex(key['iv'])), 16)
                        self.assertIn(len(bytes.fromhex(key['key'])), (16, 24, 32))
                        self.assertTrue(key['source'].strip())

    def test_what_iboot_loads_names_inputs_that_are_not_boot_images(self):
        for path in sorted(ROOT.glob('devices/*/boot.json')):
            for firmware in json.loads(path.read_text())['firmware']:
                loaded = firmware.get('loaded_by_iboot', [])
                with self.subTest(board=path.parent.name, build=firmware['ipsw']['build']):
                    self.assertEqual(len(loaded), len(set(loaded)))
                    for name in loaded:
                        self.assertIn(name, firmware['inputs'])
                        self.assertNotIn(name, ('BuildManifest.plist', 'iBSS', 'iBEC', 'DeviceTree'))
                        self.assertRegex(name, r'^[A-Za-z0-9_-]+$')

    def test_generation_keeps_what_iboot_loads(self):
        generate = tool()
        existing = {'firmware': [{'ipsw': {'build': 'A'}, 'loaded_by_iboot': ['SIO']},
                                 {'ipsw': {'build': 'B'}}]}
        self.assertEqual(generate.loaded_by_iboot(existing, 'A'), ['SIO'])
        self.assertEqual(generate.loaded_by_iboot(existing, 'B'), [])
        # A new default build keeps what people listed for the old one.
        self.assertEqual(generate.loaded_by_iboot(existing, 'C'), ['SIO'])
        self.assertEqual(generate.loaded_by_iboot({}, 'A'), [])
        identity = {'Manifest': {'SIO': {'Info': {'Path': 'Firmware/sio.im4p', 'IsLoadedByiBoot': True}},
                                 'iBSS': {'Info': {'Path': 'Firmware/ibss.im4p'}}}}
        generate.check_loaded_by_iboot(identity, ['SIO'], {'SIO': {}})
        with self.assertRaisesRegex(ValueError, 'does not have iBoot load iBSS'):
            generate.check_loaded_by_iboot(identity, ['iBSS'], {'iBSS': {}})
        with self.assertRaisesRegex(ValueError, 'SIO is not in the archive'):
            generate.check_loaded_by_iboot(identity, ['SIO'], {})

    def test_generation_keeps_inputs_pinned_to_another_restore_image(self):
        generate = tool()
        gfx = {'ipsw': {'zip': 'Firmware/agx/armfw_g11p.im4p',
                        'restore': {'version': '17.1.1', 'build': '21B91', 'url': 'https://x',
                                    'bytes': 1, 'sha256': '00' * 32}},
               'sha256': '11' * 32}
        existing = {'firmware': [{'ipsw': {'build': 'A'},
                                  'inputs': {'SIO': {'ipsw': {'zip': 'Firmware/sio.im4p'}, 'sha256': '22' * 32},
                                             'GFX': gfx}}]}
        self.assertEqual(generate.restore_inputs(existing, 'A'), {'GFX': gfx})
        self.assertEqual(generate.restore_inputs(existing, 'B'), {})
        self.assertEqual(generate.restore_inputs({}, 'A'), {})

    def test_generation_keeps_public_keys_only_for_the_same_firmware(self):
        generate = tool()
        keys = {'Firmware/ibss': {'kind': 'im4p', 'iv': '00' * 16, 'key': '01' * 32, 'source': 'a test'}}
        previous = {'ipsw': {'sha256': 'abc'}, 'keys': keys}
        current = {'ipsw': {'sha256': 'abc'}, 'inputs': {'iBSS': {'ipsw': {'zip': 'Firmware/ibss'}}}}
        self.assertEqual(generate.public_keys(previous, current), keys)
        self.assertEqual(generate.public_keys({}, current), {})
        with self.assertRaisesRegex(ValueError, 'firmware changed'):
            generate.public_keys(previous, dict(current, ipsw={'sha256': 'other'}))
        with self.assertRaisesRegex(ValueError, 'no longer an input'):
            generate.public_keys(previous, dict(current, inputs={}))

    def test_files_validate_against_their_schemas(self):
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            self.skipTest('jsonschema is an optional development dependency')
        chip = Draft202012Validator(json.loads((ROOT / 'schemas/v1/chip.schema.json').read_text()))
        recipe = Draft202012Validator(json.loads((ROOT / 'schemas/v1/boot-recipe.schema.json').read_text()))
        for value in CHIPS.values():
            chip.validate(value)
        for path in sorted(ROOT.glob('devices/*/boot.json')):
            with self.subTest(board=path.parent.name):
                recipe.validate(json.loads(path.read_text()))
        device = Draft202012Validator(json.loads((ROOT / 'schemas/v1/device.schema.json').read_text()))
        for path in DESCRIPTORS:
            with self.subTest(board=path.parent.name):
                device.validate(tomllib.loads(path.read_text()))
        screen = Draft202012Validator(json.loads((ROOT / 'schemas/v1/screen.schema.json').read_text()))
        for path in sorted(ROOT.glob('devices/*/screen.json')):
            with self.subTest(board=path.parent.name):
                screen.validate(json.loads(path.read_text()))

    # The scale each panel was tested at on the devices: Omarchy A's table, omarchy-panel-scale at
    # OrchardLinux/omarchy-a@5b736898085f (before omarchy-a#484), by the panel's pixels upright.
    TESTED_SCALES = {
        '768x1024': 1,
        '1536x2048': 2, '1620x2160': 2, '1668x2224': 2, '1668x2388': 2, '2048x2732': 2, '1640x2360': 2,
        '1488x2266': 2, '1668x2420': 2, '2064x2752': 2,
        '640x960': 2, '640x1136': 2, '750x1334': 2, '828x1792': 2,
        '1080x1920': 2.5,
        '1125x2436': 3, '1242x2688': 3, '1080x2340': 3, '1170x2532': 3, '1284x2778': 3, '1179x2556': 3,
        '1290x2796': 3, '1206x2622': 3, '1320x2868': 3,
    }

    def test_every_board_with_a_display_has_its_screen(self):
        # Without screen.json a board gets no scale anywhere (console font, desktop scale). A
        # board without a panel of its own (an Apple TV, a Fire TV Stick) has no backlight.
        for board in sorted(path.name for path in (ROOT / 'devices').iterdir() if path.is_dir()):
            with self.subTest(board=board):
                features = tomllib.loads((ROOT / 'devices' / board / 'device.toml').read_text()).get('features', {})
                panel = features.get('backlight') != 'none'
                self.assertEqual((ROOT / 'devices' / board / 'screen.json').is_file(), panel)

    def test_every_booting_boards_screen_reaches_the_platform_layer(self):
        # The platform layer files a screen under the board's dt_compatible: a board with a
        # kernel and no compatible would boot without its scale. Boards without a [kernel]
        # table (the 2018 iPad Pros, iPad 2 variants, ...) have no device tree in orchard's
        # kernel yet, so nothing boots that could read their entry.
        for path in sorted(ROOT.glob('devices/*/screen.json')):
            described = tomllib.loads((path.parent / 'device.toml').read_text())
            if 'kernel' not in described:
                continue
            with self.subTest(board=path.parent.name):
                self.assertTrue(described['device'].get('dt_compatible'))

    def test_a_panel_tested_on_devices_keeps_its_tested_scale(self):
        covered = 0
        for path in sorted(ROOT.glob('devices/*/screen.json')):
            screen = json.loads(path.read_text())
            if 'width' not in screen:
                self.assertNotIn('table', screen['source']['scale'], path.parent.name)
                continue
            tested = self.TESTED_SCALES.get('x'.join(map(str, sorted((screen['width'], screen['height'])))))
            with self.subTest(board=path.parent.name):
                if tested is None:
                    self.assertNotIn('table', screen['source']['scale'])
                    continue
                covered += 1
                self.assertEqual(screen['scale'], tested)
                self.assertIn('panel table', screen['source']['scale'])
        self.assertGreaterEqual(covered, 70)
        # The Plus phones: tested at 2.5, Apple's artwork at 3, the real ratio 2.6087.
        plus = json.loads((ROOT / 'devices/d21/screen.json').read_text())
        self.assertEqual((plus['scale'], plus['artwork_scale'], plus['pixels_per_point']), (2.5, 3, 2.6087))

    def test_the_32_bit_screens_take_their_scale_from_apples_boot_logo(self):
        # The iPad 3's device tree is encrypted: its IPSW's applelogo@2x~ipad gives 2x.
        j2a = json.loads((ROOT / 'devices/j2a/screen.json').read_text())
        self.assertEqual(j2a['scale'], 2)
        self.assertTrue(j2a['source']['artwork'].endswith('applelogo@2x~ipad.s5l8945x.img3'))
        # The iPad 2: applelogo without @2x, a 1x screen.
        self.assertEqual(json.loads((ROOT / 'devices/k93/screen.json').read_text())['scale'], 1)

    def test_a_screen_belongs_to_its_board(self):
        screens = sorted(ROOT.glob('devices/*/screen.json'))
        self.assertIn(ROOT / 'devices/n841/screen.json', screens)
        for path in screens:
            with self.subTest(board=path.parent.name):
                screen = json.loads(path.read_text())
                described = tomllib.loads((path.parent / 'device.toml').read_text())
                if described['device'].get('maker', 'apple') != 'apple':
                    # Another maker's board: one of its model numbers; no IPSW behind it.
                    self.assertIn(screen['device'], described['device']['model_numbers'])
                    continue
                self.assertIn(screen['device'], described['device']['apple_products'])
                boot = json.loads((path.parent / 'boot.json').read_text())
                self.assertIn(screen['source']['ipsw'], [f['ipsw']['build'] for f in boot['firmware']])
                if 'outline' in screen:
                    numbers = [float(n) for n in re.findall(r'-?[0-9.]+', screen['outline'])]
                    xs, ys = numbers[0::2], numbers[1::2]
                    # The outline stays on the panel, and reaches near all four edges.
                    self.assertGreaterEqual(min(xs + ys), -1)
                    self.assertLessEqual(max(xs), screen['width'] + 1)
                    self.assertLessEqual(max(ys), screen['height'] + 1)
                    self.assertLess(min(xs), screen['width'] * 0.05)
                    self.assertGreater(max(ys), screen['height'] * 0.95)

    def test_the_iphone_xr_screen_is_apples(self):
        screen = json.loads((ROOT / 'devices/n841/screen.json').read_text())
        # Its device tree: display-corner-radius 83/2 points; artwork-scale-factor 2.
        self.assertEqual((screen['corner_radius'], screen['scale']), (41.5, 2))
        self.assertEqual((screen['width'], screen['height']), (828, 1792))
        # The notch: 66 pixels deep, its flat bottom from x 249.3 to 578.7.
        self.assertTrue(screen['outline'].startswith('M249.302 66.015 L578.698 66.015 '))

    def test_the_mask_reader_takes_a_clipped_page_fill_as_the_shape(self):
        generate = tool()
        # A 100x200 page: a clip with a curved corner, then the whole page filled through it.
        content = (b'q 0 0 m 100 0 l 100 190 l 100 195 95 200 90 200 c 0 200 l h W* n '
                   b'-10 -10 120 220 re f Q')
        document = (b'%PDF-1.3\n1 0 obj\n<< /Type /Page /MediaBox [0 0 100 200] /Contents 2 0 R >>\nendobj\n'
                    b'2 0 obj\n<< /Length ' + str(len(content)).encode() + b' >>\nstream\n' + content +
                    b'\nendstream\nendobj\n')
        width, height, path = generate.pdf_outline(document)
        self.assertEqual((width, height), (100, 200))
        # y is flipped to point down: the curved corner is at the top right.
        self.assertEqual(path, 'M0 200 L100 200 L100 10 C100 5 95 0 90 0 L0 0 Z')

    def test_the_device_tree_reader_finds_a_node_by_its_path(self):
        generate = tool()

        def node(properties, children=()):
            data = struct.pack('<II', len(properties), len(children))
            for name, value in properties.items():
                data += name.encode().ljust(32, b'\0') + struct.pack('<I', len(value))
                data += value + b'\0' * (-len(value) % 4)
            return data + b''.join(children)
        tree = node({'name': b'device-tree\0'}, [
            node({'name': b'chosen\0'}),
            node({'name': b'product\0', 'display-corner-radius': struct.pack('<II', 83, 2)})])
        product = generate.adt_node(tree, ['device-tree', 'product'])
        self.assertEqual(struct.unpack('<II', product['display-corner-radius']), (83, 2))
        self.assertIsNone(generate.adt_node(tree, ['device-tree', 'arm-io']))

    def test_a_board_states_every_feature(self):
        labels = tomllib.loads((ROOT / 'features.toml').read_text())
        for path in DESCRIPTORS:
            described = tomllib.loads(path.read_text())
            if 'features' in described:
                with self.subTest(board=path.parent.name):
                    stated = set(described['features'])
                    self.assertLessEqual(set(labels) - set(tool().OPTIONAL_FEATURES), stated)
                    self.assertLessEqual(stated, set(labels))

    def test_a_board_with_a_working_feature_names_its_testers(self):
        # "working" is something a person saw on the device: the board says who (support.tested_by),
        # or the device pages and the website show "Nobody yet" beside it.
        for path in DESCRIPTORS:
            described = tomllib.loads(path.read_text())
            if 'working' in described.get('features', {}).values():
                with self.subTest(board=path.parent.name):
                    self.assertTrue(described.get('support', {}).get('tested_by'))

    def test_every_board_names_its_apple_model_numbers(self):
        for path in DESCRIPTORS:
            device = tomllib.loads(path.read_text())['device']
            with self.subTest(board=path.parent.name):
                numbers = device.get('model_numbers', [])
                self.assertTrue(numbers)
                # Apple's A-numbers; other makers' devices carry their own.
                if device.get('maker', 'apple') == 'apple':
                    self.assertTrue(all(re.fullmatch(r'A[0-9]{4}', number) for number in numbers), numbers)

    def test_the_apple_tvs_in_range_are_described(self):
        # Apple TV (3rd generation) and its Rev A (A5), Apple TV HD (A8), Apple TV 4K (1st and
        # 2nd generation, A10X and A12). The A4 Apple TV (2nd generation) and the A15 and later
        # Apple TV 4K are outside chips/.
        found = {tomllib.loads(path.read_text())['device']['apple_products'][0]: path.parent.name
                 for path in DESCRIPTORS if 'AppleTV' in path.read_text()}
        self.assertEqual(found, {'AppleTV3,1': 'j33', 'AppleTV3,2': 'j33i', 'AppleTV5,3': 'j42d',
                                 'AppleTV6,2': 'j105a', 'AppleTV11,1': 'j305'})

    def test_the_ipod_touches_in_range_are_described(self):
        # iPod touch 5 (A5), 6 (A8) and 7 (A10). The 1st to 4th generation (S5L8900, S5L8720,
        # S5L8922 and the A4) are outside chips/.
        found = {tomllib.loads(path.read_text())['device']['apple_products'][0]: path.parent.name
                 for path in DESCRIPTORS if '"iPod' in path.read_text()}
        self.assertEqual(found, {'iPod5,1': 'n78', 'iPod7,1': 'n102', 'iPod9,1': 'n112'})

    def test_the_a9s_name_their_foundry(self):
        self.assertEqual(CHIPS[0x8000]['foundry'], 'Samsung')
        self.assertEqual(CHIPS[0x8003]['foundry'], 'TSMC')

    def test_palera1ns_boards_list_checkm8_pongo(self):
        for board in PALERA1N.split():
            with self.subTest(board=board):
                described = tomllib.loads((ROOT / 'devices' / board / 'device.toml').read_text())
                self.assertIn('checkm8-pongo', described['boot']['methods'])

    def test_the_matrix_is_current(self):
        self.assertEqual(tool().matrix(True), [])


class Boundary(unittest.TestCase):
    def test_only_hardware_py_opens_device_data(self):
        direct = re.compile(r"""['"/](devices|methods\.toml|features\.toml)['"/]""")
        offenders = []
        for path in sorted((ROOT / 'src/orchard').rglob('*.py')):
            if path.name == 'hardware.py':
                continue
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if direct.search(line) and not ALLOWED_MENTION.search(line):
                    offenders.append(f'{path.relative_to(ROOT)}:{number}: {line.strip()}')
        self.assertEqual(offenders, [])


class Urls(unittest.TestCase):
    def test_the_old_http_host_is_replaced(self):
        self.assertEqual(tool().secure('http://appldnld.apple.com/ios10.3.3/a.ipsw'),
                         'https://secure-appldnld.apple.com/ios10.3.3/a.ipsw')
        self.assertEqual(tool().secure('https://updates.cdn-apple.com/a.ipsw'), 'https://updates.cdn-apple.com/a.ipsw')


def flat_tree(*nodes):
    """A minimal flattened device tree with these nodes ({property: bytes}) under the root."""
    names, offsets = b'', {}
    structure = struct.pack('>I', 1) + b'\0' * 4
    for node in nodes:
        structure += struct.pack('>I', 1) + b'n\0\0\0'
        for key, value in node.items():
            if key not in offsets:
                offsets[key] = len(names)
                names += key.encode() + b'\0'
            structure += struct.pack('>III', 3, len(value), offsets[key]) + value + b'\0' * (-len(value) % 4)
        structure += struct.pack('>I', 2)
    structure += struct.pack('>II', 2, 9)
    start = 40
    return struct.pack('>4I', 0xd00dfeed, 0, start, start + len(structure)) + b'\0' * 24 + structure + names


class KernelReport(unittest.TestCase):
    WANTED = {'touch': ['apple_z2'], 'storage_write': ['nvme_apple', 'pcie_apple_h9p:apple,nvme-hmb']}
    DRIVERS = {'apple,j71b-touchscreen': 'apple_z2', 'apple,t8010-pcie': 'pcie_apple_h9p'}

    def bound(self, *nodes):
        return tool().bound_features(flat_tree(*nodes), self.DRIVERS, self.WANTED)

    def test_a_node_with_a_driver_counts(self):
        self.assertEqual(self.bound({'compatible': b'apple,j71b-touchscreen\0'}), ['touch'])

    def test_a_disabled_node_does_not(self):
        self.assertEqual(self.bound({'compatible': b'apple,j71b-touchscreen\0', 'status': b'disabled\0'}), [])

    def test_hevc_needs_a_decoder_even_on_a_board_that_records_hevc(self):
        catalog = tool()
        wanted = tomllib.loads(catalog.FEATURE_DRIVERS.read_text())
        drivers = {'apple,t8015-ave': 'apple_ave', 'apple,t8015-avd': 'apple_avd',
                   'apple,t8010-vxd': 'apple_vxd'}
        encoder = {'compatible': b'apple,t8015-ave\0'}
        decoder = {'compatible': b'apple,t8015-avd\0'}

        def decodes(*nodes):
            return 'video_decode_hevc' in catalog.bound_features(flat_tree(*nodes), drivers, wanted)

        self.assertFalse(decodes(encoder))
        self.assertFalse(decodes(encoder, dict(decoder, status=b'disabled\0')))
        self.assertTrue(decodes(encoder, decoder))
        self.assertTrue(decodes({'compatible': b'apple,t8010-vxd\0'}))

    def test_only_hevc_capable_vxd_variants_count(self):
        catalog = tool()
        wanted = tomllib.loads(catalog.FEATURE_DRIVERS.read_text())
        for soc, expected in [('s5l8960x', False), ('t7000', False), ('s8000', True),
                              ('s8001', True), ('t8010', True), ('t8011', True)]:
            with self.subTest(soc=soc):
                name = f'apple,{soc}-vxd'
                names = [name, 'apple,t8010-vxd'] if soc == 't8011' else [name]
                tree = flat_tree({'compatible': ('\0'.join(names) + '\0').encode()})
                features = catalog.bound_features(tree, {names[-1]: 'apple_vxd'}, wanted)
                self.assertEqual('video_decode_hevc' in features, expected)

    def test_a_pcie_controller_is_storage_only_with_its_nvme_memory(self):
        self.assertEqual(self.bound({'compatible': b'apple,t8010-pcie\0'}), [])
        self.assertEqual(self.bound({'compatible': b'apple,t8010-pcie\0', 'apple,nvme-hmb': b'\0\0\0\x32'}),
                         ['storage_write'])

    def test_disagreements_are_named(self):
        odd = tool().disagreements({'features': {'touch': 'working', 'storage_write': 'missing'}},
                                   ['storage_write'], self.WANTED)
        self.assertEqual(odd, [('touch', 'working, but no driver binds'),
                               ('storage_write', 'missing, but a driver binds')])

    def test_the_mapping_names_only_known_features(self):
        labels = tomllib.loads((ROOT / 'features.toml').read_text())
        wanted = tomllib.loads((ROOT / 'tools/catalog/feature-drivers.toml').read_text())
        self.assertEqual(set(wanted) - set(labels), set())


class GpuMilestones(unittest.TestCase):
    def test_the_highest_milestone_is_shown(self):
        milestone = tool().gpu_milestone
        self.assertEqual(milestone({}), '–')
        self.assertEqual(milestone({'gpu': {'gles2': 'working'}}), 'GLES 2')
        self.assertEqual(milestone({'gpu': {'gles2': 'working', 'gles3': 'working'}}), 'GLES 3')


class Glance(unittest.TestCase):
    """The "Does my device work?" table at the top of the matrix."""

    def table(self):
        text = tool().render()
        section = text.split('## Does my device work?', 1)[1].split('\n## ', 1)[0]
        rows = [re.sub(r'^\| \[([^]]+)\]\(devices/\w+\.md\) \|', r'| \1 |', line) for line in section.splitlines()
                if line.startswith('| ') and not line.startswith(('| Device', '| ---'))]
        return section, rows

    def test_it_comes_before_the_chips(self):
        text = tool().render()
        self.assertLess(text.index('## Does my device work?'), text.index('## Chips'))

    def test_one_row_per_board_that_installs_with_the_chip_beside_the_device(self):
        _, rows = self.table()
        generate = tool()
        installable = [path for path in DESCRIPTORS
                       if generate.can_install(path.parent.name, tomllib.loads(path.read_text()))]
        self.assertEqual(len(rows), len(installable))
        cells = {tuple(cell.strip() for cell in row.strip('|').split('|')[:2]) for row in rows}
        self.assertIn(('iPhone 6s Plus', 'A9, Samsung'), cells)
        self.assertIn(('iPad 5 (Wi-Fi)', 'A9, TSMC'), cells)
        self.assertIn(('iPad 6 (Wi-Fi)', 'A10'), cells)

    def test_the_short_name_drops_the_chip_and_falls_back_to_the_name(self):
        _, rows = self.table()
        self.assertFalse(any('S8000' in row or 'Samsung)' in row for row in rows))
        self.assertTrue(any(row.startswith('| iPod touch 6 |') for row in rows))

    def test_the_readme_names_the_chip_range(self):
        generate = tool()
        lowest, highest = generate.chip_range()
        self.assertIn(f'from {lowest} to {highest}.', generate.platform_block())
        self.assertEqual(generate.with_platform((ROOT / 'README.md').read_text()), (ROOT / 'README.md').read_text(),
                         'README.md is stale: run tools/catalog/generate matrix')

    def test_untested_reads_should_work(self):
        matrix = tool().render()
        self.assertNotIn('untested', matrix)
        self.assertNotIn('nobody has tried', matrix)
        self.assertNotIn('experimental', matrix)
        self.assertIn('🤔 should work.', matrix)

    def test_cells(self):
        generate = tool()
        self.assertEqual(generate.combined(['working', 'working']), 'working')
        self.assertEqual(generate.combined(['working', 'untested']), 'untested')
        self.assertEqual(generate.combined(['untested', 'missing']), 'missing')
        self.assertEqual(generate.chip_label({'name': 'A10'}), 'A10')
        self.assertEqual(generate.chip_label({'name': 'A9', 'foundry': 'TSMC'}), 'A9, TSMC')
        self.assertEqual(generate.chip_label({'name': 'A12X'}, {'device': {'chip_name': 'A12Z'}}), 'A12Z')
        self.assertEqual(generate.chip_label({'name': 'A12X'}, {'device': {}}), 'A12X')

    def test_a_board_shows_the_chip_name_apple_sells_it_under(self):
        _, rows = self.table()
        cells = {tuple(cell.strip() for cell in row.strip('|').split('|')[:2]) for row in rows}
        self.assertIn(('iPad Pro 4 (11-inch, Wi-Fi)', 'A12Z'), cells)
        matrix = tool().render()
        self.assertIn('| A12X / A12Z | T8027 |', matrix)
        self.assertIn('| A12X | iPad Pro 3 (11-inch, Wi-Fi) | `j317` |', matrix)
        self.assertIn('| A12Z | iPad Pro 4 (11-inch, Wi-Fi) | `j417` |', matrix)
        self.assertIn('- **Chip:** A12Z (T8027)', tool().render_pages()['j417.md'])

    def test_features_no_board_has_are_named_from_the_data(self):
        section, _ = self.table()
        labels = tomllib.loads((ROOT / 'features.toml').read_text())
        boards = [tomllib.loads(path.read_text()).get('features', {}) for path in DESCRIPTORS]
        nowhere = [label for name, label in labels.items()
                   if not any(features.get(name) == 'working' for features in boards)]
        lines = [line for line in section.splitlines() if line.startswith('Not working on any device yet:')]
        if not nowhere:
            self.assertEqual(lines, [])  # Touch ID, the last one, works on the iPhone SE (n69) since linux#826
        else:
            self.assertEqual(len(lines), 1)
            for label in nowhere:
                self.assertIn(tool().in_a_sentence(label), lines[0])
        text = ' '.join(lines).lower()
        self.assertNotIn('touchscreen', text)
        self.assertNotIn('cellular', text)  # working on the iPhone 6s (n71m)
        self.assertNotIn('camera', text)  # working on the iPhone 7 Plus (d111)
        self.assertEqual(tool().in_a_sentence('Bluetooth audio'), 'Bluetooth audio')
        self.assertEqual(tool().in_a_sentence('Wi-Fi'), 'Wi-Fi')

    def test_tested_by_is_listed(self):
        _, rows = self.table()
        self.assertTrue(any(row.startswith('| iPad Air 2 (Wi-Fi) |') and row.endswith('| [ricktav](https://github.com/ricktav), [mattonik](https://github.com/mattonik) |')
                            for row in rows))


class DevicePages(unittest.TestCase):
    """A page per supported board under docs/devices/, linked from the overview."""

    def pages(self):
        return tool().render_pages()

    def supported(self):
        generate = tool()
        return {path.parent.name: (tomllib.loads(path.read_text()), path.read_text()) for path in DESCRIPTORS
                if generate.status_of(tomllib.loads(path.read_text())) == 'supported'}

    def test_notes_are_read_from_the_comments(self):
        text = '\n'.join(['[support]', 'status = "supported" # not a feature', '',
                           '# States: ...', '[features]', 'display = "working" # boot framebuffer',
                           '# about the next line,', '# over two lines', 'touch = "untested" # and its own',
                           'wifi = "missing"', '', '# Left alone', '', 'battery = "none"',
                           '# above only', 'charging = "working"'])
        self.assertEqual(tool().feature_notes(text), {
            'display': 'boot framebuffer', 'touch': 'about the next line, over two lines and its own',
            'charging': 'above only'})

    def test_an_unreadable_feature_line_fails(self):
        with self.assertRaisesRegex(ValueError, 'Not a feature line'):
            tool().feature_notes('[features]\ntouch = { state = "working" }\n')

    def test_every_note_belongs_to_a_feature_of_its_board(self):
        for board, (described, text) in self.supported().items():
            with self.subTest(board=board):
                self.assertLessEqual(set(tool().feature_notes(text)), set(described['features']))

    def test_one_page_per_supported_board_and_no_other(self):
        self.assertEqual(set(self.pages()), {f'{board}.md' for board in self.supported()})
        on_disk = {path.name for path in (ROOT / 'docs/devices').glob('*.md')}
        self.assertEqual(on_disk, set(self.pages()))

    def test_every_feature_state_note_and_driver_fact_is_on_its_page_once(self):
        generate = tool()
        labels = tomllib.loads((ROOT / 'features.toml').read_text())
        wanted = tomllib.loads((ROOT / 'tools/catalog/feature-drivers.toml').read_text())
        report = json.loads((ROOT / 'tools/catalog/drivers.json').read_text())
        pages = self.pages()
        for board, (described, text) in self.supported().items():
            page = pages[f'{board}.md']
            notes = generate.feature_notes(text)
            found = report['boards'].get(board)
            with self.subTest(board=board):
                for feature, label in labels.items():
                    if feature not in described['features']:
                        continue
                    line = f'- {generate.SYMBOLS[described["features"][feature]]} **{label}**'
                    if feature in notes:
                        line += f': {notes[feature]}'
                    if found is not None and feature in wanted:
                        line += ' · driver binds' if feature in found else ' · no driver binds'
                    self.assertEqual(page.splitlines().count(line), 1, line)
                for feature, odd in (generate.disagreements(described, found, wanted) if found is not None else []):
                    self.assertEqual(page.count(f'- {labels[feature]}: {odd}\n'), 1)
        # Every board the drivers report covers has a page that shows its drivers.
        for board in report['boards']:
            self.assertIn(f'{board}.md', pages)
            self.assertIn('driver binds', pages[f'{board}.md'])

    def test_the_model_numbers_are_on_the_page(self):
        pages = self.pages()
        for board, (described, _) in self.supported().items():
            with self.subTest(board=board):
                line = f'- **Model numbers:** {", ".join(described["device"]["model_numbers"])}'
                self.assertEqual(pages[f'{board}.md'].splitlines().count(line), 1, line)

    def test_the_overview_links_every_name_to_its_page(self):
        text = tool().render()
        pages = self.pages()
        linked = re.findall(r'\]\(devices/(\w+)\.md\)', text)
        self.assertEqual(set(f'{board}.md' for board in linked), set(pages))
        self.assertEqual(len(linked), len(set(linked)))

    def test_the_wide_tables_left_the_overview(self):
        text = tool().render()
        for heading in ('## Features', '## Drivers', 'Where feature states and drivers disagree'):
            self.assertNotIn(heading, text)
        for heading in ('## Does my device work?', '## Chips', '## Boards'):
            self.assertIn(heading, text)

    def test_pages_say_should_work_not_untested(self):
        generate = tool()
        for board, (described, text) in self.supported().items():
            page = self.pages()[f'{board}.md']
            for note in generate.feature_notes(text).values():
                page = page.replace(note, '')
            with self.subTest(board=board):
                self.assertNotIn('untested', page)
                self.assertNotIn('experimental', page)
                self.assertIn('🤔 should work', page)

    def test_the_xr_page(self):
        page = self.pages()['n841.md']
        self.assertTrue(page.startswith('# iPhone XR\n'))
        self.assertIn('- **Chip:** A12 (T8020)', page)
        self.assertIn('- ✅ **Touchscreen**: apple_hidspi_ts on its interrupt', page)
        self.assertIn('- **Entries:** usbliter8', page)
        self.assertIn('[henrikklee](https://github.com/henrikklee)', page)

    def test_supported_boards_do_not_say_they_have_no_bring_up(self):
        for board, (_, text) in self.supported().items():
            with self.subTest(board=board):
                self.assertNotIn('no bring-up yet', text.lower())
                self.assertNotIn('not in the build yet', text)


class BuildChoice(unittest.TestCase):
    FIRMWARES = [{'version': '9.3.5', 'buildid': '13G36'}, {'version': '8.4.1', 'buildid': '12H321'},
                 {'version': '7.1.2', 'buildid': '11D257'}]

    def choose(self, chip, recipe=None, firmwares=None):
        firmware, rule = tool().choose_build(firmwares or self.FIRMWARES, chip, recipe)
        return firmware['buildid'], rule

    def test_the_chips_reference_version_wins(self):
        self.assertEqual(self.choose({'reference_version': '8.4.1'}, '11D257'), ('12H321', 'chip-reference'))

    def test_without_it_the_newest_of_that_major_version(self):
        firmwares = [{'version': '26.0', 'buildid': 'C'}, {'version': '18.6.2', 'buildid': 'B'},
                     {'version': '18.1', 'buildid': 'A'}]
        self.assertEqual(self.choose({'reference_version': '18.7.10'}, firmwares=firmwares),
                         ('B', 'chip-reference-major'))

    def test_then_the_firmware_recipes_build(self):
        self.assertEqual(self.choose({}, '12H321'), ('12H321', 'firmware-recipe'))

    def test_otherwise_the_newest(self):
        self.assertEqual(self.choose({}), ('13G36', 'newest'))


class Generation(unittest.TestCase):
    def test_a_product_without_a_restore_ipsw_is_skipped(self):
        # api.ipsw.me lists the Apple TV 4K (AppleTV6,2) with no firmwares key: Apple publishes only OTAs.
        generate = tool()
        generate.request = lambda url, *args, **kwargs: io.BytesIO(b'{"identifier": "AppleTV6,2"}')
        board = {'boardconfig': 'J105aAP', 'cpid': 0x8011, 'bdid': 0x02}
        self.assertIsNone(generate.generate(('AppleTV6,2', 'Apple TV 4K', board, 1), generate.chips(), {}, None))


class IdentityOnlyBoards(unittest.TestCase):
    """A board with no [kernel] is recognised, but nothing tries to build or install it."""

    def test_no_build_selects_it(self):
        from orchard.image import platform
        boards = {name: platform.boards(name, ROOT) for name in platform.platforms(ROOT)}
        self.assertFalse(any('k94' in platform or 'n41' in platform for platform in boards.values()))
        self.assertIn('j71b', boards['apple-16k'])

    def test_asking_for_its_firmware_says_there_is_none(self):
        from orchard import hardware
        with self.assertRaisesRegex(ValueError, 'no firmware recipe'):
            hardware.firmware_path('k94')


class InferredInstall(unittest.TestCase):
    def can_install(self, described):
        return tool().can_install('j71b', described)

    def test_the_boards_with_every_requirement_can_install(self):
        generate = tool()
        boards = {path.parent.name for path in DESCRIPTORS
                  if generate.can_install(path.parent.name, tomllib.loads(path.read_text()))}
        self.assertEqual(boards, {'d10', 'd101', 'd11', 'd111', 'd20', 'd201', 'd21', 'd211', 'd22', 'd221',
                                  'j105a', 'j120', 'j121', 'j127', 'j128', 'j171', 'j172', 'j207', 'j208', 'j71', 'j71b', 'j71s', 'j71t', 'j72', 'j72b', 'j72s',
                                  'j72t', 'j73', 'j81', 'j82', 'j85', 'j85m', 'j86', 'j86m', 'j87', 'j87m',
                                  'j42d', 'j96', 'j97', 'j98a', 'j99a', 'n102', 'n112', 'n51', 'n53', 'n56', 'n61', 'n66', 'n66m', 'n69', 'n69u', 'n71', 'n71m',
                                  # prepared by usbliter8 (A12, A12X, A12Z, A13) or a Pico checkm8 stick or kDFU (A5)
                                  'd321', 'd331', 'd331p', 'j171a', 'j172a', 'j210', 'j211', 'j217', 'j218', 'n841',
                                  'd421', 'd431', 'd79', 'j181', 'j182', 'n104',
                                  'j320', 'j417', 'j418', 'j420', 'j421',
                                  'n94', 'p105', 'p107',
                                  # the shared SFTL writer (linux#333): A5X and A6/A6X boards
                                  'j1', 'j2a', 'n41', 'n42', 'p101', 'p102', 'p103',
                                  # the whole eMMC from the boot ROM's download mode (mediatek-preloader)
                                  'tank',
                                  # installed into its kept partitions through lk2nd
                                  'klte'})

    def test_each_requirement_blocks(self):
        from orchard import hardware
        whole = hardware.device('j71b')
        self.assertTrue(self.can_install(whole))
        for section in ('kernel', 'boot', 'firmware'):
            with self.subTest(section=section):
                self.assertFalse(self.can_install({key: value for key, value in whole.items() if key != section}))
        self.assertFalse(self.can_install({**whole, 'features': {**whole['features'], 'storage_write': 'missing'}}))

    def test_untested_storage_is_enough(self):
        from orchard import hardware
        described = hardware.device('j71b')
        self.assertTrue(self.can_install({**described, 'features': {**described['features'], 'storage_write': 'untested'}}))

    def test_a_working_install_stands_for_untested_storage(self):
        from orchard import hardware
        described = hardware.device('j71b')
        features = {**described['features'], 'storage_write': 'missing'}
        self.assertTrue(self.can_install({**described, 'features': {**features, 'install': 'working'}}))
        self.assertFalse(self.can_install({**described, 'features': {**features, 'install': 'missing'}}))
        self.assertEqual(tool().install_state({'storage_write': 'untested', 'install': 'working'}), 'working')
        self.assertEqual(tool().install_state({'storage_write': 'untested'}), 'untested')

    def test_a_method_orchard_does_not_implement_is_not_enough(self):
        from orchard import hardware
        described = hardware.device('j71b')
        self.assertFalse(self.can_install({**described, 'boot': {'methods': ['custom-dfu-recovery']}}))



class WholeDevice(unittest.TestCase):
    """[install] whole_device: the install takes the board's whole storage; off unless a board says so."""

    def test_only_the_fire_tv_stick_takes_the_whole_storage(self):
        from orchard import hardware
        whole = {path.parent.name for path in DESCRIPTORS
                 if hardware.whole_device(tomllib.loads(path.read_text()))}
        self.assertEqual(whole, {'tank'})

    def test_it_defaults_to_false_and_takes_only_a_boolean(self):
        from orchard import hardware
        self.assertFalse(hardware.whole_device({}))
        self.assertFalse(hardware.whole_device({'install': {}}))
        self.assertTrue(hardware.whole_device({'install': {'whole_device': True}}))
        with self.assertRaises(ValueError):
            hardware.whole_device({'install': {'whole_device': 'yes'}})

    def test_the_schema_knows_the_key_and_nothing_else_in_the_table(self):
        from jsonschema import Draft202012Validator
        schema = json.loads((ROOT / 'schemas/v1/device.schema.json').read_text())
        described = hardware_device('tank')
        self.assertEqual(list(Draft202012Validator(schema).iter_errors(described)), [])
        stray = {**described, 'install': {'whole_device': True, 'keep_fire_os': False}}
        self.assertTrue(list(Draft202012Validator(schema).iter_errors(stray)))


def hardware_device(profile):
    from orchard import hardware
    return hardware.device(profile)


if __name__ == '__main__':
    unittest.main()
