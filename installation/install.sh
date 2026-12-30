#!/usr/bin/env bash
# Installation der Telefonanlage ohne CME (Asterisk hinter Kamailio, verwaltet in telrise) auf Debian 12/13 oder
# Ubuntu 22.04/24.04:
#
#   curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/installation/install.sh | sudo bash
#
# Ablauf (Entwurf docs/superpowers/specs/2026-12-16-installation-design.md, §4.1):
#   1. System und Ports prüfen   2. Docker aus dem offiziellen Repository   3. Version wählen (neuester Commit auf
#   main mit allen Images)   4. <TELRISE_ZIEL>/docker-compose.yml, .env, version   5. Einmal-Passwort im Volume config
#   6. pull, up -d, warten auf /healthz, Adresse und Einmal-Passwort ausgeben.
# Ein zweiter Lauf repariert: vorhandene Werte in .env (Geheimnisse, IMAGE_TAG, NETZ …) bleiben, fehlende kommen
# dazu, die Compose-Datei wird nur geholt, wenn sie fehlt, ein vorhandenes Passwort bleibt. Updates macht der Agent.
#
# Zweiter Server der Redundanz (Befehl aus dem Tab „Redundanz“ des Hauptservers): installiert wie oben und koppelt danach
# ohne Anmeldung; auf einem schon installierten Server nur Reparaturlauf und Kopplung. Ersetzt dessen Einstellungen.
#
#   curl -fsSL …/installation/install.sh | sudo bash -s -- --hauptserver <IP:Port> --code <Kopplungscode>
#
# Standort-Proxy (zweiter Standort, Entwurf docs/superpowers/specs/2026-12-16-standort-proxy-design.md, §6.1):
#
#   curl -fsSL …/installation/install.sh | sudo bash -s -- --standort <Code> --zentrale https://<SIP_GW_NAME>
#
#   Ziel /opt/telrise-standort, Projekt telrise-standort (ältere Installationen cme-standort), Stack installation/docker-compose.standort.yml (wg, kamailio,
#   rtpengine im Host-Netz). Prüft System, Docker und die Ports TCP/UDP 5060 und UDP 40000-40199, erzeugt den
#   WireGuard-Schlüssel (wg/private.key), tauscht den Einmalcode bei der Zentrale (POST /client/v1/standort/koppeln)
#   gegen Tunneladresse und Token (wg/standort.json, 0600) und nimmt die Version der Zentrale. Ohne Code (zweiter
#   Lauf, Reparatur) gilt die vorhandene Kopplung und die Version aus dem letzten Abruf (wg/notruf.json).
#   Code, Token und Kennwörter erscheinen nie in der Ausgabe, im Protokoll oder in einer Befehlszeile (curl liest
#   den Körper von stdin).
#
# Standort-Proxy, die Zentrale verbindet sich (Entwurf …/2026-12-18-standort-zentrale-verbindet-design.md):
#
#   curl -fsSL …/installation/install.sh | sudo bash -s -- --standort <Code> --zentrale-verbindet <ZentralePub>@<WG_IP>
#
#   Für Netze, in denen der Standort die Zentrale nicht erreicht, die Zentrale aber den Standort (UDP 51820). Aus dem
#   Code entsteht ein vorläufiger WireGuard-Schlüssel (wg/vorlaeufig.key, sha256("telrise-standort-vorlaeufig\0" + Code),
#   den die Zentrale ebenso ableitet); nur der Dienst wg startet (Version: neuester Stand auf main mit telrise-kamailio,
#   denn die Version der Zentrale kommt erst mit der Kopplung), Peer der Zentrale ohne Endpoint, ListenPort 51820.
#   Nach dem Handshake koppelt das Skript durch den Tunnel (http://<WG_NETZ>.1:8091) mit einem eigenen Schlüssel,
#   löscht vorlaeufig.key (wg wechselt binnen 10 s auf private.key) und startet den Stack in der Version der Zentrale.
#   Die Zentrale außerhalb des Tunnels wird nie angesprochen; GitHub und die Registry schon.
#
# Proxy für unterwegs (--rand <Code> --zentrale-verbindet …, Ziel /opt/telrise-rand): Läuft auf dem Server noch ein alter
# Proxy (telrise-standort-* oder telrise-rand-* aus einem Portainer-Stack), fragt das Skript am Terminal und entfernt ihn nach
# einem Ja samt Volumes, /opt/telrise-standort und Tunnel. Sonst bricht es ab, der Code bleibt gültig.
#
# Umgebung (vor allem für Tests):
#   TELRISE_ZIEL            Installationsordner (/opt/telrise)
#   TELRISE_QUELLE          Verzeichnis oder URL statt GitHub: <TELRISE_QUELLE>/versionen.json (Antwort der GitHub-API
#                       /commits) und <TELRISE_QUELLE>/<sha>/docker-compose.yml und traefik.yml – wie im Agent (agent.py)
#   IMAGE_PREFIX        Registry und Namensraum der Images (ghcr.io/twiederh). Ob ein Image existiert, fragt das
#                       Skript immer bei dieser Registry (HEAD auf das Manifest), auch mit TELRISE_QUELLE; ghcr.io anonym
#                       mit Token, andere ohne Anmeldung. AGENT_REGISTRY_HTTP=1: http statt https (lokale Registry).
#   TELRISE_PRUEFUNG_ARCH=0 Prüfung auf x86-64 abschalten (Test auf arm64)
#   TRAEFIK_IMAGE       anderes Traefik-Image (Test: Spiegel in der lokalen Registry); landet in .env
#   TELRISE_OS_RELEASE      Pfad statt /etc/os-release;  TELRISE_MEMINFO  Pfad statt /proc/meminfo
#   TELRISE_LOG             Protokoll (/var/log/telrise-install.log)
#   TELRISE_GESUND_WARTEN   Sekunden bis telrise /healthz beantworten muss (300)
#   Nur --standort:
#   TELRISE_CA_DATEI        eigener Vertrauensanker (Installationstest): curl --cacert und wg/ca.pem → CA_DATEI in .env
#   TELRISE_KOPPELN_WARTEN  Sekunden, die die Kopplung bei 503 (Tunnel der Zentrale startet) wiederholt (300)
#   TELRISE_KOPPELN_PAUSE   Pause zwischen den Versuchen (10)
#   TELRISE_STANDORT_WARTEN Sekunden bis Ping durch den Tunnel und erster Abruf gehen (120); TELRISE_STANDORT_PAUSE (5)
#   TELRISE_HANDSHAKE_WARTEN Sekunden bis zum Handshake der Zentrale mit dem vorläufigen Schlüssel (120);
#                       TELRISE_HANDSHAKE_PAUSE (2)
#   TELRISE_BILDER_LOKAL=1  Images liegen schon in Docker, nichts laden (Installation vom ISO, installation/iso/)
#   Nur --rand: TELRISE_ALT_ZIEL (/opt/telrise-standort), TELRISE_ANTWORT_VON (/dev/tty)
#
# Sprache der Meldungen: --sprache de|en (auch --lang) oder TELRISE_SPRACHE, sonst nach der Sprache des Systems (LANG usw.):
# deutsch bei de_…, sonst englisch. Jede Meldung steht als Paar da: meldung "deutsch" "english".
#
# Einzelne Schritte für Tests: bash install.sh --nur <funktion> [argumente]
set -euo pipefail

# Übergang von cme-web (bis 1.0): alte Variablen CME_* gelten weiter, wenn die neue TELRISE_* fehlt
for _v in ZIEL QUELLE LOG PRUEFUNG_ARCH OS_RELEASE CA_DATEI HANDSHAKE_WARTEN HANDSHAKE_PAUSE STANDORT_WARTEN \
          STANDORT_PAUSE KOPPELN_WARTEN KOPPELN_PAUSE ALT_ZIEL ANTWORT_VON WG_DA; do
    eval "[ -n \"\${TELRISE_$_v+x}\" ] || [ -z \"\${CME_$_v+x}\" ] || TELRISE_$_v=\"\$CME_$_v\""
done

# --sprache herausnehmen, der Rest der Argumente bleibt, wie er ist
SPRACHE=${TELRISE_SPRACHE:-}
_rest=()
while [ $# -gt 0 ]; do
    case "$1" in
        --sprache | --lang) SPRACHE=${2:-}; shift; [ $# = 0 ] || shift ;;
        --sprache=* | --lang=*) SPRACHE=${1#*=}; shift ;;
        *) _rest+=("$1"); shift ;;
    esac
done
set -- ${_rest[@]+"${_rest[@]}"}
case "${SPRACHE:-${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}}" in
    de | de[_.@-]* | DE) SPRACHE=de ;;
    *) SPRACHE=en ;;
esac

# Zweiter Server der Redundanz: --hauptserver und --code herausnehmen, sonst eine normale Installation
HAUPTSERVER="" KOPPEL_CODE=""
_rest=()
for _arg in "$@"; do [ "$_arg" != --hauptserver ] || HAUPTSERVER=-; done
if [ -n "$HAUPTSERVER" ]; then
    HAUPTSERVER=""
    while [ $# -gt 0 ]; do
        case "$1" in
            --hauptserver) HAUPTSERVER=${2:-}; shift; [ $# = 0 ] || shift ;;
            --code) KOPPEL_CODE=${2:-}; shift; [ $# = 0 ] || shift ;;
            *) _rest+=("$1"); shift ;;
        esac
    done
    set -- ${_rest[@]+"${_rest[@]}"}
    if { [ $# != 0 ] && [ "$1" != --nur ]; } || [ -z "$HAUPTSERVER" ] || [ -z "$KOPPEL_CODE" ]; then
        if [ "$SPRACHE" = en ]; then echo "ERROR: Usage: install.sh --hauptserver <address of the main server> --code <pairing code>" >&2
        else echo "FEHLER: Aufruf: install.sh --hauptserver <Adresse des Hauptservers> --code <Kopplungscode>" >&2; fi
        exit 1
    fi
fi

STANDORT_MODUS=0
RAND_MODUS=0                  # Rand-Proxy (R1): wie ein Standort mit „Zentrale verbindet“, eigener Stack telrise-rand
for _arg in "$@"; do
    if [ "$_arg" = --standort ]; then STANDORT_MODUS=1; fi
    if [ "$_arg" = --rand ]; then STANDORT_MODUS=1; RAND_MODUS=1; fi
done
if [ "$RAND_MODUS" = 1 ]; then
    [ -n "${TELRISE_ZIEL:-}" ] || { [ -d /opt/cme-rand ] && [ ! -d /opt/telrise-rand ] && TELRISE_ZIEL=/opt/cme-rand; } || true   # Installation aus cme-web
    TELRISE_ZIEL=${TELRISE_ZIEL:-/opt/telrise-rand}
    TELRISE_LOG=${TELRISE_LOG:-/var/log/telrise-rand-install.log}
elif [ "$STANDORT_MODUS" = 1 ]; then
    [ -n "${TELRISE_ZIEL:-}" ] || { [ -d /opt/cme-standort ] && [ ! -d /opt/telrise-standort ] && TELRISE_ZIEL=/opt/cme-standort; } || true
    TELRISE_ZIEL=${TELRISE_ZIEL:-/opt/telrise-standort}
    TELRISE_LOG=${TELRISE_LOG:-/var/log/telrise-standort-install.log}
fi
[ -n "${TELRISE_ZIEL:-}" ] || { [ -d /opt/cme-anlage ] && [ ! -d /opt/telrise ] && TELRISE_ZIEL=/opt/cme-anlage; } || true
TELRISE_ZIEL=${TELRISE_ZIEL:-/opt/telrise}
TELRISE_QUELLE=${TELRISE_QUELLE:-}
TELRISE_PRUEFUNG_ARCH=${TELRISE_PRUEFUNG_ARCH:-1}
TELRISE_OS_RELEASE=${TELRISE_OS_RELEASE:-/etc/os-release}
TELRISE_MEMINFO=${TELRISE_MEMINFO:-/proc/meminfo}
TELRISE_LOG=${TELRISE_LOG:-/var/log/telrise-install.log}

# Compose-Projekt: neue Installationen telrise, telrise-rand, telrise-standort. Installationen von vor der Umbenennung
# behalten cme, cme-rand, cme-standort (sonst verwaisten ihre Volumes). Festgehalten in .env als TELRISE_PROJEKT.
PROJEKT_NEU=telrise PROJEKT_ALT=cme
if [ "$RAND_MODUS" = 1 ]; then PROJEKT_NEU=telrise-rand PROJEKT_ALT=cme-rand
elif [ "$STANDORT_MODUS" = 1 ]; then PROJEKT_NEU=telrise-standort PROJEKT_ALT=cme-standort; fi
PROJEKT=$(sed -n "s/^[[:space:]]*\(export[[:space:]]*\)\{0,1\}TELRISE_PROJEKT[[:space:]]*=[[:space:]]*['\"]\{0,1\}\([a-z0-9_-]*\).*/\2/p" \
    "$TELRISE_ZIEL/.env" 2>/dev/null | tail -n 1 || true)
if [ -z "$PROJEKT" ]; then
    if [ -f "$TELRISE_ZIEL/.env" ]; then
        PROJEKT=$PROJEKT_ALT                                  # Installation ohne TELRISE_PROJEKT: von vor der Umbenennung
    elif command -v docker >/dev/null 2>&1 &&
        { [ -n "$(docker ps -aq --filter "label=com.docker.compose.project=$PROJEKT_ALT" 2>/dev/null)" ] ||
          [ -n "$(docker volume ls -q --filter "label=com.docker.compose.project=$PROJEKT_ALT" 2>/dev/null)" ]; }; then
        PROJEKT=$PROJEKT_ALT                                  # .env fehlt, aber Container oder Volumes der alten Anlage
    else
        PROJEKT=$PROJEKT_NEU
    fi
fi
STANDARD_PREFIX=ghcr.io/twiederh
GITHUB_REPO=${TELRISE_REPO:-Twiederh/telrise}   # eigene Kopie: TELRISE_REPO=<konto>/<repo>
BILDER=(telrise telrise-voicemail telrise-kamailio telrise-rtpengine telrise-push-relay telrise-recorder)   # wie BILDER in agent.py
HOECHSTENS_COMMITS=20
ALPHABET=ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789
RAM_MIN_KB=1800000            # „2 GB“: Server mit 2 GB melden etwas weniger als 2 GiB
PLATZ_MIN_KB=10000000         # 10 GB unter /opt
GESUND_WARTEN=${TELRISE_GESUND_WARTEN:-300}   # s bis telrise /healthz beantwortet
DOCKER_SCHLUESSEL=9DC858229FC7DD38854AE2D88D81803C0EBFCD88   # Fingerabdruck des Docker-Repository-Schlüssels
UA=telrise-install
# Ports der Anlage (Entwurf §4.1 und installation/docker-compose.yml); dazu TCP WEB_PORT (8080)
# 8091: 127.0.0.1:8091 von web (telrise für Standort-Proxys durch den Tunnel), auch ohne Standorte veröffentlicht
PORTS_TCP=(80 443 5060 5061 5062 5080 8091 8092)   # 5080: Leitungen nach draußen (Kamailio)
WEB_PORT_PRUEFEN=8080
PORTS_UDP=(5060 5062 5064 5066 5067 5068 5074 5080)   # 5067: SIP über UDP von außen (Kamailio mit Zertifikat)
PORTS_UDP_BEREICH=(40000 40399)
# Prozesse der Anlage, die beim zweiten Lauf schon auf ihren Ports sitzen dürfen
EIGENE_PROZESSE=(docker-proxy kamailio rtpengine python3 python)
# Standort-Proxy: Kamailio und rtpengine im Host-Netz (installation/docker-compose.standort.yml, RTP_PORTS)
STANDORT_PORTS_TCP=(5060)
STANDORT_PORTS_UDP=(5060)
STANDORT_PORTS_UDP_BEREICH=(40000 40199)
# Rand-Proxy: Traefik (80/443), Kamailio (5060 UDP/TCP, 5061 TLS), WireGuard (51820), rtpengine (installation/docker-compose.rand.yml)
RAND_PORTS_TCP=(80 443 5060 5061 5269)
RAND_PORTS_UDP=(5060)                     # dazu 51820, solange kein eigenes telrise-wg darauf sitzt
RAND_PORTS_UDP_BEREICH=(40000 40199)
WG_PORT=51820
KOPPELN_WARTEN=${TELRISE_KOPPELN_WARTEN:-300}
KOPPELN_PAUSE=${TELRISE_KOPPELN_PAUSE:-10}
STANDORT_WARTEN=${TELRISE_STANDORT_WARTEN:-120}
STANDORT_PAUSE=${TELRISE_STANDORT_PAUSE:-5}
HANDSHAKE_WARTEN=${TELRISE_HANDSHAKE_WARTEN:-120}
HANDSHAKE_PAUSE=${TELRISE_HANDSHAKE_PAUSE:-2}
TUNNEL_WEB_PORT=8091          # telrise der Zentrale durch den Tunnel (standort_proxy.TUNNEL_WEB_PORT)
VORLAEUFIG_PRAEFIX='telrise-standort-vorlaeufig'   # + NUL + Code (standort_proxy.VORLAEUFIG_PRAEFIX)

# Texte immer als Paar: <deutsch> <english>
w() { if [ "$SPRACHE" = en ]; then printf '%s' "${2-$1}"; else printf '%s' "$1"; fi; }
meldung() { printf '%s\n' "$(w "$@")" >&2; }
fehler() { printf '%s: %s\n' "$(w FEHLER ERROR)" "$(w "$@")" >&2; exit 1; }
warnung() { printf '%s: %s\n' "$(w WARNUNG WARNING)" "$(w "$@")" >&2; }

# ---------------------------------------------------------------------------------------------------------------
# 1. Prüfen

pruefe_system() {
    [ "$(id -u)" = 0 ] || fehler "Bitte als root starten (… | sudo bash)." "Please start as root (… | sudo bash)."
    [ -r "$TELRISE_OS_RELEASE" ] || fehler "$TELRISE_OS_RELEASE fehlt: unbekanntes System. Unterstützt: Debian 12/13, Ubuntu 22.04/24.04." "$TELRISE_OS_RELEASE is missing: unknown system. Supported: Debian 12/13, Ubuntu 22.04/24.04."
    local id ver name
    id=$(os_wert ID)
    ver=$(os_wert VERSION_ID)
    name=$(os_wert PRETTY_NAME)
    case "$id:$ver" in
        debian:12 | debian:13 | ubuntu:22.04 | ubuntu:24.04) ;;
        *) fehler "${name:-$id $ver} wird nicht unterstützt. Unterstützt: Debian 12/13, Ubuntu 22.04/24.04." "${name:-$id $ver} is not supported. Supported: Debian 12/13, Ubuntu 22.04/24.04." ;;
    esac
    if [ "$TELRISE_PRUEFUNG_ARCH" != 0 ]; then
        local arch
        arch=$(uname -m)
        [ "$arch" = x86_64 ] || fehler "Prozessor $arch wird nicht unterstützt, die Images gibt es nur für x86-64." "Processor $arch is not supported, the images exist for x86-64 only."
    fi
    meldung "System: ${name:-$id $ver}" "System: ${name:-$id $ver}"
}

