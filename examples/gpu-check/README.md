# gpu-check

A GPU test bench for Orchard devices whose GPU runs on the upstream `powervr`
DRM driver and its Apple backends, with GLES through Mesa's Zink on the
powervr Vulkan driver. It checks, stage by stage, what Orchard asks before it
calls a device's GPU working, and shows each result full screen, drawn by the
GPU itself.

It runs two ways: as a RAM payload (`orchard run`, no compositor, KMS), or on
an installed system such as Omarchy A, in the desktop's terminal or over SSH
(Wayland). Each stage looks at what is present first: what the device or the
image doesn't have is SKIP, not FAIL. Like `hardware-check`, the RAM session
keeps internal volumes unmounted and sets NVMe, ANS and SFTL block devices
read-only as they appear.

**Tested so far:** on the A7, iPad Air (J71) and iPad mini 2 (J85), the A9,
iPhone 6s Plus (N66), and the A10, iPad 7 (J171), on installed Omarchy A
systems (Wayland under labwc); see [Tested](#tested). The RAM payload and the
KMS backend have not run on a device yet. A8 boards should work in principle,
but they are not tested. Reports are welcome.

| Path | What |
|---|---|
| `rootfs/usr/bin/gpu-check` | the checker (POSIX sh) |
| `src/gpu-frame.c` | the GPU program: EGL + GLES2 scenes, read-back checks, result cards, soak |
| `src/reference.c`, `reference.h` | the scenes as the CPU computes them, the comparison, the software-renderer check (no GL) |
| `src/display_kms.c` | KMS backend: GBM on the GPU's render node, PRIME into the display card; CPU-copy fallback |
| `src/display_wayland.c` | Wayland backend: a fullscreen xdg-shell window |
| `src/display_egl.c` | shared EGL setup, headless backend (surfaceless EGL) |
| `src/font8x8.h` | the 8x8 bitmap font (public domain, font8x8_basic) |
| `Makefile` | `make`, `make check`, `make bundle`, `make dist` |
| `bundle.sh` | gpu-frame + Mesa + glibc as one directory for the RAM payload |
| `install.sh` | install on an installed system |
| `init`, `orchard.toml`, `rootfs/` | the RAM payload, shaped like `hardware-check` |

## What each stage proves

| Stage | Proves | Orchard criterion |
|---|---|---|
| 1 driver and firmware | `powervr` is bound to the device tree's GPU node and has a render node; the core ID the backend read (`CORE_REVISION`, `CORE_ID`); Apple's firmware files with SHA-256, matched against the tested builds where known; the runtime-PM state and power domain | `docs/bring-up/gpu/a9-g5p.md`: "boots Apple's unmodified firmware"; `a7-g3.md`: "The firmware boots to its alive event" |
| 2 compute | Mesa's powervr Vulkan driver runs compute jobs and every buffer is checked on the CPU (a Vulkan smoke ladder: self-test, vulkaninfo, the smoke rungs) | `a9-g5p.md`: "writes geometry, fragment and compute jobs" |
| 3 rendered frame | GLES2 through Zink on the GPU renders four known scenes (colour bars, a gradient, a textured quad, two alpha-blended triangles); each is read back with `glReadPixels` off screen (256 x 256 FBO) and in the frame itself, and compared with the CPU's reference; the frame is then shown: on KMS the GPU's own buffer is scanned out. `GL_RENDERER` is reported; llvmpipe, softpipe, lavapipe or swrast fail the stage | `docs/bring-up/j85.md`: "needs an actual rendered frame through a GPU DRM path"; `docs/compatibility.md`: GPU ✅ = "the desktop runs on the GPU" |
| 4 idle and wake | runtime PM reaches `suspended` when nothing renders, `active` during a frame (sampled every 0.1 s), the frame after the wake still matches, and the GPU suspends again; the A7's `ps_gfx` word is shown when readable | `a9-g5p.md`: "stops it when idle"; `a7-g3.md`: "survives runtime suspend and resume" |
| 5 hang recovery | passive: if this boot already logged a hang (job timeout, lockup recovery, reset), a frame must still render and match | `a9-g5p.md`: "restarts the firmware when a job hangs". No hang is provoked: powervr offers no documented, safe way, and Orchard adds no module parameters for hardware behaviour |
| 6 sleep (`gpu-check sleep`) | the system suspends (`mem` or `freeze`) and resumes, a frame renders and matches after it, no GPU errors around it | `a9-g5p.md`: "stops it ... for sleep" |
| 7 soak | an animated scene for N minutes (default 5), every 30th frame one scene re-checked off screen; FAIL on a mismatch, a GL error, a failed present, or a job timeout, hang, firmware fault, GPU reset, MMU fault, oops or warning in the kernel log; SKIP when the window got no frames while the GPU sat mostly idle and the kernel log stayed clean (a lock screen came up) | `compatibility.md` and `schemas/v1/chip.schema.json`: "no GPU hangs" |
| 8 dEQP | a 1-in-20 subset of `gles2-main.txt` through Zink: Passed, Failed, Not supported, plus no hang in the kernel log while it runs | `compatibility.md`: GPU (dEQP) = "the highest GLES suite that completes with no GPU hangs and only listed failures, through Zink" |

Not checked: whether a whole dEQP suite completes (stage 8 is a subset; the
chip's `gpu` key needs the full suite and its failure list), and the desktop
itself (stage 3 shows the path the desktop uses; the device table's GPU ✅ is
a desktop on the GPU).

Every stage ends on a result card: the stage, a large PASS, FAIL or SKIP, its
findings, and a grid of coloured cells. The card carries a small rendered
image that is read back and checked, so a readable card is already GPU output.
Without a GPU frame, the card goes to the console.

## Mesa

The powervr Vulkan driver must know the chip. For the A7 that is
OrchardLinux/mesa `a7/desktop` (mesa#25, merged 2026-12-02). The first Mesa
release that carries it is v27.0.0.5 (`mesa 1:27.0.0.5-1` in Orchard's Omarchy
repository); with `1:27.0.0.4-1` and earlier, Zink finds no usable A7 GPU.
The A7 runs under [Tested](#tested) used a build of mesa#25 from before that
release.

## Run it on an installed system

gpu-frame uses the system's glvnd and Mesa. On an aarch64 Linux machine (or
on the device):

```sh
make dist                                    # build/gpu-check-dist.tar.gz
# copy it to the device, then there:
tar xzf gpu-check-dist.tar.gz && cd gpu-check-dist
./install.sh                                 # ~/.local/bin; or: sudo ./install.sh /usr/local
gpu-check                                    # in the desktop's terminal, or over SSH as that user
```

`gpu-check` takes about eight minutes (the soak five of them). One stage
alone: `gpu-check driver|compute|frame|idle|hang|soak [MIN]|deqp`.
`gpu-check sleep` (stage 6) suspends the system (an RTC alarm if there is
one, otherwise the power button wakes it) and renders a frame after the
resume. A run takes an idle and sleep inhibitor (`systemd-inhibit`) when
logind grants one, so the desktop doesn't lock or suspend half-way.

As a user, the report goes to `$XDG_RUNTIME_DIR/gpu-check.txt` (no write
access to `/run`). The kernel log is read with `dmesg`, else `journalctl -k`
(wheel or adm group); without either, the log checks find nothing. Stage 1
loads powervr and reads `ps_gfx` only as root. Stage 4 needs the desktop to be
still: labwc renders only on damage, but anything animating keeps the GPU
awake and the stage fails with "still active". Stage 2 needs a Vulkan smoke
ladder (`GPU_CHECK_LADDER`, see below); without one it is SKIP.

## Run it as a RAM payload

`gpu-frame` and Mesa are not static RAM tools, so the payload carries them as
a bundle. On aarch64 Linux (Arch Linux ARM, the ABI of Orchard's Omarchy A):

```sh
make                                                   # build/gpu-frame
make bundle MESA_ROOT=/path/to/mesa A7VK=/path/to/vk   # rootfs/opt/gpu-check
orchard run ./gpu-check                                # from examples/
```

`make bundle` (`bundle.sh`) copies gpu-frame, glvnd's `libEGL` and
`libGLESv2`, Mesa's `libEGL_mesa`, `libgallium` (Zink), `libgbm` and
`dri_gbm`, the Vulkan loader, Mesa's powervr Vulkan driver with its ICD
manifest, every library they load and the glibc loader into
`rootfs/opt/gpu-check/`. Everything starts through the bundled loader
(`lib/ld-linux-aarch64.so.1 --library-path lib`). `.gitignore` keeps the
bundle out of git.

- **Which Mesa.** `MESA_ROOT` is a directory with Mesa (see [Mesa](#mesa)),
  `libglvnd` and `vulkan-icd-loader` installed or extracted into it
  (`bsdtar -xf PKG -C DIR`). Without it the build machine's own Mesa is
  taken, which has no powervr driver on a non-Orchard machine.
- **Size.** Arch's `libgallium` links LLVM for llvmpipe: the bundle is about
  250 MB, all of it held in RAM. A Mesa built with
  `-Dgallium-drivers=zink -Dvulkan-drivers=imagination -Dllvm=disabled` needs
  no LLVM and is a fraction of that.
- **No software fallback.** Only the powervr Vulkan driver is bundled, so
  Zink cannot fall back to lavapipe; gpu-frame fails a frame from llvmpipe,
  softpipe or lavapipe anyway.
- **Compute ladder.** `A7VK` is a directory with a Vulkan smoke ladder whose
  `run.sh` prints `RESULT NAME PASS|FAIL ...` lines (for the A8,
  [`ipod-gpu-drm`](../ipod-gpu-drm/)'s `vk/` builds one); it lands in
  `/opt/gpu-check/vk` for stage 2. Without one, stage 2 is SKIP.

[`orchard.toml`](orchard.toml) asks for the booted board's firmware, which
carries the GPU firmware (`apple/gfx-<chip>.bin` and, on the A7 and A8, its
border colour table), and the kernel modules: coldplug loads powervr. The A7's
core is experimental in powervr, so
[`/etc/modprobe.d/gpu-check.conf`](rootfs/etc/modprobe.d/gpu-check.conf) sets
`exp_hw_support=1` (`docs/bring-up/gpu/a7-g3.md`); it changes nothing for
supported cores.

At the USB shell, run `gpu-check`. The report is `/run/gpu-check.txt`, the
kernel log `/run/gpu-check-dmesg.txt`, the raw tool output under
`/run/gpu-check/`; with USB networking up they are also at
`http://172.16.42.1:8080/`. For an unattended run, create
`rootfs/etc/gpu-check.conf` with `GPU_CHECK_AUTORUN=1`: the check then starts
15 s after boot and the screen shows each stage.

## Settings

Environment, or `/etc/gpu-check.conf`, `~/.config/gpu-check.conf`:

| Variable | Default | |
|---|---|---|
| `GPU_CHECK_BACKEND` | `auto` | `kms`, `wayland`, `headless` |
| `GPU_CHECK_HOLD` | 4 | seconds each card stays up |
| `GPU_CHECK_SUMMARY_HOLD` | 30 | seconds for the summary card |
| `GPU_CHECK_SOAK_MIN` | 5 | soak minutes (`30s` for seconds) |
| `GPU_CHECK_IDLE_S` | 30 | the longest wait for a runtime suspend |
| `GPU_CHECK_LADDER` | `/opt/a7vk/run.sh`, `/opt/gpu-check/vk/run.sh` | a Vulkan ladder's `run.sh` |
| `GPU_CHECK_DEQP` | `deqp-gles2` on PATH, `/opt/deqp/...` | a deqp-gles2 built with surfaceless EGL |
| `GPU_CHECK_DEQP_CASELIST`, `GPU_CHECK_DEQP_FRACTION` | `gles2-main.txt` next to it, 20 | the case list and 1-in-N subset |
| `GPU_CHECK_GL` | `zink` | `native` leaves Mesa's driver choice alone |
| `GPU_CHECK_PPM_DIR` | unset | save every card as `card-STAGE.ppm` (about 12 MB each at 1536 x 2048) |
| `GPU_CHECK_SHOT_DIR` | unset | with Wayland and `grim`: a screenshot of every card as the compositor shows it, `screen-STAGE.png` |
| `GPU_CHECK_SHOT_DELAY` | 3 | seconds after a card starts before its screenshot |
| `GPU_CHECK_AUTORUN` | unset | `1` in the payload's `/etc/gpu-check.conf`: run at boot |

dEQP: build VK-GL-CTS for aarch64 with `-DDEQP_TARGET=surfaceless`, copy
`modules/gles2/deqp-gles2`, its `gles2` data directory and
`external/openglcts/data/gl_cts/data/mustpass/gles/aosp_mustpass/main/gles2-main.txt`
next to each other, and point `GPU_CHECK_DEQP` at the binary.

## The frame check

Each scene is drawn into a square of n x n pixels, n a multiple of 16, so that
every bar edge, texel edge and triangle vertex lies on a pixel corner. The CPU
computes the same scene at the same n (pixel centres, GL's unorm rounding,
blending in order with 8-bit rounding after each blend). A pixel matches when
each of R, G and B is within the scene's tolerance: 1 for the bars and the
textured quad (constant colours), 3 for the gradient (mediump interpolation)
and the blend (two rounded blends). In the blend scene, pixels whose centre
lies within 0.25 px of a triangle edge are not compared (rasterization may put
them on either side); that is about 1.4 % of the scene at 256 x 256. Any pixel
outside the tolerance fails the scene, and the result line names the first one.

`gpu-frame selftest` (`make check`) checks this logic without a GPU:
hand-computed pixels of each scene, identical images match, an error of
exactly the tolerance matches, one pixel one step beyond it is found at its
coordinates, a black image never matches, the edge band is thin, renderer
names are classified, the font has every glyph.

## Presentation

`gpu-frame --backend auto` takes Wayland when `WAYLAND_DISPLAY` is set
(gpu-check also finds the session's socket in `XDG_RUNTIME_DIR` over SSH),
else KMS. `GPU_CHECK_BACKEND` or `--backend kms|wayland|headless` overrides it.

- **KMS** (RAM payload, no compositor). The display controller (`card0`, the
  first card with a connected output) and the GPU (`renderD128`, powervr) are
  separate DRM devices. gpu-frame does what wlroots does there: two linear
  XRGB8888 GBM buffers on the render node, each imported into EGL as a dma-buf
  image and into the display card by PRIME as a framebuffer. A frame is drawn
  into a texture, the GPU copies it flipped into the back buffer, and that
  buffer is page-flipped onto the screen: `present prime`, no pixel through
  the CPU. If a buffer, the EGL import or the framebuffer is refused, it
  copies the read-back pixels into a dumb buffer instead (`present copy`), and
  stage 3 fails the presentation with the reason, because the desktop needs
  the zero-copy path. On exit the console's CRTC is restored.
- **Wayland** (installed system): a fullscreen xdg-shell window; the
  compositor shows it. gpu-check sets `MESA_LOADER_DRIVER_OVERRIDE=zink` (and
  `PVR_I_WANT_A_BROKEN_VULKAN_DRIVER=1`) when the GPU's driver is powervr, as
  Omarchy A's GPU desktop does.
- **headless** (surfaceless EGL): all checks, nothing shown. gpu-check falls
  back to it when no display can be opened, so stage 3 still reports whether
  the GPU renders correctly.

## Tested

On installed Omarchy A systems, Wayland under labwc on the GPU (Zink on the
powervr Vulkan driver, OrchardLinux/mesa with mesa#25), the full run,
2026-12-02:

| | iPad Air (J71) | iPad mini 2 (J85) |
|---|---|---|
| 1 driver, firmware | PASS | PASS |
| 2 compute (A7 ladder) | PASS, 12 of 12 rungs | PASS, 12 of 12 rungs |
| 3 frame | PASS, 8 of 8 scenes | PASS, 8 of 8 scenes |
| 4 idle and wake | PASS, suspended 1.9 s after the last job | PASS, suspended 1.9 s after the last job |
| 5 hang | SKIP (no hang this boot) | SKIP (no hang this boot) |
| 7 soak, 5 min | PASS, 6478 frames, 21.6 fps, 0 bad | PASS, 6126 frames, 20.4 fps, 0 bad |
| 8 dEQP | SKIP (no deqp-gles2) | SKIP (no deqp-gles2) |

The renderer was `zink Vulkan 1.2(PowerVR Apple A7 (IMAGINATION_OPEN_SOURCE_MESA))`
on both. Stages 1 to 3 passed again on the J85 on 2026-12-04, after an
Omarchy A update, and the full run passed on the J85 with linux main
(OrchardLinux/linux#38, the GPU's performance rows from m1n1's OPP table):
6136 frames at 20.5 fps in the soak.

With the released packages, no locally built kernel or Mesa, 2026-12-04: the
J71 on `linux-orchard-apple-4k 0.3.22-1` (Orchard 0.3.22), Omarchy A 0.4.8 and
`mesa 1:27.0.0.5-1` passed the full run: compute 12 of 12, frame 8 of 8, the
GPU suspended 2.1 s after the last job, 6467 frames in 300 s (21.6 fps), 216
checks, 0 bad. The J85 passed with the same Mesa: 6198 frames, 20.7 fps.

As a RAM payload on the J71, 2026-12-04: `orchard run` (tools 0.3.14) with
linux main (OrchardLinux/linux#38), the bundle made from the released
`mesa 1:27.0.0.5-1`, `libglvnd` and `vulkan-icd-loader` packages (281 MB) and
the A7 ladder, on the KMS backend: the full run passed. Compute 12 of 12,
frame 8 of 8 shown by PRIME import of the GPU's own buffer, idle and wake
PASS, 2980 frames in 300 s (9.9 fps) with every frame scanned out, 100 checks,
0 bad, a clean kernel log.

On the A9, iPhone 6s Plus (N66), Omarchy A 0.4.1 with `mesa 1:27.0.0.4-1`,
2026-12-04: stage 3 PASS, 8 of 8 scenes on `zink Vulkan 1.2(PowerVR Apple A9
(IMAGINATION_OPEN_SOURCE_MESA))`; stage 4 PASS (suspended 2.0 s after the last
job); stage 7 PASS, 17999 frames in 300 s (60.0 fps), 600 checks, 0 bad. Stage
1 found powervr bound; its firmware directory is readable by root only there,
so as a user the firmware check is SKIP. Stage 2 SKIP (the A7 ladder only).
The same results after the update to Omarchy A 0.4.8 and `mesa 1:27.0.0.5-1`
(stage 4: suspended 1.1 s after the last job; 17999 frames at 60.0 fps).

On the A10, iPad 7 (J171), Omarchy A 0.4.8 with `mesa 1:27.0.0.5-1`,
2026-12-04: stages 1, 3, 4 and 7 PASS: 8 of 8 scenes on `zink Vulkan
1.2(PowerVR Apple A10 (IMAGINATION_OPEN_SOURCE_MESA))`, suspended 1.3 s after
the last job, 18011 frames in 300 s (60.0 fps), 601 checks, 0 bad. Stage 2
SKIP: the A7 ladder's own Mesa does not know the A10 (`vkCreateDevice` fails),
which says nothing about the A10's GPU.

On the build host (aarch64 Arch Linux, Apple M2, Asahi Mesa): `make` builds
without warnings and `make check` passes; `gpu-frame --backend headless test`
passes all 8 checks natively and through Zink on Honeykrisp, and fails the
renderer check under `LIBGL_ALWAYS_SOFTWARE=1`; the KMS PRIME path was
exercised up to the mode set in a scratch harness; `bundle.sh` made a bundle
whose gpu-frame renders through the bundled libraries.

Not run on a device yet: the KMS backend's copy fallback (the A7 took the
PRIME path), stage 6 (sleep), stage 8 (dEQP), and any chip other than the A7,
the A9 and the A10.

## Limitations

- GLES2 only, four scenes, one context: not a conformance test (that is dEQP).
- The edge band in the blend scene leaves edge pixels unchecked.
- Hang recovery is only observed, never provoked.
- Stage 4 cannot tell a compositor's legitimate redraws from a GPU that does
  not suspend.
- A KMS card blocks the console for its hold time; a hung GPU leaves the last
  frame on screen until gpu-frame is killed (each run is bounded by `timeout`).
