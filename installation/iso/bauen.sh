#!/usr/bin/env bash
# Baut das Installations-ISO für Telrise-Server und Proxy: Debian 13 (netinst), Docker CE und die Telrise-Images, so dass
# die Installation ohne Internet auskommt. Braucht nur Docker. Beschreibung: README.md in diesem Ordner.
#
#   installation/iso/bauen.sh            neuester Stand von main mit allen Images
#   installation/iso/bauen.sh <SHA>      ein bestimmter Stand
#
# Ergebnis: installation/iso/build/telrise-<Version>-<SHA7>-amd64.iso und .sha256. Downloads bleiben in build/lager.
set -euo pipefail

if [ "${1:-}" != --im-container ]; then
    hier=$(cd "$(dirname "$0")" && pwd)
    repo=$(cd "$hier/../.." && pwd)
    mkdir -p "$hier/build/lager"
    docker build -q -t telrise-iso-bau - <"$hier/Dockerfile" >/dev/null
    exec docker run --rm -v "$repo:/repo:ro" -v "$hier/build:/build" -e IMAGE_PREFIX -e TELRISE_REPO \
        telrise-iso-bau bash /repo/installation/iso/bauen.sh --im-container "${1:-}"
fi

ISO=/repo/installation/iso
LAGER=/build/lager
ARBEIT=/arbeit                       # im Container, verschwindet mit ihm
PREFIX=${IMAGE_PREFIX:-ghcr.io/twiederh}
GITHUB=${TELRISE_REPO:-Twiederh/telrise}
CD=https://cdimage.debian.org/debian-cd/current/amd64/iso-cd
DOCKER_SCHLUESSEL=9DC858229FC7DD38854AE2D88D81803C0EBFCD88          # wie install.sh
BILDER=(telrise telrise-voicemail telrise-kamailio telrise-rtpengine telrise-push-relay telrise-recorder telrise-konferenz)
BILDER_PROXY=(telrise telrise-kamailio telrise-rtpengine telrise-push-relay)       # Rand- und Standort-Proxy, dazu traefik
read -r -a PAKETE <"$ISO/inhalt/pakete.txt"
mapfile -t -O "${#PAKETE[@]}" PAKETE < <(awk '!/^#/ {for (i = 2; i <= NF; i++) print $i}' "$ISO/inhalt/plattform.txt" | sort -u)
mkdir -p "$ARBEIT/cd/telrise"
sag() { printf '== %s\n' "$*"; }

# --- Version -----------------------------------------------------------------------------------------------------
sha=${2:-}
[ -n "$sha" ] || sha=$(IMAGE_PREFIX=$PREFIX bash /repo/installation/install.sh --sprache de --nur waehle_version)
[[ $sha =~ ^[0-9a-f]{40}$ ]] || { echo "Kein vollständiger Commit-SHA: $sha" >&2; exit 1; }
roh="https://raw.githubusercontent.com/$GITHUB/$sha"
version=$(curl -fsSL "$roh/VERSION" | tr -d ' \n')
sag "Telrise $version (${sha:0:7})"

