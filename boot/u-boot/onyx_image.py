"""The boot image Amazon's onyx (Fire HD 8 / HD 8 Plus 2020) LK starts.

LK refuses small arm64 Images and expects the image in the boot partition to
be a gzipped Image followed by a device tree, as in Fire OS's own boot image.
Orchard puts U-Boot there without Fire OS's kernel: a synthetic arm64 Image
base, of the same size and with the same header fields as the LineageOS kernel
the bring-up unit started, whose code1 branch jumps to a trampoline at the
end; the trampoline copies the appended U-Boot Image to 0x40080000 and enters
it, leaving LK's device tree pointer (x0) intact. The Android boot image is
version 1 with the pages, addresses, os_version and cmdline LK accepted on the
bring-up unit (docs/bring-up/onyx.md).
"""
import gzip
import hashlib
import struct

PAGE = 2048
KERNEL_ADDR = 0x40080000
RAMDISK_ADDR = 0x55000000
TAGS_ADDR = 0x54000000
OS_VERSION = 0x220001AC
CMDLINE = 'bootopt=64S3,32N2,64N2'

# The synthetic Image base is the size of the LineageOS kernel (0x157aa00),
# rounded up to 4 KiB for the trampoline. Its header says what the LineageOS
# image's said: LK only starts large images.
BASE_SIZE = 0x157AA00
TRAMPOLINE_OFFSET = (BASE_SIZE + 0xFFF) & ~0xFFF
TEXT_OFFSET = 0x80000
IMAGE_SIZE = 0x1A9E000
FLAGS = 0xA
CODE0 = 0x91005A4D
ARM64_MAGIC = b'ARM\x64'
FDT_MAGIC = b'\xd0\x0d\xfe\xed'

# The trampoline appended at TRAMPOLINE_OFFSET, assembled from fbtest/tramp.S:
#   adr x1, psize; ldr x3, [x1], #8; ldr x2, =KERNEL_ADDR; mov x4, x2
# 1: ldr x5, [x1], #8; str x5, [x2], #8; subs x3, x3, #8; b.gt 1b
#   dsb sy; ic iallu; dsb sy; isb; br x4
#   .ltorg; .balign 8; psize: .quad <payload length>
TRAMPOLINE_WORDS = (
    0x10000201,
    0xF8408423,
    0x58000182,
    0xAA0203E4,
    0xF8408425,
    0xF8008445,
    0xF1002063,
    0x54FFFFAC,
    0xD5033F9F,
    0xD508751F,
    0xD5033F9F,
    0xD5033FDF,
    0xD61F0080,
)


def trampoline(length):
    """The 72 bytes that copy LENGTH bytes from after themselves to KERNEL_ADDR."""
    code = struct.pack('<13I', *TRAMPOLINE_WORDS)
    code += struct.pack('<I', 0)           # .ltorg padding to the 8-byte literal
    code += struct.pack('<Q', KERNEL_ADDR)
    code += struct.pack('<Q', length)
    assert len(code) == 72
    return code


def wrap(payload):
    """An arm64 Image LK accepts, holding PAYLOAD (an arm64 Image) at its end."""
    if not payload:
        raise ValueError('The payload is empty')
    padded = payload + bytes(-len(payload) % 8)
    if TRAMPOLINE_OFFSET + 72 + len(padded) > IMAGE_SIZE:
        raise ValueError('The payload makes the wrapped Image larger than its header says')
    image = bytearray(BASE_SIZE)
    struct.pack_into('<I', image, 0, CODE0)
    struct.pack_into('<I', image, 4, 0x14000000 | ((TRAMPOLINE_OFFSET - 4) // 4))
    struct.pack_into('<Q', image, 8, TEXT_OFFSET)
    struct.pack_into('<Q', image, 16, IMAGE_SIZE)
    struct.pack_into('<Q', image, 24, FLAGS)
    image[56:60] = ARM64_MAGIC
    struct.pack_into('<I', image, 60, 64)
    image.extend(bytes(TRAMPOLINE_OFFSET - len(image)))
    image.extend(trampoline(len(padded)))
    image.extend(padded)
    return bytes(image)


def padded(data):
    return data + bytes(-len(data) % PAGE)


def cpio_entry(name, data=b'', mode=0):
    """A newc cpio entry, as mkbootimg-onyx.py writes the ramdisk's trailer."""
    name = name.encode() + b'\0'
    hdr = b'070701' + b''.join(b'%08X' % value for value in
        (0, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name), 0))
    entry = hdr + name
    entry += bytes((4 - len(entry) % 4) % 4) + data
    return entry + bytes((4 - len(entry) % 4) % 4)


def gzip_unix(data):
    """Gzip DATA at level 9 with mtime 0 and the Unix OS byte, as gzip(1) writes."""
    packed = bytearray(gzip.compress(data, 9, mtime=0))
    packed[9] = 3
    return bytes(packed)


def image(kernel, tree):
    """KERNEL (a U-Boot arm64 Image) and TREE (its device tree) as onyx LK takes them."""
    if kernel[56:60] != ARM64_MAGIC:
        raise ValueError('The kernel part has no arm64 Image header')
    if tree[:4] != FDT_MAGIC:
        raise ValueError('The device tree is none')
    wrapped = wrap(kernel)
    boot_kernel = gzip_unix(wrapped) + tree
    ramdisk = gzip_unix(cpio_entry('TRAILER!!!'))
    digest = hashlib.sha1()
    for part in (boot_kernel, ramdisk, b''):
        digest.update(part)
        digest.update(struct.pack('<I', len(part)))
    digest.update(struct.pack('<I', 0))     # recovery dtbo size (version 1)
    cmdline = CMDLINE.encode()
    header = struct.pack(
        '<8s10I16s512s32s1024sIQI',
        b'ANDROID!', len(boot_kernel), KERNEL_ADDR, len(ramdisk), RAMDISK_ADDR,
        0, 0, TAGS_ADDR, PAGE, 1, OS_VERSION,
        b'', cmdline[:512], digest.digest().ljust(32, b'\0'), cmdline[512:],
        0, 0, 1648,
    )
    return padded(header) + padded(boot_kernel) + padded(ramdisk)
