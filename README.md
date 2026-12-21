# Orchard

<!-- platform:start -->
Linux and the full Omarchy A desktop for the whole Apple A-series platform: iPads and iPhones from A5 to A13.
<!-- platform:end -->

Linux on Apple devices. This repository holds everything a device needs:
device descriptions, kernel configuration, Pongo patches, firmware recipes,
the recovery and device runtime, and the build recipes. The `orchard` command
from [OrchardLinux/tools](https://github.com/OrchardLinux/tools) builds, boots
and installs it from them. Distributions such as
[omarchy-a](https://github.com/OrchardLinux/omarchy-a) and
[alpine](https://github.com/OrchardLinux/alpine) build on it.

> [!TIP]
> <a href="https://buymeacoffee.com/henrikklee"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy me a coffee" height="40"></a>
>
> ☕ The orchard doesn't grow itself: AI, test devices and domains add up. If Orchard Linux is useful to you, [buy me a coffee](https://buymeacoffee.com/henrikklee).

## Start

```sh
curl -fsSL https://raw.githubusercontent.com/OrchardLinux/tools/main/install.sh | sh
git clone https://github.com/OrchardLinux/orchard && cd orchard
orchard run examples/minimal-boot
```

The first line installs the `orchard` command (one program, from
[OrchardLinux/tools](https://github.com/OrchardLinux/tools)). `orchard doctor`
shows what this computer has and lacks for building and booting (Podman, git,
Python, USB access on Linux); `orchard setup NAME` gets one of them. Put the device in DFU mode before `orchard
run`: it builds what is missing for the attached board, then boots it. The
first build compiles Linux, which takes a while; later ones reuse it.

## Supported hardware

Does my device work? See [the table](docs/compatibility.md#does-my-device-work).

Every device in that table runs the full Omarchy A desktop.

Every board, chip and feature state: [device compatibility](docs/compatibility.md).

## Install a system

Follow the install instructions of a distribution, e.g. omarchy-a. Every release
of a distribution carries its installer:

```sh
curl -fsSL https://github.com/OrchardLinux/omarchy-a/releases/latest/download/install.sh | sh
```

It needs no Python, uv or checkout: `install.sh` installs Orchard, the app of
[OrchardLinux/tools](https://github.com/OrchardLinux/tools) (the installer, the
launcher and the `orchard` command in one), and opens it with that system
chosen; `sh -s -- --cli` installs it in the terminal instead. The command stays on PATH for `launch`,
`devices` and the rest. To install only the command:

```sh
curl -fsSL https://raw.githubusercontent.com/OrchardLinux/tools/main/install.sh | sh
```

Too little storage to keep iOS next to Linux? [Removing iOS](docs/remove-ios.md)
gives Linux the whole disk.

To start an installed system again, connect the device in DFU mode and run
`orchard launch`. The host sends only Pongo and m1n1; m1n1 reads the boot entries
from the device's boot partition and starts the default system by itself, as a
PC's boot loader does: the one installed last, or whichever a system made the
default since. `orchard launch --list` lets you pick an entry, `--entry ID`
starts one entry once. Any computer with Orchard can launch any installed
system.

## Connect to a running system

`orchard shell`, `exec`, `push` and `pull` discover a running device over USB by
default. To use Wi-Fi instead, pass an SSH address, for example
`orchard shell --host 192.168.0.19 --user tablet` or
`orchard exec --host 192.168.0.19 --user tablet -- uname -a`. The installed
system must allow this computer's Orchard SSH key: the installer offers that as
its last question, and `orchard ssh-access` adds it later to a system installed
without it, by signing in once on the device's USB serial console with the
user's password. For a RAM payload, use
`--host 192.168.0.19 --ram` instead; it connects as root with the RAM key.
The payload must have SSH and Wi-Fi configured.

Network connections accept and remember a new SSH host key on first use; unlike
USB RAM sessions, this does not verify the device's identity over serial. Verify
the key out of band. Changed keys are rejected. RAM payloads generate a new
key each boot; to trust a new boot, remove the old address with
`ssh-keygen -R 192.168.0.19 -f ~/.cache/orchard/private/ram-ssh/network_known_hosts`
(adjust the cache path if configured differently).

## Develop

The `orchard` command is a program of its own, from
[OrchardLinux/tools](https://github.com/OrchardLinux/tools); this repository is
its data: the recipes, producers and board descriptions. It builds from the newest dev build's recipes and board
data (`orchard data update` fetches them). To work on orchard itself, run a
checkout's own `bin/orchard` by its path: it is the same command on that
checkout's recipes and data, from any directory. `bin/orchard python …`
runs Python in the checkout's environment.

A payload is built for every board of one platform (`out/apple-16k/`, `out/apple-4k/`).
`orchard run` takes the platform from the attached board; `orchard build` from
`--device BOARD`, `--platform`, a `device` in the checkout's `orchard.local.toml`
(never committed) or the attached board. Nothing in a repository names a board.

Bring up a device or try a driver in a worktree of its own:

```sh
git worktree add ../orchard-gpu -b gpu-a10
cd ../orchard-gpu/examples/minimal-boot
orchard run
```

The [examples](examples/) are starting points: `minimal-boot` (a serial shell),
`charger-001` (a read-only observation), `hardware-check` (a report on what a device
offers). `orchard python ARGS` runs Python in the checkout's environment, e.g. a
distribution's own scripts or `orchard python -m unittest discover -s tests`. See
[BUILD.md](BUILD.md) for building components directly.

A distribution checkout has an `orchard.toml` with a `[release]` table naming its
build entry (`name = "..."`, `[release] build = "tools/build.py"`). There
`orchard build` builds a whole release into `out/releases/dev-DATE-TIME`,
`orchard run` boots its recovery on the attached device without installing, and
`orchard install` installs the last build ([tooling](docs/tooling.md)).

- [Kernel producers](kernel/README.md)
- [Device bring-up](docs/device-bring-up.md)
- [RAM builds and development](docs/ram-development.md)
- [Firmware recipes](docs/firmware-recipes.md)
- [Secure Enclave (SEP)](docs/sep.md)
- [Device operation protocol](docs/device-protocol.md)
- [Recovery tools](boot/initramfs/recovery/README.md)
- [Quiet boot patches](boot/quiet/README.md)
- [J71b compatibility audit and validation limits](docs/j71b-compatibility-audit.md)
- [iPhone 6 (N61) bring-up record](docs/n61-bringup.md)
- [GitHub builds](docs/ci.md)
- [Tooling design](docs/tooling.md)
- [Platforms, kernel trees, builds and boot](docs/platforms-and-builds.md)
- [Contributing](CONTRIBUTING.md)

The repository contains recipes and code, not private Apple firmware, calibration,
device trees captured from hardware, or session credentials. Device-specific inputs
are prepared on the user's host.

## Credits

Orchard builds on the work of many people. Thank you:

- [HoolockLinux](https://github.com/HoolockLinux) (Nick Chan): the A7 to A11
  kernel work our kernel is based on, and remote_boot (gaster and a patched
  iBSS, with the chip manifests).
- [Project Cascadia](https://github.com/rzxvx/Project-Cascadia) (rzxvx, with
  dr1408): the 32-bit A5 work, the A12 boot route and drivers, and the
  iPhone 11.
- Yuriy Havrylyuk ([yhavry/Hoolock-linux](https://github.com/yhavry/Hoolock-linux)):
  the A13 kernel work, with help from Nick Chan.
- Paul Praschl ([Pauli1Go](https://github.com/Pauli1Go/HoolockLinux)): the A10
  work and many drivers (touch clocks, PMIC supplies, Wi-Fi power), and the
  A12Z port to the 2020 iPad Pro ([a12z-linux](https://github.com/Pauli1Go/a12z-linux)).
- [badapple](https://forgejo.toe.quest/kiki/badapple) (kieroid): the A12 work
  on the iPhone XS and XR.
- [Asahi Linux](https://asahilinux.org): m1n1 and the Apple drivers in
  upstream Linux.
- [Corellium](https://github.com/corellium/projectsandcastle) Project
  Sandcastle: the first Linux on the A10.
- [palera1n](https://palera.in) and [checkra1n](https://checkra.in): our
  first way in, palera1n with PongoOS, and checkm8 boots since.
- [Dopamine](https://github.com/opa334/Dopamine) (opa334) and
  [Amethyst](https://github.com/staturnzz/amethyst) (staturnzz): getting our
  app onto iOS.

The details, with licenses, are in [NOTICE](NOTICE).

## License

See [LICENSE](LICENSE), [NOTICE](NOTICE), `LICENSES/`, and per-file SPDX identifiers for component licenses and upstream credits.

## Name and logo

The Orchard Linux name and the pear logo are not covered by the code
licenses; see [TRADEMARKS.md](TRADEMARKS.md).
