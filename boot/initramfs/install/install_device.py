#!/usr/bin/env python3
"""Orchard tethered install, run on the device's Linux recovery as root.

    install_device.py inspect
    install_device.py run PLAN.json < rootfs.tar.zst

The CLI copies this one file to the device for each install, so it uses the
standard library and the recovery's sfdisk, blkid, mke2fs, blockdev and
mount only. `inspect` is read-only. `run` installs top to bottom: it
re-checks the live partition table against the plan (made from an earlier
inspect, see install_layout.py), changes only the ranges the plan names,
and writes the boot entry last, with boot-entries (uploaded beside this
file; the script the installed system's kernel package runs too). It never
touches APFS or any partition the plan does not name. Every step reports one JSON line on stdout and in
/run/orchard/install.log; a run interrupted after its partition-table
write is rerun from a fresh inspect, which then sees the new partitions.

A plan with `account` also sets the system's one user account: the CLI
uploads /run/orchard/secrets.json (root-only, {"password", "pin"}) for the
run, and the script deletes it as soon as it has read it. The password
goes to the account through the system's own chpasswd. The 6-digit
lock-screen PIN is kept apart from it, as a SHA-512 crypt hash in
/etc/orchard/pin (`user:hash`). The PIN signs in at boot (greetd's PAM
service, `greetd`) and unlocks the screen (`omarchy-lock-password`, which
the desktop's lock uses). The lock runs PAM as the user, so the hash is
readable by the user's group and the pam_faillock tally lives in a
directory the user owns: 5 wrong PINs lock it for 5 minutes. The PIN never
unlocks sudo or SSH. Neither secret is ever written to the events or the
log.
"""
import gzip
import hashlib
import io
import json
import os
import re
from pathlib import Path, PurePosixPath
import stat
import struct
import subprocess
import sys
import tarfile
import time
import uuid

LOG = Path('/run/orchard/install.log')
TARGET = Path('/run/orchard/target')
XBOOTLDR = 'bc13c2ff-59e6-4262-a352-b275fd6f7172'
ROOT_ARM64 = 'b921b045-1df0-41c3-af44-4c6f280d3fae'
DEFAULT_DISK = '/dev/nvme0n1'
SECRETS = Path('/run/orchard/secrets.json')
# The recovery loads NVMe at boot and fences it read-only in the background
# (hardware's storage-fence), then leaves one of these markers.
STORAGE_FENCE = Path('/usr/libexec/orchard/storage-fence')
STORAGE_READY = Path('/run/orchard/storage-ready')
STORAGE_FAILED = Path('/run/orchard/storage-failed')
RECOVERY_IDENTITY = Path('/run/orchard/identity.json')
RECOVERY_BOOT_ID = Path('/proc/sys/kernel/random/boot_id')
RECOVERY_IDENTITY_OWNER = 0
P105_INSTALLED_EVIDENCE = 'p105-autonomous-v1'

ANNOUNCE_READY = r'''#!/bin/sh
# orchard: the system just installed is ready on its first start. Say so on the USB serial console,
# where the installer listens, for a minute; then never again.
rm -f /var/lib/orchard/announce-ready
id=$(cat /proc/sys/kernel/random/boot_id)
n=0
while [ $n -lt 12 ]; do
    timeout 2 sh -c 'printf "ORCHARD READY %s\r\n" "$1" > /dev/ttyGS0' sh "$id" 2>/dev/null
    sleep 5
    n=$((n + 1))
done
'''

