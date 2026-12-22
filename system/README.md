# System defaults

What orchard puts into every installed system, next to the kernel, DTBs and
modules of its platform (the platform layer, `orchard.image.platform`):

- `regulatory/`: the public wireless regulatory database and its upstream
  signature, which cfg80211 reads before Wi-Fi comes up;
- `linux-firmware/`: redistributable firmware from
  [linux-firmware](https://git.kernel.org/pub/scm/linux/kernel/git/firmware/linux-firmware.git),
  one pinned commit, each file checked against `source.json` (size and
  sha256). A platform names what its boards need in `platforms/<platform>.toml`
  (`[firmware] public`), by the name the kernel requests under
  `/usr/lib/firmware`; `source.json` maps each name to its file (a WHENCE
  `Link:` is installed as the file itself under the linked name) and its
  licences, which go with it under `/usr/share/licenses/orchard-linux-firmware/`
  beside the WHENCE lines that name them (`WHENCE` here). A new board adds its
  file and a line. Firmware that can't be redistributed comes from the
  device's firmware recipe instead (docs/firmware-recipes.md);
- `defaults/`: hardware defaults under `/usr/lib`, such as NetworkManager
  leaving orchard's USB gadget link alone, the battery gauge's poll
  interval, and the udev step that gives a Wi-Fi interface still showing
  the firmware's placeholder address this unit's own
  (`usr/lib/orchard/wifi-address`), and systemd-logind leaving the buttons
  alone (`usr/lib/systemd/logind.conf.d/50-orchard-buttons.conf`): a press
  of the power key, or of a keyboard's reboot, suspend or hibernate key,
  never shuts the system down, reboots or suspends it, so USB serial and SSH
  stay up. The system's own button handling decides what a press does.

- `usr/lib/orchard/screens.json` (written by the platform layer, not kept
  here): every board's screen, under the board's
  device tree compatible. `scale` is the scale the screen starts at
  (physical pixels per point): the value tested on the devices (Omarchy A's
  panel table) where that names the panel, else Apple's artwork scale;
  `source.scale` says which. The boot entries give a screen of scale 2 or
  more the large console font, and a desktop takes it as its scale. `width`
  and `height` are the panel's physical pixels, held upright. The Plus
  phones start at 2.5; Apple draws them at 3x (`artwork_scale`) and shrinks
  the picture to the 1080x1920 panel, a real ratio of 2.6087
  (`pixels_per_point`). `corner_radius` is in points (`scale` physical pixels each);
  `outline` is the lit area as an SVG path in physical pixels, held upright,
  y down. `notch`, where the screen has one, is the notch's `left` and
  `right` ends on the top edge and its `bottom`, in the same physical
  pixels, worked out from that outline (the straight runs of its top edge
  either side of the notch). The rest comes from Apple (the device tree's
  `artwork-scale-factor` and `display-corner-radius`, or for the older
  32-bit boards the scale of the boot logo their IPSW holds, Xcode's
  simulator profiles and framebuffer masks) through
  `devices/<board>/screen.json` (`tools/catalog/generate screens`). Every
  board with a screen has an entry; `width` and `height` are absent where
  Apple's data in reach gives no panel size. An entry without
  `corner_radius` or `outline` is a plain rectangle. The Apple TVs have no
  entry: their picture is the connected display's.

- `usr/lib/orchard/orchard-buttons` (the static tools' build, carried by the
  platform layer) with its systemd unit, generator and OpenRC script: Power,
  Home and the volume keys on every system ([docs/buttons.md](../docs/buttons.md)).
  `usr/lib/orchard/speaker-volume` (written by the platform layer from the
  UCM profiles and `speakers.toml`) names every speaker card's volume control
  it steps: the hardware one, or the software one below.

- `usr/lib/orchard/orchard-smart-connector` (the static tools' build, carried
  by the platform layer) with its systemd unit, generator and OpenRC script:
  keyboard cases on the Smart Connector of the iPads whose device tree
  describes its controller ([docs/keyboards.md](../docs/keyboards.md)).

- `usr/share/alsa/cards/DRIVER.conf` (written by the platform layer): the
  software volume of speakers without a hardware one, a softvol PCM in the
  speaker card's ALSA default device, so plain ALSA programs on a console
  play through the volume the keys step. PipeWire plays past it
  ([docs/buttons.md](../docs/buttons.md)).

- `speakers.toml`: the speaker cards that no UCM profile describes, with the
  kernel's volume controls, or the PCM that gets the software volume.

- `usr/lib/orchard/buffyboard` (the static tools' build, carried by the
  platform layer) with `defaults/usr/bin/orchard-keyboard`, its systemd unit,
  generator and OpenRC script and its licences
  (`usr/lib/orchard/licenses/buffyboard/`): the touch keyboard on the
  console; and `defaults/usr/bin/orchard-pair`, which pairs a Bluetooth
  keyboard with the distribution's BlueZ ([docs/keyboards.md](../docs/keyboards.md)).
  Orchard's commands are the one exception to `/usr/lib`: they go on every
  system's PATH as `/usr/bin/orchard-*`.

- `defaults/usr/share/wireplumber/`: a place for WirePlumber fragments, which
  WirePlumber reads from `/usr/share` but not from `/usr/lib`; there is none
  yet.

Defaults live only under `/usr/lib`, apart from the UCM profiles and
WirePlumber fragments, which their readers only look for under `/usr/share`.
A distro changes them the usual way, with a file of the same name under
`/etc`. Everything else in a root image is the distro's: packages, users,
services, power and desktop policy.
