# Fire TV Stick (2nd generation, tank) bring-up

Amazon's codename for the Fire TV Stick 2nd generation is `tank` (its builds are
`full_tank-user`, its updates `update-kindle-full_tank-…`). Facts below come from
one unit (model LY73PR) on 2026-12-20 and 2026-12-21; its eMMC no longer boots (the
clock pad was torn during a test-point short), so it comes up in the boot ROM's
download mode by itself and everything runs from RAM.

| Identity | Value |
| --- | --- |
| Chip | MediaTek MT8127 (4× Cortex-A7, Mali-450 MP4), hardware code `0x8127` |
| RAM | 1 GiB at 0x80000000 |
| Download mode | USB `0e8d:0003` (boot ROM), `0e8d:2000` (preloader) |
| Security | target config `0x5`: secure boot and DA authentication on |
| Device tree | `amzn,amazon-tank`; `mt8127-amazon-tank.dts` |
| Kernel platform | `mediatek-armv7` (linux main, 7.3) |
| Preloader | Amazon's, Fire OS 5.2.9.5 (688805020), from its update file |

## Boot: the `mediatek-brom` route

`orchard run --device tank` (tools: `crates/runtime/src/mediatek.rs`):

1. Handshake with the boot ROM on its CDC serial port; GET_HW_CODE must say `0x8127`.
2. Unlock: seven CDC requests (SET_LINE_CODING with a pointer behind the line coding,
   then GET_DESCRIPTOR for configuration 0xff) clear the bytes around the ROM's
   register-access pointer (`0xb740`), after which its command `0xda` reads and
   writes any address. A read of ROM address 0 checks it (refused before).
3. The blob goes to SRAM at `0x200000`: 0x44 bytes of entry code (interrupts and
   watchdog off, the ROM's own hand-off routine `0xabe9`, r4 = `0x100040`, jump to
   `0x201000`), then Amazon's preloader at `0x200d00` with five patches
   (`devices/tank/mediatek.toml`): no MBR read, any DA accepted, no 512 KiB limit,
   and it waits for the tool as long as it takes.
4. The blob is entered as a checked SEND_DA region would be: one entry in the ROM's
   region table (`0x1031dc`) and the "verified" byte (`0x1028a4`) set; the ROM's own
   JUMP_DA starts it. (Pointing the ROM's USB send hook at it instead left the stick
   in a reset loop: that context is not one the preloader starts from.)
5. The preloader enumerates as `0e8d:2000` within a second, greets with READY every
   20 ms until an `a0`, and then wants the rest of the handshake within 300 ms; after
   8 other bytes it stops listening. SEND_DA takes the Linux package (stub, zImage,
   device tree, initramfs; ~5.6 MB in ~2 s) at `0x80001000`, JUMP_DA starts it.

From the boot ROM to Linux on USB: 13.5 s. No root on macOS: the stream goes
through the serial port macOS makes, and the two class requests go to the device
without claiming its interface. Linux hosts detach `cdc_acm` and use the bulk
endpoints. Nothing is written to the device's storage.

## Display

HDMI works at 1080p through mediatek-drm, from boot. The path that works is
RDMA1 in memory mode into the HDMI DPI (as Fire OS drives it); OVL → RDMA0 →
COLOR → BLS → DPI stops fetching after about 786k pixels per frame (line 409 of
1080), with OVL underruns and no frame-done interrupt, cause unknown.

- The fixed 26 MHz and 32 kHz clocks need `clock-output-names` (`clk26m`,
  `clk32k`), or every PLL reads 0 Hz.
- Display blocks need the DISP power domain, or they read as zeros.
- Display registers are double-buffered: writes take effect inside a mutex
  bracket (`shadow_register`).
- Routing: DISP_OUT_SEL `[3:2] = 2`, UFOE_SEL 0, DPI1_SEL 1; no byte swap for
  XRGB8888.
- The display blocks sit behind the MT2701/MT8127 IOMMU (`iommus` on RDMA1).
  Without it, the SMI clocks have no user, are gated as unused, and every
  page flip times out ("vblank wait timed out"). The v1 IOMMU driver had no
  `of_xlate`, so the IOMMU core attached nothing; it has one now.
