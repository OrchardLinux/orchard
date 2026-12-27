# Changelog

Notable changes to orchard: what a user, a device owner or a contributor would
notice. Refactors, CI and fixes to unreleased work are left out; the Git
history has those.

Add an entry under **Unreleased** in the same pull request as the change. When
releasing, rename that section to the version (`## [0.3.0] - YYYY-MM-DD`). The
release workflow uses that section as the GitHub release notes and fails if it
is missing or empty.

## Unreleased

- iPhone SE (2nd generation, `d79`): first results from a phone. Omarchy A
  0.6.3 installs over the whole internal storage, which erases iOS, and runs
  from it; every start needs a computer and a usbliter8 board. The display,
  touch, volume and side buttons, storage, Wi-Fi, battery, charging and USB
  network work; touch needs the kernel's calibration change for this model.
  The CPU's clock gets stuck and the kernel log fills with errors.
  docs/bring-up/d79.md has the steps, the changes they ran with and what went
  wrong.
- iPad 2 (Mid 2012, `k93a`): its touch, Wi-Fi, Bluetooth, GPU and camera
  firmware builds from Apple's restore image without a key file, so
  `orchard run` no longer stops at "this system image is encrypted".
- iPad Air 2 (J81, J82): hardware H.264 video encoding.
- The iPhone 7 Plus vibrates: notifications, alarms and apps that ask for it
  now move its Taptic Engine, while the speakers keep playing. The Home button
  does not click yet.
- Quiet boot failures in the root initrd now paint a scannable diagnostic QR
  code on `/dev/fb0` with the failure reason, board, kernel, command line,
  block devices, and `dmesg` tail, instead of leaving the boot splash frozen on
  screen.
- iPhone X: the rear and front cameras stream and the Quad-LED torch lights.
- Omarchy A installs on the iPhone 5 GSM (N41) next to iOS 8.4.1 and starts
  from its internal storage: Linux and m1n1 know its flash now, which is a
  different package from the iPhone 5's (N42).
- iPad 7 (Cellular, `j172`): both cameras take photos on an installed
  Omarchy A, the rear one up to 3264x2448 and the front one up to 1280x960,
  each at about 30 fps; Bluetooth headphones play, and the gyroscope follows
  a turn. A second owner also confirmed the GPU desktop, touch, Wi-Fi,
  Bluetooth input, speakers, charging, sleep and rotation. (zentis666)
- The Samsung Galaxy S6 (SM-G920F) runs Omarchy A: `orchard run --u-boot` puts
  U-Boot into its boot partition once, `orchard run` then starts Linux from RAM,
  and `orchard install` puts the system where Android's data was. The phone
  starts it by itself, with the desktop on its graphics chip, sound, touch,
  Wi-Fi, Bluetooth, battery level and charging. Its processor changes speed with the
  load and slows down when it or the battery gets warm. It sleeps and wakes, and
  it uses the same kernel as the A7 and A8 devices.
