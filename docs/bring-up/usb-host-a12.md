# USB host over Lightning on the A12 (iPhone XS Max)

Research and a phased plan for USB host mode through the Lightning port on the
A12 (T8020) iPhones. Nothing here was run on a device: it is read from iOS and
from the device tree, and compared with the iPad 5/6/7 host support. Tracked in
[orchard#654](https://github.com/OrchardLinux/orchard/issues/654); the work
needs a Lightning-to-USB camera adapter and a powered hub, which the author
doesn't have.

Evidence vocabulary (as in [charging/](charging/README.md)):

- **Firmware**: read from the iOS 18.7.12 (22H390) kernelcache for
  iPhone11,2/4/6 (kexts decompiled with Ghidra).
- **ADT / iOS observation**: from the device's ADT and the IORegistry of a
  running iOS.
- **Source**: read in the public Orchard and Linux trees.
- **Inferred**: our reasoning, not measured.
- **Guess**: unverified.

Written for the XS Max (d331p). The XS (d321) and the other A12 boards
probably share it (Guess; their ADTs were not compared, and the iPad 8 may
differ).

## 1. State today

- `devices/d331p/device.toml` has `usb_host = "missing"`. USB serial and USB
  network work in device mode (Source).
- Of all boards, only the iPad 5 (j71t, A9) has `usb_host = "working"`. The
  other iPad 5/6/7 boards share the hardware and are `untested`. Every iPhone
  is `missing`; the iPhone 7 notes say it needs the Tristar VBUS path on the
  D2333 PMU (Source).
- The A12 device tree (`t8020.dtsi`) describes only the device controller
  (`usbdev`, DWC2, peripheral, DART stream 0), the AUSB PHY and `dart_usb`.
  There is no EHCI, OHCI, role switch, Tristar or accessory-power node
  (Source).
- This note adds nothing to `device.toml`: `usb_host` stays `missing` until a
  device test.

## 2. Prior art

| What | Relevance |
|---|---|
| orchard#126 (merged) | USB host through the Lightning camera adapter on the iPad 5/6/7: the S8000 role switch, AUSB PHY host/device, the Lightning ID-bus master and host mode in the Tristar charger. Hardware-tested on the iPad 5 (stick, powered hub with stick, SD reader and an RTL8152 enumerate; unplug returns to device). The whole stack and the DT shape (EHCI/OHCI under the complex) carry over |
| orchard#127, #167; linux#136, #164, #175, #204, #207, #215 | Follow-ups on the iPad charging and host budget in the Tristar charger |
| linux#249 (merged) | `apple-usbcomplex` T8020: remap registers `0x28`/`0x38`/`0x48` read-modify-write (the ADT's widget mask and value) and `USB_CTL` low bits = 1. The base for this work |
| m1n1#4 (merged) | A12 base; its USB setup maps DART stream 0 only |
| [tristar-cbtl1610.md](charging/tristar-cbtl1610.md) | The Tristar register map from the iPad 5 (`0x01` route, `0x02` ACC_CTRL, `0x0c` status, `0x20`–`0x27` cached ID frame, `0x5d`–`0x61` command engine; revision `0x8a` qualified) |
| [usb-c.md](charging/usb-c.md), [ios-firmware.md](charging/ios-firmware.md) | How the iPadOS side was read; same method here |

Not found: any A11/A12 or iPhone USB-host work, any mention of the FAN53740
accessory buck in Orchard, and any upstream Tristar driver. (Source, searched
issues and pull requests; other projects' downstream work was not verified.)

## 3. A12 hardware layout

### Controllers and DMA (ADT)

The A12 has the A10's design: a device-only DWC2 plus a separate EHCI/OHCI pair,
behind one PHY.

| Block | Address | AIC | DART stream |
|---|---|---|---|
| `usb-device` (DWC2, in Linux) | in the complex | 451 | 0 (`mapper-usbdev`) |
| `usb-ehci0` | `0x239200000`, size `0x10000` | 446 | 1 (`mapper-usbehci`) |
| `usb-ohci0` | `0x239300000` | 447 | 2 (`mapper-usbohci`) |
| `dart-usb` | `0x239900000`, `sids 7` | 454 | |
| `otgphyctrl` (`otgphyctrl,t8020`) | `0x239000000` (`USB_CTL`, 4 bytes) and `0x239000060`, size `0x20` (the AUSB PHY, in Linux) | | |

Each of EHCI and OHCI also has a second, 4-byte register range in the complex.
The EHCI node carries `clock-mask 0xa`, `ctrldsseg 8`, `cfg-incr 0x1a000`, one
port and `port-current-limit "2"`; the OHCI node has `errata 2`. PMGR in Linux
already has `ps_usb2host0` (parent `ps_usbctlreg`), unused today. Linux maps
DART stream 0 only. (ADT, Source.)

The ADT has no xHCI and no second role block, so dwc2 `dr_mode = "otg"` and
DWC3 are not the answer. (Inferred.)

### PHY and role selection

iOS runs the A11 PHY classes on the A12: `AppleT8020USBPhy` inherits
`AppleT8011USBPhy`, and `usb-complex` has an `AppleT8011USBArbitrator` child
(Firmware, iOS observation). The `otgphyctrl` tunables are `cfg0-device`
`0x27373bf3`, `cfg0-host` `0x27373b53` (they differ in bits 5 and 7 only),
`cfg1-device` = `cfg1-host` = `0x00020c44`, `clock-mask 1`, `errata 1` (ADT).

What the PHY class does (Firmware):

- `setPower(level)` writes `USB_CTL[2:0]`: 4 when going up to level 2, 1 for
  levels 3 and 4, 0 going down to level 1 or 0. It is the same whichever role
  asks.
- `enableHostMode(on)` writes `cfg0-host`/`cfg1-host` to PHY registers `0x08`
  and `0x0c`, trim (`0x1c`) = 0, then a reset pulse (20 µs, then 1 ms). Off
  writes the device tunables back. This is the sequence Linux's `ausb`
  `set_mode()` already has.
- `enableDeviceMode(on)` acts on `AUSB_SIG` (PHY register `0x04`): on sets
  bit 1 (VBUS-detect force) and bits 4–5 (`0x30`); off clears `0x30`, then
  bit 1.
- iOS has `-force-usbhost` and `-force-usbdevice` arbitrator boot-args, so the
  role is a software decision, not a strap.

Consequences:

- **`USB_CTL` is not the role** (Inferred from the above, and linux#249
  independently writes 1 for the A12). The role comes from the PHY tunables,
  the `AUSB_SIG` bits, and which controller has its clocks and DART stream.
  The A10's separate role register block (`USB_CTL_HOST`, bit 0) has no A12
  counterpart in the ADT. What the values 1 and 4 mean is a Guess ("enabled"
  and "powered/suspended").
- **`AUSB_SIG` handling is a gap in Linux's `ausb`** (Inferred): it sets
  `VBUSDET_FORCE_EN` unconditionally and leaves SIG alone in `set_mode()`,
  while iOS clears the force bits on leaving device mode. Needed for host,
  to be confirmed by reading SIG before and after on the device.

### Tristar on the AP's own I²C block

The Lightning controller is `tristar,cbtl1612` at `0x1a` on `smc-i2c1`
(ADT). Unlike the iPad's CBTL1610 on `i2c0`, this bus is named after the SMC,
but it is driven directly by the AP (iOS observation):

- `smc-i2c1` is an `AppleARMIODevice` whose child is
  `AppleS5L8940XI2CController`, the I²C driver class of the AP's `i2c0`;
  `tristar` is an `AppleARMIICDevice` under it, with the `Port-Lightning`
  service below. ADT: compatible `i2c,t8020`/`i2c,s5l8940x`, register block
  `0x23ed08000` (size `0x1000`), `clock-gates 0x21`, SCL/SDA on lines 5 and 4
  of the SMC's GPIO controller.
- So no SMC key or I²C proxy is involved. The "smc" is whose pins and clock
  gate they are. (Inferred.) Whether the SMC firmware also uses the bus is
  unknown.
- Other ADT properties of the Tristar: `function-brick_id_voltage` (an SMC
  PMU key), `function-eis_afe_en` (AOP GPIO 40), `requires-eis_afe_arbiter`,
  `forbids-always-usb1`. The `/dock` node is `dock,9pin`.
- The Tristar register map is a Guess: one `AppleTriStar` kext serves the
  1610, 1612 and 1614, so it is likely close to
  [tristar-cbtl1610.md](charging/tristar-cbtl1610.md). Check the revision
  register (`0x0f`) and status (`0x0c`) first.

What `AppleTriStar` does, from its strings (Firmware): the digital ID exchange
(`readIDResponse`, "invalid ID CRC", `EVENT_DIGITAL_ID`), ACC pin and mux
configuration (`setACCxConfig`, `orientationCheck`, `setConDetMode`), VBUS and
analogue ID detection, accessory power (`setAccessoryPower`, including "acc low
voltage buck is being used"), and the optional `usb_hs_enable`/`usb_hs_disable`
functions. `IOAccessoryManager` has the USB shim (`IOAccessoryUSBConnectShim`,
`configureUSBModeGated`); `IOAccessoryPortUSB` handles role swaps an accessory
asks for later, not the first host entry. These are the same elements the iPad
policy (`apple_tristar_accessory.c`) documents. On the iPad the camera
adapter's ID is `11 f0` and the policy turns it into host (Source).

### Accessory power: the FAN53740 "accbuck"

The phone supplies the adapter's power through a FAN53740 buck, not through a
PMIC LDO as on the A10 (iPad: D2365 LDO5). ADT: `/arm-io/i2c0/accbuck`,
compatible `accbuck,fan53740`, I²C address `0x52` on the AP's `i2c0`, enabled by
`function-accbuck_en` = AOP GPIO 48. The `/dock` node maps `acc_pwr`, `acc_sw_en`
and `accbuck_pwr` to this node's `ldo0`, `byp0` and `bck0` functions.

Registers, from the `com.apple.driver.AppleFAN53740` kext (Firmware; one byte
per register):

| Reg | Meaning |
|---|---|
| `0x20` | Mode: 0 off, 1 LDO, 2 buck, 3 bypass. Written only when the mode changes |
| `0x50` | Written `0x03` when going from off to any mode, right after the `accbuck_en` enable function is turned on |
| `0x40` | LDO voltage code = `(mV − 788) / 25 + 15`, valid 800–3600 mV |
| `0x30` | Buck voltage code = `(mV − 588) / 25 + 15`, valid 600–3400 mV |
| `0x31` | Buck current-limit code = `(mA − 410) / 121`, valid 470–2282 mA |

Bypass mode needs a non-zero current limit to be on. The function tags map as
`ldo0` → LDO, `byp0` → bypass, `bck0` → buck.

Power-on sequence for Linux (Inferred from the above): AOP GPIO 48 high; write
`0x50` = `0x03`; for the low-voltage buck case (the one `AppleTriStar` reports
using) write `0x30` and `0x31`, then `0x20` = 2. Power off: `0x20` = 0, GPIO 48
low (the disable level is Inferred). **Unknown:** the voltage and current iOS
requests for the camera adapter, and whether bypass is used for the
high-current case. Both are passed in by `AppleTriStar::setAccessoryPower`,
which is not decompiled. Linux has no I²C child at `0x52` and no AOP GPIO
consumer for this today.

## 4. Plan

Effort figures are Inferred, for one person who has the hardware.

### Phase 1: forced host, self-powered hub (4–8 days)

Goal: `lsusb` shows a self-powered hub and a keyboard behind the adapter. No
Tristar policy, no accessory power, no automatic detection.

1. Kernel from `main` with linux#249 (not an older lab tree).
2. DT under the USB complex: generic EHCI at `0x239200000` (AIC 446,
   `ps_usb2host0`, `iommus = <&dart_usb 1>`) and generic OHCI at `0x239300000`
   (AIC 447, `<&dart_usb 2>`), both `disabled` until host is requested.
3. m1n1: map the same flat 32-bit RAM window on DART streams 1 and 2, as
   `usb_t8020_dart_setup()` does for stream 0 today. Pull request to
   OrchardLinux/m1n1. If EHCI DMA faults, the second register range of each ADT
   node is the next suspect (Guess).
4. A forced-role path (test patch or debugfs): unbind the gadget, PHY
   `set_mode(HOST)` plus the `AUSB_SIG` clear, power `ps_usb2host0`, bind
   EHCI/OHCI. No `USB_CTL` change beyond linux#249.
5. Observe, read-only: AUSB registers and `USB_CTL` in device mode and after
   host entry, EHCI `USBSTS`/`PORTSC`, DART faults on streams 1 and 2.
6. Rollback: unplug the adapter, rebind `usbdev` and the PHY in device mode so
   USB serial and SSH return.

**Hardware:** Lightning-to-USB camera adapter, self-powered hub, keyboard.

**Risk (Guess):** the Tristar's power-on mux may not route D+/D− to the SoC
until it is set (the iPad policy sets it explicitly). If `lsusb` is empty, the
fallback is to set the route (register `0x01` in the 1610 map) by hand, which
needs the `smc-i2c1` node from phase 3; phase 1 then grows by 1–3 days.

### Phase 2: accessory power (3–5 days)

A FAN53740 regulator driver (I²C `0x52`, enable on AOP GPIO 48) from section 3,
with the voltage and current taken from `setAccessoryPower` once decompiled.
**Test:** the adapter with a bus-powered keyboard, no hub; the keyboard appears
in `lsusb`. Watch the battery current. **Hardware:** adapter, bus-powered
keyboard.

### Phase 3: Tristar policy (1–2 weeks)

An `apple,t8020-i2c` node for `smc-i2c1` (power domain for clock gate `0x21`,
pinctrl for the SMC GPIO lines 4 and 5), the CBTL1612 behind it, and a port of
the iPad policy: the camera adapter's ID `11 f0` gives host, unplugging returns
to device, and the role switch is known to the charger (`apple,usb-role-switch`
as on the j71t). The `apple-s8000-usb-role` driver is the starting point, but
its role register block does not exist on the A12, and `ps_usb2dev` stays
always-on today (comment in `t8020-common.dtsi`) in a way that blocks the
handover. **Test:** plug the adapter and keyboard, it enumerates on its own;
unplug and replug the USB cable, SSH comes back. **Hardware:** adapter,
keyboard, USB cable and host computer.

### Phase 4: charging through the adapter, sleep (3–5 days)

Charge-through on the adapter's Lightning port, suspend and resume while in
host mode, then the `device.toml` and catalog update (`usb_host`). **Test:** as
phase 3, with a charger on the adapter. **Hardware:** adapter, charger.

## 5. Open items

- `IOAccessoryManager::configureUSBModeGated` and the ID-to-role table: not
  decompiled.
- `AppleTriStar::setAccessoryPower`: the voltage and current given to the
  FAN53740, and bypass use.
- The PMGR power domain behind `smc-i2c1`'s `clock-gates 0x21`, and whether
  Linux's `macsmc-gpio` exposes the pinmux for its lines.
- Whether the SMC firmware also uses `smc-i2c1`.
- The Tristar register map on the CBTL1612 (revision, status, route).
- `AUSB_SIG` handling, to verify on hardware.
- The meaning of `USB_CTL` values 1 and 4 (read the register in device mode).
- Whether DMA through the EHCI/OHCI needs more than the DART streams.

The research notes, the decompiled detail and the discussion are in
[orchard#654](https://github.com/OrchardLinux/orchard/issues/654); comment
there before starting so the work isn't done twice.

## d321 (iPhone XS) measurements — 2026-12-22

Measured on a physical iPhone XS (d321, iPhone11,2), native Linux host (Ubuntu 22.04), tethered RAM
boot only. Base: orchard `v0.4.5` (`ba02c55c`), linux `6f022a99` (`7.3.0-rc1-orchard-apple-16k`,
linux#249 in), m1n1 `6647745` (m1n1#4 in). These are d321 measurements; the XS Max (d331p) sections
above remain hypotheses until measured on that board. Tracked in #654.

### Verified working

| item | result |
| --- | --- |
| RAM boot → shell | ibss, single `t8020-d321.dtb`, rc=0 ~54 s, gadget `05ac:4144` |
| USB serial / USB SSH | dwc2 gadget, dropbear on `usb0`, `orchard exec` |
| Wi-Fi SSH | brcmfmac4377b3 up; survives a 60 s USB-cable unplug (same `boot_id`) |
| PCIe / Wi-Fi | BCM4377 `[14e4:4488]` enumerates, firmware loads (the earlier d321 PCIe power-on gap is fixed in this kernel) |
| Device→Host | EHCI + OHCI bind, root hubs `1d6b:0002` / `1d6b:0001`, IRQs count, no reboot |
| Host→Device | HCD remove → disconnect → bus deregistered; gadget/serial/SSH return, same `boot_id`, no panic |
| Tristar bus | `smc-i2c1` up, CBTL1612 revision `0x89`, route `0x1a` / ACC `0x03` (orientation 2) |

### Corrections to earlier register readings

An earlier dump read the OHCI registers shifted by one 32-bit word: `0x00` (revision `0x10`) was
labelled HcControl and `0x04` (control) labelled HcCommandStatus. With the correct offsets
(revision `0x00`, control `0x04`, cmdstatus `0x08`, fmnumber `0x3c`, roothub.status `0x50`,
portstatus `0x54`):

- Empty bus: control `0x4C3` = RWE | HCFS=11 (SUSPEND) | CBSR=3, cmdstatus `0`, fmnumber frozen.
  This is the OHCI **autostop** of an empty bus (ohci-hub.c), not a hardware reset and not a gated
  functional clock.
- Holding runtime PM active and HCFS=Operational: control `0x83`→`0x80`, fmnumber `0x822`→`0xC0C`
  in 1 s — frames advance, the controller is clocked and running. The earlier "functional clock off
  after probe" conclusion is **disproven**.
- Late EHCI register reads via devmem bus-fault (SError) even with runtime PM active; do not poll
  EHCI MMIO after probe. The OHCI registers are readable.

### Remaining blocker: external enumeration (the EIS AFE arbiter)

A keyboard and a flash drive both work in iOS through the same Camera Adapter (power into the
adapter's Lightning passthrough charges the phone), so the hardware is good. In Linux the OHCI port
is powered (PPS) but CurrentConnectStatus stays 0 even with the controller operational and the
Tristar route set — no connect. The route register readback does not prove D+/D− actually pass: the
SMC holds "Yangtze Recovery Mode" and resets the route on plug events.
`function-usb_hs_enable`/`usb_hs_disable` are absent from the A12 ADT tristar.

Everything the AP can touch was tried on the live XS and none clears connect=0:

- Tristar route two-step `0x18`→`0x1a` + ACC `0x03` (readback confirmed), accessory present
  (status `0xe3`, orientation 2).
- EIS AFE enable = AOP GPIO 40, accbuck enable = AOP GPIO 48. The AOP GPIO bank **is** AP-accessible
  through the pinctrl alias `0x24a820000` (gpiochip0, 52 pins) — only the AOP-internal `0x4A800000`
  bus-faults. Driving GPIO 40/48 high (they rest OUT-low) persists but does not connect.
- Accessory power on A12 is a dedicated FAN53740 accbuck on i2c0 `@0x52` (dock `acc_pwr`/`acc_sw_en`/
  `accbuck_pwr` = `selO` calls `ldo0`/`byp0`/`bck0`), **not** the PMIC LDO5 the A9/A10 switch uses.
- SMC: a lab module dumped all 776 keys. `VBUS`=1, brick id `aBID`=`0xdf7d`, `VQ0u`≈4.45 V,
  `CHCE`/`CHCC`/`CHCR`=1 (charging on) — but there is **no** USB-host/AFE SMC key (the dock
  `selO`/`accP`/`CHRG` are driver calls, not keys).
- AOP: patching `apple_aop_announce` to log every announced service shows 27 services (sensors +
  SPUApp `i2c`/`smc-control`/`baseband`/`spherecontrol`); there is **no** dedicated AFE/EIS/USB
  service. So the AFE **arbiter grant** (`requires-eis_afe_arbiter`) / SMC port ownership is the
  missing step, not the GPIO and not a separate AOP service.

**USB_CTL caution (A12 differs from A9/A10):** the real USB_CTL is `otgphyctrl` reg[0] =
complex+`0x00` (`0x39000000`, size 4), not +`0x20` (the EHCI/OHCI reg[1] there is another register);
the PHY is reg[1] @+`0x60`. Writing the s8000 value `0x3` (HOST_EN|PHY_ON) on A12 is **harmful**:
the write sticks but afterwards *any* OHCI MMIO (even a read) bus-faults; at the default `0x1` OHCI
reads fine. A12 host PHY mode is done by the ausb driver via `phy_set_mode(HOST)`; do not write
USB_CTL=`0x3`.

Next step (research): the iOS AppleTriStar accessory-policy call that requests the AFE arbiter and
enables the accbuck outputs, via an SMC key or the AOP `smc-control`/`i2c` service — decompilation,
not AP register poking.

### Patches

- m1n1: `dt_disable_missing_devs` recognises `smc-i2cN` (OrchardLinux/m1n1#56); T8020 DART streams
  1/2 mapped for the host pair (OrchardLinux/m1n1#57).
- linux: `apple,t8020-usb-role-switch` (lab debugfs); `tristar,cbtl1612` lab driver; d321 DT
  (EHCI/OHCI/role/smc-i2c1/tristar); HID/role defconfig (OrchardLinux/linux#559, draft lab series).
  The ausb AUSB_SIG force-bit switching is already in main and is not re-patched.