- 1080p scanout buffers need 64 MiB of CMA; 16 MiB leaves the screen black.

## CPU cores

The stick starts Linux straight from its preloader, with no secure world, so
neither of mainline's MediaTek SMP methods works: the cores are powered, but
have jumped to whatever stale value the boot ROM's entry word held (its wait
loop at ROM `0xd698` polls SRAM `0x00102658`). The kernel's
`mediatek,mt8127-smp` method points the reset vector (INFRACFG_AO `BOOT_ADDR`,
`0x10001800`) and that word at the kernel and pulses the core's reset in the
SPM (`FCn_PWR_CON`, as Amazon's `spm_mtcmos_ctrl_cpuN`). A full power cycle
through isolation resets the whole SoC. All four cores come up at boot.

## Wi-Fi

The chip is a Broadcom BCM43569A2. Its Wi-Fi side is a USB device
(`0a5c:bd27`) on the second MUSB controller (`0x11270000`, Amazon's "USB11"),
powered by GPIO 27. It works with brcmfmac and linux-firmware's
`brcm/brcmfmac43569.bin` (firmware 7.35.143.46): wlan0 comes up. Fire OS's
`bcm43569a2-firmware.bin` is a bcmdhd image; with brcmfmac the chip never
comes back on USB after it is downloaded.

What the host port needed in the kernel:

- VBUS taken as valid in host mode (T-PHY): nothing routes the port's VBUS
  back to the comparators.
- Its own OTG state: every MediaTek MUSB instance took the first NOP
  transceiver, so the peripheral port's state overwrote the host port's, and
  the chip's disconnect after the firmware download went to the gadget code.
- A host-only port becomes the A-device at start (`musb_set_host`).

## Bluetooth

The Bluetooth side is on the UART at `0x11003000` (Fire OS's `ttyMT1`), RX/TX
on pins 81/82, CTS/RTS on 51/52 (Amazon's pin table), reset on GPIO 28 (its
`bt_rfkill`). Its patch comes from Amazon's update (`[firmware]` in
`devices/tank/mediatek.toml`), installed as
`/usr/lib/firmware/brcm/BCM.amzn,amazon-tank.hcd` (52127 bytes, from
`/system/vendor/firmware/BCM43569A2_001.003.004.1001.0000_Generic_UART_40MHz_fcbga_BU_AmazonTank.hcd`).
btbcm tries `brcm/BCM.<first compatible>.hcd` before the generic `brcm/BCM.hcd`.

- The update's system image is `system.new.dat`, deflated (494 MB of 830),
  with `system.transfer.list` (version 3) placing its blocks. The patch lies
  whole in it at byte `0x22866000`. The member can't be read at random, so
  the first fetch inflates it up to there (about 80 s); the cache keeps the
  file by SHA-256. `orchard run --firmware` fetches it before it waits for the
  boot ROM, which waits only seconds for its host.
- `orchard install` (and `--disk`) puts it in the firmware mixin;
  `orchard run --device tank --firmware` appends it to the initramfs.
- The core comes up only as Fire OS's boot loader leaves its pins: pin 30,
  which goes to the chip, an input with a pull-up, and the UART lines
  without pulls. With the pins' reset pull-downs it drives none of its lines.
- It then starts in download mode: until its patch is in, it answers HCI
  Reset (also to Read Local Name, as if it were a reset) and Write RAM,
  nothing else. btbcm reads the version first to choose the patch, so it
  waited forever; it now loads the board's patch first when that read times
  out (Fire OS's Broadcom userspace patches right after the reset). After it:
  `BCM43569A2 UART 40 MHz fcbga_BU Tank`, build 1001.
- Its address is the chip's default (43:56:9A:20:1F:AC), the same on every
  stick: the stick's own is in IDME (`bt_mac_addr`, eMMC boot1), still to be
  read into `local-bd-address`.

## Install onto the eMMC (untested)

Nothing of this has run on a stick: the bring-up unit's eMMC is dead. Omarchy A
takes the whole eMMC (`[install] whole_device = true` in `devices/tank/device.toml`);
Fire OS is not kept. The install follows amonet's order, so a stick stopped at any
point comes up in the boot ROM's download mode on its next start. The steps run on
the computer (OrchardLinux/tools `crates/runtime/src/mediatek_emmc.rs`) against the
install system over the stick's USB network, as root with the computer's key (the
add-on's `install/authorized_keys`), with `dd`, `orchard-write` and `orchard-emmc`
(`boot/initramfs/recovery/orchard-emmc.c`). What it checks and where it writes is
`devices/tank/emmc.toml`.

1. Check: the GPT names UBOOT, TEE1, TEE2, boot, recovery, MISC and userdata; boot0
   starts `EMMC_BOOT`; boot1 starts `beefdeed`; and the RPMB key made from the
   eMMC's CID authenticates the eMMC's answer to a counter read. Anything else stops
   the install with nothing written.
2. Backup into the stick's folder under Orchard's data (`devices/<unit>/backup-…`,
   the unit being the hash of its ME_ID): both GPT copies, boot0, boot1, UBOOT, TEE1,
   TEE2, boot, recovery, MISC and RPMB block 0, with their SHA-256s.
3. boot0's first 8 sectors zeroed but `EMMC_BOOT`: no preloader.
4. RPMB block 0 written with 256 zero bytes (an authenticated write with the key),
   read back.
5. The LK payload (`tank-lk-payload.bin`) at boot0 + 0x80000, its 512 KiB region
   zero behind it.
6. Amazon's old TZ (TEE1, TEE2) and LK (UBOOT), members of Amazon's own update
   picked by SHA-256 (`[[chain]]`). The list is empty until a healthy stick shows
   which update carries the LK the payload's addresses are for; until then the
   install stops before it connects to the stick, with nothing written.
7. `boot`: the fake header (`tank-microloader.bin`), the image's own header at
   +0x400, then the image; `recovery` the same with the install system. The image is
   Android v0, page 2048, the offsets of Amazon's own images (kernel 0x80008000,
   ramdisk 0x84000000, tags 0x80000100): the zImage with the device tree appended,
   the initramfs, and the entry's command line with `root=PARTUUID=` of userdata.
   The appended tree's `/chosen` repeats the command line and the initramfs's place
   (0x84000000), so the kernel needs no ATAGs. Both images take the installed
   boot's own tree, `mt8127-amazon-tank-tz.dtb` (`[boot] dtb` in `emmc.toml`); the
   RAM route keeps `mt8127-amazon-tank.dtb`.
8. The root into userdata with `orchard-write` and the release's map, then the
   finishing program as an install runs it (`install_device.py finish`; no boot
   partition: the entry stays in the root's `/boot`); MISC zeroed. Before it, the
   install writes `/etc/orchard/android-boot` into the root: the `boot` partition,
   the image's layout and the stick's addresses. The finishing program's
   `boot-entries sync` then runs `/usr/lib/orchard/android-boot` (below), which
   writes `boot` again from the entry, now with the splash.
9. boot0's first 8 sectors back from the backup, and a restart.

Boot chain afterwards: boot ROM → Amazon's preloader (boot0) → Amazon's TZ (TEE1) →
Amazon's old LK (UBOOT), which copies a boot header's "kernel" wherever the header
says → the fake header's return chain → the microloader (inside LK) → the LK payload
from boot0, which marks LK unlocked and gives LK the real header on every read of
`boot`'s and `recovery`'s start → our kernel.

### The boot pieces

`boot/mediatek/tank` is amonet's MIT code (Copyright (C) 2019 Ilya Zhuravlev; the
tank addresses from its tank branch), built bare-metal (Thumb-2, Cortex-A7) by the
armv7 recovery tools' container (`build`), shipped in `install-tools-armv7.tar.gz`.
Its addresses are of one LK build; the payload must never run against another.
`inject.py` makes the 1 KiB header; its first 0x150 bytes are byte for byte TWRP's
amonet microloader header for tank. amonet's GPLv2 brom-payload is not used.

### RPMB key

The eMMC's CID (`/sys/block/mmcblk0/device/cid`) twice, through the SoC's SEJ
engine, encrypted, byte order reversed. The engine is driven as Amazon's
5.2.9.5 preloader drives it (set-up 0x2155e0, run 0x2156f8, end 0x215778, its table
at 0x21aaf0) through `orchard-emmc mmio 0x1000a000 0x60` (`/dev/mem`). The key is
never kept; step 1 proves it before anything is written.

Where it comes from: the engine's register sequence (OrchardLinux/tools
`crates/formats/src/sej.rs`, `rpmb.rs`) is written from Amazon's own 5.2.9.5
preloader, its code at 0x2155e0, 0x2156f8 and 0x215778 and its table at 0x21aaf0.
amonet's brom-payload (GPLv2) only pointed to the method: the CID twice,
encrypted, byte order reversed. None of its code is used.

### Addresses

IDME (boot1 offset 0; our unit's backup: version 2.1, 22 items) has `bt_mac_addr`
and `mac_addr`, 12 hex digits each. The install writes `local-bd-address` into
`/soc/serial@11003000/bluetooth` and a `wifi@1` node (`usb a5c,bd27`,
`local-mac-address`) under `/soc/usb@11270000` of the boot image's device tree. A
stick without them gets locally administered addresses made from its unit id.

### Kernel updates on the stick

The stick has no boot partition and no boot loader that reads entries: LK starts
whatever `boot` holds. So `boot-entries sync` (the kernel packages run it on every
kernel change, the install once) ends with `/usr/lib/orchard/android-boot`
(`boot/initramfs/install/android-boot`, POSIX sh, in the platform layer of a
platform with a board that has `emmc.toml`), wherever the install wrote
`/etc/orchard/android-boot`. From the entry of the newest kernel a package
installed it makes the image as the install did: the zImage with the entry's tree
appended (the stick's `local-bd-address`, the `wifi@1` node with
`local-mac-address`, `/chosen`'s command line and initramfs place), and as
ramdisk the entry's initrds in order (the kernel's, `splash.initrd`, the extra
parts), each part at a multiple of 4 bytes. It keeps the fake header at the
partition's start, writes the image behind it and reads it back; it writes nothing
when the partition's start is not the fake header with an Android header at 0x400
(Fire OS's own image), when the GPT name is not `boot`, or when the image does not
fit. The addresses are the ones the install read from IDME (or made from the unit
id), kept in that file on the stick.

### Open for the eMMC install

- Which Amazon update carries the LK the payload is for (compare UBOOT across
  5.2.6.x on a healthy stick); then `[[chain]]` in `emmc.toml`.
- The kernel (OrchardLinux/linux, branch `firetv-emmc`): `mmc0` (`mtk-sd`) in
  `mt8127.dtsi`, `MMC`, `MMC_MTK` and `ARM_ATAG_DTB_COMPAT` in the defconfig, and
  `mt8127-amazon-tank-tz.dts`. Unverified on a stick: `/dev/mem` reaching the SEJ
  window from the install system, and the SEJ answering there (the preloader runs
  the install system with no TZ).
- Behind Amazon's TZ (`mt8127-amazon-tank-tz.dts`): whether all four cores come up
  through `mediatek,mt81xx-tz-smp`, and the TZ's memory size (0x6a00000 from the
  5.2.9.5 tz image's header; another TEE version may ask for another).
- The payload's stack: amonet's tank start.S is not in our material; the payload
  keeps the microloader's (below 0x81000000).
- brcmfmac reading `local-mac-address` from the `wifi@1` node: untested.

## Open

- Bluetooth and Wi-Fi addresses from IDME (eMMC boot1), for a healthy stick.
- GPU: on lima, the compositor's re-imported screen buffers lost what a
  partial frame didn't draw (black areas a minute after the screen last
  changed); fixed in Mesa (lima keeps imported buffers' contents).
- Suspend: nothing wakes the stick from s2idle; the kernel is built without
  suspend.
- Download mode on a stick whose eMMC still boots needs the test-point short at
  power-on (`[boot] entries = ["testpoint"]`).
