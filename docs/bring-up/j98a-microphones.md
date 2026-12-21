# J98a microphones (and cameras): bring-up notes

The 12.9-inch iPad Pro (J98a, iPad6,7; A9X/S8001) records from both built-in
microphones and streams both cameras with:

- linux `s8001-j98a-mics`: MCA1 and SPI1 in `s8001.dtsi`, the CS42L81, the
  microphone card and MCA0 as the codec's MCLK source in
  `s8001-j98a-j99a.dtsi`;
- linux `s8001-j98a-cameras`: the J128's camera wiring moved to
  `s8001-pro.dtsi`, the ISP enabled on J98a/J99a with each board's sensor-type (`0x85`,
  `0x86`);
- orchard: `isp-s8000.bin` in the J98a and J99a firmware recipes.

Everything here was checked on one J98a with installed Omarchy A
(`linux-orchard-dev-apple-16k 20261217.1703`), first as a device tree overlay,
then as the device trees above. The J99a is the same board with a modem and
is untested. Values come from the board's own Apple device tree (ADT); no
dump of it is part of this change.

## The audio path

| Part | J98a | Note |
|---|---|---|
| Mics | two DMICs on the CS42L81's DMIC1 pair | ADT `spi1/audio-codec` `dmic1a-intmic`, `dmic1b-intmic` |
| Codec control | CS42L81 on SPI1 (`0x20a084000`, IRQ 215), chip select AP GPIO 3, interrupt AP GPIO 74 | `function-spi_cs0`; driver `snd-soc-cs42l81` (written for the iPad 5) |
| Codec data | CS42L81 ASP -> MCA1 (`0x20a0a4000`, IRQ 228, `ps_mca1`) | ADT `mca1/audio-codec`, `audio-data,cs42l81` |
| Link setup | iisConfig `10 00 00 00 02 00 01 00 ...` | codec drives BCLK/LRCK, I2S, 2 x 16 bit: the iPad 5's MCA0 setup, `apple,s8000-mca` |
| Pad route | aud1 -> pin1 | `mca1 function-i2s_route` |
| SmartIO | endpoints `0x2a`/`0x2b`, FIFO `0xc0`, trigger `0x60` | `mca1 dma-channels` (TX record) -> `apple,sio-fifo` |
| **Codec MCLK** | **from MCA0** (`0x20a002000`), not MCA1 | codec `function-mclk_control` and `function-xsp_master` name `mca0/audio-codec-voice` |

On the iPad 5 the codec's data link is MCA0 and its voice link MCA1. On the
J98a it is the other way round: data on MCA1, voice on MCA0. And the codec's
MCLK pin follows the voice side.

## What went wrong, in order

Each step is a symptom, how it was narrowed down, and the fix. They are the
mistakes the next board is most likely to repeat.

1. **`asoc-simple-card: parse error`, `ASoC error (-22): at
   snd_soc_dai_set_fmt() on s8000-mca`.** The first device tree used
   `apple,s8000-mca-codec`, the iPhone 6s link (DSP_A, four slots), with an
   I2S card. `mca_set_fmt()` accepts only the variant's own format. Decode
   the board's iisConfig (byte 0 bit 0 = MCA is clock master, byte 1 = format
   flags, `0x00` I2S / `0x13` DSP_A) and pick the variant whose comment
   lists it (`sound/soc/apple/s8000-mca.c`, "The variants are ...").
2. **The card enumerates, `arecord` fails with `Input/output error`, and the
   kernel logs nothing.** The codec answered on SPI (its ID bytes read
   `42 a8 1x`), reported both ASP directions powered (`0x0011 = 00`) and
   clock provider (`0x0012 = 8c`), yet MCA1's `IRQ_STATUS` (`+0x1c`) showed
   neither `bclk-activity` (bit 7) nor `fsync-activity` (bit 9) during a
   capture. Read through `/dev/mem` (no STRICT_DEVMEM) while `arecord`
   runs. No BCLK from a codec that is told to drive it means no MCLK
   reaching it.
3. **The MCLK comes from the other MCA.** The codec's ADT
   `function-mclk_control` points at MCA0's voice node. Writing `0x58` to
   MCA0's MCLK word (`0x20a002000`: nclk/2 = 12 MHz, output on) during a
   capture made it complete with signal on both mics, also with MCA1's MCLK
   word cleared. The device tree now feeds the codec `clocks = <&mca0>` and
   makes MCA0 a pure MCLK source, `apple,s8001-mca-mclk` (MCLK word `0x58`,
   12 MHz; no DMA, DAI or bitclock). That compatible, its binding and its
   driver variant were added for this, rather than reusing the iPhone 6s's
   `apple,s8000-mca-codec`. The J127/J128's MCA0 keeps its headphone setup.

SPI1's clock (`arm-io` `clock-frequencies[0x2e]`, 61538461 Hz) comes from the
runtime ADT: `sudo cat /dev/mtd1ro` on the installed system (`grep adt
/proc/mtd`). The IPSW's copy of `clock-frequencies` is all zeros, because
iBoot fills it in.

Results: 48 kHz S16_LE stereo with signal on both channels; PipeWire offers
"Internal Microphone" as the default source; capture gain at its default
(`Capture` 128 = +32 dB) did not clip on speech.

## Cameras

The J98a's ADT `isp` names the same wiring as the J128's (cam_avdd GPIO 209,
cam0 GPIO 88, cam1 Aria `pmuL(0x208)`, shutdown GPIOs 9 and 13, extclk pads
10 and 14), sensor-type `0x85`, and no torch line. The J99a's ADT `isp`
resolves to the same wiring with sensor-type `0x86`. The 12.9-inch IPSW
(20H392) carries the same `adc-poseidon.bin.gz` as the 9.7-inch: `orchard fw
build --type peripheral j98a` makes `isp-s8000.bin` with the J128 recipe's
SHA-256. Both cameras stream NV12 at 1280x720 (`v4l2-ctl --stream-mmap`,
15 frames each, real image content).

## Notes for testing on an installed system

- **`sync` before every DFU entry.** Forcing DFU is a power cut: a theme
  change written seconds before it left every file of the current theme
  empty, and the session start then stopped at the Omarchy logo
  (`arch-ipad-first-theme` refuses an empty `colors.toml`).
- **A test device tree in its own boot entry must keep a `*-j98a.dtb` file
  name.** m1n1 lists only entries whose devicetree file ends in
  `-<board>.dtb` and restarts the device into iPadOS for any other; an entry
  pointing at `s8001-j98a-wise.dtb` left the J98a unbootable until it was
  started with `orchard run --kernel --dtb --initramfs` and the installed
  root. `s8001-wise-j98a.dtb` works.
- `boot-entries sync` copies the device tree named in
  `/etc/orchard/boot-entry` from `/usr/lib/modules/<version>/dtb/`, so a
  device tree edited only under `/boot` is replaced at the next kernel
  update.