# --- Ballast des Debian-ISO (weglassen.txt): Liste für xorriso, dazu das Verzeichnis der Firmware ohne diese Pakete ------
ausduennen() {       # <iso>
    local muster d=$ARBEIT/ausduennen p
    mkdir -p "$d/lists/partial" "$d/leer/partial" "$d/firmware"
    muster="^($(grep -v '^#' "$ISO/weglassen.txt" | paste -sd '|'))\$"
    xorriso -osirrox on -indev "$1" -extract /dists/trixie "$ARBEIT/dists" -extract /firmware/Contents-firmware "$d/Contents" \
        -extract /firmware/dep11 "$d/dep11" -extract /md5sum.txt "$ARBEIT/md5.alt" >/dev/null 2>&1 || return 1
    chmod -R u+w "$ARBEIT/dists" "$d" "$ARBEIT/md5.alt"
    xorriso -indev "$1" -find / -name '*.deb' 2>/dev/null | tr -d "'" | sort >"$d/alle" || return 1
    awk -F/ -v m="$muster" '{p = $NF; sub(/_.*/, "", p); if (p ~ m) print}' "$d/alle" >"$ARBEIT/weg"
    [ -s "$ARBEIT/weg" ] || return 1
    comm -23 "$d/alle" "$ARBEIT/weg" | sed 's|.*/||' | sort -u >"$ARBEIT/vorhanden"
    sed 's|.*/||' "$ARBEIT/weg" | sort -u >"$d/namen"
    grep -v -F -f "$d/namen" "$d/Contents" >"$d/firmware/Contents-firmware" || return 1
    for p in $(sed 's/_.*//' "$d/namen" | sort -u); do
        for f in "$d/dep11/$p.component" "$d/dep11/$p.patterns"; do
            [ ! -e "$f" ] || printf '/firmware/dep11/%s\n' "$(basename "$f")" >>"$ARBEIT/weg"
        done
    done
    # Ist alles noch da, was der Debian-Installer je nach Rechner nachinstalliert?
    : >"$d/status"
    find "$ARBEIT/dists" -path '*binary-amd64/Packages.gz' -not -path '*debian-installer*' -exec zcat {} + \
        | awk -v RS= -v ORS='\n\n' -v m="$muster" '{split($0, z, "\n"); p = z[1]; sub(/^Package: /, "", p); if (p !~ m) print}' \
        >"$d/Packages"
    echo "deb [trusted=yes] file:$d ./" >"$d/sources.list"
    local o=(-q -o APT::Architecture=amd64 -o APT::Architectures::=amd64 -o APT::Install-Recommends=false
             -o APT::Sandbox::User=root -o Dir::State::status="$d/status" -o Dir::State::lists="$d/lists"
             -o Dir::Etc::sourcelist="$d/sources.list" -o Dir::Etc::sourceparts=/dev/null -o Dir::Cache::pkgcache=
             -o Dir::Cache::srcpkgcache= -o Dir::Cache::archives="$d/leer")
    apt-get "${o[@]}" update >/dev/null 2>&1 || return 1
    grund=$(awk '/^Package: / {p = $2} /^Priority: (required|important)$/ {print p}' "$d/Packages" | sort -u)
    for p in grub-pc "grub-efi-amd64 grub-efi-amd64-signed shim-signed efibootmgr mokutil"; do
        # shellcheck disable=SC2086
        apt-get "${o[@]}" -s install $grund linux-image-amd64 initramfs-tools busybox console-setup keyboard-configuration \
            locales lvm2 mdadm cryptsetup cryptsetup-initramfs btrfs-progs xfsprogs jfsutils dosfstools e2fsprogs \
            multipath-tools open-iscsi thin-provisioning-tools os-prober eject laptop-detect installation-report \
            pciutils usbutils intel-microcode amd64-microcode firmware-realtek firmware-bnx2 firmware-bnx2x $p >/dev/null \
            || { echo "weglassen.txt entfernt zu viel" >&2; return 1; }
    done
    sag "Vom Debian-ISO weggelassen: $(wc -l <"$d/namen") Pakete"
}

# --- Debian-ISO, geprüft gegen die signierte Prüfsumme ------------------------------------------------------------
debian_holen() {
    local d=$ARBEIT/debian name
    mkdir -p "$d"
    curl -fsSL "$CD/SHA256SUMS" -o "$d/SHA256SUMS" || return 1
    curl -fsSL "$CD/SHA256SUMS.sign" -o "$d/SHA256SUMS.sign" || return 1
    gpgv -q --keyring /usr/share/keyrings/debian-role-keys.gpg "$d/SHA256SUMS.sign" "$d/SHA256SUMS" || return 1
    name=$(awk '$2 ~ /^debian-[0-9.]+-amd64-netinst\.iso$/ {print $2}' "$d/SHA256SUMS")
    [ -n "$name" ] || return 1
    grep " $name\$" "$d/SHA256SUMS" >"$d/summe"
    if ! (cd "$LAGER" && sha256sum -c --status "$d/summe" 2>/dev/null); then
        curl -fsSL "$CD/$name" -o "$LAGER/$name" || return 1
        (cd "$LAGER" && sha256sum -c --status "$d/summe") || return 1
    fi
    sag "Debian: $name, Signatur und Prüfsumme in Ordnung"
    ausduennen "$LAGER/$name" || return 1
    printf '%s' "$name" >"$ARBEIT/debian.name"
}

# --- Pakete: alles, was über das Grundsystem hinausgeht, samt Abhängigkeiten als kleines Repository ---------------
wait_debian() { until [ -f "$ARBEIT/debian.name" ]; do [ ! -f "$ARBEIT/debian.fehler" ] || return 1; sleep 1; done; }

