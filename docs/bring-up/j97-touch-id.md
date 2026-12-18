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

### Pure-C11 + `/dev/sep-a9` hardware re-verification (2026-12-20)

Re-tested the final `OrchardLinux/linux#529` kernel (`drivers/soc/apple/mesa-a9.c`,
`/dev/sep-a9` ioctl+`poll()`, kernel firmware loader `apple/sep/sepos.img4`,
sysfs, zero debugfs control writes) with the pure-C11 `runtime/touchid-noios/`
stack on the same J97 over a cold DFU boot (`asp0n8 ro=1`, no `nvram_write`
module parameter):

- **Cold boot + restore:** `orchard-touchid-boot.service` completed cleanly
  (`MemoryPeak=6.4 MiB`, `CPUUsageNSec=524 ms`): `noios-guard` verified the
  Linux-only GPT, loaded `sepos.img4` via `SEP_A9_BOOT` (`request_firmware`),
  prepared Mesa via sysfs (`session_ready=1`), unlocked the SKS keybag over
  `SEP_A9_SKS_XFER`, restored the 25,291-byte catacomb via `0x55`
  (`sensor_present=1`, `enroll_capacity=3`, `restored=1`), and unlocked the
  lock screen immediately with Touch ID (`match: identity found, provisional=0`).
- **ART persistence & `art-keeper` footprint:** `art-keeper` held open only
  `/var/lib/orchard-sep/art-store`, `.lock`, and `/dev/sep-a9` (no debugfs),
  durably saved two ART generations (`save_count=2`, `save_faults=0`), and
  measured while idle:
  - `VmRSS`: **1,596 KiB** (1,452 KiB shared `libc.so.6`)
  - `PSS`: **172 KiB** (`Private_Dirty`/`RssAnon`: **120 KiB**,
    `Private_Clean`: **24 KiB**)
  - systemd cgroup `MemoryCurrent`: **220 KiB** (`MemoryPeak`: **2.0 MiB**)
  - Idle CPU after answering SAVEs: **2.07 ms over 10 s (~0.02% CPU)**,
    `State: S (sleeping)` (confirming `/dev/sep-a9` `poll()` does not spin).
- **Atomic `biometrics.bin` save:** `orchard-touchid-save.service` exported
  the live catacomb + identity (`26,584 bytes`, 1 identity) into
  `/var/lib/orchard-sep/biometrics.bin` (`27,072 bytes`) and removed the
  legacy `catacomb.bin` / `identities.bin` files (`ExecMainStatus=0`).

## Not covered

- The udev `SEP_BIO_CATACOMB_DIRTY=1` auto-save trigger on live enrol/delete
  has been verified in offline tests (`tests/test_touchid_noios.py`) and via
  direct `orchard-touchid-save.service` execution on hardware, but not yet
  through an enrol/delete cycle on the pure-C11 stack.
- `SEP_BIO_A9_CATACOMB_CONFIRM` (`0x0d`) remains `-EOPNOTSUPP` on T7000 until
  verified on hardware.
- Automatic `FSCl.bin` backup and keybag creation are not wired into the
  installer yet.