P105_SESSION_READY = r'''#!/usr/bin/python3
"""Validate and announce one installed P105 session over its USB serial console."""
import base64
import errno
import hashlib
import json
import os
import re
import select
import socket
import stat
import sys
import time

READY_PATH = @READY_PATH@
SERIAL_PATH = '/dev/ttyGS0'
MAX_READY = 4096
MAX_READY_BASE64 = ((MAX_READY + 2) // 3) * 4
MAX_PROC = 65536
MAX_MOUNTINFO = 1 << 20
MAX_LINE = 16 << 10
SESSION_PREFIX = b'ORCHARD SESSION READY 2 '
MAX_PAYLOAD = ((MAX_LINE - len(SESSION_PREFIX)) // 4) * 3
MAX_BLOCK_ALIASES = 256
MAX_ALIAS_TARGET = 4096
MAX_WAYLAND_SOCKET = 108
CHOSEN = (
    ('orchard,m1n1-bls-entry', 'text', 512, None),
    ('orchard,m1n1-sftl-map-runs', 'decimal', 10, (1 << 32) - 1),
    ('orchard,m1n1-linux-bytes', 'decimal', 20, (1 << 64) - 1),
    ('orchard,m1n1-initrd-bytes', 'decimal', 20, (1 << 64) - 1),
    ('orchard,m1n1-devicetree-bytes', 'decimal', 20, (1 << 64) - 1),
    ('orchard,m1n1-bls-entry-path', 'bls-path', 512, None),
    ('orchard,m1n1-kernel-command-line', 'command-line', 1023, None),
)


class Invalid(Exception):
    pass


args = sys.argv[1:]
TEST = len(args) == 3 and args[0] == '--test'
if args and not TEST:
    raise SystemExit('usage: announce-ready [--test ROOT SERIAL]')
ROOT = os.path.abspath(args[1]) if TEST else ''
SERIAL = os.path.abspath(args[2]) if TEST else SERIAL_PATH


def host(path):
    return os.path.join(ROOT, path.lstrip('/')) if TEST else path


def signature(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_uid,
            info.st_gid, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def read_limited(path, limit):
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    fd = os.open(host(path), flags)
    try:
        before = os.fstat(fd)
        chunks = []
        size = 0
        while True:
            chunk = os.read(fd, min(65536, limit + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > limit:
                raise Invalid(f'{path} is too large')
        after = os.fstat(fd)
    finally:
        os.close(fd)
    if signature(before) != signature(after):
        raise Invalid(f'{path} changed while it was read')
    return b''.join(chunks), before


def read_limited_at(directory, name, path, limit):
    fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=directory)
    try:
        before = os.fstat(fd)
        chunks = []
        size = 0
        while True:
            chunk = os.read(fd, min(65536, limit + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > limit:
                raise Invalid(f'{path} is too large')
        after = os.fstat(fd)
    finally:
        os.close(fd)
    if signature(before) != signature(after):
        raise Invalid(f'{path} changed while it was read')
    return b''.join(chunks), before


def exact_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise Invalid('the ready record has a duplicate key')
        value[key] = item
    return value


def canonical_uuid(value):
    return isinstance(value, str) and re.fullmatch(
        r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', value) is not None


def ready_record():
    raw, info = read_limited(READY_PATH, MAX_READY)
    if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o644 or
            info.st_nlink != 1 or info.st_uid == 0 or not raw or len(raw) != info.st_size):
        raise Invalid('the ready record is not one owned 0644 regular file of a bounded size')
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=exact_object)
    except (UnicodeDecodeError, json.JSONDecodeError, Invalid) as error:
        raise Invalid(f'the ready record is invalid JSON: {error}') from error
    if type(value) is not dict or set(value) != {'boot_id', 'shell_pid', 'wayland_socket'}:
        raise Invalid('the ready record does not contain exactly boot_id, shell_pid and wayland_socket')
    if not canonical_uuid(value['boot_id']):
        raise Invalid('the ready record boot ID is invalid')
    if type(value['shell_pid']) is not int or value['shell_pid'] <= 1:
        raise Invalid('the ready record shell PID is invalid')
    socket_path = value['wayland_socket']
    if (not isinstance(socket_path, str) or not socket_path or
            len(socket_path.encode('utf-8')) > MAX_WAYLAND_SOCKET or
            any(ord(character) < 0x20 or ord(character) == 0x7f for character in socket_path)):
        raise Invalid('the ready record Wayland socket path is invalid')
    return raw, info, value


def one_line(path, limit):
    raw, _ = read_limited(path, limit)
    try:
        value = raw.decode('ascii')
    except UnicodeDecodeError as error:
        raise Invalid(f'{path} is not ASCII') from error
    if not value.endswith('\n') or '\n' in value[:-1] or '\r' in value:
        raise Invalid(f'{path} is not one line')
    return value[:-1]


def pidfd_live(pidfd):
    if pidfd is None:
        return
    poll = select.poll()
    poll.register(pidfd, select.POLLIN | select.POLLHUP | select.POLLERR)
    if poll.poll(0):
        raise Invalid('the ready shell process is gone')


def process_metadata(pid, directory, pidfd, expected_uid):
    pidfd_live(pidfd)
    info = os.fstat(directory)
    if info.st_uid != expected_uid:
        raise Invalid('the ready shell process has another owner')
    status, _ = read_limited_at(directory, 'status', f'/proc/{pid}/status', MAX_PROC)
    process_stat, _ = read_limited_at(directory, 'stat', f'/proc/{pid}/stat', MAX_PROC)
    pidfd_live(pidfd)
    try:
        status_text = status.decode('ascii')
        stat_text = process_stat.decode('ascii')
    except UnicodeDecodeError as error:
        raise Invalid('the ready shell process metadata is invalid') from error
    fields = {}
    for line in status_text.splitlines():
        if ':' in line:
            key, value = line.split(':', 1)
            fields[key] = value.strip()
    uids = fields.get('Uid', '').split()
    if len(uids) != 4 or any(not value.isdecimal() for value in uids) or {int(value) for value in uids} != {expected_uid}:
        raise Invalid('the ready shell process UID is inconsistent')
    if fields.get('State', '')[:1] in ('', 'X', 'Z'):
        raise Invalid('the ready shell process is not live')
    close = stat_text.rfind(')')
    tail = stat_text[close + 2:].split() if close >= 0 else []
    if len(tail) < 20 or tail[0] in ('X', 'Z') or not tail[19].isdecimal() or int(tail[19]) == 0:
        raise Invalid('the ready shell process identity is invalid')
    return int(tail[19])


def open_process(pid, expected_uid):
    pid_max = one_line('/proc/sys/kernel/pid_max', 32)
    if not pid_max.isdecimal() or pid > int(pid_max):
        raise Invalid('the ready shell PID is outside this kernel')
    pidfd = None
    if not TEST:
        try:
            pidfd = os.pidfd_open(pid, 0)
        except (AttributeError, OSError) as error:
            raise Invalid('the ready shell process cannot be pinned') from error
    try:
        directory = os.open(host(f'/proc/{pid}'), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
    except BaseException:
        if pidfd is not None:
            os.close(pidfd)
        raise
    try:
        start = process_metadata(pid, directory, pidfd, expected_uid)
    except BaseException:
        os.close(directory)
        if pidfd is not None:
            os.close(pidfd)
        raise
    return directory, pidfd, start


def socket_identity(path, uid):
    prefix = f'/run/user/{uid}/'
    if not path.startswith(prefix) or os.path.normpath(path) != path:
        raise Invalid('the Wayland socket is outside its user runtime directory')
    before = os.lstat(host(path))
    if not stat.S_ISSOCK(before.st_mode) or before.st_uid != uid or before.st_nlink != 1:
        raise Invalid('the Wayland socket is not an owned Unix socket')
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connection.settimeout(0.25 if TEST else 1.0)
    try:
        connection.connect(host(path))
    except OSError as error:
        raise Invalid('the Wayland socket does not accept local connections') from error
    finally:
        connection.close()
    after = os.lstat(host(path))
    if signature(before) != signature(after):
        raise Invalid('the Wayland socket changed during its liveness check')
    return signature(after)


def mount_unescape(value):
    output = bytearray()
    raw = value.encode('utf-8', 'surrogateescape')
    at = 0
    while at < len(raw):
        if raw[at] != 0x5c:
            output.append(raw[at])
            at += 1
            continue
        if at + 3 >= len(raw) or any(byte < 0x30 or byte > 0x37 for byte in raw[at + 1:at + 4]):
            raise Invalid('mountinfo has an invalid escape')
        output.append(int(raw[at + 1:at + 4], 8))
        at += 4
    return output.decode('utf-8', 'surrogateescape')


def block_identity(info):
    if stat.S_ISBLK(info.st_mode):
        return ('block', info.st_rdev)
    if TEST and stat.S_ISREG(info.st_mode):
        return ('test', info.st_dev, info.st_ino)
    raise Invalid('a mounted local filesystem source is not a block device')


def block_alias(directory_path, source):
    source_path = host(source)
    source_before = os.stat(source_path, follow_symlinks=False)
    wanted = block_identity(source_before)
    directory = os.open(host(directory_path), os.O_RDONLY | os.O_DIRECTORY |
                        os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        before = os.fstat(directory)
        matches = []
        with os.scandir(directory) as aliases:
            for count, alias in enumerate(aliases, 1):
                if count > MAX_BLOCK_ALIASES:
                    raise Invalid(f'{directory_path} contains too many aliases')
                name = alias.name
                if not canonical_uuid(name):
                    continue
                alias_before = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if not stat.S_ISLNK(alias_before.st_mode):
                    continue
                target_before = os.readlink(name, dir_fd=directory)
                if not target_before or len(os.fsencode(target_before)) > MAX_ALIAS_TARGET:
                    raise Invalid(f'{directory_path}/{name} has an invalid target')
                target_info = os.stat(name, dir_fd=directory, follow_symlinks=True)
                alias_after = os.stat(name, dir_fd=directory, follow_symlinks=False)
                target_after = os.readlink(name, dir_fd=directory)
                if signature(alias_before) != signature(alias_after) or target_before != target_after:
                    raise Invalid(f'{directory_path}/{name} changed while it was read')
                if block_identity(target_info) == wanted:
                    matches.append(name)
        after = os.fstat(directory)
    finally:
        os.close(directory)
    source_after = os.stat(source_path, follow_symlinks=False)
    if signature(before) != signature(after):
        raise Invalid(f'{directory_path} changed while it was read')
    if signature(source_before) != signature(source_after):
        raise Invalid(f'{source} changed while its identity was read')
    if len(matches) != 1:
        raise Invalid(f'{source} does not have exactly one canonical alias in {directory_path}')
    return matches[0]


def local_mounts():
    raw, _ = read_limited('/proc/self/mountinfo', MAX_MOUNTINFO)
    text = raw.decode('utf-8', 'surrogateescape')
    found = {}
    for line in text.splitlines():
        if len(line) > 8192 or line.count(' - ') != 1:
            raise Invalid('mountinfo has a malformed line')
        left_text, right_text = line.split(' - ', 1)
        left, right = left_text.split(), right_text.split()
        if len(left) < 6 or len(right) < 3:
            raise Invalid('mountinfo has a short line')
        point = mount_unescape(left[4])
        if point not in ('/', '/boot'):
            continue
        if point in found:
            raise Invalid(f'mountinfo names {point} more than once')
        found[point] = {'fstype': right[0], 'source': mount_unescape(right[1])}
    expected = {
        '/': {'fstype': 'ext4', 'source': '/dev/applesftl0p3'},
        '/boot': {'fstype': 'vfat', 'source': '/dev/applesftl0p4'},
    }
    if found != expected:
        raise Invalid('the installed root and boot mounts are not the exact P105 local filesystems')
    found['/']['filesystem_uuid'] = block_alias('/dev/disk/by-uuid', found['/']['source'])
    found['/boot']['partuuid'] = block_alias('/dev/disk/by-partuuid', found['/boot']['source'])
    return found


def chosen_properties():
    found = {}
    for name, kind, limit, maximum in CHOSEN:
        raw, _ = read_limited('/proc/device-tree/chosen/' + name, limit + 1)
        if not raw.endswith(b'\0') or b'\0' in raw[:-1]:
            raise Invalid(f'chosen property {name} is not one string')
        try:
            value = raw[:-1].decode('utf-8')
        except UnicodeDecodeError as error:
            raise Invalid(f'chosen property {name} is not UTF-8') from error
        if len(raw) - 1 > limit:
            raise Invalid(f'chosen property {name} is too large')
        controls = any(not character.isprintable() for character in value)
        if kind == 'text' and (not value or controls):
            raise Invalid('the m1n1 BLS entry is invalid')
        if kind == 'bls-path':
            relative = value[len('/loader/entries/'):] if value.startswith('/loader/entries/') else ''
            if controls or len(relative) <= len('.conf') or '/' in relative or not relative.endswith('.conf'):
                raise Invalid('the m1n1 BLS entry path is invalid')
        if kind == 'decimal' and (not re.fullmatch(r'[1-9][0-9]*', value) or
                                  int(value) > maximum or str(int(value)) != value):
            raise Invalid(f'chosen property {name} is not a canonical positive decimal')
        found[name] = value
    return found


def validate():
    raw, ready_info, ready = ready_record()
    raw_base64 = base64.b64encode(raw).decode('ascii')
    if len(raw_base64) > MAX_READY_BASE64:
        raise Invalid('the encoded ready record is too large')
    current_boot = one_line('/proc/sys/kernel/random/boot_id', 64)
    if not canonical_uuid(current_boot) or ready['boot_id'] != current_boot:
        raise Invalid('the ready record belongs to another kernel boot')
    uid = ready_info.st_uid
    directory, pidfd, start = open_process(ready['shell_pid'], uid)
    try:
        socket_state = socket_identity(ready['wayland_socket'], uid)
        evidence = {
            'chosen': chosen_properties(),
            'kernel_boot_id': current_boot,
            'kind': 'orchard.session-ready.v2',
            'mounts': local_mounts(),
            'ready': {
                'boot_id': ready['boot_id'],
                'path': READY_PATH,
                'raw_base64': raw_base64,
                'sha256': hashlib.sha256(raw).hexdigest(),
                'shell_pid': ready['shell_pid'],
                'shell_uid': uid,
                'size': len(raw),
                'wayland_socket': ready['wayland_socket'],
                'wayland_socket_uid': uid,
            },
            'schema': 2,
        }
        current = os.lstat(host(READY_PATH))
        if signature(current) != signature(ready_info):
            raise Invalid('the ready record was replaced during validation')
        if (process_metadata(ready['shell_pid'], directory, pidfd, uid) != start or
                socket_identity(ready['wayland_socket'], uid) != socket_state):
            raise Invalid('the ready process or Wayland socket changed during validation')
    finally:
        os.close(directory)
        if pidfd is not None:
            os.close(pidfd)
    payload = json.dumps(evidence, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode('utf-8')
    if not payload or len(payload) > MAX_PAYLOAD:
        raise Invalid('the session evidence payload is too large')
    encoded = base64.urlsafe_b64encode(payload).rstrip(b'=')
    legacy = f'ORCHARD READY {current_boot}'.encode('ascii')
    session = SESSION_PREFIX + encoded
    if len(legacy) > MAX_LINE or len(session) > MAX_LINE:
        raise Invalid('a serial evidence line is too large')
    wire = legacy + b'\r\n' + session + b'\r\n'
    return wire


def wait_valid(seconds):
    deadline = time.monotonic() + seconds
    last = Invalid('the ready record did not become valid')
    while True:
        try:
            return validate()
        except (Invalid, OSError, ValueError) as error:
            last = error
        if time.monotonic() >= deadline:
            raise Invalid(str(last))
        time.sleep(0.05 if TEST else 0.25)


def write_serial(data):
    if TEST:
        with open(SERIAL, 'wb') as output:
            return output.write(data) == len(data)
    flags = os.O_WRONLY | os.O_CLOEXEC | os.O_NOCTTY | os.O_NONBLOCK
    try:
        fd = os.open(SERIAL, flags)
    except OSError:
        return False
    try:
        deadline = time.monotonic() + 2
        sent = 0
        poll = select.poll()
        poll.register(fd, select.POLLOUT)
        while sent < len(data):
            try:
                count = os.write(fd, data[sent:])
                if count <= 0:
                    return False
                sent += count
            except OSError as error:
                if error.errno == errno.EINTR:
                    continue
                if error.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                    return False
                left = deadline - time.monotonic()
                if left <= 0 or not poll.poll(max(1, int(left * 1000))):
                    return False
        return True
    finally:
        os.close(fd)


def main():
    if not TEST and os.geteuid() != 0:
        raise Invalid('installed session evidence must run as root')
    wire = wait_valid(0.2 if TEST else 30)
    attempts = 1 if TEST else 12
    for attempt in range(attempts):
        if attempt:
            try:
                wire = validate()
            except (Invalid, OSError, ValueError):
                break
        write_serial(wire)
        if attempt + 1 < attempts:
            time.sleep(5)


try:
    main()
except (Invalid, OSError, ValueError) as error:
    print(f'orchard installed readiness: {error}', file=sys.stderr)
    raise SystemExit(1)
'''

