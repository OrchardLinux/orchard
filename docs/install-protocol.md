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
  `done` the new root starts from that disk, which the host goes on serving;
- the programs and files of `install-tools.tar.gz`, unchanged.

`authorized_keys` and `host_key` are optional: an install over raw USB needs
neither.

The install system starts, in this order (`boot/initramfs/install/run`):

1. the receiver, on a FunctionFS instance: it writes its interface's
   descriptors before the gadget binds;
2. the USB gadget with the receiver's interface, serial console and USB
   network, in one configuration. If the receiver isn't up within 5 seconds,
   the gadget binds without it; serial and SSH still come up. The receiver
   answers `Info` as soon as the host has selected its interface;
3. in the background, Dropbear for debugging: with the add-on's `host_key`
   when there is one, else `-R` (host key made on the first SSH connection,
   not at boot). Without `authorized_keys` it lets no one in; the serial
   console always works.

A host waits for nothing but the receiver: no SSH, no DHCP, no host key.

## Finding the receiver

| | |
|---|---|
| USB ID | `05ac:4146` (product string `Orchard Install`) |
| Serial number string | `ECID:<hex> BOARD:<board> ID:<hash>`; `BOOT:<boot id>` replaces `ID` only as a fail-open fallback |
| Interface | class `0xff`, subclass `0x4f`, protocol `0x01`, one bulk OUT and one bulk IN endpoint |

The interface is vendor-specific, so macOS, Linux and Windows (WinUSB) let a
user-space host claim it without a driver. The host checks the ECID in the
serial number before claiming it, and again in `Info`.

The serial number repeats the add-on's ECID. Normally `Info.ecid` is the
device's own, which the receiver reads from the live Apple device tree (the
MTD named `adt`, `/chosen/unique-chip-id`, as the recovery's `identity.py`).
On the 32-bit boards (A4 to A6) a valid ADT may have one `chosen` node
without that property, and the 32-bit m1n1 route does not yet publish its live
ADT as an MTD. In either case, the receiver uses the protected ECID bound into
this unit's one-boot add-on.
The host obtains that ECID from the selected DFU unit before it assembles the
add-on. A malformed or ambiguous readable ADT is refused. m1n1 publishes the
MTD rounded up to a page (16 KiB on arm64), so the tree ends within its last
16 KiB; what follows the tree there is not read. If the ADT carries
an ECID, it has to match `install/ecid`. The 64-bit boards always require their
live ADT identity. An
identity failure leaves the receiver `failed` with `wrong-device` from the
start and answers every request but `Info` with `wrong-device`.

Before the recovery USB gadget is bound, `identity.py` applies the same 32-bit
rule and publishes `/run/orchard/identity.json`. The add-on ECID must be a
protected root-owned regular file. The record binds the host-selected unit to
the current kernel boot ID. It proves the same one-boot add-on and recovery
boot as the direct USB receiver; when no ADT MTD exists it is not an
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
several). A read completes only when it is full or a short packet arrives, so a
message whose length is an exact multiple of the endpoint's packet size ends
with a zero-length packet (tools#261, #268). The 32-bit boards use 16 KiB OUT
read requests, because their DWC2 USB controller loses framing with larger
ones, and the host keeps each transfer below that bound. The 64-bit boards keep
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
- A host-to-device type this version lacks (`0x08` to `0x7f`) is answered with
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
| `0x07` | host → device | `Read` | `{"partition", "offset", "bytes"}` |
| `0x08` | host → device | `Prewritten` | `{"bytes", "sha256"}` |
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
 "phase": "ready", "staged": ["platform.tar.gz"], "stream": null, "record": null, "error": null,
 "features": ["erase", "read", "prewritten", "in-place", "u-boot", "own-finish", "lwvm-erase"]}
