# Removing iOS

The installer puts Linux next to iOS. On a device with little storage you can
give Linux the whole disk instead: remove iOS first, then install as usual.

This erases iOS and everything on the device. To go back to iOS, restore the
device with Finder on a Mac or Apple Devices on Windows.

The installers offer this themselves on the A7 to A11 devices: "Use the whole
iPad instead" on the split screen (the terminal installer asks), confirmed
with "Erase iPadOS". They delete iOS's partitions as this page does, keep the
table, and start the device with the ibss route, the one route that starts it
without iOS. This page is the manual way, for the other devices.

> **Back up Touch ID calibration (`FSCl.bin`) before erasing iOS (A8–A10):**
> Whether you use the installer's "Use the whole iPad instead" option or the
> manual steps below, if you plan to use Touch ID under Linux on a device that
> needs per-unit factory calibration (`FSCl.bin`), back it up from iOS's
> unencrypted APFS `Hardware` volume **before** erasing iPadOS/iOS. In a RAM
> session (or with the APFS partition still intact), mount the APFS `Hardware`
> volume read-only (for example with `apfs-fuse` or `fsapfsmount`) and copy
> `FSCl.bin` off the device to your host. Once APFS is deleted, factory
> calibration can only be recovered by restoring iOS first.

It applies to devices with a 64-bit chip, A7 and later, whose disk has a GPT
partition table. The 32-bit devices (A5, A6) have iOS's own partition map,
LwVM, and need no manual steps: the installer's "Erase iOS" gives Linux the
whole disk in one run. It writes a new LwVM table that holds the Linux root
and its boot partition alone. iOS comes back only by a restore through Finder
or Apple Devices, and such a device starts only from pwned DFU mode.

An older iOS can leave a 64-bit device's disk with its LwVM table and no GPT:
iOS 9.1 does on the iPad Air (`asp0n1`), so step 3 has no partitions to
delete. One owner installed on such a disk this way
([#1005](https://github.com/OrchardLinux/orchard/issues/1005)): they started
hardware-check in RAM with `--ibss`, paused the storage fence as in step 3,
wrote an empty GPT to `asp0n1` with `sfdisk`, then installed Omarchy A on the
whole disk. This erases everything on the device.

## 1. Start a RAM session

Put the device in DFU mode, then:

```sh
orchard run hardware-check && orchard shell
```

This starts Orchard's [hardware-check](../examples/hardware-check/) system from
RAM and opens its root shell. Nothing needs to be installed on the device. The
session sets every internal disk and partition read-only (`blockdev --setro`)
the moment the kernel registers it (uevent helper), and a watcher re-checks all
of them once a second, verifying with `blockdev --getro`. Nothing is mounted.
Disks that appear late or are re-registered (for example after a controller
reset) are covered by the same two mechanisms, but a node can be writable for a
moment. Any failure is printed on the serial console and the USB shell and
appended to `/run/storage-fence.warn` (cleared each time the fence resumes after a pause). Before you touch storage, check:

```sh
ls /run/storage-fence && cat /run/storage-fence.warn 2>/dev/null
for d in /sys/class/block/nvme* /sys/class/block/asp*; do
    [ -e "$d" ] && echo "${d##*/} $(blockdev --getro /dev/${d##*/})"
done
```

`/run/storage-fence` exists only while every disk reads `1`.

## 2. Find the disk

```sh
cat /proc/partitions
```

The disk iOS lives on is the first namespace of the storage controller:

- `nvme0n1` on A9 and later (NVMe), its partitions `nvme0n1p1`, `nvme0n1p2`, …;
- `asp0n1` on A7, A8 and A8X (ANS1), its partitions `asp0n1p1`, ….

The other namespaces (`nvme0n2`, `asp0n2` and so on) hold Apple's firmware
data. They stay as they are. The examples below use `nvme0n1`; use `asp0n1` on
an A7 or A8 device.

## 3. Delete the iOS partitions

> **Reminder (A8–A10 Touch ID):** Make sure you backed up `FSCl.bin` from the
> APFS `Hardware` volume (see the note at the top of this page) before deleting
> the APFS partition.

```sh
sfdisk -l /dev/nvme0n1
```

shows the partition table, usually a single `Apple APFS` partition that fills
the disk. Suspend the automatic fence, lift the read-only flag on the disk,
then delete every partition on it. During this step all internal disks can be
writable; do not access other namespaces:

```sh
rm -f /run/storage-fence-paused
touch /run/storage-fence-pause
i=0
while [ ! -e /run/storage-fence-paused ] && [ "$i" -lt 10 ]; do sleep 1; i=$((i + 1)); done
blockdev --setrw /dev/nvme0n1
sfdisk --delete /dev/nvme0n1
sfdisk -l /dev/nvme0n1
rm /run/storage-fence-pause
```

Removing the old acknowledgement first and then waiting for a new one confirms
that an in-progress fence scan has finished. The wait ends after at most ten
seconds; without an acknowledgement the watcher isn't running, and only a
disk that appears again would be set read-only after `blockdev --setrw`.
If you abort the procedure, remove `/run/storage-fence-pause` first
(`rm -f /run/storage-fence-pause`); the pause file lives in RAM, so a reboot
also clears it. After removing it, wait a few
seconds, then check that `/run/storage-fence` exists and that `blockdev --getro`
prints `1` for each disk and partition before relying on the fence again.

The last command shows an empty table. Keep the table itself: the installer
needs a GPT, and an empty one is what it treats as a clean disk.

## 4. Install

Run your distribution's installer as usual, for example
[Omarchy A](https://github.com/OrchardLinux/omarchy-a#install). There is no
storage to split: at **Next, make room**, choose **Skip this step** (the
command-line installer asks the same). The installer never touches a
partition that isn't Linux, and here none is left: it puts the boot partition
at the start of the disk and gives the system the rest.

## Starting the device afterwards

There is no iOS to start any more: started on its own, the device stops in
recovery mode. Launching works as before: put it in DFU mode and run
`orchard launch`, or use the Orchard app.
