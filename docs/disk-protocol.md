# Disk protocol

How a disk file on the computer becomes a block device on the device over
raw USB: no network, no drivers. The device side is `orchard-disk-usb`
(`boot/initramfs/recovery/orchard-disk-usb.c`, shipped in
`install-tools.tar.gz`); the computer's side is `crates/usb/src/disk.rs` in
OrchardLinux/tools. It carries the live root and `install --disk`
([live-root.md](live-root.md)).

Status: version 1. Tested against a real Linux kernel in a VM (a 100 MB
write across a dropped link, read back equal, `e2fsck` clean); not run over
real USB yet.

## How it works

The kernel's network block device (`BLK_DEV_NBD=y` on every platform) takes
any connected socket. `orchard-disk-usb` makes a socket pair, gives the
kernel one end (`NBD_CMD_CONNECT` over generic netlink) and keeps the other.
The kernel's requests come out of that socket in the standard NBD
transmission format; the program sends them to the computer as they are,
and puts the computer's answers back into the socket.

Every request stays with the program until it is answered. When the link
drops, the kernel doesn't notice: its socket stays open, the disk has no
request timeout, so programs that use the disk wait. Once the computer is
back with the same disk, the program sends everything still owed again, in
its order, and carries on. Sending a request twice is safe: a read reads
again, a write writes the same bytes again, and nothing was answered before
the computer had done it.

The program locks itself in memory and marks itself as an I/O flusher
(`PR_SET_IO_FLUSHER`), so it never waits on the disk it serves. It limits
reads and writes to 512 KiB (`max_sectors_kb`), which bounds what waits in
memory while the link is gone, and keeps one 512 KiB buffer for read answers
from session to session. A larger answer (up to the protocol's 32 MiB) grows
that buffer for good; if it can't grow, the device asks for a new session, as
for an answer that makes no sense. A separate thread sets the queue limits
before it publishes `/run/orchard/disk`, since Linux can wait for pending I/O
during these changes and the program must already be able to serve requests.
It never exits while the gadget is up: a FunctionFS function whose ep0 closes
unbinds the whole gadget.

For a root on the disk (`launch --disk`) its `argv[0]` starts with `@`, so
systemd doesn't kill it at shutdown, and `SIGUSR1` makes it let the disk go
(`NBD_CMD_DISCONNECT`): the kernel's disconnect request reaches the
computer, which then knows the system shut down rather than the cable
dropping. A system installed into a disk file has a systemd shutdown hook
(`/usr/lib/systemd/system-shutdown/orchard-disk`) that sends it once the
root is read-only.

## Finding it

| | |
|---|---|
| Interface | class `0xff`, subclass `0x4f`, protocol `0x02`, string `Orchard Disk`, one bulk OUT and one bulk IN endpoint |
| FunctionFS instance | `/dev/usb-ffs/disk` |
| Serial number | the gadget's; when it names an ECID, the computer checks it against the device it means |

The interface sits beside the gadget's others (serial, USB network, the
install receiver) in one configuration.

## Sessions

The computer claims the interface and selects alternate setting 0
(`SET_INTERFACE`). That, like a new configuration or a replug, starts a
fresh session: whatever was half-sent in the old one is dropped. The
computer then sends Hello; the device answers; then requests and answers
flow until the link goes.

Hello, computer to device, 32 bytes:

| Offset | Size | Field |
|---|---|---|
| 0 | 4 | `ORDK` |
| 4 | 4 | version, little-endian: 1 |
| 8 | 8 | disk size in bytes, little-endian: whole 4096-byte blocks |
| 16 | 16 | disk id: the disk file's GPT disk GUID |

The answer, device to computer, 32 bytes:

| Offset | Size | Field |
|---|---|---|
| 0 | 4 | `ORDK` |
| 4 | 4 | version, little-endian: 1 |
| 8 | 4 | status, little-endian |
| 12 | 4 | transport flags, little-endian: bit 0 requests bounded USB OUT chunks |
| 16 | 16 | the id of the disk the device has, zero before the first |

