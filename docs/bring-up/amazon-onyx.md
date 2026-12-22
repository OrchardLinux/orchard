# Amazon Fire HD 8 / HD 8 Plus (2020, `amazon-onyx`, MediaTek MT8168) — Bring-up RFC

Bring-up report for running **Omarchy A (`aarch64`)** on a non-Apple ARM64 tablet
(Amazon Fire HD 8 Plus 10th Gen, MT8168 + MT6631) using the downstream Android
4.14.87 kernel from [sasobhabha/onyx-linux (`omarchy` branch)](https://github.com/sasobhabha/onyx-linux/tree/omarchy).

## Hardware & Boot Summary

- **SoC**: MediaTek MT8168 (quad-core Cortex-A53, 4 KiB pages, 3 GB RAM on Plus)
- **Bootloader**: MediaTek LK (Android boot header v1; `fastboot boot` disabled, booted via `recovery` for diskless RAM boot and `boot` for eMMC)
- **DTBs**: 5 hardware revision DTBs (`proto`, `hvt`, `evt`, `dvt`, `pvt1_1`) extracted from `Image.gz-dtb` under `devices/amazon-onyx/dtbs/`
- **Storage**: `/dev/mmcblk0p19` (`userdata`, 25.2 GB ext4)
- **Display**: MTK `fbdev` (`/dev/fb0`, 800x1280, no `/dev/dri`) — bridged via `Xorg` (`fbdev` + `fbkick` `FBIOPAN_DISPLAY`) → `labwc` (`WLR_BACKENDS=x11`, `WLR_RENDERER=pixman`) + `wlr-randr 800x1280` + `swaybg` (Omarchy wallpaper via Arch-aware `bwrap-shim`) + `waybar` + `fuzzel`
- **Touch & Power**: Goodix (`/dev/input/event3`) via `xf86-input-evdev` (`Mode "Absolute"`, `IgnoreRelativeAxes "true"`); Power-button sleep/wake (`KEY_POWER` on `/dev/input/event1`) + `wvkbd`-compatible lockscreen (`onyx-powerd` / `onyx-lockscreen`)
- **Wi-Fi**: MT6631 CONNSYS (`wmt_drv.ko`, `wmt_chrdev_wifi.ko`, patched `onyx_shim.ko`, `wlan_drv_gen4m.ko`, `wmtboot`) + `wpa_supplicant` / `udhcpc` with boot auto-connect
- **Sensors & Rotation**: BMA255 accelerometer (`/sys/class/sensor/m_acc_misc` + `/sys/bus/platform/drivers/gsensor/sensordata`) driving `onyx-autorotate` → `wlr-randr --output X11-1 --transform`
- **Init**: OpenRC 0.55.1 (replacing `systemd` on 4.14.87 due to missing `openat2()`, `pidfd_open()`, Landlock; `quickshell` stalls in Qt 6.11 `forkfd` `pipe_wait` on 4.14)

## Orchard Schema Notes (for Upstream Discussion)

Orchard's current schemas and `tests/test_catalog.py` assume Apple A-series boards
(`apple_products`, `model_numbers`, `[match.dfu]`, `methods.toml`, and `OrchardLinux/linux`
mainline lock files). Supporting Android/MediaTek ARM64 targets upstream would require:

1. Making `apple_products`, `model_numbers`, and `[match.dfu]` optional for non-Apple devices in `schemas/` and `tests/test_catalog.py`.
2. Adding an `android-bootimg-v1` loader and `fastboot-recovery-ram` / `fastboot-boot` method to `methods.toml`.
3. Allowing external/downstream platform kernel sources (or porting MT8168 to `OrchardLinux/linux` mainline).
