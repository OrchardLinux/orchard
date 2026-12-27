# No-iOS Touch ID Runtime Stack (Apple A8 / T7000, A9X / S8001)

Optional package (`orchard-touchid-noios`, kept outside `system/defaults/`) for
Touch ID on Linux-only (no-iOS) Apple T7000 devices with zero NVRAM writes
(`asp0n8` stays read-only) and zero debugfs dependencies. Requires the T7000
SEP/Mesa kernel support in `OrchardLinux/linux#529`.

## Components

- `noios-guard.c`: fail-closed whole-disk guard verifying a protective MBR,
  consistent primary/backup GPT headers, allowlisted Linux/EFI partition GUIDs,
  and no APFS or HFS+ superblocks (`--allow-file` is for offline tests only).
- `art-keeper.c`: `Type=notify` ext4 Anti-Replay Token (ART) keeper talking to
  `/dev/sep-a9` via ioctl + `poll()`. Validates canonical DER tokens up to 4096
  bytes, exact IM4M hash, monotonic `main` counter, and `ART_ALLOW="c0 c1 c3"`
  (SBIO `c0` plus SKS `c1`/`c3`, rejecting unexpected subcounters such as `c2`),
  persists immutable `art-<counter>.der` on a non-volatile
  filesystem before acknowledging `saved N`, and reconciles interrupted
  `answering` crash windows on restart.
- `orchard-touchid-boot.c`: oneshot bring-up binary. Runs `noios-guard`,
  bootstraps or loads the ext4 ART, cold-boots `sepOS` via `/dev/sep-a9`
  (kernel firmware loader `apple/sep/sepos.img4`), prepares the calibrated Mesa
  sensor via sysfs, grants `xart-no-ios` consent, starts
  `orchard-art-keeper.service`, unlocks the Linux SKS keybag via
  `SEP_A9_SKS_XFER` (or creates it once with `--init-keybag`), and restores
  `/var/lib/orchard-sep/biometrics.bin` via SBIO `0x55` (failing closed on
  corrupt or failed restores).
- `orchard-touchid-save.c`: exports identities and catacomb (`0x56`) into one
  atomic SHA-256 container (`biometrics.bin`) while holding `/dev/sep-bio`
  open, or unlinks saved files when zero identities remain on a live store.
- `sksmsg.c` / `touchid-common.c`: SKS IPC wire-format builder/parser,
  SHA-1/SHA-256, `OBIO` container, `/dev/sep-a9` & `/dev/sep-bio` UAPI
  definitions, and private-file helpers (pure C11, zero Python on device).
- `orchard-xart-save.c`: writes the kernel's xART store to `xart-store.bin`
  (xART chips only, see below).
- `orchard-art-keeper.service`, `orchard-touchid-boot.service`,
  `orchard-touchid-save@.service`, `orchard-xart-save@.service`,
  `90-orchard-touchid-save.rules`: systemd
  units and udev rule triggering a per-uevent `orchard-touchid-save@%E{SEQNUM}.service`
  on `SEP_BIO_CATACOMB_DIRTY=1`, plus an orderly shutdown flush via
  `orchard-art-keeper.service` after `fprintd.service` stops and before the
  ART keeper and `/var/lib/orchard-sep` stop.
- `PKGBUILD`: optional Arch Linux ARM package recipe (`orchard-touchid-noios`).

## Chips whose anti-replay state is xART (A9, A9X)

