#!/usr/bin/env python3
"""SEP KeyStore IPC ('sks ', SEP endpoint 0x12) wire-format builder/parser for T7000. Stdlib only.

Builds request bodies and images, mailbox words and sep-a9 `rawx` frames, and
parses replies. Never opens a device: operates purely on bytes.

  python3 sksmsg.py            self-test
  python3 sksmsg.py plan       ordered messages for a Linux-only, empty-passcode system bag
"""
import hashlib, struct, sys, time

EP_SKS = 0x12
HDR = 0x50                          # header length; the image starts with this as a u32
CLIENT = 0x4c494e5558534b53         # fixed u64 client tag ('LINUXSKS')

# selector -> (name, wire struct version)
CREATE, COPY, LOAD, CHANGE_LOCK, UNLOAD, COPY_UUID = 1, 2, 3, 4, 5, 6
SET_SYSTEM, GET_SYSTEM, DEVICE_STATE_TRANSITION, GET_DEVICE_STATE = 0x0d, 0x0e, 0x18, 0x19
GET_CONFIG, SET_ENV, GET_CAPS = 0x23, 0x2a, 0x4d
NAMES = {CREATE: 'create_keybag', COPY: 'copy_keybag', LOAD: 'load_keybag', CHANGE_LOCK: 'change_lock_state',
         UNLOAD: 'unload_keybag', COPY_UUID: 'copy_keybag_uuid', SET_SYSTEM: 'set_system',
         GET_SYSTEM: 'get_system', DEVICE_STATE_TRANSITION: 'device_state_transition',
         GET_DEVICE_STATE: 'get_device_state', GET_CONFIG: 'get_configuration', SET_ENV: 'set_env',
         GET_CAPS: 'get_capabilities'}

# SEP status (s8 in the reply word) -> IOReturn code
IORETURN = {-37: 0xe007c025, -36: 0xe007c024, -35: 0xe007c023, -34: 0xe007c022, -33: 0xe007c021, -32: 0xe007c01a,
            -31: 0xe007c01f, -30: 0xe007c01e, -29: 0xe00002c1, -28: 0xe00002db, -27: 0xe00002d5, -26: 0xe00002ca,
            -25: 0xe007c019, -24: 0xe007c018, -23: 0xe007c017, -22: 0xe007c016, -21: 0xe007c015, -20: 0xe007c014,
            -19: 0xe007c013, -18: 0xe00002d6, -17: 0xe00002bd, -16: 0xe007c010, -15: 0xe007c00f, -14: 0xe00002d8,
            -13: 0xe007c00d, -12: 0xe00002e6, -11: 0xe00002c2, -10: 0xe007c00a, -9: 0xe007c009, -8: 0xe007c008,
            -7: 0xe007c007, -6: 0xe007c006, -5: 0xe00002ce, -4: 0xe007c00e, -3: 0xe00002f0, -2: 0xe00002e2,
            -1: 0xe00002bc, 0: 0}
IONAME = {0xe00002bc: 'kIOReturnError', 0xe00002c1: 'kIOReturnNotPrivileged', 0xe00002c2: 'kIOReturnBadArgument',
          0xe00002ca: 'kIOReturnIOError', 0xe00002ce: 'kIOReturnStillOpen/Locked', 0xe00002d5: 'kIOReturnBusy',
          0xe00002d6: 'kIOReturnTimeout', 0xe00002d8: 'kIOReturnNotReady', 0xe00002bd: 'kIOReturnNoMemory',
          0xe00002db: 'kIOReturnNoSpace', 0xe00002e2: 'kIOReturnNotPermitted', 0xe00002e6: 'kIOReturnUnsupportedMode',
          0xe00002f0: 'kIOReturnNotFound', 0: 'ok'}


def status_text(s):
    r = IORETURN.get(s)
    return '%d (%s%s)' % (s, '0x%08x' % r if r is not None else 'unknown', ' ' + IONAME[r] if r in IONAME else '')


# --- body primitives (u32, u64, blob = u32 length + bytes padded to 4) ---
def u32(v): return struct.pack('<I', v & 0xffffffff)
def u64(v): return struct.pack('<Q', v & 0xffffffffffffffff)
def blob(b=b''): return u32(len(b)) + bytes(b) + bytes(-len(b) % 4)


