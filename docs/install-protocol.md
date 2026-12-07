# Install protocol

How an installer on the computer drives the install system on the device over
raw USB: no network, no SSH, no keys, no drivers. The receiver on the device
is `orchard-install-usb` from `install-tools.tar.gz`; the host is the `orchard`
command and the graphical installer (OrchardLinux/tools, `crates/usb`).

Status: draft, protocol version 1. Covers GPT disks (64-bit boards) and LwVM
disks (32-bit boards, [below](#lwvm-disks)); nothing of the LwVM part has run
on a device.

## The boot it talks to

The host boots the release's kernel with the install add-on appended to its
initrd, as today (`install_direct.add_on`). The add-on needs only:

- `install/ecid`: the device the host means, checked by the receiver;
- `install/disk` and `install/orchard-disk-usb`, only for an install into a
  disk file on the computer (`install --disk`): the hook starts
  `orchard-disk-usb` on its own interface ([disk-protocol.md](disk-protocol.md)),
  the receiver takes the disk it attaches (`/run/orchard/disk`, waiting up to
  120 s for the host to serve it) instead of the internal one, and after
  `done` the device restarts instead of starting the new root;
- the programs and files of the architecture's install-tools archive. The
  ARMv7 archive also carries `storage-fence`.

`authorized_keys` and `host_key` are optional: an install over raw USB needs
neither. A P105 resize recovery transaction puts its single generated Ed25519
public key in `install/authorized_keys`, as a root-owned regular file with mode
0600 and one newline-terminated `ssh-ed25519 BASE64` line without a comment.
The host retains the private key. Ordinary install add-ons omit the file and
remain unchanged.

The install system starts, in this order (`boot/initramfs/install/run`):

1. on P105AP, `storage-fence` runs synchronously and proves the SFTL disk and
   every registered partition read-only, stable and unmounted. A missing or
   failed fence stops the install boot before configfs is mounted;
2. the receiver applies the live-ADT and protected-add-on identity rule, then
   atomically publishes `/run/orchard/identity.json`. Only then does it write
   its FunctionFS descriptors;
3. the USB gadget with the receiver's interface, serial console and USB
   network, in one configuration. P105AP stops before binding when the
   receiver or identity record is absent. Other boards may bind without a
   receiver after 5 seconds so serial and SSH remain available. The receiver
   answers `Info` as soon as the host has selected its interface;
4. before configfs, P105AP checks a supplied transaction key and copies it into
   the root account. A malformed, linked, multiply linked, wrongly owned or
   wrongly mode-set key stops that recovery before the gadget exists. Other
   boards retain their existing optional authorized-keys copy;
5. in the background, Dropbear for debugging: with the add-on's `host_key`
   when there is one, else `-R` (host key made on the first SSH connection,
   not at boot). Without `authorized_keys` it lets no one in; the serial
   console works once the gadget has passed its gates and bound. The P105
   resize host learns that generated host key only after the gadget serial and
   receiver `Info` bind the expected ECID, board and boot ID.

A host waits for nothing but the receiver: no SSH, no DHCP, no host key.

## Finding the receiver

| | |
|---|---|
| USB ID | `05ac:4146` (product string `Orchard Install`) |
| Serial number string | `ECID:<hex> BOOT:<boot id> BOARD:<board>`, as today |
| Interface | class `0xff`, subclass `0x4f`, protocol `0x01`, one bulk OUT and one bulk IN endpoint |

The interface is vendor-specific, so macOS, Linux and Windows (WinUSB) let a
user-space host claim it without a driver. The host checks the ECID in the
serial number before claiming it, and again in `Info`.

The serial number repeats the add-on's ECID. Normally `Info.ecid` is the
device's own, which the receiver reads from the live Apple device tree (the
MTD named `adt`, `/chosen/unique-chip-id`, as the recovery's `identity.py`).
P105AP's valid ADT may have one `chosen` node without that property, and the
ARM32 m1n1 route does not yet publish its live ADT as an MTD. In either case,
the receiver uses the protected ECID bound into this unit's one-boot add-on.
The host obtains that ECID from the selected DFU unit before it assembles the
add-on. A malformed or ambiguous readable ADT is refused. If the ADT carries
an ECID, it has to match `install/ecid`. Every other board requires its live
ADT identity. An
identity failure leaves the receiver `failed` with `wrong-device` from the
start and answers every request but `Info` with `wrong-device`. P105AP's boot
hook sees the missing identity record and refuses to bind that failed receiver.

After the P105 storage fence succeeds, the receiver applies this rule and
publishes `/run/orchard/identity.json` as an exclusive, root-owned `0600`
regular file before it exposes FunctionFS descriptors. The record has exactly
`profile`, numeric `ecid` and canonical `boot_id`. It binds the host-selected
unit to the current kernel boot ID. It proves the same one-boot add-on and
recovery boot as the direct USB receiver; when no ADT MTD exists it is not an
independent device-side ECID measurement.

### Sessions

After claiming the interface, the host selects its alternate setting 0
(`SET_INTERFACE`). That, like a new configuration or a replug, starts a fresh
session on the device: anything half-sent before is dropped, a transfer in
progress is cut (a cut stream becomes `stream-incomplete`), and events
queued for the old session are discarded. The phase and staged files stay.
A host that re-attaches after a lost link does the same.

The device reads whole transfers and takes the messages out of them, so the
host may split or combine messages in its transfers however it likes (a header
and its payload in one transfer, several messages in one, or a message over
several) and needs no zero-length packets. P105 and P105AP use 16 KiB OUT read
requests and the host keeps each transfer below that bound. Other boards keep
the protocol-sized OUT request.
Every message the device sends is one transfer that ends in a short packet
(a JSON payload is padded with one space when header and payload would fill
whole 64-byte packets), so a host reading into a large buffer gets each
message without waiting for the next one.

## Framing

Every message, in both directions, is an 8-byte header and a payload:

| Offset | Size | Field |
|---|---|---|
| 0 | 1 | type |
| 1 | 1 | flags, 0 |
| 2 | 2 | reserved, 0 |
| 4 | 4 | payload length, little-endian, at most 1 MiB (1,048,576) |

Payloads are UTF-8 JSON objects, except `Data`, which is raw bytes.

- A header with a non-zero flag or reserved field, a longer payload, type
  `0x00` or a device-to-host type (`0x80` and up) is refused with `protocol`;
  the framing is lost, so the receiver drops what it was doing and ignores
  everything until a fresh session (see Sessions).
- A host-to-device type this version lacks (`0x07` to `0x7f`) is answered with
  `unknown-request`; its payload is skipped and the framing kept.
- A payload that isn't a JSON object, or `Data` outside a transfer, is
  refused with `protocol`; the framing is kept.
- Any message but `Data` inside a transfer is refused with `protocol` and
  cuts the transfer (one answer for both).

The host sends one request at a time and reads until its answer (`Ok` or
`Error`). `Event`s may arrive at any time, before and between answers; the
host reads the IN endpoint continuously.

| Type | Direction | Name | Payload |
|---|---|---|---|
| `0x01` | host → device | `Info` | `{}` |
| `0x02` | host → device | `Inspect` | `{}` |
| `0x03` | host → device | `Put` | `{"name", "bytes", "sha256"}`, then `Data` |
| `0x04` | host → device | `Plan` | the install plan |
| `0x05` | host → device | `Stream` | `{"bytes", "sha256"}`, then `Data` |
| `0x06` | host → device | `Data` | raw bytes |
| `0x81` | device → host | `Ok` | the request's result |
| `0x82` | device → host | `Error` | `{"code", "message"}` |
| `0x83` | device → host | `Event` | `{"event", ...}` |

`Put` and `Stream` announce a transfer and are answered with `Ok` (`{}`) once
the device is ready; the host then sends exactly `bytes` bytes as `Data`
messages, and the device answers once more, with `Ok` after the last byte has
been written and its SHA-256 checked, or `Error`. A transfer of 0 bytes gets
both answers at once. `Data` beyond the announced size is refused with
`protocol` and cuts the transfer.

## Requests

### Info

Answered in every state, also while the device is finishing:

```json
{"protocol": 1, "ecid": "1a2b3c4d5e6f", "board": "j71b", "boot_id": "…",
 "phase": "planned", "plan_sha256": "…", "staged": ["platform.tar.gz"],
 "stream": null, "record": null, "error": null}
```

`board` is the board as in the serial number (the device tree's first
`compatible` without `apple,`); `ecid` is lowercase hex without padding, or
`null` when it couldn't be read. `staged` lists the files `Put` staged that
are still there (the finishing program deletes the ones it consumes).
`plan_sha256` is optional for protocol-1 compatibility. A receiver that
provides it includes the SHA-256 of the exact `Plan` payload in `planned`,
`stream-incomplete`, `finishing` and `done`. It is absent in `ready` and
`failed`.

The host checks `protocol` first and stops on a version it doesn't speak. A
device that receives a request it doesn't know answers `unknown-request`.

`phase` is one of:

| Phase | Meaning | Host may send |
|---|---|---|
| `ready` | nothing written yet | `Inspect`, `Put`, `Plan` |
| `planned` | the partition table is written | `Put`, `Stream` |
| `stream-incomplete` | a stream was cut off or didn't verify; no image is accepted | `Stream`, from the start |
| `finishing` | the image verified; the device finishes by itself | `Info` |
| `done` | installed; `record` is set | `Info` |
| `failed` | stopped; `error` is `{"code", "message"}` | `Info`, `Inspect` |

`Info` is allowed in every phase. Anything not in the table is answered
with `bad-state`. `stream` is `{"written", "bytes"}` while streaming, else
`null`.

### Inspect

Read-only. The disk and every partition on it, as the device reads them:

```json
{"disk": {"path": "/dev/nvme0n1", "sector": 4096, "first": 6, "last": 31249994, "bytes": 128000000000,
          "table_sha256": "…"},
 "partitions": [{"number": 1, "start": 6, "blocks": 30000000, "name": "Container",
                 "type": "…", "partuuid": "…", "fs": "apfs", "fs_uuid": null, "label": null}],
 "free": [{"start": 30000006, "blocks": 1249989}]}
```

This is `install_device.py inspect`'s `layout`, plus `disk.bytes`; `fs`,
`fs_uuid` and `label` come from each partition's first 4 KiB as
`install_direct.probe` reads them (`ext4`, `vfat`, `apfs` or `null`). The
disk is the internal one (`nvme<N>n1`, or `asp<N>n1` on A7-A8X), waited for
up to 30 seconds; a disk without a GPT, or a GPT whose checksums are wrong,
answers `disk`. Whether
there is room, and for what, is `install_layout.py`'s decision on the host,
which the `orchard` command mirrors. iOS's used space inside APFS is not visible here.

### Put

Stages one file in `/run/orchard` under `name`: a plain file name (letters,
digits, `.`, `-`, `_`, at most 100 characters, not starting with `.`), never
a path. Names ending in `.part` and the receiver's own files (`done`,
`plan.json`, `plan-intent.json`, `completion.json`, `inspection-required.json`,
`timeline`, `os-release`, `root.map`, `write.log`,
`finish.log`, `install.log`, `install-usb.log`, `install_device.py`,
`boot-entries`, `identity.json`, `receiver-state.json`) are refused with `bad-name`. Files are written `0600`,
root's; a second `Put` of the same name replaces it. A file that doesn't fit
in the device's memory is refused with `too-large`. The second answer is
`{"name", "bytes"}`. Allowed when `ready` or `planned`.

The names are the CLI's: `platform.tar.gz` (the plan's `layer`),
`firmware.tar.gz` (`firmware`), the kernel package under its own file name
(`kernel_package`), and `secrets.json`. `secrets.json`
(`{"password", "pin"}`) must be staged whenever the plan has an `account`:
`Stream` refuses with `missing-file` without it. The finishing program reads
and deletes it, the receiver deletes it after the finishing step in any case,
the receiver itself never reads it, and neither secret ever appears in an
event, an error or a log.

