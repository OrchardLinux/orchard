# Device bring-up

Bring Orchard to a device it doesn't run on yet. A boot log or a partial port is
already worth a pull request; the desktop and the installer come by themselves
once the device boots and installs.

Field reports include the iPad mini 2 [Wi-Fi (J85)](bring-up/j85.md) and
[Cellular (J86)](bring-up/j86.md), and the [iPhone XR (N841)](bring-up/n841.md),
the first A12 board. They record those boards' first boots; all three now
install and run the full Omarchy A desktop
([compatibility](compatibility.md#does-my-device-work)).
The [iPad 8 (J171a, J172a)](bring-up/j171a.md) page lists what is ready for
its first boot. The [iPad mini 5 Wi-Fi (J210)](bring-up/j210.md) page records
that board's first Orchard install. The [A12Z iPad Pros (J417, J418, J420,
J421)](bring-up/a12z.md) page records Paul Praschl's J417 port and what
Orchard takes from it. The [iPhone 5c (N49)](bring-up/n49.md) page records its first
RAM boot, and the [iPad 4 (P103)](bring-up/p103.md) page its storage speed-up
and first GPU step. The [iPhone 4s (N94)](bring-up/n94.md) page records its
clock and the first read of its internal storage.
USB host over Lightning on the A12 is researched, not built:
[USB host on the A12](bring-up/usb-host-a12.md).

## 1. Get the tool

```sh
curl -fsSL https://raw.githubusercontent.com/OrchardLinux/tools/main/install.sh | sh
orchard doctor
```

`orchard doctor` shows what this computer has and lacks for building and
booting (Podman, git, Python, USB access on Linux); `orchard setup NAME` gets
one of them. `orchard update` keeps the tool current.

## 2. Find your device

Put the device in DFU mode and run:

```sh
orchard devices
```

It prints the chip and board, also for devices Orchard doesn't know. Look the
device up in the [compatibility table](compatibility.md):

