# Installation ISO for the Telrise server and proxy

[Deutsch](README.md)

One ISO for an empty computer or VM: Debian 13 without a desktop, Docker and all Telrise images. The installation needs no
internet connection. The same ISO sets up the server or a proxy (edge or site).

**Requirements:** x86-64, at least 2 GB RAM, 40 GB disk recommended (10 GB must be free after installation), BIOS or UEFI,
including Secure Boot. In Hyper-V (generation 2), select the “Microsoft UEFI Certificate Authority” template under
“Security”; Linux does not start with the default one.

**Download:** [latest release on GitHub](https://github.com/Twiederh/telrise/releases/latest), one for each version of Telrise.

## Installing

1. Attach the ISO to the VM or write it to a USB stick (Balena Etcher, Rufus in DD mode, `dd`).
2. Choose “Install server” or “Install proxy” in the boot menu, in German or English.
3. The Debian installer asks for the host name and disk. **The selected disk is erased**; you confirm this
   yourself. For the server it also asks for a fixed IP address; the proxy uses DHCP if available.
4. After the restart, the server loads the images and sets up Telrise, which takes a few minutes.

**Server:** The screen then shows the address of the web interface, the user `admin` and the one-time password. A second server
for redundancy is installed the same way and then paired in the setup wizard.

**Proxy:** Create the command at the main site (Proxy tab or Sites card) and press `k` on the proxy's screen. It shows an address
and a PIN: open that address in a browser and paste the command, or type it on the screen. Pairing needs a connection to GitHub
and to the main site.

If setup fails, the menu on the screen shows the log (`p`) and tries again (`e`).

## Command line locked

A computer installed from the ISO has no login: no SSH, no user, root locked, only a menu on every console, a boot menu that
cannot be edited, and no commands from the hypervisor through the guest agent.

- **VM:** the installer sets up the matching guest tools: QEMU Guest Agent on Proxmox and KVM, `open-vm-tools` on VMware, the
  Hyper-V daemons. Shutdown, IP display and snapshots work with them; guest commands and vSphere guest customization are blocked.
  Debian has no packages for VirtualBox and XenServer. On Proxmox, the agent must be enabled in the VM's options.
- **Maintenance key:** shown on the screen after installation until you confirm it with `n`. Please write it down.
- **Temporary access to the server:** web interface → Services and updates → “Command line”, 30 minutes to 8 hours, for
  administrators only and only from your own network. Telrise shows a user and one-time password for SSH and the screen, also
  valid for `sudo`.
- **Temporary access at the screen** (proxy, or if the web interface does not respond): press `w` and enter the maintenance key.
- **If the web interface no longer starts:** the menu on the screen depends on neither the web server nor Docker. First try `s`
  (restart) or `r` (repair Telrise, data is kept), neither needs a key, then `w`. If the maintenance key is lost as well, the only
  way is to reinstall and restore a backup. Reinstalling erases the disk, so keep backups on a network share.
- When the time is up, and after every restart, access is closed and the user is gone with its files and programs.
- Network settings are changed within such temporary access.

Anyone who can remove the disk or boot the computer from another medium can reach the data. A BIOS password and a locked room
help against that, or the hypervisor's own protection for a VM.

## Debian updates

- The ISO contains the packages of the day it was built, including a newer kernel than the Debian ISO.
- On first start the server fetches the updates released since then, if it can reach the internet. If the new kernel needs a
  restart, it restarts right away and sets up Telrise afterwards.
- In operation, Debian updates are installed daily (`unattended-upgrades`). If a restart is needed, `telrise-neustart` checks at
  night between 2 and 5 a.m. and restarts only when nobody is on a call and no Telrise update is running; otherwise it waits up to
  two hours and tries again the next night.
- Docker does not update itself, because that restarts the phone system; use temporary access: `sudo apt update && sudo apt full-upgrade`.
- Telrise itself is updated in the web interface as usual (“Services and updates” card).

## What is not included

- The image for transcribing voicemails and recordings (whisper, 2.5 GB). The module downloads it when you turn it on.
- Firmware for Wi-Fi, Bluetooth and Nvidia cards: the server needs a network cable. Compilers, kernel headers and speech output
  from the Debian ISO are missing as well (list: `weglassen.txt`); everything can be installed later with `apt` during temporary access.

## Building the ISO

Needs only Docker, also on a Mac with Apple silicon, and about 8 GB of space:

```
installation/iso/bauen.sh            # latest state of main with all images
installation/iso/bauen.sh <SHA>      # a specific state
```

The result is in `installation/iso/build/`, with a SHA-256 checksum. The script uses the current Debian netinst ISO (signature
checked), packages from Debian and Docker (signature checked) and the images from the registry. The boot part remains Debian's,
which is why Secure Boot works. Rebuild it from time to time for current security updates.
