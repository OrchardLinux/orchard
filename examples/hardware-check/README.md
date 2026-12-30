# hardware-check

A RAM-only system that checks what a device offers and writes a report you can
send back. It works on every Orchard device: each check looks at what is
present first, and what the device doesn't have is reported as SKIP, not FAIL.
The RAM session keeps internal volumes unmounted and sets NVMe, ANS1 and SFTL
block devices read-only (SFTL on every 32-bit board with FMI flash): a uevent hook fences each one as it is registered and a
watcher re-checks them once a second, including later partitions. Failures are
warned on the console and in `/run/storage-fence.warn`; verify the flags before
accessing storage.
Besides BusyBox it carries `sfdisk`,
which reads and writes GPT partition tables, and `orchard-warm-restart`, which
restarts the session into another kernel without DFU
([fast restart](../../docs/bring-up/fast-restart.md#ram-sessions-spin-table-parking-and-orchard-warm-restart)).

## Run it

```sh
orchard run hardware-check               # builds what is missing, then boots
orchard shell                            # or: screen /dev/cu.usbmodem* 115200
```

`orchard run hardware-check` needs no checkout: it builds the newest dev build's
copy of this example. In a checkout, `orchard run ./hardware-check` (or
`orchard run` in this directory) builds yours.

At the shell, run `hardware-check`. It takes about three minutes and checks:

- storage (a 1 GiB NVMe read, or a 4 KiB read on P105);
- PCIe devices and their drivers;
- Wi-Fi: firmware load, scan, association, DHCP, the gateway, a timed download;
- the Bluetooth controller: registered, its firmware line, no HCI timeout;
- accelerometer and gyroscope: readable, and 1 g in total at rest;
- the battery gauge and other power supplies;
- display and backlight;
- the GPU: driver bound to the device tree's GPU node, a render node, its
  firmware, and that it powers down (runtime suspend) while nothing uses it;
- the kernel log (IOMMU faults, NVMe timeouts, warnings, oopses).

For storage alone, run `hardware-check storage`. On P105 it waits up to
60 seconds for the SFTL disk. Before and after the read it checks that the disk
and each registered partition are read-only and absent from this session's mount
table, using kernel device numbers to recognize mount aliases. An inaccessible
node, a mount (including a read-only mount), a changed device set or a short
read fails the check.

Then, if you want: `hardware-check touch`, `hardware-check keys` and
`hardware-check charge` (plug chargers in and out). `hardware-check wifi` runs
only the Wi-Fi checks. `hardware-check motion` prints the accelerometer and
gyroscope for 20 seconds while you turn the device, which shows the axis that
carries gravity in each position. `hardware-check bluetooth` runs only the
Bluetooth check and waits longer for the controller. The report never has the
controller's address. `hardware-check gpu` runs only the GPU check and waits
longer for the driver to bind.

The report is `/run/hardware-check.txt`, the kernel log `/run/dmesg.txt`. With USB
networking up (the host gets 172.16.42.2), both are at `http://172.16.42.1:8080/`.

[`orchard.toml`](orchard.toml) asks for the booted board's firmware and the kernel
modules. `orchard run` reads the firmware from Apple's restore image the first
time (about 40 MB, by byte range) and keeps it in Orchard's private cache; it is
added for the board you boot and never written to this directory. The image
loads the modules for the devices it finds. Its `tools` names the static tools
the checks use: Dropbear for SSH, `iw` and `wpa_supplicant` for Wi-Fi,
`sfdisk` for the partition table ([Removing iOS](../../docs/remove-ios.md)), and
`orchard-warm-restart` to boot another kernel without a new DFU round.

## Wi-Fi

For the association test, create `rootfs/etc/wpa_supplicant.conf` (WPA2):

```
network={
	ssid="your network"
	psk="your passphrase"
}
```

For a timed, checksummed download, create `rootfs/etc/hardware-check.conf`:

```sh
DOWNLOAD_URL=http://192.168.0.10:8000/10MB.bin
DOWNLOAD_SHA256=<sha256 of that file>
```

The download runs five times, each stopped after 60 s; a file of about 10 MB
keeps the check short.

Both files stay local: `.gitignore` keeps them out of git. Without them, those
checks are skipped. With `wpa_supplicant.conf` in the image, the Wi-Fi checks
also run by themselves at boot; their report is at the same address when they
finish.
