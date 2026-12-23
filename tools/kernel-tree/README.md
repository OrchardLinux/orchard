# kernel-tree

Orchard's kernel is [OrchardLinux/linux](https://github.com/OrchardLinux/linux)
and its m1n1 [OrchardLinux/m1n1](https://github.com/OrchardLinux/m1n1). Both
were patch layers in orchard until November 2026; these tools are what remains
of that, and the way back.

## Kernel work

```sh
git clone https://github.com/OrchardLinux/linux && cd linux
git switch -c my-work
make ARCH=arm64 LLVM=1 orchard_apple16k_defconfig   # orchard_apple4k_defconfig for A7-A8X
make ARCH=arm64 LLVM=1 -j"$(nproc)" Image.gz modules dtbs
# commit as usual and open a pull request against main
# 32-bit boards: ARCH=arm, orchard_applearmv7_defconfig or orchard_mediatekarmv7_defconfig, zImage
```

`orchard build … --kernel-tree .` builds the tree with orchard's recipe. On
macOS the kernel tree needs a case-sensitive volume, and the kernel builds in
a Linux container.

## A new base under the series

The branches are never force-pushed. A move to a newer upstream, a re-import
of a layer or a re-ordering is added on top of the branch:

```sh
orchard python tools/kernel-tree/replay --linux ../linux --branch main --from OLD --onto NEW
```

`replay` makes a marker commit with NEW's content (first parent NEW, second
parent the branch as it is) and replays the commits of `OLD..main` after it,
with their authors and messages; a commit NEW already has is dropped. The
result, `main-replayed`, descends from the branch, so merging it is a
fast-forward and nothing before is lost. Everything after the newest marker
is the current series on its base. It needs no checkout, so the clone can be
bare and on any filesystem; a commit that does not apply stops it, to be
resolved by hand and continued with `--continue`.

## Importing other trees

`import-cascadia.py` rebuilds Project Cascadia's A5 kernel as commits on
v6.12 and leaves them at `refs/orchard/cascadia-import` in the linux clone
(`--out DIR` also writes them as patch files). That import is a reference on
v6.12, the kernel Cascadia stays on; nothing is built from it. Orchard's
32-bit boards are on `main`, so a Cascadia refresh is the difference between
two imports, ported to `main`:

```sh
git -C ../linux update-ref refs/orchard/cascadia-import-old refs/orchard/cascadia-import
orchard python tools/kernel-tree/import-cascadia.py --cascadia ../Project-Cascadia --commit REV \
    --linux ../linux --base adc218676eef25575469234709c2d87185ca223a
git -C ../linux diff refs/orchard/cascadia-import-old refs/orchard/cascadia-import
```

The difference is what Cascadia changed since the commit `kernel/sources.toml`
records. Port each change onto `main`'s files on a branch from `main`, as
commits with Cascadia's author for the change (the importer attributes per
file) and an `[Orchard: from rzxvx/Project-Cascadia@ID, ported to main]`
note, build the platform (`orchard build … --device p105 --kernel .`), open
the pull request against `main` and record the new Cascadia commit in
`kernel/sources.toml`. When the difference is empty (Cascadia changed nothing
under `devices/a5`), only the recorded commit moves. Cascadia's `devices/a6x`
is an overlay of whole files, not part of the import: compare its files with
`main`'s and port what `main` lacks the same way (OrchardLinux/linux#574).
`kernel/tools/linearize-merges.py` and `replay-commits.py` made the Hoolock
and Pauli1Go layers.

## Going back to patch files

The patch files are in orchard's history up to the tags `kernel-patches-final`
and `m1n1-patches-final`. To return to them: restore `kernel/patches`,
`kernel/series`, `kernel/configs`, the locks, `kernel/build` and
`tools/kernel-tree/export.py` from the tag, then turn what was merged in
OrchardLinux/linux since into patch files with `export.py` (`--orchard`,
`--linux`, the range's branch). `convert.py` is the other
direction: it turns orchard's patch layers at a commit into a tree.
