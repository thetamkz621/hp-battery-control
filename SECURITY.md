# Security

## Reporting

Open a GitHub security advisory on the repository ("Security" tab, "Report a vulnerability"), if private reporting is enabled there. Otherwise open an issue that says only that you have a security report, and wait for a private channel.

## Supported versions

| Version | Status |
|---|---|
| 2.0.0 (tag `v2`) | released 2026-12-26; contains the fixes. Its write path is untested on real hardware |
| v1 | **affected by the issues below**; upgrade |

## Fedora 45 allowlist in this fork

This fork additionally allows firmware writes on exactly
`7.3.11-300.fc45.x86_64` when `/etc/fedora-release` identifies Fedora 45 and
`/etc/os-release` has `ID=fedora` and `VERSION_ID=45`. The running kernel
package contains the upstream 7.3.4 fix for CVE-2026-138829, and the installed
`hp_bioscfg` module was checked to size an empty authentication token as 20
bytes. Any other Fedora kernel, including a later update, remains blocked until
reviewed.

## Known issues in v1

`v1` changes a BIOS setting through the Linux `hp_bioscfg` driver. That driver has a 16-byte kernel heap overflow on writes made without a password ([CVE-2026-138829](https://www.cve.org/CVERecord?id=CVE-2026-138829); introduced in 6.6, fixed upstream in 6.6.163, 6.12.117, 6.18.63, 7.3.4 and 7.4, and in Ubuntu 7.0.0-45.45).

1. **v1 allows writes on vulnerable kernels.** It refuses only Ubuntu 7.0.0 kernels before `-45`. On any other vulnerable kernel, including other distributions, a profile change corrupts kernel memory.
2. **v1 treats a BIOS Setup password as protection.** The driver still overflows if the password has not been given to it.
3. **v1's README runs the user-writable checkout with `sudo`**, as does `collect-root-diagnostics.sh`. Anything that can edit those files then gets root.

Who is affected: anyone who ran `profile` or `restore` from v1 (command line or window). Reading status is not affected.

## Upgrading

1. Do not change the profile with v1.
2. Get the fixed version, then run `sh install.sh`. It replaces the installed copy; the saved original profile in `/var/lib/battery-control` is kept and `restore` still works.
3. If you wrote a profile on an unfixed kernel, restart the computer. The corruption lives in memory only; a restart clears it.
