# Galaxy S5 (SM-G900F, klte) bring-up

| Identity | Value |
| --- | --- |
| Chip | Qualcomm MSM8974 Pro (Snapdragon 801), SoC id 194 |
| Device tree | `samsung,klte`; `qcom-msm8974pro-samsung-klte.dts` |
| Kernel platform | `generic-armv7` |
| Download mode | USB `04e8:685d` (Samsung's download mode, Odin's protocol) |
| lk2nd's fastboot | USB `18d1:d00d` |
| Boot route | `lk2nd` (routes.toml), Android boot image data in `devices/klte/android-boot.toml` |

## How lk2nd gets on the phone

Samsung's bootloader starts whatever Android boot image is in the partition
its PIT names `BOOT`. lk2nd is such an image; once it is there, it offers
fastboot, which the `lk2nd` route starts Linux from (lk2nd's README,
"Installation": `heimdall flash --BOOT lk2nd.img`). Orchard's tools do that
step themselves, with no Heimdall:

1. The phone goes into download mode: off and connected by USB, hold
   Volume Down, Home and Power together; when the warning shows, press
   Volume Up. It enumerates as `04e8:685d`.
2. `orchard install`, `orchard run` or `orchard launch --disk` find it there,
   name the change (lk2nd into `BOOT` in place of Android's kernel: Android
   no longer starts) and wait for `yes` typed, or `--yes`.
3. The chip's pinned lk2nd build (`[lk2nd]` in `chips/msm8974pro.toml`) is
   downloaded once, checked against its SHA-256 and kept in Orchard's cache.
4. Over download mode's protocol (tools `crates/usb/src/odin.rs`, after
   Heimdall's `BridgeManager.cpp`): `ODIN`/`LOKE`, begin session, the
   session's size, the PIT (tools `crates/formats/src/samsung_pit.rs`), whose
   `BOOT` entry must be written by the application processor and be large
   enough; lk2nd goes in file parts, the sequence's end names the partition;
   end of session, restart.
5. lk2nd starts. Holding Volume Down as it starts enters its fastboot, and
   a normal start that finds nothing to boot falls back to fastboot as well
   (lk2nd 23.1 `app/aboot/aboot.c`); the run takes the phone from there by
   the `lk2nd` route.

A phone that already shows lk2nd's fastboot skips all of this. lk2nd does not
replace the stock bootloader (lk2nd's README), and download mode is the stock
bootloader's: whatever is in `BOOT`, the key combination still reaches it, and
the `boot.img` of Samsung's firmware (the AP file) puts Android's kernel back.
