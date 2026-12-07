"""Validate an Apple device tree and extract its unique chosen ECID."""
import struct


def validate_optional(blob):
    """Validate an ADT and return its chosen ECID, or None when it is absent."""
    if not 8 <= len(blob) <= 16 * 1024 * 1024:
        raise ValueError('ADT length outside expected bounds')
    position = 0
    budget = 100000
    chosen_nodes = 0
    device_ids = []

    def node(depth, parent=()):
        nonlocal position, budget, chosen_nodes
        budget -= 1
        if budget < 0 or depth > 64 or position + 8 > len(blob):
            raise ValueError('ADT node bounds')
        props, children = struct.unpack_from('<II', blob, position)
        position += 8
        if props > 4096 or children > 4096:
            raise ValueError('ADT node count')
        name = None
        saw_name = False
        unique_chip_id = None
        saw_unique_chip_id = False
        for _ in range(props):
            if position + 36 > len(blob):
                raise ValueError('ADT property header')
            label = blob[position:position + 32].split(b'\0', 1)[0]
            size = struct.unpack_from('<I', blob, position + 32)[0] & 0xffffff
            position += 36
            if position + ((size + 3) & ~3) > len(blob):
                raise ValueError('ADT property size')
            if label == b'name':
                if saw_name:
                    raise ValueError('Duplicate ADT node name')
                saw_name = True
                name = blob[position:position + size].split(b'\0', 1)[0]
            elif label == b'unique-chip-id':
                if saw_unique_chip_id:
                    raise ValueError('Duplicate chosen device identity')
                saw_unique_chip_id = True
                unique_chip_id = blob[position:position + size]
            position += (size + 3) & ~3
        if not saw_name or not name:
            raise ValueError('Missing ADT node name')
        path = parent + (name,)
        if path == (b'device-tree', b'chosen'):
            chosen_nodes += 1
            if saw_unique_chip_id:
                if len(unique_chip_id) != 8:
                    raise ValueError('Malformed chosen device identity')
                device_ids.append(int.from_bytes(unique_chip_id, 'little'))
        for _ in range(children):
            node(depth + 1, path)
        return name

    if node(0) != b'device-tree' or position != len(blob):
        raise ValueError('Unexpected ADT root')
    if chosen_nodes != 1 or len(device_ids) > 1 or (device_ids and not device_ids[0]):
        raise ValueError('Ambiguous device identity in ADT')
    return device_ids[0] if device_ids else None


def validate(blob):
    """Validate an ADT whose chosen node must carry a nonzero ECID."""
    ecid = validate_optional(blob)
    if ecid is None:
        raise ValueError('Missing chosen device identity')
    return ecid
