# iPad mini 4 Cellular (J97): dual-boot Touch ID qualification record

Field record for one iPad mini 4 Cellular (`iPad5,2`, J97, Apple A8 / T7000,
128 GB, iPadOS 15.8.8 / 19H422 SEP firmware) running Orchard Linux `7.4.0`
(`t7000-dualboot-touchid`) across:

- **Phase 0 (2026-12-23):** NVRAM geometry, scoped `0x46` durability, and
  T7000 SEPOS `c0` / catacomb state machine characterization on Linux-only J97.
- **Linux-only Mode A qualification (2026-12-24 – 2026-12-25):** clean
  production stack (all `LAB-ONLY` code removed) on Linux-only J97, covering
  Part 1 (`0x57` delete pre-test, build `#5`), Part 2 (live `SHARED_NVRAM`
  bring-up and hard-reset durability, build `#5`), and the pre-restore `#6`
  smoke test adding live Mode A `0x57` delete and `0x05` cancel.
- **Stage 3 real dual-boot qualification (2026-12-25 – 2026-12-26):** freshly
  restored iPadOS 15.8.8 (`19H422`) with passcode + Finger A alongside Omarchy
  Linux (`7.4.0 #7`, rebased onto `origin/main`), spanning initial Mode A
  keybag creation, abrupt hard-reset durability checks, full live Mode A
  biometric acceptance (`0x05` cancel, Finger B enrol/match, Finger A
  no-match, PAM `sudo` unlock, `0x57` delete, re-enrol), and three alternating
  iPadOS ↔ Linux round trips.

No device-unique identifiers, tickets, keybags, live counter values, raw NVRAM
hashes, credentials, or tokens are included here.

## Purpose

Before touching a live iPadOS installation with scoped in-kernel NVRAM ART
commits (`com.apple.System.sep.art` on `asp0n8`), Phase 0 qualified two
hardware questions on Linux-only J97:

1. **NVRAM safety & durability:** Can `apple-asp` perform a strictly scoped,
   in-kernel `0x46` (`ASP_CMD_OP_WRITE_NVRAM`) commit of LBAs `0..1` while
   keeping `/dev/asp0n8` read-only (`ro=1`) to userspace, and does the commit
   survive an abrupt hard reset and pass Apple iBoot validation?
2. **T7000 SEPOS `c0` & catacomb semantics:** Does A8 SEPOS support multi-user
   `0x6c` catacomb lanes, when does `0x55`/`0x0d` advance subcounter `c0`, and
   can an unconfirmed Linux `0x56` blob survive `c0` drift?

## 1. Phase 0: NVRAM geometry, scoped write, and G1 durability (2026-12-23)

Booted on Linux-only J97 with the temporary Phase 0 lab probe (later removed
from the production tree):

- **Userspace RO invariant:** `/dev/asp0n8` reported `BLKROGET=1`.
- **32-sector geometry:** 1-sector (4 KiB) reads reported `total_sectors=32`,
  `lba01_parse_err=0`, `nonzero_mask=0x00000001` (`tail_zero=YES`, LBAs `2..31`
  all zero). ASP RTKit syslog confirmed `Util_Host:element=NVRAM written
  size=8192`.
- **Dry-run & live scoped `0x46` commit:**
  - Dry-run (`do_bump=0`) passed (`result=0`, `stage=0`, `gen_delta=0`),
    confirming canonical parse + re-encode matches live NVRAM.
  - Live bump (`do_bump=1`) passed (`result=0`, `stage=0`, `gen_delta=+1`,
    `adler32_ok=True`). Byte-level diff of all 131,072 bytes against the
    pre-write backup confirmed **only offsets `[16, 18, 19, 20]`** (the 4-byte
    Adler-32 checksum and generation counter) changed.
- **G1 hard-reset durability:**
  - **Run 1 (direct Power+Home hard reset to DFU):** `gen_delta(backup ->
    postbump) = +1`, `gen_delta(postbump -> after_reset) = +1`, total `+2`,
    `adler32_ok=True`, `tail_zero=True`, only `boot-breadcrumbs` changed.
    Because patched iBEC performs exactly one NVRAM commit (`+1`) on a direct
    DFU boot, landing at `+2` proves iBoot read our `gen+1` image back from
    NAND, validated it, and incremented it.
  - **Run 2 (isolated `do_bump=1` after `sync` + 1 s idle, zero subsequent
    ext4 writes, immediate Power+Home hard reset):** `gen_delta(pre -> post) =
    +1` (only offsets `[16, 18, 19, 20]`). After passing briefly through
    Recovery (`boot-breadcrumbs` recorded `trst`), the image landed at
    `gen_delta(post -> reset) = +4` (`pre -> reset = +5`, `adler32_ok=True`,
    `tail_zero=True`).

