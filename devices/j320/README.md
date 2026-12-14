# iPad Pro (12.9-inch, 3rd generation, Wi-Fi)

This inventory covers [J320 (`iPad8,5`)](device.toml) and
[J320X (`iPad8,6`, 1 TB)](../j320x/device.toml). Both use the A12X
(`T8027`). The [compatibility matrix](../../docs/compatibility.md#boards)
lists J320 as `supported` and J320X as `known`. Initial RAM boot, P2
peripheral bring-up (read-only NVMe, PCIe Wi-Fi/Bluetooth, SMC), Wave 1
verification (clean Bluetooth, AOP motion/IMU sensors, thermal telemetry,
SIO v10, and Z2 multitouch), Wave 2+3 verification (AGX G11G GPU render
node, CPUFreq/CPUidle, SPMI/D2483 PMIC/RTC, SMC reboot/poweroff, and
4× MAX98728 ALSA speaker playback), and Wave 4 + 4b verification (D2483 SPMI
WLED backlight, J320 4-speaker ALSA UCM2 profile, all 3 physical buttons via
SMC HID + `macsmc-input`, dual CT720 ambient light sensors on AOP, and safe
`aop-mic` unbind/rebind) are hardware-verified on J320; J320X, NVMe
write/install, upstream Z2FW firmware recipe promotion, Wayland/Mesa GPU
desktop testing, s2idle sleep/wake testing, `aop-mic` `hpai -> pw1` LEAP load
capture bring-up, Magic Keyboard A1998 Smart Connector 1 Mbps HSAID bring-up,
and remaining peripheral drivers are pending.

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
- **Storage**: `storage_read` and `storage_write` remained `missing` during
  the initial P1 RAM boot (updated in P2 below).

## P2 peripheral verification (2026-12-13, n0mahd)

RAM-booted full P2 `t8027-j320.dtb` on J320 (`iPad8,5`, T8027 / A12X) with
`m1n1@e092640` (`OrchardLinux/m1n1#44`) and `linux@6338827d`
(`OrchardLinux/linux#432`) in **14.6 s** from pwned DFU:

- **PCIe (`apcie,t8027`)**: `m1n1` initialized controller 0 (`Port 0 max speed = 2`);
  Linux `pcie-apple 610000000.pcie` brought up the link on `/soc/pcie@610000000/pci@0,0`
  under `dart_apcie0` (`601008000.iommu`, 4K), enumerating `0000:01:00.0`
  (`14e4:4488`, `brcmfmac`) and `0000:01:00.1` (`14e4:5fa0`, `hci_bcm4377`).
- **Storage (read-only)**: `hardware-check storage` passed every NVMe
  namespace and partition read-only on `nvme0n1` (256 GB) and read `1 GiB`
  in `1 s`. `storage_write` remains `missing` so disk install stays disabled.
- **Wi-Fi (`brcmfmac`)**: `BCM4377/3` firmware, TxCap, and calibration blob
  loaded cleanly, `wlan0` came UP, and `hardware-check wifi` found 100
  networks.
- **SMC (`macsmc` RTKit v12)**: `macsmc-battery` and `macsmc-ac` reported
  live telemetry; `macsmc-input`, `macsmc-gpio`, and `macsmc-regulator`
  (`bt-power` `gp0f`, `wlan-reg-on` `gp10`) probed cleanly.
- **Bluetooth (`hci_bcm4377`)**: `hci0` registered in 0 s (`manufacturer: 15`,
  BT 5.0 `hci_version: 9`, `hci_revision: 2868`, `hardware_error: 0`,
  BD_ADDR and LE features active). Known quirk: the 378-byte PinocchioA PTB
  exceeds ring 1's 264-byte max in `bcm4377_send_ptb()` (`0xfd98` / `-22`,
  fix in progress), so `bluetooth_input` remains `untested`.
- **Kernel log**: `hardware-check` passed with zero IOMMU faults, NVMe
  timeouts, warnings, or oopses.

## Wave 1 peripheral verification (2026-12-13, n0mahd)

Verified on J320 (`iPad8,5`, T8027 / A12X) during live RAM-boot hardware
testing:

- **Bluetooth (`hci_bcm4377`)**: `hardware-check bluetooth` passed (`[PASS]`),
  registering `hci0` in 0 s with zero HCI timeouts or errors in the kernel log
  after the >255 B PinocchioA PTB guard (`5686e0707` in
  `OrchardLinux/linux#441`). `bluetooth_input` stays `untested` until HID
  pairing is verified.
- **Motion / IMU (`apple-aop`)**: `hardware-check motion` passed (`[PASS]`).
  `aop-ipad8.bin` initialized cleanly (`SPU_init.cpp:326: ===( AOP IS READY )===`);
  `apple-aop-accel` tracked full landscape↔portrait rotation (~1 g),
  `apple-aop-gyro` tracked up to 2.75 rad/s, and `apple-aop-compass` and
  `apple-aop-pressure` streamed live readings.
- **Thermal**: Live readings across `apple-soc-temp` (`ACCe`, `ACCp0..2`,
  `SOC die 0,1,3,4`) and 10 `macsmc_hwmon` keys (`TV0s`, `TG0B`,
  `TP1d`–`TP8d`).
- **SIO (`apple-sio-rtkit`)**: RTKit v12 initialized to `SIO protocol v10`.
- **Touch (`apple_z2`)**: `hardware-check touch` passed (`[PASS] touch: 6871
  input events` over 20 s) on `/dev/input/event1` (`iPad Pro 3 (12.9-inch)
  Touchscreen`, `0..2047 x 0..2731`, 32 MT slots, `K1F18,4`, `Z2FW`
  `LOAD_COMMAND_POLL = 7` + TTW/Firefly calibration providers `12`/`13` +
  `0xaf` readable report + `0xbf` active mode `9d 81 09 00`).
  `dfrmtfw-j320-k1f18-4.bin` remains `pending` in `firmware.json` until the
  companion `OrchardLinux/tools`, `OrchardLinux/m1n1`, and
  `OrchardLinux/linux` Z2FW / `apple_z2` PRs merge upstream.
- **Storage**: `storage_write` remains `missing` so disk install stays
  disabled.

## Wave 2+3 hardware verification (2026-12-13, n0mahd)

RAM-booted on J320 (`iPad8,5`, T8027 / A12X) with `m1n1@58fa51a7` and
`linux@a4a511b65` in **14.7 s** with **0 IOMMU faults, warnings, or oopses**:

- **AGX G11G GPU (`hardware-check gpu`)**: `agx 206400000.gpu` booted GPU
  firmware `20g81` (`RTKit-2062.142.1.release`, `firmware up, chunk at
  0x0000000806400000`), `[drm] Initialized asahi 0.1.0 for 206400000.gpu on
  minor 1`, and `hardware-check gpu` passed (`[PASS] agx bound to
  206400000.gpu, render node /dev/dri/renderD128`). `gpu_desktop` moves to
  `untested` (not `working`) until Wayland/Mesa desktop rendering is verified.
- **CPUFreq, CPUidle & thermal zones**: `policy0` (P-cluster) `804–2376 MHz`
  (live `1704 MHz`) and `policy1` (E-cluster) `804–1572 MHz` (live
  `1308 MHz`); `apple-cpuidle` active (`cores power down in idle (state
  retention)`); `thermal_zone0..3` (`macsmc-battery`, `ecpu-thermal`,
  `pcpu-thermal`, `soc-thermal`) all reading cleanly.
- **SPMI / D2483 PMIC / RTC / SMC reboot & sleep**: `rtc-apple-pmic
  23d180700.spmi:pmic@f:rtc@1600` registered as `rtc0` and set the system
  clock from the hardware RTC (`2026-12-14T00:00:13 UTC`); `macsmc-reboot`
  registered (`Handling reboot and poweroff requests via SMC`);
  `/sys/power/mem_sleep` reports `[s2idle]`. `suspend` and `resume` move to
  `untested` until a live s2idle sleep/wake cycle is verified.