def digest(hdr, body):
    """SHA-256 over header[0x10:end] + body, first 16 bytes; end = 0x48 for version 1, 0x50 for version 2."""
    ver, = struct.unpack_from('<I', hdr, 0x10)
    if ver not in (1, 2):
        raise ValueError('IPC header version %d' % ver)
    return hashlib.sha256(bytes(hdr[0x10:0x48 if ver == 1 else 0x50]) + bytes(body)).digest()[:16]


def image(body, version=2, ts_us=None):
    """Full request image at offset 0 of the AP->SEP buffer."""
    if ts_us is None:
        ts_us = time.clock_gettime_ns(getattr(time, 'CLOCK_BOOTTIME', time.CLOCK_MONOTONIC)) // 1000
    h = bytearray(HDR)
    struct.pack_into('<IQ', h, 0x10, version, ts_us)    # then flags 0, u64 0x20 = 0, process fields 0, 0x48 = 0
    h[:16] = digest(h, body)
    return u32(HDR) + bytes(h) + bytes(body)


# --- request bodies ---
def get_capabilities(): return GET_CAPS, u32(0) + u64(1) + blob()

def set_env(mode=0, reason=0):
    """0x40c-byte environment struct {1, mode, reason, zeros}; reason 0 at endpoint init."""
    return SET_ENV, u32(0) + u64(1) + blob(struct.pack('<III', 1, mode, reason) + bytes(0x400))

BAG_SYSTEM = 0x400000   # single-user system keybag type (xART-anchored)
BAG_USER = 0            # multi-user session keybag type (without xART bit)

def create(secret=b'', bag_type=BAG_SYSTEM, arg=-1, client=CLIENT, second=b''):
    """Struct version 1; default arg -1 and empty second blob (empty secret = no passcode)."""
    return CREATE, u32(1) + u64(client) + u32(bag_type) + u32(arg) + blob(secret) + blob(second)

def copy_keybag(handle, client=CLIENT): return COPY, u32(0) + u64(client) + u32(handle)
def load_keybag(wrapped, client=CLIENT): return LOAD, u32(0) + u64(client) + blob(wrapped)
def unload_keybag(handle, client=CLIENT): return UNLOAD, u32(0) + u64(client) + u32(handle)
def copy_uuid(handle, client=CLIENT): return COPY_UUID, u32(0) + u64(client) + u32(handle)

def set_system(handle, special, secret=b'', client=CLIENT):
    """Make loaded bag `handle` (>= 1) the special bag `special` (0, or -uid for uid > 2)."""
    if handle < 1:
        raise ValueError('set_system takes a loaded bag handle >= 1')
    if not (special == 0 or special < -2):
        raise ValueError('special handle must be 0 or -uid with uid > 2')
    return SET_SYSTEM, u32(0) + u64(client) + u32(handle) + u32(special) + blob(secret)

def change_lock_state(handle, state, secret=b'', client=CLIENT):
    """state 0 = unlock with secret, 1 = lock, -1 = query."""
    return CHANGE_LOCK, u32(0) + u64(client) + u32(handle) + u32(state) + blob(secret)

def device_state_transition(handle, state, secret=b'', flags=0, client=CLIENT):
    """What aks_unlock_device uses: state 0 = unlock, 1 = lock."""
    return DEVICE_STATE_TRANSITION, u32(0) + u64(client) + u32(handle) + u32(state) + u64(flags) + blob(secret)

def get_device_state(handle, arg=0, client=CLIENT): return GET_DEVICE_STATE, u32(0) + u64(client) + u32(handle) + u32(arg)
def get_configuration(handle, client=CLIENT): return GET_CONFIG, u32(0) + u64(client) + u32(handle)


# --- mailbox word and rawx frames ---
def request_word(sel, seq, length):
    """byte0 endpoint, byte1 selector & 0x7f, byte2 sequence, byte3 0, u16 0, u16 image length."""
    return struct.unpack('<Q', struct.pack('<BBBBHH', EP_SKS, sel & 0x7f, seq & 0xff, 0, 0, length))[0]

