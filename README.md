# hp-battery-control

![Battery Control](docs/images/banner.svg)

A battery monitor for Linux with a KDE Plasma 6 window, and a safe way to change the HP **Battery Health Manager** firmware setting on supported HP laptops.

![Overview](docs/images/overview.png) ![Profiles](docs/images/profiles.png)

*Screenshots use simulated readings.*

## What it does and does not do

| | |
|---|---|
| **Battery monitoring** | Reads charge, health, power, cycles from standard Linux files. No root. Should work on any laptop. |
| **Firmware health profiles** | Asks HP firmware to use one of its own modes. HP laptops with `hp-bioscfg`, verified kernels only. |
| **Custom charge thresholds** | **Not supported.** |
| **Bypass charging** | **Not supported.** |

Whether the health profile actually limits charging (for example to about 80 %) has **not been verified**.

## Supported hardware

Physically tested: HP EliteBook 840 G8, BIOS T76 01.24.02, Ubuntu 26.04 with kernel 7.0.0-56. Everything else is untested: see [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md).

## Install

Needs Python 3.10+, KDE Plasma 6 and polkit. `notify-send` is optional.

```bash
sh install.sh
```

Run it as yourself; it asks for `sudo` to place root-owned files. Run it again to update. Then open **Battery Control** from the application menu. Use either this or a distribution package, not both.

For a Debian or Ubuntu package (built and inspected, not yet installed on a real system):

```bash
sh packaging/debian/build.sh
```

## Window, tray and widget

Tabs: overview, profiles, history, diagnostics, settings. English or Arabic. Add "Battery Control" to the system tray (System Tray settings, Entries) or a panel (Add Widgets) for a compact view; remove it there to quit it.

History and notifications exist only while **background monitoring** is on (Settings). It is a user-level systemd timer, off by default, with no resident process.

## Command line

The installed copy is `/usr/local/libexec/hp-battery-control` (`/usr/libexec/...` from a package). From a checkout, `./battery-control` works for everything that needs no root.

| Command | Purpose |
|---|---|
| `status [--json]` | battery and profile |
| `capabilities [--json]` | what this machine supports |
| `diagnostics [--json]` | report without serial numbers or user names |
| `history [--hours N] [--points N] [--json]` | samples and statistics |
| `export csv\|json [--hours N]` | print recorded samples |
| `config get\|set KEY VALUE\|reset` | settings |
| `monitoring on\|off\|status` | background sampling |
| `clear-history` | delete recorded samples |
| `profile health\|automatic\|capacity` | change the firmware setting (needs `sudo`) |
| `restore` | put back the original setting (needs `sudo`) |
| `bypass`, `limit` | always fail: unsupported |

Exit codes: 0 success, 1 failed, 2 usage, 3 unsupported or refused as unsafe, 4 permission, 5 busy. With `--json`, errors are also printed as `{"error": {"code", "message"}}`.

## Firmware safety

- Only `Battery Health Manager` is written, with a value from a fixed list that the firmware also offers.
- Writes are allowed only on **Ubuntu `7.0.0-45-generic` or newer 7.0.0 kernels**, or on this fork's verified **Fedora 45 `7.3.11-300.fc45.x86_64`** kernel, because of a kernel heap overflow ([CVE-2026-138829](https://www.cve.org/CVERecord?id=CVE-2026-138829)). The Fedora rule requires matching `fedora-release` and `os-release` identities. Every other kernel is refused, even if it may be fixed. There is no override.
- The original value is saved first; `restore` puts it back. BIOS setup (F10) is always the fallback.
- A value read right after a write comes from the driver's cache. Only the check after a restart shows what the firmware kept.

Upgrading from v1? Read [SECURITY.md](SECURITY.md).

## Troubleshooting

| Problem | What to do |
|---|---|
| "not known to be free of a heap overflow" | This kernel is not verified. Monitoring still works. |
| "the BIOS rejected the change" | Change it in BIOS setup: F10, Advanced, Power Management Options. |
| "refusing to run as root from user-writable code" | Use the installed copy, not the checkout. |
| Window says it cannot read the battery | Run `sh install.sh`. |
| No history | Turn on background monitoring in Settings. |
| Old window still shows after an update | Close it and open it again. |

## Uninstall

```bash
sh install.sh --remove
```

Run `restore` first if you changed the profile. Settings and history in your home folder are kept. After removing a distribution package, run `monitoring off` first.

## More

[Architecture](docs/ARCHITECTURE.md) · [Development](docs/DEVELOPMENT.md) · [Testing](docs/TESTING.md) · [Audit](docs/AUDIT.md) · [Investigation report](REPORT.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

Released under the [MIT License](LICENSE).
