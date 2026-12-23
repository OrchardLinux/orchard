# Orchard recovery

One RAM recovery image for every device that shares the kernel: it carries each device's DTB and m1n1 boots with the matching one.

Public recovery includes all modules, indexes, device scripts, a Python runtime from the verified public Arch base, and static BusyBox, Dropbear and Wi-Fi tools (`wpa_supplicant`, `wpa_cli` and `iw`; WPA2, libnl, internal crypto). RAM images get the same tools, a static `sfdisk` (BusyBox's `fdisk` writes no GPT) and `orchard-warm-restart` (BusyBox has no kexec). Private firmware is transferred only after fresh ADT retrieval.

- `python -m orchard.image.prepare_runtime`: stage public files using explicit base, module and root-receipt inputs.
- `python -m orchard.image.recovery`: pack the runtime and assemble loader, bootargs, the DTBs, kernel and initramfs.
- `orchard-write.c`, `orchard-install-usb.c`: the installer's static image writer and its raw-USB receiver ([install protocol](../../../docs/install-protocol.md)); `build-tools` builds them with the other static tools, and they ship in `install-tools.tar.gz`, not in recovery images.
- `orchard-disk-usb.c`: a disk file on the computer as a block device here, over raw USB ([disk protocol](../../../docs/disk-protocol.md)), for the live root and `install --disk`; built and shipped the same way.
- `orchard-emmc.c`: an eMMC's RPMB frames (Linux's MMC ioctls) and a bounded register window (`/dev/mem`), for installs that write a board's whole eMMC from the computer (the Fire TV Stick, [bring-up](../../../docs/bring-up/tank.md#install-onto-the-emmc-untested)); built for both architectures, shipped in `install-tools.tar.gz`. The armv7 tools also carry the stick's boot pieces (`../../mediatek/tank`).
- `orchard-warm-restart.c`: a RAM session's warm restart into another kernel: refuses NVMe (no handover), has the A12's GPU driver hand its GPU over (booted with `agx.kexec=1`; refused while a program has it open), unloads the other GPU, video decoder and AOP modules, then `kexec_file_load` and the jump ([fast restart](../../../docs/bring-up/fast-restart.md#ram-sessions-spin-table-parking-and-orchard-warm-restart)).
- `ram-tools.toml`: which static tools a RAM payload carries, where in its root and with which mode. `build-tools` checks it names only tools it built and publishes it beside them; orchard's command line stages exactly what it names, so a new RAM tool is a line here.
- `init`: early pseudo-filesystems, USB key provisioning, and the switch to the installed system after `orchard-device start`.
- Device operations (`bootstrap`, `status`) and the storage fence: hardware `runtime/recovery/`; shared payload generation: `orchard.image.runtime`.
- Distro assembly is owned by its consumer, not this package; see [BUILD.md](../../../../BUILD.md).

The default keeps framebuffer console output hidden with `fbcon=map:9`, while retaining normal UART logging for hardware timing compatibility. `--verbose` explicitly enables visible diagnostics. Logo preservation remains mandatory; a later modeset still needs hardware verification.

Initial SSH access is key-only, provisioned through the physical USB serial shell.