- **It installs already:** install it ([Omarchy A](https://orchardlinux.org/omarchy-a)), nothing to bring up.
- **It's listed as known:** its identity and Apple boot files are recorded
  (`devices/BOARD/`); bring-up starts here.
- **It's missing:** `tools/catalog/generate write --linux ../linux` rebuilds
  the catalog from public sources and adds boards it finds there; for anything
  else, open an issue.

## 3. Get the sources

```sh
git clone https://github.com/OrchardLinux/orchard
git clone https://github.com/OrchardLinux/linux     # the kernel: device trees and drivers
git clone https://github.com/OrchardLinux/m1n1      # only if the boot loader needs work
git clone https://github.com/OrchardLinux/u-boot    # the same, for Android devices
```

Work on a branch in each.

## 4. Let an agent do the legwork

Open the checkouts in a coding agent (Claude Code or similar) and tell it which
device you have and what you want, for example "get the iPad mini 4 to boot to
a shell" or "make Wi-Fi work on the J85". Every repository's AGENTS.md gives it
the rules: builds go through `orchard build`, hardware goes into the shared chip
files, no guessed device data, short timeouts on everything that touches the
device.

You do the physical part: put the device in DFU mode when asked, replug,
watch the screen, and tell the agent what you see.

## 5. Build and boot from RAM

```sh
cd orchard/examples/minimal-boot
../../bin/orchard run --kernel ../../../linux      # builds your kernel tree, then boots the attached device
```

`bin/orchard` runs this checkout's code and device data; plain `orchard` uses
the newest dev build's. A RAM boot writes nothing to the device. The first build
compiles Linux, which takes a while; later ones reuse it. `orchard build
--explain` prints what a build ran.

The [examples](../examples/) are starting points: `minimal-boot` (a serial
shell), `hardware-check` (a report on what the device offers). Put your own
startup and diagnostics in an example's `init` and `rootfs/`.

## 6. Where things go

| What | Where |
| --- | --- |
| Identity, boot method, firmware recipe, feature states | orchard: `devices/BOARD/device.toml`, `firmware.json` |
| Device tree, drivers | linux: the chip's shared `.dtsi` (on for every board with the hardware), the board's `.dts` only for what really differs |
| Boot loader | m1n1 |
| GPU kernel driver and Mesa | linux and mesa: which backend drives which chip, and how a feature moves between them, is in [the GPU porting guide](bring-up/gpu/porting.md) |

`device.toml` fills in `[kernel]`, `[boot]`, `[firmware]`, `[support]` and
`[features]` as bring-up goes. Installing becomes available by itself once the
board has a kernel, a boot method, firmware and `storage_write` isn't
`missing`. A comment after a feature state is that feature's note on the
board's page in [devices/](devices/). `[support] tested_by` lists the GitHub
handles of the people who have run Orchard on it. Remove `[catalog]` when you
add `[kernel]`.

Open one pull request per repository. Orchard's builds, dev builds and
releases, take linux and m1n1 `main` as they are: once your linux or m1n1
change is merged, the next dev build has it, a defconfig change included
(`kernel/README.md`).

## Android phones and tablets

The steps are the same; what differs is how Linux gets started. Two devices are
the examples to copy: the [Galaxy S6](bring-up/zeroflte.md) (64-bit, U-Boot) and
the [Galaxy S5](bring-up/klte.md) (32-bit, lk2nd).

1. **A loader in the boot partition, once.** It takes the place of Android's
   kernel; the maker's own bootloader stays and starts it. The loader offers
   fastboot, so `orchard run` starts Linux from RAM, and it starts the installed
   system by itself. It is U-Boot
   ([OrchardLinux/u-boot](https://github.com/OrchardLinux/u-boot), pull requests
   go there), or lk2nd on the older Qualcomm chips it already runs on. A chip
   U-Boot doesn't know is ported there once, for every device that has it; no
   loader per maker. Name it in `chips/SOC.toml` (`[u-boot]` or `[lk2nd]`), and
   add the chip to the route's `fits` in `routes.toml`.
2. **A shared kernel, no new one.** 32-bit devices join `generic-armv7`
   (`orchard_armv7_defconfig`), 64-bit ones `apple-4k`
   (`orchard_apple4k_defconfig`), by `[kernel] platform` in `device.toml`. Build
   in what reaches storage and the screen; everything else is a module.
3. **Existing ports come in with their authors.** Someone has often run Linux on
   the chip before. Their commits keep them as author.
4. **RAM first, then storage.** Get USB serial and SSH up with
   `examples/minimal-boot`, then the hardware with `examples/hardware-check`.
   `orchard install` comes last (`install.toml` says where the system goes).
   Before anything is written, back up the partitions that are unique to the
   device (EFS, modem calibration), and keep that backup private.
5. **Firmware by recipe.** The maker's firmware is read from the maker's own
   source (`firmware.json`, [firmware recipes](firmware-recipes.md)), never
   committed.

## 7. Find where it stops

| Observation | Check next |
| --- | --- |
| Still in DFU | Boot-chain tool output and USB transport. |
| Pongo runs, no kernel output | Payload, loader, DTB and console routing. |
| Kernel hangs or panics | Last messages, config, DTB and failing driver. |
| Kernel runs, no init | Initramfs, executable `/init` and boot arguments. |
| Init runs, no USB shell | Controller driver, gadget setup and host serial endpoint. |

Every run writes one log (`~/Library/Caches/orchard/logs/` on a Mac,
`~/.cache/orchard/logs/` on Linux). A successful upload does not prove Linux
booted, and missing USB serial does not prove it failed: read the log before
trying again.

## 8. Send the pull requests

Include:

- The exact device and how to reproduce the build and boot.
- Source revisions, patch attribution and the relevant logs.
- How far it boots, and which hardware works, doesn't, or should work.
- Shared changes that could affect other boards.

Keep firmware bytes, calibration, raw ADT captures, ECIDs and credentials out
of commits and logs; contribute firmware recipes instead. See
[CONTRIBUTING.md](../CONTRIBUTING.md) for how to split topics. Run the tests
(`orchard python -m unittest discover -s tests`) and report physical boot
results separately from build and test results.
