"""boot/u-boot/onyx_image.py: the boot image onyx's LK starts U-Boot from."""
import gzip
import hashlib
import struct
import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'boot/u-boot'))
import onyx_image  # noqa: E402

HEADER = '<8s10I16s512s32s1024sIQI'
PAYLOAD = bytes(56) + b'ARM\x64' + b'U' * 5001   # not a multiple of 8
TREE = b'\xd0\x0d\xfe\xed' + b't' * 3000


class OnyxImage(unittest.TestCase):
    def setUp(self):
        self.image = onyx_image.image(PAYLOAD, TREE)
        self.header = struct.unpack_from(HEADER, self.image, 0)
        self.kernel_size = self.header[1]
        self.ramdisk_size = self.header[3]

    def boot_kernel(self):
        return self.image[2048:2048 + self.kernel_size]

    def ramdisk(self):
        at = 2048 + -(-self.kernel_size // 2048) * 2048
        return self.image[at:at + self.ramdisk_size]

    def wrapped_and_tree(self):
        data = self.boot_kernel()
        inflate = zlib.decompressobj(16 + zlib.MAX_WBITS)
        wrapped = inflate.decompress(data)
        return wrapped, inflate.unused_data

    def test_the_boot_image_header_is_the_one_onyx_lk_takes(self):
        magic, kernel, kaddr, ramdisk, raddr, second, _, tags, page, version, os_version = self.header[:11]
        self.assertEqual((magic, kaddr, second, raddr, tags, page, version, os_version),
                         (b'ANDROID!', 0x40080000, 0, 0x55000000, 0x54000000, 2048, 1, 0x220001ac))
        self.assertEqual(kernel, len(self.boot_kernel()))
        self.assertEqual(ramdisk, 48)
        self.assertEqual(self.header[12].rstrip(b'\0'), b'bootopt=64S3,32N2,64N2')
        self.assertEqual(self.header[17], 1648)
        digest = hashlib.sha1()
        for part in (self.boot_kernel(), self.ramdisk(), b''):
            digest.update(part)
            digest.update(struct.pack('<I', len(part)))
        digest.update(struct.pack('<I', 0))
        self.assertEqual(self.header[13], digest.digest().ljust(32, b'\0'))

    def test_the_gzip_kernel_carries_the_wrapped_image_and_tree(self):
        kernel = self.boot_kernel()
        self.assertEqual(kernel[9], 3, 'gzip OS byte is Unix')
        wrapped, tree = self.wrapped_and_tree()
        self.assertEqual(tree, TREE)
        padded = len(PAYLOAD) + (-len(PAYLOAD) % 8)
        self.assertEqual(len(wrapped), onyx_image.TRAMPOLINE_OFFSET + 72 + padded)
        self.assertEqual(gzip.decompress(self.ramdisk()), onyx_image.cpio_entry('TRAILER!!!'))
        self.assertEqual(self.ramdisk()[9], 3)

    def test_the_wrapped_image_branches_to_the_trampoline_that_copies_u_boot(self):
        wrapped, _ = self.wrapped_and_tree()
        self.assertEqual(wrapped[:4], struct.pack('<I', 0x91005a4d))
        code1 = struct.unpack_from('<I', wrapped, 4)[0]
        target = 4 + ((code1 & 0x03ffffff) << 2)
        self.assertEqual(target, onyx_image.TRAMPOLINE_OFFSET)
        self.assertEqual(onyx_image.TRAMPOLINE_OFFSET, 0x157b000)
        self.assertEqual(struct.unpack_from('<QQQ', wrapped, 8), (0x80000, 0x1a9e000, 0xa))
        self.assertEqual(wrapped[56:60], b'ARM\x64')
        at = onyx_image.TRAMPOLINE_OFFSET
        tramp = wrapped[at:at + 72]
        self.assertEqual(tramp[56:64], struct.pack('<Q', 0x40080000))
        padded = len(PAYLOAD) + (-len(PAYLOAD) % 8)
        self.assertEqual(tramp[64:72], struct.pack('<Q', padded))
        self.assertEqual(wrapped[at + 72:at + 72 + len(PAYLOAD)], PAYLOAD)
        self.assertEqual(wrapped[at + 72 + len(PAYLOAD):], bytes(-len(PAYLOAD) % 8))

    def test_the_parts_are_padded_to_pages(self):
        self.assertEqual(len(self.image) % 2048, 0)
        self.assertEqual(len(self.image), 2048 + -(-self.kernel_size // 2048) * 2048
                         + -(-self.ramdisk_size // 2048) * 2048)

    def test_other_files_are_refused(self):
        with self.assertRaises(ValueError):
            onyx_image.image(b'\0' * 100, TREE)
        with self.assertRaises(ValueError):
            onyx_image.image(PAYLOAD, b'\0' * 100)
        with self.assertRaises(ValueError):
            onyx_image.wrap(b'')
        with self.assertRaises(ValueError):
            onyx_image.wrap(b'x' * (0x1a9e000 - 0x157b000))


if __name__ == '__main__':
    unittest.main()