def parse_word(w):
    ep, tag, seq, st, flags, ln = struct.unpack('<BBBbHH', struct.pack('<Q', w))
    return {'ep': ep, 'reply': bool(tag & 0x80), 'selector': tag & 0x7f, 'seq': seq, 'status': st,
            'flags': flags, 'length': ln}

def rawx_frame(sel, img):
    """Bytes to write() to the driver's debugfs rawx file: u8 ep, u8 tag, u16 0, image."""
    return struct.pack('<BBH', EP_SKS, sel, 0) + img

def parse_rawx(raw):
    """read() of rawx: u64 reply word, s32 errno, u32 length, bytes."""
    if len(raw) < 16:
        raise Short('rawx reply shorter than 16 bytes (%d)' % len(raw))
    w, ret, n = struct.unpack_from('<QiI', raw)
    if 16 + n > len(raw):
        raise Short('rawx payload truncated (%d > %d)' % (n, len(raw) - 16))
    return w, ret, bytes(raw[16:16 + n])


# --- replies ---
class Short(ValueError): pass

class Rd:
    def __init__(s, b): s.b, s.o = b, 0
    def take(s, n):
        if s.o + n > len(s.b): raise Short('reply body ends at %d, wanted %d' % (len(s.b), s.o + n))
        r = s.b[s.o:s.o + n]; s.o += n; return r
    def u32(s): return struct.unpack('<I', s.take(4))[0]
    def i32(s): return struct.unpack('<i', s.take(4))[0]
    def u64(s): return struct.unpack('<Q', s.take(8))[0]
    def blob(s):
        n = s.u32(); r = s.take(n); s.take(-n % 4); return r

def open_image(img):
    """Validate a reply image header and SHA-256 digest; return (header dict, body)."""
    if len(img) < 4: raise Short('no image')
    n, = struct.unpack_from('<I', img)
    if n < 0x48 or n > HDR:
        raise Short('invalid header length %d' % n)
    end = 4 + (n + 3 & ~3)
    if len(img) < end: raise Short('header length %d, image %d' % (n, len(img)))
    h = bytearray(HDR); h[:n] = img[4:4 + n]
    ver, ts, flags, x20 = struct.unpack_from('<IQIQ', h, 0x10)
    body = img[end:]
    info = {'version': ver, 'ts': ts, 'flags': flags, 'x20': x20, 'state': None}
    info['digest_ok'] = None if flags & 1 else ver in (1, 2) and digest(h, body) == bytes(h[:16])
    r = Rd(body)
    if ver >= 2 and flags & 2:                      # version 2 may carry a DER side blob before the body
        info['state'] = r.blob(); body = body[r.o:]
    return info, body

REPLY = {  # struct versions: create 1, all others 0
    CREATE: (('version', 'u32'), ('handle', 'i32')),
    COPY: (('version', 'u32'), ('keybag', 'blob')),
    LOAD: (('version', 'u32'), ('handle', 'i32')),
    CHANGE_LOCK: (('version', 'u32'), ('lock_state', 'u32'), ('value', 'u64')),
    UNLOAD: (('version', 'u32'),),
    COPY_UUID: (('version', 'u32'), ('uuid', 'blob')),
    SET_SYSTEM: (('version', 'u32'),),
    GET_SYSTEM: (('version', 'u32'), ('handle', 'i32')),
    DEVICE_STATE_TRANSITION: (('version', 'u32'), ('assert_flags', 'u64'), ('deadline', 'u64')),
    GET_DEVICE_STATE: (('version', 'u32'), ('state', 'blob')),
    GET_CONFIG: (('version', 'u32'), ('config', 'blob')),
    SET_ENV: (('version', 'u32'),),
    GET_CAPS: (('version', 'u32'), ('word', 'u64'), ('extra', 'blob')),
}

def parse_reply(sel, word, img):
    """(status, header, fields). A refused request normally has a status and no body."""
    w = parse_word(word)
    if w['ep'] != EP_SKS or not w['reply'] or w['selector'] != sel:
        raise ValueError('not an SKS reply to selector %#x: %016x' % (sel, word))
    if w['length'] == 0:
        if w['status'] == 0:
            raise Short('status 0 reply for selector %#x has empty image' % sel)
        return w['status'], None, {}
    if len(img) < w['length']:
        raise Short('reply image truncated (%d < %d)' % (len(img), w['length']))
    info, body = open_image(img[:w['length']])
    info['ep'] = w['ep']
    r = Rd(body); out = {}
    if w['status'] == 0:
        for name, kind in REPLY[sel]: out[name] = getattr(r, kind)()
        out['_left'] = len(body) - r.o
    return w['status'], info, out

