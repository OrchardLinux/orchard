#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Verify a complete 16 GB P105 VFL SLC capture and count statuses per lane."""
import argparse
from collections import Counter
import json
from pathlib import Path
import struct


HEADER = struct.Struct('<4sBBBBII')
RAW_SIZE = 16448
DATA_STATUS = (0x40, 0x42, 0x49)
NO_DATA_STATUS = (0x45, 0x61)


def verify(stream):
    groups = []
    for block in (1062, 1063):
        for lane in range(4):
            bus, cau = lane % 2, lane // 2
            counts = Counter()
            for page in range(128):
                location = f'block {block} lane {lane} page {page}'
                header = stream.read(HEADER.size)
                if len(header) != HEADER.size:
                    raise ValueError(f'{location}: missing or truncated header')
                magic, version, got_bus, got_cau, status, row, length = HEADER.unpack(header)
                expected_row = (1 << 23) | (cau << 19) | (block << 8) | page
                if (magic, version, got_bus, got_cau, row) != (b'PPNS', 2, bus, cau, expected_row):
                    raise ValueError(f'{location}: unexpected PPNS header or row')
                if not ((status in DATA_STATUS and length == RAW_SIZE)
                        or (status in NO_DATA_STATUS and length == 0)):
                    raise ValueError(f'{location}: unexpected status or payload length')
                raw = stream.read(length)
                if len(raw) != length:
                    raise ValueError(f'{location}: truncated page payload')
                if status == 0x49 and raw != b'\xff' * RAW_SIZE:
                    raise ValueError(f'{location}: nonblank erased payload')
                counts[f'0x{status:02x}'] += 1
            groups.append({'block': block, 'lane': lane, 'bus': bus, 'cau': cau,
                           'status_counts': dict(counts)})
    if stream.read(1):
        raise ValueError('trailing bytes after the last VFL row')
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    args = parser.parse_args()
    try:
        with args.capture.open('rb') as stream:
            groups = verify(stream)
    except (OSError, ValueError) as error:
        parser.exit(1, f'Invalid VFL capture: {error}\n')
    print(json.dumps(groups, indent=2))


if __name__ == '__main__':
    main()
