"""The Android boot image Samsung's bootloader on an Exynos phone (S-Boot) starts.

It is an Android boot image of version 0 whose header-version word holds the
size of one more part, a table of device trees ("DTBH", version 2) that S-Boot
picks one from by chip and board revision. The header's id is the SHA-1 of the
four parts, each followed by its size, and a marker follows the last part.
Layout as read from a Galaxy S6's own BOOT partition (SM-G920F, 2026-12-25) and
from an image that starts Linux on an SM-G9209 (yaxiaiyuting/sad-linux,
boot-images/boot-p412-working.img).
"""
import gzip
import hashlib
import struct

PAGE = 2048
MARKER = b'SEANDROIDENFORCE' + b'\xff' * 4
# S-Boot loads each part where it wants; these are the usual values.
KERNEL, RAMDISK, SECOND, TAGS = 0x10008000, 0x11000000, 0x10F00000, 0x10000100
# What dtbTool-exynos writes for model_info-platform "android" and
# model_info-subtype "samsung", as the phone's own table has them.
PLATFORM, SUBTYPE = 0x50A6, 0x217584DA
TREE_SPACE = 0x20


def padded(data):
    return data + bytes(-len(data) % PAGE)


def tree_table(chip, tree):
    """The table with one tree, for every board revision."""
    body = padded(tree)
    entry = struct.pack('<8I', chip, PLATFORM, SUBTYPE, 0, 0xFF, PAGE, len(body), TREE_SPACE)
    return padded(b'DTBH' + struct.pack('<2I', 2, 1) + entry + bytes(4)) + body


def identity(parts):
    digest = hashlib.sha1()
    for part in parts:
        digest.update(part)
        digest.update(struct.pack('<I', len(part)))
    return digest.digest()


def image(chip, kernel, tree, ramdisk=None):
    """KERNEL (an arm64 Image) and the device TREE that S-Boot hands it."""
    if kernel[56:60] != b'ARM\x64':
        raise ValueError('The kernel part has no arm64 Image header')
    if tree[:4] != b'\xd0\x0d\xfe\xed':
        raise ValueError('The device tree is none')
    if ramdisk is None:
        # An empty archive: every image known to start has a RAM disk.
        ramdisk = gzip.compress(b'', mtime=0)
    parts = (kernel, ramdisk, b'', tree_table(chip, tree))
    header = b'ANDROID!' + struct.pack('<10I', len(kernel), KERNEL, len(ramdisk), RAMDISK, 0, SECOND,
                                       TAGS, PAGE, len(parts[3]), 0)
    header = header.ljust(576, b'\0') + identity(parts)
    return padded(header) + b''.join(padded(part) for part in parts) + MARKER