- **4× MAX98728 speakers**: ALSA card `0 [Speakers]: t8020-speakers - iPad
  Pro 3 Speakers` (`00-00: Speakers (*) : playback 1`) probed cleanly with all
  4 amplifiers (`0-003a`, `0-003c`, `1-003a`, `1-003c`), and all 4 channels
  passed live acoustic narrowband FFT verification via a nearby USB
  microphone:
  - `CN-L` (ch 0 / `pin1`, 660 Hz): `+39.5 dB` local SNR (`-28.3 dBFS`)
  - `CN-R` (ch 1 / `pin1`, 880 Hz): `+39.3 dB` local SNR (`-15.8 dBFS`)
  - `FH-L` (ch 2 / `pin2`, 1100 Hz): `+31.4 dB` local SNR (`-15.6 dBFS`)
  - `FH-R` (ch 3 / `pin2`, 1320 Hz): `+29.9 dB` local SNR (`-15.4 dBFS`)
  - `ALL4` (ch 0–3, 1000 Hz): `-7.7 dBFS` peak; `Master Playback Volume` ALSA
    control verified (`-18 dB` ↔ `-10 dB` ↔ `-18 dB`), 0 xruns, 0 amp faults
    (`0x0007..0x0009 = 00 00 00` across all 4 amps), 0 kernel warnings.
  `audio_output` is promoted to `working`.
- **Storage & firmware safety**: `storage_write` remains `missing` so disk
  install stays disabled, and `dfrmtfw-j320-k1f18-4.bin` remains `pending` in
  `firmware.json`.

## Wave 4 hardware verification (2026-12-13, n0mahd)

Verified live on J320 (`iPad8,5`, T8027 / A12X) during RAM-boot testing with
**0 boot warnings or faults**:

- **Backlight (`backlight` → `working`)**: D2483 SPMI WLED (`backlight@1e00`,
  `max-brightness = 1968`, `PMIC_TYPE_ARIA`) passed live boot preservation
  (`1493/1968`, 0 blanking) and live dimming/restoring (`1493 ↔ 400 ↔ 1493 /
  1968` with smoothed DAC reg `0x1e06` tracking `0x1e00`, 0 errors) — PASS.
- **Ambient light sensors**: Dual CT720 ALS (`als` + `als2`) streamed ~15 lux
  live — PASS.
- **Speaker UCM2**: Added the J320 4-speaker ALSA UCM2 profile (`iPad Pro 3
  Speakers`, `t8020-speakers`).
- **Wave 1–3 regression checks**: All Wave 1–3 checks passed with 0 boot
  warnings or faults — PASS.
- **Microphone (`aop-mic`)**: Probe clean; `hpai -> pw1` capture bring-up is
  still in progress, so `audio_input` remains `missing`.
- **Storage & firmware safety**: `storage_write` remains `missing` (disk
  install disabled) and `dfrmtfw-j320-k1f18-4.bin` remains `pending` in
  `firmware.json`.

## Wave 4b hardware verification (2026-12-14, n0mahd)

Verified live on J320 (`iPad8,5`, T8027 / A12X) during RAM-boot testing:

- **Buttons (`buttons` → `working`)**: All 3 physical buttons (Power/Top
  `01 01`, Vol Up `01 02`, Vol Down `01 03`) verified live via SMC HID +
  `macsmc-input` `/dev/input/event0` (`KEY_POWER`, `KEY_VOLUMEUP`,
  `KEY_VOLUMEDOWN`, capability mask `1e000000000000 0`) — PASS.
- **Ambient light sensors (`light_sensor` → `working`)**: Dual CT720 ambient
  light sensors (`als` orientation 5 & `als2` orientation 6, `FireFish2`) on
  AOP verified live (`iio:device0` + `iio:device1`, ~15 lux streaming at 5 Hz
  via CSCI v3 unpacking + CT720 `0xe00002bc` quirk) — PASS.
- **Microphone (`aop-mic`, `audio_input` remains `missing`)**: `unbind`/`rebind`
  freeze fixed (safe unbind/rebind verified); `hpai -> pw1` LEAP load capture
  follow-up remains open.
- **Smart Connector (in progress)**: Magic Keyboard A1998 Smart Connector
  1 Mbps HSAID bring-up is in progress.
- **Storage & firmware safety**: `storage_write` remains `missing` (disk
  install disabled) and `dfrmtfw-j320-k1f18-4.bin` remains `pending` in
  `firmware.json`.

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
