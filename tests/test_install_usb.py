"""The raw-USB install receiver (boot/initramfs/recovery/orchard-install-usb.c) against docs/install-protocol.md.

The receiver is compiled with this computer's compiler and run with --test DIR: one Unix-socket
connection per USB session, a sparse disk image with a real GPT, and the programs it runs
(orchard-write, tune2fs, resize2fs, mount, umount, chroot) replaced by the small shell scripts below.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import struct
import subprocess
import tempfile
import time
import unittest
import uuid
import zlib

from orchard import install_layout
from install_files import install_device as D
import host_tables
from orchard.hardware import ROOT

SOURCE = ROOT / 'boot/initramfs/recovery/orchard-install-usb.c'
INFO, INSPECT, PUT, PLAN, STREAM, DATA = 1, 2, 3, 4, 5, 6
OK, ERROR, EVENT = 0x81, 0x82, 0x83
BLOCK = 4096
BLOCKS = 4 << 20        # a 16 GiB disk
APFS = '7c3457ef-0000-11aa-aa11-00306543ecac'
ECID = 0x1a2b3c4d5e6f
BOOT_ID = 'b0070000-2222-4333-8444-555555555555'
ROOT_ID = '66666666-7777-4888-8999-aaaaaaaaaaaa'
P105_PHYSICAL_HEADER_SHA256 = {
    2: '44520d3fcb5cba482918c790661ab47146af80f610d51f84ab7ceee1fe8a6934',
    3: '8642bfc0b3458d702480b788a52a6be27b0ccaf8c35cecf8f469558d42e8aee9',
    4: 'ab931f2cdb5db1d3e0722edeb8020f06ea721fe84ffb468a75916d9c7affc10e',
}
P105_PHYSICAL_SYSTEM_BEGIN = 24576

# What the receiver runs, as the test needs it: each logs its call to DIR/calls.
MOCKS = {
    'orchard-write': '''here=$(dirname "$0")/..
echo "orchard-write $*" >> "$here/calls"
cat > "$here/written"
[ "$(wc -c < "$here/written")" -eq "$4" ] || exit 1
echo "{\\"bytes\\": $4}"
''',
    'tune2fs': 'echo "tune2fs $*" >> "$(dirname "$0")/../calls"\n',
    'resize2fs': 'echo "resize2fs $*" >> "$(dirname "$0")/../calls"\n',
    'mount': '''echo "mount $*" >> "$(dirname "$0")/../calls"
if [ "$2" = ext4 ]; then mkdir -p "$4/etc"; printf 'NAME="Omarchy"\\nID=omarchy-a\\nVERSION_ID=0.4.0\\n' > "$4/etc/os-release"; fi
''',
    'umount': 'echo "umount $*" >> "$(dirname "$0")/../calls"\n',
    'chroot': '''here=$(dirname "$0")/..
echo "chroot $*" >> "$here/calls"
[ -e "$here/run/secrets.json" ] && echo "secrets staged" >> "$here/calls"
[ -e "$here/run/install_device.py" ] && echo "script staged" >> "$here/calls"
for line in '{"event": "step", "step": "firmware", "state": "done"}' \\
            '{"event": "step", "step": "remove-old-entries", "state": "done"}' \\
            '{"event": "step", "step": "account", "state": "done"}' \\
            '{"event": "step", "step": "platform-layer", "state": "done"}' \\
            '{"event": "step", "step": "boot-entry", "state": "done", "entry": "omarchy-a-1234-7.0.conf"}' \\
            '{"event": "step", "step": "boot-default", "state": "done"}' \\
            '{"event": "finished"}'; do echo "$line"; done
''',
}


def adt_nodes(ecids):
    """An Apple device tree whose chosen nodes have these optional ECIDs."""
    def prop(name, value):
        return name.encode().ljust(32, b'\0') + struct.pack('<I', len(value)) + value + bytes(-len(value) % 4)
    children = []
    for ecid in ecids:
        properties = [prop('name', b'chosen\0')]
        if ecid is not None:
            properties.append(prop('unique-chip-id', struct.pack('<Q', ecid)))
        children.append(struct.pack('<II', len(properties), 0) + b''.join(properties))
    return struct.pack('<II', 1, len(children)) + prop('name', b'device-tree\0') + b''.join(children)


def adt(ecid):
    """An Apple device tree with one /chosen/unique-chip-id."""
    return adt_nodes([ecid])


def write_gpt(path, container=True):
    """A disk with an APFS container in its first GiB and free space after it, both GPT copies.
    Without CONTAINER the table is empty: what is left once Apple's partition was deleted by hand."""
    table = bytearray(128 * 128)
    if container:
        table[:128] = host_tables.entry_bytes(APFS, str(uuid.uuid4()), 6, 262144, 'Container')
    first, last = 6, BLOCKS - 6

    def header(current, backup, entries):
        raw = bytearray(92)
        raw[:8] = b'EFI PART'
        struct.pack_into('<II', raw, 8, 0x10000, 92)
        struct.pack_into('<QQQQ', raw, 24, current, backup, first, last)
        raw[56:72] = uuid.UUID(int=7).bytes_le
        struct.pack_into('<QIII', raw, 72, entries, 128, 128, zlib.crc32(table))
        struct.pack_into('<I', raw, 16, zlib.crc32(raw))
        return bytes(raw).ljust(BLOCK, b'\0')
    with open(path, 'wb') as disk:
        disk.truncate(BLOCKS * BLOCK)
        disk.seek(BLOCK)
        disk.write(header(1, BLOCKS - 1, 2) + table)
        if container:
            disk.seek(6 * BLOCK + 32)
            disk.write(b'NXSB')
        disk.seek((BLOCKS - 5) * BLOCK)
        disk.write(table + header(BLOCKS - 1, 1, BLOCKS - 5))


def read_gpt(path, lba=1):
    with open(path, 'rb') as disk:
        disk.seek(lba * BLOCK)
        header = disk.read(BLOCK)
        entries_lba, count, size = struct.unpack_from('<QII', header, 72)
        disk.seek(entries_lba * BLOCK)
        return header, disk.read(count * size)


class Link:
    """One USB session: framed messages over the receiver's test socket."""
    def __init__(self, path):
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.settimeout(15)
        self.socket.connect(str(path))
        self.events = []

    def close(self):
        self.socket.close()

    def send(self, kind, payload=b'{}', flags=0, length=None):
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode()
        self.socket.sendall(struct.pack('<BBHI', kind, flags, 0, len(payload) if length is None else length) + payload)

    def exactly(self, size):
        data = b''
        while len(data) < size:
            chunk = self.socket.recv(size - len(data))
            if not chunk:
                raise EOFError('the receiver closed the link')
            data += chunk
        return data

    def message(self):
        kind, flags, reserved, size = struct.unpack('<BBHI', self.exactly(8))
        assert flags == 0 and reserved == 0
        return kind, json.loads(self.exactly(size))

    def answer(self):
        while True:
            kind, body = self.message()
            if kind != EVENT:
                return kind, body
            self.events.append(body)

    def request(self, kind, payload=b'{}'):
        self.send(kind, payload)
        return self.answer()

    def transfer(self, kind, data, announced=None, sha256=None, name=None):
        body = {'bytes': len(data), 'sha256': sha256 or hashlib.sha256(data).hexdigest()}
        if name is not None:
            body['name'] = name
        answer = self.request(kind, announced or body)
        if answer[0] != OK:
            return answer
        for offset in range(0, len(data), 1 << 20):
            self.send(DATA, data[offset:offset + (1 << 20)])
        return self.answer()

    def until(self, event, seconds=20):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            kind, body = self.message()
            if kind == EVENT:
                self.events.append(body)
                if body['event'] == event:
                    return body
        raise AssertionError(f'no {event} event')


@unittest.skipUnless(shutil.which('cc'), 'no C compiler')
class Receiver(unittest.TestCase):
    ecid = ECID
    add_on_ecid = ECID
    add_on_mode = 0o644
    compatible = b'apple,j71b\0apple,t8010\0'
    container = True

    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.program = Path(cls.build.name) / 'orchard-install-usb'
        subprocess.run(['cc', '-O1', '-Wall', '-Wextra', '-Werror', '-pthread', '-o', str(cls.program), str(SOURCE)],
                       check=True, timeout=120)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.dir = Path(work.name)
        for name in ('run', 'bin', 'newroot'):
            (self.dir / name).mkdir()
        self.disk = self.dir / 'disk'
        write_gpt(self.disk, self.container)
        for number in range(1, 9):     # the partition nodes the kernel would add
            (self.dir / f'disk{number}').touch()
        if self.add_on_ecid is not None:
            (self.dir / 'ecid').write_text(f'{self.add_on_ecid:x}\n')
            (self.dir / 'ecid').chmod(self.add_on_mode)
        tree = self.device_adt()
        if tree is not None:
            (self.dir / 'adt').write_bytes(tree)
        (self.dir / 'compatible').write_bytes(self.compatible)
        (self.dir / 'boot_id').write_text('5f0c7a5e-0000-4000-8000-000000000001\n')
        for name, text in MOCKS.items():
            (self.dir / 'bin' / name).write_text('#!/bin/sh\n' + text)
            (self.dir / 'bin' / name).chmod(0o755)
        (self.dir / 'bin/install_device.py').write_text('# the finishing program\n')
        (self.dir / 'bin/boot-entries').write_text('# boot-entries\n')
        with open(self.dir / 'log', 'wb') as log:      # what the receiver says, for a failing test
            self.process = subprocess.Popen([str(self.program), '--test', str(self.dir)],
                                            stdout=subprocess.DEVNULL, stderr=log)
        self.addCleanup(self.stop)
        deadline = time.monotonic() + 10
        while not (self.dir / 'socket').exists():
            self.assertLess(time.monotonic(), deadline, 'the receiver did not start')
            time.sleep(0.02)
        self.link = self.connect()

    def stop(self):
        self.process.kill()
        self.process.wait(timeout=10)

    def connect(self):
        link = Link(self.dir / 'socket')
        self.addCleanup(link.close)
        return link

    def device_adt(self):
        return adt(self.ecid)

    def head(self):
        with open(self.disk, 'rb') as disk:
            return disk.read(64 * BLOCK)

    def ok(self, answer):
        self.assertEqual(answer[0], OK, answer[1])
        return answer[1]

    def refused(self, answer, code):
        self.assertEqual(answer[0], ERROR, answer[1])
        self.assertEqual(answer[1]['code'], code, answer[1])

    # --- the plan's files ---

    image = os.urandom(300_000)
    root_map = {'format': 1, 'block_size': 4096, 'blocks': 1000, 'restored_bytes': 15 * 4096,
                'ranges': [[0, 10], [20, 5]]}
    layer = b'LAYER' * 1000
    firmware = b'FIRMWARE' * 100

    def files(self):
        return {'platform.tar.gz': self.layer, 'firmware.tar.gz': self.firmware}

    def make_plan(self, layout, account=True):
        option = install_layout.options(layout)[0]

        def receipt(name, data, **extra):
            return {'path': '/run/orchard/' + name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(), **extra}
        image = {'bytes': len(self.image), 'sha256': hashlib.sha256(self.image).hexdigest(),
                 'expanded_bytes': 1 << 30, 'map': self.root_map}
        entry = {'id': 'omarchy-a', 'title': 'Omarchy', 'options': 'rootwait', 'devicetree': 't8010-j71b.dtb'}
        return install_layout.plan(layout, option, image, entry,
                                   layer=receipt('platform.tar.gz', self.layer, expanded_bytes=1 << 28),
                                   firmware=receipt('firmware.tar.gz', self.firmware),
                                   account={'user': 'user', 'password': True, 'pin': True, 'passwordless_sudo': False,
                                            'ssh_keys': []} if account else None)

    def put_all(self, link=None):
        for name, data in self.files().items():
            self.ok((link or self.link).transfer(PUT, data, name=name))