DISK_SHUTDOWN = r'''#!/bin/sh
# orchard: this root is a disk file on the computer (orchard launch --disk). systemd runs this
# after the root is read-only; the disk program then lets the disk go, and the computer stops
# serving it. The program's argv[0] starts with @, so systemd left it running.
for dir in /proc/[0-9]*; do
    case "$(tr '\000' ' ' < "$dir/cmdline" 2>/dev/null)" in
    @*orchard-disk-usb*) kill -USR1 "${dir#/proc/}" ;;
    esac
done
'''

PIN_CHECK = r'''#!/bin/sh
# Lock-screen PIN check for the orchard-pin PAM service (pam_exec expose_authtok).
# The PIN arrives on stdin, NUL-terminated; /etc/orchard/pin holds user:sha512-crypt.
PATH=/usr/bin:/bin
pin=$(tr -d '\000')
case $pin in [0-9][0-9][0-9][0-9][0-9][0-9]) ;; *) exit 1 ;; esac
while IFS=: read -r user hash; do
    [ "$user" = "$PAM_USER" ] || continue
    salt=${hash#\$6\$}
    salt=${salt%%\$*}
    [ "$(printf '%s' "$pin" | openssl passwd -6 -salt "$salt" -stdin)" = "$hash" ]
    exit
done < /etc/orchard/pin
exit 1
'''

PIN_PAM = '''#%PAM-1.0
# Orchard PIN: 6 digits, 5 tries, then locked for 5 minutes. It signs in at
# boot and unlocks the screen only; sudo and SSH never accept it. The lock
# runs this as the user, so the tally lives in a directory the user owns.
auth     requisite                pam_nologin.so
auth     required                 pam_faillock.so preauth dir=/var/lib/orchard/pin-tally deny=5 unlock_time=300
auth     [success=1 default=bad]  pam_exec.so quiet expose_authtok /usr/lib/orchard/pin-check
auth     [default=die]            pam_faillock.so authfail dir=/var/lib/orchard/pin-tally deny=5 unlock_time=300
auth     sufficient               pam_faillock.so authsucc dir=/var/lib/orchard/pin-tally deny=5 unlock_time=300
auth     required                 pam_deny.so
account  include                  system-local-login
session  include                  system-local-login
'''


class InstallError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def emit(event, **fields):
    line = json.dumps({'event': event, 'time': round(time.time(), 3), **fields}, sort_keys=True)
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open('a') as log:
        log.write(line + '\n')


def run(*argv, input=None, timeout=120):
    result = subprocess.run(argv, input=input, capture_output=True, timeout=timeout)
    if result.returncode:
        raise InstallError('command-failed', f'{argv[0]}: ' + result.stderr.decode(errors='replace')[-1500:])
    return result.stdout


# --- partition table -------------------------------------------------------

def node(disk, number):
    return f'{disk}p{number}' if disk[-1].isdigit() else f'{disk}{number}'


def sector_size(disk):
    return int(Path('/sys/class/block', Path(disk).name, 'queue/logical_block_size').read_text())


def read_gpt(disk):
    block = sector_size(disk)
    with open(disk, 'rb') as dev:
        dev.seek(block)
        header = dev.read(block)
        if header[:8] != b'EFI PART':
            raise InstallError('no-gpt', f'{disk} has no GPT')
        entries_lba, count, entry_size = struct.unpack_from('<QII', header, 72)
        dev.seek(entries_lba * block)
        table = dev.read(count * entry_size)
    return parse_gpt(disk, block, header, table)


def parse_gpt(disk, block, header, table):
    """(info, partitions, free) of a GPT's header and entries as read from DISK."""
    size = struct.unpack_from('<I', header, 12)[0]
    first, last = struct.unpack_from('<QQ', header, 40)
    _, count, entry_size = struct.unpack_from('<QII', header, 72)
    partitions = []
    for index in range(count):
        raw = table[index * entry_size:(index + 1) * entry_size]
        if raw[:16] == bytes(16):
            continue
        start, end = struct.unpack_from('<QQ', raw, 32)
        partitions.append({'number': index + 1, 'start': start, 'blocks': end - start + 1,
                           'type': str(uuid.UUID(bytes_le=raw[:16])),
                           'partuuid': str(uuid.UUID(bytes_le=raw[16:32])),
                           'name': raw[56:128].decode('utf-16-le', 'replace').rstrip('\0')})
    partitions.sort(key=lambda p: p['start'])
    free, cursor = [], first
    for part in partitions:
        if part['start'] > cursor:
            free.append({'start': cursor, 'blocks': part['start'] - cursor})
        cursor = max(cursor, part['start'] + part['blocks'])
    if cursor <= last:
        free.append({'start': cursor, 'blocks': last - cursor + 1})
    digest = hashlib.sha256(header[:size] + table).hexdigest()
    return {'path': disk, 'sector': block, 'first': first, 'last': last, 'table_sha256': digest}, \
        partitions, free


