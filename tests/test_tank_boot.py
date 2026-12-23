"""The Fire TV Stick's eMMC pieces: the fake boot header (boot/mediatek/tank/inject.py), the
bare-metal sources compiling for ARMv7, and orchard-emmc's register window."""
import importlib.util
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TANK = ROOT / 'boot/mediatek/tank'


def inject():
    spec = importlib.util.spec_from_file_location('tank_inject', TANK / 'inject.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeHeader(unittest.TestCase):
    def test_it_is_one_kib_with_the_microloader_at_0x150(self):
        code = bytes(range(16))
        header = inject().header(code)
        self.assertEqual(len(header), 0x400)
        self.assertEqual(header[:8], b'ANDROID!')
        # 0x1000 bytes of "kernel" from page 0x40 to 0x81e67ff0: over LK's data at 0x81e68000.
        self.assertEqual(struct.unpack_from('<II', header, 8), (0x1000, 0x81E67FF0))
        self.assertEqual(struct.unpack_from('<I', header, 36)[0], 0x40)
        self.assertEqual(header[0x40:0x56], b'bootopt=64S3,32N2,32N2')
        self.assertEqual(header[0x150:0x160], code)
        self.assertEqual(header[0x160:], bytes(0x400 - 0x160))

    def test_the_chain_ends_in_the_microloader(self):
        header = inject().header(b'')
        words = struct.unpack_from('<14I', header, 0xac)
        # pop {...}, r0 = the microloader, r1 = its size, r3 = LK's cache clean, then blx r3, and pc.
        self.assertEqual(words[0], 0x81E0BAA4)
        self.assertEqual(words[1:3], (0x81E68100, 0x200))
        self.assertEqual(words[4], 0x81E3AB94)
        self.assertEqual(words[11], 0x81E01D99)
        self.assertEqual(words[13], 0x81E68100)

    def test_a_microloader_that_does_not_fit_is_refused(self):
        with self.assertRaises(ValueError):
            inject().header(bytes(0x201))


@unittest.skipUnless(shutil.which('clang'), 'no clang')
class BareMetal(unittest.TestCase):
    """What the armv7 tools' container builds (boot/mediatek/tank/build), compiled here for ARMv7 with
    clang: it compiles warning-free, and the microloader's code fits its 0x200 bytes."""

    def compile(self, name, directory):
        output = Path(directory) / (name + '.o')
        flags = ['--target=armv7a-none-eabi', '-mthumb', '-mcpu=cortex-a7', '-Os', '-ffreestanding',
                 '-fno-builtin', '-fno-pic', '-fno-stack-protector', '-mno-unaligned-access', '-Wall',
                 '-Wextra', '-Werror', '-c', '-o', str(output)]
        subprocess.run(['clang', *flags, str(TANK / name)], check=True, timeout=60, capture_output=True)
        return output

    def test_the_sources_compile_and_the_microloader_fits(self):
        with tempfile.TemporaryDirectory() as directory:
            for name in ('lk-payload.c', 'libc.c', 'lk-payload-start.S', 'microloader-start.S'):
                self.compile(name, directory)
            sizes = section_sizes(self.compile('microloader.c', directory))
            code = sum(size for section, size in sizes.items() if section.startswith(('.text', '.rodata')))
            self.assertLess(code + 8, 0x200)


def section_sizes(path):
    """{section name: size} of a 32-bit little-endian ELF object."""
    data = path.read_bytes()
    shoff, = struct.unpack_from('<I', data, 0x20)
    shentsize, shnum, shstrndx = struct.unpack_from('<HHH', data, 0x2E)
    sections = [struct.unpack_from('<IIIIII', data, shoff + i * shentsize) for i in range(shnum)]
    names = sections[shstrndx][4]
    out = {}
    for name, _, _, _, _, size in sections:
        end = data.index(b'\0', names + name)
        out[data[names + name:end].decode()] = size
    return out


@unittest.skipUnless(shutil.which('cc'), 'no C compiler')
class EmmcWindow(unittest.TestCase):
    """orchard-emmc mmio, on plain memory (ORCHARD_EMMC_TEST_MEMORY) instead of /dev/mem."""

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.program = Path(cls.directory.name) / 'orchard-emmc'
        subprocess.run(['cc', '-O1', '-Wall', '-Wextra', '-Werror', '-o', str(cls.program),
                        str(ROOT / 'boot/initramfs/recovery/orchard-emmc.c')], check=True, timeout=60)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def run_script(self, script, *window):
        return subprocess.run([str(self.program), 'mmio', *(window or ('0x1000a000', '0x60'))], input=script,
                              capture_output=True, text=True, timeout=10,
                              env={**os.environ, 'ORCHARD_EMMC_TEST_MEMORY': '1'})

    def test_writes_reads_and_polls_inside_the_window(self):
        done = self.run_script('w 0x1000a008 0x8001\nr 0x1000a008\np 0x1000a008 0x8000 10\nr 0x1000a05c\n')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.split(), ['0x00008001', '0x00000000'])

    def test_a_poll_that_never_comes_true_fails(self):
        done = self.run_script('p 0x1000a004 0x1 5\n')
        self.assertEqual(done.returncode, 1)
        self.assertIn('stayed', done.stderr)

    def test_nothing_outside_the_window_or_unaligned(self):
        for line in ('r 0x1000a060', 'r 0x10009ffc', 'w 0x1000a002 1', 'w 0x1000a000 0x100000000', 'x 0x1000a000'):
            with self.subTest(line=line):
                self.assertEqual(self.run_script(line + '\n').returncode, 1)

    def test_rpmb_takes_only_whole_frames(self):
        done = subprocess.run([str(self.program), 'rpmb', '/nonexistent', 'read', '99'], input=b'',
                              capture_output=True, timeout=10)
        self.assertEqual(done.returncode, 2)


if __name__ == '__main__':
    unittest.main()
