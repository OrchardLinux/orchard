# Removing iOS

The installer puts Linux next to iOS. On a device with little storage you can
give Linux the whole disk instead: remove iOS first, then install as usual.

This erases iOS and everything on the device. To go back to iOS, restore the
device with Finder on a Mac or Apple Devices on Windows.

It applies to devices with a 64-bit chip, A7 and later, whose disk has a GPT
partition table. The 32-bit devices (A5, A6) keep iOS's own partition map; this
page doesn't apply to them.

## 1. Start a RAM session

Put the device in DFU mode, then:

```sh
orchard run hardware-check && orchard shell
```

This starts Orchard's [hardware-check](../examples/hardware-check/) system from
RAM and opens its root shell. Nothing needs to be installed on the device. The
session sets every internal disk read-only as it appears (`blockdev --setro`);
nothing is mounted.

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

```sh
sfdisk -l /dev/nvme0n1
```

shows the partition table, usually a single `Apple APFS` partition that fills
the disk. Lift the read-only flag on the disk, then delete every partition on
it:

```sh
blockdev --setrw /dev/nvme0n1
sfdisk --delete /dev/nvme0n1
sfdisk -l /dev/nvme0n1
```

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
