# SPDX-License-Identifier: GPL-2.0-only
"""Flattened device trees for the tests: a checked reader, a writer, and a zImage-shaped kernel.

Standard library only, so a CI step can use it as well.
"""
import struct

FDT_HEADER = struct.Struct('>10I')


def aligned(value, size=8):
    return (value + size - 1) & -size


def _cstring(data, offset, end):
    if not 0 <= offset < end:
        raise ValueError('FDT string offset exceeds its block')
    stop = data.find(b'\0', offset, end)
    if stop < 0:
        raise ValueError('Unterminated FDT string')
    try:
        return data[offset:stop].decode('ascii'), stop + 1
    except UnicodeDecodeError as error:
        raise ValueError('FDT names must be ASCII') from error


def read_fdt(data):
    """Return a checked tree and reservation list, preserving every property."""
    if len(data) < FDT_HEADER.size:
        raise ValueError('Truncated FDT header')
    magic, total, tree_at, strings_at, reserve_at, version, last, cpu, strings_size, tree_size = FDT_HEADER.unpack_from(data)
    if magic != 0xd00dfeed or total != len(data) or version < 17 or last > 17:
        raise ValueError('Unsupported FDT header')
    if (tree_at % 4 or reserve_at % 8 or
            tree_size <= 0 or any(start < 40 or size < 0 or start + size > total
                for start, size in ((tree_at, tree_size), (strings_at, strings_size))) or
            not 40 <= reserve_at <= total - 16):
        raise ValueError('Invalid FDT block bounds')
    intervals = [(tree_at, tree_at + tree_size), (strings_at, strings_at + strings_size)]
    if max(intervals[0][0], intervals[1][0]) < min(intervals[0][1], intervals[1][1]):
        raise ValueError('FDT blocks overlap')
    reservations, at = [], reserve_at
    while True:
        if at + 16 > total or any(max(at, start) < min(at + 16, end) for start, end in intervals):
            raise ValueError('FDT reservation map is truncated or overlaps another block')
        address, length = struct.unpack_from('>QQ', data, at)
        at += 16
        if address == length == 0:
            break
        if not length or address + length > 1 << 64:
            raise ValueError('Invalid FDT reservation')
        reservations.append((address, length))
    names = data[strings_at:strings_at + strings_size]
    at, end, stack, root, finished = tree_at, tree_at + tree_size, [], None, False
    while at < end:
        if at + 4 > end:
            raise ValueError('Truncated FDT token')
        token = struct.unpack_from('>I', data, at)[0]
        at += 4
        if token == 1:
            name, at = _cstring(data, at, end)
            at = aligned(at, 4)
            if at > end or len(stack) >= 128 or '/' in name:
                raise ValueError('Invalid FDT node')
            node = {'name': name, 'properties': {}, 'children': []}
            if stack:
                if not name or any(child['name'] == name for child in stack[-1]['children']):
                    raise ValueError('Duplicate or empty FDT child node')
                stack[-1]['children'].append(node)
            elif root is not None or name:
                raise ValueError('Expected exactly one unnamed FDT root')
            else:
                root = node
            stack.append(node)
        elif token == 2:
            if not stack:
                raise ValueError('Unbalanced FDT end-node')
            stack.pop()
        elif token == 3:
            if not stack or at + 8 > end or stack[-1]['children']:
                raise ValueError('Invalid FDT property position')
            length, name_at = struct.unpack_from('>II', data, at)
            at += 8
            name, _ = _cstring(names, name_at, len(names))
            if not name or name in stack[-1]['properties'] or at + length > end:
                raise ValueError('Invalid or repeated FDT property')
            stack[-1]['properties'][name] = data[at:at + length]
            at = aligned(at + length, 4)
        elif token == 4:
            continue
        elif token == 9:
            if stack or root is None or at != end:
                raise ValueError('FDT ends before its nodes or has trailing tokens')
            finished = True
            break
        else:
            raise ValueError('Unknown FDT token')
    if not finished:
        raise ValueError('FDT lacks its end token')
    return root, reservations, cpu


def check_compatible(data, expected):
    """That the DTB's root compatible list names one of EXPECTED."""
    tree, _, _ = read_fdt(data)
    value = tree['properties'].get('compatible', b'')
    if not value or not value.endswith(b'\0'):
        raise ValueError('DTB has no complete compatible list')
    try:
        observed = set(value[:-1].decode('ascii').split('\0'))
    except UnicodeDecodeError as error:
        raise ValueError('DTB compatible is invalid') from error
    if not observed.intersection(expected):
        raise ValueError('DTB compatible differs from the selected board')


def write_fdt(root, reservations=(), cpu=0):
    names, offsets, tree = bytearray(), {}, bytearray()
    def integer(value):
        tree.extend(struct.pack('>I', value))
    def node(item):
        integer(1)
        tree.extend(item['name'].encode('ascii') + b'\0')
        tree.extend(b'\0' * (-len(tree) % 4))
        for name, value in item['properties'].items():
            if name not in offsets:
                offsets[name] = len(names)
                names.extend(name.encode('ascii') + b'\0')
            integer(3)
            tree.extend(struct.pack('>II', len(value), offsets[name]))
            tree.extend(value)
            tree.extend(b'\0' * (-len(tree) % 4))
        for child in item['children']:
            node(child)
        integer(2)
    node(root)
    integer(9)
    # A valid tree may have no properties; retain a one-byte strings block.
    if not names:
        names.append(0)
    reserve = b''.join(struct.pack('>QQ', *row) for row in reservations) + b'\0' * 16
    tree_at = 40 + len(reserve)
    strings_at = tree_at + len(tree)
    return (FDT_HEADER.pack(0xd00dfeed, strings_at + len(names), tree_at, strings_at,
                            40, 17, 16, cpu, len(names), len(tree)) + reserve + tree + names)


def zimage():
    """A small ARM zImage: the header fields the readers of a 32-bit kernel check."""
    result = bytearray(256)
    struct.pack_into('<III', result, 0x24, 0x016f2818, 0, len(result))
    struct.pack_into('<III', result, 0x30, 0x04030201, 0x45454545, 0x60)
    struct.pack_into('<7I', result, 0x60, 6, 0x5a534c4b, 0xc0, 0x20000, 0x8000, 0x10000, 0)
    struct.pack_into('<I', result, 0xc0, 0x400000)
    return bytes(result)


def tree(cells=1):
    """A small root with /chosen and /memory, compatible "example,test"."""
    return {'name': '', 'properties': {'#address-cells': struct.pack('>I', cells),
                                       'compatible': b'example,test\0'},
            'children': [{'name': 'chosen', 'properties': {'bootargs': b'old\0', 'stdout-path': b'serial0\0'},
                          'children': []},
                         {'name': 'memory@80000000', 'properties': {'device_type': b'memory\0',
                                                                  'reg': b'\x80\0\0\0\x20\0\0\0'},
                          'children': []}]}
