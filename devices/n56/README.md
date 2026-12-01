# iPhone 6 Plus, N56

Hardware identity, boot assets and the firmware recipe are in
[`device.toml`](device.toml). This file tracks what still needs testing,
open work, and contributed code that is not in the tree yet.

## Tested

- **Display**: the 1080x1920 DSI panel works; the desktop runs on it.
  The boot console framebuffer alone can exhaust the board's 16 MiB CMA
  region (the display pipe allocates from CMA), which leaves the
  compositor without a scanout buffer and the screen on the splash logo:
  the boot entry needs `cma=48M` (or a larger reserved-memory node).
- **Touchscreen**: works, confirmed on hardware. Same generation-1
  controller on SPI2 as the N61 (GPIO185 chip select, GPIO2 reset,
  GPIO3 interrupt, chestnut/D2186 supplies, the PMGR touch clock);
  firmware from this board's own `N56.mtprops` (personality C1F5A,1).
  Needs the N56 device tree and driver match data in
  [OrchardLinux/linux](https://github.com/OrchardLinux/linux).
- **Wi-Fi** (BCM4345, module MUR), **USB serial and network**, and
  **storage** (ANS1, read and write): confirmed in the same session.
- **Battery status and charging**: works, confirmed on hardware. The
  SN2400 (Tigris) charger at i2c1 0x75 owns the battery HDQ mux the
  UART5 bq27540 gauge answers through, as on the N61; the device tree
  never brought it up, so every gauge read failed with -EIO. With the
  charger, mux and gauge wired (OrchardLinux/linux#79): capacity 58 %,
  status Charging, voltage 3.967 V, current 650 mA, temperature
  29.8 °C, charge-full 2367 mAh; the charger follows the USB host's
  grant (2000 mA).

## Needs testing

**GPU (A8, PowerVR GX6450).** The board has the iPod touch 6's A8 GPU, and
its device tree enables it (OrchardLinux/linux, "arm64: dts: apple: t7000: Enable the GPU on the other T7000 …"). The
driver has only run on the iPod touch 6 (N102) so far. Test with
[`examples/ipod-gpu-drm`](../../examples/ipod-gpu-drm/README.md)
(`--device n56`) and report the output of `a8-gpu-drm-test probe` with
its kernel lines, and the ladder's `RESULT` lines.

**Backlight range, buttons, Bluetooth pairing, suspend and resume, and
screen on/off** have not been exercised yet. Charging from a wall
adapter is untested (only a Linux host port so far).

## Unmerged code

None.