```

`board` is the board as in the serial number (the device tree's first
`compatible` without `apple,`); `ecid` is lowercase hex without padding, or
`null` when it couldn't be read. `staged` lists the files `Put` staged that
are still there (the finishing program deletes the ones it consumes).
`features` names what the receiver does beyond this version's first form:
`erase`, a plan's `erase` (see [Plan](#plan)); `read`, the `Read` request
(see [Read](#read)); `prewritten`, the `Prewritten` request (see
[Prewritten](#prewritten)); `in-place`, a plan whose partitions stay where they
are, `u-boot`, one whose entry has the loader `u-boot`, `own-finish`, one
whose `finish` is `own` (see [Plan](#plan)), and `lwvm-erase`, a plan that
gives Linux a whole LwVM disk (see [LwVM disks](#lwvm-disks)). A receiver without the field has none; the host sends
no plan or request that needs one it lacks.

The host checks `protocol` first and stops on a version it doesn't speak. A
device that receives a request it doesn't know answers `unknown-request`.

`phase` is one of:

| Phase | Meaning | Host may send |
|---|---|---|
| `ready` | nothing written yet | `Inspect`, `Read`, `Put`, `Plan` |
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

### Read

Read-only. `bytes` bytes (1 to 262,144) at `offset` in partition
`partition` (its number as `Inspect` reports it), answered with
`{"partition", "offset", "bytes", "data"}`, `data` being the bytes as
lowercase hex. Only an APFS partition of a GPT disk is read (one whose first
block is a container superblock, `NXSB`), or on an LwVM disk a partition with
an HFS+ volume header (iOS's System), only inside it, and only while
`ready`: before a plan changes anything, also before a plan's `erase` deletes
iOS. Anything else answers `bad-read` (or `bad-state` after `ready`).

The host copies the phone's own firmware files with it, the ones a firmware
recipe's `unit` section lists ([firmware-recipes.md](firmware-recipes.md#the-phones-own-files)):
its APFS and HFS+ readers run on the host, over these blocks, so the install
system needs no filesystem code of its own. The files go into the staged
`firmware.tar.gz` with the board's firmware.

### Put

Stages one file in `/run/orchard` under `name`: a plain file name (letters,
digits, `.`, `-`, `_`, at most 100 characters, not starting with `.`), never
a path. Names ending in `.part` and the receiver's own files (`done`,
`plan.json`, `timeline`, `os-release`, `root.map`, `write.log`,
`finish.log`, `install.log`, `install-usb.log`, `install_device.py`,
`boot-entries`) are refused with `bad-name`. Files are written `0600`,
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
`layer`, `entry`, `firmware`, `account`, and optionally `kernel_package`,
`erase` and `finish`.
`finish` is `"own"` for a system that finishes itself (a release whose
`[install] base` is `none`: see [A system that finishes
itself](#a-system-that-finishes-itself)); anything else but `null` is a
`plan-mismatch`. `usb_debugging` (`{"key": "…"}`, this computer's adb public
key) is there where the release's `access` is `adb` and the user allowed it;
the receiver passes it on in `plan.json` as it is.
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
builds (`base` is `pacman`, `apk`, `dpkg` or `rpm`, the root's package manager); without it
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
partition, and APFS and every non-Linux partition stay untouched, except
those the plan's `erase` names. `erase` is sent only after the user approved
erasing iOS to give the system the whole disk (the installers' "Use the whole
iPad instead"): a list of `{"number", "partuuid", "start", "blocks"}`, each
exactly as `Inspect` reported it. Those partitions are deleted from the table,
which itself stays (as [Removing iOS](remove-ios.md) does by hand), and their
ranges join the free space next to them for the new partitions. A plan for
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

A phone whose maker's table must stay as it is (feature `in-place`) gets a plan
whose `root`, and `boot` if it has one, keep their place: `"create": false`
with `number`, `name`, `start`, `blocks` and `partuuid` exactly as `Inspect`
reported them, `remove` `null` and no `erase`:

```json
"boot": {"create": false, "number": 24, "name": "cache", "start": 1294336, "blocks": 409600,
         "partuuid": "…", "fs": "ext2", "fs_uuid": "…"},