The S8000 family (seen so far: the first iPad Pro 12.9-inch, S8001) keeps no
anti-replay token in NVRAM. sepOS asks its host to store its xART records and
lockers; the kernel's responder answers from a store in memory
(OrchardLinux/linux#695 for this chip), and this
package carries that store across boots. `orchard-touchid-boot` takes this
flow when the Secure Enclave's device-tree node lists `apple,s8000-sep`:

- no `art-keeper` and no NVRAM read: sepOS boots without a token, the saved
  store (`xart-store.bin`) is loaded, and the kernel's responder is started;
- the keybag lives in a locker of that store. `--init-keybag` saves its
  32-byte anchor (`keybag-anchor.bin`) instead of a `keybag.bin`, and later
  boots load the keybag from the anchor;
- the catacomb has two parts. `orchard-touchid-save` writes the user part into
  `biometrics.bin` and the global part into `biometrics-global.bin`, and
  confirms each to sepOS once it is on disk; a part that was not confirmed
  does not load again. The boot loads the global part first;
- `orchard-xart-save` writes the store back whenever sepOS changed it (the
  kernel's `SEP_XART_DIRTY=1` event, through the udev rule). sepOS changes it
  on every boot. A store older than sepOS's last change is one power cut
  away at any time; what sepOS does with one has not been tried.

The disk guard runs on the tablet's own storage: `/dev/asp0n1`, or
`/dev/nvme0n1` where the storage is NVMe.

To start again after a lost or refused store, remove `xart-store.bin`,
`keybag-anchor.bin`, `biometrics.bin` and `biometrics-global.bin` from
`/var/lib/orchard-sep`, restart the tablet and run `--init-keybag`.

## Private per-device inputs (never shipped in images or repos)

Keep `/var/lib/orchard-sep` owned by `root:root` mode `0700`, and private files
under it mode `0600`:

1. `/lib/firmware/apple/mesa/FSCl.bin`: backed up from iOS's unencrypted APFS
   `Hardware` volume **before** erasing iOS (see `docs/remove-ios.md`).
2. `/lib/firmware/apple/sep/sepos.img4`: board
   `sep-firmware.<board>.RELEASE.im4p` from the IPSW pinned in
   `devices/<board>/firmware.json`, stitched with `im4m.der`
   (`img4 -i sep-firmware.*.im4p -o sepos.img4 -M im4m.der`), loaded by the
   kernel firmware loader during `SEP_A9_BOOT`.
3. `/var/lib/orchard-sep/im4m.der` (`0600`): board APTicket (`IM4M`) matching
   the installed SEP firmware and NVRAM ART.
4. `/var/lib/orchard-sep/keybag.bin` (`0600`), on an xART chip
   `keybag-anchor.bin` and `xart-store.bin`: created once on the device in
   step 3 below.

On an xART chip the sepOS image is the device's own, already personalised:
`usr/standalone/firmware/sep-firmware.img4` on the Preboot volume, with the
ticket (`apticket.der`) beside it. The pinned IPSW's image only fits a ticket
issued for that very iOS version.

## Build, install, and first-time setup

This stack is optional and not installed by default. Both kernel drivers also
default off and must be enabled on the kernel command line:

```text
sep_a9.enable=1 mesa_a9.enable=1
```

Once booted with those parameters:

```sh
# 1a. Build and install the optional package (recommended on Arch Linux ARM)
(cd runtime/touchid-noios && makepkg -si)
# 1b. Or build and install directly with make
make -C runtime/touchid-noios
sudo make -C runtime/touchid-noios install
sudo systemctl daemon-reload
sudo udevadm control --reload-rules

# 2. Place private per-device inputs (0700 dir, 0600 private files)
sudo install -d -m 0700 /var/lib/orchard-sep
sudo install -d -m 0755 /lib/firmware/apple/sep /lib/firmware/apple/mesa
# Copy FSCl.bin -> /lib/firmware/apple/mesa/FSCl.bin
# Copy stitched sepos.img4 -> /lib/firmware/apple/sep/sepos.img4
# Copy im4m.der -> /var/lib/orchard-sep/im4m.der (chmod 0600)

# 3. Create the Linux SKS system keybag once (/var/lib/orchard-sep/keybag.bin)
sudo /usr/lib/orchard-touchid/orchard-touchid-boot --init-keybag

# 4. Enable bring-up on subsequent cold boots
sudo systemctl enable orchard-touchid-boot.service

# 5. Userspace fingerprint stack (standalone Arch Linux ARM)
# Install fprintd together with a SEP-aware libfprint build (`libfprint-git`
# from Omarchy's `[omarchy]` aarch64 repository, or built from source with the
# Aurora Touch ID driver) and a fprintd systemd drop-in granting access to
# `/dev/sep-bio` (Omarchy's `libfprint-git` ships
# `/usr/lib/systemd/system/fprintd.service.d/50-libfprint-aurora-touchid.conf`).
```

## Measured footprint (iPad mini 4 / J97, 2026-12-20)

- `art-keeper` (resident daemon, idle after answering 2 ART SAVEs over
  `/dev/sep-a9` `poll()`): **1,596 KiB `VmRSS`** (1,452 KiB shared `libc`),
  **172 KiB `PSS`**, **120 KiB `Private_Dirty`**, systemd cgroup
  `MemoryCurrent` **220 KiB** (`MemoryPeak` **2.0 MiB**), **~0.02% idle CPU**
  (2.07 ms over 10 s).
- `orchard-touchid-boot` (oneshot, exits after boot): `MemoryPeak` **6.4 MiB**.

## Resetting a failed biometric restore

If a restore fails on boot, `orchard-touchid-boot` fails closed and keeps
`/var/lib/orchard-sep/biometrics.bin` without allowing fresh enrolment. Reboot
to retry transient errors; to discard all enrolled fingers and start fresh,
remove `/var/lib/orchard-sep/biometrics.bin` (and any legacy `catacomb.bin` /
`identities.bin`) and reboot.