class Requests(Receiver):
    def test_info_names_this_device_and_its_phase(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual(info, {'protocol': 1, 'ecid': f'{ECID:x}', 'board': 'j71b',
                                'boot_id': '5f0c7a5e-0000-4000-8000-000000000001', 'phase': 'ready', 'staged': [],
                                'stream': None, 'record': None, 'error': None})
        identity = self.dir / 'run/identity.json'
        self.assertEqual(json.loads(identity.read_text()), {
            'profile': 'j71b', 'ecid': ECID, 'boot_id': '5f0c7a5e-0000-4000-8000-000000000001'})
        info = identity.stat()
        self.assertTrue(stat.S_ISREG(info.st_mode))
        self.assertEqual((stat.S_IMODE(info.st_mode), info.st_uid, info.st_nlink), (0o600, os.geteuid(), 1))
        self.assertFalse((self.dir / 'run/identity.json.part').exists())

    def test_messages_combined_in_one_write_are_each_answered(self):
        frame = struct.pack('<BBHI', INFO, 0, 0, 2) + b'{}'
        self.link.socket.sendall(frame * 3)
        for _ in range(3):
            self.assertEqual(self.ok(self.link.answer())['phase'], 'ready')

    def test_inspect_reports_install_devices_layout_and_the_disk_size(self):
        layout = self.ok(self.link.request(INSPECT))
        header, entries = read_gpt(self.disk)
        disk, partitions, free = D.parse_gpt(str(self.disk), BLOCK, header, entries)
        self.assertEqual(layout['disk'], {**disk, 'bytes': BLOCKS * BLOCK})
        self.assertEqual(layout['free'], free)
        self.assertEqual(layout['partitions'], [{**p, 'fs': 'apfs', 'fs_uuid': None, 'label': None} for p in partitions])

    def test_put_stages_plain_names_only_root_alone(self):
        for name in ('../escape', 'a/b', 'done', 'identity.json', 'plan.json', 'receiver-state.json', 'root.discard.intent',
                     'root.discarded', '.hidden', 'x.part', '', 'a' * 101):
            with self.subTest(name=name):
                self.refused(self.link.request(PUT, {'name': name, 'bytes': 1, 'sha256': '0' * 64}), 'bad-name')
        self.assertEqual(self.ok(self.link.transfer(PUT, b'hello', name='layer.tar.zst')),
                         {'name': 'layer.tar.zst', 'bytes': 5})
        staged = self.dir / 'run/layer.tar.zst'
        self.assertEqual(staged.read_bytes(), b'hello')
        self.assertEqual(stat.S_IMODE(staged.stat().st_mode), 0o600)
        self.ok(self.link.transfer(PUT, b'', name='empty'))
        self.assertEqual(self.ok(self.link.request(INFO))['staged'], ['layer.tar.zst', 'empty'])

    def test_a_put_whose_bytes_differ_from_its_sha256_is_dropped(self):
        self.refused(self.link.transfer(PUT, b'hello', name='x', sha256=hashlib.sha256(b'other').hexdigest()),
                     'sha-mismatch')
        self.assertEqual(sorted(p.name for p in (self.dir / 'run').iterdir()
                                if p.name not in ('identity.json', 'timeline')), [])
        self.assertEqual(self.ok(self.link.request(INFO))['staged'], [])

    def test_framing_errors_are_refused(self):
        self.refused(self.link.request(7), 'unknown-request')
        self.refused(self.link.request(DATA, b'xyz'), 'protocol')
        self.refused(self.link.request(INFO, b'not json'), 'protocol')
        self.refused(self.link.request(INFO, b'[]'), 'protocol')
        self.ok(self.link.request(INFO))            # still in step after each
        self.link.send(INFO, b'{}', flags=1)
        self.refused(self.link.answer(), 'protocol')
        # The framing is gone: nothing more on this session; a fresh one works.
        self.link.send(INFO)
        deadline = time.monotonic() + 1.5
        self.link.socket.settimeout(0.3)
        while time.monotonic() < deadline:
            try:
                self.assertEqual(self.link.message()[0], EVENT)     # heartbeats only, no answer
            except socket.timeout:
                pass
        self.link.close()     # a session ends with its link (on USB: SET_INTERFACE or a replug)
        fresh = self.connect()
        self.ok(fresh.request(INFO))
        fresh.send(INFO, b'', length=(1 << 20) + 1)
        self.refused(fresh.answer(), 'protocol')
        fresh.close()
        fresh = self.connect()
        fresh.send(0x90)
        self.refused(fresh.answer(), 'protocol')

    def test_messages_from_the_device_never_fill_whole_packets(self):
        self.link.send(INFO)
        while True:
            header = self.link.exactly(8)
            body = self.link.exactly(struct.unpack_from('<I', header, 4)[0])
            self.assertNotEqual((8 + len(body)) % 64, 0)
            if header[0] != EVENT:
                break

    def test_a_heartbeat_comes_every_second(self):
        self.assertEqual(self.link.until('heartbeat', 3), {'event': 'heartbeat', 'phase': 'ready'})

    def test_requests_out_of_phase_are_refused(self):
        self.refused(self.link.request(STREAM, {'bytes': 1, 'sha256': '0' * 64}), 'bad-state')


class Plans(Receiver):
    def test_a_valid_plan_writes_the_planned_tables_and_the_boot_filesystem(self):
        layout = self.ok(self.link.request(INSPECT))
        plan = self.make_plan(layout)
        payload = json.dumps(plan, indent=1).encode() + b'\n'
        plan_sha256 = hashlib.sha256(payload).hexdigest()
        header, entries = read_gpt(self.disk)
        writes, numbers = host_tables.new_tables(plan, BLOCK, header, entries)
        answer = self.ok(self.link.request(PLAN, payload))
        self.assertEqual(answer['root'], f'{self.disk}{numbers[plan["root"]["partuuid"]]}')
        self.assertEqual(answer['boot'], f'{self.disk}{numbers[plan["boot"]["partuuid"]]}')
        with open(self.disk, 'rb') as disk:
            for lba, data in writes:
                disk.seek(lba * BLOCK)
                self.assertEqual(disk.read(len(data)), data, lba)
            for offset, data in D.fat32_regions(plan['boot']['blocks'], BLOCK, int(plan['boot']['fs_uuid'], 16)):
                disk.seek(plan['boot']['start'] * BLOCK + offset)
                self.assertEqual(disk.read(len(data)), bytes(data), offset)
        for lba in (1, BLOCKS - 1):
            header, entries = read_gpt(self.disk, lba)
            raw = bytearray(header[:92])
            crc = struct.unpack_from('<I', raw, 16)[0]
            struct.pack_into('<I', raw, 16, 0)
            self.assertEqual(zlib.crc32(raw), crc)
            self.assertEqual(zlib.crc32(entries), struct.unpack_from('<I', header, 88)[0])
            _, partitions, _ = D.parse_gpt('disk', BLOCK, header, entries)
            found = {p['partuuid']: p for p in partitions}
            for spec in (plan['root'], plan['boot']):
                self.assertEqual((found[spec['partuuid']]['start'], found[spec['partuuid']]['blocks']),
                                 (spec['start'], spec['blocks']))
        saved = self.dir / 'run/plan.json'
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)
        kept = json.loads(saved.read_text())
        self.assertEqual({key: value for key, value in kept.items() if key != 'present'}, plan)
        self.assertEqual(set(kept['present']), set(found))
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['plan_sha256']), ('planned', plan_sha256))
        self.assertFalse((self.dir / 'run/receiver-state.json').exists())
        self.refused(self.link.request(PLAN, plan), 'bad-state')

    def test_a_changed_table_or_a_plan_outside_free_space_changes_nothing(self):
        layout = self.ok(self.link.request(INSPECT))
        before = self.head()
        plan = self.make_plan(layout)
        changed = {**plan, 'disk': {**plan['disk'], 'table_sha256': '0' * 64}}
        self.refused(self.link.request(PLAN, changed), 'layout-changed')
        inside = {**plan, 'root': {**plan['root'], 'start': 100}}
        self.refused(self.link.request(PLAN, inside), 'plan-mismatch')
        outside = {**plan, 'layer': {**plan['layer'], 'path': '/tmp/platform.tar.gz'}}
        self.refused(self.link.request(PLAN, outside), 'plan-mismatch')
        self.refused(self.link.request(PLAN, {**plan, 'version': 3}), 'plan-version')
        self.assertEqual(self.head(), before)
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'ready')


class NoContainer(Receiver):
    """A disk whose APFS container was deleted by hand: the whole disk is free."""
    container = False

    def test_inspect_reports_no_partition_and_one_free_range(self):
        layout = self.ok(self.link.request(INSPECT))
        self.assertEqual(layout['partitions'], [])
        self.assertEqual(layout['free'], [{'start': 6, 'blocks': BLOCKS - 6 - 6 + 1}])

    def test_the_plan_takes_the_disk_from_its_first_aligned_block(self):
        layout = self.ok(self.link.request(INSPECT))
        plan = self.make_plan(layout)
        self.assertEqual((plan['boot']['create'], plan['boot']['start'], plan['remove']), (True, 256, None))
        header, entries = read_gpt(self.disk)
        writes, numbers = host_tables.new_tables(plan, BLOCK, header, entries)
        self.assertEqual(numbers, {plan['boot']['partuuid']: 1, plan['root']['partuuid']: 2})
        answer = self.ok(self.link.request(PLAN, plan))
        self.assertEqual((answer['boot'], answer['root']), (f'{self.disk}1', f'{self.disk}2'))
        with open(self.disk, 'rb') as disk:
            for lba, data in writes:
                disk.seek(lba * BLOCK)
                self.assertEqual(disk.read(len(data)), data, lba)
        _, partitions, _ = D.parse_gpt('disk', BLOCK, *read_gpt(self.disk))
        self.assertEqual({p['type'] for p in partitions}, {D.XBOOTLDR, D.ROOT_ARM64})
        self.assertEqual(set(json.loads((self.dir / 'run/plan.json').read_text())['present']),
                         {plan['boot']['partuuid'], plan['root']['partuuid']})

    def test_the_finishing_program_accepts_the_same_plan(self):
        info, partitions, free = D.parse_gpt(str(self.disk), BLOCK, *read_gpt(self.disk))
        self.assertEqual((partitions, free), ([], [{'start': 6, 'blocks': BLOCKS - 6 - 6 + 1}]))
        plan = self.make_plan({'disk': info, 'partitions': partitions, 'free': free})
        D.check_plan(plan, info, partitions, free)
        self.assertEqual(D.free_numbers(partitions, 2), [1, 2])


