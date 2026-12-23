# Cable and host setups

Which computer, port, adapter, hub and cable get an iPad or iPhone through
the boot chain (DFU, checkm8, download mode, PongoOS or iBSS, Linux), and
which don't. Each row is one setup as one person reported it. Observed
results only: a setup nobody tried gets no row.

## What the reports show

- **Apple's USB-C to Lightning cable fails in every report so far**:
  Apple silicon on macOS and on Asahi Linux, and an Intel iMac on Linux; iPad 6,
  iPad Air, iPad Air 2, iPad mini 2, iPad Pro 12.9-inch, iPhone 6s Plus. Some setups never
  reach DFU, others reach DFU and checkm8, then the device restarts into iOS
  instead of PongoOS.
- **A USB-A to Lightning cable, Apple's or not, works straight into a USB-A
  port** of every Intel PC, Intel Mac and Raspberry Pi 4 reported. On Apple
  silicon it works through a USB hub or dock (two of six reporters needed one replug); through a plain USB-C to
  USB-A adapter or dongle it failed in four reports and needed one or two
  replugs at the device end in two more.
- **Non-Apple USB-C to Lightning cables are mixed.** One works straight
  into an Apple silicon Mac on every route; two others failed straight
  into Apple silicon Macs, and one reached Linux in 2 of 5 runs.
- **A USB 2.0 hub or dock between an Apple silicon Mac and the cable fixed
  several setups that failed on a direct USB-C port.**
  One report goes the other way: an iPad mini 2 started by the ibss route
  straight into an Apple silicon Mac, and dropped to recovery through a hub.
- **Two hubs deep** broke the install stream once (`disabled by hub (EMI?)`
  in the kernel log); a direct port fixed it.
- **Raspberry Pi 5:** PongoOS never came up on USB with an iPad mini 2
  (J86), direct or through a hub; moving the cable to a Mac
  at `Booting PongoOS...` worked.

## Adding a report

Add one row per setup tested at the top of the table (newest first), and update the
summary above if the new row changes it. Fill in what the reporter said
and leave a field as "not stated" rather than guessing.

| Field | What goes in it |
|---|---|
| Reported | Date the report was made (or shared, for chat reports) |
| Device | Model and board, e.g. `iPad 6 (j71b)` |
| Host | Computer and chip family: Apple silicon, Intel, AMD, Raspberry Pi |
| Host OS | macOS, Asahi Linux, Omarchy, Debian, … |
| Connection | Host port first, then anything in between: `USB-C direct`, `USB-C → USB-A adapter`, `USB-A hub → USB-C`, `powered USB-A hub`, `USB-C dock (USB 2.0 hub)` |
| Cable | Maker (Apple or non-Apple) and ends: `Apple USB-C–Lightning`, `non-Apple USB-A–Lightning` |
| Result | One of the outcomes below, with counts where known (`3/3`) |
| Reporter, source | GitHub handle and a link to the issue, comment or report |

Outcomes, in boot-chain order:

- `fails: no DFU`: the device never enters DFU mode.
- `fails: no download mode`: checkm8 succeeds, the device does not come
  back in download mode.
- `fails: no PongoOS`: `Booting PongoOS...`, then iOS or recovery instead.
- `fails: install stream`: boots, but the install transfer breaks.
- `works, N replugs`: works only with N replugs at the device end; say when.
- `works`: the whole chain, no replug.
- `flaky (n/m)`: n of m runs worked, nothing changed between runs.

## Reports

