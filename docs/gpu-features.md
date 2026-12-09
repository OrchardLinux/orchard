# GPU features by chip

What the GPU does on each chip from the A7 to the A12X, and what is still
missing. Board-level results (does the desktop draw on the GPU, does H.265
decode work) come from `devices/*/device.toml`, the same data as
[device compatibility](compatibility.md). This page adds the features that
data has no field for, such as browser rendering, Vulkan synchronisation and
rotation, and says where the work for each gap lives.

All feature states describe upstream main. Every chip is its own column. A result counts only for the chip it was seen
on, never for a sibling chip (A8 and A8X, A9 and A9X, A10 and A10X are
different GPUs).

| Mark | Meaning |
| --- | --- |
| ✅ | Works with main (released packages or a build of main), seen on a board with this chip |
| 🟡 | Partly works: see the chip's notes |
| ❌ | Missing or broken: see the chip's notes |
| ❔ | Unknown: no result recorded on this chip yet |
| – | The chip has no such hardware |

## Which driver serves each chip

| Chip | SoC | Kernel driver ([OrchardLinux/linux](https://github.com/OrchardLinux/linux)) | Userspace ([OrchardLinux/mesa](https://github.com/OrchardLinux/mesa)) |
| --- | --- | --- | --- |
| A7 | S5L8960X | powervr, `pvr_apple_s8003.c`; GPU node in `s5l8960x.dtsi`, binds only with `powervr.exp_hw_support=1` | PowerVR Vulkan, `common/device_info/apple-a7.h`; GL through Zink |
| A8 | T7000 | powervr, `pvr_apple_s8003.c`; `t7000.dtsi` | PowerVR Vulkan, `apple-a8.h`; GL through Zink |
| A8X | T7001 | powervr, `pvr_apple_s8003.c`; `t7001.dtsi`, binds only with `powervr.exp_hw_support=1` ([linux#165](https://github.com/OrchardLinux/linux/pull/165)) | PowerVR Vulkan, `apple-a8x.h` |
| A9 (Samsung) | S8000 | powervr, `pvr_apple_s8003.c`; `s8000.dtsi` | PowerVR Vulkan, `apple-a9.h`; GL through Zink |
| A9 (TSMC) | S8003 | powervr, `pvr_apple_s8003.c`; `s8003.dtsi` | PowerVR Vulkan, `apple-a9.h`; GL through Zink |
| A9X | S8001 | none: `s8001.dtsi` has no GPU node | none: no device entry |
| A10 | T8010 | powervr, `pvr_apple_t8010.c`; `t8010.dtsi` | PowerVR Vulkan, `apple-a10.h`; GL through Zink |
| A10X | T8011 | powervr, `pvr_apple_t8010.c`; `t8011.dtsi` ([linux#174](https://github.com/OrchardLinux/linux/pull/174), [linux#188](https://github.com/OrchardLinux/linux/pull/188)) | PowerVR Vulkan, `apple-a10x.h` ([mesa#58](https://github.com/OrchardLinux/mesa/pull/58)); GL through Zink |
| A11 | T8015 | powervr, `pvr_apple_t8015.c`: compute jobs ([linux#119](https://github.com/OrchardLinux/linux/pull/119)), geometry and fragment jobs ([linux#267](https://github.com/OrchardLinux/linux/pull/267)) | asahi (`src/asahi`, "Apple A11 (G10P)") over the powervr uAPI: OpenGL ES 3.2 and Vulkan ([mesa#83](https://github.com/OrchardLinux/mesa/pull/83)) |
| A12 | T8020 | `drivers/gpu/drm/agx`; `t8020.dtsi` (`apple,t8020-agx`, `status = "disabled"` in the shared tree) | asahi (`src/asahi`, "Apple A12 (G11P)") |
| A12X, A12Z | T8027 | none: `t8027.dtsi` has no GPU node | none recorded |

Device-info files are under `src/imagination/common/device_info/` in Mesa;
the device trees are under `arch/arm64/boot/dts/apple/` in linux. The
[GPU porting guide](bring-up/gpu/porting.md) explains how the PowerVR
backends split the work.

## Basics

| Chip | GPU desktop | Vulkan | OpenGL / GLES | GPU idle power-down | GPU after sleep | GPU hang recovery | H.265 decode |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [A7](#a7-s5l8960x) | ❌ (renders with the option) | ✅ 1.2 (with the option) | ✅ GLES 2 (with the option) | ✅ | ❔ | ❔ | – |
| [A8](#a8-t7000) | ✅ | ✅ | ✅ GL 3.2 | ❔ | ✅ | ❔ | ❌ |
| [A8X](#a8x-t7001) | ❌ | ❔ | ❌ | ❔ | ❔ | ❔ | ❌ |
| [A9 Samsung](#a9-samsung-s8000) | ✅ | ✅ 1.2 | ✅ GLES 2 | ✅ | ❔ | ❔ | ✅ |
| [A9 TSMC](#a9-tsmc-s8003) | ✅ | ✅ | ✅ | ❔ | ✅ | ❔ | ✅ |
| [A9X](#a9x-s8001) | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❔ |
| [A10](#a10-t8010) | ✅ | ✅ 1.2 | ✅ GLES 2 | 🟡 | ❔ | ❔ | ✅ |
| [A10X](#a10x-t8011) | ✅ | ✅ | ✅ | ✅ | ❔ | ❔ | ✅ |
| [A11](#a11-t8015) | ❌ | 🟡 | 🟡 GLES 3.2 | ❔ | ❔ | ❔ | ❌ |
| [A12](#a12-t8020) | ✅ | ❔ | ✅ | ❔ | 🟡 | ❔ | ❌ |
| [A12X, A12Z](#a12x-and-a12z-t8027) | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❔ |

## Browser and compositor

| Chip | Firefox hardware WebRender and WebGL | WebGPU in Firefox | Vulkan timeline semaphores and sync-file fences | 4x MSAA | Rotated screen without an extra copy | Direct scanout |
| --- | --- | --- | --- | --- | --- | --- |
| [A7](#a7-s5l8960x) | ❌ | ❔ | ❔ | ❔ | ❔ | ❔ |
| [A8](#a8-t7000) | ❔ | ❔ | ❔ | ❔ | ❔ | ❔ |
| [A8X](#a8x-t7001) | ❔ | ❔ | ❔ | ❔ | ❔ | ❔ |
| [A9 Samsung](#a9-samsung-s8000) | ❔ | ❔ | ❔ | ❔ | ❔ | ❔ |
| [A9 TSMC](#a9-tsmc-s8003) | ✅ | ✅ | ✅ | ✅ | ❌ (GL) | ❌ (maximized) |
| [A9X](#a9x-s8001) | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| [A10](#a10-t8010) | ❔ | ❔ | ❔ | ❔ | ❌ (GL) | ❔ |
| [A10X](#a10x-t8011) | ❔ | ❔ | ❔ | ❔ | ❔ | ❔ |
| [A11](#a11-t8015) | ❌ | ❌ | ❔ | ❔ | ❌ | ❌ |
| [A12](#a12-t8020) | ❔ | ❔ | ❔ | ❔ | ❔ | ❔ |
| [A12X, A12Z](#a12x-and-a12z-t8027) | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |

"Rotated screen without an extra copy" means apps draw straight into the
panel's orientation (pre-rotation), so a landscape desktop on a portrait panel
costs no extra full-screen pass. "Direct scanout" means a fullscreen or
maximized window goes to the display without the compositor copying it.

## Each chip: what works and what is missing

Each gap lists what you notice, where the work lives, how to test it, and the
issue or pull request when there is one. "How to test" names a check that
already exists; record a result in the board's `device.toml` or, for the
features above, in a pull request to this page.

Common checks used below:

- **Desktop:** `omarchy-gpu-probe` on installed Omarchy A, and `glxinfo -B` or
  `eglinfo` for the renderer (it reads `zink Vulkan 1.2(PowerVR Apple …)`).
- **Vulkan:** `vulkaninfo --summary`; the dEQP-VK groups named in the gap.
- **Browser:** Firefox `about:support`, Compositing must read `WebRender`, not
  `WebRender (Software)`; the WebGL Aquarium sample at 500 fish; the WebGPU
  samples `helloTriangleMSAA` and `rotatingCube`.
- **Idle and sleep:** `cat /sys/bus/platform/devices/*.gpu/power/runtime_status`
  after the desktop goes idle (`suspended`), then a frame after waking from
  system sleep.
- **H.265:** VA-API through `libva-v4l2-request` on `apple-vxd`
  (`drivers/media/platform/apple/vxd`), compared bit for bit with a software
  decode.

### A7 (S5L8960X)

Works:
- The GPU renders correctly with `powervr.exp_hw_support=1`: Vulkan 1.2,
  compute 12 of 12, GLES 2 frames 8 of 8 against a CPU reference, runtime
  suspend and a correct frame after the wake, a 300 s soak under labwc with
  0 bad frames (J71, J85; [installed GPU checks](bring-up/gpu/installed-checks.md)).
- Web (Epiphany) and Chromium run on the GPU desktop of a 1 GB J71
  ([A7 GPU notes](bring-up/gpu/a7-g3.md#browsers-on-1-gb-1-dec-2026)).

| Gap | What you notice | Where the work lives | How to test | Issue / PR |
| --- | --- | --- | --- | --- |
| GPU desktop off by default | The desktop draws on the CPU unless `powervr.exp_hw_support=1` is set | powervr (`pvr_apple_s8003.c`, the A7's experimental class) and the memory the GPU desktop pins on 1 GB boards | Desktop check with and without the option; pinned memory (`Unevictable` in `/proc/meminfo`) | [#461](https://github.com/OrchardLinux/orchard/issues/461), [linux#38](https://github.com/OrchardLinux/linux/pull/38), [linux#198](https://github.com/OrchardLinux/linux/pull/198) |
| GPU clock scaling | The GPU stays in its lowest performance state; state changes failed on a J85 | powervr devfreq on the A7 | `dvfs failed` lines in the kernel log under load | [linux#38](https://github.com/OrchardLinux/linux/pull/38) ([J85](devices/j85.md)) |
| Firefox | The SoC freezes within 1 to 17 Firefox starts, on the GPU or the software desktop | not isolated yet | the browser hour in the A7 GPU notes | [A7 GPU notes](bring-up/gpu/a7-g3.md#browsers-on-1-gb-1-dec-2026) |
| Sleep, hang recovery, WebGPU, sync, MSAA, rotation, scanout | Unknown | `src/imagination/g3` and the shared PowerVR driver | the common checks above | – |

H.265: none. The A7's decoder is an H.264-generation VXD ([J72](devices/j72.md)).

### A8 (T7000)

Works:
- GPU desktop through Zink on the J96 and the N102 ([J96](devices/j96.md),
  [N102](devices/n102.md)), and on the N61 ([N61](devices/n61.md),
  [#680](https://github.com/OrchardLinux/orchard/pull/680)), where Vulkan and
  GPU buffers on the display pass too
  ([#196](https://github.com/OrchardLinux/orchard/pull/196)).
- The GPU (GL 3.2 through Zink) works after each wake on the N102, and the GPU
  returns after a wake on the J96.

| Gap | What you notice | Where the work lives | How to test | Issue / PR |
| --- | --- | --- | --- | --- |
| Firefox hardware WebRender | Unknown on main | Mesa G5P paths with the `apple_g4p` forms: fragment shader support | Aquarium on hardware WebRender; `G5P` refusal lines from Mesa | – |
| MSAA | 4x rendering unconfirmed on main | Mesa G5P image and render-pass code for `apple_g4p` | `vulkaninfo` sample counts; WebGPU `helloTriangleMSAA` | – |
| H.265 decode | Video decodes on the CPU | `apple-vxd` on the A8 | VA-API decode check | J96 and N102 data say missing |
| Idle power-down, hang recovery, WebGPU, sync, rotation, scanout | Unknown | shared PowerVR driver, `pvr_apple_s8003.c` | the common checks above | – |

### A8X (T7001)

Works:
- The GPU boots Apple's firmware and runs compute, geometry and fragment jobs
  with `powervr.exp_hw_support=1` on two J81s
  ([linux#165](https://github.com/OrchardLinux/linux/pull/165), [J81](devices/j81.md)).
- Every GPU context starts at the 61-block parameter pool, so the first
  geometry-heavy scene after boot no longer hangs: all seven glmark2 scenes
  ran without a timeout on a J81
  ([linux#298](https://github.com/OrchardLinux/linux/pull/298)). Scenes that
  need more than 61 blocks still hang
  ([#454](https://github.com/OrchardLinux/orchard/issues/454)).

| Gap | What you notice | Where the work lives | How to test | Issue / PR |
| --- | --- | --- | --- | --- |
| GPU desktop | The desktop draws on the CPU: Mesa refuses some fragment shaders on this GPU | Mesa, the paths `apple-a8x.h` selects; powervr for the option | Desktop check with `powervr.exp_hw_support=1` | [J81](devices/j81.md), [J82](devices/j82.md) |
| H.265 decode | Video decodes on the CPU | `apple-vxd` | VA-API decode check | J81 and J82 data say missing |
| Vulkan level, idle, sleep, hang recovery, browser features, sync, MSAA, rotation, scanout | Unknown | as above | the common checks above | – |

### A9 Samsung (S8000)

Works:
- GPU desktop through Zink on the N66, N69u, N71 and J71s
  ([N66](devices/n66.md), [N69u](devices/n69u.md),
  [N71](devices/n71.md) ([#341](https://github.com/OrchardLinux/orchard/pull/341)), [J71s](devices/j71s.md)).
- Vulkan 1.2, GLES 2 frames 8 of 8, runtime suspend 1.1 s after the last job,
  and a 300 s soak at 60 fps with 0 bad frames on an N66
  ([installed GPU checks](bring-up/gpu/installed-checks.md)).
- H.265 through `apple-vxd`, bit-identical to software (N66, N69u).

| Gap | What you notice | Where the work lives | How to test | Issue / PR |
| --- | --- | --- | --- | --- |
| Everything in the browser and compositor table | Unknown on this chip | Mesa `src/imagination/g5p`, powervr `pvr_apple_s8003.c`, labwc | the common checks above on an S8000 board | – |
| GPU after sleep, hang recovery | Unknown | powervr | a frame after system sleep | – |

### A9 TSMC (S8003)

Works on main:
- GPU desktop on the J71t and the N71m
  ([J71t](devices/j71t.md), [N71m](devices/n71m.md),
  [#361](https://github.com/OrchardLinux/orchard/issues/361)).
- The GPU after every wake on the J71t
  ([#168](https://github.com/OrchardLinux/orchard/pull/168)), and H.265 decode
  ([J71t](devices/j71t.md)).
- Firefox hardware WebRender and WebGL by default
  ([omarchy-a#335](https://github.com/OrchardLinux/omarchy-a/pull/335)). On the J71t with Mesa main, a fresh
  default Firefox 161 profile ran Aquarium at 500 fish at a median of 60 fps (software WebRender reads about 12).
- WebGPU in Firefox ([omarchy-a#268](https://github.com/OrchardLinux/omarchy-a/pull/268),
  [mesa#48](https://github.com/OrchardLinux/mesa/pull/48)). On the J71t with Mesa main, Firefox 161 ran the clear
  page at 52.4 fps, the `rotatingCube` sample at 52.8 fps and `helloTriangleMSAA` at 53.7 fps, with no WebGPU
  errors or driver refusals.
- 4x MSAA ([mesa#48](https://github.com/OrchardLinux/mesa/pull/48),
  [mesa#108](https://github.com/OrchardLinux/mesa/pull/108)): `framebufferColorSampleCounts` and
  `framebufferDepthSampleCounts` are 1 and 4, and `helloTriangleMSAA` runs as above.
- Vulkan timeline semaphores and sync-file fences: `vulkaninfo` on Mesa main reports `timelineSemaphore`,
  `VK_KHR_external_fence_fd` and `VK_KHR_external_semaphore_fd`. The v1 GPU stack passed dEQP-VK
  `synchronization.timeline_semaphore` (368 of 368) on the J71t.

These results are from 2026-12-08 on a J71t, with Mesa main at `ffec5dd4a1c` plus
[mesa#113](https://github.com/OrchardLinux/mesa/pull/113), which has been merged
since and is in Mesa 27.0.0.14.

| Gap | What you notice | Where the work lives | How to test | Issue / PR |
| --- | --- | --- | --- | --- |
| GPU hang under Firefox on Mesa main | One fragment-job hang (firmware fault, GPU reset, recovered; the desktop kept running) during the Aquarium run above. The Orchard combined Mesa line had no reset in the same tests that day | Mesa G5P on main vs the combined line | Aquarium at 500 fish in Firefox, several runs, watching `apple_jobs` resets | – |
| WebGPU pages that ask for `timestamp-query` | Before Mesa 27.0.0.14 the browser's GPU process crashed ("device lost") on pages that write timestamps, such as the webgpu-samples `computeBoids`. [mesa#113](https://github.com/OrchardLinux/mesa/pull/113) (merged 2026-12-08) stops the abort; not yet re-checked with `computeBoids` on a board | shared PowerVR driver query code | `computeBoids` in a WebGPU browser | [mesa#113](https://github.com/OrchardLinux/mesa/pull/113) |
| Pre-rotation and direct scanout | GL pre-rotation and direct scanout of maximized windows are missing | Mesa EGL/Wayland, ADBE, labwc and wlroots | Rotate the desktop and check for compositor copies with fullscreen and maximized windows | – |
| Hang recovery | Unknown on main | powervr `pvr_apple_s8003.c` | After a GPU timeout, check whether another context can draw a frame | – |
| Timestamp queries | No GPU timings in apps that ask for them (emulators, profilers) | the PowerVR Vulkan queue reports no timestamp bits; Apple's firmware time source is not used yet | `vulkaninfo` `timestampValidBits` | – |
| Arbitrary border colours | Textures sampled outside their edge get transparent black instead of the requested colour | Mesa G5P sampler code | dEQP-VK's `VK_EXT_custom_border_color` cases | – |
| Host image copy | `VK_EXT_host_image_copy` is not offered | shared PowerVR driver, G5P | `vulkaninfo` | – |
| GPU idle power-down | Not recorded on main for this chip | powervr runtime PM | idle check above | – |

### A9X (S8001)

| Gap | What you notice | Where the work lives | How to test | Issue / PR |
| --- | --- | --- | --- | --- |
| GPU driver | No GPU: the desktop draws on the CPU, so no GPU feature on this page works | a GPU node in `s8001.dtsi`, a chip entry in powervr, a device-info entry in Mesa | the [new chip bring-up order](bring-up/gpu/porting.md#bringing-up-another-chip) | [J98a](devices/j98a.md), [J127](devices/j127.md) data say missing |

H.265: `apple-vxd` with the board's own VXD firmware is in, not yet tested
([linux#134](https://github.com/OrchardLinux/linux/pull/134)).

### A10 (T8010)

Works:
- GPU desktop on the J171, J71b, D101 and D10 ([J171](devices/j171.md),
  [J71b](devices/j71b.md), [D101](devices/d101.md), [D10](devices/d10.md));
  on the D10 the GPU runtime-suspends at idle with no GPU errors.
- Vulkan 1.2, GLES 2 frames 8 of 8, runtime suspend 1.3 s after the last job,
  and a 300 s soak at 60 fps with 0 bad frames on a J171
  ([installed GPU checks](bring-up/gpu/installed-checks.md)).
- H.265, bit-exact against software, about 300 fps at 1080p on the J171
  ([#175](https://github.com/OrchardLinux/orchard/issues/175)).

| Gap | What you notice | Where the work lives | How to test | Issue / PR |
| --- | --- | --- | --- | --- |
| Idle power on the iPhone 7 | The GPU firmware powers up about every 4 s at idle and the desktop stutters | powervr `pvr_apple_t8010.c` (RTKit power) | idle check above on a D101 | [#454](https://github.com/OrchardLinux/orchard/issues/454), [#483](https://github.com/OrchardLinux/orchard/issues/483) |
| Browser and compositor features | GL pre-rotation is missing. Other features are unconfirmed on main | Mesa G9P (`src/imagination/g9p`, `vulkan/pvr_arch_g9p*.c`), labwc | the common checks above and a rotated fullscreen GL window | – |
| GPU after sleep, hang recovery | Unknown | powervr | a frame after system sleep | – |

### A10X (T8011)

Works:
- GPU desktop through Zink on the J120, J207 and J208, the GPU runtime-suspends at
  idle on the J120, no GPU faults
  ([linux#174](https://github.com/OrchardLinux/linux/pull/174),
  [linux#188](https://github.com/OrchardLinux/linux/pull/188),
  [mesa#58](https://github.com/OrchardLinux/mesa/pull/58); [J120](devices/j120.md), [J207](devices/j207.md),
  [J208](devices/j208.md)).
- H.265 on the J207, 28 of 28 frames bit-exact, about 530 fps at 1080p.

| Gap | What you notice | Where the work lives | How to test | Issue / PR |
| --- | --- | --- | --- | --- |
| Browser and compositor features | Unknown | Mesa G9P, labwc | the common checks above on a J120 or J207 | – |
| GPU after sleep, hang recovery | Unknown | powervr `pvr_apple_t8010.c` | a frame after system sleep | – |

### A11 (T8015)

Works:
- The GPU firmware boots and compute jobs run through the powervr interface
  with correct results, up to 4096 threads, on a D21 RAM boot
  ([linux#119](https://github.com/OrchardLinux/linux/pull/119),
  [D21](devices/d21.md)).
- Geometry and fragment jobs run too: 530 render jobs across every ring
  wraparound without a fault, on a D21 RAM boot
  ([linux#267](https://github.com/OrchardLinux/linux/pull/267)).
- Mesa 27.0.0.11 drives the GPU through asahi over the powervr uAPI
  ([mesa#83](https://github.com/OrchardLinux/mesa/pull/83)): on a D21,
  OpenGL ES 3.2 passed 5 of 5 probes (clear, smooth-shaded triangle,
  texture, blending, depth), Vulkan compute 256 of 256, and a Vulkan triangle
  drew pixel-exact, with no faults or hangs.

| Gap | What you notice | Where the work lives | How to test | Issue / PR |
| --- | --- | --- | --- | --- |
| GPU desktop | The desktop draws on the CPU: EGL comes up on the A11, but reading back the displayed buffer gives black | Mesa `src/asahi` (`agx_device_pvr.c`, KMSRO with the `simple-framebuffer` display) | desktop check (`omarchy-gpu-probe`) | [D21](devices/d21.md), [mesa#83](https://github.com/OrchardLinux/mesa/pull/83) follow-ups |
| Vulkan edge cases | Two Vulkan cases still fail: a `device_load` from a high register inside a branch, and an image-to-buffer copy after a render pass | Mesa `src/asahi` (Honeykrisp, G10P compiler) | `vk-probe --comp` and `vk-probe --gfx` from mesa#83 | [mesa#83](https://github.com/OrchardLinux/mesa/pull/83) |
| H.265 decode | Video decodes on the CPU | `apple-vxd` | VA-API decode check | D20 to D221 data say missing |

### A12 (T8020)

Works:
- The desktop on the GPU on the iPhone XR (N841): labwc on GLES 2, Qt Quick
  on asahi, 15+ minutes of YouTube with sound and no GPU error
  ([N841](devices/n841.md)).
- The desktop on the GPU on an installed iPhone XS Max (D331p), with the GPU
  firmware loaded by iBoot ([D331p](devices/d331p.md)).

| Gap | What you notice | Where the work lives | How to test | Issue / PR |
| --- | --- | --- | --- | --- |
| GPU after sleep | After a system sleep the first GPU job hung and the desktop froze until a reboot (N841); a fix is merged, not yet re-checked on a device | `drivers/gpu/drm/agx` | a frame after system sleep | [linux#117](https://github.com/OrchardLinux/linux/pull/117) |
| Other A12 boards | The iPhone XS (D321) and XS Max (D331) get the GPU firmware from iBoot too ([#689](https://github.com/OrchardLinux/orchard/issues/689)); on the D321 the firmware comes up and a render node appears, but the desktop has not been tried on either. No GPU desktop on the A12 iPads yet | GPU firmware loading per board, `t8020.dtsi` | desktop check | [D321](devices/d321.md), [D331](devices/d331.md); [D331p](devices/d331p.md) explains the iBoot-loaded firmware |
| H.265 decode | Video decodes on the CPU | the A12's decoder | VA-API decode check | N841 and D331p data say missing |
| Vulkan, browser and compositor features | Unknown | Mesa `src/asahi`, `drivers/gpu/drm/agx` | the common checks above | – |

### A12X and A12Z (T8027)

| Gap | What you notice | Where the work lives | How to test | Issue / PR |
| --- | --- | --- | --- | --- |
| Everything | Orchard does not build for these boards yet (identity data only), and `t8027.dtsi` has no GPU node | board support first, then the GPU node and the driver | – | – |

## How to help

1. Pick a ❌, 🟡 or ❔ cell on a chip you own, and find its row in that chip's
   list above: it names the code and the check.
2. Run the check on main (released packages or your own build of main) and
   note the board, the date, the package versions and the result.
3. For a board feature, put the result in `devices/BOARD/device.toml` and
   regenerate [device compatibility](compatibility.md) with
   `tools/catalog/generate matrix`. For a feature on this page, open a pull
   request that changes the cell and cites your result.
4. Fixing a gap is a pull request to the repository the row names:
   [OrchardLinux/mesa](https://github.com/OrchardLinux/mesa),
   [OrchardLinux/linux](https://github.com/OrchardLinux/linux) or
   [OrchardLinux/packages](https://github.com/OrchardLinux/packages). The
   [porting guide](bring-up/gpu/porting.md) says how much a port between the
   PowerVR backends usually costs.

A result counts only for the chip it ran on. A feature bit the driver
advertises, a package that installs, or a pass on another chip is not a
result.
