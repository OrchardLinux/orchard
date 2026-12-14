# The buttons

Every system built on Orchard gets the device's buttons from its first boot,
with or without a desktop: `orchard-buttons`, a small static program in the
platform layer (`/usr/lib/orchard/orchard-buttons`, built with the static
tools from `boot/initramfs/recovery/orchard-buttons.c`, for arm64 and ARMv7).

| Button | Screen lit | Screen off |
|---|---|---|
| Power (press) | asks every session to lock (`loginctl lock-sessions`, where logind runs), then turns the screen off | turns the screen on |
| Home (press) | shows or hides the touch keyboard ([keyboards.md](keyboards.md)) | turns the screen on |
| Volume Up / Down (press, and while held) | one step of the speakers' volume | the same |
| Both volume buttons together | also show or hide the touch keyboard: on every board, Home button or not; the second press's step takes back the first's | the same |

- Home is Apple's Home button (`KEY_HOMEPAGE`); a keyboard's Home key
  (`KEY_HOME`) only wakes a dark screen.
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
- The volume is the board's playback volume control, the same way on every
  board: the speakers' hardware volume where they have one, else a software
  volume orchard puts in the speakers' ALSA default device (below). It goes
  between silence and the highest level orchard sets (never louder), in steps
  of 5 % over the 50 dB below that level. The platform layer lists every
  board's control in `/usr/lib/orchard/speaker-volume`, written from orchard's
  UCM profiles and, for the cards that have none, `system/speakers.toml`.

## The speakers' volume on every board

Where the speakers have a hardware volume, the volume keys step it, up to the
level the board's UCM profile sets (or 0 dB for a card without a profile).
Speakers without one (amplifiers with a fixed gain or none) get a software
volume: the platform layer writes `/usr/share/alsa/cards/DRIVER.conf`, which
alsa-lib reads for every card of that driver, and a speaker card's `default`
device plays through a softvol PCM whose control, `Speaker Software Playback
Volume` (0 to 255, 0.2 dB a step, 255 at 0 dB), the volume keys step. Any
other card of the driver keeps alsa-lib's own default. `orchard-buttons`
creates that control as alsa-lib does when nothing has played yet, and
alsa-lib takes it as its own; `alsactl` keeps it across restarts where
alsa-utils is installed.

| Speakers | Boards | Volume the keys step |
|---|---|---|
| CS42L81 | iPad Air, iPad 5 | `Speaker Playback Volume`, up to the profile's -6 dB |
| CS42L63 | iPad 2, iPad 3 | `Master Playback Volume` (iPad 2 up to its profile's -14 dB, iPad 3 up to 0 dB) |
| CS35L19 | iPhone 5s, 6, 6 Plus, 6s, 6s Plus, SE; iPhone 5, 5c; iPad mini 1, 2, 3 | `Speaker Volume` (Left and Right on the iPad minis), up to 0 dB |
| no hardware volume | iPad 6, 7, 8; iPad Air 2; iPad mini 4; iPad Pro 9.7, 12.9 (2015), 10.5, 12.9 (2017), 2020; iPhone 7, 7 Plus, 8 Plus, XR, XS, XS Max | software volume |

The iPhone XR, XS and XS Max have a `Top Speaker Volume` for the earpiece
speaker only; the bottom one has none, so the pair gets the software volume.
Boards whose kernel has no speaker card yet (among them the iPhone 4S, 8,
X and 11, the iPad 4, iPad mini 5, iPad Air 3, the Apple TVs and the iPods)
have no volume to step.

A sound server is not affected and stays the one in charge of its volume:
PipeWire opens the speakers through the UCM profile, past this default
device, so the software volume never applies on top of PipeWire's own; and
the default device pipewire-alsa installs for plain ALSA programs replaces
alsa-lib's. Under PipeWire the volume keys belong to the desktop (below);
where `orchard-buttons` still runs, it steps only the console's software
volume, which PipeWire does not play through.

Plain ALSA programs play to card 0's default device. On a board with more
than one card (speakers, microphones, headphones), which card is card 0 is
not fixed; `aplay -D default:CARD=Speakers` (the card id of most speaker
cards) picks the speakers' default device whichever it is.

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
