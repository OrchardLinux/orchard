# GPU checks on A7, A9 and A10 devices (2-4 Dec 2026)

These results come from a stage-by-stage GPU bench (`gpu-check`, proposed in
#545, not merged). They cover the A7 iPads on installed Omarchy A and in a RAM
session, plus an A9 iPhone and an A10 iPad on installed Omarchy A. Each stage
checks one thing:

| Stage | Checks |
|---|---|
| 1 driver, firmware | powervr bound to the device tree's GPU node, a render node, Apple's `gfx-*` firmware present, no driver errors in the kernel log |
| 2 compute | a ladder of Vulkan compute jobs, simplest first, each result compared with the CPU (A7 only) |
| 3 frame | four GLES2 scenes, rendered and read back, eight pixel checks compared with a CPU reference; the frame is also shown on screen |
| 4 idle and wake | runtime suspend after the last job, resume for a new frame, the frame after the wake still correct, suspend again |
| 5 hang | after a hang in this boot, whether the GPU recovered; no hang is provoked |
| 7 soak | five minutes of frames with a check every 30th frame; also the kernel log for job timeouts, firmware faults, GPU resets and oopses |
| 8 dEQP | a dEQP-GLES2 subset (not run: no device build of dEQP) |

Stage 6 (system sleep) was not run on a device.

## Installed Omarchy A

Wayland under labwc on the GPU, GL through Zink on the powervr Vulkan driver.

| | iPad Air (J71), A7 | iPad mini 2 (J85), A7 | iPhone 6s Plus (N66), A9 | iPad 7 (J171), A10 |
|---|---|---|---|---|
| System | Omarchy A 0.4.8, `linux-orchard-apple-4k 0.3.22-1` | Omarchy A, linux main with #38 built locally | Omarchy A 0.4.8 | Omarchy A 0.4.8 |
| Mesa | `1:27.0.0.5-1` | `1:27.0.0.5-1` | `1:27.0.0.5-1` | `1:27.0.0.5-1` |
| 1 driver, firmware | PASS | PASS | PASS (driver); firmware SKIP as a user | PASS |
| 2 compute | PASS, 12 of 12 | PASS, 12 of 12 | SKIP (A7 ladder) | SKIP (A7 ladder) |
| 3 frame | PASS, 8 of 8 | PASS, 8 of 8 | PASS, 8 of 8 | PASS, 8 of 8 |
| 4 idle and wake | PASS, suspended 2.1 s after the last job | PASS | PASS, 1.1 s | PASS, 1.3 s |
| 5 hang | SKIP, no hang this boot | SKIP, no hang this boot | SKIP | SKIP |
| 7 soak, 300 s | PASS, 6467 frames (21.6 fps), 216 checks, 0 bad | PASS, 6198 frames (20.7 fps), 0 bad | PASS, 17999 frames (60.0 fps), 600 checks, 0 bad | PASS, 18011 frames (60.0 fps), 601 checks, 0 bad |

The renderer was `zink Vulkan 1.2(PowerVR Apple A7 (IMAGINATION_OPEN_SOURCE_MESA))`
on the A7s, with "A9" and "A10" in place of "A7" on the others. The J71 ran released
packages only: no locally built kernel or Mesa. The J85 ran the released Mesa
with a local build of linux main that includes #38 (the GPU's performance rows
from m1n1's OPP table). The 2 Dec runs, with Mesa from OrchardLinux/mesa#25 before its
release, gave the same results: 6478 frames (21.6 fps) on the J71 and 6126
frames (20.4 fps) on the J85. The N66 gave the same results on Omarchy A 0.4.1
with `1:27.0.0.4-1`.

## RAM session (J71, 4 Dec 2026)

`orchard run` (tools 0.3.14) with linux main (#38). Mesa came from the released
`mesa 1:27.0.0.5-1`, `libglvnd` and `vulkan-icd-loader` packages. There is no
compositor: frames go to KMS by PRIME import of the GPU's own buffer.

- Stages 1 to 4 PASS: compute 12 of 12, frame 8 of 8 on screen.
- Soak PASS: 2980 frames in 300 s (9.9 fps), every frame scanned out, 100
  checks, 0 bad, a clean kernel log.

The frame rate is half that under labwc, and the cause was not investigated.
Each frame waits for its own scanout here, and labwc composites, so the two
rates are not directly comparable.
