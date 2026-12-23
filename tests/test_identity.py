"""Boot identity publication from bounded ADT fixtures; no device activation."""
import importlib.util
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('orchard_identity_test', ROOT/'runtime/recovery/identity.py')
identity = importlib.util.module_from_spec(spec)
sys.path.insert(0, str(ROOT/'runtime/recovery'))    # identity.py imports adt.py beside it
spec.loader.exec_module(identity)
BOOT = '11111111-1111-4111-8111-111111111111'


def node(name, properties=(), children=()):
    entries = [('name',name.encode()+b'\0'), *properties]
    result = struct.pack('<II',len(entries),len(children))
    for key,value in entries:
        result += key.encode().ljust(32,b'\0') + struct.pack('<I',len(value)) + value + b'\0'*(-len(value)%4)
    return result + b''.join(children)


class Identity(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name,value in (('RUN',self.root/'run'),('DEV',self.root),('MTD',self.root/'mtd'),
                           ('BOOT_ID',self.root/'boot-id'),('COMPATIBLE',self.root/'compatible'),
                           ('ADDON_ECID',self.root/'ecid'),('MACHINE','aarch64')):
            patched=patch.object(identity,name,value)
            patched.start()
            self.addCleanup(patched.stop)
        identity.BOOT_ID.write_text(BOOT)
        identity.COMPATIBLE.write_bytes(b'apple,j71b\0apple,t8010\0apple,arm-platform\0')
        blob=node('device-tree',children=[node('chosen',[('unique-chip-id',(123).to_bytes(8,'little'))])])
        identity.MTD.write_text(f'dev: size erasesize name\nmtd0: {len(blob):08x} 00001000 "adt"\n')
        (self.root/'mtd0').write_bytes(blob)

    def owner(self, path):
        result = self.original_lstat(path)
        if path.name == 'identity.json':
            values=list(result)
            values[4]=0  # Fixtures may run as a non-root macOS user.
            result=os.stat_result(values)
        return result

    def root_file(self, fd):
        result = self.original_fstat(fd)
        values = list(result)
        values[4] = 0
        return os.stat_result(values)

    def publish_fixture(self):
        self.original_fstat = os.fstat
        with patch.object(identity.stat,'S_ISCHR',return_value=True), \
                patch.object(identity.os,'fstat',side_effect=self.root_file):
            return identity.initialize()

    def test_published_record_matches_live_adt_and_is_boot_bound_and_private(self):
        self.original_lstat=Path.lstat
        with patch.object(Path,'lstat',lambda path: self.owner(path)):
            record=self.publish_fixture()
            self.assertEqual(record,{'profile':'j71b','ecid':123,'boot_id':BOOT})
            self.assertEqual(identity.cached(),record)
            self.assertEqual(stat.S_IMODE((identity.RUN/'identity.json').stat().st_mode),0o600)
            with self.assertRaisesRegex(ValueError,'already published'):
                identity.initialize()
            identity.BOOT_ID.write_text('22222222-2222-4222-8222-222222222222')
            with self.assertRaisesRegex(ValueError,'differs from this boot'):
                identity.cached()

    def test_missing_duplicate_and_truncated_adt_never_publish(self):
        original=identity.MTD.read_text()
        for table in ('',original+original):
            identity.MTD.write_text(table)
            with self.assertRaisesRegex(ValueError,'one live ADT'):
                self.publish_fixture()
            self.assertFalse((identity.RUN/'identity.json').exists())
        identity.MTD.write_text(original)
        (self.root/'mtd0').write_bytes(b'short')
        with self.assertRaisesRegex(ValueError,'truncated'):
            self.publish_fixture()
        self.assertFalse((identity.RUN/'identity.json').exists())

    def arm32(self):
        identity.COMPATIBLE.write_bytes(b'apple,p105ap\0apple,s5l8942x\0')
        patched=patch.object(identity,'MACHINE','armv7l')
        patched.start()
        self.addCleanup(patched.stop)

    def test_malformed_or_ambiguous_adt_cannot_reach_the_arm32_fallback(self):
        self.arm32()
        identity.ADDON_ECID.write_text('123\n')
        malformed = (
            node('device-tree',children=[node('chosen'),node('chosen')]),
            node('device-tree',children=[node('chosen',[('unique-chip-id',b'123')])]),
            node('device-tree',children=[node('chosen',[('name',b'again\0')])]),
            node('device-tree',children=[node('chosen')]) + bytes(16 * 1024),
        )
        for blob in malformed:
            with self.subTest(bytes=len(blob)):
                identity.MTD.write_text(f'dev: size erasesize name\nmtd0: {len(blob):08x} 00001000 "adt"\n')
                (self.root/'mtd0').write_bytes(blob)
                with self.assertRaises(ValueError):
                    self.publish_fixture()
                self.assertFalse((identity.RUN/'identity.json').exists())

    def test_the_live_adt_mtd_is_page_rounded(self):
        # m1n1 publishes the ADT as an MTD rounded up to 16 KiB on arm64; the bytes after the
        # tree are whatever follows it in memory (orchard#700 refused every arm64 device here).
        blob=node('device-tree',children=[node('chosen',[('unique-chip-id',(123).to_bytes(8,'little'))])])
        padded=blob+b'\xa5'*(-len(blob)%(16*1024))
        identity.MTD.write_text(f'dev: size erasesize name\nmtd0: {len(padded):08x} 00001000 "adt"\n')
        (self.root/'mtd0').write_bytes(padded)
        self.original_lstat=Path.lstat
        with patch.object(Path,'lstat',lambda path: self.owner(path)):
            self.assertEqual(self.publish_fixture()['ecid'],123)

    def test_unprotected_or_linked_record_is_refused(self):
        identity.RUN.mkdir()
        path=identity.RUN/'identity.json'
        path.write_text('{}')
        path.chmod(0o644)
        with self.assertRaisesRegex(ValueError,'not protected'):
            identity.cached()
        path.unlink()
        path.symlink_to(self.root/'missing')
        with self.assertRaisesRegex(ValueError,'not protected'):
            identity.cached()

    def test_profile_comes_from_the_board_compatible(self):
        identity.COMPATIBLE.write_bytes(b'apple,j81\0apple,t7001\0')
        self.assertEqual(identity.profile(),'j81')
        identity.COMPATIBLE.write_bytes(b'apple,p105\0apple,s5l8942x\0')
        self.assertEqual(identity.profile(),'p105')
        identity.COMPATIBLE.write_bytes(b'raspberrypi,4-model-b\0')
        with self.assertRaisesRegex(ValueError,'Not an Apple board'):
            identity.profile()

    def test_arm32_without_an_adt_ecid_uses_the_protected_unit_add_on(self):
        self.arm32()
        blob=node('device-tree',children=[node('chosen')])
        identity.MTD.write_text(f'dev: size erasesize name\nmtd0: {len(blob):08x} 00001000 "adt"\n')
        (self.root/'mtd0').write_bytes(blob)
        identity.ADDON_ECID.write_text('11112222333\n')
        self.assertEqual(self.publish_fixture(), {'profile':'p105ap','ecid':0x11112222333,'boot_id':BOOT})

    def test_arm32_without_a_live_adt_mtd_uses_the_protected_unit_add_on(self):
        self.arm32()
        identity.MTD.write_text('dev: size erasesize name\n')
        identity.ADDON_ECID.write_text('11112222333\n')
        self.assertEqual(self.publish_fixture(), {'profile':'p105ap','ecid':0x11112222333,'boot_id':BOOT})

    def test_arm32_refuses_a_conflicting_add_on(self):
        self.arm32()
        identity.ADDON_ECID.write_text('999\n')
        with self.assertRaisesRegex(ValueError,'ECIDs differ'):
            self.publish_fixture()

    def test_arm32_refuses_an_unprotected_add_on(self):
        self.arm32()
        identity.ADDON_ECID.write_text('123\n')
        identity.ADDON_ECID.chmod(0o666)
        with self.assertRaisesRegex(ValueError,'not protected'):
            self.publish_fixture()

    def test_a_64_bit_board_cannot_use_the_unit_bound_fallback(self):
        identity.MTD.write_text('dev: size erasesize name\n')
        identity.ADDON_ECID.write_text('123\n')
        with self.assertRaisesRegex(ValueError,'one live ADT'):
            self.publish_fixture()

    def test_arm32_fallback_requires_the_add_on_ecid(self):
        self.arm32()
        identity.MTD.write_text('dev: size erasesize name\n')
        with self.assertRaises(OSError):
            self.publish_fixture()

    def test_missing_adt_ecid_remains_invalid_on_other_boards(self):
        blob=node('device-tree',children=[node('chosen')])
        identity.MTD.write_text(f'dev: size erasesize name\nmtd0: {len(blob):08x} 00001000 "adt"\n')
        (self.root/'mtd0').write_bytes(blob)
        identity.ADDON_ECID.write_text('123\n')
        with self.assertRaisesRegex(ValueError,'Missing chosen'):
            self.publish_fixture()

    def test_gadget_publishes_identity_before_binding_usb(self):
        source=(ROOT/'boot/initramfs/recovery/usb-gadget').read_text()
        self.assertLess(source.index('identity.py'),source.index('/serialnumber'))
        self.assertLess(source.index('/serialnumber'),source.index('"$g/UDC"'))


class GadgetIdentity(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.tree = self.root / 'proc/device-tree'
        self.tree.mkdir(parents=True)
        (self.tree / 'compatible').write_bytes(b'apple,j71t\0apple,s8003\0')
        boot = self.root / 'proc/sys/kernel/random/boot_id'
        boot.parent.mkdir(parents=True)
        boot.write_text(BOOT)
        self.script = (ROOT / 'boot/session/usb-identity').read_text().replace(
            '/proc/sys/kernel/random/boot_id', str(boot))

    def serial(self, unit_id=None):
        env = {**os.environ, 'ORCHARD_DEVICE_TREE': str(self.tree)}
        env.pop('ORCHARD_UNIT_ID', None)
        if unit_id is not None:
            env['ORCHARD_UNIT_ID'] = str(unit_id)
        return subprocess.run(['sh', '-ec', self.script], check=True, capture_output=True, text=True, env=env)

    def test_a_board_without_a_serial_number_goes_by_the_unit_id_it_was_given(self):
        given = self.root / 'unit-id'
        # The computer's id for a MediaTek unit (12 hex digits): as it is.
        given.write_text('818AB817BDA5\n')
        self.assertEqual(self.serial(given).stdout.strip(), 'BOARD:j71t ID:818ab817bda5')
        # An ECID: hashed, in any spelling, as a serial number is.
        expected = hashlib.sha256(b'orchard-ecid-a45d028bbe0a6').hexdigest()[:12]
        for ecid in ('a45d028bbe0a6', '0x000A45D028BBE0A6\n'):
            given.write_text(ecid)
            self.assertEqual(self.serial(given).stdout.strip(), f'BOARD:j71t ID:{expected}')
        # A serial number in the tree comes first.
        (self.tree / 'serial-number').write_bytes(b'HardwareSerialA\0')
        hashed = hashlib.sha256(b'orchard-HardwareSerialA').hexdigest()[:12]
        self.assertEqual(self.serial(given).stdout.strip(), f'BOARD:j71t ID:{hashed}')
        (self.tree / 'serial-number').unlink()
        # Nothing usable given, or no file: the per-boot identity, as before.
        for text in ('', 'not hex', 'zz'):
            given.write_text(text)
            self.assertEqual(self.serial(given).stdout.strip(), f'BOOT:{BOOT} BOARD:j71t')
        self.assertEqual(self.serial(self.root / 'absent').stdout.strip(), f'BOOT:{BOOT} BOARD:j71t')

    def test_hardware_serial_is_hashed_stable_across_boots_and_distinct_per_unit(self):
        number = self.tree / 'serial-number'
        number.write_bytes(b'HardwareSerialA\0')
        first = self.serial()
        expected = hashlib.sha256(b'orchard-HardwareSerialA').hexdigest()[:12]
        self.assertEqual(first.stdout.strip(), f'BOARD:j71t ID:{expected}')
        self.assertNotIn('HardwareSerialA', first.stdout + first.stderr)
        (self.root / 'proc/sys/kernel/random/boot_id').write_text('22222222-2222-4222-8222-222222222222')
        self.assertEqual(self.serial().stdout, first.stdout)
        number.write_bytes(b'HardwareSerialB\0')
        self.assertNotEqual(self.serial().stdout, first.stdout)

    def test_missing_or_empty_serial_preserves_rescue_usb_with_a_warning(self):
        for value in (None, b'', b'\0'):
            if value is not None:
                (self.tree / 'serial-number').write_bytes(value)
            result = self.serial()
            self.assertEqual(result.stdout.strip(), f'BOOT:{BOOT} BOARD:j71t')
            self.assertIn('no device-tree serial-number', result.stderr)

    def install_serial(self, helper):
        source = (ROOT / 'boot/initramfs/install/run').read_text()
        start = source.index('serial=$(ORCHARD_UNIT_ID=/install/ecid sh /etc/orchard/usb-identity')
        line = source[start:source.index('\n', source.index('/serialnumber', start))]
        (self.root / 'run/orchard').mkdir(parents=True, exist_ok=True)
        line = line.replace('/run/orchard/', str(self.root / 'run/orchard') + '/')
        etc = self.root / 'etc/orchard'
        etc.mkdir(parents=True, exist_ok=True)
        if helper:
            (etc / 'usb-identity').write_text(self.script)
        (self.root / 'install').mkdir(exist_ok=True)
        (self.root / 'install/ecid').write_text('a45d028bbe0a6\n')
        gadget = self.root / 'gadget/strings/0x409'
        gadget.mkdir(parents=True, exist_ok=True)
        line = line.replace('/etc/orchard/', str(etc) + '/').replace('/install/ecid', str(self.root / 'install/ecid'))
        line = line.replace('/proc/sys/kernel/random/boot_id', str(self.root / 'proc/sys/kernel/random/boot_id'))
        subprocess.run(['sh', '-ec', f'board=apple,j71t; g={self.root / "gadget"}\n' + line], check=True,
                       capture_output=True, env={**os.environ, 'ORCHARD_DEVICE_TREE': str(self.tree)})
        return (gadget / 'serialnumber').read_text().strip()

    def test_install_boot_names_the_unit_beside_its_ecid(self):
        (self.tree / 'serial-number').write_bytes(b'HardwareSerialA\0')
        stable = self.serial().stdout.strip()
        self.assertIn(' ID:', f' {stable}')
        self.assertNotIn('BOOT:', stable)
        self.assertEqual(self.install_serial(helper=True), f'ECID:a45d028bbe0a6 {stable}')

    def test_install_boot_without_a_serial_number_names_the_unit_by_its_ecid_and_keeps_it(self):
        expected = hashlib.sha256(b'orchard-ecid-a45d028bbe0a6').hexdigest()[:12]
        self.assertEqual(self.install_serial(helper=True), f'ECID:a45d028bbe0a6 BOARD:j71t ID:{expected}')
        # For the finishing program, which writes it into the root.
        self.assertEqual((self.root / 'run/orchard/unit-id').read_text().strip(), expected)

    def test_install_boot_with_an_older_platform_initrd_keeps_its_old_serial(self):
        self.assertEqual(self.install_serial(helper=False), f'ECID:a45d028bbe0a6 BOOT:{BOOT} BOARD:j71t')
        self.assertFalse((self.root / 'run/orchard/unit-id').exists())

    def test_the_installed_system_says_the_id_its_install_kept(self):
        source = (ROOT / 'boot/initramfs/root/init').read_text()
        self.assertIn('serial=$(ORCHARD_UNIT_ID=/newroot/etc/orchard/unit-id sh /etc/orchard/usb-identity', source)
        disk = (ROOT / 'boot/initramfs/install/disk-root').read_text()
        self.assertIn('identity=$(ORCHARD_UNIT_ID=/disk/ecid sh /etc/orchard/usb-identity', disk)
        kept = self.root / 'newroot/etc/orchard/unit-id'
        kept.parent.mkdir(parents=True)
        kept.write_text('818ab817bda5\n')
        self.assertEqual(self.serial(kept).stdout.strip(), 'BOARD:j71t ID:818ab817bda5')

    def test_installed_and_ram_gadgets_use_the_same_stable_serial_before_binding(self):
        (self.tree / 'serial-number').write_bytes(b'HardwareSerialA\0')
        expected = self.serial().stdout.strip()
        for relative in ('boot/initramfs/root/init', 'boot/session/usb-session'):
            with self.subTest(path=relative):
                source = (ROOT / relative).read_text()
                if relative.endswith('/init'):
                    start = source.index('usb_gadget() {')
                    source = source[start:source.index('\nusb_gadget ||', start)] + '\nusb_gadget'
                else:
                    source = source[source.index('name=$(cat'):source.index('\nifconfig ')]
                for directory in ('sys/kernel/config/usb_gadget', 'sys/class/udc/usbdev',
                                  'newroot/etc', 'newroot/usr/lib', 'etc', 'usr/libexec/orchard'):
                    (self.root / directory).mkdir(parents=True, exist_ok=True)
                (self.root / 'newroot/etc/os-release').write_text('NAME="Linux"\n')
                (self.root / 'etc/hostname').write_text('ram-test\n')
                for helper in ('etc/orchard/usb-identity', 'usr/libexec/orchard/usb-identity'):
                    path = self.root / helper
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(self.script)
                source = re.sub(r'/(sys|newroot|etc|usr)/', lambda m: str(self.root) + m.group(), source)
                source = source.replace('mkdir "$g"', 'mkdir -p "$g/functions"')
                subprocess.run(['sh', '-ec', 'mount() { :; };\n' + source], check=True, capture_output=True,
                               env={**os.environ, 'ORCHARD_DEVICE_TREE': str(self.tree)})
                name = 'orchard-system' if relative.endswith('/init') else 'ram-test'
                gadget = self.root / 'sys/kernel/config/usb_gadget' / name
                self.assertEqual((gadget / 'strings/0x409/serialnumber').read_text().strip(), expected)
                self.assertEqual((gadget / 'UDC').read_text().strip(), 'usbdev')
                for function in ('ncm.usb0', 'acm.usb0'):
                    self.assertTrue((gadget / 'configs/c.1' / function).is_symlink())

    def test_install_gadget_keeps_the_stable_identity_through_handoff(self):
        source = (ROOT / 'boot/initramfs/install/run').read_text()
        helper = source.index('serial=$(ORCHARD_UNIT_ID=/install/ecid sh /etc/orchard/usb-identity')
        install = source.index('echo "ECID:$(cat /install/ecid) $serial"')
        handoff = source.index('echo "$serial" > "$g/strings/0x409/serialnumber"')
        self.assertLess(helper, install)
        self.assertLess(install, handoff)


if __name__ == '__main__':
    unittest.main()


class MacCurrentIdentity(unittest.TestCase):

    def test_the_installed_gadget_asks_for_the_mac_current_identity(self):
        init = (ROOT / 'boot/initramfs/root/init').read_text()
        gadget = init[init.index('usb_gadget() {'):init.index('\nusb_gadget ||')]
        self.assertIn('echo 0x1014 > "$g/idProduct"', gadget)
        self.assertIn('echo 0xef > "$g/bDeviceClass"', gadget)