class Streams(Receiver):
    def planned(self, account=True):
        plan = self.make_plan(self.ok(self.link.request(INSPECT)), account=account)
        self.put_all()
        self.nodes = self.ok(self.link.request(PLAN, plan))
        return plan

    def test_stream_waits_for_every_staged_file_and_the_accounts_secrets(self):
        plan = self.planned()
        self.refused(self.link.transfer(STREAM, self.image), 'missing-file')
        (self.dir / 'run/firmware.tar.gz').unlink()
        self.ok(self.link.transfer(PUT, b'{"password": "x", "pin": "123456"}', name='secrets.json'))
        answer = self.link.transfer(STREAM, self.image)
        self.refused(answer, 'missing-file')
        self.assertIn('firmware.tar.gz', answer[1]['message'])
        self.refused(self.link.transfer(STREAM, self.image, announced={'bytes': 5, 'sha256': plan['image']['sha256']}),
                     'plan-mismatch')

    def test_a_cut_stream_is_incomplete_and_starts_again_then_the_device_finishes_by_itself(self):
        plan = self.planned()
        self.ok(self.link.transfer(PUT, b'{"password": "x", "pin": "123456"}', name='secrets.json'))
        self.ok(self.link.request(STREAM, {'bytes': len(self.image), 'sha256': plan['image']['sha256']}))
        self.link.send(DATA, self.image[:100_000])
        self.link.close()
        link = self.connect()
        deadline = time.monotonic() + 10
        while (info := self.ok(link.request(INFO)))['phase'] != 'stream-incomplete':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        self.assertIsNone(info['stream'])
        self.assertEqual(self.ok(link.transfer(STREAM, self.image)),
                         {'bytes': len(self.image), 'sha256': plan['image']['sha256']})
        done = link.until('done')
        plan_sha256 = hashlib.sha256(json.dumps(plan).encode()).hexdigest()
        self.assertEqual(done['plan_sha256'], plan_sha256)
        self.assertEqual([e['step'] for e in link.events if e['event'] == 'step'],
                         ['filesystem', 'firmware', 'account', 'kernel', 'entry', 'sync'])
        record = done['record']
        self.assertEqual(record, {'root_partuuid': plan['root']['partuuid'], 'boot_partuuid': plan['boot']['partuuid'],
                                  'entry': 'omarchy-a-1234-7.0',
                                  'os': {'id': 'omarchy-a', 'name': 'Omarchy', 'version': '0.4.0'},
                                  'image_sha256': plan['image']['sha256'], 'layer_sha256': plan['layer']['sha256']})
        deadline = time.monotonic() + 10
        while not (self.dir / 'run/done').exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        self.assertEqual((self.dir / 'run/done').read_text(), plan['root']['partuuid'] + '\n')
        info = self.ok(link.request(INFO))
        self.assertEqual((info['phase'], info['plan_sha256'], info['record']),
                         ('done', plan_sha256, record))
        self.assertFalse((self.dir / 'run/secrets.json').exists())
        self.assertEqual((self.dir / 'written').read_bytes(), self.image)
        calls = (self.dir / 'calls').read_text().splitlines()
        root, boot = self.nodes['root'], self.nodes['boot']
        self.assertEqual(calls[0], f'orchard-write --resume {root} {self.dir}/run/root.map '
                                   f'{len(self.image)} {plan["image"]["sha256"]}')
        self.assertIn(f'tune2fs -U {plan["root"]["fs_uuid"]} -L omarchy-a {root}', calls)
        self.assertIn(f'resize2fs {root}', calls)
        self.assertIn(f'mount -t vfat {boot} {self.dir}/newroot/boot', calls)
        self.assertIn(f'chroot {self.dir}/newroot python3 /run/orchard/install_device.py finish /run/orchard/plan.json', calls)
        self.assertIn('secrets staged', calls)
        self.assertIn('script staged', calls)
        self.assertEqual(calls[-1], f'umount {self.dir}/newroot/')
        self.assertEqual((self.dir / 'run/root.map').read_text(), '0 10\n20 5\n')

    def test_a_stream_whose_bytes_differ_from_its_sha256_counts_for_nothing(self):
        plan = self.planned(account=False)
        bad = bytearray(self.image)
        bad[0] ^= 1
        self.refused(self.link.transfer(STREAM, bytes(bad), announced={'bytes': len(bad), 'sha256': plan['image']['sha256']}),
                     'sha-mismatch')
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'stream-incomplete')

    def test_a_gpt_stream_neither_discards_nor_keeps_an_lwvm_marker(self):
        plan = self.planned(account=False)
        self.ok(self.link.transfer(STREAM, self.image,
                                   announced={'bytes': len(self.image), 'sha256': plan['image']['sha256']}))
        self.link.until('done')
        self.assertFalse((self.dir / 'run/root.discarded').exists())
        self.assertFalse(any(line.startswith('blkdiscard ') for line in (self.dir / 'calls').read_text().splitlines()))


class KernelPackage(Receiver):
    def test_a_named_kernel_package_must_be_staged_before_the_stream(self):
        plan = self.make_plan(self.ok(self.link.request(INSPECT)), account=False)
        package = b'PACKAGE'
        plan['kernel_package'] = {'path': '/run/orchard/linux-orchard.pkg.tar.zst', 'base': 'pacman',
                                  'bytes': len(package), 'sha256': hashlib.sha256(package).hexdigest(), 'version': '7.0-1'}
        self.put_all()
        self.ok(self.link.request(PLAN, plan))
        answer = self.link.transfer(STREAM, self.image)
        self.refused(answer, 'missing-file')
        self.assertIn('linux-orchard.pkg.tar.zst', answer[1]['message'])
        self.ok(self.link.transfer(PUT, package, name='linux-orchard.pkg.tar.zst'))
        self.ok(self.link.transfer(STREAM, self.image))
        self.link.until('done')

    def test_a_map_beyond_the_root_partition_is_too_large(self):
        plan = self.make_plan(self.ok(self.link.request(INSPECT)), account=False)
        plan['image']['map'] = {**self.root_map, 'ranges': [[0, 10], [plan['root']['blocks'], 1]]}
        self.put_all()
        self.ok(self.link.request(PLAN, plan))
        self.refused(self.link.transfer(STREAM, self.image), 'too-large')

    def test_a_map_with_large_integral_ranges_is_too_large(self):
        plan = self.make_plan(self.ok(self.link.request(INSPECT)), account=False)
        plan['image']['map'] = {**self.root_map, 'ranges': [[999999999999999999, 999999999999999999]]}
        self.put_all()
        self.ok(self.link.request(PLAN, plan))
        self.refused(self.link.transfer(STREAM, self.image), 'too-large')


