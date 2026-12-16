# Keyboards

Every system built on Orchard can be typed on from its first boot, with or
without a desktop: a touch keyboard on the console, Bluetooth keyboards paired
with one command, keyboard cases on the Smart Connector of some iPads, and USB
keyboards where the board's USB host works. The platform layer brings the
first three to every distribution.

## The touch keyboard on the console

`buffyboard`, postmarketOS's framebuffer keyboard
([buffybox](https://gitlab.postmarketos.org/postmarketOS/buffybox)), takes the
bottom of the screen (a third held upright, half held sideways) and types into
the console through a virtual keyboard (uinput); the console shrinks to the
rest of the screen. It is a US terminal layout with Ctrl, Alt, Esc, Tab, the
arrows and a symbols layer.

- **From boot**, on every board with a screen and a touchscreen.
- **Turns with the console** (`/sys/class/graphics/fbcon/rotate`): it starts
  again the new way up within half a second.
- **Scale**: its keys fill its part of the screen on every panel; LVGL's
  sizes follow the board's scale in `/usr/lib/orchard/screens.json`.
- **Hide and show it**, the same on every device and with no hardware
  button: the keyboard's own hide key (the keyboard symbol at the end of its
  bottom row) hides it and leaves a small tab at the bottom edge of the
  screen; the console takes the space above the tab, and a tap on the tab
  brings the keyboard back. From a shell: `sudo orchard-keyboard` (shows it
  if hidden, hides it if shown), `sudo orchard-keyboard show|hide`. Hidden
  stays hidden until shown again or the next boot
  (`/run/orchard-keyboard.hidden`, which the keyboard follows within half a
  second), also when it starts again after the console turns.
- **Never on a desktop.** It does not start where a display manager is enabled
  (`/etc/systemd/system/display-manager.service`) or a desktop masks it or
  adds a drop-in, as Omarchy A does. A desktop started by hand from the
  console takes the screen (`KD_GRAPHICS`): within half a second the keyboard
  stops reading the touchscreen, and comes back with the console.

How: `/usr/lib/orchard/buffyboard` is one static program (buffyboard 3.6.0,
LVGL 9.5.0, libinput, libevdev, mtdev, libudev-zero, inih), built with the
static tools for arm64 and ARMv7 (`boot/initramfs/recovery/build-tools-in-container`,
sources pinned in `upstream.lock`). `buffyboard.patch` adds the hide key (appended
to every layer's bottom row), the tab, and the half-second check of the
console's mode, size and rotation and of the hidden state. That check also
reads back one pixel of the keyboard from the framebuffer: when the console
cleared the whole screen (a getty starting again after a failed login), the
keyboard draws itself again. libudev-zero reads the kernel's own device events
(the patch has buffyboard listen to them; upstream 3.6.0 opens the socket but
never joins the group), so an input device that comes up after the keyboard
started (a touchscreen's pen, which registers once its firmware has booted, a
touchscreen whose driver loads late) is still found, with or without a udev
daemon, and a node already open is never opened twice. Licences:
GPL-3.0-or-later as a whole; `/usr/lib/orchard/licenses/buffyboard/` holds
the notices and texts and names the sources.

Enabled like [the buttons](buttons.md):

- systemd: `orchard-keyboard.service`, which `orchard-keyboard-generator`
  adds to `multi-user.target` at every boot. Its log:
  `journalctl -u orchard-keyboard`.
- OpenRC: the layer's `/usr/lib/orchard/openrc/orchard-keyboard`; a
  distribution links it as `/etc/init.d/orchard-keyboard` and adds it to the
  default runlevel. Its log: `/run/orchard-keyboard.log`.

Both run `orchard-keyboard run`, which starts buffyboard the console's way up
and at the screen's scale.

## Bluetooth keyboards: `orchard-pair`

Each distribution ships its own BlueZ with the `bluetooth` service enabled;
the controller's firmware comes with Orchard's kernel package. The service
starts only where the kernel registered a controller, so boards whose
Bluetooth is missing lose nothing. What works on each board:
`bluetooth_input` in `devices/<board>/device.toml` and
[compatibility.md](compatibility.md).

```sh
sudo orchard-pair            # scan 10 s, pick a keyboard from the list, pair it
sudo orchard-pair ADDRESS    # pair a known address without a scan
```

It lists keyboards first, then other input devices (mice, trackpads, game
controllers). When the keyboard asks for a code, `orchard-pair` shows it:
type it on the keyboard, then Enter. The keyboard is then trusted, so BlueZ
lets it connect again by itself after every boot. `bluetoothctl` stays
there for anything else.

## Smart Connector keyboards

A keyboard case on the iPad's Smart Connector types from boot, on the console
and on every desktop, with nothing to pair. Tested with a Logitech Rugged
Combo 3 on an iPad 8 (J171a): letters, modifiers and the consumer keys
(brightness, media, volume) work, and the keyboard keeps working after
sleep. Which iPads: `smart_connector` in `devices/<board>/device.toml` and
[compatibility.md](compatibility.md). The iPad 8, iPad Air 3 and iPad 9
describe the connector's controller in their device tree; the iPad 7, the
iPad Pros and the iPad mini have none yet or no connector.

`/usr/lib/orchard/orchard-smart-connector`, one static program, does what
iPadOS does on the connector: it resets the controller (Bellatrix, on i2c
through `i2c-dev`), starts the case's keyboard, answers its authentication
and iAP2 handshake, and hands the keyboard to the kernel through `uhid`.
`hid-generic` maps the keys from the case's own HID descriptor, so the
keyboard shows up as an ordinary input device named after the case (for
example "Logitech Rugged Combo 3"); layouts are the desktop's business.
The case's Keyboard Power report, which it sends with the first key after a
pause, is not passed on: otherwise that key would suspend the iPad. The
case's Power key is `KEY_POWER`, as the iPad's own button.

It waits for a case and brings it up when it is attached, and again when the
case is detached and attached or restarts (it then answers every read with
"nothing"). A case nobody types on stays as it is. A failed try is repeated
after 5 s, then twice as long each time, up to 5 minutes; taking the case
off ends the wait, and it starts again as soon as the case is back. Idle it polls the
controller every 20 ms (the controller's interrupt does not reach Linux), at
about 0.3 % of one core on the iPad 8. The protocol, the controller's
registers and the boards: [bring-up/smart-connector.md](bring-up/smart-connector.md).

Enabled like [the buttons](buttons.md), but only where the device tree has a
node compatible with `apple,bellatrix-smart-connector`:

- systemd: `orchard-smart-connector.service`, which
  `orchard-smart-connector-generator` adds to `multi-user.target` at boot on
  those boards. It loads `i2c-dev` and `uhid` first. Its log:
  `journalctl -u orchard-smart-connector` (the case's name and firmware,
  each session's end and why; never a key).
- OpenRC: the layer's `/usr/lib/orchard/openrc/orchard-smart-connector`; a
  distribution links it as `/etc/init.d/orchard-smart-connector` and adds it
  to the default runlevel. Its log: `/run/orchard-smart-connector.log`.

To try it on a kernel without the node, name the controller by hand:
`orchard-smart-connector --bus 0 --address 0x13 --reset gpiochip0:23` (the
iPad 8's i2c2, address and reset line). `--probe-only` resets it and prints
its registers.

## USB keyboards

Through Apple's Lightning to USB Camera Adapter (or a USB-C adapter on
USB-C iPads), on boards whose `usb_host` works. A plain
USB-C-to-Lightning cable cannot power a keyboard:
[bring-up/charging/lightning-power-out.md](bring-up/charging/lightning-power-out.md).
