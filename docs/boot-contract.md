# Boot contract

What an installed system has to put on a device so Orchard can boot it. It is
two standards, applied with as few additions as possible:

- [Boot Loader Specification](https://uapi-group.org/specifications/specs/boot_loader_specification/) (BLS), Type #1 entries;
- [Discoverable Partitions Specification](https://uapi-group.org/specifications/specs/discoverable_partitions_specification/) (DPS), for partition types.

Status (2026-11-01): implemented. The installer writes it (since 2026-11-17 with
`boot-entries`, which the kernel packages run on every update), and `orchard launch`
boots it through m1n1's boot manager (orchard m1n1 patches 0008-0011, see
[Host and m1n1](#host-and-m1n1)); hardware-tested on J71b. The default entry
from `loader.conf` and m1n1's autoboot (patches 0016-0018, 2026-11-17) are
unit-tested only so far. It replaces the old layout (root directory on an "OmarchySystems"
ext4 partition, launcher kernel, `switch_root`). Old installs are not migrated.

## Who does what

| Part | Does | Never does |
|---|---|---|
| Bootloader (m1n1 + host) | Reads the boot partition, lists the entries, loads the chosen entry's kernel, initrd and DTB, applies the ADT fill-ins, boots | Mount or read a root filesystem, write to storage |
| Installer | Creates the boot partition once; creates a root partition per system; unpacks the system's root image into it and installs orchard's kernel package from the Orchard package repository with the root's package manager (or the platform layer's files); adds the kernel package it installed (`kernel_package`, its `name` and `version` from the root's package database, `null` for the layer's files) to the root's `/etc/orchard/release.json`, next to its `release`; writes `/etc/orchard/boot-entry` and runs `boot-entries sync` and `boot-entries default` once, so the new system is the default | Touch APFS beyond the agreed resize; touch another system's partition or files |
| Installed system | Owns its root partition and its own entries: orchard's `boot-entries`, run by the kernel package's hooks or triggers, keeps them in step with its kernels | Install a kernel, initrd or entry by any other means (kernel-install, mkinitcpio; its own initrd parts go in `/etc/orchard/initrd.d/`, see [Extra initrd parts](#extra-initrd-parts)); touch another system's entries or files; keep an entry whose kernel's modules are gone |

## Kernel, DTBs and modules

They are orchard's, not the distribution's. A distribution's root image holds no
`/usr/lib/modules`; one image serves every platform. orchard's platform layer
(`orchard.image.platform`, one per platform) holds `/usr/lib/modules/RELEASE/`
with `vmlinuz`, orchard's `initrd`, the DTB of every board of the platform under
`dtb/` and the modules, plus the regulatory database, the platform's redistributable
firmware from linux-firmware (`system/linux-firmware`) and hardware defaults under
`/usr/lib` (orchard's `system/`) and `/usr/lib/orchard/boot-entries`, the one
program that writes a system's entries. The layer is a plain tarball for every
distribution; each base's kernel package installs it unchanged. So no distribution needs `kernel-install`, mkinitcpio or dracut,
and every init system works the same way.

### Install

The installer installs the kernel the way pacstrap installs `linux`: the host
downloads the newest published `linux-orchard-PLATFORM` of the root's base from
the Orchard package repository, checks it against the repository's index,
uploads it, and the root's own `pacman -U`, `apk add`, `dpkg -i` or
`rpm -i --nodeps` installs it. So every system owns its kernel through its package manager from the
start. A root with none of them, or a platform the repository publishes nothing for yet, gets the
layer's files as they are (refusing a file the image already has). Before
that the installer writes `/etc/orchard/boot-entry` (below); the package's
hook or trigger, and then the installer once more, run `boot-entries sync`,
which writes the entry.

### Kernel packages

[OrchardLinux/packages](https://github.com/OrchardLinux/packages) builds
`linux-orchard-PLATFORM` (`apple-16k` and `apple-4k` for aarch64, `apple-armv7`
for armv7; Debian: arm64 and armhf; Fedora: aarch64 only, as Fedora dropped
32-bit ARM in Fedora 37) with plain makepkg, abuild, Debian packaging and
rpmbuild: each recipe fetches an orchard release's platform layer by checksum
and installs it unchanged, with pacman hooks, apk pre-upgrade and
pre-deinstall scripts and a trigger, dpkg maintainer scripts and triggers, or
rpm scriptlets and file triggers, that run `boot-entries`. Its version is the
orchard release's (`0.4.0-1`, apk `0.4.0-r0`, dpkg `0.4.0-1`, rpm Version
`0.4.0` Release `1`); Debian's are in flat apt repositories, release tags
`debian-arm64` and `debian-armhf`, each with the same `built.json` and
`kernels.json` as Alpine's. Fedora's is a signed dnf repository whose index
(`repodata`, with `built.json` and `kernels.json`) is the release tagged
`fedora-aarch64/repodata`, so dnf's base URL is
`releases/download/fedora-aarch64/`, and whose packages are the release
`fedora-aarch64-rpms`; a release of orchard is a version bump of those recipes, and
dev builds publish nothing. orchard itself publishes only the neutral layer. A
system installed before kernel packages switches once with
`pacman -S --overwrite '/usr/*' linux-orchard-PLATFORM` or
`apk add linux-orchard-PLATFORM` (Debian: `apt install linux-orchard-PLATFORM`;
Fedora: `dnf install linux-orchard-PLATFORM`).

### Kernel updates

`/usr/lib/orchard/boot-entries` (POSIX sh) works on this system's entries only:

- `sync`: for every kernel in `/usr/lib/modules` with `vmlinuz`, `initrd` and the
  board's DTB, copies them, the system's [splash](#splash) (also as the initrd
  part `splash.initrd`) and its
  [extra initrd parts](#extra-initrd-parts) to `/TOKEN/VERSION/` and writes
  `/loader/entries/TOKEN-VERSION.conf`, exactly as below. Then it removes this
  system's entries (its token in the paths, its `root=PARTUUID` in the options) for
  kernels that are gone, entry first, then their files. Other systems' entries and
  files are never touched. Where the install wrote `/etc/orchard/android-boot` (a
  board started from an Android boot partition by its maker's boot loader, the Fire
  TV Stick: docs/bring-up/tank.md), it then runs `/usr/lib/orchard/android-boot` on
  the entry of the newest kernel a package installed, which makes that partition's
  boot image again from the entry's files, splash part included, and writes it.
  With `layout=u-boot` there (the Galaxy S6: docs/bring-up/zeroflte.md) that program puts
  the entry beside U-Boot into the phone's `BOOT` partition, found by name; the boot
  files themselves stay in the root's `/boot`.
- `save`: before the package manager replaces or removes a kernel, it keeps that
  kernel's modules directory aside (hard links). `sync` puts it back if the
  package took it away and marks it `.orchard-kept`, so the kernel that booted
  stays as the fallback entry. A system keeps two kernels: the package's and the
  last one kept, the running kernel first. Only directories marked this way are
  ever deleted, and an entry never outlives its modules.
- `default`: sets `default TOKEN-*` in `/loader/loader.conf` (systemd-boot's
  format), keeping its other lines.

A package manager runs `save` before a kernel package is upgraded or removed
(pacman: a PreTransaction hook; apk: the package's pre-upgrade and
pre-deinstall scripts; dpkg: its preinst on upgrade and prerm; rpm: its
`%pretrans` and `%preun`) and `sync` after
any change to a kernel, initrd, DTB, the splash or the script (pacman: a
PostTransaction hook; apk: a trigger on `/usr/lib/modules/*`,
`/usr/share/orchard` and `/usr/lib/orchard`; dpkg: its postinst and its
triggers on `/usr/lib/modules`, `/usr/share/orchard` and `/usr/lib/orchard`;
rpm: its `%posttrans` and a `%transfiletriggerin` on the same three).

`/etc/orchard/boot-entry` describes the system, one `key=value` per line:
`token`, `title`, `sort_key`, `devicetree`, `options` (with `root=PARTUUID=`) and
`boot_partuuid` (empty without a boot partition). A system installed before the
file existed is found by `root=PARTUUID=` on its kernel command line in its
existing entry, and the file is written from that entry. Without the file or such
an entry (a container, a system Orchard did not install) `boot-entries` does
nothing.

The boot partition is mounted at `/boot`. On GPT, the installer's fstab names it
by PARTUUID. On LwVM, fstab uses the reviewed `/dev/applesftl<N>p<entry>` node
with `nofail` and a five-second device timeout. Both use `vfat` with
`fmask=0077,dmask=0077`. If it is not mounted, `boot-entries` mounts it first,
by fstab or by `boot_partuuid`. When a plan has no boot partition, `/boot` is a
directory of the root.

### Extra initrd parts

A system adds its own parts to the initrd (network or Wi-Fi pieces for a
network root, firmware, a hook) by putting them in `/etc/orchard/initrd.d/`;
nothing else may change a kernel's initrd or entry. `boot-entries sync` adds
every part to every entry of the system, after the kernel's own initrd, so the
parts stay through every kernel update, on release and dev kernel packages
alike:

- A part is a file in `/etc/orchard/initrd.d/` (or a link to one) whose name
  holds only letters, digits, `.`, `_` and `-` and doesn't start with `.`, and
  that is a newc cpio archive (`cpio -o -H newc`), plain or compressed with
  gzip, zstd, xz, lzma, bzip2, lz4 or lzo, as the kernel unpacks it. Names
  such as `50-wifi.cpio.gz` or `90-local.img` are customary; the extension
  means nothing. Any other file is left out with a line in the output, so a
  note or an editor backup never reaches the boot.
- Parts go in by name, in byte order (`10-…` before `50-…`), each copied to
  `/TOKEN/VERSION/initrd.d/NAME` and named by an `initrd` line after the
  kernel's own. A later part's file replaces an earlier one's of the same
  path when the kernel unpacks them.
- A copy starts with zero bytes where needed, so that it begins at a multiple
  of 4 bytes in the concatenated initrd: the kernel skips zeros between parts
  but reads a plain cpio archive only at such an offset.
- A part removed from the folder leaves every entry and the boot partition at
  the next `sync`: the entry first, then its copy. Without the folder, or with
  it empty, entries are exactly as without this feature.
- The parts don't depend on the kernel version. A part that carries kernel
  modules has to match the kernel it boots; ship modules in the kernel
  package instead.
- A package manager runs `sync` only when a kernel changes. After changing the
  folder, run `/usr/lib/orchard/boot-entries sync` as root, so the next boot
  has the change.
- Each part is copied once per kernel, so with the fallback twice: it counts
  against the boot partition all systems share (512 MiB, see
  [Partitions](#partitions-gpt)), and m1n1 loads it into RAM with the kernel.

orchard's initrd (`boot/initramfs/root`) holds BusyBox and the platform's storage
modules only. It loads them, waits up to 30 s for the partition that
`root=PARTUUID=` names, mounts it (`rootfstype=`, `rootflags=`, `ro`/`rw` as
given) and starts its `/sbin/init` (or `init=`). If any step fails, it says
which one, paints a diagnostic QR code with the failure reason and `dmesg` tail
on a quiet screen (so a quiet boot does not stay frozen on the splash), and
opens a shell on the console. Meanwhile it paints the system's splash on a
screen that no boot loader painted (see [Splash](#splash)).

## Partitions (GPT)

| Partition | Type GUID | Filesystem | Count |
|---|---|---|---|
| Apple container | (as Apple left it) | APFS | 1, untouched |
| Boot | XBOOTLDR `bc13c2ff-59e6-4262-a352-b275fd6f7172` | FAT32 | Exactly 1, shared by all systems, at least 512 MiB |
| Root | DPS arm64 root `b921b045-1df0-41c3-af44-4c6f280d3fae` | The system's choice | 1 per system |

- **XBOOTLDR, not ESP.** There is no EFI firmware. XBOOTLDR is the BLS/DPS type for a boot partition that a non-EFI loader reads. More than one XBOOTLDR partition is an error, never a choice.
- **512 MiB boot partition.** An installer that makes the boot partition makes it 512 MiB: one system's kernel, initrd and device tree take about 10 MB, so it holds the kernels of dozens. A system's [extra initrd parts](#extra-initrd-parts) count against it too, once per kept kernel. One that is there already, such as the 1 GiB ones installers made before, is reused as it is.
- **Partition identity only.** Roots are named by PARTUUID in their entries, never by partition number or position.
- **Inside its root partition, a system uses its native layout,** for example upstream Omarchy's btrfs subvolumes.

## Partitions (LwVM, 32-bit boards, interim)

The iOS disk of 32-bit boards is partitioned with LwVM, which the kernel reads
(`block/partitions/lwvm.c` in OrchardLinux/linux): partitions keep their LwVM entry number, and the
entry's GUID is their PARTUUID. The installer takes an existing, unencrypted Linux entry
(`0fc63daf-8483-4772-8e79-3d69d8477de4`) and splits 512 MiB off its end as the boot
partition, FAT32 in the layout below ([install protocol](install-protocol.md#lwvm-disks)).
fstab mounts it at `/boot` on first use. A system installed without one has the
same files in the root's own `/boot`.

## Partitions (a maker's table that stays: phones)

A phone whose bootloader expects its maker's layout (the Galaxy S5: Samsung's
bootloader and download mode follow its PIT) keeps its table byte for byte.
`devices/<board>/install.toml` names, by GPT name, the two partitions the
system takes: `root` (the Galaxy S5's `userdata`) and `boot` (its `cache`). The
plan names both with `create` false, exactly as inspected
([install protocol](install-protocol.md#plan)); no partition is added, moved,
renamed or retyped, and no other partition is written. The root is ext4 from
the release's image. The boot partition has the filesystem the board's
bootloader reads (`boot_fs`): ext2 for lk2nd, without any read-only feature
beyond `sparse_super` and `large_file` and without extents (lk2nd 23.1,
`lib/fs/ext2/ext2.c:152`). fstab mounts it at `/boot`, and it holds the same
BLS layout as a FAT32 boot partition.

### extlinux.conf (lk2nd)

lk2nd reads no BLS entries. It boots by itself from the first partition of 16
MiB or more that mounts as ext2 and has `/extlinux/extlinux.conf`
(`lk2nd/boot/boot.c:42-60`, `lk2nd/boot/extlinux.c:675`), and with none it goes
on to an Android boot image 512 KiB into `boot`, then to its fastboot menu.
With `loader=extlinux` in `/etc/orchard/boot-entry` (from install.toml's
`loader`), `boot-entries sync` and `default` write `/extlinux/extlinux.conf`
from the entries on the boot partition: a `label` per entry (its id), `linux`,
`initrd`, `fdt` (the device tree by path; lk2nd patches it) and `append` (the
entry's options, which lk2nd passes as they are), and `default`, the newest
entry `loader.conf`'s `default` matches. lk2nd loads one initrd: an entry with
[extra initrd parts](#extra-initrd-parts) gets them joined after its initrd in
`initrd.extlinux` beside it. A kernel update is so a plain file write.

lk2nd puts the initrd at the end of its first 50 MiB of RAM and the device tree
2 MiB below it (`extlinux.c:500-505`, `LK2ND_BOOT_MEM_SIZE`): the kernel, as it
unpacks itself, must end below them.

## m1n1 on the boot partition

An installed system keeps m1n1 at `/M1N1/BOOT.BIN` on the boot partition, so that the files
it starts Linux with are all kept together. `orchard launch` doesn't read it, and iOS never does.

- **Boards:** every Apple one. The platform layer names their device trees in
  `/usr/lib/orchard/m1n1/devicetrees`. On a system without a boot partition the file is in the root's own `/boot`.
- **The file** is the same for all 64-bit boards: orchard's m1n1 with `autoboot=1` behind it, packed
  (`complzss`), with m1n1's monitor stub after it (`producers/platform_layer.py`, `stored_m1n1`).
  The 32-bit boards have the 32-bit m1n1's Mach-O with `autoboot=1` in its last segment, `__LAST`. An update can change the form.
- **Updates:** the kernel package brings it in `/usr/lib/orchard/m1n1/`, and `boot-entries sync` copies it. It is shared
  by all systems on the disk, so only a newer one replaces it: `/M1N1/TIME` holds when its source was committed, in seconds.
  The same version again repairs a changed file. One without `TIME` is replaced.
- **It never fails an update:** if it can't be written, `sync` says so and the entries are as they should be.

## Entries

The layout follows BLS:
- one file per entry under `/loader/entries/<entry-id>.conf` on the boot partition;
- the entry's files under `/<entry-token>/<version>/`;
- the default in `/loader/loader.conf`, as systemd-boot keeps it (see [Selection](#selection)).

The entry token is the system's id and the first group of its root's PARTUUID, for example `omarchy-4d6c1a2b`. It keeps systems apart, two installs of one distribution too. The entry is `/loader/entries/<entry-token>-<version>.conf`.

```
title      Omarchy
version    6.18.2-orchard
sort-key   omarchy
linux      /6a1f…/6.18.2-orchard/linux
initrd     /6a1f…/6.18.2-orchard/initrd
devicetree /6a1f…/6.18.2-orchard/t8010-j71b.dtb
options    root=PARTUUID=4d6c…-… rw quiet
```

`architecture` is `aa64`, or `arm` for a 32-bit zImage.

| Key | Orchard rule |
|---|---|
| `linux` | Required. arm64 `Image`, raw or gzip-compressed. `boot-entries` stores it raw, which m1n1 loads sooner than it unpacks a packed one, as long as 64 MiB stay free on the boot partition |
| `initrd` | Optional and repeatable. Several are concatenated in order, as BLS specifies. `boot-entries` writes the kernel's own, then the system's splash (`/TOKEN/VERSION/splash.initrd`, see [Splash](#splash)), then its [extra parts](#extra-initrd-parts) from `/TOKEN/VERSION/initrd.d/` |
| `devicetree` | **Required.** The DTB for this board. m1n1 applies the ADT fill-ins (MAC addresses, calibration, memory, CPUs) to it, so the plain DTB from the kernel build is used. `boot-entries` copies the board's DTB from the kernel's `dtb/`. |
| `options` | Required. It must contain `root=PARTUUID=…` of the system's own root partition. Root discovery without `root=` is not used, because one device can hold several roots. `boot-entries` writes the system's options (`/etc/orchard/boot-entry`), then `fbcon=font:TER16x32` when the board's screen has a scale of 2 or more (its entry in `/usr/lib/orchard/screens.json`, found by the compatible of the entry's DTB) and the options name no `fbcon=font:` of their own, so the console is drawn at the screen's scale from its first line. |
| `title`, `version`, `sort-key` | As BLS: shown in the host's list and used for its order. |
| `machine-id`, `architecture` | Optional. If `architecture` is present, it must be `aa64`. |
| `devicetree-overlay`, `efi`, `uki` | Not supported. Such entries are listed as unbootable. |

**Boot counting** (`+tries` in the file name) is not supported yet. Such entries boot as if they had no counter.

## Splash

A system's boot splash ships in its root as `/usr/share/orchard/splash`;
`boot-entries` copies it next to each entry's kernel (`/TOKEN/VERSION/splash`).
When an entry starts, m1n1 paints it centred on black before it loads the
kernel. Nothing paints it again: the picture stays on the screen until the
system draws over it. Entries start quiet (`fbcon=map:9`), as the recovery
does, so no console text covers it. A missing or malformed splash only costs
the picture, never the boot.

A board whose boot loader has no screen (the Fire TV Stick: MediaTek's
preloader starts the kernel with HDMI still off) gets the same picture from
orchard's initrd. `boot-entries` also puts the splash into every entry's initrd
as `/etc/orchard/splash` (`splash.initrd`, a cpio archive, gzip-compressed when
gzip is there, right after the kernel's own initrd). The initrd paints it 1:1,
centred on black, on `/dev/fb0` as soon as the kernel's display driver has
brought the screen up (waiting up to 10 s), in parallel with finding the root,
and finishes before the root's init starts. It paints nothing when a boot
loader handed its framebuffer over (`/chosen/framebuffer*` enabled: m1n1 has
painted the splash there already), when the console is on the screen (a
verbose boot without `fbcon=map:9`), when the screen isn't 32 bits per pixel
or when the picture doesn't fit. The desktop then takes over with the same
picture, as after m1n1.

The format is `OSPL`, then width and height as little-endian u32, then
width × height pixels as the bytes b, g, r, 0 (the framebuffer's XRGB8888), top row first. Distributions
write it from the same artwork their own m1n1 draws, so install and launch
show the same picture: a release's install picture (its `logo`, the file
after m1n1 in the install payload) may be this splash, which m1n1 then
draws centred at its own size in place of m1n1's fixed 256 px custom logo
(boot/m1n1 patch 0015). Each distribution picks the size that suits its
mark.

## Selection

Like a PC with systemd-boot. m1n1 is the device's boot loader: it reads the
entries and `loader.conf` and boots the default by itself. It can't live on
the device yet, so the host puts it there for every start; that is the only
thing the host adds (see [Start](#start)). Every entry is listed in BLS order;
invalid entries are listed with the reason and never hidden. Reasons include:
- missing files;
- a `devicetree` that isn't this board's (`*-BOARD.dtb` for the board in m1n1's ADT, or the name the host gives);
- a missing `root=PARTUUID`.

The default comes from `/loader/loader.conf` on the boot partition, in
systemd-boot's format (one `key value` per line, `#` comments):

```
default omarchy-4d6c1a2b-*
```

- `default` is a glob (`*`, `?`, `[...]`, ASCII case ignored), matched against each entry id with or without `.conf`. The first match in BLS order is the default: with the pattern `<entry-token>-*` that is the newest kernel of that system. The last `default` line counts.
- Without `loader.conf`, without a `default` line, or if it matches nothing, the default is the first bootable entry in BLS order.
- A matching entry is the default even if it can't boot. Then m1n1's boot picker shows why and waits; it starts no other system by itself.
- `timeout` sets when the [boot picker](#boot-picker) shows. Nothing Orchard installs writes it.
- Other keys (`editor`, `@saved` and so on) are ignored. An unreadable `loader.conf` is ignored with a line on m1n1's console.

Who writes it: `boot-entries default` sets `default <entry-token>-*`, keeping
every other line. The installer runs it for the system it has just installed;
the system can run it again to make itself the default. The bootloader only
reads it.

### Boot picker

Started with `autoboot=1`, m1n1 starts the default at once, or opens its boot
picker on the device's screen if there is a reason to. Without a `timeout` in
`loader.conf`, which is what every install has:

| Situation | m1n1 |
|---|---|
| One Linux system, with or without iOS on the disk | starts it; no picker |
| A volume key is held while m1n1 comes up, and there is something to choose (iOS counts) | opens the picker, which waits |
| Two or more Linux systems | opens the picker; the default starts after 5 seconds |
| The default can't start, or didn't load | opens the picker with the reason, and waits |

`timeout` changes that as in systemd-boot: seconds (the picker shows that long
whenever there is something to choose), `0` or `menu-hidden` (only for a held
key or a default that can't start), `menu-force` (always, and waits) and
`menu-disabled` (never).

The volume keys choose, which ends the countdown, and power starts. There is
one row per system (the first directory of its `linux` path), the default's
first, named by the entry's `title`; its logo is the system's
[splash](#splash), trimmed and scaled down. The row stands for the default
entry, else the system's newest kernel; `--list` and `--entry` reach the
others. iOS's row comes last, where APFS or HFS+ partitions are on the disk,
and restarts the device.

While the picker waits, m1n1's proxy is on USB as well. A host asks
`P_BOOT_PICKING` before anything else: a write to m1n1's memory closes the
picker, and the host has taken over.

## Start

| Command | m1n1 starts with | Then |
|---|---|---|
| `orchard launch` | `autoboot=1` | m1n1 boots the default by itself. The host hands it over and exits, like pressing power. m1n1 shows its [boot picker](#boot-picker) where there is a reason to; the choice is then made on the device. Where m1n1 waits in its proxy without a picker (nothing is installed, or it is an older build), the host reads the entries and goes on as below. |
| `orchard launch --list` | nothing (waits) | The host reads the entries (`P_BOOT_ENTRIES`) and shows a picker, default preselected and marked `(default)`, unbootable entries with their reason and not selectable. Enter sends one `P_BOOT_START`; Esc leaves m1n1 waiting. Without a terminal the list is printed and m1n1 waits. |
| `orchard launch --entry ID` | nothing (waits), unless one already waits | One `P_BOOT_START ID`: exactly that entry or m1n1's reason, never another one. |

The choice at start, autoboot or wait, is what holding a key at power-on is on
a PC. `autoboot=1` is m1n1's own appended-variable form (like
`chosen.bootargs=`), written after the image; zero bytes end the payloads.
With a kernel in the payload (RAM boots) it changes nothing.

## Host and m1n1

m1n1 does the storage boot and the host only starts m1n1 and, when asked,
chooses (bootloader decision of 2026-10-29; autoboot 2026-11-17). This section is the interface between them; the Rust launcher and
`transports/m1n1.py` implement the host side against it. Status per item:
**done** (in OrchardLinux/m1n1) or **open**.

### Transport

m1n1's USB proxy (CDC-ACM `1209:316d`, interface 0) with m1n1's own request and
reply framing and checksums. The host speaks it with its own small client, not
Asahi's proxyclient.

**Open:** m1n1 puts the device's identity into its USB serial string, as
Orchard's gadgets do (`ECID:… CPID:… BDID:… BOARD:j71b`), so `orchard devices`
recognises the m1n1 stage as the same device. First check what Hoolock's DWC2
sends today.

### Who does what

| m1n1 | Host |
|---|---|
| Reads storage (read-only), finds XBOOTLDR, parses and checks the entries, sorts them, picks the default from `loader.conf`, boots it with `autoboot=1` | Puts m1n1 on the device with or without `autoboot=1`; without, shows the entries and sends the chosen id |
| Paints the splash, loads the entry, applies the DT fill-ins, shuts storage down, boots | Shows entries, problems and progress |
| Reports problems as text | Writes nothing, parses no disk structures, doesn't touch the framebuffer |

With `autoboot=1` nothing here needs a host, as in Asahi's model; once m1n1
can stay on the device, autoboot becomes its normal start.

### Operations

The `0x15xx` ops are Orchard-local (Asahi and Hoolock end at `0x14xx`) and get
proper numbers when they go upstream.

| Op | Status | Arguments | Result |
|---|---|---|---|
| `P_MAIN_STORAGE_INIT`, `_SHUTDOWN` (`0xf08`, `0xf09`) | exists | – | ok or error |
| `P_BOOT_ENTRIES` (`0x1500`) | **done** (0007, default 0016) | `args[0]`: a 16-byte buffer; `args[1]`: the board's DTB file name, or 0 for any `*-BOARD.dtb` of the board m1n1 runs on | m1n1 writes the text's address and size into the buffer |
| `P_BOOT_ENTRIES_FREE` (`0x1501`) | **done** (0007) | `args[0]`: the same buffer | – |
| `P_BOOT_START` (`0x1502`) | **done** (0008, splash 0009) | `args[0]`: the entry id (required; the default is for autoboot); `args[1]`: the board's DTB file name, or 0 as above; `args[2]`: flags, bit 0 = no splash | replies OK, then starts the kernel; on failure -1, the reason as a `bls:` or `bootmgr:` line on m1n1's console, and the proxy stays |
| `P_BOOT_PICKING` (`0x1503`) | **done** | – | 1 while the boot picker is open; asking leaves it open. An m1n1 without a picker answers with a bad-command status |

`P_BOOT_ENTRIES` needs `P_MAIN_STORAGE_INIT` first. Its text is BLS syntax:

```
contract 1
entry omarchy-4d6c1a2b-6.18.2-orchard
default yes
title Omarchy
version 6.18.2-orchard
sort-key omarchy
linux /omarchy-4d6c1a2b/6.18.2-orchard/linux
initrd /omarchy-4d6c1a2b/6.18.2-orchard/initrd
devicetree /omarchy-4d6c1a2b/6.18.2-orchard/t8010-j71b.dtb
options root=PARTUUID=4d6c…-… rw quiet
root 4d6c…-…
problem devicetree is not t8010-j71b.dtb

```

- The first line is `contract N`. A host refuses a contract it doesn't know.
- Then one block per entry, in boot order, each ended by an empty line:
  - the `entry` id: the file name without `.conf` and without a boot counter;
  - `default yes` in the default entry's block (0016; see [Selection](#selection)). It is an extra key, so hosts that keep keys they don't know read the text as before;
  - the entry's BLS keys in file order (keys BLS doesn't define are left out, so they can't pose as the lines below);
  - `root` if the options name a partition;
  - a `problem` line per reason the entry can't boot, using the rules of [Entries](#entries) and [Selection](#selection). An entry without problems is bootable.
- If the disk itself can't be read (no GPT, not exactly one XBOOTLDR, no FAT), a single `error TEXT` line follows the contract line instead.
- Order is systemd-boot's: entries with a sort-key first, by sort-key, machine-id and newest version (UAPI version comparison), then by id, newest first.

`P_BOOT_START` (0008, 0009), in this order; autoboot (0018) does the same for the default entry, after bringing storage up:
1. Paint the entry's splash (`splash` in the directory of its `linux`, see [Splash](#splash)) centred on black, unless flag bit 0 is set. A missing or broken splash only costs the picture.
2. Check the entries again and load the entry, if it is bootable: linux (an Image at a 2 MiB boundary with room for its `image_size`, or gzip, uncompressed behind the heap), the initrds (concatenated) and the devicetree. The arguments are copied first, then m1n1 lifts any heap limit the host set (`P_HEAPBLOCK_SET_LIMIT`; today's client sets 128 MiB when it connects): an allocation past the limit panics m1n1, and memory above m1n1's heap is m1n1's from here on.
3. Shut storage down. Only now, so a failure before it leaves storage up for another entry. A second `main_storage_init` in one m1n1 session hangs on A10 (J71b, 2026-11-01: the init answers, the next read never returns and m1n1 stops answering), so m1n1 answers an init while storage is up with success (0017): after a failed autoboot or a failed start a host just initialises again. An init after the shutdown still reaches the hardware. The NVMe strap release (0006) stays the backend's job.
4. Set the entry's options as bootargs, start cpufreq, the secondary CPUs and the mitigations (as m1n1's payload boot does), prepare the DT, reply OK, boot.

Tested on J71b over Pongo (`orchard launch`) and iBoot (`launcher-kit`, `./launch boot --bare`): Linux runs the entry's kernel with its options and mounts its root from NVMe.

The entry's own `options` decide quiet or verbose; the host has no flag for that.

Boots from RAM keep the existing ops (memory writes, `P_GZDEC`, `P_KBOOT_SET_CHOSEN`,
`_SET_INITRD`, `_PREPARE_DT`, `_BOOT`), as `linux.py` uses them. **Open:** one
`P_BOOT_SPEC` op (kernel, DTB, initrd, arguments) later, so both kinds of boot end in
the same m1n1 code, splash included.

### Versions

- An op m1n1 doesn't know gets its "bad command" status. The host then refuses that m1n1 ("no boot manager") and reads nothing itself: it has no disk reader. A host always boots the m1n1 that ships with it or is built from the same checkout, so it meets an older one only from a stale hand-made loader.
- Changes to the text change the `contract` line, not the op numbers.

### Guarantees

- No op here writes to storage.
- Every op returns in bounded time, except a successful `P_BOOT_START` after its reply.
- After a failure m1n1 stays in the proxy, so the host can report it or offer another entry. The host doesn't retry on its own.
- Every change must be tested on both ways into m1n1: Pongo, and iBoot (`launcher-kit`, `./launch boot --bare`, then the client over the proxy). Device time goes through the user.

Which SoCs have an m1n1 storage backend is in [bring-up/bootloader/experiments.md](bring-up/bootloader/experiments.md#per-device-menu).
