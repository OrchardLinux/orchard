# GPU bring-up

This guide covers the A8, A9 and A10 GPU backends. The A7 results come from
an external J71 tester and are informational. The SGX results are from the
A6 iPhone 5 (N42). Select a chip in the [GPU matrix](../gpu.md) to see which
board ran each test and which limits come from Apple's API tables, driver code
or measurements.

The last verification was on 6 December 2026. **Main** means the applicable
Orchard main branch. The reviewed public revisions are
[Mesa](https://github.com/OrchardLinux/mesa/commit/e555ce3476810bb580cb48813cd19c0381b9f575),
[Linux](https://github.com/OrchardLinux/linux/commit/451f0f574b73716312d37b30b52db4a36a7381c0)
and [packages](https://github.com/OrchardLinux/packages/commit/3edf573893c03947b4d2564f64150f5facc67ba7).
SGX also has a [public armv7 kernel](https://github.com/OrchardLinux/linux/commit/1f61f14641ee67b879d239a6300be09986e6a973).
The matrix includes device runs on integration builds. A pending citation
means the cited change is pending (not yet in Orchard main).

The reference boards are the N61 and N102 (T7000), J71t (S8003) and D101
(T8010). A working mark needs a result for the named feature on that chip.
This matters for both A9 foundries, the X variants and SGX. For example, the
J81 A8X test passed 46 of 47 ladder cases, with a depth16 failure. That result
alone does not qualify every feature measured on N61. Stock Imagination Rogue
has source coverage only. [J81 test report](https://github.com/OrchardLinux/mesa/commit/393bd1edfcd599f5cc98f51e118f9d271933c501)

## Porting a feature

- **Tier 1, shared implementation.** Exercise an existing path, select an implemented option or integrate a known change. A runtime test can be the entire port.
- **Tier 2, chip or board data.** Supply measured parameters once the existing implementation is known to have the right semantics.
- **Tier 3, implementation work.** Change the compiler, driver, shared code or firmware interface. Identify the first failing operation before assigning the work to a chip backend.

S means about a day, M a few days and L a week or more. These are engineering
estimates. Each row describes the work for the indicated backend. The original
estimates predate the final D101 run on Mesa 0.1721. On that run lazy depth,
a 256-entry RT cache and idle trim were on by default and glmark2 completed
without faults. It showed no memory or fps benefit. The A10 chip page records
those results.

The **In main** column describes the reviewed implementation across backends.
“Part” indicates narrower coverage. Browser workloads and the flip-event measurement have no upstream status.

### API support

| Feature | Target | Tier | Effort | In main | Port and verify |
| --- | --- | --- | --- | --- | --- |
| Vulkan version | Rogue (SGX n/a) | Tier 1 | S | yes | Check the advertised Vulkan 1.2 version on a stock Rogue device. SGX has a separate Gallium driver. [pvr_physical_device.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_physical_device.c#L611) |
| `VK_KHR_dynamic_rendering` | A8/A10/Rogue | Tier 1 base, Tier 3 local read | S / M | yes | Exercise base dynamic rendering. G9P separately enables local read. A port must account for attachment mapping, local dependencies and shader reads. [pvr_physical_device.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_physical_device.c#L140) |
| Timeline semaphores | A9/A8/A10/Rogue | Tier 1 | S | yes | Shared `vk_sync` implementation. Run a timeline semaphore signal/wait test on the device. [pvr_physical_device.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_physical_device.c#L193) |
| dma-buf import/export, DRM modifiers | A10/Rogue | Tier 1 linear, Tier 2–3 tiled | S / TBD | yes | Qualify linear dma-buf import/export. A non-linear modifier needs a defined memory layout understood by both producer and consumer. [pvr_physical_device.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_physical_device.c#L209) |
| External fence/semaphore fd | A8/A9/A10/Rogue/SGX | Tier 1 | S | yes | Check pvr Vulkan fence and semaphore fd round trips. SGX exposes Gallium native fence fds. [pvr_physical_device.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_physical_device.c#L142-L146) |
| `VK_KHR_global_priority` | A8/A9/A10/Rogue | Tier 1 exposure, Tier 3 Apple scheduling | M | yes | Trace the mapping from API priority to runnable work. Apple fair dispatch is separate. Kernel scheduling changes require evidence of priority ordering under contention. [pvr_physical_device.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_physical_device.c#L149) |
| Timestamp queries | A8/A9/A10/Rogue, SGX | Tier 3 pvr, Tier 1 SGX qualification | M–L | part | pvr reports zero valid timestamp bits. Establish ordered writes, an appropriate clock and result availability before exposing queries. A9 has 24 MHz job times. A10 completion stamps identify work. SGX has a fence-time implementation. [pvr_physical_device.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_physical_device.c#L1554) |
| Logic ops | A8/A9/A10/SGX/Rogue | Tier 1 existing paths, Tier 3 wider G5P coverage | S / M | part | Integrate one equivalent G5P epilogue and test its single-target, single-sample RGBA8/BGRA8 UNORM scope. Generalizing the epilogue requires code and pixel evidence. G9P, Rogue and SGX have separate paths. [pvr_arch_g9p_gfx.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_arch_g9p_gfx.c#L874) |
| MSAA sample counts / formats | A8/SGX, A10/Rogue, A9 additional formats | Tier 1 qualification, Tier 2+3 A8/SGX | S / M | part | Qualify A9’s additional 4× formats and G9P’s individual sample counts. Implement A8’s captured 4× EOT/resolve, TA and 3D state before relaxing both refusals. SGX needs its own resource allocation and resolve path. [pvr_arch_g5p.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_arch_g5p.c#L1616) |
| Float controls | A8/A9/A10/Rogue | Tier 1 G5P topic, qualification elsewhere | S / TBD | part | Check each advertised float mode. The separate G5P preserve-mode topic applies to its compiler. [pvr_physical_device.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_physical_device.c#L177) |
| Robustness2 / image robustness | A8/A9/A10/Rogue | Tier 1 null descriptor, Tier 3 missing semantics | S / M | yes | Check null descriptors separately. G9P exposes robustImageAccess and pipeline robustness. The integration change controls buffer bounds. A port must meet the specified image out-of-bounds semantics for each advertised access. [pvr_physical_device.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_physical_device.c#L420-L422) |
| Custom border colour | A8/Rogue, A9/A10 | Tier 1 existing descriptor, Tier 3 missing path | S / M | yes | Test arbitrary colours on A8/Rogue. For A9/A10, establish a native binding or implement and qualify emulation across the requested filters, types and address modes. [pvr_arch_g5p_tex.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_arch_g5p_tex.c#L246-L266) |
| Transform feedback | A8/SGX, A10/Rogue | Tier 3 A8, Tier 1 existing paths | M / S | yes | Give the A8 vertex address builder a scratch register and the witnessed carry-high sequence. Check captured bytes, counters and resume. SGX lacks this transform-feedback implementation. [g5p_usc.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/g5p/g5p_usc.c#L2354-L2372) |
| `VK_EXT_host_image_copy` | A8/A9/Rogue, A10 | Tier 3 port, Tier 1 G9P qualification | M / S | yes | G5P initializes the CPU transfer VMA list. Port host-transfer format and usage reporting, layout properties and supported addressing/copy semantics before enabling the extension. Check mapped-memory and image-layout assumptions separately on stock Rogue. [pvr_formats.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_formats.c#L422-L425) |
| GL / GLES level | Rogue, SGX ES 2.0 | Tier 1 existing GL path | S | yes | Qualify the context actually created. Native SGX exposes ES 2.0. Its missing ES 3 functionality spans multiple features. [zink_screen.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/gallium/drivers/zink/zink_screen.c#L4349-L4378) |
| WebGL (Firefox HW WebRender) | A8/SGX, A10, Rogue (unknown) | Tier 1 observation, Tier 3 if a backend defect is isolated | S / TBD | n/a | A8 presented black Aquarium output. Varying and texture problems are candidates. Identify the failing operation before assigning a patch. Qualify D101 locally. Firefox hardware WebRender requires ES 3 in the recorded N42 configuration. |
| WebGPU (Firefox wgpu) | A9, A8/A10/Rogue (unknown) | Tier 1 workload check, remainder TBD | S / TBD | n/a | Run the hardware adapter and record per-sample or per-game results. The failing workload determines whether a compiler, format, browser or other change is needed. |

### Mesa

| Feature | Target | Tier | Effort | In main | Port and verify |
| --- | --- | --- | --- | --- | --- |
| Render-pass merge (same attachments) | A8/A9/Rogue, A10 | Tier 3 port, Tier 1 G9P qualification | M | yes | Merge lifetime and barriers are in shared source. Descriptor decoding and per-draw read hazards are G9P-specific. See the proposal below. [pvr_arch_g9p_gfx.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_arch_g9p_gfx.c#L2861) |
| Clear fold | A8, A10/SGX/Rogue | Tier 1 A8, Tier 3 new paths | S / TBD | yes | Qualify A8. G9P uses render-pass merge for a related optimization. Rogue and native SGX need an equivalent clear-consumption path if clear fold is wanted. [pvr_clear_fold.h](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_clear_fold.h#L128-L137) |
| Lazy depth (ZLS) backing | A8/A10/Rogue on earlier pins, SGX | Tier 1 A8 on later builds, Tier 3 other pvr paths | S / M | part | The later integration revision enables lazy depth on A8. For other chips verify reservation, first access and teardown together. SGX allocates its batch depth backing independently. [pvr_arch_device.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_arch_device.c#L786) |
| RT dataset cache (256) | A8/A10/SGX/Rogue on earlier pins | Tier 1 A8, shared policy change for A10/Rogue | S / TBD | yes | Main and the later integration revision set the G5P count to 256, subject to a byte cap. Apply a policy only after measuring the target’s dataset sizes. SGX has a separate 12-entry set and replacement logic. [pvr_rt_dataset.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_rt_dataset.c#L193-L211) |
| RT dataset idle trim | A8/A10/SGX/Rogue on earlier pins | Tier 1 A8, shared policy change for A10/Rogue, Tier 3 SGX | S / TBD | yes | A8 already selects idle trim on main and the later integration revision. Other pvr chips share dataset code. Qualify their thresholds. SGX would need its own trim implementation. [pvr_arch_g5p.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_arch_g5p.c#L650-L656) |
| POT twiddle (single-level colour) | A10, SGX/Rogue | Tier 3 G9P layout policy, qualification elsewhere | M | yes | G9P selects linear for ordinary single-level, single-layer 2D colour. Compare a render-target-only layout choice with its upload/readback costs. SGX has a separate sampled copy and Rogue already uses twiddling for optimal layouts. [pvr_image.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_image.c#L56-L86) |
| GPU `vkCmdCopyImage2` | A8, A10/Rogue | Tier 3 A8, Tier 1 existing paths | M / S | part | A8’s meta blit refuses the explicit-LOD shader. The copy path accepts only matching UNORM formats, so sRGB rendering is a separate limitation. Check A9’s copy-only presented-rate regression independently. [pvr_arch_g5p_meta.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_arch_g5p_meta.c#L144-L162) |
| GPU `vkCmdClearColorImage` | A9/A10/Rogue | Tier 1 qualification | S | part | Isolate eligible A9 GPU clears and measure their effect before deciding the default. Record which clear path executed on each backend. [pvr_blit.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/rogue/pvr_blit.c#L1588-L1607) |
| Partial-area CLEAR (1× and 4×) | A8/A9/A10/SGX/Rogue | Tier 1 existing paths, Tier 3 missing combinations | S / TBD | part | The G5P commits address scissored 1× and 4× store/resolve. Test preserved outside pixels, attachment types and sample count on each independent implementation. [pvr_arch_g9p_gfx.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_arch_g9p_gfx.c#L2884-L2906) |
| GL pre-rotation (EGL/Kopper/st) | A8/Rogue, SGX | Tier 1 compatible GL stack, SGX integration TBD | S / TBD | no | Qualify EGL Wayland, Kopper and state tracker paths with their actual consumers. SGX Gallium does not use Zink/Kopper. Its KMS plane rotation-0 check cannot by itself rule out a client-side pre-rotated buffer. |
| Vulkan WSI pre-rotation | A8/A10/Rogue | Tier 1 | S | part | Qualify the actual Vulkan surface transform and preTransform. The local output-management fallback is used when a private Wayland connection is unavailable. |
| Vertex register-pressure eviction (#51) | A8 | Tier 1 | S | yes | The G5P vertex compiler has a conditional bank-eviction retry. Qualify an A8 pressure case and record whether that retry ran. [pco_g5p_general.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/g5p/pco_g5p_general.c#L268-L270) |
| `emit_dyn_ubo` register fix | A8 | Tier 3 | M | yes | Allocate non-overlapping scratch in the graphics compiler and implement the witnessed A8 carry-high address sequence. [pco_g5p_general.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/g5p/pco_g5p_general.c#L4692) |
| Hot-path `getenv` caching | A8/A9/A10/Rogue, SGX | Tier 1 pvr integration, SGX code change | S | no | Integrate the pvr cache change. SGX’s debug accessor reads its environment separately and needs its own initialization/lookup change. [sgx_device.h](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/gallium/drivers/sgx/sgx_device.h#L126) |
| Skip refused work (no device loss) | A8 | Tier 1 | S | yes | Verify a named refusal skips only the affected work and subsequent valid draws render on the same device. The setting depends on strict mode and drirc. [pvr_physical_device.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_physical_device.c#L1486-L1491) |
| Device survives GPU restart (Mesa) | A8/A9/A10/SGX/Rogue | Tier 1 existing paths, further work depends on result | S / TBD | part | Exercise the existing lost-job handling and record a subsequent render by the same client. SGX checks a timeout counter, independently of pvr’s fence-status handling. [sgx_frame.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/gallium/drivers/sgx/sgx_frame.c#L1996-L2006) |
| Idle import mapping expiry | A8/A10/Rogue | Tier 1 | S | yes | Verify old imported mappings expire on a subsequent job submission, accounting for still-referenced buffers. [pvr_drm.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/winsys/powervr/pvr_drm.c#L113-L116) |

### Kernel and firmware

| Feature | Target | Tier | Effort | In main | Port and verify |
| --- | --- | --- | --- | --- | --- |
| Multiple PM scenes per VM | A8/A10 | Tier 3 | M–L | part | A8 uses one scene record. Apple rotates S records. A port also has to track per-scene lifetime and dependencies. A10 currently rewrites one PM slot. Independent slots would still need verified TA/3D ordering. |
| Uncached firmware records | A8, A10 (unknown) | Tier 1 A8 measurement, A10 TBD | S / TBD | yes | A8 selects root channels. Measure the affected records. Determine RTKit window/heap cacheability separately. Interrupt-driven completion is a different optimization. |
| Cross-VM fair dispatch | A8, A10 | Tier 1 A8 qualification, Tier 3 A10 | S / M | no | Exercise A8’s opt-in joint path under contention. On A10 preserve the geometry-to-fragment completion dependency until firmware ordering or a host-side alternative is verified. [pvr_apple_s8003.c](https://github.com/OrchardLinux/linux/blob/451f0f574b73716312d37b30b52db4a36a7381c0/drivers/gpu/drm/imagination/pvr_apple_s8003.c#L6894) |
| Fair-dispatch watchdog | A8, A10 | Tier 1 with fair gate, otherwise prerequisite work | S / TBD | no | Shared watchdog acts on a pending fair-dispatch wait, with a nonzero hold timeout. Joint capability alone does not create that wait. |
| Devfreq hold | A8/SGX, A9/A10 | Tier 1 existing hold, Tier 2–3 A8, Tier 3 SGX | S–M | no | A8 has recorded 365/450/500 MHz states. Verify the OPP levels, actual state transition and firmware policy for T7000 before enabling the shared window. SGX requires its own frequency-control path. [pvr_apple.c](https://github.com/OrchardLinux/linux/blob/451f0f574b73716312d37b30b52db4a36a7381c0/drivers/gpu/drm/imagination/pvr_apple.c#L174-L193) |
| GPU overclock (boost OPP) | A8/A10/SGX, A9 | Tier 2 only for compatible hardware, otherwise Tier 3 or TBD | TBD | no | On the board-data revision the j71t GPU boost uses board parameters with A9-specific register programming. Establish the target’s clock, voltage and control interface before treating this as a table port. SGX has a separate platform driver. |
| CPU overclock (boost OPP) | A8/A10/SGX | Tier 2 only for compatible hardware, otherwise Tier 3 or TBD | TBD | no | On the board-data revision the j71t CPU boost uses board parameters with A9-specific register programming. Establish the target’s clock, voltage and control interface before treating this as a table port. SGX has a separate platform driver. |
| Undervolt (CPU & GPU offsets) | A8/A10/SGX | Tier 2 only for compatible hardware, otherwise Tier 3 or TBD | TBD | no | On the board-data revision the j71t CPU/GPU undervolt uses board parameters with A9-specific register programming. Establish the target’s clock, voltage and control interface before treating this as a table port. SGX has a separate platform driver. |
| GPU loss recovery | A8/A10/SGX/Rogue | Tier 1 known recovery, unresolved hangs TBD | S / TBD | part | Check reset, fences, VM state and a fresh render on each backend. The recorded A8 TA hang is a separate failure to diagnose. The existence of a callback does not establish whole-SoC recovery. [pvr_apple.c](https://github.com/OrchardLinux/linux/blob/451f0f574b73716312d37b30b52db4a36a7381c0/drivers/gpu/drm/imagination/pvr_apple.c#L2331) |
| GPU suspend/resume | A8/A9/A10/Rogue, SGX (unknown) | Tier 1 qualification, SGX TBD | S / TBD | yes | Exercise system sleep and runtime PM separately. Stock Rogue shares runtime entry points but the system-sleep wrapper handles Apple specially. Establish the SGX suspend contract before assigning a port. [pvr_drv.c](https://github.com/OrchardLinux/linux/blob/451f0f574b73716312d37b30b52db4a36a7381c0/drivers/gpu/drm/imagination/pvr_drv.c#L1652-L1675) |
| Scanout / DART import | A10 | Tier 1 subject to board DT | S | part | D101’s display pipe has an S8000-compatible fallback. Verify active DART import and a presented client buffer. [t8010.dtsi](https://github.com/OrchardLinux/linux/blob/451f0f574b73716312d37b30b52db4a36a7381c0/arch/arm64/boot/dts/apple/t8010.dtsi#L806) |
| Kernel BO eviction / restore | A8/A10/SGX, Rogue | Tier 1 T7000 integration, Tier 3 or TBD elsewhere | S / M–L | yes | Main wires t7000_vm_evictable on T7000. T7001 lacks that hook. Qualify eviction and restoration under load. A10 needs a safe idle/invalidate protocol. SGX pins shmem and needs its own reclaim design. [pvr_apple_s8003.c](https://github.com/OrchardLinux/linux/blob/451f0f574b73716312d37b30b52db4a36a7381c0/drivers/gpu/drm/imagination/pvr_apple_s8003.c#L2933) |
| Range-backed BOs | A8/A10/Rogue, SGX | Tier 1 pvr, Tier 3 SGX | S / M | no | Qualify range backing independently of eviction on the pvr chips. SGX buffer management is separate. |
| Empty-tile `ISP_CTL` skip | A8/A9/A10/Rogue | Tier 1 existing paths, Tier 3 missing controls | S / TBD | part | Identify the source of ISP_CTL for each path. On T7000 qualify empty-tile preservation, loads and stores before changing the userspace word. G9P passes its own ISP state. [pvr_arch_g5p.c](https://github.com/OrchardLinux/mesa/blob/e555ce3476810bb580cb48813cd19c0381b9f575/src/imagination/vulkan/pvr_arch_g5p.c#L1943-L1951) |
| ADBE pushed-plane counter (`frames`) | A8/A9/A10 | Tier 1 | S | no | Count successful ADBE kicks for dirty plane updates. A repeat framebuffer may also be submitted. Measure the delta over the same workload interval. It is distinct from a vblank count. |

### Compositor and session

| Feature | Target | Tier | Effort | In main | Port and verify |
| --- | --- | --- | --- | --- | --- |
| Direct scanout (wlroots/labwc) | A8/A10/Rogue | Tier 1 with eligible client, compositor and KMS | S | part | Record fullscreen direct scanout with the platform’s KMS or compositor evidence. The ADBE diagnostic is `imported=yes`. |
| labwc `latchReadyBuffers` | A8/A10/SGX/Rogue | Tier 1 | S | no | The recipe declares aarch64 and armv7h. Verify fence export, poll readiness and latching on an eligible client buffer. |
| labwc `maximizedScanout` | A8/A10/SGX/Rogue | Tier 1 | S | no | Check a borderless maximized surface that satisfies the output’s scanout constraints. Use platform-specific evidence. |
| Landscape pre-rotated scanout path | A8/A10/Rogue, SGX | Tier 1 compatible path, SGX TBD | S / TBD | no | Record client pre-rotation, compositor acceptance and direct scanout separately. The N42 plane helper accepts rotation 0. That leaves open whether a correctly oriented SGX client buffer can take it. |
| DRM flip-event rate | A8/A10/SGX/Rogue | Tier 1 where events are delivered | S | n/a | Count delivered flip events per CRTC and confirm which output, commits and trace interval they represent. |

## Where shared code can help

| Change | Share | Keep chip-specific | Effort |
| --- | --- | --- | --- |
| Render-pass merge | Track the open attachments, splits and barrier replay. Split on unknown resources. | G9P decodes VS/FS sampler descriptors to detect reads. A8/A9 need their own descriptor interpretation and storage-image hazard checks. | M |
| Dataset cache, trim and lazy ZLS | Move policy and paired setup/teardown into shared device creation/destruction. Handle failure of first-use backing and unwind it. | Layout, byte budgets, first use and external memory rules. G4P already has a distinct byte cap. | M |
| Host image copy | Reuse eligible CPU transfers through the VMA list. Check the addressed mip/layer, strides, format/aspect and errors. | Advertised layouts and usages. G9P rejects 3D host transfers. G5P lazy depth has its own eligibility rules. | M |
| GPU copy and clear | Share only eligibility checks the operations have in common. Preserve command order and fallbacks. | G5P meta draws check command-buffer level, active visibility queries and image shape. Explicit LOD concerns the blit/copy shader. G9P and Rogue have their own implementations. | S–M |
| PM scenes, device info and RTKit | Describe scene depth and ordering independently, record measured device parameters, and share RTKit setup for matching protocols. | Firmware record writers, heap layouts, MMU and cache programming. A10/A11 layouts and boot conditions differ. Board tuning belongs with the board descriptor. | M |

## Gaps in priority order

1. Integrate the remaining A9 Mesa changes. These include lazy depth, partial clears, extra 4× formats, logic ops, GL rotation, WSI proxy detection, environment caching, restart handling, GPU copy/clear switches and the query-pool fix.
2. Integrate the remaining A9 kernel changes. These include fair dispatch and its watchdog, devfreq hold, range backing, depth four, CPU/GPU boost and undervolt, empty-tile selection, local DART policy and the ADBE counter. Main has two scenes and optional DART import.
3. Extend G9P dynamic-render merging to other pvr render paths. One merged pair saves a store and a load.
4. Add multisampling beyond 1× on A8, A7 and native SGX. A9 has a measured 4× RGBA8 path.
5. Extend on-demand depth backing where memory is tight. A9 has a measured saving and SGX allocates depth independently. The RT cache and its idle trim have distinct eligibility and costs.
6. Establish usable pvr timestamp queries. SGX GL queries use fence times. Apple Vulkan needs an ordered firmware time source.
7. Port the single-target G5P logic-op epilogue to main and check A8 pixels. G3 uses the Rogue graphics compiler.
8. Isolate eligible A9 GPU clears and measure their effect before enabling them by default.
9. Port G9P host image copy to G5P, including its format, layout and usage rules.
10. Isolate the operation that leaves the N102 Firefox Aquarium black. N42's Firefox hardware renderer requires GLES 3.
11. Cache SGX debug environment reads in its hot path. The other backends share the pvr lookup path.

## Bringing up another chip

### 1. Identify the hardware

Record the board, firmware build, kernel and Mesa revisions. Start with the
board's Apple Device Tree (ADT). Identify GPU, power manager, display and
DART nodes, register windows, interrupts, clocks and operating points.
Use that board's live properties for missing calibration or performance data.

Identify the accelerator kext, firmware carrier and GPU userspace binaries
for the same iOS build. Confirm the kernelcache identity before comparing
functions. T7000 and S8003 load META LDR images with different memory
segments. T8010 boots an IOP through an ASC mailbox and RTKit. Check the
compiler target or captured Metal programs stage by stage. A8 G4P, A9 G5P
and A10 G9P have closely related names but differ in address generation,
dispatch records and end-of-tile state.

### 2. Boot firmware, then submit work

1. **Power and binding.** Add the SoC GPU resources and compatible, select the device match data and check the BVNC policy. T7000 uses five AIC interrupts and distinct power-manager and bridge windows. T8010 has a mailbox and an OPP table. Check clocks, reset, Fender power state and chip ID against Apple's `readChipInfo` before using the GPU. T7000's DVFS table is at PMGR `0x20e01c000`. The experimental hardware-support option can bypass the initial BVNC check during bring-up.
2. **Firmware alive.** Verify the loader regions, object and ring layouts, cache setup, MMU programming and interrupts. For T8010 check the RTKit window, GPU/IOP mappings and init data against its firmware. Compare `allocateSharedRingGroups`, `configureMMUForBoot`, `populateInitSequence`, `appendSegmentMMU` and `prepareBoot`. Confirm a firmware-alive event before submitting jobs.
3. **First compute store.** Check the target's GPU page size and PTE encoding independently of IOP mappings. T7000 uses 4 KiB and eight context slots. S8003 uses 16 KiB and 256 slots. Compare the firmware-reserved and user heaps, record fields, stream and one live compute submission. Verify completion and faults. Enable VM eviction only when idle and invalidate ordering are established.
4. **Geometry and fragment.** Read the Apple work-record writer, target-memory sizing and one captured triangle. The A9 and A8 `buildFirmwareWork` routines are at `0xfffffff006c7a06c` and `0xfffffff00844aeb0` on the reviewed builds. Compare PM list sizes for a 128 KiB block (T7000 uses 0x84 bytes, S8003 uses 0x24). T8010 has distinct geometry and fragment writers. T7000 and S8003 use a submit callback. Verify scene lifetime and TA/3D dependencies before permitting overlap across VMs. Test reset, completion of later jobs and watchdog fallback on the target.

### 3. Bring up Mesa and the shader compiler

Map the measured BVNC to device info. Record cluster count, tile dimensions,
dispatch budgets, supported formats and the basis for quirks. Label inherited
estimates. Create a DRM context and submit through the PowerVR winsys before
exposing API features. The Apple API texture-size limit and the driver's
advertised maximum are distinct. A9, for example, has a 16,384 Metal limit
and an 8,192 driver cap. Its driver also caps workgroup invocations at 256,
below the 512-thread hardware maximum.

Follow command-buffer state through dataset, image and transfer setup. Match
PDS DOUT fields, format keys, swizzles and pixel-event units to the board.
A8/A9 compute dispatch uses seven words, A10 uses eight. T7000 splits PBE
words between the 3D record and four EOT dwords. S8003 uses seven EOT dwords
and T8010 has its own target encoder. Inspect image, PBE and sampler state,
ZLS control, multisample and multiple-target deltas in Apple passes.

Compare compiled scalar stores, arithmetic, dynamic addresses, interpolation,
sampling and end-of-tile writes. Reuse an emitter when its register convention
and dispatch ABI match. G9P's A9 compute mode is one example. A8 graphics
needs scratch for a 32-bit carry sequence. Desktop compilation and DRM-shim
checks can isolate encoding errors. Qualify execution on the target.

- Read back a known compute store. Add lane/workgroup IDs at supported group sizes, then shared memory and barriers or a copy.
- Check clear and flat-triangle pixels. Add texture, depth/stencil, multiple targets and blending one at a time. Exercise offscreen Zink and query the created GLES context.
- Exercise a named refusal and then a valid draw in the same process. Record which command failed and whether the client and device recovered.

### 4. Present a frame

Start with a visible hardware-rendered client. Identify the active display
pipe, DART stream, boot framebuffer, orientation, current address translation
and required alignment. T8010's display pipe has an S8000-compatible
fallback. Compare register semantics and handover before reusing a backend.

Test Vulkan Wayland WSI, EGL/Kopper pre-rotation and compositor scanout
individually. On an eligible fullscreen or maximized surface, record which
client buffer reached the active plane, its orientation, compositor activity
and faults. Test runtime PM, clock transitions and a post-reset draw
independently. The [installed GPU checks](gpu/installed-checks.md) give an
example of how to retain a board result.

### 5. Record what worked

Update the matching chip TOML and regenerate the matrix. For performance
claims record the workload, frame count, interval, GPU ms/frame, GPU busy
percentage and fps. Identify Firefox hardware WebRender for browser work.
Use verified engine timestamps for GPU time and explain overlapping engines.
DRM flip events measure presentation, ADBE counts successful dirty-plane
kicks, and host pending-fence time includes waits. Say when a metric was
unavailable.

## Where the next generation differs

A11 (T8015, G10P) is outside the feature matrix. The reviewed kernel has a
compute-only backend. The legacy revision registers read zero, so the driver
assigns BVNC 14.10.6.2 to CORE_ID 0x7e1. Its physical cluster count remains
open. The RTKit v12 interface has a 1 MiB window, a new init page and a
different heap address from A10. The G10P MMU and cache-control registers
also moved. Geometry/fragment kernel submission and a G10P Mesa graphics
compiler were absent on the reviewed revisions. Apple4 exposes up to 1,024
threads and 32 KiB per threadgroup, tile shaders, imageblocks and cube arrays.
[G10P kernel](https://github.com/OrchardLinux/linux/blob/451f0f574b73716312d37b30b52db4a36a7381c0/drivers/gpu/drm/imagination/pvr_apple_t8015.c#L12-L95)
· [Apple Metal family tables](https://developer.apple.com/metal/Metal-Feature-Set-Tables.pdf)

## Questions still open

- A7's 1× Mesa clamp is a driver gap. Apple1 supports colour MSAA. The G3 feature table also inherits the G5P ASTC LDR bit although Apple's tables first list ASTC LDR on Apple2. The external dual-source draw left the destination unchanged.
- Verify eight distinct covered samples and hardware resolve per chip and format. The recorded A10 GLES 8× cases used a software fallback. Locate an actual colour palette before claiming arbitrary native A9/A10 sampler borders.
- Establish fixed-point packed D24/S8 by reading back depth and stencil independently. D32F_S8 backing can satisfy the GL format. An A10 X8_D24 attempt crashed firmware. F24 has different semantics.
- A9 passed 124 varying components and failed at 128. Including position gives records of 128 and 132 dwords. Adding point size to the passing case would test the inferred ceiling at 129 dwords.
- Identify a timestamp write ordered at a Vulkan command stage. A9's 24 MHz job clock and A10 completion stamps establish different properties.
- SGX543 compute, SSBO, MRT, 3D/array sampling and more than eight varyings need hardware evidence. The exposed GLES2 limits alone cannot establish what the silicon can do.
- Verify inherited common-store depths, USC slots, UVS entries, VDM CAM and raster pipes per chip. On A9 the Apple core-configuration routine gives unit counts but leaves some depths open.

## How this was verified

The feature matrix was written once and checked independently twice.
The hardware limits, porting tiers and bring-up steps had a further independent check.
Every ✅ requires a device, date, revision or package, and a feature-specific observation.
For example, a context string establishes the API version, while a correct resolve needs pixel readback.
A package install, an advertised feature bit, a host test or a run on another chip cannot establish a pass.
Keep the feature IDs and display order in [the vocabulary](../../gpu-features.toml) stable.
Edit the chip's feature comment with the scope and result, and pair each proven limit with its evidence.
Recheck public source pins when main or the tested build changes.
Run `tools/catalog/generate matrix`, then `tools/catalog/generate matrix --check`, and commit the generated pages.
