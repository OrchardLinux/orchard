# Live root: a system that runs from the computer

It turns the "Live" mode in
[platforms-and-builds.md](platforms-and-builds.md#projects-producers-and-boot-planned)
into steps. Status: part 2, serving the file over raw USB, is built and
tested in a VM ([disk-protocol.md](disk-protocol.md)); parts 1, 3 and 5
(`install --disk`, reconnecting, `launch --disk`) are built and not yet run
on a device; part 4's kernel change and the launcher window are open.

## What the user gets

A distribution runs on the device without being installed: no split of the
storage, no Linux partition, iOS untouched. Its whole system lives in one
file on the computer and the device reads and writes it over the USB cable.
What the user changes stays in that file, so the next start carries on where
the last one stopped. Later the same file can be installed onto the device.

Today this doesn't exist: `orchard run` in a distribution folder starts only
the small install system in RAM, and a full system doesn't fit in RAM (2 GB
on most of these devices).

## What is already there

- The design: the boot modes table in platforms-and-builds.md (RAM,
  Recovery, Installed, Live). This plan changes one thing in it: writes go to
  the file, not to a RAM overlay that is lost at shutdown.
- The kernel: network block devices (`BLK_DEV_NBD=y`) and the raw USB
  function (`USB_CONFIGFS_F_FS=y`) are on for every platform.
- The raw USB channel: the install system already talks to the computer over
  FunctionFS with no network and no drivers
  ([install-protocol.md](install-protocol.md)); the computer's side is
  `crates/usb` in OrchardLinux/tools.
- Contributors ran roots over a network block device: the J72 with a
  read-only Mac ext4 image and its writable state in RAM
  ([bring-up/j72.md](bring-up/j72.md)), the J86 with a second, writable Mac
  image for installed apps that passed fsync, detach and fsck checks
  ([bring-up/j86.md](bring-up/j86.md)). Both used their own helpers, over USB
  networking.
- Gone: the 6 November prototype (a disk file served over raw USB, tested
  only in a VM). Its one lesson worth keeping: when the program behind a
  FunctionFS function closes its control endpoint, the whole USB gadget
  unbinds, serial console and all. The device-side program must never exit
  while the gadget is up.

## The parts

### 1. One disk file, laid out like an install

The file is a whole disk image: a GPT with the boot partition and the root
partition, the same layout the installer writes on the device
(`install_plan` in tools). Because of that, the device sees an ordinary
disk, `install_device.py`'s finish step runs on it unchanged, and `launch`
reads its boot entries the way it reads the device's.

`orchard install omarchy-a --disk [FILE]` is the ordinary install with
another target. Its flow doesn't change: it starts with or without the
device plugged in, waits for it and boots the install system as always.
Only where the root would be written onto the device's storage, the disk
file takes its place:

- Then the device is known, so that is where the file is named and every
  clash is settled. `FILE` is any path (`--disk ~/Desktop/omarchy.img`).
  Without it the file is `<distribution>-<board>.img` (`omarchy-a-j71b.img`)
  in Orchard's disks folder: `~/Library/Application Support/Orchard/disks`
  on macOS, `~/.local/share/orchard/disks` on Linux. The board is in the
  name because the disk gets that device's firmware and device tree. Not in
  the cache: the cache may be cleared at any time, and this file holds the
  user's own data. `.img` because it is a plain whole-disk image.
- The device's ECID is recorded inside the disk (`orchard/disk.json` on the
  boot partition, with the board and the distribution), not in the name: a
  readable name, and the exact device still known.
- A disk recorded for that device (and distribution) already exists:
  `install` asks whether to replace it or make a second one, which gets
  `-2` (then `-3` …) in its name: `omarchy-a-j71b-2.img`. Replacing erases
  what the user kept on it, so it says so and is never the default; without
  a terminal to ask, `--replace` or `--another` answers. A given `FILE`
  that exists is never overwritten without the same question.
- The computer makes the file with an empty GPT (32 GB, `ORCHARD_DISK_GB`;
  sparse, so it takes only what is written) and serves it; the install
  system attaches it over USB (part 2) and installs onto it exactly as onto
  its own storage: the plan, the root image streamed and written, then the
  finish step (firmware, the kernel package, the account, the boot entry).
  The add-on's `install/disk` tells the install system to do so. Nothing of
  the install is new; the root's bytes cross the cable twice (in, and out
  to the file), which a later step can save by having the computer write
  them into the file itself.
- The install ends as an install ends, but the device then restarts into
  iOS: the system is in the file. Starting it later, with or without the
  device plugged in at that moment, is `launch` (part 5).

### 2. Serving the file over raw USB

The kernel's network block device takes any connected socket. On the device
a small program (`orchard-disk-usb`, in C next to `orchard-install-usb`; [disk-protocol.md](disk-protocol.md))
holds the FunctionFS endpoints and one end of a socket pair, hands the other
end to the kernel (`NBD_CMD_CONNECT` over netlink), and copies between the
two. On the computer, `crates/usb` speaks the standard NBD protocol on the
bulk endpoints against the file.