class WrongDevice(Receiver):
    ecid = 0x999

    def test_another_devices_add_on_is_refused(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']), ('failed', '999', 'wrong-device'))
        self.assertFalse((self.dir / 'run/identity.json').exists())
        self.refused(self.link.request(INSPECT), 'wrong-device')


class P105AdtWithoutEcid(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'
    expected_board = 'p105ap'

    def device_adt(self):
        return adt_nodes([None])

    def test_the_unit_bound_add_on_ecid_identifies_p105(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['board']),
                         ('ready', f'{ECID:x}', self.expected_board))
        self.ok(self.link.request(INSPECT))


class P105ProfileAdtWithoutEcid(P105AdtWithoutEcid):
    compatible = b'apple,p105\0apple,s5l8942x\0'
    expected_board = 'p105'

    def test_the_unit_bound_add_on_ecid_identifies_p105(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']),
                         ('failed', None, 'wrong-device'))


class P105ConflictingEcid(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'
    ecid = 0x999

    def test_an_adt_ecid_still_has_to_match_the_add_on(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']), ('failed', '999', 'wrong-device'))


class P105MissingAdt(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'

    def device_adt(self):
        return None

    def test_the_unit_bound_add_on_identifies_p105_when_arm32_publishes_no_adt(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['board']),
                         ('ready', f'{ECID:x}', 'p105ap'))
        self.assertEqual(json.loads((self.dir / 'run/identity.json').read_text()), {
            'profile': 'p105ap', 'ecid': ECID,
            'boot_id': '5f0c7a5e-0000-4000-8000-000000000001'})
        self.ok(self.link.request(INSPECT))


class P105MalformedAdt(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'

    def device_adt(self):
        return b'not an ADT'

    def test_a_malformed_adt_cannot_use_the_add_on_ecid(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']), ('failed', None, 'wrong-device'))
        self.assertFalse((self.dir / 'run/identity.json').exists())
        self.assertIn('malformed or ambiguous', info['error']['message'])


class P105AmbiguousAdt(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'

    def device_adt(self):
        return adt_nodes([None, None])

    def test_ambiguous_chosen_nodes_cannot_use_the_add_on_ecid(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']), ('failed', None, 'wrong-device'))
        self.assertIn('malformed or ambiguous', info['error']['message'])


class P105MissingAddOnEcid(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'
    add_on_ecid = None

    def device_adt(self):
        return adt_nodes([None])

    def test_the_fallback_needs_a_unit_bound_add_on_ecid(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']), ('failed', None, 'wrong-device'))
        self.assertIn('missing or unprotected', info['error']['message'])


class P105UnprotectedAddOnEcid(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'
    add_on_mode = 0o666

    def device_adt(self):
        return adt_nodes([None])

    def test_the_fallback_refuses_a_writable_add_on_ecid(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']),
                         ('failed', None, 'wrong-device'))
        self.assertIn('missing or unprotected', info['error']['message'])


class OtherBoardAdtWithoutEcid(Receiver):
    compatible = b'apple,j71b\0apple,t8010\0'

    def device_adt(self):
        return adt_nodes([None])

    def test_another_board_requires_the_adts_own_ecid(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']), ('failed', None, 'wrong-device'))
        self.assertIn("ECID could not be read from its ADT", info['error']['message'])


class IdentityRecordCollision(Receiver):
    def setUp(self):
        pass

    def fixture(self, collision):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        directory = Path(work.name)
        for name in ('run', 'bin', 'newroot'):
            (directory / name).mkdir()
        (directory / 'ecid').write_text(f'{ECID:x}\n')
        (directory / 'adt').write_bytes(adt(ECID))
        (directory / 'compatible').write_bytes(b'apple,j71b\0apple,t8010\0')
        (directory / 'boot_id').write_text('5f0c7a5e-0000-4000-8000-000000000001\n')
        path = directory / 'run' / collision
        path.write_text('keep\n')
        result = subprocess.run([str(self.program), '--test', str(directory)], capture_output=True,
                                text=True, timeout=10)
        return directory, path, result

    def test_a_record_or_partial_record_is_never_replaced(self):
        for collision in ('identity.json', 'identity.json.part'):
            with self.subTest(collision=collision):
                directory, path, result = self.fixture(collision)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('publishing identity', result.stderr)
                self.assertEqual(path.read_text(), 'keep\n')
                self.assertFalse((directory / 'socket').exists())


class Lwvm(Receiver):
    """An LwVM disk (32-bit boards): the header goes to the host as it is, and a plan's new header is
    written only where it adds the planned entries over free chunks. Synthetic headers; no device."""
    def setUp(self):
        super().setUp()
        from host_tables import CHUNK, MEDIA, SHRUNK
        from host_tables import header as make
        import lwvm
        self.lwvm, self.chunk, self.media = lwvm, CHUNK, MEDIA
        self.header = make(SHRUNK)
        self.write(self.header)
        # What the kernel made of it: its two partitions, in 512-byte sectors.
        snapshot = lwvm.parse(self.header, self.header, MEDIA)
        (self.dir / 'partitions').write_text(''.join(
            f'{p["number"]} {p["extents"][0]["physical"] // 512} {p["bytes"] // 512}\n' for p in snapshot['partitions']))

    def write(self, header):
        with open(self.disk, 'wb') as disk:
            disk.truncate(self.media)
            disk.write(header)
            disk.seek(self.chunk - 4096)
            disk.write(header)

    def copies(self):
        with open(self.disk, 'rb') as disk:
            primary = disk.read(4096)
            disk.seek(self.chunk - 4096)
            return primary, disk.read(4096)

    def plan(self, header, *, boot=True, **changes):
        """A plan for a boot entry over the first free chunks and a root over the rest."""
        first, count = self.lwvm.free_space(self.header, self.lwvm.parse(self.header, self.header))[0]
        sectors = self.chunk // BLOCK
        image = {'bytes': len(self.image), 'sha256': hashlib.sha256(self.image).hexdigest(),
                 'expanded_bytes': 1 << 30, 'map': self.root_map}
        made = {'version': 2,
                'disk': {'path': str(self.disk), 'sector': BLOCK, 'table': 'lwvm',
                         'table_sha256': hashlib.sha256(self.header).hexdigest(), 'header': header.hex()},
                'remove': None,
                'boot': {'create': True, 'number': 3, 'start': first * sectors, 'blocks': 8 * sectors,
                         'partuuid': BOOT_ID, 'fs_uuid': '1A2B3C4D'} if boot else None,
                'root': {'create': True, 'number': 4 if boot else 3, 'start': (first + (8 if boot else 0)) * sectors,
                         'blocks': (count - (8 if boot else 0)) * sectors, 'partuuid': ROOT_ID,
                         'fs_uuid': '55555555-6666-4777-8888-999999999999', 'fs': 'ext4', 'label': 'minimal'},
                'image': image,
                'layer': {'path': '/run/orchard/platform.tar.gz', 'bytes': len(self.layer),
                          'sha256': hashlib.sha256(self.layer).hexdigest(), 'expanded_bytes': 1 << 28},
                'entry': {'id': 'minimal', 'title': 'Minimal', 'options': 'rootwait', 'devicetree': 's5l8942x-p105.dtb'},
                'firmware': None, 'account': None}
        made['disk'].update(changes)
        return made

    def added(self, boot=True):
        """The header with the plan's entries, as the host computes it."""
        first, count = self.lwvm.free_space(self.header, self.lwvm.parse(self.header, self.header))[0]
        header = self.header
        if boot:
            header, _ = self.lwvm.allocate_free(header, header, BOOT_ID, first, 8)
            first, count = first + 8, count - 8
        header, _ = self.lwvm.allocate_free(header, header, ROOT_ID, first, count)
        return header

    @staticmethod
    def sealed(header):
        header = bytearray(header)
        struct.pack_into('<I', header, 0x2c, 0)
        struct.pack_into('<I', header, 0x2c, zlib.crc32(header))
        return bytes(header)

    def install_header(self, header):
        """Make HEADER the live, kernel-inspected LwVM preimage for a Plan request."""
        self.header = bytes(header)
        self.write(self.header)
        snapshot = self.lwvm.parse(self.header, self.header, self.media)
        (self.dir / 'partitions').write_text(''.join(
            f'{p["number"]} {p["extents"][0]["physical"] // 512} {p["bytes"] // 512}\n'
            for p in snapshot['partitions']))
        return snapshot

    def preallocated_root(self, remainder=None):
        """The qualified P105 fixture with one safe, final Linux entry."""
        self.assertEqual(hashlib.sha256(self.header).hexdigest(),
                         '0f8bd65b3133d34479364af6ac79149fbdf7a379d76584e80d21d55d45e639e3')
        snapshot = self.lwvm.parse(self.header, self.header, self.media)
        first, free = self.lwvm.free_space(self.header, snapshot)[0]
        virtual_end = (self.media // self.chunk - 8) * self.chunk + 2 * 4096 + 0x4000
        virtual_begin = max(p['end'] for p in snapshot['partitions'])
        chunks = min(free, (virtual_end - virtual_begin) // self.chunk)
        header, _ = self.lwvm.allocate_free(self.header, self.header, ROOT_ID, first, chunks)
        if remainder is not None and remainder != self.chunk:
            self.assertIn(remainder, (4096, self.chunk // 2))
            raw = bytearray(header)
            root = self.lwvm.parse(header, header, self.media)['partitions'][-1]
            end = root['begin'] + (chunks - 1) * self.chunk + remainder
            struct.pack_into('<Q', raw, 0x200 + (root['number'] - 1) * 128 + 40, end)
            header = self.sealed(raw)
        return header

    def split_header(self):
        """The exact root-tail transformation emitted by the Tools split planner."""
        before = self.lwvm.parse(self.header, self.header, self.media)
        source = before['partitions'][-1]
        boot_chunks = -(-(512 << 20) // self.chunk)
        boot_bytes = boot_chunks * self.chunk
        root_bytes = source['bytes'] - boot_bytes
        root_chunks = -(-root_bytes // self.chunk)
        root_first = source['extents'][0]['physical'] // self.chunk
        boot_first = root_first + root_chunks
        raw = bytearray(self.header)
        count = len(before['partitions'])
        struct.pack_into('<I', raw, 0x28, count + 1)
        split = source['end'] - boot_bytes
        struct.pack_into('<Q', raw, 0x200 + (source['number'] - 1) * 128 + 40, split)
        descriptor = bytearray(128)
        descriptor[:16] = uuid.UUID(D.XBOOTLDR).bytes
        descriptor[16:32] = uuid.UUID(BOOT_ID).bytes
        struct.pack_into('<QQQ', descriptor, 32, split, source['end'], 0)
        descriptor[56:64] = 'Boot'.encode('utf-16-le')
        destination = 0x200 + count * 128
        raw[destination:destination + 128] = descriptor
        for logical in range(boot_chunks):
            struct.pack_into('<H', raw, 0x800 + (boot_first + logical) * 2,
                             count << 12 | logical)
        return self.sealed(raw)

    def split_plan(self, header):
        """The receiver-facing JSON contract produced by Tools for a split."""
        before = self.lwvm.parse(self.header, self.header, self.media)
        after = self.lwvm.parse(header, header, self.media)
        source, root, boot = before['partitions'][-1], after['partitions'][-2], after['partitions'][-1]
        made = self.plan(header)
        made['root'] = {'create': False, 'split': True, 'number': source['number'],
                        'start': source['extents'][0]['physical'] // BLOCK,
                        'blocks': root['bytes'] // BLOCK, 'partuuid': source['partuuid'],
                        'fs_uuid': '55555555-6666-4777-8888-999999999999',
                        'fs': 'ext4', 'label': 'minimal'}
        made['boot'] = {'create': True, 'number': boot['number'],
                        'start': boot['extents'][0]['physical'] // BLOCK,
                        'blocks': boot['bytes'] // BLOCK, 'partuuid': boot['partuuid'],
                        'fs_uuid': '1A2B3C4D'}
        return made

    def prepared_split(self, remainder=None):
        self.install_header(self.preallocated_root(remainder))
        emitted = self.split_header()
        return emitted, self.split_plan(emitted)

    def accepted_split(self, remainder=None):
        header, plan = self.prepared_split(remainder)
        payload = json.dumps(plan).encode()
        self.put_all()
        nodes = self.ok(self.link.request(PLAN, payload))
        return header, plan, payload, nodes

    def accepted(self):
        plan = self.plan(self.added())
        payload = json.dumps(plan).encode()
        self.put_all()
        self.ok(self.link.request(PLAN, payload))
        return plan, payload

    def marker_record(self, plan, payload, state, **changes):
        disk, root = plan['disk'], plan['root']
        marker = {'version': 1,
                  'state': state,
                  'plan_sha256': hashlib.sha256(payload).hexdigest(),
                  'table_sha256': disk['table_sha256'],
                  'partuuid': root['partuuid'],
                  'start': root['start'],
                  'blocks': root['blocks'],
                  'sector': disk['sector'],
                  'offset': root['start'] * disk['sector'],
                  'bytes': root['blocks'] * disk['sector']}
        marker.update(changes)
        return marker

    def marker(self, plan, payload, state='completed', name='root.discarded', **changes):
        marker = self.marker_record(plan, payload, state, **changes)
        (self.dir / 'run' / name).write_text(json.dumps(marker, separators=(',', ':')) + '\n')

    def calls(self):
        path = self.dir / 'calls'
        return path.read_text().splitlines() if path.exists() else []

    def test_inspect_hands_the_header_and_the_kernels_partitions_to_the_host(self):
        layout = self.ok(self.link.request(INSPECT))
        self.assertEqual(layout['disk']['table'], 'lwvm')
        self.assertEqual(bytes.fromhex(layout['disk']['header']), self.header)
        self.assertEqual(layout['disk']['table_sha256'], hashlib.sha256(self.header).hexdigest())
        self.assertEqual((layout['disk']['bytes'], layout['disk']['chunk_bytes']), (self.media, self.chunk))
        self.assertEqual([p['number'] for p in layout['kernel']], [1, 2])

    def test_an_unguarded_lwvm_receiver_reports_the_digest_without_a_phase_record(self):
        _, payload = self.accepted()
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['plan_sha256']),
                         ('planned', hashlib.sha256(payload).hexdigest()))
        self.assertFalse((self.dir / 'run/receiver-state.json').exists())

    def test_the_qualified_p105_linux_tail_becomes_root_and_one_xbootldr(self):
        emitted, plan, _, nodes = self.accepted_split()
        self.assertEqual(self.copies(), (emitted, emitted))
        self.assertTrue(nodes['root'].endswith('disk3'), nodes)
        self.assertTrue(nodes['boot'].endswith('disk4'), nodes)
        before = self.lwvm.parse(self.header, self.header, self.media)
        after = self.lwvm.parse(emitted, emitted, self.media)
        self.assertEqual(after['partitions'][:2], before['partitions'][:2])
        self.assertEqual(after['partitions'][2]['partuuid'], before['partitions'][2]['partuuid'])
        self.assertEqual(after['partitions'][2]['extents'][0]['physical'],
                         before['partitions'][2]['extents'][0]['physical'])
        self.assertEqual((after['partitions'][3]['type'], after['partitions'][3]['name']),
                         (D.XBOOTLDR, 'Boot'))
        self.assertEqual(after['partitions'][3]['bytes'], 512 << 20)
        self.assertEqual(plan['root']['blocks'] * BLOCK + plan['boot']['blocks'] * BLOCK,
                         before['partitions'][2]['bytes'])
        source_end = 0x200 + 2 * 128 + 40
        destination = 0x200 + 3 * 128
        boot_first = plan['boot']['start'] * BLOCK // self.chunk
        boot_chunks = plan['boot']['blocks'] * BLOCK // self.chunk
        changed = [at for at, pair in enumerate(zip(self.header, emitted)) if pair[0] != pair[1]]
        self.assertTrue(all((0x28 <= at < 0x30) or
                            (source_end <= at < source_end + 8) or
                            (destination <= at < destination + 128) or
                            (0x800 + boot_first * 2 <= at < 0x800 + (boot_first + boot_chunks) * 2)
                            for at in changed), changed)
        with open(self.disk, 'rb') as disk:
            disk.seek(plan['boot']['start'] * BLOCK)
            self.assertEqual(disk.read(512)[82:90], b'FAT32   ')

    def test_a_partial_final_root_chunk_is_preserved_by_the_split(self):
        emitted, plan, _, _ = self.accepted_split(self.chunk // 2)
        before = self.lwvm.parse(self.header, self.header, self.media)['partitions'][-1]
        after = self.lwvm.parse(emitted, emitted, self.media)
        root, boot = after['partitions'][-2:]
        self.assertEqual(root['bytes'] % self.chunk, self.chunk // 2)
        self.assertEqual(root['bytes'] + boot['bytes'], before['bytes'])
        self.assertEqual(boot['extents'][0]['physical'],
                         before['extents'][0]['physical'] + -(-root['bytes'] // self.chunk) * self.chunk)
        self.assertEqual(plan['root']['blocks'] * BLOCK, root['bytes'])

    def test_split_plan_fields_are_checked_before_any_header_write(self):
        emitted, good = self.prepared_split()
        cases = []

        def changed(path, value):
            plan = json.loads(json.dumps(good))
            target = plan
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            return plan

        cases.extend((
            ('false split flag', changed(('root', 'split'), False), 'plan-mismatch'),
            ('text split flag', changed(('root', 'split'), 'true'), 'plan-mismatch'),
            ('created root', changed(('root', 'create'), True), 'plan-mismatch'),
            ('reused boot', changed(('boot', 'create'), False), 'plan-mismatch'),
            ('lowercase FAT identity', changed(('boot', 'fs_uuid'), '1a2b3c4d'), 'plan-mismatch'),
            ('non-final root number', changed(('root', 'number'), 2), 'plan-mismatch'),
            ('another root identity', changed(('root', 'partuuid'),
                                               '66666666-7777-4888-8999-aaaaaaaaaaab'), 'plan-mismatch'),
            ('another boot identity', changed(('boot', 'partuuid'),
                                               'b0070000-2222-4333-8444-555555555556'), 'plan-mismatch'),
            ('another root start', changed(('root', 'start'), good['root']['start'] + self.chunk // BLOCK),
             'plan-mismatch'),
            ('another root length', changed(('root', 'blocks'), good['root']['blocks'] - self.chunk // BLOCK),
             'plan-mismatch'),
            ('another boot start', changed(('boot', 'start'), good['boot']['start'] + self.chunk // BLOCK),
             'plan-mismatch'),
            ('unaligned boot length', changed(('boot', 'blocks'), good['boot']['blocks'] - 1),
             'plan-mismatch'),
            ('another whole boot chunk', changed(('boot', 'blocks'), good['boot']['blocks'] + self.chunk // BLOCK),
             'plan-mismatch'),
            ('too-small root', changed(('root', 'blocks'), (8 << 30) // BLOCK - 1), 'plan-mismatch'),
            ('overflowed root start', changed(('root', 'start'), (1 << 63) - 1), 'plan-mismatch'),
            ('another logical sector', changed(('disk', 'sector'), 512), 'layout-changed'),
            ('another table digest', changed(('disk', 'table_sha256'), '0' * 64), 'layout-changed'),
        ))
        self.put_all()
        for name, plan, code in cases:
            with self.subTest(name=name):
                self.refused(self.link.request(PLAN, json.dumps(plan).encode()), code)
                self.assertEqual(self.copies(), (self.header, self.header))
        self.assertNotEqual(emitted, self.header)

    def test_split_header_changes_outside_the_contract_are_refused(self):
        emitted, good = self.prepared_split()

        def mutation(name, edit, seal=True):
            raw = bytearray(emitted)
            edit(raw)
            if seal:
                raw = bytearray(self.sealed(raw))
            plan = json.loads(json.dumps(good))
            plan['disk']['header'] = bytes(raw).hex()
            return name, plan

        root_end = 0x200 + 2 * 128 + 40
        boot = 0x200 + 3 * 128
        boot_first = good['boot']['start'] * BLOCK // self.chunk
        cases = (
            mutation('medium identity', lambda h: h.__setitem__(0x10, h[0x10] ^ 1)),
            mutation('iOS descriptor', lambda h: h.__setitem__(0x200 + 48, h[0x200 + 48] ^ 1)),
            mutation('iOS map word', lambda h: struct.pack_into('<H', h, 0x800 + 1 * 2, 0xf111)),
            mutation('unrelated map word', lambda h: struct.pack_into('<H', h, 0x800 + 946 * 2, 0xf000)),
            mutation('overlapping boot range',
                     lambda h: struct.pack_into('<Q', h, boot + 32, struct.unpack_from('<Q', h, root_end)[0] - 4096)),
            mutation('root split point',
                     lambda h: struct.pack_into('<Q', h, root_end, struct.unpack_from('<Q', h, root_end)[0] - 4096)),
            mutation('boot name', lambda h: h.__setitem__(boot + 56, ord('X'))),
            mutation('moved tail word',
                     lambda h: struct.pack_into('<H', h, 0x800 + boot_first * 2, 3 << 12 | 1)),
            mutation('checksum', lambda h: h.__setitem__(0x900, h[0x900] ^ 1), seal=False),
        )
        self.put_all()
        for name, plan in cases:
            with self.subTest(name=name):
                self.refused(self.link.request(PLAN, json.dumps(plan).encode()), 'plan-mismatch')
                self.assertEqual(self.copies(), (self.header, self.header))

    def test_unsafe_split_preimages_are_refused(self):
        base = self.header
        cases = {}
        source = bytearray(self.preallocated_root())
        root = 0x200 + 2 * 128
        struct.pack_into('<Q', source, root + 48, 1)
        cases['encrypted source'] = self.sealed(source)
        source = bytearray(self.preallocated_root())
        source[0x200 + 3 * 128 + 79] = 1
        cases['nonzero destination'] = self.sealed(source)
        source = bytearray(self.preallocated_root())
        first = 601
        left = struct.unpack_from('<H', source, 0x800 + (first + 335) * 2)[0]
        right = struct.unpack_from('<H', source, 0x800 + (first + 336) * 2)[0]
        struct.pack_into('<H', source, 0x800 + (first + 335) * 2, right)
        struct.pack_into('<H', source, 0x800 + (first + 336) * 2, left)
        cases['fragmented source'] = self.sealed(source)
        held, _ = self.lwvm.allocate_free(base, base,
                                           'b0070000-2222-4333-8444-555555555557', 601, 1)
        held = bytearray(held)
        held[0x200 + 2 * 128:0x200 + 2 * 128 + 16] = uuid.UUID(D.XBOOTLDR).bytes
        held = self.sealed(held)
        with_root, _ = self.lwvm.allocate_free(held, held, ROOT_ID, 602, 344)
        cases['existing XBOOTLDR'] = with_root
        for name, preimage in cases.items():
            with self.subTest(name=name):
                self.header = base
                self.install_header(preimage)
                emitted = self.split_header()
                plan = self.split_plan(emitted)
                self.put_all()
                self.refused(self.link.request(PLAN, json.dumps(plan).encode()), 'plan-mismatch')
                self.assertEqual(self.copies(), (preimage, preimage))

    def test_the_split_source_must_match_the_inspected_kernel_partition(self):
        _, plan = self.prepared_split()
        lines = (self.dir / 'partitions').read_text().splitlines()
        number, start, blocks = lines[-1].split()
        lines[-1] = f'{number} {start} {int(blocks) - 8}'
        (self.dir / 'partitions').write_text('\n'.join(lines) + '\n')
        self.put_all()
        self.refused(self.link.request(PLAN, json.dumps(plan).encode()), 'plan-mismatch')
        self.assertEqual(self.copies(), (self.header, self.header))

    def test_a_split_preimage_with_a_bad_checksum_is_refused(self):
        sound = self.preallocated_root()
        self.install_header(sound)
        plan = self.plan(sound)
        plan['root']['create'] = False
        plan['root']['split'] = True
        preimage = bytearray(sound)
        preimage[0x900] ^= 1
        self.header = bytes(preimage)
        self.write(self.header)
        self.refused(self.link.request(PLAN, json.dumps(plan).encode()), 'disk')
        self.assertEqual(self.copies(), (bytes(preimage), bytes(preimage)))

    def test_a_split_root_discard_resumes_once_after_usb_loss(self):
        _, plan, payload, _ = self.accepted_split(4096)
        self.ok(self.link.request(STREAM, {'bytes': len(self.image), 'sha256': plan['image']['sha256']}))
        self.link.send(DATA, self.image[:100_000])
        self.link.close()
        link = self.connect()
        deadline = time.monotonic() + 10
        while self.ok(link.request(INFO))['phase'] != 'stream-incomplete':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        self.ok(link.transfer(STREAM, self.image))
        link.until('done')
        root = plan['root']
        discard = f'blkdiscard {self.disk} {root["start"] * BLOCK} {root["blocks"] * BLOCK}'
        calls = self.calls()
        self.assertEqual([call for call in calls if call.startswith('blkdiscard ')], [discard])
        self.assertLess(calls.index(discard), next(i for i, call in enumerate(calls)
                                                   if call.startswith('orchard-write ')))
        self.assertEqual(json.loads((self.dir / 'run/root.discard.intent').read_text()),
                         self.marker_record(plan, payload, 'intent'))
        self.assertEqual(json.loads((self.dir / 'run/root.discarded').read_text()),
                         self.marker_record(plan, payload, 'completed'))
        self.assertEqual(root['blocks'] * BLOCK % self.chunk, 4096)

    def test_a_plan_with_new_entries_writes_the_hosts_header_to_both_copies(self):
        header = self.added()
        self.put_all()
        nodes = self.ok(self.link.request(PLAN, json.dumps(self.plan(header)).encode()))
        self.assertEqual(self.copies(), (header, header))
        self.assertTrue(nodes['root'].endswith('disk4') and nodes['boot'].endswith('disk3'), nodes)
        # The boot partition got its FAT32 filesystem, at its chunks.
        with open(self.disk, 'rb') as disk:
            disk.seek(self.plan(header)['boot']['start'] * BLOCK)
            self.assertEqual(disk.read(512)[82:90], b'FAT32   ')
        kept = json.loads((self.dir / 'run/plan.json').read_text())
        self.assertEqual(len(kept['present']), 4)

    def test_the_legacy_allocate_free_contract_does_not_gain_split_fields(self):
        header = self.added()
        plan = self.plan(header)
        del plan['root']['fs']
        self.put_all()
        self.ok(self.link.request(PLAN, json.dumps(plan).encode()))
        self.assertEqual(self.copies(), (header, header))

    def test_the_lwvm_root_is_discarded_once_before_a_reconnected_stream(self):
        plan, payload = self.accepted()
        self.ok(self.link.request(STREAM, {'bytes': len(self.image), 'sha256': plan['image']['sha256']}))
        self.link.send(DATA, self.image[:100_000])
        self.link.close()
        link = self.connect()
        deadline = time.monotonic() + 10
        while self.ok(link.request(INFO))['phase'] != 'stream-incomplete':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        self.assertEqual(self.ok(link.transfer(STREAM, self.image)),
                         {'bytes': len(self.image), 'sha256': plan['image']['sha256']})
        link.until('done')
        disk, root = plan['disk'], plan['root']
        discard = f'blkdiscard {self.disk} {root["start"] * disk["sector"]} {root["blocks"] * disk["sector"]}'
        calls = self.calls()
        self.assertEqual(calls.count(discard), 1)
        self.assertLess(calls.index(discard), next(i for i, call in enumerate(calls) if call.startswith('orchard-write ')))
        self.assertEqual(json.loads((self.dir / 'run/root.discard.intent').read_text()),
                         self.marker_record(plan, payload, 'intent'))
        self.assertEqual(json.loads((self.dir / 'run/root.discarded').read_text()),
                         self.marker_record(plan, payload, 'completed'))
        self.assertEqual(stat.S_IMODE((self.dir / 'run/root.discard.intent').stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.dir / 'run/root.discarded').stat().st_mode), 0o600)

    def reject_marker(self, text=None, **changes):
        plan, payload = self.accepted()
        if text is None:
            self.marker(plan, payload, **changes)
        else:
            (self.dir / 'run/root.discarded').write_text(text)
        self.refused(self.link.request(STREAM, {'bytes': len(self.image), 'sha256': plan['image']['sha256']}), 'disk')
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'failed')
        self.assertFalse(any(call.startswith(('blkdiscard ', 'orchard-write ')) for call in self.calls()))

    def test_a_discard_marker_for_another_plan_is_refused(self):
        self.reject_marker(plan_sha256='0' * 64)

    def test_a_discard_marker_for_another_table_is_refused(self):
        self.reject_marker(table_sha256='0' * 64)

    def test_a_discard_marker_for_another_partition_is_refused(self):
        self.reject_marker(partuuid='11111111-2222-4333-8444-555555555555')

    def test_a_discard_marker_for_another_range_is_refused(self):
        self.reject_marker(bytes=4096)

    def test_a_malformed_discard_marker_is_refused(self):
        self.reject_marker(text='{\"version\":1')

    def test_an_intent_without_completion_blocks_an_automatic_discard(self):
        plan, payload = self.accepted()
        self.marker(plan, payload, state='intent', name='root.discard.intent')
        self.link.close()
        link = self.connect()
        self.refused(link.request(STREAM, {'bytes': len(self.image), 'sha256': plan['image']['sha256']}), 'disk')
        self.assertFalse(any(call.startswith(('blkdiscard ', 'orchard-write ')) for call in self.calls()))
        self.assertFalse((self.dir / 'run/root.discarded').exists())
        self.assertEqual(self.ok(link.request(INFO))['phase'], 'failed')
        self.assertEqual(self.ok(link.request(INSPECT))['disk']['table'], 'lwvm')

    def test_an_exact_completion_skips_discard_after_a_reconnect(self):
        plan, payload = self.accepted()
        self.marker(plan, payload)
        self.link.close()
        link = self.connect()
        self.ok(link.transfer(STREAM, self.image))
        link.until('done')
        self.assertFalse(any(call.startswith('blkdiscard ') for call in self.calls()))
        self.assertTrue(any(call.startswith('orchard-write ') for call in self.calls()))

    def test_a_discard_intent_write_failure_happens_before_the_ioctl(self):
        plan, _ = self.accepted()
        (self.dir / 'run/root.discard.intent.part').mkdir()
        self.refused(self.link.request(STREAM, {'bytes': len(self.image), 'sha256': plan['image']['sha256']}), 'disk')
        self.assertFalse(any(call.startswith(('blkdiscard ', 'orchard-write ')) for call in self.calls()))
        self.assertFalse((self.dir / 'run/root.discard.intent').exists())
        self.assertFalse((self.dir / 'run/root.discarded').exists())

    def test_a_return_after_the_intent_leaves_an_uncertain_state(self):
        plan, payload = self.accepted()
        self.disk.unlink()
        self.refused(self.link.request(STREAM, {'bytes': len(self.image), 'sha256': plan['image']['sha256']}), 'disk')
        self.assertEqual(json.loads((self.dir / 'run/root.discard.intent').read_text()),
                         self.marker_record(plan, payload, 'intent'))
        self.assertFalse((self.dir / 'run/root.discarded').exists())
        self.assertFalse(any(call.startswith(('blkdiscard ', 'orchard-write ')) for call in self.calls()))

    def test_a_discard_failure_keeps_only_the_intent(self):
        plan, payload = self.accepted()
        (self.dir / 'calls').mkdir()
        self.refused(self.link.request(STREAM, {'bytes': len(self.image), 'sha256': plan['image']['sha256']}), 'disk')
        self.assertEqual(json.loads((self.dir / 'run/root.discard.intent').read_text()),
                         self.marker_record(plan, payload, 'intent'))
        self.assertFalse((self.dir / 'run/root.discarded').exists())

    def test_a_discard_marker_write_failure_stops_before_the_writer(self):
        plan, payload = self.accepted()
        (self.dir / 'run/root.discarded.part').mkdir()
        self.refused(self.link.request(STREAM, {'bytes': len(self.image), 'sha256': plan['image']['sha256']}), 'disk')
        calls = self.calls()
        self.assertEqual(sum(call.startswith('blkdiscard ') for call in calls), 1)
        self.assertFalse(any(call.startswith('orchard-write ') for call in calls))
        self.assertEqual(json.loads((self.dir / 'run/root.discard.intent').read_text()),
                         self.marker_record(plan, payload, 'intent'))
        self.assertFalse((self.dir / 'run/root.discarded').exists())
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'failed')

    def test_a_root_alone_needs_no_boot_partition(self):
        header = self.added(boot=False)
        self.put_all()
        nodes = self.ok(self.link.request(PLAN, json.dumps(self.plan(header, boot=False)).encode()))
        self.assertEqual((nodes['root'].endswith('disk3'), nodes['boot']), (True, ''))
        self.assertEqual(self.copies(), (header, header))

    def test_a_header_that_touches_what_is_there_is_refused_and_nothing_is_written(self):
        good = self.added()
        cases = {}
        # Another partition's range.
        moved = bytearray(good)
        moved[0x200 + 40] ^= 0x10
        cases['an existing entry changed'] = moved
        # A chunk that belongs to Data handed to the new root.
        taken = bytearray(good)
        struct.pack_into('<H', taken, 0x800 + 30 * 2, 3 << 12 | 0)
        cases['a taken chunk given away'] = taken
        for name, header in cases.items():
            with self.subTest(name=name):
                struct.pack_into('<I', header, 0x2c, 0)
                struct.pack_into('<I', header, 0x2c, zlib.crc32(bytes(header)))
                self.refused(self.link.request(PLAN, json.dumps(self.plan(bytes(header))).encode()), 'plan-mismatch')
                self.assertEqual(self.copies(), (self.header, self.header))
        with self.subTest(name='a header with a wrong checksum'):
            torn = bytearray(good)
            torn[0x900] ^= 1
            self.refused(self.link.request(PLAN, json.dumps(self.plan(bytes(torn))).encode()), 'plan-mismatch')
            self.assertEqual(self.copies(), (self.header, self.header))

    def test_a_plan_for_another_table_is_layout_changed(self):
        self.refused(self.link.request(PLAN, json.dumps(self.plan(self.added(), table_sha256='0' * 64)).encode()),
                     'layout-changed')
        self.assertEqual(self.copies(), (self.header, self.header))

    def test_copies_that_disagree_stop_inspect_and_plan(self):
        with open(self.disk, 'r+b') as disk:
            disk.seek(self.chunk - 4096 + 0x300)
            disk.write(b'\x01')
        self.refused(self.link.request(INSPECT), 'disk')
        self.refused(self.link.request(PLAN, json.dumps(self.plan(self.added())).encode()), 'disk')


class P105WriteFence(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'
    write = Lwvm.write
    copies = Lwvm.copies
    plan = Lwvm.plan
    added = Lwvm.added
    sealed = staticmethod(Lwvm.sealed)
    preallocated_root = Lwvm.preallocated_root
    split_header = Lwvm.split_header
    split_plan = Lwvm.split_plan
    calls = Lwvm.calls

    def setUp(self):
        super().setUp()
        from host_tables import CHUNK, MEDIA, SHRUNK
        from host_tables import header as make
        import lwvm
        self.lwvm, self.chunk, self.media = lwvm, CHUNK, MEDIA
        self.base_header = make(SHRUNK)
        self.header = self.base_header
        installed = self.preallocated_root()
        self.disk.with_suffix('.ro').write_text('1\n')
        self.install_header(installed)

    def register(self, header):
        snapshot = self.lwvm.parse(header, header, self.media)
        (self.dir / 'partitions').write_text(''.join(
            f'{p["number"]} {p["extents"][0]["physical"] // 512} {p["bytes"] // 512}\n'
            for p in snapshot['partitions']))
        for partition in snapshot['partitions']:
            Path(str(self.dir / f'disk{partition["number"]}') + '.ro').write_text('1\n')

    def install_header(self, header):
        self.header = bytes(header)
        self.write(self.header)
        self.register(self.header)
        return self.lwvm.parse(self.header, self.header, self.media)

    def prepared_split(self, remainder=None):
        if remainder is not None:
            self.header = self.base_header
            self.install_header(self.preallocated_root(remainder))
        emitted = self.split_header()
        return emitted, self.split_plan(emitted)

    def submit_plan(self):
        header = self.split_header()
        self.put_all()
        plan = self.split_plan(header)
        return header, plan, self.link.request(PLAN, json.dumps(plan).encode())

    def operations(self):
        path = self.dir / 'run/storage-operations'
        return path.read_text().splitlines() if path.exists() else []

    def readonly(self, number=None):
        path = self.disk if number is None else self.dir / f'disk{number}'
        return Path(str(path) + '.ro').read_text() == '1\n'

    def wait_for(self, name):
        path = self.dir / 'run' / name
        deadline = time.monotonic() + 5
        while not path.exists():
            self.assertLess(time.monotonic(), deadline, f'{name} was not published')
            time.sleep(0.01)
        return path

    def start_install(self, pause=None):
        header, plan, answer = self.submit_plan()
        self.ok(answer)
        self.install_plan = plan
        self.register(header)
        if pause:
            (self.dir / 'run' / pause).touch()
        body = {'bytes': len(self.image), 'sha256': plan['image']['sha256']}
        self.ok(self.link.request(STREAM, body))
        return body

    def finish_image(self):
        self.link.send(DATA, self.image)
        return self.link.answer()

    def reconnect_info(self):
        fresh = self.connect()
        return fresh, self.ok(fresh.request(INFO))

    def plan_sha256(self, plan):
        return hashlib.sha256(json.dumps(plan).encode()).hexdigest()

    def receiver_state_text(self, phase, plan):
        state = {'kind': 'orchard.install-receiver-state.v1', 'schema': 1,
                 'phase': phase, 'plan_sha256': self.plan_sha256(plan)}
        return json.dumps(state) + '\n'

    def assert_receiver_state(self, phase, plan):
        path = self.dir / 'run/receiver-state.json'
        self.assertEqual(path.read_text(), self.receiver_state_text(phase, plan))
        info = path.stat()
        self.assertEqual((stat.S_IMODE(info.st_mode), info.st_uid, info.st_nlink),
                         (0o600, os.geteuid(), 1))
        self.assertFalse((self.dir / 'run/receiver-state.json.part').exists())

    def test_inspect_never_opens_or_unfences_the_parent(self):
        self.ok(self.link.request(INSPECT))
        self.assertEqual(self.disk.with_suffix('.ro').read_text(), '1\n')
        self.assertFalse((self.dir / 'run/plan-intent.json').exists())
        self.assertNotIn('setrw disk', self.operations())
        self.assertNotIn('open-rw disk', self.operations())

    def test_the_qualified_root_tail_split_passes_both_read_only_admissions(self):
        header, plan = self.prepared_split()
        payload = json.dumps(plan).encode()
        self.put_all()
        nodes = self.ok(self.link.request(PLAN, payload))
        self.assertEqual(self.copies(), (header, header))
        self.assertTrue(nodes['root'].endswith('disk3'), nodes)
        self.assertTrue(nodes['boot'].endswith('disk4'), nodes)
        intent = json.loads((self.dir / 'run/plan-intent.json').read_text())
        self.assertEqual(intent['preimage_sha256'], hashlib.sha256(self.header).hexdigest())
        self.assertEqual(intent['proposed_sha256'], hashlib.sha256(header).hexdigest())

    def test_root_tail_split_near_misses_stop_before_the_write_window(self):
        _, plan = self.prepared_split()
        self.put_all()
        cases = {}
        wrong_blocks = json.loads(json.dumps(plan))
        wrong_blocks['root']['blocks'] -= 1
        cases['short root geometry'] = wrong_blocks
        wrong_start = json.loads(json.dumps(plan))
        wrong_start['boot']['start'] += 1
        cases['shifted boot geometry'] = wrong_start
        false_split = json.loads(json.dumps(plan))
        false_split['root']['split'] = False
        cases['false split flag'] = false_split
        for name, candidate in cases.items():
            with self.subTest(name=name):
                self.refused(self.link.request(PLAN, json.dumps(candidate).encode()), 'plan-mismatch')
        self.assertEqual(self.copies(), (self.header, self.header))
        self.assertFalse((self.dir / 'run/plan-intent.json').exists())
        self.assertNotIn('setrw disk', self.operations())
        self.assertNotIn('open-rw disk', self.operations())

    def test_exact_durable_intent_precedes_unfence_open_and_write(self):
        header, plan, answer = self.submit_plan()
        self.ok(answer)
        self.assertEqual(self.copies(), (header, header))
        operations = self.operations()
        order = [operations.index(name) for name in
                 ('intent disk', 'lwvm-update disk', 'reread disk', 'setrw disk',
                  'setrw disk4', 'open-rw disk4', 'write disk4', 'setro disk')]
        self.assertEqual(order, sorted(order))
        request = (self.dir / 'run/lwvm-update-request').read_bytes()
        self.assertEqual((len(request), request[:4096], request[4096:]),
                         (8192, self.header, header))
        intent = self.dir / 'run/plan-intent.json'
        record = json.loads(intent.read_text())
        self.assertEqual((record['kind'], record['schema'], record['profile'], record['ecid']),
                         ('orchard.install-plan-intent.v1', 1, 'p105ap', ECID))
        self.assertEqual(record['preimage_sha256'], hashlib.sha256(self.header).hexdigest())
        self.assertEqual(record['proposed_sha256'], hashlib.sha256(header).hexdigest())
        info = intent.stat()
        self.assertEqual((stat.S_IMODE(info.st_mode), info.st_nlink), (0o600, 1))
        self.assertFalse((self.dir / 'run/plan-intent.json.part').exists())
        self.assert_receiver_state('planned', plan)
        self.link.close()
        fresh, state = self.reconnect_info()
        self.assertEqual((state['phase'], state['plan_sha256']),
                         ('planned', self.plan_sha256(plan)))
        fresh.close()
        self.assertEqual(self.disk.with_suffix('.ro').read_text(), '1\n')

    def test_plan_success_waits_for_the_atomic_receiver_state(self):
        (self.dir / 'run/receiver-state.json.part').mkdir()
        _, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertFalse((self.dir / 'run/receiver-state.json').exists())
        self.assertTrue(self.readonly())

    def test_a_missing_receiver_state_fails_closed_on_reconnect(self):
        header, plan, answer = self.submit_plan()
        self.ok(answer)
        self.register(header)
        (self.dir / 'run/receiver-state.json').unlink()
        self.link.close()
        before = self.operations().count('setrw disk')
        fresh, info = self.reconnect_info()
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertIn('Plan digest is absent or changed', info['error']['message'])
        self.assertEqual(self.operations().count('setrw disk'), before)
        self.assertFalse((self.dir / 'run/receiver-state.json').exists())
        self.assertNotIn('plan_sha256', info)
        self.assertEqual(self.plan_sha256(plan),
                         json.loads((self.dir / 'run/plan-intent.json').read_text())['plan_sha256'])
        fresh.close()

    def test_a_changed_receiver_digest_cannot_be_replaced_by_stream_admission(self):
        header, plan, answer = self.submit_plan()
        self.ok(answer)
        self.register(header)
        changed = json.loads(self.receiver_state_text('planned', plan))
        changed['plan_sha256'] = '0' * 64
        state = self.dir / 'run/receiver-state.json'
        state.write_text(json.dumps(changed) + '\n')
        state.chmod(0o600)
        before = self.operations().count('setrw disk')
        body = {'bytes': len(self.image), 'sha256': plan['image']['sha256']}
        self.refused(self.link.request(STREAM, body), 'disk')
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertEqual(self.operations().count('setrw disk'), before)
        self.assertEqual(json.loads(state.read_text())['plan_sha256'], '0' * 64)
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3, 4)))

    def test_setrw_failure_never_opens_the_disk_for_write(self):
        (self.dir / 'run/inject-setrw-failure').touch()
        header, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        self.assertEqual(self.copies(), (header, header))
        self.assertNotIn('open-rw disk4', self.operations())
        self.assertNotIn('write disk4', self.operations())
        self.assertEqual(self.disk.with_suffix('.ro').read_text(), '1\n')

    def test_setrw_success_without_an_effect_never_opens_for_write(self):
        (self.dir / 'run/inject-setrw-no-effect').touch()
        header, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        self.assertEqual(self.copies(), (header, header))
        self.assertNotIn('open-rw disk4', self.operations())

    def test_open_failure_refences_without_writing(self):
        (self.dir / 'run/inject-open-rw-failure').touch()
        header, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        self.assertEqual(self.copies(), (header, header))
        self.assertNotIn('write disk4', self.operations())
        self.assertEqual(self.disk.with_suffix('.ro').read_text(), '1\n')

    def test_write_failure_is_inspection_required_and_refenced(self):
        (self.dir / 'run/inject-write-failure').touch()
        _, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertIn('inspection', info['error']['message'])
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertEqual(self.disk.with_suffix('.ro').read_text(), '1\n')

    def test_updater_capability_mismatch_refuses_before_mutation(self):
        (self.dir / 'run/inject-lwvm-caps-field').write_text('backup_lba\n')
        before = self.header
        _, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        self.assertEqual(self.copies(), (before, before))
        self.assertFalse((self.dir / 'run/lwvm-update-request').exists())
        self.assertNotIn('lwvm-update disk', self.operations())
        self.assertNotIn('setrw disk', self.operations())
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'ready')

    def test_partial_protected_update_is_terminal_and_refenced(self):
        (self.dir / 'run/inject-lwvm-update-failure').touch()
        before = self.header
        after, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        self.assertEqual(self.copies(), (before, after))
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertNotIn('reread disk', self.operations())
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3)))

    def test_update_success_without_after_after_readback_is_terminal(self):
        (self.dir / 'run/inject-lwvm-update-no-effect').touch()
        before = self.header
        _, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        self.assertEqual(self.copies(), (before, before))
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertNotIn('reread disk', self.operations())

    def test_update_without_consumed_latch_is_terminal_before_reread(self):
        (self.dir / 'run/inject-lwvm-not-consumed').touch()
        after, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        self.assertEqual(self.copies(), (after, after))
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertNotIn('reread disk', self.operations())

    def test_partition_reread_failure_after_update_is_terminal(self):
        (self.dir / 'run/inject-reread-failure').touch()
        after, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        self.assertEqual(self.copies(), (after, after))
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertNotIn('setrw disk', self.operations())

    def test_missing_p3_p4_after_checked_reread_is_terminal(self):
        (self.dir / 'run/inject-reread-no-effect').touch()
        after, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        self.assertEqual(self.copies(), (after, after))
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertNotIn('setrw disk', self.operations())

    def test_new_child_fence_failure_never_opens_parent_or_p4(self):
        (self.dir / 'run/inject-child-fence-failure').touch()
        after, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        self.assertEqual(self.copies(), (after, after))
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertNotIn('setrw disk', self.operations())
        self.assertNotIn('open-rw disk4', self.operations())

    def test_inspection_publication_failure_is_the_terminal_disk_failure(self):
        (self.dir / 'run/inspection-required.json.part').mkdir()
        (self.dir / 'run/inject-write-failure').touch()
        _, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertIn('Publishing P105 inspection-required evidence failed', info['error']['message'])
        self.assertFalse((self.dir / 'run/inspection-required.json').exists())
        self.assertTrue(self.readonly())

    def test_refence_failure_suppresses_plan_success(self):
        (self.dir / 'run/inject-refence-failure').touch()
        _, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        self.assertIn('inspection', self.ok(self.link.request(INFO))['error']['message'])
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertEqual(self.disk.with_suffix('.ro').read_text(), '0\n')
        operations = self.operations()
        self.assertTrue(all(name in operations for name in ('setro disk1', 'setro disk2', 'setro disk')), operations)

    def test_refence_success_without_an_effect_suppresses_plan_success(self):
        (self.dir / 'run/inject-refence-no-effect').touch()
        _, _, answer = self.submit_plan()
        self.refused(answer, 'disk')
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertFalse(self.readonly())

    def test_refence_sets_hidden_child_flags_before_the_parent_flag(self):
        header, plan, answer = self.submit_plan()
        self.ok(answer)
        self.register(header)
        child = Path(str(self.dir / 'disk1') + '.ro')
        child.write_text('0\n')
        before = len(self.operations())
        self.refused(self.link.request(PLAN, plan), 'bad-state')
        operations = self.operations()[before:]
        child_steps = [operations.index(f'setro disk{number}') for number in (1, 2, 3, 4)]
        parent_step = operations.index('setro disk')
        self.assertTrue(all(step < parent_step for step in child_steps), operations)
        self.assertEqual(child.read_text(), '1\n')
        self.assertTrue(self.readonly())

    def test_a_hidden_writable_child_is_locally_refenced_before_parent_unfence(self):
        Path(str(self.dir / 'disk1') + '.ro').write_text('0\n')
        _, _, answer = self.submit_plan()
        self.ok(answer)
        operations = self.operations()
        self.assertLess(operations.index('setro disk1'), operations.index('setrw disk'))
        self.assertIn('open-rw disk4', operations)
        self.assertEqual(self.disk.with_suffix('.ro').read_text(), '1\n')
        self.assertEqual(Path(str(self.dir / 'disk1') + '.ro').read_text(), '1\n')

    def test_repeated_plan_is_refused_without_a_second_unfence(self):
        _, plan, answer = self.submit_plan()
        self.ok(answer)
        before = self.operations().count('setrw disk')
        self.refused(self.link.request(PLAN, plan), 'bad-state')
        self.assertEqual(self.operations().count('setrw disk'), before)
        self.assertEqual(self.disk.with_suffix('.ro').read_text(), '1\n')

    def test_disconnect_refences_and_resume_reenters_the_admission_gate(self):
        header, plan, answer = self.submit_plan()
        self.ok(answer)
        self.register(header)
        body = {'bytes': len(self.image), 'sha256': plan['image']['sha256']}
        self.ok(self.link.request(STREAM, body))
        self.assertEqual(self.disk.with_suffix('.ro').read_text(), '0\n')
        self.assertEqual(Path(str(self.dir / 'disk3') + '.ro').read_text(), '0\n')
        self.assertEqual(Path(str(self.dir / 'disk4') + '.ro').read_text(), '0\n')
        self.assertTrue(self.readonly(1))
        self.assertTrue(self.readonly(2))
        self.link.send(DATA, self.image[:4096])
        self.link.close()
        deadline = time.monotonic() + 5
        while self.disk.with_suffix('.ro').read_text() != '1\n':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        self.assertEqual(Path(str(self.dir / 'disk4') + '.ro').read_text(), '1\n')
        fresh = self.connect()
        info = self.ok(fresh.request(INFO))
        self.assertEqual((info['phase'], info['plan_sha256']),
                         ('stream-incomplete', self.plan_sha256(plan)))
        self.assert_receiver_state('stream-incomplete', plan)
        before = self.operations().count('setrw disk')
        self.ok(fresh.request(STREAM, body))
        self.assertEqual(self.operations().count('setrw disk'), before + 1)
        fresh.close()

    def test_a_protocol_refusal_during_stream_refences_every_node(self):
        self.start_install()
        self.link.send(INFO)
        self.refused(self.link.answer(), 'protocol')
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3, 4)))
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'stream-incomplete')

    def test_a_changed_intent_blocks_reconnect_before_another_write_window(self):
        body = self.start_install()
        self.link.send(DATA, self.image[:4096])
        self.link.close()
        deadline = time.monotonic() + 5
        while not self.readonly():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        (self.dir / 'run/plan-intent.json').write_text('{}\n')
        fresh = self.connect()
        before = self.operations().count('setrw disk')
        self.refused(fresh.request(STREAM, body), 'disk')
        self.assertEqual(self.operations().count('setrw disk'), before)
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3, 4)))

    def test_discard_intent_publication_failure_is_inspection_required(self):
        header, plan, answer = self.submit_plan()
        self.ok(answer)
        self.register(header)
        (self.dir / 'run/root.discard.intent.part').mkdir()
        body = {'bytes': len(self.image), 'sha256': plan['image']['sha256']}
        self.refused(self.link.request(STREAM, body), 'disk')
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3, 4)))
        self.assertFalse(any(call.startswith('blkdiscard ') for call in self.calls()))

    def test_discard_ioctl_failure_is_inspection_required(self):
        header, plan, answer = self.submit_plan()
        self.ok(answer)
        self.register(header)
        (self.dir / 'calls').mkdir()
        body = {'bytes': len(self.image), 'sha256': plan['image']['sha256']}
        self.refused(self.link.request(STREAM, body), 'disk')
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertTrue((self.dir / 'run/root.discard.intent').is_file())
        self.assertFalse((self.dir / 'run/root.discarded').exists())
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3, 4)))

    def test_discard_completion_publication_failure_is_inspection_required(self):
        header, plan, answer = self.submit_plan()
        self.ok(answer)
        self.register(header)
        (self.dir / 'run/root.discarded.part').mkdir()
        body = {'bytes': len(self.image), 'sha256': plan['image']['sha256']}
        self.refused(self.link.request(STREAM, body), 'disk')
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertTrue((self.dir / 'run/root.discard.intent').is_file())
        self.assertFalse((self.dir / 'run/root.discarded').exists())
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3, 4)))

    def test_successful_finish_refences_before_publishing_done(self):
        self.start_install()
        self.ok(self.finish_image())
        done = self.link.until('done')
        completion = self.wait_for('completion.json')
        self.assertEqual(done['record'], json.loads(completion.read_text()))
        self.assertEqual(done['plan_sha256'], self.plan_sha256(self.install_plan))
        self.assert_receiver_state('done', self.install_plan)
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['plan_sha256'], info['record']),
                         ('done', self.plan_sha256(self.install_plan), done['record']))
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3, 4)))
        info = completion.stat()
        self.assertEqual((stat.S_IMODE(info.st_mode), info.st_nlink), (0o600, 1))

    def test_disconnect_before_finish_worker_start_cancels_and_refences(self):
        self.start_install('pause-finish-before-start')
        self.ok(self.finish_image())
        self.wait_for('finish-before-start.waiting')
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3, 4)))
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['plan_sha256']),
                         ('finishing', self.plan_sha256(self.install_plan)))
        self.assert_receiver_state('finishing', self.install_plan)
        self.link.close()
        _, info = self.reconnect_info()
        self.assertEqual((info['phase'], info['plan_sha256']),
                         ('stream-incomplete', self.plan_sha256(self.install_plan)), info)
        self.assert_receiver_state('stream-incomplete', self.install_plan)
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3, 4)))
        calls = (self.dir / 'calls').read_text() if (self.dir / 'calls').exists() else ''
        self.assertNotIn('tune2fs', calls)

    def test_disconnect_during_mounted_finish_unmounts_and_refences(self):
        self.start_install('pause-finish-mounted')
        self.ok(self.finish_image())
        self.wait_for('finish-mounted.waiting')
        self.link.close()
        _, info = self.reconnect_info()
        self.assertEqual(info['phase'], 'stream-incomplete', {
            'info': info,
            'calls': (self.dir / 'calls').read_text() if (self.dir / 'calls').exists() else '',
            'log': (self.dir / 'log').read_text(),
            'operations': self.operations(),
        })
        self.assertIn('umount ', (self.dir / 'calls').read_text())
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3, 4)))

    def test_info_tamper_during_finishing_cancels_and_refences(self):
        self.start_install('pause-finish-mounted')
        self.ok(self.finish_image())
        self.wait_for('finish-mounted.waiting')
        state = self.dir / 'run/receiver-state.json'
        changed = json.loads(state.read_text())
        changed['plan_sha256'] = '0' * 64
        state.write_text(json.dumps(changed) + '\n')
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.ok(self.link.request(INFO))
        self.assertEqual(len([event for event in self.link.events if event['event'] == 'failed']), 1)
        self.assertNotIn('plan_sha256', info)
        self.assertIn('umount ', (self.dir / 'calls').read_text())
        self.assertEqual(json.loads(state.read_text())['plan_sha256'], '0' * 64)
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3, 4)))

    def test_disconnect_after_finish_commit_preserves_fenced_completion(self):
        self.start_install('pause-finish-after-commit')
        self.ok(self.finish_image())
        self.wait_for('finish-after-commit.waiting')
        completion = self.dir / 'run/completion.json'
        self.assertTrue(completion.is_file())
        self.link.close()
        fresh, info = self.reconnect_info()
        self.assertEqual(info['phase'], 'done')
        self.assertEqual(info['record'], json.loads(completion.read_text()))
        done = self.dir / 'run/done'
        deadline = time.monotonic() + 5
        while not done.exists():
            self.assertLess(time.monotonic(), deadline, 'one reconnect Info did not publish the handoff')
            time.sleep(0.01)
        self.assertEqual(done.read_text(), self.install_plan['root']['partuuid'] + '\n')
        readonly = {number: self.readonly(number) for number in (None, 1, 2, 3, 4)}
        self.assertTrue(all(readonly.values()), {'readonly': readonly, 'operations': self.operations()})

    def test_done_state_tamper_suppresses_the_event_and_handoff(self):
        self.start_install('pause-finish-after-commit')
        self.ok(self.finish_image())
        waiting = self.wait_for('finish-after-commit.waiting')
        state = self.dir / 'run/receiver-state.json'
        changed = json.loads(state.read_text())
        changed['plan_sha256'] = '0' * 64
        state.write_text(json.dumps(changed) + '\n')
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        deadline = time.monotonic() + 5
        while waiting.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.assertFalse(any(event['event'] == 'done' for event in self.link.events))
        self.assertFalse((self.dir / 'run/done').exists())
        self.assertEqual(json.loads(state.read_text())['plan_sha256'], '0' * 64)
        self.assertTrue(all(self.readonly(number) for number in (None, 1, 2, 3, 4)))

    def test_refence_failure_during_finish_records_inspection_required(self):
        self.start_install('pause-finish-mounted')
        self.ok(self.finish_image())
        self.wait_for('finish-mounted.waiting')
        (self.dir / 'run/inject-refence-failure').touch()
        self.link.close()
        _, info = self.reconnect_info()
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        self.assertIn('inspection', info['error']['message'])
        self.assertTrue((self.dir / 'run/inspection-required.json').is_file())
        self.assertFalse(self.readonly())