"root": {"create": false, "number": 26, "name": "userdata", "start": 6176768, "blocks": 24727520,
         "partuuid": "…", "fs_uuid": "…", "fs": "ext4", "label": "omarchy-a"}
```

Nothing of the table is written; the answer names the root's node and an
empty `boot`. The root is streamed and finished as any other. A `boot` with
`fs` `ext2` is made and mounted at the new root's `/boot` by the finishing
program, with the root's own `mke2fs` (`install_device.format_boot`); without
`boot` the boot files stay in the root's `/boot`. The installed system's fstab
names both by PARTUUID ([boot contract](boot-contract.md#partitions-a-makers-table-that-stays-phones)).
The disk is the first eMMC (`mmcblk<N>` whose card type is `MMC`), never an
SD card or the eMMC's boot and RPMB areas, or the main unit of a UFS chip
(`sd<X>` with more than half of the chip's capacity).

A phone that starts from U-Boot in a partition of its maker's image has
`"loader": "u-boot"` in the `entry`, with
`"boot_image": {"partition": "BOOT", "kernel": 1342177280}`: the partition's
name and the address U-Boot unpacks the kernel to. The finishing program writes
them to `/etc/orchard/android-boot`, and `boot-entries` puts the kernel into that
partition beside U-Boot, then and on every kernel change. A receiver without
the feature `u-boot` gets no such plan.

The plan is kept in `/run/orchard/plan.json`, `0600`, with `present` added:
the PARTUUIDs that stay on the disk, which the finishing program needs.

### Prewritten

Only for an install into a disk file on the computer (`install --disk`, a
plan with `disk_file`): the computer writes the root image into the file
itself, at the plan's root partition, instead of streaming it through the
device and back over the same cable. `bytes` and `sha256` are the plan's
image's; the computer has checked them while it wrote. Allowed when
`planned` or `stream-incomplete`, once the same files as for a `Stream` are
staged; the plan has written and synced the table and the boot filesystem
and never touches the root, so the computer writes after the plan's answer.
The device drops what it holds of the disk in its caches (`BLKFLSBUF` on the
disk and its partitions), answers `{"bytes", "sha256"}` and finishes as after
a verified `Stream`. Any other plan answers `bad-state`.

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
mid-way, so the host sends `Stream` again from byte 0. A stream accepted while
`planned` runs `orchard-write TARGET MAP BYTES SHA256`, which writes every
block in large runs. A stream accepted while `stream-incomplete` runs
`orchard-write --resume TARGET MAP BYTES SHA256`: the writer
decodes and hashes the complete stream again, compares each expanded 4 KiB
unit with the target, skips matching units, and writes changed units in runs
of at most 64 KiB. It flushes after at most 16 MiB of changed data and once
at completion. The declared compressed length and SHA-256 must still match.
Bytes that don't match `sha256` leave it `stream-incomplete` (answer
`sha-mismatch`); a writer that fails on good bytes makes it `failed` (`disk`).
A root stream that gets no `Data` for 180 seconds is cut off even while the
receiver's USB read is still blocked. The host can retry from byte 0.
The receiver reports a writer that exits early without waiting for another
frame. It includes the last diagnostic from `write.log` in the disk error.

On success, `/run/orchard/write.log` contains the writer's JSON result. `bytes`
is the compressed input length. `compared_bytes`, `skipped_bytes`, and
`written_bytes` count expanded image data. `read_ops` and `write_ops` count
target I/O calls, while `flushes` counts successful `fsync` calls. `total_s`,
`read_s`, `write_s`, and `flush_s` report elapsed seconds for the whole write
and its target I/O work. The `Stream` answer is `{"bytes", "sha256", "writer"}`,
`writer` being that result (left out when `write.log` doesn't end in a JSON
object), so the host can log where the time went.

After the last byte the device checks the image's SHA-256, answers `Ok`
(`{"bytes", "sha256"}`), and from then on finishes by itself (`finishing`),
whether or not the host stays connected: filesystem identity and size
(`tune2fs`, `resize2fs`), the mounts, then the finishing program of today's
installs inside the new root (`install_device.py finish`, from the add-on):
firmware, account, kernel package or platform layer, boot entry; then unmount
and sync. No command from the host runs on the device. When it is done the
phase is `done`; after the `done` event has gone out (at most 2 seconds) the
receiver writes `/run/orchard/done`, and the device boots into the installed
system, which shows up under its own USB identity (`05ac:4145`).

### A system that finishes itself

With `"finish": "own"` in the plan the new root is no Linux with Python and a
package manager (Android), and it brings its own kernel. The receiver does
everything up to the mounts as above, then runs the root's own program in
place of `install_device.py`:

```sh
chroot NEWROOT /usr/lib/orchard/finish /run/orchard/plan.json
```

It must be a regular, executable file of the image, else the install fails
with `finish`. It runs as Orchard's finishing program does: in the new root,
with `/boot`, `/proc`, `/sys` and `/dev` mounted, the staged files and
Orchard's `boot-entries` script in `/run/orchard`, no input, its standard
error in `finish.log`, and one JSON event per line on its standard output:

| Line | When |
|---|---|
| `{"event": "step", "step": "firmware", "state": "done"}` | Apple's firmware (the plan's `firmware`) is in place |
| `{"event": "step", "step": "platform-layer", "state": "done"}` | its kernel is where its boot entry names it |
| `{"event": "step", "step": "boot-entry", "state": "done", "entry": "NAME.conf"}` | its boot entry is written; required, `entry` goes into the record |
| `{"event": "error", "code": "…", "detail": "…"}` | it gives up; it then exits with a status other than 0 |
| `{"event": "finished"}` | last, before it exits with 0; required |

What Orchard's program does for a Linux is this program's to do for its
system: installing the firmware, writing its boot entry
([boot-contract.md](boot-contract.md); `sh /run/orchard/boot-entries` writes
it from `/etc/orchard/boot-entry` and a kernel in `usr/lib/modules/VERSION/`,
as for any root) and removing the entries of roots that are no longer on the
disk (the plan's `present`). The plan still names Orchard's platform layer,
staged as always; the program may take files from it or leave it. An
`account` and `usb_debugging` in the plan are its to carry out. Without
`usb_debugging` in the plan it authorises no computer: the person didn't
allow it, and the image ships no key of its own.

It may be run again on the same root: an install that was cut off (the
cable, the power) is done again from the start, and a root written in place
is finished again without being written anew. What it did before must not
make it fail.

The install fails with `finish`, and nothing is marked installed, when the
program exits with a status other than 0, ends without `finished`, names no
boot entry (nothing else ever starts a system this boot can't hand over to),
or hasn't ended after 10 minutes. The receiver then kills it with everything
it started. Its work is small next to the write before it (a boot entry,
the device's files, a key, at most a file system on an empty partition), so
the limit is far above it; without one a program that hangs would leave the
person at "Finishing" for good. What it leaves running when it ends is
killed too, and not waited for.

The install's kernel is not the system's own, so nothing of the system is
started from this boot: after the `done` event the receiver writes
`/run/orchard/restart` beside `done`, and the boot hook restarts the device.
The system is then started as on any later day (`orchard launch`).

## Events

```json
{"event": "heartbeat", "phase": "planned"}
{"event": "stream", "written": 104857600, "bytes": 745000000}
{"event": "step", "step": "account"}
{"event": "done", "record": {…}}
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

