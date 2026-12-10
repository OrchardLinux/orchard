# orchard-sync

An idempotent, hardware-aware host script to mirror your personal Omarchy A setup (theme, packages, AI CLI launchers, optional CLI auth files, OmaWeb web-app routing, and power tweaks) across multiple OrchardLinux devices over SSH (USB or Wi-Fi).

## Usage

```bash
# Dry-run against a USB-connected device (172.16.42.1)
./tools/orchard-sync/orchard-sync --dry-run --power-tweaks

# Full sync over USB or Wi-Fi
./tools/orchard-sync/orchard-sync 172.16.42.1 \
  --power-tweaks \
  --omaweb-webapps \
  --packages "omakade omawrite plain omaview hype signed monologue" \
  --sync-agents \
  --theme ~/.config/omarchy/themes/theme-cosmos
```

## Options

| Flag | Description |
|---|---|
| `-u, --user USER` | Remote username (default: `tablet`) |
| `-i, --ssh-key PATH` | SSH private key (auto-detects `~/.cache/orchard*/private/ssh/id_ed25519`) |
| `-t, --theme NAME\|PATH` | Built-in theme name or local Omarchy theme directory to copy and apply via `omarchy-theme-set` |
| `-p, --packages "LIST"` | Space-separated `pacman` packages to install (`--needed`) |
| `--power-tweaks` | Auto-detects hardware and applies matching drop-ins: PowerVR `2000 ms` autosuspend udev rule, PCIe ASPM `powersave` tmpfiles rule, and `systemd-sleep` secondary-CPU power-down hook |
| `--omaweb-webapps` | Routes `omarchy-launch-webapp` through `omaweb --new-window` when OmaWeb is installed |
| `--sync-agents` | Creates `foot` `.desktop` launchers (and copies matching SVG icons if present on host) for installed AI CLIs (`agy`, `claude`, `codex`, `grok`, `opencode`) |
| `--sync-auth` | Opt-in: streams existing local AI CLI auth JSON files over SSH with `chmod 600` (never writes credentials to disk on the host or inside any repository) |
| `--dry-run` | Probes the target device and prints planned actions without making changes |

## Notes

- For non-interactive `sudo` (e.g. scripted multi-device runs), export `ORCHARD_SUDO_PW`; otherwise `sudo` prompts interactively over SSH.
- OAuth refresh tokens copied via `--sync-auth` may require a one-time CLI launch on the target device to refresh short-lived access tokens.
