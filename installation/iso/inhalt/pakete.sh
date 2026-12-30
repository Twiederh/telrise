#!/bin/sh
# Im neuen System (chroot): Pakete vom ISO, danach die üblichen Quellen für spätere Aktualisierungen
set -e
export DEBIAN_FRONTEND=noninteractive
cat >/tmp/telrise-iso.list <<L
deb [trusted=yes] file:/mnt/telrise/telrise/pakete ./
deb [trusted=yes] file:/mnt/telrise trixie main non-free-firmware
L
set -- -q -o Dir::Etc::sourcelist=/tmp/telrise-iso.list -o Dir::Etc::sourceparts=/dev/null \
    -o APT::Install-Recommends=false -o APT::Sandbox::User=root
apt-get "$@" update
apt-get "$@" -y --with-new-pkgs upgrade
v=$(systemd-detect-virt -v 2>/dev/null || true)
gast=$(awk -v v="$v" '$1 == v {$1 = ""; print}' /mnt/telrise/telrise/plattform.txt)
echo "Plattform: ${v:-unbekannt}, Werkzeuge:${gast:- keine}"
# shellcheck disable=SC2046,SC2086
apt-get "$@" -y install $(cat /mnt/telrise/telrise/pakete.txt) $gast
rm -f /tmp/telrise-iso.list
apt-get clean

install -d -m 0755 /etc/apt/keyrings
install -m 0644 /mnt/telrise/telrise/docker.asc /etc/apt/keyrings/docker.asc
: >/etc/apt/sources.list
cat >/etc/apt/sources.list.d/debian.sources <<L
Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie trixie-updates
Components: main non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: http://security.debian.org/debian-security
Suites: trixie-security
Components: main non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
L
# wie install.sh, damit ein späterer Lauf dieselbe Datei meint
echo 'deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian trixie stable' \
    >/etc/apt/sources.list.d/docker.list
# Updates von Debian (Sicherheit und Punktversionen) täglich von selbst. Den Neustart nach einem neuen Kernel macht
# telrise-neustart nachts ohne laufendes Gespräch. Docker nur von Hand (startet die Anlage neu)
cat >/etc/apt/apt.conf.d/20auto-upgrades <<L
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
Unattended-Upgrade::Automatic-Reboot "false";
Unattended-Upgrade::Remove-Unused-Kernel-Packages "true";
Unattended-Upgrade::Remove-Unused-Dependencies "true";
// geänderte Einstellungen (telrise-zugang) behalten, statt das Update auszulassen
Dpkg::Options { "--force-confdef"; "--force-confold"; };
L
