# Firmware recipes

Apple's firmware can't be redistributed, so each user's Orchard tooling
extracts it locally. A device's `firmware.json` (schema 2,
`schemas/v1/firmware.schema.json`) describes where every input comes from
and which declarative steps turn it into an installed file. It contains no
code: the steps come from a fixed, versioned vocabulary that the Orchard CLI
implements.

## Structure

- `device`: the Apple product (`iPad7,5`).
- `ipsw`: the pinned restore image (version, build, URL, size, sha256).
- `inputs`: named sources. Each lists where to find it:
  - `ipsw`: `{"rootfs": path}`, `{"zip": member}` or `{"kernelcache": true}`;
    or `{"kernelcache": "<board>ap", "restore": {…}}`: that board's
    kernelcache from another pinned restore image (same fields as `ipsw`),
    for firmware the board's own image doesn't have in the build its driver
    was written for (A8 GPU firmware below);
    or `{"rootfs": path, "range": [offset, bytes], "restore": {…}}`: that
    range of a system file of another pinned restore image, for data the
    board's own image keeps where it can't be read at random (the A11
    camera's set-files below). Only the blocks that hold the range are
    fetched;
  - `device` (optional): the same file's path on a running iPadOS, or
    `{"kernelcache": "active"}`.
  An optional `sha256` pins the input. An input from another restore image
  must have one.
- `outputs`: installed files. Each has a `destination` under
  `lib/firmware/`, a pinned `sha256`, and `steps`. The first step names an
  `input`; each later step takes the previous step's result instead. A step
  may also name a documented auxiliary input (`trx-add-nvram@1`'s `nvram`,
  `isp-setfiles-from-dyld-cache@1`'s `data`);
  it is read once and checked against its own input hash (dyld cache files
  are read in parts instead, and only the outputs made from them are
  checked).
  An output nobody has made from the real inputs yet has `pending` (why) in
  place of `sha256`. Builds don't install it, and every input it reads must
  be pinned. Whoever has the inputs measures it and pins the hash.
- `unit` (optional): the phone's own files, which no restore image has and
  no hash can pin ([below](#the-phones-own-files)).

The host reads `ipsw` sources. The in-app installer reads `device` sources
when a recipe lists them, and falls back to the IPSW when an input is
missing there or its hash differs. Every output must match its pinned hash
either way. Per-unit data (MAC addresses, Wi-Fi, Bluetooth and touch
calibration) never goes into public firmware files. On supported 64-bit
boards, m1n1 copies it from the ADT at boot. Firmware that must carry an
address carries the placeholder `02:00:00:00:00:00` instead
(`trx-add-nvram@1` and `nvram-add-macaddr@1` accept no other). The platform layer replaces it at boot
on every interface that reports it, before anything brings the interface up
(`system/defaults/usr/lib/udev/rules.d/70-orchard-wifi-address.rules`): with
a stable, locally administered address derived from the device tree's
`serial-number`, or, where the boot stage passes none, a random one for that
boot.

## The phone's own files

Some firmware is made for one phone: the iPhone SE's modem (Mav10) boots only
with that phone's baseband ticket, the modem images that ticket was signed
for (the ones of the iOS version the phone runs) and the phone's own
calibration. They live in iOS's unencrypted APFS volumes (Preboot, Baseband
Data, Hardware), so no IPSW has them and no recipe can pin them. The iPhone
5's modem (Mav5) likewise takes a ticket and images signed for the one phone,
which iOS 8 keeps on its unencrypted HFS+ `System` partition; the iPad 4 and
iPad mini with mobile data have the same modem, and their recipes list the
same files. The Intel
modem of the iPhone 8, 8 Plus and X ([XMM7480](bring-up/xmm7480.md)) needs
its own in the same way. A recipe lists them in `unit`, apart from `inputs`
and `outputs`:

```json
"unit": {
  "inputs": {
    "bbticket.der": {"volume": "Preboot", "active": true,
                     "path": "usr/local/standalone/firmware/Baseband/Mav10/bbticket.der"},
    "bbpv": {"volume": "Hardware",
             "path": "FactoryData/System/Library/Caches/com.apple.factorydata/bbpv-*"}
  },
  "outputs": [
    {"destination": "lib/firmware/apple/mav10/bbticket.der",
     "steps": [{"step": "copy@1", "input": "bbticket.der"}]},
    {"destination": "lib/firmware/apple/mav10/bbpv.mbn",
     "steps": [{"step": "img4-payload@1", "input": "bbpv", "kind": "bbpv"},
               {"step": "mav10-image@1", "magic": "50524f56", "load": "01190000"}]}
  ]
}
```

- An input names a `volume` and a `path` in it: an APFS volume, or on an iOS
  before APFS the name of an HFS+ partition (`System`). With `"active": true`
  the path is below the directory the volume's `active` file names (Preboot
  keeps one per installed iOS). The path's last part may hold one `*`, which
  must match exactly one file (a name with a per-unit suffix).
- An output has no hash. Its steps: `copy@1`; `img4-payload@1` (`kind`, four
  letters), the payload of an IM4P of that type, bare or inside an IMG4;
  `mav10-image@1` (`magic`, `load`, eight hex digits each), the data behind
  the 40-byte header the Mav10 loader takes (ten little-endian words:
  `magic, 3, 0, load, size, size, 0, 0, 0, 0`); `aop-als-calibration@1`, the
  light sensor's calibration as the AOP takes it (below).

Only an install makes them, from the phone itself: the installer reads the
volumes over the install system's `Read` request
([install-protocol.md](install-protocol.md#read)) before the plan changes
anything, so a whole-disk install copies them before it erases iOS. Of the
files that go into one directory it takes every one or none (a loader needs
them all), and a directory it can't fill keeps no other from being filled. It
adds them to the firmware it installs, and never caches, publishes or builds
them without the phone. They are installed root's alone (`0600`, and their
directory `0700` unless it also holds the board's firmware, as
`lib/firmware/apple` does): they identify the phone. The
computer keeps no copy (it holds no device's state), so a later install onto
a phone whose iOS is gone has none to copy, and the system it installs has
no cellular until iOS's files are back. Where they can't be copied (an
install system without `Read`, an install into a disk file, a phone without
the files) the install goes on without them and its log says why; a driver
or service that needs them then reads them from iOS itself, while iOS is
there. A RAM boot never has them.

The A11 iPhones (8, 8 Plus, X) list their light sensor's calibration this way.
Without it the sensor (CT709) reports raw counts, and the driver guesses their
scale. Their device tree and SysCfg don't have it: it is in the factory's
`HmCl-*` file on the Hardware volume, an IMG4 whose payload has a header and two
records.
`aop-als-calibration@1` makes the 145 bytes of
`lib/firmware/apple/aop-als-cal.bin` from the record the header names, as iOS's
ColourSensorFilterPlugin does. It refuses a file for a sensor that doesn't have
four channels. iOS also leaves the calibration out where the chip id in the file
isn't the sensor's (a replaced sensor); the installer can't see that id.

## How the CLI reads an IPSW

The CLI never downloads the whole IPSW (about 7 GB). It reads only the byte
ranges it needs from Apple's server, about 20-40 MB per device
(`src/orchard/apple/remote_ipsw.py`, standard library only):

1. The ZIP central directory at the end of the file lists the members.
2. `{"zip": member}` inputs are read and inflated directly.
3. `{"rootfs": path}` inputs come from the largest DMG, which IPSWs store
   uncompressed. Its UDIF trailer maps the disk's chunks (zlib or LZFSE,
   `udif.py`); only the chunks a lookup touches are read. The APFS reader
   (`apfs.py`) walks the system volume's B-trees to the file and undoes
   decmpfs compression (zlib, LZVN, LZFSE).
4. `{"kernelcache": true}` takes the kernelcache that `BuildManifest.plist`
   names for the board's `DeviceClass` (`<profile>ap`), unwraps the IM4P and
   decompresses it: LZFSE, or LZSS (`complzss`) on older releases such as
   iPadOS 16 on A9. On N42 the installer matches the encrypted IMG3 member
   against the `KernelCache` digest in `boot.json`, decrypts it with that
   member's published key, and decompresses the LZSS payload. The SGX and
   VXD390 steps share the resulting hash-checked ARM kernelcache.

P105's iOS 8 root image is different: encrypted `encrcdsa` inside a
DEFLATE-compressed ZIP member, with an HFS+ partition inside UDIF. The sparse
reader indexes stored DEFLATE block headers after a compressed prefix. It
batches small header windows using HTTP multipart ranges; predictions only
prefetch bytes, and every boundary is checked against the preceding block's
length. Unexpected compressed tail blocks are refused rather than triggering
a full-image download. A cold index still needs hundreds of range requests.
HFS catalog, attribute and overflow trees are sought by numeric key prefix,
not scanned from beginning to end. Firmware files may use zlib decmpfs.

The whole IPSW's sha256 can't be checked this way; its size is checked
against the recipe, and every pinned input and every output against its hash.

## Samsung firmware

A Samsung board's recipe names, in place of `ipsw`, one firmware on
Samsung's own firmware server (FUS), and its inputs are files of that
firmware's system image (`devices/klte/firmware.json`):

```json
"samsung": {"model": "SM-G900F", "region": "DBT",
            "version": "G900FXXU1CRA2/G900FDBT1CRB1/G900FXXU1CQK3/G900FXXU1CRA2",
            "file": "SM-G900F_1_20180320145301_hdjn9iext4_fac.zip.enc4",
            "bytes": 2076543405},
"inputs": {
  "nvram_net.txt": {
    "samsung": {"member": "AP_….tar.md5", "system": "etc/wifi/nvram_net.txt",
                "bit": 5885690317, "out": 1310650053,
                "ranges": [[1310686140, 2887]]},
    "device": "/system/etc/wifi/nvram_net.txt",
    "sha256": "552d31dd…"}
}
```

- `samsung`: the version FUS is asked for (`PDA/CSC/MODEM/PDA`), by model
  and region, the file FUS must name for it and the decrypted archive's
  size. Nothing of Samsung's is in the repository or published: the CLI
  reads the file's ranges from FUS and decrypts them locally (AES-ECB, each
  16 bytes on their own).
- An input is a file of the system image (`system`, its path there) in a
  deflated `member` of the archive (the AP package: a tar holding the
  Android sparse ext4 image). Members are about 2 GB compressed and can't
  be read at random, so the input pins where its bytes are: `ranges`
  (offset, length) of the member's decompressed bytes, and the DEFLATE block
  decoding starts at, by its first bit in the member's compressed bytes
  (`bit`) and the decompressed bytes before it (`out`). Decoding starts there
  without the output before it; a recipe pins a block from which every byte
  of the file comes out known, so about 1 MB is read per file. Every Samsung
  input has its `sha256`, and the decoded bytes are checked against it.
- `device`: the same file on the phone's own Android system partition. A
  copy from there may stand in for the download only when its hash is the
  pinned one.

FUS signs its requests with Samsung's white-box AES tables. Orchard carries
none of them: the CLI fetches them, pinned by hash, from the one public
package that holds them (samloader-fus 1.2.0 on crates.io) and caches them.

Places are measured once, when a firmware is pinned, with one pass over the
member (tools: `crates/boards/src/data/samsung_member.rs`, `pass` and
`measure`).

## Finding firmware during bring-up

The same reader explores an IPSW by hand, by URL or by the IPSW of a device
whose recipe already exists:

```sh
R="python -m orchard.apple.remote_ipsw"
$R https://updates.cdn-apple.com/…/iPad_…_Restore.ipsw members   # ZIP members
$R j71b ls usr/share/firmware/multitouch                           # a system directory
$R j71b get usr/share/firmware/multitouch/J71b.mtprops J71b.mtprops
$R j71b kernelcache j71bap kernelcache.macho                       # decompressed Mach-O
$R j81 dt j81ap wlan bluetooth multi-touch                         # device-tree nodes
```

`get`, `member` and `kernelcache` print the file's size and sha256 for the
recipe. Where a new device's firmware usually is:

| Firmware | Location |
|---|---|
| Wi-Fi (Broadcom, iOS 16 and later) | `System/Library/DriverExtensions/com.apple.DriverKit-AppleBCMWLAN.dext/Firmware/<chip>/` |
| Wi-Fi (iOS 15 and earlier) | `usr/share/firmware/wifi/<chip>/` |
| Bluetooth | patchram embedded in `usr/sbin/BlueTool` (`bluetool-hcd@1`) |
| Touch | `usr/share/firmware/multitouch/<Board>.mtprops` |
| Video encoder (A8X, T7001) | `com.apple.driver.AppleAVEH7` in the iPadOS 15.8.8 (19H422) `kernelcache.release.ipad5b` (`aveh7-firmware-from-kernelcache@1`), installed as `apple/ave-t7001.bin` (442,372 bytes, `7d95ed9528efaa408e28e3374b52338f121045c0bdf80133256fedf224376212`) on J81 and J82 |
| Video encoder (A10) | AppleAVE2 in iOS 14's kernelcache (`ave2-firmware-from-kernelcache@1`). iOS 15 ships a later build in `Firmware/ave/`, which the driver doesn't speak |
| SmartIO (A11 iPhone 8 and 8 Plus) | The `__DATA,__firmware` section of `com.apple.driver.AppleT8015SmartIO` in the kernelcache (`section-from-kernelcache@1`). The SIO driver needs `apple/t8015-smartio.bin` for audio DMA. |
| SmartIO, video decoder | the kernelcache (`smartio-from-kernelcache@1`, `im4p-payload@1`) |
| Video decoder (A11) | [AppleAVD](bring-up/t8015-avd.md) in the iOS 16.7.16 (20H392) kernelcache. The driver verifies and loads the Rose image from its `__TEXT,__const` section. The iPhone X recipes use the pinned iPhone 8 Plus kernelcache for this section. |
| Video encoder (A11) | the "cronus" image of AppleAVE2 in the kernelcache of iOS 14.5 (18E199), where the kext is merged into the kernel (`ave2-firmware-from-kernelcache@1`, a `restore` input). One image for the chip: the iPhone 8 and 8 Plus share `kernelcache.release.iphone10`, and the iPhone X's `kernelcache.release.iphone10b` holds the same bytes, so every A11 phone's recipe installs it from its own family's restore image |
| Camera ISP (iPhone 5, N42) | `System/Library/Caches/com.apple.dyld/dyld_shared_cache_armv7s` in iOS 8.4.1 (12H321) contains `/System/Library/PrivateFrameworks/H4ISPServices.framework/H4ISPServices`. Its `H4ISPFIRMWARE` and `H4ISPSETFILE` sections supply the firmware and 31 module set-files. |
| Camera ISP (A10) | `System/Library/PrivateFrameworks/H9ISPServices.framework/adc-<name>.bin.gz` (`gunzip@1`), `hephaestus` on the iPhone 7 |
| Camera ISP (A9) | `System/Library/PrivateFrameworks/H6ISPServices.framework/adc-<name>.bin.gz` (`gunzip@1`), `poseidon` on the iPhone 6s (version 13.42.00, "h8isp") |
| Camera set-files (A7, A8, A9) | arrays in `H6ISP.mediacapture` in the dyld shared cache, `System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64.<n>` (`isp-setfiles-from-dyld-cache@1`); on iOS 15.8.8 (iPhone and iPad IPSWs) the image's code is in `.2` and its data in `.4`. On iOS 12 (the A7 iPads and minis, the iPhone 6 and 6 Plus) the cache is one file, `dyld_shared_cache_arm64` (1.27 GB), and the step names it as both `input` and `data`; its 26 set-files are byte-identical to iOS 15.8.8's. The cache inputs are read in parts (about 4 MB of an iOS 12 IPSW), so they carry no input hash. A set-file belongs to a camera module, not a chip: `H6ISP::H6ISPSetfileSelector` picks it by sensor and module (t8010-isp's `isp_h6_setfiles`), so the iPad mini 4's front camera takes the iPhone 6s's `1422_01`. The 26 set-files are byte-identical in the iPhone and iPad caches. A board whose sensors a device has reported installs their set-files; a board whose sensors no one has reported yet installs all 26 (696 KB), as iOS ships them all, and the driver picks |
| Camera ISP (A11) | the payload of `Firmware/isp_bni/adc-<name>.im4p` (`im4p-payload@1`), `nike-d20` on the iPhone 8 (D20 and D201) and `nike-d21` on the iPhone 8 Plus |
| Camera ISP (A12) | the payload of `Firmware/isp_bni/adc-<name>.im4p` (`im4p-payload@1`), as on the A11: `petra-n84` on the iPhone XR, installed as `isp-t8020-n84.bin`, and `petra-j17x` on the iPad 8 (J171a and J172a), installed as `isp-t8020-j17x.bin` |
| Camera set-files (A11) | arrays in the dyld shared cache, as on the A9. iOS 16 keeps the cache in the cryptex image, a deflated archive member that can't be read at random; the same bytes are in `System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64` of iOS 14.5 (18E199), from which each set-file is a pinned `range` of a `restore` input (`copy@1`). Each restore image's cache has its own layout, so the ranges are measured per image (the iPhone X's set-files are byte-identical to the iPhone 8 Plus's, at other offsets): find each by its header, the module id and version in BCD at the start of a page, and check its hash in that image. The iPhone 8 (platform `0xa0`) uses `5221_02` (rear) and `9251_02` (front). The iPhone 8 Plus adds 4221 (telephoto). The driver picks version `_01` or `_02` by platform ID |

Then:

1. Pick the IPSW. api.ipsw.me gives its URL and size; pin the newest
   release the reader can open. iPadOS 18 and later encrypt the IPSW (AEA),
   so those can't be read.
2. Read the board's device tree with `dt`. It is the ADT without what iBoot
   fills in (serials, MAC addresses, calibration), so board facts come from
   the IPSW and need no device: the Wi-Fi `module-instance` is
   brcmfmac's board type (D10 `kristoff`, J81 `rieslinga`), and the chip is
   in `compatible`. BlueTool's embedded patchrams name their board and
   module too ("BCM4355C0 Kristoff MUR MCC").
3. Find the files with `ls` and save them with `get`.
4. Write the inputs and outputs. Check the whole recipe against Apple's
   server:

   ```sh
   bin/orchard fw build <profile> --type peripheral --out "$(mktemp -d)"
   ```

If a step is missing from the CLI, add it there first (Steps below).

When the reader can't open something, it says so: an unknown compression,
an encrypted image. For those, and for disassembling kexts, blacktop's
[`ipsw`](https://github.com/blacktop/ipsw) works on a downloaded IPSW:
`ipsw extract --files --pattern 'REGEX' IPSW`, `ipsw extract --kernel
--device iPad7,5 IPSW` and `ipsw kernel dec KERNELCACHE`. On Linux it
mounts the system image with [apfs-fuse](https://github.com/sgan81/apfs-fuse).
The CLI used to do that; it isn't needed for recipes any more.

## Steps (version 1)

| Step | Parameters | Produces |
|---|---|---|
| `copy@1` | `input` | the input unchanged |
| `bluetool-hcd@1` | `input` (BlueTool) | the Bluetooth patchram whose hash is the output's |
| `trx-add-nvram@1` | `input` (TRX), `nvram` (additional recipe input), `placeholder_mac` (`02:00:00:00:00:00`) | Broadcom USB TRX with stripped/padded NVRAM, the placeholder address, length token and recomputed CRC; existing nonzero NVRAM and embedded device MACs are refused |
| `nvram-add-macaddr@1` | `input` (a Broadcom text NVRAM), `placeholder_mac` (`02:00:00:00:00:00`) | the NVRAM with `macaddr=02:00:00:00:00:00` added at the end when it has no `macaddr` line, unchanged when it has one (the iPad 2's BCM4329, whose firmware never brings Wi-Fi up without it); needs orchard (tools) 0.4.3 or later |
| `sgx543-from-kernelcache@1` | `input` (32-bit Mach-O), `build` | Cascadia's 64-byte `SGX543FW` header plus IMGSGX543 `__data` and `__const`; the output hash pins all bytes and addresses |
| `smartio-from-kernelcache@1` | `input` (kernelcache) | SmartIO coprocessor firmware |
| `smartio-from-kernelcache@2` | `input` (kernelcache), `kext` (the SmartIO kext's bundle id, e.g. `com.apple.driver.AppleS8000SmartIO`, `com.apple.driver.AppleT8015SmartIO`) | SmartIO coprocessor firmware from the named kext, for chips whose kext isn't `@1`'s |
| `vxd-firmware-from-kernelcache@1` | `input` (kernelcache) | the VXD (DEVA) video decoder firmware from AppleD5500 |
| `vxd390-firmware-from-kernelcache@1` | `input` (decoded 32-bit Mach-O kernelcache) | the 40 KiB MTX image that AppleVXD390 builds from its firmware text and data |
| `vxd393-firmware-from-kernelcache@1` | `input` (decoded 64-bit Mach-O kernelcache) | the A7 and A8 MTX image assembled from the AppleVXD393 FSA firmware text and data |
| `section-from-kernelcache@1` | `input` (kernelcache), `bundle`, `segment`, `section` | the named Mach-O section of a kernel extension |
| `ave2-firmware-from-kernelcache@1` | `input` (kernelcache) | the AVE2 video encoder firmware from AppleAVE2: the image, one per chip family, whose hash is the output's |
| `aveh7-firmware-from-kernelcache@1` | `input` (kernelcache) | the ARM32 AVE-Hermes video encoder firmware from `com.apple.driver.AppleAVEH7` (442,372 bytes including its 4-byte `0xffffffff` trailer, T7001); needs a tools release with tools#424 (pre-`tools#424` CLIs reject the peripheral firmware plan) |
| `agx-g9p-firmware-from-kernelcache@1` | `input` (kernelcache) | the A10 GPU firmware from AGXFirmwareKextG9PRTBuddy |
| `agx-g9g-firmware-from-kernelcache@1` | `input` (kernelcache) | the A10X GPU firmware from AGXFirmwareKextG9GRTBuddy |
| `agx-g5p-ldr-from-kernelcache@1` | `input` (kernelcache) | the A9 GPU firmware (a META LDR) from AGXFirmwareKextG5P; size and digest are pinned |
| `agx-g4p-ldr-from-kernelcache@1` | `input` (kernelcache) | the A8 GPU firmware (a META LDR) from AGXFirmwareKextG4P: the LDR whose hash is the output's |
| `agx-g4p-border-from-kernelcache@1` | `input` (kernelcache) | the A8 GPU's border colour table, 0x800 bytes of AGXG4P's data, whose hash is the output's |
| `agx-g3-ldr-from-kernelcache@1` | `input` (kernelcache) | the A7 GPU firmware (a META LDR) from AGXFirmwareKextG3: the LDR whose hash is the output's |
| `im4p-payload@1` | `input` | the payload of an IM4P container |
| `h4isp-from-services@1` | `input` (armv7s dyld cache), optional `module` | `h4isp-firmware.bin` when `module` is omitted, or the set-file for the named iOS module (e.g. `8111_01XX`). Each output is checked against its size, header and recipe SHA-256. |
| `gunzip@1` | `input` | the contents of a gzip file, every member, each checked against its CRC and length |
| `zip-member@1` | `input` (a ZIP archive, e.g. the baseband's `.bbfw`), `member` | one member of the ZIP, checked against its CRC (the iPhone 6s modem's `sbl1.mbn`); needs orchard (tools) 0.3.23 or later |
| `cs42l75-clp@1` | `input` (`Firmware/<Board>_CallanFirmware.im4p`) | the CS42L75 audio codec's speaker-protection firmware (iPhone 8, 8 Plus, XR, XS, XS Max) |
| `isp-setfiles-from-dyld-cache@1` | `input` (the dyld cache file with `H6ISP.mediacapture`'s `__TEXT`), `data` (additional recipe input: the file with its `__DATA`), `module` (as in the set-file's name, `9611_01XX`) | an A8 or A9 camera set-file: the array H6ISP's selector stores next to the name `/usr/local/share/firmware/isp/<module>.dat`, inside the image's `__DATA` sections, 0x14 to 0x20000 bytes, starting with the module id and version in BCD. Found by that name, not by address. The cache files are read in parts, only where H6ISP is, so their size doesn't matter and their inputs need no hash (the output's pins it); on iOS 12 `data` names the same input as `input` |
| `aop-image@1` | `coprocessor` | one image (`AOP`, `AOP_ext`) of an AOP firmware container, the OSSerializeBinary payload of `Firmware/AOP/aopfw-*.im4p` |
| `z2fw-from-mtprops@1` | `input`, `profile`, `packet`, `load_address`, `hbpp_version` | Z2 touch firmware with calibration records |
| `z2fw-from-mtprops@2` | `input`, `profile`, `packet` | Z2 touch firmware from an mtprops packet array (iPhone 7 Plus) |
| `z2fw-from-mtprops@3` | `input`, `profile`, `packet`, `touch_maximum`, `prox_maximum`, `fll_mval`, `ref_clk_div`, `clk32_clock_enable` | Legacy Gen1 Z2 touch firmware (iPhone 6), with full word counts, bounded calibration from the ADT and the board's kernel clock policy |
| `z2fw-from-mtprops@4` | `input`, `profile`, `packet`, `hbpp_version` | Validated Z2 packet array; configure HBPP 0x103/0x104 before upload and insert dynamic calibration immediately after the boot sequence requests it (C1F5D,4) |
| `z2fw-from-z2-packet@2` | `input`, `profile`, `calibration_address`, `calibration_size`, `prox_address`, `prox_size` | N1 touch firmware (iPad Air): SPI mode 0/HBPP 0x103, a zero proximity initialization packet, the unit's dynamic calibration and the unchanged legacy packet; reset, register calibration and execute stay in the driver |
| `z2fw-from-z2-packet@4` | `input`, `profile`, `calibration_address`, `calibration_size`, `prox_address`, `prox_size` | as `@3` (the iPhone 6s Plus's list of packets), plus a calibration record for each "Calibration Config" entry of the profile without a MessageType, maximum rounded up to whole words: the Orb's (3D Touch) gap and force calibration, apple_z2 providers 1 and 2; needs a tools release with `z2fw-from-z2-packet@4` |
| `z2fw-from-mtfw@1` | `profile`, `otp_preflight` | Z2 touch firmware from an MTFW HBPP item list (iPad 7); each calibration loads Apple's default, then its record |
| `z2fw-from-mtfw@2` | `profile`, `otp_preflight`, `hbpp_version`, `blob_size` | as `@1`, with every binary split into blobs of at most `blob_size` bytes at advancing addresses, counted as `hbpp_version` asks (iPad 8: 0x104, 0x3f0); MTFWs with Poll items (A12Z K1F19,7) need a tools release with tools#313 |
| `typec-phy-sram-from-kernelcache@1` | `input` (kernelcache), `kext` (the Type-C PHY kext's bundle id, `com.apple.driver.AppleT8027TypeCPhy`) | the USB3 PHY SRAM patch from the kext's tunable tables: records of a u16 byte offset, a u16 count and that many u16 values (A12Z); needs a tools release with tools#313 |
| `hidspi-from-mtfw@1` | `profile` | the op list `apple_hidspi_ts` replays, from the MTFW of a HIDSPI controller (iPhone X); calibrations are named, not loaded |

Before it extracts anything, the CLI checks that it implements every step a
recipe uses. If not, it asks for an Orchard update. New devices that reuse
known steps need only a hardware update.

## Published keys

The iOS 8 and 9 restore images of the 32-bit boards encrypt their system
image (`encrcdsa`) and kernel (IMG3). Where the keys of a firmware are
published, the recipe carries them under `keys`, by the exact IPSW member
name and with their source:

```json
"keys": {
  "058-24073-023.dmg": {"kind": "encrcdsa", "key": "<72 hex digits>", "source": "…"},
  "kernelcache.release.j2a": {"kind": "img3", "iv": "<32 hex digits>", "key": "<64 hex digits>", "source": "…"}
}
```

With them the installer reads the recipe's inputs from the restore image by
byte ranges, as it does for the newer boards, and needs no device and no key
file. A wrong key gives no file that matches the recipe's hashes. A recipe
that reads from an encrypted image and has no `keys` entry for it stops with
a message that names the image.

## Legacy image keys

Encrypted images (P105's iOS 8 root image and IMG3 kernelcache) need keys
that only the device can unwrap. The Rust launcher gets them from the device
and caches them on the host in `firmware-keys.json`; orchard only reads that
file. The file is the contract between the two:

- **Where:** orchard's private state root, not the shared build cache:
  `$ORCHARD_HOME/firmware-keys.json` when set, otherwise
  `~/Library/Application Support/Orchard/firmware-keys.json` on macOS and
  `${XDG_DATA_HOME:-~/.local/share}/orchard/firmware-keys.json` on Linux.
  `ORCHARD_FIRMWARE_KEYS` names another file, for local testing.
- **Protection:** a regular file owned by the user, not a link, mode `0600`,
  at most 1 MiB. orchard refuses anything else.
- **Format (schema 1):** keyed by the recipe's IPSW `sha256`, then the exact
  IPSW member name. An `encrcdsa` root image has a 72-hex-digit `key` (the
  AES-128 key followed by the 20-byte HMAC key); an `img3` image has a `key`
  of 32, 48 or 64 hex digits and a 32-hex-digit `iv`. The launcher adds
  entries and keeps the ones it does not replace.

```json
{
  "schema": 1,
  "ipsws": {
    "<IPSW sha256 from the recipe>": {
      "058-24036-023.dmg": {"kind": "encrcdsa", "key": "<72 hex digits>"},
      "kernelcache.release.p105": {"kind": "img3", "key": "<hex>", "iv": "<32 hex digits>"}
    }
  }
}
```

A missing key stops the build with a message before the root image is
indexed. orchard never writes the file, asks the device or fetches keys from
the network. Private device keys stay out of recipes, mixins, logs and
build records. Published keys in board data identify their source.

## Firmware variants

Some firmware comes in variants, and which one a device needs can differ from
unit to unit of the same model. Those units select it the same way everywhere:

1. The recipe installs every variant a unit could ask for, each under its own
   file name. Apple's public files are enough for this; no device is needed.
2. m1n1 reads what the unit asks for from its ADT and passes it to the kernel
   in the device tree.
3. The driver builds the file name from that and loads the file. Nothing
   chooses a variant by guessing.
4. If the file isn't there, the feature stays off and the log names the
   variant that's missing. A unit never gets a different variant's firmware.

Wi-Fi works this way (brcmfmac: `module-instance`, vendor and antenna values),
the iPhone X touchscreen (`hid-merge-personality`, file
`apple/d221-touch-<variant>.bin`) and the iPhone 8 and 8 Plus touchscreens
(`hid-merge-personality`, file `<apple,firmware-prefix>-<variant>.bin` with
the variant in lower case and its comma as a dash, such as
`apple/dfrmtfw-d201-c1f5d-4.bin`). The Z2 touchscreens keep `firmware-name`
for a boot whose bootloader passes no variant.
Bluetooth on the A10 boards whose Wi-Fi and Bluetooth share a module follows
the Wi-Fi OTP: brcmfmac records the module vendor in the device tree, and
hci_bcm loads `brcm/BCM.apple,<board>-MUR.hcd` or `-USI.hcd` for it.

So adding a variant is one more output in the recipe, with no kernel change. A
contribution delivers what it tested and doesn't have to cover other units, but
it must leave the rest visible: what's untested is written down in the device
data, and it doesn't drop a fallback Apple provides, such as the default values
in a touch firmware.

## Legacy Gen1 clock policy

N61's iOS 12.5.1 (16H22) `N61.mtprops` selects `C1F59,1`. Its Z2 data
packet stores the full payload-word count and has no `Firmware Config`.
Step `z2fw-from-mtprops@3` follows the
[Corellium Gen1 bootstrap](https://github.com/corellium/projectsandcastle/blob/083c2d2b07f94c8114cbe7110e1d205906ab8c54/hx-touchd/mtfw/mtfw.c#L169-L219),
with calibration records at the original SysCfg load positions. Provider 9
reads `prox-calibration`; provider 0 reads `multi-touch-calibration`.
N61 bounds them to the observed 128 and 1024 bytes respectively.

The recipe takes clock values from the same IPSW's
`com.apple.driver.AppleMultitouchSPIN61` personality,
`AppleMultitouchSPI - C1,N61`: `fll-mval=6099`, `ref-clk-div-val=2`,
`clk32-clock-enable-val=1`. Resolve the source OSUnserialize XML references:
the latter fields use `IDREF="48"` and `IDREF="8"`, whose integer definitions
are `0x2` and `0x1`. A flattened plist can lose those referenced values.
The decompressed N61 kernel's SHA-256 is
`0145bc0eda01cd55e8b996d24ffc19c25712714326f893ba5085a5016d30a4ad`.
These fields are explicit recipe parameters, including zero-valued overrides.
Physical qualification of firmware loading and input events remains separate
from converting this shared firmware file.


## S8003 G5P META firmware

`agx-g5p-ldr-from-kernelcache@1` reads the unique `__TEXT,__const` section
of `com.apple.AGXFirmwareKextG5P` in the user's own legacy prelinked
kernelcache. It rejects any size other than 119112 bytes or any digest other
than `33ae20cbbe2498e4f119ba4e9a55467e4e0192d4c86d5bf1903adce63ffa5dca`.
The existing J71t kernelcache input names the active device kernelcache and
the pinned restore-image fallback. The normal recipe installer writes the
verified output to `/lib/firmware/apple/gfx-s8003.bin`, named like the A10's
`gfx-t8010.bin`: the GPU driver asks for `apple/gfx-<chip>.bin`. The file is
Apple's LDR, byte for byte. No payload patch, calibration, firmware bytes or
captured job is stored in the source tree. Other C0 revisions and other
boards require separate digest qualification.

## T7000 G4P META firmware

powervr's A8 variant loads two files: `apple/gfx-t7000.bin`, the META LDR
from `com.apple.AGXFirmwareKextG4P`, byte for byte, and
`apple/gfx-t7000-border.bin`, the first 0x800 bytes of the border colour
table in `com.apple.AGXG4P`'s data. The driver was written and tested
against the iPod touch 6's iOS 12.4 (16G77) image: it relies on that
image's segment layout and object offsets.

The iOS 12 boards take both files from their own pinned restore image:

| Board | Image | `gfx-t7000.bin` (115534 bytes) |
|---|---|---|
| N102, N56 | iOS 12.5.8 (16H88) | `5f99a8ab88ddd34f8f32c11adb21f6b2410bece3d23a9aee560ca80fe8e45f55` |
| N61 | iOS 12.5.1 (16H22) | `36bfc905aaf41baac1748849942c4b5f796b1d293e8171045ee45cf253150c68` |

Their LDR is the 12.4 one except for its build-date string and the 16-bit
check word of the data block that holds it: the same code, size and
layout.

iPadOS 15.8.8 (19H422; J96, J97) has another firmware build (114794
bytes) that the driver has not run, so the iPad mini 4 recipes read the
N102 kernelcache of iOS 12.4 (`restore` above) and pin its LDR,
`0b60def67290391b4c6aa913d9a78a8105d6d9b03738175b8e5732689db1e5ba`.

Every one of these images holds the same border colour table,
`gfx-t7000-border.bin` (2048 bytes,
`233ffc1d7db27d9f16db17e23a9ce33082b5a7b72061af3da510bca3c94aff3e`).

The iOS 12 kernelcaches have no per-kext load addresses in their prelink
metadata, so both steps find their data by structure: every LDR whose
records walk cleanly; the 0x800-byte table that starts with 0x440 zero
bytes and the word 0x02040000. The output's hash selects the one installed.

## S5L8960X and T7000 VXD393 decoder firmware

The A7 and A8 decoders load `apple/vxd-fsa.bin` into MTX RAM. Every A7
board reuses the J85 16H88 kernelcache pinned for its GPU below, and
every A8 board reuses the iOS 12 kernelcache already pinned for its GPU
(`kernelcache-n102ap-16G77` on J42d, J96 and J97; the board's own iOS 12
kernelcache on N56, N61 and N102). The step
`vxd393-firmware-from-kernelcache@1` assembles the same 28,416-byte image
(`REL_1667.0_4__FSA`) from AppleVXD393. The SHA-256 is
`07f46b1cdbb60f48889c8f0ebfccf0fb2b6e436de51c07d6d19844ed19491638`.

Use a tools build that supports this step before installing on A7 or A8,
or booting with peripheral firmware. Version 0.4.20 rejects the whole
peripheral firmware plan when it encounters the new step.

## T7001 AppleAVEH7 encoder firmware

The A8X (T7001, iPad Air 2 J81 and J82) video encoder loads
`apple/ave-t7001.bin` from the existing iPadOS 15.8.8 (19H422)
`kernelcache.release.ipad5b` input using `aveh7-firmware-from-kernelcache@1`.
The embedded ARM32 `AVE-Hermes-release-82bc9cd0` firmware inside
`com.apple.driver.AppleAVEH7` is 442,372 bytes (0x6c004, ending with the
4-byte `0xffffffff` trailer) with pinned SHA-256
`7d95ed9528efaa408e28e3374b52338f121045c0bdf80133256fedf224376212`.

Use an orchard CLI release that includes tools#424 before installing on J81
or J82 or building peripheral firmware: pre-`tools#424` CLIs reject the
peripheral firmware plan when they encounter
`aveh7-firmware-from-kernelcache@1`.

## S5L8960X G3 META firmware

powervr's A7 path (the A8's variant with the A7's differences) loads two
files on every A7 board (J71, J72, J73, J85, J85m, J86, J86m, J87, J87m,
N51, N53): `apple/gfx-s5l8960x.bin`, the META LDR from
`com.apple.AGXFirmwareKextG3`, byte for byte, with step
`agx-g3-ldr-from-kernelcache@1`, and `apple/gfx-s5l8960x-border.bin`,
AGXG3's border colour table (Apple's
`clamp_to_zero_border_color_table_noastc`), with the A8's border step: it is
the one table of that structure in the A7 kernelcaches. The recipes read
the J85 kernelcache of iOS 12.5.8 (16H88) and pin both:

| File | Bytes | SHA-256 |
|---|---|---|
| `gfx-s5l8960x.bin` | 117782 | `44816730098c99124190c8e4933ddbac6b1b50eb86555e886da567a24dc0eb88` |
| `gfx-s5l8960x-border.bin` | 2048 | `785c7290e93bab010d5676ddedbdbae27147bf1997106fe532b05889536fd024` |

The J71, J85 and N51 kernelcaches of 16H88 hold the same files. J72's own
image, 16H81, holds another LDR build
(`9c9f33af3ce06f5b7ff80b07e150edc8169f69102b525a2bdf4fbf6ef9e2fac0`). There the
GPU driver runs with `powervr.exp_hw_support=1`
([bring-up/gpu/a7-g3.md](bring-up/gpu/a7-g3.md)).