def filesystem(path):
    result = subprocess.run(['blkid', '-o', 'export', path], capture_output=True, timeout=15)
    fields = dict(line.split('=', 1) for line in result.stdout.decode().splitlines() if '=' in line)
    return {'fs': fields.get('TYPE'), 'fs_uuid': fields.get('UUID'), 'label': fields.get('LABEL')}


def mounted_devices():
    numbers = set()
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        numbers.add(line.split()[2])
    return numbers


def check_quiet(disk, partitions):
    """Nothing on the disk may be mounted or held (swap, device mapper, ...)."""
    mounted = mounted_devices()
    base = Path('/sys/class/block', Path(disk).name)
    for entry in [base, *(base / Path(node(disk, p['number'])).name for p in partitions)]:
        if not entry.exists():
            continue
        if (entry / 'dev').read_text().strip() in mounted or any((entry / 'holders').iterdir()):
            raise InstallError('disk-busy', f'{entry.name} is mounted or in use')


# --- inspect -----------------------------------------------------------------

def wait_for_storage(seconds=60):
    """On the recovery, wait until its storage fence has finished; elsewhere (tests) there is none."""
    if not STORAGE_FENCE.exists():
        return
    deadline = time.monotonic() + seconds
    while not STORAGE_READY.exists():
        if STORAGE_FAILED.exists():
            raise InstallError('storage-unavailable', 'Storage did not come up: ' +
                               STORAGE_FAILED.read_text(errors='replace').strip())
        if time.monotonic() >= deadline:
            raise InstallError('storage-unavailable', f'Storage was not ready after {seconds} s')
        time.sleep(0.5)


def inspect(disk):
    info, partitions, free = read_gpt(disk)
    for part in partitions:
        part.update(filesystem(node(disk, part['number'])))
    emit('layout', disk=info, partitions=partitions, free=free)


# --- FAT32 -------------------------------------------------------------------

