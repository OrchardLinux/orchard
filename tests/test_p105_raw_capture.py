import io
import os
import subprocess
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools' / 'p105'))
import verify_raw

PAGES = {'mlc': 256, 'slc': 128}


def capture(view, first, count, statuses=None):
    sel = (1 << 23) if view == 'slc' else 0
    statuses = statuses or {}
    for block in range(first, first + count):
        for lane in range(4):
            bus, cau = lane % 2, lane // 2
            for page in range(PAGES[view]):
                status = statuses.get((block, lane, page), 0x40 if page % 2 else 0x49)
                if status == 0x49:
                    payload = b'\xff' * 16448
                elif status in (0x40, 0x42):
                    payload = bytes([page]) * 16448
                else:
                    payload = b''
                yield struct.pack('<4sBBBBII', b'PPNS', 2, bus, cau, status,
                                  sel | (cau << 19) | (block << 8) | page, len(payload))
                yield payload


def header_only(view, block, lane, page, status):
    sel = (1 << 23) if view == 'slc' else 0
    return struct.pack('<4sBBBBII', b'PPNS', 2, lane % 2, lane // 2, status,
                       sel | ((lane // 2) << 19) | (block << 8) | page, 0)


def run(data, view='mlc', first=5, count=2):
    return verify_raw.verify(io.BytesIO(data), view, first, count)


class TestRawCapture(unittest.TestCase):
    def test_complete_both_views(self):
        for view in PAGES:
            result = run(b''.join(capture(view, 5, 2, {(6, 3, 0): 0x45, (5, 0, 1): 0x42})), view)
            self.assertEqual(result['records'], 2 * 4 * PAGES[view])
            self.assertEqual(result['status_counts']['0x45'], 1)
            self.assertEqual(result['status_counts']['0x42'], 1)
            self.assertEqual(sum(result['status_counts'].values()), result['records'])

    def test_any_non_data_status_is_header_only_and_listed(self):
        for view in PAGES:
            result = run(b''.join(capture(view, 5, 2, {
                (5, 1, 3): 0x61, (6, 2, 7): 0x46, (6, 0, 0): 0x45})), view)
            nd = {b['block']: b['non_data'] for b in result['blocks']}
            self.assertEqual(nd[5], {'0x61': [[1, 3]]})
            self.assertEqual(nd[6], {'0x46': [[2, 7]], '0x45': [[0, 0]]})
            self.assertEqual(result['status_counts']['0x46'], 1)

    def test_status_zero_and_payload_rules(self):
        base = list(capture('mlc', 5, 1, {(5, 0, 2): 0x45}))
        # Header-only status 0: never a valid record.
        with self.assertRaisesRegex(ValueError, 'status or payload'):
            run(b''.join(capture('mlc', 5, 1, {(5, 0, 2): 0x00})), 'mlc', 5, 1)
        # A data status with no payload.
        data = bytearray(b''.join(capture('mlc', 5, 1)))
        data[7] = 0x40
        bad = header_only('mlc', 5, 0, 0, 0x40) + bytes(data[16 + 16448:])
        with self.assertRaisesRegex(ValueError, 'status or payload'):
            run(bad, 'mlc', 5, 1)
        # A non-data status carrying a full payload.
        full = bytearray(b''.join(capture('mlc', 5, 1)))
        full[7] = 0x45
        with self.assertRaisesRegex(ValueError, 'status or payload'):
            run(bytes(full), 'mlc', 5, 1)
        self.assertTrue(base)

    def test_wrong_magic_and_cau(self):
        good = bytearray(b''.join(capture('mlc', 5, 1)))
        for index, message in ((0, 'unexpected PPNS header'), (6, 'unexpected PPNS header')):
            wrong = bytearray(good)
            wrong[index] ^= 1
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, message):
                run(bytes(wrong), 'mlc', 5, 1)

    def test_unknown_view(self):
        with self.assertRaisesRegex(ValueError, 'unknown view'):
            run(b'', 'tlc', 5, 1)

    def test_count_zero(self):
        with self.assertRaisesRegex(ValueError, 'range'):
            run(b'', 'mlc', 5, 0)

    def test_mutations_rejected(self):
        good = bytearray(b''.join(capture('mlc', 5, 2)))
        cases = {
            'truncated': (good[:-1], 'truncated'),
            'extra': (good + b'x', 'trailing'),
            'short header': (good[:10], 'truncated header'),
        }
        wrong = bytearray(good)
        wrong[10] ^= 1  # first row bit
        cases['row'] = (wrong, 'unexpected PPNS header')
        wrong = bytearray(good)
        wrong[5] = 1  # bus
        cases['bus'] = (wrong, 'unexpected PPNS header')
        wrong = bytearray(good)
        wrong[4] = 1  # version
        cases['version'] = (wrong, 'unexpected PPNS header')
        wrong = bytearray(good)
        wrong[7] = 0x40  # status 0x49 -> 0x40 keeps length: still valid, so use bad status
        wrong[7] = 0x77
        cases['status'] = (wrong, 'status or payload')
        wrong = bytearray(good)
        wrong[16 + 5] = 0  # nonblank erased payload (page 0 is 0x49)
        cases['erased'] = (wrong, 'nonblank')
        for name, (data, message) in cases.items():
            with self.subTest(name), self.assertRaisesRegex(ValueError, message):
                run(bytes(data))

    def test_duplicate_or_swapped_coordinate(self):
        records = []
        stream = capture('mlc', 5, 2)
        for header in stream:
            records.append((header, next(stream)))
        records[1], records[2] = records[2], records[1]
        with self.assertRaisesRegex(ValueError, 'unexpected PPNS header'):
            run(b''.join(h + p for h, p in records))
        records[1], records[2] = records[2], records[1]
        records[1] = records[0]
        with self.assertRaisesRegex(ValueError, 'unexpected PPNS header'):
            run(b''.join(h + p for h, p in records))

    def test_wrong_view_and_range(self):
        with self.assertRaisesRegex(ValueError, 'unexpected PPNS header'):
            run(b''.join(capture('slc', 5, 2)), 'mlc')
        with self.assertRaisesRegex(ValueError, 'range'):
            run(b'', 'mlc', 1063, 2)


SCRIPT = Path(__file__).resolve().parents[1] / 'tools' / 'p105' / 'raw-backup.sh'


class TestScriptArguments(unittest.TestCase):
    """Argument validation happens before any ssh; PATH has no ssh to prove it."""

    def call(self, *args, password=True):
        env = {'PATH': '/nonexistent', 'HOME': '/nonexistent'}
        if password:
            env['P105_PASSWORD_FILE'] = '/dev/null'
        return subprocess.run(['/bin/bash', str(SCRIPT), *args], env=env, capture_output=True,
                              text=True)

    def test_rejections(self):
        cases = [
            (('-v', 'mlc'), 'TARGET_DIR is required'),
            (('-d', '/nonexistent/x', '-v', 'mlc;touch'), 'bad -v'),
            (('-d', '/nonexistent/x', '-v', '*'), 'bad -v'),
            (('-d', '/nonexistent/x', '-v', ''), 'bad -v'),
            (('-d', '/nonexistent/x', '-b', '0'), 'bad -b'),
            (('-d', '/nonexistent/x', '-r', '1063:2'), 'bad -r'),
            (('-d', '/nonexistent/x', '-r', '5:0'), 'bad -r'),
            (('-d', '/nonexistent/x', '-r', 'x'), 'bad -r'),
            (('-d', '/nonexistent/x', '-k', '/nonexistent/k.ko'), 'cannot read'),
        ]
        for args, message in cases:
            with self.subTest(args=args):
                result = self.call(*args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(message, result.stderr)

    def test_password_file_required(self):
        result = self.call('-d', '/nonexistent/x', password=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn('P105_PASSWORD_FILE', result.stderr)


if __name__ == '__main__':
    unittest.main()
