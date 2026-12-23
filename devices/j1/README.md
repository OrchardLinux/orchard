# iPad 3 (Wi-Fi), J1

The first A5X (S5L8945X) board of the apple-armv7 platform. It runs Project
Cascadia's A5 port with the iPad mini 1's drivers, plus a few J1 changes. The
device tree is `s5l8945x-j1.dts` (OrchardLinux/linux `armv7`, "ARM: dts: apple: Add the iPad 3 (J1)"), from
Cascadia's `devices/a5/dts/j1ap.dts`. Cascadia's
[j1-a5x.md](https://github.com/rzxvx/Project-Cascadia/blob/main/devices/a5/docs/research/j1-a5x.md)
records the bring-up: addresses, the boot chain, the PMU, touch and Wi-Fi.
Device data by Stephen Cox.

## What ran, and on which build

Everything ran on one iPad3,1 (A1416) from RAM, booted with the
[J1 boot kit](https://github.com/stephencox/cascadia-j1-boot).

On 2026-11-06 orchard's tree ran: the base and all of
the Cascadia import applied, and the `s5l8945x-j1.dtb` that
orchard builds. The zImage was built with GCC 11.4 and the kit's config and
initramfs, because the kit's loader hooks the decompressor at offsets that hold
only for that compiler. Orchard's own build (clang 19, the platform's config)
compiles, but it has not booted on a J1 yet.

| Feature | Seen on orchard's tree, 2026-11-06 | Needs |
|---|---|---|
| USB serial (`ttyGS0`) | root shell 4 s after `go` | `earlycon=j1fb` in the bootargs, or the kernel stops before the gadget |
| USB network (CDC Ethernet) | pinged both ways | |
| Touch (Z2, `/dev/input/event0`) | multitouch contacts while the screen was touched | a userspace bootload through `HXT_IOC_SET_DL` / `HXT_IOC_READY`, with the unit's calibration |
| Wi-Fi (BCM4330 on HSIC) | joined WPA2 on 5 GHz, DHCP lease, gateway reachable after 5 min | the second USB complex brought up from userspace (no PHY driver yet), then ehci-platform bound again |
| Display (simplefb on iBoot's scanout) | `fb0` at 2048x1536; a userspace dashboard drawn to it showed on the LCD | iBEC's teardown calls patched out (below), so the scanout stays live |

The same boot stayed up past 2 hours. Besides the expected `-110` from
ehci-platform at probe (the complex is not up yet) and a brcmfmac
`p2p-dev-wlan0` timeout, the log had one warning: `BUG: mapping for 0x3f200000
at 0xf0500000 out of vmalloc space` at t=0, which does not stop the boot.

Cascadia's own build of the tree (GCC, Cascadia's config) showed the same
features on 2026-10-26, and with Cascadia PR #35's tree on 2026-11-05.

## Boot

orchard starts the board by the `ibss` route into the 32-bit m1n1
(`ibss-m1n1`, `docs/platforms-and-builds.md`, "32-bit boot"), which has not
run on a J1 yet. The kit's own chain, which orchard does not run:

1. iOS 9.3.5 (13G36), jailbroken (EverPwnage), runs `kloader` with a
   signature-patched iBSS. For kDFU the iBSS has to be decrypted, because the
   GID key is unavailable once iOS has booted.
2. The host sends iBEC (iBoot-2817), patched in two places. The IMG3 parse in
   `go` becomes a store of `0x80000000` into the entry slot (8 bytes at file
   offset `0x119e`). The jump helper's teardown calls are NOPs (28 bytes at
   `0x1d8b0`).
3. Then `setenv loadaddr 0x80000000`, the ARM loader with the zImage and the
   DTB appended, and `go`. The loader stops the watchdog, cleans L1 and the
   PL310 and turns the MMU off. It also hooks the zImage decompressor, and
   those hook sites are offsets that hold for one compiler (GCC 11.4). A clang
   zImage needs them found again.

## Firmware

`firmware.json` pins the 13G36 IPSW and three inputs, measured from the unit's
iOS. It produces nothing yet (`outputs` is empty), for the same reason as on
the P105: orchard cannot read this IPSW's encrypted root filesystem, and the
Wi-Fi step is not in its recipe vocabulary. What the board needs:

| Destination | Made by |
|---|---|
| `lib/firmware/J1.mtprops` | a copy of `J1.mtprops` |
| `lib/firmware/brcm/brcmfmac4330.bin` | Cascadia's `devices/a5/scripts/trx-add-nvram.py` from `mike.trx` and `mike.txt`, with the unit's `macaddr=` |

Two things belong to one unit and stay out of public recipes and releases: the
touch calibration (`MtCl` from syscfg, captured from the unit's iOS) and the
Wi-Fi MAC address that goes into the nvram.

## Open work

- GPU: the SGX543MP4 node is in the shared iPad 3 tree
  ([linux#153](https://github.com/OrchardLinux/linux/pull/153), run on a J2A).
  A recipe for `apple/sgx543.fw` needs orchard's firmware tool to read the
  32-bit IMG3 kernelcache of an IPSW; it reads only IM4P ones today.
- Boot orchard's clang build on the J1: find the loader's decompressor hooks
  for a clang zImage.
- Cascadia [PR #35](https://github.com/rzxvx/Project-Cascadia/pull/35) and
  [PR #36](https://github.com/rzxvx/Project-Cascadia/pull/36) are merged and
  imported (Cascadia d92da7d): CPU ids `0x900`/`0x901` and both cores, the
  battery gauge (HDQ, UART5 powered), the backlight node, a portrait boot
  console, a PHY driver for the second USB complex (Wi-Fi at boot without the
  userspace bring-up), Bluetooth and the speaker (I2S0 + CS42L63). None of it
  has run on orchard's build yet. `import-cascadia.py` writes the device tree
  with the rest of the layer.
- Known faults in this tree (the import of PR #35 fixed the first):
  - The CPU nodes are `0xa00`/`0xa01`, the iPad mini's, but the A5X boots with
    MPIDR `0x900`. Linux finds no node for the boot CPU and falls back to one
    possible CPU (`maxcpus=1` in the bootargs hides this). PR #35 fixes it.
  - The static AIC mapping at `0xf0500000` lands below `VMALLOC_START` with
    the J1's memory size: the `BUG: mapping ... out of vmalloc space` at t=0.
    ARM maps it anyway, so the boot goes on, but it should move into the IO
    area.
  - The PMU node is `apple,pmu-d1946` only. The D1974's registers differ (input
    limit `0x3e` instead of `0x3d`, WLED `0xd3`/`0xd5`), so a charger or
    backlight child needs an `apple,pmu-d1974` compatible first.
  - The bootargs are the boot kit's (`rdinit=/init` for its built-in
    initramfs, debug log levels, fixed gadget MACs), as the P105's are its
    kit's. Orchard's launcher will pass its own.
- Charging: iBEC leaves the D1974's input limit (`0x3e`) at about 100 mA, so
  the battery drains even on a charger. `0x4a` (1000 mA) charges, and today it
  is written from userspace. The tree has no charger node for Cascadia's
  `apple-pmu-charger`.
- Runtime: the Z2 bootload and the Wi-Fi bring-up are userspace steps today,
  like the P105's runtime services.
- The early fault that `earlycon=j1fb` hides, the eDP display path, audio,
  Bluetooth, buttons and NAND writes.
