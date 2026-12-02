import io
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools' / 'p105'))
import verify_vfl


def capture():
    samples = {
        0: (0x40, b'\x00' * 16448),
        1: (0x42, b'\x42' * 16448),
        2: (0x49, b'\xff' * 16448),
        3: (0x61, b''),
    }
    # Inclusive SLC row ranges for CAUs 0 and 1; the bus is in the header.
    banks = (
        ((0x842600, 0x84267f), (0x8c2600, 0x8c267f)),  # Block 1062
        ((0x842700, 0x84277f), (0x8c2700, 0x8c277f)),  # Block 1063
    )
    for rows_by_cau in banks:
        for bus, cau in ((0, 0), (1, 0), (0, 1), (1, 1)):
            first_row, last_row = rows_by_cau[cau]
            for page, row in enumerate(range(first_row, last_row + 1)):
                status, payload = samples.get(page, (0x45, b''))
                yield struct.pack('<4sBBBBII', b'PPNS', 2, bus, cau, status, row, len(payload))
                yield payload


class TestVflCapture(unittest.TestCase):
    def test_complete_mixed_status_capture(self):
        groups = verify_vfl.verify(io.BytesIO(b''.join(capture())))
        self.assertEqual(len(groups), 8)
        self.assertEqual(groups[-1], {
            'block': 1063, 'lane': 3, 'bus': 1, 'cau': 1,
            'status_counts': {'0x40': 1, '0x42': 1, '0x49': 1, '0x61': 1, '0x45': 124},
        })

    def test_wrong_view(self):
        stream = bytearray(b''.join(capture()))
        stream[10] &= 0x7f  # Clear row bit 23 in the first header.
        with self.assertRaisesRegex(ValueError, 'unexpected PPNS header or row'):
            verify_vfl.verify(io.BytesIO(stream))

    def test_truncated_and_extra_records(self):
        stream = b''.join(capture())
        for invalid, message in ((stream[:16], 'truncated page payload'),
                                 (stream[:-1], 'truncated header'),
                                 (stream + b'x', 'trailing bytes')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                verify_vfl.verify(io.BytesIO(invalid))
