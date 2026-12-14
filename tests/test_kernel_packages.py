"""The kernel as the root's own package: installed by the root's package manager."""
import hashlib
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest import mock

from orchard.image import platform
from install_files import install_device as D


def tar(files, end=True):
    data = io.BytesIO()
    archive = tarfile.open(fileobj=data, mode='w')
    for name, content in files.items():
        member = tarfile.TarInfo(name)
        member.size = len(content)
        archive.addfile(member, io.BytesIO(content))
    if end:
        archive.close()
    return data.getvalue()


class Install(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.root = self.work / 'root'
        (self.root / 'usr/lib').mkdir(parents=True)
        self.layer = self.work / 'platform.tar.gz'
        platform.write({'usr/lib/modules/7.3/vmlinuz': (b'kernel', 0o644)}, self.layer)
        data = self.layer.read_bytes()
        self.receipt = {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(), 'expanded_limit': 1 << 20}
        self.package = self.work / 'linux-orchard-apple-16k-0.4.0-1-aarch64.pkg.tar.zst'
        self.package.write_bytes(b'package')
        self.plan = {'path': str(self.package), 'base': 'pacman', 'bytes': 7,
                     'sha256': hashlib.sha256(b'package').hexdigest()}

    def test_the_roots_pacman_installs_the_uploaded_package(self):
        (self.root / 'usr/bin').mkdir(parents=True)
        (self.root / 'usr/bin/pacman').write_text('')
        with mock.patch.object(D, 'run') as run:
            result = D.install_kernel(self.layer, self.root, **self.receipt, package=self.plan)
        self.assertEqual(result, {'package': self.package.name, 'base': 'pacman'})
        run.assert_called_once_with('chroot', str(self.root), 'pacman', '-U', '--noconfirm',
                                    '--config', '/var/tmp/orchard-pacman.conf',
                                    '/var/tmp/' + self.package.name, timeout=900)
        self.assertFalse((self.root / 'var/tmp' / self.package.name).exists())
        self.assertFalse((self.root / 'var/tmp/orchard-pacman.conf').exists())
        self.assertFalse((self.root / 'usr/lib/modules').exists())

    def test_pacman_install_keeps_options_and_skips_signed_sync_repos(self):
        (self.root / 'usr/bin').mkdir(parents=True)
        (self.root / 'usr/bin/pacman').write_text('')
        (self.root / 'etc').mkdir(parents=True)
        (self.root / 'etc/pacman.conf').write_text(
            '[options]\n'
            'HoldPkg = pacman glibc\n'
            'Architecture = armv7h\n'
            'SigLevel = Required DatabaseOptional\n'
            'LocalFileSigLevel = Optional\n'
            '\n'
            '[orchard]\n'
            'SigLevel = Required DatabaseOptional\n'
            'Server = https://github.com/OrchardLinux/packages/releases/download/orchard-$arch\n'
            '\n'
            '[core]\n'
            'Include = /etc/pacman.d/mirrorlist\n'
        )
        seen = {}

        def capture(*argv, **kwargs):
            seen['argv'] = argv
            seen['config'] = (self.root / 'var/tmp/orchard-pacman.conf').read_text()

        with mock.patch.object(D, 'run', side_effect=capture):
            D.install_kernel(self.layer, self.root, **self.receipt, package=self.plan)
        self.assertIn('Architecture = armv7h', seen['config'])
        self.assertIn('HoldPkg = pacman glibc', seen['config'])
        self.assertIn('SigLevel = Never', seen['config'])
        self.assertIn('LocalFileSigLevel = Never', seen['config'])
        self.assertNotIn('[orchard]', seen['config'])
        self.assertNotIn('[core]', seen['config'])
        self.assertNotIn('Required', seen['config'])
        self.assertFalse((self.root / 'var/tmp/orchard-pacman.conf').exists())

    def test_the_roots_dpkg_installs_the_uploaded_package(self):
        (self.root / 'usr/bin').mkdir(parents=True)
        (self.root / 'usr/bin/dpkg').write_text('')
        deb = self.work / 'linux-orchard-dev-apple-16k_20261214.0605-1_arm64.deb'
        deb.write_bytes(b'package')
        with mock.patch.object(D, 'run') as run:
            result = D.install_kernel(self.layer, self.root, **self.receipt,
                                      package={**self.plan, 'path': str(deb), 'base': 'dpkg'})
        self.assertEqual(result, {'package': deb.name, 'base': 'dpkg'})
        run.assert_called_once_with('chroot', str(self.root), 'dpkg', '-i', '/var/tmp/' + deb.name, timeout=900)
        self.assertFalse((self.root / 'var/tmp' / deb.name).exists())
        self.assertFalse(deb.exists())

    def test_the_roots_rpm_installs_the_uploaded_package(self):
        (self.root / 'usr/bin').mkdir(parents=True)
        (self.root / 'usr/bin/rpm').write_text('')
        package = self.work / 'linux-orchard-dev-apple-16k-20261214.0605-1.aarch64.rpm'
        package.write_bytes(b'package')
        with mock.patch.object(D, 'run') as run:
            result = D.install_kernel(self.layer, self.root, **self.receipt,
                                      package={**self.plan, 'path': str(package), 'base': 'rpm'})
        self.assertEqual(result, {'package': package.name, 'base': 'rpm'})
        run.assert_called_once_with('chroot', str(self.root), 'rpm', '-i', '--nodeps', '/var/tmp/' + package.name,
                                    timeout=900)
        self.assertFalse((self.root / 'var/tmp' / package.name).exists())
        self.assertFalse(package.exists())

    def test_each_root_names_its_package_manager(self):
        self.assertIsNone(D.root_base(self.root))
        # A Debian root with Debian's rpm package stays a dpkg root.
        for path, base in (('usr/bin/rpm', 'rpm'), ('usr/bin/dpkg', 'dpkg'), ('sbin/apk', 'apk'),
                           ('usr/bin/pacman', 'pacman')):
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            (self.root / path).write_text('')
            self.assertEqual(D.root_base(self.root), base)

    def test_a_package_for_another_base_or_other_bytes_is_refused(self):
        with self.assertRaisesRegex(D.InstallError, 'no pacman'):
            D.install_kernel(self.layer, self.root, **self.receipt, package=self.plan)
        (self.root / 'usr/bin').mkdir(parents=True)
        (self.root / 'usr/bin/pacman').write_text('')
        with self.assertRaisesRegex(D.InstallError, 'differs from the plan'):
            D.install_kernel(self.layer, self.root, **self.receipt, package={**self.plan, 'sha256': '0' * 64})

    def test_without_a_package_the_layers_files_go_in(self):
        with mock.patch.object(D.os, 'fchown'):
            self.assertEqual(D.install_kernel(self.layer, self.root, **self.receipt), {'files': 1})
        self.assertEqual((self.root / 'usr/lib/modules/7.3/vmlinuz').read_bytes(), b'kernel')


if __name__ == '__main__':
    unittest.main()