## Errors

| Code | When |
|---|---|
| `protocol` | malformed header or JSON, payload too large, `Data` without a transfer or beyond it, a request inside a transfer |
| `unknown-request` | a request type this version doesn't have |
| `wrong-device` | the add-on's ECID is not this device's |
| `bad-state` | the request isn't allowed in this phase |
| `bad-name` | a `Put` name that isn't a plain file name |
| `bad-read` | a `Read` outside an iOS volume it reads, or of more than 262,144 bytes |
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
 "kernel": [{"number": 1, "start": 32768, "sectors": 3145728, "fs": null, "fs_uuid": null, "label": null}],
 "view": [{"number": 3, "start": 32768, "sectors": 20226408, "fs": null, "fs_uuid": null, "label": null}]}
```

`table_sha256` is the header's hash. Both copies have to agree, carry a right
checksum and name the medium's size, else `disk`. `kernel` lists the
partitions the kernel added, in 512-byte sectors, each probed like a GPT
partition. The kernel's reader skips an entry whose chunks are scattered;
the SFTL driver lists those on its view disk (`applesftl<N>lwvm`,
OrchardLinux/linux#333), after the view's header chunk, in the header's
order, each in one piece, and `view` has them as `kernel` has the others. A
kernel without the view disk lists none there.

**Plan** has `disk.table` `lwvm`, `remove` `null`, no `erase` (except in a
[whole-disk plan](#the-whole-disk)), and numbers in `root` and
`boot` (`boot` may be `null`: the entry and its files then go to the root's
own `/boot`, and nothing on the device can start it):

```json
"disk": {"path": "/dev/applesftl0", "sector": 4096, "table": "lwvm", "table_sha256": "…", "header": "<8192 hex digits>"},
"boot": {"create": true, "number": 3, "start": 2461696, "blocks": 131072, "partuuid": "…", "fs_uuid": "1A2B3C4D"},
"root": {"create": true, "number": 4, "start": 2592768, "blocks": 1310720, "partuuid": "…", "fs_uuid": "…", "fs": "ext4", "label": "…"}
```

`start` and `blocks` are where the partition lies on the medium, in sectors;
for a root with `"scattered": true`, where it lies on the view disk. The
receiver computes where the kernel shows the root in the table as it will
be, on the disk or on the view disk, and that has to be the plan's place,
else `plan-mismatch`. A scattered root is written through the view disk
(`/dev/applesftl<N>lwvm<entry>`), whose writes the kernel lets reach only the
chunks of a Linux or XBOOTLDR entry. New entries and the boot partition lie
in one piece: m1n1 reads a boot partition only in one piece.
An entry with `create` false is the one that is there: its number, identity
and kind (Linux for the root, XBOOTLDR for the boot partition) have to be the
header's, without attributes, and the kernel has to show it where the plan
has it. For entries with `create` true the plan carries `disk.header`, the
whole new header. The receiver takes it only if it is the old header with
exactly the planned entries added over free chunks: every entry that was
there, every chunk that was taken and every other byte stay as they are, the
checksum is right, and each new entry owns the planned chunks in order. Else
`plan-mismatch`, and nothing is written.

When one Linux entry already holds all of Linux's space, in one piece or
scattered, the host splits whole chunks of it off into the boot partition,
and the plan's `root` (`create` false) has `"split": true`. The boot
partition takes the entry's last chunks in LwVM order where they lie back to
back, else the last run of its chunks, in LwVM order, that does
(`orchard_formats::lwvm::split_linux_tail`). The root has to be the last
entry, a Linux entry without attributes, and the kernel has to show it at
its present size. The receiver takes the header only if it is the old one
with the root's end moved to its new size (its last chunk may stay partly
used), and one new XBOOTLDR entry, the plan's `boot` with `create` true, over
the root's virtual range from there to its old end and over a run of the
root's chunks that lies back to back and in order, in the root's LwVM order
too; the root keeps every other chunk in its order. No other chunk changes
hands and no other byte changes. After the re-read of both disks the kernel
has to show the root at its new size where the new table puts it.

The copy at the end of the first chunk is written first, then the primary,
each read back. Stopped between the two, the copies disagree, the kernel
keeps the old primary, and `Inspect` answers `disk` until someone looks; a
whole-disk plan [completes its own write](#the-whole-disk). The
kernel then re-reads the table and has to show the new partitions where they
were planned; a new boot partition gets its FAT32 filesystem. `present` in
`plan.json` is every entry's identity. In the installed system `/etc/fstab`
names the ext4 root by its filesystem UUID. It names XBOOTLDR by the reviewed
`/dev/applesftl<N>p<entry>` node, with `nofail` and a five-second device timeout,
because blkid reads no LwVM partition table and the FAT UUID link may appear
late or remain absent.

### The whole disk

A receiver with the feature `lwvm-erase` takes a plan that gives Linux the
whole disk and erases iOS. The host sends it only after the user approved
erasing iOS, as it sends a GPT plan's `erase`. The device then holds no iOS:
iOS comes back only by a restore through Finder or Apple Devices, and the
device starts only from pwned DFU mode.

```json
"disk": {"path": "/dev/applesftl0", "sector": 4096, "table": "lwvm", "table_sha256": "<of the table on the disk>",
         "header": "<8192 hex digits: the new header>"},
