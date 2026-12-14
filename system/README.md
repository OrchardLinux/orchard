# System defaults

What orchard puts into every installed system, next to the kernel, DTBs and
modules of its platform (the platform layer, `orchard.image.platform`):

- `regulatory/`: the public wireless regulatory database and its upstream
  signature, which cfg80211 reads before Wi-Fi comes up;
- `defaults/`: hardware defaults under `/usr/lib`, such as NetworkManager
  leaving orchard's USB gadget link alone, the battery gauge's poll
  interval, and the udev step that gives a Wi-Fi interface still showing
  the firmware's placeholder address this unit's own
  (`usr/lib/orchard/wifi-address`).

- `usr/lib/orchard/screens.json` (written by the platform layer, not kept
  here): every board's screen that Apple's data describes, under the board's
  device tree compatible. `scale` is Apple's artwork scale (physical pixels
  per point, a whole number); the boot entries give a screen of scale 2 or
  more the large console font, and a desktop takes it as its scale. `width`
  and `height` are the panel's physical pixels, held upright. Where the
  panel is not points times scale, `pixels_per_point` holds the real ratio:
  the Plus phones draw at 3x and shrink it to their 1080x1920 panel
  (2.6087). `corner_radius` is in points (`scale` physical pixels each);
  `outline` is the lit area as an SVG path in physical pixels, held upright,
  y down. `notch`, where the screen has one, is the notch's `left` and
  `right` ends on the top edge and its `bottom`, in the same physical
  pixels, worked out from that outline (the straight runs of its top edge
  either side of the notch). All come from Apple (the device tree's
  `artwork-scale-factor` and `display-corner-radius`, Xcode's simulator
  profiles and framebuffer masks) through `devices/<board>/screen.json`
  (`tools/catalog/generate screens`). An entry without `corner_radius` or
  `outline` is a plain rectangle; a board without an entry is one Apple's
  data in reach does not describe (an encrypted or older device tree).

- `defaults/usr/share/wireplumber/`: a place for WirePlumber fragments, which
  WirePlumber reads from `/usr/share` but not from `/usr/lib`; there is none
  yet.

Defaults live only under `/usr/lib`, apart from the UCM profiles and
WirePlumber fragments, which their readers only look for under `/usr/share`.
A distro changes them the usual way, with a file of the same name under
`/etc`. Everything else in a root image is the distro's: packages, users,
services, power and desktop policy.
