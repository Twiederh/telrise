#!/bin/sh
# Letzter Schritt des Debian-Installers (busybox): Pakete, Images und Erststart vom ISO in das neue System (/target)
set -e
rolle=server sprache=en
for w in $(cat /proc/cmdline); do
    case "$w" in
        telrise=proxy) rolle=proxy ;;
        telrise.sprache=de) sprache=de ;;
    esac
done
q=/cdrom/telrise
z=/target/var/lib/telrise-iso

mkdir -p /target/mnt/telrise "$z/bilder/blobs/sha256"
mount -o bind /cdrom /target/mnt/telrise
in-target sh /mnt/telrise/telrise/pakete.sh
umount /target/mnt/telrise
rmdir /target/mnt/telrise

while read -r b; do cp "$q/bilder/$b" "$z/bilder/$b"; done <"$q/bilder/blobs-$rolle.txt"
cp "$q/bilder/oci-layout" "$z/bilder/"
cp "$q/bilder/index-$rolle.json" "$z/bilder/index.json"
cp -r "$q/quelle" "$q/install.sh" "$q/version" "$z/"
printf 'ROLLE=%s\nSPRACHE=%s\n' "$rolle" "$sprache" >"$z/rolle"

for f in telrise-erststart telrise-neustart telrise-zugang telrise-koppeln; do
    cp "$q/system/$f" "/target/usr/local/sbin/$f"
    chmod 0755 "/target/usr/local/sbin/$f"
done
cp "$q"/system/*.service "$q"/system/*.timer /target/etc/systemd/system/
in-target systemctl enable telrise-erststart.service telrise-neustart.timer

# Kommandozeile sperren: Menü statt Anmeldung, kein SSH. Scheitert das, scheitert die Installation.
mkdir -p /target/var/lib/telrise-zugang
chmod 0700 /target/var/lib/telrise-zugang
touch /target/var/lib/telrise-zugang/iso
in-target usermod -p '!' root
in-target /usr/local/sbin/telrise-zugang sperren "$sprache" >/dev/null
test -e /target/var/lib/telrise-zugang/gesperrt
test -e /target/etc/grub.d/01_telrise

# Ohne shim startet das System mit Secure Boot nicht
if [ -d /sys/firmware/efi ]; then test -e /target/boot/efi/EFI/debian/shimx64.efi; fi
