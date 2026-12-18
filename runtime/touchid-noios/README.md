# No-iOS Touch ID Runtime Stack (Apple A8 / T7000)

Manual-install boot and persistence helpers for Touch ID on Linux-only (no-iOS)
Apple T7000 devices with zero NVRAM writes (`asp0n8` stays read-only). Requires
the T7000 SEP/Mesa kernel support in `OrchardLinux/linux#529`.

## Components

- `noios-guard.c`: fail-closed whole-disk guard verifying a protective MBR,
  consistent primary/backup GPT headers, allowlisted Linux/EFI partition GUIDs,
  and no APFS or HFS+ superblocks (`--allow-file` is for offline tests only).
- `art-keeper.c`: `Type=notify` ext4 Anti-Replay Token (ART) keeper. Validates
  canonical DER tokens up to 4096 bytes, exact IM4M hash, monotonic `main`
  counter, and `ART_ALLOW="c1 c3"` (rejecting `c0`), persists immutable
  `art-<counter>.der` on a non-volatile filesystem before acknowledging
  `saved N`, and reconciles interrupted `answering` crash windows on restart.
- `orchard-touchid-boot`: oneshot bring-up service. Runs `noios-guard`,
  bootstraps or loads the ext4 ART, cold-boots `sepOS`, prepares the calibrated
  Mesa sensor, grants `xart-no-ios` consent, starts `orchard-art-keeper.service`,
  unlocks the Linux SKS keybag (or creates it once with `--init-keybag`), and
  restores `/var/lib/orchard-sep/biometrics.bin` via SBIO `0x55` (failing
  closed on corrupt or failed restores).
- `orchard-touchid-save`: exports identities and catacomb (`0x56`) into one
  atomic SHA-256 container (`biometrics.bin`) while holding `/dev/sep-bio`
  open, or unlinks saved files when zero identities remain on a live store.
- `sksmsg.py`: SKS `rawx` wire-format builder/parser.
- `orchard-art-keeper.service`, `orchard-touchid-boot.service`,
  `orchard-touchid-save.service`, `90-orchard-touchid-save.rules`: systemd
  units and udev rule triggering `orchard-touchid-save.service` on
  `SEP_BIO_CATACOMB_DIRTY=1`.

## Private per-device inputs (never shipped in images or repos)

Keep `/var/lib/orchard-sep` owned by `root:root` mode `0700`, and private files
under it mode `0600`:

1. `/lib/firmware/apple/mesa/FSCl.bin`: backed up from iOS's unencrypted APFS
   `Hardware` volume **before** erasing iOS (see `docs/remove-ios.md`).
2. `/var/lib/orchard-sep/sep-firmware.img4` (`0600`): board
   `sep-firmware.<board>.RELEASE.im4p` from the IPSW pinned in
   `devices/<board>/firmware.json`, stitched with `im4m.der`
   (`img4 -i sep-firmware.*.im4p -o sep-firmware.img4 -M im4m.der`).
3. `/var/lib/orchard-sep/im4m.der` (`0600`): board APTicket (`IM4M`) matching
   the installed SEP firmware and NVRAM ART.
4. `/var/lib/orchard-sep/keybag.bin` (`0600`): created once on the device in
   step 3 below.

## Build, install, and first-time setup

Both kernel drivers default off and must be enabled on the kernel command line:

```text
sep_a9.enable=1 mesa_a9.enable=1
```

Once booted with those parameters:

```sh
# 1. Build and install binaries, helpers, systemd units, and udev rule
make -C runtime/touchid-noios
sudo make -C runtime/touchid-noios install
sudo systemctl daemon-reload
sudo udevadm control --reload-rules

# 2. Place private per-device inputs (0700 dir, 0600 private files)
sudo install -d -m 0700 /var/lib/orchard-sep
# Copy FSCl.bin -> /lib/firmware/apple/mesa/FSCl.bin
# Copy sep-firmware.img4 and im4m.der -> /var/lib/orchard-sep/ (chmod 0600)

# 3. Create the Linux SKS system keybag once (/var/lib/orchard-sep/keybag.bin)
sudo /usr/lib/orchard-touchid/orchard-touchid-boot --init-keybag

# 4. Enable bring-up on subsequent cold boots
sudo systemctl enable orchard-touchid-boot.service
```

## Resetting a failed biometric restore

If a restore fails on boot, `orchard-touchid-boot` fails closed and keeps
`/var/lib/orchard-sep/biometrics.bin` without allowing fresh enrolment. Reboot
to retry transient errors; to discard all enrolled fingers and start fresh,
remove `/var/lib/orchard-sep/biometrics.bin` (and any legacy `catacomb.bin` /
`identities.bin`) and reboot.
