# Amazon Fire HD 8 / HD 8 Plus (2020, `amazon-onyx`, MediaTek MT8168)

Bring-up report for running **stock Omarchy A `0.6.3-2` (`aarch64`)** on the
Amazon Fire HD 8 Plus (10th Gen, MT8168 + MT6631, 3 GiB RAM, `dvt`, KD/HSD
`jd9365d` panel) on **mainline Linux 7.4** (paired with
[OrchardLinux/linux#606](https://github.com/OrchardLinux/linux/pull/606)).

## Boot Route

Onyx takes the **`u-boot` route** (`routes.toml`): stock MediaTek LK starts the
chainloaded U-Boot in `boot` (`/dev/mmcblk0p14`), with a rescue copy in
`recovery` (`/dev/mmcblk0p15`). U-Boot reads `/boot/extlinux/extlinux.conf` from
`userdata` (`/dev/mmcblk0p19`) with `sysboot` (`boot_emmc` in `onyx.env`), so
`devices/onyx/install.toml` puts the installed root on `userdata` and uses
`loader = "extlinux"` with no separate boot partition.

U-Boot shows its boot screen for two seconds and starts Linux. A volume key
opens its menu (volume keys move, power selects); choose **U-Boot fastboot**
there. LK's own fastboot is reached by holding **Volume Down** at power-on and
is used once to flash U-Boot into `boot`; do not hold a volume key at power-on
to reach U-Boot.

Orchard builds U-Boot with its `boot/u-boot` recipe and packs the image LK
takes with `boot/u-boot/onyx_image.py`: a synthetic arm64 Image whose `code1`
branch reaches a trampoline that copies U-Boot to `0x40080000`, inside the
Android boot image LK accepts. Flash that image once into `boot` over LK's
fastboot: `fastboot flash boot <u-boot-onyx.img>`.

U-Boot's fastboot reports `product=amazon-onyx`, so orchard finds the board:
`orchard run --device onyx` with a kernel, device tree and initramfs (or a
built project) starts Linux from RAM, and `orchard install omarchy-a` writes
the system to `userdata` with its extlinux entry in `/boot`. The MT6631
Wi-Fi/Bluetooth and Goodix touch firmware comes from Amazon's Fire OS update
(`devices/onyx/mediatek.toml`), downloaded on first use.

## Hardware & Boot Summary (Cold-Boot Verified on eMMC)

- **SoC & RAM**: MediaTek MT8168 (quad-core Cortex-A53, Mali-G52 r1 MC1 GPU, 4 KiB pages, 2 GiB / 3 GiB RAM)
- **Boot Chain**: Stock MediaTek LK → 3 GiB `dvt` chainloaded U-Boot (packed by `boot/u-boot/onyx_image.py`, `framebuffer@f7850000`, `0xb3000000` RAM) flashed to `boot` (`/dev/mmcblk0p14`) and `recovery` (`/dev/mmcblk0p15`) → `/boot/extlinux/extlinux.conf` on `userdata` (`/dev/mmcblk0p19`) → `/boot/Image-7.4` + `/boot/dtbs/mediatek/mt8168-amazon-onyx-3g.dtb`
- **Init & Session**: Stock **`systemd` PID 1** (`init=/usr/lib/systemd/systemd`) with stock `greetd` (`arch-ipad-login-session`), `omarchy-powerd`, `systemd-timesyncd`, `iio-sensor-proxy`, `NetworkManager`, `bluetooth.service`, and `sshd.socket` (zero OpenRC, zero custom UI applets or shims)
- **Display & GPU**: `mediatek-drm` (`DSI-1` `800x1280`, `amazon,onyx-jd9365d-kd-hsd` in `panel-jadard-jd9365da-h3.c` + `mtk_dsi.c`) + **`panfrost` (`Mali-G52 r1 MC1`, `/dev/dri/renderD128`)** with Arch ARM `extra/mesa` (`kmsro`). Runs **100% stock Omarchy A `0.6.3-2`** natively on `labwc` (`WLR_BACKENDS=drm,libinput`, `WLR_RENDERER=gles2`) with stock Quickshell (`qs`), stock lockscreen (`omarchy-shell lock lock` with `/etc/pam.d/omarchy-lock-password`), and stock `omarchy-settings`
- **Audio**: Native `mt8365-mt6357` ALSA card (`amazon-onyx`) + UCM2 (`system/alsa/ucm2/MediaTek/amazon-onyx/` + `conf.d/amazon-onyx/` symlinks) + `mt6357-accdet` 3.5 mm jack detection + PipeWire/WirePlumber (`Built-in Audio Speakers` + `Built-in Audio Built-in microphone`)
- **Wi-Fi & Bluetooth**: MT6631 CONNSYS (`wlan0` managed natively by NetworkManager, with `wifi.scan-rand-mac-address=no` and post-registration `nmcli` managed/rescan hook); native **BlueZ 5.88** (`hci0`, `Powered: yes`, scanning verified) via `hci_vhci` + `onyx-bt-bridge` (`/dev/stpbt` ↔ `/dev/vhci`), bound in Quickshell
- **Input, Power, Battery & Sensors**: Goodix GT9xx touchscreen (`goodix-ts` + `libinput` with stock `labwc-rc.xml`), `mt6370-backlight` (`0..1365`), `mtk-pmic-keys` / `mt6779-keypad` / `gpio-keys` (hall sensor), BMA255 accelerometer via stock `iio-sensor-proxy` (`ACCEL_MOUNT_MATRIX="0, 1, 0; -1, 0, 0; 0, 0, 1"`) + `arch-ipad-rotate-output`, native `mt6357-battery` + `mt6370-charger` + `tcpci_mt6370` USB-C PD, and native Linux 7.4 S3 `mem` deep sleep
- **Cameras**: Dual `GC2375H` (`1600x1200` front & back) via `i2c-mux-pinctrl` + `phy-mtk-mipi-csi-0-5` + `mtk-seninf` + `mtk-camsv` + `libcamera` / `pipewire-libcamera` (`Built-in Back Camera` + `Built-in Front Camera`, live `1600x1200` frame capture verified)
- **Credits**: Mainline Linux 7.4 patchset, U-Boot chainloader, and UCM2 adapted from [frost-1256/onyx-linux](https://github.com/frost-1256/onyx-linux/tree/mainline-7.4) and [hanaretamae/android_kernel_amazon_mt8168](https://github.com/hanaretamae/android_kernel_amazon_mt8168), with KD/HSD panel integration and 3 GiB `dvt` configs in [sasobhabha/onyx-linux](https://github.com/sasobhabha/onyx-linux/tree/omarchy/mainline-7.4).
