"""orchard's initrd finds the root by reading the GPT: the kernel's uevent has no PARTUUID."""
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import unittest
import uuid

INIT = Path(__file__).resolve().parents[1] / 'boot/initramfs/root/init'
FAILURE_QR = Path(__file__).resolve().parents[1] / 'boot/initramfs/root/failure-qr'
INSTALL_USB = Path(__file__).resolve().parents[1] / 'boot/initramfs/recovery/orchard-install-usb.c'


def gpt(path, sector, guids):
    """A disk image with a GPT whose entries have GUIDS, entry array at LBA 2."""
    data = bytearray(sector * 40)
    header = bytearray(92)
    header[0:8] = b'EFI PART'
    struct.pack_into('<QII', header, 72, 2, 128, 128)
    data[sector:sector + 92] = header
    for index, guid in enumerate(guids):
        if guid:
            offset = 2 * sector + index * 128
            data[offset:offset + 16] = uuid.UUID('0fc63daf-8483-4772-8e79-3d69d8477de4').bytes_le
            data[offset + 16:offset + 32] = uuid.UUID(guid).bytes_le
    path.write_bytes(bytes(data))


class RootLookup(unittest.TestCase):
    def lookup(self, image, sector, number):
        function = re.search(r'^gpt_partuuid\(\) \{.*?^\}', INIT.read_text(), re.M | re.S).group(0)
        result = subprocess.run(['sh', '-c', function + '\ngpt_partuuid "$0" "$1" "$2"', str(image),
                                 str(sector), str(number)], capture_output=True, text=True)
        return result.stdout.strip() if result.returncode == 0 else None

    def test_every_entry_reads_as_its_partuuid_for_both_sector_sizes(self):
        guids = [str(uuid.uuid4()) for _ in range(3)]
        with tempfile.TemporaryDirectory() as directory:
            for sector in (512, 4096):
                image = Path(directory) / f'disk-{sector}'
                gpt(image, sector, [guids[0], None, guids[1], guids[2]])
                with self.subTest(sector=sector):
                    self.assertEqual([self.lookup(image, sector, n) for n in (1, 2, 3, 4)],
                                     [guids[0], None, guids[1], guids[2]])

    def test_a_disk_without_gpt_matches_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / 'apfs'
            image.write_bytes(b'\0' * 4096 * 4)
            self.assertIsNone(self.lookup(image, 4096, 1))


class Commands(unittest.TestCase):
    """Programs that run in this initrd call commands by name, not only init itself: the
    installer's finishing step runs `chroot` and its mount scripts `mount`, `umount` and
    more. Those exist only because init links every BusyBox applet (#336: a hand-picked
    list without `chroot` stopped every install at its finishing step)."""

    def test_init_links_every_busybox_applet_on_every_start(self):
        lines = [line.strip() for line in INIT.read_text().splitlines() if not line.lstrip().startswith('#')]
        self.assertTrue('/bin/busybox --install -s /bin' in lines,
                        'init must link every BusyBox applet unconditionally; other programs run them by name')

    def test_the_finishing_step_runs_chroot_by_name(self):
        # If this changes, the test above may no longer be what keeps installs working.
        named = re.findall(r'char \*\w+\[\] = \{"([^"/]+)"', INSTALL_USB.read_text())
        self.assertIn('chroot', named)


def splash(width, height):
    """An OSPL splash whose every pixel's bytes differ from the others'."""
    pixels = bytes((3 * i + 1) % 251 + 1 for i in range(width * height * 4))
    return b'OSPL' + struct.pack('<II', width, height) + pixels