### Plan

The install plan, version 2, exactly as `install_layout.plan` makes it:
`disk` (path, sector, `table_sha256`), `remove`, `boot`, `root`, `image`,
`layer`, `entry`, `firmware`, `account`, and optionally `kernel_package`.
`account` may carry `ssh_keys`, the public keys the new user may sign in
with (`ssh-ed25519 …` lines); without them the installed system takes no SSH
logins until access is added later. The whole plan is one message, so at
most 1 MiB.

Files are named as the CLI names them, each staged by `Put` under the plan
path's file name:

```json
"layer": {"path": "/run/orchard/platform.tar.gz", "bytes": 0, "sha256": "…", "expanded_bytes": 0},
"firmware": {"path": "/run/orchard/firmware.tar.gz", "bytes": 0, "sha256": "…"},
"kernel_package": {"path": "/run/orchard/linux-orchard-….pkg.tar.zst", "base": "pacman",
                   "bytes": 0, "sha256": "…", "version": "…"}
```

`firmware` may be `null`. `kernel_package` is the shape `install_direct.kernel_package`
builds (`base` is `pacman` or `apk`, the root's package manager); without it
the finishing program installs the platform layer's files, as today. Every
`path` must be `/run/orchard/<plain name>`, else `plan-mismatch`.

`image` is the root image's `{"bytes", "sha256", "expanded_bytes"}` plus
`map`, the content of the release's `root.map.json` as it is:

```json
"map": {"format": 1, "block_size": 4096, "blocks": 2000000, "restored_bytes": 3000000000,
        "ranges": [[0, 1024], [32768, 2048]]}
```

`ranges` are `[start, count]` runs of 4 KiB blocks of the partition, in
stream order and ascending. The device turns them into `orchard-write`'s map
itself (`/run/orchard/root.map`, as `service.py` does); a map without
`block_size` 4096 and `ranges` is a `plan-mismatch`.

Allowed when `ready`. The device checks the plan against the live table
before it changes anything (`install_device.check_plan`): the table must
still match `table_sha256` and `sector`, `disk.path` must be the device's
disk, new partitions lie only in free space or the one replaced Linux
partition, and APFS and every non-Linux partition stay untouched. A plan for
an LwVM disk is checked and carried out as [LwVM disks](#lwvm-disks) says.
Then it writes both copies of the new table as `install_direct.new_tables`
computes them, waits for the partition nodes, reads the table back, writes
the empty FAT32 boot filesystem when the plan creates the boot partition,
answers `Ok` with the new partitions' nodes (`{"root": "/dev/nvme0n1p5",
"boot": "/dev/nvme0n1p4"}`), and is `planned`. A mismatch answers
`layout-changed`, `plan-mismatch` or `plan-version` and changes nothing; the
host inspects again. A disk error while writing makes the device `failed`
(`disk`): the table may be half written, and only a fresh boot and inspect
are safe.

The plan is kept in `/run/orchard/plan.json`, `0600`, with `present` added:
the PARTUUIDs that stay on the disk, which the finishing program needs.
The receiver hashes the exact `Plan` payload before it answers. On P105AP it
also atomically replaces protected `receiver-state.json` with the accepted
digest and `planned` phase, then syncs the file and directory before the
`Plan` `Ok` can be sent.

### Stream

The root image (`root.blocks.zst` with the map from the plan's `image`) into
the new root partition, verified while it is written, through `orchard-write`
as today. Allowed when `planned` or `stream-incomplete`. `bytes` and
`sha256` must be the plan's `image`, else `plan-mismatch`. Before anything is
written, every file the plan names (`layer`, `firmware`, `kernel_package`)
must be staged, and `secrets.json` too when the plan has an `account`, else
`missing-file` naming the file; a map that reaches past the root partition
answers `too-large`.

If the link drops, a fresh session starts, or the host stops before the last
byte, the phase becomes `stream-incomplete`: a zstd stream can't resume
mid-way, so the host sends `Stream` again from byte 0. The receiver starts
`orchard-write --resume TARGET MAP BYTES SHA256` for every attempt. The writer
decodes and hashes the complete stream again, compares each expanded 4 KiB
unit with the target, skips matching units, and writes changed units in runs
of at most 64 KiB. It flushes after at most 16 MiB of changed data and once
at completion. The declared compressed length and SHA-256 must still match.
Bytes that don't match `sha256` leave it `stream-incomplete` (answer
`sha-mismatch`); a writer that fails on good bytes makes it `failed` (`disk`).

On success, `/run/orchard/write.log` contains the writer's JSON result. `bytes`
is the compressed input length. `compared_bytes`, `skipped_bytes`, and
`written_bytes` count expanded image data. `read_ops` and `write_ops` count
target I/O calls, while `flushes` counts successful `fsync` calls. `total_s`,
`read_s`, `write_s`, and `flush_s` report elapsed seconds for the whole write
and its target I/O work. These are internal diagnostics; the `Stream` answer
remains `{"bytes", "sha256"}`.

After the last byte the device checks the image's SHA-256 and answers `Ok`
(`{"bytes", "sha256"}`). The device then enters `finishing`: filesystem identity and size
(`tune2fs`, `resize2fs`), the mounts, then the finishing program of today's
installs inside the new root (`install_device.py finish`, from the add-on):
firmware, account, kernel package or platform layer, boot entry; then unmount
and sync. No command from the host runs on the device. When it is done the
phase is `done`; after the `done` event has gone out (at most 2 seconds) the
receiver writes `/run/orchard/done`, and the device boots into the installed
system, which shows up under its own USB identity (`05ac:4145`).

On P105AP, a lost session during `finishing` requests cancellation. The worker
stops at its next storage boundary, unmounts every installed filesystem and
refences the parent plus each partition before that session ends. The phase
returns to `stream-incomplete`, so a reconnect sends the image from the start
after the receiver admits the saved Plan again. Cleanup has a 30-second bound.
A worker that misses it leaves protected inspection-required evidence and can
open no later write window. A completion already committed after unmount and
refence remains in `completion.json` and `Info.record` for the next session.
Session cleanup waits for the worker to publish its final phase and stop, so
the first reconnecting `Info` can publish `/run/orchard/done` for that commit.

## Events

```json
{"event": "heartbeat", "phase": "planned"}
{"event": "stream", "written": 104857600, "bytes": 745000000}
{"event": "step", "step": "account"}
{"event": "done", "plan_sha256": "…", "record": {…}}
{"event": "failed", "code": "…", "message": "…"}
```

- `heartbeat`: every second, in every phase. A host that hears nothing for 5
  seconds treats the link as lost and re-attaches; the device keeps going.
- `stream`: at least every 64 MiB and every second while streaming.
- `step`: when a finishing step starts, in this order: `filesystem`,
  `firmware` (only with `firmware`), `account` (only with `account`),
  `kernel` (the kernel package, or the platform layer's files), `entry`,
  `sync`.
- `done` and `failed`: once, at the end; `Info` keeps reporting them.

The `done` event repeats the accepted `plan_sha256`. Older protocol-1 hosts
may ignore that additional field.

## The completion record

`Info.record` and the `done` event, what the host keeps about the install:

```json
{"root_partuuid": "…", "boot_partuuid": "…", "entry": "omarchy-a-1a2b3c4d-7.0.0",
 "os": {"id": "omarchy-a", "name": "Omarchy", "version": "0.4.0"},
 "image_sha256": "…", "layer_sha256": "…"}
```

`entry` is the boot entry the finishing program wrote (its file name in
`/loader/entries` without `.conf`); `os` is the new root's `os-release`
`ID`, `NAME` and `VERSION_ID`, each `null` when missing; the hashes are the
plan's, which the device verified.

## Installed P105 session evidence

Only a Plan with `installed_evidence` exactly `p105-autonomous-v1` carries the
every-boot service. It must name the P105 `/dev/applesftl0` LwVM layout, ext4
root entry 3 and a non-null XBOOTLDR entry 4. The receiver's protected
`identity.json` must name `p105ap` and the current recovery boot. The installed
root must provide `/usr/bin/python3`; a selected Plan fails before finishing
when that dependency is absent. Other LwVM and GPT installs retain the
first-boot `ORCHARD READY` marker. Disk-file installs add no readiness unit.

The selected path unit waits for the release's configured readiness record
under `/run`; its oneshot service remains active for the rest of that boot.

The P105 service reads at most 4096 bytes and accepts one `0644`, singly linked
regular file owned by a non-root user. The JSON object has exactly `boot_id`,
`shell_pid` and `wayland_socket`. It verifies the current kernel boot ID, the
live process and all its UIDs while holding both its pidfd and `/proc` directory
descriptor. It connects to the owned Unix socket below that user's
`/run/user/<uid>` and requires the same socket inode before and after the
connection. It also requires these exact local mounts:

```text
/      /dev/applesftl0p3 ext4
/boot  /dev/applesftl0p4 vfat
```

The root device must have exactly one canonical UUID alias under
`/dev/disk/by-uuid`. The XBOOTLDR device must have exactly one canonical
PARTUUID alias under `/dev/disk/by-partuuid`. Each alias is resolved and
matched to the mounted block device. The service accepts at most 256 entries
from either directory and caps each symlink target at 4096 bytes.

The same Linux boot must expose exactly these m1n1 string properties under
`/proc/device-tree/chosen`:

```text
orchard,m1n1-bls-entry
orchard,m1n1-sftl-map-runs
orchard,m1n1-linux-bytes
orchard,m1n1-initrd-bytes
orchard,m1n1-devicetree-bytes
orchard,m1n1-bls-entry-path
orchard,m1n1-kernel-command-line
```

The count and byte values are canonical positive decimal strings. The BLS
path is the selected file below `/loader/entries`; its UTF-8 value is capped
at 512 bytes. The final kernel command line is capped at the ARM limit of 1023
bytes. Once all checks pass, each serial attempt writes the legacy boot
identity first, then the versioned evidence:

```text
ORCHARD READY <boot-id>
ORCHARD SESSION READY 2 <base64url-without-padding>
```

The second value decodes to canonical, lexically keyed JSON with kind
`orchard.session-ready.v2` and schema 2. The `ready` object carries the boot ID
from the exact readiness file, its byte count, its SHA-256, and its
canonical padded `raw_base64` value. The mount objects carry the device-derived
root filesystem UUID and XBOOTLDR PARTUUID. The `chosen` object contains all
seven properties above. The JSON payload bound is derived from the complete
16 KiB Tools serial-line limit. Validation waits at most 30 seconds; serial
writes have a 2-second bound and repeat twelve times at 5-second intervals. A
failed check suppresses the serial frame.

## Errors

| Code | When |
|---|---|
| `protocol` | malformed header or JSON, payload too large, `Data` without a transfer or beyond it, a request inside a transfer |
| `unknown-request` | a request type this version doesn't have |
| `wrong-device` | the add-on's ECID is not this device's |
| `bad-state` | the request isn't allowed in this phase |
| `bad-name` | a `Put` name that isn't a plain file name |
| `sha-mismatch` | a transfer's bytes don't match its SHA-256 |
| `too-large` | a transfer doesn't fit where it goes |
| `missing-file` | `Stream` before the plan's files, or `secrets.json` for its account, are staged |
| `plan-version` | a plan version the device doesn't know |
| `layout-changed` | the table changed since `Inspect` |
| `plan-mismatch` | the plan would touch something it may not |
| `disk` | reading or writing the disk failed |
| `finish` | a finishing step failed; `message` names it |

Messages are for people; hosts act on codes.

## SSH access later

The install never needs SSH. A user who wants it afterwards gets it two ways:

- at install time, the plan's `account.ssh_keys` (the CLI asks this as its
  last question; the graphical installer may offer the computer's existing
  `~/.ssh/*.pub`);
- after the install, an `orchard` command that signs in once on the installed
  system's USB serial console with the user's password and adds the
  computer's public key. Planned, not built yet.

## LwVM disks

On the 32-bit boards the disk is iOS's flash behind its translation layer
(`applesftl<N>`), partitioned with LwVM: one 4 KiB header at the start and a
copy at the end of the first chunk, up to eight entries, and a map that says
which entry owns each chunk. The host reads and computes headers
(`orchard_formats::lwvm`, as `lwvm.py`); the receiver checks and writes them.

**Inspect** answers the header as it is and what the kernel made of it:

```json
{"disk": {"path": "/dev/applesftl0", "sector": 4096, "bytes": 15938355200, "table": "lwvm",
          "table_sha256": "…", "chunk_bytes": 16777216, "header": "<8192 hex digits>"},
 "kernel": [{"number": 1, "start": 32768, "sectors": 3145728, "fs": null, "fs_uuid": null, "label": null}]}
```

`table_sha256` is the header's hash. Both copies have to agree, carry a right
checksum and name the medium's size, else `disk`. `kernel` lists the
partitions the kernel added, in 512-byte sectors, each probed like a GPT
partition; the kernel's reader skips an entry whose chunks are scattered.

**Plan** has `disk.table` `lwvm`, `remove` `null`, and numbers in `root` and
`boot` (`boot` may be `null`: the entry and its files then go to the root's
own `/boot`, and nothing on the device can start it):

```json
"disk": {"path": "/dev/applesftl0", "sector": 4096, "table": "lwvm", "table_sha256": "…", "header": "<8192 hex digits>"},
"boot": {"create": true, "number": 3, "start": 2461696, "blocks": 131072, "partuuid": "…", "fs_uuid": "1A2B3C4D"},
"root": {"create": true, "number": 4, "start": 2592768, "blocks": 1310720, "partuuid": "…", "fs_uuid": "…", "fs": "ext4", "label": "…"}
```

`start` and `blocks` are where the partition lies on the medium, in sectors.
An entry with `create` false is the one that is there: its number, identity
and kind (Linux for the root, XBOOTLDR for the boot partition) have to be the
header's, without attributes, and the kernel has to show it where the plan
has it. For entries with `create` true the plan carries `disk.header`, the
whole new header. The receiver takes it only if it is the old header with
exactly the planned entries added over free chunks: every entry that was
there, every chunk that was taken and every other byte stay as they are, the
checksum is right, and each new entry owns the planned chunks in order. Else
`plan-mismatch`, and nothing is written.

A plan may split the physical tail from an existing Linux entry when free
space was allocated to it before the install. This form has `root.create`
false and `root.split` true. The boot entry is new:

```json
"boot": {"create": true, "number": 4, "start": 15368192, "blocks": 131072,
         "partuuid": "…", "fs_uuid": "1A2B3C4D"},
"root": {"create": false, "split": true, "number": 3, "start": 9846784,
         "blocks": 5521408, "partuuid": "…", "fs_uuid": "…", "fs": "ext4", "label": "…"}
```

The source must be the final descriptor and have the highest virtual end. It
is an unencrypted Linux entry backed by one contiguous physical extent. The
receiver checks its full pre-split range against the kernel view. At least 8
GiB remains in the root. The boot range is 512 MiB rounded up to whole LwVM
chunks, taken from the physical tail. A partial final root chunk stays with
the root. The inspected table has no existing XBOOTLDR. `boot.fs_uuid` is
exactly eight uppercase hexadecimal characters.

`disk.header` carries the transformed header. The root keeps its descriptor
number, identity, type, name, attributes, virtual start and physical start.
Its virtual end becomes the split point. A zero destination descriptor is
filled with one appended XBOOTLDR entry whose identity matches `boot`. Its
name is `Boot`, its attributes are zero, and its range follows the shortened
root exactly. Only the entry count, checksum, root end, destination descriptor
and moved tail map words may differ from the inspected header. Each tail word
moves from its old root logical number to the boot entry in order. The table
identity, iOS descriptors, every unrelated map word and all remaining bytes
stay exact. A malformed `split` value, unsafe preimage, geometry mismatch or
different emitted byte fails with `plan-mismatch` before either header copy is
written.

Other LwVM boards write the copy at the end of the first chunk first, then the
primary, with a readback after each. P105AP uses the Apple SFTL kernel's
one-boot LwVM updater. The receiver opens the whole parent `O_RDONLY|O_EXCL`
while its block read-only latch and every child remain set. It requires the
frozen 4096-byte-header, 8192-byte-request ABI, exact geometry, the Linux-p3
to-XBOOTLDR-p4 transition and capability flags `0x7f`. `UPDATE` receives the
16-byte compat-stable envelope: an aligned 64-bit pointer, an exact byte count
of 8192, and a zero reserved word. The pointed buffer contains the inspected
header followed by the accepted header. The receiver then requires both copies
to read as the accepted header and a second capability result of exactly
`0xdf`: update-available cleared, update-consumed set, with every readiness and
header flag retained.

Only after that proof does P105 issue one checked partition reread on the same
exclusive descriptor. The kernel has to settle with exactly p1 through p4 and
the planned p3/p4 geometry. The exclusive descriptor closes while the parent
latch remains read-only. The receiver immediately sets every child local latch,
then opens a bounded FAT window: the parent and p4 become writable, p1 through
p3 stay read-only, and only p4 is opened `O_RDWR`. It closes p4 before protected
Plan publication and refences every child before the parent on the response
boundary. Any updater, readback, consumed-state, reread, geometry, FAT or
refence failure publishes inspection-required evidence and cannot report success.

On every LwVM board, `present` in `plan.json` is every entry's identity. In the installed system `/etc/fstab`
names the ext4 root by its filesystem UUID. It names XBOOTLDR by the reviewed
`/dev/applesftl<N>p<entry>` node, with `nofail` and a five-second device timeout,
because blkid reads no LwVM partition table and the FAT UUID link may appear
late or remain absent.

Before the first **Stream**, the receiver discards the planned LwVM root range
through the block device so the flash translation layer records it as
unmapped. On P105 this happens after exact Stream admission has opened the
bounded parent/root/boot write window and before the writer is forked. First it
atomically keeps `root.discard.intent`, then it issues the discard and syncs
the device, and finally it atomically keeps
`root.discarded`. Both versioned records are bound to the accepted plan hash,
inspected header hash, root identity, start, length and sector size. An exact
completion lets a new USB session resume without another discard. An intent
without completion is uncertain and stops the install with `disk` for manual
inspection. A partial record or any field mismatch also stops before a
writer starts. GPT installs use neither record.

These records are recovery-boot state under `/run/orchard`. They remain when
the host process restarts or USB sessions reconnect during that boot. A
device power cycle or recovery reboot loses them and requires a new
**Inspect** followed by a newly accepted **Plan** before any new stream.
On P105, any discard record or ioctl failure refences the disk, atomically
publishes protected `inspection-required.json`, and enters terminal disk
failure. That evidence publication syncs the file and its directory entry; a
publication failure is itself the terminal disk error.

### P105AP write-fence states

The boot-time storage fence hands the receiver a read-only SFTL disk. The
receiver controls each later `BLKROSET` transition for `/dev/applesftl0`:

| State | Parent | Partitions | Entry and exit |
|---|---|---|---|
| fenced | read-only | all read-only | startup, `Inspect`, every refusal, completed Plan, completed image stream and completed finish |
| protected table update | read-only | all read-only | exact p3/p4 split admitted twice, protected intent committed, then one `O_RDONLY|O_EXCL` kernel update, after/after readback, consumed-state proof and one partition reread |
| Plan FAT write | writable | only p4 writable | exact p1-p4 inventory locally fenced, then only p4 opens `O_RDWR`; closes p4 and refences before `Plan` answers |
| install write | writable | planned root and boot writable, every other partition read-only | each image writer and finishing window rechecks the intent, live LwVM hash and exact kernel nodes; cleanup refences all nodes |
| inspection required | untrusted | untrusted | a write or refence result became uncertain; protected evidence is published and no success can follow |

The protected `plan-intent.json` binds the exact Plan bytes, ECID, boot ID,
disk path, preimage hash and proposed LwVM hash. Its file and directory entry
are synced before the updater runs. The second admission and kernel operation
use the exclusive read-only parent descriptor. Header LBAs never enter the
ordinary block-write window. After the checked reread, the receiver sets every
child's local latch while the parent still supplies inherited protection. It
then verifies those latches with the parent writable, lowers only p4, and
opens p4 for direct FAT creation.

The protected `receiver-state.json` binds that same exact Plan digest to the
receiver phase. Plan acceptance atomically writes its initial `planned`
record. Each later move validates the current record, atomically writes the
next phase and digest, syncs its directory entry, then publishes the phase in
memory. `Info` performs the same exact read-only check. A missing record,
changed digest, changed phase, linked file, different owner or mode, or partial
record makes P105AP terminally `failed` with `disk`. An active finisher is
cancelled, unmounted and refenced before that failure is reported. GPT and
other LwVM receivers treat the state file as optional. P105AP checks the
`done` record again before its event and installed-root handoff.

At `Stream`, a reconnect must match the same intent and proposed live header.
The kernel must still expose the planned root and boot at their exact sectors.
Only those partition nodes enter writable state. A protocol refusal, writer
error, short stream, disconnect or orderly receiver exit closes the active
writer, sets and verifies each partition's local read-only flag, then sets and
verifies the parent read-only. This child-first order prevents an inherited
parent flag from hiding a writable child flag. A verified image
is refenced before its final `Ok`; the finishing worker passes the admission
gate again before changing the filesystem. It applies the same cleanup rule
after unmount. A failed refence publishes
`inspection-required.json`, reports `disk`, and suppresses every success.