| Status | Meaning |
|---|---|
| 0 | attached: the device serves this disk (attached now, or the one it had) |
| 1 | the device already has another disk; nothing more happens in this session |
| 2 | the device has this disk with another size; nothing more happens |
| 3 | not attached: not whole blocks, another version, or the kernel refused it (the device's log says) |

The first Hello the device takes decides its disk for the rest of the boot.

Either side may end a session; the computer only notices when its link
fails. When requests wait on the device and nothing has come from the
computer for 15 seconds (an answer lost on the way), or the computer's
answer makes no sense (bad magic, or a handle nothing is owed under), the
device halts its bulk IN endpoint. The computer's waiting read fails with a
stall, and it starts a new session as above; until then the device drops
whatever the computer still sends, so the rest of an answer is never taken
for a Hello. It clears the halt when the new session's Hello arrives, and
sends everything still owed again. Over the test socket the device shuts its
sending side instead. If the IN endpoint can't be halted because a request to
the computer is still going out on it, the device's USB controller isn't
sending: the device logs that once.

## Requests and answers

After an attached answer, the device sends NBD requests and the computer
answers them, both exactly as the NBD protocol's transmission phase defines
them (big-endian):

- a request: magic `0x25609513`, command flags (16 bits), type (16 bits),
  handle (64 bits), offset (64 bits), length (32 bits), then a write's data;
- an answer: magic `0x67446698`, error (32 bits, 0 or an errno), handle
  (64 bits), then a successful read's data.

| Type | | The computer |
|---|---|---|
| 0 | read | reads the range from the file |
| 1 | write | writes it; with the FUA flag (1), on the disk before answering |
| 2 | disconnect | syncs the file and ends; no answer |
| 3 | flush | syncs the file to the disk (`F_FULLFSYNC` on macOS) |
| 4 | trim | gives the range back to its filesystem where it can (punches a hole); always answered 0 |
| other | | answers `EINVAL` (22), as for a range outside the disk |

The computer accepts lengths up to 32 MiB, even for a trim that carries
no data. The device sets the NBD queue's `discard_max_bytes` to 32 MiB
so Linux splits larger ranges. If the kernel still sends a larger trim,
the device answers it locally with `EINVAL` (22) and keeps serving the disk.

The computer answers in the order requests came. By default each request and
each answer is one USB transfer: 28 or 16 bytes plus whole blocks never
fill their last packet, so a read on either side ends with the transfer and
no zero-length packets are needed. A larger message may arrive over several
reads; both sides parse a byte stream.

The device sends a request, and reads an answer, in pieces of at most two
memory pages (8 KiB with 4 KiB pages): FunctionFS copies each transfer through
one contiguous kernel buffer, which a device with little or fragmented memory
can't get for half a mebibyte. Every piece but the last is whole packets, so
the computer's read goes on over them and still ends with the message. When
FunctionFS has no buffer for a piece (`ENOMEM`), the device waits a few
milliseconds and sends or reads the same piece again, in the same session. A
read the computer ends at its timeout keeps the bytes it got.

When the device advertises bit 0 in its Hello reply, the computer sends each
answer as USB OUT chunks below the device's 16 KiB read size. Full 8176-byte
chunks end with a short packet at 64-, 512-, and 1024-byte bulk packet sizes.
A nonempty final chunk that ends on a bulk packet boundary is followed by a
zero-length packet so the outstanding read can complete. Chunk boundaries
carry no protocol bytes. A zero flags word keeps the original transfer
behavior. The computer ignores unknown bits.

## Tests

`orchard-disk-usb --test DIR` takes the computer on the Unix socket
`DIR/socket` (one connection per session) and plays the kernel's side on
`DIR/nbd`; `tests/test_disk_usb.py` drives it. With `--kernel` it attaches
the real network block device instead, for a check as root in a Linux VM.