os_wert() {
    local z
    z=$(grep -E "^$1=" "$TELRISE_OS_RELEASE" | tail -n 1) || true
    z=${z#*=}
    z=${z#\"}; z=${z%\"}; z=${z#\'}; z=${z%\'}
    printf '%s' "$z"
}

# pruefe_ressourcen [warnen]: mit „warnen“ (zweiter Lauf, die Anlage gibt es schon) nur Warnungen statt Abbruch
pruefe_ressourcen() {
    local ram platz ort mangel=fehler
    [ "${1:-}" = warnen ] && mangel=warnung
    ram=$(awk '/^MemTotal:/ {print $2}' "$TELRISE_MEMINFO")
    [ "${ram:-0}" -ge "$RAM_MIN_KB" ] || $mangel "Zu wenig Arbeitsspeicher: $((${ram:-0} / 1024)) MB, nötig sind mindestens 2 GB." "Not enough memory: $((${ram:-0} / 1024)) MB, at least 2 GB are required."
    ort=$TELRISE_ZIEL
    while [ ! -d "$ort" ]; do ort=$(dirname "$ort"); done
    platz=$(df -Pk "$ort" | awk 'NR == 2 {print $4}')
    [ "${platz:-0}" -ge "$PLATZ_MIN_KB" ] || $mangel "Zu wenig Platz unter $ort: $((${platz:-0} / 1024 / 1024)) GB frei, nötig sind mindestens 10 GB." "Not enough space under $ort: $((${platz:-0} / 1024 / 1024)) GB free, at least 10 GB are required."
}

# ss und ip (Paket iproute2) braucht die Prüfung der Ports und Netze: iproute_noetig ss|ip
iproute_noetig() {
    command -v "$1" >/dev/null 2>&1 \
        || fehler "$1 fehlt. Bitte das Paket iproute2 installieren (apt-get install iproute2) und erneut starten." "$1 is missing. Please install the package iproute2 (apt-get install iproute2) and start again."
}

# Läuft die Anlage schon (zweiter Lauf)? Dann dürfen ihre eigenen Prozesse auf den Ports sitzen.
anlage_laeuft() {
    command -v docker >/dev/null 2>&1 || return 1
    [ -n "$(docker ps -q --filter "label=com.docker.compose.project=$PROJEKT" 2>/dev/null)" ]
}

pruefe_ports() {
    local eigene=0 belegt=() proto zeile port prozess p liste
    if [ "$STANDORT_MODUS" = 1 ]; then
        WEB_PORT_PRUEFEN=""                         # der Standort hat keine Verwaltung
    else
        WEB_PORT_PRUEFEN=$(env_wert WEB_PORT)      # .env gilt (zweiter Lauf), sonst Umgebung wie in schreibe_env
        WEB_PORT_PRUEFEN=${WEB_PORT_PRUEFEN:-${WEB_PORT:-8080}}
        [[ $WEB_PORT_PRUEFEN =~ ^[0-9]{1,5}$ ]] || fehler "Ungültiger WEB_PORT: $WEB_PORT_PRUEFEN" "Invalid WEB_PORT: $WEB_PORT_PRUEFEN"
    fi
    iproute_noetig ss
    anlage_laeuft && eigene=1
    [ "${#ALTER_PROXY[@]}" = 0 ] || eigene=1         # wird gleich entfernt, seine Ports zählen nicht als belegt
    for proto in tcp udp; do
        # -l zeigt bei UDP die gebundenen (UNCONN) Sockets. Scheitert ss (zu alt für -H), nicht „Ports frei“ melden.
        liste=$(ss -Hln"${proto:0:1}"p 2>&1) || fehler "Portprüfung (${proto^^}) gescheitert: ss -Hln${proto:0:1}p meldet: ${liste:0:200}" "Port check (${proto^^}) failed: ss -Hln${proto:0:1}p reports: ${liste:0:200}"
        while IFS= read -r zeile; do
            [ -n "$zeile" ] || continue
            port=$(awk '{print $4}' <<<"$zeile")
            port=${port##*:}
            [[ $port =~ ^[0-9]+$ ]] || continue
            port_noetig "$proto" "$port" || continue
            prozess=$(sed -n 's/.*users:(("\([^"]*\)".*/\1/p' <<<"$zeile")
            if [ "$eigene" = 1 ]; then
                for p in "${EIGENE_PROZESSE[@]}"; do
                    [ "$prozess" = "$p" ] && continue 2
                done
            fi
            if [ "$proto" = tcp ] && [ "$port" = 8091 ] && [ "$STANDORT_MODUS" != 1 ]; then
                belegt+=("TCP 8091 (${prozess:-$(w "unbekannter Prozess" "unknown process")}) – $(w "die Anlage braucht 127.0.0.1:8091 für Standort-Proxys (telrise durch den Tunnel), auch ohne Standorte" "the phone system needs 127.0.0.1:8091 for site proxies (telrise through the tunnel), even without sites")")
            else
                belegt+=("${proto^^} $port (${prozess:-$(w "unbekannter Prozess" "unknown process")})")
            fi
        done <<<"$liste"
    done
    if [ "${#belegt[@]}" -gt 0 ]; then
        meldung "Diese Ports braucht die Anlage, sie sind belegt:" "These ports are needed but already in use:"
        for p in "${belegt[@]}"; do meldung "  $p" "  $p"; done
        fehler "Ports belegt. Bitte die genannten Programme beenden oder umziehen und die Installation erneut starten." "Ports in use. Please stop or move the programs listed and start the installation again."
    fi
    meldung "Ports frei." "Ports are free."
}

port_noetig() {
    local proto=$1 port=$2 p
    if [ "$proto" = tcp ]; then
        [ -n "$WEB_PORT_PRUEFEN" ] && [ "$port" = "$WEB_PORT_PRUEFEN" ] && return 0
        for p in "${PORTS_TCP[@]}"; do [ "$port" = "$p" ] && return 0; done
    else
        for p in "${PORTS_UDP[@]}"; do [ "$port" = "$p" ] && return 0; done
        [ "$port" -ge "${PORTS_UDP_BEREICH[0]}" ] && [ "$port" -le "${PORTS_UDP_BEREICH[1]}" ] && return 0
    fi
    return 1
}

# ---------------------------------------------------------------------------------------------------------------
# 2. Docker

docker_bereit() {
    command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1
}

docker_installieren() {
    fremdes_docker
    if docker_bereit; then
        meldung "Docker mit Compose ist vorhanden." "Docker with Compose is present."
        return 0
    fi
    meldung "Docker wird aus dem offiziellen Repository installiert …" "Installing Docker from the official repository …"
    local id codename arch fpr gpgdir
    id=$(os_wert ID)
    codename=$(os_wert VERSION_CODENAME)
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q </dev/null || fehler "apt-get update ist gescheitert." "apt-get update failed."
    apt-get install -y -q ca-certificates curl gnupg </dev/null || fehler "Hilfsprogramme lassen sich nicht installieren." "The required tools cannot be installed."
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL "https://download.docker.com/linux/$id/gpg" -o /etc/apt/keyrings/docker.asc.neu \
        || fehler "Der Schlüssel des Docker-Repositorys lässt sich nicht laden." "The key of the Docker repository cannot be downloaded."
    gpgdir=$(mktemp -d)        # eigener Schlüsselbund, nichts im Schlüsselbund von root
    fpr=$(GNUPGHOME=$gpgdir gpg --show-keys --with-colons /etc/apt/keyrings/docker.asc.neu 2>/dev/null \
        | awk -F: '/^fpr:/ {print $10; exit}') || true
    rm -rf "$gpgdir"
    if [ "$fpr" != "$DOCKER_SCHLUESSEL" ]; then
        rm -f /etc/apt/keyrings/docker.asc.neu
        fehler "Der Schlüssel des Docker-Repositorys hat einen unerwarteten Fingerabdruck (${fpr:-keiner})." "The key of the Docker repository has an unexpected fingerprint (${fpr:-none})."
    fi
    mv /etc/apt/keyrings/docker.asc.neu /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    arch=$(dpkg --print-architecture)
    printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/%s %s stable\n' \
        "$arch" "$id" "$codename" >/etc/apt/sources.list.d/docker.list
    apt-get update -q </dev/null || fehler "apt-get update (Docker-Repository) ist gescheitert." "apt-get update (Docker repository) failed."
    apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin </dev/null \
        || fehler "Docker lässt sich nicht installieren." "Docker cannot be installed."
    systemctl enable --now docker >/dev/null 2>&1 || true
    docker_bereit || fehler "Docker ist installiert, aber 'docker compose' funktioniert nicht." "Docker is installed, but 'docker compose' does not work."
}

# Docker aus anderer Quelle: Snap und podman-docker nie (auch mit funktionierendem 'docker compose'),
# docker.io aus der Distribution nur, wenn Compose v2 fehlt. Nie darüber installieren.
fremdes_docker() {
    local gefunden=""
    if command -v snap >/dev/null 2>&1 && snap list docker >/dev/null 2>&1; then
        gefunden=$(w "Docker aus Snap (snap list docker)" "Docker from Snap (snap list docker)")
    fi
    if paket_installiert podman-docker; then
        gefunden="${gefunden:+$gefunden, }$(w "Paket podman-docker" "package podman-docker")"
    fi
    if [ -n "$gefunden" ]; then
        meldung "Gefunden: $gefunden. Damit läuft die Anlage nicht zuverlässig (Pfade, Rechte, Compose)." "Found: $gefunden. The phone system does not run reliably with it (paths, permissions, Compose)."
        meldung "Bitte entfernen (snap remove docker bzw. apt-get remove podman-docker) und install.sh erneut" "Please remove it (snap remove docker or apt-get remove podman-docker) and start install.sh"
        meldung "starten; es installiert Docker dann aus download.docker.com." "again; it will then install Docker from download.docker.com."
        fehler "Fremde Docker-Installation: $gefunden. Bitte entfernen." "Unsupported Docker installation: $gefunden. Please remove it."
    fi
    if paket_installiert docker.io && ! docker_bereit; then
        meldung "Gefunden: Paket docker.io ohne Compose v2 ('docker compose' fehlt). Bitte entweder" "Found: package docker.io without Compose v2 ('docker compose' is missing). Please either"
        meldung "  - docker.io entfernen (apt-get remove docker.io) und install.sh erneut starten (es installiert" "  - remove docker.io (apt-get remove docker.io) and start install.sh again (it will then install"
        meldung "    Docker dann aus download.docker.com), oder" "    Docker from download.docker.com), or"
        meldung "  - docker-compose-plugin aus dem offiziellen Docker-Repository einrichten, so dass 'docker compose' geht." "  - set up docker-compose-plugin from the official Docker repository so that 'docker compose' works."
        fehler "Fremde Docker-Installation: Paket docker.io ohne Compose v2. Bitte entfernen oder docker-compose-plugin einrichten." "Unsupported Docker installation: package docker.io without Compose v2. Please remove it or set up docker-compose-plugin."
    fi
    return 0
}

paket_installiert() {
    dpkg -s "$1" 2>/dev/null | grep -q '^Status: install ok installed'
}

hilfsprogramme() {
    local fehlt=()
    { command -v ss >/dev/null 2>&1 && command -v ip >/dev/null 2>&1; } || fehlt+=(iproute2)
    command -v curl >/dev/null 2>&1 || fehlt+=(curl ca-certificates)
    command -v python3 >/dev/null 2>&1 || fehlt+=(python3)
    if [ "$STANDORT_MODUS" = 1 ]; then
        command -v openssl >/dev/null 2>&1 || fehlt+=(openssl)       # WireGuard-Schlüssel (wg_schluessel)
    fi
    [ "${#fehlt[@]}" -eq 0 ] && return 0
    meldung "Installiere ${fehlt[*]} …" "Installing ${fehlt[*]} …"
    DEBIAN_FRONTEND=noninteractive apt-get update -q </dev/null || fehler "apt-get update ist gescheitert." "apt-get update failed."
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q "${fehlt[@]}" </dev/null \
        || fehler "${fehlt[*]} lässt sich nicht installieren." "${fehlt[*]} cannot be installed."
}

# ---------------------------------------------------------------------------------------------------------------
# 3. Version

# Inhalt von <TELRISE_QUELLE>/<pfad> (Verzeichnis oder URL) bzw. einer https-Adresse
quelle_holen() {
    case "$1" in
        http://* | https://*) curl -fsSL -A "$UA" --max-time 60 "$1" ;;
        *) cat "$1" ;;
    esac
}

versionen_adresse() {
    if [ -n "$TELRISE_QUELLE" ]; then
        printf '%s/versionen.json' "${TELRISE_QUELLE%/}"
    else
        printf 'https://api.github.com/repos/%s/commits?sha=main&per_page=30' "$GITHUB_REPO"
    fi
}

compose_adresse() {
    if [ -n "$TELRISE_QUELLE" ]; then
        printf '%s/%s/docker-compose.yml' "${TELRISE_QUELLE%/}" "$1"
    else
        printf 'https://raw.githubusercontent.com/%s/%s/installation/docker-compose.yml' "$GITHUB_REPO" "$1"
    fi
}

traefik_adresse() {
    if [ -n "$TELRISE_QUELLE" ]; then
        printf '%s/%s/traefik.yml' "${TELRISE_QUELLE%/}" "$1"
    else
        printf 'https://raw.githubusercontent.com/%s/%s/installation/traefik/traefik.yml' "$GITHUB_REPO" "$1"
    fi
}

declare -A REGISTRY_TOKEN=()
REGISTRY_FEHLER=""

# Gibt es <IMAGE_PREFIX>/<name>:<tag>? 0 ja, 1 nein (nur 404), 2 Registry nicht erreichbar oder verweigert
# (Grund in REGISTRY_FEHLER: HTTP-Code bzw. Netzfehler). Nur 404 heißt „fehlt“, sonst würde z. B. eine
# Ratenbegrenzung (429) still zu einer älteren Version führen.
bild_da() {
    local name=$1 tag=$2 prefix host pfad repo schema=https code antwort
    prefix=${IMAGE_PREFIX:-$STANDARD_PREFIX}
    host=${prefix%%/*}
    pfad=""
    [ "$host" != "$prefix" ] && pfad=${prefix#*/}
    repo=${pfad:+$pfad/}$name
    [ "${AGENT_REGISTRY_HTTP:-}" = 1 ] && schema=http
    # Installation vom ISO: Die Images liegen schon in Docker, eine Registry ist nicht nötig
    [ "${TELRISE_BILDER_LOKAL:-}" = 1 ] && docker image inspect "$prefix/$name:$tag" >/dev/null 2>&1 && return 0
    local kopf=(-H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json")
    if [ "$host" = ghcr.io ]; then
        if [ -z "${REGISTRY_TOKEN[$repo]:-}" ]; then
            antwort=$(curl -fsS -A "$UA" --max-time 20 "https://ghcr.io/token?scope=repository:$repo:pull") \
                || { REGISTRY_FEHLER=$(w "kein Token von ghcr.io" "no token from ghcr.io"); return 2; }
            REGISTRY_TOKEN[$repo]=$(python3 -c 'import json, sys; print(json.load(sys.stdin)["token"])' <<<"$antwort") \
                || { REGISTRY_FEHLER=$(w "unerwartete Token-Antwort von ghcr.io" "unexpected token reply from ghcr.io"); return 2; }
        fi
        kopf+=(-H "Authorization: Bearer ${REGISTRY_TOKEN[$repo]}")
    fi
    code=$(curl -sS -I -o /dev/null -w '%{http_code}' -A "$UA" --max-time 20 "${kopf[@]}" \
        "$schema://$host/v2/$repo/manifests/$tag") || true
    case "$code" in
        2??) return 0 ;;
        404) return 1 ;;
        000 | "") REGISTRY_FEHLER=$(w "keine Verbindung" "no connection") ;;
        *) REGISTRY_FEHLER="HTTP $code" ;;
    esac
    return 2
}

