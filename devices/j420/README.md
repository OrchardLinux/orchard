# iPad Pro 4 (12.9-inch, Wi-Fi), J420

Hardware identity is in [`device.toml`](device.toml). Orchard builds for the
J420 from Paul Praschl's A12Z work, which runs on his iPad Pro 11-inch
(J417); nothing has run on a J420 yet. What is ready, where it comes from
and what to check on a first boot: [A12Z bring-up](../../docs/bring-up/a12z.md).
This file keeps the public device-tree inventory made before that work.

## Public device-tree evidence

Apple's public iPadOS 18.6.2 (22G100) restore image is already referenced
by [`boot.json`](boot.json). Only the public member
`Firmware/all_flash/DeviceTree.j420ap.im4p` is needed for this inventory;
its SHA-256 is
`207d1b3a82a93055145ff28c90ffcb7910cd48b151e385fc7bdf3b78f8d1db8b`.
The IM4P payload is LZFSE-compressed, not encrypted, and decompresses to a
210,776-byte Apple device tree. The raw artifact is not committed here.

One reproduction path with blacktop/ipsw v3.1.749 is:

```sh
ipsw extract --remote \
  --pattern '^Firmware/all_flash/DeviceTree[.]j420ap[.]im4p$' \
  --output j420-extract '<IPSW URL from boot.json>'
ipsw img4 im4p extract \
  --output DeviceTree.j420ap.bin \
  j420-extract/22G100__*/Firmware/all_flash/DeviceTree.j420ap.im4p
```

The table below uses these meanings:

- **Confirmed**: the node or compatible is present in the public device
  tree. This confirms hardware identity only, not Linux driver support.
- **Inferred**: reuse of an existing T8020 or Apple driver/binding looks
  plausible from the compatible or subsystem family, but register layout,
  power sequencing and integration still need T8027 evidence.
- **Unknown**: the public evidence is insufficient to describe or enable
  the hardware safely.

| Area | Public evidence | Assessment | Bring-up consequence |
| --- | --- | --- | --- |
| CPU topology | Four `apple,tempest` nodes and four `apple,vortex` nodes | Confirmed | T8027 needs an eight-core 4+4 CPU description; do not copy the smaller T8020 phone topology. |
| SoC identity | `arm-io,t8027`, `pmgr1,t8027`, `mcc,t8027` | Confirmed | J420 is a T8027 SoC bring-up, not an N841 board derivative. |
| Interrupt and bus infrastructure | `aic,1`, plus T8020-style GPIO/I2C/SPI/UART compatibles | Inferred | Existing Apple infrastructure is the reference, but instance layout and power dependencies need T8027 data. |
| DART/SART | Multiple `dart,t8020` instances and `sart,coastguard` | Inferred | The driver family may be reusable; instance addresses, streams, power domains and mappings are not interchangeable. |
| PCIe | `apcie,t8027` | Confirmed identity, implementation Unknown | Needs T8027-specific validation before storage or Wi-Fi probing. |
| Internal storage | ANS is present through an `iop,ascwrap-v2` wrapper | Confirmed wrapper only, implementation Unknown | No storage writes until read-only probing and the NVMe/ANS path are reviewed. |
| USB device/host path | `usb3-phy,t8027`, `atc-phy,t8027`, `usb-drd,t8027` | Confirmed identity, implementation Unknown | USB serial/networking is an early goal, but T8027 PHY/control differences must be described first. |
| Wi-Fi | `wlan-pcie,bcm4378` behind PCIe, `module-instance` `mushua` | Confirmed hardware identity | Firmware recipe from iPadOS 17.7 (`firmware.json`). |
| Bluetooth | `bluetooth,n88` | Confirmed hardware identity | Transport, firmware patchram and power sequencing are open. |
| Touch | `/arm-io/spi3/multi-touch` with `hid-transport,spi` | Confirmed transport | Power/reset/regulator sequencing is Unknown and must not be copied from a phone board. |
| Internal display | `displayport,t8027`, `disp0,t8027`, `parade,DP825` LCD bridge | Confirmed hardware identity | This is not the phone-style N841 DSI arrangement; the display pipeline is Unknown. |
| USB-C and charging | `usbc,cd3217` and `orion,bellatrix` | Confirmed hardware identity | Charging and power-control writes are unsafe until the Bellatrix/CD3217 path is reviewed. |
| Audio | T8027 MCA/ALC blocks and CS35L91/CS37L90 audio parts | Confirmed hardware identity | Later peripheral work, after core boot and power management. |
| GPU | `gpu,t8027` | Confirmed hardware presence | No acceleration claim; initial bring-up should use a simple framebuffer if one is safely available. |

Coordination: issue #328.
