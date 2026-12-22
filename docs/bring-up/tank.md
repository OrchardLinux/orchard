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

## Open

- Bluetooth and Wi-Fi addresses from IDME (eMMC boot1), for a healthy stick.
- GPU: on lima, the compositor's re-imported screen buffers lost what a
  partial frame didn't draw (black areas a minute after the screen last
  changed); fixed in Mesa (lima keeps imported buffers' contents).
- Suspend: nothing wakes the stick from s2idle; the kernel is built without
  suspend.
- Download mode on a stick whose eMMC still boots needs the test-point short at
  power-on (`[boot] entries = ["testpoint"]`).
