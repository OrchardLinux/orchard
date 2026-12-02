#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Verify a 16 GB P105 whole-view PPNS v2 chunk (p105_capture all=1) and histogram statuses.

A non-data status (retired 0x45, SLC no-data 0x61, uncorrectable, ...) is a
header-only record; it is listed per block under 'non_data' as [lane, page].
Stream order: block ascending, then lane (index = cau * 2 + bus), then page ascending.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import sys

HEADER = struct.Struct('<4sBBBBII')
RAW_SIZE = 16448
DATA_STATUS = (0x40, 0x42, 0x49)
BLOCKS, LANES = 1064, 4
PAGES = {'mlc': 256, 'slc': 128}


def verify(stream, view, first, count):
    """Check every coordinate of blocks [first, first + count) once, in order."""
    if view not in PAGES:
        raise ValueError(f'unknown view {view!r}')
    if first < 0 or count < 1 or first + count > BLOCKS:
        raise ValueError('block range outside the 1064-block package')
    pages = PAGES[view]
    selector = (1 << 23) if view == 'slc' else 0
    total = Counter()
    per_block = []
    for block in range(first, first + count):
        counts = Counter()
        non_data = {}
        for lane in range(LANES):
            bus, cau = lane % 2, lane // 2
            for page in range(pages):
                where = f'{view} block {block} lane {lane} page {page}'
                header = stream.read(HEADER.size)
                if len(header) != HEADER.size:
                    raise ValueError(f'{where}: missing or truncated header')
                magic, version, got_bus, got_cau, status, row, length = HEADER.unpack(header)
                want = selector | (cau << 19) | (block << 8) | page
                if (magic, version, got_bus, got_cau, row) != (b'PPNS', 2, bus, cau, want):
                    raise ValueError(f'{where}: unexpected PPNS header or row')
                # Any status that is not a data status is a header-only record.
                if status in DATA_STATUS:
                    if length != RAW_SIZE:
                        raise ValueError(f'{where}: unexpected status or payload length')
                elif status == 0 or length != 0:
                    raise ValueError(f'{where}: unexpected status or payload length')
                raw = stream.read(length)
                if len(raw) != length:
                    raise ValueError(f'{where}: truncated page payload')
                if status == 0x49 and raw != b'\xff' * RAW_SIZE:
                    raise ValueError(f'{where}: nonblank erased payload')
                counts[f'0x{status:02x}'] += 1
                if status not in DATA_STATUS:
                    non_data.setdefault(f'0x{status:02x}', []).append([lane, page])
        total.update(counts)
        per_block.append({'block': block, 'status_counts': dict(counts),
                          'non_data': non_data})
    if stream.read(1):
        raise ValueError('trailing bytes after the last record')
    return {'view': view, 'first': first, 'count': count,
            'records': count * LANES * pages,
            'status_counts': dict(total), 'blocks': per_block}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--view', choices=sorted(PAGES), required=True)
    parser.add_argument('--first', type=int, required=True)
    parser.add_argument('--count', type=int, required=True)
    parser.add_argument('--summary-only', action='store_true')
    args = parser.parse_args()
    try:
        with args.capture.open('rb') as stream:
            result = verify(stream, args.view, args.first, args.count)
    except (OSError, ValueError) as error:
        print(f'Invalid raw capture: {error}', file=sys.stderr)
        return 1
    if args.summary_only:
        # Keep a per-block count of every non-data status, drop the coordinates.
        result['non_data_by_block'] = {
            str(b['block']): {k: len(v) for k, v in b['non_data'].items()}
            for b in result['blocks'] if b['non_data']}
        del result['blocks']
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
