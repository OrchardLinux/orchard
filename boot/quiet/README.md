# Quiet boot

A boot shows no loader branding: m1n1 and Pongo clear the screen to black and
draw no framebuffer text. USB and serial diagnostics stay available.

- m1n1 has this built in (OrchardLinux/m1n1, `-DQUIET_BOOT`); every m1n1
  orchard builds is compiled with it.
- Pongo gets it from `pongo.patch`, applied by `build-pongo.py` (see
  `.github/workflows/build.yml`).

A build or unit test is not visual qualification. Check the black screen on
supported hardware before announcing a release.

## The one Pongo

`build-pongo.py` builds the only Pongo Orchard ships. Distro releases, `orchard
launch` and local builds all use it; distros don't build their own. Distro
branding is drawn by m1n1, after Pongo. The hardware release carries it as
`quiet/pongo.bin` in the component bundles and as a release asset of its own, and
publishes its source as `pongo-source.tar.gz`.

Its source is palera1n's PongoOS fork, at the revision the palera1n release
Orchard boots iPadOS with builds (3.0.0-beta.4). palera1n uploads its own
kernel patcher, ramdisk and overlay into Pongo for the iPadOS boot, and they
only fit its fork: with checkra1n's PongoOS, iPadOS came up without the
overlay and half hung. The Linux boot needs only `bootm`, which both have.
Move the revision with palera1n's.

The Pongo revision must include upstream `ad8b2d1` ("Fix for Xcode 16.3: don't
depend on section order"). Older revisions built with Xcode 16.3 or later copy
only part of the image into SRAM, so Pongo never reaches USB: the iPad goes back
to iOS or palera1n fails with `softboot e0004051`. Berkay Kösebay found and
tested this on the iPad 5 (OrchardLinux/omarchy-a#22).

`pongo.patch` makes two additions for booting Apple's restore ramdisk through
Pongo: OrchardLinux/tools' experimental `ramdisk` access route (`routes.toml`),
which takes that way on A10 and A10X. Pongo
takes uploads up to 512 MiB instead of 128: that ramdisk is about 180 MiB. And
the fork's kernel patcher, a Pongo module that `build-pongo.py --kpf-output`
builds from the same source, reads `rd=md0` in the boot arguments as "the
ramdisk is the root itself". Every build publishes the patcher beside Pongo as
`pongo-kpf.bin`: a release asset of its own, `quiet/pongo-kpf.bin` in the
component bundles, and `loaders."pongo-kpf"` in `platforms.toml`. palera1n never boots that way: it keeps the system
volume as the root, mounts its HFS+ ramdisk at `/cores`, starts `/cores/ploosh`
in place of launchd and writes its own data into the ramdisk. With `rd=md0`
those three steps are left out and every other patch stays, so palera1n's own
boot is unchanged.

The patcher has a second addition for a boot with our program alone on the
installed system volume. With the system volume as the root, the accessory driver
keeps USB Restricted Mode on until the passcode is entered; for a boot from a
ramdisk (`rootdev=md*`) it leaves it off, as for a restore. With `orchusb=md0` in
the boot arguments the patcher changes that driver's own copy of the name
`rootdev` to `orchusb`, so it alone sees a ramdisk boot. `rootdev=md0` itself is
no way: the storage driver then names the system's container `md0`, and the
system's loader finds no Preboot volume to load the libraries from.

`pongo.patch` also fixes two bugs in how Pongo's USB driver handles a bus reset
(palera1n's fork and checkra1n/PongoOS share that driver). It didn't flush the
USB FIFOs after resizing them, so a reply was never acknowledged and the next
request panicked Pongo (`USB BUG: 0x73656e642034`). And it disabled EP0 without
making it NAK first and waited for that without a limit, which lost the host's
first request. Linux's dwc2 driver does both the way the patch does. Without
it, the iPad Air (J71) restarted into iOS under checkra1n 0.1337.3 on one Debian
computer.
