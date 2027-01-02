"""orchard's platform layer: kernel, DTBs, modules and /usr/lib defaults for every root image."""
import hashlib
import json
import re
import shutil
import struct
from pathlib import Path
import tarfile
import tempfile
import tomllib
import unittest
import zlib

from orchard.hardware import ROOT
from orchard.image import platform

RELEASE = '6.18.0-orchard-apple-16k'


class PlatformLayer(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.bundle = self.work / 'kernel'
        modules = self.bundle / 'lib/modules' / RELEASE
        (modules / 'kernel/drivers/nvme/host').mkdir(parents=True)
        (modules / 'modules.dep').write_text('kernel/drivers/x.ko:\n'
                                             'kernel/drivers/nvme/host/nvme-core.ko:\n'
                                             'kernel/drivers/nvme/host/nvme.ko: kernel/drivers/nvme/host/nvme-core.ko\n')
        (modules / 'kernel/drivers/x.ko').write_bytes(b'module')
        for name in ('nvme', 'nvme-core'):
            (modules / f'kernel/drivers/nvme/host/{name}.ko').write_bytes(name.encode())
        self.busybox = self.work / 'busybox'
        self.busybox.write_bytes(b'static busybox')
        (self.bundle / 'kernel.release').write_text(RELEASE + '\n')
        (self.bundle / 'Image.gz').write_bytes(b'kernel image')
        (self.bundle / 'dtbs').mkdir()
        self.boards = platform.boards('apple-16k')
        for dtb in self.boards.values():
            (self.bundle / 'dtbs' / (dtb + '.dtb')).write_bytes(dtb.encode())

    def test_every_board_of_the_platform_and_nothing_outside_usr(self):
        self.assertIn('j71b', self.boards)
        self.assertIn('apple-4k', platform.platforms())
        receipt = platform.build('apple-16k', self.work, bundle=self.bundle, busybox=self.busybox)
        self.assertEqual((receipt['file'], receipt['kernel_release']), ('platform-apple-16k.tar.gz', RELEASE))
        self.assertEqual(receipt['boards'], sorted(self.boards))
        with tarfile.open(self.work / receipt['file']) as archive:
            members = archive.getmembers()
            names = {member.name for member in members}
            description = json.load(archive.extractfile('usr/lib/orchard/platform.json'))
        self.assertTrue(all(member.isfile() and member.name.startswith('usr/') for member in members))
        self.assertEqual(next(m for m in members if m.name == 'usr/lib/orchard/boot-entries').mode, 0o755)
        self.assertEqual(next(m for m in members if m.name == 'usr/lib/orchard/wifi-address').mode, 0o755)
        self.assertEqual(receipt['members'], len(members))
        base = f'usr/lib/modules/{RELEASE}/'
        self.assertLessEqual({base + 'vmlinuz', base + 'initrd', base + 'modules.dep', base + 'kernel/drivers/x.ko',
                              base + 'dtb/t8010-j71b.dtb', 'usr/lib/firmware/regulatory.db',
                              'usr/lib/firmware/regulatory.db.p7s',
                              'usr/lib/NetworkManager/conf.d/30-orchard-usb.conf',
                              'usr/lib/udev/rules.d/70-orchard-wifi-address.rules',
                              'usr/lib/udev/rules.d/59-orchard-asp-storage.rules',
                              'usr/lib/orchard/wifi-address',
                              'usr/lib/orchard/boot-entries',
                              'usr/lib/orchard/platform.SHA256SUMS'}, names)
        self.assertEqual(len([name for name in names if '/dtb/' in name]), len(set(self.boards.values())))
        self.assertEqual(description, {'schema': 1, 'platform': 'apple-16k', 'kernel_release': RELEASE,
                                       'boards': dict(sorted(self.boards.items()))})

    def m1n1(self, directory):
        """A build's m1n1 as boot/m1n1/build leaves it."""
        directory.mkdir(parents=True)
        self.macho, self.stub = b'\xcf\xfa\xed\xfe' + bytes(range(250)), b'\xcf\xfa\xed\xfestub'
        (directory / 'm1n1-idevice.macho').write_bytes(self.macho)
        (directory / 'monitor-stub.macho').write_bytes(self.stub)
        (directory / 'm1n1.time').write_text('1798689059\n')
        return directory

    def test_the_layer_carries_m1n1_for_the_boot_partition(self):
        m1n1 = self.m1n1(self.work / 'quiet')
        _, layer = platform.files(self.bundle, 'apple-16k', self.boards, busybox=self.busybox, m1n1=m1n1)
        data = layer['usr/lib/orchard/m1n1/BOOT.BIN'][0]
        self.assertEqual(data[:8], b'complzss')
        checksum, size, packed, _ = struct.unpack('>4I', data[8:24])
        body = data[0x180:0x180 + packed]
        self.assertEqual(set(body[::9]), {0xff})
        kernel = b''.join(body[i + 1:i + 9] for i in range(0, packed, 9))
        self.assertEqual(kernel, self.macho + b'autoboot=1\n' + bytes(4))
        self.assertEqual((size, checksum), (len(kernel), zlib.adler32(kernel)))
        self.assertEqual(data[0x180 + packed:], self.stub)
        self.assertEqual(layer['usr/lib/orchard/m1n1/time'][0], b'1798689059\n')
        dtbs = layer['usr/lib/orchard/m1n1/devicetrees'][0].decode().split()
        self.assertLessEqual({'t8010-j71b.dtb', 's8000-n71.dtb', 't8015-d20.dtb'}, set(dtbs))
        self.assertLessEqual({'s800', 't801', 't802'}, {dtb[:4] for dtb in dtbs})   # A9 to A11, A12
        four = platform.stored_m1n1_dtbs(ROOT, platform.boards('apple-4k'))
        self.assertEqual({dtb.split('-')[0] for dtb in four}, {'s5l8960x', 't7000', 't7001'})
        armv7 = platform.boards('apple-armv7')
        self.assertEqual(platform.stored_m1n1_dtbs(ROOT, armv7), sorted({dtb + '.dtb' for dtb in armv7.values()}))
        self.assertEqual(platform.stored_m1n1_dtbs(ROOT, platform.boards('generic-armv7')), [])

    def test_the_32_bit_m1n1_is_its_macho(self):
        def segment(name, address, memory, start, length):
            return struct.pack('<2I16s8I', 1, 56, name, address, memory, start, length, 7, 7, 0, 0)

        def build(last=(0x80009000, 0, 0x1000, 0)):
            commands = segment(b'__TEXT', 0x80001000, 0x1000, 0, 0x1000) + segment(b'__LAST', *last)
            return (b'\xce\xfa\xed\xfe' + struct.pack('<6I', 12, 9, 2, 2, len(commands), 1) + commands).ljust(0x1000, b'\x5a')

        macho = build()
        stored = platform.stored_m1n1_32(macho)
        self.assertEqual(stored[0x1000:], b'autoboot=1\n'.ljust(0x1000, b'\0'))
        # Only the last segment's sizes differ: it covers the payload.
        self.assertEqual(stored[:0x1000], build((0x80009000, 0x1000, 0x1000, 0x1000)))
        for wrong in ((0x80009000, 0x1000, 0x1000, 0x1000), (0x80009000, 0, 0x800, 0)):
            with self.assertRaisesRegex(ValueError, '__LAST'):
                platform.stored_m1n1_32(build(wrong))
        with self.assertRaisesRegex(ValueError, 'Mach-O'):
            platform.stored_m1n1_32(b'\xcf\xfa\xed\xfe')

    def test_the_layer_takes_the_builds_own_m1n1_and_has_none_without_it(self):
        tools = self.work / 'components/boot'
        tools.mkdir(parents=True)
        shutil.copyfile(self.busybox, tools / 'busybox')
        for expected in (False, True):
            output = self.work / f'layer-{expected}'
            output.mkdir()
            platform.build('apple-16k', output, bundle=self.bundle, busybox=tools / 'busybox')
            with tarfile.open(output / 'platform-apple-16k.tar.gz') as archive:
                self.assertEqual('usr/lib/orchard/m1n1/BOOT.BIN' in archive.getnames(), expected)
            if not expected:
                self.m1n1(self.work / 'components/quiet')

    def test_an_m1n1_without_a_time_or_of_another_kind_is_refused(self):
        m1n1 = self.m1n1(self.work / 'quiet')
        (m1n1 / 'm1n1.time').write_text('yesterday\n')
        with self.assertRaisesRegex(ValueError, 'time'):
            platform.files(self.bundle, 'apple-16k', self.boards, busybox=self.busybox, m1n1=m1n1)
        with self.assertRaisesRegex(ValueError, 'Mach-O'):
            platform.stored_m1n1(b'\xce\xfa\xed\xfe', self.stub)

    def test_the_initrd_carries_busybox_and_the_storage_modules_only(self):
        import gzip, io
        from orchard.image.initramfs import record  # noqa: F401  (format reference)
        receipt = platform.build('apple-16k', self.work, bundle=self.bundle, busybox=self.busybox)
        with tarfile.open(self.work / receipt['file']) as archive:
            data = archive.extractfile(f'usr/lib/modules/{RELEASE}/initrd').read()
        names = {}
        stream = io.BytesIO(gzip.decompress(data))
        while True:
            header = stream.read(110)
            fields = [int(header[i:i + 8], 16) for i in range(6, 110, 8)]
            name = stream.read(fields[11])[:-1].decode()
            stream.read(-(110 + fields[11]) % 4)
            if name == 'TRAILER!!!':
                break
            names[name] = stream.read(fields[6])
            stream.read(-fields[6] % 4)
        base = f'lib/modules/{RELEASE}/'
        self.assertEqual(names['bin/busybox'], b'static busybox')
        self.assertEqual(names['init'], (ROOT / 'boot/initramfs/root/init').read_bytes())
        self.assertEqual(names['etc/orchard/failure-qr'], (ROOT / 'boot/initramfs/root/failure-qr').read_bytes())
        self.assertEqual(names['etc/orchard/usb-identity'], (ROOT / 'boot/session/usb-identity').read_bytes())
        self.assertEqual(names['etc/orchard/modules'], b'nvme\n')
        self.assertEqual(sorted(name for name in names if name.endswith('.ko')),
                         [base + 'kernel/drivers/nvme/host/nvme-core.ko', base + 'kernel/drivers/nvme/host/nvme.ko'])
        self.assertEqual(names[base + 'modules.dep'],
                         b'kernel/drivers/nvme/host/nvme-core.ko:\n'
                         b'kernel/drivers/nvme/host/nvme.ko: kernel/drivers/nvme/host/nvme-core.ko\n')

    def test_the_initrd_also_loads_nvme_apple_when_present(self):
        import gzip, io
        module_files = platform.module_files
        module_root = self.bundle / 'lib/modules' / RELEASE
        (module_root / 'kernel/drivers/nvme/host/nvme-apple.ko').write_bytes(b'nvme-apple')
        (module_root / 'modules.dep').write_text(
            'kernel/drivers/x.ko:\n'
            'kernel/drivers/nvme/host/nvme-core.ko:\n'
            'kernel/drivers/nvme/host/nvme.ko: kernel/drivers/nvme/host/nvme-core.ko\n'
            'kernel/drivers/nvme/host/nvme-apple.ko: kernel/drivers/nvme/host/nvme-core.ko\n')
        release, files = module_files(self.bundle / 'lib/modules')
        names = {}
        stream = io.BytesIO(gzip.decompress(platform.initrd(files, release, self.busybox)))
        while True:
            header = stream.read(110)
            fields = [int(header[i:i + 8], 16) for i in range(6, 110, 8)]
            name = stream.read(fields[11])[:-1].decode()
            stream.read(-(110 + fields[11]) % 4)
            if name == 'TRAILER!!!':
                break
            names[name] = stream.read(fields[6])
            stream.read(-fields[6] % 4)
        base = f'lib/modules/{RELEASE}/'
        self.assertEqual(names['etc/orchard/modules'], b'nvme\nnvme-apple\n')
        self.assertEqual(sorted(name for name in names if name.endswith('.ko')),
                         [base + 'kernel/drivers/nvme/host/nvme-apple.ko',
                          base + 'kernel/drivers/nvme/host/nvme-core.ko',
                          base + 'kernel/drivers/nvme/host/nvme.ko'])

    def test_the_initrd_refuses_a_kernel_without_a_storage_module(self):
        module_files = platform.module_files
        module_root = self.bundle / 'lib/modules' / RELEASE
        (module_root / 'modules.dep').write_text('kernel/drivers/x.ko:\n')
        release, files = module_files(self.bundle / 'lib/modules')
        with self.assertRaisesRegex(ValueError, 'no storage module'):
            platform.initrd(files, release, self.busybox)

    def test_the_same_inputs_give_the_same_archive(self):
        first, second = self.work / 'a', self.work / 'b'
        first.mkdir(), second.mkdir()
        self.assertEqual(platform.build('apple-16k', first, bundle=self.bundle, busybox=self.busybox)['sha256'],
                         platform.build('apple-16k', second, bundle=self.bundle, busybox=self.busybox)['sha256'])

    def test_the_layer_gives_every_screens_scale_size_and_shape(self):
        receipt = platform.build('apple-16k', self.work, bundle=self.bundle, busybox=self.busybox)
        with tarfile.open(self.work / receipt['file']) as archive:
            member = archive.getmember('usr/lib/orchard/screens.json')
            screens = json.load(archive.extractfile(member))
        self.assertEqual(member.mode, 0o644)
        self.assertEqual(screens['schema'], 1)
        entries = {entry['compatible']: entry for entry in screens['screens']}
        # The iPhone X (A11): Apple's outline, notch and corners; its device tree gives no radius.
        self.assertEqual((entries['apple,d22']['width'], entries['apple,d22']['height']), (1125, 2436))
        self.assertNotIn('corner_radius', entries['apple,d22'])
        # Its notch, from the straight runs of the outline's top edge either side of it.
        self.assertEqual(entries['apple,d22']['notch'], {'left': 226, 'right': 911, 'bottom': 90})
        # A square screen has its scale and size alone: the iPad 6, 2 pixels per point.
        self.assertEqual(entries['apple,j71b'], {'compatible': 'apple,j71b', 'scale': 2, 'width': 1536, 'height': 2048})
        # The iPhone 8 Plus draws at 3x and shrinks it to its 1080x1920 panel.
        self.assertEqual({key: entries['apple,d21'][key] for key in ('scale', 'artwork_scale', 'pixels_per_point', 'width', 'height')},
                         {'scale': 2.5, 'artwork_scale': 3, 'pixels_per_point': 2.6087, 'width': 1080, 'height': 1920})
        self.assertNotIn('pixels_per_point', entries['apple,d22'])
        # Only boards of this platform with a device tree compatible.
        compatibles = {c for board in self.boards for c in tomllib.loads(
            (ROOT / 'devices' / board / 'device.toml').read_text())['device'].get('dt_compatible', [])}
        self.assertLessEqual(set(entries), compatibles)

    def test_the_notch_comes_from_the_outline(self):
        # Every notched mask Apple gives, and the screens without a notch.
        expected = {'d22': (226, 911, 90), 'd331': (283, 959, 90), 'n841': (167, 661, 66),
                    'j317': None, 'j320': None}
        for board, notch in expected.items():
            screen = json.loads((ROOT / 'devices' / board / 'screen.json').read_text())
            found = platform.outline_notch(screen['outline'], screen['width'], screen['height'])
            self.assertEqual(found and (found['left'], found['right'], found['bottom']), notch, board)

    def test_a_rectangle_or_a_straight_top_edge_has_no_notch(self):
        self.assertIsNone(platform.outline_notch('M0 0 L100 0 L100 200 L0 200 Z', 100, 200))
        self.assertIsNone(platform.outline_notch('M0 50 L0 200 L100 200 L100 50 Z', 100, 200))
        notched = 'M0 0 L30 0 L30 10 L70 10 L70 0 L100 0 L100 200 L0 200 Z'
        self.assertEqual(platform.outline_notch(notched, 100, 200), {'left': 30, 'right': 70, 'bottom': 10})

    def test_a_board_installed_onto_its_emmc_gets_its_boot_tree_and_android_boot(self):
        # The Fire TV Stick: devices/tank/emmc.toml names the installed boot's tree.
        self.assertEqual(platform.emmc_boot_dtbs(ROOT, platform.boards('generic-armv7')), {'tank': 'mt8127-amazon-tank-tz'})
        self.assertEqual(platform.boot_image_boards(ROOT, platform.boards('apple-4k')), ['zeroflte'])
        self.assertEqual(platform.boot_image_boards(ROOT, platform.boards('generic-armv7')), [])
        bundle = self.work / 'mediatek'
        release = '7.3.0-orchard-generic-armv7'
        (bundle / 'lib/modules' / release).mkdir(parents=True)
        (bundle / 'lib/modules' / release / 'modules.dep').write_text('')
        (bundle / 'kernel.release').write_text(release + '\n')
        (bundle / 'zImage').write_bytes(b'zimage')
        (bundle / 'dtbs').mkdir()
        boards = platform.boards('generic-armv7')
        for dtb in set(boards.values()):
            (bundle / 'dtbs' / (dtb + '.dtb')).write_bytes(dtb.encode())
        _, files = platform.files(bundle, 'generic-armv7', boards, busybox=self.busybox)
        base = f'usr/lib/modules/{release}/dtb/'
        # A kernel without the installed boot's tree yet: no tree, the program all the same.
        self.assertNotIn(base + 'mt8127-amazon-tank-tz.dtb', files)
        self.assertEqual(files['usr/lib/orchard/android-boot'][1], 0o755)
        (bundle / 'dtbs/mt8127-amazon-tank-tz.dtb').write_bytes(b'tz')
        _, files = platform.files(bundle, 'generic-armv7', boards, busybox=self.busybox)
        self.assertEqual(files[base + 'mt8127-amazon-tank-tz.dtb'], (b'tz', 0o644))
        self.assertEqual(files[base + 'mt8127-amazon-tank.dtb'], (b'mt8127-amazon-tank', 0o644))
        self.assertEqual(files['usr/lib/orchard/android-boot'][0],
                         (ROOT / 'boot/initramfs/install/android-boot').read_bytes())
        # A platform without such a board: neither.
        _, files = platform.files(self.bundle, 'apple-16k', self.boards, busybox=self.busybox)
        self.assertNotIn('usr/lib/orchard/android-boot', files)

    def test_an_emmc_boot_tree_is_a_name(self):
        work = self.work / 'hardware'
        (work / 'devices/x').mkdir(parents=True)
        for bad in ('"x.dtb"', '"../x"', '3'):
            (work / 'devices/x/emmc.toml').write_text(f'[boot]\ndtb = {bad}\n')
            with self.assertRaisesRegex(ValueError, 'must name a device tree'):
                platform.emmc_boot_dtbs(work, {'x': 'x'})
        (work / 'devices/x/emmc.toml').unlink()
        self.assertEqual(platform.emmc_boot_dtbs(work, {'x': 'x'}), {})

    def test_a_missing_board_dtb_is_an_error(self):
        (self.bundle / 'dtbs/t8010-j71b.dtb').unlink()
        with self.assertRaisesRegex(ValueError, 'lacks t8010-j71b.dtb'):
            platform.build('apple-16k', self.work, bundle=self.bundle, busybox=self.busybox)

    def test_system_defaults_stay_under_usr_lib_or_ucm(self):
        defaults = ROOT / 'system/defaults'
        self.assertTrue(all(path.relative_to(defaults).as_posix().startswith(platform.DEFAULTS_UNDER)
                            for path in defaults.rglob('*') if path.is_file()))

    def test_the_layer_keeps_logind_from_acting_on_the_buttons(self):
        receipt = platform.build('apple-16k', self.work, bundle=self.bundle, busybox=self.busybox)
        with tarfile.open(self.work / receipt['file']) as archive:
            data = archive.extractfile('usr/lib/systemd/logind.conf.d/50-orchard-buttons.conf').read().decode()
        lines = [line for line in data.splitlines() if line and not line.startswith('#')]
        self.assertEqual(lines[0], '[Login]')
        settings = dict(line.split('=', 1) for line in lines[1:])
        for key in ('Power', 'Reboot', 'Suspend', 'Hibernate'):
            self.assertEqual(settings[f'Handle{key}Key'], 'ignore')
            self.assertEqual(settings[f'Handle{key}KeyLongPress'], 'ignore')
        self.assertEqual(set(settings.values()), {'ignore'})

    def test_every_ucm_card_names_an_existing_verb_file(self):
        ucm = ROOT / 'system/defaults/usr/share/alsa/ucm2'
        cards = list(ucm.glob('conf.d/*/*.conf'))
        self.assertTrue(cards)
        for card in cards:
            for verb in re.findall(r'File "(/[^"]+)"', card.read_text()):
                self.assertTrue((ucm / verb.lstrip('/')).is_file(), f'{card.name}: {verb}')

    def test_the_layer_does_not_decide_whether_a_board_may_suspend(self):
        receipt = platform.build('apple-16k', self.work, bundle=self.bundle, busybox=self.busybox)
        with tarfile.open(self.work / receipt['file']) as archive:
            names = archive.getnames()
        self.assertFalse([name for name in names if 'orchard-sleep' in name or 'suspend-boards' in name])

    def test_the_platforms_linux_firmware_goes_in_under_the_name_the_kernel_requests(self):
        release = '7.3.0-orchard-generic-armv7'
        bundle = self.work / 'qcom'
        modules = bundle / 'lib/modules' / release
        modules.mkdir(parents=True)
        (modules / 'modules.dep').write_text('')
        (bundle / 'kernel.release').write_text(release + '\n')
        (bundle / 'zImage').write_bytes(b'zimage')
        (bundle / 'dtbs').mkdir()
        boards = platform.boards('generic-armv7')
        for dtb in boards.values():
            (bundle / 'dtbs' / (dtb + '.dtb')).write_bytes(dtb.encode())
        receipt = platform.build('generic-armv7', self.work, bundle=bundle, busybox=self.busybox)
        with tarfile.open(self.work / receipt['file']) as archive:
            members = {member.name: member for member in archive.getmembers()}
            read = lambda name: archive.extractfile(name).read()
            firmware = {name: hashlib.sha256(read(name)).hexdigest() for name in members
                        if name.startswith('usr/lib/firmware/') and 'regulatory' not in name}
            licences = sorted(name for name in members if name.startswith('usr/share/licenses/orchard-linux-firmware/'))
            whence = read('usr/share/licenses/orchard-linux-firmware/WHENCE').decode()
        self.assertEqual(firmware, {
            'usr/lib/firmware/brcm/brcmfmac4354-sdio.bin':
                'f6b4164c50c4406573f3671d50c2d19b370ed079035a7d76a38535e244ae41d8',
            'usr/lib/firmware/brcm/brcmfmac4354-sdio.clm_blob':
                'a72cbbaea17415d99be5c747d719cb22e6787471d047cf72fd66f9e07ab12dbd',
            'usr/lib/firmware/brcm/brcmfmac43569.bin':
                '0a57d51cd676b98e3313463dccf7fa9aadafe52a45216b7a919a379cd8f07f1d',
            'usr/lib/firmware/qcom/a330_pfp.fw':
                'e4ee76b287961f56e6a606ed5baf7127d9fd9a0d421b516af32fa655f1fdb5de',
            'usr/lib/firmware/qcom/a330_pm4.fw':
                '2057bff39ad2ab0b4d4ad755c52bf9d0c139293aa823bde992094ce27304b000',
        })
        self.assertTrue(all(members[name].isfile() and members[name].mode == 0o644 for name in firmware))
        base = 'usr/share/licenses/orchard-linux-firmware/'
        self.assertEqual(licences, [base + name for name in ('LICENCE.broadcom_bcm43xx', 'LICENCE.cypress', 'LICENSE.qcom', 'NOTICE.qcom',
                                                              'WHENCE', 'source.json')])
        self.assertIn('Link: brcm/brcmfmac4354-sdio.bin -> ../cypress/cyfmac4354-sdio.bin', whence)
        self.assertIn('File: qcom/a330_pm4.fw', whence)

    def test_every_platforms_linux_firmware_is_pinned_and_licensed(self):
        source = json.loads((ROOT / 'system/linux-firmware/source.json').read_text())
        used = set()
        for name in platform.platforms(architecture=None):
            with self.subTest(platform=name):
                files = platform.linux_firmware_files(ROOT, name)
                used.update(path.removeprefix('usr/lib/firmware/') for path in files
                            if path.startswith('usr/lib/firmware/'))
                if files:
                    self.assertIn('usr/share/licenses/orchard-linux-firmware/WHENCE', files)
        self.assertEqual(platform.linux_firmware_files(ROOT, 'apple-16k'), {})
        mediatek = platform.linux_firmware_files(ROOT, 'generic-armv7')
        self.assertEqual(hashlib.sha256(mediatek['usr/lib/firmware/brcm/brcmfmac43569.bin'][0]).hexdigest(),
                         '0a57d51cd676b98e3313463dccf7fa9aadafe52a45216b7a919a379cd8f07f1d')
        self.assertIn('usr/share/licenses/orchard-linux-firmware/LICENCE.broadcom_bcm43xx', mediatek)
        galaxy = platform.linux_firmware_files(ROOT, 'apple-4k')
        self.assertIn('usr/lib/firmware/brcm/brcmfmac4358-pcie.bin', galaxy)
        self.assertIn('usr/share/licenses/orchard-linux-firmware/LICENCE.broadcom_bcm43xx', galaxy)
        # Nothing is carried that no platform installs.
        self.assertEqual(used, set(source['firmware']))
        whence = (ROOT / 'system/linux-firmware/WHENCE').read_text()
        for entry in source['firmware'].values():
            for licence in entry['licences']:
                self.assertIn(Path(licence).name, whence)

    def test_changed_unknown_or_unsafe_linux_firmware_is_refused(self):
        hardware = self.work / 'hardware'
        shutil.copytree(ROOT / 'system/linux-firmware', hardware / 'system/linux-firmware')
        (hardware / 'platforms').mkdir()
        descriptor = hardware / 'platforms/test-arm.toml'
        descriptor.write_text('[firmware]\npublic = ["qcom/a330_pm4.fw"]\n')
        self.assertIn('usr/lib/firmware/qcom/a330_pm4.fw', platform.linux_firmware_files(hardware, 'test-arm'))
        for case, text in {'unknown': '[firmware]\npublic = ["brcm/none.bin"]\n',
                           'outside': '[firmware]\npublic = ["../a330_pm4.fw"]\n',
                           'twice': '[firmware]\npublic = ["qcom/a330_pm4.fw", "qcom/a330_pm4.fw"]\n'}.items():
            with self.subTest(case=case):
                descriptor.write_text(text)
                with self.assertRaises(ValueError):
                    platform.linux_firmware_files(hardware, 'test-arm')
        descriptor.write_text('[firmware]\npublic = ["qcom/a330_pm4.fw"]\n')
        blob = hardware / 'system/linux-firmware/qcom/a330_pm4.fw'
        blob.write_bytes(bytes([blob.read_bytes()[0] ^ 1]) + blob.read_bytes()[1:])
        with self.assertRaisesRegex(ValueError, 'differs from pinned source: qcom/a330_pm4.fw'):
            platform.linux_firmware_files(hardware, 'test-arm')

    def test_unknown_platform_lists_the_known_ones(self):
        with self.assertRaisesRegex(ValueError, 'Unknown platform apple-64k; known: apple-16k, apple-4k'):
            platform.boards('apple-64k')


if __name__ == '__main__':
    unittest.main()