LOCK_BITS = {0: 'locked', 1: 'no passcode', 2: 'unlocked since boot', 22: 'xART-anchored'}

def lock_state_text(v):
    """Decode lock-state bitmask (bit 0 = locked, bit 1 = no passcode, bit 2 = unlocked since boot, bit 22 = xART-anchored)."""
    return ', '.join(LOCK_BITS.get(i, 'bit %d' % i) for i in range(32) if v >> i & 1) or 'none'

def bag_is_anchored(wrapped):
    """A copied bag of exactly 4 or 32 bytes is an xART locator rather than a full keybag."""
    return len(wrapped) in (4, 32)

def der_items(b):
    i = 0
    while i < len(b):
        t, n = b[i], b[i + 1]; i += 2
        if n & 0x80:
            k = n & 0x7f; n = int.from_bytes(b[i:i + k], 'big'); i += k
        yield t, b[i:i + n]; i += n

def parse_device_state(b):
    """DER SET of SEQUENCE{UTF8String key, INTEGER}; keys ss, sls, sb, sfa, sgs, sas, sgpe, srcd, sr."""
    out = {}
    for t, v in der_items(b):
        for t2, v2 in (der_items(v) if t in (0x30, 0x31) else ()):
            if t2 == 0x30:
                k, x = list(der_items(v2))[:2]
                out[k[1].decode('utf-8', 'replace')] = int.from_bytes(x[1], 'big', signed=True) if x[0] == 2 else bytes(x[1])
    return out


# --- ordered messages ---
def plan(handle=1, bag_type=BAG_SYSTEM):
    """(label, (selector, body), header version, expected) for a new, empty-passcode bag at special handle 0.
    `handle` stands for the value that create returned. Send one at a time; stop at the first surprise."""
    return [
        ('get_capabilities', get_capabilities(), 1, 'status 0, word >= 1; header version for the rest = min(word, 2)'),
        ('set_env', set_env(), 2, 'status 0, version only. iOS panics on -10'),
        ('change_lock_state(0, query)', change_lock_state(0, -1), 2, 'query only: -3 = no system bag yet. Status 0 = stop, one exists'),
        ('create_keybag', create(bag_type=bag_type), 2, 'status 0, handle >= 1. FIRST STEP THAT MAY SAVE THE ART. Never retry'),
        ('copy_keybag(h)', copy_keybag(handle), 2, 'status 0, wrapped bag; 4 or 32 bytes = only a locator. Keep it private'),
        ('set_system(h, 0)', set_system(handle, 0), 2, 'status 0, version only. -2 on A9 = anti-replay store did not answer'),
        ('change_lock_state(0, query)', change_lock_state(0, -1), 2, 'status 0; bit 1 = no passcode, bit 0 clear = unlocked'),
        ('device_state_transition(0, unlock)', device_state_transition(0, 0), 2, 'only if still locked. status 0, two u64'),
        ('get_device_state(0)', get_device_state(0), 2, 'status 0, DER set'),
        ('unload_keybag(h)', unload_keybag(handle), 2, 'status 0; iOS drops its own reference after set_system'),
    ]