class Splash(unittest.TestCase):
    """The splash is painted on a screen that Linux itself started, as m1n1 paints it."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        for directory in ('etc/orchard', 'dev', 'sys/class/graphics/fb0', 'sys/class/vtconsole/vtcon0',
                          'proc/device-tree/chosen'):
            (self.root / directory).mkdir(parents=True)
        (self.root / 'sys/class/vtconsole/vtcon0/name').write_text('(S) dummy device\n')
        (self.root / 'sys/class/vtconsole/vtcon0/bind').write_text('1\n')

    def screen(self, width, height, stride, bpp=32):
        fb = self.root / 'sys/class/graphics/fb0'
        (fb / 'virtual_size').write_text(f'{width},{height}\n')
        (fb / 'stride').write_text(f'{stride}\n')
        (fb / 'bits_per_pixel').write_text(f'{bpp}\n')
        before = b'\xee' * (stride * height)
        (self.root / 'dev/fb0').write_bytes(before)
        return before

    def paint(self, picture=None):
        if picture is not None:
            (self.root / 'etc/orchard/splash').write_bytes(picture)
        function = re.search(r'^paint_splash\(\) \{.*?^\}', INIT.read_text(), re.M | re.S).group(0)
        subprocess.run(['sh', '-c', function + '\npaint_splash "$0"', str(self.root)], check=True, timeout=60)
        self.assertEqual(sorted(p.name for p in (self.root / 'run/orchard').glob('*'))
                         if (self.root / 'run/orchard').exists() else [], [])
        return (self.root / 'dev/fb0').read_bytes()

    def expected(self, before, picture, width, height, stride):
        """The screen with the picture's band of rows: the picture centred, black beside it."""
        w, h = struct.unpack_from('<II', picture, 4)
        left, top = (width - w) // 2 * 4, (height - h) // 2
        screen = bytearray(before)
        screen[top * stride:(top + h) * stride] = bytes(h * stride)
        for row in range(h):
            at = (top + row) * stride + left
            screen[at:at + w * 4] = picture[12 + row * w * 4:12 + (row + 1) * w * 4]
        return bytes(screen)

    def test_centred_on_black_at_any_stride_and_margin(self):
        for width, height, stride, w, h in ((20, 10, 96, 6, 4), (16, 8, 64, 4, 3), (7, 5, 28, 7, 5)):
            with self.subTest(screen=(width, height, stride), picture=(w, h)):
                before = self.screen(width, height, stride)
                picture = splash(w, h)
                self.assertEqual(self.paint(picture), self.expected(before, picture, width, height, stride))

    def test_the_screen_is_unblanked_and_the_kernel_log_says_what_happened(self):
        # DRM's fbdev emulation sets its mode only on an unblank (or fbcon, kept off it).
        before = self.screen(20, 10, 80)
        (self.root / 'sys/class/graphics/fb0/blank').write_text('1\n')
        (self.root / 'dev/kmsg').write_text('')
        picture = splash(6, 4)
        self.assertEqual(self.paint(picture), self.expected(before, picture, 20, 10, 80))
        self.assertEqual((self.root / 'sys/class/graphics/fb0/blank').read_text().strip(), '0')
        self.assertIn('orchard-splash: painted 6x4 on 20,10', (self.root / 'dev/kmsg').read_text())
        # Each way to paint nothing says why.
        (self.root / 'etc/orchard/splash').unlink()
        (self.root / 'dev/kmsg').write_text('')
        self.paint()
        self.assertIn('orchard-splash: no picture', (self.root / 'dev/kmsg').read_text())

    def test_a_disabled_loader_framebuffer_is_no_picture(self):
        node = self.root / 'proc/device-tree/chosen/framebuffer@0'
        node.mkdir()
        (node / 'status').write_bytes(b'disabled\0')
        before = self.screen(20, 10, 80)
        picture = splash(6, 4)
        self.assertEqual(self.paint(picture), self.expected(before, picture, 20, 10, 80))

    def test_nothing_is_painted_where_it_does_not_belong(self):
        cases = {
            # m1n1 painted it and handed its framebuffer over: it shows already.
            'loader framebuffer': lambda: (self.root / 'proc/device-tree/chosen/framebuffer@0').mkdir(),
            'loader framebuffer, okay': lambda: (
                (self.root / 'proc/device-tree/chosen/framebuffer@0').mkdir(),
                (self.root / 'proc/device-tree/chosen/framebuffer@0/status').write_bytes(b'okay\0')),
            # A verbose boot: the console is on the screen.
            'console on the screen': lambda: (
                (self.root / 'sys/class/vtconsole/vtcon1').mkdir(),
                (self.root / 'sys/class/vtconsole/vtcon1/name').write_text('(M) frame buffer device\n'),
                (self.root / 'sys/class/vtconsole/vtcon1/bind').write_text('1\n')),
            '16 bits per pixel': lambda: self.screen(20, 10, 80, bpp=16),
            'no splash': lambda: (self.root / 'etc/orchard/splash').unlink(),
            'a broken splash': lambda: (self.root / 'etc/orchard/splash').write_bytes(splash(6, 4)[:-1]),
            'larger than the screen': lambda: (self.root / 'etc/orchard/splash').write_bytes(splash(21, 4)),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.setUp()
                before = self.screen(20, 10, 80)
                (self.root / 'etc/orchard/splash').write_bytes(splash(6, 4))
                change()
                before = (self.root / 'dev/fb0').read_bytes()
                self.assertEqual(self.paint(), before)

    def test_init_paints_in_the_background_and_ends_it_before_the_root_starts(self):
        text = INIT.read_text()
        self.assertIn('paint_splash &\npainter=$!', text)
        self.assertLess(text.index('wait "$painter"'), text.index('mount --move'))


class FailureQr(unittest.TestCase):
    """On a quiet boot failure, stop() paints a diagnostic QR code onto /dev/fb0."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        for directory in ('etc/orchard', 'dev', 'proc/device-tree/chosen', 'proc/sys/kernel',
                          'sys/class/graphics/fb0', 'sys/class/vtconsole/vtcon0',
                          'sys/class/block/applesftl0', 'run/orchard'):
            (self.root / directory).mkdir(parents=True)
        (self.root / 'etc/orchard/failure-qr').write_bytes(FAILURE_QR.read_bytes())
        (self.root / 'sys/class/vtconsole/vtcon0/name').write_text('(S) dummy device\n')
        (self.root / 'sys/class/vtconsole/vtcon0/bind').write_text('1\n')
        (self.root / 'proc/device-tree/compatible').write_bytes(b'apple,j2a\0apple,s5l8945x\0')
        (self.root / 'proc/sys/kernel/osrelease').write_text('6.12.0\n')
        (self.root / 'proc/cmdline').write_text('root=PARTUUID=deadbeef fbcon=map:9\n')
        (self.root / 'dev/kmsg').write_text('')

    def screen(self, width, height, stride, bpp=32):
        fb = self.root / 'sys/class/graphics/fb0'
        (fb / 'virtual_size').write_text(f'{width},{height}\n')
        (fb / 'stride').write_text(f'{stride}\n')
        (fb / 'bits_per_pixel').write_text(f'{bpp}\n')
        (fb / 'blank').write_text('1\n')
        before = b'\x55' * (stride * height)
        (self.root / 'dev/fb0').write_bytes(before)
        return before

    def paint(self, reason='no partition after 30 s', dmesg=None):
        if dmesg is not None:
            (self.root / 'run/orchard/dmesg').write_text(dmesg)
        function = re.search(r'^paint_failure_qr\(\) \{.*?^\}', INIT.read_text(), re.M | re.S).group(0)
        result = subprocess.run(
            ['sh', '-c', function + '\npaint_failure_qr "$0" "$1"', reason, str(self.root)],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stderr, '')
        return (self.root / 'dev/fb0').read_bytes()

    def test_paints_centred_qr_over_loader_fb_unblanks_and_logs(self):
        # Unlike paint_splash, failure QR must still paint over a loader framebuffer.
        fb_dt = self.root / 'proc/device-tree/chosen/framebuffer@0'
        fb_dt.mkdir()
        (fb_dt / 'status').write_bytes(b'okay\0')
        width, height, stride = 320, 480, 1344  # padded stride (> 320 * 4)
        self.screen(width, height, stride, bpp=32)

        after = self.paint('could not mount /dev/applesftl0p3',
                           dmesg='[ 0.1] boot\n[ 5.2] EXT4-fs error: bad magic\n')

        self.assertEqual((self.root / 'sys/class/graphics/fb0/blank').read_text().strip(), '0')
        kmsg = (self.root / 'dev/kmsg').read_text()
        match = re.search(r'orchard-qr: painted v(\d+) \((\d+)x\2, scale (\d+)\) (\d+)B on 320x480', kmsg)
        self.assertIsNotNone(match, kmsg)
        dim, scale = int(match.group(2)), int(match.group(3))
        qr_px = (dim + 8) * scale
        left = (width - qr_px) // 2
        top = (height - qr_px) // 2

        def pixel(x, y):
            off = y * stride + x * 4
            return after[off:off + 4]

        # Outer margins cleared to black; quiet zone white; top-left finder dark at (4,4) and (7,7).
        self.assertEqual(pixel(0, 0), b'\x00\x00\x00\x00')
        self.assertEqual(pixel(width - 1, height - 1), b'\x00\x00\x00\x00')
        self.assertEqual(pixel(left, top), b'\xff\xff\xff\xff')
        self.assertEqual(pixel(left + 4 * scale, top + 4 * scale), b'\x00\x00\x00\x00')
        self.assertEqual(pixel(left + 5 * scale, top + 5 * scale), b'\xff\xff\xff\xff')
        self.assertEqual(pixel(left + 7 * scale, top + 7 * scale), b'\x00\x00\x00\x00')
        # Top-right and bottom-left finder centres.
        self.assertEqual(pixel(left + (4 + dim - 4) * scale, top + 7 * scale), b'\x00\x00\x00\x00')
        self.assertEqual(pixel(left + 7 * scale, top + (4 + dim - 4) * scale), b'\x00\x00\x00\x00')

    def test_supports_16bpp_and_trims_long_dmesg_to_tail(self):
        self.screen(240, 240, 480, bpp=16)
        long_dmesg = '\n'.join(f'[{i:4d}.0] line-{i:04d} padding-text-to-fill-buffer' for i in range(200)) + '\n'
        after = self.paint('no partition deadbeef after 30 s', dmesg=long_dmesg)
        kmsg = (self.root / 'dev/kmsg').read_text()
        self.assertRegex(kmsg, r'orchard-qr: painted v\d+ \(\d+x\d+, scale \d+\) \d+B on 240x240')
        # Every pixel must be either pure black (0x0000) or pure white (0xffff).
        self.assertTrue(all(after[i:i + 2] in (b'\x00\x00', b'\xff\xff') for i in range(0, len(after), 2)))

    def test_skips_when_console_is_on_screen_or_screen_unusable(self):
        cases = {
            'console on screen': lambda: (
                (self.root / 'sys/class/vtconsole/vtcon1').mkdir(),
                (self.root / 'sys/class/vtconsole/vtcon1/name').write_text('(M) frame buffer device\n'),
                (self.root / 'sys/class/vtconsole/vtcon1/bind').write_text('1\n')),
            'unsupported bpp': lambda: self.screen(320, 480, 320, bpp=8),
            'screen too small': lambda: self.screen(20, 20, 80, bpp=32),
            'no encoder': lambda: (self.root / 'etc/orchard/failure-qr').unlink(),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.setUp()
                self.screen(320, 480, 1280, bpp=32)
                change()
                before = (self.root / 'dev/fb0').read_bytes()
                self.assertEqual(self.paint(), before)

    def test_stop_ends_splash_painter_and_paints_failure_qr(self):
        text = INIT.read_text()
        stop_body = re.search(r'^stop\(\) \{.*?^\}', text, re.M | re.S).group(0)
        self.assertIn('kill "$painter"', stop_body)
        self.assertIn('paint_failure_qr "$1"', stop_body)
        self.assertLess(stop_body.index('kill "$painter"'), stop_body.index('paint_failure_qr "$1"'))
        self.assertLess(stop_body.index('paint_failure_qr "$1"'), stop_body.index('exec sh'))


if __name__ == '__main__':
    unittest.main()
