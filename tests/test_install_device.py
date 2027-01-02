"""install_device.py: the storage fence, and writing orchard's platform layer into a new root."""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tarfile
import tempfile
import unittest
import unittest.mock
from unittest.mock import patch

from orchard.image import platform
from install_files import install_device as D


class StorageFence(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        for name, path in (('STORAGE_FENCE', 'storage-fence'), ('STORAGE_READY', 'storage-ready'),
                           ('STORAGE_FAILED', 'storage-failed')):
            patcher = patch.object(D, name, self.root / path)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_no_wait_outside_the_recovery(self):
        D.wait_for_storage(seconds=0)

    def test_ready_marker_ends_the_wait(self):
        (self.root / 'storage-fence').touch()
        (self.root / 'storage-ready').touch()
        D.wait_for_storage(seconds=0)

    def test_failure_or_timeout_is_storage_unavailable(self):
        (self.root / 'storage-fence').touch()
        with self.assertRaisesRegex(D.InstallError, 'not ready after 0 s') as caught:
            D.wait_for_storage(seconds=0)
        self.assertEqual(caught.exception.code, 'storage-unavailable')
        (self.root / 'storage-failed').write_text('nvme0 never became live\n')
        with self.assertRaisesRegex(D.InstallError, 'nvme0 never became live'):
            D.wait_for_storage(seconds=5)


class PlatformLayer(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.root = self.work / 'root'
        (self.root / 'usr/lib/firmware').mkdir(parents=True)
        (self.root / 'usr/lib/firmware/brcm.bin').write_bytes(b'distro firmware')
        patcher = patch.object(D.os, 'fchown')  # tests do not run as root
        patcher.start()
        self.addCleanup(patcher.stop)

    def layer(self, files):
        path = self.work / 'layer.tar.gz'
        path.unlink(missing_ok=True)
        expanded, _ = platform.write({name: (data, 0o644) for name, data in files.items()}, path)
        data = path.read_bytes()
        return path, {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'expanded_limit': expanded}

    def test_the_layer_lands_next_to_the_root_image(self):
        path, receipt = self.layer({'usr/lib/modules/6.18-orchard/vmlinuz': b'kernel',
                                    'usr/lib/modules/6.18-orchard/dtb/t8010-j71b.dtb': b'dtb',
                                    'usr/lib/firmware/regulatory.db': b'regdb',
                                    'usr/share/alsa/ucm2/Orchard/j71b/HiFi.conf': b'ucm',
                                    'usr/share/alsa/cards/simple-card.conf': b'alsa',
                                    'usr/share/wireplumber/wireplumber.conf.d/50-orchard.conf': b'wp'})
        self.assertEqual(D.install_layer(path, self.root, **receipt), 6)
        self.assertEqual((self.root / 'usr/lib/modules/6.18-orchard/vmlinuz').read_bytes(), b'kernel')
        self.assertEqual((self.root / 'usr/lib/firmware/brcm.bin').read_bytes(), b'distro firmware')
        self.assertEqual(D.kernel_version(self.root), '6.18-orchard')
        self.assertEqual((self.root / 'usr/share/alsa/ucm2/Orchard/j71b/HiFi.conf').read_bytes(), b'ucm')
        self.assertEqual((self.root / 'usr/share/alsa/cards/simple-card.conf').read_bytes(), b'alsa')
        self.assertEqual((self.root / 'usr/share/wireplumber/wireplumber.conf.d/50-orchard.conf').read_bytes(),
                         b'wp')

    def test_executables_keep_their_exec_bit_and_nothing_more(self):
        path = self.work / 'layer.tar.gz'
        expanded, _ = platform.write({'usr/bin/orchard-keyboard': (b'#!/bin/sh\n', 0o755),
                                      'usr/bin/orchard-pair': (b'#!/bin/sh\n', 0o755),
                                      'usr/lib/systemd/system/a-service.service': (b'[Unit]\n', 0o644),
                                      'usr/lib/orchard/setuid': (b'x', 0o4755)}, path)
        data = path.read_bytes()
        D.install_layer(path, self.root, size=len(data), sha256=hashlib.sha256(data).hexdigest(),
                        expanded_limit=expanded)
        mode = lambda name: (self.root / name).stat().st_mode & 0o7777
        self.assertEqual(mode('usr/bin/orchard-keyboard'), 0o755)
        self.assertEqual(mode('usr/bin/orchard-pair'), 0o755)
        self.assertEqual(mode('usr/lib/systemd/system/a-service.service'), 0o644)
        self.assertEqual(mode('usr/lib/orchard/setuid'), 0o755)

    def test_a_file_the_root_image_already_has_is_refused(self):
        path, receipt = self.layer({'usr/lib/firmware/brcm.bin': b'other'})
        with self.assertRaisesRegex(D.InstallError, 'already has /usr/lib/firmware/brcm.bin'):
            D.install_layer(path, self.root, **receipt)
        self.assertEqual((self.root / 'usr/lib/firmware/brcm.bin').read_bytes(), b'distro firmware')

    def test_unowned_paths_are_refused(self):
        for name in ('etc/passwd', 'usr/bin/other', 'usr/bin/orchard-', 'usr/bin/orchard-x/y',
                     'usr/share/alsa/cards/README',
                     'usr/share/alsa/cards/subdir/card.conf', 'usr/share/alsa/cards/.conf'):
            with self.subTest(name=name):
                path, receipt = self.layer({name: b'not a platform file'})
                with self.assertRaises(D.InstallError) as caught:
                    D.install_layer(path, self.root, **receipt)
                self.assertEqual(caught.exception.code, 'unsafe-archive')
                self.assertFalse((self.root / name).exists())

    def test_every_system_default_is_a_platform_layer_path(self):
        # What the platform layer's producer takes from system/defaults, the
        # installer must accept: a new orchard command must not stop installs.
        defaults = Path(__file__).resolve().parents[1] / 'system/defaults'
        names = [path.relative_to(defaults).as_posix() for path in defaults.rglob('*') if path.is_file()]
        self.assertIn('usr/bin/orchard-keyboard', names)
        for name in names:
            with self.subTest(name=name):
                self.assertTrue(D.platform_layer_path(name))

    def test_only_the_planned_bytes(self):
        path, receipt = self.layer({'usr/lib/modules/x/vmlinuz': b'kernel'})
        with self.assertRaises(D.InstallError) as caught:
            D.install_layer(path, self.root, **{**receipt, 'sha256': '0' * 64})
        self.assertEqual(caught.exception.code, 'layer-mismatch')
        with self.assertRaises(D.InstallError) as caught:
            D.install_layer(path, self.root, **{**receipt, 'expanded_limit': 1})
        self.assertEqual(caught.exception.code, 'stream-too-long')


# newuidmap's capability as shadow's package sets it (cap_setuid=ep): vfs_cap_data, revision 2.
SETUID_CAPABILITY = struct.pack('<5I', 0x02000001, 1 << 7, 0, 0, 0)


class RootArchive(unittest.TestCase):
    """The root's tar onto the new root partition: owners, modes and file capabilities."""
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.target = self.work / 'target'
        self.target.mkdir()

    def archive(self, files):
        raw = io.BytesIO()
        with gzip.GzipFile(fileobj=raw, mode='wb') as compressed, tarfile.open(fileobj=compressed, mode='w|') as tar:
            for name, (data, mode, caps) in files.items():
                member = tarfile.TarInfo(name)
                member.size, member.mode = len(data), mode
                if caps is not None:
                    # As GNU tar --xattrs writes it, and tarfile reads it back.
                    member.pax_headers = {D.CAPABILITY: caps.decode('utf-8', 'surrogateescape')}
                tar.addfile(member, io.BytesIO(data))
        return raw.getvalue()

    def test_a_file_keeps_its_capability_after_its_owner(self):
        data = self.archive({'usr/bin/newuidmap': (b'elf', 0o755, SETUID_CAPABILITY),
                             'usr/bin/true': (b'elf', 0o755, None)})
        calls = unittest.mock.Mock()
        with patch.object(D.os, 'fchown', calls.fchown), patch.object(D.os, 'setxattr', calls.setxattr, create=True):
            D.extract(io.BytesIO(data), self.target, size=len(data), sha256=hashlib.sha256(data).hexdigest(),
                      expanded_limit=1 << 20, compression='gzip')
        # One capability, set on the file after its owner (a change of owner clears it), byte for byte.
        names = [name for name, _, _ in calls.mock_calls]
        self.assertEqual(names, ['fchown', 'setxattr', 'fchown'])
        _, (fd, attribute, value), _ = calls.mock_calls[1]
        self.assertEqual((attribute, value), ('security.capability', SETUID_CAPABILITY))
        self.assertEqual((self.target / 'usr/bin/newuidmap').stat().st_mode & 0o7777, 0o755)


PARTUUID = '4d6c1a2b-0000-4000-8000-000000000001'
ENTRY = {'id': 'omarchy', 'title': 'Omarchy', 'options': 'rootwait', 'devicetree': 't8010-j71b.dtb'}


class BootEntries(unittest.TestCase):
    """boot-entries: the installer's entries and every later kernel update's, one script."""
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.root, self.boot = self.work / 'root', self.work / 'boot'
        self.boot.mkdir()
        (self.root / 'etc/orchard').mkdir(parents=True)
        (self.root / D.BOOT_CONFIG).write_text(D.boot_config(ENTRY, PARTUUID, 'aaaa0000-0000-4000-8000-000000000002'))

    def kernel(self, version, image=b'kernel', kept=None):
        source = self.root / 'usr/lib/modules' / version
        (source / 'dtb').mkdir(parents=True)
        for name, data in (('vmlinuz', image), ('initrd', b'initrd ' + version.encode()),
                           ('dtb/t8010-j71b.dtb', b'dtb'), ('dtb/t8010-j171.dtb', b'other'),
                           ('modules.dep', b'')):
            (source / name).write_bytes(data)
        if kept is not None:
            (source / '.orchard-kept').write_text(f'{kept}\n')
        return source

    def script(self, *args):
        return subprocess.run(['sh', str(D.BOOT_ENTRIES), '--root', str(self.root), '--boot', str(self.boot), *args],
                              capture_output=True, text=True, check=True).stdout

    def entries(self):
        return sorted(path.name for path in (self.boot / 'loader/entries').glob('*.conf'))

    def test_the_entry_names_the_kernel_initrd_and_board_dtb(self):
        self.kernel('7.3-orchard')
        D.sync_entries(self.root, self.boot)
        conf = (self.boot / 'loader/entries/omarchy-4d6c1a2b-7.3-orchard.conf').read_text()
        self.assertEqual(conf, 'title Omarchy\nversion 7.3-orchard\nsort-key omarchy\n'
                               'linux /omarchy-4d6c1a2b/7.3-orchard/linux\n'
                               'initrd /omarchy-4d6c1a2b/7.3-orchard/initrd\n'
                               'devicetree /omarchy-4d6c1a2b/7.3-orchard/t8010-j71b.dtb\n'
                               f'options root=PARTUUID={PARTUUID} rw rootwait\narchitecture aa64\n')
        self.assertEqual((self.boot / 'omarchy-4d6c1a2b/7.3-orchard/t8010-j71b.dtb').read_bytes(), b'dtb')
        self.assertEqual((self.boot / 'omarchy-4d6c1a2b/7.3-orchard/linux').read_bytes(), b'kernel')
        self.assertFalse((self.boot / 'omarchy-4d6c1a2b/7.3-orchard/t8010-j171.dtb').exists())
        self.assertEqual(D.check_entry(self.boot, PARTUUID, 't8010-j71b.dtb'), 'omarchy-4d6c1a2b-7.3-orchard.conf')

    def m1n1(self, data, time, devicetrees='t8010-j71b.dtb\n'):
        directory = self.root / 'usr/lib/orchard/m1n1'
        directory.mkdir(parents=True, exist_ok=True)
        (directory / 'BOOT.BIN').write_bytes(data)
        (directory / 'time').write_text(f'{time}\n')
        (directory / 'devicetrees').write_text(devicetrees)

    def test_m1n1_goes_to_the_boot_partition_and_only_a_newer_one_replaces_it(self):
        self.kernel('7.3-orchard')
        stored = self.boot / 'M1N1/BOOT.BIN'
        self.script('sync')
        self.assertFalse(stored.parent.exists())
        self.m1n1(b'first', 1798000000)
        self.script('sync')
        self.assertEqual(stored.read_bytes(), b'first')
        before = stored.stat()
        self.script('sync')
        self.assertEqual((stored.stat().st_ino, stored.stat().st_mtime_ns), (before.st_ino, before.st_mtime_ns))
        self.m1n1(b'older', 1797000000)         # another system on the disk, behind on its updates
        self.script('sync')
        self.assertEqual(stored.read_bytes(), b'first')
        self.m1n1(b'newer', 1799000000)
        self.script('sync')
        self.assertEqual(stored.read_bytes(), b'newer')
        self.assertEqual(sorted(path.name for path in stored.parent.iterdir()), ['BOOT.BIN', 'TIME'])
        stored.write_bytes(b'damaged')          # the same version again repairs it
        self.script('sync')
        self.assertEqual(stored.read_bytes(), b'newer')
        (stored.parent / 'TIME').unlink()       # one put there by hand says no time
        stored.write_bytes(b'by hand')
        self.script('sync')
        self.assertEqual(stored.read_bytes(), b'newer')

    def test_m1n1_goes_to_the_named_boards_also_without_a_boot_partition(self):
        self.kernel('7.3-orchard')
        self.m1n1(b'm1n1', 1798000000, devicetrees='t8010-j71.dtb\nxt8010-j71b.dtb\n')
        self.script('sync')
        self.assertFalse((self.boot / 'M1N1').exists())
        self.m1n1(b'm1n1', 1798000000)
        (self.root / D.BOOT_CONFIG).write_text(D.boot_config(ENTRY, PARTUUID, None))    # no boot partition
        self.script('sync')
        self.assertEqual((self.boot / 'M1N1/BOOT.BIN').read_bytes(), b'm1n1')

    def test_an_m1n1_that_cannot_be_written_fails_no_kernel_update(self):
        self.kernel('7.3-orchard')
        self.m1n1(b'm1n1', 1798000000)
        (self.boot / 'M1N1').write_text('a file in the way')
        self.assertIn('warning: m1n1', self.script('sync'))
        self.assertEqual(self.entries(), ['omarchy-4d6c1a2b-7.3-orchard.conf'])

    def test_a_packed_arm64_kernel_is_stored_unpacked(self):
        image = bytes(56) + b'ARM\x64' + bytes(range(256)) * 400
        self.kernel('7.3-orchard', image=gzip.compress(image))
        self.script('sync')
        linux = self.boot / 'omarchy-4d6c1a2b/7.3-orchard/linux'
        self.assertEqual(linux.read_bytes(), image)
        before = linux.stat()
        self.script('sync')
        self.assertEqual((linux.stat().st_ino, linux.stat().st_mtime_ns), (before.st_ino, before.st_mtime_ns))
        self.assertIn('architecture aa64', (self.boot / 'loader/entries/omarchy-4d6c1a2b-7.3-orchard.conf').read_text())

    def test_a_kernel_stays_packed_where_it_must(self):
        image = bytes(56) + b'ARM\x64' + bytes(4096)
        packed, other = gzip.compress(image), gzip.compress(b'not a kernel' * 20)
        linux = self.boot / 'omarchy-4d6c1a2b/7.3-orchard/linux'
        self.kernel('7.3-orchard', image=other)
        self.script('sync')
        self.assertEqual(linux.read_bytes(), other)
        (self.root / 'usr/lib/modules/7.3-orchard/vmlinuz').write_bytes(packed)
        tools = self.work / 'tools'
        tools.mkdir()
        (tools / 'df').write_text('#!/bin/sh\necho head\necho disk 1000 990 10 99% /boot\n')
        (tools / 'df').chmod(0o755)
        text = D.BOOT_ENTRIES.read_text()
        path = 'export PATH="'
        self.assertEqual(text.count(path), 1)
        script = self.work / 'boot-entries'
        script.write_text(text.replace(path, f'{path}{tools}:'))
        subprocess.run(['sh', str(script), '--root', str(self.root), '--boot', str(self.boot), 'sync'],
                       capture_output=True, text=True, check=True)
        self.assertEqual(linux.read_bytes(), packed)
        # Unpacked already, it stays so on a disk that has become full.
        linux.write_bytes(image)
        subprocess.run(['sh', str(script), '--root', str(self.root), '--boot', str(self.boot), 'sync'],
                       capture_output=True, text=True, check=True)
        self.assertEqual(linux.read_bytes(), image)

    def test_the_system_splash_goes_next_to_its_kernel(self):
        self.kernel('7.3-orchard')
        (self.root / 'usr/share/orchard').mkdir(parents=True)
        (self.root / 'usr/share/orchard/splash').write_bytes(b'OSPL-image')
        self.script('sync')
        self.assertEqual((self.boot / 'omarchy-4d6c1a2b/7.3-orchard/splash').read_bytes(), b'OSPL-image')

    @staticmethod
    def newc(data):
        """{name: (mode, data)} of a newc cpio archive, up to its trailer."""
        files, at = {}, 0
        while True:
            assert data[at:at + 6] == b'070701', data[at:at + 6]
            fields = [int(data[at + 6 + 8 * i:at + 14 + 8 * i], 16) for i in range(13)]
            mode, size, name_size = fields[1], fields[6], fields[11]
            name = data[at + 110:at + 110 + name_size - 1].decode()
            at += -(-(110 + name_size) // 4) * 4
            if name == 'TRAILER!!!':
                return files
            files[name] = (mode, data[at:at + size])
            at += -(-size // 4) * 4

    def test_the_splash_is_in_every_entrys_initrd_too(self):
        # For a screen no boot loader painted, orchard's initrd paints /etc/orchard/splash.
        self.kernel('7.3-orchard')
        self.extra('50-wifi.cpio.gz', b'\x1f\x8b wifi')
        (self.root / 'usr/share/orchard').mkdir(parents=True)
        picture = b'OSPL' + bytes(range(256)) * 3 + b'x'      # any length: padded in the archive
        (self.root / 'usr/share/orchard/splash').write_bytes(picture)
        self.script('sync')
        directory = self.boot / 'omarchy-4d6c1a2b/7.3-orchard'
        conf = self.boot / 'loader/entries/omarchy-4d6c1a2b-7.3-orchard.conf'
        self.assertEqual([line for line in conf.read_text().splitlines() if line.startswith('initrd ')], [
            'initrd /omarchy-4d6c1a2b/7.3-orchard/initrd',
            'initrd /omarchy-4d6c1a2b/7.3-orchard/splash.initrd',
            'initrd /omarchy-4d6c1a2b/7.3-orchard/initrd.d/50-wifi.cpio.gz'])
        # Each part starts at a multiple of 4 bytes of the concatenation.
        initrd = (directory / 'initrd').read_bytes()
        part = (directory / 'splash.initrd').read_bytes()
        pad = -len(initrd) % 4
        self.assertEqual(part[:pad], bytes(pad))
        self.assertEqual(-(len(initrd) + len(part)) % 4,
                         (directory / 'initrd.d/50-wifi.cpio.gz').read_bytes().index(b'\x1f'))
        archive = part[pad:]
        if archive.startswith(b'\x1f\x8b'):
            archive = gzip.decompress(archive)
        self.assertEqual(self.newc(archive), {'etc': (0o40755, b''), 'etc/orchard': (0o40755, b''),
                                              'etc/orchard/splash': (0o100644, picture)})
        # Unchanged on the next sync; gone with the splash.
        before = (directory / 'splash.initrd').stat().st_mtime_ns
        self.script('sync')
        self.assertEqual((directory / 'splash.initrd').stat().st_mtime_ns, before)
        (self.root / 'usr/share/orchard/splash').unlink()
        self.script('sync')
        self.assertFalse((directory / 'splash.initrd').exists())
        self.assertNotIn('splash', conf.read_text())

    def extra(self, name, data):
        (self.root / 'etc/orchard/initrd.d').mkdir(parents=True, exist_ok=True)
        (self.root / 'etc/orchard/initrd.d' / name).write_bytes(data)

    def test_an_empty_or_missing_initrd_d_changes_nothing(self):
        self.kernel('7.3-orchard')
        self.script('sync')
        conf = self.boot / 'loader/entries/omarchy-4d6c1a2b-7.3-orchard.conf'
        before = conf.read_text()
        (self.root / 'etc/orchard/initrd.d').mkdir()
        self.script('sync')
        self.assertEqual(conf.read_text(), before)
        self.assertEqual(sorted(p.name for p in (self.boot / 'omarchy-4d6c1a2b/7.3-orchard').iterdir()),
                         ['initrd', 'linux', 't8010-j71b.dtb'])

    def test_extra_initrd_parts_follow_the_kernels_initrd_in_every_entry(self):
        self.kernel('7.3-orchard')
        self.kernel('7.4-orchard')
        self.extra('50-wifi.cpio.gz', b'\x1f\x8b wifi')
        self.extra('10-net.cpio', b'070701 net')
        self.extra('README', b'notes')                      # neither cpio nor compressed: left out
        self.extra('.hidden.img', b'\x1f\x8b')
        output = self.script('sync')
        self.assertIn('left out', output)
        self.assertIn('README', output)
        for version in ('7.3-orchard', '7.4-orchard'):
            lines = (self.boot / f'loader/entries/omarchy-4d6c1a2b-{version}.conf').read_text().splitlines()
            self.assertEqual([line for line in lines if line.startswith('initrd ')], [
                f'initrd /omarchy-4d6c1a2b/{version}/initrd',
                f'initrd /omarchy-4d6c1a2b/{version}/initrd.d/10-net.cpio',
                f'initrd /omarchy-4d6c1a2b/{version}/initrd.d/50-wifi.cpio.gz'])
            self.assertEqual(lines[4:7], [line for line in lines if line.startswith('initrd ')])
            parts = self.boot / f'omarchy-4d6c1a2b/{version}/initrd.d'
            self.assertEqual(sorted(p.name for p in parts.iterdir()), ['10-net.cpio', '50-wifi.cpio.gz'])
            # Each part starts at a multiple of 4 bytes of the concatenation, padded with zeros.
            initrd = (self.boot / f'omarchy-4d6c1a2b/{version}/initrd').read_bytes()
            net = (parts / '10-net.cpio').read_bytes()
            wifi = (parts / '50-wifi.cpio.gz').read_bytes()
            self.assertEqual((len(initrd), len(net)), (18, 12))
            self.assertEqual(net, bytes(2) + b'070701 net')
            self.assertEqual(wifi, bytes(2) + b'\x1f\x8b wifi')

    def test_a_removed_part_leaves_every_entry_and_the_boot_partition(self):
        self.kernel('7.3-orchard')
        self.extra('10-net.cpio.gz', b'\x1f\x8b net')
        self.extra('50-wifi.cpio.gz', b'\x1f\x8b wifi')
        self.script('sync')
        conf = self.boot / 'loader/entries/omarchy-4d6c1a2b-7.3-orchard.conf'
        parts = self.boot / 'omarchy-4d6c1a2b/7.3-orchard/initrd.d'
        (self.root / 'etc/orchard/initrd.d/10-net.cpio.gz').unlink()
        self.script('sync')
        self.assertNotIn('10-net', conf.read_text())
        self.assertEqual([p.name for p in parts.iterdir()], ['50-wifi.cpio.gz'])
        shutil.rmtree(self.root / 'etc/orchard/initrd.d')
        self.script('sync')
        self.assertFalse(parts.exists())
        self.assertEqual(conf.read_text().count('initrd '), 1)

    def test_a_32_bit_zimage_is_an_arm_entry(self):
        self.kernel('6.12', image=bytes(0x24) + b'\x18\x28\x6f\x01' + bytes(16))
        self.script('sync')
        self.assertIn('architecture arm\n', (self.boot / 'loader/entries/omarchy-4d6c1a2b-6.12.conf').read_text())

    def test_gone_kernels_lose_their_entries_and_other_systems_keep_theirs(self):
        self.kernel('7.3-orchard')
        self.kernel('7.4-orchard')
        self.script('sync')
        self.assertEqual(self.entries(), ['omarchy-4d6c1a2b-7.3-orchard.conf', 'omarchy-4d6c1a2b-7.4-orchard.conf'])
        other = self.boot / 'loader/entries/omarchy-99999999-7.3-orchard.conf'
        other.write_text('linux /omarchy-99999999/7.3-orchard/linux\noptions root=PARTUUID=99999999-x rw\n')
        (self.boot / 'omarchy-99999999/7.3-orchard').mkdir(parents=True)
        (self.boot / 'omarchy-99999999/7.3-orchard/linux').write_bytes(b'theirs')
        # Same token, another root (a copied entry): not this system's either.
        copied = self.boot / 'loader/entries/omarchy-4d6c1a2b-6.0.conf'
        copied.write_text('version 6.0\nlinux /omarchy-4d6c1a2b/6.0/linux\noptions root=PARTUUID=elsewhere rw\n')
        shutil.rmtree(self.root / 'usr/lib/modules/7.3-orchard')
        output = self.script('sync')
        self.assertIn('removed the entry omarchy-4d6c1a2b-7.3-orchard.conf', output)
        self.assertEqual(self.entries(), ['omarchy-4d6c1a2b-6.0.conf', 'omarchy-4d6c1a2b-7.4-orchard.conf',
                                          'omarchy-99999999-7.3-orchard.conf'])
        self.assertFalse((self.boot / 'omarchy-4d6c1a2b/7.3-orchard').exists())
        self.assertEqual((self.boot / 'omarchy-99999999/7.3-orchard/linux').read_bytes(), b'theirs')

    def dtb(self, *compatibles, nop=False):
        """A flattened device tree whose root has these compatibles, after other properties."""
        strings = b'#address-cells\0model\0compatible\0'
        def prop(value, name):
            return struct.pack('>III', 3, len(value), name) + value + b'\0' * (-len(value) % 4)
        body = struct.pack('>I', 1) + b'\0' * 4 + prop(struct.pack('>I', 2), 0) + prop(b'Apple iPad\0', 15)
        body += struct.pack('>I', 4) if nop else b''
        body += prop(b''.join(c.encode() + b'\0' for c in compatibles), 21)
        body += struct.pack('>I', 1) + b'cpus\0\0\0\0' + struct.pack('>III', 2, 2, 9)
        header = struct.pack('>10I', 0xd00dfeed, 40 + len(body) + len(strings), 40, 40 + len(body), 40, 17, 16, 0,
                             len(strings), len(body))
        return header + body + strings

    def screens(self, *entries):
        path = self.root / 'usr/lib/orchard/screens.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'schema': 1, 'units': 'scale: pixels per point, of a panel', 'screens': list(entries)},
                                   indent=1) + '\n')

    def options(self):
        conf = (self.boot / 'loader/entries/omarchy-4d6c1a2b-7.3-orchard.conf').read_text()
        return next(line for line in conf.splitlines() if line.startswith('options ')).removeprefix('options ')

    def test_a_screen_of_scale_two_or_more_gets_the_large_console_font(self):
        source = self.kernel('7.3-orchard')
        (source / 'dtb/t8010-j71b.dtb').write_bytes(self.dtb('apple,j71b', 'apple,t8010', 'apple,arm-platform', nop=True))
        self.screens({'compatible': 'apple,d22', 'scale': 3, 'width': 1125, 'height': 2436,
                      'notch': {'left': 226, 'right': 911, 'bottom': 90}, 'outline': 'M0 0 L1 0 Z'},
                     {'compatible': 'apple,j71b', 'scale': 2, 'width': 1536, 'height': 2048})
        self.script('sync')
        self.assertEqual(self.options(), f'root=PARTUUID={PARTUUID} rw rootwait fbcon=font:TER16x32')
        # Again: one font, and the system's own options keep theirs.
        self.script('sync')
        self.assertEqual(self.options(), f'root=PARTUUID={PARTUUID} rw rootwait fbcon=font:TER16x32')
        self.assertNotIn('fbcon', (self.root / D.BOOT_CONFIG).read_text())

    def test_a_scale_one_unknown_or_chosen_font_keeps_the_options(self):
        source = self.kernel('7.3-orchard')
        dtb = source / 'dtb/t8010-j71b.dtb'
        plain = f'root=PARTUUID={PARTUUID} rw rootwait'
        self.script('sync')                                    # no screens.json, no device tree
        self.assertEqual(self.options(), plain)
        self.screens({'compatible': 'apple,j71b', 'scale': 1})
        dtb.write_bytes(self.dtb('apple,j71b', 'apple,t8010'))
        self.script('sync')
        self.assertEqual(self.options(), plain)
        self.screens({'compatible': 'apple,j72b', 'scale': 2})  # another board's screen
        self.script('sync')
        self.assertEqual(self.options(), plain)
        self.screens({'compatible': 'apple,t8010', 'scale': 2.5})  # by the chip's compatible too, any number
        self.script('sync')
        self.assertEqual(self.options(), plain + ' fbcon=font:TER16x32')
        config = self.root / D.BOOT_CONFIG
        config.write_text(config.read_text().replace('rootwait', 'rootwait fbcon=font:VGA8x16'))
        self.script('sync')
        self.assertEqual(self.options(), plain + ' fbcon=font:VGA8x16')

    def test_a_kernel_without_the_board_dtb_gets_no_entry(self):
        source = self.kernel('7.3-orchard')
        (source / 'dtb/t8010-j71b.dtb').unlink()
        self.assertIn('t8010-j71b.dtb is missing', self.script('sync'))
        self.assertFalse((self.boot / 'loader/entries').exists() and self.entries())

    def test_an_upgrade_keeps_the_previous_kernel_and_prunes_to_two(self):
        self.kernel('7.3-orchard')
        self.script('sync')
        # pacman: save before, then the old version's files go and the new one's come.
        self.script('save')
        shutil.rmtree(self.root / 'usr/lib/modules/7.3-orchard')
        self.kernel('7.4-orchard')
        self.assertIn('keeping 7.3-orchard as the fallback kernel', self.script('sync'))
        modules = self.root / 'usr/lib/modules'
        self.assertTrue((modules / '7.3-orchard/.orchard-kept').is_file())
        self.assertEqual((modules / '7.3-orchard/initrd').read_bytes(), b'initrd 7.3-orchard')
        self.assertFalse((modules / '.orchard-saved').exists())
        self.assertEqual(self.entries(), ['omarchy-4d6c1a2b-7.3-orchard.conf', 'omarchy-4d6c1a2b-7.4-orchard.conf'])
        # The next upgrade keeps 7.4 and drops 7.3, which this script kept.
        self.script('save')
        shutil.rmtree(modules / '7.4-orchard')
        self.kernel('7.5-orchard')
        self.script('sync')
        self.assertEqual(sorted(p.name for p in modules.iterdir()), ['7.4-orchard', '7.5-orchard'])
        self.assertEqual(self.entries(), ['omarchy-4d6c1a2b-7.4-orchard.conf', 'omarchy-4d6c1a2b-7.5-orchard.conf'])
        self.assertFalse((self.boot / 'omarchy-4d6c1a2b/7.3-orchard').exists())

    def test_the_same_version_replaced_in_place_is_not_kept_twice(self):
        self.kernel('7.3-orchard')
        self.script('save')
        (self.root / 'usr/lib/modules/7.3-orchard/vmlinuz').unlink()
        (self.root / 'usr/lib/modules/7.3-orchard/vmlinuz').write_bytes(b'rebuilt')
        self.script('sync')
        self.assertFalse((self.root / 'usr/lib/modules/7.3-orchard/.orchard-kept').exists())
        self.assertEqual((self.boot / 'omarchy-4d6c1a2b/7.3-orchard/linux').read_bytes(), b'rebuilt')

    def test_only_kept_kernels_are_ever_removed(self):
        self.kernel('7.1-orchard', kept=100)
        self.kernel('7.2-orchard', kept=200)
        self.kernel('7.3-orchard')
        self.kernel('7.4-orchard')
        self.script('sync')
        self.assertEqual(sorted(p.name for p in (self.root / 'usr/lib/modules').iterdir()),
                         ['7.3-orchard', '7.4-orchard'])
        self.kernel('7.1-orchard', kept=100)
        self.kernel('7.2-orchard', kept=200)
        shutil.rmtree(self.root / 'usr/lib/modules/7.4-orchard')
        self.script('sync')
        self.assertEqual(sorted(p.name for p in (self.root / 'usr/lib/modules').iterdir()),
                         ['7.2-orchard', '7.3-orchard'])

    def test_save_does_nothing_on_a_system_orchard_did_not_install(self):
        (self.root / D.BOOT_CONFIG).unlink()
        self.kernel('7.3-orchard')
        self.script('save')
        self.assertFalse((self.root / 'usr/lib/modules/.orchard-saved').exists())

    def test_default_names_this_system_and_keeps_the_other_lines(self):
        self.kernel('7.3-orchard')
        self.script('default')
        self.assertEqual((self.boot / 'loader/loader.conf').read_text(), 'default omarchy-4d6c1a2b-*\n')
        (self.boot / 'loader/loader.conf').write_text('timeout 3\ndefault other-*\n# note\n')
        self.script('default')
        self.assertEqual((self.boot / 'loader/loader.conf').read_text(),
                         'timeout 3\ndefault omarchy-4d6c1a2b-*\n# note\n')

    def test_a_config_without_a_root_is_refused(self):
        (self.root / D.BOOT_CONFIG).write_text('token=omarchy-4d6c1a2b\ndevicetree=t8010-j71b.dtb\noptions=rw\n')
        self.kernel('7.3-orchard')
        result = subprocess.run(['sh', str(D.BOOT_ENTRIES), '--root', str(self.root), '--boot', str(self.boot), 'sync'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('options lack root=PARTUUID=', result.stderr)

    def test_the_config_holds_what_every_entry_needs(self):
        self.assertEqual((self.root / D.BOOT_CONFIG).read_text().splitlines()[1:], [
            'token=omarchy-4d6c1a2b', 'title=Omarchy', 'sort_key=omarchy', 'devicetree=t8010-j71b.dtb',
            f'options=root=PARTUUID={PARTUUID} rw rootwait', 'boot_partuuid=aaaa0000-0000-4000-8000-000000000002'])
        with self.assertRaises(D.InstallError):
            D.boot_config({**ENTRY, 'title': 'two\nlines'}, PARTUUID, None)


KLTE = {'id': 'omarchy', 'title': 'Omarchy', 'options': 'rootwait msm.vram=192m',
        'devicetree': 'qcom-msm8974pro-samsung-klte.dtb', 'loader': 'extlinux'}


class Extlinux(unittest.TestCase):
    """loader=extlinux (lk2nd): /extlinux/extlinux.conf made from the entries on every sync and default."""
    script, extra = BootEntries.script, BootEntries.extra

    def setUp(self):
        BootEntries.setUp(self)
        (self.root / D.BOOT_CONFIG).write_text(D.boot_config(KLTE, PARTUUID, 'aaaa0000-0000-4000-8000-000000000003'))

    def kernel(self, version, image=b'kernel', kept=None):
        source = BootEntries.kernel(self, version, image, kept)
        (source / 'dtb/qcom-msm8974pro-samsung-klte.dtb').write_bytes(b'klte dtb')
        return source

    def conf(self):
        return (self.boot / 'extlinux/extlinux.conf').read_text()

    def test_the_config_names_the_loader(self):
        self.assertIn('loader=extlinux', (self.root / D.BOOT_CONFIG).read_text().splitlines())
        with self.assertRaises(D.InstallError):
            D.boot_config({**KLTE, 'loader': 'grub'}, PARTUUID, None)

    def test_lk2nd_gets_the_entry_with_its_device_tree_by_path(self):
        self.kernel('6.18-orchard')
        self.script('sync')
        self.script('default')
        token = 'omarchy-4d6c1a2b/6.18-orchard'
        self.assertEqual(self.conf().splitlines()[1:], [
            'default omarchy-4d6c1a2b-6.18-orchard',
            'label omarchy-4d6c1a2b-6.18-orchard',
            f'    linux /{token}/linux',
            f'    initrd /{token}/initrd',
            f'    fdt /{token}/qcom-msm8974pro-samsung-klte.dtb',
            f'    append root=PARTUUID={PARTUUID} rw rootwait msm.vram=192m'])
        self.assertEqual(D.check_extlinux(self.boot, PARTUUID), 'omarchy-4d6c1a2b-6.18-orchard')

    def test_the_newest_kernel_is_the_default_and_a_gone_one_leaves(self):
        self.kernel('6.9-orchard')
        self.kernel('6.18-orchard')
        self.script('default')
        self.script('sync')
        lines = self.conf().splitlines()
        self.assertEqual(lines[1], 'default omarchy-4d6c1a2b-6.18-orchard')
        self.assertEqual([line for line in lines if line.startswith('label')],
                         ['label omarchy-4d6c1a2b-6.18-orchard', 'label omarchy-4d6c1a2b-6.9-orchard'])
        shutil.rmtree(self.root / 'usr/lib/modules/6.18-orchard')
        self.script('sync')
        self.assertEqual(self.conf().splitlines()[1], 'default omarchy-4d6c1a2b-6.9-orchard')
        self.assertNotIn('6.18', self.conf())

    def test_extra_parts_are_joined_into_the_one_initrd_lk2nd_loads(self):
        self.kernel('6.18-orchard')
        self.extra('10-net.cpio', b'070701 net')
        self.script('sync')
        directory = self.boot / 'omarchy-4d6c1a2b/6.18-orchard'
        self.assertIn('    initrd /omarchy-4d6c1a2b/6.18-orchard/initrd.extlinux', self.conf().splitlines())
        self.assertEqual((directory / 'initrd.extlinux').read_bytes(),
                         (directory / 'initrd').read_bytes() + (directory / 'initrd.d/10-net.cpio').read_bytes())
        shutil.rmtree(self.root / 'etc/orchard/initrd.d')
        self.script('sync')
        self.assertFalse((directory / 'initrd.extlinux').exists())
        self.assertIn('    initrd /omarchy-4d6c1a2b/6.18-orchard/initrd', self.conf().splitlines())

    def test_a_config_whose_default_is_another_root_or_a_missing_file_is_refused(self):
        self.kernel('6.18-orchard')
        self.script('sync')
        with self.assertRaises(D.InstallError):
            D.check_extlinux(self.boot, '00000000-0000-4000-8000-000000000000')
        (self.boot / 'omarchy-4d6c1a2b/6.18-orchard/qcom-msm8974pro-samsung-klte.dtb').unlink()
        with self.assertRaises(D.InstallError):
            D.check_extlinux(self.boot, PARTUUID)

    def test_a_system_without_the_loader_gets_no_extlinux(self):
        (self.root / D.BOOT_CONFIG).write_text(D.boot_config(ENTRY, PARTUUID, None))
        self.kernel('6.18-orchard')
        self.script('sync')
        self.assertFalse((self.boot / 'extlinux').exists())

    def test_the_boot_partition_is_made_ext2_as_lk2nd_reads_it(self):
        with patch.object(D, 'run') as run:
            D.format_boot('/dev/mmcblk0p24', {'fs_uuid': 'bbbb0000-0000-4000-8000-000000000004'})
        self.assertEqual(run.call_args.args, ('mke2fs', '-F', '-q', '-t', 'ext2', '-b', '4096', '-O',
                                              'none,filetype,sparse_super,large_file',
                                              '-U', 'bbbb0000-0000-4000-8000-000000000004', '-L', 'boot',
                                              '/dev/mmcblk0p24'))


class RemoveOldEntries(unittest.TestCase):
    def test_entries_of_roots_that_are_gone_and_the_files_only_they_name(self):
        with tempfile.TemporaryDirectory() as directory:
            boot = Path(directory)
            (boot / 'loader/entries').mkdir(parents=True)
            (boot / 'omarchy-4d6c1a2b/7.3').mkdir(parents=True)
            (boot / 'omarchy-4d6c1a2b/7.3/linux').write_bytes(b'k')
            (boot / 'loader/entries/omarchy-4d6c1a2b-7.3.conf').write_text(
                f'linux /omarchy-4d6c1a2b/7.3/linux\noptions root=PARTUUID={PARTUUID} rw\n')
            other = boot / 'loader/entries/other.conf'
            other.write_text('linux /shared/linux\noptions root=PARTUUID=other\n')
            (boot / 'shared').mkdir()
            (boot / 'shared/linux').write_bytes(b'k')
            elsewhere = boot / 'loader/entries/by-label.conf'
            elsewhere.write_text('linux /shared/linux\noptions root=LABEL=other\n')
            self.assertEqual(D.remove_old_entries(boot, {'OTHER'}), ['omarchy-4d6c1a2b-7.3.conf'])
            self.assertFalse((boot / 'omarchy-4d6c1a2b').exists())
            self.assertTrue((boot / 'shared/linux').exists())
            # An entry an earlier install left for a root that is gone goes too; one named another way stays.
            self.assertEqual(D.remove_old_entries(boot, {'new-root'}), ['other.conf'])
            self.assertTrue(elsewhere.exists())
            self.assertTrue((boot / 'shared/linux').exists())


class KernelPackageRecord(unittest.TestCase):
    """orchard#404: the installed system says which kernel package it got, next to its release."""

    def root(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        (root / 'etc/orchard').mkdir(parents=True)
        (root / 'etc/orchard/release.json').write_text('{"protocol": 1, "release": "0.5.0"}')
        return root

    def test_pacman_names_the_package_that_owns_the_kernel(self):
        root = self.root()
        local = root / 'var/lib/pacman/local'
        for name, version, files in (('bash', '5.2-1', 'usr/bin/bash'),
                                     ('linux-orchard-dev-apple-16k', '20261213.0949-1',
                                      'usr/lib/modules/7.0.0-orchard/\nusr/lib/modules/7.0.0-orchard/vmlinuz')):
            entry = local / f'{name}-{version}'
            entry.mkdir(parents=True)
            (entry / 'desc').write_text(f'%NAME%\n{name}\n\n%VERSION%\n{version}\n\n%ARCH%\naarch64\n\n')
            (entry / 'files').write_text(f'%FILES%\nusr/\n{files}\n\n')
        package = {'name': 'linux-orchard-dev-apple-16k', 'version': '20261213.0949-1'}
        self.assertEqual(D.record_kernel_package(root, '7.0.0-orchard'), package)
        self.assertEqual(json.loads((root / 'etc/orchard/release.json').read_text()),
                         {'protocol': 1, 'release': '0.5.0', 'kernel_package': package})

    def test_apk_names_the_package_that_owns_the_kernel(self):
        root = self.root()
        (root / 'lib/apk/db').mkdir(parents=True)
        (root / 'lib/apk/db/installed').write_text(
            'C:Q1x\nP:busybox\nV:1.37.0-r0\nF:bin\nR:busybox\n\n'
            'C:Q1y\nP:linux-orchard-apple-16k\nV:0.4.0-r0\nF:usr/lib/modules/7.0.0-orchard\nR:vmlinuz\n\n')
        self.assertEqual(D.record_kernel_package(root, '7.0.0-orchard'),
                         {'name': 'linux-orchard-apple-16k', 'version': '0.4.0-r0'})

    def test_dpkg_names_the_package_that_owns_the_kernel(self):
        root = self.root()
        info = root / 'var/lib/dpkg/info'
        info.mkdir(parents=True)
        (info / 'bash.list').write_text('/.\n/usr\n/usr/bin\n/usr/bin/bash\n')
        (info / 'linux-orchard-dev-apple-16k.list').write_text(
            '/.\n/usr\n/usr/lib/modules/7.0.0-orchard\n/usr/lib/modules/7.0.0-orchard/vmlinuz\n')
        (info / 'linux-orchard-dev-apple-4k.list').write_text('/usr/lib/modules/7.0.0-orchard/vmlinuz\n')
        (root / 'var/lib/dpkg/status').write_text(
            'Package: bash\nStatus: install ok installed\nArchitecture: arm64\nVersion: 5.2.37-2\n\n'
            'Package: linux-orchard-dev-apple-4k\nStatus: deinstall ok config-files\nVersion: 20261213.0949-1\n\n'
            'Package: linux-orchard-dev-apple-16k\nStatus: install ok installed\nArchitecture: arm64\n'
            'Version: 20261214.0605-1\nDescription: the kernel\n continued line\n')
        self.assertEqual(D.record_kernel_package(root, '7.0.0-orchard'),
                         {'name': 'linux-orchard-dev-apple-16k', 'version': '20261214.0605-1'})
        self.assertIsNone(D.kernel_package(root, '7.1.0-orchard'))

    def test_rpm_names_the_package_that_owns_the_kernel(self):
        root = self.root()
        (root / 'usr/bin').mkdir(parents=True)
        (root / 'usr/bin/rpm').write_text('')
        with patch.object(D, 'run', return_value=b'linux-orchard-dev-apple-16k 20261214.0605-1\n') as run:
            self.assertEqual(D.record_kernel_package(root, '7.0.0-orchard'),
                             {'name': 'linux-orchard-dev-apple-16k', 'version': '20261214.0605-1'})
        # The root's own rpm reads its database: the installer has none.
        run.assert_called_once_with('chroot', str(root), 'rpm', '-q', '--qf', '%{NAME} %{VERSION}-%{RELEASE}\\n',
                                    '-f', '/usr/lib/modules/7.0.0-orchard/vmlinuz', timeout=120)
        # Owned by no package (the layer's files went in): rpm fails, nothing is recorded.
        with patch.object(D, 'run', side_effect=D.InstallError('command-failed', 'rpm: not owned')):
            self.assertIsNone(D.kernel_package(root, '7.0.0-orchard'))

    def test_the_layers_files_record_no_package_and_a_root_without_a_record_is_left_alone(self):
        root = self.root()
        self.assertIsNone(D.record_kernel_package(root, '7.0.0-orchard'))
        self.assertIsNone(json.loads((root / 'etc/orchard/release.json').read_text())['kernel_package'])
        (root / 'etc/orchard/release.json').unlink()
        self.assertIsNone(D.record_kernel_package(root, '7.0.0-orchard'))
        self.assertFalse((root / 'etc/orchard/release.json').exists())


class Timezone(unittest.TestCase):
    def test_links_an_existing_zone_and_ignores_others(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'etc').mkdir()
            (root / 'usr/share/zoneinfo/Asia').mkdir(parents=True)
            (root / 'usr/share/zoneinfo/Asia/Makassar').write_bytes(b'TZif')
            (root / 'etc/localtime').symlink_to('../usr/share/zoneinfo/UTC')
            self.assertEqual(D.set_timezone(root, 'Asia/Makassar'), 'Asia/Makassar')
            self.assertEqual(os.readlink(root / 'etc/localtime'), '../usr/share/zoneinfo/Asia/Makassar')
            for zone in (None, 'Mars/Olympus', '../../etc/passwd', 'Asia/../x'):
                self.assertIsNone(D.set_timezone(root, zone))
            self.assertEqual(os.readlink(root / 'etc/localtime'), '../usr/share/zoneinfo/Asia/Makassar')


class UnitId(unittest.TestCase):
    def test_the_install_systems_unit_id_goes_into_the_root_and_nothing_else_does(self):
        with tempfile.TemporaryDirectory() as d:
            root, said = Path(d) / 'root', Path(d) / 'unit-id'
            # No unit id said (a board with a serial number, an older install system).
            D.keep_unit_id(root, said)
            self.assertFalse((root / 'etc/orchard/unit-id').exists())
            for text in ('818ab817bda5\n', 'not-an-id', '818ab817bda5ff'):
                said.write_text(text)
                D.keep_unit_id(root, said)
            self.assertEqual((root / 'etc/orchard/unit-id').read_text(), '818ab817bda5\n')


if __name__ == '__main__':
    unittest.main()


class Firmware(unittest.TestCase):
    """The firmware bundle: the board's firmware for everyone, the phone's own files for root only."""

    def bundle(self, files, private=None):
        import io
        import tarfile
        meta = {'files': {}, 'profile': 'n69u', 'schema': 1}
        if private is not None:
            meta['private'] = private
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode='w:gz') as archive:
            for name, data in sorted({**files, 'mixin.json': json.dumps(meta).encode()}.items()):
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o600
                archive.addfile(info, io.BytesIO(data))
        return raw.getvalue()

    def install(self, data):
        import io
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        (root / 'usr/lib').mkdir(parents=True)
        (root / 'lib').symlink_to('usr/lib')
        owners = []
        with patch.object(D.os, 'fchown', lambda fd, uid, gid: owners.append((uid, gid))):
            count = D.install_firmware(io.BytesIO(data), root, size=len(data), sha256=hashlib.sha256(data).hexdigest())
        self.assertTrue(owners and all(owner == (0, 0) for owner in owners))
        return root, count

    def mode(self, path):
        return path.stat().st_mode & 0o777

    def test_the_phones_own_files_are_roots_alone(self):
        own = ['lib/firmware/apple/mav10/bbticket.der', 'lib/firmware/apple/mav10/efs1.bin']
        root, count = self.install(self.bundle({'lib/firmware/brcm/wifi.bin': b'wifi',
                                                own[0]: b'ticket', own[1]: b'efs'}, private=own))
        self.assertEqual(count, 3)
        self.assertEqual(self.mode(root / 'usr/lib/firmware/brcm/wifi.bin'), 0o644)
        self.assertEqual(self.mode(root / 'usr/lib/firmware/brcm'), 0o755)
        self.assertEqual(self.mode(root / 'usr/lib/firmware/apple/mav10'), 0o700)
        self.assertEqual(self.mode(root / 'usr/lib/firmware/apple'), 0o755)
        for name in own:
            self.assertEqual(self.mode(root / 'usr' / name), 0o600)
        self.assertEqual((root / 'usr/lib/firmware/apple/mav10/bbticket.der').read_bytes(), b'ticket')

    def test_a_private_file_beside_the_boards_firmware_does_not_close_the_directory(self):
        own = ['lib/firmware/apple/aop-als-cal.bin', 'lib/firmware/apple/mav10/efs1.bin']
        root, count = self.install(self.bundle({'lib/firmware/apple/aop.bin': b'aop',
                                                own[0]: b'calibration', own[1]: b'efs'}, private=own))
        self.assertEqual(count, 3)
        self.assertEqual(self.mode(root / 'usr/lib/firmware/apple'), 0o755)
        self.assertEqual(self.mode(root / 'usr/lib/firmware/apple/aop.bin'), 0o644)
        self.assertEqual(self.mode(root / 'usr/lib/firmware/apple/aop-als-cal.bin'), 0o600)
        self.assertEqual(self.mode(root / 'usr/lib/firmware/apple/mav10'), 0o700)

    def test_a_bundle_without_private_files_stays_readable(self):
        root, count = self.install(self.bundle({'lib/firmware/brcm/wifi.bin': b'wifi'}))
        self.assertEqual(count, 1)
        self.assertEqual(self.mode(root / 'usr/lib/firmware/brcm/wifi.bin'), 0o644)
