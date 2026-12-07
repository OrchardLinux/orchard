"""32-bit boards on the device: the initrd finds a root on LwVM partitions, and the install's
last steps inside a root without a boot partition. No device."""
import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import uuid

from install_files import install_device as D
from host_tables import DATA_ID, LINUX_ID, SYSTEM_ID, header

ROOT = Path(__file__).resolve().parents[1]


class RootLookup(unittest.TestCase):
    """orchard's initrd finds a root on the partitions the kernel's LwVM reader added."""
    INIT = ROOT / 'boot/initramfs/root/init'

    def function(self, name):
        return re.search(rf'^{name}\(\) \{{.*?^\}}', self.INIT.read_text(), re.M | re.S).group(0)

    def lookup(self, image, number, sector=512):
        """The init's own lookup line, GPT first, then LwVM."""
        script = (self.function('gpt_partuuid') + '\n' + self.function('lwvm_partuuid') + '\n' +
                  'id=$(gpt_partuuid "$0" "$1" "$2") || id=$(lwvm_partuuid "$0" "$2"); echo "$id"')
        result = subprocess.run(['sh', '-c', script, str(image), str(sector), str(number)], capture_output=True, text=True)
        return result.stdout.strip() or None

    def test_every_lwvm_entry_reads_as_the_partuuid_the_kernel_gives_it(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / 'lwvm'
            image.write_bytes(header() + bytes(8192))
            self.assertEqual([self.lookup(image, n) for n in (1, 2, 3, 4)], [SYSTEM_ID, DATA_ID, LINUX_ID, None])

    def test_gpt_disks_read_exactly_as_before(self):
        from test_root_initrd import gpt
        guids = [str(uuid.uuid4()) for _ in range(2)]
        with tempfile.TemporaryDirectory() as directory:
            for sector in (512, 4096):
                image = Path(directory) / f'gpt-{sector}'
                gpt(image, sector, [guids[0], None, guids[1]])
                with self.subTest(sector=sector):
                    self.assertEqual([self.lookup(image, n, sector) for n in (1, 2, 3)], [guids[0], None, guids[1]])
            blank = Path(directory) / 'blank'
            blank.write_bytes(bytes(16384))
            self.assertIsNone(self.lookup(blank, 1, 4096))

    def test_the_init_tries_gpt_first(self):
        text = self.INIT.read_text()
        self.assertIn('id=$(gpt_partuuid "/dev/$disk" "$sector" "$(cat "$number")") ||\n'
                      '            id=$(lwvm_partuuid "/dev/$disk" "$(cat "$number")")', text)


class Finish(unittest.TestCase):
    """Inside the new root without a boot partition: the entry stays in the root's /boot."""
    def run_finish(self, kernel, boot, recovery_identity=False, installed_python=True,
                   identity_profile='p105ap', **extra):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name) / 'root'
        source = root / 'usr/lib/modules/6.12'
        (source / 'dtb').mkdir(parents=True)
        (source / 'vmlinuz').write_bytes(kernel)
        (source / 'initrd').write_bytes(b'initrd')
        (source / 'dtb/s5l8942x-p105.dtb').write_bytes(b'dtb')
        (root / 'boot').mkdir()
        (root / 'etc').mkdir()
        (root / 'usr/lib/systemd').mkdir(parents=True, exist_ok=True)
        (root / 'usr/lib/systemd/systemd').write_bytes(b'')
        layer = Path(work.name) / 'layer.tar.gz'
        layer.write_bytes(b'')
        plan = {'layer': {'path': str(layer), 'bytes': 0, 'sha256': '', 'expanded_bytes': 0}, 'firmware': None,
                'account': None, 'boot': boot,
                'root': {'partuuid': LINUX_ID, 'fs_uuid': '5f0c2a1e-0000-4000-8000-000000000001'},
                'entry': {'id': 'omarchy', 'title': 'Omarchy', 'options': 'rootwait', 'devicetree': 's5l8942x-p105.dtb'},
                **extra}
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(D, 'install_kernel', return_value={'files': 0}))
            stack.enter_context(mock.patch.object(D, 'emit'))
            if recovery_identity:
                if installed_python:
                    python = root / 'usr/bin/python3'
                    python.parent.mkdir(parents=True)
                    python.write_bytes(b'python')
                identity = Path(work.name) / 'identity.json'
                boot_id = Path(work.name) / 'boot_id'
                current_boot = '12345678-1234-4abc-8def-123456789abc'
                identity.write_text(json.dumps({'profile': identity_profile, 'ecid': 1234,
                                                'boot_id': current_boot}))
                identity.chmod(0o600)
                boot_id.write_text(current_boot + '\n')
                stack.enter_context(mock.patch.object(D, 'RECOVERY_IDENTITY', identity))
                stack.enter_context(mock.patch.object(D, 'RECOVERY_BOOT_ID', boot_id))
                stack.enter_context(mock.patch.object(D, 'RECOVERY_IDENTITY_OWNER', os.getuid()))
            D.finish(plan, root, {SYSTEM_ID}, None)
        return root

    def test_the_root_names_itself_by_filesystem_and_keeps_the_entry_in_boot(self):
        from test_cascadia_loader import kernel
        root = self.run_finish(kernel(), None)
        self.assertEqual((root / 'etc/fstab').read_text(), 'UUID=5f0c2a1e-0000-4000-8000-000000000001 / ext4 rw,relatime 0 1\n')
        conf = (root / 'boot/loader/entries/omarchy-33333333-6.12.conf').read_text()
        self.assertIn(f'options root=PARTUUID={LINUX_ID} rw rootwait\n', conf)
        self.assertIn('architecture arm\n', conf)
        self.assertEqual((root / 'boot/omarchy-33333333/6.12/s5l8942x-p105.dtb').read_bytes(), b'dtb')

    def test_lwvm_names_boot_by_its_reviewed_entry_number(self):
        from test_cascadia_loader import kernel
        boot = {'partuuid': '44444444-0000-4000-8000-000000000001',
                'fs_uuid': '1a2b3c4d', 'number': 4}
        root = self.run_finish(kernel(), boot, disk={'path': '/dev/applesftl0', 'table': 'lwvm'})
        self.assertEqual((root / 'etc/fstab').read_text(),
                         'UUID=5f0c2a1e-0000-4000-8000-000000000001 / ext4 rw,relatime 0 1\n'
                         '/dev/applesftl0p4 /boot vfat rw,relatime,fmask=0077,dmask=0077,'
                         'nofail,x-systemd.device-timeout=5s 0 2\n')

    def test_64_bit_entries_and_fstab_are_as_before(self):
        root = self.run_finish(b'KERNEL', {'partuuid': '44444444-0000-4000-8000-000000000001'})
        self.assertEqual((root / 'etc/fstab').read_text(),
                         f'PARTUUID={LINUX_ID} / ext4 rw,relatime 0 1\n'
                         'PARTUUID=44444444-0000-4000-8000-000000000001 /boot vfat rw,relatime,fmask=0077,dmask=0077 0 2\n')
        self.assertIn('architecture aa64\n', (root / 'boot/loader/entries/omarchy-33333333-6.12.conf').read_text())
        # The system just installed starts next.
        self.assertEqual((root / 'boot/loader/loader.conf').read_text(), 'default omarchy-33333333-*\n')

        self.assertFalse((root / 'boot/orchard/disk.json').exists(), 'only a disk file says whose it is')
        self.assertFalse((root / 'usr/lib/systemd/system-shutdown/orchard-disk').exists())

    def test_a_disk_file_says_which_device_and_system_it_was_made_for(self):
        import json
        record = {'ecid': '11223344556677', 'board': 'j71b', 'distribution': 'Omarchy A'}
        root = self.run_finish(b'KERNEL', {'partuuid': '44444444-0000-4000-8000-000000000001'}, disk_file=record)
        self.assertEqual(json.loads((root / 'boot/orchard/disk.json').read_text()), record)
        hook = root / 'usr/lib/systemd/system-shutdown/orchard-disk'
        self.assertTrue(hook.stat().st_mode & 0o100, 'systemd runs it at shutdown')
        self.assertIn('kill -USR1', hook.read_text())

    def test_an_unselected_lwvm_finish_keeps_the_legacy_first_boot_marker(self):
        from test_cascadia_loader import kernel
        root = self.run_finish(kernel(), None, disk={'table': 'lwvm'},
                               ready='/run/omarchy-session/ready.json')
        service = (root / 'etc/systemd/system/orchard-ready.service').read_text()
        self.assertNotIn('RemainAfterExit=yes', service)
        self.assertNotIn('ORCHARD SESSION READY 2',
                         (root / 'usr/libexec/orchard/announce-ready').read_text())
        self.assertTrue((root / 'var/lib/orchard/announce-ready').exists())

    def test_exact_p105_plan_selects_every_boot_evidence_and_xbootldr(self):
        from test_cascadia_loader import kernel
        boot = {'partuuid': '44444444-0000-4000-8000-000000000001',
                'fs_uuid': '1A2B3C4D', 'number': 4}
        root_plan = {'partuuid': LINUX_ID, 'fs_uuid': '5f0c2a1e-0000-4000-8000-000000000001',
                     'number': 3}
        root = self.run_finish(
            kernel(), boot, recovery_identity=True, root=root_plan,
            disk={'path': '/dev/applesftl0', 'table': 'lwvm'},
            installed_evidence=D.P105_INSTALLED_EVIDENCE,
            ready='/run/omarchy-session/ready.json')
        service = (root / 'etc/systemd/system/orchard-ready.service').read_text()
        self.assertIn('RemainAfterExit=yes', service)
        self.assertIn('ORCHARD SESSION READY 2',
                      (root / 'usr/libexec/orchard/announce-ready').read_text())
        self.assertFalse((root / 'var/lib/orchard/announce-ready').exists())
        self.assertIn('/dev/applesftl0p4 /boot vfat', (root / 'etc/fstab').read_text())

    def test_p105_evidence_selection_requires_geometry_identity_and_python(self):
        from test_cascadia_loader import kernel
        boot = {'partuuid': '44444444-0000-4000-8000-000000000001',
                'fs_uuid': '1A2B3C4D', 'number': 4}
        root = {'partuuid': LINUX_ID, 'fs_uuid': '5f0c2a1e-0000-4000-8000-000000000001',
                'number': 3}
        base = {'root': root, 'disk': {'path': '/dev/applesftl0', 'table': 'lwvm'},
                'installed_evidence': D.P105_INSTALLED_EVIDENCE,
                'ready': '/run/omarchy-session/ready.json'}
        cases = {
            'missing boot': ({**base, 'boot': None}, {'recovery_identity': True}),
            'missing identity': (base, {}),
            'another board identity': (base, {'recovery_identity': True, 'identity_profile': 'j71b'}),
            'missing python': (base, {'recovery_identity': True, 'installed_python': False}),
        }
        for name, (plan, options) in cases.items():
            with self.subTest(name=name), self.assertRaises(D.InstallError):
                self.run_finish(kernel(), plan.get('boot', boot), **options,
                                **{key: value for key, value in plan.items() if key != 'boot'})


    def test_a_release_with_a_ready_file_says_so_once_on_the_serial_console(self):
        def run(**extra):
            work = tempfile.TemporaryDirectory()
            self.addCleanup(work.cleanup)
            root = Path(work.name)
            (root / 'usr/lib/systemd').mkdir(parents=True)
            (root / 'usr/lib/systemd/systemd').write_bytes(b'')
            D.announce_ready(root, '/run/omarchy-session/ready.json') if not extra else None
            return root
        root = run()
        units = root / 'etc/systemd/system'
        self.assertIn('PathExists=/run/omarchy-session/ready.json', (units / 'orchard-ready.path').read_text())
        self.assertTrue((units / 'paths.target.wants/orchard-ready.path').is_symlink())
        self.assertTrue((root / 'var/lib/orchard/announce-ready').exists(), 'the first start only')
        script = (root / 'usr/libexec/orchard/announce-ready').read_text()
        self.assertIn('ORCHARD READY', script)
        self.assertIn('/dev/ttyGS0', script)
        with self.assertRaises(D.InstallError):
            D.announce_ready(root, '/etc/passwd')
        # Finished as a disk file, the system doesn't start after the install: nothing to announce.
        record = {'ecid': '1', 'board': 'j71b', 'distribution': 'Omarchy A'}
        disk = self.run_finish(b'KERNEL', {'partuuid': '44444444-0000-4000-8000-000000000001'}, disk_file=record, ready='/run/x/ready.json')
        self.assertFalse((disk / 'etc/systemd/system/orchard-ready.path').exists())


