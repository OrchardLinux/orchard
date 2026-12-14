# The buttons

Every system built on Orchard gets the device's buttons from its first boot,
with or without a desktop: `orchard-buttons`, a small static program in the
platform layer (`/usr/lib/orchard/orchard-buttons`, built with the static
tools from `boot/initramfs/recovery/orchard-buttons.c`, for arm64 and ARMv7).

| Button | Screen lit | Screen off |
|---|---|---|
| Power (press) | asks every session to lock (`loginctl lock-sessions`, where logind runs), then turns the screen off | turns the screen on |
| Home (press) | nothing | turns the screen on |
| Volume Up / Down (press, and while held) | one speaker volume step | the same |

- It acts on the press, in this one process: a lock or a volume change never
  waits for a busy or hung program. Holding Power does nothing more.
- No button ever shuts down, restarts or suspends. Orchard's logind settings
  leave those keys alone too.
- It never grabs an input device: anything else that reads the keys still
  sees them. It reads every input device with Power, Home or a volume key
  (`gpio-keys`, the Apple SMC's, a keyboard), also those plugged in later.
- The screen goes off the console's way, with no compositor needed: every
  backlight off (`bl_power`, brightness 0; the level comes back on wake) and
  the framebuffer consoles blanked (`FBIOBLANK`). DRM's console ignores the
  blank while a compositor holds the display.
- The volume is the speakers' hardware volume control that orchard's UCM
  profile of the board sets, between silence and the level the profile sets
  (never louder), in steps of 5 % over the 50 dB below that level. The
  platform layer lists them in `/usr/lib/orchard/speaker-volume`, written
  from the profiles. Speakers that have only software volume (the iPad 6
  and 7, the iPhones) have no control there: their volume is the sound
  server's.

## Enabled everywhere

- systemd: `orchard-buttons.service`, which
  `orchard-buttons-generator` adds to `multi-user.target` at every boot (the
  platform layer holds no links). Its log: `journalctl -u orchard-buttons`.
- OpenRC: the layer's `/usr/lib/orchard/openrc/orchard-buttons`; a
  distribution links it as `/etc/init.d/orchard-buttons` and adds it to the
  default runlevel. Its log: `/run/orchard-buttons.log`.

## A desktop that handles the buttons itself

Only one program may act on a button. A desktop that handles them steps the
platform service aside in one of two ways:

- It masks the unit in its root
  (`/etc/systemd/system/orchard-buttons.service -> /dev/null`), and its own
  button service declares `Conflicts=orchard-buttons.service`. Omarchy A does
  both for omarchy-powerd.
- It holds logind's standard `handle-power-key` block inhibitor, as GNOME and
  KDE do: while one is held, `orchard-buttons` does nothing on any button.
