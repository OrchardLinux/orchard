# The distribution contract

A distribution builds with orchard's producers, called as commands, and
imports none of orchard's Python. orchard is a tooling layer
([platforms-and-builds.md](platforms-and-builds.md#projects-producers-and-boot-planned)):
these commands, their arguments and their files are what it keeps stable;
everything else in orchard may change. `tests/test_distribution_contract.py`
holds them to it.

## The snapshot

Every command runs from an orchard snapshot `ORCHARD`: a checkout, the
newest dev build's data (what the `orchard` command builds from), or a release's
`orchard-source.tar.gz` unpacked. Its Python modules run as
`PYTHONPATH=$ORCHARD/src python3 -m orchard.NAME`; its data (device trees,
recovery runtime, recipes) are files under `$ORCHARD`. A build that runs
under `orchard build` gets `ORCHARD_CHECKOUT` set to the snapshot; a build
without orchard takes it as an argument.

## The parts a distribution takes

A distribution's build takes orchard's parts finished, as files: the kernel
of each platform, m1n1 (and its 32-bit build), Pongo and the static tools. It never builds or downloads them,
and never runs the `orchard` command: it gets them handed over as one inputs
document (`--inputs FILE`, the document `orchard.inputs` writes below).
Run without one, the entry stops and says what it needs.

The distribution declares which parts it takes, in its `orchard.toml`:

```toml
[release]
build = "tools/build.py"
inputs = ["kernel", "m1n1", "pongo", "tools", "m1n1-armv7"]
```

Each part has an orchard producer that makes it, which anyone can run:

| Part | Made by | In the document |
|---|---|---|
| `kernel` | `kernel/build` (a platform's kernel bundle) | per platform `kernel` |
| `m1n1` | `boot/m1n1/build` (`m1n1.bin`) | `shared.m1n1` |
| `m1n1-armv7` | `boot/m1n1/build` (`m1n1-armv7.macho`, beside `m1n1.bin`) | `shared.m1n1_armv7`, 32-bit roots |
| `pongo` | `boot/quiet/build-pongo.py` | `shared.pongo` |
| `tools` | `boot/initramfs/recovery/build-tools` | `shared.tools` |

`orchard build` (the `orchard` command, OrchardLinux/tools) is the
convenience on top: it reads the declaration, gets each part that applies
to the platforms built (from its cache, built with these producers, or a
dev build's), writes the document and runs the entry with `--inputs FILE`. CI
does the same with a published orchard build's parts, and runs no `orchard`
command either.

`orchard build` passes a developer's other checkouts as paths too, and
does nothing with them itself: `ORCHARD_PACKAGES` (`--packages`, or `packages`, else a
`packages` checkout beside the distribution's; `packages = false`: none), a
checkout of the Orchard package repository (OrchardLinux/packages). With
`ORCHARD_PACKAGES` set, the distribution builds the `[orchard]` packages its
image installs whose recipe there is not the published one, with that
repository's own commands (`tools/pkgrepo local --arch ARCH NAME…` says which
and in what order; `ci/build-package` with `OUT` and `LOCAL_REPO` builds one),
and installs them in place of `[orchard]`'s. Unset, both change nothing.
With a Mesa tree (`--mesa DIR`, `mesa` in `orchard.local.toml`, or `orchard
build` started in one) it also passes `ORCHARD_PACKAGE_SOURCE=mesa=DIR`,
always with `ORCHARD_PACKAGES`; the distribution leaves it in the
environment of those commands, which then build Mesa from that tree
(keeping its build in `DIR/.orchard-out/`) and key it by the tree's state.

## Commands

| Command | Does | Files |
|---|---|---|
| `orchard.inputs --output FILE [--platform P …] --kernel-dir P=DIR … --m1n1 FILE --pongo FILE --tools DIR [--m1n1-armv7 FILE]` | writes down what the build takes finished, every component given (e.g. from a release's component bundles, or built with the producers above); `orchard build` writes the same document itself | `FILE`: per platform its kernel bundle and boards (board → DTB), the shared m1n1, Pongo and static tools, orchard's revision, and under `produced` how each was got (built: its commands; reused from the cache; downloaded from a dev build: tag, asset, sha256; empty when everything was given). With 32-bit platforms (`--platform apple-armv7`): `"architecture": "arm"` and ARMv7 tools under `shared`, no m1n1 or Pongo needed; one document never mixes architectures |
| `orchard.image.platform P --output DIR --kernel-dir BUNDLE --busybox FILE [--buttons FILE] [--keyboard FILE] [--smart-connector FILE] [--receipt FILE]` | the platform layer of installed systems; `--buttons` (default: `orchard-buttons` beside `--busybox`) adds the button service ([buttons.md](buttons.md)), `--keyboard` (default: `buffyboard` beside it) the console's touch keyboard and `--smart-connector` (default: `orchard-smart-connector` beside it) the Smart Connector's keyboard cases ([keyboards.md](keyboards.md)) | `DIR/platform-P.tar.gz`, its receipt |
| `orchard.image.platforms_index DIR (--release TAG [--platform P …] \| --inputs FILE \| --kernels DIR --tools DIR --commit SHA) [--architecture arm64\|arm]` | what a build takes from orchard: every arm64 platform layer, Pongo, m1n1, `install-tools.tar.gz` (the installer's static programs, the USB receiver `orchard-install-usb` among them, plus its start script `run`, `udhcpd.conf`, and the finishing program `install_device.py` with the `boot-entries` script it runs), and `platforms.toml` listing them; from a published orchard build (`--release`, which `orchard.image.publish` then links instead of copying), or built here. For 32-bit roots (`--architecture arm`, or an inputs document of them): `platforms-armv7.toml` next to it, with the ARMv7 layers and `install-tools-armv7.tar.gz` | `DIR/*` |
| `orchard.image.root_image ROOT.tar.* --output DIR` | a root as the block image the installer writes; needs Podman, or root on a native build | `DIR/root.blocks.zst`, `DIR/root.map.json`, `DIR/root-image.json` (the manifest's `[root]`) |
| `orchard.image.recovery --dtb FILE … --loader FILE [--logo FILE] --kernel FILE --modules-dir DIR --busybox --dropbear --dropbearkey --wpa-supplicant --wpa-cli --iw FILE --base FILE --base-receipt FILE --root-receipt FILE --output FILE [--verbose]` | a platform's RAM recovery | the image and `IMAGE.json` |
| `orchard.manifests FILE … [--verify-local]` | checks release manifests | exit status |
| `orchard.image.publish --distro NAME [--repository OWNER/NAME] --tag TAG --release-dir DIR [--release-dir DIR] --output DIR` | the hosted release; one `--release-dir` per root architecture ([two roots](#two-roots-in-one-release)); its URLs point at `--repository`'s releases (default `OrchardLinux/NAME`) | `DIR` |
| `$ORCHARD/producers/assemble.py` (by path) | an m1n1 payload | see [ram-development.md](ram-development.md#assembling-by-hand) |
| `$ORCHARD/producers/buildenv.py` (by path; standard library only) | the build container or native build of a recipe: `build`, `run`, and as a module `native()`, `build()`, `run()`, `identity()` | — |

The by-path scripts are standalone files in `producers/` (with
`producers/initramfs.py --root DIR [--overlay DIR …] --output FILE`, which packs
an initramfs): Python 3.11 and its standard library, no orchard package. Their
older paths (`src/orchard/buildenv.py`, `src/orchard/image/assemble.py`,
and `initramfs.py` there) still work, by path and as modules:
each is a small file that runs the one in `producers/`.

Changing one of these is a contract change: say so in the changelog, and
update both distributions in the same push set.

## A release that is only its root

A release manifest may carry only the distribution's own system: `name`,
`version`, `architecture` (`aarch64` or `armv7`), `[install]`, `cmdline` and
`boards` if any, `[root]` with `[root.map]` and an optional `logo`. The installer takes
the platform layers, install tools, board data, Pongo and m1n1 (and its
32-bit build) from the orchard build the user chooses, and installs the kernel as
the root's package (`install.base`: `pacman`, the default, `apk`, `dpkg` or `rpm`). Such a release takes no
`platforms.toml` and needs `orchard.image.platforms_index` for nothing;
`orchard.image.publish` files it under its `architecture`. A release that
names its platforms still names its install tools and its loader, as below;
older installers need those.

## A release for some boards only

A root serves every board of its architecture. One that doesn't (an image
with one device's own kernel and drivers) names the boards it is for, as
orchard names them:

```toml
boards = ["n41"]
```

The installer offers and writes it on those boards only, and says so on any
other. Such a release says `schema = 3` (below).

## Schema 3: what older installers don't know

A release says `schema = 2`, or `schema = 3` when it uses any of `boards`,
`base = "none"`, `account = false` or `access` (the three sections around
this one). Installers from before these keys read schema 2 only: they would
write such a root to every board of its architecture, finish it as a Linux
distribution's and ask for an account. At `schema = 3` they end with "this
installer is out of date" before anything is written. `orchard.manifests`
refuses a release that uses one of these keys under schema 2, and so does
the installer. Its index stays at schema 2. Everything else about the two
is the same.

## A system that finishes itself

A system that is no Linux with a package manager and Python (Android) says
`base = "none"`:

```toml
schema = 3
cmdline = "androidboot.hardware=n41"

[install]
base = "none"
```

- **Its own kernel.** The installer installs no kernel package and no
  platform layer. The image carries its kernel where a platform layer would
  put one (`usr/lib/modules/VERSION/vmlinuz`, `initrd`, `dtb/`), so Orchard's
  `boot-entries` writes its entry; `cmdline` gives the entry's kernel options.
- **Its own finishing program,** `/usr/lib/orchard/finish` in the image, run
  on the device in place of Orchard's
  ([install-protocol.md](install-protocol.md#a-system-that-finishes-itself)
  says with what, and what it must answer). It writes the system's boot
  entry and says so, ends within 10 minutes, and may be run again on a root
  it finished before; else the install fails.
- **Started later.** The install's kernel is not the system's own, so
  nothing of it is started from the install: the device restarts, and the
  system is started like any installed one, with `orchard launch`. The
  installer says "installed", not "starting".

It needs an orchard whose install tools know it (the receiver's feature
`own-finish`). An account, if the release names one (`[install.account]`),
is in the plan with its secrets for the system's program to set.

## A system without an account, and USB debugging

Two more things a release says about itself, each on its own:

```toml
[install]
account = false     # in place of [install.account]
access = "adb"
```

- `account = false`: the system has no account for the installer to set (it
  asks its owner itself on the device, as Android does). The installer asks
  for no user name, password or PIN, and the plan has no `account`.
- `access`: what the installer's "allow this computer in" means, where the
  user chooses it. `ssh` (the default): this computer's SSH keys, for the
  account; a system without an account is then not asked. `adb`: Android's
  USB debugging. The plan gets this computer's adb public key, in the form
  of Android's `adb_keys`, as `"usb_debugging": {"key": "…"}`; without the
  choice the plan has no `usb_debugging`, and the system then lets no
  computer in: its finishing program authorises none, and its image ships
  no key. Orchard's own finishing program does nothing with the key: it is
  for a system that finishes itself.

## Space a system needs

A release says how much space its system needs, under `[install]`:

```toml
[install]
default_root = "/omarchy"
minimum_bytes = 6000000000       # the least it installs and starts in
recommended_bytes = 16000000000  # what the installer recommends
```

- `minimum_bytes`: the absolute minimum, its root partition: the least
  space the system installs and starts in, with only what it writes up to
  and at its first boot on top, no room for updates. The installer counts
  the boot partition on top where it makes one (512 MiB,
  [boot-contract.md](boot-contract.md#partitions-gpt)) and refuses less. A
  distribution works it out when it builds the release, from the root it
  built (`root.map.json`'s `restored_bytes`, never less than the file
  system's own size) plus what its first boot writes, rather than writing
  down a number that goes stale.
- `recommended_bytes`: the space the installer recommends giving the system
  in all, at least `minimum_bytes`, with room for its updates. Between the
  two the installer asks before it goes on ("less than the recommended …,
  install anyway?"); it never refuses there.

A release that declares no `minimum_bytes` needs 10 GB in all, the boot
partition included (as if it declared 10 GB less the 512 MiB boot
partition), and one without `recommended_bytes` recommends its minimum, so
it is never asked about. `orchard.manifests`
checks both are whole bytes and that the recommendation is no less than the
minimum.

What each distribution declares:

| Distribution | `minimum_bytes` | `recommended_bytes` |
|---|---|---|
| omarchy-a | its root + 512 MiB for the first boot, rounded up to 0.5 GB | 16 GB |
| alpine | its root + 1 GiB for updates, rounded up to 0.5 GB | 4 GB |

## 32-bit roots

A distribution that builds an ARMv7 root publishes it as a release that is
only its root ([above](#a-release-that-is-only-its-root)), with
`architecture = "armv7"`. The installer takes the ARMv7 platform layer and
install tools (`platforms-armv7.toml` of the orchard build) and m1n1's 32-bit
build, which starts the system as it does on the 64-bit boards.

## Two roots in one release

A release can carry a 64-bit and a 32-bit root, one tag for both. The
distribution builds each into its own release directory (each with its own
`index.toml` and `release.toml`) and publishes both together:

```sh
python3 -m orchard.image.publish --distro NAME --tag TAG \
  --release-dir out/aarch64 --release-dir out/armv7 --output out/publication
```

The hosted index pins one manifest per root architecture: `[release]` is the
64-bit (aarch64) root, `[releases.armv7]` the 32-bit one.

```toml
schema = 2
kind = "orchard.index"
distro = "alpine"

[release]
url = "https://github.com/OrchardLinux/alpine/releases/download/v0.4.0/release.toml"
bytes = 3006
sha256 = "…"

[releases.armv7]
url = "https://github.com/OrchardLinux/alpine/releases/download/v0.4.0/release-armv7.toml"
bytes = 2710
sha256 = "…"
```

`orchard install` takes the manifest of the attached board's
root architecture: `armv7` for a board with a 32-bit chip (the `apple-armv7`
platform), `aarch64` otherwise, falling back to `[release]`. An index of one
release (`[release]` alone, as every release before this) serves whatever that
manifest covers. A board whose architecture has no root in the release gets an
error saying so. The 64-bit root's files keep their names; a file of the other
root whose name is already taken by a different file gets the architecture
added (`release-armv7.toml`, `root-armv7.blocks.zst`); files orchard published
are linked, not copied, as before.
