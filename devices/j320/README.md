# iPad Pro (12.9-inch, 3rd generation, Wi-Fi)

This inventory covers [J320 (`iPad8,5`)](device.toml) and
[J320X (`iPad8,6`, 1 TB)](../j320x/device.toml). Both use the A12X
(`T8027`). The [compatibility matrix](../../docs/compatibility.md#boards)
lists J320 as `supported` and J320X as `known`. Hardware boot and driver
validation are pending.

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
