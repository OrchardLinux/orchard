"""boot/u-boot/samsung_image.py: the boot image Samsung's bootloader takes on an Exynos phone."""
import hashlib
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'boot/u-boot'))
import samsung_image

PAGE = 2048
KERNEL = bytes(56) + b'ARM\x64' + b'k' * 5000
TREE = b'\xd0\x0d\xfe\xed' + b't' * 3000


class SamsungImage(unittest.TestCase):
    def setUp(self):
        self.image = samsung_image.image(7420, KERNEL, TREE)
        words = struct.unpack_from('<9I', self.image, 8)
        self.kernel, self.ramdisk, self.second, self.page, self.table = words[0], words[2], words[4], words[7], words[8]

    def parts(self):
        at, parts = self.page, []
        for size in (self.kernel, self.ramdisk, self.second, self.table):
            parts.append(self.image[at:at + size])
            at += -(-size // self.page) * self.page
        return parts, at

    def test_parts_are_on_pages_and_the_marker_follows(self):
        parts, end = self.parts()
        self.assertEqual(self.page, PAGE)
        self.assertEqual(parts[0], KERNEL)
        self.assertTrue(parts[1].startswith(b'\x1f\x8b'))
        self.assertEqual(self.image[end:], b'SEANDROIDENFORCE\xff\xff\xff\xff')

    def test_the_id_covers_every_part_and_its_size(self):
        digest = hashlib.sha1()
        for part in self.parts()[0]:
            digest.update(part + struct.pack('<I', len(part)))
        self.assertEqual(self.image[576:596], digest.digest())

    def test_the_table_gives_one_tree_for_every_revision(self):
        table = self.parts()[0][3]
        self.assertEqual((table[:4], struct.unpack_from('<2I', table, 4)), (b'DTBH', (2, 1)))
        chip, platform, subtype, first, last, offset, size, _ = struct.unpack_from('<8I', table, 12)
        # As in the Galaxy S6's own table.
        self.assertEqual((chip, platform, subtype), (0x1CFC, 0x50A6, 0x217584DA))
        self.assertEqual((first, last), (0, 0xFF))
        self.assertEqual(table[offset:offset + len(TREE)], TREE)
        self.assertEqual(offset + size, len(table))

    def test_other_files_are_refused(self):
        with self.assertRaises(ValueError):
            samsung_image.image(7420, b'\0' * 100, TREE)
        with self.assertRaises(ValueError):
            samsung_image.image(7420, KERNEL, b'\0' * 100)


if __name__ == '__main__':
    unittest.main()
