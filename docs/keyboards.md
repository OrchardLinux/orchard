# Keyboards

Every system built on Orchard can be typed on from its first boot, with or
without a desktop: a touch keyboard on the console, Bluetooth keyboards paired
with one command, and USB keyboards where the board's USB host works. The
platform layer brings the first two to every distribution.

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
console's mode, size and rotation and of the hidden state. libudev-zero reads the
kernel's own device events, so a touchscreen that comes up late (its firmware
loads after boot) is still found, with or without a udev daemon. Licences:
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

## USB keyboards

Through Apple's Lightning to USB Camera Adapter (or a USB-C adapter on
USB-C iPads), on boards whose `usb_host` works. A plain
USB-C-to-Lightning cable cannot power a keyboard:
[bring-up/charging/lightning-power-out.md](bring-up/charging/lightning-power-out.md).
