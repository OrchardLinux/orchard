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
import kernel_source
from orchard.hardware import ROOT

SOURCE = ROOT / 'boot/initramfs/recovery/orchard-install-usb.c'
INFO, INSPECT, PUT, PLAN, STREAM, DATA, READ, PREWRITTEN = 1, 2, 3, 4, 5, 6, 7, 8
OK, ERROR, EVENT = 0x81, 0x82, 0x83
BLOCK = 4096
BLOCKS = 4 << 20        # a 16 GiB disk
APFS = '7c3457ef-0000-11aa-aa11-00306543ecac'
ECID = 0x1a2b3c4d5e6f
BOOT_ID = 'b0070000-2222-4333-8444-555555555555'
ROOT_ID = '66666666-7777-4888-8999-aaaaaaaaaaaa'

# What the receiver runs, as the test needs it: each logs its call to DIR/calls.
MOCKS = {
    'orchard-write': '''here=$(dirname "$0")/..
echo "orchard-write $*" >> "$here/calls"
[ "$1" = --resume ] && shift
cat > "$here/written"
[ "$(wc -c < "$here/written")" -eq "$3" ] || exit 1
echo "{\\"bytes\\": $3}"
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
    defines = ()     # ('-DARM32=1',) builds the receiver as the 32-bit boards get it

    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.program = Path(cls.build.name) / 'orchard-install-usb'
        subprocess.run(['cc', '-O1', '-Wall', '-Wextra', '-Werror', '-pthread', *cls.defines,
                        '-o', str(cls.program), str(SOURCE)], check=True, timeout=120)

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
        # A root's own finishing program gets seconds here, not the ten minutes of a device.
        (self.dir / 'own-finish-limit').write_text('3\n')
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
                                'stream': None, 'record': None, 'error': None, 'features': ['erase', 'read', 'prewritten', 'in-place', 'u-boot', 'own-finish', 'lwvm-erase']})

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
        for name in ('../escape', 'a/b', 'done', 'plan.json', '.hidden', 'x.part', '', 'a' * 101):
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
        self.assertEqual(sorted(p.name for p in (self.dir / 'run').iterdir() if p.name != 'timeline'), [])
        self.assertEqual(self.ok(self.link.request(INFO))['staged'], [])

    def test_framing_errors_are_refused(self):
        self.refused(self.link.request(9), 'unknown-request')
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


class Reads(Receiver):
    """Read: the host copies the phone's own firmware files out of iOS's volumes before the plan."""

    def read(self, partition=1, offset=0, size=BLOCK):
        return self.link.request(READ, {'partition': partition, 'offset': offset, 'bytes': size})

    def test_reads_an_apfs_partition_as_hex(self):
        with open(self.disk, 'r+b') as disk:
            disk.seek(6 * BLOCK + 5000)
            disk.write(b'unit file')
        answer = self.ok(self.read(offset=4096, size=4096))
        self.assertEqual({k: answer[k] for k in ('partition', 'offset', 'bytes')}, {'partition': 1, 'offset': 4096, 'bytes': 4096})
        self.assertEqual(bytes.fromhex(answer['data'])[904:913], b'unit file')
        self.assertEqual(bytes.fromhex(self.ok(self.read())['data'])[32:36], b'NXSB')
        largest = self.ok(self.read(size=256 << 10))
        self.assertEqual(len(largest['data']), 512 << 10)
        # The last byte of the partition, and not one past it.
        self.ok(self.read(offset=262144 * BLOCK - 1, size=1))
        self.refused(self.read(offset=262144 * BLOCK - 1, size=2), 'bad-read')

    def test_reads_nothing_but_apfs_partitions_and_nothing_too_large(self):
        for request in ({'partition': 2, 'offset': 0, 'bytes': 1}, {'partition': 1, 'offset': 0, 'bytes': (256 << 10) + 1},
                        {'partition': 1, 'offset': -1, 'bytes': 1}, {'partition': 1, 'offset': 0, 'bytes': 0},
                        {'partition': 1, 'offset': 0}, {'partition': '1', 'offset': 0, 'bytes': 1}):
            with self.subTest(request=request):
                self.refused(self.link.request(READ, request), 'bad-read')
        with open(self.disk, 'r+b') as disk:     # no longer APFS
            disk.seek(6 * BLOCK + 32)
            disk.write(b'XXXX')
        self.refused(self.read(), 'bad-read')

    def test_reads_only_before_the_plan(self):
        layout = self.ok(self.link.request(INSPECT))
        self.put_all()
        self.ok(self.link.request(PLAN, self.make_plan(layout)))
        self.refused(self.read(), 'bad-state')


class Plans(Receiver):
    def test_a_valid_plan_writes_the_planned_tables_and_the_boot_filesystem(self):
        layout = self.ok(self.link.request(INSPECT))
        plan = self.make_plan(layout)
        header, entries = read_gpt(self.disk)
        writes, numbers = host_tables.new_tables(plan, BLOCK, header, entries)
        answer = self.ok(self.link.request(PLAN, plan))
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
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'planned')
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


class WholeDisk(Receiver):
    """iOS erased for the whole disk (the installer's "Use the whole iPad"): the plan's `erase` names
    every partition; the table stays, and only boot and root are in it afterwards."""

    def whole(self, layout):
        erase = [{key: p[key] for key in ('number', 'partuuid', 'start', 'blocks')} for p in layout['partitions']]
        ranges = sorted([(f['start'], f['blocks']) for f in layout['free']] +
                        [(p['start'], p['blocks']) for p in layout['partitions']])
        free = []
        for start, blocks in ranges:
            if free and free[-1]['start'] + free[-1]['blocks'] >= start:
                free[-1]['blocks'] = max(free[-1]['blocks'], start + blocks - free[-1]['start'])
            else:
                free.append({'start': start, 'blocks': blocks})
        plan = self.make_plan({**layout, 'partitions': [], 'free': free})
        return {**plan, 'erase': erase}

    def test_erase_takes_the_container_out_and_the_system_gets_the_whole_disk(self):
        layout = self.ok(self.link.request(INSPECT))
        container = layout['partitions'][0]
        self.assertEqual(container['fs'], 'apfs')
        plan = self.whole(layout)
        self.assertEqual((plan['boot']['create'], plan['boot']['start']), (True, 256))
        answer = self.ok(self.link.request(PLAN, plan))
        self.assertEqual((answer['boot'], answer['root']), (f'{self.disk}1', f'{self.disk}2'))
        for lba in (1, BLOCKS - 1):
            header, entries = read_gpt(self.disk, lba)
            self.assertEqual(zlib.crc32(entries), struct.unpack_from('<I', header, 88)[0])
            _, partitions, _ = D.parse_gpt('disk', BLOCK, header, entries)
            self.assertEqual({p['partuuid'] for p in partitions}, {plan['boot']['partuuid'], plan['root']['partuuid']})
        self.assertEqual(set(json.loads((self.dir / 'run/plan.json').read_text())['present']),
                         {plan['boot']['partuuid'], plan['root']['partuuid']})

    def test_without_erase_or_with_another_partition_nothing_changes(self):
        layout = self.ok(self.link.request(INSPECT))
        before = self.head()
        plan = self.whole(layout)
        # The same partitions without `erase`: the container stays untouched.
        self.refused(self.link.request(PLAN, {key: value for key, value in plan.items() if key != 'erase'}), 'plan-mismatch')
        other = [{**plan['erase'][0], 'partuuid': str(uuid.uuid4())}]
        self.refused(self.link.request(PLAN, {**plan, 'erase': other}), 'plan-mismatch')
        moved = [{**plan['erase'][0], 'blocks': plan['erase'][0]['blocks'] - 1}]
        self.refused(self.link.request(PLAN, {**plan, 'erase': moved}), 'plan-mismatch')
        self.refused(self.link.request(PLAN, {**plan, 'erase': plan['erase'] * 2}), 'plan-mismatch')
        self.assertEqual(self.head(), before)
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'ready')

    def test_the_finishing_program_checks_the_same_plan(self):
        info, partitions, free = D.parse_gpt(str(self.disk), BLOCK, *read_gpt(self.disk))
        plan = self.whole({'disk': info, 'partitions': partitions, 'free': free})
        D.check_plan(plan, info, partitions, free)
        with self.assertRaises(D.InstallError):
            D.check_plan({key: value for key, value in plan.items() if key != 'erase'}, info, partitions, free)
        with self.assertRaises(D.InstallError):
            D.check_plan({**plan, 'erase': [{**plan['erase'][0], 'partuuid': str(uuid.uuid4())}]}, info, partitions, free)


class Streams(Receiver):
    silence_seconds = 4
    defines = (f'-DSTREAM_SILENCE_SECONDS={silence_seconds}',)

    def planned(self, account=True, disk_file=False):
        plan = self.make_plan(self.ok(self.link.request(INSPECT)), account=account)
        if disk_file:
            plan['disk_file'] = {'ecid': f'{ECID:x}', 'board': 'j71b', 'distribution': 'Omarchy A'}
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

    def test_prewritten_is_only_for_a_disk_file_and_its_plans_image(self):
        plan = self.planned()
        self.ok(self.link.transfer(PUT, b'{"password": "x", "pin": "123456"}', name='secrets.json'))
        announced = {'bytes': len(self.image), 'sha256': plan['image']['sha256']}
        self.refused(self.link.request(PREWRITTEN, announced), 'bad-state')
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'planned')

    def test_a_prewritten_root_is_finished_without_a_stream(self):
        # install --disk: the computer wrote the root into the file itself;
        # the device writes nothing of it and finishes as after a stream.
        plan = self.planned(disk_file=True)
        self.ok(self.link.transfer(PUT, b'{"password": "x", "pin": "123456"}', name='secrets.json'))
        self.refused(self.link.request(PREWRITTEN, {'bytes': 5, 'sha256': plan['image']['sha256']}), 'plan-mismatch')
        announced = {'bytes': len(self.image), 'sha256': plan['image']['sha256']}
        self.assertEqual(self.ok(self.link.request(PREWRITTEN, announced)), announced)
        done = self.link.until('done')
        self.assertEqual([e['step'] for e in self.link.events if e['event'] == 'step'],
                         ['filesystem', 'firmware', 'account', 'kernel', 'entry', 'sync'])
        self.assertEqual(done['record']['image_sha256'], plan['image']['sha256'])
        calls = (self.dir / 'calls').read_text().splitlines()
        self.assertFalse(any(c.startswith('orchard-write') for c in calls), calls)
        self.assertIn(f'resize2fs {self.nodes["root"]}', calls)

    def test_a_cut_stream_is_incomplete_and_starts_again_then_the_device_finishes_by_itself(self):
        plan = self.planned()
        self.ok(self.link.transfer(PUT, b'{"password": "x", "pin": "123456"}', name='secrets.json'))
        self.ok(self.link.request(STREAM, {'bytes': len(self.image), 'sha256': plan['image']['sha256']}))
        self.link.send(DATA, self.image[:100_000])
        # The cut kills the first writer: wait until it has started, or the
        # kill can come before it records its call.
        deadline = time.monotonic() + 10
        while 'orchard-write' not in ((self.dir / 'calls').read_text() if (self.dir / 'calls').exists() else ''):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.link.close()
        link = self.connect()
        deadline = time.monotonic() + 10
        while (info := self.ok(link.request(INFO)))['phase'] != 'stream-incomplete':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        self.assertIsNone(info['stream'])
        self.assertEqual(self.ok(link.transfer(STREAM, self.image)),
                         {'bytes': len(self.image), 'sha256': plan['image']['sha256'],
                          'writer': {'bytes': len(self.image)}})
        done = link.until('done')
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
        self.assertEqual((info['phase'], info['record']), ('done', record))
        self.assertFalse((self.dir / 'run/secrets.json').exists())
        self.assertEqual((self.dir / 'written').read_bytes(), self.image)
        calls = (self.dir / 'calls').read_text().splitlines()
        root, boot = self.nodes['root'], self.nodes['boot']
        # The first attempt writes plainly; only the one after the cut compares first.
        self.assertEqual(calls[0], f'orchard-write {root} {self.dir}/run/root.map '
                                   f'{len(self.image)} {plan["image"]["sha256"]}')
        self.assertEqual(calls[1], f'orchard-write --resume {root} {self.dir}/run/root.map '
                                   f'{len(self.image)} {plan["image"]["sha256"]}')
        self.assertIn(f'tune2fs -U {plan["root"]["fs_uuid"]} -L omarchy-a {root}', calls)
        self.assertIn(f'resize2fs {root}', calls)
        self.assertIn(f'mount -t vfat {boot} {self.dir}/newroot/boot', calls)
        self.assertIn(f'chroot {self.dir}/newroot python3 /run/orchard/install_device.py finish /run/orchard/plan.json', calls)
        self.assertIn('secrets staged', calls)
        self.assertIn('script staged', calls)
        self.assertEqual(calls[-1], f'umount {self.dir}/newroot/')
        self.assertEqual((self.dir / 'run/root.map').read_text(), '0 10\n20 5\n')

    def test_a_system_that_finishes_itself_runs_its_own_program_and_the_device_restarts(self):
        # A plan with "finish": "own" (a release with base "none"): no Python in the root, its own
        # kernel in its image. The root's program gets the plan and Orchard's boot-entries.
        plan = self.make_plan(self.ok(self.link.request(INSPECT)), account=False)
        plan['finish'] = 'own'
        self.put_all()
        self.ok(self.link.request(PLAN, plan))
        program = self.dir / 'newroot/usr/lib/orchard/finish'
        program.parent.mkdir(parents=True)
        program.write_text('#!/bin/sh\n')
        program.chmod(0o755)
        self.ok(self.link.transfer(STREAM, self.image))
        done = self.link.until('done')
        self.assertEqual(done['record']['entry'], 'omarchy-a-1234-7.0')
        deadline = time.monotonic() + 10
        while not (self.dir / 'run/done').exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        calls = (self.dir / 'calls').read_text().splitlines()
        self.assertIn(f'chroot {self.dir}/newroot /usr/lib/orchard/finish /run/orchard/plan.json', calls)
        self.assertNotIn('script staged', calls)
        self.assertTrue((self.dir / 'run/boot-entries').exists())
        # The install's kernel can't hand over to the system's own: the boot hook restarts.
        self.assertTrue((self.dir / 'run/restart').exists())

    def own_finish(self, chroot):
        """An install whose root finishes itself, with CHROOT as what its program does."""
        plan = self.make_plan(self.ok(self.link.request(INSPECT)), account=False)
        plan['finish'] = 'own'
        self.put_all()
        self.ok(self.link.request(PLAN, plan))
        program = self.dir / 'newroot/usr/lib/orchard/finish'
        program.parent.mkdir(parents=True)
        program.write_text('#!/bin/sh\n')
        program.chmod(0o755)
        (self.dir / 'bin/chroot').write_text('#!/bin/sh\n' + chroot)
        self.ok(self.link.transfer(STREAM, self.image))

    def not_installed(self, message):
        failed = self.link.until('failed', 15)
        self.assertEqual((failed['code'], failed['message']), ('finish', message))
        time.sleep(2.5)     # past the drain before the marks would be written
        self.assertFalse((self.dir / 'run/restart').exists())
        self.assertFalse((self.dir / 'run/done').exists())

    def test_a_system_that_finishes_itself_without_naming_its_boot_entry_is_not_installed(self):
        # Nothing but its boot entry ever starts a system this boot can't hand over to.
        self.own_finish("echo '{\"event\": \"finished\"}'\n")
        self.not_installed('finishing program: it named no boot entry')

    def test_a_systems_own_finishing_program_that_hangs_ends_the_install(self):
        started = time.monotonic()
        self.own_finish('sleep 60\n')
        self.not_installed("finishing program: it didn't end within 1 minutes")
        self.assertLess(time.monotonic() - started, 20)

    def test_a_systems_own_finishing_program_that_fails_is_not_installed(self):
        self.own_finish("echo '{\"event\": \"error\", \"code\": \"x\", \"detail\": \"no\"}'; exit 3\n")
        self.not_installed('finishing program: x: no')
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'failed')

    def test_what_a_finishing_program_leaves_running_is_not_waited_for(self):
        # Something it started keeps its output open: the program's own end is the end.
        self.own_finish('sleep 60 &\n'
                        "echo '{\"event\": \"step\", \"step\": \"boot-entry\", \"state\": \"done\", "
                        "\"entry\": \"android.conf\"}'\n"
                        "echo '{\"event\": \"finished\"}'\n")
        done = self.link.until('done', 10)
        self.assertEqual(done['record']['entry'], 'android')

    def test_a_system_said_to_finish_itself_without_its_program_fails_the_install(self):
        plan = self.make_plan(self.ok(self.link.request(INSPECT)), account=False)
        plan['finish'] = 'own'
        self.put_all()
        self.ok(self.link.request(PLAN, plan))
        self.ok(self.link.transfer(STREAM, self.image))
        failed = self.link.until('failed')
        self.assertEqual((failed['code'], failed['message']),
                         ('finish', 'finishing program: the system has no /usr/lib/orchard/finish'))
        self.assertFalse((self.dir / 'run/restart').exists())
        self.assertFalse(any(c.startswith('chroot') for c in (self.dir / 'calls').read_text().splitlines()))

    def test_a_plan_finishes_by_orchards_program_or_the_systems_own_and_nothing_else(self):
        plan = self.make_plan(self.ok(self.link.request(INSPECT)))
        self.put_all()
        self.refused(self.link.request(PLAN, {**plan, 'finish': 'sh'}), 'plan-mismatch')
        self.assertIn('own-finish', self.ok(self.link.request(INFO))['features'])
        self.ok(self.link.request(PLAN, {**plan, 'finish': None}))

    def test_a_silent_stream_is_cut_while_the_host_stays_connected(self):
        plan = self.planned(account=False)
        self.ok(self.link.request(STREAM, {'bytes': len(self.image), 'sha256': plan['image']['sha256']}))
        time.sleep(self.silence_seconds / 2)
        sent = time.monotonic()
        self.link.send(DATA, self.image[:100])
        # The next frame never finishes. The receiver can still send heartbeats on this link.
        self.link.send(DATA, b'x', length=100)
        deadline = sent + self.silence_seconds + 5
        while self.link.until('heartbeat')['phase'] != 'stream-incomplete':
            self.assertLess(time.monotonic(), deadline)
        self.assertGreaterEqual(time.monotonic() - sent, self.silence_seconds)
        message = f'stream silent for {self.silence_seconds} s: cut off'
        for path in ('log', 'run/timeline'):
            lines = (self.dir / path).read_text().splitlines()
            self.assertTrue(lines[-2].endswith(message), lines)
            self.assertTrue(lines[-1].endswith('stream cut off'), lines)
        self.link.close()
        info = self.ok(self.connect().request(INFO))
        self.assertEqual((info['phase'], info['stream']), ('stream-incomplete', None))

    def test_a_stream_whose_bytes_differ_from_its_sha256_counts_for_nothing(self):
        plan = self.planned(account=False)
        bad = bytearray(self.image)
        bad[0] ^= 1
        self.refused(self.link.transfer(STREAM, bytes(bad), announced={'bytes': len(bad), 'sha256': plan['image']['sha256']}),
                     'sha-mismatch')
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'stream-incomplete')


BASIC_DATA = 'ebd0a0a2-b9e5-4433-87c0-68b6b72699c7'
# A phone's eMMC as its maker laid it out (the Galaxy S5's, in 4 KiB blocks): firmware, the boot
# partition lk2nd is in, Android's cache and data. The system takes cache and data by name.
PHONE = [('modem', 256, 16384), ('boot', 16640, 3328), ('cache', 19968, 51200), ('userdata', 71168, 4 << 19)]


def write_phone_gpt(path):
    """A maker's table on a disk: its partitions back to back, every one a basic data partition."""
    table = bytearray(128 * 128)
    for i, (name, start, blocks) in enumerate(PHONE):
        table[i * 128:(i + 1) * 128] = host_tables.entry_bytes(BASIC_DATA, str(uuid.uuid4()), start, blocks, name)
    first, last = 6, BLOCKS - 6

    def header(current, backup, entries):
        raw = bytearray(92)
        raw[:8] = b'EFI PART'
        struct.pack_into('<II', raw, 8, 0x10000, 92)
        struct.pack_into('<QQQQ', raw, 24, current, backup, first, last)
        raw[56:72] = uuid.UUID(int=9).bytes_le
        struct.pack_into('<QIII', raw, 72, entries, 128, 128, zlib.crc32(table))
        struct.pack_into('<I', raw, 16, zlib.crc32(raw))
        return bytes(raw).ljust(BLOCK, b'\0')
    with open(path, 'r+b') as disk:
        disk.seek(BLOCK)
        disk.write(header(1, BLOCKS - 1, 2) + table)
        disk.seek(6 * BLOCK + 32)
        disk.write(b'\0' * 4)
        disk.seek((BLOCKS - 5) * BLOCK)
        disk.write(table + header(BLOCKS - 1, 1, BLOCKS - 5))


class InPlace(Receiver):
    """A phone whose table stays as its maker made it (the Galaxy S5): the system goes into two
    partitions that are there, named in the plan exactly as inspected, and no table is written."""

    def setUp(self):
        super().setUp()
        write_phone_gpt(self.disk)

    def plan(self, layout, boot=True):
        found = {p['name']: p for p in layout['partitions']}

        def keep(name, **more):
            p = found[name]
            return {'create': False, 'number': p['number'], 'name': name, 'start': p['start'], 'blocks': p['blocks'],
                    'partuuid': p['partuuid'], **more}
        plan = self.make_plan(layout)
        plan['root'] = keep('userdata', fs_uuid=ROOT_ID, fs='ext4', label='omarchy-a')
        plan['boot'] = keep('cache', fs='ext2', fs_uuid=BOOT_ID) if boot else None
        plan['entry']['loader'] = 'extlinux'
        return plan

    def make_plan(self, layout, account=True):
        image = {'bytes': len(self.image), 'sha256': hashlib.sha256(self.image).hexdigest(),
                 'expanded_bytes': 1 << 30, 'map': self.root_map}

        def receipt(name, data, **extra):
            return {'path': '/run/orchard/' + name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(), **extra}
        return {'version': 2,
                'disk': {key: layout['disk'][key] for key in ('path', 'sector', 'table_sha256')},
                'remove': None, 'boot': None, 'root': None, 'image': image,
                'layer': receipt('platform.tar.gz', self.layer, expanded_bytes=1 << 28),
                'entry': {'id': 'omarchy-a', 'title': 'Omarchy', 'options': 'rootwait',
                          'devicetree': 'qcom-msm8974pro-samsung-klte.dtb'},
                'firmware': receipt('firmware.tar.gz', self.firmware),
                'account': {'user': 'user', 'password': True, 'pin': True, 'passwordless_sudo': False, 'ssh_keys': []}
                if account else None}

    def test_the_plan_writes_no_table_and_names_the_kept_partitions(self):
        layout = self.ok(self.link.request(INSPECT))
        self.assertEqual([p['name'] for p in layout['partitions']], [name for name, _, _ in PHONE])
        before = self.head()
        plan = self.plan(layout)
        self.put_all()
        answer = self.ok(self.link.request(PLAN, plan))
        numbers = {p['name']: p['number'] for p in layout['partitions']}
        self.assertEqual(answer, {'root': f'{self.disk}{numbers["userdata"]}', 'boot': ''})
        self.assertEqual(self.head(), before)
        kept = json.loads((self.dir / 'run/plan.json').read_text())
        self.assertEqual(set(kept['present']), {p['partuuid'] for p in layout['partitions']})
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'planned')

    def test_anything_but_the_inspected_partitions_is_refused_and_nothing_changes(self):
        layout = self.ok(self.link.request(INSPECT))
        before = self.head()
        plan = self.plan(layout)
        modem = next(p for p in layout['partitions'] if p['name'] == 'modem')
        for changed in ({**plan, 'root': {**plan['root'], 'name': 'system'}},
                        {**plan, 'root': {**plan['root'], 'start': plan['root']['start'] + 1}},
                        {**plan, 'root': {**plan['root'], 'partuuid': str(uuid.uuid4())}},
                        {**plan, 'root': {**plan['root'], 'number': modem['number'], 'name': 'modem'}},
                        {**plan, 'boot': {**plan['boot'], 'fs': 'vfat'}},
                        {**plan, 'boot': {**plan['boot'], 'create': True}},
                        {**plan, 'boot': {**plan['root'], 'fs': 'ext2', 'fs_uuid': BOOT_ID}},
                        {**plan, 'remove': {key: modem[key] for key in ('number', 'partuuid', 'start', 'blocks')}},
                        {**plan, 'erase': [{key: modem[key] for key in ('number', 'partuuid', 'start', 'blocks')}]}):
            with self.subTest(changed=changed):
                self.refused(self.link.request(PLAN, changed), 'plan-mismatch')
        self.assertEqual(self.head(), before)
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'ready')

    def test_the_root_is_streamed_into_its_partition_and_the_boot_partition_left_to_the_finishing_program(self):
        layout = self.ok(self.link.request(INSPECT))
        plan = self.plan(layout)
        self.put_all()
        nodes = self.ok(self.link.request(PLAN, plan))
        self.ok(self.link.transfer(PUT, b'{"password": "x", "pin": "123456"}', name='secrets.json'))
        self.ok(self.link.transfer(STREAM, self.image))
        done = self.link.until('done')
        self.assertEqual((done['record']['root_partuuid'], done['record']['boot_partuuid']),
                         (plan['root']['partuuid'], plan['boot']['partuuid']))
        calls = (self.dir / 'calls').read_text().splitlines()
        self.assertEqual(calls[0], f'orchard-write {nodes["root"]} {self.dir}/run/root.map '
                                   f'{len(self.image)} {plan["image"]["sha256"]}')
        self.assertIn(f'tune2fs -U {ROOT_ID} -L omarchy-a {nodes["root"]}', calls)
        self.assertFalse(any(c.startswith('mount -t vfat') for c in calls), calls)
        self.assertIn(f'mount -t ext4 {nodes["root"]} {self.dir}/newroot', calls)

    def test_without_a_boot_partition_the_boot_files_stay_in_the_root(self):
        layout = self.ok(self.link.request(INSPECT))
        self.put_all()
        self.assertEqual(self.ok(self.link.request(PLAN, self.plan(layout, boot=False)))['boot'], '')

    def test_the_finishing_program_refuses_to_write_it_over_ssh(self):
        info, partitions, free = D.parse_gpt(str(self.disk), BLOCK, *read_gpt(self.disk))
        plan = self.plan({'disk': info, 'partitions': partitions, 'free': free})
        with self.assertRaises(D.InstallError):
            D.check_plan(plan, info, partitions, free)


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
        self.refused(self.link.request(INSPECT), 'wrong-device')


def page_rounded(tree):
    """The live ADT as m1n1 publishes it on arm64: an MTD rounded up to 16 KiB, with whatever
    follows the tree in memory after it."""
    return tree + b'\xa5' * (-len(tree) % (16 << 10))


class PageRoundedAdt(Receiver):
    """orchard#700 refused every arm64 device: the tree never fills m1n1's page-rounded MTD."""

    def device_adt(self):
        return page_rounded(adt(self.ecid))

    def test_a_64_bit_device_is_identified_from_its_page_rounded_adt(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid']), ('ready', f'{ECID:x}'), info.get('error'))
        self.ok(self.link.request(INSPECT))


class PageRoundedAdtOfAnotherDevice(Receiver):
    ecid = 0x999

    def device_adt(self):
        return page_rounded(adt(self.ecid))

    def test_another_devices_add_on_is_still_refused(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']), ('failed', '999', 'wrong-device'))


class AdtFollowedByMoreThanAPage(Receiver):
    def device_adt(self):
        return adt(self.ecid) + bytes(16 << 10)

    def test_more_than_the_page_rounding_after_the_tree_is_refused(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'wrong-device'))


class P105AdtWithoutEcid(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'
    defines = ('-DARM32=1',)
    expected_board = 'p105ap'

    def device_adt(self):
        return adt_nodes([None])

    def test_the_unit_bound_add_on_ecid_identifies_p105(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['board']),
                         ('ready', f'{ECID:x}', self.expected_board))
        self.ok(self.link.request(INSPECT))


class Arm32OtherBoardAdtWithoutEcid(P105AdtWithoutEcid):
    """The fallback follows the 32-bit architecture, not one board's name."""
    compatible = b'apple,n42ap\0apple,s5l8950x\0'
    expected_board = 'n42ap'


class P105ConflictingEcid(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'
    defines = ('-DARM32=1',)
    ecid = 0x999

    def test_an_adt_ecid_still_has_to_match_the_add_on(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']), ('failed', '999', 'wrong-device'))


class P105MissingAdt(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'
    defines = ('-DARM32=1',)

    def device_adt(self):
        return None

    def test_the_unit_bound_add_on_identifies_p105_when_arm32_publishes_no_adt(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['board']),
                         ('ready', f'{ECID:x}', 'p105ap'))
        self.ok(self.link.request(INSPECT))


class P105MalformedAdt(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'
    defines = ('-DARM32=1',)

    def device_adt(self):
        return b'not an ADT'

    def test_a_malformed_adt_cannot_use_the_add_on_ecid(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']), ('failed', None, 'wrong-device'))
        self.assertIn('malformed or ambiguous', info['error']['message'])


class P105AmbiguousAdt(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'
    defines = ('-DARM32=1',)

    def device_adt(self):
        return adt_nodes([None, None])

    def test_ambiguous_chosen_nodes_cannot_use_the_add_on_ecid(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']), ('failed', None, 'wrong-device'))
        self.assertIn('malformed or ambiguous', info['error']['message'])


class P105MissingAddOnEcid(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'
    defines = ('-DARM32=1',)
    add_on_ecid = None

    def device_adt(self):
        return adt_nodes([None])

    def test_the_fallback_needs_a_unit_bound_add_on_ecid(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']), ('failed', None, 'wrong-device'))
        self.assertIn('missing or unprotected', info['error']['message'])


class P105UnprotectedAddOnEcid(Receiver):
    compatible = b'apple,p105ap\0apple,s5l8942x\0'
    defines = ('-DARM32=1',)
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



class PhoneWithoutAdt(Receiver):
    """Another maker's phone (the Galaxy S6) has no ADT: it is the unit the computer started."""
    compatible = b'samsung,zeroflte\0samsung,exynos7420\0'

    def device_adt(self):
        return None

    def test_the_computers_id_names_the_unit(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['board'], info['error']), ('ready', 'samsung,zeroflte', None))
        self.assertTrue(info['ecid'])


class AppleBoardWithoutAdt(PhoneWithoutAdt):
    compatible = b'apple,j71b\0apple,t8010\0'

    def test_the_computers_id_names_the_unit(self):
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['ecid'], info['error']['code']), ('failed', None, 'wrong-device'))


class LwvmDisk(Receiver):
    """An LwVM disk (32-bit boards), with synthetic headers; no device."""
    parts = None     # host_tables' partitions on the disk; None: SHRUNK

    def setUp(self):
        super().setUp()
        from host_tables import CHUNK, MEDIA, SHRUNK
        from host_tables import header as make
        import lwvm
        self.lwvm, self.chunk, self.media = lwvm, CHUNK, MEDIA
        self.header = self.disk_header(make(self.parts or SHRUNK))
        self.write(self.header)
        # What the kernel made of it: its two partitions, in 512-byte sectors.
        snapshot = lwvm.parse(self.header, self.header, MEDIA)
        (self.dir / 'partitions').write_text(''.join(
            f'{p["number"]} {p["extents"][0]["physical"] // 512} {p["bytes"] // 512}\n' for p in snapshot['partitions']))

    def disk_header(self, header):
        return header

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
        """A plan for a boot entry over the first free chunks and a root over the rest (on a disk
        without free space, placeholders the caller replaces)."""
        first, count = (self.lwvm.free_space(self.header, self.lwvm.parse(self.header, self.header)) or [(1, 9)])[0]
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



class LwvmReads(LwvmDisk):
    """Read on an LwVM disk: iOS's HFS+ System, where its entry says, and nothing else."""

    def read(self, partition, offset=0, size=16):
        return self.link.request(READ, {'partition': partition, 'offset': offset, 'bytes': size})

    def test_reads_only_an_hfs_volume(self):
        first, second = self.lwvm.parse(self.header, self.header, self.media)['partitions'][:2]
        start = first['extents'][0]['physical']
        self.refused(self.read(first['number']), 'bad-read')     # no filesystem yet
        with open(self.disk, 'r+b') as disk:
            disk.seek(start + 1024)
            disk.write(b'HX')
            disk.seek(start + 5000)
            disk.write(b'unit file')
        self.assertEqual(bytes.fromhex(self.ok(self.read(first['number'], 5000, 9))['data']), b'unit file')
        self.ok(self.read(first['number'], first['bytes'] - 1, 1))
        for request in ((first['number'], first['bytes'] - 1, 2), (second['number'],), (9,)):
            with self.subTest(request=request):
                self.refused(self.read(*request), 'bad-read')


class Lwvm(LwvmDisk):
    """The header goes to the host as it is, and a plan's new header is written only where it adds
    the planned entries over free chunks."""
    def test_inspect_hands_the_header_and_the_kernels_partitions_to_the_host(self):
        layout = self.ok(self.link.request(INSPECT))
        self.assertEqual(layout['disk']['table'], 'lwvm')
        self.assertEqual(bytes.fromhex(layout['disk']['header']), self.header)
        self.assertEqual(layout['disk']['table_sha256'], hashlib.sha256(self.header).hexdigest())
        self.assertEqual((layout['disk']['bytes'], layout['disk']['chunk_bytes']), (self.media, self.chunk))
        self.assertEqual([p['number'] for p in layout['kernel']], [1, 2])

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


class LwvmSplit(LwvmDisk):
    """One Linux entry holds all of Linux's space (resize-hfs leaves it so, or it was made by hand):
    the host splits its tail off into the boot partition, as orchard_formats::lwvm::split_linux_tail
    does, and the receiver takes that header too, and nothing more."""
    from host_tables import PARTS as parts
    BOOT_CHUNKS = 8
    XBOOTLDR = 'bc13c2ff-59e6-4262-a352-b275fd6f7172'
    partial = 0      # bytes the Linux entry falls short of its last chunk

    def disk_header(self, header):
        if not self.partial:
            return header
        h = bytearray(header)
        end = struct.unpack_from('<Q', h, 0x200 + 2 * 128 + 40)[0]
        struct.pack_into('<Q', h, 0x200 + 2 * 128 + 40, end - self.partial)
        struct.pack_into('<I', h, 0x2c, self.lwvm.checksum(h))
        return bytes(h)

    def split(self):
        """The header with the last entry's tail split off, and where root and boot lie, in chunks."""
        h = bytearray(self.header)
        count = struct.unpack_from('<I', h, 0x28)[0]
        at, slot = 0x200 + (count - 1) * 128, 0x200 + count * 128
        begin, end = struct.unpack_from('<QQ', h, at + 32)
        owned = sorted(p for p in range(1024) if struct.unpack_from('<H', h, 0x800 + p * 2)[0] >> 12 == count - 1)
        cut = end - self.BOOT_CHUNKS * self.chunk
        struct.pack_into('<Q', h, at + 40, cut)
        h[slot:slot + 16] = uuid.UUID(self.XBOOTLDR).bytes
        h[slot + 16:slot + 32] = uuid.UUID(BOOT_ID).bytes
        struct.pack_into('<QQQ', h, slot + 32, cut, end, 0)
        h[slot + 56:slot + 64] = 'Boot'.encode('utf-16-le')
        tail = owned[-self.BOOT_CHUNKS:]
        for logical, physical in enumerate(tail):
            struct.pack_into('<H', h, 0x800 + physical * 2, count << 12 | logical)
        struct.pack_into('<I', h, 0x28, count + 1)
        struct.pack_into('<I', h, 0x2c, self.lwvm.checksum(h))
        return h, owned[0], (cut - begin) // BLOCK, tail[0]

    def split_plan(self, header, root_first, root_blocks, boot_first, split=True):
        from host_tables import LINUX_ID
        sectors = self.chunk // BLOCK
        made = self.plan(bytes(header))
        made['boot'].update(number=4, start=boot_first * sectors, blocks=self.BOOT_CHUNKS * sectors)
        made['root'].update(create=False, number=3, start=root_first * sectors, blocks=root_blocks,
                            partuuid=LINUX_ID)
        if split:
            made['root']['split'] = True
        return made

    def test_a_split_root_tail_becomes_the_boot_partition(self):
        header, root_first, root_blocks, boot_first = self.split()
        self.put_all()
        nodes = self.ok(self.link.request(PLAN, json.dumps(self.split_plan(header, root_first, root_blocks,
                                                                           boot_first)).encode()))
        self.assertEqual(self.copies(), (bytes(header), bytes(header)))
        self.assertTrue(nodes['root'].endswith('disk3') and nodes['boot'].endswith('disk4'), nodes)
        with open(self.disk, 'rb') as disk:
            disk.seek(boot_first * self.chunk)
            self.assertEqual(disk.read(512)[82:90], b'FAT32   ')
        snapshot = self.lwvm.parse(bytes(header), bytes(header), self.media)
        root, boot = snapshot['partitions'][2], snapshot['partitions'][3]
        self.assertEqual((root['bytes'], boot['bytes']), (root_blocks * BLOCK, self.BOOT_CHUNKS * self.chunk))

    def test_a_split_that_does_more_is_refused_and_nothing_is_written(self):
        good, root_first, root_blocks, boot_first = self.split()
        cases = {}
        data = bytearray(good)
        struct.pack_into('<H', data, 0x800 + 30 * 2, 3 << 12 | 8)
        cases['a chunk of Data given to the boot partition'] = data
        moved = bytearray(good)
        struct.pack_into('<Q', moved, 0x200 + 2 * 128 + 32, struct.unpack_from('<Q', moved, 0x200 + 2 * 128 + 32)[0] + BLOCK)
        cases["the root's start moved"] = moved
        kind = bytearray(good)
        kind[0x200 + 3 * 128:0x200 + 3 * 128 + 16] = uuid.UUID(self.lwvm.LINUX_TYPE).bytes
        cases['the new entry is no boot partition'] = kind
        renamed = bytearray(good)
        renamed[0x200 + 2 * 128 + 56] ^= 1
        cases['the root renamed'] = renamed
        for name, header in cases.items():
            with self.subTest(name=name):
                struct.pack_into('<I', header, 0x2c, self.lwvm.checksum(header))
                plan = self.split_plan(header, root_first, root_blocks, boot_first)
                self.refused(self.link.request(PLAN, json.dumps(plan).encode()), 'plan-mismatch')
                self.assertEqual(self.copies(), (self.header, self.header))
        with self.subTest(name='a root that does not shrink to the cut'):
            plan = self.split_plan(good, root_first, root_blocks - 1, boot_first)
            self.refused(self.link.request(PLAN, json.dumps(plan).encode()), 'plan-mismatch')
            self.assertEqual(self.copies(), (self.header, self.header))
        with self.subTest(name='a split header in a plan that only adds'):
            plan = self.split_plan(good, root_first, root_blocks, boot_first, split=False)
            self.refused(self.link.request(PLAN, json.dumps(plan).encode()), 'plan-mismatch')
            self.assertEqual(self.copies(), (self.header, self.header))


class LwvmWholeDiskPlans(LwvmDisk):
    """What a host plans to give Linux the whole disk, and the disk at the stages of that."""
    from host_tables import PARTS as parts
    BOOT_CHUNKS = 8
    XBOOTLDR = 'bc13c2ff-59e6-4262-a352-b275fd6f7172'

    def setUp(self):
        super().setUp()
        self.last = self.media // self.chunk - 1      # the medium's last whole chunk
        self.root_chunks = self.last - self.BOOT_CHUNKS
        self.kernel_sees(self.whole())

    def kernel_sees(self, header):
        """What the kernel makes of HEADER once it re-read the table."""
        snapshot = self.lwvm.parse(bytes(header), bytes(header), self.media)
        (self.dir / 'partitions').write_text(''.join(
            f'{q["number"]} {q["extents"][0]["physical"] // 512} {q["bytes"] // 512}\n' for q in snapshot['partitions']))

    def whole(self):
        """The header as the host computes it: the root over chunks 1 on, the boot partition over
        the last eight, the medium's identity kept."""
        h = bytearray(4096)
        h[:0x28] = self.header[:0x28]
        h[0x30:0x200] = self.header[0x30:0x200]
        struct.pack_into('<I', h, 0x28, 2)
        begin = 4096
        for index in range(1024):
            struct.pack_into('<H', h, 0x800 + index * 2, 0xf000 if index == 0 else 0xf111 if index <= self.last else 0xf3ff)
        for index, (name, kind, identity, first, chunks) in enumerate((
                ('Linux', self.lwvm.LINUX_TYPE, ROOT_ID, 1, self.root_chunks),
                ('Boot', self.XBOOTLDR, BOOT_ID, 1 + self.root_chunks, self.BOOT_CHUNKS))):
            at = 0x200 + index * 128
            h[at:at + 16] = uuid.UUID(kind).bytes
            h[at + 16:at + 32] = uuid.UUID(identity).bytes
            struct.pack_into('<QQQ', h, at + 32, begin, begin + chunks * self.chunk, 0)
            h[at + 56:at + 56 + 2 * len(name)] = name.encode('utf-16-le')
            for logical in range(chunks):
                struct.pack_into('<H', h, 0x800 + (first + logical) * 2, index << 12 | logical)
            begin += chunks * self.chunk
        return self.sealed(h)

    def sealed(self, header):
        struct.pack_into('<I', header, 0x2c, self.lwvm.checksum(header))
        return header

    def erase(self):
        """Every entry of the table on the disk, as Inspect's header has it."""
        return [{'number': q['number'], 'partuuid': q['partuuid'], 'type': q['type'], 'name': q['name'],
                 'blocks': q['bytes'] // BLOCK}
                for q in self.lwvm.parse(self.header, self.header, self.media)['partitions']]

    def whole_plan(self, header, erase=None):
        sectors = self.chunk // BLOCK
        made = self.plan(bytes(header))
        made['erase'] = self.erase() if erase is None else erase
        made['root'].update(number=1, start=sectors, blocks=self.root_chunks * sectors)
        made['boot'].update(number=2, start=(1 + self.root_chunks) * sectors, blocks=self.BOOT_CHUNKS * sectors)
        return made

    def send(self, plan):
        return self.link.request(PLAN, json.dumps(plan).encode())

    def refused_with(self, answer, code, words):
        self.refused(answer, code)
        self.assertIn(words, answer[1]['message'])

    def halfway(self, old_at):
        """The disk as a write stopped between the copies leaves it; OLD_AT is where the old table still is."""
        new = bytes(self.whole())
        with open(self.disk, 'r+b') as disk:
            disk.seek(self.chunk - 4096 if old_at == 'primary' else 0)
            disk.write(new)
        return new

    def restart(self):
        """A receiver started again, as after the device's restart."""
        self.stop()
        (self.dir / 'socket').unlink()
        (self.dir / 'run/plan.json').unlink(missing_ok=True)
        with open(self.dir / 'log', 'ab') as log:
            self.process = subprocess.Popen([str(self.program), '--test', str(self.dir)],
                                            stdout=subprocess.DEVNULL, stderr=log)
        deadline = time.monotonic() + 10
        while not (self.dir / 'socket').exists():
            self.assertLess(time.monotonic(), deadline, 'the receiver did not start')
            time.sleep(0.02)
        return self.connect()


class LwvmWholeDisk(LwvmWholeDiskPlans):
    """Erase iOS: the plan's erase names every entry of the table, and its header has the root and
    the boot partition alone, over the whole disk. The receiver takes that header, and nothing
    that keeps an entry, hides one from the erase list or is not Linux's."""

    def test_the_feature_is_announced(self):
        self.assertIn('lwvm-erase', self.ok(self.link.request(INFO))['features'])

    def test_a_whole_disk_plan_leaves_the_root_and_the_boot_partition_alone(self):
        header = bytes(self.whole())
        self.put_all()
        nodes = self.ok(self.send(self.whole_plan(header)))
        self.assertEqual(self.copies(), (header, header))
        self.assertTrue(nodes['root'].endswith('disk1') and nodes['boot'].endswith('disk2'), nodes)
        root, boot = self.lwvm.parse(*self.copies(), self.media)['partitions']
        self.assertEqual((root['type'], root['partuuid'], root['bytes']),
                         (self.lwvm.LINUX_TYPE, ROOT_ID, self.root_chunks * self.chunk))
        self.assertEqual((boot['type'], boot['partuuid'], boot['bytes']),
                         (self.XBOOTLDR, BOOT_ID, self.BOOT_CHUNKS * self.chunk))
        self.assertEqual(boot['extents'], [{'logical': 0, 'physical': (1 + self.root_chunks) * self.chunk,
                                            'bytes': self.BOOT_CHUNKS * self.chunk}])
        with open(self.disk, 'rb') as disk:
            disk.seek((1 + self.root_chunks) * self.chunk)
            self.assertEqual(disk.read(512)[82:90], b'FAT32   ')
        kept = json.loads((self.dir / 'run/plan.json').read_text())
        self.assertEqual(kept['present'], [ROOT_ID, BOOT_ID])
        self.assertEqual(self.ok(self.link.request(INFO))['phase'], 'planned')

    def test_an_erase_list_that_is_not_the_whole_table_is_refused_and_nothing_is_written(self):
        header = self.whole()
        full = self.erase()
        cases = {
            'an entry left out': (full[:1] + full[2:], 'leaves out entry 2 (Data)'),
            'an entry under another name': ([{**full[0], 'name': 'Boot'}] + full[1:], 'Entry 1 to erase is not the inspected one'),
            'an entry of another kind': (full[:2] + [{**full[2], 'type': self.lwvm.HFS_TYPE}], 'Entry 3 to erase is not the inspected one'),
            'an entry of another size': ([{**full[0], 'blocks': full[0]['blocks'] - 1}] + full[1:], 'Entry 1 to erase'),
            'an entry named twice': (full + full[:1], 'named twice'),
            'an entry the table does not have': (full + [{**full[0], 'number': 4}], 'erases entry 4'),
            'an entry without its name': ([{k: v for k, v in full[0].items() if k != 'name'}] + full[1:], 'incomplete'),
            'no list': ({'number': 1}, 'not a list'),
        }
        for name, (erase, words) in cases.items():
            with self.subTest(name=name):
                self.refused_with(self.send(self.whole_plan(header, erase)), 'plan-mismatch', words)
                self.assertEqual(self.copies(), (self.header, self.header))

    def test_a_header_that_is_not_linux_alone_is_refused_and_nothing_is_written(self):
        good = self.whole()
        cases = {}
        hfs = bytearray(good)
        hfs[0x200:0x210] = uuid.UUID(self.lwvm.HFS_TYPE).bytes
        cases['an entry that is not Linux'] = (hfs, 'Entry 1 of the new LwVM header is not the plan\'s root')
        boot = bytearray(good)
        boot[0x280:0x290] = uuid.UUID(self.lwvm.LINUX_TYPE).bytes
        cases['a boot partition that is not XBOOTLDR'] = (boot, 'Entry 2 of the new LwVM header is not the plan\'s boot partition')
        medium = bytearray(good)
        struct.pack_into('<Q', medium, 0x20, self.media - self.chunk)
        cases['another medium size'] = (medium, f'this one has {self.media}')
        identity = bytearray(good)
        identity[0x10] ^= 1
        cases["another medium's identity"] = (identity, "medium's identity")
        head = bytearray(good)
        struct.pack_into('<H', head, 0x800, 0 << 12 | 0)
        cases['chunk 0 given away'] = (head, 'gives chunk 0')
        past = bytearray(good)
        struct.pack_into('<H', past, 0x800 + (self.last + 1) * 2, 0 << 12 | self.root_chunks)
        cases['a chunk past the medium'] = (past, f'wrong at chunk {self.last + 1}')
        sentinel = bytearray(good)
        struct.pack_into('<H', sentinel, 0x800 + 1000 * 2, 0xf111)
        cases['a free chunk past the medium'] = (sentinel, 'wrong at chunk 1000')
        stranger = bytearray(good)
        struct.pack_into('<H', stranger, 0x800 + 5 * 2, 4 << 12 | 0)
        cases['a chunk of an entry that is not there'] = (stranger, 'wrong at chunk 5')
        kept = bytearray(good)
        kept[0x300:0x380] = self.header[0x200:0x280]
        struct.pack_into('<I', kept, 0x28, 3)
        cases['an entry of iOS kept'] = (kept, 'has 3 entries')
        hidden = bytearray(good)
        hidden[0x300:0x380] = self.header[0x200:0x280]
        cases['bytes after the entries'] = (hidden, 'after its two entries')
        flagged = bytearray(good)
        struct.pack_into('<Q', flagged, 0x200 + 48, 0x1000000000000)
        cases['an entry with attributes'] = (flagged, 'Entry 1 of the new LwVM header has attributes')
        other = bytearray(good)
        other[0x200 + 16] ^= 1
        cases["another identity than the plan's"] = (other, "is not the plan's root")
        pieces = bytearray(good)
        a, b = struct.unpack_from('<HH', pieces, 0x800 + 10 * 2)
        struct.pack_into('<HH', pieces, 0x800 + 10 * 2, b, a)
        cases['a root in pieces'] = (pieces, "is not the plan's root")
        for name, (header, words) in cases.items():
            with self.subTest(name=name):
                self.refused_with(self.send(self.whole_plan(self.sealed(header))), 'plan-mismatch', words)
                self.assertEqual(self.copies(), (self.header, self.header))
        with self.subTest(name='a wrong checksum'):
            torn = bytearray(good)
            torn[0x2c] ^= 1
            self.refused_with(self.send(self.whole_plan(torn)), 'plan-mismatch', 'checksum')
            self.assertEqual(self.copies(), (self.header, self.header))

    def test_a_plan_that_does_not_create_both_partitions_is_refused(self):
        header = self.whole()
        for name, change in (('no boot partition', {'boot': None}), ('a root that is there', {'root': {'create': False}})):
            with self.subTest(name=name):
                plan = self.whole_plan(header)
                for key, value in change.items():
                    plan[key] = value if value is None else {**plan[key], **value}
                self.refused_with(self.send(plan), 'plan-mismatch', 'creates the root and the boot partition')
                self.assertEqual(self.copies(), (self.header, self.header))

    def test_an_erase_list_without_a_whole_disk_header_is_refused(self):
        plan = self.whole_plan(self.header)
        self.refused(self.send(plan), 'plan-mismatch')
        self.assertEqual(self.copies(), (self.header, self.header))

    def test_a_write_stopped_between_the_copies_is_completed_by_the_same_plan(self):
        for old_at in ('primary', 'copy'):
            with self.subTest(old_at=old_at):
                self.write(self.header)
                new = self.halfway(old_at)
                self.assertNotEqual(*self.copies())
                self.refused(self.link.request(INSPECT), 'disk')
                self.put_all()
                nodes = self.ok(self.send(self.whole_plan(new)))
                self.assertEqual(self.copies(), (new, new))
                self.assertTrue(nodes['root'].endswith('disk1') and nodes['boot'].endswith('disk2'), nodes)
                self.link = self.restart()

    def test_copies_that_disagree_otherwise_stay_refused(self):
        new = self.halfway('primary')
        cases = {
            'a plan made against another table': lambda plan: plan['disk'].update(table_sha256='0' * 64),
            'a plan with another new header': lambda plan: plan['root'].update(partuuid=host_tables.SYSTEM_ID),
        }
        for name, change in cases.items():
            with self.subTest(name=name):
                plan = self.whole_plan(new)
                change(plan)
                if name.endswith('header'):
                    other = bytearray(new)
                    other[0x200 + 16:0x200 + 32] = uuid.UUID(host_tables.SYSTEM_ID).bytes
                    plan['disk']['header'] = bytes(self.sealed(other)).hex()
                self.refused(self.send(plan), 'disk')
                self.assertEqual(self.copies(), (self.header, new))
        with self.subTest(name='a plan that erases nothing'):
            plan = self.whole_plan(new)
            del plan['erase']
            self.refused(self.send(plan), 'disk')
            self.assertEqual(self.copies(), (self.header, new))

    def test_a_kernel_that_keeps_ios_part_read_only_stops_with_the_new_table_in_place(self):
        header = bytes(self.whole())
        (self.dir / 'fence-closed').touch()
        self.put_all()
        answer = self.send(self.whole_plan(header))
        self.refused_with(answer, 'disk', "keeps iOS's part of the disk read-only until a restart")
        self.assertIn('run the install again', answer[1]['message'])
        self.assertEqual(self.copies(), (header, header))
        info = self.ok(self.link.request(INFO))
        self.assertEqual((info['phase'], info['error']['code']), ('failed', 'disk'))
        with open(self.disk, 'rb') as disk:      # nothing was written into a partition
            disk.seek((1 + self.root_chunks) * self.chunk)
            self.assertEqual(disk.read(512), bytes(512))

    def test_a_kernel_that_does_not_show_the_new_partitions_stops(self):
        header = bytes(self.whole())
        cases = {
            'the old table': self.header,
            'a partition too many': None,
        }
        for name, seen in cases.items():
            with self.subTest(name=name):
                self.write(self.header)
                self.kernel_sees(seen or header)
                if seen is None:
                    with open(self.dir / 'partitions', 'a') as listed:
                        listed.write('3 8 8\n')
                self.refused_with(self.send(self.whole_plan(header)), 'disk', 'does not show the new partitions')
                self.assertEqual(self.copies(), (header, header))
                self.link = self.restart()


class LwvmWholeDiskOverEncryptedLinux(LwvmWholeDisk):
    """A Linux entry with iOS's encryption attribute is erased like any other, and has to be named."""
    from host_tables import PARTS
    parts = (PARTS[0], PARTS[1], (*PARTS[2][:3], 0x1000000000000, PARTS[2][4]))

    def test_the_encrypted_linux_entry_has_to_be_named(self):
        self.refused_with(self.send(self.whole_plan(self.whole(), self.erase()[:2])), 'plan-mismatch',
                          'leaves out entry 3 (Linux)')
        self.assertEqual(self.copies(), (self.header, self.header))


class LwvmWholeDiskAgain(LwvmWholeDiskPlans):
    """The disk is Linux's alone already (an install stopped after the table, then a restart): a
    whole-disk plan that names its two entries takes it again."""
    def disk_header(self, header):
        h = bytearray(4096)
        h[:0x28] = header[:0x28]
        struct.pack_into('<I', h, 0x28, 2)
        last = self.media // self.chunk - 1
        for index in range(1024):
            struct.pack_into('<H', h, 0x800 + index * 2, 0xf000 if index == 0 else 0xf111 if index <= last else 0xf3ff)
        begin = 4096
        for index, (name, kind, identity, first, chunks) in enumerate((
                ('Linux', self.lwvm.LINUX_TYPE, '77777777-8888-4999-8aaa-bbbbbbbbbbbb', 1, last - 8),
                ('Boot', self.XBOOTLDR, '88888888-9999-4aaa-8bbb-cccccccccccc', last - 7, 8))):
            at = 0x200 + index * 128
            h[at:at + 16] = uuid.UUID(kind).bytes
            h[at + 16:at + 32] = uuid.UUID(identity).bytes
            struct.pack_into('<QQQ', h, at + 32, begin, begin + chunks * self.chunk, 0)
            h[at + 56:at + 56 + 2 * len(name)] = name.encode('utf-16-le')
            for logical in range(chunks):
                struct.pack_into('<H', h, 0x800 + (first + logical) * 2, index << 12 | logical)
            begin += chunks * self.chunk
        return bytes(self.sealed(h))

    def test_a_disk_that_is_linux_alone_is_taken_again(self):
        header = bytes(self.whole())
        self.assertEqual([q['name'] for q in self.erase()], ['Linux', 'Boot'])
        self.put_all()
        self.ok(self.send(self.whole_plan(header)))
        self.assertEqual(self.copies(), (header, header))
        self.assertEqual(json.loads((self.dir / 'run/plan.json').read_text())['present'], [ROOT_ID, BOOT_ID])


class LwvmSplitPartialChunk(LwvmSplit):
    """The Linux entry ends inside its last chunk: the root keeps that partly used chunk."""
    partial = 3 * BLOCK


class LwvmScattered(LwvmDisk):
    """The Linux entry holds all of Linux's space in pieces, as iOS grows an entry over whatever
    chunks are free (OrchardLinux/linux#333): the kernel lists it on its view disk, and the host
    splits a run of it that lies back to back off into the boot partition, its last chunks in
    LwVM order where they do; the root stays on the view disk."""
    from host_tables import PARTS
    # Its first two chunks swapped: in pieces, with its last eight back to back.
    linux = [802, 801] + list(range(803, 953))
    parts = (PARTS[0], PARTS[1], (*PARTS[2][:4], linux))
    BOOT_CHUNKS = 8
    XBOOTLDR = 'bc13c2ff-59e6-4262-a352-b275fd6f7172'

    def setUp(self):
        super().setUp()
        # The kernel adds System and Data to the disk and Linux to its view disk, after the
        # view's header chunk.
        snapshot = self.lwvm.parse(self.header, self.header, self.media)
        (self.dir / 'partitions').write_text(''.join(
            f'{p["number"]} {p["extents"][0]["physical"] // 512} {p["bytes"] // 512}\n' for p in snapshot['partitions'][:2]))
        (self.dir / 'view-partitions').write_text(f'3 {self.chunk // 512} {len(self.linux) * self.chunk // 512}\n')

    def split(self):
        """The header as orchard_formats::lwvm::split_linux_tail makes it, and the boot's first chunk."""
        h = bytearray(self.header)
        n, total = self.BOOT_CHUNKS, len(self.linux)
        window = next(w for w in range(total - n, -1, -1)
                      if all(self.linux[w + j] == self.linux[w] + j for j in range(n)))
        begin, end = struct.unpack_from('<QQ', h, 0x200 + 2 * 128 + 32)
        cut = end - n * self.chunk
        struct.pack_into('<Q', h, 0x200 + 2 * 128 + 40, cut)
        slot = 0x200 + 3 * 128
        h[slot:slot + 16] = uuid.UUID(self.XBOOTLDR).bytes
        h[slot + 16:slot + 32] = uuid.UUID(BOOT_ID).bytes
        struct.pack_into('<QQQ', h, slot + 32, cut, end, 0)
        h[slot + 56:slot + 64] = 'Boot'.encode('utf-16-le')
        kept = [c for k, c in enumerate(self.linux) if not window <= k < window + n]
        for logical, physical in enumerate(self.linux[window:window + n]):
            struct.pack_into('<H', h, 0x800 + physical * 2, 3 << 12 | logical)
        for logical, physical in enumerate(kept):
            struct.pack_into('<H', h, 0x800 + physical * 2, 2 << 12 | logical)
        struct.pack_into('<I', h, 0x28, 4)
        struct.pack_into('<I', h, 0x2c, self.lwvm.checksum(h))
        return h, (cut - begin) // BLOCK, self.linux[window]

    def split_plan(self, header, root_blocks, boot_first, **root):
        from host_tables import LINUX_ID
        sectors = self.chunk // BLOCK
        made = self.plan(bytes(header))
        made['boot'].update(number=4, start=boot_first * sectors, blocks=self.BOOT_CHUNKS * sectors)
        made['root'].update(create=False, number=3, start=sectors, blocks=root_blocks, partuuid=LINUX_ID,
                            split=True, scattered=True)
        made['root'].update(root)
        return made

    def test_inspect_lists_the_scattered_partition_on_the_view_disk(self):
        layout = self.ok(self.link.request(INSPECT))
        self.assertEqual([p['number'] for p in layout['kernel']], [1, 2])
        self.assertEqual([(p['number'], p['start'], p['sectors']) for p in layout['view']],
                         [(3, self.chunk // 512, len(self.linux) * self.chunk // 512)])

    def test_the_split_root_is_written_through_the_view_disk(self):
        header, root_blocks, boot_first = self.split()
        self.put_all()
        nodes = self.ok(self.link.request(PLAN, json.dumps(self.split_plan(header, root_blocks, boot_first)).encode()))
        self.assertEqual(self.copies(), (bytes(header), bytes(header)))
        self.assertTrue(nodes['root'].endswith('disklwvm3') and nodes['boot'].endswith('disk4'), nodes)
        with open(self.disk, 'rb') as disk:
            disk.seek(boot_first * self.chunk)
            self.assertEqual(disk.read(512)[82:90], b'FAT32   ')

    def test_a_scattered_root_planned_elsewhere_is_refused_and_nothing_is_written(self):
        header, root_blocks, boot_first = self.split()
        cases = {
            'on the disk itself': {'scattered': False},
            'at another place of the view disk': {'start': 2 * self.chunk // BLOCK},
        }
        for name, root in cases.items():
            with self.subTest(name=name):
                plan = self.split_plan(header, root_blocks, boot_first, **root)
                self.refused(self.link.request(PLAN, json.dumps(plan).encode()), 'plan-mismatch')
                self.assertEqual(self.copies(), (self.header, self.header))

    def test_a_split_that_reorders_the_root_or_takes_a_run_in_pieces_is_refused(self):
        good, root_blocks, boot_first = self.split()
        cases = {}
        swapped = bytearray(good)
        # Two of the root's chunks trade places in its order.
        a, b = struct.unpack_from('<HH', swapped, 0x800 + 803 * 2)
        struct.pack_into('<HH', swapped, 0x800 + 803 * 2, b, a)
        cases["the root's order changed"] = swapped
        apart = bytearray(good)
        # The boot partition's last chunk swapped with one of the root's.
        x, y = (struct.unpack_from('<H', apart, 0x800 + c * 2)[0] for c in (boot_first + 7, 810))
        struct.pack_into('<H', apart, 0x800 + (boot_first + 7) * 2, y)
        struct.pack_into('<H', apart, 0x800 + 810 * 2, x)
        cases['the boot partition in pieces'] = apart
        for name, header in cases.items():
            with self.subTest(name=name):
                struct.pack_into('<I', header, 0x2c, self.lwvm.checksum(header))
                plan = self.split_plan(header, root_blocks, boot_first)
                self.refused(self.link.request(PLAN, json.dumps(plan).encode()), 'plan-mismatch')
                self.assertEqual(self.copies(), (self.header, self.header))


class LwvmScatteredTail(LwvmScattered):
    """The entry's last chunks lie apart too: the boot partition takes the last run of eight that
    lies back to back (930..937), and the root's chunks after it move up in its order."""
    linux = list(range(801, 900)) + list(range(940, 953)) + list(range(900, 938)) + [939, 938]
    from host_tables import PARTS
    parts = (PARTS[0], PARTS[1], (*PARTS[2][:4], linux))

    def test_the_boot_partition_takes_the_last_run_in_one_piece(self):
        _, _, boot_first = self.split()
        self.assertEqual(boot_first, 930)


del Receiver, LwvmDisk


class KernelConfigs(unittest.TestCase):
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
    def test_arm32_functionfs_reads_are_bounded_and_other_boards_keep_the_default(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            source = directory / 'read-size.c'
            program = directory / 'read-size'
            source.write_text(f'''\
#define main orchard_receiver_main
#include {json.dumps(str(SOURCE))}
#undef main
int main(void) {{
    printf("%zu %zu\\n", link_read_size(), sizeof(link_buffer));
    return 0;
}}
''')
            for defines, arm32 in ((['-DARM32=1'], True), ([], False)):
                with self.subTest(defines=defines):
                    subprocess.run(['cc', '-O1', '-Wall', '-Wextra', '-Werror', '-pthread', *defines,
                                    '-o', str(program), str(source)], check=True, timeout=120)
                    read, buffer = map(int, subprocess.run([str(program)], check=True, timeout=10,
                                                           capture_output=True, text=True).stdout.split())
                    self.assertEqual(read, 16 << 10 if arm32 else buffer)

    def test_the_install_system_can_add_its_functionfs_instance(self):
        # The legacy g_ffs gadget, built in, puts f_fs into single-device mode: every
        # configfs ffs.* instance after it fails with EBUSY, and the receiver never starts.
        for platform in ('apple-16k', 'apple-4k', 'apple-armv7'):
            settings = kernel_source.defconfig(platform)
            if 'CONFIG_USB_CONFIGFS_F_FS=y' not in settings:
                continue
            with self.subTest(platform):
                self.assertNotIn('CONFIG_USB_FUNCTIONFS=y', settings)
                self.assertNotIn('CONFIG_USB_FUNCTIONFS=m', settings)


if __name__ == '__main__':
    unittest.main()
