# Secure Enclave (SEP)

The Secure Enclave (SEP) is a separate processor inside Apple's chips that
runs its own firmware, sepOS. The Touch ID sensor's data is encrypted for it,
so Linux can only use Touch ID by starting the Secure Enclave and talking to
it.

This page says what Orchard does with the Secure Enclave today, what the first
Touch ID work drives, the trade-off accepted for it, and where the work is
meant to go.

## Today on main

Nothing on main runs or talks to the Secure Enclave:

- Touch ID is `missing` on every board that has the sensor. On the iPad
  mini 4 and iPad Air 2 the sensor's supply (D2207 LDO5) is switched off after
  boot to save power
  (linux#364; `devices/j97/device.toml:44`, `devices/j81/device.toml:47`).
- On the A11 iPhones, the kernel's `apple-mesa` driver checks that the sensor
  answers and then switches it off, because its firmware comes from the
  Secure Enclave (OrchardLinux/linux `drivers/soc/apple/apple-mesa.c:1-9`,
  `drivers/soc/apple/Kconfig:77`).
- m1n1's fast restart leaves the Secure Enclave alone and never resets it
  ([fast restart](bring-up/fast-restart.md)).
- On the iPhone XR's DFU route the Secure Enclave stays powered and refuses a
  power-off from the main processor, which keeps the chip from really
  sleeping ([iPhone XR bring-up](bring-up/n841.md), Suspend to RAM).

Omarchy A's lock screen already offers fingerprint unlock through `fprintd`
when a finger is enrolled (OrchardLinux/omarchy-a
`desktop/shell/shell/plugins/lock/Service.qml:876-879`).

## The first step: Touch ID with iOS removed

Two open pull requests by vrazdalovschi bring Touch ID to the iPad mini 4
(T7000, A8) once iOS is removed from it:

- **Kernel, OrchardLinux/linux#529.** It builds on Berkay Kösebay's Secure
  Enclave and Mesa (Touch ID sensor) drivers for A9 and A10, 17 of his commits
  with his authorship kept, and adds T7000 support on top: starting sepOS from
  cold, the iPad mini 4 device tree, and both arm64 defconfigs. The Kconfig
  help of `APPLE_SEP_A9` names A8 (T7000), A9 (S8000/S8003) and A10 (T8010).
  Both drivers stay off unless `sep_a9.enable=1` and `mesa_a9.enable=1` are
  on the kernel command line, so a dual-boot install with iOS never touches
  the Secure Enclave.
- **Device side, orchard#956.** `runtime/touchid-noios/`: `noios-guard`,
  `art-keeper`, the boot and save services, and the J97 bring-up record
  `docs/bring-up/j97-touch-id.md`.

What it drives, per the bring-up record (J97, 2026-12-18): it starts sepOS,
prepares the calibrated Touch ID sensor, unlocks a Linux keybag in the Secure
Enclave, enrols a finger with `fprintd-enroll`, unlocks the Omarchy A lock
screen through PAM, and after a cold restart restores the enrolled fingers so
the lock screen unlocks again without enrolling anew.

### Why no-iOS mode existed first, and how dual-boot Mode A works

From the bring-up record: unlocking the Linux keybag advances the Secure
Enclave's hardware anti-replay counter and makes it ask for its anti-replay
token (ART) to be saved. iPadOS starts the Secure Enclave from the ART in
Apple NVRAM (`com.apple.System.sep.art`, on `asp0n8`) and boot-loops once the
hardware counter is 3 or more steps ahead of it.

- **No-iOS mode (default in `runtime/touchid-noios/`, introduced in
  `linux#529` / `orchard#956`):** leaves `drivers/block/asp.c` untouched and
  never writes Apple NVRAM (`asp0n8` is read once at first start). Because the
  live ART is kept in ext4 (`art-keeper`), `noios-guard` refuses to run unless
  the disk holds only Linux and EFI partitions and no APFS or HFS+ file system.
- **Dual-boot Mode A (opt-in via `sep_a9.dualboot_nvram_art=1` and
  `orchard-touchid-dualboot.service`, qualified on J97 with iPadOS 15.8.8 in
  `docs/bring-up/j97-touch-id-dualboot.md`):** keeps `/dev/asp0n8`
  unconditionally read-only (`ro=1`) to userspace, while `sep-a9` and
  `apple-asp` commit `com.apple.System.sep.art` in-kernel **only** for
  strictly scoped `c1`/`c3` `+1` steps (refusing `c0`, `c2`, ticket changes,
  and counter gaps fail-closed). Because T7000 SEPOS has one global `c0`
  anti-rollback window (`{K, K+1}`) and no multi-user `0x6c` catacomb lanes,
  Mode A blocks persistent catacomb opcodes (`0x55`/`0x56`/`0x0d`) and runs
  Linux Touch ID session-only on `tmpfs` `/var/lib/fprint`, preserving iPadOS
  boot and iPadOS's enrolled Touch ID fingers across alternating reboots.

### What is stored where

| What | Where | Who writes it |
| --- | --- | --- |
| Anti-replay token, one file per generation (`art-<counter>.der`) | `/var/lib/orchard-sep/art-store` on the Linux root file system | `art-keeper`, before it tells the Secure Enclave "saved" |
| Enrolled fingers (identities and catacomb, one container) | `/var/lib/orchard-sep/biometrics.bin` | `orchard-touchid-save` |
| Linux keybag | `/var/lib/orchard-sep/keybag.bin` | `orchard-touchid-boot --init-keybag`, once |
| sepOS image | `/lib/firmware/apple/sep/sepos.img4` | the user, by hand (loaded by kernel firmware loader) |
| Board APTicket (`IM4M`) | `/var/lib/orchard-sep/im4m.der` | the user, by hand |
| Sensor calibration (`FSCl.bin`) | `/lib/firmware/apple/mesa/` | the user, copied from iOS before erasing it |
| Apple NVRAM (`asp0n8`) | `com.apple.System.sep.art` | No-iOS mode: nobody (read once at first start; never written). Dual-boot Mode A: in-kernel `apple-asp` scoped `c1`/`c3` ART commits only; `/dev/asp0n8` remains `ro=1` to userspace |

The earlier no-iOS pull request (`linux#529`) left `drivers/block/asp.c`
unchanged; dual-boot Mode A adds the scoped kernel-only NVRAM ART commit
helper in `drivers/block/asp.c` and `drivers/block/asp-nvram-art.h`.

### The trade-off, accepted for now

The Secure Enclave's anti-replay state lives as plain files on the Linux root
file system, not in Apple NVRAM. `art-keeper` itself never goes backwards: it
only accepts a strictly higher counter and refuses to overwrite or roll back
an existing store. But anyone with root can put an older copy of those files
back (the `state` file and the `art-*.der` files), and the next cold start
hands that older token to the Secure Enclave. What the Secure Enclave does
with it, and what that lets someone do, has not been measured.

It only applies when iOS is gone, since the stack refuses to run otherwise.
Henrik's decision (2026-12-20): "we can do that for now but we need a doc in
orchard about it. i see it as a stepping stone towards driving the SEP fully
which would be its own sub endeavor inside orchard and hopefully leads to
native linux apfs one day".

## Direction

Driving the Secure Enclave fully becomes its own topic in Orchard, and this
page is where it is tracked. Touch ID is the first thing it drives. Henrik's
hope for it is native Linux APFS one day. No code or measurement shows yet
how the Secure Enclave work would get there; this page will say so once one
does.

## Open items

From the review of the two pull requests and their own notes:

- A9 (S8000/S8003) and A10 (T8010) still need hardware checks (linux#529),
  including the consent-gated `/dev/sep-a9` xART responder ioctls.
- `SEP_BIO_A9_CATACOMB_CONFIRM` is not supported on T7000 until it is checked
  on hardware; the udev `SEP_BIO_CATACOMB_DIRTY=1` auto-save trigger has been
  tested offline and via direct `orchard-touchid-save.service` runs, not yet
  on a live enrol/delete cycle (`docs/bring-up/j97-touch-id.md` in
  orchard#956).
- The installer does not yet back up `FSCl.bin` or create the keybag; both
  are manual steps today. Once iOS is erased, the calibration can only be
  recovered by restoring iOS.
- Keeping the anti-replay state somewhere root cannot roll back: no design
  exists for it yet.

## Credits

The Secure Enclave and Mesa drivers for A9 and A10 are Berkay Kösebay's work.
The A8 (T7000) port, the no-iOS runtime and the J97 bring-up are
vrazdalovschi's.