class InstalledSessionEvidence(unittest.TestCase):
    READY = '/run/omarchy-session/ready.json'
    BOOT_ID = '12345678-1234-4abc-8def-123456789abc'
    ROOT_UUID = '5f0c2a1e-0000-4000-8000-000000000001'
    BOOT_PARTUUID = '44444444-0000-4000-8000-000000000001'
    PID = 321

    def fixture(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name) / 'root'
        (root / 'usr/lib/systemd').mkdir(parents=True)
        (root / 'usr/lib/systemd/systemd').write_bytes(b'')
        uid = os.getuid()
        wayland = f'/run/user/{uid}/wayland-1'
        ready = root / self.READY.lstrip('/')
        ready.parent.mkdir(parents=True)
        ready.write_text(json.dumps({'boot_id': self.BOOT_ID, 'shell_pid': self.PID,
                                     'wayland_socket': wayland}))
        ready.chmod(0o644)

        (root / 'proc/sys/kernel/random').mkdir(parents=True)
        (root / 'proc/sys/kernel/random/boot_id').write_text(self.BOOT_ID + '\n')
        (root / 'proc/sys/kernel/pid_max').write_text('4194304\n')
        process = root / f'proc/{self.PID}'
        process.mkdir()
        (process / 'status').write_text(f'Name:\tquickshell\nState:\tS (sleeping)\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n')
        (process / 'stat').write_text(f'{self.PID} (quickshell) ' + ' '.join(['S'] + ['0'] * 18 + ['12345']) + '\n')

        socket_path = root / wayland.lstrip('/')
        socket_path.parent.mkdir(parents=True)
        wayland_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        wayland_socket.bind(str(socket_path))
        wayland_socket.listen(8)
        self.addCleanup(wayland_socket.close)

        mountinfo = root / 'proc/self/mountinfo'
        mountinfo.parent.mkdir(parents=True)
        mountinfo.write_text(
            '20 1 0:20 / / rw - ext4 /dev/applesftl0p3 rw\n'
            '21 20 0:21 / /boot rw - vfat /dev/applesftl0p4 rw\n')
        devices = root / 'dev'
        devices.mkdir()
        root_device = devices / 'applesftl0p3'
        boot_device = devices / 'applesftl0p4'
        root_device.write_bytes(b'root')
        boot_device.write_bytes(b'boot')
        by_uuid = devices / 'disk/by-uuid'
        by_partuuid = devices / 'disk/by-partuuid'
        by_uuid.mkdir(parents=True)
        by_partuuid.mkdir(parents=True)
        (by_uuid / self.ROOT_UUID).symlink_to('../../applesftl0p3')
        (by_partuuid / self.BOOT_PARTUUID).symlink_to('../../applesftl0p4')
        chosen = root / 'proc/device-tree/chosen'
        chosen.mkdir(parents=True)
        values = {
            'orchard,m1n1-bls-entry': 'omarchy-a',
            'orchard,m1n1-sftl-map-runs': '42',
            'orchard,m1n1-linux-bytes': '12345678',
            'orchard,m1n1-initrd-bytes': '4567',
            'orchard,m1n1-devicetree-bytes': '9876',
            'orchard,m1n1-bls-entry-path': '/loader/entries/omarchy-a.conf',
            'orchard,m1n1-kernel-command-line':
                f'root=UUID={self.ROOT_UUID} rw quiet splash',
        }
        for name, value in values.items():
            (chosen / name).write_bytes(value.encode() + b'\0')

        D.announce_ready(root, self.READY, D.P105_INSTALLED_EVIDENCE)
        return {'root': root, 'ready': ready, 'socket': socket_path, 'socket_handle': wayland_socket,
                'mountinfo': mountinfo, 'chosen': chosen, 'serial': root / 'serial', 'uid': uid,
                'by_uuid': by_uuid, 'by_partuuid': by_partuuid,
                'root_device': root_device, 'boot_device': boot_device}

    def run_service(self, fixture):
        script = fixture['root'] / 'usr/libexec/orchard/announce-ready'
        return subprocess.run([sys.executable, str(script), '--test', str(fixture['root']),
                               str(fixture['serial'])], capture_output=True, text=True, timeout=5)

    def evidence(self, fixture):
        lines = fixture['serial'].read_bytes().splitlines()
        self.assertEqual(lines[0], f'ORCHARD READY {self.BOOT_ID}'.encode())
        prefix = b'ORCHARD SESSION READY 2 '
        self.assertTrue(lines[1].startswith(prefix))
        encoded = lines[1][len(prefix):]
        self.assertNotIn(b'=', encoded)
        payload = base64.urlsafe_b64decode(encoded + b'=' * (-len(encoded) % 4))
        evidence = json.loads(payload)
        self.assertEqual(payload, json.dumps(evidence, ensure_ascii=False, separators=(',', ':'),
                                             sort_keys=True).encode())
        return evidence

    def test_lwvm_installs_every_boot_validated_session_evidence(self):
        fixture = self.fixture()
        units = fixture['root'] / 'etc/systemd/system'
        self.assertNotIn('ConditionPathExists', (units / 'orchard-ready.path').read_text())
        self.assertIn('RemainAfterExit=yes', (units / 'orchard-ready.service').read_text())
        self.assertFalse((fixture['root'] / 'var/lib/orchard/announce-ready').exists())
        result = self.run_service(fixture)
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = self.evidence(fixture)
        self.assertEqual((evidence['kind'], evidence['schema'], evidence['kernel_boot_id']),
                         ('orchard.session-ready.v2', 2, self.BOOT_ID))
        ready_raw = fixture['ready'].read_bytes()
        self.assertEqual(evidence['ready']['sha256'], hashlib.sha256(ready_raw).hexdigest())
        self.assertEqual(evidence['ready']['size'], len(ready_raw))
        self.assertEqual(base64.b64decode(evidence['ready']['raw_base64'], validate=True), ready_raw)
        self.assertEqual((evidence['ready']['shell_pid'], evidence['ready']['shell_uid']),
                         (self.PID, fixture['uid']))
        self.assertEqual(evidence['mounts'], {
            '/': {'filesystem_uuid': self.ROOT_UUID, 'fstype': 'ext4',
                  'source': '/dev/applesftl0p3'},
            '/boot': {'fstype': 'vfat', 'partuuid': self.BOOT_PARTUUID,
                      'source': '/dev/applesftl0p4'},
        })
        self.assertEqual(set(evidence['chosen']), {
            'orchard,m1n1-bls-entry', 'orchard,m1n1-sftl-map-runs',
            'orchard,m1n1-linux-bytes', 'orchard,m1n1-initrd-bytes',
            'orchard,m1n1-devicetree-bytes', 'orchard,m1n1-bls-entry-path',
            'orchard,m1n1-kernel-command-line',
        })
        self.assertEqual(evidence['chosen']['orchard,m1n1-bls-entry-path'],
                         '/loader/entries/omarchy-a.conf')
        self.assertIn(f'root=UUID={self.ROOT_UUID}',
                      evidence['chosen']['orchard,m1n1-kernel-command-line'])

    def test_ready_raw_bytes_are_preserved_at_the_hard_limit(self):
        fixture = self.fixture()
        raw = fixture['ready'].read_bytes()
        fixture['ready'].write_bytes(raw + b' ' * (4096 - len(raw)))
        result = self.run_service(fixture)
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = self.evidence(fixture)
        self.assertEqual(evidence['ready']['size'], 4096)
        self.assertTrue(evidence['ready']['raw_base64'].endswith('=='))
        self.assertEqual(base64.b64decode(evidence['ready']['raw_base64'], validate=True),
                         fixture['ready'].read_bytes())

    def test_kernel_command_line_preserves_m1n1_utf8_boundaries(self):
        values = (f'root=UUID={self.ROOT_UUID}\trw quiet', 'x' * 1023)
        for value in values:
            with self.subTest(bytes=len(value.encode())):
                fixture = self.fixture()
                path = fixture['chosen'] / 'orchard,m1n1-kernel-command-line'
                path.write_bytes(value.encode() + b'\0')
                result = self.run_service(fixture)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.evidence(fixture)['chosen']['orchard,m1n1-kernel-command-line'], value)

    def test_ready_file_protections_fail_before_serial_output(self):
        for case in ('mode', 'extra-key', 'oversize', 'symlink'):
            with self.subTest(case=case):
                fixture = self.fixture()
                if case == 'mode':
                    fixture['ready'].chmod(0o600)
                elif case == 'extra-key':
                    value = json.loads(fixture['ready'].read_text())
                    value['extra'] = True
                    fixture['ready'].write_text(json.dumps(value))
                elif case == 'oversize':
                    fixture['ready'].write_bytes(b'x' * 4097)
                else:
                    real = fixture['ready'].with_name('ready.real')
                    fixture['ready'].rename(real)
                    fixture['ready'].symlink_to(real.name)
                result = self.run_service(fixture)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(fixture['serial'].exists())

    def test_live_boot_process_and_socket_are_required(self):
        for case in ('boot', 'uid', 'socket', 'stale-socket'):
            with self.subTest(case=case):
                fixture = self.fixture()
                if case == 'boot':
                    value = json.loads(fixture['ready'].read_text())
                    value['boot_id'] = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
                    fixture['ready'].write_text(json.dumps(value))
                elif case == 'uid':
                    (fixture['root'] / f'proc/{self.PID}/status').write_text(
                        'Name:\tquickshell\nState:\tS (sleeping)\nUid:\t0\t0\t0\t0\n')
                elif case == 'socket':
                    fixture['socket_handle'].close()
                    fixture['socket'].unlink()
                    fixture['socket'].write_text('not a socket')
                else:
                    fixture['socket_handle'].close()
                result = self.run_service(fixture)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(fixture['serial'].exists())

    def test_service_pins_proc_and_matches_the_tools_line_bound(self):
        fixture = self.fixture()
        source = (fixture['root'] / 'usr/libexec/orchard/announce-ready').read_text()
        self.assertIn('os.pidfd_open(pid, 0)', source)
        self.assertIn("dir_fd=directory", source)
        self.assertGreaterEqual(source.count('pidfd_live(pidfd)'), 2)
        self.assertIn('MAX_LINE = 16 << 10', source)
        self.assertIn('MAX_BLOCK_ALIASES = 256', source)
        self.assertIn("SESSION_PREFIX = b'ORCHARD SESSION READY 2 '", source)
        self.assertIn('len(session) > MAX_LINE', source)

    def test_mount_aliases_and_seven_chosen_properties_are_required(self):
        cases = ('mount', 'missing-alias', 'wrong-alias', 'duplicate-alias', 'missing-chosen',
                 'bad-path', 'noncanonical-chosen', 'oversize-command-line')
        for case in cases:
            with self.subTest(case=case):
                fixture = self.fixture()
                if case == 'mount':
                    fixture['mountinfo'].write_text(
                        '20 1 0:20 / / rw - ext4 /dev/applesftl0p2 rw\n'
                        '21 20 0:21 / /boot rw - vfat /dev/applesftl0p4 rw\n')
                elif case == 'missing-alias':
                    (fixture['by_uuid'] / self.ROOT_UUID).unlink()
                elif case == 'wrong-alias':
                    alias = fixture['by_uuid'] / self.ROOT_UUID
                    alias.unlink()
                    alias.symlink_to('../../applesftl0p4')
                elif case == 'duplicate-alias':
                    (fixture['by_uuid'] / 'aaaaaaaa-0000-4000-8000-000000000001').symlink_to(
                        '../../applesftl0p3')
                elif case == 'missing-chosen':
                    (fixture['chosen'] / 'orchard,m1n1-bls-entry-path').unlink()
                elif case == 'bad-path':
                    (fixture['chosen'] / 'orchard,m1n1-bls-entry-path').write_bytes(
                        b'/loader/entries/nested/omarchy-a.conf\0')
                elif case == 'noncanonical-chosen':
                    (fixture['chosen'] / 'orchard,m1n1-sftl-map-runs').write_bytes(b'042\0')
                else:
                    (fixture['chosen'] / 'orchard,m1n1-kernel-command-line').write_bytes(
                        b'x' * 1024 + b'\0')
                result = self.run_service(fixture)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(fixture['serial'].exists())

    def test_block_alias_directory_has_a_hard_entry_bound(self):
        fixture = self.fixture()
        for number in range(256):
            (fixture['by_uuid'] / f'other-{number:03}').write_bytes(b'')
        result = self.run_service(fixture)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(fixture['serial'].exists())


if __name__ == '__main__':
    unittest.main()
