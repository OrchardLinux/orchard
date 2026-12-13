# iPad 2 (Mid 2012), K93a

Owner guide and hardware notes for the **iPad 2 (Mid 2012, 32 nm A5)** —
`iPad2,4`, board `K93aAP` (Orchard profile `k93a`), Model `A1395`, EMC `2560`,
16 GB Wi-Fi, `S5L8942X` (`CPID 0x8942`, `BDID 0x06`), 512 MB LPDDR2, 9.7"
1024×768 MIPI-DSI display.

> **Current status:** Phase 2 bring-up in progress. The device descriptor
> ([`device.toml`](device.toml)), boot metadata ([`boot.json`](boot.json)), and
> pinned iOS 8.4.1 (`12H321`) peripheral firmware recipe
> ([`firmware.json`](firmware.json)) are in place for RAM-only booting, and
> first-boot findings are tracked in
> [`docs/bring-up/k93a.md`](../../docs/bring-up/k93a.md). First RAM-only Linux
> 6.12 SMP boot succeeded on physical `iPad2,4` hardware (with `simpledrm`,
> D1946 PMU/RTC/WLED/charger, `bq27540` gas gauge, SDIO card enumeration,
> `cs42l63` ALSA card registration, and high-speed `dwc2` gadget); GPU
> microkernel, touchscreen, Wi-Fi/Bluetooth firmware loads, audio playback, and
> KMS display pipe remain `untested` and staged for Phase 2, and internal flash
> stays strictly disabled.

---

## Host Setup (Variants A, B, and C)

