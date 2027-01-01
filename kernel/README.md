# Kernel build

Orchard's kernel lives in its own repository,
[OrchardLinux/linux](https://github.com/OrchardLinux/linux): upstream Linux
with the Apple A-series work on top. Kernel work is a pull request there,
against the source (see [CONTRIBUTING.md](../CONTRIBUTING.md)).

A platform is described in one file, `platforms/<platform>.toml`: its
architecture, kernel image, DTB directory, its branch in OrchardLinux/linux,
the lock that names the commit to build, and its config. `build` reads it,
fetches that commit and compiles one kernel, its modules and every DTB of the
platform. A device name resolves to its platform through
`devices/<device>/device.toml` `[kernel]` and additionally copies its DTB to
`DIRECTORY/<device>.dtb`. Git and Podman are required. `series.py --platform
NAME` prints the checked descriptor of a platform or device.

| Platform | Branch | Lock |
|---|---|---|
| `apple-16k` (A9 and later), `apple-4k` (A7 to A8X) | `main`, on upstream v7.4 | `kernel/upstream.lock` |
| `apple-armv7` (A5 to A6X) | `main`, on upstream v7.4, 32-bit defconfig | `kernel/upstream.lock` |
| `generic-armv7` (MT8127) | `main`, on upstream v7.4, 32-bit defconfig | `kernel/upstream.lock` |

Every platform builds `main`: one branch, one lock. A 32-bit board goes on
`main` with its platform's 32-bit defconfig. The `armv7` branch (upstream
v6.12) carried the Apple 32-bit boards until December 2026; it is frozen and
kept for its history.

## Taking a newer kernel

Nobody takes a kernel by hand: every build in CI, a pull request's, a dev
build and a release alike, builds the newest commit of its platform's branch
(`ci/follow_mains.py` writes it into the locks at the start of the run), and
the dev build's `dev.json` and a release's `release.json` record which. A
merged kernel change so reaches the next dev build, and the next release,
without an orchard pull request. The published `orchard-source.tar.gz`
carries the locks as built.

The committed locks name the commit a checkout's own `bin/orchard build`
builds.

The configuration is the kernel's own: every build makes its `.config` with
`make <defconfig>` from the commit it builds
(`arch/<arch>/configs/<defconfig>`, named in `platforms/<platform>.toml`).
Orchard keeps no copy, so a configuration change is a kernel pull request to
the defconfig and nothing in orchard. The expanded configuration is left in
the kernel output as `config`, and every dev build and release publishes it
as `config-<platform>`.

## How it builds

`orchard build` runs it; build with `orchard build --device j71b` (platform
`apple-16k` plus the j71b DTB) or `orchard build --platform apple-16k`, not
with `kernel/build` directly: it holds the shared tree's lock (see
[AGENTS.md](../AGENTS.md)). `--kernel-tree DIR` builds a kernel tree of your
own instead, as it is, with its own defconfig.

The source and compiler output live in one tree per platform, shared by
every checkout:
`${ORCHARD_CACHE_DIR:-${XDG_CACHE_HOME:-~/.cache}/orchard}/kernel-work/<platform>/`
(`--work-dir` chooses another). When the lock names another commit, a clean
tree is checked out to it in place: only the files that differ are written,
so only those compile again. A tree with local edits is refused, never
reset: save the edits, or build a tree of your own with `--kernel-tree`.
Checkouts whose locks name different commits move the tree back and forth.
A second build of the same tree waits for the first. The cache key of a built kernel is what
determines it: the source tree (its defconfig included), the descriptor's
arch, image, DTB directory and defconfig name, the toolchain image and `kernel-producer` in
`producers/contract.toml`, not the text of these scripts; raise that version when
a change alters what they produce. Compiled objects also go
into a compiler cache (ccache) next to the trees, `.../orchard/ccache/kernel/`,
so a new commit, in any worktree, compiles only the files it changed;
it keeps itself under 2 GB. ccache stands in for `clang-19` on the recipe's PATH, so the
recorded compiler commands are the same with and without it; `ORCHARD_CCACHE=0`
builds without it and rebuilds nothing by itself. `make` runs one job per CPU of
the build environment (the Podman machine's CPUs); `ORCHARD_KERNEL_JOBS=N`
chooses another number. `--output` must name a new
directory; it receives the image the descriptor names (`Image.gz` for arm64), `<device>.dtb`, `dtbs/`, `kernel.release` and
`lib/modules/`.

The build environment is `kernel/Containerfile` with `kernel/install-toolchain`,
which native CI runs as well: Debian 12 with clang 19, and for the kernel's Rust
code (the Android binder) Debian's `rustc-web`, its library source
(`rust-web-src`) and bindgen 0.72.1, built from its lock file against
libclang 19, plus libdw for gendwarfksyms (Rust with `MODVERSIONS`). `make rustavailable` in the container checks them.

## Where the history is

The branches of OrchardLinux/linux start as the patch layers orchard carried
until November 2026: one commit per patch and one merge commit per layer, in
the order they applied (`hoolock`, `import/pauli1go`, `drivers/<subsystem>`,
`devices/<soc>` on `main`; `import/cascadia`, `armv7/<subsystem>` on `armv7`),
then the platform defconfigs. Since December 2026 the series of `armv7` is on
`main` as well: a marker commit there has `armv7` as its second parent, and
the 32-bit commits follow it, ported to `main`'s upstream
(OrchardLinux/linux#573). `kernel/sources.toml` records where each layer
came from. Documents written before then name a patch by its old path
(`kernel/patches/<layer>/NNNN-subject.patch`): find it in OrchardLinux/linux by
its subject, or as a file in orchard's history up to the tag
`kernel-patches-final`. `tools/kernel-tree/README.md` says how to go back to
patch files.

The kernel has no device-specific NVMe fences. Protecting Apple's data is
the installer's job: the recovery keeps every NVMe partition and every
namespace but the main one read-only (`runtime/recovery/storage-fence`), and
the install script makes writable only what its plan creates, while writing.
