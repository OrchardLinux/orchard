# iPhone 5 (Global), N42

The first A6 (S5L8950X, two Apple Swift ARMv7s cores, 1 GiB) board of the
apple-armv7 platform. The kernel side is the S5L8950X series for
OrchardLinux/linux `armv7`: SoC core, PMGR gates and USB PHY, the iPhone 5
peripherals and NAND. The device tree is `s5l8950x-n42.dts`, which
includes `s5l8950x-5.dtsi` (what the N41 and N42 share) and `s5l8950x.dtsi`.

## Boot method

The board boots like every 32-bit board: the `ibss` route and its
`ibss-m1n1` method (`docs/platforms-and-builds.md`, "32-bit boot"), a
patched iBSS and iBEC, Apple's DeviceTree, then the 32-bit m1n1 with `bootx`.
The tested starting point was an iPhone5,2 already jailbroken on iOS 8.4.1
(12H321), entering kDFU with kloader (OrchardLinux/m1n1#17). m1n1 supplies the RAM layout, scanout,
initrd, and per-device wireless addresses and touch calibration to Linux.

## What ran

One iPhone5,2 (iOS 8.4.1, 12H321), from RAM, with OrchardLinux/linux `armv7`
plus the S5L8950X series, built with clang 19 in the platform's toolchain
image.

| Feature | Seen | Notes |
|---|---|---|
| CPUs | both cores online, the USB shell reached | The A6 has no ARM PMU. The clocksource is the 24 MHz watchdog counter; each core has its own AIC timer. |
| USB serial and network | `ttyGS0` shell, CDC networking | No `clk_ignore_unused`: the PHY holds its PMGR gates. |
| Display | simplefb and fbcon on iBoot's 640x1136 scanout | |
| Backlight | LM3534 on, brightness 300 written and read back | |
| NAND | The iOS System partition mounts read-only; the installer kernel permits writes inside the Linux partition fence | SanDisk PPN, 2 buses x 2 CAUs x 1056 blocks. The Data partition is read but encrypted. |
| Wi-Fi | WPA2 on 5 GHz, DHCP, DNS and HTTP | BCM4334 on HSIC port 4. |
| Bluetooth | the patchram loads, `hci0` answers | Not brought up or scanned yet. |
| Battery | percentage, voltage, current, temperature, capacity and cycles | bq27540 over HDQ on UART5. |
| Charger | +0.44 to +0.52 A into the battery with Berkay's separate D1972 policy | Landed instead as a D1972 entry of the shared charger (linux#254): a fixed 1000 mA input target with sag backoff, not yet run on a device. |
| Touch | the kernel boots the digitizer; one-finger frames with moving coordinates | `/dev/input/event0` and multi-touch not checked yet. |
| Buttons | gpio-keys probes | Presses not checked. |

## Firmware

`firmware.json` builds the Wi-Fi firmware (`centennial.trx` with the
`heineken-m-ms.txt` NVRAM), the Bluetooth patchram (`BCM4334B1 37.4 MHz
Centennial Murata` from BlueTool) and `N42.mtprops` from the 12H321 IPSW.

It also takes the GPU's microkernel out of the kernelcache:
`apple/sgx543-s5l8950x.fw`, from the `sgx543-from-kernelcache@1` step. The
A6's GPU kext is another build than the A5's (class `SGXDriver543RC2`,
`__data` 0x14eb4 and `__const` 0x300 bytes), so the A6 has its own file
and the kernel driver its own offsets into it. It needs a tools release
whose step takes that class. The kernel driver for it is in orchard's kernel
since [linux#209](https://github.com/OrchardLinux/linux/pull/209) (Berkay's
[linux#61](https://github.com/OrchardLinux/linux/pull/61)); the desktop draws
on the GPU once the 32-bit SGX Mesa driver ships (mesa#32).

For Mesa on kernel UAPI 3 the same peripheral recipe takes 168 bytes of the
GL event program from the 12H321 system volume. The installer writes the
verified program and its two-line manifest to `/usr/local/lib/sgx2d`.
Set `ORCHARD_FIRMWARE_ROOT` to the root of a locally readable copy of the
8.4.1 system volume and `ORCHARD_FIRMWARE_KERNELCACHE` to its decoded
kernelcache before running `orchard fw build n42 --type peripheral --out ./firmware` or
`orchard install`. Each local input must match the recipe hash. The restore
version used for the bootloader is independent of the peripheral firmware.

The recipe also assembles the VXD390 H.264 decoder's 40 KiB MTX image
from the same decoded kernelcache and verifies its SHA-256 before
installing it as `lib/firmware/apple/vxd390-fsa.bin`. It requires an
Orchard tools release with the `vxd390-firmware-from-kernelcache@1` step.

The touchscreen takes one complete HBPP DATA packet from the `C1F57,1`
profile in N42.mtprops. The recipe checks the output hash and installs the
64,340-byte packet as `apple/z2-n42.bin`. The kernel receives touch and
proximity calibration separately through the device tree.

## N41

The iPhone5,1 (N41) is the same phone without the CDMA bands, which Linux
does not drive. `s5l8950x-n41.dts` uses the same include, but no N41 has run
it. Its GPU is in that include too; it has no GPU firmware recipe yet, because
orchard's firmware tool reads only IM4P kernelcaches from an IPSW, not the
32-bit IMG3 ones, so the hash of N41's `sgx543-s5l8950x.fw` could not be
measured from its own IPSW. The kernel builds its device tree, but Orchard
doesn't build or boot the N41 yet: its `boot.json` has no 8.4.1 (12H321)
build and no keys for that build's iBSS, iBEC and DeviceTree, which the
`ibss-m1n1` route needs, and its Wi-Fi, Bluetooth, touch and camera firmware
live on the 8.4.1 system volume, an encrypted disk image for which no recipe
carries the published key yet (`docs/firmware-recipes.md`, Published keys),
so their hashes have not been measured.
Once the keys are checked by decrypting each member (as for the N42) and a
recipe pins that firmware, `devices/n41/device.toml` gets its `[kernel]`
back.

## Unmerged code

- `contrib/brkosebay-d1972-charger` (OrchardLinux/linux tag, Berkay's
  linux#62): the D1972 charging policy as iOS runs it, with the per-unit
  USB input-limit calibration (`apple,usb-input-limit-calibration`, passed
  by m1n1) and the thermal charge limits (`apple,charge-limits = <900 570
  420 270>`).
- OrchardLinux/linux#69 (draft): the fenced N42 NAND writer and the
  installation to NAND; tracked with the iPad 3's writer in
  OrchardLinux/orchard#610.

## Open work

- The charger's input-limit calibration and charge limits as shared
  features of the charger for every Dialog PMU, not D1972-only code.
- Charging by detected source (Apple charger, BC1.2): needs the D1972's
  data-monitor ADC channel described.
- Bindings for `apple,pmu-d1972`, `apple,lm3534-backlight`, the DWI and
  the HDQ block, with the A5 platform's.
- Run the landed kernel on an N42 and move each "untested" feature in
  `device.toml` to what it shows. The USB network speed-up (linux#248)
  needs a measurement there too.
- The iPhone 5c (N48, N49) is S5L8950X as well: the chip's blocks are in
  `s5l8950x.dtsi`, but its wiring needs its own ADT.
