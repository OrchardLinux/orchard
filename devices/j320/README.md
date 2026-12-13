# iPad Pro (12.9-inch, 3rd generation, Wi-Fi)

This inventory covers [J320 (`iPad8,5`)](device.toml) and
[J320X (`iPad8,6`, 1 TB)](../j320x/device.toml). Both use the A12X
(`T8027`). The [compatibility matrix](../../docs/compatibility.md#boards)
lists J320 as `supported` and J320X as `known`. Initial RAM boot is
hardware-verified on J320; J320X and remaining peripheral drivers are
pending.

## First boot (2026-12-13, n0mahd)

RAM-booted `hardware-check` (`7.3.0-rc1-orchard-apple-16k`) on J320
(`iPad8,5`, T8027 / A12X, `CPID 8027`, `BDID 08`) via
`orchard run --boot ibss` (patched `22G100` iBSS → DT/trustcache/SIO/GFX →
`m1n1@3ff5e9d` (`OrchardLinux/m1n1#44`) → `linux@66652163` +
`t8027-j320.dtb` (`OrchardLinux/linux#432`)) in **13.8 s** from pwned DFU to
live Linux + USB SSH with 0 kernel errors:

- **SMP**: all 8 CPUs online — 4× Vortex (`0x10100..0x10103`, `0x610f0100`)
  and 4× Tempest (`0x0..0x3`, `0x610f0110`) via `m1n1` `smp.c`
  (`CPU_START_OFF_S8000`).
- **AIC1**: `Using Fast IPIs, Initialized with 576/1024 IRQs * 1/1 die(s), 7 FIQs, 32 vIPIs`.
- **PMGR**: 56 ADT-verified power domains.
- **Display (`simpledrm`)**: `fb0` full-resolution framebuffer console
  (`341x128`).
- **Serial (`serial0`)**: `235200000.serial: ttySAC0 is a APPLE S5L`.
- **USB gadget (peripheral HS, `05ac:4144` `Orchard hardware-check`)**: both
  USB NCM networking (`172.16.42.1`/`172.16.42.2`, `orchard exec` SSH) and
  USB CDC ACM serial enumerated cleanly after the DWC31 `GUCTL1[26]` +
  `GUSB3PIPECTL` fix (`810bfa7e`, `66652163`).
- **Peripheral firmware**: all 11 live `21H16` files (`aop-ipad8.bin`,
  `pmp-t8027.bin`, 9× `bcm4377` Wi-Fi/BT) staged cleanly into `/lib/firmware`
  (1 touch firmware entry remains `pending`).
- **Storage**: `storage_read` and `storage_write` remain `missing` (internal
  storage untouched; disk install remains disabled).

## Public device-tree evidence

The observations below come from Apple's iPadOS 18.6.2 (22G100) restore
image. The extracted IM4P files matched the SHA-256 values in
[J320's boot metadata](boot.json) and
[J320X's boot metadata](../j320x/boot.json). Their decoded trees are
207,752 and 207,756 bytes, respectively. Both trees report the same
compatibles for the hardware listed here.

| Area | Evidence on J320 and J320X |
| --- | --- |
| CPU | Four `apple,tempest` cores and four `apple,vortex` cores |
| SoC and power | `arm-io,t8027`, `pmgr1,t8027`, `mcc,t8027` |
| Interrupts and DMA | `aic,1`, `dart,t8020`, `sart,coastguard` |
| PCIe and storage | `apcie,t8027`; the `ans` node uses `iop,ascwrap-v2` |
| USB-C | `usb-drd,t8027`, `usb3-phy,t8027`, `atc-phy,t8027`, `usbc,cd3217` |
| Display | The `displayport0` node uses `displayport,t8027` |
| Wi-Fi and Bluetooth | The `wlan` and `bluetooth-pcie` nodes both list `wlan-pcie,bcm4377` |
| Touch | The `multi-touch` node lists `multi-touch,j320` and `hid-transport,spi` |
| Speaker audio | Speaker nodes list `audio-control,max98728` or `audio-control-secondary,max98728` |

The [2020 J420](../j420/README.md) is a reference for shared T8027 work.
Its public tree identifies BCM4378 Wi-Fi and CS35L91 speaker components.
Use the J320/J320X tree when checking peripheral firmware or board wiring.
The listed compatibles identify hardware for future driver validation.

## Reproduce the source check

From the Orchard checkout root, use the existing IPSW reader to fetch only
the ZIP metadata and the selected device-tree members. The command prints
the member names, verified hashes and decoded sizes.

```sh
PYTHONPATH=src python3 - <<'PY'
import hashlib
import json
from pathlib import Path

from orchard.apple.remote_ipsw import RemoteFile, RemoteZip, im4p_payload

archives = {}
for board in ('j320', 'j320x'):
    metadata = json.loads(Path(f'devices/{board}/boot.json').read_text())
    firmware = next(entry for entry in metadata['firmware']
                    if entry['ipsw']['build'] == '22G100')
    image = firmware['ipsw']
    if image['url'] not in archives:
        archives[image['url']] = RemoteZip(RemoteFile(image['url'], image['bytes']))
    member = firmware['inputs']['DeviceTree']
    name = member['ipsw']['zip']
    blob = archives[image['url']].read(name)
    digest = hashlib.sha256(blob).hexdigest()
    if digest != member['sha256']:
        raise ValueError(f'{name}: SHA-256 mismatch')
    print(name, digest, len(im4p_payload(blob)))
PY
```

Shared T8027 work is tracked in
[Orchard issue #343](https://github.com/OrchardLinux/orchard/issues/343).
