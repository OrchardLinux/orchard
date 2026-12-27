# Galaxy S6 (SM-G920F, zeroflte) bring-up

| Identity | Value |
| --- | --- |
| Chip | Samsung Exynos 7420 (`model_info-chip` 7420), board revision 11 on the bring-up unit |
| Device tree | `samsung,zeroflte` |
| Download mode | USB `04e8:685d`; its partition table names the chip `LSI7420` |
| U-Boot's fastboot | USB `18d1:d00d`, `product` is `samsung-zeroflte` |
| Boot route | `u-boot` (routes.toml) |

## How U-Boot gets on the phone

`orchard run --device zeroflte --bare --u-boot DIR` builds U-Boot from the tree
DIR (`boot/u-boot/build.py`), packs it as the boot image Samsung's bootloader
takes (`boot/u-boot/samsung_image.py`), and writes it into `BOOT` (28 MiB) in
download mode: phone off and connected, hold Volume Down, Home and Power; when
the warning shows, press Volume Up. The phone restarts into U-Boot's fastboot.

U-Boot's source is [OrchardLinux/u-boot](https://github.com/OrchardLinux/u-boot),
branch `main`: clone it and give its directory as DIR.

## Prior work

The port builds on yaxiaiyuting/sad-linux (SM-G9209: the PCIe host, UFS, USB and
timers, by DSH) and meizu-pro5-dev/linux (Meizu PRO 5, the same chip: the display
and its clocks, by 404698-FDU). Their commits in OrchardLinux/linux and
OrchardLinux/u-boot carry their names.

## Open work

- The display runs on the link the bootloader set up: there is no driver for the
  MIPI DSI link and the panel yet.
- Processor idle states; each speed change costs about 3 ms of processor time.
- Cameras, fingerprint, sensors and modem.
- A sleep within seconds of the start, before the shell is up, leaves the screen
  dark until a restart.
- Installing starts from U-Boot's fastboot: hold Volume Down at the start.

## Results

- 2026-12-25: U-Boot 2026.07 with the S6 port starts from `BOOT` and answers
  fastboot 4 s after the restart; 64 MB into RAM in 2.05 s.
- 2026-12-25: Linux 7.4 (`orchard_apple4k_defconfig`, the apple-4k kernel) starts
  from RAM through U-Boot with `orchard run` (minimal-boot), on USB 2 s after the
  command: four Cortex-A53 cores, 2.7 GB of RAM, simpledrm on the bootloader's
  1440x2560 picture, USB serial at high speed; its clock ran 20.05 s in 20.05 s.
  The Cortex-A57 cores were still off.
- 2026-12-25: hardware-check from RAM: UFS (KLUBG4G1BE, HS-G2 series B, two
  lanes) with all 18 partitions of the phone; `RECOVERY` and `RADIO` hash as in the
  backup. The protector's registers are the secure firmware's: Linux asks it to
  open the device (SMC 0xc2001810, 0xc2001820). SSH over USB works. A restart from
  Linux is back in U-Boot's fastboot after 7 s, no buttons (PMU SWRESET; without
  the syscon restart driver the phone hangs).
- 2026-12-25: all eight cores: U-Boot wakes the Cortex-A57 cluster's debug block
  (PMU 0x105c2440, bits 16 and 17) before Linux asks PSCI for its first core. All
  eight at full load for 20 s without a fault. `fastboot reboot bootloader` in U-Boot
  leads to download mode, so orchard replaces U-Boot without buttons.
- 2026-12-25: power chips, touch, GPU and Wi-Fi from RAM. The wiring comes from the
  device tree of the phone's own LineageOS for hardware revisions 10 and 11: the
  second power chip (S2MPB02) is on hsi2c_2, not where ports for other S6 models have
  it. The Wi-Fi module's maker (`semco3rd`) is in `misc/conn/.cid.info` on USERDATA;
  with its firmware missing at the first probe, brcmfmac leaves the chip in a state
  where every later try times out until the next start.
- The UFS disks' letters change between starts (the same partition was sda15 and
  sdb15): find partitions by name.
- 2026-12-25: `orchard install omarchy-a` puts Omarchy A into USERDATA and its
  kernel beside U-Boot in `BOOT`, in 105 s; it starts by itself, on USB 8 s after
  a restart. The desktop (labwc, Quickshell) draws on the Mali-T760 through panfrost.
