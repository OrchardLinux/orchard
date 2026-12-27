# iPad Pro 12.9-inch Cellular (J99a): no-iOS Touch ID bring-up record

Field record for one first-generation iPad Pro 12.9-inch Cellular (`iPad6,8`,
J99a, Apple A9X / S8001, 128 GB, iPadOS 16.6 / 20G75 SEP firmware) running
Omarchy A with a development kernel (OrchardLinux/linux#695)
and `runtime/touchid-noios/` from this change. No device-unique identifiers,
calibration blobs, tickets, anchors, stores or templates are included here.

It is the first check of the Secure Enclave and Mesa drivers on the S8000
family, and what it found differs from the iPad mini 4
([its record](j97-touch-id.md)) in four ways: sepOS is not running when Linux
starts, the anti-replay state is xART, the keybag is anchored in it, and the
catacomb has two parts.

## What Linux finds

- After the `ibss` route as after `palera1n`, the SEP sits in its ROM with
  `TZ0` locked (`ibss`: `base=0x800000000`, `size=0x1e00000`, disjoint from
  RAM). Linux cold-boots sepOS itself (`SEP_A9_BOOT`), with no token.
- The sepOS image has to be the device's own, already personalised:
  `usr/standalone/firmware/sep-firmware.img4` on the Preboot volume, and the
  ticket beside it as `im4m.der`. The image from the pinned IPSW (16.7.x) is
  not the one this tablet's ticket (16.6) authorises, and the boot is refused.
  Both files, and the sensor calibration (`FSCl`), have to be taken off the
  APFS container before it is removed.
- With `ps_sep` under automatic power management, sepOS idles the domain right
  after its boot (`pwrstate=5400024f`, actual 4) and `SEP_A9_START` is refused.
  `apple,no-auto-pm` on `ps_sep` keeps it at `4f0000ff`.

## Boot route after removing iPadOS

Only the GPT entry of the APFS container was deleted (`sfdisk --delete`). After
that the tablet's own boot chain stops in recovery mode, so `palera1n` no
longer works; `ibss` starts both a RAM payload and the installed system
(`orchard launch --ibss`). `noios-guard /dev/nvme0n1` answers
`ALLOW: Linux-only GPT verified on /dev/nvme0n1 (2 partitions, sector=4096)`.

## The order that works

`boot` → `start` → no-iOS consent → load the saved xART store →
`SEP_A9_XART_START` (answers `ENOENT` until sepOS has sent its capability
query; about 2 s) → `SEP_A9_ARTS_INIT` with the ticket (the manifest is
accepted, flag `ARTS_MANIFEST_OK`; the call itself returns `ENODATA` because
there is no legacy token to load) → `sbio`, `sks`, `scrd` and `sse` are
advertised → `SEP_A9_SBIO_INIT` → `prepare_sensor`
(`serial: read 27 bytes, crc_ok=1`, `matches_calibration=1`,
`flow done: ... ret=0 ... steps=14`) → keybag → catacomb.

- **Keybag.** `create_keybag` answers handle 1, and `copy_keybag` returns 32
  bytes: an anchor. The bag itself is in an xART locker. On later boots
  `load_keybag` with the anchor answers handle 1 again and the keybag is
  unlocked after `set_system`, as long as the store that holds the locker was
  loaded first.
- **xART store.** Creating the keybag wrote lockers in slots 0, 1 and 3; the
  export grew from 265 to 2413 bytes, and to 2529 bytes with a finger
  enrolled. sepOS reads lockers on every boot and writes some on most. A
  store exported at the end of one boot was accepted by the next, six boots in
  a row. What sepOS does with a store older than its last change has not been
  tried.
- **Catacomb.** `SEP_BIO_A9_CATACOMB_PREPARE` gives a user part (about 9.6 kB
  with one finger) and a global part (236 bytes). A user part saved without
  `SEP_BIO_A9_CATACOMB_CONFIRM` failed to load on the next boot (`EIO`). Both
  parts, each confirmed after it was written, loaded: the global part first,
  then the user's, then the identities. The other order was not tried. A load
  must leave `kind` at 0 (`EINVAL` otherwise).

## Measured on hardware (2026-12-26 and 2026-12-27)

1. **RAM sessions (hardware-check, `ibss`).** Enrolment completed in 10 and
   in 8 touches (16 stages); `match: identity found`. After a restart with the
   store, anchor and both catacomb parts put back: 4 matches in 6 touches.
2. **Installed Omarchy A.** `orchard-touchid-boot.service` after a restart:
   `SEPOS BOOTED`, `xART store loaded (2529 bytes)`, `xART responder started`,
   `sbio READY`, `SENSOR READY`, `load_keybag: status=0 handle=1`,
   `catacomb 0x55 RESTORED (10844 bytes, 1 identities)`, `Touch ID ready`.
   `fprintd` lists the finger enrolled through Omarchy's own setup before the
   restart (`Apple secure enclave fingerprint sensor (press)`), and it unlocks
   the lock screen.
3. **Saves by themselves.** Deleting every finger: `orchard-touchid-save:
   cleared saved biometrics (0 identities)`. Enrolling one: `saved 10844 bytes
   (1 identities)`, with `biometrics-global.bin` beside it. Each change sepOS
   made to the store started `orchard-xart-save@…`.

## What went wrong on the way

- **Responder stopped mid-keybag.** `xart-ram: stopped on overlapping
  request`: sepOS sends its next request as soon as a reply is in the FIFO,
  and the driver cleared its pending flag only after waiting for the FIFO to
  drain. The flag is now cleared under the lock the reply is written under.
- **Sensor start-up failed twice** (`flow stop: stop_step=patch_load`, once
  `reason=transport ret=-110`, once `reason=protocol ret=-71` after three
  all-zero status replies within 4 ms). Both times a finger may have been on
  the sensor. The patch load now keeps polling through an unreadable status
  for its usual second. A start-up with a finger held on the sensor on
  purpose has not been tried, and the driver still allows one start-up per
  boot.

## Kernel

OrchardLinux/linux#695, on top of `main`: SPI2, the SEP and the Mesa sensor in the
S8001 device trees (`apple,s8001-sep`, `apple,s8001-mesa`, the sensor's LDO8),
`apple,no-auto-pm` on `ps_sep` (S8000, S8001, S8003), the responder fix,
`SEP_A9_XART_ANY_TAG`, and the patch-load polling. The SPI2 clock rate in the
device tree is assumed, not measured.

## Still open

- The Wi-Fi model (J98a) shares the device trees and has not been tried.
- A power cut between a change in sepOS and the store's save: unknown result.
- The installer neither saves the sepOS image, ticket and calibration nor
  creates the keybag; all of that was done by hand.