# Neuester Commit auf main (höchstens 20 zurück), für den alle Images existieren; gibt den SHA aus.
waehle_version() {
    local adresse liste sha name rc
    adresse=$(versionen_adresse)
    meldung "Suche die neueste Version mit allen Images …" "Looking for the latest version with all images …"
    liste=$(quelle_holen "$adresse") || fehler "Liste der Versionen nicht erreichbar ($adresse)." "List of versions not reachable ($adresse)."
    liste=$(python3 -c '
import json, re, sys
daten = json.load(sys.stdin)
if not isinstance(daten, list):
    sys.exit(1)
shas = [c.get("sha", "") for c in daten if isinstance(c, dict)]
print("\n".join([s for s in shas if re.fullmatch(r"[0-9a-f]{40}", s)][:int(sys.argv[1])]))
' "$HOECHSTENS_COMMITS" <<<"$liste") || fehler "Unerwartete Antwort statt der Liste der Versionen ($adresse)." "Unexpected reply instead of the list of versions ($adresse)."
    for sha in $liste; do
        for name in "${BILDER[@]}"; do
            rc=0
            bild_da "$name" "$sha" || rc=$?
            [ "$rc" = 2 ] && fehler "Registry ${IMAGE_PREFIX:-$STANDARD_PREFIX} nicht erreichbar ($REGISTRY_FEHLER bei $name:${sha:0:7}). Später erneut versuchen." "Registry ${IMAGE_PREFIX:-$STANDARD_PREFIX} not reachable ($REGISTRY_FEHLER for $name:${sha:0:7}). Try again later."
            if [ "$rc" = 1 ]; then
                meldung "  ${sha:0:7}: $name fehlt noch" "  ${sha:0:7}: $name is not available yet"
                continue 2
            fi
        done
        printf '%s\n' "$sha"
        return 0
    done
    fehler "Keine der letzten $HOECHSTENS_COMMITS Versionen hat alle Images unter ${IMAGE_PREFIX:-$STANDARD_PREFIX}. Später erneut versuchen." "None of the last $HOECHSTENS_COMMITS versions has all images under ${IMAGE_PREFIX:-$STANDARD_PREFIX}. Try again later."
}

# compose_holen <sha> [<adresse>]: Compose-Datei der Version nach <TELRISE_ZIEL>/docker-compose.yml
compose_holen() {
    local sha=$1 ziel="$TELRISE_ZIEL/docker-compose.yml" adresse=${2:-}
    [ -n "$adresse" ] || adresse=$(compose_adresse "$sha")
    quelle_holen "$adresse" >"$ziel.neu" || { rm -f "$ziel.neu"; fehler "Compose-Datei der Version ${sha:0:7} nicht erreichbar ($adresse)." "Compose file of version ${sha:0:7} not reachable ($adresse)."; }
    grep -q '^services:' "$ziel.neu" || { rm -f "$ziel.neu"; fehler "Unerwarteter Inhalt statt der Compose-Datei ($adresse)." "Unexpected content instead of the Compose file ($adresse)."; }
    chmod 0644 "$ziel.neu"
    mv "$ziel.neu" "$ziel"
}

# Statische Konfiguration von Traefik nach <TELRISE_ZIEL>/traefik/traefik.yml (der Stack bindet sie ein)
traefik_holen() {
    local sha=$1 ziel="$TELRISE_ZIEL/traefik/traefik.yml" adresse
    adresse=$(traefik_adresse "$sha")
    mkdir -p "$TELRISE_ZIEL/traefik"
    quelle_holen "$adresse" >"$ziel.neu" || { rm -f "$ziel.neu"; fehler "Traefik-Konfiguration der Version ${sha:0:7} nicht erreichbar ($adresse)." "Traefik configuration of version ${sha:0:7} not reachable ($adresse)."; }
    grep -q '^entryPoints:' "$ziel.neu" || { rm -f "$ziel.neu"; fehler "Unerwarteter Inhalt statt der Traefik-Konfiguration ($adresse)." "Unexpected content instead of the Traefik configuration ($adresse)."; }
    chmod 0644 "$ziel.neu"
    mv "$ziel.neu" "$ziel"
}

# ---------------------------------------------------------------------------------------------------------------
# 4. Netz und .env

host_ip() {
    local ip
    iproute_noetig ip
    ip=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)
    [ -n "$ip" ] || fehler "Keine Standardroute gefunden: Die Adresse des Servers lässt sich nicht bestimmen." "No default route found: the address of the server cannot be determined."
    printf '%s\n' "$ip"
}

ip_zahl() {
    local a b c d
    IFS=. read -r a b c d <<<"$1"
    printf '%s' $(((a << 24) | (b << 16) | (c << 8) | d))
}

