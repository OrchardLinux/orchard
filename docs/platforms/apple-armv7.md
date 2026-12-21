# The 32-bit platform (apple-armv7)

How Orchard starts and installs Linux on Apple's 32-bit iPhones and iPads,
and what of it runs today. Each section says which parts are **the design**
(how it is meant to work on every board) and which **work today** (seen on a
device).

## What it is

- **Chips:** A5 (S5L8940X, S5L8942X), A5X (S5L8945X), A6 (S5L8950X) and A6X
  (S5L8955X), described in `chips/`.
- **Boards:** 18 boards in `devices/` run on these chips. The ones with
  bring-up work are the iPad mini 1 (`p105`), iPad 3 (`j1`), iPad 2 (`k93`),
  iPhone 5 (`n42`) and iPad 4 (`p101`, `p102`, `p103`).
- **One kernel** for all of them: the `armv7` branch of
  [OrchardLinux/linux](https://github.com/OrchardLinux/linux), built as a
  `zImage` with one device tree (DTB) per board
  (`platforms/apple-armv7.toml`).
- **One loader:** m1n1's 32-bit build, `m1n1-armv7.macho`, the same file for
  every board. It comes from the same source as the 64-bit m1n1
  ([boot/m1n1](../../boot/m1n1/README.md)). What differs per board comes from
  Apple's device tree, and m1n1 is to pick board settings such as the
  watchdog's at run time. Orchard builds no per-board m1n1.

## The boot chain

The design gives every board the same chain, the one the 64-bit boards use.
Only the way into the first step differs:

```
 entry: a boot ROM that takes unsigned images
   Pico running checkm8 (standard)  |  kDFU from a jailbroken iOS (second)
        |
        v
 patched iBSS  ->  patched iBEC  ->  Apple's DeviceTree  ->  m1n1 (32-bit), started with bootx
                                                                  |
                                                                  v
                                       Linux: sent behind m1n1, or a boot entry from the boot partition
```

- **Entry.** The standard entry is a Raspberry Pi Pico plugged into the
  device that runs checkm8 on its boot ROM. It plays the role usbliter8 plays
  on the A12. `orchard devices` then shows the device as `pwned checkm8`. The
  second entry is kDFU: a jailbroken iOS starts a patched iBSS with
  `kloader`. kDFU has to be entered again before each boot. Over USB it looks
  like plain DFU mode.
- **Patched iBSS and iBEC.** These are Apple's own files from the board's
  IPSW (`devices/<board>/boot.json`) with the open patcher's changes. Nothing
  else is per board: only the firmware and its keys. The public keys for the
  iBSS, iBEC and DeviceTree are in `boot.json` (`firmware[].keys`), each
  checked by decrypting the file. From kDFU the iBEC only takes a decrypted
  DeviceTree, so the route needs that key there. iOS 10's images for the A6
  and A6X are not encrypted and need no keys. The iPad mini (GSM, `p106`)
  and the iPad 3 (CDMA, GSM; `j2`, `j2a`) have no public keys for the firmware
  they select, so they need `--keys FILE` for now.
- **DeviceTree, m1n1, bootx.** The iBEC takes Apple's DeviceTree, then m1n1
  as its kernel, and `bootx` starts m1n1 the way iBoot starts iOS. m1n1 then
  starts Linux.

In orchard's data this chain is the `ibss` boot route (`routes.toml`), which
fits all five chips, and the `ibss-m1n1` method (`methods.toml`), which every
board on them lists first. OrchardLinux/tools runs it (`orchard run`,
`install`, `launch`; tools `docs/run.md`).

**Differences from the 64-bit boards, and why:**

- **IMG3, not IMG4.** These chips' iBoot loads IMG3 images, so the iBSS and
  iBEC are patched and wrapped as IMG3, with the keys from `boot.json` or
  `--keys`.
- **iBEC and bootx, not Pongo or the monitor stub.** No checkm8 tool on the
  computer reaches these chips, so there is no Pongo stage. The iBEC loads
  m1n1 directly as its kernel.
- **No proxy upload yet.** The kernel goes to the device behind m1n1 in the
  same upload. `--proxy` (sending it through m1n1's USB proxy afterwards) is
  not available on these boards yet.

**Works today:** on 2026-12-02 an iPhone 5 (`n42`) booted Linux by this
chain from kDFU (OrchardLinux/m1n1#17, in the m1n1 orchard builds). The A5, A5X and A6X
boards have not run it yet. The Pico entry has not run with m1n1 yet.

## Storage and install

- **The flash.** iOS keeps its data on raw NAND, behind Apple's flash
  translation layer (SFTL), and divides it into partitions with LwVM. Linux
  reads both: the disk is `applesftlN`, and its LwVM partitions show up as
  ordinary partitions with their PARTUUIDs.
- **The design for every install:** the same as on every board. A boot
  partition (XBOOTLDR, 512 MiB) holds the same boot entries m1n1 reads
  everywhere, and the root sits next to it. Both go into free LwVM space.
  Nothing of iOS is resized or touched, so the free space has to be there
  already (tools `docs/install.md`).
- **Scattered partitions.** iOS can spread a partition over several separate
  runs of flash: iOS 8 and 9 take space no partition holds back into Data,
  and a partition made later comes out in pieces. The kernel registers those
  partitions too, with their PARTUUID, so `root=PARTUUID=` works as on every
  board, with no workaround in the initrd (OrchardLinux/linux#89). They sit
  on a second disk, `applesftlNlwvm`, as `applesftlNlwvmP`. With the writer
  (OrchardLinux/linux#333) a Linux one is writable there, through the same
  fence as the main disk: a write lands only in its own chunks. The
  installer takes a scattered Linux partition as the root and splits the
  boot partition off a run of it that lies in one piece, which m1n1 reads.
- **Writable today** (the shared writer, OrchardLinux/linux#333): the
  64 GB iPad mini 1, the 16 GB iPad mini 1 with the SanDisk package (P105
  and P107) and the iPhone 5. Writes, reclamation, clean and forced reboots
  and later iOS boots were checked on each, and Omarchy A installed to the
  flash and booted from it. The writer also covers the 64 GB iPad 3 (8 KiB
  pages) and the 64 GB iPad 4 (the iPad mini 1's package), not yet run on a
  device. Other layouts read only, the 16 GB Hynix package among them: the
  kernel says `read-only` at boot.
  `devices/<board>/device.toml` (`storage_read`, `storage_write`) has the
  state of each board.

## Watchdog

The design: m1n1 can start the hardware watchdog and hand it, still running,
to Linux. Linux keeps it armed (60 s; `apple_wdt_timeout=` changes it) and
pets it until systemd takes over `/dev/watchdog`. The kernel does this on
every 32-bit board (A5, A5X, A6, A6X; OrchardLinux/linux#88). As a result:

- **A hang restarts the device** on its own within the timeout, with no
  button pressed.
- **Power off restarts into iOS.** These devices cannot cut their own power,
  so power off and halt restart through the watchdog.

**Works today:** on the iPhone 5 (OrchardLinux/m1n1#17). Linux took over the
handed-off watchdog, armed for 60 s and petted by the kernel. The other
boards have the same kernel but have not run it yet. m1n1's watchdog options
are off by default.

## Cascadia's autogo route: a fallback only

Project Cascadia's chain starts the same patched iBSS, then an iBEC with an
autogo hook that jumps straight into Cascadia's loader with the kernel
(`--autogo`, method `recovery-autogo`, `boot/cascadia`). It is not the
product path. It stays for two reasons:

- **Fallback** on the A5 boards it is known to boot.
- **Split test:** both routes start the same iBSS and iBEC the same way. If
  `--ibss` fails and `--autogo` boots, the fault is in m1n1 or its hand-off.

It will be removed once the m1n1 route has run on those boards. The
platform's `loader = "cascadia"` still names that route's payload format
until then.

## State per board today

Only what the data and the linked PRs record:

| Board | Chip | Booted by | By whom | What is proven |
|---|---|---|---|---|
| iPad mini 1 (`p105`) | A5 | kDFU or Pico, then Cascadia's autogo route | shaynelegault | Omarchy A from the 16 GB unit's flash (read-only): display, touch, buttons, rotation, Wi-Fi, sound, battery and charging. 64 GB flash writes; the 16 GB disk is read-only. The m1n1 route has not run. |
| iPad 3 (`j1`) | A5X | kDFU (kloader from iOS 9.3.5), then Cascadia's staging loader | – | Linux from RAM with Cascadia's kit (`devices/j1/README.md`). No flash access. The m1n1 route has not run. |
| iPad 2 (`k93`) | A5 | – | – | Boot data only (`boot.json`, autogo addresses). |
| iPhone 5 (`n42`) | A6 | kDFU, then patched iBSS and iBEC into m1n1 | brkosebay | Linux from RAM through m1n1, and the watchdog handed over (OrchardLinux/m1n1#17). Board data is in orchard#395. |
| iPad 4 (`p101`, `p102`, `p103`) | A6X | – | – | Identity, boot data and kernel: the kernel Orchard builds has the A6X's cores, watchdog and USB gadget (OrchardLinux/linux#88) and the three iPad 4 device trees (OrchardLinux/linux#80). Not run yet. |

Supported status and every feature of each board are in its
`devices/<board>/device.toml` and in the [compatibility
matrix](../compatibility.md).
