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

## Wi-Fi and Bluetooth firmware

The chip is a Broadcom BCM43569A2: Wi-Fi on USB (`0a5c:bd27`, brcmfmac),
Bluetooth on UART1 (hci_bcm). Orchard ships none of its firmware: like the
preloader, it is read from Amazon's update (`[firmware]` in
`devices/tank/mediatek.toml`), from Fire OS's system image, and installed
below `/usr/lib/firmware/brcm/`:

| Installed as | Fire OS file | Bytes |
| --- | --- | --- |
| `brcmfmac43569.bin` | `/system/vendor/firmware/brcm/bcm43569a2-firmware.bin` | 573440 |
| `BCM.amzn,amazon-tank.hcd` | `/system/vendor/firmware/BCM43569A2_001.003.004.1001.0000_Generic_UART_40MHz_fcbga_BU_AmazonTank.hcd` | 52127 |

- The update's system image is `system.new.dat`, deflated (494 MB of 830),
  with `system.transfer.list` (version 3) placing its blocks. Both files lie
  whole in it: the Wi-Fi firmware at byte `0x228fd000`, the Bluetooth patch at
  `0x22866000`, which their ext4 extents and the transfer list give. The
  member can't be read at random, so the first fetch inflates it up to them
  (about 330 MB of its 494, 87 s in a test); the cache keeps the two files by
  SHA-256.
- brcmfmac asks for `brcm/brcmfmac43569.bin` only on USB (no NVRAM, no CLM
  blob); the firmware is a TRX image (version 7.42.143.25015). Fire OS also
  carries an NVRAM file, `bcm43569a2.nvm`, which brcmfmac on USB never asks for.
- btbcm tries `brcm/BCM.<first compatible>.hcd` whatever name it knows for the
  chip, before the generic `brcm/BCM.hcd`.
- `orchard install` (and `--disk`) puts them in the firmware mixin;
  `orchard run --device tank --firmware` appends them to the initramfs.

## Open

- CPU1 to CPU3 do not come online.
- USB network: the gadget comes up, its DHCP server fails with "Protocol not
  available"; cause unknown.
- Wi-Fi and Bluetooth: the kernel side (Wi-Fi power and USB host on usb1, the
  Bluetooth node on UART1) is not set up yet; nothing has run on the chip.
- GPU (lima), IOMMU for RDMA1, and booting without `clk_ignore_unused` untested.
- Download mode on a stick whose eMMC still boots needs the test-point short at
  power-on (`[boot] entries = ["testpoint"]`).
