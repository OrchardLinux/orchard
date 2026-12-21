# iPad mini 1 (Wi-Fi), P105

The first board of the apple-armv7 platform (Apple A5, Project Cascadia's
port on Linux 6.12). Device data from Shayne Legault's P105 bring-up
(OrchardLinux/orchard#10, shaynelegault/hardware 407c910).

See the [generated support page](../../docs/devices/p105.md) for the catalog
status and the [16 GB flash bring-up](../../docs/bring-up/p105-16gb.md) for
the test setup and device results.

## Firmware

`firmware.json` pins the iOS 8.4.1 (12H321) IPSW and makes five outputs.
All of them read encrypted images, with keys the launcher caches from the
device ([key file](../../docs/firmware-recipes.md#legacy-image-keys)). The
first four were made and checked on 2026-11-07
([P105 firmware](../../docs/bring-up/p105-firmware.md)); the GL driver's event
program on 2026-12-15: the only copy of the K93a's 168 bytes in this IPSW's
`dyld_shared_cache_armv7` is at offset 4647896.

| Destination | Made by | SHA-256 |
|---|---|---|
| `lib/firmware/P105.mtprops` | copy of `P105.mtprops` | `516b8db5f6144ad64698867b8f6e6209a49010fcff1cb103539fe5ea4ffb1390` |
| `lib/firmware/brcm/brcmfmac4334.bin` | `trx-add-nvram@1` (after Cascadia's scripts/trx-add-nvram.py) from `borg.trx`, `borg-t-st.txt`, placeholder address `02:00:00:00:00:00` | `f1fb3a66341adbd4ce7f6e2065c9767575db6457deb79f5a85c398278a3d1d93` |
| `lib/firmware/brcm/BCM4334B0.hcd` | `bluetool-hcd@1` from `usr/sbin/BlueTool` | `b6791a67141f1a16447e916237180a049b89dfaab9c38451b33864dbb6a50dda` |
| `lib/firmware/apple/sgx543.fw` | `sgx543-from-kernelcache@1` (Cascadia's container format) from the IPSW member `kernelcache.release.p105` | `5f929f351459b169ed91a68dce086dbc682b639c4a31846ef5b12837562e9a77` |
| `lib/firmware/apple/sgx543-p105/gl-event.pds` | copy of bytes `[4647896, 168]` of `System/Library/Caches/com.apple.dyld/dyld_shared_cache_armv7`, Mesa's `sgx` event program for the 3D pass | `a1b855d41993968b40005e886f7ac11c8c3abb42aa0987e005eec4e6cb2a2285` |

Cascadia's hashes were prepared with its own workflow (https://github.com/rzxvx/Project-Cascadia.git at
`c20b85ebb951`, `scripts/build-firmware.sh`; the root filesystem is
`058-24036-023.dmg` of the IPSW, read by `scripts/rootfs-extract.py`), from
the IPSW members `058-24036-023.dmg`, `kernelcache.release.p105`, `Firmware/dfu/iBSS.p105.RELEASE.dfu`, `Firmware/dfu/iBEC.p105.RELEASE.dfu`.

The touch calibration is per unit and private: `lib/firmware/mtcal.bin`, the
unit's syscfg `MtCl`, captured from its jailbroken iOS and supplied through
`orchard mixin`. It is never part of a public recipe or release.

The Wi-Fi firmware carries a placeholder address; the platform layer gives
each iPad its own at boot ([Wi-Fi address](../../docs/bring-up/p105-firmware.md#wi-fi-address)).

## Storage by model

The iPad mini 1 came with 16, 32 and 64 GB of flash, and Orchard's flash driver
treats them differently:

| Model | Reads | Writes |
|---|---|---|
| 64 GB | working | working (SFTL, with reclamation) |
| 16 GB, SanDisk package (1056 blocks a die) | working | working (SFTL, with reclamation) |
| 16 GB, Hynix package (1064 blocks a die) | working | **no**: the driver reports `read-only` at boot |
| 32 GB | not seen | not seen |

The shared SFTL writer (OrchardLinux/linux#333) writes only Linux's LwVM
partitions and the two LwVM header pages; iOS's partitions stay read-only.
Omarchy A installs to the flash and boots from it on the 64 GB model and on
16 GB units with the SanDisk package, the P107 included. On a 16 GB Hynix
unit the kernel reports the disk `read-only` at boot: its layout is not
written.

## ARMv7 boot cleanup

For [issue #79](https://github.com/OrchardLinux/orchard/issues/79), the
P105 booted the baseline and the patched Orchard ARMv7 kernel from RAM
through the owner-provisioned USB handoff. The patched Linux topic ended
at `726f3d9f5`. Replaying the Orchard series on its pinned Linux base
reproduced the tested kernel source. The test device tree disabled the
internal flash controller during both boots.

Both boots reached the USB serial console and accepted SSH over USB.
Both CPUs came online with an AIC1 clockevent on each. On the patched
kernel, clockevent setup ran before CPU1 came online. The 768 by 1024
simple framebuffer passed a full pixel readback on each kernel, and the
iPad owner confirmed the colour bands on the LCD.

Each kernel passed 256 unaligned pipe I/O round trips. A later RAM test
triggered a kernel fault in each alignment handler on kernels with and
without Cascadia's user-address conditions. All loads returned the expected
values. The clean fix at `f3679ef65` passed the same four probes with flash
disabled. See [the alignment check](../../docs/bring-up/p105-alignment.md).

## Open work

- Storage: the NAND driver (OrchardLinux/orchard#86, #87), the iOS disk
  translation layer and its append writes (#89, #91) are in
  OrchardLinux/linux `armv7` (`drivers/mtd`); the disk is `applesftlN`: read and write on
  the 64 GB model and the 16 GB SanDisk package (OrchardLinux/linux#333),
  read-only on the 16 GB Hynix package. The 16 GB reader used to
  refuse the disk (-EBADMSG, -74) on many boots after iOS had written to it
  (the loop of 2026-12-01: 9 of 13 boots refused); it now accepts iOS 9's
  flag-1 records (OrchardLinux/linux#87: 6 of 6 cold boots read the flash). A
  Linux partition iOS scattered over the flash gets its PARTUUID on the
  read-only disk `applesftl0lwvm` (OrchardLinux/linux#89, not booted yet), so
  the `dm-mod.create` table is no longer needed; with the writer it is
  writable through the same fence. Reclamation runs on hardware with the
  layout's own checkpoints (OrchardLinux/linux#333).
- Installing: `orchard install` writes a root into an existing Linux LwVM
  partition (the shared initrd finds it by its LwVM GUID); creating that
  partition belongs to the iOS resize step, which does not exist yet. There
  is no boot partition: starting the installed system later needs the
  Cascadia bundle the install leaves on the host, placed for iOS's boot
  chain. orchard starts a payload by the `ibss` route into the 32-bit m1n1
  (`ibss-m1n1`), which has not run on a P105 yet; `--boot autogo` starts it
  with Cascadia's loader (recovery-autogo).
- USB: the cold-handoff topic (#90) awaits a device boot of its exact
  revision, and the iPad 3 (J1) a regression boot of the shared PHY code;
  see [USB handoff](../../docs/bring-up/p105-usb-handoff.md).

## Unmerged code

- #85's per-patch platform scopes (007a95b, also carried by #86/#87):
  reverted; 32-bit kernel work is on the `armv7` branch of OrchardLinux/linux.
- #87's `MTD_APPLE_H2FMI_WRITE` build option (fa59001): removed, programming
  is part of the driver.
- #89's read budget and lifetime module parameters (ffa74e8, source
  e7d118292) and its module build (a607325): dropped; the reader is built in.
- #91's `MTD_APPLE_SFTL_WRITE` option and `write_enable` parameter (e049bb4):
  removed, writing is part of the driver.