GOLDEN = [   # (name, header version, expected serialized image hex or SHA-256 when long); uptime 0x1122334455
    ('get_capabilities', 1, '50000000a567013d83194807ead358bae0a1db9c0100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000010000000000000000000000'),
    ('set_env', 1, '383231761e9f9f27ccbde101b817f5b0f38b7cdcf4e4cbf9445436d3b7052ad0'),
    ('create empty', 1, '50000000884c89afef4b54191a825281434fb0320100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001000000534b5358554e494c00004000ffffffff0000000000000000'),
    ('create pw', 1, '500000000554fc440af4911e4f47e4ceae4399220100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001000000534b5358554e494c00000000ffffffff07000000303132333435360000000000'),
    ('copy', 1, '500000002c8a3cdc634d6d1880b0b1e4ecb867820100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c05000000'),
    ('load', 1, '063ac540eb0a6921c726035bc596164c32e8718aefed5b7c02836b45c225b37e'),
    ('unload', 1, '500000002c8a3cdc634d6d1880b0b1e4ecb867820100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c05000000'),
    ('uuid', 1, '50000000d34d65607e2bd5eb78091abe7369f55c0100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c00000000'),
    ('set_system 0', 1, '50000000f7f80b628b98f385b26508bfabed3c5a0100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c050000000000000000000000'),
    ('set_system -501', 1, '50000000244301d6da4a7f56b7025284160b90730100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c050000000bfeffff070000003031323334353600'),
    ('unlock handle', 1, '50000000eb2771dedec15f42b7d9d5b82fbce56e0100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c0500000000000000070000003031323334353600'),
    ('query lock', 1, '5000000055fb956130b89501eb1c91e0bbf8b8c20100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c00000000ffffffff00000000'),
    ('device unlock', 1, '50000000a72f27ae2f0ab78810ca6e757fc0f05d0100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c0000000000000000000000000000000000000000'),
    ('device lock', 1, '50000000e60fc364a32dfb4e8f5cc64ed9e28a200100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c00000000010000000200000000000000070000003031323334353600'),
    ('device state', 1, '50000000189187c7e8a9aec928b88a5f058dc0750100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c0000000001000000'),
    ('get config', 1, '50000000d34d65607e2bd5eb78091abe7369f55c0100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c00000000'),
    ('get_capabilities', 2, '500000001c778890471c34ab6233aca04b49e6fe0200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000010000000000000000000000'),
    ('set_env', 2, '4f7707c7e5603d8b5a741a95b58e1f96733b6c10742c0462ae0e2b22aa54aefc'),
    ('create empty', 2, '5000000090fff4032b147bae9b0aab45d625f2c20200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001000000534b5358554e494c00004000ffffffff0000000000000000'),
    ('create pw', 2, '500000003b035b66b6f0ae9e8d52d067fe2a024d0200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001000000534b5358554e494c00000000ffffffff07000000303132333435360000000000'),
    ('copy', 2, '500000000056999fe567925cd1aa5ae64a8f75de0200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c05000000'),
    ('load', 2, '608df9359636699d200efa2460a7a38197ab99c76e0356336a59630747dbe0ec'),
    ('unload', 2, '500000000056999fe567925cd1aa5ae64a8f75de0200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c05000000'),
    ('uuid', 2, '5000000001489d72e0fdb89e0f9da5a88d5a84a60200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c00000000'),
    ('set_system 0', 2, '50000000547db2eddd34f4771cdb6e5b34c3890a0200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c050000000000000000000000'),
    ('set_system -501', 2, '500000003cc10f5c5b30476587274c895ffd1ee30200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c050000000bfeffff070000003031323334353600'),
    ('unlock handle', 2, '500000005877b51b6f371fb9100d6dc7d489f8100200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c0500000000000000070000003031323334353600'),
    ('query lock', 2, '50000000fe297393acecefe310402ea4a20b1d630200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c00000000ffffffff00000000'),
    ('device unlock', 2, '5000000020efbd064e4976624f34ed96f25aa4150200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c0000000000000000000000000000000000000000'),
    ('device lock', 2, '500000003b174042e6570206a6c6a1a66339334e0200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c00000000010000000200000000000000070000003031323334353600'),
    ('device state', 2, '50000000b64de31159ba83061485dfb036b0c19f0200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c0000000001000000'),
    ('get config', 2, '5000000001489d72e0fdb89e0f9da5a88d5a84a60200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c00000000'),
]

def golden_requests():
    pw, w = b'0123456', bytes(range(37))
    return {'get_capabilities': get_capabilities(), 'set_env': set_env(), 'create empty': create(),
            'create pw': create(pw, BAG_USER), 'copy': copy_keybag(5), 'load': load_keybag(w), 'unload': unload_keybag(5),
            'uuid': copy_uuid(0), 'set_system 0': set_system(5, 0), 'set_system -501': set_system(5, -501, pw),
            'unlock handle': change_lock_state(5, 0, pw), 'query lock': change_lock_state(0, -1),
            'device unlock': device_state_transition(0, 0), 'device lock': device_state_transition(0, 1, pw, 2),
            'device state': get_device_state(0, 1), 'get config': get_configuration(0)}

