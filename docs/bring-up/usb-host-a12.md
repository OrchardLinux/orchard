# USB host over Lightning on the A12

A powered Lightning Camera Adapter and a keyboard worked together on an
iPhone XS (d321) running Linux in RAM. The keyboard was plugged straight
into the USB socket. A charger fed the adapter's Lightning input. The adapter enumerated as a hub. No separate hub was attached.

| What Linux saw | Evidence |
|---|---|
| Adapter | Digital ID `11 f0`, GetID frame `75 11 f0 00 00 00 00 d6` |
| Hub | `1-1`, `214b:7260`, high speed, four downstream ports |
| Keyboard | `1-1.1`, `beef:feed`, full speed, `hid-generic` |
| Input | `KEY_LEFTSHIFT` up, down and up via `EVIOCGKEY` on the keyboard event node |
| Repeatability | Six HID enumerations, three per plug orientation. Key input sampled in one orientation |
| Recovery | Accessory off, DWC2 and the configfs gadget back in the same boot |

The test machine ran a RAM prototype. The integrated driver in
[linux#559](https://github.com/OrchardLinux/linux/pull/559) has since
run on the XS with m1n1#56 and m1n1#57: the adapter hub and the
keyboard enumerated and key input was recorded. The catalog's d321
result records the observed manual session. It makes no claim of
automatic switching in a released image.
The XS Max models d331 and d331p share the Linux wiring description and
remain untested. The d321 and d331p Apple device trees agree on the two
I²C addresses and the AOP GPIO assignments.

[Issue #654](https://github.com/OrchardLinux/orchard/issues/654) tracks
the work. The initial XS Max research below supplied the hardware map.
The follow-up compared iOS 18.7.12 (22H390) and iOS 16.2 (20C65) offline
and tested d321 under Linux. Firmware observations describe possible
code paths. The live measurements are all from Linux.

## 1. The experiment that separated the two outcomes

Both runs released the idle DWC2, used the same powered adapter and
orientation, received the same Power ACK, and applied the same PHY reset,
jitter and EHCI increment sequence. Eight of nine input files matched by
SHA-256. The only script difference was one byte, `host_client=0` versus
`host_client=1`. It controlled the low three bits of `USB_CTL`.

| Client selection | PORTSC at bind | GetPortStatus | Change | External devices |
|---|---|---|---|---|
| Leave 1 | `0x1000` | `0x0100` | `0x0000` | None |
| Select 4 | `0x1803` | `0x0501` | `0x0001` | Hub and HID keyboard |
| Select 4 with FAN off and ACC disconnected, separate control | — | — | — | None |

For the powered setup, switching the client before EHCI probe was the
decisive difference. This experiment does not isolate every other step.
A root hub is created by the controller driver even when the wire is idle.
The keyboard sat behind a high-speed hub, so it does not demonstrate
direct full-speed OHCI operation.

**Avoid late EHCI register reads.** The prototype sampled PORTSC once
at initial driver bind. Later raw accesses caused an SError in earlier
tests, even with runtime PM held active. Use USB core enumeration, port
status and input observations for routine checks.

## 2. Prior art

| What | Relevance |
|---|---|
| orchard#126 (merged) | USB host through the Lightning camera adapter on the iPad 5/6/7: the S8000 role switch, AUSB PHY host/device, the Lightning ID-bus master and host mode in the Tristar charger. Hardware-tested on the iPad 5 (stick, powered hub with stick, SD reader and an RTL8152 enumerate; unplug returns to device). The whole stack and the DT shape (EHCI/OHCI under the complex) carry over |
| orchard#127, #167; linux#136, #164, #175, #204, #207, #215 | Follow-ups on the iPad charging and host budget in the Tristar charger |
| linux#249 (merged) | `apple-usbcomplex` T8020: remap registers `0x28`/`0x38`/`0x48` read-modify-write (the ADT's widget mask and value) and `USB_CTL` low bits = 1. The base for this work |
| m1n1#4 (merged) | A12 base; its USB setup maps DART stream 0 only |
| [tristar-cbtl1610.md](charging/tristar-cbtl1610.md) | The Tristar register map from the iPad 5 (`0x01` route, `0x02` ACC_CTRL, `0x0c` status, `0x20`–`0x27` cached ID frame, `0x5d`–`0x61` command engine; revision `0x8a` qualified) |
| [usb-c.md](charging/usb-c.md), [ios-firmware.md](charging/ios-firmware.md) | How the iPadOS side was read; same method here |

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
supplies `ps_usb2host0` (parent `ps_usbctlreg`). The role switch creates the
host pair on demand with streams 1 and 2. DWC2 uses stream 0.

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

The d321 static traces explain why a generic role bit was hard to find.
For a sole host client the port selector 0 maps to a request mask of
`0x4`. The highest active index is then 2. On this USB2-only layout
that service level selects `USB_CTL[2:0] = 4`. A higher client changes
the outcome. Release DWC2 first and restore 1 before rebinding it.
Keep the initial device setting at boot. After the older platform value 3 was tried, subsequent OHCI reads
faulted. Do not use it on this platform.

The three different registers matter. `USB_CTL` is at `0x239000000`,
the word at offset `0x20` stayed at 1, and `AUSB_CTL` starts at
`0x239000060`. The Linux USB complex owns the first register. The PHY
driver owns the reset, signal bits and trim. The client switch preserves
the DMA remap fields.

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
- The XS confirmed revision register `0x0f`, status `0x0c`, fault `0x0a`,
  DX `0x01`, ACC `0x02` and the IDBus windows. See the earlier
  [CBTL1610 observations](charging/tristar-cbtl1610.md) for comparison.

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

The accessory supply on this phone is a dedicated FAN53740. The A10 iPad
uses D2365 LDO5. The A12 ADT describes `/arm-io/i2c0/accbuck` with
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

On the enabled, high-current, awake path without BM3 or a low-voltage
request, both firmware builds select `ldo0` with 3300 mV, then `byp0`.
The initial LDO code on the phone was already `0x73`. The bypass helper
supplies a default 500 mA argument and checks whether it is nonzero.
That value establishes neither a measured load nor a programmed current
limit. The separate `bck0` branch depends on other conditions. The Linux
tests left registers `0x30` and `0x31` untouched. No connector voltage
or current was measured.

### What GPIO48 and the EIS property establish

The AP read the FAN on `i2c@235010000` at `0x52`. On the ordinary
cable, the powered adapter in device mode and the early host test,
GPIO48 was high. Two reads per case showed `0x20 = 0`. The five-register
snapshot in order `20/50/40/30/31` was `00/01/73/7b/0d`. Releasing
reset alone left the output off. Read the mode on the right bus.
Linux adapter numbers can change with probe order.

The ADT flag `requires-eis_afe_arbiter` leads to the published property
`RequiresEisAfeArbiter` and a `VADResourceArbiter` client path. The
review did not establish an obligatory SMC grant in the USB path.
Enumeration and input succeeded without requesting such a grant,
changing charging keys or disabling SMC protections. This corrects the
earlier blocker hypothesis. Shared use of the analog front end still
matters for production policy.

## 4. Sequence on the XS

The adapter's external power stayed connected. The test started on an
independent Wi-Fi console. The table records a bounded experiment and the
driver responsibilities. Avoid raw writes from userspace while these
drivers own the hardware.

| Stage | RAM observation and Linux implementation |
|---|---|
| Identify | Require external input, healthy battery and no Tristar fault. Revision `89`, registers `04/05/07` zero, `06=11`, DX and ACC off. Validate fresh GetID and CRC, GetInterface and GetState. |
| Choose route | Bring AOP GPIO40 low. At status `a3` use DX `81 → a1` and ACC `30`. At `e3` use DX `18 → 1a` and ACC `03`. Only connect ACC after the idle controller is released and the FAN baseline checked. |
| Release device | Save the gadget binding, clear its configfs UDC and unbind DWC2. The lab confirmed `usb2dev off-0`. A soft disconnect still leaves a PHY client. |
| Supply | With GPIO48 high and the verified baseline, prepare `50=03`, confirm LDO code `40=73`, read back `20=01` and select bypass `20=03`. Check orientation and fault state throughout. |
| Accessory handshake | Repeat GetInterface. State `73 80 00 c0 00 87`, Power `70 c0 00`, ACK `71 93`, state `73 c0 00 c0 00 67`. Wait 125 ms before host entry. |
| Select PHY | Apply host tunables `27373b53 / 00020c44` and clear signal bits 4, 5 and 1. With no bound controller select client 4. Zero TRIM, pulse reset for 20 µs, wait about 1 ms and step trim through `388 / 2388 / 388` with 10 µs gaps. |
| Configure host | At complex offset `0x24` change only mask `0x1e000` to `0x1a000`. The word changed from `0x1044f` to `0x1a44f`. Bind EHCI followed by OHCI. The integrated switch keeps these temporary root hubs awake. |
| Observe | Look for a high-speed hub and the downstream keyboard. In the minute-long run the keyboard stayed configured for about 58.3 s. The sampled press and release were 885 ms apart. |
| Stop | Request `70 80 00` when still attached. Check the original IDBus state. Turn FAN off, disconnect ACC and verify both even after an ACK failure. When `50` stayed at `03` after OFF, a reset restored `00/01/73/7b/0d`. The lab held reset for 60 ms and waited another 60 ms after release. |
| Return | Remove OHCI then EHCI, restore the original increment field and device client, release the PHY, clear DX, restore GPIOs and rebind DWC2. Restore the configfs gadget and network settings. |

The Linux switch implements a narrow manual policy. In the reviewed
`IOAccessoryManager::configureUSBModeGated` path, automatic nine-pin
configuration resolves to raw mode 0 in the case examined. Explicit modes
2, 3 and 6 can lead to local USB2 host handling. The actual live choice
made by iOS for this unit remains unknown. These identifiers belong to
a different interface from the PHY service level and FAN mode.

## 5. Reproducing the integrated path

Use a RAM payload with [m1n1#56](https://github.com/OrchardLinux/m1n1/pull/56)
and [m1n1#57](https://github.com/OrchardLinux/m1n1/pull/57) plus
[linux#559](https://github.com/OrchardLinux/linux/pull/559). The bus
change preserves `smc-i2c1` during pruning. All successful lab runs had
host streams 1 and 2 prepared. Whether the early loader mappings are
necessary once Linux takes over the DART needs a separate boot.

Use an independent console. Ensure no session manager will rebind the
gadget mid-test. Record the gadget's original UDC and USB network
configuration. The integrated driver checks for an unclaimed, idle
gadget and handles DWC2 unbind and rebind itself. See
[the kernel guide](https://github.com/smbdsbrain/linux/blob/92498542e1d1155c6e61a6b97ec1a331fa929ab3/Documentation/usb/apple-t8020.rst)
for the lifecycle. A software timeout cannot protect against a total
kernel lockup.

The driver is the `apple-t8020` module. Load it before the first session;
a payload that carries the module loads it through coldplug. Until it is
loaded there is no role switch and the port stays in device mode. Two
sessions of the integrated series on 2026-12-23 enumerated `214b:7260`
and `beef:feed` this way, and the second recorded three left Shift press
and release cycles on the keyboard event node.

For a RAM payload with a configfs gadget named `payload`, the following
example requests up to 15 seconds. It leaves the configfs functions intact.
The gadget directory carries the payload directory's name, so adjust it
for other payloads. Keep the charger connected throughout. Run it from
Wi-Fi or a local terminal.

```sh
#!/bin/sh
set -eu
role=/sys/class/usb_role/apple-t8020-role-switch/role
cfg=/sys/kernel/config/usb_gadget/payload/UDC
modprobe apple-t8020 || true
test -e "$role"
udc=$(cat "$cfg")
test -n "$udc"
test "$(cat "$role")" = device
test "$(cat "/sys/class/udc/$udc/state")" = "not attached"
restore() {
    trap - EXIT HUP INT TERM
    printf 'device\n' >"$role" || echo "Check the kernel log for recovery errors" >&2
    test "$(cat "$role")" = device || exit 1
    test -d "/sys/class/udc/$udc" || exit 1
    if test -z "$(cat "$cfg")"; then
        printf '%s\n' "$udc" >"$cfg"
    fi
    test "$(cat "$cfg")" = "$udc"
}
trap restore EXIT
trap 'exit 1' HUP INT TERM
printf '\n' >"$cfg"
test -z "$(cat "$cfg")"
printf 'host\n' >"$role"
i=0
while test "$i" -lt 15 && test "$(cat "$role")" = host; do
    if test "$i" -eq 3; then
        lsusb
        cat /proc/bus/input/devices
    fi
    sleep 1
    i=$((i+1))
done
```

Check the saved USB interface configuration after rebinding. Reapply its
link state and address if necessary. For input validation, identify the
keyboard event node by USB path. Sample only `KEY_LEFTSHIFT` while pressing
and releasing it. Do not assume a fixed event number. If the role becomes
`none`, the UDC is absent or a power recovery error appears, disconnect the
adapter and inspect the log before another attempt.

The driver has a one-minute limit and an independent reset timer. It
rejects sleep during the session. Automatic attach policy, permanent host
operation, sustained charging, unpowered accessories, storage, other
Digital IDs and direct OHCI devices remain open.

## 6. Lab provenance and earlier observations

Measured on a physical iPhone XS (d321, iPhone11,2), native Linux host (Ubuntu 22.04), tethered RAM
boot only. Base: orchard `v0.4.5` (`ba02c55c`), linux `6f022a99` (`7.3.0-rc1-orchard-apple-16k`,
linux#249 in), m1n1 `6647745` (m1n1#4 in). The initial measurements below predate the successful
host client experiment. The phone used local lab changes on top of these bases.
No firmware restore was involved.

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
  The OHCI driver enters **autostop** on an empty bus (`ohci-hub.c`).
- Holding runtime PM active and HCFS=Operational: control `0x83`→`0x80`, fmnumber `0x822`→`0xC0C`
  in 1 s — frames advance, the controller is clocked and running. The earlier "functional clock off
  after probe" conclusion is **disproven**.
- Late EHCI register reads via devmem bus-fault (SError) even with runtime PM active; do not poll
  EHCI MMIO after probe. The OHCI registers are readable.

Of 20 archived trials, six reached external HID enumeration, 13 ended
with root hubs only and one incomplete SystemInfo attempt was stopped
and restored. This was a sequence of different experiments. It cannot
be used to estimate a success rate for the final procedure.