def fat32_regions(blocks, sector, volume_id, label=b'BOOT       '):
    """An empty FAT32 filesystem as (offset, bytes): boot sector, FSInfo, backup, FATs, root cluster."""
    reserved, fats = 8, 2
    total = blocks
    fat_sectors = 1
    while True:
        clusters = total - reserved - fats * fat_sectors
        needed = -(-(clusters + 2) * 4 // sector)
        if needed <= fat_sectors:
            break
        fat_sectors = needed
    if clusters < 65525:
        raise InstallError('boot-too-small', 'Boot partition is too small for FAT32')
    boot = bytearray(sector)
    boot[0:3] = b'\xeb\x58\x90'
    boot[3:11] = b'ORCHARD '
    struct.pack_into('<HBHBHHBHHHII', boot, 11, sector, 1, reserved, fats, 0, 0, 0xf8, 0, 32, 64, 0, total)
    struct.pack_into('<IHHIHH', boot, 36, fat_sectors, 0, 0, 2, 1, 6)
    struct.pack_into('<BBBI', boot, 64, 0x80, 0, 0x29, volume_id)
    boot[71:82] = label
    boot[82:90] = b'FAT32   '
    boot[510:512] = b'\x55\xaa'
    fsinfo = bytearray(sector)
    struct.pack_into('<I', fsinfo, 0, 0x41615252)
    struct.pack_into('<III', fsinfo, 484, 0x61417272, clusters - 1, 3)
    struct.pack_into('<I', fsinfo, 508, 0xaa550000)
    fat = bytearray(fat_sectors * sector)
    struct.pack_into('<III', fat, 0, 0x0ffffff8, 0x0fffffff, 0x0fffffff)
    return [(0, boot), (sector, fsinfo), (6 * sector, boot), (7 * sector, fsinfo),
            *(((reserved + index * fat_sectors) * sector, fat) for index in range(fats)),
            ((reserved + fats * fat_sectors) * sector, bytes(sector))]    # root cluster


def make_fat32(path, blocks, sector, volume_id, label=b'BOOT       '):
    fd = os.open(path, os.O_WRONLY)
    try:
        for offset, data in fat32_regions(blocks, sector, volume_id, label):
            os.pwrite(fd, data, offset)
        os.fsync(fd)
    finally:
        os.close(fd)


# --- safe extraction (rules of hardware runtime/j71b/archive.py) -------------

class Counting:
    def __init__(self, source, limit, step=64 << 20):
        self.source, self.limit, self.count, self.step = source, limit, 0, step
        self.digest, self.reported = hashlib.sha256(), 0

    def read(self, size=-1):
        data = self.source.read(min(size if size >= 0 else 1 << 20, 1 << 20))
        self.count += len(data)
        if self.count > self.limit:
            raise InstallError('stream-too-long', 'Incoming stream exceeds its declared size')
        self.digest.update(data)
        if self.count - self.reported >= self.step:
            self.reported = self.count
            emit('progress', step='extract-root', done=self.count, total=self.limit)
        return data


def safe_name(name):
    if not isinstance(name, str) or '\x00' in name or name.startswith('/'):
        raise InstallError('unsafe-archive', 'Absolute or invalid archive path')
    parts = PurePosixPath(name).parts
    if not parts or '..' in parts:
        raise InstallError('unsafe-archive', 'Archive path escapes the target')
    return '/'.join(parts)


def parent_fd(root, name):
    parts = safe_name(name).split('/')
    current = os.dup(root)
    try:
        for part in parts[:-1]:
            created = False
            try:
                os.mkdir(part, 0o755, dir_fd=current)
                created = True
            except FileExistsError:
                pass
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
            os.close(current)
            current = following
            if created:
                os.fchmod(current, 0o755)
        return current, parts[-1]
    except BaseException:
        os.close(current)
        raise


def extract(source, destination, *, size, sha256, expanded_limit, compression):
    incoming = Counting(source, size)
    root = os.open(destination, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    seen, links, directories, expanded = set(), [], [], 0
    try:
        if compression == 'zstd':
            from compression.zstd import ZstdFile
            decoder = ZstdFile(incoming, mode='rb')
        elif compression == 'gzip':
            decoder = gzip.GzipFile(fileobj=incoming, mode='rb')
        else:
            raise InstallError('unsupported', 'Unsupported compression ' + str(compression))
        with decoder as compressed, tarfile.open(fileobj=compressed, mode='r|') as archive:
            for member in archive:
                if member.name in ('.', './') and member.isdir():
                    continue
                name = safe_name(member.name)
                if name in seen:
                    raise InstallError('unsafe-archive', 'Duplicate archive member ' + name)
                seen.add(name)
                if member.issym() or member.islnk():
                    if member.islnk():
                        safe_name(member.linkname)
                    elif '\x00' in member.linkname or not member.linkname:
                        raise InstallError('unsafe-archive', 'Invalid symlink ' + name)
                    links.append((name, member))
                    continue
                if not (member.isdir() or member.isfile()):
                    raise InstallError('unsafe-archive', 'Special archive member ' + name)
                parent, leaf = parent_fd(root, name)
                try:
                    if member.isdir():
                        try:
                            os.mkdir(leaf, 0o755, dir_fd=parent)
                        except FileExistsError:
                            os.close(os.open(leaf, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent))
                        directories.append((name, member))
                        continue
                    expanded += member.size
                    if expanded > expanded_limit:
                        raise InstallError('stream-too-long', 'Expanded archive exceeds its limit')
                    fd = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
                    with os.fdopen(fd, 'wb') as output:
                        content, remaining = archive.extractfile(member), member.size
                        while remaining:
                            chunk = content.read(min(1 << 20, remaining))
                            if not chunk:
                                raise InstallError('stream-truncated', 'Truncated archive member ' + name)
                            output.write(chunk)
                            remaining -= len(chunk)
                        output.flush()
                        os.fchown(output.fileno(), member.uid, member.gid)
                        os.utime(output.fileno(), (member.mtime, member.mtime))
                        os.fchmod(output.fileno(), member.mode & 0o7777)
                finally:
                    os.close(parent)
            while compressed.read(1 << 20):
                pass
        while incoming.read(1 << 20):
            pass
        if incoming.count != size or incoming.digest.hexdigest() != sha256:
            raise InstallError('stream-mismatch', 'Incoming archive size or hash differs from the release')
        for name, member in sorted(links, key=lambda item: item[1].issym()):
            parent, leaf = parent_fd(root, name)
            try:
                if member.islnk():
                    src_parent, src_leaf = parent_fd(root, member.linkname)
                    try:
                        fd = os.open(src_leaf, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=src_parent)
                        try:
                            if not stat.S_ISREG(os.fstat(fd).st_mode):
                                raise InstallError('unsafe-archive', 'Hardlink to a non-file ' + name)
                        finally:
                            os.close(fd)
                        os.link(src_leaf, leaf, src_dir_fd=src_parent, dst_dir_fd=parent, follow_symlinks=False)
                    finally:
                        os.close(src_parent)
                else:
                    os.symlink(member.linkname, leaf, dir_fd=parent)
                    os.chown(leaf, member.uid, member.gid, dir_fd=parent, follow_symlinks=False)
            finally:
                os.close(parent)
        for name, member in reversed(directories):
            parent, leaf = parent_fd(root, name)
            try:
                fd = os.open(leaf, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                try:
                    os.fchown(fd, member.uid, member.gid)
                    os.utime(fd, (member.mtime, member.mtime))
                    os.fchmod(fd, member.mode & 0o7777)
                finally:
                    os.close(fd)
            finally:
                os.close(parent)
        return {'bytes': incoming.count, 'expanded_bytes': expanded, 'members': len(seen)}
    finally:
        os.close(root)


# --- run ---------------------------------------------------------------------

def check_plan(plan, info, partitions, free):
    """The plan's new partitions lie in free space or the removed partition, nowhere else."""
    if plan.get('version') != 2:
        raise InstallError('plan-version', 'Unsupported plan version')
    if info['table_sha256'] != plan['disk']['table_sha256'] or info['sector'] != plan['disk']['sector']:
        raise InstallError('layout-changed', 'The partition table changed since it was inspected; inspect again')
    allowed = [(f['start'], f['start'] + f['blocks']) for f in free]
    removed = plan.get('remove')
    if removed:
        match = [p for p in partitions if p['number'] == removed['number']]
        if (not match or match[0]['partuuid'] != removed['partuuid'] or
                match[0]['type'] not in (ROOT_ARM64, '0fc63daf-8483-4772-8e79-3d69d8477de4')):
            raise InstallError('plan-mismatch', 'The partition to replace is not the inspected Linux partition')
        allowed.append((match[0]['start'], match[0]['start'] + match[0]['blocks']))
    new = [plan['root']] + ([plan['boot']] if plan['boot']['create'] else [])
    for part in new:
        start, end = part['start'], part['start'] + part['blocks']
        if not any(low <= start and end <= high for low, high in allowed):
            raise InstallError('plan-mismatch', 'A new partition lies outside free space and the replaced partition')
    if not plan['boot']['create'] and not any(p['partuuid'] == plan['boot']['partuuid'] and p['type'] == XBOOTLDR
                                              for p in partitions):
        raise InstallError('plan-mismatch', 'The boot partition to reuse is missing')


def free_numbers(partitions, count):
    used = {p['number'] for p in partitions}
    return [n for n in range(1, 129) if n not in used][:count]


def write_table(disk, plan, partitions):
    keep = [p for p in partitions if not plan.get('remove') or p['number'] != plan['remove']['number']]
    numbers = free_numbers(keep, 2)
    if plan.get('remove'):
        run('sfdisk', '--no-reread', '--delete', disk, str(plan['remove']['number']))
    created = []
    for spec, type_, name in ((plan['boot'], XBOOTLDR, 'boot'), (plan['root'], ROOT_ARM64, plan['root']['label'])):
        if spec is plan['boot'] and not spec['create']:
            continue
        number = numbers.pop(0)
        line = f'start={spec["start"]}, size={spec["blocks"]}, type={type_}, uuid={spec["partuuid"]}, name="{name}"\n'
        run('sfdisk', '--no-reread', '-N', str(number), disk, input=line.encode())
        created.append((number, spec))
    subprocess.run(['blockdev', '--rereadpt', disk], capture_output=True, timeout=30)
    deadline = time.monotonic() + 15
    while not all(Path(node(disk, n)).exists() for n, _ in created):
        if time.monotonic() > deadline:
            raise InstallError('nodes-missing', 'New partition nodes did not appear')
        time.sleep(0.2)
    _, current, _ = read_gpt(disk)
    for number, spec in created:
        match = [p for p in current if p['number'] == number]
        if not match or (match[0]['start'], match[0]['blocks'], match[0]['partuuid']) != \
                (spec['start'], spec['blocks'], spec['partuuid']):
            raise InstallError('table-verify', f'Partition {number} is not as planned')
    return {spec['partuuid']: number for number, spec in created}


def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def remove_old_entries(boot_root, present):
    """Entries whose root is no partition on this disk any more, and the files only they name.

    PRESENT: the PARTUUIDs on the disk after this install. That removes the
    replaced root's entries and those an earlier install left behind for a
    root that is gone (m1n1 lists them as not bootable). Entries that name
    their root another way are kept.
    """
    present = {value.lower() for value in present}
    entries = boot_root / 'loader/entries'
    removed, files, kept = [], set(), set()
    for entry in sorted(entries.glob('*.conf')) if entries.is_dir() else []:
        text = entry.read_text(errors='replace')
        named = {line.strip().partition(' ')[2].strip().lstrip('/') for line in text.splitlines()
                 if line.strip().partition(' ')[0] in ('linux', 'initrd', 'devicetree')}
        root = re.search(r'\broot=PARTUUID=(\S+)', text)
        if root and root.group(1).lower() not in present:
            entry.unlink()
            removed.append(entry.name)
            files |= named
        else:
            kept |= named
    for name in sorted(files - kept):
        path = boot_root / name
        if '..' not in PurePosixPath(name).parts and path.is_file() and not path.is_symlink():
            path.unlink()
            for parent in path.parents:
                if parent == boot_root or any(parent.iterdir()):
                    break
                parent.rmdir()
    return removed


# The system's boot entry, which /usr/lib/orchard/boot-entries reads (docs/boot-contract.md).
BOOT_CONFIG = 'etc/orchard/boot-entry'
# The entries' one implementation: the platform layer's copy, and this one, uploaded beside this file.
BOOT_ENTRIES = Path(__file__).with_name('boot-entries')


def entry_token(entry, partuuid):
    """The BLS entry token: the system's id and its root, so two installs never share files."""
    return f'{entry["id"]}-{partuuid.split("-")[0]}'


def boot_config(entry, partuuid, boot_partuuid):
    """/etc/orchard/boot-entry: what boot-entries writes into each of this system's entries."""
    fields = {'token': entry_token(entry, partuuid), 'title': entry['title'], 'sort_key': entry['id'],
              'devicetree': entry['devicetree'],
              'options': f'root=PARTUUID={partuuid} rw {entry.get("options", "")}'.strip(),
              'boot_partuuid': boot_partuuid or ''}
    if any('\n' in str(value) or '\r' in str(value) for value in fields.values()):
        raise InstallError('entry-invalid', 'A boot entry field spans lines')
    return ("# This system's boot entry: read by /usr/lib/orchard/boot-entries (docs/boot-contract.md).\n" +
            ''.join(f'{key}={value}\n' for key, value in fields.items()))


def sync_entries(root, boot_root):
    """The system's entries from its kernels: boot-entries sync, the same as every later kernel update.

    Copies each kernel's linux, initrd and the board's DTB from /usr/lib/modules/VERSION
    (and the system's splash) to /TOKEN/VERSION/ and writes /loader/entries/TOKEN-VERSION.conf,
    as the Boot Loader Specification lays them out.
    """
    script = BOOT_ENTRIES if BOOT_ENTRIES.is_file() else root / 'usr/lib/orchard/boot-entries'
    return run('sh', str(script), '--root', str(root), '--boot', str(boot_root), 'sync', timeout=600).decode()


def set_default(root, boot_root):
    """Make this system the default, `default TOKEN-*` in /loader/loader.conf: boot-entries default."""
    script = BOOT_ENTRIES if BOOT_ENTRIES.is_file() else root / 'usr/lib/orchard/boot-entries'
    run('sh', str(script), '--root', str(root), '--boot', str(boot_root), 'default', timeout=60)
    text = (boot_root / 'loader/loader.conf').read_text(errors='replace')
    return next((line.strip() for line in text.splitlines() if line.split(None, 1)[:1] == ['default']), '')


def check_entry(boot_root, partuuid, devicetree):
    for entry in sorted((boot_root / 'loader/entries').glob('*.conf')):
        keys = {}
        for line in entry.read_text().splitlines():
            key, _, value = line.strip().partition(' ')
            keys.setdefault(key, value.strip())
        if f'root=PARTUUID={partuuid}' not in keys.get('options', ''):
            continue
        for key in ('linux', 'devicetree'):
            if not keys.get(key) or not (boot_root / keys[key].lstrip('/')).is_file():
                raise InstallError('entry-invalid', f'{entry.name}: {key} is missing')
        if PurePosixPath(keys['devicetree']).name != devicetree:
            raise InstallError('entry-invalid', f'{entry.name}: devicetree is not {devicetree}')
        for path in [line.strip().partition(' ')[2] for line in entry.read_text().splitlines()
                     if line.startswith('initrd')]:
            if not (boot_root / path.strip().lstrip('/')).is_file():
                raise InstallError('entry-invalid', f'{entry.name}: initrd {path} is missing')
        return entry.name
    raise InstallError('entry-missing', 'No boot entry names this root')


def install_layer(path, root, *, size, sha256, expanded_limit):
    """Orchard's platform layer (kernel, DTBs, modules, /usr/lib defaults) into the new root.

    Regular files under usr/lib/, usr/share/alsa/ucm2/ (the sound cards' UCM
    profiles), usr/share/wireplumber/ and usr/share/licenses/ only, and none the
    root image already has: the root image carries no kernel, and a
    collision means the image and the layer disagree about who owns a file.
    """
    with open(path, 'rb') as stream:
        data = stream.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha256:
        raise InstallError('layer-mismatch', 'Platform layer size or hash differs from the plan')
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    count = expanded = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
            for member in archive:
                name = safe_name(member.name)
                if not (member.isfile() and name.startswith(('usr/lib/', 'usr/share/alsa/ucm2/',
                                                             'usr/share/wireplumber/',
                                                             'usr/share/licenses/'))):
                    raise InstallError('unsafe-archive', 'Platform layer may contain only files under '
                                       '/usr/lib, /usr/share/alsa/ucm2, /usr/share/wireplumber '
                                       'and /usr/share/licenses')
                expanded += member.size
                if expanded > expanded_limit:
                    raise InstallError('stream-too-long', 'Platform layer exceeds its expanded size')
                parent, leaf = parent_fd(root_fd, name)
                try:
                    try:
                        fd = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=parent)
                    except FileExistsError:
                        raise InstallError('layer-collision', f'The root image already has /{name}, '
                                           'which the platform layer provides') from None
                    with os.fdopen(fd, 'wb') as output:
                        output.write(archive.extractfile(member).read())
                        os.fchown(output.fileno(), 0, 0)
                        # Scripts and generators stay executable; nothing else, never setuid.
                        os.fchmod(output.fileno(), 0o755 if member.mode & 0o111 else 0o644)
                    count += 1
                finally:
                    os.close(parent)
    finally:
        os.close(root_fd)
    return count


def root_base(root):
    """The root's package manager: pacman, apk or None (kernel_packages.DETECT asks the same)."""
    if (root / 'usr/bin/pacman').is_file():
        return 'pacman'
    if any((root / path).is_file() for path in ('sbin/apk', 'usr/sbin/apk', 'usr/bin/apk')):
        return 'apk'
    return None


def install_kernel(path, root, *, size, sha256, expanded_limit, package=None):
    """orchard's kernel into the new root: the root's own kernel package, the way pacstrap installs `linux`.

    PACKAGE ({'path', 'base', 'bytes', 'sha256'}) is linux-orchard-PLATFORM from the Orchard
    package repository, which the host downloaded and uploaded (kernel_packages.py); the
    root's pacman or apk installs it, so the system owns its kernel through its package
    manager. Without one (a root with neither, or no published package for the platform yet)
    the platform layer's files go in as they are (install_layer). Returns what the step reports.
    """
    if package is not None:
        base = root_base(root)
        if base != package['base']:
            raise InstallError('kernel-package', f'The root has no {package["base"]} for the kernel package')
        digest, count = hashlib.sha256(), 0
        with open(package['path'], 'rb') as stream:
            while chunk := stream.read(1 << 20):
                digest.update(chunk)
                count += len(chunk)
        if count != package['bytes'] or digest.hexdigest() != package['sha256']:
            raise InstallError('kernel-package', 'The kernel package differs from the plan')
        name = Path(package['path']).name
        inside = root / 'var/tmp' / name
        inside.parent.mkdir(parents=True, exist_ok=True)
        with open(package['path'], 'rb') as source, inside.open('wb') as output:
            while chunk := source.read(1 << 20):
                output.write(chunk)
        chroot = [] if root == Path('/') else ['chroot', str(root)]
        try:
            if base == 'pacman':
                run(*chroot, 'pacman', '-U', '--noconfirm', '/var/tmp/' + name, timeout=900)
            else:
                # The host checked it against the signed repository's index.
                run(*chroot, 'apk', 'add', '--allow-untrusted', '--no-network', '--no-cache', '/var/tmp/' + name,
                    timeout=900)
        finally:
            inside.unlink(missing_ok=True)
        Path(package['path']).unlink()
        return {'package': name, 'base': base}
    return {'files': install_layer(path, root, size=size, sha256=sha256, expanded_limit=expanded_limit)}


def install_firmware(bundle, root, *, size, sha256):
    """Install verified peripheral firmware and Mesa's N42 userspace event template."""
    data = bundle.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha256:
        raise InstallError('firmware-mismatch', 'Firmware bundle size or hash differs from the plan')
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    count = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
            for member in archive:
                name = safe_name(member.name)
                if name == 'mixin.json':
                    continue
                if not (member.isfile() and name.startswith('lib/firmware/')):
                    raise InstallError('unsafe-archive', 'Firmware bundle may contain only firmware files')
                blob = archive.extractfile(member).read()
                if name == 'lib/firmware/apple/sgx543-n42/gl-event.pds':
                    # Mesa's UAPI 3 frame builder reads the event program through this manifest.
                    paths = [('usr/local/lib/sgx2d/gl-event.pds', blob),
                             ('usr/local/lib/sgx2d/pack.txt', b'pds 0x98956000\nimg 0x98956000 gl-event.pds\n')]
                else:
                    paths = [('usr/' + name, blob)]
                for path, content in paths:
                    parent, leaf = parent_fd(root_fd, path)
                    try:
                        fd = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644, dir_fd=parent)
                        with os.fdopen(fd, 'wb') as output:
                            output.write(content)
                            os.fchown(output.fileno(), 0, 0)
                            os.fchmod(output.fileno(), 0o644)
                        count += 1
                    finally:
                        os.close(parent)
    finally:
        os.close(root_fd)
    return count


# --- account -----------------------------------------------------------------

def read_secrets(path, account):
    """The password and PIN ACCOUNT asks for, uploaded by the CLI for this run; deleted at once."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise InstallError('no-secrets', f'{path} is missing; the CLI uploads it for each run') from None
    try:
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
            raise InstallError('secrets-unsafe', f'{path} must be a regular file readable by root only')
        secrets = json.loads(path.read_text())
    finally:
        path.unlink()
    password, pin = secrets.get('password'), secrets.get('pin')
    if account['password'] and (not isinstance(password, str) or not password
                                or '\n' in password or '\0' in password):
        raise InstallError('bad-password', 'The password is empty or contains a line break')
    if account['pin'] and (not isinstance(pin, str) or len(pin) != 6 or not (pin.isascii() and pin.isdigit())):
        raise InstallError('bad-pin', 'The PIN must be exactly 6 digits')
    return password, pin


def account_user(root, name):
    """The system's one regular user (UID 1000-59999), which must be NAME: name, uid, gid, home."""
    users = []
    for line in (root / 'etc/passwd').read_text().splitlines():
        fields = line.split(':')
        if len(fields) == 7 and fields[2].isdigit() and fields[3].isdigit() and 1000 <= int(fields[2]) < 60000:
            users.append((fields[0], int(fields[2]), int(fields[3]), fields[5]))
    if len(users) != 1 or users[0][0] != name:
        raise InstallError('account-user', f'The system image needs exactly one regular user, {name}, '
                                           f'found {[u[0] for u in users]}')
    return users[0]


def write_file(path, text, mode, group=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, 'w') as out:
        os.fchown(out.fileno(), 0, group)
        os.fchmod(out.fileno(), mode)
        out.write(text)


def set_account(root, account, password, pin):
    """Set what ACCOUNT declares: password, lock-screen PIN, sudo without a password."""
    user, uid, gid, home = account_user(root, account['user'])
    if account.get('ssh_keys'):
        set_ssh_keys(root, home, uid, gid, account['ssh_keys'])
    if account['password']:
        run('chroot', str(root), 'chpasswd', input=f'{user}:{password}\n'.encode())
    if account['passwordless_sudo']:
        # Plain sudo, any init system; that the image has sudo is the distribution's part.
        write_file(root / 'etc/sudoers.d/orchard', f'{user} ALL=(ALL:ALL) NOPASSWD: ALL\n', 0o440)
    if account['pin']:
        set_pin(root, user, uid, gid, pin)
    return user


def set_ssh_keys(root, home, uid, gid, keys):
    """The keys the installing computer may sign in with: HOME/.ssh/authorized_keys."""
    if not home.startswith('/') or '..' in home.split('/'):
        raise InstallError('account-home', f'Unusable home directory {home!r}')
    for key in keys:
        if not re.fullmatch(r'(ssh-ed25519|ecdsa-sha2-nistp(256|384|521)|ssh-rsa) [A-Za-z0-9+/=]{60,1024}', key):
            raise InstallError('ssh-key', 'An SSH key to import is malformed')
    directory = root / home.lstrip('/') / '.ssh'
    for path in (directory.parent, directory):
        if path.is_symlink():
            raise InstallError('account-home', f'{path} is a link')
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chown(directory, uid, gid)
    directory.chmod(0o700)
    write_file(directory / 'authorized_keys', ''.join(key + '\n' for key in keys), 0o600, group=gid)
    os.chown(directory / 'authorized_keys', uid, gid)


def set_pin(root, user, uid, gid, pin):
    digest = run('chroot', str(root), 'openssl', 'passwd', '-6', '-stdin', input=pin.encode()).decode().strip()
    if not digest.startswith('$6$') or ':' in digest or '\n' in digest:
        raise InstallError('pin-hash', 'openssl in the system image did not return a SHA-512 crypt hash')
    write_file(root / 'etc/orchard/pin', f'{user}:{digest}\n', 0o640, group=gid)
    tally = root / 'var/lib/orchard/pin-tally'
    tally.mkdir(parents=True, exist_ok=True)
    os.chown(tally, uid, gid)
    tally.chmod(0o700)
    # greetd checks the PIN as root: an existing user-owned tally keeps the
    # lock screen, which runs as the user, able to read and reset it.
    write_file(tally / user, '', 0o600, group=gid)
    os.chown(tally / user, uid, gid)
    write_file(root / 'usr/lib/orchard/pin-check', PIN_CHECK, 0o755)
    for service in ('greetd', 'omarchy-lock-password'):
        write_file(root / 'etc/pam.d' / service, PIN_PAM, 0o644)


def kernel_version(root):
    """The image's one kernel: /usr/lib/modules/<version>/vmlinuz."""
    modules = root / 'usr/lib/modules'
    versions = sorted(d.name for d in modules.iterdir() if (d / 'vmlinuz').is_file()) if modules.is_dir() else []
    if len(versions) != 1:
        raise InstallError('no-kernel', 'The system image needs exactly one kernel at '
                                        f'/usr/lib/modules/<version>/vmlinuz, found {versions}')
    return versions[0]


def set_timezone(root, zone):
    """Link ROOT's /etc/localtime to ZONE ("Area/City") when ROOT has it; otherwise the system stays on UTC.

    Returns the zone set, or None.
    """
    if not isinstance(zone, str) or not re.fullmatch(r'[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*', zone):
        return None
    if not (Path(root) / 'usr/share/zoneinfo' / zone).is_file():
        return None
    link = Path(root) / 'etc/localtime'
    if link.is_symlink() or link.exists():
        link.unlink()
    os.symlink('../usr/share/zoneinfo/' + zone, link)
    return zone


def recovery_identity():
    """The protected receiver identity for this P105 recovery boot."""
    try:
        fd = os.open(RECOVERY_IDENTITY, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    except OSError as error:
        raise InstallError('plan', 'P105 installed evidence requires the protected recovery identity') from error
    try:
        info = os.fstat(fd)
        raw = os.read(fd, 1025)
        if os.read(fd, 1):
            raw += b'x'
    finally:
        os.close(fd)
    if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or
            info.st_uid != RECOVERY_IDENTITY_OWNER or info.st_nlink != 1 or not raw or len(raw) > 1024):
        raise InstallError('plan', 'P105 installed evidence requires the protected recovery identity')
    try:
        identity = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InstallError('plan', 'The protected P105 recovery identity is invalid') from error
    if (type(identity) is not dict or set(identity) != {'profile', 'ecid', 'boot_id'} or
            identity['profile'] != 'p105ap' or type(identity['ecid']) is not int or identity['ecid'] <= 0 or
            not isinstance(identity['boot_id'], str)):
        raise InstallError('plan', 'The protected P105 recovery identity has the wrong fields')
    try:
        boot_id = RECOVERY_BOOT_ID.read_text().strip()
    except OSError as error:
        raise InstallError('plan', 'The P105 recovery boot identity is unavailable') from error
    try:
        canonical = str(uuid.UUID(identity['boot_id'])) == identity['boot_id']
    except (ValueError, AttributeError):
        canonical = False
    if not canonical or boot_id != identity['boot_id']:
        raise InstallError('plan', 'The protected P105 identity belongs to another recovery boot')
    return identity


def installed_evidence(plan, target):
    """Select the P105 every-boot evidence producer only through its exact Plan contract."""
    selected = plan.get('installed_evidence')
    if selected is None:
        return None
    if selected != P105_INSTALLED_EVIDENCE:
        raise InstallError('plan', 'The installed evidence contract is unsupported')
    disk, root, boot = plan.get('disk') or {}, plan.get('root') or {}, plan.get('boot')
    if (disk.get('table') != 'lwvm' or disk.get('path') != '/dev/applesftl0' or
            root.get('number') != 3 or not isinstance(boot, dict) or boot.get('number') != 4):
        raise InstallError('plan', 'P105 installed evidence requires exact LwVM root p3 and XBOOTLDR p4')
    recovery_identity()
    python = target / 'usr/bin/python3'
    if not python.is_file():
        raise InstallError('plan', 'P105 installed evidence requires /usr/bin/python3 in the installed system')
    return selected


def announce_ready(target, ready, evidence=None):
    """Tell the USB host when this installed boot reaches the release's READY file.

    The explicitly selected P105 autonomous install validates and reports evidence on every boot.
    Every other install retains the first-boot marker consumed by the legacy serial announcement.
    """
    if not re.fullmatch(r'/run/[A-Za-z0-9][A-Za-z0-9._/-]{0,127}', ready) or '..' in ready:
        raise InstallError('plan', 'The ready file must be a plain path below /run')
    if not (target / 'usr/lib/systemd/systemd').exists():
        return
    units = target / 'etc/systemd/system'
    if evidence == P105_INSTALLED_EVIDENCE:
        write_text(units / 'orchard-ready.path',
                   '[Unit]\nDescription=Observe installed P105 session readiness\n\n'
                   f'[Path]\nPathExists={ready}\n\n[Install]\nWantedBy=paths.target\n')
        write_text(units / 'orchard-ready.service',
                   '[Unit]\nDescription=Report installed P105 session evidence\n\n'
                   '[Service]\nType=oneshot\nRemainAfterExit=yes\nTimeoutStartSec=120\n'
                   'ExecStart=/usr/libexec/orchard/announce-ready\n')
        source = P105_SESSION_READY.replace('@READY_PATH@', json.dumps(ready))
    else:
        write_text(units / 'orchard-ready.path',
                   '[Unit]\nDescription=Tell the installer the system is ready (first start)\n'
                   'ConditionPathExists=/var/lib/orchard/announce-ready\n\n'
                   f'[Path]\nPathExists={ready}\n\n[Install]\nWantedBy=paths.target\n')
        write_text(units / 'orchard-ready.service',
                   '[Unit]\nDescription=Tell the installer the system is ready (first start)\n'
                   'ConditionPathExists=/var/lib/orchard/announce-ready\n\n'
                   '[Service]\nType=oneshot\nExecStart=/usr/libexec/orchard/announce-ready\n')
        source = ANNOUNCE_READY
    script = target / 'usr/libexec/orchard/announce-ready'
    write_text(script, source)
    script.chmod(0o755)
    wants = units / 'paths.target.wants'
    wants.mkdir(parents=True, exist_ok=True)
    link = wants / 'orchard-ready.path'
    if not link.is_symlink():
        link.symlink_to('/etc/systemd/system/orchard-ready.path')
    if evidence != P105_INSTALLED_EVIDENCE:
        write_text(target / 'var/lib/orchard/announce-ready', '')


def finish(plan, target, present, secrets):
    """Everything after the root's files: firmware, account, the kernel (package or layer), boot entries.

    TARGET has /boot, /proc, /sys and /dev mounted; it is / when this runs inside the new root.
    PRESENT holds the PARTUUIDs of the partitions that stay.
    """
    evidence = installed_evidence(plan, target)
    firmware = plan.get('firmware')
    if firmware:
        with open(firmware['path'], 'rb') as bundle:
            files = install_firmware(bundle, target, size=firmware['bytes'], sha256=firmware['sha256'])
        Path(firmware['path']).unlink()
        emit('step', step='firmware', state='done', files=files)
    # Without a boot partition (LwVM disks) /boot is a directory of the root: the entry and its
    # files wait there for whatever starts the system (docs/boot-contract.md).
    boot = plan['boot']
    boot_mount = target / 'boot'
    gone = remove_old_entries(boot_mount, present | {plan['root']['partuuid']} | ({boot['partuuid']} if boot else set()))
    emit('step', step='remove-old-entries', state='done', entries=gone)
    entry = plan['entry']
    if boot and plan.get('disk', {}).get('table') == 'lwvm':
        # blkid reads no LwVM partition table. The root filesystem still has a
        # UUID; mount the reviewed boot entry by the stable node the kernel
        # creates for its LwVM entry number. A late boot node must not hold the
        # installed system in emergency mode.
        boot_node = node(plan['disk']['path'], boot['number'])
        write_text(target / 'etc/fstab',
                   f'UUID={plan["root"]["fs_uuid"]} / ext4 rw,relatime 0 1\n'
                   f'{boot_node} /boot vfat rw,relatime,fmask=0077,dmask=0077,'
                   'nofail,x-systemd.device-timeout=5s 0 2\n')
    elif boot:
        write_text(target / 'etc/fstab',
                   f'PARTUUID={plan["root"]["partuuid"]} / ext4 rw,relatime 0 1\n'
                   f'PARTUUID={boot["partuuid"]} /boot vfat rw,relatime,fmask=0077,dmask=0077 0 2\n')
    else:
        # blkid reads no LwVM, so the root is named by its filesystem.
        write_text(target / 'etc/fstab', f'UUID={plan["root"]["fs_uuid"]} / ext4 rw,relatime 0 1\n')
    account = plan.get('account')
    if account:
        emit('step', step='account', state='done', user=set_account(target, account, *(secrets or (None, None))))
    # Not a step of its own: no progress line changes.
    set_timezone(target, plan.get('timezone'))
    # The configuration first: the kernel package's hook or trigger writes the entries from it.
    write_text(target / BOOT_CONFIG, boot_config(entry, plan['root']['partuuid'], (boot or {}).get('partuuid')))
    layer = plan['layer']
    installed = install_kernel(layer['path'], target, size=layer['bytes'], sha256=layer['sha256'],
                               expanded_limit=layer['expanded_bytes'], package=plan.get('kernel_package'))
    Path(layer['path']).unlink()
    emit('step', step='platform-layer', state='done', **installed)
    kernel_version(target)
    sync_entries(target, boot_mount)
    name = check_entry(boot_mount, plan['root']['partuuid'], entry['devicetree'])
    emit('step', step='boot-entry', state='done', entry=name)
    # The system just installed is what starts next, as on a PC after installing an OS.
    emit('step', step='boot-default', state='done', default=set_default(target, boot_mount))
    ready = plan.get('ready')
    if ready and not plan.get('disk_file'):
        announce_ready(target, ready, evidence)
    record = plan.get('disk_file')
    if record:
        # A disk file on the computer (install --disk) says which device and system it was made for.
        write_text(boot_mount / 'orchard/disk.json', json.dumps(record, sort_keys=True) + '\n')
        # At shutdown, once the root is read-only, the disk is let go: the computer then knows the
        # system shut down, not that the cable dropped (orchard-disk-usb, SIGUSR1).
        hook = target / 'usr/lib/systemd/system-shutdown/orchard-disk'
        write_text(hook, DISK_SHUTDOWN)
        hook.chmod(0o755)


def install(plan, stream):
    disk = plan['disk']['path']
    if os.geteuid() != 0:
        raise InstallError('not-root', 'The installer must run as root')
    account = plan.get('account')
    secrets = read_secrets(SECRETS, account) if account and (account['password'] or account['pin']) else None
    info, partitions, free = read_gpt(disk)
    check_plan(plan, info, partitions, free)
    check_quiet(disk, partitions)
    emit('step', step='check', state='done')
    mounts = []
    run('blockdev', '--setrw', disk)
    try:
        numbers = write_table(disk, plan, partitions)
        emit('step', step='partitions', state='done')
        root_node = node(disk, numbers[plan['root']['partuuid']])
        if plan['boot']['create']:
            boot_node = node(disk, numbers[plan['boot']['partuuid']])
            run('blockdev', '--setrw', boot_node)
            make_fat32(boot_node, plan['boot']['blocks'], info['sector'], int(plan['boot']['fs_uuid'], 16))
            emit('step', step='format-boot', state='done')
        else:
            boot_node = node(disk, plan['boot']['number'])
            run('blockdev', '--setrw', boot_node)
        run('blockdev', '--setrw', root_node)
        run('mke2fs', '-t', 'ext4', '-b', '4096', '-m', '0', '-U', plan['root']['fs_uuid'],
            '-L', plan['root']['label'], '-E', 'nodiscard,lazy_itable_init=0,lazy_journal_init=0',
            root_node, timeout=300)
        emit('step', step='format-root', state='done')
        TARGET.mkdir(parents=True, exist_ok=True)
        run('mount', '-t', 'ext4', root_node, str(TARGET))
        mounts.append(TARGET)
        emit('step', step='extract-root', state='started', total=plan['image']['bytes'])
        result = extract(stream, TARGET, size=plan['image']['bytes'], sha256=plan['image']['sha256'],
                         expanded_limit=plan['root']['blocks'] * info['sector'],
                         compression=plan['image'].get('compression', 'zstd'))
        emit('step', step='extract-root', state='done', **result)
        boot_mount = TARGET / 'boot'
        boot_mount.mkdir(exist_ok=True)
        run('mount', '-t', 'vfat', boot_node, str(boot_mount))
        mounts.append(boot_mount)
        for name, fs in (('proc', 'proc'), ('sys', 'sysfs'), ('dev', 'devtmpfs')):
            point = TARGET / name
            point.mkdir(exist_ok=True)
            run('mount', '-t', fs, name, str(point))
            mounts.append(point)
        replaced = (plan.get('remove') or {}).get('partuuid')
        present = {p['partuuid'] for p in partitions if p['partuuid'] != replaced}
        finish(plan, TARGET, present, secrets)
        secrets = None
    finally:
        for point in reversed(mounts):
            subprocess.run(['umount', str(point)], capture_output=True, timeout=60)
        subprocess.run(['sync'], timeout=120)
        try:
            nodes = [node(disk, p['number']) for p in read_gpt(disk)[1]]
        except Exception:  # keep the original error; fence what still exists
            nodes = [str(path) for path in Path('/dev').glob(Path(disk).name + 'p*')]
        for path in (disk, *nodes):
            subprocess.run(['blockdev', '--setro', path], capture_output=True, timeout=15)
    emit('finished', root=plan['root']['partuuid'], boot=plan['boot']['partuuid'])


def main(argv):
    disk = os.environ.get('ORCHARD_INSTALL_DISK', DEFAULT_DISK)
    try:
        if argv[1:] == ['inspect']:
            wait_for_storage()
            inspect(disk)
        elif len(argv) == 3 and argv[1] == 'finish':
            # Inside the new root, which the host has written and mounted (the install system).
            plan = json.loads(Path(argv[2]).read_text())
            account = plan.get('account')
            secrets = read_secrets(SECRETS, account) if account and (account['password'] or account['pin']) else None
            finish(plan, Path('/'), set(plan['present']), secrets)
            emit('finished', root=plan['root']['partuuid'], boot=(plan['boot'] or {}).get('partuuid'))
        elif len(argv) == 3 and argv[1] == 'run':
            wait_for_storage()
            install(json.loads(Path(argv[2]).read_text()), sys.stdin.buffer)
        else:
            raise InstallError('usage', 'usage: install_device.py inspect | run PLAN.json < ROOT | finish PLAN.json')
    except InstallError as error:
        emit('error', code=error.code, detail=str(error))
        return 1
    except Exception as error:  # report, never hide, unexpected failures
        emit('error', code='unexpected', detail=f'{type(error).__name__}: {error}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