Raw USB rather than USB networking: no network setup on either side, no
driver on macOS or Windows, and it is the channel the installer already
uses.

- Writes are answered only after they are in the file; a flush request is
  answered after the computer's fsync (`F_FULLFSYNC` on macOS). ext4's
  journal then keeps the file consistent through a pulled cable or a killed
  host, as through a power cut.
- The device program locks itself in memory and marks itself as an I/O
  flusher (`PR_SET_IO_FLUSHER`), so the kernel never waits on it to free
  memory it can't get. No swap on the network disk.
- It starts in stage 1 and keeps running after the switch to the real root,
  from RAM.
- On the computer, `launch --disk` serves in the foreground until the system
  shuts down; a second Ctrl-C stops it like pulling the power. Later: a
  launchd or systemd user job, so it outlives the terminal.

### 3. Reconnecting after the cable drops

The kernel never sees the drop: the device program keeps its end of the
socket pair open, holds the requests that weren't answered, and the kernel's
request timeout is off for this disk. Programs that touch the disk wait; the
desktop may freeze but nothing is lost.

When the computer comes back (same cable or replugged, same file), the
program checks that it is the same disk (a disk id in the session's first
message), sends the held requests again in their order, and carries on.
Re-sending is safe: a block write writes the same bytes again, and nothing
was answered before it reached the file.

A different computer or file is refused. Pulling the cable for good is like
a power cut: the next start replays the journal.

### 4. Sleep with the root on USB

Suspend-to-idle stops the USB gadget today, so the computer sees the device
disappear on every sleep. Two kernel changes and one rule:

- The dwc2 gadget stays configured over suspend-to-idle (the deferred
  `dwc2.s2idle_keep_gadget` from [integration/j71t.md](integration/j71t.md),
  item 7.3; it isn't in the kernel yet). A short sleep then costs nothing.
- Before sleeping, the system syncs and the device program asks the computer
  to fsync, so a computer that sleeps or is unplugged meanwhile holds
  everything written so far.
- If the link is gone on wake, the reconnect path above takes over: the
  desktop wakes, and whatever needs the disk waits for the cable.

When the computer itself sleeps, the device's disk is gone until it wakes:
the device should stay awake and charging but should not count on the disk.
`launch` keeps the computer from idle-sleeping while it serves a device and
says so.

### 5. Starting it: `launch` treats the file like internal storage

`orchard launch --disk [FILE]` (and the launcher window, picking a disk
file). Without `FILE` it takes the disks folder's disk recorded for the
connected device (its ECID) and distribution (`launch omarchy-a --disk`),
and lists the board's disks when there is none or more than one. A disk
made with another device of the same model starts after a question, since
data read from the first device (calibration, its addresses) may not fit:

1. reads the boot entries from the file's boot partition, the same entries
   m1n1 reads from the device;
2. boots the chosen entry's kernel and device tree through m1n1, with
   orchard's stage 1 as the initramfs (it has the device program; the
   distribution's own initramfs doesn't);
3. stage 1 starts the gadget with `orchard-disk-usb`, attaches the disk, then switches to the root
   partition and starts the distribution's init;
4. the computer keeps serving until the device shuts down.

Serial console and SSH over USB come up as on every boot.

## Order

1. Done: `orchard-disk-usb` and the server in `crates/usb`, read-write,
   flush to fsync, with the reconnect of part 3 (requests owed are sent
   again). Checked against a real kernel in the VM; not yet over real USB.
2. Built: `install --disk [FILE]`, the install's target as a file, written
   and finished by the install system over USB. Next: the J71b.
3. Built: reconnect on real USB: `launch --disk` finds the device again by
   its ECID (in its USB serial), at any port. Next: pulling the cable under
   load on the J71b, then fsck.
4. Built: `launch --disk` (stage 1's `disk/run` hook from install-tools'
   `disk-root`; the disk program named `@…` so systemd leaves it running; a
   shutdown hook that lets the disk go once the root is read-only, so the
   computer ends cleanly; the computer kept from idle sleep while it
   serves). Open: the launcher window, which needs its design first.
5. Sleep: the dwc2 change in OrchardLinux/linux, then sleep and wake with
   the cable in and out.

Steps 2 to 4 go to the device as one batch with only bug-fix rounds between,
not one device round per step.

## Open questions

- Which systems: every distribution whose release has the installed layout
  (Minimal Alpine, Omarchy A, full Omarchy) gets it at once; nothing in the
  plan is per distribution.
- Speed: the J86's Mac image ran a desktop and installed packages; USB 2's
  ~40 MB/s is below the internal storage, so first starts of big programs
  will be slower.
- The 32-bit boards: same plan, with an LwVM-free disk file and their own
  m1n1 path; not sized here.
