#!/usr/bin/env bash
# Baut das Installations-ISO und legt es auf GitHub als Release iso-<Version> ab (kein Vorabrelease, deshalb zeigt
# https://github.com/Twiederh/telrise/releases/latest immer auf das neueste ISO). Nach jeder neuen VERSION ausführen,
# sobald GitHub die Images dieses Stands gebaut hat und die Release Notes in website/werkzeug/versionen.json stehen.
#
#   installation/iso/veroeffentlichen.sh          bauen und veröffentlichen
#   installation/iso/veroeffentlichen.sh --neu    ISO derselben Version ersetzen (z. B. für Updates von Debian)
#   NUR_BAUEN=1 …                                 bauen, prüfen, nichts hochladen
#   FERTIG=<Datei> …                              dieses ISO hochladen, nicht neu bauen (z. B. das in einer VM geprüfte)
set -euo pipefail
cd "$(dirname "$0")/../.."
fehler() { echo "FEHLER: $*" >&2; exit 1; }
[ -z "$(git status --porcelain -- installation VERSION)" ] || fehler "erst committen"
git fetch -q origin main
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || fehler "HEAD ist nicht origin/main (erst pushen bzw. pull)"
version=$(tr -d ' \n' <VERSION) marke=iso-$(tr -d ' \n' <VERSION)
da=0
if gh release view "$marke" >/dev/null 2>&1; then da=1; fi
[ "$da" = 0 ] || [ "${1:-}" = --neu ] || [ "${NUR_BAUEN:-}" = 1 ] || fehler "$marke gibt es schon (--neu ersetzt das ISO)"

if [ -n "${FERTIG:-}" ]; then
    iso=$FERTIG
else
    protokoll=$(mktemp)
    installation/iso/bauen.sh | tee "$protokoll"
    iso=$(sed -n 's/^== Fertig: \(.*\.iso\),.*/\1/p' "$protokoll")
fi
[ -s "$iso" ] || fehler "kein ISO entstanden"
(cd "$(dirname "$iso")" && shasum -a 256 -c "$(basename "$iso").sha256" >/dev/null) || fehler "Prüfsumme passt nicht zu $iso"
case "$(basename "$iso")" in
    "telrise-$version-"*) ;;
    *) fehler "Das ISO ist nicht Version $version: Die Images dazu sind wohl noch nicht fertig (gh run list)" ;;
esac
[ "$(wc -c <"$iso")" -lt 2147483648 ] || fehler "Das ISO ist größer als 2 GiB, das nimmt GitHub nicht an"
[ "${NUR_BAUEN:-}" != 1 ] || { echo "Gebaut, nichts hochgeladen: $iso"; exit 0; }

text=$(mktemp)
python3 - "$version" "$(basename "$iso")" "$(cut -d' ' -f1 "$iso.sha256")" >"$text" <<'PY'
import json, sys
version, datei, summe = sys.argv[1:]
v = next((v for v in json.load(open("website/werkzeug/versionen.json"))["versionen"] if v["version"] == version), None)
if not v:
    sys.exit(f"Version {version} fehlt in website/werkzeug/versionen.json")
r = "https://github.com/Twiederh/telrise/blob/main/installation/iso/"
print(f"""{v['kurz']['de']}

**Installations-ISO für Server und Proxy:** Debian 13, Docker und alle Dienste von Telrise für einen leeren Rechner oder eine VM (x86-64, BIOS oder UEFI). Die Installation des Servers braucht kein Internet. **Die gewählte Festplatte wird gelöscht.** [Anleitung]({r}README.md) · [Alle Änderungen](https://telrise.de/versionen/)

Eine vorhandene Anlage braucht das ISO nicht, sie aktualisiert sich über die Karte „Dienste und Updates“.

---

{v['kurz']['en']}

**Installation ISO for server and proxy:** Debian 13, Docker and all Telrise services for an empty computer or VM (x86-64, BIOS or UEFI). Installing the server needs no internet connection. **The selected disk is erased.** [Guide]({r}README.en.md) · [All changes](https://telrise.de/en/release-notes/)

An existing phone system does not need the ISO; it updates through the “Services and updates” card.

`{datei}` · SHA-256 `{summe}`""")
PY
if [ "$da" = 1 ]; then
    # erst das neue hochladen, dann die alten Dateien entfernen, damit immer ein ISO da ist
    alt=$(gh release view "$marke" --json assets --jq '.assets[].name')
    gh release upload "$marke" "$iso" "$iso.sha256" --clobber
    gh release edit "$marke" --notes-file "$text"
    for n in $alt; do
        case "$n" in "$(basename "$iso")" | "$(basename "$iso").sha256") ;; *) gh release delete-asset "$marke" "$n" --yes ;; esac
    done
else
    gh release create "$marke" "$iso" "$iso.sha256" --target "$(git rev-parse HEAD)" --latest \
        --title "Telrise $version – Installations-ISO" --notes-file "$text"
fi
gh release view "$marke" --json url --jq .url
