"""android-boot: the Fire TV Stick's boot image, made on the stick from the newest kernel's
boot entry and written behind the fake header (boot/initramfs/install/android-boot), and
boot-entries running it on every sync where the install asked for it."""
import gzip
import hashlib
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

from orchard.image import cascadia
from install_files import install_device as D

ANDROID_BOOT = Path(__file__).resolve().parents[1] / 'boot/initramfs/install/android-boot'
PARTUUID = '4d6c1a2b-0000-4000-8000-000000000001'
ENTRY = {'id': 'omarchy-a', 'title': 'Omarchy A', 'options': 'rootwait fbcon=map:9',
         'devicetree': 'mt8127-amazon-tank-tz.dtb'}
CONFIG = """# The stick's boot image: read by /usr/lib/orchard/android-boot on every kernel change.
partition=mmcblk0p7
partition_name=boot
page=2048
kernel=0x80008000
ramdisk=0x84000000
second=0x80f00000
tags=0x80000100
bluetooth_node=/soc/serial@11003000/bluetooth
bluetooth_address=a0b1c2d3e4f5
wifi_port=/soc/usb@11270000
wifi_compatible=usb a5c,bd27
wifi_address=0263a4b5c6d7
"""
FAKE = b'ANDROID!' + bytes(range(8, 256)) * 4 + bytes(1024 - 8 - 248 * 4)


def node(name, properties=None, children=()):
    return {'name': name, 'properties': dict(properties or {}), 'children': list(children)}


def tank_dtb():
    """The tank tree's shape where the install changes it: its #address-cells to replace,
    no wifi@1 and no /chosen yet."""
    bluetooth = node('bluetooth', {'compatible': b'brcm,bcm43540-bt\0'})
    serial = node('serial@11003000', {'compatible': b'mediatek,mt8127-uart\0'}, [bluetooth])
    usb = node('usb@11270000', {'compatible': b'mediatek,mtk-musb\0', '#address-cells': struct.pack('>I', 2)})
    soc = node('soc', {'#address-cells': struct.pack('>I', 1)}, [serial, usb])
    return cascadia.write_fdt(node('', {'compatible': b'amzn,amazon-tank\0mediatek,mt8127\0'}, [soc]))


def zimage(size=0x63):
    data = bytearray(b'\x11' * size)
    data[0x24:0x28] = struct.pack('<I', 0x016f2818)
    return bytes(data)


def find(tree, path):
    for name in [part for part in path.split('/') if part]:
        tree = next(child for child in tree['children'] if child['name'] == name)
    return tree