Orchard (`orchard` CLI, [OrchardLinux/tools](https://github.com/OrchardLinux/tools))
runs on **macOS** and **Linux** (including **WSL2** on Windows 11). Native
Windows binaries are not supported.

Tool compatibility summary:

| Tool | Variant A: Windows 11 + WSL2 + `usbipd-win` | Variant B: Linux Live USB (same PC) | Variant C: Native Linux / macOS |
|---|---|---|---|
| `orchard` CLI (`run`, `shell`, `capture-adt`, `devices`) | **Supported** (first-class via `orchard setup usbipd`) | **Supported** | **Supported** |
| Legacy iOS Kit (9.3.5 → 8.4.1 downgrade & blobs) | **Not officially supported in WSL2** — use Variant B for downgrade, then return to Variant A for `orchard` | **Recommended** for Windows PCs (direct USB) | **Supported** |

### Variant A — Windows 11 + WSL2 (Ubuntu) + `usbipd-win`

1. Ensure WSL2 Ubuntu is installed (`wsl --install -d Ubuntu` from Windows PowerShell) and `usbipd-win` ≥ 4.2 is available (`winget install usbipd`, or let `orchard setup usbipd` install it).
2. Inside the WSL2 Ubuntu terminal:
   ```sh
   curl -fsSL https://github.com/OrchardLinux/tools/releases/latest/download/install.sh | sh
   orchard setup usbipd
   orchard setup usbmuxd
   orchard doctor
   ```
   `orchard setup usbipd` triggers one Windows UAC prompt to add `AutoBind` policies for Apple/Orchard/m1n1 USB IDs (including `iPad2,4` normal mode `05ac:12a9`, DFU `05ac:1227`, Recovery `05ac:1281`, m1n1 `1209:316d`, and Linux gadget `05ac:1014`) and keeps `usbipd attach --wsl --auto-attach` active per bus ID across re-enumerations.
3. **USB quirks on WSL2:**
   - Plug the 30-pin USB-A cable directly into a rear motherboard USB-A port (avoid unpowered hubs and USB-C dongles).
   - Start `usbmuxd` inside WSL2 whenever connecting to normal iOS (`kloader` SSH).
   - If the iPad switches USB modes (iOS → kDFU → iBEC → m1n1 → Linux) and stops showing in `orchard devices`, check `usbipd list` in an elevated Windows PowerShell and re-attach manually (`usbipd attach --wsl --busid <BUSID>`).
   - For the one-time **Legacy iOS Kit** iOS 9.3.5 → 8.4.1 downgrade, boot **Variant B (Linux Live USB)** on the same PC so DFU/Recovery handshakes go directly over native Linux USB.

### Variant B — Linux Live USB (Same PC)

1. Flash an Ubuntu (24.04/26.04) or Linux Mint XFCE ISO onto a ≥ 8 GB USB flash drive using Rufus with a **persistent partition** (so downloaded IPSWs, blobs, and tools survive reboots).
2. Boot the PC from the live USB, connect to the internet, and open a terminal:
   ```sh
   curl -fsSL https://github.com/OrchardLinux/tools/releases/latest/download/install.sh | sh
   orchard setup usb usbmuxd
   orchard doctor
   ```
3. **USB quirks on Linux:**
   - Unplug and replug the iPad once after `orchard setup usb` writes `/etc/udev/rules.d/70-orchard-installer.rules`.
   - If `orchard doctor` warns that `ModemManager` or `fwupd` is interfering with DFU/serial ports, stop them for the session (`sudo systemctl stop ModemManager fwupd`).
   - Prefer USB-A ports directly on the motherboard.

### Variant C — Separate Native Linux or macOS Machine

- **Native Linux:** Follow the same `install.sh` + `orchard setup usb usbmuxd` + `orchard doctor` commands as Variant B (same `ModemManager`/`fwupd` and udev rule notes apply).
- **macOS (Apple Silicon or Intel):**
  ```sh
  curl -fsSL https://github.com/OrchardLinux/tools/releases/latest/download/install.sh | sh
  orchard doctor
  ```
  - `install.sh` installs `Orchard.app` into `~/Applications` and symlinks `~/.local/bin/orchard`. No USB udev rule is needed on macOS.
  - **macOS quirks:** Approve the macOS *"Allow accessory to connect"* prompt when plugging in the iPad, grant Terminal/iTerm USB and Local Network permissions if prompted, and install Homebrew (`brew`) prerequisites when running Legacy iOS Kit.

---

## Device Prep: Stock iOS 9.3.5 (`13G36`) → iOS 8.4.1 (`12H321`) + `daibutsu` + OpenSSH

Orchard's 32-bit `ibss-m1n1` boot route uses verified iOS 8.4.1 (`12H321`) boot
keys (already in [`boot.json`](boot.json)) and enters kDFU automatically via
`kloader` over OpenSSH on an untethered iOS 8.4.1 jailbreak.

> **Important `iPad2,4` note:** Unlike earlier iPad 2 revisions (`iPad2,1`–`2,3`),
> `iPad2,4` cannot OTA-downgrade to iOS 6.1.3. It **can** OTA-downgrade cleanly
> to **iOS 8.4.1 (`12H321`)**.

1. **Back up & prepare the iPad:** Back up any data you care about, sign out of iCloud / turn off **Find My iPad**, disable the passcode, and set **Auto-Lock** to **Never**.
2. **Download Legacy iOS Kit** (on Variant B Linux Live USB or Variant C Linux/macOS — do NOT use `--depth 1`):
   ```sh
   git clone --filter=blob:none https://github.com/LukeZGD/Legacy-iOS-Kit
   cd Legacy-iOS-Kit
   ./restore.sh
   ```
3. **Save onboard iOS 9.3.5 (`13G36`) SHSH blobs** first via Legacy iOS Kit (`Save Onboard SHSH Blobs`), keeping the saved blobs in a private backup directory outside any git checkout.
4. **Enter kDFU from iOS 9.3.5 (required prerequisite without a hardware pwnDFU board):**
   On an A5 device, Legacy iOS Kit cannot enter pwned DFU over software USB alone on stock unjailbroken iOS 9.3.5. Choose one of two paths:
   - **Option 1 (Software — no extra hardware):** Sideload and run a 32-bit iOS 9.3.5 jailbreak (such as **Phoenix** or **kok3shi9**), install **OpenSSH** in Cydia, then put the iPad into kDFU using **kDFUApp** on-device or Legacy iOS Kit's **`Useful Utilities → Enter kDFU Mode`** over SSH.
   - **Option 2 (Hardware — if you have a Raspberry Pi Pico or Arduino + USB Host Shield):** Enter `checkm8-a5` pwned DFU directly with the Pico/Arduino (`orchard devices` shows `pwned checkm8`), skipping the iOS 9.3.5 jailbreak step completely.
5. **OTA downgrade to iOS 8.4.1 (`12H321`) with `daibutsu` untether:**
   In Legacy iOS Kit, choose **`Restore/Downgrade → iOS 8.4.1 (OTA)`** and enable the **`daibutsu` untethered jailbreak** option when prompted. Complete iOS Setup Assistant after restore.
6. **Install OpenSSH and secure `root`:**
   Open Cydia on iOS 8.4.1, install **OpenSSH**, connect over USB (`usbmuxd`) or SSH, and immediately change the default `alpine` root password (`passwd`). Never commit or share this password.

---

## Boot Methods: `kDFU` Now, Raspberry Pi Pico Later

- **`kdfu` (current Phase 2 path):** With the iPad running untethered jailbroken iOS 8.4.1 + OpenSSH, `orchard dfu enter` (or `orchard run` from a terminal) connects over `usbmuxd` SSH, uploads Orchard's embedded `kloader` **together with the patched 12H321 iBSS**, and transitions the iPad into kDFU mode automatically (waiting 12–100 s across its RTC wake schedule while `kloader` boots that patched iBSS). Once in kDFU, Orchard sends plaintext patched iBEC (`ibec.plain.img3`), decrypted `DeviceTree.k93aap.img3`, and `m1n1-armv7.macho`.
- **`pico-checkm8` (recommended hardware fallback):** A Raspberry Pi Pico running `checkm8-a5` puts the A5 boot ROM into pwned DFU mode regardless of iOS state (`orchard devices` shows `pwned checkm8`). From pwned DFU, Orchard sends patched 12H321 iBSS (`ibss.raw`), encrypted patched iBEC, `DeviceTree.k93aap.img3`, and `m1n1-armv7.macho`, allowing `orchard run` to boot even if iOS is unbootable or eventually removed.

---

## RAM-Boot Expectations, GPU & 512 MB RAM

- **Strictly RAM-only (`storage_read = "missing"`, `storage_write = "missing"`):** Static 12H321 ADT analysis shows `k93a` uses raw MLC NAND behind H2FMI + BCH (`VSVFL`/`YAFTL`), not PPN 1.5. The `nand` node is omitted from `s5l8942x-k93a.dts` so Linux never touches internal flash; P105's `apple-sftl` / PPN driver must never be pointed at `k93a` flash. Every RAM boot leaves iOS 8.4.1 completely untouched.
- **Display & GPU (`PowerVR SGX543MP2`):** Orchard publishes Mesa's 32-bit `sgx` Gallium GLES2 driver (`apple_sgx_dri.so` + `gpu-probe`) in `[orchard]` (`repo-armv7h`), already proven working on sibling `k93`. [`firmware.json`](firmware.json) now pins `k93a`'s 12H321 `apple/sgx543.fw` and `apple/sgx543-k93a/gl-event.pds` (awaiting Phase 2 live hardware verification); without them, Omarchy A automatically falls back to `pixman` / Qt software rendering with shell animations disabled.
- **512 MB RAM (~474 MiB available to Linux):** The `apple-armv7` kernel enables `CONFIG_PSI=y` (so `systemd-oomd` is active at runtime), paired with `MemoryLow=192M` for the login session and 2× RAM `zram` (`~1024 MiB`, `lz4` with idle `zstd` recompression). Keep to one heavy app at a time; prefer `omaweb` over Firefox on 512 MB RAM.

---

## Rollback & Recovery

- **Return to iOS 8.4.1 from any RAM boot:** Hold **Home + Power** for ~10 seconds until the screen goes black and the Apple logo appears. Because RAM boots never write internal flash, the iPad boots straight back into untethered iOS 8.4.1.
- **Full factory restore to stock iOS 9.3.5 (`13G36`):** Apple **permanently signs iOS 9.3.5 (`13G36`)** for `iPad2,4`. At any time, put the iPad into standard DFU mode (hold Home + Power for 10 s, release Power while holding Home for another 10 s — screen stays black) and restore cleanly using Finder (macOS), Apple Devices / iTunes (Windows), or Legacy iOS Kit (Linux/macOS).
