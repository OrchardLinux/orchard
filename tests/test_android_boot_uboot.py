"""android-boot, layout u-boot: a kernel's entry goes beside U-Boot in the Galaxy S6's boot
partition, as the RAM disk of Samsung's image (boot/initramfs/install/android-boot)."""
import gzip
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'boot/u-boot'))
import samsung_image  # noqa: E402
from install_files import install_device as D  # noqa: E402

ANDROID_BOOT = ROOT / 'boot/initramfs/install/android-boot'
CONFIG = D.boot_image_config({'partition': 'BOOT', 'kernel': 0x50000000})   # as the install writes it
TREE = b'\xd0\x0d\xfe\xed' + bytes(range(200))
SIZE = 4 * 1024 * 1024
LAYOUT = '<8s10I16s512s32s1024sIQIIQ'


def arm64(size, text=b''):
    return bytes(56) + b'ARM\x64' + (text + b'\x5a' * size)[:size]


LOADER = arm64(70001, b'U-Boot 2026.07')
KERNEL = arm64(300123)


class UBootLayout(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / 'root'
        (self.root / 'etc/orchard').mkdir(parents=True)
        (self.root / 'etc/orchard/android-boot').write_text(CONFIG)
        (self.root / 'dev').mkdir()
        self.files = self.root / 'boot/token/7.4.0'
        self.files.mkdir(parents=True)
        (self.files / 'linux').write_bytes(KERNEL)
        (self.files / 'initrd').write_bytes(b'\x01' * 5001 + bytes(3))
        (self.files / 'splash.initrd').write_bytes(b'\x02' * 400)
        (self.files / 'phone.dtb').write_bytes(TREE)
        self.partition = self.name_partition('sdb5', 'BOOT')
        self.write(LOADER)

    def name_partition(self, device, name):
        block = self.root / 'sys/class/block' / device
        block.mkdir(parents=True)
        (block / 'uevent').write_text(f'DEVNAME={device}\nPARTNAME={name}\n')
        (block / 'size').write_text(f'{SIZE // 512}\n')
        path = self.root / 'dev' / device
        path.write_bytes(bytes(SIZE))
        return path

    def write(self, loader, ramdisk=None):
        image = samsung_image.image(7420, loader, TREE, ramdisk)
        self.partition.write_bytes(image.ljust(SIZE, b'\0'))
        return image

    def run_it(self, options='root=PARTUUID=1234 rw quiet'):
        entry = self.root / 'boot/entry.conf'
        entry.write_text('title Omarchy A\nlinux /token/7.4.0/linux\ninitrd /token/7.4.0/initrd\n'
                         f'initrd /token/7.4.0/splash.initrd\ndevicetree /token/7.4.0/phone.dtb\noptions {options}\n')
        return subprocess.run(['sh', str(ANDROID_BOOT), '--root', str(self.root), str(entry)],
                              capture_output=True, text=True, timeout=60)

    def system(self):
        """The Android image inside: its header's fields and its parts."""
        disk = self.partition.read_bytes()
        loader, size = struct.unpack_from('<I4xI', disk, 8)
        start = 2048 + -(-loader // 2048) * 2048
        return disk[start:start + size]

    def test_the_entry_goes_in_behind_u_boot_as_the_builder_would_put_it(self):
        options = 'root=PARTUUID=1234 rw ' + ' '.join(f'option{n}=value' for n in range(50))
        done = self.run_it(options)
        self.assertEqual(done.returncode, 0, done.stderr)
        system = self.system()
        want = samsung_image.image(7420, LOADER, TREE, system)
        self.assertEqual(self.partition.read_bytes()[:len(want)], want)

        fields = struct.unpack_from(LAYOUT, system)
        magic, kernel, address, ramdisk, _, second, _, _, page, version = fields[:10]
        self.assertEqual((magic, address, second, page, version), (b'ANDROID!', 0x50000000, 0, 4096, 2))
        # As U-Boot joins them (boot/image-android.c, android_image_get_kernel).
        self.assertEqual(b' '.join(field.rstrip(b'\0') for field in (fields[12], fields[14])).decode(), options)
        self.assertEqual(fields[17], 1660)
        self.assertEqual(gzip.decompress(system[4096:4096 + kernel]), KERNEL)
        at = 4096 + -(-kernel // 4096) * 4096
        self.assertEqual(system[at:at + ramdisk], b'\x01' * 5001 + bytes(3) + b'\x02' * 400)
        at += -(-ramdisk // 4096) * 4096
        self.assertEqual(system[at:at + fields[18]], TREE)

    def test_an_update_replaces_the_last_kernel_and_the_same_one_writes_nothing(self):
        self.write(LOADER, b'an older kernel' * 9999)
        self.assertEqual(self.run_it().returncode, 0)
        first = self.partition.read_bytes()
        again = self.run_it()
        self.assertIn('already holds', again.stdout)
        self.assertEqual(self.partition.read_bytes(), first)

    def refused(self, why):
        before = self.partition.read_bytes()
        done = self.run_it()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(why, done.stderr)
        self.assertEqual(self.partition.read_bytes(), before)

    def test_the_installs_own_steps_put_the_kernel_beside_u_boot(self):
        entry = {'id': 'omarchy-a', 'title': 'Omarchy A', 'options': 'quiet', 'devicetree': 'phone.dtb',
                 'loader': 'u-boot', 'boot_image': {'partition': 'BOOT', 'kernel': 0x50000000}}
        partuuid = '4d6c1a2b-0000-4000-8000-000000000001'
        (self.root / 'usr/lib/orchard').mkdir(parents=True)
        shutil.copy(ANDROID_BOOT, self.root / 'usr/lib/orchard/android-boot')
        modules = self.root / 'usr/lib/modules/7.4.0-orchard'
        (modules / 'dtb').mkdir(parents=True)
        (modules / 'vmlinuz').write_bytes(gzip.compress(KERNEL))
        (modules / 'initrd').write_bytes(b'070701 the initrd')
        (modules / 'dtb/phone.dtb').write_bytes(TREE)
        (self.root / D.BOOT_CONFIG).write_text(D.boot_config(entry, partuuid, None))
        self.assertIn('wrote the boot image', D.sync_entries(self.root, self.root / 'boot'))
        D.set_default(self.root, self.root / 'boot')
        D.check_entry(self.root / 'boot', partuuid, 'phone.dtb')
        fields = struct.unpack_from(LAYOUT, self.system())
        self.assertIn(f'root=PARTUUID={partuuid} rw quiet', fields[12].rstrip(b'\0').decode())

    def test_the_install_refuses_a_boot_image_it_cannot_write(self):
        for image in ({}, {'partition': 'BOOT'}, {'partition': 'BO OT', 'kernel': 1}, {'partition': 'BOOT', 'kernel': 1 << 32}):
            with self.subTest(image), self.assertRaises(D.InstallError):
                D.boot_image_config(image)

    def test_androids_own_kernel_is_left_as_it_is(self):
        self.write(arm64(70001, b'Linux version 3.10'))
        self.refused('does not start U-Boot')

    def test_two_partitions_of_the_name_are_refused(self):
        self.name_partition('sdc1', 'BOOT')
        self.refused('two partitions')

    def test_a_kernel_that_does_not_fit_is_refused(self):
        import random
        (self.files / 'initrd').write_bytes(random.Random(1).randbytes(SIZE))
        self.refused('does not fit')


if __name__ == '__main__':
    unittest.main()
