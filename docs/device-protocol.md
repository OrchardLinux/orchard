# Device protocol v1

The recovery exposes `orchard-device` with three operations. Installing does not
go through it: the install script (`boot/initramfs/install/install_device.py`)
is copied to the recovery and run over SSH.

## Ownership

- Host: device confirmation, USB boot transport, release and cache resolution,
  Apple firmware acquisition, target selection, password and PIN prompts, the
  install script and its plan.
- Recovery: its live device and boot identity, SSH key authorization, and
  bringing internal storage up read-only at boot (`/run/orchard/storage-ready`).
- Private bundle: exactly the device firmware data plus `mixin.json`; the
  install script writes it to the installed root's `/usr/lib/firmware`,
  readable by everyone, except the files `mixin.json` lists as `private`
  (the phone's own files, a recipe's `unit` section): those are root's
  alone, `0600` in a `0700` directory of their own.

## USB identity

Installed systems present Apple's vendor ID 0x05ac with product ID
0x1014, one macOS lists among the devices it grants 2400 mA, and the
interface-association device class (0xef/2/1), so a Mac charges the tablet
at full speed; the charger still caps any grant at the board's maximum. Hosts
treat 0x1014 as an installed system only with an Orchard serial (below), since
real Apple hardware uses that ID too. Older installed systems use 0x4145; RAM
payloads keep 0x4144.

Installed-system and standard RAM gadgets use `BOARD:<profile> ID:<hash>` as
their USB serial number. The ID is the first 12 hex characters of SHA-256 over
`orchard-` followed by the device-tree `serial-number` without NUL
padding. It identifies the unit across boots without publishing the hardware
serial. No descriptor changes per boot, so macOS can retain accessory approval.

A board whose firmware puts no `serial-number` into the tree (the 32-bit
iPads, the Fire TV Stick) goes by the device id the computer gave its install
system (`install/ecid`): 12 hex digits as they are (the computer's id for a
MediaTek unit, made from its ME_ID), any other value (an ECID) as the first 12
hex characters of SHA-256 over `orchard-ecid-` and the ECID in lowercase hex
without leading zeros. The install system says that `ID:` and keeps it in
`/run/orchard/unit-id`; the finishing program writes it into the root's
`/etc/orchard/unit-id`, and every later boot of the installed system says the
same `ID:` (`ORCHARD_UNIT_ID` names the file for `usb-identity`). A system
installed before this, or a tree with neither, warns and retains the legacy
`BOOT:` identity to keep rescue USB available; those still need approval each
boot.

For RAM sessions, ACM returns `/proc/sys/kernel/random/boot_id` and the SSH
host public key together on every connection. The host validates the boot ID
and pins that boot's key. Installed systems use their persistent SSH keys and
do not allocate per-boot host state. Recovery keeps its existing
`ECID:`/`BOOT:` serial and bootstrap/status checks. The install gadget prefixes
its ECID to the same stable `BOARD:`/`ID:` identity, so the host knows the unit
even when it came in DFU mode (which shows no serial number), and keeps that
identity through the install-to-system handoff. Its per-boot `BOOT:` identity
remains the fail-open fallback for an older platform initrd or a tree without
`serial-number`.

## Operations

`orchard-device OPERATION [BASE64_JSON]`; requests may include `protocol: 1`.

| Operation | Request | Result |
|---|---|---|
| `bootstrap` | public key, profile, ECID, boot ID (over USB serial) | Authorizes the key in RAM, starts the SSH daemon, returns the pinned host key and endpoint. |
| `status` | none | Release, profile, ECID and boot ID. |
| `start` | root and boot partition PARTUUIDs | Right after an install: PID 1 switches into that root if its boot entry boots the running kernel, so the first start needs no second DFU boot. A failed check leaves the recovery running, with the reason in `/run/orchard/start.log`. |

Stdout is newline-delimited JSON with `protocol: 1`: one `result`, or an
`error` with `retry: false`.

## Install script

`install_device.py inspect` reports the partition layout as a `layout` event.
`install_device.py run PLAN.json < ROOTFS` checks the live table against the
plan, writes only what the plan names and reports each step as a JSON event,
also in `/run/orchard/install.log`. A lost connection means an unknown
outcome: run `orchard install` again, which starts from a fresh `inspect`.
