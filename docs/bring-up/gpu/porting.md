# Porting GPU work between the Apple backends

Orchard runs the GPUs of the A5 to the A11 with one Mesa fork and one kernel
fork, through a backend per GPU generation. A feature that works on one chip
often needs little to reach the next one. This page says where each backend
lives, how to tell how much a port costs, and in what order to bring up a
new chip. What already works on each chip, and each chip's open gaps, are in
[GPU features by chip](../../gpu-features.md).

## Which code drives which GPU

| Chip | GPU | Mesa ([OrchardLinux/mesa](https://github.com/OrchardLinux/mesa)) | Kernel ([OrchardLinux/linux](https://github.com/OrchardLinux/linux)) |
| --- | --- | --- | --- |
| A5, A6 | SGX543 | Gallium driver [`src/gallium/drivers/sgx`](https://github.com/OrchardLinux/mesa/tree/main/src/gallium/drivers/sgx) | [`apple-sgx`](https://github.com/OrchardLinux/linux/tree/armv7/drivers/gpu/drm/apple-sgx) on the `armv7` branch |
| A7 | G3 | A8's job, stream, PDS and memory paths; Rogue shader ISA through upstream pco ([`src/imagination/g3`](https://github.com/OrchardLinux/mesa/tree/main/src/imagination/g3)) | powervr, [`pvr_apple_s8003.c`](https://github.com/OrchardLinux/linux/blob/main/drivers/gpu/drm/imagination/pvr_apple_s8003.c) |
| A8, A8X | G4P | the A9's paths; the `apple_g4p` feature bit marks where the A8 differs | powervr, `pvr_apple_s8003.c` |
| A9 | G5P | [`src/imagination/g5p`](https://github.com/OrchardLinux/mesa/tree/main/src/imagination/g5p) and `vulkan/pvr_arch_g5p_*.c`; compute through the G9P compiler in its A9 mode | powervr, `pvr_apple_s8003.c` |
| A10, A10X | G9P | [`src/imagination/g9p`](https://github.com/OrchardLinux/mesa/tree/main/src/imagination/g9p) and `vulkan/pvr_arch_g9p*.c` | powervr, [`pvr_apple_t8010.c`](https://github.com/OrchardLinux/linux/blob/main/drivers/gpu/drm/imagination/pvr_apple_t8010.c) |
| A11 | G10P | none yet | powervr, [`pvr_apple_t8015.c`](https://github.com/OrchardLinux/linux/blob/main/drivers/gpu/drm/imagination/pvr_apple_t8015.c): compute only |

The Rogue-based generations (A7 to A11) share the upstream PowerVR Vulkan
driver. Each chip has a device-info entry
([`common/device_info/apple-*.h`](https://github.com/OrchardLinux/mesa/tree/main/src/imagination/common/device_info))
that sets its feature bits: `apple_g9p` on the A10; `apple_g5p` on the A9;
`apple_g5p` and `apple_g4p` on the A8; all three G5P bits plus `apple_g3` on
the A7. Shared code reaches a backend through
`PVR_HAS_FEATURE(dev_info, …)` and the hooks in `vulkan/pvr_g5p_*hooks.h`.
The [G5P](https://github.com/OrchardLinux/mesa/blob/main/src/imagination/g5p/README.md)
and [G9P](https://github.com/OrchardLinux/mesa/blob/main/src/imagination/g9p/README.md)
READMEs explain the split in more detail.

In the kernel, [`pvr_apple.c`](https://github.com/OrchardLinux/linux/blob/main/drivers/gpu/drm/imagination/pvr_apple.c)
holds what every chip's firmware shares: the 256-entry work ring per engine,
completion by stamp, the event ring and power through Fender. A chip supplies
a `struct pvr_apple_chip`
([`pvr_apple_chip.h`](https://github.com/OrchardLinux/linux/blob/main/drivers/gpu/drm/imagination/pvr_apple_chip.h)):
how its firmware is booted and rung, the layout of the memory it shares with
the host, and its job writers. On the A7 to A9 the firmware is a META LDR
image that runs on the GPU core itself. On the A10 and A11 it runs on a
coprocessor and speaks RTKit through a mailbox.

## How much a port costs

Before you start, decide which of three kinds of work the port is:

- **Shared code that already exists.** The target takes the same path as the
  chip where the feature works, or the feature is a switch on an
  implementation that is already there. A test on the device can be the
  whole port.
- **Chip or board data.** The implementation is right for the target, and it
  needs only the target's own values: device-info fields, an OPP table,
  device-tree nodes, layout constants. Measure or read them (ADT, Apple's
  driver), never copy them from a sibling chip.
- **New code.** The compiler, a job or record writer, the firmware interface
  or a shared helper has to change. Find the first operation that fails on
  the target before you decide which backend the work belongs in.

One feature often has its own code in each backend.
The A8 and A9 share Mesa paths, so a G5P change usually reaches the A8 with a
test, plus a check of the `apple_g4p` branches it touches. G9P has its own
compiler and render-pass code, and SGX is a separate Gallium driver: a change
there is a port, not a switch. When two backends would carry the same logic,
move the part that doesn't depend on the chip into the shared code. Keep
descriptor decoding, record layouts, memory budgets and register programming
in the backend.

## Bringing up another chip

1. **Identify the hardware.** Start from the board's Apple Device Tree:
   the GPU, power manager, display and DART nodes, register windows,
   interrupts, clocks and operating points. Take the AGX kext, the firmware
   and the GPU userspace from one iOS build, and check the kernelcache
   before comparing functions with it.
2. **Bind and power the GPU.** Add the GPU node to the chip's shared `.dtsi`,
   and add a compatible and its `pvr_apple_chip` to the driver. Check the
   chip ID and power state before touching anything else. During bring-up
   `powervr.exp_hw_support=1` lets an unlisted core probe.
3. **Firmware alive.** Load the firmware, set up its memory, MMU and
   interrupts, and wait for its first event before you submit a job.
4. **First compute job.** Use the firmware's page size and context layout,
   submit one compute job, and check that it completes and that a known
   store reads back.
5. **Geometry and fragment.** Write the geometry and fragment records the way
   Apple's driver writes them, and render one triangle. Then test hang
   recovery and that later jobs still complete.
6. **Mesa.** Add a device-info entry for the measured BVNC. Write down where
   each value comes from, and mark inherited values as estimates. Then bring
   up one stage at a time: a compute store, a clear, a flat triangle, then
   textures, depth and stencil, multiple targets and blending.
7. **Present a frame.** Show a hardware-rendered client on the display, then
   test the compositor's direct scanout, runtime PM and a draw after a GPU
   reset, each on its own.
8. **Record what worked.** Put each observed result in the board's
   `devices/BOARD/device.toml` and the chip's `chips/*.toml`, and regenerate
   the matrix (`tools/catalog/generate matrix`). A feature is `working` only
   when it was seen working on that board. A package that installs, a
   feature bit the driver advertises, or a pass on another chip doesn't
   count. The [installed GPU checks](installed-checks.md) show how one board
   result was recorded.