| Reported | Device | Host | Host OS | Connection | Cable | Result | Reporter, source |
|---|---|---|---|---|---|---|---|
| 2026-12-23 | iPad Air (j71) | MacBook Pro, M1 Pro | macOS 27.2.1 | USB-C → USB-A adapter, no hub | USB-A–Lightning (maker not stated) | fails: ibss route, patched iBSS never re-enumerates after gaster (4 runs); checkra1n route, PongoOS never on USB (2 runs) (orchard 0.4.45) | mpflgrmpf, [tools#410](https://github.com/OrchardLinux/tools/issues/410) |
| 2026-12-10 | iPad Air (j71) | Mac (chip not stated) | macOS (version not stated) | not stated | not stated | fails: no DFU (checkra1n route, guided DFU entry from iPadOS 12.5.8 by the recovery path; Omarchy A dev-20261209.0652, Edge) | Thomas, Discord, 2026-12-09/10 |
| 2026-12-10 | iPad mini 3 (model not stated) | Mac (chip not stated) | macOS 10.15.8, as given | not stated | not stated | first run: "checkra1n SSH server did not accept the connection"; a later checkra1n run got through (checkra1n route) | Khayr, Discord, 2026-12-09/10 |
| 2026-12-09 | iPad Pro 12.9-inch (j99a) | Apple silicon Mac (M1 Max) | macOS | USB 2.0 hub in a dock (Fresco Logic `1d5c:5010`, 480 Mb/s) | USB-A–Lightning (maker not stated) | works, no replug (ibss route, 1/1: Linux in RAM after 24 s) | eirikhm, this pull request |
| 2026-12-09 | iPad Pro 12.9-inch (j99a) | Apple silicon Mac (M1 Max) | macOS | USB 2.0 hub in a dock (Fresco Logic `1d5c:5010`, 480 Mb/s) | USB-A–Lightning (maker not stated) | fails: no download mode (palera1n route, 0/4): after `Checkmate?` the device leaves USB and does not return by itself. A replug after 100 s brought download mode and PongoOS was sent, then the 120 s limit ended the run; a replug after 10 s brought plain DFU (`STAGE_YOLODFU failed`) | eirikhm, this pull request |
| 2026-12-08 | iPad Air 2 Cellular (j82) | Apple silicon Mac (M1 MacBook Air) | macOS | USB-C → USB 2.0 hub | non-Apple USB-A–Lightning | works, no replug (ibss route, whole-disk install with iOS removed, first try) | regas999, [#714](https://github.com/OrchardLinux/orchard/issues/714) |
| 2026-12-08 | iPad Air 2 Cellular (j82) | Apple silicon Mac (M1 MacBook Air) | macOS | USB-C → USB 2.0 hub | non-Apple USB-A–Lightning | fails: no PongoOS (palera1n and checkra1n routes, 0/10, iOS removed) | regas999, [#714](https://github.com/OrchardLinux/orchard/issues/714) |
| 2026-12-08 | iPhone SE (n69) | Intel PC | CachyOS Linux | USB-A direct | non-Apple USB-A–Lightning | works, 1 replug at each exploit start | SeanPedersen, [#686](https://github.com/OrchardLinux/orchard/issues/686) |
| 2026-12-08 | iPad mini 2 (j85) | Apple silicon Mac | macOS | USB-C direct | not stated | works (ibss route, first try) | cDurham, [#643](https://github.com/OrchardLinux/orchard/issues/643) |
| 2026-12-08 | iPad mini 2 (j85) | Apple silicon Mac | macOS | USB hub | not stated | fails: no PongoOS (ibss route: recovery right after the patch) | cDurham, [#643](https://github.com/OrchardLinux/orchard/issues/643) |
| 2026-12-08 | iPad mini 2 (j85) | Apple silicon Mac | macOS | USB-C direct, and through a hub | not stated | fails: no PongoOS (checkra1n route, 0/6: left USB after `Checkmate`, or PongoOS then recovery) | cDurham, [#643](https://github.com/OrchardLinux/orchard/issues/643) |
| 2026-12-06 | iPad Pro 12.9-inch (j99a) | Apple silicon Mac (M1 Max) | macOS | USB-C direct | Apple USB-C–Lightning | fails: no download mode (1/1): DFU by `orchard dfu enter`, palera1n reached `Checkmate?`, then the device left USB and stayed on a black screen, not iOS, until a forced restart | eirikhm, this pull request |
| 2026-12-04 | iPad Air 2 | Apple silicon Mac | macOS | older USB hub | non-Apple USB-A–Lightning | works, no replug | ricktav, Discord |
| 2026-12-04 | iPad Air 2 | Apple silicon Mac | macOS | older USB hub | non-Apple USB-A–Lightning | works, 1 replug ("same for me", answering henrikklee's one-replug report) | thinktwo, Discord |
| 2026-12-04 | iPad Air 2 | not stated | not stated | not stated | USB-C–Lightning (maker not stated) | fails | thinktwo, Discord |
| 2026-12-04 | iPad 6 (j71b) | Apple silicon Mac (M4) | macOS | USB-C direct | Apple USB-C–Lightning | fails: no DFU | henrikklee, Discord |
| 2026-12-04 | iPad 6 (j71b) | Apple silicon Mac (M4) | macOS | USB-C direct, no hub | non-Apple USB-C–Lightning | works, every route, every run | henrikklee, Discord |
| 2026-12-04 | iPad 6 (j71b) | Apple silicon Mac (M4) | macOS | CableConnection USB-C dock (VIA VL817 hub, USB 2.0 side `2109:2817`, 480 Mb/s) | non-Apple USB-A–Lightning | works, every run (hundreds, no exception), 1 replug (to reach download mode before PongoOS) | henrikklee, Discord |
| 2026-12-04 | iPad 6 | not stated | not stated | USB-C direct | Apple USB-C–Lightning | fails: no DFU | ricktav, Discord |
| 2026-12-04 | iPad mini 2, iPhone 6s Plus, iPad Air, iPad Air 2 | Apple silicon Mac | macOS and Omarchy (Asahi) | USB-C direct | Apple USB-C–Lightning | fails | ricktav, Discord |
| 2026-12-04 | not stated | Apple silicon Mac | macOS | older USB hub | non-Apple USB-A–Lightning | works, every time | ricktav, Discord |
| 2026-12-04 | iPad Air Cellular (j72) | iMac 2019, Intel | Omarchy | USB-A direct | Apple USB-A–Lightning | works 3/3 | thisiscamk, [report](https://github.com/thisiscamk/ipad-air-j72-linux/blob/main/CABLE-BOOT-TEST-20261204.md) |
| 2026-12-04 | iPad Air Cellular (j72) | iMac 2019, Intel | Omarchy | USB-A direct | non-Apple USB-A–Lightning | works 3/3 | thisiscamk, [report](https://github.com/thisiscamk/ipad-air-j72-linux/blob/main/CABLE-BOOT-TEST-20261204.md) |
| 2026-12-04 | iPad Air Cellular (j72) | iMac 2019, Intel | Omarchy | USB-C direct | Apple USB-C–Lightning | fails: no PongoOS, 0/3 (DFU and checkm8 3/3) | thisiscamk, [report](https://github.com/thisiscamk/ipad-air-j72-linux/blob/main/CABLE-BOOT-TEST-20261204.md) |
| 2026-12-04 | iPad Air Cellular (j72) | iMac 2019, Intel | Omarchy | powered USB-A hub (j5create JCH377) | Apple USB-A–Lightning | works 3/3 | thisiscamk, [report](https://github.com/thisiscamk/ipad-air-j72-linux/blob/main/CABLE-BOOT-TEST-20261204.md) |
| 2026-12-04 | iPad Air Cellular (j72) | iMac 2019, Intel | Omarchy | powered USB-A hub (j5create JCH377) | non-Apple USB-A–Lightning | works 3/3 | thisiscamk, [report](https://github.com/thisiscamk/ipad-air-j72-linux/blob/main/CABLE-BOOT-TEST-20261204.md) |
| 2026-12-03 | iPad 6 (j71b) | MacBook Pro, M1 Pro | macOS 27 | USB-C direct | non-Apple USB-C–Lightning | fails: no DFU (loops between recovery and restarts) | lukaznj, [tools#149](https://github.com/OrchardLinux/tools/pull/149) |
| 2026-12-03 | iPad 6 (j71b) | MacBook Pro, M1 Pro | macOS 27 | USB-C dock (USB 2.0 hub `1a40:0801`) | non-Apple USB-C–Lightning | works, install completed | lukaznj, [tools#149](https://github.com/OrchardLinux/tools/pull/149) |
| 2026-12-03 | iPad Air (j71) | MacBook Pro, M1 Max | macOS 27 | USB-C → USB-A adapter | Apple USB-A–Lightning | fails | KateWilkins, [#513](https://github.com/OrchardLinux/orchard/issues/513) |
| 2026-12-03 | iPad Air (j71) | MacBook Pro, M1 Max | macOS 27 | USB-C direct | non-Apple USB-C–Lightning | fails | KateWilkins, [#513](https://github.com/OrchardLinux/orchard/issues/513) |
| 2026-12-03 | iPad Air (j71) | MacBook Pro, M1 Max | macOS 27 | Apple USB-C to HDMI + USB-A dongle | Apple USB-A–Lightning | works (`orchard run hardware-check`) | KateWilkins, [#513](https://github.com/OrchardLinux/orchard/issues/513) |
| 2026-12-03 | iPad mini 2 Cellular (j86) | MacBook Pro, M4 Pro | macOS | USB-C direct | not stated | fails: DFU does not hold | fwends, [#504](https://github.com/OrchardLinux/orchard/issues/504) |
| 2026-12-02 | iPhone 7 (d101) | Mac, Apple silicon | Linux (aarch64) | two hubs (VIA → Realtek) | not stated | fails: install stream (`disabled by hub (EMI?)`) | n0rpan, [#471](https://github.com/OrchardLinux/orchard/issues/471) |
| 2026-12-02 | iPhone 7 (d101) | Mac, Apple silicon | Linux (aarch64) | direct | not stated | works | n0rpan, [#471](https://github.com/OrchardLinux/orchard/issues/471) |
| 2026-12-02 | iPhone 7 (d101) | x86_64 PC | Arch Linux | not stated | USB-A–Lightning | works | damianopals22-maker, [#472](https://github.com/OrchardLinux/orchard/issues/472) |
| 2026-12-01 | iPhone 6 Plus (n56) | MacBook Pro, M1 Pro | Asahi (Arch) | USB-C direct | non-Apple USB-C–Lightning | flaky (2/5 reach the kernel; the rest: no download mode) | martythedev-tech, [#382](https://github.com/OrchardLinux/orchard/issues/382) |
| 2026-12-01 | iPad mini 2 (j85) | MacBook, M2 | macOS 27 | USB-C → USB-A adapter | USB-A–Lightning | works, 1 replug (after `Checkmate!`, or at PongoOS's `Enabling USB… Done!`) | hyorman, [#401](https://github.com/OrchardLinux/orchard/issues/401) |
| 2026-12-01 | iPad mini 2 (j85) | HP EliteBook, Intel Skylake | Debian 13 | not stated | not stated | fails: checkm8 trigger times out | hyorman, [#401](https://github.com/OrchardLinux/orchard/issues/401) |
| 2026-12-01 | iPad 5 (j71s) | Mac mini 2014, Intel | macOS 12 | USB-A direct | USB-A–Lightning | works, install completed | abc2cb, [#375](https://github.com/OrchardLinux/orchard/issues/375) |
| 2026-11-30 | iPad mini 2 Cellular (j86) | Raspberry Pi 5 | Debian 13 | USB-A direct | non-Apple Lightning (ends not stated) | fails: no PongoOS (`error -71`) | perryraskin, [#190](https://github.com/OrchardLinux/orchard/issues/190) |
| 2026-11-30 | iPad mini 2 Cellular (j86) | Raspberry Pi 5 | Debian 13 | USB 2.0 hub | non-Apple Lightning (ends not stated) | fails: no download mode; after a replug, no PongoOS | perryraskin, [#190](https://github.com/OrchardLinux/orchard/issues/190) |
| 2026-11-30 | iPad Pro 12.9" 2nd gen. (j120) | two PCs | Omarchy, CachyOS | not stated | USB-C–Lightning (maker not stated) | fails: no DFU | johannSo, [#334](https://github.com/OrchardLinux/orchard/issues/334) |
| 2026-11-30 | iPad Pro 12.9" 2nd gen. (j120) | two PCs | Omarchy, CachyOS | not stated | USB-A–Lightning | works | johannSo, [#334](https://github.com/OrchardLinux/orchard/issues/334) |
| 2026-11-29 | iPad Air (j71) | Mac mini 2009, Intel | Debian 13 | USB-A direct | Apple USB-A–Lightning | works, install completed; cold start 1 of 2 | nyg, [tools#33](https://github.com/OrchardLinux/tools/issues/33) |
| 2026-11-29 | iPad Air (j71) | Apple silicon Mac | macOS 27.2 | dongle | Apple USB-A–Lightning | fails: no download mode, 0/3 | nyg, [tools#33](https://github.com/OrchardLinux/tools/issues/33) |
| 2026-11-29 | iPad mini 2 (j85) | Intel PC (600 Series xHCI) | Nobara 44 | USB-A direct | USB-A–Lightning | flaky (3/5) | cDurham, [tools#46](https://github.com/OrchardLinux/tools/issues/46) |
| 2026-11-24 | iPhone X (d221) | not stated | Arch Linux | USB-A direct | not stated | flaky: checkm8 4/11 | edulmartins, [#236](https://github.com/OrchardLinux/orchard/issues/236) |
| 2026-11-24 | iPad Air Cellular (j72) | Raspberry Pi 4 | not stated | USB-A direct | USB-A–Lightning | works | thisiscamk, [#54](https://github.com/OrchardLinux/orchard/issues/54) |
| 2026-11-19 | iPad Air 2 (j81) | MacBook Air, M2 | Asahi | USB-C direct | Apple USB-C–Lightning | fails: no PongoOS (the Mac's USB controller resets at each device drop) | ricktav, [#190](https://github.com/OrchardLinux/orchard/issues/190) |
| 2026-11-19 | iPad Air 2 (j81) | MacBook Air, M2 | Asahi | USB-C → USB-A adapter | Apple USB-A–Lightning | works, 2 replugs (after `Checkmate!`, and 13–20 s after `Booting PongoOS...`) | ricktav, [#190](https://github.com/OrchardLinux/orchard/issues/190) |
| 2026-11-03 | iPhone X (d221) | MacBook Pro, Intel | Omarchy | USB-A direct | USB-A–Lightning | works | edulmartins, [resize-apfs#4](https://github.com/OrchardLinux/resize-apfs/issues/4) |
| 2026-10-30 | iPhone X (d221) | MacBook Air, M1 | Asahi | USB-C direct | not stated | flaky: download mode often times out | edulmartins, [#40](https://github.com/OrchardLinux/orchard/issues/40) |
| 2026-10-30 | iPhone X (d221) | Apple silicon Mac | Asahi | USB-A hub → USB-C | not stated | works | edulmartins, [#40](https://github.com/OrchardLinux/orchard/issues/40) |
| 2026-10-29 | iPad 6 (j71b) | x86_64 laptop | Arch Linux | not stated | not stated | works, 1 replug (after `Checkmate!`) | dl-alexandre, [cli#11](https://github.com/OrchardLinux/cli/pull/11) |
| 2026-10-27 | iPad 6 (j71b) | MacBook Air, M2 | macOS 27 | USB-C direct | USB-C–Lightning (maker not stated) | fails: no download mode | vswraith, [resize-apfs#3](https://github.com/OrchardLinux/resize-apfs/issues/3) |
| 2026-10-27 | iPad 6 (j71b) | MacBook Air, M2 | macOS 27 | Dell DA300 (USB-A port) | USB-A–Lightning | fails: no download mode | vswraith, [resize-apfs#3](https://github.com/OrchardLinux/resize-apfs/issues/3) |
| 2026-10-27 | iPad 6 (j71b) | Intel PC | Ubuntu 22.04 | USB-A direct | USB-A–Lightning | flaky (worked once after dozens of tries) | vswraith, [resize-apfs#3](https://github.com/OrchardLinux/resize-apfs/issues/3) |

Not listed: reports whose failures had other causes that were found and
fixed since, such as the iPad Air (j71) PongoOS start before
[#357](https://github.com/OrchardLinux/orchard/pull/357)
([#54](https://github.com/OrchardLinux/orchard/issues/54)), or a checkra1n
version on one host
([#416](https://github.com/OrchardLinux/orchard/issues/416)).