# Erstes 172.30.x.0/24, das sich mit keiner Route und keiner Adresse des Servers überschneidet; gibt „172.30.x“ aus.
freies_netz() {
    local netze=() z n laenge l maske netz x kand
    local -a belegt=()
    iproute_noetig ip
    while read -r z; do
        n=$(awk '{ if ($1 ~ /^[0-9]+\./) print $1; else if ($2 ~ /^[0-9]+\./) print $2 }' <<<"$z")
        [ -n "$n" ] && netze+=("$n")
    done < <(ip -4 route show 2>/dev/null)
    while read -r z; do
        n=$(awk '{ for (i = 1; i < NF; i++) if ($i == "inet") { print $(i + 1); exit } }' <<<"$z")
        [ -n "$n" ] && netze+=("$n")
    done < <(ip -4 -o addr show 2>/dev/null)
    for n in "${netze[@]}"; do
        laenge=32
        [[ $n == */* ]] && laenge=${n#*/}
        n=${n%/*}
        [[ $n =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || continue
        l=$((laenge < 24 ? laenge : 24))
        maske=$(((0xFFFFFFFF << (32 - l)) & 0xFFFFFFFF))
        [ "$l" = 0 ] && maske=0
        netz=$(ip_zahl "$n")
        for x in $(seq 0 255); do
            kand=$(((172 << 24) | (30 << 16) | (x << 8)))
            [ $((kand & maske)) = $((netz & maske)) ] && belegt[x]=1
        done
    done
    for x in $(seq 0 255); do
        if [ -z "${belegt[x]:-}" ]; then
            printf '172.30.%s\n' "$x"
            return 0
        fi
    done
    fehler "Kein freies Netz 172.30.x.0/24 gefunden." "No free network 172.30.x.0/24 found."
}

geheimnis() {
    od -An -tx1 -N32 /dev/urandom | tr -d ' \n'
}

# Wert eines Schlüssels aus .env (Format wie agent.py: KEY=wert oder KEY='wert'); leer, wenn er fehlt
env_wert() {
    local datei="$TELRISE_ZIEL/.env" z
    [ -f "$datei" ] || return 0
    z=$(grep -E "^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=" "$datei" | tail -n 1) || true
    z=${z#*=}
    z=$(sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' <<<"$z")
    if [ "${#z}" -ge 2 ] && { [[ $z == \'*\' ]] || [[ $z == \"*\" ]]; }; then
        z=${z:1:${#z}-2}
    else
        z=$(sed -e 's/[[:space:]][[:space:]]*#.*$//' <<<"$z")
    fi
    printf '%s' "$z"
}

env_hat() {
    [ -f "$TELRISE_ZIEL/.env" ] && grep -Eq "^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=" "$TELRISE_ZIEL/.env"
}

# Zeile wie agent._wert_schreiben: ohne Hochkommas, wenn nur unkritische Zeichen, sonst in einfachen Hochkommas
env_zeile() {
    local k=$1 v=$2
    case "$v" in *$'\n'* | *$'\r'* | *"'"* | *'\') fehler "Ungültiger Wert für $k" "Invalid value for $k" ;; esac
    if [[ $v =~ ^[A-Za-z0-9_.,:/@+%=-]*$ ]]; then
        printf '%s=%s\n' "$k" "$v"
    else
        printf "%s='%s'\n" "$k" "$v"
    fi
}

# schreibe_env <IMAGE_TAG> <HOST_IP> <NETZ>: legt <TELRISE_ZIEL>/.env an (Rechte 0600). Gibt es sie schon, bleiben alle
# vorhandenen Werte unverändert, nur fehlende Schlüssel kommen ans Ende.
schreibe_env() {
    local tag=$1 host=$2 netz=$3 datei="$TELRISE_ZIEL/.env" k neu
    mkdir -p "$TELRISE_ZIEL"
    local schluessel=(TELRISE_PROJEKT IMAGE_PREFIX IMAGE_TAG TELRISE_ZIEL HOST_IP NETZ SIP_DOMAIN WEB_PORT COMPOSE_PROFILES
                      AMI_SECRET TELRISE_SECRET_KEY AGENT_TOKEN ARI_PASS TRAEFIK_IMAGE TELRISE_REPO)
    declare -A wert=(
        [TELRISE_PROJEKT]=$PROJEKT [IMAGE_PREFIX]=${IMAGE_PREFIX:-$STANDARD_PREFIX} [IMAGE_TAG]=$tag [TELRISE_ZIEL]=$TELRISE_ZIEL [HOST_IP]=$host
        [NETZ]=$netz [SIP_DOMAIN]=$host [WEB_PORT]=${WEB_PORT:-8080} [COMPOSE_PROFILES]=""
    )
    neu=$(umask 077; mktemp "$TELRISE_ZIEL/.env.XXXXXX")
    if [ -f "$datei" ]; then
        cat "$datei" >"$neu"
        [ -z "$(tail -c 1 "$datei")" ] || printf '\n' >>"$neu"
    else
        printf '# Anlage ohne CME - geschrieben von install.sh, gepflegt vom Dienste-Agent. Enthaelt Geheimnisse.\n' >"$neu"
    fi
    for k in "${schluessel[@]}"; do
        env_hat "$k" && continue
        case "$k" in
            AMI_SECRET | TELRISE_SECRET_KEY | AGENT_TOKEN | ARI_PASS) env_zeile "$k" "$(geheimnis)" >>"$neu" ;;
            # Testhilfe (Traefik aus einer lokalen Registry): nur wenn gesetzt, sonst gilt das feste Tag der Compose-Datei
            TRAEFIK_IMAGE) [ -z "${TRAEFIK_IMAGE:-}" ] || env_zeile "$k" "$TRAEFIK_IMAGE" >>"$neu" ;;
            TELRISE_REPO) [ -z "${TELRISE_REPO:-}" ] || env_zeile "$k" "$TELRISE_REPO" >>"$neu" ;;
            IMAGE_TAG | HOST_IP | NETZ | SIP_DOMAIN)
                [ -n "${wert[$k]}" ] || { rm -f "$neu"; fehler "Wert für $k fehlt." "Value for $k is missing."; }
                env_zeile "$k" "${wert[$k]}" >>"$neu" ;;
            *) env_zeile "$k" "${wert[$k]}" >>"$neu" ;;
        esac
    done
    chmod 0600 "$neu"
    mv "$neu" "$datei"
}

version_schreiben() {
    [ -f "$TELRISE_ZIEL/version" ] && return 0
    printf '%s\n%s\n' "$1" "$(date -Iseconds)" >"$TELRISE_ZIEL/.version.neu"
    chmod 0644 "$TELRISE_ZIEL/.version.neu"
    mv "$TELRISE_ZIEL/.version.neu" "$TELRISE_ZIEL/version"
}

# Ordner des Dienste-Agents: Sicherungen (mit .env, also allen Geheimnissen) und Auftragsdaten nur für root,
# auch wenn es sie schon gibt.
agent_ordner() {
    install -d -m 0700 "$TELRISE_ZIEL/sicherungen" "$TELRISE_ZIEL/agent"
    chmod 0700 "$TELRISE_ZIEL/sicherungen" "$TELRISE_ZIEL/agent"
    find "$TELRISE_ZIEL/sicherungen" -maxdepth 1 -type f -exec chmod 0600 {} +
}

# Wartet oder läuft beim Dienste-Agent ein Auftrag (Update, Zurück, Sicherung), nichts anfassen: Beide würden
# zugleich Compose-Datei, .env und Dienste ändern. Ein alter Stand zählt nur, solange der Agent läuft.
pruefe_agent_auftrag() {
    local datei="$TELRISE_ZIEL/agent/auftraege.json"
    [ -f "$datei" ] || return 0
    command -v docker >/dev/null 2>&1 || return 0
    [ -n "$(docker ps -q --filter "label=com.docker.compose.project=$PROJEKT" \
        --filter label=com.docker.compose.service=agent 2>/dev/null)" ] || return 0
    grep -Eq '"zustand": "(läuft|wartet)"' "$datei" || return 0
    fehler "Der Dienste-Agent führt gerade einen Auftrag aus (Update, Zurück oder Sicherung). Bitte das Ende abwarten (Tab Anlage, Karte „Dienste und Updates“) und install.sh dann erneut starten." "The service agent is currently running a job (update, rollback or backup). Please wait for it to finish (Phone system tab, “Services and updates” card) and then start install.sh again."
}

# ---------------------------------------------------------------------------------------------------------------
# 5. Einmal-Passwort

# 12 Zeichen aus einem Alphabet ohne Verwechsler (0/O, 1/l/I)
einmal_passwort() {
    local zufall=""
    while [ "${#zufall}" -lt 12 ]; do
        zufall+=$(head -c 512 /dev/urandom | LC_ALL=C tr -dc "$ALPHABET")
    done
    printf '%s\n' "${zufall:0:12}"
}

# Legt das Einmal-Passwort im Volume config ab (telrise: /data/asterisk/einmal-passwort, 0640, uid 10001) und gibt
# das gültige aus. Gibt es die Datei schon, bleibt sie (Ausgabe: ihr Inhalt); gibt es schon eine Datenbank von
# telrise ohne die Datei, ist das Passwort längst gesetzt (keine Ausgabe).
einmal_passwort_ablegen() {
    local volume="${PROJEKT}_config" bild neu
    neu=$(einmal_passwort)
    bild="$(env_wert IMAGE_PREFIX)/telrise:$(env_wert IMAGE_TAG)"
    if ! docker volume inspect "$volume" >/dev/null 2>&1; then
        docker volume create --label "com.docker.compose.project=$PROJEKT" --label com.docker.compose.volume=config \
            "$volume" >/dev/null || fehler "Volume $volume lässt sich nicht anlegen." "Volume $volume cannot be created."
    fi
    docker run --rm -i --network none --user 0 -v "$volume:/data/asterisk" --entrypoint sh "$bild" -c '
        set -e
        d=/data/asterisk
        if [ -s "$d/einmal-passwort" ]; then cat "$d/einmal-passwort"; exit 0; fi
        [ -e "$d/telrise.db" ] && exit 0
        umask 027
        cat >"$d/.einmal-passwort.neu"
        chown 10001:10001 "$d" "$d/.einmal-passwort.neu"
        chmod 0640 "$d/.einmal-passwort.neu"
        mv "$d/.einmal-passwort.neu" "$d/einmal-passwort"
        cat "$d/einmal-passwort"' <<<"$neu" || fehler "Das Einmal-Passwort lässt sich nicht ablegen." "The one-time password cannot be stored."
}

# ---------------------------------------------------------------------------------------------------------------
# 6. Start

compose() {
    docker compose -p "$PROJEKT" --project-directory "$TELRISE_ZIEL" -f "$TELRISE_ZIEL/docker-compose.yml" "$@" </dev/null
}

ist_privat() {
    case "$1" in
        10.* | 192.168.* | 172.1[6-9].* | 172.2[0-9].* | 172.3[01].* | 100.6[4-9].* | 100.[7-9][0-9].* | 100.1[01][0-9].* | 100.12[0-7].*) return 0 ;;
    esac
    return 1
}

gesund_warten() {
    local url=$1 i
    for ((i = 0; i < GESUND_WARTEN / 5; i++)); do
        curl -fsS -o /dev/null --max-time 4 "$url" 2>/dev/null && return 0
        sleep 5
    done
    return 1
}

# Am Proxy: Images laden. Nach der Installation vom ISO liegen sie schon da (dort mit anderer Prüfsumme als in der
# Registry), dann nur, was fehlt. Die Tags sind Commit-SHAs, ein vorhandenes Image ist also nie veraltet.
proxy_images_laden() {
    local nur=()
    [ ! -e /var/lib/telrise-iso/fertig ] || nur=(--policy missing)
    compose pull ${nur[@]+"${nur[@]}"} "$@"
}

TEE_PID=""

# Am Ende (auch bei Abbruch) die Ausgabe zurückstellen und auf tee warten: sonst landen die letzten Zeilen
# (Einmal-Passwort) hinter dem Prompt oder fehlen im Protokoll.
protokoll_schliessen() {
    local rc=$?
    if [ -n "${STANDORT_SICHERUNG:-}" ]; then
        standort_zuruecklegen || true
    fi
    if [ -n "$TEE_PID" ]; then
        exec 1>&3 2>&4 3>&- 4>&-
        wait "$TEE_PID" 2>/dev/null || true
    fi
    exit "$rc"
}

# Ausgabe ab hier zusätzlich ins Protokoll <TELRISE_LOG> (0600: enthält das Einmal-Passwort)
protokoll_starten() {
    mkdir -p "$(dirname "$TELRISE_LOG")"
    (umask 077; touch "$TELRISE_LOG")
    chmod 0600 "$TELRISE_LOG"
    exec 3>&1 4>&2
    exec > >(tee -a "$TELRISE_LOG") 2>&1
    TEE_PID=$!
    trap protokoll_schliessen EXIT
}

# Erste Zeile: wie man die andere Sprache bekommt, in dieser Sprache
sprache_hinweis() {
    meldung "English: append --sprache en (curl … | sudo bash -s -- … --sprache en)" "Deutsch: --sprache de anhängen (curl … | sudo bash -s -- … --sprache de)"
}

# Zweiter Server: koppelt die laufende Anlage mit dem Hauptserver, ohne Anmeldung in der Oberfläche (redundanz.py --koppeln).
# Der Code geht über stdin, nicht in die Befehlszeile von docker.
zweitserver_koppeln() {
    local aus rc=0
    meldung "Kopple mit dem Hauptserver $1 …" "Pairing with the main server $1 …"
    aus=$(printf '%s\n%s\n' "$1" "$KOPPEL_CODE" | docker compose -p "$PROJEKT" --project-directory "$TELRISE_ZIEL" \
        -f "$TELRISE_ZIEL/docker-compose.yml" exec -T web python redundanz.py --koppeln "$SPRACHE") || rc=$?
    if [ "$rc" = 0 ] && [ "$aus" = gekoppelt ]; then
        meldung "Gekoppelt. Dieser Server übernimmt jetzt alle Einstellungen des Hauptservers, das dauert ein bis zwei Minuten." "Paired. This server is now taking over all settings of the main server, which takes one to two minutes."
        meldung "  Danach gilt hier das Admin-Passwort des Hauptservers." "  After that, the admin password of the main server applies here."
        return 0
    fi
    [ -n "$aus" ] || aus=$(w "Diese Version von Telrise kann das noch nicht. Bitte erst aktualisieren (Karte „Dienste und Updates“)." \
        "This version of Telrise does not support this yet. Please update it first (“Services and updates” card).")
    fehler "Nicht gekoppelt: $aus" "Not paired: $aus"
}

main() {
    protokoll_starten
    sprache_hinweis
    meldung "== Installation der Anlage, $(date -Iseconds) ==" "== Installing the phone system, $(date -Iseconds) =="

    pruefe_system
    mkdir -p "$TELRISE_ZIEL"
    chmod 0755 "$TELRISE_ZIEL"
    exec 9>"$TELRISE_ZIEL/.install.lock"
    flock -n 9 || fehler "install.sh läuft bereits (Sperre $TELRISE_ZIEL/.install.lock). Bitte das Ende abwarten." "install.sh is already running (lock $TELRISE_ZIEL/.install.lock). Please wait for it to finish."
    pruefe_agent_auftrag
    if [ -f "$TELRISE_ZIEL/.env" ]; then
        pruefe_ressourcen warnen
    else
        pruefe_ressourcen
    fi
    fremdes_docker              # vor apt-get: bei fremdem Docker nichts installieren
    hilfsprogramme
    pruefe_ports
    docker_installieren
    IMAGE_PREFIX=${IMAGE_PREFIX:-$(env_wert IMAGE_PREFIX)}
    IMAGE_PREFIX=${IMAGE_PREFIX:-$STANDARD_PREFIX}
    local tag host netz web_port passwort link
    tag=$(env_wert IMAGE_TAG)
    if [ -n "$tag" ]; then
        meldung "Vorhandene Version: ${tag:0:7} (Updates macht die Verwaltung)." "Existing version: ${tag:0:7} (updates are done in the web interface)."
    else
        tag=$(waehle_version)
        meldung "Version: ${tag:0:7}" "Version: ${tag:0:7}"
    fi
    [ -f "$TELRISE_ZIEL/docker-compose.yml" ] || compose_holen "$tag"
    if [ -d "$TELRISE_ZIEL/traefik/traefik.yml" ] && [ ! -L "$TELRISE_ZIEL/traefik/traefik.yml" ]; then
        # Ordner statt Datei: legt Docker an, wenn traefik ohne die Datei gestartet wurde (Update von B1 durch den
        # Agent von B1); der Container hängt ihn dann ein, deshalb unten up -d mit --force-recreate für traefik
        rm -rf "$TELRISE_ZIEL/traefik/traefik.yml"
        TRAEFIK_NEU_ERZEUGEN=1
    fi
    if [ ! -f "$TELRISE_ZIEL/traefik/traefik.yml" ] && grep -q '^  traefik:' "$TELRISE_ZIEL/docker-compose.yml"; then
        traefik_holen "$tag"      # Stände vor B2 (Compose-Datei ohne Dienst traefik) brauchen sie nicht
    fi
    host=$(env_wert HOST_IP)
    [ -n "$host" ] || host=$(host_ip)
    netz=$(env_wert NETZ)
    [ -n "$netz" ] || netz=$(freies_netz)
    schreibe_env "$tag" "$host" "$netz"
    version_schreiben "$tag"
    agent_ordner
    meldung "Anlage in $TELRISE_ZIEL, Netz $netz.0/24, Adresse $host" "Phone system in $TELRISE_ZIEL, network $netz.0/24, address $host"

    if [ "${TELRISE_BILDER_LOKAL:-}" = 1 ]; then
        meldung "Die Images sind schon da (Installationsmedium)." "The images are already present (installation medium)."
    else
        meldung "Lade die Images …" "Downloading the images …"
        compose pull || fehler "Die Images lassen sich nicht laden." "The images cannot be downloaded."
    fi
    passwort=$(einmal_passwort_ablegen)
    meldung "Starte die Anlage …" "Starting the phone system …"
    compose up -d --remove-orphans || fehler "Die Anlage lässt sich nicht starten ('docker compose -p $PROJEKT ps' zeigt den Stand)." "The phone system cannot be started ('docker compose -p $PROJEKT ps' shows the state)."
    if [ "${TRAEFIK_NEU_ERZEUGEN:-0}" = 1 ]; then
        compose up -d --force-recreate --no-deps traefik || fehler "Traefik lässt sich nicht neu erzeugen ('docker compose -p $PROJEKT logs traefik')." "Traefik cannot be recreated ('docker compose -p $PROJEKT logs traefik')."
    fi
    web_port=$(env_wert WEB_PORT)
    web_port=${web_port:-8080}
    meldung "Warte auf die Verwaltung (höchstens $((GESUND_WARTEN / 60)) min) …" "Waiting for the web interface (at most $((GESUND_WARTEN / 60)) min) …"
    gesund_warten "http://$host:$web_port/healthz" \
        || fehler "Die Verwaltung antwortet nicht. Protokoll: docker compose -p $PROJEKT logs web. Erneuter Aufruf von install.sh zeigt das Einmal-Passwort wieder." "The web interface does not respond. Log: docker compose -p $PROJEKT logs web. Running install.sh again shows the one-time password again."

    meldung ""
    meldung "Die Anlage läuft." "The phone system is running."
    if ist_privat "$host"; then
        meldung "  Verwaltung:    http://$host:$web_port" "  Web interface: http://$host:$web_port"
    else
        meldung "  Verwaltung:    öffentliche Adresse $host – Zugriff per SSH-Tunnel:" "  Web interface: public address $host – access through an SSH tunnel:"
        meldung "                   ssh -L 8080:$host:$web_port <benutzer>@$host" "                   ssh -L 8080:$host:$web_port <user>@$host"
        meldung "                 dann im Browser http://localhost:8080 (Port $web_port in der Firewall des Anbieters" "                 then http://localhost:8080 in the browser (keep port $web_port closed in the provider's"
        meldung "                 geschlossen lassen; von außen lehnt die Verwaltung ohne HTTPS ab)." "                 firewall; from outside, the web interface refuses access without HTTPS)."
    fi
    if [ -n "$passwort" ] && [ -z "$HAUPTSERVER" ]; then
        # ältere Versionen kennen den Link nicht, dann bleibt das Einmal-Passwort
        link=$(compose exec -T web python auth.py --einrichtungslink "$SPRACHE" 2>/dev/null) || link=""
        case "$link" in
            http://*"/login#einrichten="*)
                meldung ""
                meldung "  Einrichtungslink: $link" "  Setup link: $link"
                meldung "  Im Browser öffnen und ein eigenes Passwort setzen. Gilt 24 Stunden, nur bis dahin. Neuer Link:" "  Open it in the browser and set your own password. Valid for 24 hours and only until then. New link:"
                meldung "    sudo docker exec telrise-web python auth.py --einrichtungslink" "    sudo docker exec telrise-web python auth.py --einrichtungslink en"
                meldung ""
                meldung "  Oder ohne Link:" "  Or without the link:" ;;
        esac
    fi
    if [ -n "$passwort" ]; then
        meldung "  Benutzer:      admin" "  User:          admin"
        meldung "  Einmal-Passwort: $passwort  (gilt bis zum Setzen eines eigenen Passworts)" "  One-time password: $passwort  (valid until you set your own password)"
    else
        meldung "  Anmeldung mit dem eigenen Passwort (unverändert)." "  Sign in with your own password (unchanged)."
    fi
    meldung "  Ports für Telefone und Apps (Firewall des Anbieters): TCP/UDP 5062, TCP/UDP 5080, UDP 40000-40399;" "  Ports for phones and apps (provider's firewall): TCP/UDP 5062, TCP/UDP 5080, UDP 40000-40399;"
    meldung "  für Zertifikat und Zugang von außen: TCP 80 und 443 (Traefik); sobald ein Zertifikat da ist" "  for the certificate and access from outside: TCP 80 and 443 (Traefik); once there is a certificate,"
    meldung "  TCP 5060 und 5061 (SIP über TCP und TLS) und UDP 5067 (SIP über UDP, am Router UDP 5060 → 5067)." "  TCP 5060 and 5061 (SIP over TCP and TLS) and UDP 5067 (SIP over UDP, on the router UDP 5060 → 5067)."
    meldung "  Protokoll dieser Installation: $TELRISE_LOG (enthält Link und Einmal-Passwort)." "  Log of this installation: $TELRISE_LOG (contains the link and the one-time password)."
    meldung "  Bitte nach dem ersten Anmelden löschen: rm $TELRISE_LOG" "  Please delete it after signing in for the first time: rm $TELRISE_LOG"
    [ -z "$HAUPTSERVER" ] || zweitserver_koppeln "$HAUPTSERVER"
}

# ---------------------------------------------------------------------------------------------------------------
# Standort-Proxy (install.sh --standort <Code> --zentrale <URL>)

# wg_schluessel <ordner>: WireGuard-Schlüssel wie „wg genkey“ (Base64 der 32 Rohbytes, 0600) in <ordner>/private.key,
# nur wenn er fehlt; gibt den öffentlichen Schlüssel aus. Mit openssl (X25519), der Schlüssel steht nie in argv.
wg_schluessel() {
    local ordner=$1 tmp pub
    install -d -m 0700 "$ordner"
    chmod 0700 "$ordner"
    if [ ! -s "$ordner/private.key" ]; then
        tmp=$(umask 077; mktemp "$ordner/.private.key.XXXXXX")
        # PKCS#8 (DER) eines X25519-Schlüssels: 16 Byte Kopf, dann die 32 Rohbytes
        if ! openssl genpkey -algorithm X25519 -outform DER 2>/dev/null | tail -c 32 | base64 -w 0 >"$tmp" \
            || [ "$(wc -c <"$tmp")" != 44 ]; then
            rm -f "$tmp"
            fehler "Der WireGuard-Schlüssel lässt sich nicht erzeugen (openssl)." "The WireGuard key cannot be created (openssl)."
        fi
        printf '\n' >>"$tmp"
        mv "$tmp" "$ordner/private.key"
    fi
    chmod 0600 "$ordner/private.key"
    wg_pub "$ordner/private.key"
}

# wg_pub <datei>: öffentlicher Schlüssel (Base64 wie „wg pubkey“) zum privaten in <datei>; openssl klemmt wie WireGuard
wg_pub() {
    local pub
    pub=$({ printf '\x30\x2e\x02\x01\x00\x30\x05\x06\x03\x2b\x65\x6e\x04\x22\x04\x20'; base64 -d <"$1"; } \
        | openssl pkey -inform DER -pubout -outform DER 2>/dev/null | tail -c 32 | base64 -w 0) || true
    [ "${#pub}" = 44 ] || fehler "Der öffentliche WireGuard-Schlüssel lässt sich nicht berechnen ($1 unbrauchbar?)." "The public WireGuard key cannot be calculated ($1 unusable?)."
    printf '%s\n' "$pub"
}

# vorlaeufiger_schluessel <ordner>: liest den Code von stdin und schreibt <ordner>/vorlaeufig.key (0600) =
# Base64(sha256("telrise-standort-vorlaeufig\0" + Code)), wie standort_proxy.vorlaeufig_priv an der Zentrale. Gibt den
# öffentlichen Schlüssel aus. Code und Schlüssel stehen nie in argv (printf ist eingebaut, openssl liest stdin).
vorlaeufiger_schluessel() {
    local ordner=$1 code="" tmp
    IFS= read -r code || [ -n "$code" ] || fehler "vorlaeufiger_schluessel: kein Code." "vorlaeufiger_schluessel: no code."
    install -d -m 0700 "$ordner"
    chmod 0700 "$ordner"
    tmp=$(umask 077; mktemp "$ordner/.vorlaeufig.key.XXXXXX")
    if ! { printf '%s\0' "$VORLAEUFIG_PRAEFIX"; printf '%s' "$code"; } | openssl dgst -sha256 -binary 2>/dev/null \
            | base64 -w 0 >"$tmp" || [ "$(wc -c <"$tmp")" != 44 ]; then
        rm -f "$tmp"
        fehler "Der vorläufige WireGuard-Schlüssel lässt sich nicht ableiten (openssl)." "The temporary WireGuard key cannot be derived (openssl)."
    fi
    code=""
    printf '\n' >>"$tmp"
    chmod 0600 "$tmp"
    mv "$tmp" "$ordner/vorlaeufig.key"
    wg_pub "$ordner/vorlaeufig.key"
}

# zentrale_verbindet_pruefen <ZentralePub>@<WG_IP>: gibt „<pub> <wg_ip> <zentrale_wg_ip>“ aus. WG_IP ist die eigene
# Tunneladresse des Proxys (privates IPv4-Netz, .2–.254), die Zentrale ist .1 desselben /24 (wie WG_NETZ).
zentrale_verbindet_pruefen() {
    local wert=$1 muster='^([A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=)@([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$'
    local hilfe
    hilfe=$(w "--zentrale-verbindet erwartet <Schlüssel der Zentrale>@<Tunneladresse>; bitte den Befehl aus der Karte „Standorte“ der Zentrale vollständig kopieren." \
        "--zentrale-verbindet expects <key of the main site>@<tunnel address>; please copy the complete command from the “Sites” card of the main site.")
    local o pub a b c d
    [[ $wert =~ $muster ]] || fehler "$hilfe"
    pub=${BASH_REMATCH[1]} a=${BASH_REMATCH[2]} b=${BASH_REMATCH[3]} c=${BASH_REMATCH[4]} d=${BASH_REMATCH[5]}
    for o in "$a" "$b" "$c" "$d"; do
        [[ $o =~ ^(0|[1-9][0-9]{0,2})$ ]] && [ "$o" -le 255 ] || fehler "$hilfe"
    done
    if ! { [ "$a" = 10 ] || { [ "$a" = 172 ] && [ "$b" -ge 16 ] && [ "$b" -le 31 ]; } || { [ "$a" = 192 ] && [ "$b" = 168 ]; }; }; then
        fehler "$hilfe (Die Tunneladresse liegt nicht in einem privaten Netz.)" "$hilfe (The tunnel address is not in a private network.)"
    fi
    [ "$d" -ge 2 ] && [ "$d" -le 254 ] || fehler "$hilfe (Die Tunneladresse muss zwischen .2 und .254 liegen.)" "$hilfe (The tunnel address must be between .2 and .254.)"
    printf '%s %s %s\n' "$pub" "$a.$b.$c.$d" "$a.$b.$c.1"
}

# standort_vorlaeufig_json <wg_ip> <zentrale_pub> <zentrale_wg_ip>: vorläufige wg/standort.json (0600, ohne Token und
# Endpunkt) – genug für wg.sh standort (Peer der Zentrale ohne Endpoint, ListenPort 51820)
standort_vorlaeufig_json() {
    python3 - "$TELRISE_ZIEL/wg" "$1" "$2" "$3" <<'PY' || fehler "Die vorläufige standort.json lässt sich nicht schreiben." "The temporary standort.json cannot be written."
import json, os, sys
ordner, wg_ip, pub, zwip = sys.argv[1:5]
tmp = os.path.join(ordner, ".standort.json.tmp")
if os.path.exists(tmp):
    os.unlink(tmp)
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as f:
    json.dump({"wg_ip": wg_ip, "zentrale_pub": pub, "zentrale_wg_ip": zwip}, f, indent=1)
    f.write("\n")
os.replace(tmp, os.path.join(ordner, "standort.json"))
PY
}

# Ist der Standort gekoppelt (wg/standort.json mit Token)? Eine vorläufige standort.json zählt nicht.
standort_gekoppelt() {
    python3 -c '
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    sys.exit(1)
sys.exit(0 if isinstance(d, dict) and isinstance(d.get("token"), str) and d["token"] else 1)' "$TELRISE_ZIEL/wg/standort.json"
}

# handshake_da <zentrale_pub> <seit> <vorläufiger pub>: steht der Tunnel mit dem vorläufigen Schlüssel? Zählt ein
# Handshake mit der Zentrale seit <seit> (Epoche), oder – bei einem erneuten Lauf mit demselben Code, wenn wg schon
# mit dem vorläufigen Schlüssel lief und die Sitzung noch gilt – ein Handshake nach dem Setzen des vorläufigen
# Schlüssels (wg/if.pub, geschrieben von wg.sh bei jedem Schlüsselwechsel; ein Wechsel verwirft die Sitzungen) und
# jünger als 180 s (REJECT_AFTER_TIME). Sonst käme der nächste Handshake erst mit dem Rekey der Zentrale (bis ~145 s).
handshake_da() {
    local liste ifpub="$TELRISE_ZIEL/wg/if.pub" gesetzt=""
    liste=$(compose exec -T wg wg show telrise-wg latest-handshakes 2>/dev/null) || return 1
    if [ -s "$ifpub" ] && [ "$(tr -d '[:space:]' <"$ifpub")" = "$3" ]; then
        gesetzt=$(stat -c %Y "$ifpub")
    fi
    awk -v p="$1" -v s="$2" -v g="$gesetzt" -v jetzt="$(date +%s)" '
        $1 == p && $2 + 0 > 0 && ($2 + 0 >= s + 0 || (g != "" && $2 + 1 >= g + 0 && jetzt - $2 < 180)) { f = 1 }
        END { exit !f }' <<<"$liste"
}

# Neukopplung eines schon gekoppelten Standorts mit --zentrale-verbindet: standort.json (Token), .env (Version) und
# die Compose-Datei bleiben bis zur erfolgreichen Kopplung als *.vorher liegen; bricht der Lauf vorher ab (kein
# Handshake, Zentrale nicht erreichbar), legt protokoll_schliessen sie zurück, und „install.sh --standort“ ohne Code
# repariert den alten Stand.
STANDORT_SICHERUNG=""
standort_sichern() {
    local d
    for d in wg/standort.json .env docker-compose.yml; do
        rm -f "$TELRISE_ZIEL/$d.vorher"
        [ ! -f "$TELRISE_ZIEL/$d" ] || cp -p "$TELRISE_ZIEL/$d" "$TELRISE_ZIEL/$d.vorher"
    done
    STANDORT_SICHERUNG=1
}
standort_sicherung_weg() {
    rm -f "$TELRISE_ZIEL/wg/standort.json.vorher" "$TELRISE_ZIEL/.env.vorher" "$TELRISE_ZIEL/docker-compose.yml.vorher"
    STANDORT_SICHERUNG=""
}
standort_zuruecklegen() {
    local d
    STANDORT_SICHERUNG=""
    if [ -e "$TELRISE_ZIEL/wg/.code-verbraucht" ]; then
        # Die Zentrale hat den Code angenommen, der alte Token gilt dort nicht mehr: nichts zurücklegen
        rm -f "$TELRISE_ZIEL/wg/.code-verbraucht"
        standort_sicherung_weg
        return 0
    fi
    rm -f "$TELRISE_ZIEL/wg/vorlaeufig.key"     # wg kehrt im nächsten Takt zum eigenen Schlüssel zurück
    for d in wg/standort.json .env docker-compose.yml; do
        [ ! -f "$TELRISE_ZIEL/$d.vorher" ] || mv -f "$TELRISE_ZIEL/$d.vorher" "$TELRISE_ZIEL/$d"
    done
    local sch=--standort ort
    ort=$(w "die Karte Standorte" "the Sites card")
    [ "$RAND_MODUS" != 1 ] || { sch=--rand; ort=$(w "der Tab Proxy" "the Proxy tab"); }
    meldung "Die bisherige Kopplung ist wiederhergestellt. 'install.sh $sch' ohne Code startet den Proxy wieder in der bisherigen Version; zum Neukoppeln denselben Befehl erneut starten, solange $ort den Code zeigt." "The previous pairing has been restored. 'install.sh $sch' without a code starts the proxy again in its previous version; to pair again, run the same command again as long as $ort shows the code."
}

# ---------------------------------------------------------------------------------------------------------------
# --rand: alter Proxy auf diesem Server (Standort-Proxy telrise-standort-* oder der Portainer-Stack telrise-rand-*). Er belegt
# 5060 und die Tunnelschnittstelle telrise-wg. Entfernt wird er nur nach einem Ja am Terminal.

ALTER_PROXY=()                # Container des alten Proxys
ALTER_PROXY_ORDNER=${TELRISE_ALT_ZIEL:-/opt/telrise-standort}; [ -n "${TELRISE_ALT_ZIEL:-}" ] || [ -d "$ALTER_PROXY_ORDNER" ] || ALTER_PROXY_ORDNER=/opt/cme-standort
[ -n "${TELRISE_ALT_ZIEL:-}" ] || [ -d "$ALTER_PROXY_ORDNER" ] || [ ! -d /opt/cme-standort ] || ALTER_PROXY_ORDNER=/opt/cme-standort
ANTWORT_VON=${TELRISE_ANTWORT_VON:-/dev/tty}    # stdin ist bei „curl … | sudo bash“ das Skript

alter_proxy_suchen() {
    local liste name ordner
    ALTER_PROXY=()
    command -v docker >/dev/null 2>&1 || return 0
    liste=$(docker ps -a --format '{{.Names}}|{{.Label "com.docker.compose.project.working_dir"}}' 2>/dev/null) || return 0
    while IFS='|' read -r name ordner; do
        case "$name" in
            telrise-standort-*|cme-standort-*) ALTER_PROXY+=("$name") ;;
            telrise-rand-*|cme-rand-*) [ "$ordner" = "$TELRISE_ZIEL" ] || ALTER_PROXY+=("$name") ;;
        esac
    done <<<"$liste"
}

alter_proxy_entfernen() {
    local antwort="" c v wg="" projekt portainer=0 ordner=0 volumes=() gesehen
    for c in "${ALTER_PROXY[@]}"; do
        case "$c" in
            *-wg) wg=$c ;;
        esac
        case "$c" in
            telrise-standort-*|cme-standort-*) [ ! -d "$ALTER_PROXY_ORDNER" ] || ordner=1 ;;
            *) portainer=1 ;;
        esac
        # nur Volumes, die der Stack selbst angelegt hat (keine externen)
        projekt=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$c" 2>/dev/null) || projekt=""
        [ -n "$projekt" ] || continue
        while IFS= read -r v; do
            [ -n "$v" ] || continue
            [ "$(docker volume inspect -f '{{index .Labels "com.docker.compose.project"}}' "$v" 2>/dev/null)" = "$projekt" ] || continue
            gesehen=" ${volumes[*]:-} "
            [[ $gesehen == *" $v "* ]] || volumes+=("$v")
        done <<<"$(docker inspect -f '{{range .Mounts}}{{if eq .Type "volume"}}{{println .Name}}{{end}}{{end}}' "$c" 2>/dev/null)"
    done
    meldung ""
    meldung "Auf diesem Server ist schon ein alter Proxy installiert. Er muss weg, bevor der neue starten kann." "An old proxy is already installed on this server. It has to go before the new one can start."
    meldung "Entfernt werden, nicht rückgängig zu machen:" "The following will be removed and cannot be restored:"
    meldung "  Container: ${ALTER_PROXY[*]}" "  Containers: ${ALTER_PROXY[*]}"
    [ "${#volumes[@]}" = 0 ] || meldung "  Volumes: ${volumes[*]}" "  Volumes: ${volumes[*]}"
    [ "$ordner" = 0 ] || meldung "  Ordner: $ALTER_PROXY_ORDNER (Schlüssel und Kopplung)" "  Folder: $ALTER_PROXY_ORDNER (keys and pairing)"
    meldung "  Tunnel telrise-wg des alten Proxys" "  Tunnel telrise-wg of the old proxy"
    meldung "Telefone und Leitungen, die über ihn laufen, sind danach getrennt." "Phones and trunks that use it will then be disconnected."
    meldung "Alten Proxy jetzt entfernen? [j/N]" "Remove the old proxy now? [y/N]"
    if ! { IFS= read -r antwort <"$ANTWORT_VON"; } 2>/dev/null && [ -z "$antwort" ]; then
        fehler "Keine Antwort (kein Terminal?). Nichts geändert; bitte den Befehl in einem Terminal auf dem Server starten." "No answer (no terminal?). Nothing changed; please run the command in a terminal on the server."
    fi
    case "$antwort" in
        j | J | ja | Ja | JA | y | Y | yes | Yes | YES) ;;
        *) fehler "Abgebrochen: Der alte Proxy bleibt, nichts geändert. Der Code gilt weiter, solange der Tab Proxy ihn anzeigt." "Cancelled: the old proxy stays, nothing changed. The code remains valid as long as the Proxy tab shows it." ;;
    esac
    meldung "Entferne den alten Proxy …" "Removing the old proxy …"
    docker stop "${ALTER_PROXY[@]}" >/dev/null || fehler "Der alte Proxy lässt sich nicht anhalten." "The old proxy cannot be stopped."
    # telrise-wg bleibt beim Anhalten stehen. Löschen nur, wenn es den Schlüssel des alten Proxys trägt (wie unser_if in
    # kamailio/wg.sh); wg und nft gibt es nur in seinem Image.
    for wif in telrise-wg cme-wg; do        # cme-wg: Proxy aus cme-web
    if [ -n "$wg" ] && ip link show dev "$wif" >/dev/null 2>&1; then
        docker run --rm --network host --cap-add NET_ADMIN --volumes-from "$wg" --entrypoint sh \
            "$(docker inspect -f '{{.Config.Image}}' "$wg")" -c '
                k=$(wg show "$1" private-key) || exit 1
                for d in private.key vorlaeufig.key; do
                    if [ "$k" = "(none)" ] || { [ -s "/data/wg/$d" ] && [ "$k" = "$(cat "/data/wg/$d")" ]; }; then
                        ip link del "$1" && { nft delete table inet "$1" 2>/dev/null || true; }
                        exit
                    fi
                done
                exit 1' sh "$wif" </dev/null >/dev/null 2>&1 \
            || warnung "Die Schnittstelle $wif gehört nicht zum alten Proxy und bleibt." "The interface $wif does not belong to the old proxy and stays."
    fi
    done
    docker rm "${ALTER_PROXY[@]}" >/dev/null || fehler "Die Container des alten Proxys lassen sich nicht entfernen." "The containers of the old proxy cannot be removed."
    for v in ${volumes[@]+"${volumes[@]}"}; do
        docker volume rm "$v" >/dev/null || warnung "Das Volume $v lässt sich nicht entfernen." "The volume $v cannot be removed."
    done
    [ "$ordner" = 0 ] || rm -rf -- "$ALTER_PROXY_ORDNER"
    ALTER_PROXY=()
    meldung "Alter Proxy entfernt." "Old proxy removed."
    [ "$portainer" = 0 ] || warnung "Der alte Proxy kam aus einem anderen Stack: ihn auch in Portainer löschen, sonst startet er dort wieder." "The old proxy came from another stack: delete it in Portainer as well, otherwise it will start there again."
}

# Neuester Stand auf main mit telrise-kamailio: nur für den Start von wg vor der Kopplung („Zentrale verbindet“). Die
# Version der Zentrale kennt der Proxy erst nach der Kopplung, und install.sh kennt den eigenen Commit nicht (es kommt
# per curl | bash). wg.sh dieses Stands kann den vorläufigen Schlüssel; danach gilt die Version der Zentrale.
standort_startversion() {
    local BILDER=(telrise-kamailio)
    waehle_version
}

standort_compose_adresse() {
    local datei=docker-compose.standort.yml
    [ "$RAND_MODUS" != 1 ] || datei=docker-compose.rand.yml
    if [ -n "$TELRISE_QUELLE" ]; then
        printf '%s/%s/%s' "${TELRISE_QUELLE%/}" "$1" "$datei"
    else
        printf 'https://raw.githubusercontent.com/%s/%s/installation/%s' "$GITHUB_REPO" "$1" "$datei"
    fi
}

rand_traefik_adresse() {
    if [ -n "$TELRISE_QUELLE" ]; then
        printf '%s/%s/rand.yml' "${TELRISE_QUELLE%/}" "$1"
    else
        printf 'https://raw.githubusercontent.com/%s/%s/installation/traefik/rand.yml' "$GITHUB_REPO" "$1"
    fi
}

# Statische Konfiguration von Traefik am Rand nach <TELRISE_ZIEL>/traefik/rand.yml (der Stack bindet sie ein)
rand_traefik_holen() {
    local sha=$1 ziel="$TELRISE_ZIEL/traefik/rand.yml" adresse
    adresse=$(rand_traefik_adresse "$sha")
    mkdir -p "$TELRISE_ZIEL/traefik"
    quelle_holen "$adresse" >"$ziel.neu" || { rm -f "$ziel.neu"; fehler "Traefik-Konfiguration des Proxys (Version ${sha:0:7}) nicht erreichbar ($adresse)." "Traefik configuration of the proxy (version ${sha:0:7}) not reachable ($adresse)."; }
    grep -q '^entryPoints:' "$ziel.neu" || { rm -f "$ziel.neu"; fehler "Unerwarteter Inhalt statt der Traefik-Konfiguration ($adresse)." "Unexpected content instead of the Traefik configuration ($adresse)."; }
    chmod 0644 "$ziel.neu"
    mv "$ziel.neu" "$ziel"
}

# standort_koppeln <zentrale> <code> <pub> [verbindet]: Einmalcode bei der Zentrale gegen Tunneladresse und Token
# tauschen. Mit „verbindet“ ist <zentrale> http://<zentrale_wg_ip>:8091 (durch den Tunnel), der Endpunkt bleibt leer.
# Schreibt <TELRISE_ZIEL>/wg/standort.json (0600) und gibt image_tag der Zentrale aus. 503 (Tunnel der Zentrale startet):
# alle KOPPELN_PAUSE s erneut bis KOPPELN_WARTEN s; jede andere Ablehnung bricht mit der Meldung der Zentrale ab.
# Code und Token gehen nur über stdin bzw. eine Datei (0600), nie in eine Befehlszeile oder die Ausgabe.
standort_koppeln() {
    local zentrale=${1%/} code=$2 pub=$3 modus=${4:-} ordner="$TELRISE_ZIEL/wg" antwort http ende text ca=()
    [ -z "${TELRISE_CA_DATEI:-}" ] || ca=(--cacert "$TELRISE_CA_DATEI")
    install -d -m 0700 "$ordner"
    antwort=$(umask 077; mktemp "$ordner/.koppeln.XXXXXX")
    ende=$((SECONDS + KOPPELN_WARTEN))
    while :; do
        # printf ist eingebaut: Code und Schlüssel erscheinen in keiner Befehlszeile
        http=$(printf '{"code":"%s","wg_pub":"%s"}' "$code" "$pub" \
            | curl -sS -o "$antwort" -w '%{http_code}' -A "$UA" --max-time 30 "${ca[@]}" \
                -H 'Content-Type: application/json' --data-binary @- "$zentrale/client/v1/standort/koppeln") || http=000
        [ "$http" = 503 ] || break
        if [ "$SECONDS" -ge "$ende" ]; then
            rm -f "$antwort"
            fehler "Der Tunnel der Zentrale startet noch, auch nach $KOPPELN_WARTEN s. Bitte install.sh später mit demselben Code erneut starten." "The tunnel of the main site is still starting, even after $KOPPELN_WARTEN s. Please run install.sh again later with the same code."
        fi
        meldung "Tunnel der Zentrale startet noch, neuer Versuch in $KOPPELN_PAUSE s …" "The tunnel of the main site is still starting, trying again in $KOPPELN_PAUSE s …"
        sleep "$KOPPELN_PAUSE"
    done
    if [ "$http" != 200 ]; then
        text=""
        [ "$http" = 000 ] || text=$(python3 -c '
import json, sys
try:
    e = json.load(open(sys.argv[1], encoding="utf-8")).get("error")
except Exception:
    e = None
print(str(e)[:200] if e else "")' "$antwort" 2>/dev/null) || text=""
        rm -f "$antwort"
        case "$http" in
            000) fehler "Die Zentrale $zentrale ist nicht erreichbar." "The main site $zentrale is not reachable." ;;
            429) fehler "Kopplung abgelehnt (HTTP 429): ${text:-zu viele Versuche}. Bitte später erneut versuchen." "Pairing refused (HTTP 429): ${text:-too many attempts}. Please try again later." ;;
            *) fehler "Kopplung abgelehnt (HTTP $http): ${text:-keine Begründung}" "Pairing refused (HTTP $http): ${text:-no reason given}" ;;
        esac
    fi
    python3 - "$antwort" "$ordner" "$zentrale" "$WG_PORT" "$modus" "$TUNNEL_WEB_PORT" <<'PY' || { rm -f "$antwort" "$ordner/.standort.json.tmp"; : >"$ordner/.code-verbraucht"; fehler "Unerwartete Antwort der Zentrale bei der Kopplung. Der Code ist damit verbraucht: bitte in der Zentrale (Karte Standorte bzw. Tab Proxy) einen neuen Code erzeugen und den neuen Befehl ausführen." "Unexpected reply from the main site while pairing. The code is now used up: please create a new code in the main site (Sites card or Proxy tab) and run the new command."; }
import json, os, re, sys
quelle, ordner, zentrale, wg_port, modus, web_port = sys.argv[1:7]
try:
    d = json.load(open(quelle, encoding="utf-8"))
    assert isinstance(d, dict)
except Exception:
    sys.exit(1)
ip = r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}"
if modus == "verbindet":
    endpunkt = ""       # die Zentrale verbindet sich: Peer der Zentrale ohne Endpoint
else:
    endpunkt = d.get("endpunkt") or f"{zentrale.split('://', 1)[1].split(':')[0]}:{wg_port}"
aus = {"zentrale_url": zentrale, "token": d.get("token"), "wg_ip": d.get("wg_ip"), "zentrale_pub": d.get("zentrale_pub"),
       "zentrale_wg_ip": d.get("zentrale_wg_ip"), "endpunkt": endpunkt, "sip_domain": d.get("sip_domain") or ""}
# wie standort_lesen in wg.sh: die Werte gehen dort in Befehle und die WireGuard-Konfiguration
muster = {"token": r"[A-Za-z0-9_-]{32,128}", "wg_ip": ip, "zentrale_pub": r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=",
          "zentrale_wg_ip": ip, "endpunkt": r"[A-Za-z0-9.-]+:[0-9]{1,5}", "sip_domain": r"[A-Za-z0-9.:\[\]-]{0,253}"}
if modus == "verbindet":
    muster["endpunkt"] = r""
if not all(isinstance(aus[k], str) and re.fullmatch(m, aus[k]) for k, m in muster.items()):
    sys.exit(1)
# durch den Tunnel: die Zentrale muss die sein, die wir angesprochen haben, im /24 der eigenen Tunneladresse
if modus == "verbindet" and (zentrale != f"http://{aus['zentrale_wg_ip']}:{web_port}"
                             or aus["wg_ip"].rsplit(".", 1)[0] != aus["zentrale_wg_ip"].rsplit(".", 1)[0]
                             or aus["wg_ip"] == aus["zentrale_wg_ip"]):
    sys.exit(1)
tag = d.get("image_tag") or ""
if not (isinstance(tag, str) and re.fullmatch(r"[A-Za-z0-9._-]{0,128}", tag)):
    sys.exit(1)
tmp = os.path.join(ordner, ".standort.json.tmp")
if os.path.exists(tmp):
    os.unlink(tmp)
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as f:
    json.dump(aus, f, indent=1)
    f.write("\n")
os.replace(tmp, os.path.join(ordner, "standort.json"))
print(tag)
PY
    rm -f "$antwort"
}

# Nicht geheimer Wert aus wg/standort.json (wg_ip, zentrale_wg_ip, sip_domain …), nie der Token
standort_wert() {
    [ "$1" != token ] || fehler "standort_wert: Der Token wird nicht ausgegeben." "standort_wert: the token is never printed."
    python3 -c '
import json, sys
try:
    print(json.load(open(sys.argv[1], encoding="utf-8")).get(sys.argv[2]) or "")
except Exception:
    print("")' "$TELRISE_ZIEL/wg/standort.json" "$1"
}

# Version aus dem letzten Abruf (wg/notruf.json, Feld image_tag); leer, wenn es keinen gibt
abruf_version() {
    python3 -c '
import json, re, sys
try:
    t = json.load(open(sys.argv[1], encoding="utf-8")).get("image_tag") or ""
except Exception:
    t = ""
print(t if isinstance(t, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", t) else "")' "$TELRISE_ZIEL/wg/notruf.json"
}

# .env des Standorts (0600): IMAGE_TAG, IMAGE_PREFIX und mit TELRISE_CA_DATEI auch CA_DATEI neu; alles andere (LAN_IP) bleibt
standort_env() {
    local tag=$1 datei="$TELRISE_ZIEL/.env" neu muster='IMAGE_TAG|IMAGE_PREFIX'
    [ -z "${TELRISE_CA_DATEI:-}" ] || muster="$muster|CA_DATEI"
    neu=$(umask 077; mktemp "$TELRISE_ZIEL/.env.XXXXXX")
    if [ -f "$datei" ]; then
        grep -Ev "^[[:space:]]*(export[[:space:]]+)?($muster)[[:space:]]*=" "$datei" >"$neu" || true
    else
        printf '# Standort-Proxy - geschrieben von install.sh (--standort).\n' >"$neu"
    fi
    env_hat TELRISE_PROJEKT || env_zeile TELRISE_PROJEKT "$PROJEKT" >>"$neu"
    env_zeile IMAGE_PREFIX "$IMAGE_PREFIX" >>"$neu"
    env_zeile IMAGE_TAG "$tag" >>"$neu"
    env_hat TELRISE_REPO || [ -z "${TELRISE_REPO:-}" ] || env_zeile TELRISE_REPO "$TELRISE_REPO" >>"$neu"
    [ -z "${TELRISE_CA_DATEI:-}" ] || env_zeile CA_DATEI /data/wg/ca.pem >>"$neu"
    chmod 0600 "$neu"
    mv "$neu" "$datei"
}

# Steht der Tunnel (Ping an die Zentrale durch telrise-wg) und gelang ein Abruf nach <seit> (Epoche)?
standort_bereit() {
    local zentrale_ip=$1 seit=$2 ok="$TELRISE_ZIEL/wg/abruf.ok"
    compose exec -T wg ping -c 1 -W 2 "$zentrale_ip" >/dev/null 2>&1 || return 1
    [ -f "$ok" ] && [ "$(stat -c %Y "$ok")" -ge "$seit" ]
}

standort_main() {
    protokoll_starten
    # karte: wie die Meldungen vor dem Rand (Karte Standorte ohne Anführungszeichen, Tests prüfen den Wortlaut)
    # in_karte: mit Präposition („in der Karte Standorte“ / „im Tab Rand-Proxy“)
    local was art karte in_karte schalter=--standort
    was=$(w "des Standort-Proxys" "site proxy") art=$(w "Standort-Proxy" "site proxy")
    karte=$(w "Karte Standorte" "Sites card") in_karte=$(w "in der Karte Standorte" "in the Sites card")
    if [ "$RAND_MODUS" = 1 ]; then
        was=$(w "des Proxys" "proxy"); art=$(w "Proxy" "proxy"); karte=$(w "Tab Proxy" "Proxy tab"); in_karte=$(w "im Tab Proxy" "in the Proxy tab"); schalter=--rand
    fi
    sprache_hinweis
    meldung "== Installation $was, $(date -Iseconds) ==" "== Installing the $was, $(date -Iseconds) =="
    local code="" zentrale="" hat_code=0 tag="" name rc pub start ende lan domain zentrale_ip
    local verbindet="" v_pub="" v_ip="" v_zentrale="" v_eigen="" boot hinweis bilder
    local gesehen_st=0 gesehen_rand=0
    while [ $# -gt 0 ]; do
        case "$1" in
            --standort | --rand)
                if [ "$1" = --rand ]; then gesehen_rand=1; else gesehen_st=1; fi
                shift
                # Das nächste Wort ist der Code, auch mit „-“ vorn (token_urlsafe); fehlt er, folgt --zentrale(-verbindet)
                case "${1:-}" in
                    "" | --zentrale | --zentrale-verbindet | --standort | --rand) ;;
                    *) code=$1; hat_code=1; shift ;;
                esac ;;
            --zentrale)
                [ $# -ge 2 ] || fehler "--zentrale braucht die Adresse der Zentrale (https://…)." "--zentrale needs the address of the main site (https://…)."
                zentrale=$2; shift 2 ;;
            --zentrale-verbindet)
                [ $# -ge 2 ] && [ -n "$2" ] || fehler "--zentrale-verbindet braucht <Schlüssel der Zentrale>@<Tunneladresse> (Befehl aus der Karte „Standorte“)." "--zentrale-verbindet needs <key of the main site>@<tunnel address> (command from the “Sites” card)."
                verbindet=$2; shift 2 ;;
            *) fehler "Unbekanntes Argument. Aufruf: install.sh --standort <Code> --zentrale https://<Name der Zentrale> (oder --zentrale-verbindet <Schlüssel>@<Tunneladresse>)" "Unknown argument. Usage: install.sh --standort <code> --zentrale https://<name of the main site> (or --zentrale-verbindet <key>@<tunnel address>)" ;;
        esac
    done
    if [ "$gesehen_st" = 1 ] && [ "$gesehen_rand" = 1 ]; then
        fehler "--standort und --rand schließen sich aus: bitte den Befehl aus der Zentrale unverändert nehmen." "--standort and --rand exclude each other: please use the command from the main site unchanged."
    fi
    if [ -n "$zentrale" ] && [ -n "$verbindet" ]; then
        fehler "--zentrale und --zentrale-verbindet schließen sich aus: bitte den Befehl aus der Zentrale ($karte) unverändert nehmen." "--zentrale and --zentrale-verbindet exclude each other: please use the command from the main site ($karte) unchanged."
    fi
    # Der Rand ist öffentlich, die Zentrale nicht: nur „Zentrale verbindet“
    if [ "$RAND_MODUS" = 1 ] && { [ -n "$zentrale" ] || { [ "$hat_code" = 1 ] && [ -z "$verbindet" ]; }; }; then
        fehler "Der Proxy braucht --zentrale-verbindet <Schlüssel der Zentrale>@<Tunneladresse> (Befehl aus dem Tab „Proxy“ der Zentrale)." "The proxy needs --zentrale-verbindet <key of the main site>@<tunnel address> (command from the “Proxy” tab of the main site)."
    fi
    if [ -n "$verbindet" ]; then
        read -r v_pub v_ip v_zentrale <<<"$(zentrale_verbindet_pruefen "$verbindet")"
        [ -n "$v_zentrale" ] || exit 1
    fi
    if [ -n "$zentrale" ]; then
        [[ $zentrale =~ ^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?/?$ ]] \
            || fehler "--zentrale muss die Adresse der Zentrale mit https:// sein (z. B. https://sip.example.de)." "--zentrale must be the address of the main site with https:// (e.g. https://sip.example.com)."
        zentrale=${zentrale%/}
    fi
    if [ "$hat_code" = 1 ]; then
        [[ $code =~ ^[A-Za-z0-9_-]{16,64}$ ]] \
            || fehler "Ungültiger Code. Bitte den Befehl aus der Karte „Standorte“ der Zentrale vollständig kopieren." "Invalid code. Please copy the complete command from the “Sites” card of the main site."
        [ -n "$zentrale" ] || [ -n "$verbindet" ] || fehler "--zentrale fehlt (https://<Name der Zentrale>)." "--zentrale is missing (https://<name of the main site>)."
    fi

    pruefe_system
    mkdir -p "$TELRISE_ZIEL"
    chmod 0755 "$TELRISE_ZIEL"
    exec 9>"$TELRISE_ZIEL/.install.lock"
    flock -n 9 || fehler "install.sh läuft bereits (Sperre $TELRISE_ZIEL/.install.lock). Bitte das Ende abwarten." "install.sh is already running (lock $TELRISE_ZIEL/.install.lock). Please wait for it to finish."
    if [ "$hat_code" = 0 ] && ! standort_gekoppelt; then
        if [ "$RAND_MODUS" = 1 ]; then
            fehler "Dieser Proxy ist noch nicht gekoppelt: erst koppeln mit install.sh --rand <Code> --zentrale-verbindet <Schlüssel>@<Tunneladresse> (Befehl aus dem Tab „Proxy“ der Zentrale)." "This proxy is not paired yet: pair it first with install.sh --rand <code> --zentrale-verbindet <key>@<tunnel address> (command from the “Proxy” tab of the main site)."
        fi
        fehler "Dieser Standort ist noch nicht gekoppelt: erst koppeln mit install.sh --standort <Code> --zentrale https://<Name der Zentrale> (Code aus der Karte „Standorte“ der Zentrale)." "This site is not paired yet: pair it first with install.sh --standort <code> --zentrale https://<name of the main site> (code from the “Sites” card of the main site)."
    fi
    # Ein liegengebliebener vorläufiger Schlüssel (Abbruch nach der Kopplung) hielte wg auf ihm fest
    rm -f "$TELRISE_ZIEL/wg/vorlaeufig.key" "$TELRISE_ZIEL/wg/.code-verbraucht"
    if standort_gekoppelt; then
        pruefe_ressourcen warnen
    else
        pruefe_ressourcen
    fi
    fremdes_docker              # vor apt-get: bei fremdem Docker nichts installieren
    hilfsprogramme
    if [ "$RAND_MODUS" = 1 ]; then
        PORTS_TCP=("${RAND_PORTS_TCP[@]}")
        PORTS_UDP=("${RAND_PORTS_UDP[@]}")
        PORTS_UDP_BEREICH=("${RAND_PORTS_UDP_BEREICH[@]}")
        EIGENE_PROZESSE+=(traefik prosody lua5.4 lua)
    else
        PORTS_TCP=("${STANDORT_PORTS_TCP[@]}")
        PORTS_UDP=("${STANDORT_PORTS_UDP[@]}")
        PORTS_UDP_BEREICH=("${STANDORT_PORTS_UDP_BEREICH[@]}")
    fi
    if [ "$RAND_MODUS" = 1 ]; then
        alter_proxy_suchen
        if [ "${#ALTER_PROXY[@]}" -gt 0 ]; then
            pruefe_ports            # erst sehen, ob sonst etwas im Weg ist, dann den alten Proxy anfassen
            alter_proxy_entfernen
        fi
    fi
    # Zentrale verbindet: wg lauscht fest auf UDP 51820 (ein eigenes telrise-wg darf dort schon sitzen, ss zeigt für
    # WireGuard im Kernel keinen Prozess); am Rand immer
    if { [ "$RAND_MODUS" = 1 ] || { [ "$hat_code" = 1 ] && [ -n "$verbindet" ]; }; } && ! ip link show dev telrise-wg >/dev/null 2>&1 \
        && ! ip link show dev cme-wg >/dev/null 2>&1; then   # cme-wg: Tunnel einer Installation aus cme-web, wg.sh räumt ihn ab
        PORTS_UDP+=("$WG_PORT")
    fi
    pruefe_ports                # vor der Kopplung: scheitert die Installation hier, bleibt der Code gültig
    docker_installieren
    IMAGE_PREFIX=${IMAGE_PREFIX:-$(env_wert IMAGE_PREFIX)}
    IMAGE_PREFIX=${IMAGE_PREFIX:-$STANDARD_PREFIX}

    pub=$(wg_schluessel "$TELRISE_ZIEL/wg")
    if [ -n "${TELRISE_CA_DATEI:-}" ]; then
        install -m 0644 "$TELRISE_CA_DATEI" "$TELRISE_ZIEL/wg/ca.pem"
    fi
    if [ "$hat_code" = 1 ] && [ -n "$verbindet" ]; then
        # Zentrale verbindet: vorläufiger Schlüssel aus dem Code, nur wg starten, auf die Zentrale warten
        v_eigen=$(printf '%s\n' "$code" | vorlaeufiger_schluessel "$TELRISE_ZIEL/wg")
        # schon gekoppelt: alten Stand erst nach erfolgreicher Kopplung ersetzen (sonst zurücklegen)
        if standort_gekoppelt; then standort_sichern; fi
        standort_vorlaeufig_json "$v_ip" "$v_pub" "$v_zentrale"
        boot=$(standort_startversion)
        standort_env "$boot"
        compose_holen "$boot" "$(standort_compose_adresse "$boot")"
        meldung "Starte den Tunnel (Version ${boot:0:7}), Tunneladresse $v_ip, UDP $WG_PORT …" "Starting the tunnel (version ${boot:0:7}), tunnel address $v_ip, UDP $WG_PORT …"
        proxy_images_laden wg || fehler "Das Image für den Tunnel lässt sich nicht laden." "The image for the tunnel cannot be downloaded."
        start=$(date +%s)
        # immer frisch erzeugen: neue Version, neue standort.json, vorläufiger Schlüssel sofort aktiv
        compose up -d --no-deps --force-recreate wg || fehler "Der Tunnel lässt sich nicht starten ('docker compose -p $PROJEKT logs wg' zeigt den Grund)." "The tunnel cannot be started ('docker compose -p $PROJEKT logs wg' shows the reason)."
        meldung "Warte, bis die Zentrale den Tunnel aufbaut (höchstens $HANDSHAKE_WARTEN s) …" "Waiting for the main site to establish the tunnel (at most $HANDSHAKE_WARTEN s) …"
        ende=$((SECONDS + HANDSHAKE_WARTEN))
        until handshake_da "$v_pub" "$start" "$v_eigen"; do
            if [ "$SECONDS" -ge "$ende" ]; then
                fehler "Die Zentrale hat den Tunnel nicht aufgebaut: Adresse $in_karte und UDP 51820 zum Proxy prüfen. Der Code gilt weiter, solange die Karte ihn anzeigt; dann install.sh mit demselben Befehl erneut starten. Protokoll: docker compose -p $PROJEKT logs wg" "The main site did not establish the tunnel: check the address $in_karte and UDP 51820 to the proxy. The code remains valid as long as it is shown there; then run install.sh again with the same command. Log: docker compose -p $PROJEKT logs wg"
            fi
            sleep "$HANDSHAKE_PAUSE"
        done
        zentrale="http://$v_zentrale:$TUNNEL_WEB_PORT"
        meldung "Tunnel steht. Kopple durch den Tunnel ($zentrale) …" "Tunnel is up. Pairing through the tunnel ($zentrale) …"
        tag=$(standort_koppeln "$zentrale" "$code" "$pub" verbindet)
        code=""
        standort_sicherung_weg          # neue Kopplung gilt, der alte Token nicht mehr
        rm -f "$TELRISE_ZIEL/wg/vorlaeufig.key"    # wg wechselt im nächsten Takt (≤ 10 s) auf private.key
        meldung "Gekoppelt: Tunneladresse $(standort_wert wg_ip), Zentrale $(standort_wert zentrale_wg_ip)." "Paired: tunnel address $(standort_wert wg_ip), main site $(standort_wert zentrale_wg_ip)."
        [ -n "$tag" ] || fehler "Die Zentrale nennt keine Version (IMAGE_TAG). Bitte an der Zentrale prüfen." "The main site does not state a version (IMAGE_TAG). Please check there."
    elif [ "$hat_code" = 1 ]; then
        meldung "Kopple mit der Zentrale $zentrale …" "Pairing with the main site $zentrale …"
        tag=$(standort_koppeln "$zentrale" "$code" "$pub")
        code=""
        meldung "Gekoppelt: Tunneladresse $(standort_wert wg_ip), Zentrale $(standort_wert zentrale_wg_ip)." "Paired: tunnel address $(standort_wert wg_ip), main site $(standort_wert zentrale_wg_ip)."
        [ -n "$tag" ] || tag=$(env_wert IMAGE_TAG)
        [ -n "$tag" ] || fehler "Die Zentrale nennt keine Version (IMAGE_TAG). Bitte an der Zentrale prüfen." "The main site does not state a version (IMAGE_TAG). Please check there."
    else
        tag=$(abruf_version)
        [ -n "$tag" ] || tag=$(env_wert IMAGE_TAG)
        [ -n "$tag" ] || fehler "Keine Version bekannt: bitte neu koppeln (Code aus der Karte „Standorte“ der Zentrale)." "No version known: please pair again (code from the “Sites” card of the main site)."
        meldung "Vorhandene Kopplung, Version der Zentrale: ${tag:0:7}" "Existing pairing, version of the main site: ${tag:0:7}"
    fi
    standort_env "$tag"         # gleich nach der Kopplung: ein erneuter Aufruf ohne Code kennt dann die Version
    bilder=(telrise-kamailio telrise-rtpengine)
    if [ "$RAND_MODUS" = 1 ]; then bilder+=(telrise-push-relay); else bilder+=(telrise); fi   # telrise: Dienst cisco
    for name in "${bilder[@]}"; do
        rc=0
        bild_da "$name" "$tag" || rc=$?
        [ "$rc" != 2 ] || fehler "Registry $IMAGE_PREFIX nicht erreichbar ($REGISTRY_FEHLER bei $name:${tag:0:7}). Später erneut versuchen." "Registry $IMAGE_PREFIX not reachable ($REGISTRY_FEHLER for $name:${tag:0:7}). Try again later."
        [ "$rc" != 1 ] || fehler "Das Image $name:${tag:0:7} gibt es nicht unter $IMAGE_PREFIX. Läuft an der Zentrale eine veröffentlichte Version?" "The image $name:${tag:0:7} does not exist under $IMAGE_PREFIX. Is the main site running a published version?"
    done
    compose_holen "$tag" "$(standort_compose_adresse "$tag")"
    [ "$RAND_MODUS" != 1 ] || rand_traefik_holen "$tag"
    meldung "$art in $TELRISE_ZIEL, Version ${tag:0:7}" "Installed the $art in $TELRISE_ZIEL, version ${tag:0:7}"

    meldung "Lade die Images …" "Downloading the images …"
    proxy_images_laden || fehler "Die Images lassen sich nicht laden." "The images cannot be downloaded."
    start=$(date +%s)
    meldung "Starte den $art …" "Starting the $art …"
    compose up -d --remove-orphans || fehler "Der $art lässt sich nicht starten ('docker compose -p $PROJEKT ps' zeigt den Stand)." "The $art cannot be started ('docker compose -p $PROJEKT ps' shows the state)."
    zentrale_ip=$(standort_wert zentrale_wg_ip)
    if [ -z "$(standort_wert endpunkt)" ]; then
        hinweis=$(w "Die Zentrale baut den Tunnel auf: Adresse $in_karte und UDP 51820 zum Proxy prüfen." \
            "The main site establishes the tunnel: check the address $in_karte and UDP 51820 to the proxy.")
    else
        hinweis=$(w "An der Zentrale muss UDP 51820 von außen erreichbar sein." "UDP 51820 must be reachable from outside at the main site.")
    fi
    meldung "Warte auf den Tunnel zur Zentrale ($zentrale_ip) und den ersten Abruf (höchstens $STANDORT_WARTEN s) …" "Waiting for the tunnel to the main site ($zentrale_ip) and the first data download (at most $STANDORT_WARTEN s) …"
    ende=$((SECONDS + STANDORT_WARTEN))
    until standort_bereit "$zentrale_ip" "$start"; do
        if [ "$SECONDS" -ge "$ende" ]; then
            fehler "Der Tunnel zur Zentrale steht nicht (kein Ping an $zentrale_ip oder kein Abruf der Standortdaten). $hinweis Protokoll: docker compose -p $PROJEKT logs wg. Ein erneuter Aufruf von install.sh $schalter repariert." "The tunnel to the main site is not up (no ping to $zentrale_ip or no download of the site data). $hinweis Log: docker compose -p $PROJEKT logs wg. Running install.sh $schalter again repairs it."
        fi
        sleep "$STANDORT_PAUSE"
    done

    if [ "$RAND_MODUS" = 1 ]; then
        lan=$(env_wert RAND_OEFFENTLICH)
        [ -n "$lan" ] || lan=$(host_ip)
        meldung ""
        meldung "Der Proxy läuft, der Tunnel zur Zentrale steht." "The proxy is running, the tunnel to the main site is up."
        meldung "Von außen erreichbar sein müssen: TCP 80, 443, 5060, 5061 und UDP 5060, 51820, 40000-40199 an $lan." "Must be reachable from outside: TCP 80, 443, 5060, 5061 and UDP 5060, 51820, 40000-40199 at $lan."
        meldung "  Protokoll dieser Installation: $TELRISE_LOG" "  Log of this installation: $TELRISE_LOG"
        return 0
    fi
    lan=$(env_wert LAN_IP)
    [ -n "$lan" ] || lan=$(host_ip)
    domain=$(standort_wert sip_domain)
    meldung ""
    meldung "Der Standort-Proxy läuft, der Tunnel zur Zentrale steht." "The site proxy is running, the tunnel to the main site is up."
    meldung "Telefone am Standort: Server $lan:5060, Domain ${domain:-wie an der Zentrale}, Zugangsdaten wie an der Zentrale." "Phones at the site: server $lan:5060, domain ${domain:-as at the main site}, credentials as at the main site."
    meldung "Cisco-Telefone am Standort: DHCP-Option 150 = $lan (dafür TCP 6970 und UDP 69 frei lassen)." "Cisco phones at the site: DHCP option 150 = $lan (keep TCP 6970 and UDP 69 free for this)."
    meldung "  Protokoll dieser Installation: $TELRISE_LOG" "  Log of this installation: $TELRISE_LOG"
}

NUR_ERLAUBT=(pruefe_system pruefe_ressourcen pruefe_ports waehle_version schreibe_env einmal_passwort freies_netz
             host_ip env_wert version_schreiben compose_holen traefik_holen einmal_passwort_ablegen docker_installieren hilfsprogramme
             zweitserver_koppeln wg_schluessel standort_compose_adresse standort_koppeln vorlaeufiger_schluessel rand_traefik_holen)

if [ "${1:-}" = --nur ]; then
    f=${2:-}
    for erlaubt in "${NUR_ERLAUBT[@]}"; do
        if [ "$f" = "$erlaubt" ]; then
            shift 2
            "$f" "$@"
            exit 0
        fi
    done
    fehler "Unbekannte Funktion: $f" "Unknown function: $f"
fi
if [ "$STANDORT_MODUS" = 1 ]; then
    standort_main "$@"
else
    main "$@"
fi