class AndroidBoot(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / 'root'
        self.boot = self.root / 'boot'
        (self.root / 'etc/orchard').mkdir(parents=True)
        (self.root / 'etc/orchard/android-boot').write_text(CONFIG)
        (self.root / 'dev').mkdir()
        sys = self.root / 'sys/class/block/mmcblk0p7'
        sys.mkdir(parents=True)
        (sys / 'uevent').write_text('MAJOR=179\nMINOR=7\nDEVNAME=mmcblk0p7\nDEVTYPE=partition\nPARTN=7\nPARTNAME=boot\n')
        (sys / 'size').write_text('8192\n')       # 4 MiB
        # What the install wrote: the fake header, an image's header behind it.
        self.partition = self.root / 'dev/mmcblk0p7'
        self.partition.write_bytes(FAKE + b'ANDROID!' + bytes(4 * 1024 * 1024 - 1032))

    def entry(self, directory='omarchy-a-4d6c1a2b/7.3.0-orchard-mediatek-armv7', initrds=('initrd', 'splash.initrd')):
        files = self.boot / directory
        files.mkdir(parents=True, exist_ok=True)
        (files / 'linux').write_bytes(zimage())
        (files / 'mt8127-amazon-tank-tz.dtb').write_bytes(tank_dtb())
        (files / 'initrd').write_bytes(b'070701 the kernel initrd!')
        (files / 'splash.initrd').write_bytes(b'\0\0\0\x1f\x8b splash')
        (self.boot / 'loader/entries').mkdir(parents=True, exist_ok=True)
        entry = self.boot / 'loader/entries/omarchy-a-4d6c1a2b-7.3.0.conf'
        lines = ['title Omarchy A', 'version 7.3.0', f'linux /{directory}/linux']
        lines += [f'initrd /{directory}/{name}' for name in initrds]
        lines += [f'devicetree /{directory}/mt8127-amazon-tank-tz.dtb',
                  f'options root=PARTUUID={PARTUUID} rw rootwait fbcon=map:9', 'architecture arm']
        entry.write_text('\n'.join(lines) + '\n')
        return entry

    def run_it(self, entry, check=True):
        return subprocess.run(['sh', str(ANDROID_BOOT), '--root', str(self.root), str(entry)],
                              capture_output=True, text=True, check=check, timeout=60)

    def image(self):
        """The partition as LK reads it once the payload gave it the real header: (header, kernel,
        ramdisk)."""
        written = self.partition.read_bytes()
        self.assertEqual(written[:1024], FAKE, 'the fake header stays')
        header = written[1024:2048]
        self.assertEqual(header[:8], b'ANDROID!')
        ksize, kaddr, rsize, raddr, ssize, saddr, tags, page = struct.unpack_from('<8I', header, 8)
        self.assertEqual((kaddr, raddr, ssize, saddr, tags, page), (0x80008000, 0x84000000, 0, 0x80f00000, 0x80000100, 2048))
        kernel = written[2048:2048 + ksize]
        at = 2048 + -(-ksize // 2048) * 2048
        ramdisk = written[at:at + rsize]
        # The id as mkbootimg makes it: SHA-1 over each part and its size.
        digest = hashlib.sha1(kernel + struct.pack('<I', ksize) + ramdisk + struct.pack('<I', rsize) + struct.pack('<I', 0)).digest()
        self.assertEqual(header[576:596], digest)
        self.assertEqual(header[596:1024], bytes(428))
        return header, kernel, ramdisk

    def test_it_makes_the_image_with_the_sticks_addresses_and_the_splash(self):
        result = self.run_it(self.entry())
        self.assertIn('wrote the boot image', result.stdout)
        header, kernel, ramdisk = self.image()
        options = f'root=PARTUUID={PARTUUID} rw rootwait fbcon=map:9'
        self.assertEqual(header[64:576].rstrip(b'\0').decode(), options)
        # The ramdisk: the kernel's initrd, then the splash part, as the entry has them.
        self.assertEqual(ramdisk, b'070701 the kernel initrd!' + b'\0\0\0\x1f\x8b splash')
        # The kernel: the zImage, the tree appended at a multiple of 4 bytes.
        self.assertEqual(kernel[:0x63], zimage())
        self.assertEqual(kernel[0x63:0x64], b'\0')
        tree, _, _ = cascadia.read_fdt(kernel[0x64:])
        self.assertEqual(find(tree, '/soc/serial@11003000/bluetooth')['properties']['local-bd-address'],
                         bytes.fromhex('f5e4d3c2b1a0'), 'little-endian, as the binding has it')
        usb = find(tree, '/soc/usb@11270000')
        self.assertEqual(usb['properties']['#address-cells'], struct.pack('>I', 1), 'replaced')
        self.assertEqual(usb['properties']['#size-cells'], struct.pack('>I', 0))
        self.assertEqual(usb['properties']['compatible'], b'mediatek,mtk-musb\0', 'kept')
        wifi = find(tree, '/soc/usb@11270000/wifi@1')['properties']
        self.assertEqual(wifi, {'compatible': b'usb a5c,bd27\0', 'reg': struct.pack('>I', 1),
                                'local-mac-address': bytes.fromhex('0263a4b5c6d7')})
        chosen = find(tree, '/chosen')['properties']
        self.assertEqual(chosen['bootargs'], options.encode() + b'\0')
        self.assertEqual(chosen['linux,initrd-start'], struct.pack('>I', 0x84000000))
        self.assertEqual(chosen['linux,initrd-end'], struct.pack('>I', 0x84000000 + len(ramdisk)))
        self.assertEqual(find(tree, '/')['properties']['compatible'], b'amzn,amazon-tank\0mediatek,mt8127\0')
        # The same image again: nothing written.
        before = self.partition.stat().st_mtime_ns
        self.assertIn('already holds', self.run_it(self.entry()).stdout)
        self.assertEqual(self.partition.stat().st_mtime_ns, before)

    def test_a_partition_the_install_did_not_write_is_left_as_it_is(self):
        stock = b'ANDROID!' + bytes(4 * 1024 * 1024 - 8)    # Fire OS's own image: no fake header
        self.partition.write_bytes(stock)
        result = self.run_it(self.entry(), check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no image behind the fake header', result.stderr)
        self.assertEqual(self.partition.read_bytes(), stock)

    def test_only_the_partition_of_that_name(self):
        uevent = self.root / 'sys/class/block/mmcblk0p7/uevent'
        uevent.write_text(uevent.read_text().replace('PARTNAME=boot', 'PARTNAME=recovery'))
        before = self.partition.read_bytes()
        result = self.run_it(self.entry(), check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not the partition named boot', result.stderr)
        self.assertEqual(self.partition.read_bytes(), before)

    def test_an_image_that_does_not_fit_is_not_written(self):
        (self.root / 'sys/class/block/mmcblk0p7/size').write_text('4\n')
        before = self.partition.read_bytes()
        result = self.run_it(self.entry(), check=False)
        self.assertIn('does not fit', result.stderr)
        self.assertEqual(self.partition.read_bytes(), before)

    def test_a_tree_without_the_bluetooth_node_is_refused(self):
        entry = self.entry()
        tree = self.boot / 'omarchy-a-4d6c1a2b/7.3.0-orchard-mediatek-armv7/mt8127-amazon-tank-tz.dtb'
        tree.write_bytes(cascadia.write_fdt(node('', {'compatible': b'x\0'}, [node('soc')])))
        before = self.partition.read_bytes()
        result = self.run_it(entry, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.partition.read_bytes(), before)

    def test_boot_entries_writes_it_on_every_sync_where_the_install_asked(self):
        # The layer's two scripts, a kernel package's kernel with the board's tz tree, the splash.
        (self.root / 'usr/lib/orchard').mkdir(parents=True)
        shutil.copy(ANDROID_BOOT, self.root / 'usr/lib/orchard/android-boot')
        source = self.root / 'usr/lib/modules/7.3.0-orchard-mediatek-armv7'
        (source / 'dtb').mkdir(parents=True)
        (source / 'vmlinuz').write_bytes(zimage())
        (source / 'initrd').write_bytes(b'070701 the kernel initrd!')
        (source / 'dtb/mt8127-amazon-tank-tz.dtb').write_bytes(tank_dtb())
        (self.root / 'usr/share/orchard').mkdir(parents=True)
        (self.root / 'usr/share/orchard/splash').write_bytes(b'OSPL splash')
        (self.root / D.BOOT_CONFIG).write_text(D.boot_config(ENTRY, PARTUUID, None))
        self.boot.mkdir(parents=True, exist_ok=True)
        sync = ['sh', str(D.BOOT_ENTRIES), '--root', str(self.root), '--boot', str(self.boot), 'sync']
        result = subprocess.run(sync, capture_output=True, text=True, check=True, timeout=60)
        self.assertIn('android-boot: wrote the boot image', result.stdout)
        _, kernel, ramdisk = self.image()
        directory = self.boot / 'omarchy-a-4d6c1a2b/7.3.0-orchard-mediatek-armv7'
        self.assertEqual(ramdisk, (directory / 'initrd').read_bytes() + (directory / 'splash.initrd').read_bytes())
        part = (directory / 'splash.initrd').read_bytes().lstrip(b'\0')
        self.assertIn(b'OSPL splash', gzip.decompress(part) if part[:2] == b'\x1f\x8b' else part, 'the splash, as in every entry')
        # A system the install wrote no /etc/orchard/android-boot for: its sync leaves the partition.
        (self.root / 'etc/orchard/android-boot').unlink()
        (source / 'vmlinuz').write_bytes(zimage(0x80))
        before = self.partition.read_bytes()
        subprocess.run(sync, capture_output=True, text=True, check=True, timeout=60)
        self.assertEqual(self.partition.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