def self_test():
    req = golden_requests(); n = 0
    for name, ver, want in GOLDEN:
        img = image(req[name][1], ver, 0x1122334455)
        assert want in (img.hex(), hashlib.sha256(img).hexdigest()), 'golden %s v%d' % (name, ver)
        info, body = open_image(img)
        assert info['digest_ok'] and body == req[name][1], name
        n += 1
    assert n == 32
    w = request_word(CREATE, 7, 112)
    assert w == 0x0070000000070112 and parse_word(w | 0x8000)['reply']
    # replies: create, refusal without a body, side blob before the body, broken digest, short body, wrong ep, empty ok
    def reply(sel, body, st=0, ver=2, flags=0, ep=EP_SKS):
        h = bytearray(HDR); struct.pack_into('<IQI', h, 0x10, ver, 1, flags); h[:16] = digest(h, body)
        img = u32(HDR) + bytes(h) + body
        return struct.unpack('<Q', struct.pack('<BBBbHH', ep, sel | 0x80, 7, st, 0, len(img)))[0], img
    st, info, f = parse_reply(CREATE, *reply(CREATE, u32(1) + u32(3)))
    assert (st, f['handle'], f['_left'], info['digest_ok'], info['ep']) == (0, 3, 0, True, EP_SKS)
    st, info, f = parse_reply(SET_SYSTEM, 0x00000000fe078d12, b'')
    assert (st, info, f) == (-2, None, {}) and 'NotPermitted' in status_text(st)
    # status-0 reply with empty image must be rejected
    try: parse_reply(SET_SYSTEM, 0x0000000000078d12, b''); raise AssertionError('empty ok reply accepted')
    except Short: pass
    # wrong endpoint reply must be rejected
    try: parse_reply(CREATE, *reply(CREATE, u32(1) + u32(3), ep=0x08)); raise AssertionError('wrong ep accepted')
    except ValueError: pass
    # truncated rawx payload must be rejected
    try: parse_rawx(struct.pack('<QiI', w, 0, 10) + b'abcd'); raise AssertionError('short rawx accepted')
    except Short: pass
    der = bytes.fromhex('311430070c027373020102' + '30090c04736770650201ff')
    st, info, f = parse_reply(GET_DEVICE_STATE, *reply(GET_DEVICE_STATE, blob(der) + u32(0) + blob(der), flags=2))
    assert parse_device_state(f['state']) == {'ss': 2, 'sgpe': -1} and info['state'] == der and f['_left'] == 0
    w, img = reply(COPY, u32(0) + blob(b'abcd')); bad = img[:-1] + b'!'
    assert parse_reply(COPY, w, img)[2]['keybag'] == b'abcd' and bag_is_anchored(b'abcd')
    assert parse_reply(COPY, w, bad)[1]['digest_ok'] is False
    try: parse_reply(CREATE, *reply(CREATE, u32(1))); raise AssertionError('short reply accepted')
    except Short: pass
    fr = rawx_frame(*[CREATE, image(create()[1])]); assert fr[:4] == b'\x12\x01\0\0' and len(fr) == 116
    assert parse_rawx(struct.pack('<QiI', w, 0, 4) + b'abcd') == (w, 0, b'abcd')
    assert lock_state_text(0x400006) == 'no passcode, unlocked since boot, xART-anchored'
    print('sksmsg self-test: ok (%d golden images, replies, words, rawx frames)' % n)


if __name__ == '__main__':
    if sys.argv[1:] == ['plan']:
        for i, (label, (sel, body), ver, want) in enumerate(plan()):
            print('%2d. %-35s sel %#04x v%d image %4d bytes, word %016x\n    body %s\n    expect: %s' % (
                i, label, sel, ver, len(body) + 4 + HDR, request_word(sel, i + 1, len(body) + 4 + HDR),
                body.hex() if len(body) < 64 else body[:28].hex() + '... (%d bytes, rest zero)' % len(body), want))
    else:
        self_test()