- How to add an Android phone or tablet: a loader with fastboot in the boot
  partition (U-Boot, now in
  [OrchardLinux/u-boot](https://github.com/OrchardLinux/u-boot)), the shared
  kernel, and the Galaxy S6 and S5 as examples
  ([device bring-up](docs/device-bring-up.md#android-phones-and-tablets)).
- iPhone X (D22 Global and D221 GSM) speakers and microphones: extract
  `t8015-smartio.bin` and `cs42l75-clp.bin` in the firmware recipes, add the
  `iPhone X` ALSA UCM2 profile, and record verified speaker and microphone
  support on D22 (`untested` on D221).
- The iPhone 4s has Wi-Fi, touch and charging on Orchard's own kernel, tested
  by yvd. Its firmware recipe now makes the touchscreen, Wi-Fi and GPU
  firmware, and `orchard install --disk` installs Omarchy A and starts it from
  a disk the computer serves, drawn by the GPU, with auto-rotation. It sleeps,
  and Home and Power wake it.
- iPhone 8 (GSM, `d201`): both cameras stream on an installed Omarchy A,
  the rear one at 1920x1080 and the front one at 1280x720, each at 30 fps;
  a Bluetooth keyboard types and Bluetooth headphones play, and the light
  sensor follows the room's light. (zentis666, #1042)
- The Intel iPhone 8, 8 Plus and X (`d201`, `d211`, `d221`) get their
  modem's files at install, as the iPhone SE does: the XMM7480's ticket, the
  images signed for it, its NVM and the factory's calibration, copied from
  the phone's own iOS partition, and Apple's default modem settings from the
  restore image. The cellular-intel package reads them there. Only the
  activation ticket is still copied by hand, once: iOS keeps it on its
  encrypted volume (docs/bring-up/xmm7480.md). A phone installed earlier
  gets the files when it is installed again.

- The Fire TV Stick (2nd generation) shows as installing and tested by
  henrikklee in the support table and on its device page: `orchard install
  --disk` installs Omarchy A and starts it from a disk the computer serves.
  Installing to its internal storage (eMMC) stays untested. A board can now
  state an `install` feature of its own where an install works without
  writing its internal storage; without one, installing still follows
  `storage_write`.

- The published device data (catalog) carries each board's `mediatek.toml` and
  `emmc.toml` beside its `device.toml`: the Fire TV Stick's boot route, the
  firmware from Amazon's update and its eMMC layout reach every reader of the
  catalog, and orchardlinux.org shows it as installable, as the support table
  does.

- An installed system on a board whose firmware gives no serial number (the
  Fire TV Stick, the 32-bit iPhones and iPads) is now known by the same unit
  id on every boot as its install system: `orchard devices` lists it with its
  board and id, and `orchard shell`, `orchard exec` and plain `ssh` keep its
  host key for that unit, so they no longer fail with "Host key verification
  failed" after a reinstall. Systems installed before need one new install.

- The autogo boot route and Project Cascadia's loader are gone: the A5
  boards (iPad 2, iPad mini 1, iPhone 4s) start through m1n1, by the `ibss`
  route, like every other 32-bit board. This is a distribution contract
  change: `producers/cascadia.py`, the `cascadia` part, the `--loader` options
  of `orchard.inputs` and `orchard.image.platforms_index`, and a 32-bit
  release's `[cascadia]` table are removed; no distribution used them.
  Building from this data takes orchard tools 0.4.50 or newer.

- The clock stays right across restarts: once the tablet or phone has had
  network time, the kernel keeps the hardware clock on it, so a later start
  without Wi-Fi shows the right date and time (linux#580). Before, the
  hardware clock was never written, and an iPad 6 started two days behind.
  On the 32-bit iPhones and iPads the clock driver cannot be set yet.

- An install into a disk file on the computer (`orchard install --disk`)
  ends as every install does: the installed system starts at once from the
  file, which the install goes on serving, instead of the device
  restarting into iOS or Fire OS.
- The boot splash shows on the Fire TV Stick's TV as soon as Linux brings
  the screen up, in the install system and the installed system alike:
  orchard's initrd now unblanks the screen before it paints, which is what
  sets the mode of DRM's framebuffer emulation when the console is kept
  off it; before, HDMI stayed dark until the desktop started. The kernel's
  log says whether the splash was painted, or why not (`orchard-splash:`).

- Every board now runs the same kernel, Linux 7.4 on the newest Hoolock,
  from one branch of OrchardLinux/linux: the A7 and later iPhones and iPads
  and the MT8127 boards (was 7.3-rc1) and the 32-bit iPhones and iPads, A5
  to A6X (was 6.12). Kernel pull requests for the 32-bit boards go to `main`
  now; the `armv7` branch is frozen. Hoolock's own coprocessor protocol code
  replaces part of Orchard's, which affects storage on the A7 to A8X and the
  GPU and always-on coprocessors on the A10. The camera scaler's V4L2
  control numbers changed, because Linux 7.4 took the ones it used: software
  that uses the numbers has to be rebuilt. On the 32-bit boards the
  touchscreen module is `apple-z2-s5l` (was `apple-z2`).

- The 32-bit iPhones and iPads take Project Cascadia's work up to 23
  December. A restart after a crash no longer stops at the Apple logo (A5
  to A6X). The iPhone 5, iPhone 5c and iPad 4 run with their L2 cache on.
  The iPad 4's kernel has its second core, buttons, backlight, battery
  gauge and speakers, and the drivers for its touchscreen, Wi-Fi and
  Bluetooth, which load once their firmware recipes exist. The iPad mini 1
  has its camera driver and its dock port as a USB host, and the A5 boards
  flip pages at the display's 60 Hz. The camera driver is one for the A5
  iPads, the iPad 3 and the iPhone 5.

- iPad 8, iPad Air 3 and iPad mini 5 (J171a, J172a, J217, J218, J210, J211):
  the Home button goes home instead of locking the screen like a second power
  button, and it still wakes the iPad from sleep (OrchardLinux/linux#558).
  Tested on a J171a (BjoernSchilberg).

- iPad Air 2 (J81, J82): the headphone jack is in the ALSA profile, with plug
  detection. It only appears with a kernel that describes the jack
  (OrchardLinux/linux#564). Tested on a J82 (regas999). The headset
  microphone is not supported.

- iPad Pro 9.7-inch (Wi-Fi, J127): the built-in microphones record; they
  need the kernel's J127 audio capture change (OrchardLinux/linux#511).

- Device reports from 21 to 23 December: the iPhone 7 Plus (Qualcomm, D11)
  shows its installed desktop and runs from storage; the iPhone 8 (GSM, D201)
  has working Wi-Fi and charging; the iPhone 7 Plus (Intel, D111) has a
  working GPU desktop; touch on the iPhone 6s Plus (N66) works with linux#478,
  though some units still fail; the iPad mini 5 Wi-Fi (J210) installs to its
  internal storage and boots from it, with its display, USB serial and
  networking over USB working (#1021); the iPad 8 (J171a) records from its
  built-in microphones (OrchardLinux/linux#557, OrchardLinux/omarchy-a#560).
  The device pages also note what fails on some units: suspend resets the
  iPhone 8 Plus and the iPhone XR while the modem driver is loaded (#926,
  #932), an iPhone 5 and iPad mini 1 units with other flash packages find no
  internal storage (#1000, #987, #1023), typing on the iPhone 8 Plus (D211)
  gets worse over tens of seconds until taps are lost (#1008), and one iPhone
  5's battery gauge never answers (#1001). Removing iOS covers a disk that iOS
  9.1 left without a GPT (#1005).
- iPhone 8 (GSM, D201): the GPU desktop, volume and side buttons, rotation,
  speaker, microphones, sleep and wake, and charge control are confirmed
  working (#928, #991).
- Fire TV Stick (2nd generation, tank): installing onto its own eMMC, best
  effort and untested on a stick. The board takes the whole storage
  (`[install] whole_device = true`: Fire OS is not kept); its new
  `devices/tank/emmc.toml` says how the install checks the stick and where it
  writes. The armv7 install tools gain `orchard-emmc` (the eMMC boot areas'
  and RPMB's access, and the SoC's register window for the RPMB key) and the
  stick's LK payload and fake boot header, ported from amonet (MIT,
  boot/mediatek/tank). The compatibility matrix lists the stick as installing
  (untested). Amazon's old boot chain (LK, TZ and preloader) comes from Amazon's
  own Fire OS 5.2.7.1 update, the one whose files match amonet's chain byte for
  byte. The installed stick
  starts with its own device tree behind Amazon's TrustZone
  (`[boot] dtb = "mt8127-amazon-tank-tz"` in `emmc.toml`, in the platform layer
  once the kernel has it), and keeps its boot image current by itself: every
  kernel update makes it again on the stick, with the boot splash and the
  stick's own Bluetooth and Wi-Fi addresses, and writes it behind the fake
  header (`/usr/lib/orchard/android-boot`, which `boot-entries sync` runs where
  the install asked for it).

- A12 iPhones (tested on the XR): `orchard-warm-restart` can restart a RAM session with a working GPU
  in the next kernel. Boot with `agx.kexec=1`, and close whatever has the GPU open
  first, or it refuses. Off by default (needs the matching OrchardLinux/linux
  pull request).

- iPad mini 1 (Global, P107): the GPU desktop, touch, buttons, backlight,
  accelerometer, Wi-Fi, battery, sound, networking over USB, and sleep and wake
  are confirmed working on two units (#922, #973). Wi-Fi does not come back
  after waking yet (#978).

- iPad Air 3 and iPad mini 5 (J217, J218, J210, J211): the accelerometer,
  the gyroscope and the PMP are enabled as on the iPad 8, from the shared A12
  iPad device tree (needs OrchardLinux/linux#562),
  and these boards now get their AOP firmware (`apple/aop-ipad11.bin`) and
  PMP firmware from iPadOS 18.6.2. Their GPU desktop moves from missing to
  untested: m1n1 starts the GPU on any A12 board whose iBoot loaded its
  firmware.
- USB networking and SSH come back after unplugging and replugging the
  cable, without a reboot: the system binds the USB gadget again to the
  controller the kernel brings back on the next plug.
- iPhone XS can use a USB keyboard through an externally powered Lightning
  Camera Adapter, tested from RAM. As on the XR, the port switches to host
  mode by itself when the adapter is plugged in. The bring-up guide records
  the keyboard test and recovery steps. XS Max remains untested.
- iPhone XR can use USB devices through a Lightning Camera Adapter without
  external power, and RODE's Lightning audio lead. The port switches to host
  mode when one is plugged in and back when it is unplugged; the phone does
  not sleep in between. Computer cables work as before. Tested from RAM with
  the driver loaded by hand; loading at boot, a powered adapter and writing to
  storage are untested.
- iPad 6 and 7 (J71b, J72b, J171, J172): an ALSA profile for the headphone
  jack's microphone. PipeWire gets a headset microphone source on the jack,
  with the codec's +20 dB boost and +12 dB volume, because its default gain
  records a headset very quietly. It only appears with a kernel that records
  on the jack (OrchardLinux/linux, the headset microphone change). Recorded
  and measured on a J72b from a RAM session (RayBB). The Headset source
  follows the kernel's "Headset Mic Jack" control, so it is available for a
  headset and not for plain headphones; checked through PipeWire 1.6.12 /
  WirePlumber on an iPad 7 Wi-Fi (J171).
- The iPhone 6 Plus (`n56`) gets M8 motion coprocessor firmware: its
  accelerometer and gyroscope work, with screen auto-rotation and
  suspend/resume verified on installed Omarchy A (needs OrchardLinux/linux#526).
  The iPhone 6 (`n61`) gets its M8 firmware too, untested on hardware.

- A8 devices (iPhone 6, iPhone 6 Plus, iPod touch 6, iPad mini 4 and
  Apple TV HD) now extract the firmware for the VXD393 H.264 decoder
  (`apple/vxd-fsa.bin`) from the same iOS 12 kernelcache they already use
  for the GPU, and record H.265 decoding as `none` (the A8 decoder is
  H.264-only). Update the Orchard tools before using this catalog on A8.
  Version 0.4.20 cannot prepare the board's peripheral firmware with the
  new recipe.
- Boot splash on boards whose boot loader has no screen (Fire TV Stick):
  orchard's initrd paints the system's splash as soon as the kernel brings
  the screen up, instead of a black screen until the desktop starts. Every
  boot entry's initrd now carries the splash (`splash.initrd`); boards whose
  loader paints it (m1n1) are unchanged.
- One kernel build for the 32-bit boards a plain zImage boots: the platform
  `mediatek-armv7` is now `generic-armv7` and carries the Fire TV Stick (`tank`)
  and the Galaxy S5 (`klte`) together, from one configuration
  (`orchard_armv7_defconfig`). A platform's `dtbs` may name several
  directories. The Galaxy S5 runs Linux 7.4 with it: Omarchy A
  from its internal storage with the GPU desktop, touch, Wi-Fi, USB network,
  sleep and wake.

- Galaxy S5 (`klte`): lk2nd no longer goes on by hand with Heimdall. Its
  chip names a pinned lk2nd build (`[lk2nd]` in `chips/msm8974pro.toml`,
  lk2nd 23.1, by URL, size and hash; schema in `chip.schema.json`), which
  Orchard's tools put into the BOOT partition from Samsung's download mode
  before the lk2nd route starts the phone (docs/bring-up/klte.md). Every
  MSM8974 board gets the same build.

- Galaxy S5 (`klte`) and Fire TV Stick (`tank`): installed systems get the
  Wi-Fi firmware their chips load (BCM4354 firmware and CLM blob, BCM43569)
  and the S5's Adreno 330 GPU microcode, from linux-firmware, pinned by
  commit and hash, with their licences. A platform names what its boards
  need in `platforms/<platform>.toml` (`[firmware] public`); the Omarchy A
  roots carry no linux-firmware package, so the platform layer brings it.

- Galaxy S5 (`klte`): its Wi-Fi NVRAM and Bluetooth patch come from
  Samsung's own firmware server, pinned by firmware version and hash, like
  Apple's restore images: recipes can name a Samsung firmware (`samsung`,
  docs/firmware-recipes.md), and each file is decoded from about 1 MB of the
  2 GB system package instead of the whole of it.

- Fire TV Stick (2nd generation, `tank`): Orchard's first board that isn't
  Apple's (MediaTek MT8127). Orchard builds its kernel (`mediatek-armv7`),
  and `orchard run --device tank` starts Linux on it from RAM over USB, with
  the console on HDMI at 1080p: the boot ROM's download mode starts Amazon's
  own preloader, read from Amazon's update, which starts the kernel
  (`mediatek-brom` route, `mediatek-preloader` method, docs/bring-up/tank.md).
  Board data can now name its maker (`[device] maker`); Apple's product
  types, A-numbers and IPSW firmware recipe are asked of Apple's boards only.
  Its Bluetooth patch (Broadcom BCM43569A2) comes from Amazon's update the
  same way and is installed with the system, or added to a RAM boot with
  `--firmware` (`[firmware]` in `devices/tank/mediatek.toml`). Omarchy A
  runs on it as a desktop on the GPU (Mali-450), on all four cores, with
  Bluetooth keyboards and mice and Wi-Fi (linux-firmware's
  brcmfmac43569.bin); `orchard install --disk` and `orchard launch --disk`
  run it from a disk file on the computer.

- The iPhone 5 GSM (`n41`) builds: its boot data now takes the 8.4.1
  (12H321) iBSS, iBEC, DeviceTree and kernelcache, which have public keys,
  instead of 10.3.4. Display, GPU rendering (Phosh on the SGX543), Wi-Fi,
  audio, both cameras, touch and the battery were seen working on one N41.
  Its own NAND package still needs an SFTL layout in linux and m1n1 before
  orchard can read or install to its flash.

- Cellular on the iPhone SE (`n69u`, `n69`): its Qualcomm modem (Mav10) on
  the internal HSIC link powers up and binds as a QMI modem, and with the
  cellular-mav10 package it registers on LTE and carries mobile data
  (Yojx21, n69u; the TSMC `n69` reaches QMI, data untested). Its firmware is
  made for each phone (baseband ticket, the matching modem images, EFS and
  calibration from iOS), so recipes can now list a phone's own files
  (`unit`, docs/firmware-recipes.md): an install copies them from iOS
  before it changes the disk, also when it erases iOS for the whole disk,
  and the system takes them from there; without them the loader reads them
  from iOS at each start, as long as iOS is installed. The install system
  reads iOS's APFS partitions for that (`Read`, docs/install-protocol.md).
- Optional no-iOS Touch ID runtime package (`orchard-touchid-noios`) for
  Apple A8 (T7000, companion to `OrchardLinux/linux#529`): adds
  `runtime/touchid-noios/` (whole-disk Linux-only guard, ext4 ART keeper
  with zero NVRAM writes, pure-C boot/save helpers over `/dev/sep-a9` and
  `/dev/sep-bio`, systemd units, udev auto-save rule, and optional Arch
  `PKGBUILD`), the iPad mini 4 Cellular (`j97`) bring-up record, and an
  `FSCl.bin` backup warning in `docs/remove-ios.md`.
- First Orchard boot on the iPad 4 (GSM) (`p102`, A6X) in RAM (ibss route):
  display, the LIS331DLH accelerometer, the AK8975 compass and the USB serial
  and network consoles work; the internal storage (64 GB) reads, read-only,
  but not on every boot: the flash translation layer refused one of two
  (-74); the L3G4200D gyro reads but its motion response is unconfirmed.
  First of the three iPad 4 models' GSM board to run.
- Omarchy A installs onto the internal flash of the iPad mini 1 (64 GB, and
  16 GB units with the SanDisk package, P105 and P107) and the iPhone 5, and
  boots from it: the kernel writes Apple's flash translation layer itself,
  only into Linux's own partitions, while iOS's partitions stay read-only and
  iOS keeps booting with its data. The same writer covers the 64 GB iPad 3
  and the 64 GB iPad 4, not yet run on a device. Other flash layouts, such as
  the 16 GB iPad mini 1 with the Hynix package, stay read-only. (shaynelegault,
  alistairreay, brkosebay, lockekk; tested by andregdo, infirms)

- First Orchard boot on the iPad 4 (Wi-Fi) (`p101`, A6X) in RAM (ibss route):
  display, the LIS331DLH accelerometer and the USB serial console work; the
  raw NAND reads, but the flash translation layer does not come up yet, so
  internal storage is not readable; the AK8975 compass reads; the L3G4200D
  gyro reads but its motion response is unconfirmed; the SGX554 GPU is
  identified only; no Wi-Fi, Bluetooth, battery, touch or buttons in the
  armv7 tree yet. Needs the tools change that sends the iPad 4 iBEC without
  the APTicket bypass.

- On a system started with `orchard launch --disk`, `fstrim /` no longer
  stalls all disk I/O when it trims a range larger than 32 MiB.
- iPad Pro 12.9-inch (Wi-Fi, `j98a`): first owner report. Screen on/off,
  backlight, buttons, accelerometer, charging and charge control, speakers
  and H.265 video decoding work; the gyroscope does not. The ibss route
  failed there and the palera1n route started it. (corped12)
- iPad Air 2 (Cellular, `j82`): charges while asleep and wakes when plugged
  in; the charge limit works; the front camera's photo is upright.
  (regas999)
- iPhone 11 (`n104`): backlight control and screen off work. The iPhone SE
  (2nd generation) and the iPad (9th generation) now have the same backlight
  driver, not yet run there. (Yojx21)
- iPad mini 1 (P105): confirmed backlight control and screen-off working on
  hardware (Dialog D1946 PMU WLED), corrected Touch ID to none (plain Home
  button), and recorded live D1946 charging-control findings.
- iPad Pro 9.7-inch (Wi-Fi, `j127`): first device results, from
  hardware-check in RAM and an installed Omarchy A on the whole disk.
  Display, backlight, touch, buttons, accelerometer, gyroscope, storage read
  and write, Wi-Fi, battery, charging, sleep and wake, USB networking and
  the four speakers work. The ibss route starts it from an Apple M1 running
  Linux. GPU desktop still fails in Mesa (G5P); Bluetooth is untested.

- iPad 6 (Cellular, `j72b`): an installed Omarchy A was tested on the
  device (orchard#945). Display, screen off, backlight, GPU desktop, Wi-Fi,
  Bluetooth audio, light sensor, storage write, charging, sleep and wake,
  speakers (quiet), microphone (noisy), USB serial and hardware H.265
  decoding work. Cellular and Touch ID are not supported. Bluetooth input,
  charging control and USB host are untested.

- The iPad 6 gets its rear and front cameras. Tested on the Cellular model
  (J72b): the rear camera streams up to 1920x1080 at about 29 fps and takes
  8 MP stills, the front camera streams up to 1280x960. The Wi-Fi model
  (J71b) is untested.

- Installing writes the system image without first reading back every block
  of the partition, which only a resent image after a cut-off stream needs.
  The install system also tells the computer how long it spent reading,
  writing and flushing, so a slow install shows where its time went.
- 12.9-inch iPad Pro: both built-in microphones record and both cameras
  stream, tested on the Wi-Fi model (J98a), installed. The firmware recipe
  now makes the camera ISP firmware for it and the Cellular model (J99a),
  which is untested. The J98a's display, touchscreen, internal storage,
  Wi-Fi, battery status and USB networking were also seen working.

- The iPhone 8 gets SmartIO and audio codec firmware and an ALSA profile
  for the internal microphone and speakers. Playback and recording were
  tested on the Global model (D20). The microphone level is low at unity
  gain. The GSM model (D201) is untested.

- The iPhone XR camera support notes now cover rear and front colour
  video, the signed file needed for the front camera and automatic
  power-down after use.

- A7 devices now extract the firmware for the VXD393 H.264 decoder from
  the same kernelcache they already use for the GPU. Update the Orchard
  tools before using this catalog on A7. Version 0.4.20 cannot prepare
  the board's peripheral firmware with the new recipe.

- On the iPad mini 2 (Wi-Fi, J85) running Omarchy A with Linux 7.3-rc1,
  GStreamer used the A7 hardware H.264 decoder. Its output matched FFmpeg's
  software decoder byte for byte on all ten frames at 720p and all ten at
  1080p.

- The console's touch keyboard picks up input devices that appear after it
  started, such as the iPad 6's Pencil input, which registers only once the
  touchscreen's firmware has booted. It also draws itself again when the
  console clears the screen, after a failed login for example, and no longer
  logs missing config files as invalid ones.

- iPad 8, iPad Air 3 and iPad 9: a keyboard case on the Smart Connector types
  from boot, on the console and on desktops, with nothing to pair
  (`orchard-smart-connector`, docs/keyboards.md). Tested with a Logitech
  Rugged Combo 3 on the iPad 8; it needs Orchard's kernel with the
  connector's controller in the device tree.

- First verified Orchard boot on the iPhone 11 (`n104`, A13) over usbliter8
  (`ibss` route): display, touchscreen (with manual `modprobe apple_hidspi_ts`),
  SMC buttons, read-only NVMe, Wi-Fi, Bluetooth input and audio, battery
  status, USB serial and USB network work.

- The iPhone 8 gets rear and front camera firmware. Both cameras streamed
  1080p video on the Global model (D20). The GSM model (D201) is untested.

- iPads and iPhones that support it now start through iBSS by default;
  checkra1n and palera1n stay available in Options.

- iPhone 6s, 6s Plus and SE: touch now starts on units where it failed or
  stayed silent.

- 32-bit iPads and iPhones install into a Linux partition that iOS stored in
  several pieces on the flash: the install system plans and writes its root
  through the kernel's disk of such partitions (`applesftlNlwvm`), and splits
  the boot partition off a run of it in one piece, which m1n1 reads.
- Installs no longer stop at the kernel finishing step when the platform layer
  includes Orchard's keyboard and pairing commands or ALSA speaker settings.

- Confirmed desktop acceleration on the GSM iPhone 8 Plus (D211).
  Omarchy A draws the desktop on the A11 GPU, which went back to sleep
  after the animation.

- Confirmed both cameras, microphone input, the gyroscope and the ambient
  light sensor on the iPad Air (Cellular, J72).

- `orchard launch --disk` keeps its disk on devices with little memory, such
  as the 512 MB iPad mini: the device sends the computer's disk requests and
  reads its answers in small pieces, and tries a piece again when the kernel
  is short of memory for it, instead of ending the session and stalling the
  system's disk for 15 s about every 17 s.
- `--disk` devices keep about 32 MiB less memory locked for the disk, and the
  computer's answers to reads it already has reach the system while a large
  write is still going out to it, instead of waiting for the write to finish.

- Intel iPhone 8, 8 Plus and X models gain an XMM7480 modem transport.
  The iPhone 8 Plus also exposes a voice audio port. Cellular service
  requires separate software and device-specific firmware.

- iPad mini 1: the desktop runs on its GPU (confirmed on P105; P107 untested).

- iOS can be resized without starting it, from Apple's restore ramdisk
  started in DFU mode (experimental, only when asked for by name: the
  `ramdisk` access route), on iPads and iPhones with an A7 to A10X chip and
  iOS 12 or later. Builds publish Pongo's kernel patcher for it as
  `pongo-kpf.bin`, and Pongo takes uploads up to 512 MiB.

## [0.4.5] - 2026-12-15

- Installing an Arch-based system whose `/etc/pacman.conf` requires repository
  signatures (such as Omarchy A 0.6.1 and later) no longer fails at the kernel
  step before the system's first boot initializes its pacman keyring.

- The iPad 2 (Mid 2012, `iPad2,4`, `k93a`) runs Orchard: the desktop on its
  GPU, touch, buttons, both cameras, auto-rotation, battery, charging, and
  USB serial and network work; Wi-Fi, Bluetooth and audio come up, with the
  iOS 8.4.1 firmware fetched for them. Its internal storage is left
  untouched until its raw NAND can be read.

## [0.4.4] - 2026-12-14

- The install system can erase iOS's partitions when the user chose to give
  Linux the whole disk ("Use the whole iPad instead" in the installers): the
  plan names each partition, the device checks every one against its table,
  keeps the table and puts the system over the whole disk. Anything not named
  stays untouched as before (docs/install-protocol.md, Plan).

- Every system built on Orchard can be typed on with no keyboard attached:
  a touch keyboard (postmarketOS's buffyboard) sits at the bottom of the
  console from boot, the console shrinks to fit above it, and it turns with
  the screen. Its own hide key leaves a small tab at the bottom edge, and a
  tap on the tab brings it back, on every device (`orchard-keyboard` does the
  same from a shell). It never runs where a desktop owns the screen.
  On arm64 and ARMv7, in the platform layer ([docs/keyboards.md](docs/keyboards.md)).

- `orchard-pair` pairs a Bluetooth keyboard from the console: it scans, lists
  the keyboards found, shows the code to type, and trusts the keyboard so it
  connects again after every boot.

## [0.4.3] - 2026-12-14

- On boards with more than one sound card (iPhone 5s to SE, iPad mini 2 to 4,
  iPad Air 2, iPad 6 and 7, iPad Pro 9.7-inch and second generation), the
  speakers are always ALSA's card 0, so plain ALSA programs play to them on
  every boot instead of sometimes to the microphone card (linux#468).

- The touchscreens of the iPad 6, 7 and 8 and the iPad Pros ignore a hand
  resting on the screen or gripping its edge, as iOS does, and an Apple
  Pencil's tip comes up as a pen beside the touchscreen: position, hover and
  touch, so drawing apps see a pen and the hand is ignored while it draws.
  Pencil pressure comes over Bluetooth and is not supported yet.

- A system running from a disk file on the computer (`orchard launch --disk`)
  no longer hangs for good when an answer from the computer is lost or makes
  no sense: after 15 seconds without one, the device asks the computer for a
  new session and sends what it still needs again. When the device's USB
  controller stops sending to the computer, its log now says so.

- The volume keys change the speaker volume on every board with speakers, on
  a plain console too. Speakers without a hardware volume (iPad 6, 7 and 8,
  iPad Air 2, iPad mini 4, the iPad Pros, iPhone 7 and later) get a software
  volume in their ALSA default device, so plain ALSA programs play at the
  level the keys set, and the iPhone 5 to SE, iPad mini 1 to 3 and iPad 3 now
  step their speakers' own volume. On a desktop, PipeWire's volume stays the
  one in charge ([docs/buttons.md](docs/buttons.md)).

- iPad mini 1, iPad 2 to 4 and iPhone 5: installing into a Linux partition
  that already takes all of Linux's space (one made by hand, or by the iOS
  resize) works. The installer splits the partition's last 512 MiB off as
  the boot partition, and the install system now writes that table instead
  of stopping with `plan-mismatch: The new LwVM header does more than add
  the planned entries over free space`.

- Arch Linux ARM and Fedora Remix are installable: the Orchard app lists
  them next to Omarchy A, Minimal Alpine and Debian. Each is the
  distribution's own packages with Orchard's kernel, which `pacman -Syu` or
  `dnf upgrade` keeps current (OrchardLinux/archlinuxarm,
  OrchardLinux/fedora; not official releases). Arch Linux ARM runs on
  64-bit and 32-bit devices; Fedora Remix on 64-bit ones only, and a 32-bit
  device lists it as not available, because Fedora has no 32-bit ARM
  version.

## [0.4.2] - 2026-12-14

- The power button no longer shuts the system down: every installed system
  has systemd-logind ignore the power key, and a keyboard's reboot, suspend
  and hibernate keys, so USB serial and SSH stay up (Debian on the iPad 6
  powered off on a press).

- The buttons work on every system built on Orchard, from its first boot and
  with no desktop: Power locks every session and turns the screen off, Power
  or Home turns it back on, and Volume Up and Down change the speaker volume
  at once where the board's speakers have a hardware volume (iPad 2, iPad
  Air, iPad 5). No button shuts down, restarts or suspends. It comes in the
  platform layer (`orchard-buttons`, systemd and OpenRC), on arm64 and ARMv7,
  and steps aside for a desktop that handles the buttons itself
  ([docs/buttons.md](docs/buttons.md)).

## [0.4.1] - 2026-12-14

- iPhone XR: cellular data over LTE with its Intel modem (gmelvill, linux#412).

- Every iPad, iPhone and iPod touch now has its screen scale in
  `/usr/lib/orchard/screens.json`, the 32-bit ones too (iPad 2 to 4, iPad
  mini, iPhone 4s and 5, iPod touch 5): their console gets the font for
  their scale, and desktops get the scale they start at. The 32-bit scale
  comes from the boot logo Apple made for each one, where the device tree
  is encrypted. Only the Apple TVs have no entry, because the connected
  display sets their scale. Where a panel's scale was tested on devices
  (Omarchy A's earlier table) that value is the one given: the iPhone 6
  Plus to 8 Plus start at 2.5, not Apple's 3.

- iPad Pro 4 12.9-inch: touch is switched on.

- Arch Linux ARM can publish its releases: `orchard.image.publish` accepts
  `--distro archlinuxarm`, for OrchardLinux/archlinuxarm, plain Arch Linux
  ARM with Orchard's kernel (not an official Arch Linux ARM release).

- A Fedora root gets Orchard's kernel as its own rpm package: the installer
  installs `linux-orchard-PLATFORM` with the root's `rpm` and records it, so
  the system's ordinary dnf upgrade keeps the kernel current
  (`install.base = "rpm"`; `orchard.image.publish --distro fedora`).

- Orchard's list of systems can say a system runs on one architecture only
  (`architectures = ["aarch64"]`), with a short reason for the other
  (`unavailable = { armv7 = "…" }`, at most 60 characters), so the app and
  `orchard install` list it as "64-bit only" on those devices instead of
  failing later.

- The text console is drawn at the screen's scale: every board whose screen
  has 2 or more pixels per point (the iPad 6 and every other Retina iPad and
  iPhone) boots with the Terminus 16x32 font instead of a tiny 8x16 one, from
  the first console line and in every distribution (linux#456, linux#457).
  `/usr/lib/orchard/screens.json` now gives the scale and panel size of 80
  boards from Apple's data, with the real pixels per point of the Plus
  phones (2.6087), so desktops no longer need tables of their own.

- Debian shows its swirl: the Orchard app draws the Debian logo on the
  device while it starts, as it does Omarchy A's wordmark, and Debian's own
  releases show it while they install and every time they boot
  (OrchardLinux/debian).

- Vulkan on the A7 to A10X tablets without a setting: apps that pick Vulkan
  themselves, such as Ladybird's GPU process, now get the GPU instead of
  drawing on the CPU (mesa#165). On the A10 the driver passes far more of
  the Vulkan conformance tests: 1D textures, texel buffers, subgroups,
  storage images in every shader stage, half-float rounding, indexed image
  arrays and render passes whose subpasses read each other's output now
  work, and cube arrays, which these GPUs lack, are no longer claimed
  (mesa#166-#170; iPad 6 sample: 75 % to 87 % of the applicable tests).

- A GPU memory unmap that cut two mappings at once no longer crashes the
  kernel on every board with a PowerVR GPU (A7 to A11); Ladybird hit it on
  an A11 (linux#452, DUGS's report).

- Debian is installable: the Orchard app lists it next to Omarchy A and
  Minimal Alpine. Plain Debian 13 from Debian's own packages with Orchard's
  kernel, which `apt upgrade` keeps current (OrchardLinux/debian; not an
  official Debian release).
- The 2020 iPad Pros (iPad Pro 4: J417, J418, J420, J421) show their chip as
  Apple sells it, the A12Z, in the device list, the device pages and the
  catalog; the 2018 ones keep the A12X. A board can name its chip with
  `[device] chip_name` where one chip ships under two names.
- Minimal Alpine's id is now `alpine` (`orchard install alpine`), after its
  repository, OrchardLinux/alpine. Its former id `minimal-linux` still names
  it: the list carries it as `formerly`, and `orchard.image.publish` accepts
  `--distro alpine` as well as `minimal-linux` for its old releases.

### Devices

- iPhone 8 Plus (Global, D21): hardware HEVC video decoding works (dugs).

- iPad Pro 4 (A12Z): features from Paul Praschl's own kernel show as
  untested until they run with Orchard.

## [0.4.0] - 2026-12-14

- iPad mini 1 (Global, P107): its touch, Wi-Fi and Bluetooth firmware come
  from its own restore image.
- A distribution can publish its releases from a repository not named after
  it, and Debian can publish at all: `orchard.image.publish` takes
  `--repository OWNER/NAME` (default `OrchardLinux/DISTRO`) and accepts
  `--distro debian`. Minimal Alpine now lives in OrchardLinux/alpine and
  Debian in OrchardLinux/debian, one repository each.

- The 2020 iPad Pros (A12Z) play sound on an external display connected to
  the USB-C port: it shows as the "HDMI / DisplayPort" output (from Paul
  Praschl's A12Z port).

- A Debian root gets orchard's kernel as its own Debian package: the
  installer installs `linux-orchard-PLATFORM` with the root's `dpkg` and
  records it, so the system's ordinary apt upgrade keeps the kernel current
  (`install.base = "dpkg"`).

- Battery charge limit and charging pause for iPads, iPhone 5s and iPod
  touch 6: stop charging at a chosen level, or run from the charger without
  charging the battery (Su6o's request, orchard#830; linux#448).

- Docker can start on every 64-bit device: the kernel now has network
  bridging, veth, the iptables tables Docker programs and the rest of what
  Docker's own configuration check calls necessary, all as modules that load
  only when a container runtime uses them (Su6o's report, omarchy-a#283;
  linux#445).

- Firmware recipes can carry the published keys of an iOS 8 or 9 restore
  image (`keys`), so the installer reads the firmware of the 32-bit boards
  straight from Apple's restore file, without a device. Keys for the iPad 2
  (k93), iPad 3 (j1, j2a), iPad mini 1 (p105) and iPhone 5 (n42); with
  tools#306 their installs no longer stop at firmware preparation
  (docs/firmware-recipes.md, Published keys).

- Extra initrd parts in `/etc/orchard/initrd.d/` (cpio archives, plain or
  compressed) are added to every boot entry after the kernel's own initrd and
  survive kernel updates, with release and dev kernel packages alike; removing
  one removes it from the boot partition at the next `boot-entries sync`
  (markkmark2's request, omarchy-a#301; docs/boot-contract.md, Extra initrd
  parts).

- A distribution's release says how much space its system needs:
  `minimum_bytes`, the least it installs in, and `recommended_bytes`, what
  the installer recommends, under `[install]`. Installers refuse less than
  the minimum and ask before installing below the recommendation; a release
  without them needs 10 GB in all, as before. New installs make the shared boot
  partition 512 MiB instead of 1 GiB, which still holds dozens of kernels;
  existing ones stay as they are. This is a distribution contract change
  (docs/distribution-contract.md, Space a system needs).

- A device installed from DFU mode now gets its short SSH name too (`ssh ipad`,
  `ssh ipad-2`): the install system tells the computer which unit it is.

- A warm restart into a new kernel (kexec) keeps every CPU core; before, the
  new kernel could come up with only one (vrazdalovschi).
- A device no longer restarts into recovery mode by surprise after a long
  sleep: Linux switches off the watchdog timer the boot loader can leave
  running, as iOS does. Tested with 12-hour sleeps on an iPhone 7 (Berkay
  Kösebay).

### Devices

- iPad mini 1 (Global, P107) is a supported board (infirms).
- iPad Pro 11-inch and 12.9-inch (2020, A12Z: J417, J418, J420, J421): Orchard
  builds for all four from Paul Praschl's A12Z port. iBoot loads their GPU and
  SmartIO firmware; Wi-Fi, Bluetooth and sensor firmware come from iPadOS 17.7.
  On his iPad Pro 11-inch the display (120 Hz), touch, GPU desktop, Wi-Fi,
  storage, USB-C, sensors, microphones and sleep work; the other three models
  are untested. With Orchard, the 12.9-inch touchscreen is not on yet, the
  speakers play only when asked for (no speaker protection), and the 11-inch
  touch firmware and the USB SuperSpeed table need an orchard (tools)
  release that converts them.
- A7 (iPad Air, iPad mini 2 and 3, iPhone 5s): the screen runs on the
  A7's own display driver instead of the boot framebuffer: page flips in
  step with the screen, apps drawn straight to the screen, 12 MiB of console
  memory freed, a colour curve for the night light, and a faster desktop
  (terminal scrolling at 38 instead of 31.5 frames a second). If the display
  is not as the boot loader should leave it, the boot framebuffer keeps it.
  Tested on an iPad mini 2 (cDurham, linux#440, linux#450).
- A7: the GPU runs at 450 MHz instead of 330 MHz, so the desktop is about
  15 % smoother (app drawer at 36 instead of 31 frames a second on an iPad
  mini 2), at about 170 mA more under load; `powervr.apple_perf_state=1`
  brings back the old clock (cDurham, linux#433).
- A7 to A11 boards without a display coprocessor: about 24 MB more free
  RAM; Linux gets the video memory the boot loader sets aside beyond the
  first screen (measured on an iPad mini 2; cDurham, m1n1#45).
- iPhone 8, 8 Plus and X (A11): the GPU changes its clock with the load,
  326 to 1140 MHz instead of a fixed 480 MHz, and the A11's GPU renders
  faster: no extra render pass for large draws (12 MiB tiler heap) and for
  blended draws on parts of the screen nothing has drawn on yet. Two faster
  ways to run the GPU's jobs are there to try, off by default
  (`powervr.g10p_joint`, `powervr.g10p_scenes` with `AGX_G10P_SCENES=2`)
  (ryzensnyper, linux#442, mesa#156, mesa#162, mesa#163).
- iPhone 8, 8 Plus and X: video plays with hardware HEVC decoding (BLTs-Ice,
  linux#430, orchard#827).
- A9 (iPhone 6s, iPhone SE, iPad 5): WebGL in Ladybird runs at 60 frames a
  second (brkosebay, mesa#158).
- iPad 2 (Wi-Fi, K93): sound works in the desktop: its CS42L63 card gets a UCM
  profile, so PipeWire offers the speaker, headphones, the built-in microphone
  and a headset's microphone on the headset jack (tlconde).
- iPad 7 (Cellular, J172): tested features recorded (aidrtech).
- A5 and A6 (iPad 2, iPad 3, iPad mini 1, iPhone 4S, iPhone 5): USB
  transfers to and from the computer no longer lock up, and writing to the
  device over USB is about twice as fast (tlconde, olekkut, linux#427).
- iPad 2 (Wi-Fi, K93): touch reacts in about 0.5 ms instead of 4.4 ms per
  report, with four times finer positions and the screen's real size, so
  taps and drags measure right (tlconde, linux#418).
- iPad 5: power off turns the iPad off; before, it stayed on with a frozen
  screen until Home and Power forced a restart. It uses the iPad 6's
  power-off, as iPadOS does; on a charger it restarts into the charging
  screen. Not tested on an iPad 5 yet.
- iPhone 6s and 6s Plus: the cellular modem gets its first firmware on
  installed systems; its drivers now load as modules once the system is
  mounted, and only where the modem exists.
- iPad Air 2 and iPad mini 4: they charge while asleep, waking on a
  Lightning plug or unplug like the A7 iPads, instead of dropping to 100 mA.
- iPhone 4s: Orchard builds for it and can hand it to Cascadia's loader, the
  same route as the iPad 2 and iPad mini. On the contributor's own build,
  Omarchy A booted from internal storage with display, touch, buttons, Wi-Fi,
  battery status, charging, and serial and SSH over USB working; these stay
  untested until confirmed on Orchard's kernel (sasobhabha).
- Apple TV 4K (1st generation): Omarchy A installs next to tvOS and both
  boot; the HDMI picture (1280x720), internal storage writes and USB
  networking are confirmed on the installed system (Nokiazg).
- The vibration motor is listed as its own feature: it works on the iPhone
  XR and the iPhone 6, should work on the XS, XS Max and 6 Plus, and is no
  longer counted as a speaker (andrew-terekhov).
- iPad 2 (Wi-Fi): Bluetooth starts and pairs, and both cameras give a
  clean picture: Orchard installs the Bluetooth firmware and the cameras'
  set-files from iOS 8.4.1. Touch with Orchard's own boot, rotation, the
  gyroscope and the light sensor are confirmed working (tlconde).
- iPad mini 3 (Cellular): Wi-Fi and Bluetooth work: Orchard installs their
  firmware from iOS, for the China model too. Display, touch, buttons,
  rotation, light sensor, battery, charging, SSH over USB, speakers,
  microphone and both cameras are confirmed on an installed unit. Orchard
  also installs the Murata radio files for every iPad mini 3, but a unit
  with a Murata module still loads the other files until they are picked
  automatically (soyrex, aidrtech).
- iPhone 5c: Orchard builds for both models. An iPhone 5c (Global) boots
  from DFU, and its display, backlight, buttons, gyroscope, compass, battery
  status, charging, and serial and SSH over USB work (Yojx21). It is
  described as the iPhone 5's board, so it gets everything the iPhone 5 has,
  hardware H.264 decoding included, and both accelerometers a 5c can carry.
- iPhone XR, XS and XS Max, iPad 8, iPad mini 5, iPad Air 3, iPhone 8,
  8 Plus and X: the screen shows a picture on units whose boot loader leaves
  one display power domain off. Some iPhone XRs stayed on the boot logo while
  SSH worked (#758); the fix follows a test on one of them (gmelvill).
- iPhone XR, XS and XS Max: the vibration motor can be driven, as a channel
  of the speaker card behind its Haptics Switch. The sound settings list only
  the speakers; the motor never shows up as an output. Tested on an iPhone
  XR (andrew-terekhov).
- iPhone 8, 8 Plus and X: the desktop and video draw much faster. The kernel
  no longer waits 2 ms after each GPU job, and the A11 runs every blended
  draw as its own job: a frame with 30 of them took 94 ms and now takes 17 ms.
  Tested on an iPhone 8 Plus (ryzensnyper).
- iPhone 8, 8 Plus and X: rounded corners in Firefox (buttons, boxes, the
  new-tab tiles) are drawn instead of showing as dark squares (ryzensnyper).
- iPhone 8, 8 Plus and X: video in Firefox stays smooth with the rounded-corner
  fix: the extra drawing passes are skipped on Firefox's large texture sheets
  (ryzensnyper).
- iPhone 7 and 7 Plus, iPad 6 and 7, iPad Pro (2nd generation): about a quarter less GPU load (30% to 23% on
  an iPhone 7), and small graphics on web pages no longer show blocks of
  other paths' coverage (Berkay Kösebay).
- iPhone 4S, 5 and 5c, iPod touch 5, iPad 2, iPad 3 and iPad mini 1: the second
  CPU core powers down only when an idle is long enough to pay off, as in iOS,
  so GPU-heavy frames stall less (Berkay Kösebay).
- iPhone 5 and iPad mini 1: the accelerometer reports new samples; iPad 2,
  iPad 3 and iPhone 5: the light sensor no longer reads 0 right after wake,
  so automatic brightness starts from the real light level (Berkay Kösebay).
- iPhone 6, 6 Plus, 6s, 6s Plus and SE, iPod touch 6, iPad mini 4, iPad 5
  and Apple TV HD: programs can scale, convert and rotate pictures and video
  frames on the chip's image scaler instead of the CPU (V4L2, such as
  GStreamer's `v4l2convert`): a 12-megapixel frame to 1920x1440 in under
  8 ms. Tested on an iPhone 6 and an iPhone 6s (Jeroen Trappers).
- iPad mini 4 and iPad Air 2: the Touch ID sensor, which Linux cannot use, is
  switched off after boot instead of staying powered. Tested on an iPad mini
  4 (vrazdalovschi).
- iPad 4: reading the internal storage is up to nine times faster (256 MiB in
  12.5 s instead of 116 s): each flash page is read once, by DMA. The iPhone 5
  and iPad 3 also read each flash page only once. Tested on an iPad 4
  GSM+CDMA (Diogo Martins).
- iPad 4: first step for the GPU: the kernel recognises the A6X's GPU and can
  start its four cores; the desktop does not draw on it yet (Diogo Martins).
- iPad 4: the accelerometer, gyroscope and compass are in the kernel. On an
  iPad 4 GSM+CDMA the accelerometer reads correctly held on each side and flat,
  so the screen can follow rotation; the gyroscope is detected (Diogo
  Martins).
- iPad Air 2 (Cellular): the accelerometer with auto-rotation, gyroscope,
  light sensors, speakers, microphones, both cameras, battery status and
  charging are confirmed working, and the screen turns off and on. Tested on
  a J82 (regas999).
- iPad Pro 12.9-inch (1st generation): charges at the charger's current.
  m1n1 hands its charger (a D2231) the input-current calibration from iOS,
  which the kernel needs to set the charger's limit; before, the charger
  driver did not start. Tested on a J99a (Eirik Hoem).
- Every 32-bit iPhone and iPad (A5, A5X, A6, A6X): m1n1 turns the watchdog
  on as soon as it starts, so a boot that stops before the USB console comes
  up restarts into iOS on its own. The iPhone 5 needed this to boot the
  m1n1 that Orchard builds for every 32-bit board.
- iPad Air, iPad mini 2 and 3, iPhone 6 and 6 Plus: the cameras get Apple's
  colour tuning files (set-files) too. Without them the picture can be
  tinted. The iPad Air installs the ones for its two known sensors, the other
  boards all 26 that iOS ships, and the driver picks the one for the sensor it
  finds. They are taken from each board's own iOS 12 restore image, reading
  about 4 MB of its 1.27 GB system cache.
- iPhone 6s Plus, iPhone SE and iPad Air 2: the cameras get Apple's colour
  tuning files. Without them the picture can be tinted. On the SE this is the
  front camera; its rear camera already had them.
- iPad Pro 12.9-inch (Cellular): installs on internal storage and starts from
  there with `orchard launch`. Until OrchardLinux/tools#261 is fixed, install
  it with `ORCHARD_USB_COMPAT=1`.
- A7 to A10 iPads and iPhones keep the full charging current from a computer or
  charger at full battery. Before, the input dropped to 500 mA whenever the
  battery reached its full voltage, and the battery then ran the desktop.
- iPad 6, iPad 7 and the A10X iPad Pros: the GPU's finished work is noticed
  within 1 ms instead of up to 10 ms, so the desktop and animations no longer
  lose most of a frame waiting on each GPU job.
- iPhone 7 and 7 Plus: the Home button works. It is a force sensor, not a
  real button, and the kernel now reads it and reports presses as Home, the
  same key every other board's Home button sends. Tested on an iPhone 7
  (Paul Scalise).
- iPhone 5: the kernel reads the chip's die temperatures and the power
  chip's temperature sensors (battery and others), and limits the CPU at
  103 °C and shuts the phone down at 105 °C, before heat can damage it.
  Tested on an iPhone 5 (Berkay Kösebay).
- Apple TV: the catalog knows every Apple TV with an A5 to A13 chip. The
  Apple TV HD (J42d) gets a build and has booted Orchard from RAM over its
  USB-C port, with no breakout cable: USB serial, USB networking and reading
  the internal storage work (Tom Ballard). The Apple TV (3rd generation)
  and its Rev A (J33, J33i) and the Apple TV 4K (2nd generation) (J305) are
  recognised in DFU mode, with their identity from Apple's restore images
  and updates.
- iPod touch: the catalog knows every iPod touch with an A5 to A13 chip.
  The iPod touch 7 (N112) gets a build (its device tree is in the kernel;
  nobody has booted it yet), and the iPod touch 5 (N78) is recognised in
  DFU mode, with its identity from Apple's restore images.
- Every board lists Apple's model numbers (the A-number on the back, such
  as A1600 for the iPad mini 3 Wi-Fi + Cellular), on its device page and in
  the catalog the website reads, so an owner can find their device by the
  number on its case.
- iPad 2 (Wi-Fi, K93): Orchard builds the board, with its firmware taken
  from Apple's restore image: touch starts in the kernel (no userspace
  loader), the screen turns the right way with the tablet, and Wi-Fi works
  without editing its settings file by hand. First results by Taissa
  (tlconde).
- iPad Pro 9.7 and 12.9 (A9X): an alarm or timer wakes the iPad from
  sleep, not only the Power button. Tested on a 9.7-inch iPad Pro (Dan
  Vang).
- Boards with the PowerVR GPU: power profiles can tune at run time how
  quickly the GPU clock rises and falls with the load (grierj, tested on
  the iPad Pro 10.5-inch).
- Boards with the PowerVR GPU: window buffers can be swapped out under
  memory pressure instead of staying in RAM. On a 1 GB iPad mini 2 the
  memory the system cannot reclaim dropped from 155 MB to 68 MB, and the
  desktop keeps drawing smoothly while under pressure. Tested on an iPad
  mini 2 (cDurham) and an iPad Air (nyg).
- Boards with Apple's hardware video decoder: a restart or a warm restart
  (kexec) during video playback no longer hangs. Tested on an iPad mini 4
  (vrazdalovschi).
- iPhone 8, 8 Plus and X: each frame the desktop shows is converted to the
  screen's 10-bit format about 20% faster, with the same picture. Tested
  on an iPhone 8 Plus (ryzensnyper).
- iPad Air, iPad mini 2 and 3: the display hardware is switched off in
  sleep, so the iPad uses about 0.3 W asleep instead of about 0.8 W. The
  iPhone 5s keeps its display on in sleep: nothing restores its panel yet.
  Tested on an iPad mini 2 over 9.6 hours (cDurham).
- iPad Air, iPad mini 2 and 3: turning a camera off waits until all of its
  memory traffic has finished, avoiding a possible hang. Tested on an iPad
  mini 2 (Etienne-T).
- iPad Pro 9.7 and 12.9 (A9X): power off turns the iPad off; before, it
  stayed on with a dark screen and drained the battery. Power alone starts
  it again; on a charger it restarts into the charging screen, as iPadOS
  does. Tested on a 9.7-inch iPad Pro (danlovaj).
- iPad Pro (A9X and A10X): charging no longer slows to a trickle and
  ramps up again about once a minute above ~85%. The charger now charges
  at full rate up to the battery's own voltage limit, read from the iPad's
  Apple device tree (4.35 V), instead of a fixed 4.2 V that is below a
  full pack. Reported on an iPad Pro 10.5-inch (neatsorg).
- iPad Air 2: the GPU no longer hangs once on the first geometry-heavy
  scene after every boot (THT).
- iPad mini 4: the light sensors use their factory calibration and report
  real brightness instead of 0. Bluetooth, the accelerometer and
  gyroscope, and the speakers and microphones work: Orchard now installs
  their firmware and sound profiles. The rear camera gets Apple's colour
  tuning file for its sensor; without it the picture had a green tint and
  red showed as brown. Tested on a J97 (Vasile Razdalovschi) and a J96
  (Tom Ballard).
- iPhone 6 and 6 Plus: touch works again after sleep, without reloading
  the driver.
- iPhone XS, XS Max and the A12 iPads: the boot screen shows the right
  colours, as on the iPhone XR.
- iPhone 8 Plus: light and normal taps are no longer dropped; a resting
  finger still doesn't count as a tap.
- iPhone 11 Pro Max: brightness can be changed. On every A13 board the
  battery's voltage and current and the chip's temperatures can be read,
  and JPEG images are encoded and decoded in hardware.
- iPad 4: USB serial and SSH over USB come up from a cold start, and the
  internal storage can be read (read-only), on all three models. Tested
  on an iPad 4 GSM+CDMA (Diogo Martins).
- iPhone 5 and the other 32-bit devices: the desktop no longer freezes or
  restarts during long hardware video playback, the kernel gains memory
  pressure reporting, the multi-generation page reclaim and zstd
  compression for idle swap, for better behaviour when memory runs low,
  touch on the iPhone 5 answers a little sooner, and the watchdog no longer fills the
  console with messages (Berkay Kösebay).
- iPhone 6 and 6 Plus, iPad mini 4 and iPad Air 2 (A8, A8X): the cameras
  start again. Since the kernel of 2026-12-08 they failed to start on every
  open. Tested on an iPad mini 4 (vrazdalovschi); reported on an iPhone 6
  (tcballard).
- iPhone 8 Plus (D211, D21): the rear, telephoto and front cameras work,
  with Apple's tuning for each sensor, and video is recorded through the
  phone's own H.264/HEVC encoder: 1080p at 30 and 60 frames a second and
  4K at 30 without a lost frame, where encoding in software loses frames
  and overheats the phone. The installer takes the cameras' and the
  encoder's firmware from Apple's restore images. Tested on a D211
  (BLTs-Ice).
- iPhone 8 and iPhone X (D20, D201, D22, D221): the installer also takes
  the A11 video encoder's firmware, the same image as on the iPhone 8
  Plus, so H.264 and HEVC video can be encoded in hardware there too
  (BLTs-Ice).
- iPhone 7 and 7 Plus, iPad 6 and 7 (A10): HEVC encoding above 4K at 30
  frames a second switches to the faster mode decision iOS uses at those
  rates, as on the A11 (BLTs-Ice).
- iPad Air 2: the whole tablet no longer freezes silently while Firefox
  runs. m1n1 keeps the CPU's NEON/FP clock forced on, which stopped the
  freeze on a J81; the A8 devices (iPhone 6 and 6 Plus, iPod touch 6,
  iPad mini 4) have the same core and get the same setting (thtro).
- iPhone XS, XS Max and XS Max (China): iBoot now loads the GPU firmware
  (from iOS 16.6.1, as on the iPhone XR), so the GPU comes up and the
  desktop can draw on it. Before, their boot recipe left the firmware out
  and m1n1 kept the GPU off (willthehuman, #689).
- iPad Pro 9.7-inch (Cellular): Wi-Fi works on an installed system
  (li0nic, #661).
- iPad 8: the screen shows a picture again. Since 0.3.24 it stayed dark,
  because the kernel tried to switch on a display power domain that iBoot
  leaves off on the iPad 8, and the display waited for it for good
  (BjoernSchilberg).
- iPad Pro 9.7-inch: the speakers play out of the box and are the
  default output, at the amplifier gain iOS uses, instead of staying
  silent with the headphones chosen even when nothing is plugged in. The
  headphones take over only while plugged in (danlovaj).
- Every device with a GPU desktop: WPE WebKit video, as in Omaweb, no
  longer crashes with heap errors when it reads back a video frame's
  planes. With Mesa 27.0.0.12 (brkosebay).
- iPhone 8, 8 Plus and X (A11): Mesa 27.0.0.11 has the first driver for
  their GPU, OpenGL ES 3.2 and Vulkan through the kernel's A11 GPU driver.
  On an iPhone 8 Plus, OpenGL ES 3.2 and Vulkan pass basic tests
  (ryzensnyper); the desktop does not draw through the GPU yet.
- 32-bit iPads and iPhones (A5, A6): the USB connection no longer wedges
  when one of the device's USB functions pauses between reads. During
  `orchard install --disk` on an iPad mini 1, every data channel stopped
  at once and the install hung (#599); the 64-bit boards have had this fix
  since November.
- Devices whose screen runs on the boot framebuffer (simpledrm), such as
  the iPad Pro 2: the desktop draws in step with the screen's refresh at
  30, 60 and 120 Hz, and the kernel keeps each window buffer's mapping
  between frames instead of mapping and unmapping it for every frame
  (grierj, tested on the iPad Pro 10.5-inch).
- The same devices, on 64-bit chips: frames are copied to the screen with
  fast streaming writes. On 10-bit panels such as the iPad Pro 2's, a
  desktop that already draws in 10-bit colour is copied as it is instead
  of being converted on every frame. With the 10-bit desktop of the new
  wlroots and labwc packages and Mesa 27.0.0.10, the screen copy took six
  times less CPU on an iPad Pro 10.5-inch and 1080p video played at 30
  instead of about 21 frames a second (grierj).
- iPhone 7 and 7 Plus, iPad 6 and 7 (A10): the display's second layer is
  offered as an overlay plane, so a video player or compositor can show a
  colour or NV12 video layer, scaled and placed anywhere on the screen,
  without the GPU drawing it (paulscalise1, tested on the iPhone 7).
- Devices with the hardware video decoder (A9, A9X, A10, A10X): the decoder
  sets up its memory tables only for what it maps and can map 4 GiB instead
  of 2 GiB. Sustained 1080p video at 30 and 60 frames a second played on an
  iPad Pro 10.5-inch (grierj).
- iPad 6 and 7, iPhone 7 and 7 Plus and iPad Pro 2 (A10, A10X): the kernel
  learns that GPU work is done from the GPU firmware's message instead of
  checking for it many thousands of times a second, saving CPU time and
  power while the GPU works (grierj, tested on the iPad Pro 10.5-inch).
- Every 64-bit device: less power at idle and in light use. The kernel's
  timer ticks 250 instead of 1000 times a second on the A9 and later, the
  CPU clock changes at most every 4 ms instead of on every short burst, the
  GPU starts at its lowest clock where the kernel scales it, and the Lightning
  charger driver looks at the port every 2 s instead of every 0.5 s while
  nothing changes (grierj).
- iPad 2, iPad mini (1st generation), iPad 3 and 4 and iPhone 5 (A5, A5X,
  A6): more drawing runs on the GPU instead of the CPU: drawing into
  textures (depth textures, mipmapped textures and mipmap generation), very
  long triangle lists and lines. Shaders with many texture lookups, such as
  glmark2's blur and refract, take the fast half-precision path, closer to
  iOS's code. With Mesa 27.0.0.10 (brkosebay).
- The A7, A8 and A9 devices, on the GPU desktop: partial clears and 4x
  antialiasing for more colour formats, and antialiased WebGL canvases in
  WPE WebKit browsers such as Omaweb show their content instead of staying
  blank. Logic operations draw on the GPU, and shaders that write to memory
  keep every write instead of losing those of hidden pixels. On the A9,
  alpha to coverage and alpha to one draw on the GPU
  (`PVR_G5P_ALPHA_COVERAGE=0` turns them off). With Mesa 27.0.0.10
  (brkosebay).
- Every device on the GPU desktop (A7 to A10X): each chip gets its own GPU
  memory-saving defaults, the A10 and A10X included. With Mesa 27.0.0.10
  (brkosebay).
- iPhone 6 and 6 Plus, iPod touch 6, iPad mini 4 and iPad Air 2 (A8,
  A8X): glmark2's shadow and terrain scenes draw on the GPU instead of
  being refused. With Mesa 27.0.0.10 (thtro).
- iPad 6 and 7, iPhone 7 and 7 Plus and iPad Pro 2 (A10, A10X): the GPU
  can draw into and read 10-bit colour images, so 10-bit panels such as the
  iPad Pro 2's show the desktop without converting each frame. With Mesa
  27.0.0.10 (grierj).
- iPhone 7 and iPhone 7 Plus: Bluetooth uses the phone's own address
  instead of Broadcom's default one, which every iPhone 7 shared, and runs
  at 3 Mbaud instead of 1.5, so its firmware loads faster (0.86 s instead
  of 1.28 s on an iPhone 7). m1n1 now takes the address from the Bluetooth
  node of Apple's device tree, where these phones keep it (paulscalise1).
- iPhone 7 and iPhone 7 Plus: a wake alarm wakes the phone from sleep. It
  used to stay asleep until a button was pressed (paulscalise1).
- iPhone X, XS and XS Max: a tap on the screen wakes the phone from sleep
  and lights the screen, as on iOS (17xande).
- iPhone 6 and 6 Plus: the rear camera can focus. The kernel now powers
  the lens motor, so autofocus moves the lens (tcballard).
- Every A7 to A12 device and the 32-bit devices: m1n1 no longer risks
  hanging when the host resets the USB port while a transfer is open; each
  wait of the reset now gives up after 1 ms (Etienne-T).
- iPad Pro 9.7-inch and 12.9-inch (first generation, A9X): Omarchy A can
  be installed. The kernel kept their internal storage read-only from its
  bring-up, so the installer stopped with "Writing the partition table
  failed: Operation not permitted" after iPadOS had made room
  (orchard#661). The storage now runs with the same settings as on the
  A9, where installs work.
- iPad Air 2 (A8X): geometry-heavy scenes, such as glmark2's refract and
  terrain, hang the GPU once and then run, instead of hanging on every run.
  After the first hang the kernel gives new GPU work more parameter memory
  (thtro, orchard#581).
- iPhone 7 and iPhone 7 Plus: the touchscreen works when the system takes
  longer than 30 seconds to mount its root file system. The kernel had
  switched the unused touch supply off by then, and the controller then
  failed to start, so the screen showed the desktop but ignored touches.
  The driver now switches the controller fully off and powers it up in the
  order and with the waits iOS's device tree gives (funcoleto,
  omarchy-a#317).
- A7, A8 and A9 devices: camera apps show the picture upright instead of a
  quarter turn off, as seen on the iPhone 6s Plus and the iPad Air. The
  kernel now reports each camera's mounting rotation on every chip, not only
  on the A10.
- iPad 8 and iPhone XR: the GPU desktop is smoother. The kernel now tells
  the GPU firmware when work is coming, as iOS does, so the GPU stays
  powered while it has work instead of waiting up to 16 ms to power back
  up for every drawing step (BjoernSchilberg).
- iPad 6, iPad 7, iPhone 7, iPhone 7 Plus and iPod touch 7 (A10): the
  CPUs slow down from 80 °C instead of running flat out until the device
  resets itself. Under a long load on both cores an iPad 7 held 78-80 °C at
  about 1.8 GHz for 5 minutes, where it used to reset. At 105 °C the device
  shuts down. The chip's temperatures appear in the hardware sensors. On the
  A9 and A10 the sensors report the latest reading, as iOS does, so a
  single short spike no longer slows the CPUs (ricktav, brkosebay).
- iPhone X, XS and XS Max: after sleep the touchscreen works the moment
  the screen comes on, instead of about 1.4 s later (17xande).
- iPhone XR and XS Max: Wi-Fi comes back from sleep without loading its
  firmware again or creating a new interface (17xande).
- Devices whose Bluetooth firmware depends on the Wi-Fi module: Bluetooth
  no longer restarts a second time in a rare race at boot, and stays off
  when it was unbound by hand (grierj).
- iPhone 6s and 6s Plus: the cellular modem starts. It boots its firmware
  (the boot loader comes from the IPSW) and answers QMI. With a userspace
  activation tool that is not part of Orchard yet, an iPhone 6s registered
  on LTE, sent SMS and carried mobile data at about 33 Mbit/s. The kernel
  appends the uplink trailer Apple's modem firmware needs when the rmnet
  link asks for it (jeroentrappers). Wi-Fi keeps working next to the
  modem: starting the modem no longer switches off the Wi-Fi chip, which
  had made Wi-Fi disappear on the nightly (li0nic, #690). Building the
  iPhone 6s and 6s Plus firmware needs orchard 0.3.23 or later.
- iPhone SE: the loudspeaker, the built-in microphones, the earpiece, the
  headset codec and both cameras with the torch work (Yojx21).
- iPhone 6 and 6 Plus: the ambient light sensor and the vibration motor
  work, the light sensor with the unit's own calibration (tcballard).
- iPhone 6, 6 Plus and iPad mini 4: the cameras are described, driven by
  the same camera driver as the iPad Air 2, with the ISP firmware from
  the IPSW (tcballard).
- iPad 6 and 7 and iPhone 7: desktop graphics are back at full speed,
  about twice as fast in some apps, while browsers' WebGL keeps its safety
  checks. Comes with the next Mesa update (brkosebay).
- Every Apple GPU: after the GPU restarts because a job hung, the device
  stays usable instead of refusing new work. On A7 to A9, depth and stencil
  memory a frame never loads is no longer allocated up front. Comes with the
  next Mesa update.
- iPhone 6 and 6 Plus, iPad mini 4, iPad Air 2 and iPod touch 6 (A8,
  A8X): apps draw into sRGB colour targets on the GPU, and sRGB textures
  show the right colours and transparency instead of over-bright colour and
  too-faint alpha. On A7 to A9, Vulkan apps whose shaders give global
  variables a starting value (Rust and WGSL apps such as OpenCode Rune) no
  longer abort at start. Comes with the next Mesa update (thtro).
- iPhone XS, XS Max and XS Max (China): the screen follows the phone's
  orientation. The always-on processor now runs its firmware from the
  IPSW and serves the accelerometer, gyroscope, compass, barometer and
  light sensor (17xande).
- iPhone XS, XS Max and XS Max (China): the earpiece, the bottom
  loudspeaker and the microphone work, with the XR's audio setup and the
  codec's speaker-protection firmware from the IPSW (17xande).
- iPhone 6s, 6s Plus, SE, iPad 5 and the A9X iPad Pros: the storage link
  saves power when idle, about 85 mW on the iPhone 6s (FarzadHayat).
- iPad Air 2: 3D work on the GPU is about 2.8 times faster. With the next
  Mesa update, depth is also stored and reloaded correctly, the desktop
  renders through Zink, and Firefox's WebRender no longer draws black
  windows (thtro).
- iPad 8 and every other device whose Bluetooth firmware depends on the
  Wi-Fi module's maker: Bluetooth loads its proper firmware at boot without
  a manual rebind, and the iPad Pro 2 models no longer lose Bluetooth when
  the Wi-Fi driver starts late. Devices with one firmware for every module,
  such as the iPad 6, iPad 5 and Apple TV 4K, skip the extra Bluetooth
  restart (BjoernSchilberg).
- iPhone XS Max: the desktop draws on the GPU (17xande).
- iPhone XS, XS Max and XS Max (China): Bluetooth stays on over sleep, and
  the screen lights in under 0.1 s after a wake instead of 2 s (17xande).
- iPhone XS Max: the touchscreen answers about 1.4 s after a wake instead
  of 2.7 s. The iPhone X, XR, XS, 11 and 12 touchscreens get the same
  start-up sequence (17xande).
- iPad Air: the panel switches off in sleep, so the tablet draws about
  190 mA asleep instead of about 340 mA (ricktav).
- iPhone 6s and every other device whose sensors run on the AOP (A9, A10
  and A12): an open rotation sensor no longer wakes the device about 30
  times a second in sleep (FarzadHayat).
- Every 64-bit device (A7 and later): idle I2C controllers power down
  between transfers, which saves power at idle (FarzadHayat).
- iPad 6: units whose USB serial name comes out at exactly 64 bytes launch
  again instead of failing with "no serial port for the device" (pawelwos).
- Every A7 to A12 device and the 32-bit devices: large RAM-boot uploads,
  such as a big initramfs, finish instead of stalling, reads from m1n1 of
  any size return the right data, and replies of certain sizes no longer
  hang the host (Etienne-T).
- iPhone XR, XS, XS Max and iPad 8: USB serial and SSH over USB come back
  after sleep. The USB controller is set up again on wake, as iOS does,
  instead of staying off until a reboot.
- iPhone XS Max: Omarchy A installs and starts from a usbliter8 board, with
  the display, touch, the buttons, internal storage, battery, charging and
  SSH over USB. It sleeps and wakes: three sleep/wake cycles came back with
  the screen lit in under 0.1 s, touch, Bluetooth and Wi-Fi (17xande).
- iPhone XS, XS Max and XS Max (China): the Wi-Fi and Bluetooth chip
  powers on, so Wi-Fi finds networks and the Bluetooth controller comes
  up, and the brightness slider and screen dimming work (17xande).
- iPhone 6 Plus: the loudspeaker and the microphone work. The iPhone 6
  gets the same audio, with its own speaker calibration (Plus2z).
- iPad Pro 9.7-inch, 10.5-inch and 12.9-inch (1st and 2nd generation):
  the charge rate is kept across sleep, plugging or unplugging the cable
  wakes the tablet, and charging no longer stays off after a wake until the
  cable is plugged in again (grierj).
- iPhone 5: USB networking (SSH, file copies, downloads over the cable) is
  faster and no longer stalls at the end of a transfer (brkosebay).
- iPhone 5: the new kernel brings Berkay's iPhone 5 drivers, each seen
  working on his development build and not yet run on a device in this
  form: the built-in loudspeaker, screen brightness, the touch screen, the
  Home, Hold and Volume buttons and the ringer switch, the battery's
  charge, voltage and temperature, charging from USB, the accelerometer
  and gyroscope, Wi-Fi and Bluetooth, reading the built-in flash
  (read-only, with the iOS System partition mountable), CPU speed that
  follows the load, and the front and rear cameras. Omarchy A's iPhone 5
  brightness curve now has a backlight to drive (brkosebay).
- iPhone 5 and iPad mini (1st generation): a touch controller that stalls is
  restarted a second later, and a finger left stuck down is lifted
  (brkosebay).
- iPhone 6s Plus: the built-in microphones record in the desktop, with a
  +26 dB boost in their UCM profile (the codec has no microphone gain). The
  iPhone 6s shares the profile (ricktav).
- iPad 8 (Wi-Fi): the desktop runs. The first frame a desktop draws no
  longer resets the tablet, and the touchscreen comes up and keeps working
  while swiping and drawing. The A12 touch bus fix also covers the other
  A12 and A12X devices (BjoernSchilberg).
- iPad 8 (Wi-Fi): Wi-Fi, sleep, screen off, screen rotation, the
  gyroscope and the speakers work. NetworkManager joins WPA2 networks and
  reconnects a few seconds after waking, and the screen follows the
  tablet's orientation. A Bluetooth keyboard pairs and types
  (BjoernSchilberg).
- iPad 8: the speakers play after every wake instead of staying silent
  until the sound modules are reloaded (BjoernSchilberg).
- iPad Air 2: writing to storage right after a wake finishes at once
  instead of stalling for more than a minute (thtro).
- iPad Air 2: idle GPU memory can be given back when the system runs low,
  as on the A7 and A8 iPads (thtro).
- iPad Air: the rear and front cameras work (ricktav).
- iPad Air 2: the rear and front cameras and both built-in microphones
  work (ricktav).
- iPad mini 4: the two light sensors work, as input for automatic
  brightness (markus-barta).
- Every 32-bit device (iPhone 5 and the other A5 and A6 boards): the
  kernel reads the live Apple device tree m1n1 hands over, which the
  installer needs to identify the device (brkosebay).
- Every device with Broadcom Wi-Fi: the radio goes back to sleep 200 ms
  after traffic instead of staying awake for 2 s, which saves about 590 mW
  at idle on the iPad Pro 10.5-inch (grierj).
- Every A7 to A11 device: USB serial, SSH over USB and the USB gadget come
  back after sleep instead of staying disconnected until a reboot (grierj).
- Every device that charges through Orchard's Lightning charger driver:
  charging no longer drops to 80 mA, and stays there until the cable is
  plugged in again, while the device works hard (danlovaj).
- iPad Pro 2 (J120, J121, J207, J208): full brightness stops at iOS's
  maximum instead of overdriving the backlight, about 1 W less at full
  brightness (johannSo).
- iPad 5: the TSMC models (J71t, J72t) throttle only from 100 °C, as iOS
  does, so long games and web pages keep full speed (WebGL: 50 to 60 fps);
  full brightness on every iPad 5 stops at iOS's level; and the J71t sets
  its battery charge current from battery temperature and voltage, as iOS
  does (brkosebay).
- iPad 2, iPad mini 1, iPad 3 and iPhone 5 (A5, A5X, A6): Mesa gets an
  OpenGL ES 2 driver for their PowerVR SGX543 GPU, Project Cascadia's,
  covering the A5's two cores, the A6's three and the A5X's four. Where the
  board's GPU firmware is not installed it steps aside, and the desktop
  keeps drawing on the CPU instead of showing a black screen. Comes with
  the next Mesa update (rzxvx, Simone99, brkosebay).
- iPad 3: the GPU switches on, and the screen shows each finished frame
  through the GPU's display controller instead of copying it. The screen,
  the boot console, touch and auto-rotation now share one landscape layout,
  so touch and rotation follow the screen in both orientations. The desktop
  draws on the GPU once Mesa's 32-bit GPU driver ships (alistairreay).
- iPhone 5: the kernel drives the A6's GPU with the firmware from the
  phone's own iOS, offers it to apps, and changes frames in the screen's
  vertical blank, without tearing. The desktop draws on it once Mesa's
  32-bit GPU driver ships (brkosebay).
- iPad mini (1st generation), iPad 3 and iPhone 5: turning the screen no
  longer falls back to copying frames, a failed copy no longer shows the
  boot logo, and the GPU starts when the first app opens it even if its
  firmware was not readable yet at boot (brkosebay).
- iPhone 8 (Global): the touchscreen works the way it does on the iPhone 8
  (GSM): it has the same controller, and 0xthe13's own working driver
  showed the Global model needs the GSM model's touch protocol. With touch
  working, owners can also set up Wi-Fi on the phone. Wi-Fi uses the same
  shared port as on the iPhone 8 Plus, and 0xthe13's driver confirmed its
  power and pins (0xthe13).
- iPad Pro 2 (J120, J121, J207, J208): the desktop draws on the GPU, through
  Zink on the A10X's PowerVR GPU, without any extra boot option. Comes with
  the next Mesa update (johannSo; tested by grierj).
- iPad Air 2 (J81, J82): the GPU driver runs the A8X's GPU with Apple's
  own firmware (compute, geometry and fragment jobs) for testers who boot
  with `powervr.exp_hw_support=1`. Orchard builds that firmware from the
  iPad's own iPadOS 15.8.8, and the boot loader hands the GPU its bridge
  settings from Apple's device tree (mattonik).
- iPhone 6s, 6s Plus and SE, iPad 5 and iPad Pro 9.7-inch and 12.9-inch
  (1st generation), on the GPU desktop: a GPU-heavy app, such as a WebGPU
  game in Firefox, can start its next frame while the GPU still finishes
  the last one, for a few percent more frames (brkosebay).
- Every A7 device (iPad Air, iPad mini 2 and 3, iPhone 5s), on the GPU
  desktop: drawing textures is about a third cheaper, and the shell's
  drawers open and scroll at about 35 frames per second instead of about
  24. Comes with the next Mesa update (cDurham).
- iPhone 6 and 6 Plus, iPod touch 6 and iPad mini 4, and the A7 devices
  (iPad Air, iPad mini 2 and 3, iPhone 5s) on the GPU desktop: when memory
  runs short, the GPU memory of apps that have been idle for a second is
  given back to the system, and returns the next time the app draws. On an
  iPad Air this took resident GPU memory from 220 to 92 MB (ricktav).
- iPad Air, iPad mini 2 and 3 and iPhone 5s, on the GPU desktop: the first
  touch after a pause of up to 10 seconds answers in about 35 ms instead of
  about 100 ms, because the GPU stays powered for 10 seconds after the last
  frame, as on the A8 (cDurham).
- iPhone 6, 6 Plus, 6s, 6s Plus and SE, iPod touch 6, iPad mini 4, iPad
  Air 2, iPad 5 and iPad Pro 9.7-inch and 12.9-inch (1st generation), on
  the GPU desktop: Google Maps in Firefox draws the whole map (roads,
  areas, water, buildings) instead of only labels and pins. Comes with the
  next Mesa update (brkosebay).
- The same A8 and A9 devices, on the GPU desktop: game shaders that the
  driver refused before now compile, so the parts of a scene they draw
  (seen in Need for Speed Most Wanted's WebGL port) no longer go missing,
  and small mipmap levels no longer pick up stale pixels. Comes with the
  next Mesa update (brkosebay).
- iPhone 6s, 6s Plus and SE, iPad 5 and iPad Pro 9.7-inch and 12.9-inch
  (1st generation), on the GPU desktop: WebGPU in Firefox works; pages
  render instead of stopping with "device lost" before the first frame,
  and WebGPU games skip clear passes that a later pass overwrites anyway.
  Comes with the next Mesa update (brkosebay, jeroentrappers).
- Every device on the GPU desktop (A7 to A10): the desktop gives back the
  memory of windows that have closed or resized after about 2 seconds,
  instead of keeping up to 32 of their buffers. On an iPad 5 this freed
  about 59 MB. Comes with the next Mesa update (brkosebay, cDurham).
- The A8, A8X, A9 and A10 devices on the GPU desktop (iPhone 6 to 7 Plus,
  iPhone SE, iPod touch 6 and 7, iPad mini 4, iPad Air 2, iPad 5 to 7 and
  the iPad Pro 9.7-inch and 12.9-inch (1st generation)): every OpenGL
  window, the desktop shell included, keeps 2 screen buffers instead of 4,
  as on the A7: about 50 MB less memory for the shell alone, at the same
  frame rate. Comes with the next Mesa update (brkosebay).
- The A7, A8 and A9 devices, on the GPU desktop: Firefox rebuilds far fewer
  GPU render targets while scrolling (about 80 % fewer on YouTube), GPU
  memory left over from renders that stopped is given back after 2
  seconds, and WebGL games with S3TC textures no longer keep a second copy
  of every texture in memory (an estimated 90 to 170 MB in Need for Speed
  Most Wanted), in Firefox and, on the A9, in Omaweb too. Comes with the
  next Mesa update (brkosebay).
- Every device on the GPU desktop (A7 to A10X): GTK 4 windows, such as
  GNOME Web's, use less GPU memory. A window that was resized no longer
  keeps its old buffers, and a window keeps 2 screen buffers instead of 4,
  at the same frame rate. On an iPad mini 2 with GNOME Web this left about
  80 MB more memory free. Comes with the next Mesa update (cDurham).
- iPad 6 and 7 (A10) and iPad Pro 2 (A10X), on the GPU desktop: Chromium
  draws WebGL, WebGPU and its pages on the GPU, and graphics are much
  faster. On an iPad 6 the WebGL Aquarium runs at 31 instead of 17 frames
  per second with 5,000 fish, and WebGPU samples at 60. Compiled shaders
  are kept on disk, so pages load faster the second time. Comes with the
  next Mesa update (ecooxai).
- Every device using OpenGL on Wayland: an app whose window buffer can't
  be allocated when memory runs short gets an error and recovers, instead
  of crashing at its next frame (upstream Mesa fix, brought in by
  brkosebay). Comes with the next Mesa update.
- iPhone 5s (N51, N53): the battery level shows and the phone charges,
  the loudspeaker and the microphone work, Bluetooth works with the
  phone's own address (headsets, and Bluetooth LE devices show up in
  scans), and the M7 motion coprocessor runs, so the accelerometer and
  gyroscope work and the screen rotates with the phone (ashtonamory).
- iPad mini 2 and iPad mini 3: the rear (5 MP) and front cameras work and
  show up in PipeWire, with the camera firmware taken from the iPad's own
  iOS (ricktav).
- iPad Pro 2 (J120, J121, J207, J208): the rear 12 MP and front 7 MP
  cameras and the flash work (grierj).
- iPad 7 (Wi-Fi and Cellular): the rear 8 MP and front 1.2 MP cameras
  work (ricktav).
- iPhone 8 Plus (D211, D21): both speakers play in stereo, the bottom
  loudspeaker and the earpiece, and the three microphones record
  (BLTs-Ice).
- Apple TV 4K (1st generation): a new device. It boots Linux from RAM
  through its hidden diagnostics port (with a breakout cable): USB serial,
  SSH over USB and the internal storage work, and its Ethernet port and
  Bluetooth come up (Nokiazg).
- iPad Air (J71, J72, J73) and iPad 5: the built-in speakers play at a
  usable volume. The CS42L81 codec's speaker gain is set to -6 dB instead of
  its quiet -24 dB default, and the volume slider works on top of it
  (ozz1ee-dev).
- iPad Pro 9.7-inch (J127, J128): it charges from Lightning at what the
  source allows, up to 2.4 A: USB-C chargers, Apple and Anker bricks,
  BC1.2 chargers and computers are each told apart. On the iPad Pro 2,
  wall chargers no longer stay at 80 mA (danlovaj).
- iPad Pro 9.7-inch and iPad Pro 2: a charger that drops out under load
  is held 200 mA lower until it is unplugged, instead of falling to 80 mA
  and climbing back every ten seconds or so, which charges faster.
- iPad Pro 9.7-inch (J127, J128): all four speakers play, the headphone
  jack works with plug detection, and the hardware video decoder is
  described for H.264 and HEVC; decoding is not yet checked (danlovaj).
- iPad Pro 12.9-inch (1st generation): the hardware video decoder gets
  its firmware from the tablet's own IPSW, as on the 9.7-inch; decoding is
  not yet checked.
- iPad Pro 2 (J120, J121, J207, J208): sleep no longer hangs with
  Bluetooth turned off (grierj).
- iPad Pro 2 and every other device whose sensors run on the AOP
  co-processor: the sensors, auto-rotation and microphones come up on
  every boot, instead of failing on most boots (grierj).
- iPad Pro 2: the storage link saves power when idle, about 330 mW less;
  the iPhone 7 and iPad 6 and 7 get storage link power saving too (grierj).
- iPad Pro 2: `orchard launch` starts the installed system instead of
  stopping at a black screen (johannSo).
- Every A7 and A8 device: scrolling and redraws are much smoother, about
  three times the frame rate when scrolling a terminal on an iPad mini 2
  (cDurham).
- iPhone 6s, iPhone 6s Plus and iPhone SE: the backlight goes dark when
  the screen blanks or the desktop turns the display off, and comes back
  at the same level; the iPads on the same display driver turn the
  backlight off with the display too (jeroentrappers).
- iPhone 7: changing colour settings, such as night light, before the
  first frame no longer flashes a black or garbage picture (paulscalise1).
- Notched iPhones (X, XS, XS Max, XR, 11, 11 Pro, 11 Pro Max): the screen
  description in `/usr/lib/orchard/screens.json` now also says where the
  notch is (its two ends and its depth), worked out from Apple's screen
  mask, so a desktop can keep content beside it and out of it when the
  phone is turned.
- iPad Pro 12.9-inch (1st generation): the touchscreen works and taps land
  under the finger, the screen turns with the tablet, the four speakers
  play, and the accelerometer, gyroscope, compass, barometer and both light
  sensors work. Orchard builds the touch and AOP firmware from the iPad's
  own iPadOS. The light sensors' lux is not calibrated yet. Tested on a
  J99a (Eirik Hoem); the Wi-Fi model (J98a) gets the same support.
- Apple TV HD (J42d): the desktop runs on the GPU over HDMI, Wi-Fi works
  and Bluetooth works: the Siri Remote pairs and connects. Orchard builds
  its Wi-Fi and GPU firmware from tvOS 15.6. Tested with Omarchy A 0.5.0
  (Tom Ballard).
- iPad 8: the desktop draws on the GPU. iBoot now loads the GPU firmware
  of iPadOS 16.6.1, the same file the iPhone XR and XS use, instead of no
  GPU firmware at all. On an iPad 8 (Wi-Fi), swipes ran at about 42 frames
  a second, and the WebGL Aquarium in Firefox ran at 36 instead of 9 frames
  a second (BjoernSchilberg).
- iPhone 5: Omarchy A installs on internal storage. Linux now writes to
  its own partitions of the built-in flash, while iOS's partitions stay
  read-only. In a test, `orchard install` replaced the Boot and Linux
  partitions with iOS and its data left as they were, and the installed
  system started with `orchard launch` (brkosebay).
- iPhone 5: Orchard builds the firmware for the hardware H.264 video
  decoder (VXD390) from the phone's own iOS 8.4.1 kernelcache. With it,
  hardware decoding ran at 105 frames a second at 360p and 74 at 720p
  (brkosebay).
- iPad 2, iPad mini (1st generation), iPad 3 and 4 and iPhone 5 (A5, A5X,
  A6): hardware-decoded video plays smoothly on the GPU. The GPU takes each
  plane of a decoded frame as it is, with no copy, and converts it to
  colour in 14 instructions instead of 140. On an iPhone 5 a 720p H.264
  clip plays at its full 30 frames a second instead of about 27, and
  YouTube at 360p in Omaweb rose from 10.9 to 14.1 frames a second.
  Clears, texture uploads, buffer writes and each draw also cost the CPU
  less. With Mesa 27.0.0.14 (brkosebay).
- iPhone 6, 6 Plus, 6s, 6s Plus, SE and iPhone 7: USB devices can be
  plugged in through a Lightning to USB camera adapter. The phone hands
  the port over to host mode and powers the adapter, as the A10 iPads
  already do (paulscalise1).
- iPhone 7 and 7 Plus: sleep works. The phone no longer resets into iOS
  while it goes to sleep, and the screen lights again after a wake instead
  of staying black with the backlight on (brkosebay).
- iPhone 7: moving the cable from a weak USB port to a stronger one
  charges at the new port's full current right away. A hub port that gives
  500 mA no longer holds the phone at 270 mA (brkosebay).
- iPhone XR: the speakers and the microphone keep working after sleep.
  Before, they stayed silent after the first sleep until a reboot
  (andrew-terekhov).
- iPhone 6 Plus: the headphone jack, the earpiece and the headset
  microphone work. The phone notices when headphones are plugged in, and
  the headset button plays and pauses (Plus2z).
- iPad 4: the accelerometer, gyroscope and compass work, and the
  accelerometer reads the right way round, so the screen can turn with the
  tablet. Tested on an iPad 4 GSM+CDMA (Diogo Martins).
- iPad mini 2 and 3: the panel switches off in sleep, so the tablet draws
  about 0.8 W asleep instead of about 1.2 W. Tested on an iPad mini 2
  (cDurham).
- iPad mini 2: with screen rotation on, a tablet lying still is no longer
  woken about 50 times a second by accelerometer samples. The motion
  coprocessor now sends a sample only when the tablet moves, or every 5
  seconds (cDurham).
- iPad 5: the power chip's temperature sensors (the junction and the
  thermistors) show in the hardware sensors (brkosebay).
- iPad Pro 9.7-inch: an install includes the touchscreen firmware, so
  touch works on a fresh install. Before, installs left it out and it had
  to be copied by hand (danlovaj).
- A7 to A12 devices: a connected computer can wake the device from sleep
  over USB. While the USB connection is kept over sleep, traffic from the
  computer (SSH over USB, for example) wakes it, where before only a
  button or an alarm did. Tested on an iPad 5 (brkosebay).
- The A8, A8X, A9 and A10 devices: the screen shows GPU buffers directly
  through the display DART again by default. The switch happens between
  two frames, and the kernel checks that the boot picture still reads
  back correctly; if it doesn't, the screen goes back to the old mode
  (`adbe.dart_scanout=0` turns it off). Tested on an iPad 5 (brkosebay).
- Every device on the GPU desktop (A7 to A10X): an app's GPU buffers take
  memory only for the parts the app actually uses, instead of all of it at
  first use. Under a WebGPU game, 38 to 42 MB of Firefox's GPU memory was
  never used but still taken (brkosebay).
- Devices with the hardware video decoder: decoding keeps going when a
  video switches from 720p to 1080p, as YouTube does in Firefox. Before,
  decoding could not resume after the switch (brkosebay).
- Devices with the hardware video decoder: video decoded through VA-API
  keeps its last frames. Before, they came out black at the end of a video
  and just before a change of resolution, as in adaptive streaming, and
  FFmpeg crashed or stopped with an input/output error at the end of a
  hardware decode. Tested on an iPhone 7 (paulscalise1).
- iPhone 6 and 6 Plus, iPod touch 6, iPad mini 4 and iPad Air 2 (A8,
  A8X): the GPU offers OpenGL ES 3.1 instead of 2.0, so Firefox has WebGL 2
  and OpenGL ES 3 apps start. Mipmaps are made on the GPU (about 12 ms
  instead of 150 ms at 1600x1200), and glmark2's refract runs at 31 frames
  a second instead of 6. Shaders get correct square roots, sines and
  cosines, so refraction and lighting draw right, and vkcube runs on
  Vulkan. Tested on an iPad Air 2. With Mesa 27.0.0.13 (thtro).
- Every device on the GPU desktop (A7 to A10X): apps that clear depth
  between passes, such as glmark2's refract and shadow, draw every frame
  instead of only the first. Before, Zink threw those depth clears away.
  With Mesa 27.0.0.13 (an upstream Mesa fix; thtro found the cause).
- iPhone 6s, 6s Plus and SE, iPad 5 and iPad Pro 9.7-inch and 12.9-inch
  (1st generation), on the GPU desktop: WebGPU pages that ask for
  timestamps, such as the computeBoids sample in Omaweb, run instead of
  crashing the browser's GPU process. Compute shaders that write RGBA8
  images store the right values, so the particles sample draws instead of
  staying black. An app whose GPU work failed to record, such as Dolphin,
  gets an error instead of sending half-built work to the GPU. Tested on
  an iPad 5. With Mesa 27.0.0.14 (brkosebay).
- iPad 6 and 7, iPhone 7 and 7 Plus and iPad Pro 2 (A10, A10X), on the GPU
  desktop: Omaweb draws its pages and WebGPU canvases correctly. Before,
  pages were blank or showed stretched slivers, and some canvases stayed
  black. WebGPU shadow-mapping samples run at 60 frames a second instead of
  losing the device, ETC2, EAC and ASTC compressed textures show the right
  texels, and pages with many-stop gradients no longer lose their drawing.
  Tested on an iPhone 7. With Mesa 27.0.0.14 (brkosebay).
- iPad 6 and 7, iPhone 7 and 7 Plus and iPad Pro 2 (A10, A10X):
  antialiased rendering can shade each sample on its own (OpenGL ES 3.1
  sample shading: dEQP's sample shading tests pass 346 of 346 instead of
  170). Two multisampled Vulkan cases that crashed now run, and compute
  shaders that read 16 textures or use large workgroups compile again.
  Tested on an iPhone 7. Comes with the next Mesa update (paulscalise1).
- iPhone 8, 8 Plus and X (A11): Mesa's A11 driver draws correctly.
  Translucent menus blend once instead of showing darker squares, mipmaps
  and texture arrays read the right texels, each draw runs once instead of
  twice, and depth is kept between batches, so Firefox no longer loses its
  text and images. Several apps drawing at once no longer crash the
  kernel. Checked on an iPhone 8 Plus. Comes with the next Mesa update
  (ryzensnyper).
- Every device on the GPU desktop: OpenGL windows, the shell included, are
  drawn already turned to the screen's orientation, so the compositor no
  longer has to turn each frame. In landscape the shell's wallpaper, bar
  and drawer stay upright. `MESA_GL_PREROTATE=0` turns this off. Comes
  with the next Mesa update (brkosebay).

### Install & launch

- An installed system records which kernel package it got, next to its
  release (orchard#404).
- `--disk` works on 32-bit devices: their USB controller loses data in
  large transfers, so the device reads at most 16 KiB at a time and asks the
  computer to send in pieces (tlconde, orchard#819 with tools#295).
- The 32-bit boards (iPad 4, iPhone 5 and the other A5 and A6 devices)
  install over USB without the live device tree, which the 32-bit m1n1
  route doesn't publish: the install system takes the device's identity
  from the add-on the computer made for that unit, and reads USB in small
  pieces, so the stream no longer loses its framing. An interrupted install writes only what differs when
  it resumes, and `/boot` on an installed 32-bit system no longer waits on
  a late volume ID. m1n1 never reads boot files past the end of the boot
  partition (Shayne Legault, m1n1#36 to #39).
- The systems the Orchard app offers come from orchard's list of
  distributions (`distributions.toml`), published with every build: a new
  system or channel reaches every app without a new app. Omarchy A's
  choices are Edge (every merged change, the default, listed first) and
  Stable, the names the tablet uses (`omarchy-channel-set`).
- A distribution's release can be only its system: its manifest needs no
  platforms, install tools, Pongo, m1n1 or Cascadia loaders any more, and
  names its root's architecture instead (`architecture = "armv7"` for a
  32-bit root). `orchard.manifests` accepts it and `orchard.image.publish`
  publishes it; the installer takes the rest from the orchard build the
  user chooses. Releases that still name their platforms are checked as
  before.
- A9X iPad Pros start an installed system from internal storage:
  `orchard launch` no longer stops with "this loader has no storage
  support for the device", as m1n1 now reads their storage. On an iPad Pro
  9.7-inch, Omarchy A installed on internal storage starts from there
  (danlovaj, m1n1#33).
- A freshly installed system no longer starts with a failed unit:
  `orchard-ready.path`, which tells the installer the system is ready on
  its first start, ended `failed` (trigger-limit-hit) in
  `systemctl --failed` (orchard#486).
- Installs over USB keep the same USB identity through the hand-off to the
  install system, so macOS can reuse the accessory approval it already
  has. The installer reports a disk error as soon as the root writer
  stops, and a root stream that gets no data for 180 seconds starts again
  instead of hanging. Seen on an iPhone 5 (brkosebay).
- `hardware-check` keeps every internal disk read-only, including disks
  that appear or register again later: it checks every second instead of
  once at start. Its Wi-Fi check pings the gateway through the Wi-Fi
  interface, and a failed download is no longer reported as passed
  (17xande, kn728570-2).
- An iPhone or iPad that is already jailbroken can install Resize APFS
  from Cydia, Sileo or Zebra by adding one source,
  `https://github.com/OrchardLinux/packages/releases/download/repo-ios/`,
  with jailbreaks that install into the system (iOS 12 to 14) and rootless
  ones (under `/var/jb`).

### Simulator

- The simulator starts the GPU desktop again, with its animations (on
  software OpenGL), and stays on the newest Omarchy A dev build: starting it
  updates it the way a tablet updates, usually in under a minute, instead of
  rebuilding the disk from a 700 MB download. It no longer crashes on the
  iPhone frame, shows no placeholder text before the desktop, and no longer
  freezes (and drops its network) after a while.
- The simulator's Power button can be held, so Omarchy A's long Power
  press, which opens the Omarchy menu, works. Before, a press put the
  screen out at once. Power still wakes the simulator from sleep.

### Building

- The kernel configuration comes from the kernel's own defconfig: every build
  makes its `.config` from the commit it builds, so a kernel change to a
  defconfig no longer needs an orchard change. Orchard keeps no copy, and
  `tools/kernel-tree/take` is gone. Every dev build and release publishes
  each platform's expanded configuration as `config-<platform>`.
- Releases carry the newest kernel and m1n1 from their main branches, like
  dev builds, and name those commits in their notes and `release.json`:
  a merged kernel or m1n1 change reaches the next release without anyone
  moving a lock by hand.
- Distribution contract: `producers/install_script.py` is gone. A
  distribution release's `install.sh` is tools' `distribution-install.sh`,
  and a local build installs with `orchard install
  out/releases/VERSION/index.toml`; Omarchy A and Minimal Linux no longer
  write one beside a local build.
- "Nightly" is retired: the newest dev build is named by the release `dev`
  (`dev/latest.json`), the name distributions build with
  (`HARDWARE_TAG=dev`).
- Root images build faster. On x86_64 hosts the image tools run natively
  instead of under arm64 emulation, about 3.5 minutes instead of 25 or more
  (grierj). The root's blocks are packed at zstd level 12 instead of 19:
  about ten times faster, for a file about 1.7 % larger, and unpacked on
  the device just as fast.

## [0.3.24] - 2026-12-05

### Install & launch

- The Amethyst route also serves iOS 12.0 and 12.1: devices there make room
  without DFU mode too (`orchard resize --amethyst`, Resize APFS 0.5.1).

## [0.3.23] - 2026-12-05

### Devices

- iPad 3 (J1, J2, J2A): the 1 MB L2 cache is switched on, so memory is
  about twice as fast and the J2A boots to the desktop in about 45 s
  instead of 70 s (Developerr86).
- iPad 3 and iPad 4 (J1, J2, J2A, P101, P102, P103): full-screen updates
  take less than half the CPU time, and the screen also offers a
  landscape mode (2048x1536), so the desktop can turn sideways without
  turning every frame in software (Developerr86).
- iPad Pro 9.7-inch and 12.9-inch (1st generation) (J127, J128, J98a, J99a):
  Orchard builds the SmartIO firmware the audio DMA needs from each iPad's
  own iPadOS, the same image on all four (needs tools 0.3.17 or newer;
  verified on J128 by danlovaj). The iPad Pro 9.7-inch Cellular's (J128)
  firmware build no longer stops on its kernelcache's hash.
- iPad Pro 2 (J120, J121, J207, J208): sound profile matches the headphone jack
  control on I2C bus 2 so the desktop defaults to the built-in speakers when
  headphones are unplugged and switches automatically on plug/unplug (grierj).
- iPhone 5s (GSM): the touchscreen and Wi-Fi work, verified on installed
  Omarchy A 0.4.8. Orchard builds their firmware from the iPhone's own IPSW.
  The iPhone 5s (Global) gets the same support, with the Wi-Fi firmware
  for its own module.
- iPad Pro 2 (12.9-inch Cellular, 10.5-inch Wi-Fi and Cellular) (J121, J207,
  J208): Bluetooth Patchram and regulatory firmware are extracted from iPadOS
  (USI and MUR modules); Bluetooth audio (A2DP playback and HFP mic) and input
  (HID keyboard) verified on J207 (grierj).
- iPhone SE (2nd generation): touch, on the iPhone 8's driver. iPad 9:
  Orchard builds for it and boots it through usbliter8, as the A13
  iPhones; Wi-Fi and touch follow. Not started on either yet.
- iPhone 11, 11 Pro, 11 Pro Max and SE (2nd generation), the A13: Orchard
  builds for them and boots them through usbliter8, as the A12. Not started
  on one yet. They get USB, storage (the system's area only; iOS's
  firmware and settings areas stay read-only), Wi-Fi and Bluetooth with
  their firmware from iOS 17.7, and touch on the iPhone 11, 11 Pro and
  11 Pro Max.
- Every A7 device (iPad Air, iPad mini 2 and 3, iPhone 5s): the GPU driver
  starts with the clocks and voltages of the device's own chip, read at each
  boot, and stays at one steady clock until clock changes work on the A7
  (Christopher M. Smith; tested by ricktav, Etienne-T and cDurham).
- iPhone 8, 8 Plus and X: the GPU starts and runs compute work. Orchard
  installs its firmware from the iPhone's own IPSW.
- iPad mini 2 (Wi-Fi): the accelerometer works. The installed desktop turns
  the screen with the iPad.
- iPads whose backlight is driven by the PMIC: the screen goes dark when the
  iPad powers off. On A9, A10 and A11 devices the AOP sensors keep working in
  long sessions.
- iPad mini 3 (Wi-Fi): the gyroscope and compass work, and it charges, from a
  computer's USB port and from an Apple wall charger (en3r0).
- iPad Pro (10.5-inch, Wi-Fi) (J207): verified on installed Omarchy A 0.4.8 —
  backlight, buttons, accelerometer (auto-rotate), gyroscope, ambient light
  sensors, Wi-Fi, battery status, speakers, headphones, microphones, USB serial
  and network, hardware HEVC decoding, and s2idle suspend/resume all work (grierj).
- iPhone 7 and 7 Plus: a sound profile for their sound card, so the desktop
  picks the loudspeakers and the built-in microphone by default.
- iPad 3 (GSM): backlight, battery status, speakers, microphone and USB serial
  work (alistairreay).
- iPad Pro (9.7-inch): the touchscreen, accelerometer, gyroscope, compass,
  barometer and both light sensors work on the Cellular model (danlovaj); the
  Wi-Fi model gets the same support. Touch needs the next tools release to
  build its firmware.
- Tailscale works fully on every 64-bit device: exit nodes, subnet routes and
  its firewall rules (kfei).
- iPhone 6s and 6s Plus: sound can play through the earpiece. On these and the
  iPhone 7, plugging in headphones while sound starts no longer freezes the
  sound system (jeroentrappers).
- iPhone 6s and 6s Plus: the four built-in microphones record; verified on
  the iPhone 6s (TSMC) together with the earpiece (jeroentrappers).
- iPhone 6, 6s, SE and 7 families: charging can stop at a chosen battery level
  and resume below a lower one (jeroentrappers).
- iPad Pro (9.7-inch): no longer freezes right after boot when the CPU speeds
  up (danlovaj).
- A9 devices (iPad 5, iPhone 6s, SE): the GPU keeps one shared 32 MiB memory
  pool however many apps draw, instead of 32 MiB per app, and reports finished
  work about three times sooner. On every Apple GPU, sending work to the GPU
  costs far less CPU (about 9.5 % down to 1 % while scrolling Firefox on the
  iPad 5) (brkosebay).
- iPhone 6, 6s, SE and 7 families: charging can also be paused while the
  phone keeps running from the cable, and the charge current can be capped
  (ricktav).
- iPhone 8, 8 Plus and X: the GPU keeps working past its first 256 jobs, and
  a GPU memory fault is reported with its cause at once instead of as a
  timeout five seconds later (ryzensnyper).
- iPad 7 and iPad 8: touch no longer stays dead after waking from sleep, with
  the fix the iPad 6 already uses (reported by ricktav).
- iPad 3: the accelerometer, gyroscope, compass and light sensor work on the
  GSM model; the Wi-Fi model gets the same support (alistairreay).
- iPhone 8, 8 Plus and X: after a GPU fault the GPU starts again cleanly,
  without the old fault stopping it right after the restart (ryzensnyper).
- iPhone XS Max: the screen shows the console and the desktop instead of
  turning solid red as Linux starts. Every A12 device keeps that part of the
  display powered (17xande).
- iPad Air and iPad mini 2 and 3: powering off switches the iPad off instead
  of leaving it on with a dark screen; on a charger it restarts into the
  charging screen, as after iOS shuts down (nyg).
- iPhone 7 and 7 Plus: the screen runs on the iPhone's display controller:
  smooth page flips, the factory colour calibration kept under a night light,
  and the panel asleep while the screen is off (paulscalise1).
- iPad Pro 2 (12.9-inch and 10.5-inch): plugging in and unplugging headphones
  is detected, and no headset is reported at boot when none is plugged in.
  The battery status no longer drops out for the whole session after one slow
  read at boot (grierj).
- iPad Pro 2 (12.9-inch and 10.5-inch): charges at 500 mA from a computer's
  USB port instead of 80 mA, and a sagging cable or charger lowers the
  current a step instead of dropping charging to 80 mA (grierj).
- Every device with the hardware video decoder (A9 to A12): the decoder
  switches off when no video plays, which saves battery (grierj).
- A9, A10 and A11 devices: motion sensors run only while something reads
  them, so the unused gyroscope, compass and barometer no longer wake the
  system many times a second (grierj).
- iPhone 7 Plus: the rear, telephoto and front cameras work. The Qualcomm
  model gets the same support (johnbeatty).
- iPhone 6s: the rear and front cameras work, rear up to 1080p at 60 fps and
  front 720p at 30 fps, with each camera module's own tuning. Orchard installs
  their firmware and tuning files from the iPhone's own IPSW. No exposure,
  focus or white-balance controls yet (jeroentrappers).
- iPhone 6s Plus: the rear camera streams 1080p at 30 fps and the front
  camera 720p, on both models. Orchard installs their firmware from the
  iPhone's own IPSW (ricktav).
- iPhone 6s and 6s Plus: the rear flash works as a torch, from the desktop's
  torch toggle, with four brightness steps. iPads without a flash no longer
  show a torch toggle that does nothing (ricktav).
- A9, A10 and A11 devices: the accelerometer, gyroscope, compass and
  barometer no longer fail reads at random when a program polls them slowly,
  once a second (grierj).
- iPad Pro 2 (12.9-inch and 10.5-inch): the screen refresh rate can be set to
  120, 60, 48, 30 or 24 Hz on both sizes; the 10.5-inch was fixed at 60 Hz
  before. 60 Hz stays the default, and 24 Hz saves about 0.4 W when idle
  (grierj).
- iPad Pro 2 (12.9-inch and 10.5-inch): if the battery gauge stops answering,
  the system stops asking it after a few tries instead of retrying it for
  ever, and tries again once a minute, so the battery comes back by itself
  after a short silence such as around sleep (grierj).
- iPad Air 2: the screen runs on the iPad's display controller, with smooth
  page flips at 60 Hz (mattonik).
- iPad 3: the Home, power and volume buttons and the side switch work; it
  sleeps and wakes with Home or power, and charges from computers, hubs and
  wall chargers at the current each can give, up to 2.4 A from a Mac. The
  64 GB model's flash is read too, so Omarchy A runs on it (alistairreay).
- iPad 2 and iPad mini (1st generation): sleep, and Home or power wakes them,
  as on the iPad 3 (alistairreay).
- 32-bit devices: pacman installs packages without turning off its download
  sandbox (brkosebay).
- iPad Air and iPad mini 2 and 3: the desktop can run on the GPU, with
  Mesa's PowerVR Vulkan driver for the A7, when it is switched on with the
  kernel option `powervr.exp_hw_support=1`; by default the desktop draws in
  software. On the GPU, Firefox and Epiphany draw pages with their text and
  images whole, and the desktop's windows take about a quarter less memory
  (ricktav).
- iPod touch 6, iPhone 6 and 6 Plus and iPad mini 4: Firefox draws pages on
  the GPU with hardware WebRender; before, a page stayed dark with no text.
  More shader forms run correctly on the A8 GPU (brkosebay).
- A9 and A10 devices: more apps draw correctly on the GPU: two render
  passes that hung the GPU, compressed textures, texture gathers, small mip
  levels, storage images and more texture formats are fixed or added,
  OpenGL through Zink has fewer failed draws, and fewer apps crash when they
  close (jeroentrappers).
- A9 devices (iPad 5, iPhone 6s, 6s Plus and SE): Firefox renders long pages
  it skipped or crashed on before, and scrolls heavy pages faster (YouTube
  from 14 to 20 frames a second on the iPad 5), with far less CPU and kernel
  work per frame; the A8 devices share the better ordering of GPU work
  (brkosebay). A draw that could hang the GPU is now refused instead
  (jeroentrappers).
- A10 devices (iPhone 7 and 7 Plus, iPad 6 and 7): many more OpenGL and
  Vulkan features work on the GPU: compute shaders with large workgroups,
  storage images and textures, indirect draws, 2x, 4x and 8x multisampling,
  advanced blend modes and robust buffer access, with fixes for hangs and
  wrong pixels. A set of 40 OpenGL ES tests on the iPhone 7 went from 22 to
  40 passing (paulscalise1).
- iPad Air and iPad mini 2 and 3: apps that colour with uniforms draw up to
  nine times faster on the GPU; a full-screen draw of one colour went from
  57 ms to 6.5 ms on the iPad mini 2 (cDurham).

### Install & launch

- Devices on iOS 12.2 to 13.7, the iPhone 5s, iPad Air and iPad mini 2 and 3
  included, can make room for Linux without DFU mode and from any computer:
  the Amethyst route comes first for them (`orchard resize --amethyst`).
- iPad Pro 2 (12.9-inch and 10.5-inch, Wi-Fi and Cellular): `orchard launch`
  starts the installed system from internal storage; Linux is up in 16 s on
  the 10.5-inch Wi-Fi (grierj).
- 32-bit iPhones and iPads: `orchard launch` finds the installed system's
  boot entries and starts them from flash, seen on the iPhone 5 (brkosebay).
- Every device names its ECID in its USB name while m1n1 runs, so the
  launcher tells several connected devices apart and recognises each one
  across boots. macOS asks once per device to allow the accessory after
  this update (brkosebay).

### Simulator

- `simulator/setup` makes the simulator's disk from a local `orchard build` of
  Omarchy A (`simulator/setup --replace DIR`), without downloading a release.
- The simulator runs an Omarchy A release exactly as a tablet install has it:
  the account the release declares (admin actions ask for the password), no
  forced GPU desktop, sleep and no service of the simulator's inside. Power
  puts it to sleep and wakes it again, as a tablet's button does. The GPU and
  Software Desktop menu and turning the frame are gone with the service.
- The simulator's screen comes back after sleep (it stayed dark after waking),
  on the iPhone 7 too (it did not start as the iPhone 7).
- The simulator's window darkens when the system turns the screen off, and
  Home wakes it from sleep, as on a tablet; typing and touch do not.

## [0.3.22] - 2026-12-03

### Devices

- iPhone XR: the desktop runs on the GPU, and the GPU keeps working after the iPhone wakes from sleep.

## [0.3.21] - 2026-12-03

### Install & launch

- [Removing iOS](docs/remove-ios.md): on a device too small to keep iOS next
  to Linux, delete iOS's partitions from a RAM session and install Linux on
  the whole disk. The hardware-check RAM system carries `sfdisk` again for it.
- Every 32-bit iPhone and iPad (A5, A5X, A6, A6X) starts the same way as the
  64-bit ones: from DFU mode a Pico entered, or from kDFU, through Apple's
  patched iBSS and iBEC into m1n1, which starts Linux. The iPad 3, iPad 4,
  iPhone 4s, iPhone 5 and 5c and the remaining iPad 2 and iPad mini models
  get this route too, and the m1n1 it starts now boots the iPhone 5. An
  iPhone 5 has booted Linux this way; the A5, A5X and A6X boards have not
  run it yet. Cascadia's loader stays as the A5 fallback (`--boot autogo`).

### Devices

- iPad mini 3 (Wi-Fi): the accelerometer works, and the screen turns with
  the iPad. Its motion coprocessor now gets the 32 kHz clock it needs to
  start (en3r0).
- iPhone 8 and 8 Plus: the touchscreen works on every unit. They come with
  different touch controller variants, and each now gets the firmware for
  its own (MasadaIV).
- iPhone XS, XS Max: the touchscreen, on the iPhone X's touch driver.
- iPad 8: the speakers, on the A12 speaker card. Neither has run on these
  devices yet.
- iPhone XS, XS Max and XS Max (China): Wi-Fi and Bluetooth, with their
  firmware from iOS 17.7, and the light sensor. Not tried on these phones yet.
- Every 32-bit iPhone and iPad shows its screen through simpledrm, as the
  64-bit ones do. The iPad 3 and iPad 4 come up upright in portrait, console
  and desktop alike; the iPad 2 keeps its landscape screen. The boot console
  still shows on every board.
- iPhone XR: both speakers play, as on iOS: the left channel from the bottom
  loudspeaker, the right from the earpiece. The audio codec's speaker
  protection firmware comes from the IPSW with the rest of the XR's
  firmware.
- iPhone XR: the desktop plays through the speakers and records from the
  microphone; the sound card no longer goes missing after some boots.
- iPhone XR: all four microphones record, as on iOS, as the sound card's
  "Microphone" input: mono is the main microphone at the bottom, stereo
  adds the rear one, and four channels add the front one and the one by
  the loudspeaker.
- A11 iPhones: the always-on processor and Bluetooth start on every
  iPhone 8, 8 Plus and X. On the iPhone X, Bluetooth headphones play,
  the screen turns with the phone, and the accelerometer, gyroscope,
  compass and barometer work. Orchard installs each phone's AOP and
  Bluetooth firmware; it needs the kernel change in OrchardLinux/linux
  that shares the AOP and Bluetooth across the A11 iPhones.
- iPad mini 2 (Wi-Fi): the gyroscope works. Its readings are already in the
  accelerometer's frame, so it needs no matrix of its own. The accelerometer
  readings match the expected orientations in a minimal RAM boot; the screen
  turning on a desktop is not confirmed yet.
- Every 32-bit iPhone and iPad (A5, A5X, A6, A6X): a hung system restarts
  the device on its own within 60 s, and power off restarts into iOS
  instead of sitting there. Linux takes over the watchdog m1n1 hands it.
  A Linux partition that iOS scattered over the flash now gets its PARTUUID
  (on a read-only disk), so the root is found the usual way. Booted with
  the watchdog on the iPhone 5 only so far.
- iPhone 5: the kernel Orchard builds runs both CPU cores, USB serial and
  network, and restart.
- iPad 4 (all three models): the kernel Orchard builds has their device
  trees, and Orchard builds for them (`--device p101`, `p102`, `p103`),
  with the framebuffer, USB serial and USB network ready to try. No iPad 4
  has booted it yet.
- iPad mini 1 (16 GB): Linux no longer refuses the flash after iOS has
  written to it (6 of 6 cold boots read it). Its images carry the raw flash
  capture module (`p105_capture`) again, now built from the kernel.

## [0.3.20] - 2026-12-02

### Devices

- iPad 8: the touchscreen. Orchard installs its touch firmware from
  iPadOS 17.7, and the kernel drives its touch controller with the unit's
  own calibration. Not tried on an iPad 8 yet.
- iPad 8, iPad mini 5 and iPad Air 3: Orchard can start them; they were
  marked as not starting. They get screen brightness and the volume-down
  key, the iPad 8 also Wi-Fi, Bluetooth and the motion sensors. None of
  this has run on these iPads yet. Every A12 iPad and the iPhone XS Max
  read the clock and the boot state from the right place for their power
  chip, and every A12 board hands SmartIO's firmware to the boot loader,
  as the iPhone XR does.
- iPhone 6 Plus: the touchscreen works. Orchard installs the phone's own
  touch firmware from its restore image and the kernel drives its
  generation-1 touch controller, as the iPhone 6's. Confirmed on hardware;
  it needs the kernel change in OrchardLinux/linux that adds the N56's
  touchscreen device tree and driver match data.

## [0.3.19] - 2026-12-01

### Devices

- iPhone 7 and 7 Plus: the GPU starts. Orchard now takes the T8010 GPU
  firmware from iPadOS 17.7.11, the build the GPU driver is written for;
  the phones' own iOS 15.8.8 firmware crashed at start.

## [0.3.18] - 2026-12-01

### Devices

- iPhone 8 and iPhone 8 Plus GSM: the touchscreen works. Orchard installs
  each phone's touch firmware from its own restore image, and the kernel
  drives the iPhone 8's touch controller. Confirmed on an iPhone 8 (GSM);
  the iPhone 8 (Global) and the iPhone 8 Plus (GSM), which has the same
  touch hardware as the 8 Plus (Global), should work.

## [0.3.17] - 2026-12-01

### Devices

- iPhone XR: its SmartIO coprocessor runs under Linux. The phone's boot
  data lists SmartIO's firmware (Apple's SIO component) as one iBoot
  loads, and Orchard's tools give it to iBoot before m1n1, as iBoot does
  on iOS. Any board's firmware can list such components
  (`loaded_by_iboot` in boot.json); the catalog generator keeps the list
  and reads each file from the IPSW.

- iPhone XR: the accelerometer and gyroscope work, so the screen can
  rotate with the phone. Orchard installs the phone's motion-sensor
  firmware, and the kernel starts it and sets up its link to the
  power controller.

- Every device Orchard installs on is listed as supported: the
  compatibility table and device data no longer call any board
  "experimental", features nobody has tried yet read "should work", and
  old bring-up records point to the current state.

### Documentation

- Every supported device has its own page (`docs/devices/BOARD.md`),
  linked from the compatibility table: each feature with its state and
  notes, its drivers, how it boots and who tested it.
- The device bring-up guide describes today's way: the orchard tool, the
  orchard and linux sources, a coding agent doing the legwork, and a RAM
  boot of your kernel tree. `./setup` is gone; install the tool with its
  install script.

## [0.3.16] - 2026-11-30

### Boot

- m1n1 takes the A12's code on the A12X/A12Z (2018 and 2020 iPad Pros) where
  Apple's device tree shows the same hardware (storage, kernel handoff, CPU
  start addresses), instead of refusing. Untested: no boot path into these
  iPads exists yet.

### Install & launch

- A system whose release names a ready file (Omarchy A: its PIN screen is
  on) says so on its USB serial console on its first start, so the
  installer can show "is ready" instead of "is starting".

## [0.3.15] - 2026-11-30

### Devices

- iPhone 6s (TSMC, n71m): first RAM boot. Display, backlight, touch,
  accelerometer and gyroscope, internal storage reads, Wi-Fi (BCM4350),
  battery, charging, USB serial and USB network work. Tested by
  jeroentrappers.

### Install & launch

- The install system can install into a disk file on the computer
  (`orchard install --disk`): it attaches the file over the USB cable as its
  disk, installs onto it as onto its own storage, records the device on the
  file's boot partition, and restarts the device into iOS.
- A system installed into a disk file starts from it (`orchard launch
  --disk`): orchard's initrd attaches the file over USB before it looks for
  the root, the disk program keeps serving it from memory after the switch
  to the root, and a clean shutdown tells the computer it is done.

## [0.3.14] - 2026-11-30

### Install & launch

- Installs finish again: since 0.3.13 every install stopped at its
  finishing step ("it stopped without finishing"), on every device and
  distribution, because the start-up program had dropped `chroot` (#338).

### Distributions

- A distribution declares the orchard parts its release takes in its
  `orchard.toml` (`[release] inputs = ["kernel", "m1n1", ...]`), and its
  build script gets them handed over as `--inputs FILE` instead of calling
  the `orchard` command back (`ORCHARD_TOOL` is gone). Run by hand, a build
  says which part is missing and which orchard producer makes it.
  `orchard.inputs` records m1n1's 32-bit build (`--m1n1-armv7`), and m1n1 and
  Pongo for 32-bit roots where given.

## [0.3.13] - 2026-11-29

### Devices

- iPhone XR: the installer no longer resets the phone into iOS at "Starting
  m1n1": m1n1 leaves memory above RAM unmapped where it can't read the
  carveouts.
- iPod touch 6: wakes from sleep on the RTC alarm. Tested by brkosebay.
- iPad Air: the built-in microphones record. Tested by ricktav.
- iPad Air and iPad mini 2/3: Wi-Fi starts again after a stop in the same
  boot, so a Wi-Fi restart no longer leaves it off until a reboot. Tested by
  ricktav.
- iPad Air and iPad mini 2/3: the GPU runs Vulkan compute shaders with
  bitwise operations, shared memory and atomics, and draws its first
  renders (a clear and a triangle) behind a developer switch. By ricktav.

### Install & launch

- The "Does my device work?" table lists every device `orchard install`
  takes over once it finds it prepared: the iPad mini 1 (a Pico checkm8
  stick or kDFU) and the iPhone XR and the other A12 devices (usbliter8),
  not only those the Mac starts by checkm8 itself.

- Faster startup: the startup image finds the root file system sooner and
  unpacks faster; internal storage on A7 to A9 devices uses no I/O
  scheduler; the battery is read every 30 s instead of every 10 s. By
  tcballard.

### Building

- RAM payloads carry a static `sfdisk` beside BusyBox, whose `fdisk` writes
  no GPT. The hardware check has it at its shell.

## [0.3.12] - 2026-11-28

### Devices

- iPhone 6: internal storage reads, backlight, Wi-Fi (BCM4345/5), and USB
  network work in RAM boot. Tested by tcballard.
- iPhone 8 Plus: Bluetooth works (BCM4357B1 on UART1, Patchram from the
  recipe); a game controller pairs and its input reaches the desktop
  (ryzensnyper's work).
- iPhone XR (A12): `orchard run --ibss` starts Linux in RAM on an iPhone XR
  whose boot ROM a usbliter8 board entered, with the display, touch, storage,
  battery, Wi-Fi, Bluetooth and SSH over USB. The other A12 iPhones and iPads
  join the catalog, untested.
- iPod touch 6: suspend, resume and screen off work (brkosebay's work).
- iPad mini 2 and 3: Bluetooth works (Rick's work).
- iPad Air (Wi-Fi): touch keeps working. Touch used to stop for good 5 to 40
  minutes after boot; the touch driver now resets the controller and touch
  is back in about 1.5 s. Bluetooth keyboards and other input devices work
  too. Tested by ricktav.
- iPad Pro 10.5-inch and 12.9-inch (2nd generation): touch comes back by
  itself after a touch-controller error, the way it does on the iPad Air,
  instead of staying off until the next sleep and wake.
- iPad Air: the built-in microphones record, and the kernel boots the A7's
  GPU firmware (Rick's work; the GPU still needs `powervr.exp_hw_support=1`).
  A GPU job after the GPU slept starts in about a tenth of the time.
- iPhone 6s Plus: the built-in microphones record (Rick's work).
- iPhone 6: the battery reads and it charges, following what the USB host
  allows and the battery temperature (tcballard's work).
- A7 devices: listed as having no H.265 decoder, since the A7's video decoder
  has none.
- iPad Air (Wi-Fi): the gyroscope works. Its three axes are the
  accelerometer's, and a positive rate is a right-hand turn about each.
  Nothing on the desktop uses it yet. Tested by ricktav.
- iPad Air and iPad mini 2: listed as having no Touch ID, which they do not
  have, instead of "doesn't work yet".
- Rounded corners and notches: every installed system now says how its screen
  is shaped, in `/usr/lib/orchard/screens.json`, so a desktop can keep its
  content out of the corners and the notch. The shapes are Apple's own (the
  device tree's corner radius, Xcode's screen masks) for all 21 iPhones and
  iPads with rounded corners or a notch; each one reaches the file once its
  Linux device tree is in orchard (the iPhone X now).
- iPad Air (Wi-Fi): the two built-in microphones record. Checked with ALSA
  in a RAM boot, and through PipeWire on installed Omarchy A with the HiFi
  profile's Internal Microphone. Tested by ricktav.

### Hardware

- `examples/hardware-check` checks the Bluetooth controller (registered, its
  firmware line, no HCI timeout) and the accelerometer and gyroscope (readable,
  1 g in total at rest) on any board that has them. `hardware-check motion`
  prints both for 20 seconds while the device is turned, and
  `hardware-check bluetooth` runs the Bluetooth check alone.

### Building

- The iPad mini's (p105) own kernel modules are part of its platform's
  kernel key: a first payload for it takes the published kernel instead of
  compiling one.

## [0.3.11] - 2026-11-28

### Building

- The Python `orchard` tool and its installer are removed from this
  repository. `orchard` is the command of
  [OrchardLinux/tools](https://github.com/OrchardLinux/tools)
  (`curl -fsSL https://raw.githubusercontent.com/OrchardLinux/tools/main/install.sh | sh`),
  and this repository is its data: device descriptions, recipes and
  producers. The Python a build runs stays: `producers/`, and in
  `src/orchard` the producers and release checks of the
  [distribution contract](docs/distribution-contract.md). Changes to that
  contract: `python -m orchard.inputs` takes every component as an argument
  (`--kernel-dir`, `--m1n1`, `--pongo`, `--tools`, `--loader`) and builds or
  downloads nothing, which `orchard build` and `orchard inputs` do;
  `orchard.installer` is gone, and a release has no `orchard-core.pyz`. The
  install script a device runs and `boot-entries` are now in
  `boot/initramfs/install/`.

### Devices

- iPad Air (Wi-Fi): Bluetooth audio works; input devices are untested. The
  BCM4324B5 on UART1 comes up with hci_bcm, takes the unit's address from
  m1n1 and runs at 1.5 Mbit/s; the Patchram comes from the 16H88 IPSW
  through the board's firmware recipe. Headphones pair and play (A2DP, AAC).
  The iPad Air (Cellular, China) share the device tree, untested. Tested by
  ricktav.
- A7 iPads (iPad Air, iPad mini 2 and 3): the accelerometer and gyroscope
  sit behind the M7 motion coprocessor, which the kernel's new apple-oscar
  driver powers and boots with its firmware from the restore image (a new
  recipe output, `lib/firmware/apple/s5l8960x-oscar.bin`). On the iPad Air
  (J71) the screen turns with the iPad in Omarchy A, also after sleep; the
  other A7 iPads are untested.
- iPad mini 4: touch, the GPU desktop, internal storage, Lightning charging,
  screen off and suspend and resume work on an installed Omarchy A. Charging
  was checked from a computer's USB port; a wall adapter is untested. The
  display stays on the simple framebuffer, as on the other A8 iPads, until
  the display engine sets modes on this board. The Cellular model shares the
  device tree, untested. Tested by tcballard.

### Distributions

- A release's `install.sh` comes from orchard: `producers/install_script.py`
  writes it for any distribution. It installs the `orchard` command and runs
  `orchard install` for that release
  ([distribution-contract.md](docs/distribution-contract.md)).
- iPhone XR (A12): Linux starts in RAM from a boot ROM that a usbliter8
  board entered (`orchard run --ibss`), with the display, touch, the
  internal storage, battery and charger, Wi-Fi and Bluetooth, CPU frequency
  scaling and SSH over USB. It needs no ticket of the phone. Its firmware
  recipe converts the touch, Wi-Fi and Bluetooth firmware and takes the
  power management coprocessor's firmware from the kernelcache. Based on Project
  Cascadia's and badapple's A12 work (dr1408, kieroid).
- The other A12 devices (iPhone XS and XS Max, iPad mini 5, iPad Air 3,
  iPad 8) are described with what all A12 devices share. None has been
  started; the iPads' boot loader is not patched yet.

## [0.3.10] - 2026-11-27

### Install & launch

- `orchard` is one program now: the Rust command line of
  [OrchardLinux/tools](https://github.com/OrchardLinux/tools), installed with
  `curl -fsSL https://raw.githubusercontent.com/OrchardLinux/tools/main/install.sh | sh`
  (`./setup` runs it) and kept current with `orchard update`. The shell
  launcher that ran the Python tool from the newest nightly only names that
  line; an installed copy replaces itself with it. `ORCHARD2` and
  `orchard2 = true` are gone with it.
- Older 32-bit devices (iPad mini, iPad 2): the install system reads their
  disk (LwVM) and adds a boot partition and a root to its table, from a
  header the installer computes and the install system checks
  (docs/install-protocol.md), so that m1n1 can start the installed system
  from the device. Not run on a device.

### Building

- The kernel is built from its own repository,
  [OrchardLinux/linux](https://github.com/OrchardLinux/linux), not from
  patch files in orchard. Kernel changes are pull requests there, against
  the real source, compiled for every platform of their branch. Orchard
  names the commits it builds (`kernel/upstream.lock`,
  `kernel/upstream-armv7.lock`); `tools/kernel-tree/take` takes a newer one.
  The patch files stay in orchard's history (tag `kernel-patches-final`).
- A platform no longer has a `series` entry (`platforms/*.toml`,
  `kernel/series/`): its kernel is OrchardLinux/linux at the lock's commit.
- One kernel tree per platform in the cache (`kernel-work/<platform>`). When
  the lock names another commit, a clean tree moves to it in place and only
  the changed files compile again; a tree with local edits or commits is
  refused. Trees of the old naming are unused: `orchard cache rm
  kernel-tree/NAME` removes them.
- A checkout's `bin/orchard` is the `orchard` command on that checkout's
  recipes and board data. `bin/orchard python …` still runs Python in the
  checkout's environment. The Python command line stays in the repository: a
  distribution's command-line installer is built from it.
- The nightly's publishing steps no longer use the Python tool's package: the
  source keys (`ci/keys.py`), the kernel reuse checks and the platform layers
  and index (`producers/platform_layer.py`, `producers/platforms_index.py`) are
  standalone scripts. Their old module names still work.

## [0.3.9] - 2026-11-27

### Devices

- Older 32-bit devices (apple-armv7): the kernel is now Project Cascadia at
  d92da7d (it was 091d441). The kernel now builds for the iPad 2 (Wi-Fi) too,
  with drivers for its display, touch, Wi-Fi, Bluetooth, sensors, battery,
  audio and camera; it becomes a board Orchard builds for once its firmware
  recipe exists. The iPad 3 gains drivers for
  its backlight, battery, Bluetooth, speaker and microphones, also untested
  here. (rzxvx, Simone99, Stephen Cox, Alberto Giancarlo Ferrario)
- iPhone 8 Plus: Wi-Fi works (BCM4357). Tested by ryzensnyper.
- A11 devices: PCIe DMA through the DART works. The T8015 DART is driven
  with its own (T8020-like) register layout instead of the S5L8960X one,
  which it ignores. Needed for Wi-Fi on the iPhone 8 Plus; tested there only.
- iPhone 8 Plus: the battery's remaining charge and energy read correctly
  (they were about 13 times too high).
- iPod touch 6: charges at the current the USB host grants (500 mA by
  default, more when the host allows it) instead of the boot loader's 100 mA,
  so it no longer drains while plugged in. Tested by brkosebay (thanks!).
- A7, A8 and A8X devices: the storage driver no longer sleeps while it hands a
  request to the storage controller, which could warn at boot or stall when two
  programs read at once. Found and fixed by brkosebay (thanks!).
- iPad Air (Wi-Fi) and iPad mini 2 (Wi-Fi): the screen switches off (Power
  darkens it, Home or a touch lights it again), and the iPad mini 2 (Wi-Fi)'s
  speakers play through the shared speaker driver. Tested by ricktav (thanks!).
- iPhone 6s Plus: Bluetooth headphones play the desktop sound, HEVC video
  decodes in hardware (smooth full-screen playback), and the USB serial console
  comes up at every boot. Tested by ricktav (thanks!).
- iPad Air and iPad mini 2: unplugging the charger during sleep wakes the
  tablet, so it drops back to a safe charging current and checks the next
  charger again; on the same charger it keeps charging at full speed through
  sleep. USB to the computer comes back cleanly after such a cable swap.
  Found and tested on the iPad Air (Cellular) by thisiscamk (thanks!).
- iPad Air 2: the ambient light sensor works. Both of its sensors get their
  own factory calibration, so the screen brightness can follow the room.
  Found and tested on the Wi-Fi model by ricktav (thanks!).
- iPhone 8 Plus: the Always-On Processor starts, with its firmware from the
  recipe, and serves the accelerometer, gyroscope and barometer; the screen
  rotates with the phone. Both models; tested on the Global one by ryzensnyper
  (thanks!).
- iPhone 8 Plus: the compass reads the magnetic field in microtesla, with
  the unit's factory calibration from the ADT.
- iPhone 8 and 8 Plus: the phone no longer locks up when the AOP takes over
  the Touch ID sensor; Linux leaves the AOP's GPIO interrupts to the AOP.
  Tested on the 8 Plus.
- iPhone 8 Plus: after a wake the screen is back in about 0.3 s instead of
  8 s; the touch controller boots in the background.
- iPhone 8 Plus: the Touch ID sensor, which Linux cannot use, is switched off
  at boot instead of staying powered the whole time. New drivers for the
  SMC's power switches and the sensor (SPI mode 2) do it.
- iPad mini 2 (Cellular): display, touch, storage, Wi-Fi, speakers, charging,
  sleep and wake and USB networking work on an installed Omarchy A. Tested by
  perryraskin (thanks!).
- A8 to A11 devices with Apple's NVMe storage: storage no longer stops for
  30 seconds when status queries (such as udisks at boot) run beside reads.
  It stalled every few seconds under that load on an iPad 6 and could darken
  the start before the PIN screen.
- iPad mini 1 (Wi-Fi): verified all four ARM alignment handlers on a RAM boot
  with internal flash disabled, then removed the Cascadia alignment workaround.
- iPad Air (Cellular): Wi-Fi, speakers, charging with charging control, battery
  status and screen on/off work, and a normal install completes with the
  released kernel. Tested by thisiscamk (thanks!).
- iPod touch 6, iPhone 6 and iPhone 6 Plus: the GPU firmware comes from the
  board's own restore image (iOS 12.5.8; 12.5.1 on the iPhone 6) instead of
  the iPod touch 6's iOS 12.4. The firmware code is the same; only its build
  date differs.
- iPad Air (Wi-Fi): display, backlight, buttons, storage, Wi-Fi, battery,
  charging, suspend and resume, USB serial and USB networking are recorded
  as working, from an installed Omarchy A on main. Touch stays untested: it
  stops after 10 to 40 minutes until the driver is rebound. Tested by ricktav
  (thanks!).

### Install & launch

- Linux: a device that is already plugged in when the installer sets up USB
  access gets the new permissions at once, instead of waiting until it is
  reconnected. Found by perryraskin (thanks!).
- The installer waits up to 60 seconds for Pongo to appear instead of 30. On an
  iPad Air (Cellular) it took 40 to 42 seconds, and the install stopped just
  before. Found and fixed by thisiscamk (thanks!).
- The installer no longer stops over a missing index schema when its Python has
  the jsonschema package installed.
- 32-bit boards: the installer carries the code that makes their payload, which
  it was missing.

### Building

- The nightly publishes `m1n1-armv7.macho`, the 32-bit m1n1 for the A5 to
  A6X chips, built from the same source as the others. Not run on a device.
- m1n1 is built from its own repository,
  [OrchardLinux/m1n1](https://github.com/OrchardLinux/m1n1), instead of from
  patch files in orchard. m1n1 changes are pull requests there, against the
  real source; orchard names the commit it builds in `boot/m1n1/upstream.lock`.
  The quiet boot screen is part of that m1n1 now. Kernel changes still go into
  orchard as patch files.
- The scripts recipes and distributions run by path moved to `producers/`
  (`buildenv.py`, `initramfs.py`, `assemble.py`, `cascadia.py`). Their old paths
  and module names still work. m1n1, the static tools and the Cascadia loader
  are built once more, because their keys name the new paths.
- `orchard build`, `inputs`, `install`, `launch`, `devices`, `doctor`, `cache` and
  `run` can go to orchard2, the Rust tool (docs/tooling.md says what
  differs): `ORCHARD2=1`, or `orchard2 = true` in
  `~/.config/orchard/config.toml`. Off by default.
- `orchard build` and `run` no longer take `--hardware`: a checkout's `bin/orchard`
  builds with that checkout's data and recipes.
- A distribution's build entry is told the tool that runs it as `ORCHARD_TOOL`
  (orchard2 only), and resolves its inputs with `$ORCHARD_TOOL inputs`.

## [0.3.8] - 2026-11-25

### Devices

- iPad Air and iPad mini 2 and 3 (A7): the ambient light sensor, and on
  the iPad Air the Smart Cover. Closing the cover reports a cover switch,
  which Omarchy follows to turn the screen off and on; opening the cover
  does not wake the iPad from sleep yet. The light sensor reports lux for
  automatic brightness; on the iPad Air it is uncalibrated, as its device
  tree has no calibration, and on the iPad mini 2 and 3 it uses the
  unit's factory calibration. The iPad mini 2 and 3 get no cover switch:
  the line Apple names for it reads "closed" whatever the cover does.
  Cover and light sensor tested on the iPad Air (Wi-Fi); the light
  sensor reads light on an iPad mini 2 (Wi-Fi), its calibration is
  untested.

### Install & launch

- The installer waits up to ten minutes for its first write to the
  iPad's storage instead of giving up after two. On some iPads the
  storage first spends minutes on its own housekeeping (186 s measured on
  an iPad Air Cellular), and the install used to stop there with an
  error. Thanks to thisiscamk for finding and measuring it.

## [0.3.7] - 2026-11-25

### Devices

- iPhone 8 Plus: the touchscreen works from the first start and every
  time its driver is reloaded, where it used to come up only on some
  starts and could hang the phone on a reload. Fixed by ryzensnyper
  (thanks!). The hang came from how GPIO interrupts were set up, and that
  fix applies to every board.
- iPod touch 6: battery status. With no fuel gauge in the iPod, the
  charge, voltage, temperature and charging state come from its power
  management chip, estimated the way iOS does; USB power shows too. The
  charge estimate has not been checked against a full charge and
  discharge, and the charge current cannot be set yet. Brought up by
  brkosebay (thanks!). The iPhone 6 and 6 Plus, which have the same chip,
  get its voltage and current readings too; their battery stays with
  their gauge.
- iPad Pro 12.9-inch (2017) (A10X): the touchscreen, internal storage,
  Wi-Fi, Bluetooth, the battery gauge, headphones, both microphones, the
  accelerometer, hardware video decoding and sleep, brought up by tompta1
  (thanks!), now also its four speakers (stereo follows the screen
  orientation), Lightning charging up to 1.5 A, both light sensors, the
  120 Hz display mode and the Smart Cover. About half of the boots still
  stop early.
- iPad Pro 12.9-inch (2017, Cellular) and iPad Pro 10.5-inch (A10X): the
  same hardware as the iPad Pro 12.9-inch (2017), with touch and Wi-Fi
  firmware in their recipes, and its speakers, charging and light sensors.
  Untested.
- iPad 6, iPad 7 and the other A9 and A10 devices: fixes found during that
  work for the coprocessor mailbox, SmartIO audio and the Lightning
  charger's interrupt-storm fallback, shared by all of them.
- iPad mini 1 (Wi-Fi, A5, 64 GB): Linux writes to internal storage and reuses
  freed flash, so the disk no longer runs full once its blank flash is used.
  Writes, block erase and iOS's own bookkeeping survived restarts into iOS
  with both filesystems clean. The flash driver erases on any storage chip
  whose layout it can read and check, not one fixed model; the 16 GB iPad mini 1
  stays read-only until its storage format is modelled.
- iPad mini 1 (Wi-Fi, A5): Bluetooth no longer uses one fixed address
  written into Orchard for every unit. Until the boot stage passes each
  unit's own address, it uses the Bluetooth chip's default, which is also
  the same on every iPad mini 1. Untested.
- iPhone 6s Plus (A9): the phone sleeps when idle or on Power, turns its
  screen off, and wakes on Home or Power.
- iPad mini 2 (Wi-Fi, A7): tested on the board. The display, backlight,
  buttons, internal storage reads, battery, charging, suspend and resume,
  USB serial and networking work, along with touch and Wi-Fi.
- iPhone 6s Plus (A9): the accelerometer and gyroscope work, so the screen
  follows the phone's orientation. The motion processor (AOP) now starts
  with the iOS 15 firmware on every A9 iPhone (6s, 6s Plus, SE), with the
  same sensor orientation; untested on the 6s and SE.
- iPhone 6s Plus (A9): Wi-Fi works, and Bluetooth comes up and scans. The
  iPhone 6s has the same module family and gets both too, with its own
  firmware; untested there. The iPhone SE has a different chip and has
  neither yet.
- iPhone 6s Plus (A9): the loudspeaker plays, through a new driver for its
  CS35L21 amplifier, with the output capped at -12 dB because there is no
  speaker protection yet. The iPhone 6s has the same speaker path and gets
  it too, untested. The earpiece, headphones and microphones need the
  CS42L71 codec, which has no driver yet.
- iPhone 6s Plus (A9): the battery gauge works and the phone charges, from
  a computer at the 500 mA it grants and from an Apple wall adapter at up to
  about 1.4 A while awake. The charger lowers or cuts its input when the
  battery is too cold or hot. Asleep it charges at 300 mA. The iPhone 6s and
  SE share the change, and the iPhone 7 and 7 Plus get the same limit at a
  computer port and the same temperature guard, all untested. RAM boots on
  every device now ask the computer for 500 mA, as installed systems
  already do, so devices whose charger follows the computer's limit charge
  faster during a RAM boot.
- iPhone 6s Plus (A9): the desktop draws on the GPU. Omarchy's compositor
  renders through Zink on the A9's PowerVR GPU, which main already supports
  for every A9 board. The iPhone 6s and SE are untested.
- iPad Air and iPad mini 2 and 3 (A7): internal storage keeps working across
  sleep, also with writes in flight. The storage controller finishes its
  commands before sleep and is restarted after it, and its NAND clock stays
  powered: without it every disk command took seconds after wake, and an
  installed system on an iPad Air could hang at the logo. The A8 and A8X
  devices (iPad Air 2, iPad mini 4, iPhone 6 and 6 Plus, iPod touch 6)
  share the storage driver and get the same sleep handling.
- iPad Air and iPad mini 2 and 3 (A7): Lightning charging draws up to
  1.5 A instead of 1.05 A from a charger that offers it, as measured on an
  iPad mini 2; untested on the iPad Air and iPad mini 3.
- iPad mini 2 and 3 (A7): the speakers play, in stereo, through the same
  CS35L19 amplifier driver as the iPhone 6s Plus's loudspeaker, with the
  output capped at -12 dB because there is no speaker protection yet.
  An iPad mini 2 (Wi-Fi) played both speakers with an earlier version of
  the driver; this one is untested on every model. The headphone jack and
  the microphones do not work yet.
- iPad Air (A7): the speakers play, and the audio controller no longer
  floods the kernel with 100000 unhandled interrupts at boot ("irq 62:
  nobody cared"). No A7 iPad's audio controller uses its interrupt any
  more, as the iPad mini 2's already did; playback never relied on it.
  Thanks to ricktav. Tested on the iPad Air (Wi-Fi).
- iPod touch 6, iPhone 6 and 6 Plus and iPad mini 4 (A8): an installed
  system's desktop finds the GPU on every boot, without a kernel option, and
  a GPU app started on the GPU desktop no longer crashes or takes the GPU
  down with it. On the iPod touch 6 two GPU apps ran next to the desktop with
  no faults; the iPhone 6 and 6 Plus and the iPad mini 4 are untested. If the
  GPU does not draw, the login still falls back to the software desktop.
  By brkosebay (thanks!).

### Install & launch

- An installed system starts in the computer's time zone instead of UTC.

## [0.3.6] - 2026-11-24

### Devices

- iPad 6, iPad 5, iPad Air 2 and the other A8, A9 and A10 boards: the boot
  splash stays still until the PIN screen again. When the display driver took
  over, about four seconds into boot, it flashed a test pattern and then
  went black for a moment. Scanning out GPU buffers directly through the
  display DART is now off by default (adbe.dart_scanout=1 turns it on).

## [0.3.5] - 2026-11-24

### Devices

- The touchscreen restart from 0.3.3 is gone again: on a healthy iPad 6 that
  nobody touched, it restarted the touch controller every 30 seconds.

## [0.3.4] - 2026-11-24

### Install & launch

- iPad 6 and iPad 7: starting an installed system works again. In 0.3.3 m1n1
  crashed while starting the internal storage, and the iPad fell back to iOS.

## [0.3.3] - 2026-11-24

### Devices

- iPad 6, iPad 5, iPad Air 2, iPad mini 2 and 4, iPod touch 6, iPhone 6s,
  6s Plus and SE: a touchscreen that stops responding without an error is
  restarted by itself within seconds, instead of staying dead until reboot.
- iPhone 6, iPhone 6 Plus and iPad mini 4 (A8): internal storage on every
  model, as on the iPod touch 6, so they can install. The iPhone 6 and
  6 Plus also get the iPod touch 6's Wi-Fi and Bluetooth, with their own
  firmware in their recipes. Untested.
- iPad Air 2 (Cellular) (A8X): the speakers and Lightning charging of the
  Wi-Fi model; its recipe now carries the SmartIO firmware the speakers
  need. Untested.
- iPhone 8, iPhone 8 Plus and iPhone X (A11): Wi-Fi on every model, not
  only the iPhone X (GSM), with each model's Wi-Fi firmware in its recipe.
  The iPhone X (Global) also gets the touchscreen and OLED brightness of the
  GSM model, and all of them the side and volume buttons. Untested.
- iPhone 6s, iPhone 6s Plus and iPhone SE (A9): battery status and charging
  through the SN2400 charger, the accelerometer, gyroscope and pressure
  sensor (AOP) and hardware video decoding, as on the iPhone 7. Untested.
- iPhone 7 and iPhone 7 Plus (A10): the iPhone 7 gets the touchscreen,
  Wi-Fi, battery gauge, charger and light sensor the 7 Plus had, and all four
  models get Bluetooth, the accelerometer and gyroscope (AOP), hardware video
  decoding and the SN2400 charger driver, which was not built before. Their
  firmware recipes carry the GPU, video decoder and AOP firmware. Untested.
- iPad 6 (Cellular) and iPad 7 (Cellular) (A10): Bluetooth, as on the Wi-Fi
  models; the Patchram follows the module vendor. iPad 7 (A10): charging
  control is offered as on the iPad 6. Untested.
- iPad Air 2 (Wi-Fi): internal storage works, so Omarchy installs with
  `orchard install` and starts from the iPad with `orchard launch`, next to
  iPadOS. The A8X storage controller (ANS1) has a kernel driver now.
- iPad Air 2 (Wi-Fi): the speakers play, in stereo, through PipeWire. The
  headphone jack and the microphones do not work yet.
- iPad Air 2 (Wi-Fi): it charges. The Lightning charger driver supports the
  iPad Air 2's D2207 PMIC, so a computer's charging port or an Apple adapter
  gets up to 1.5 A instead of iBoot's 100 mA.
- iPad Air 2 (Wi-Fi): sleep works. The iPad suspends when idle or on Power,
  and Home or Power wakes it with Wi-Fi, Bluetooth and the USB network back.
- iPad Air 2 (Wi-Fi): Bluetooth headphones play, and a Bluetooth keyboard with
  touchpad works. Bluetooth runs at 3 Mbit/s instead of 115,200 baud, so
  headphones no longer crackle and calls with the CVSD codec have sound.
- iPad Air (Cellular): new, from thisiscamk's work. Touch, the display and
  backlight, the Home button, USB serial and networking and reading its
  internal storage work, and Omarchy installs next to iPadOS with
  `orchard install`.
- iPad mini 2 (Wi-Fi): the touchscreen works, on the A7 SPI and touch clock
  support from thisiscamk's iPad Air work.
- iPad mini 2 (Wi-Fi): Wi-Fi works when started from RAM (it cannot install
  yet). A kernel transport, from thisiscamk's iPad Air work, brings up the
  A7's HSIC link to the BCM43241 radio, and `orchard-a7-wifi.service` starts
  it at boot.
- iPad Air and iPad mini 2 (A7): Wi-Fi on every model, not only the J72 and
  J85 (the iPad mini 3 lacks firmware: iOS 12.5.8 does not ship its files).
- iPad Air (A7): the speakers play in stereo on every model.
- iPad Air and iPad mini 2/3 (A7): Lightning charging at up to 1.05 A
  instead of iBoot's 100 mA.
- iPad Air and iPad mini 2/3 (A7): the battery level shows on every model.
- iPad Air, iPad mini 2/3 and iPhone 5s (A7): internal storage on every
  model, so Omarchy can install next to iOS, not only on the J72.
- iPad Air and iPad mini 2/3 (A7): the touchscreen on every model.
- iPhone 6s Plus (Samsung): Linux and m1n1 read and write its internal
  storage, so Omarchy installs with `orchard install` next to iOS. The
  display, backlight and buttons work. The Samsung A9's PCIe storage
  controller works like the TSMC A9's without its phy-ip block. From
  ricktav's work.
- iPhone 6s, iPhone 6s Plus (TSMC) and iPhone SE: storage, the touchscreen
  and the light sensor are switched on as on the iPhone 6s Plus (Samsung),
  and the iPad 5 (Samsung) gets storage and Wi-Fi like the TSMC model; not
  tried on these devices yet.
- All A9 iPhones and the iPad 5 (Samsung): the GPU driver and the display
  pipe driver are switched on as on the iPad 5 (TSMC), with the GPU firmware
  from iPadOS 16.7.10; not tried on these devices yet.
- iPod touch 6: internal storage works, so Omarchy installs with
  `orchard install` next to iOS. The touchscreen, backlight, buttons and
  Wi-Fi work, and Bluetooth comes up. From Berkay Kösebay's work.
- The compatibility page opens with a "Does my device work?" table: every
  device Orchard installs on, its chip beside it (Samsung or TSMC for the
  A9), and whether it installs, has a GPU desktop, touch, Wi-Fi, Bluetooth,
  sound, charging, sleep and rotation, and who has tested it. The README
  links straight to it.

### Install & launch

- A launcher may quit right after choosing a boot entry. m1n1 used to wait
  for the computer to read its last answer before starting Linux, so the
  device stayed on the boot splash when the launcher had already gone.
- Orchard's Pongo is built from palera1n's PongoOS, at the revision
  palera1n 3.0.0-beta.4 uses, so the same quiet Pongo also boots iPadOS
  through palera1n with its overlay; with the old one iPadOS came up
  without it and half hung.
- On Linux, `orchard run` and `orchard launch` use the released Pongo again
  instead of asking for a Mac with Xcode: the release lookup picked the
  moving `nightly` tag, which publishes no checksums.
- A7 and A8 devices (ANS1 storage) no longer reset back to iOS when
  `orchard launch` starts a system from internal storage: m1n1 freed its
  storage command queue twice while shutting storage down.
- Installers can talk to the device's install system over raw USB, with no
  SSH, network or keys, and the install finishes on the device even if the
  cable drops after the system image is written (docs/install-protocol.md).
  The graphical installer uses it; serial and SSH stay available.
- `orchard ssh-access` lets this computer sign in over SSH to a system
  installed without SSH access: it signs in once on the device's USB serial
  console with the user's password and adds this computer's keys.
- When the Orchard package repository can't be reached, the install stops
  with an error instead of quietly installing a kernel that then never
  updates through the package manager.
- On Linux hosts that need it, the USB port reset after checkm8 now also
  works with palera1n 3.

### Development

- Orchard Simulator: an iPhone 7 alongside the iPad 6 (Device menu), each in
  a realistic frame. Rotate Left and Right (⌃⌘← and ⌃⌘→) turn the device,
  and the desktop follows through the same rotation-sensor path as a real
  tablet. The frame's buttons no longer take the keyboard away from the
  guest, and the screen comes back by itself after the VM restarts.
- Orchard Simulator: a Scale menu shows the guest at 50 %, 75 % or 100 %
  of the Mac's pixels (100 % is pixel for pixel) or fitted to the screen,
  and keeps the scale across device switches and rotation. Cmd+H and
  Cmd+Option+H hide the simulator and other apps, as on any Mac app.
- Orchard Simulator: a tap on the frame no longer touches the screen; a swipe
  from the frame onto the screen still does.

## [0.3.2] - 2026-11-19

### Devices

- Sleep on the iPad 5, 6 and 7: the Smart Cover and the alarm wake the iPad,
  the screen powers off fully in sleep, and video, display and USB come back
  cleanly after waking.
- Charging: full current under heavy load, from a Mac or a charger. Plain USB
  wall chargers no longer loop between charging and discharging.
- USB to a computer: the connection survives sleep and comes back after a
  replug.
- iPad 7: the GPU-accelerated desktop now works end to end, along with sleep,
  hardware video and Bluetooth audio.
- Bluetooth: A10 iPads load the firmware that matches their Bluetooth module.
- Security keys (FIDO) work.
- Apps built with Bun, such as Claude Code, run on A7, A8 and A9 devices.
- iPad mini 4: display, backlight, buttons, Wi-Fi, battery and the USB console
  and network are marked working, as seen during its bring-up.
- A10 iPads: if the video decoder firmware is missing, sound keeps working and
  the decoder just stays off.
- iPad 6 and 7: the headphone jack works; plugging in switches the sound to
  the headphones, unplugging switches back.

### Install & launch

- Kernel updates come as a package: the installer installs the kernel as
  `linux-orchard-<platform>` from the Orchard package repository with the
  system's own package manager (pacman or apk), so the system's ordinary
  update takes each orchard release's kernel, and its boot entry follows. The
  kernel before stays as a second entry to fall back to.
- Several systems on one device boot like a multi-boot PC: `orchard launch`
  no longer asks, m1n1 starts the default system by itself. Installing a
  system makes it the default (systemd-boot's `loader.conf`, which a system
  can also set). `orchard launch --list` picks an entry with the arrow keys,
  `--entry ID` starts one entry once. If the default can't start, the iPad
  shows why and waits for `--list` or `--entry`.
- `/usr/lib/orchard/boot-entries default` makes this system the one that boots
  when nobody picks.

## [0.3.1] - 2026-11-15

### Devices

- iPad 5 (A9): the GPU runs in the same driver as the iPad 6 and 7, ready for
  testing.
- Sleep: storage and Wi-Fi shut down and come back the way iOS does it (iPad 5,
  6 and 7, iPad Air 2, iPad mini 4).
- Smart Cover: opening it wakes the iPad, and folding it back no longer locks
  it.
- iPad 6 and 7: sleep works again, the screen rotates the right way again, and
  the motion sensors use the unit's factory calibration.
- iPad 5, 6 and 7: the clock can set an alarm.
- iPad 6 and iPad 7: the built-in microphones work (stereo, 48 kHz, with a
  volume control).

## [0.3.0] - 2026-11-12

### Highlights

m1n1 now does the boot work: it reads the boot entries from the device's own
storage, paints the splash and starts the system; the host only picks the
entry. The iPad 6 gets speakers and an accelerometer for screen rotation.

### Devices

- Boot entries: `--via checkra1n` boots through standalone checkra1n instead of
  palera1n, and Orchard now fetches and verifies these tools when needed. A palera1n
  of another version is no longer used unless you ask for it.
- Device data updates: published versions of Orchard now download device data, so
  a new board or a corrected feature state no longer needs a CLI update.
- Device catalog: every A5–A13 iPad and iPhone board is now described from public
  sources, with its boot files and a generated compatibility matrix in
  `docs/compatibility.md`. Orchard doesn't build for the new boards yet.
- Install availability: Orchard now works out whether a board can install from
  what it has, and says why if it can't. The iPhone X (GSM) can now install.
  Feature states are more detailed, for example separate storage read and write.
- iPhone X (GSM, d221): Linux boots from RAM, with a device description and a
  Wi-Fi firmware recipe. Experimental. (Eduardo Martins)
- iPhone X (GSM, d221): the touchscreen works, with its firmware converted from
  the IPSW and its calibration from the device; each phone gets the firmware
  variant it asks for. Brightness works over the panel's DSI command, and buttons
  and battery are confirmed working. (Eduardo Martins)
- 32 more iPads and iPhones (A7 to A11) now have a place in Orchard's kernels.
  Experimental: none has booted with Orchard yet. The iPhone 8, 8 Plus and X
  (Global) can try installing, because a storage driver binds; that doesn't mean
  they'll work.
- iPad mini 4 (J96): RAM-boot bring-up record: desktop, touch, battery and
  native Wi-Fi measured on a local kernel tree. Not a device profile yet. (Tom Ballard)
- iPad mini 4 (J96, J97): touchscreen, Wi-Fi and battery, with a firmware recipe.
  iPhone 6 and 6 Plus: battery. Not yet tested on Orchard's build. (Tom Ballard)
- iPad Air (J85): measured RAM-boot status documented. (Christopher M. Smith)
- iPad 6 (J71b): the buttons are marked working. iPad Air 2 (J81): Bluetooth
  uses the sequence tested on a J81.
- iPad Air 2 (J81): native-root boot, desktop and peripheral status recorded.
  (micro23)
- iPad Air 2 (J81): the touchscreen works, with five fingers and no frame
  errors on main's kernel. (Martin Puškáč)
- iPad 3 (Wi-Fi, J1): the display, touchscreen, Wi-Fi and USB serial and
  network work on Orchard's kernel tree, booted from RAM with the J1 boot kit
  on a jailbroken iOS 9.3.5. That kernel was built with GCC, because the kit's
  loader can't start a clang build yet. Device description, device tree and a
  firmware recipe. Orchard's launcher doesn't run this boot chain yet.
  Experimental. (Stephen Cox)

### Install & launch

- m1n1 reads and starts boot entries itself and paints the entry's splash at
  the start of the boot; `orchard launch` only selects the entry, and the
  initrd no longer paints the splash a second time.
- After an iBoot started over USB, m1n1 releases the NVMe boot-from-host
  strap, so storage works on that boot path.
- `orchard shell`, `exec`, `push` and `pull` also reach an installed system,
  not only the recovery.
- Linux hosts: recognize direct installers and grant USB/serial access throughout
  boot and installed-system development. (Anders Haas Franzen)
- The installer picks the internal disk correctly on iPads with several NVMe
  namespaces.
- An install error says whether anything was written, and what to do next.
- m1n1 shows the distribution's boot splash while installing, at its own size.

### Hardware

- USB is about three times faster on Apple devices: SSH over USB reaches 36
  MiB/s, up from 12 on the iPad 6. A process that pauses reading no longer takes
  down the device's USB network and serial.
- Add experimental PMIC power-off handling for iPad (6th generation, Wi-Fi;
  iPad7,5 / J71b).
- iPhone X (GSM, d221): internal storage through the Apple ANS2 NVMe driver
  (`CONFIG_NVME_APPLE`); the recovery's storage fence loads it, and the
  installer's partition writes are tested. No install yet. (Eduardo Martins)
- iPad 6 (J71b): speakers through the MCA audio path, with an ALSA UCM
  profile. (Dalton Alexandre)
- iPad 5: UCM profile for the speakers and internal microphone.
- iPad 7 Wi-Fi (J171): the speakers play. iPad 6 and 7 Cellular (J72b, J172)
  get the same speakers, untested. (Duke Eagleman)
- iPad 6 (J71b): the always-on processor (AOP) runs as an in-kernel driver,
  replacing the userspace DMA owner; its accelerometer is an IIO device with
  the panel's mount matrix, so desktops can rotate the screen. Based on Dalton
  Alexandre's AOP work.
- A10 (T8010): shared IOP mailbox for the GPU and AOP drivers; the NCO clock's
  boot rate is described per board.
- Apple Wi-Fi follows the regulatory country, so 5 GHz networks connect (iPads
  with Broadcom PCIe Wi-Fi).
- iPad 6 (J71b): sleeps with the GPU desktop and wakes instantly with the Power
  button, touch included. A battery-gauge
  poll that rebooted every HDQ-gauge iPad in sleep is fixed; the other A10
  boards carry the same support, untested.
- A plug or unplug now wakes the tablet, and a wall charger keeps its full rate
  during sleep. Seen on the iPad 6; the iPad 7 and iPad 5 use the same path,
  untested.
- Every board can now suspend. Untested boards may reboot or fail to wake
  instead; please report what you see. Distributions decide when to suspend.
  How to bring it up on another board: docs/bring-up/suspend.md.
- Older 32-bit devices (apple-armv7): the kernel is now Project Cascadia at
  091d441 (it was c20b85e), with Cascadia's iPad 3 driver changes and charger
  fixes. The importer follows Cascadia's A5 tree into its new `devices/a5/`
  folder. (Stephen Cox)

### Development

- RAM payloads built in an orchard checkout take the static tools (busybox,
  dropbear, Wi-Fi tools) from the newest nightly when their recipe matches,
  checked against its SHA256SUMS, instead of compiling them;
  `ORCHARD_PUBLISHED=off` builds them locally. (thisiscamk)

### Contributing

- Pull requests are usually reworked to fit the tree before merging, with the
  author's authorship kept, unless the author opts out (see CONTRIBUTING.md).

## [0.2.0] - 2026-10-31

### Highlights

Orchard is now one repository: the CLI and the hardware support merged into a
single `orchard` that runs from any checkout. The kernel is torvalds' tree with
ordered patch layers instead of a fork, built once per platform for every
device. Orchard owns the platform layer (kernel, devicetrees, modules, initrd),
so a distribution builds one device-neutral root for all devices. A new
installer ships with each release.

### Devices

- iPad 6 (Wi-Fi, J71b) remains the qualified device.
- New, experimental: iPad 6 (Cellular), iPad 7, iPhone 7 and 7 Plus,
  including touchscreen firmware and, for the iPhone 7, Wi-Fi and SmartIO
  firmware.
- New, experimental: iPad 5 (J71t, J72t, J71s, J72s), from Berkay Kösebay's
  port.
- New, experimental: iPad Air 2 (J81, J82) with touchscreen and Bluetooth,
  from Martin Puškáč's A8X port; tested on hardware by micro23.
- New, experimental: iPhone 6 (N61) with SPI and touchscreen drivers, from
  Shayne Legault.
- A7, A8 and A8X build as their own platform (`apple-4k`) next to A9–A11
  (`apple-16k`).
- Every device shows its support status and a feature matrix with caveats
  before installing.

### Install & launch

- Installer v2: a guided install that runs on the device, picks targets from
  the partition layout, sets the account password and a sign-in PIN, imports
  this computer's SSH key, and starts the new system right away.
- Each distribution release carries its own installer, so a release installs
  with the tools it was tested with.
- One recovery image for every device that shares a kernel; it only
  bootstraps and reports status.
- `orchard launch` boots an installed system from its boot entry on the
  device. m1n1 reads storage on A9 and A10. Existing installs keep launching
  with the launcher they were installed with.
- Every installed system offers a USB serial login and SSH.
- Every NVMe namespace except the install target is fenced off during an
  install.

### Hardware

- iPad 6: charges from identified Lightning sources, and at 500 mA from
  unidentified ones.
- iPad 6: touchscreen calibration comes from the device at boot.
- Wi-Fi: brcmfmac fixes for receive buffer mapping and the firmware
  handshake; Wi-Fi P2P is disabled for the iPad 5 and 6 firmware. (Dalton
  Alexandre)
- Kernel: Landlock, FUSE, Bluetooth RFCOMM and UHID (Bluetooth LE keyboards
  and mice) enabled. (Dalton Alexandre)

### Development

- `orchard build` and `orchard run` boot any described device from RAM, with
  USB networking, SSH and file transfer.
- Builds share one cache: each file is stored once, `orchard cache` explains
  misses and `--prune` cleans up. The kernel builds incrementally in one
  tree per platform through ccache, and switching patch sets takes half the
  time.
- Firmware recipes are declarative steps (schema 2). Firmware is read from an
  IPSW over HTTP ranges, including LZSS kernelcaches and the board's device
  tree; `orchard` can explore an IPSW during bring-up.
- Orchard Simulator, an iPad-like VM window on macOS, and `tools/qemu-install`
  for testing a release on a virtual disk.
- Builds work on Fedora SELinux hosts and x86_64 hosts, and Linux hosts find
  RAM-boot USB devices. (Anders Haas Franzen, Josh Slaughter, Dalton
  Alexandre)
- One Pongo for every device, built so Xcode 16.3 and later work.
- New guides: contributing, device bring-up, and reading firmware from an
  IPSW.

### Compatibility

- Python 3.11 or later is required.
- Distributions no longer ship a kernel or run kernel-install; orchard writes
  the boot entry and ships the initrd. A distribution release pins one
  orchard release.
- The 0.1 CLI still launches installs made with it.

### Contributors

Berkay Kösebay, Dalton Alexandre, Shayne Legault, micro23, Anders Haas
Franzen, Josh Slaughter, and the ports by Martin Puškáč (A8X) and Pauli1Go
(A10) that this release integrates.
