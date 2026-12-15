# Orchard tooling: repositories, development, builds and the installer

Design agreed in October 2026. Sections marked **done** are implemented; the rest is the plan.

## Who uses it

1. **A user installs a distribution** on a supported device, with as little friction as possible.
2. **The same user starts it again.** A tethered boot needs a host tool on every boot.
3. **Someone brings up a device or a driver.** The most common development work. It changes kernel patches, device data, recipes and often host code, and needs no distribution.
4. **Someone works on a distribution** (the desktop, its installer), with mainline orchard or with orchard changes of their own.
5. **Someone creates a distribution.** Rare; OrchardLinux/alpine is the reference to start from.

Changes are frequent: many commits a day across orchard and the distributions, most of them never released on their own. Nothing in daily work may depend on version numbers or pins.

## Repositories (done)

- **[OrchardLinux/orchard](https://github.com/OrchardLinux/orchard)**: hardware support: device data, recipes and producers (formerly `hardware`, with `cli` merged in as a subtree, its commit IDs unchanged; `cli` is archived).
- **[OrchardLinux/tools](https://github.com/OrchardLinux/tools)**: the `orchard` command and the graphical installer, which read orchard as their data.
- **omarchy-a**, **alpine** and **debian**: the maintained distributions (Omarchy A, Minimal Alpine, Debian), one repository each.

Inside orchard, code is split by where it runs and how it is used:

- `src/orchard/`: the producers and release checks a distribution's build runs as `python -m orchard.NAME` ([distribution contract](distribution-contract.md)), one package.
- `devices/`, `schemas/`, `features.toml`: data.
- `kernel/`, `boot/`: recipes, standalone programs. They run `producers/buildenv.py` by path and need only Python 3.11 and its standard library.
- `producers/`: the standalone scripts recipes and distributions run by path (`buildenv.py`, `initramfs.py`, `assemble.py`, `cascadia.py`): standard library only, no orchard package. Their old paths in `src/orchard/` are small files that run them.
- `runtime/`: device-side code, copied into images, never imported.
- `examples/`: RAM payloads to start from.

There is no wheel: orchard runs from a checkout. One version for the repository (0.2.0); releases publish component bundles, the loaders `m1n1.bin` and `pongo.bin`, Pongo's kernel patcher `pongo-kpf.bin`, sources and checksums.

## Getting started (done)

OrchardLinux/tools' `install.sh`, `git clone`, `orchard run
examples/minimal-boot`. `orchard doctor` shows what the computer has and lacks, each with what it is
needed for; `orchard setup NAME` gets one. `orchard update` replaces the
command with its newest build. Pongo comes from the latest release while its
recipe is unchanged, so most builds need no Xcode.

## Development: which orchard runs (done)

`orchard` is one program, the Rust command line of
[OrchardLinux/tools](https://github.com/OrchardLinux/tools), whose `docs/`
describe every command. It does not look at the current directory for what
it builds from:

- **`orchard` on PATH** builds from the newest dev build's recipes and board
  data, kept in its cache; `orchard data update` fetches the newest, and
  `--data DIR` (or `ORCHARD_DATA`) names a checkout instead.
- **A checkout's `bin/orchard`** is that command with the checkout as its
  data, called by its path (`~/src/orchard/bin/orchard build …`), from any
  directory: that is how to work on orchard itself, in a worktree per branch
  (`git worktree add ../orchard-gpu -b gpu-a10`).

`bin/orchard python ARGS` runs Python in the checkout's environment. An `orchard = "PATH"` line in `orchard.local.toml`, which used to choose the checkout, is refused with what to use instead.

## Files (done)

| File | Committed | Contains |
|---|---|---|
| `orchard.toml` beside a payload's `init` or at a distribution's root | yes | the project: `name`, and `[payload]` (`transport`, `modules`, `firmware`, `tools`) or `[release]` (`build`, `selects-platform`); commented, since the examples teach the system |
| `orchard.local.toml` | never | this checkout's build arguments: `platform`, `device = "BOARD"`, `kernel-tree` |

No repository and no per-person setting names a board: many contributors work on several. A payload serves every board of one platform (`out/PLATFORM/`); `orchard run` takes the platform from the attached board, builds what is missing and adds that board's firmware as its own layer from the private cache; `orchard build` takes it from `--platform`, `--device`, `orchard.local.toml` or the attached board (listing USB devices only). A distribution release serves every board: one root image, and per platform a recovery and orchard's platform layer (kernel, DTBs, modules; see [boot contract](boot-contract.md#kernel-dtbs-and-modules)). Which boards are supported, and how well, is only orchard's device data (`status`, `caveats`), which the installer shows.

## Distributions (done)

A distribution has no submodule, no launcher and no root configuration. `orchard` runs the newest dev build, whose components it then takes too; a checkout's `bin/orchard` runs that checkout. Distribution CI tests against orchard `main`; a release build uses one published orchard release whole, its tools and its per-platform component bundles alike (`ORCHARD_REF` overrides the tools). A release's manifest and build receipt record the exact orchard commit (`orchard.hardware.revision()`).

## Testing an install without a device

`orchard python tools/qemu-install/run RELEASE_DIRECTORY --board BOARD` runs orchard's real
device installer against a 16 GiB loop disk (an APFS-like partition first, as on an
iPad): partitions, root image, the board's platform layer, account and boot entry. Then
QEMU cold-boots that disk as NVMe through orchard's initrd into the system's init. QEMU
cannot run orchard's Apple kernels, so the boot uses Alpine's virt kernel with its storage
modules in orchard's initrd; drivers and the desktop stay for the device. It needs Podman
with a rootful connection (loop devices) and `qemu-system-aarch64`.

## Build caches (done)

All shared by every checkout in `~/.cache/orchard`:

| Layer | |
|---|---|
| Source | shared Git object store (`git/`), one kernel tree per platform (`kernel-work/`) |
| Intermediate | the kernel tree's incremental output; ccache (`ccache/kernel/`); recipe work directories (`work/RECIPE/KEY`) |
| Result | content-addressed components (`components-v2/`), each file stored once; `orchard cache --prune` keeps the most recently used |

Measured on apple-16k (j71b), switching between two patch sets that recompile 109 objects: 120 s without ccache, 83 s with it, 47 s after applying the series in one `git apply`, hashing it in one call and running one `make` job per CPU. The kernel key for a fully cached build went from 16.3 s to 0.8 s. The real cache went from 3.1 GB to 287 MB on disk.

Measuring on the shared tree: hold the tree lock across runs (`ORCHARD_KERNEL_WORK_LOCKED`) and register test series in the shared Git store first, or another session's build switches the tree between runs.

Not used: Docker/BuildKit layers are linear; Nix would rebuild every patch variant of the kernel fully and fits poorly with macOS and Podman; Bazel and Buck2 fight Kbuild.

## Python (done)

Recipes run `$ORCHARD_PYTHON` (default `python3`), which `orchard` sets to the interpreter it found. Python 3.11 is the minimum; CI tests 3.11 and 3.14.

## Next: distributions as projects, the device layer and the installer

One step, because all three need a distribution build that does not depend on the
board:

- **Device layer** (done): kernel, initrd, DTBs and modules are orchard's platform
  layer, which the installer writes into the root, and the installer writes the boot
  entry; a distribution builds one root image for every platform, names no board and
  needs no kernel-install. Release format: `schemas/v2`.
- **A distribution as a project** (done): `orchard.toml` (`name`, `[release] build`) names
  its build entry. In a distribution checkout `orchard build` runs it as
  `ENTRY --version VERSION --output out/releases/VERSION` (default version
  `dev-DATE-TIME`), checks the index, its distro and version and every file it
  pins, and records the build in `out/releases/latest.json`. `orchard run`
  builds, then boots that release's recovery for the attached board from RAM,
  installing nothing; `orchard install` without a source installs the last build.
  Entries key their own parts by their files under `out/components/` and take
  the kernels, Pongo and the static tools from the inputs document
  ([distribution contract](distribution-contract.md)).
- **The installer and the user's orchard,** below.

## The installer and the user's orchard

Orchard, the app from OrchardLinux/tools (the installer, the launcher and the
`orchard` command in one), is installed with its `install.sh`; a distribution
release's `install.sh` installs it and opens it with that system chosen (the
systems it offers are this repository's `distributions.toml`). jsonschema is the `validate` extra here and
a development dependency: `python -m orchard.manifests` and the tests validate
against the schemas; release CI installs `.[validate]`.

## Backlog

- `orchard run` in a distribution boots the locally built system over NFS root (#30) without installing: the desktop's edit-and-run loop.
- Prebuilt kernel layers from CI, first for a newcomer's first build, which otherwise compiles Linux.
- Keep the kernel tree inside the Podman VM (the largest remaining build cost is `make` walking the tree through the host file share).
- A `kernel/build` shortcut when tree, config, image and series match the last build; skip the image check when its inputs match.
- Warn about hand edits in the shared kernel tree; they are built silently and reach every checkout with the same series.
- Prebuilt kernel layers also for upstream pin bumps, which are always full builds.
- Several kernel trees per platform, if checkouts waiting for each other becomes a problem.
- Converter steps next to the device data; IOKit USB on macOS (no libusb); no checkra1n dependency; the iOS app installer with APFS resize.

## Not planned

Checking attestations on the client (releases are attested and `promote.yml` verifies them), Windows hosts, splitting the tablet desktop into upstream-style packages yet.
