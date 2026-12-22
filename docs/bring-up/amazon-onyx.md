# Amazon Fire HD 8 / HD 8 Plus (2020, `amazon-onyx`, MediaTek MT8168) — Bring-up RFC

Bring-up report for running **Omarchy A (`aarch64`)** on a non-Apple ARM64 tablet
(Amazon Fire HD 8 Plus 10th Gen, MT8168 + MT6631) using the downstream Android
4.14.87 kernel from [sasobhabha/onyx-linux (`omarchy` branch)](https://github.com/sasobhabha/onyx-linux/tree/omarchy).

## Hardware & Boot Summary

- **SoC**: MediaTek MT8168 (quad-core Cortex-A53, 4 KiB pages, 3 GB RAM on Plus)
- **Bootloader**: MediaTek LK (Android boot header v1; `fastboot boot` disabled, booted via `recovery` for diskless RAM boot and `boot` for eMMC)
- **DTBs**: 5 hardware revision DTBs (`proto`, `hvt`, `evt`, `dvt`, `pvt1_1`) extracted from `Image.gz-dtb` under `devices/amazon-onyx/dtbs/`
- **Storage**: `/dev/mmcblk0p19` (`userdata`, 25.2 GB ext4)
- **Display**: MTK `fbdev` (`/dev/fb0`, 800x1280, no `/dev/dri`) — bridged via `Xorg` (`fbdev` + `fbkick` `FBIOPAN_DISPLAY`) → `labwc` (`WLR_BACKENDS=x11`, `WLR_RENDERER=pixman`) + `wlr-randr 800x1280` + `swaybg` (Omarchy wallpaper via Arch-aware `bwrap-shim`) + mobile-friendly `waybar` (Omarchy `omarchy.ttf` logo, `wlr/taskbar`, status icons) + bottom-layer floating home dock + dark `adw-gtk3-dark`/`Papirus-Dark` theming + `labwc` titlebars (`iconify,max,close`)
- **Touch & Power**: Goodix (`/dev/input/event3`) via `xf86-input-evdev` (`Mode "Absolute"`, `IgnoreRelativeAxes "true"`); `onyx-powerd` handles Power (sleep/wake + fullscreen GTK3 `GtkLayerShell` PIN lockscreen), Volume Up/Down (`wpctl`), 3.5 mm headphone jack (`ACCDET`), and magnetic cover (`odm:hall_sensors`)
- **Wi-Fi & Bluetooth**: MT6631 CONNSYS (`wmt_drv.ko`, `wmt_chrdev_wifi.ko`, patched `onyx_shim.ko`, `wlan_drv_gen4m.ko`, `wmtboot`) + `wpa_supplicant` / `udhcpc` with boot auto-connect; MT6631 Bluetooth (`bt_drv.ko` `/dev/stpbt`) verified (`HCI Reset -> 040e0401030c00`) with `/dev/stpbt <-> /dev/vhci` bridge staged for `CONFIG_BT_HCIVHCI=y` kernel builds
- **Audio & Battery**: MT8168/MT6357 ALSA (`mt-snd-card`) + static PipeWire sink/source (`hw:0,0` / `hw:0,3`), `pipewire-pulse`, `pipewire-alsa`, and automatic speaker ↔ 3.5 mm headphone routing; accurate IR-compensated Li-ion OCV battery gauge daemon writing `/sys/devices/platform/battery/UI_SOC`
- **Sensors & Rotation**: BMA255 accelerometer (`/sys/class/sensor/m_acc_misc` + `/sys/bus/platform/drivers/gsensor/sensordata`) driving `onyx-autorotate` → `wlr-randr --output X11-1 --transform`
- **Init & Userspace**: OpenRC 0.55.1 (musl loader isolated to `/opt/openrc-musl/lib/` via `patchelf` so Arch userspace stays pure glibc) replacing `systemd` on 4.14.87; full `omarchy-a` suite (`folio-touch`, `omaweb`, `omacalc`, `omactivity`, `omafox`, `foot`, `firefox`, `yay`, `btop`, `nvim`, touch Omarchy Settings)
- **Known Hardware Gaps on 4.14.87**: No PowerVR GE8300 DRM/Mesa driver (software `pixman` only); internal cameras use proprietary Android `/dev/kd_camera_hw` + `/dev/camera-isp` (no V4L2 capture driver, `/dev/video0..2` are `mtk-vcodec-dec`/`enc`/`warp`); BlueZ `hci0` awaits a kernel rebuild with `CONFIG_BT_HCIVHCI=y`
- **Paired Omarchy A PR**: [OrchardLinux/omarchy-a#567](https://github.com/OrchardLinux/omarchy-a/pull/567)

## Orchard Schema Notes (for Upstream Discussion)

Orchard's current schemas and `tests/test_catalog.py` assume Apple A-series boards
(`apple_products`, `model_numbers`, `[match.dfu]`, `methods.toml`, and `OrchardLinux/linux`
mainline lock files). Supporting Android/MediaTek ARM64 targets upstream would require:

1. Making `apple_products`, `model_numbers`, and `[match.dfu]` optional for non-Apple devices in `schemas/` and `tests/test_catalog.py`.
2. Adding an `android-bootimg-v1` loader and `fastboot-recovery-ram` / `fastboot-boot` method to `methods.toml`.
3. Allowing external/downstream platform kernel sources (or porting MT8168 to `OrchardLinux/linux` mainline).