## 2. Phase 0: T7000 SEPOS `c0` and catacomb state machine (2026-12-23)

Measured across Check A (`0x56 -> 0x0d`) and 28 consecutive `art-store` DER
tokens spanning 11 boots:

| Operation | Hardware result | ART SAVEs / delta |
|---|---|---|
| `0x6c` prepare (UID `501`, `502`, `0xffffffff`) | `SEP_REJECT`, `status=0x16` (`EINVAL`) on all three | `saves=+0`, `diff=[none]` |
| `0x56` catacomb export | `OK`, 31,756–33,049 B valid `LTFC` blob | `saves=+0`, `diff=[none]` |
| Second `0x55` load in same boot | `SEP_REJECT`, `status=0x101`; live `0x6e` unchanged (`count=1`) | `saves=+0`, `diff=[none]` |
| Fresh enrol (`0x2d` + `0x03`) + `0x56` export | `OK` (Dec 18 cold boot #1) | `c1=+1, c3=+1` (**`c0=0`**) |
| First `0x55` load of unconfirmed `0x56` blob (`c0_live == K`) | `OK` (Dec 18 boot #2, Dec 21 boots #1 & #2) | `c1=+1, c3=+1`, then **`c0=+1`** once (`c0_live -> K+1`) |
| Steady-state `0x55` load of same blob (`c0_live == K+1`) | `OK` across **8/8 consecutive boots** (5× Dec 20, 3× Dec 23); Touch ID unlocks | `c1=+1, c3=+1` (**`c0=0` on 8/8 boots**) |
| `0x56` followed by `0x0d` confirm (`c0_live: K+1 -> K+2`) | `OK`, `kret=0`, `status=0x0`; live `0x6e` unchanged | `saves=+1`, `diff=[main=+1 c0=+1]` |
| Next cold boot `0x55` load of `K`-sealed blob (`c0_live == K+2`) | **Rejected by SEPOS (`-EIO`)**; `orchard-touchid-boot` failed closed, preserved files, blocked fresh enrol | `c1=+1, c3=+1` (**`c0=0`**) |

### Exact `c0` anti-rollback law on A8 / T7000

1. **Single catacomb only:** T7000 SEPOS does not implement multi-user `0x6c`
   catacomb lanes (`status=0x16`), and `0x55` is once-per-boot (`status=0x101`
   once loaded).
2. **Two-value `c0` window `{K, K+1}`:** A catacomb exported at `c0 = K` loads
   at `c0_live == K` (advancing `c0` once to `K+1`) and at `c0_live == K+1`
   (with zero `c0` movement), and is **permanently rejected** once `c0_live`
   reaches `K+2`.

## 3. Dual-boot architecture (Mode A)

Because A8 has a single global `c0` counter and no multi-user `0x6c` lanes,
two independent persistent catacombs cannot safely coexist across reboots:
exporting a Linux catacomb at iPadOS's live `c0 = M+1` and loading it on the
next Linux boot advances `c0` to `M+2`, invalidating an iPadOS catacomb sealed
at `M`.

Mode A enforces safe coexistence in kernel `SHARED_NVRAM` mode:

- Kernel `sep-a9` + `apple-asp` commits `com.apple.System.sep.art` updates to
  `/dev/asp0n8` **only** when `APPLE_ART_ALLOW_DUALBOOT = c1 | c3` with exact
  `+1` main and subcounter steps (any `c0`, `c2`, main-only advance, multi-step
  gap, unknown subcounter, rollback, or ticket-hash change halts fail-closed
  without replying to SEP).
- `/dev/asp0n8` remains unconditionally read-only (`ro=1`) to userspace.
- `0x55` (`CATACOMB_LOAD`), `0x56` (`CATACOMB_PREPARE`), and `0x0d`
  (`CATACOMB_CONFIRM`) stay unconditionally refused in `SHARED_NVRAM` mode.
  `0x57` (`REMOVE_IDENTITY`) is allowed for locally enrolled session identities
  only (dirty uevents remain gated positively on `NO_IOS` only).
- Linux Touch ID runs session-only (`0x2d` + `0x03` in SEP RAM, zero `c0`
  movement, `tmpfs` `/var/lib/fprint` per boot, persistent
  `dualboot-fault.latch` across reboots), keeping iPadOS bootable and iPadOS's
  enrolled Touch ID fingers untouched.

## 4. Linux-only Mode A qualification (2026-12-24 – 2026-12-25)

Executed cleanly on Linux-only J97 with all `LAB-ONLY` code removed (`asp0n8`
unconditionally `ro=1` to userspace):

### Part 1 — No-iOS lifecycle & `0x57` delete pre-test (build `#5`, `ART_ALLOW="c1 c3"`, save disabled)

Qualification-only overrides verified before Boot 1:
`orchard-touchid-save@.service` masked, `orchard-art-keeper.service` drop-in
clearing `ExecStop=` and setting `Environment="ART_ALLOW=c1 c3"`, pre-existing
`keybag.bin` and `biometrics.bin` moved aside.

| Step | Result | ART SAVEs & subcounter deltas |
|---|---|---|
| Boot 1: fresh `orchard-touchid-boot --init-keybag` (`CREATE` + `COPY` + `SET_SYSTEM`) | PASS (`sensor_present=1`, `enroll_capacity=3`, `restored=0`) | **2** (`main:+1 c1:+1`, `main:+1 c3:+1`; `ticket_same=True`, zero `c0`/`c2`) |
| 3× `s2idle` suspend/resume cycles + ~48 min idle | PASS | **0** |
| Mid-enrolment cancel (`0x05`, `ret=-125`) | PASS | **0** |
| Enrol Finger 1 (`0x2d` + `0x03` + `0x08`) | PASS | **0** |
| Duplicate finger rejection (`enroll-duplicate`) | PASS | **0** |
| Enrol Finger 2 + Finger 3 (all 3/3 slots filled) | PASS | **0** |
| Match verification (`verify-match`) | PASS | **0** |
| 5× consecutive wrong-finger rejections (`verify-no-match` ×5) | PASS | **0** |
| `0x57` delete all 3 fingers (`3 -> 2 -> 1 -> 0`, `remove identity: ret=0 sep_status=0x0` ×3) | PASS | **0** |
| Re-enrol Finger 1 after delete (without a second `0x2d`) | PASS | **0** |
| `0x57` delete single remaining finger (`1 -> 0`, `remove identity: ret=0 sep_status=0x0`) | PASS | **0** |
| Boot 2: cold-boot existing `keybag.bin` load (`SKS_LOAD` + `SKS_SET_SYSTEM`) | PASS (`sensor_present=1`, `enroll_capacity=3`, `acked 2`, zero `biometrics.bin`) | **2** (`main:+1 c1:+1`, `main:+1 c3:+1`; `ticket_same=True`, zero `c0`/`c2`) |

Production systemd overrides were restored after Part 1.

### Part 2 — Live Mode A `SHARED_NVRAM` pre-test (builds `#5` and `#6`, `--dualboot --qualify-linux-only`)

1. **Lab-only syncback & read-only cold-boot check (SEP off, build `#5`):**
   - Synced the newest Part 1 `art-store` DER token into `/dev/asp0n8` with
     `sep_a9.enable=0 mesa_a9.enable=0`, deleted the temporary syncback boot
     slot, and cold-booted clean `7.4.0` with `sep_a9.enable=0`.
   - Verified `com.apple.System.sep.art` survived cold reset byte-for-byte
     identical to the newest `art-store` token (Apple iBoot accepted the image,
     bumped generation `+1` for `boot-breadcrumbs`, and left LBAs `2..31` all
     zero).
2. **Live Mode A bring-up & runtime guards (build `#5`):**
   - Verified `asp0n8_ro=1`, `/var/lib/fprint` on `tmpfs` (`size=4096k,mode=700`),
     `orchard-art-keeper.service` inactive.
   - Negative guards refused without touching SEP: plain `--dualboot` refused
     (`rc=1`) on Linux-only GPT; plain no-iOS bring-up refused (`rc=1`) under
     `sep_a9.dualboot_nvram_art=1`.
   - `orchard-touchid-boot --dualboot --qualify-linux-only` completed 2 scoped
     in-kernel NVRAM commits (`SAVE 1 moved=0x2` ~7.2 ms, `SAVE 2 moved=0x8`
     ~5.6 ms; `main:+2`, `c1:+1`, `c3:+1`, `ticket_same=True`, zero `c0`/`c2`).
   - Enrol + `verify-match` passed with **0 extra SAVEs** (`/dev/asp0n8`
     byte-identical); `orchard-touchid-save` refused (`rc=2`); re-running
     `--dualboot --qualify-linux-only` refused cleanly (`rc=1`, `save_count=2`)
     without writing a false fault latch.
   - Abrupt Power+Home hard reset to DFU + SEP-off readback confirmed the
     197 B `com.apple.System.sep.art` token survived byte-for-byte identical,
     tail LBAs `2..31` remained zero, and `/var/lib/fprint` on disk had `0`
     entries.
3. **Pre-restore live Mode A `0x57` + `0x05` smoke test (build `#6`, 2026-12-25):**
   - Verified `7.4.0 #6` (admitting `0x57` in `SHARED_NVRAM`) with
     `--dualboot --qualify-linux-only`: 2 scoped commits (`SAVE 1 moved=0x2`
     5.8 ms, `SAVE 2 moved=0x8` 5.9 ms), `main:+2`, ticket unchanged, tail zero.
   - Exercised fail-closed fault-latch recovery after an `s2idle`-interrupted
     SSH session left `dualboot-fault.latch` (`sep-boot-in-progress`) armed and
     `enroll_fresh_allow` closed; verified healthy SEP and cleared via
     `--clear-dualboot-fault`.
   - Executed live Mode A `0x05` cancel (`ret=-125`), Finger 1 enrol (8 touches),
     **`0x57` delete (`1 -> 0`, `remove identity: ret=0 sep_status=0x0`)**,
     re-enrol after `1 -> 0` without a second `0x2d` (8 touches), and
     `verify-match` — **0 extra SAVEs** (`/dev/asp0n8` byte-for-byte identical
     before and after all biometric operations), zero `biometrics.bin`, zero
     fault latch.

## 5. Stage 3: Real dual-boot iPadOS 15.8.8 + Omarchy qualification (2026-12-25 – 2026-12-26)

Hardware configuration: J97 (`iPad5,2`, 128 GB) freshly erase-restored to
iPadOS 15.8.8 (`19H422`) with passcode + **Finger A** enrolled, APFS split to
~35.4 GiB iPadOS (`asp0n1p1`) + 512 MiB `/boot` (`asp0n1p2`) + 83.3 GiB
Omarchy Linux (`asp0n1p3`), running `7.4.0 #7` (rebased onto `origin/main`)
with fresh 15.8.8 `apticket.der` (`im4m.der`, 6,039 B) and Apple stitched
`sep-firmware.img4` (2,730,148 B) extracted read-only from APFS Preboot.

### Pre-SEP & dual-boot baseline gates

- `noios-guard --mode-detect /dev/asp0n1`: exit `2` (`DUALBOOT: Apple APFS (1)
  + Linux (1) GPT verified`).
- `/dev/asp0n8` `ro=1`, `/var/lib/fprint` `tmpfs` (`mode=700`, `0` entries),
  `orchard-art-keeper.service` inactive, `im4m.der` SHA-1 matched live NVRAM
  ART (`196 B`), tail LBAs `2..31` all zero.
- **Post-split iPadOS recheck (before Linux ever booted SEP):** iPadOS 15.8.8
  booted cleanly and unlocked with passcode and Finger A. NVRAM delta across
  that iPadOS-only boot: `gen:+15 main:+7 c0:+1 c1:+0 c2:+0 c3:+2`,
  `ticket_same=YES`, `tail_zero=YES`.

### Stage 3 qualification matrix (init + hard-reset durability + 3 alternating round trips)

All NVRAM deltas below were independently decoded offline against the exact
canonical DER parser (`drivers/block/asp-nvram-art.h`); across every row,
`ticket_same=YES`, `other_set_same=YES` (all 22 non-`c0..c3` SET tags
unchanged), `art_len=196`, `tail_zero=YES`, zero `biometrics.bin`, and zero
`dualboot-fault.latch`:

| Stage / Transition | Operations & hardware observations | NVRAM ART delta (`gen`, `main`, `c0..c3`) |
|---|---|---|
| **Init (`--dualboot --init-keybag`)** | Created `keybag.bin` (1,300 B), unlocked (`lock_state=65542`), Touch ID ready (`enroll_capacity=3`, `restored=0`), 2 scoped commits (`moved=0x2` 5.84 ms, `moved=0x8` 5.76 ms) | `gen:+2 main:+2 c0:+0 c1:+1 c2:+0 c3:+1` |
| **Post-init abrupt hard reset → iPadOS 15.8.8** | Manual Power+Home hard reset straight to iPadOS (no second Linux SEP boot); clean iPadOS boot, **passcode + Finger A unlocked iPadOS** | `gen:+9 main:+4 c0:+1 c1:+0 c2:+0 c3:+1` |
| **RT1 Linux Mode A (`orchard-touchid-dualboot.service`)** | Service started cleanly (`sks load_keybag`, `lock_state=65542`, 2 scoped commits: `moved=0x2` 7.3 ms, `moved=0x8` 6.4 ms); `/var/lib/fprint` empty (`0` entries) | `gen:+2 main:+2 c0:+0 c1:+1 c2:+0 c3:+1` |
| **RT1 live Mode A biometric acceptance** | `0x05` cancel (`ret=-125`), **Finger B** enrol (distinct from Finger A), Finger B `verify-match`, **Finger A `verify-no-match`**, **PAM `sudo` unlock via `pam_fprintd.so` (`uid=0(root)`)**, live **`0x57` delete (`1 -> 0`, `remove identity: ret=0 sep_status=0x0`)**, re-enrol Finger B (no second `0x2d`) + `verify-match` | **`raw_same=YES` (`gen:+0 main:+0 c0..c3:+0`, 0 extra SAVEs)** |
| **RT1 abrupt hard reset → SEP-off readback** | Manual Power+Home hard reset to DFU → `sep_a9.enable=0` boot; underlying `/var/lib/fprint` on disk completely empty (`0` entries); `var-lib-fprint.mount` & `orchard-touchid-dualboot.service` skipped cleanly | **`tok_same=YES` (`gen:+1 main:+0 c0..c3:+0`)** — Apple iBoot validated and kept our exact 196 B ART token intact |
| **RT1 close: iPadOS 15.8.8** | Clean iPadOS boot, passcode unlocked; **Finger B rejected**, **Finger A unlocked iPadOS** | `gen:+11 main:+6 c0:+0 c1:+0 c2:+0 c3:+2` |
| **RT2 Linux Mode A (auto-boot at startup)** | `orchard-touchid-dualboot.service` auto-started at boot (29 s, exit `0`, 2 scoped commits); `/var/lib/fprint` empty on fresh boot (`0` entries) | `gen:+2 main:+2 c0:+0 c1:+1 c2:+0 c3:+1` |
| **RT2 live Mode A biometrics** | Finger B enrol + `verify-match` | **`raw_same=YES` (`gen:+0 main:+0 c0..c3:+0`, 0 extra SAVEs)** |
| **RT2 close: iPadOS 15.8.8** | Clean iPadOS boot, passcode unlocked; **Finger B rejected**, **Finger A unlocked iPadOS** | `gen:+8 main:+4 c0:+1 c1:+0 c2:+0 c3:+1` |
| **RT3 Linux Mode A (auto-boot at startup)** | `orchard-touchid-dualboot.service` auto-started at boot (29 s, exit `0`, 2 scoped commits); `/var/lib/fprint` empty on fresh boot (`0` entries) | `gen:+2 main:+2 c0:+0 c1:+1 c2:+0 c3:+1` |
| **RT3 live Mode A biometrics** | Finger B enrol + `verify-match` + **`0x57` delete (`1 -> 0`, `remove identity: ret=0 sep_status=0x0`)** | **`raw_same=YES` (`gen:+0 main:+0 c0..c3:+0`, 0 extra SAVEs)** |
| **RT3 close: iPadOS 15.8.8** | Clean iPadOS boot, passcode unlocked; **Finger B rejected**, **Finger A unlocked iPadOS** | *(final iPadOS session)* |

### Summary of Stage 3 verification invariants

- **Strict `c0`/`c2` isolation:** Across all 4 Linux Mode A sessions (initial
  keybag creation + RT1 + RT2 + RT3), Linux produced **exactly**
  `gen:+2 main:+2 c0:+0 c1:+1 c2:+0 c3:+1` per boot; `c0` moved **only** while
  iPadOS ran, and `c2` never moved.
- **Zero biometric SAVEs:** Every Linux biometric operation (`0x05` cancel,
  enrol, match, no-match, PAM `sudo` unlock, `0x57` delete, re-enrol after
  `1 -> 0`) left `/dev/asp0n8` 100% byte-for-byte identical.
- **Cross-OS biometric isolation & non-persistence:** iPadOS Finger A never
  matched in Linux; Linux Finger B never unlocked iPadOS; `/var/lib/fprint`
  started empty on every fresh Linux boot and left `0` entries on persistent
  storage.
- **Hard-reset durability:** Abrupt Power+Home hard resets preserved the
  committed 196 B `com.apple.System.sep.art` token byte-for-byte across Apple
  iBoot validation and direct iPadOS boot.