del Receiver


class KernelConfigs(unittest.TestCase):
    def test_p105_updater_validates_the_frozen_capability_and_exclusive_route(self):
        receiver = SOURCE.read_text()
        start = receiver.index('static int update_lwvm_table')
        end = receiver.index('static int p105_exact_installed_layout', start)
        updater = receiver[start:end]
        for field in ('abi_version', 'struct_bytes', 'header_bytes', 'request_bytes',
                      'logical_block_bytes', 'primary_lba', 'backup_lba',
                      'supported_transitions', 'flags', 'reserved'):
            with self.subTest(field=field):
                self.assertIn(f'caps.{field}', updater)
        plan = receiver.index('int control = open_disk(O_RDONLY | O_EXCL')
        call = receiver.index('do_plan_lwvm(control', plan)
        self.assertLess(plan, call)
        self.assertIn('APPLE_SFTL_TRANSITION_LINUX_P3_TO_XBOOTLDR_P4', receiver)
        self.assertIn('APPLE_SFTL_IOC_GET_LWVM_UPDATE_CAPS', updater)
        self.assertIn('APPLE_SFTL_IOC_UPDATE_LWVM', updater)
        self.assertIn('#define APPLE_SFTL_IOC_GET_LWVM_UPDATE_CAPS 0x8040f700ul', receiver)
        self.assertIn('#define APPLE_SFTL_IOC_UPDATE_LWVM          0x4010f701ul', receiver)
        self.assertIn('.headers_ptr = (uint64_t)(uintptr_t)&headers', updater)
        self.assertIn('.headers_bytes = sizeof(headers)', updater)
        self.assertIn('.reserved = 0', updater)

    def test_p105_physical_header_evidence_keeps_the_qualified_geometry(self):
        self.assertEqual(set(P105_PHYSICAL_HEADER_SHA256), {2, 3, 4})
        self.assertEqual(len(set(P105_PHYSICAL_HEADER_SHA256.values())), 3)
        self.assertTrue(all(len(digest) == 64 and set(digest) <= set('0123456789abcdef')
                            for digest in P105_PHYSICAL_HEADER_SHA256.values()))
        self.assertEqual(P105_PHYSICAL_SYSTEM_BEGIN, 24576)

    @unittest.skipUnless(shutil.which('cc'), 'no C compiler')
    def test_p105_table_reread_fences_children_and_opens_only_p4_for_fat(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            (directory / 'run').mkdir()
            (directory / 'partitions').write_text(
                '1 8192 4096\n2 12288 4096\n3 16384 8192\n4 24576 4096\n')
            Path(str(directory / 'disk') + '.ro').write_text('1\n')
            for number in range(1, 5):
                Path(str(directory / f'disk{number}') + '.ro').write_text('1\n')
            source = directory / 'reread-fence.c'
            program = directory / 'reread-fence'
            source.write_text(f'''\
#define main orchard_receiver_main
#include {json.dumps(str(SOURCE))}
#undef main
int main(int argc, char **argv) {{
    if (argc != 2) return 1;
    cfg.test = 1;
    snprintf(cfg.dir, sizeof(cfg.dir), "%s", argv[1]);
    snprintf(cfg.run, sizeof(cfg.run), "%s/run", argv[1]);
    snprintf(cfg.disk, sizeof(cfg.disk), "%s/disk", argv[1]);
    snprintf(board, sizeof(board), "p105ap");
    p105_managed = 1;
    p105_access = P105_FENCED;
    char message[300], path[400], text[32], root[400], boot[400];
    snprintf(root, sizeof(root), "%s/disk3", argv[1]);
    snprintf(boot, sizeof(boot), "%s/disk4", argv[1]);
    if (p105_boot_writable(root, boot, message, sizeof(message))) return 2;
    snprintf(path, sizeof(path), "%s.ro", cfg.disk);
    first_line(path, text, sizeof(text));
    if (strcmp(text, "0")) return 3;
    for (int number = 1; number <= 4; number++) {{
        snprintf(path, sizeof(path), "%s%d.ro", cfg.disk, number);
        first_line(path, text, sizeof(text));
        if (strcmp(text, number == 4 ? "0" : "1")) return 4 + number;
    }}
    if (p105_access != P105_PLAN_WRITE) return 9;
    if (p105_refence(message, sizeof(message))) return 10;
    for (int number = 1; number <= 4; number++) {{
        snprintf(path, sizeof(path), "%s%d.ro", cfg.disk, number);
        first_line(path, text, sizeof(text));
        if (strcmp(text, "1")) return 10 + number;
    }}
    snprintf(path, sizeof(path), "%s.ro", cfg.disk);
    first_line(path, text, sizeof(text));
    if (strcmp(text, "1")) return 15;
    return 0;
}}
''')
            subprocess.run(['cc', '-O1', '-Wall', '-Wextra', '-Werror', '-pthread',
                            '-o', str(program), str(source)], check=True, timeout=120)
            subprocess.run([str(program), str(directory)], check=True, timeout=10)
            operations = (directory / 'run/storage-operations').read_text().splitlines()
            first_children = [operations.index(f'setro disk{number}') for number in range(1, 5)]
            parent_write = operations.index('setrw disk')
            p4_write = operations.index('setrw disk4')
            self.assertTrue(all(step < parent_write for step in first_children), operations)
            self.assertLess(parent_write, p4_write)
            self.assertEqual(operations[-1], 'setro disk')
            receiver = SOURCE.read_text()
            plan = receiver.index('static void do_plan_lwvm')
            update = receiver.index('update_lwvm_table(fd', plan)
            reread = receiver.index('p105_reread_lwvm(fd', update)
            exclusive_close = receiver.index('if (close(fd))', reread)
            fence = receiver.index('p105_boot_writable(root_path', exclusive_close)
            opened = receiver.index('open_p105_boot(boot_path', fence)
            fat = receiver.index('fat32_regions(boot_blocks', opened)
            sequence = (update, reread, exclusive_close, fence, opened, fat)
            self.assertEqual(list(sequence), sorted(sequence))

    @unittest.skipUnless(shutil.which('cc'), 'no C compiler')
    def test_receiver_range_math_fails_before_signed_or_root_size_overflow(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            source = directory / 'range-check.c'
            program = directory / 'range-check'
            source.write_text(f'''\
#define main orchard_receiver_main
#include {json.dumps(str(SOURCE))}
#undef main
int main(void) {{
    struct json root_values[] = {{{{.type = J_NUM, .integral = 1, .integer = 100}}}};
    char *root_keys[] = {{"blocks"}};
    struct json root = {{.type = J_OBJ, .count = 1, .items = root_values, .keys = root_keys}};
    struct json disk_values[] = {{{{.type = J_NUM, .integral = 1, .integer = 4096}}}};
    char *disk_keys[] = {{"sector"}};
    struct json disk = {{.type = J_OBJ, .count = 1, .items = disk_values, .keys = disk_keys}};
    struct json plan_values[] = {{root, disk}};
    char *plan_keys[] = {{"root", "disk"}};
    plan = (struct json){{.type = J_OBJ, .count = 2, .items = plan_values, .keys = plan_keys}};

    struct json pair_values[] = {{
        {{.type = J_NUM, .integral = 1, .integer = 9223372036854775803LL}},
        {{.type = J_NUM, .integral = 1, .integer = 10}}
    }};
    struct json pairs[] = {{{{.type = J_ARR, .count = 2, .items = pair_values}}}};
    struct json map_values[] = {{{{.type = J_ARR, .count = 1, .items = pairs}}}};
    char *map_keys[] = {{"ranges"}};
    struct json map = {{.type = J_OBJ, .count = 1, .items = map_values, .keys = map_keys}};
    char message[300];
    const char *code = write_map(&map, message, sizeof(message));
    if (!code || strcmp(code, "too-large")) return 1;

    root_values[0].integer = 9223372036854775807LL;
    code = write_map(&map, message, sizeof(message));
    if (!code || strcmp(code, "plan-mismatch")) return 2;
    return 0;
}}
''')
            subprocess.run(['cc', '-O1', '-Wall', '-Wextra', '-Werror', '-pthread',
                            '-o', str(program), str(source)], check=True, timeout=120)
            subprocess.run([str(program)], check=True, timeout=10)

    @unittest.skipUnless(shutil.which('cc'), 'no C compiler')
    def test_p105_functionfs_reads_are_bounded_and_other_boards_keep_the_default(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            source = directory / 'read-size.c'
            program = directory / 'read-size'
            source.write_text(f'''\
#define main orchard_receiver_main
#include {json.dumps(str(SOURCE))}
#undef main
int main(void) {{
    snprintf(board, sizeof(board), "p105");
    if (link_read_size() != P105_LINK_READ) return 1;
    snprintf(board, sizeof(board), "p105ap");
    if (link_read_size() != P105_LINK_READ) return 2;
    snprintf(board, sizeof(board), "j71b");
    if (link_read_size() != sizeof(link_buffer)) return 3;
    return 0;
}}
''')
            subprocess.run(['cc', '-O1', '-Wall', '-Wextra', '-Werror', '-pthread',
                            '-o', str(program), str(source)], check=True, timeout=120)
            subprocess.run([str(program)], check=True, timeout=10)

    def test_the_install_system_can_add_its_functionfs_instance(self):
        # The legacy g_ffs gadget, built in, puts f_fs into single-device mode: every
        # configfs ffs.* instance after it fails with EBUSY, and the receiver never starts.
        for config in sorted((ROOT / 'kernel/configs').glob('*/config')):
            settings = config.read_text().splitlines()
            if 'CONFIG_USB_CONFIGFS_F_FS=y' not in settings:
                continue
            with self.subTest(config.parent.name):
                self.assertNotIn('CONFIG_USB_FUNCTIONFS=y', settings)
                self.assertNotIn('CONFIG_USB_FUNCTIONFS=m', settings)


if __name__ == '__main__':
    unittest.main()