- 2026-12-25: battery and charger (MAX77843 on hsi2c_1): the gauge's level, current
  and cycles; charging at 500 mA to 4.35 V with the battery's thermistor on the
  Exynos ADC. The gauge's own temperature is stale: the charger uses the thermistor.
- 2026-12-25: Bluetooth on the audio block's UART (0x11460000), which hangs at the
  end of the LPASS interrupt and clock gates: the UART has to hold its block awake.
  The audio PLL's fraction is signed (M 33, K -15204, S 2 is 196.608 MHz).
- 2026-12-25: `reboot bootloader` in Linux leaves 0x1234567d in PMU INFORM3
  (0x105c080c) and U-Boot then stays in fastboot. Reading 0x105c0818 hangs the phone.
- 2026-12-25: sound: WM1840 codec on spi_0, MAX98505 amplifier on hsi2c_0. What kept
  it silent, in order: the S2MPS15 on this phone is a later revision with the LDO25
  and LDO26 registers swapped, so the codec had no core supply; the audio block's
  SMMU (0x114e0000) comes up blocking, so the DMA controller never fetched its
  first instruction; the PMU's clock output has to be set to the oscillator (16);
  and the codec's audio pins start as GPIOs. The earpiece sits between both sides of
  HPOUT3 and needs mono mode. Reading through 0x11400000 to 0x1140003c hangs the phone (which one is unknown).
- 2026-12-25: the MAX77843's USB switch tells the kind of port. Its driver turns off
  the chip's own switching, so it has to look at the cable at once: USB is cut until then.
  USB_DWC3 depends on EXTCON: with EXTCON=m it becomes a module and USB never comes up.
- 2026-12-25: the S2MPS15's clock (interrupt on gpa3-7) keeps the time over a restart.
- 2026-12-25: CPU speed: both clusters' clocks (0x11800000 Cortex-A57, 0x11900000
  Cortex-A53) are laid out as the Exynos 5433's, but their mux status reads 0 for the
  PLL and 1 for the bus PLL, not 1 and 2. BUCK2 and BUCK3 supply them; the bootloader
  leaves 1.2 GHz at 0.775 V (BUCK2). 400 to 1500 and 1400 MHz, with the highest voltage
  of Samsung's tables for each: right answers at every speed, and the time a hash takes
  follows the speed. Idle from RAM: 53 to 54 C; one busy core settles at 57 to 62 C
  (slowed from 60 C on), two reach 65 C within 2 s.
- 2026-12-26: first start of the desktop: eight busy cores went from 70 to 90 C faster than
  one step at a time slows them, so 78 C now drops both clusters to 800 MHz or less; it
  then peaks near 76 C and rests at 62 C with the battery at 34 C. The chip's fused
  voltage group (0x101e0160) is read through the firmware; a direct read restarts the phone.
- 2026-12-25: the four Cortex-A53 are r0p2 and have erratum 843419: libgcrypt crashed
  in 123 of 136 runs on them and in none of 148 on the Cortex-A57. Arch Linux ARM links
  without the workaround; Omarchy A repairs its programs (`fix-cortex-a53-843419`).
- 2026-12-25: powering off with the cable plugged in halted Linux but left the phone on
  (LED lit). Samsung's kernel restarts instead of powering off while a charger is
  connected. Not tried without the cable yet.
- The firmware (Wi-Fi NVRAM, Bluetooth patch) comes from Samsung's G920FXXU6EVG1.
  Its Bluetooth patch is one file for all module makers; the NVRAM is the default
  one, not `_murata` or `_wisol`: phones with those modules are untested.
- 2026-12-26: DECON drives the panel in command mode: 479 frames at 59.8 a second,
  off and on again, console text on the panel. Reading 0x13ad0008, a gap in the
  display's clock block, restarts the phone.
- 2026-12-26: s2idle: nine sleeps over a night without a failure, the longest about
  3.5 h; the power button lights the screen in about 0.7 s, and touch works after
  it.
- 2026-12-27: the kernel's final commits on current `main`, from RAM: USB serial, SSH,
  display, touch controller, GPU and Bluetooth start, without a kernel crash. The same
  kernel starts on the iPad Air 2 (j81). A RAM payload has no `brcmfmac4358-pcie.bin`
  (only installed systems get the public firmware), so Wi-Fi fails there with
  "Dongle setup failed".