"remove": null,
"erase": [{"number": 1, "partuuid": "…", "type": "48465300-0000-11aa-aa11-00306543ecac", "name": "System", "blocks": 327680},
          {"number": 2, "partuuid": "…", "type": "48465300-0000-11aa-aa11-00306543ecac", "name": "Data", "blocks": 3563520}],
"root": {"create": true, "number": 1, "start": 4096, "blocks": 3751936, "partuuid": "…", "fs_uuid": "…", "fs": "ext4", "label": "…"},
"boot": {"create": true, "number": 2, "start": 3756032, "blocks": 131072, "partuuid": "…", "fs_uuid": "1A2B3C4D"}
```

`erase` names every entry of the table on the disk, each once: its `number`,
its `partuuid` and `type` as the header has them (sixteen bytes in network
order, written as a UUID), its `name`, and `blocks`, its size in sectors. A
host erases nothing it did not show its user: an entry that is left out,
named twice or named differently is a `plan-mismatch`. A Linux entry, with
or without iOS's encryption attribute, is named like any other.

`disk.header` is the new header, and the receiver takes it only if the disk
is Linux's alone in it:

- the signature, the medium's identity (bytes 0x10 to 0x20), its size and
  every byte before the entries but the count and the checksum are the old
  header's, and the checksum is right;
- it has exactly two entries, 1 and 2: the plan's `root`, a Linux entry
  (`0fc63daf-8483-4772-8e79-3d69d8477de4`), and the plan's `boot`, an
  XBOOTLDR entry, both `create` true, each with the plan's `partuuid`,
  without attributes, its range a whole number of chunks from 4096 on, inside
  the medium and apart from the other's, and no byte after them;
- the map is as the kernel's write fence takes it: chunk 0 is the headers'
  own (`0xf000`), each entry owns its chunks in order and in one piece, from
  the chunk the plan's `start` names (`entry << 12 | logical`), every other
  chunk of the medium is free (`0xf111`), and every chunk past the medium is
  `0xf3ff`.

Anything else is a `plan-mismatch` whose message says what is wrong, and
nothing is written. The host plans the two entries as it splits a Linux
entry: the boot partition over the last chunks, 512 MiB, the root over the
rest from chunk 1 on.

The receiver writes the copy, then the primary, and the kernel re-reads the
table. It has to show exactly the two partitions where they were planned,
and none on the view disk. The receiver then reads the first sector of each
partition and writes it back as it is. The SFTL driver takes those writes
once it has verified a header pair that holds Linux entries alone, in the
same boot; the boot partition then gets its FAT32 filesystem, the device is
`planned`, and the install goes on as every install does.

A kernel that keeps the chunks iOS owned when it started read-only until a
restart refuses the write. The device is then `failed` with `disk` and a
message that says so. The new table stays: the disk is Linux's alone, iOS is
erased, and both partitions are empty. After a restart the install runs
again: `Inspect` answers the new table, the host plans the whole disk again,
with an `erase` that names the two Linux entries, and the kernel takes
writes to both partitions from its start.

Stopped between the two header writes, the copies disagree and `Inspect`
answers `disk`. The host sends the same plan again, with the `table_sha256`
and the `header` it had. If one copy is that header, byte for byte, and the
other has that hash, the receiver checks the plan against the old table as
before and writes both copies again. With any other pair or plan the answer
stays `disk`.
