# iPad mini 4 Cellular (J97): no-iOS Touch ID bring-up record

Field record for one iPad mini 4 Cellular (`iPad5,2`, J97, Apple A8 / T7000,
128 GB, iPadOS 15.8.8 / 19H422 SEP firmware) running full-disk Linux-only
Omarchy A with `OrchardLinux/linux#529` and `orchard 0.4.20`. No device-unique
identifiers, calibration blobs, tickets, keybags, live counter values, or
tokens are included here.

## Why no-iOS only

On T7000, the Navajo Touch ID sensor is UID-paired to the Secure Enclave.
Unlocking a Linux SKS keybag advances the SEP hardware EEPROM anti-replay
counter and emits legacy `arts` SAVE requests. On a dual-boot system, iPadOS
cold-boots SEP from NVRAM `com.apple.System.sep.art` (`asp0n8`) and boot-loops
once EEPROM is 3 or more steps ahead of NVRAM.

Keeping `asp0n8` strictly read-only (`ro=1`, zero NVRAM writes) and restricting
Touch ID to Linux-only installations avoids iPadOS boot-loop risk:

1. `noios-guard` fails closed unless `/dev/asp0n1` is a whole block device with
   a protective MBR, consistent primary/backup GPT headers, only allowlisted
   Linux/EFI partitions, and no APFS or HFS+ superblocks.
2. Kernel `xart-no-ios` consent gates ART SAVE acknowledgements, raw SKS
   access, T7000 enrolment, catacomb ioctls, and mutating SBIO commands.
3. `art-keeper` persists each new ART generation to ext4 (`art-<counter>.der`)
   before acknowledging `saved N`.

## Boot route after removing iOS

After deleting the APFS partition, `checkra1n` drops into Recovery mode
(`05ac:1281`) because NAND iBoot never reaches its PongoOS handoff. Use the
`ibss` route (`orchard install --ibss`, `orchard launch --ibss`), which locks
`TZ0` (`base=0x800000000`, `size=0x1e00000`, `ram_disjoint=1`) and boots
`sepOS` cleanly.

## Measured on hardware (2026-12-18)

1. **Cold boot #1 (ext4 bootstrap from read-only NVRAM `art-<N>.der`):**
   - `noios-guard /dev/asp0n1`: `ALLOW: Linux-only GPT verified on /dev/asp0n1 (2 partitions, sector=4096)`
   - `orchard-touchid-boot.service`: active in 22 s (`SEPOS BOOTED`, `sbio READY`, `SENSOR READY`, SKS keybag unlocked, `sensor_present=1`, `enroll_capacity=3`).
   - `orchard-art-keeper.service`: durably saved `N -> N+1 -> N+2` (`faults=0`, `asp0n8 ro=1`).
   - Enrolled one finger (`fprintd-enroll`), verified (`match_identity_found=1`), and unlocked the desktop lock screen via PAM (0 extra ART SAVEs).
2. **Catacomb export (`0x56`):**
   - `SEP_BIO_A9_CATACOMB_PREPARE` (`kind=0`) exported a 25,291-byte `LTFC` blob plus `SEP_BIO_A9_IDENTITIES_GET` (`count=1`) with 0 extra ART SAVEs.
3. **Cold boot #2 (reboot persistence via `0x55`):**
   - Cold-booted SEP directly from ext4 `art-<N+2>.der` (`asp0n8 ro=1`).
   - `art-keeper` saved `N+2 -> N+3 -> N+4 -> N+5` (`faults=0`), including an in-flight SAVE during the 25,291-byte multi-chunk `0x55` transfer.
   - `orchard-touchid-boot` restored the catacomb (`restored=1`), and the lock screen unlocked immediately without re-enrolling.

**Hardware note:** `apple-mcc-s5l8960x` claims the full 2 MiB MCC MMIO window
(`0x200000000`), so `sep-a9` cannot use exclusive `devm_platform_ioremap_resource_byname`
for the read-only TZ status registers (`0x200000480..0x200000497`); shared
`devm_ioremap()` avoids `-EBUSY`.

## Not covered

- The atomic `biometrics.bin` container and udev auto-save rule (`SEP_BIO_CATACOMB_DIRTY=1`)
  added after the initial bring-up run are covered by offline tests
  (`tests/test_touchid_noios.py`) and have not yet been re-run on hardware.
- `SEP_BIO_A9_CATACOMB_CONFIRM` (`0x0d`) remains `-EOPNOTSUPP` on T7000 until
  verified on hardware.
- Automatic `FSCl.bin` backup and keybag creation are not wired into the
  installer yet.
