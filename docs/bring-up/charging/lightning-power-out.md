# Power out of the Lightning port

Can a Lightning iPad or iPhone power a USB keyboard through a plain
USB-C-to-Lightning (or USB-A-to-Lightning) charging cable? No.

- **No 5 V out on the power pins.** The chargers only take power in: the
  D2365's charger registers ([pmic-d2365.md](pmic-d2365.md)) have input
  limits and battery state, and no boost, reverse or OTG mode; none of the
  Apple charger, PMIC, regulator or role-switch drivers in OrchardLinux/linux
  has one. The Tristar only senses VBUS (status register `0x0c` bits 0-1,
  `apple_tristar_accessory.c`; the 5.5 V check in `apple_tristar_charger.c`).
- **A charging cable keeps the device a USB device.** Its ID chip reports a
  charge-and-sync cable, and its USB-C end gets VBUS only from the other side;
  the ACC pins go to the cable's ID chip, so accessory power never reaches the
  keyboard. Forcing host mode in software would still leave the keyboard
  without power.
- **What the device can power: the ACC pin.** A low-voltage accessory supply
  (PMIC LDO5 on the A8-A10, `function-acc_pwr` in Apple's device tree, about
  3.3 V; the FAN53740 regulator on the A12, [../usb-host-a12.md](../usb-host-a12.md)),
  switched on for an accessory that identifies itself. The Lightning to USB
  Camera Adapter (digital ID `11 f0`) turns it into USB power for a small
  device and puts the iPad or iPhone in host mode
  (`apple_tristar_accessory.c`, `apple-s8000-tristar-route.h`).

For a USB keyboard: the camera adapter, on boards whose `usb_host` works
(`devices/<board>/device.toml`). For a device that draws more, the adapter
with its own power input (the USB 3 Camera Adapter) or a powered hub behind
it; that power also charges the device. Without an adapter: a Bluetooth
keyboard (`orchard-pair`), or the touch keyboard on the console
([../../keyboards.md](../../keyboards.md)).

Sources: OrchardLinux/linux `main` (`drivers/power/supply/apple_tristar_*`,
`drivers/power/supply/apple_d2365_charger.c`, `drivers/usb/roles/apple-s8000-*`)
and this directory; read 2026-12-14. Apple's own binaries were not read again
for this note.