pakete_holen() {
    local a=$ARBEIT/apt ziel=$ARBEIT/cd/telrise/pakete fpr
    mkdir -p "$a"/{lists/partial,leer/partial} "$ziel" "$LAGER/deb/partial"
    : >"$a/status"
    curl -fsSL https://download.docker.com/linux/debian/gpg -o "$a/docker.asc"
    fpr=$(gpg --show-keys --with-colons "$a/docker.asc" 2>/dev/null | awk -F: '/^fpr:/ && !f {f = $10} END {print f}')
    [ "$fpr" = "$DOCKER_SCHLUESSEL" ] || { echo "Schlüssel von Docker unerwartet: $fpr" >&2; return 1; }
    install -m 0644 "$a/docker.asc" "$ARBEIT/cd/telrise/docker.asc"
    local s=/usr/share/keyrings/debian-archive-keyring.gpg
    cat >"$a/sources.list" <<L
deb [signed-by=$s] http://deb.debian.org/debian trixie main non-free-firmware
deb [signed-by=$s] http://deb.debian.org/debian trixie-updates main non-free-firmware
deb [signed-by=$s] http://security.debian.org/debian-security trixie-security main non-free-firmware
deb [signed-by=$a/docker.asc] https://download.docker.com/linux/debian trixie stable
L
    # Leerer Paketstand: so kommt auch mit, was das Debian-ISO in älterer Fassung hat
    local o=(-q -o APT::Architecture=amd64 -o APT::Architectures::=amd64 -o APT::Install-Recommends=false
             -o APT::Sandbox::User=root -o Dir::State::status="$a/status" -o Dir::State::lists="$a/lists"
             -o Dir::Etc::sourcelist="$a/sources.list" -o Dir::Etc::sourceparts=/dev/null
             -o Dir::Cache::pkgcache= -o Dir::Cache::srcpkgcache=)
    apt-get "${o[@]}" update >/dev/null
    apt-get "${o[@]}" -o Dir::Cache::archives="$LAGER/deb" --download-only -y install "${PAKETE[@]}" >/dev/null
    wait_debian
    # nur die Dateien dieses Laufs, und nur, was nicht ebenso auf dem Debian-ISO liegt (pakete.sh nimmt beide Quellen)
    apt-get "${o[@]}" -o Dir::Cache::archives="$a/leer" --print-uris -y install "${PAKETE[@]}" \
        | sed -n "s/^'[^']*' \([^ ]*\) .*/\1/p" >"$a/dateien"
    while read -r f; do
        grep -qxF "$(sed 's/_[0-9]*%3a/_/' <<<"$f")" "$ARBEIT/vorhanden" || cp "$LAGER/deb/$f" "$ziel/"
    done <"$a/dateien"
    # Updates für das Grundsystem (Kernel, GRUB, libc …): was neuer ist als auf dem Debian-ISO, das wird mit eingespielt
    find "$ARBEIT/dists" -path '*binary-amd64/Packages.gz' -not -path '*debian-installer*' -exec zcat {} + | awk '
        /^Package: / {p = $2} /^Priority: (required|important)$/ {print p}
        /^$/ {p = ""}' >"$a/grund"
    : >"$a/uris"
    for g in "grub-pc" "grub-efi-amd64 grub-efi-amd64-signed shim-signed"; do       # schließen sich gegenseitig aus
        # shellcheck disable=SC2046,SC2086
        apt-get "${o[@]}" -o Dir::Cache::archives="$a/leer" --print-uris -y install $(sort -u "$a/grund") \
            linux-image-amd64 intel-microcode amd64-microcode $g >>"$a/uris"
    done
    sed -n "s/^'\([^']*\)' \([^ ]*\) .*/\2 \1/p" "$a/uris" | sort -u >"$a/uris.liste"
    local neuer=0 url
    while read -r f url; do
        # Epoche steht im Dateinamen von apt als %3a, auf dem ISO fehlt sie
        grep -qxF "$(sed 's/_[0-9]*%3a/_/' <<<"$f")" "$ARBEIT/vorhanden" && continue
        [ ! -f "$ziel/$f" ] || continue
        neuer=$((neuer + 1))
        printf '%s\n' "${f%%_*}" >>"$a/neuer"
    done <"$a/uris.liste"
    if [ "$neuer" -gt 0 ]; then
        mkdir -p "$a/neu"
        # shellcheck disable=SC2046
        (cd "$a/neu" && apt-get "${o[@]}" download $(sort -u "$a/neuer") >/dev/null)
        cp "$a/neu"/*.deb "$ziel/"
    fi
    sag "Updates für das Grundsystem: $neuer $([ "$neuer" = 0 ] || sort -u "$a/neuer" | tr '\n' ' ')"
    (cd "$ziel" && apt-ftparchive packages . >Packages && apt-ftparchive release . >"$a/Release" && mv "$a/Release" Release)
    sag "Pakete: $(find "$ziel" -name '*.deb' | wc -l), $(du -sm "$ziel" | cut -f1) MB"
}

# --- Images: Originalblobs aus der Registry, gemeinsame Schichten nur einmal --------------------------------------
bild_holen() {       # <referenz>
    local dir
    dir=$LAGER/bilder/$(printf '%s' "$1" | tr '/:' '__')
    [ -f "$dir/.fertig" ] && return 0
    mkdir -p "$LAGER/bilder"
    skopeo copy -q --retry-times 3 --override-os linux --override-arch amd64 "docker://$1" "oci:$dir"
    touch "$dir/.fertig"
}

(debian_holen || { touch "$ARBEIT/debian.fehler"; exit 1; }) & p1=$!
pakete_holen & p2=$!
curl -fsSL "$roh/installation/docker-compose.yml" -o "$ARBEIT/docker-compose.yml"
curl -fsSL "$roh/installation/traefik/traefik.yml" -o "$ARBEIT/traefik.yml"
traefik=$(sed -n 's/.*TRAEFIK_IMAGE:-\([^}]*\)}.*/\1/p' "$ARBEIT/docker-compose.yml" | head -n 1)
[ -n "$traefik" ]
refs=() proxy=() pids=()
for b in "${BILDER[@]}"; do refs+=("$PREFIX/$b:$sha"); done
for b in "${BILDER_PROXY[@]}"; do proxy+=("$PREFIX/$b:$sha"); done
refs+=("docker.io/library/$traefik")
proxy+=("docker.io/library/$traefik")
for r in "${refs[@]}"; do bild_holen "$r" & pids+=($!); done
wait "$p1"
wait "$p2"
for p in "${pids[@]}"; do wait "$p"; done

python3 -I "$ISO/bilder.py" "$LAGER/bilder" "$ARBEIT/cd/telrise/bilder" "${refs[*]}" "${proxy[*]}"
sag "Images: $(du -sm "$ARBEIT/cd/telrise/bilder" | cut -f1) MB"

# --- Inhalt des ISO ----------------------------------------------------------------------------------------------
t=$ARBEIT/cd/telrise
mkdir -p "$t/quelle/$sha" "$ARBEIT/cd/boot/grub" "$ARBEIT/cd/isolinux"
cp "$ARBEIT/docker-compose.yml" "$ARBEIT/traefik.yml" "$t/quelle/$sha/"
printf '[{"sha": "%s"}]\n' "$sha" >"$t/quelle/versionen.json"
cp /repo/installation/install.sh "$t/install.sh"          # kann TELRISE_BILDER_LOKAL, auch wenn <sha> älter ist
cp "$ISO"/inhalt/{preseed.cfg,nachinstallation.sh,pakete.sh,pakete.txt,plattform.txt} "$t/"
cp -r "$ISO/system" "$t/system"
cp /repo/installation/zugang/telrise-zugang "$t/system/"
printf '%s %s\n' "$version" "$sha" >"$t/version"
sed "s/@VERSION@/$version (${sha:0:7})/" "$ISO/inhalt/grub.cfg" >"$ARBEIT/cd/boot/grub/grub.cfg"
sed "s/@VERSION@/$version (${sha:0:7})/" "$ISO/inhalt/isolinux.cfg" >"$ARBEIT/cd/isolinux/isolinux.cfg"

basis=$LAGER/$(cat "$ARBEIT/debian.name")
mkdir -p "$ARBEIT/cd/firmware"
cp "$ARBEIT/ausduennen/firmware/Contents-firmware" "$ARBEIT/cd/firmware/"
# Prüfsummen des Mediums: geänderte und entfernte Dateien heraus, eigene dazu
{ sed 's|^|.|' "$ARBEIT/weg"; (cd "$ARBEIT/cd" && find . -type f); } >"$ARBEIT/md5.weg"
awk 'NR == FNR {weg[$0] = 1; next} !($2 in weg) && $2 !~ /^\.\/install\.amd\/(gtk|xen)\//' \
    "$ARBEIT/md5.weg" "$ARBEIT/md5.alt" >"$ARBEIT/md5.neu"
(cd "$ARBEIT/cd" && find . -type f -print0 | xargs -0 md5sum) >>"$ARBEIT/md5.neu"
mv "$ARBEIT/md5.neu" "$ARBEIT/cd/md5sum.txt"

name=telrise-$version-${sha:0:7}-amd64.iso
# Startsektoren (BIOS, UEFI, Secure Boot, USB-Stick) unverändert aus dem Debian-ISO; ohne grafischen Installer und Xen
rm -f /build/neu.iso
mapfile -t weg <"$ARBEIT/weg"
xorriso -indev "$basis" -outdev /build/neu.iso -volid TELRISE -boot_image any replay \
    -rm_r /install.amd/gtk /install.amd/xen "${weg[@]}" -- -map "$ARBEIT/cd" / >"$ARBEIT/xorriso.log" 2>&1 \
    || { tail -n 20 "$ARBEIT/xorriso.log" >&2; exit 1; }
mv /build/neu.iso "/build/$name"
(cd /build && sha256sum "$name" >"$name.sha256")
sag "Fertig: installation/iso/build/$name, $(du -m "/build/$name" | cut -f1) MB"
