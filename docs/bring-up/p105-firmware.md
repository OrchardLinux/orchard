# P105 firmware

## What the recipe makes

`devices/p105/firmware.json` (iOS 8.4.1, 12H321) has five outputs:

| Output | Reads | Fingerprint |
|---|---|---|
| `P105.mtprops` | root image | Cascadia's, matched |
| `brcm/brcmfmac4334.bin` | root image | new (placeholder address), measured |
| `brcm/BCM4334B0.hcd` | root image (`BlueTool`) | Cascadia's, matched |
| `apple/sgx543.fw` | IMG3 kernelcache | Cascadia's, matched |
| `apple/sgx543-p105/gl-event.pds` | root image (`dyld_shared_cache_armv7`) | measured (`a1b855d4…`, 2026-12-15) |

Every output reads an encrypted image, so none can be made before the
launcher has written the keys ([key file](../firmware-recipes.md#legacy-image-keys)).
Touch calibration (`mtcal.bin`) is per unit and travels through
`orchard mixin`.

## Verification (2026-11-07)

One extraction of the first four outputs by byte range from Apple's server, with
a stand-in key file in the launcher's place (filled from Project Cascadia's
published keys, kept only on the host):

- touch, Bluetooth and GPU firmware matched Cascadia's fingerprints;
- the Wi-Fi firmware made with Cascadia's old address reproduced
  Cascadia's fingerprint exactly, so the step is right; with the placeholder
  `02:00:00:00:00:00` it is the pinned `f1fb3a66…`;
- traffic: 35.8 MB of the 1.5 GB IPSW, in 384 s (one cold run, no cache).

That run found one step bug: Apple's `borg.trx` header length counts 4,012
bytes past firmware and NVRAM slot; the step now takes `offsets[0]` bytes of
firmware, as Cascadia does.

The reader handles the IPSW's compressed ZIP prefix followed by stored
DEFLATE blocks, encrcdsa v2, UDIF, HFS+ and IMG3 (AES, LZSS), with no new
dependency. Code adapted from rzxvx's Project Cascadia is credited in the
modules and `NOTICE`. Generated fixtures cover each layer; no keys or Apple
files are in the repository.

## Wi-Fi address

The Wi-Fi firmware carries the placeholder `02:00:00:00:00:00`. The platform
layer's udev rule replaces it at boot, before the interface comes up, with a
stable locally administered address derived from the device tree's
`serial-number` (`system/defaults/usr/lib/orchard/wifi-address`). That is a
userspace step because Linux 6.12's brcmfmac reads no address from the
device tree for this USB-attached chip.

The boot stage these notes were taken with, Cascadia's loader (since
removed), passed no serial number: it handed over Orchard's static DTB, so
P105 got a random address on every boot. Whether m1n1's 32-bit build sets
`/serial-number` on the P105, as m1n1 does on 64-bit boards, has not been
checked on hardware.

## Bluetooth address

The device tree's `local-bd-address` is a zero placeholder, reached through
the `bluetooth0` alias, for the boot stage to fill with the unit's own
address as m1n1 does on 64-bit boards. Cascadia's loader (since removed) did
not fill it: the ADT's address is iBoot's to fill from syscfg and reads zero before
then. Until the boot stage supplies it, hci_bcm keeps the BCM4334's default
address (Apple's patchram reports `43:34:43:34:1F:AC`) instead of leaving
the controller unconfigured. Both changes are in
`kernel/patches/armv7/bluetooth`: 0001 the driver, 0002 the device tree.
Untested on hardware.
