"""Installationsskript installation/install.sh: einzelne Schritte über `bash install.sh --nur <funktion>`.
Start: tests/run.sh test_install_sh
Ohne Netz und ohne Docker: ip, ss, df, uname, curl und docker sind Attrappen im PATH."""
import json, os, re, shutil, stat, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import agent

SKRIPT = ROOT / "installation" / "install.sh"
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
TMP = Path(tempfile.mkdtemp())
ATTRAPPEN = TMP / "bin"
ATTRAPPEN.mkdir()


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def attrappe(name, inhalt):
    p = ATTRAPPEN / name
    p.write_text("#!/bin/bash\n" + inhalt)
    p.chmod(0o755)


def lauf(*args, **umgebung):
    env = {"PATH": f"{ATTRAPPEN}:/usr/local/bin:/usr/bin:/bin", "HOME": str(TMP), "TELRISE_SPRACHE": "de", "TELRISE_PRUEFUNG_ARCH": "0",
           "TELRISE_ZIEL": str(TMP / "ziel")}
    env.update({k: str(v) for k, v in umgebung.items()})
    return subprocess.run(["bash", str(SKRIPT), "--nur", *args], capture_output=True, text=True, env=env, timeout=60)


# --- pruefe_system -------------------------------------------------------------------------------------------
def os_release(id_, ver, name):
    p = TMP / f"os-{id_}-{ver}"
    p.write_text(f'PRETTY_NAME="{name}"\nNAME="{name}"\nVERSION_ID="{ver}"\nID={id_}\n')
    return p


for id_, ver in (("debian", "12"), ("debian", "13"), ("ubuntu", "22.04"), ("ubuntu", "24.04")):
    r = lauf("pruefe_system", TELRISE_OS_RELEASE=os_release(id_, ver, f"{id_} {ver}"))
    check(r.returncode == 0, f"pruefe_system: {id_} {ver} unterstützt ({r.stderr.strip()})")
for id_, ver, name in (("debian", "11", "Debian GNU/Linux 11 (bullseye)"), ("alpine", "3.19.1", "Alpine Linux v3.19"),
                       ("ubuntu", "20.04", "Ubuntu 20.04.6 LTS")):
    r = lauf("pruefe_system", TELRISE_OS_RELEASE=os_release(id_, ver, name))
    check(r.returncode != 0 and f"{name} wird nicht unterstützt" in r.stderr, f"pruefe_system: {name} abgelehnt")
r = lauf("pruefe_system", TELRISE_OS_RELEASE=TMP / "gibtsnicht")
check(r.returncode != 0 and "unbekanntes System" in r.stderr, "pruefe_system: ohne os-release abgelehnt")

deb12 = os_release("debian", "12", "Debian GNU/Linux 12 (bookworm)")
attrappe("uname", 'echo "${UNAME_M:-x86_64}"\n')
r = lauf("pruefe_system", TELRISE_OS_RELEASE=deb12, TELRISE_PRUEFUNG_ARCH=1, UNAME_M="aarch64")
check(r.returncode != 0 and "x86-64" in r.stderr, "pruefe_system: arm64 abgelehnt")
r = lauf("pruefe_system", TELRISE_OS_RELEASE=deb12, TELRISE_PRUEFUNG_ARCH=1, UNAME_M="x86_64")
check(r.returncode == 0, "pruefe_system: x86-64 angenommen")
r = lauf("pruefe_system", TELRISE_OS_RELEASE=deb12, UNAME_M="aarch64")
check(r.returncode == 0, "pruefe_system: TELRISE_PRUEFUNG_ARCH=0 schaltet die Prüfung ab")

# --- pruefe_ressourcen ---------------------------------------------------------------------------------------
attrappe("df", 'echo "Filesystem 1024-blocks Used Available Capacity Mounted on"\n'
               'echo "/dev/sda1 50000000 1000 ${DF_FREI:-20000000} 1% /"\n')


def meminfo(kb):
    p = TMP / f"meminfo-{kb}"
    p.write_text(f"MemTotal:       {kb} kB\nMemFree:          100000 kB\n")
    return p


r = lauf("pruefe_ressourcen", TELRISE_MEMINFO=meminfo(2014000))
check(r.returncode == 0, f"pruefe_ressourcen: 2 GB und 20 GB frei ok ({r.stderr.strip()})")
r = lauf("pruefe_ressourcen", TELRISE_MEMINFO=meminfo(1015000))
check(r.returncode != 0 and "Arbeitsspeicher" in r.stderr, "pruefe_ressourcen: 1 GB abgelehnt")
r = lauf("pruefe_ressourcen", TELRISE_MEMINFO=meminfo(4000000), DF_FREI=5000000)
check(r.returncode != 0 and "Zu wenig Platz" in r.stderr, "pruefe_ressourcen: 5 GB frei abgelehnt")

# --- pruefe_ports --------------------------------------------------------------------------------------------
# ss -Hlntp / -Hlnup: Zeilen aus SS_TCP / SS_UDP (Dateien); docker ps: Anlage läuft, wenn DOCKER_PS gesetzt
attrappe("ss", 'case "$1" in *t*) f="$SS_TCP" ;; *) f="$SS_UDP" ;; esac\n'
               '[ -n "$SS_RC" ] && { echo "ss: invalid option -- H"; exit "$SS_RC"; }\n[ -n "$f" ] && cat "$f"\nexit 0\n')
attrappe("docker", 'echo "$*" >>"${DOCKER_LOG:-/dev/null}"\n'
                   'case "$1" in ps) echo "${DOCKER_PS:-}" ;; esac\nexit 0\n')


def ss(name, zeilen):
    p = TMP / f"ss-{name}"
    p.write_text("".join(z + "\n" for z in zeilen))
    return p


tcp_frei = ss("tcp-frei", ['LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=500,fd=3))',
                           'LISTEN 0 128 [::]:22 [::]:* users:(("sshd",pid=500,fd=4))'])
udp_frei = ss("udp-frei", ['UNCONN 0 0 0.0.0.0:68 0.0.0.0:* users:(("dhclient",pid=400,fd=6))'])
r = lauf("pruefe_ports", SS_TCP=tcp_frei, SS_UDP=udp_frei)
check(r.returncode == 0, f"pruefe_ports: SSH und DHCP stören nicht ({r.stderr.strip()})")

tcp_nginx = ss("tcp-nginx", ['LISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=900,fd=6),("nginx",pid=901,fd=6))',
                             'LISTEN 0 511 [::]:8080 [::]:* users:(("java",pid=77,fd=9))'])
udp_rtp = ss("udp-rtp", ['UNCONN 0 0 192.168.10.5:40100 0.0.0.0:* users:(("rtpengine",pid=1200,fd=30))'])
r = lauf("pruefe_ports", SS_TCP=tcp_nginx, SS_UDP=udp_rtp)
check(r.returncode != 0, "pruefe_ports: belegte Ports → Abbruch")
for t in ("TCP 443 (nginx)", "TCP 8080 (java)", "UDP 40100 (rtpengine)", "Ports belegt"):
    check(t in r.stderr, f"pruefe_ports: Meldung nennt {t}")

udp_5067 = ss("udp-5067", ['UNCONN 0 0 0.0.0.0:5067 0.0.0.0:* users:(("asterisk",pid=600,fd=9))'])
r = lauf("pruefe_ports", SS_TCP=tcp_frei, SS_UDP=udp_5067)
check(r.returncode != 0 and "UDP 5067 (asterisk)" in r.stderr, "pruefe_ports: UDP 5067 (SIP von außen) belegt → Abbruch")
udp_v6 = ss("udp-v6", ['UNCONN 0 0 [::]:5060 [::]:* users:(("baresip",pid=601,fd=9))'])
r = lauf("pruefe_ports", SS_TCP=tcp_frei, SS_UDP=udp_v6)
check(r.returncode != 0 and "UDP 5060 (baresip)" in r.stderr, "pruefe_ports: UDP über IPv6 erkannt")
r = lauf("pruefe_ports", SS_TCP=tcp_frei, SS_UDP=udp_frei, SS_RC=1)
check(r.returncode != 0 and "Portprüfung (TCP) gescheitert" in r.stderr and "Ports frei" not in r.stderr,
      "pruefe_ports: ss scheitert → Abbruch statt „Ports frei“")

# Zweiter Lauf: Anlage läuft, ihre Prozesse sitzen auf den Ports
tcp_80 = ss("tcp-80", ['LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("apache2",pid=800,fd=4))'])
r = lauf("pruefe_ports", SS_TCP=tcp_80, SS_UDP=udp_frei)
check(r.returncode != 0 and "TCP 80 (apache2)" in r.stderr, "pruefe_ports: Port 80 belegt → Abbruch")
tcp_anlage = ss("tcp-anlage", ['LISTEN 0 4096 0.0.0.0:80 0.0.0.0:* users:(("docker-proxy",pid=2999,fd=4))',
                               'LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("docker-proxy",pid=2998,fd=4))',
                               'LISTEN 0 4096 192.168.10.5:8080 0.0.0.0:* users:(("docker-proxy",pid=3000,fd=4))',
                               'LISTEN 0 128 192.168.10.5:5062 0.0.0.0:* users:(("kamailio",pid=3100,fd=8))',
                               'LISTEN 0 128 127.0.0.1:8092 0.0.0.0:* users:(("python3",pid=3200,fd=3))'])
udp_anlage = ss("udp-anlage", ['UNCONN 0 0 192.168.10.5:5062 0.0.0.0:* users:(("kamailio",pid=3100,fd=7))',
                               'UNCONN 0 0 192.168.10.5:40000 0.0.0.0:* users:(("rtpengine",pid=3300,fd=40))'])
r = lauf("pruefe_ports", SS_TCP=tcp_anlage, SS_UDP=udp_anlage, DOCKER_PS="0123456789ab")
check(r.returncode == 0, f"pruefe_ports: zweiter Lauf, Ports der Anlage ok ({r.stderr.strip()})")
r = lauf("pruefe_ports", SS_TCP=tcp_anlage, SS_UDP=udp_anlage)
check(r.returncode != 0 and "UDP 5062 (kamailio)" in r.stderr, "pruefe_ports: ohne laufende Anlage zählt kamailio als fremd")
r = lauf("pruefe_ports", SS_TCP=tcp_nginx, SS_UDP=udp_anlage, DOCKER_PS="0123456789ab")
check(r.returncode != 0 and "TCP 443 (nginx)" in r.stderr, "pruefe_ports: fremder Prozess auch beim zweiten Lauf")

# Port 5080 (Leitungen) gehört Kamailio, TCP und UDP (Task 6b)
for proto in ("TCP", "UDP"):
    belegt = ss(f"{proto}-5080", [f'LISTEN 0 4096 0.0.0.0:5080 0.0.0.0:* users:(("baresip",pid=700,fd=4))'])
    r = lauf("pruefe_ports", **({"SS_TCP": belegt, "SS_UDP": udp_frei} if proto == "TCP" else {"SS_TCP": tcp_frei, "SS_UDP": belegt}))
    check(r.returncode != 0 and f"{proto} 5080 (baresip)" in r.stderr, f"pruefe_ports: {proto} 5080 belegt → Abbruch")
k5080 = ss("tcp-5080-kamailio", ['LISTEN 0 128 192.168.10.5:5080 0.0.0.0:* users:(("kamailio",pid=3100,fd=9))'])
r = lauf("pruefe_ports", SS_TCP=k5080, SS_UDP=udp_frei, DOCKER_PS="0123456789ab")
check(r.returncode == 0, f"pruefe_ports: zweiter Lauf, Kamailio auf TCP 5080 ok ({r.stderr.strip()})")
sh_text = (ROOT / "installation/install.sh").read_text()
check("TCP/UDP 5080" in sh_text and "UDP 5080," not in sh_text.replace("TCP/UDP 5080", ""), "Hinweis am Ende: TCP/UDP 5080")

# WEB_PORT (Umgebung oder .env) statt 8080
tcp_8080 = ss("tcp-8080", ['LISTEN 0 511 [::]:8080 [::]:* users:(("java",pid=77,fd=9))'])
tcp_9000 = ss("tcp-9000", ['LISTEN 0 511 [::]:9000 [::]:* users:(("java",pid=77,fd=9))'])
r = lauf("pruefe_ports", SS_TCP=tcp_8080, SS_UDP=udp_frei, WEB_PORT=9000)
check(r.returncode == 0, f"pruefe_ports: WEB_PORT=9000, 8080 darf belegt sein ({r.stderr.strip()})")
r = lauf("pruefe_ports", SS_TCP=tcp_9000, SS_UDP=udp_frei, WEB_PORT=9000)
check(r.returncode != 0 and "TCP 9000 (java)" in r.stderr, "pruefe_ports: WEB_PORT=9000 belegt → Abbruch")
mit_port = TMP / "ziel-port"
mit_port.mkdir()
(mit_port / ".env").write_text("WEB_PORT=9000\n")
r = lauf("pruefe_ports", SS_TCP=tcp_9000, SS_UDP=udp_frei, TELRISE_ZIEL=mit_port)
check(r.returncode != 0 and "TCP 9000 (java)" in r.stderr, "pruefe_ports: WEB_PORT aus .env")
r = lauf("pruefe_ports", SS_TCP=tcp_8080, SS_UDP=udp_frei, TELRISE_ZIEL=mit_port)
check(r.returncode == 0, "pruefe_ports: WEB_PORT aus .env, 8080 frei für anderes")
r = lauf("pruefe_ports", SS_TCP=tcp_9000, SS_UDP=udp_frei, TELRISE_ZIEL=mit_port, WEB_PORT=8080)
check(r.returncode != 0 and "TCP 9000" in r.stderr, "pruefe_ports: .env geht vor der Umgebung (die ändert .env nicht)")
r = lauf("pruefe_ports", SS_TCP=tcp_frei, SS_UDP=udp_frei, WEB_PORT="80x")
check(r.returncode != 0 and "WEB_PORT" in r.stderr, "pruefe_ports: ungültiger WEB_PORT abgelehnt")

# 127.0.0.1:8091 (telrise für Standort-Proxys durch den Tunnel) veröffentlicht web immer, auch ohne Standorte
tcp_8091 = ss("tcp-8091", ['LISTEN 0 511 127.0.0.1:8091 0.0.0.0:* users:(("node",pid=88,fd=9))'])
r = lauf("pruefe_ports", SS_TCP=tcp_8091, SS_UDP=udp_frei)
check(r.returncode != 0 and "TCP 8091 (node)" in r.stderr and "127.0.0.1:8091" in r.stderr and "Standort" in r.stderr,
      f"pruefe_ports: 127.0.0.1:8091 belegt → Abbruch mit Erklärung ({r.stderr.strip()})")
r = lauf("pruefe_ports", SS_TCP=ss("tcp-8091-dp", ['LISTEN 0 4096 127.0.0.1:8091 0.0.0.0:* users:(("docker-proxy",pid=3001,fd=4))']),
         SS_UDP=udp_frei, DOCKER_PS="0123456789ab")
check(r.returncode == 0, f"pruefe_ports: zweiter Lauf, docker-proxy auf 8091 ok ({r.stderr.strip()})")

# --- host_ip, freies_netz ------------------------------------------------------------------------------------
attrappe("ip", 'case "$*" in\n'
               '  "-4 route get 1.1.1.1") [ -n "$IP_GET" ] && echo "$IP_GET" ;;\n'
               '  "-4 route show") [ -n "$IP_ROUTEN" ] && cat "$IP_ROUTEN" ;;\n'
               '  "-4 -o addr show") [ -n "$IP_ADR" ] && cat "$IP_ADR" ;;\n'
               '  "link show dev telrise-wg") [ -n "$TELRISE_WG_DA" ] || exit 1 ;;\n'
               '  "link show dev cme-wg") [ -n "$CME_WG_DA" ] || exit 1 ;;\n'
               'esac\nexit 0\n')
r = lauf("host_ip", IP_GET="1.1.1.1 via 192.168.10.1 dev eth0 src 192.168.10.5 uid 0")
check(r.returncode == 0 and r.stdout.strip() == "192.168.10.5", f"host_ip: Quelladresse der Standardroute ({r.stdout!r})")
r = lauf("host_ip", IP_GET="")
check(r.returncode != 0 and "Standardroute" in r.stderr, "host_ip: ohne Route Abbruch")


def datei(name, text):
    p = TMP / name
    p.write_text(text)
    return p


routen = datei("routen", "default via 192.168.10.1 dev eth0 proto dhcp src 192.168.10.5 metric 100\n"
                         "172.17.0.0/16 dev docker0 proto kernel scope link src 172.17.0.1 linkdown\n"
                         "172.30.0.0/24 dev br-1 proto kernel scope link src 172.30.0.1\n"
                         "172.30.1.0/24 dev br-2 proto kernel scope link src 172.30.1.1 linkdown\n"
                         "192.168.10.0/24 dev eth0 proto kernel scope link src 192.168.10.5\n")
adr = datei("adr", "1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever\n"
                   "2: eth0    inet 192.168.10.5/24 brd 192.168.10.255 scope global eth0\n"
                   "7: wg0    inet 172.30.2.5/24 scope global wg0\n")
r = lauf("freies_netz", IP_ROUTEN=routen, IP_ADR=adr)
check(r.returncode == 0 and r.stdout.strip() == "172.30.3", f"freies_netz: 172.30.0–2 belegt → 172.30.3 ({r.stdout!r})")
r = lauf("freies_netz", IP_ROUTEN=datei("routen-leer", "default via 10.0.0.1 dev eth0\n"), IP_ADR=datei("adr-leer", ""))
check(r.stdout.strip() == "172.30.0", "freies_netz: Standardroute belegt nichts")
r = lauf("freies_netz", IP_ROUTEN=datei("routen-23", "172.30.0.0/23 dev br-a\nunreachable 172.30.2.0/24\n"),
         IP_ADR=datei("adr-leer", ""))
check(r.stdout.strip() == "172.30.3", "freies_netz: /23-Netz belegt zwei, unreachable-Route zählt mit")
r = lauf("freies_netz", IP_ROUTEN=datei("routen-16", "172.30.0.0/16 dev br-b\n"), IP_ADR=datei("adr-leer", ""))
check(r.returncode != 0 and "Kein freies Netz" in r.stderr, "freies_netz: 172.30.0.0/16 belegt alles")

# --- schreibe_env --------------------------------------------------------------------------------------------
ziel = TMP / "ziel"
SHA1 = "1" * 40
SHA2 = "2" * 40
r = lauf("schreibe_env", SHA1, "192.168.10.5", "172.30.3", IMAGE_PREFIX="ghcr.io/twiederh")
check(r.returncode == 0, f"schreibe_env: erster Lauf ({r.stderr.strip()})")
env_datei = ziel / ".env"
check(stat.S_IMODE(env_datei.stat().st_mode) == 0o600, "schreibe_env: Rechte 0600")
werte = agent.env_lesen(env_datei)
for k, v in (("IMAGE_TAG", SHA1), ("HOST_IP", "192.168.10.5"), ("NETZ", "172.30.3"), ("SIP_DOMAIN", "192.168.10.5"),
             ("WEB_PORT", "8080"), ("COMPOSE_PROFILES", ""), ("IMAGE_PREFIX", "ghcr.io/twiederh"),
             ("TELRISE_ZIEL", str(ziel))):
    check(werte.get(k) == v, f"schreibe_env: {k}={v!r} ({werte.get(k)!r})")
geheim = {k: werte.get(k, "") for k in ("AMI_SECRET", "TELRISE_SECRET_KEY", "AGENT_TOKEN", "ARI_PASS")}
for k, v in geheim.items():
    check(re.fullmatch(r"[0-9a-f]{64}", v) is not None, f"schreibe_env: {k} 64 Hex-Zeichen")
check(len(set(geheim.values())) == 4, "schreibe_env: Geheimnisse verschieden")
check("TELRISE_WEB_PASS" not in werte, "schreibe_env: kein TELRISE_WEB_PASS (Einmal-Passwort-Anmeldung)")
check("TRAEFIK_IMAGE" not in werte, "schreibe_env: ohne TRAEFIK_IMAGE kein Eintrag (Compose nimmt das feste Tag)")
# Compose verlangt diese Werte (${…:?}); alle da
compose = (ROOT / "installation" / "docker-compose.yml").read_text()
for k in sorted(set(re.findall(r"\$\{([A-Z_]+):\?", compose))):
    check(werte.get(k), f"schreibe_env: Pflichtwert {k} der Compose-Datei gesetzt")

# Zweiter Lauf: Agent hat inzwischen Werte gesetzt (auch mit Hochkommas), ein Schlüssel fehlt
agent.env_setzen(env_datei, {"SMTP_PASSWORD": "ge heim$#x", "COMPOSE_PROFILES": "sprache", "IMAGE_TAG": SHA2})
text = env_datei.read_text()
env_datei.write_text("\n".join(z for z in text.splitlines() if not z.startswith("AGENT_TOKEN=")))  # ohne \n am Ende
env_datei.chmod(0o644)
vorher = agent.env_lesen(env_datei)
r = lauf("schreibe_env", "3" * 40, "10.9.9.9", "172.30.9", IMAGE_PREFIX="ghcr.io/twiederh")
check(r.returncode == 0, f"schreibe_env: zweiter Lauf ({r.stderr.strip()})")
nachher = agent.env_lesen(env_datei)
check(all(nachher[k] == v for k, v in vorher.items()), "schreibe_env: vorhandene Werte unverändert")
check(nachher["IMAGE_TAG"] == SHA2 and nachher["HOST_IP"] == "192.168.10.5" and nachher["NETZ"] == "172.30.3",
      "schreibe_env: IMAGE_TAG, HOST_IP, NETZ nicht überschrieben")
check(nachher["SMTP_PASSWORD"] == "ge heim$#x", "schreibe_env: Wert in Hochkommas bleibt")
check(re.fullmatch(r"[0-9a-f]{64}", nachher.get("AGENT_TOKEN", "")) is not None, "schreibe_env: fehlender Schlüssel ergänzt")
zeilen = [z.split("=", 1)[0] for z in env_datei.read_text().splitlines() if "=" in z and not z.startswith("#")]
check(len(zeilen) == len(set(zeilen)), "schreibe_env: kein Schlüssel doppelt")
check(stat.S_IMODE(env_datei.stat().st_mode) == 0o600, "schreibe_env: Rechte wieder 0600")
r = lauf("env_wert", "SMTP_PASSWORD")
check(r.stdout == "ge heim$#x", f"env_wert liest Werte des Agent ({r.stdout!r})")
r = lauf("env_wert", "COMPOSE_PROFILES")
check(r.stdout == "sprache", "env_wert: COMPOSE_PROFILES")
r = lauf("schreibe_env", SHA1, "192.168.10.5", "172.30.3", TELRISE_ZIEL=TMP / "traefik-bild",
         TRAEFIK_IMAGE="172.28.250.2:5000/traefik:v3.7.23")
check(r.returncode == 0 and agent.env_lesen(TMP / "traefik-bild" / ".env").get("TRAEFIK_IMAGE")
      == "172.28.250.2:5000/traefik:v3.7.23", "schreibe_env: TRAEFIK_IMAGE (Testhilfe) landet in .env")
r = lauf("schreibe_env", SHA1, "192.168.10.5", "172.30.3", TELRISE_ZIEL=TMP / "traefik-bild", TRAEFIK_IMAGE="anderes:1")
check(agent.env_lesen(TMP / "traefik-bild" / ".env").get("TRAEFIK_IMAGE") == "172.28.250.2:5000/traefik:v3.7.23",
      "schreibe_env: vorhandenes TRAEFIK_IMAGE bleibt")
r = lauf("schreibe_env", "", "", "", TELRISE_ZIEL=TMP / "leer")
check(r.returncode != 0 and not (TMP / "leer" / ".env").exists(), "schreibe_env: ohne IMAGE_TAG keine halbe .env")

# --- version_schreiben, compose_holen ------------------------------------------------------------------------
r = lauf("version_schreiben", SHA1)
zeilen = (ziel / "version").read_text().split("\n")
check(r.returncode == 0 and zeilen[0] == SHA1 and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d", zeilen[1])
      and zeilen[2] == "", f"version: \"<sha>\\n<Zeit>\\n\" wie im Agent ({zeilen!r})")
lauf("version_schreiben", SHA2)
check((ziel / "version").read_text().startswith(SHA1), "version: zweiter Lauf lässt sie stehen")

quelle = TMP / "quelle"
(quelle / SHA1).mkdir(parents=True)
(quelle / SHA1 / "docker-compose.yml").write_text("name: cme\nservices:\n  web: {}\n")
r = lauf("compose_holen", SHA1, TELRISE_QUELLE=quelle)
check(r.returncode == 0 and (ziel / "docker-compose.yml").read_text().startswith("name: cme"),
      "compose_holen: Datei aus TELRISE_QUELLE/<sha>/")
r = lauf("compose_holen", SHA2, TELRISE_QUELLE=quelle)
check(r.returncode != 0 and "nicht erreichbar" in r.stderr, "compose_holen: fehlende Version → Abbruch")

(quelle / SHA1 / "traefik.yml").write_text("entryPoints:\n  web: {}\n")
r = lauf("traefik_holen", SHA1, TELRISE_QUELLE=quelle)
check(r.returncode == 0 and (ziel / "traefik" / "traefik.yml").read_text().startswith("entryPoints:"),
      "traefik_holen: Datei aus TELRISE_QUELLE/<sha>/ nach traefik/traefik.yml")
r = lauf("traefik_holen", SHA2, TELRISE_QUELLE=quelle)
check(r.returncode != 0 and "nicht erreichbar" in r.stderr, "traefik_holen: fehlende Version → Abbruch")
(quelle / SHA1 / "traefik.yml").write_text("<html>")
r = lauf("traefik_holen", SHA1, TELRISE_QUELLE=quelle)
check(r.returncode != 0 and "Unerwarteter Inhalt" in r.stderr and (ziel / "traefik" / "traefik.yml").read_text().startswith("entryPoints:"),
      "traefik_holen: unbrauchbarer Inhalt → Abbruch, alte Datei bleibt")

# --- einmal_passwort -----------------------------------------------------------------------------------------
gesehen = set()
for _ in range(30):
    r = lauf("einmal_passwort")
    pw = r.stdout.strip()
    assert r.returncode == 0 and len(pw) == 12 and all(c in ALPHABET for c in pw), pw
    gesehen.add(pw)
check(len(gesehen) == 30, "einmal_passwort: 30 Läufe, 30 verschiedene, alle 12 Zeichen aus dem Alphabet")

# --- waehle_version ------------------------------------------------------------------------------------------
# curl-Attrappe: Token-Endpunkt von ghcr.io, HEAD auf Manifeste → 200, wenn $FAKE_REG/<repo>/<tag> existiert
attrappe("curl", 'echo "$*" >>"$CURL_LOG"\n'
                 'url="${@: -1}"\n'
                 'case "$url" in\n'
                 '  https://ghcr.io/token*) echo \'{"token":"t0k"}\' ;;\n'
                 '  */healthz) [ -n "$HEALTH_KAPUTT" ] && exit 7; exit 0 ;;\n'
                 '  *) [ -n "$REG_KAPUTT" ] && { echo -n 000; exit 7; }\n'
                 '     [ -n "$REG_CODE" ] && { echo -n "$REG_CODE"; exit 0; }\n'
                 '     case "$url" in https://ghcr.io/*) [[ "$*" == *"Authorization: Bearer t0k"* ]] || { echo -n 401; exit 0; } ;; esac\n'
                 '     pfad="${url#*/v2/}"; repo="${pfad%/manifests/*}"; tag="${pfad##*/manifests/}"\n'
                 '     if [ -e "$FAKE_REG/$repo/$tag" ]; then echo -n 200; else echo -n 404; fi ;;\n'
                 'esac\n')
NEU, MITTE, ALT = "a" * 40, "b" * 40, "c" * 40
quelle_v = TMP / "quelle-v"
quelle_v.mkdir()
(quelle_v / "versionen.json").write_text(json.dumps([
    {"sha": NEU, "commit": {"message": "neu", "committer": {"date": "2026-12-16T10:00:00Z"}}},
    {"sha": "kein-sha"},
    {"sha": MITTE, "commit": {"message": "mitte"}},
    {"sha": ALT, "commit": {"message": "alt"}},
]))
reg = TMP / "reg"
for name in agent.BILDER:
    for sha in (MITTE, ALT):
        (reg / "example" / name).mkdir(parents=True, exist_ok=True)
        (reg / "example" / name / sha).touch()
    if name != "telrise-recorder":
        (reg / "example" / name / NEU).touch()
(reg / "twiederh").symlink_to(reg / "example")   # ghcr.io/twiederh und localhost:5000/example sehen dieselben Images
curl_log = TMP / "curl.log"
r = lauf("waehle_version", TELRISE_QUELLE=quelle_v, FAKE_REG=reg, CURL_LOG=curl_log, IMAGE_PREFIX="ghcr.io/twiederh")
check(r.returncode == 0 and r.stdout.strip() == MITTE,
      f"waehle_version: neuester Commit mit allen Images ({r.stdout.strip()!r}, {r.stderr.strip()})")
check("telrise-recorder fehlt" in r.stderr, "waehle_version: nennt das fehlende Image")
log = curl_log.read_text()
check("https://ghcr.io/token?scope=repository:twiederh/telrise:pull" in log, "waehle_version: anonymes ghcr-Token")
check(f"https://ghcr.io/v2/twiederh/telrise/manifests/{MITTE}" in log and " -I " in f" {log} ",
      "waehle_version: HEAD auf das Manifest")
check("api.github.com" not in log, "waehle_version: mit TELRISE_QUELLE keine Anfrage an GitHub")
check(log.count("ghcr.io/token?scope=repository:twiederh/telrise:pull") == 1, "waehle_version: Token je Repo einmal")

curl_log.write_text("")
r = lauf("waehle_version", TELRISE_QUELLE=quelle_v, FAKE_REG=TMP / "reg-lokal", CURL_LOG=curl_log,
         IMAGE_PREFIX="localhost:5000/example", AGENT_REGISTRY_HTTP=1)
check(r.returncode != 0 and "Keine der letzten 20 Versionen" in r.stderr, "waehle_version: keine vollständige → Abbruch")
check(f"http://localhost:5000/v2/example/telrise/manifests/{NEU}" in curl_log.read_text()
      and "token" not in curl_log.read_text(), "waehle_version: eigene Registry per http, ohne Token")
(TMP / "reg-lokal").symlink_to(reg)
r = lauf("waehle_version", TELRISE_QUELLE=quelle_v, FAKE_REG=TMP / "reg-lokal", CURL_LOG=curl_log,
         IMAGE_PREFIX="localhost:5000/example", AGENT_REGISTRY_HTTP=1)
check(r.stdout.strip() == MITTE, "waehle_version: eigene Registry (IMAGE_PREFIX) entscheidet")
r = lauf("waehle_version", TELRISE_QUELLE=quelle_v, FAKE_REG=reg, CURL_LOG=curl_log, REG_KAPUTT=1)
check(r.returncode != 0 and "nicht erreichbar" in r.stderr and not r.stdout, "waehle_version: Registry weg → Abbruch")
for code, prefix in (("429", "ghcr.io/twiederh"), ("401", "localhost:5000/example"), ("403", "ghcr.io/twiederh"),
                     ("500", "ghcr.io/twiederh")):
    r = lauf("waehle_version", TELRISE_QUELLE=quelle_v, FAKE_REG=reg, CURL_LOG=curl_log, REG_CODE=code, IMAGE_PREFIX=prefix)
    check(r.returncode != 0 and f"HTTP {code}" in r.stderr and "nicht erreichbar" in r.stderr and not r.stdout,
          f"waehle_version: Registry antwortet {code} → Abbruch statt ältere Version")
(quelle_v / "versionen.json").write_text('{"message": "API rate limit exceeded"}')
r = lauf("waehle_version", TELRISE_QUELLE=quelle_v, FAKE_REG=reg, CURL_LOG=curl_log)
check(r.returncode != 0 and "Unerwartete Antwort" in r.stderr, "waehle_version: Fehlerantwort von GitHub → Abbruch")

# Mehr als 20 Commits: nur die 20 neuesten zählen
viele = [f"{i:040x}" for i in range(1, 26)]
(quelle_v / "versionen.json").write_text(json.dumps([{"sha": s} for s in viele]))
for name in agent.BILDER:
    (reg / "example" / name / viele[22]).touch()
r = lauf("waehle_version", TELRISE_QUELLE=quelle_v, FAKE_REG=reg, CURL_LOG=curl_log)
check(r.returncode != 0, "waehle_version: höchstens 20 Commits zurück")

# --- Hauptablauf mit Attrappen: erster und zweiter Lauf --------------------------------------------------------
# docker: ps aus DOCKER_PS, compose ok, Volume fehlt beim ersten Lauf, run gibt beim ersten Lauf das neue Passwort (stdin)
# zurück, beim zweiten das schon abgelegte.
attrappe("docker", 'echo "$*" >>"$DOCKER_LOG"\n'
                   'case "$1" in\n'
                   '  ps) echo "${DOCKER_PS:-}" ;;\n'
                   '  compose) [ "$2" = version ] && [ -n "$DOCKER_OHNE_COMPOSE" ] && exit 1\n'
                   '      case "$*" in *--einrichtungslink*) echo "$LINK" ;; esac ;;\n'
                   '  volume) [ "$2" = inspect ] && [ -z "$VOLUME_DA" ] && exit 1 ;;\n'
                   '  run) if [ -z "$VOLUME_DA" ]; then cat; else cat >/dev/null; printf "%s" "$EINMAL_ALT"; fi ;;\n'
                   'esac\nexit 0\n')
for name in agent.BILDER:
    (reg / "example" / name / NEU).touch()
(quelle_v / "versionen.json").write_text(json.dumps([{"sha": NEU}, {"sha": MITTE}]))
(quelle_v / NEU).mkdir()
(quelle_v / NEU / "docker-compose.yml").write_text("name: cme\nservices:\n  web: {}\n  traefik: {}\n")
(quelle_v / NEU / "traefik.yml").write_text("entryPoints:\n  web: {}\n")
haupt = dict(TELRISE_ZIEL=TMP / "anlage", TELRISE_QUELLE=quelle_v, FAKE_REG=reg, CURL_LOG=curl_log, DOCKER_LOG=TMP / "docker.log",
             TELRISE_LOG=TMP / "log" / "install.log", TELRISE_OS_RELEASE=deb12, TELRISE_MEMINFO=meminfo(4000000),
             SS_TCP=tcp_frei, SS_UDP=udp_frei, IP_GET="1.1.1.1 via 192.168.10.1 dev eth0 src 192.168.10.5",
             IP_ROUTEN=routen, IP_ADR=adr, VOLUME_DA="", EINMAL_ALT="")


def haupt_lauf(**mehr):
    env = {"PATH": f"{ATTRAPPEN}:/usr/local/bin:/usr/bin:/bin", "HOME": str(TMP), "TELRISE_SPRACHE": "de"}
    env.update({k: str(v) for k, v in {**haupt, **mehr}.items()})
    return subprocess.run(["bash", str(SKRIPT)], capture_output=True, text=True, env=env, timeout=60)


r = haupt_lauf()
aus = r.stdout + r.stderr
check(r.returncode == 0, f"Hauptablauf: erster Lauf ({aus[-400:]})")
anlage = TMP / "anlage"
werte = agent.env_lesen(anlage / ".env")
check(werte["IMAGE_TAG"] == NEU and werte["NETZ"] == "172.30.3" and werte["HOST_IP"] == "192.168.10.5",
      "Hauptablauf: .env mit Version, Netz, Adresse")
check((anlage / "docker-compose.yml").read_text().startswith("name: cme"), "Hauptablauf: Compose-Datei der Version")
check((anlage / "traefik" / "traefik.yml").read_text().startswith("entryPoints:"), "Hauptablauf: Traefik-Konfiguration der Version")
check((anlage / "version").read_text().startswith(NEU + "\n"), "Hauptablauf: version")
pw = re.search(r"Einmal-Passwort: (\S+)", aus)
check(pw is not None and len(pw.group(1)) == 12 and all(c in ALPHABET for c in pw.group(1)),
      "Hauptablauf: Einmal-Passwort ausgegeben")
check("http://192.168.10.5:8080" in aus, "Hauptablauf: Adresse der Verwaltung")
dlog = (TMP / "docker.log").read_text().splitlines()
compose_kopf = f"compose -p telrise --project-directory {anlage} -f {anlage}/docker-compose.yml"
reihe = [i for i, z in enumerate(dlog) if z in (f"{compose_kopf} pull", f"{compose_kopf} up -d --remove-orphans")
         or z.startswith("run ")]
check(len(reihe) == 3 and dlog[reihe[0]].endswith(" pull") and dlog[reihe[1]].startswith("run ")
      and dlog[reihe[2]].endswith("up -d --remove-orphans"), "Hauptablauf: pull, Passwort ablegen, up -d")
lauf_run = dlog[reihe[1]]
check(f"-v telrise_config:/data/asterisk" in lauf_run and f"ghcr.io/twiederh/telrise:{NEU}" in lauf_run
      and "--network none" in lauf_run, "Hauptablauf: Passwort über das telrise-Image ins Volume config")
check(pw.group(1) not in "\n".join(dlog), "Hauptablauf: Passwort nicht in den Argumenten von docker")
check(any(z.startswith("volume create --label com.docker.compose.project=telrise") for z in dlog),
      "Hauptablauf: Volume mit Compose-Kennzeichen angelegt")
for ordner in ("sicherungen", "agent"):
    check(stat.S_IMODE((anlage / ordner).stat().st_mode) == 0o700, f"Hauptablauf: Ordner {ordner} 0700")
log_datei = TMP / "log" / "install.log"
check(log_datei.exists() and stat.S_IMODE(log_datei.stat().st_mode) == 0o600, "Hauptablauf: Protokoll nur für root")

# Zweiter Lauf auf der laufenden Anlage: .env und Compose-Datei bleiben, kein neues Passwort
env_vorher = (anlage / ".env").read_bytes()
(anlage / "sicherungen").chmod(0o755)
(anlage / "agent").chmod(0o755)
(anlage / "sicherungen" / "20260101-120000-aaaaaaa.tar.gz").write_bytes(b"x")
(anlage / "sicherungen" / "20260101-120000-aaaaaaa.tar.gz").chmod(0o644)
(anlage / "docker-compose.yml").write_text("name: cme\nservices:\n  web: {} # eigene Änderung\n  traefik: {}\n")
(TMP / "docker.log").write_text("")
curl_log.write_text("")
r = haupt_lauf(VOLUME_DA=1, DOCKER_PS="0123456789ab", SS_TCP=tcp_anlage, SS_UDP=udp_anlage)
aus = r.stdout + r.stderr
check(r.returncode == 0, f"Hauptablauf: zweiter Lauf ({aus[-400:]})")
check((anlage / ".env").read_bytes() == env_vorher, "Hauptablauf: zweiter Lauf lässt .env Byte für Byte gleich")
check("eigene Änderung" in (anlage / "docker-compose.yml").read_text(), "Hauptablauf: Compose-Datei bleibt")
check((anlage / "traefik" / "traefik.yml").read_text().startswith("entryPoints:"), "Hauptablauf: Traefik-Konfiguration bleibt")
check("Einmal-Passwort:" not in aus and "eigenen Passwort" in aus, "Hauptablauf: kein neues Einmal-Passwort")
check("manifests" not in curl_log.read_text(), "Hauptablauf: zweiter Lauf sucht keine Version")
dlog = (TMP / "docker.log").read_text().splitlines()
check(f"{compose_kopf} up -d --remove-orphans" in dlog, "Hauptablauf: zweiter Lauf startet mit up -d")
check(not any(z.startswith("volume create") for z in dlog), "Hauptablauf: vorhandenes Volume bleibt")
check(all(stat.S_IMODE((anlage / o).stat().st_mode) == 0o700 for o in ("sicherungen", "agent"))
      and stat.S_IMODE((anlage / "sicherungen" / "20260101-120000-aaaaaaa.tar.gz").stat().st_mode) == 0o600,
      "Hauptablauf: zweiter Lauf setzt bestehende Ordner auf 0700, Sicherungen auf 0600")

# Zweiter Lauf, während der Agent einen Auftrag ausführt: Abbruch vor jeder Änderung
auftraege = anlage / "agent" / "auftraege.json"
for zustand in ("läuft", "wartet"):
    auftraege.write_text(json.dumps([{"id": "111111111111", "art": "update", "zustand": zustand}], ensure_ascii=False, indent=1))
    (TMP / "docker.log").write_text("")
    r = haupt_lauf(VOLUME_DA=1, DOCKER_PS="0123456789ab", SS_TCP=tcp_anlage, SS_UDP=udp_anlage)
    aus = r.stdout + r.stderr
    check(r.returncode != 0 and "Auftrag" in aus and (anlage / ".env").read_bytes() == env_vorher
          and "pull" not in (TMP / "docker.log").read_text(), f"Hauptablauf: Auftrag {zustand} → Abbruch ohne Änderung")
auftraege.write_text(json.dumps([{"id": "111111111111", "art": "update", "zustand": "fertig"}], ensure_ascii=False, indent=1))
r = haupt_lauf(VOLUME_DA=1, DOCKER_PS="0123456789ab", SS_TCP=tcp_anlage, SS_UDP=udp_anlage)
check(r.returncode == 0, "Hauptablauf: abgeschlossene Aufträge stören nicht")
auftraege.write_text(json.dumps([{"id": "111111111111", "art": "update", "zustand": "läuft"}], ensure_ascii=False, indent=1))
r = haupt_lauf(VOLUME_DA=1, DOCKER_PS="", SS_TCP=tcp_frei, SS_UDP=udp_frei)
check(r.returncode == 0, f"Hauptablauf: Agent läuft nicht → alter Stand „läuft“ hindert die Reparatur nicht ({(r.stdout + r.stderr)[-300:]})")
auftraege.unlink()
LINK = "http://192.168.10.5:8080/login#einrichten=abcdefghijklmnopqrstuvwxyz"
r = haupt_lauf(VOLUME_DA=1, EINMAL_ALT="Abc23456789x", LINK=LINK)
check(f"Einrichtungslink: {LINK}\n" in r.stderr + r.stdout and "docker exec telrise-web python auth.py --einrichtungslink" in r.stderr + r.stdout,
      "Hauptablauf: Einrichtungslink und Befehl für einen neuen")
r = haupt_lauf(VOLUME_DA=1, LINK=LINK)
check("Einrichtungslink" not in r.stderr + r.stdout, "Hauptablauf: eigenes Passwort gesetzt → kein Link")
r = haupt_lauf(VOLUME_DA=1, EINMAL_ALT="Abc23456789x", LINK="python: can't open file")
check("Einrichtungslink" not in r.stderr + r.stdout, "Hauptablauf: ältere Version ohne Link")
check("Einmal-Passwort: Abc23456789x" in r.stdout + r.stderr, "Hauptablauf: noch gültiges Einmal-Passwort erneut genannt")
aus = r.stdout + r.stderr
check(f"{log_datei}" in aus and "nach dem ersten Anmelden löschen" in aus, "Hauptablauf: Hinweis, das Protokoll zu löschen")
check(log_datei.read_text().rstrip().endswith(aus.rstrip().splitlines()[-1]),
      "Hauptablauf: Protokoll vollständig, wenn das Skript endet (wartet auf tee)")
check("UDP 5067" in aus and "TCP 80 und 443" in aus, "Hauptablauf: Abschlussmeldung nennt UDP 5067")
check("ssh -L" not in aus, "Hauptablauf: private Adresse ohne SSH-Tunnel-Hinweis")

# traefik/traefik.yml ist ein Ordner (Docker legt ihn an, wenn traefik ohne die Datei startete: Update von B1)
(anlage / "traefik" / "traefik.yml").unlink()
(anlage / "traefik" / "traefik.yml").mkdir()
(anlage / "traefik" / "traefik.yml" / "leer").write_text("")
(TMP / "docker.log").write_text("")
r = haupt_lauf(VOLUME_DA=1, DOCKER_PS="0123456789ab", SS_TCP=tcp_anlage, SS_UDP=udp_anlage)
dlog = (TMP / "docker.log").read_text().splitlines()
check(r.returncode == 0 and (anlage / "traefik" / "traefik.yml").is_file()
      and (anlage / "traefik" / "traefik.yml").read_text().startswith("entryPoints:"),
      f"Hauptablauf: Ordner traefik.yml durch die Datei der Version ersetzt ({(r.stdout + r.stderr)[-300:]})")
check(f"{compose_kopf} up -d --force-recreate --no-deps traefik" in dlog
      and dlog.index(f"{compose_kopf} up -d --force-recreate --no-deps traefik") > dlog.index(f"{compose_kopf} up -d --remove-orphans"),
      "Hauptablauf: danach traefik neu erzeugt (hing den Ordner ein)")
(TMP / "docker.log").write_text("")
r = haupt_lauf(VOLUME_DA=1, DOCKER_PS="0123456789ab", SS_TCP=tcp_anlage, SS_UDP=udp_anlage)
check(r.returncode == 0 and "--force-recreate" not in (TMP / "docker.log").read_text(),
      "Hauptablauf: Datei vorhanden → traefik nicht neu erzeugt")

# Öffentliche Adresse (VPS): Hinweis auf den SSH-Tunnel
r = haupt_lauf(TELRISE_ZIEL=TMP / "anlage-vps", IP_GET="1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.7")
aus = r.stdout + r.stderr
check(r.returncode == 0 and "ssh -L 8080:203.0.113.7:8080" in aus and "http://localhost:8080" in aus,
      f"Hauptablauf: öffentliche Adresse → SSH-Tunnel-Hinweis ({aus[-500:]})")

# Zweiter Lauf: zu wenig RAM/Platz nur Warnung; erster Lauf: Abbruch
r = haupt_lauf(VOLUME_DA=1, DOCKER_PS="0123456789ab", SS_TCP=tcp_anlage, SS_UDP=udp_anlage, TELRISE_MEMINFO=meminfo(1015000),
               DF_FREI=5000000)
aus = r.stdout + r.stderr
check(r.returncode == 0 and "WARNUNG: Zu wenig Arbeitsspeicher" in aus and "WARNUNG: Zu wenig Platz" in aus,
      f"Hauptablauf: zweiter Lauf warnt bei RAM/Platz nur ({aus[-300:]})")
r = haupt_lauf(TELRISE_ZIEL=TMP / "anlage-klein", TELRISE_MEMINFO=meminfo(1015000))
check(r.returncode != 0 and "FEHLER: Zu wenig Arbeitsspeicher" in r.stdout + r.stderr, "Hauptablauf: erster Lauf bricht ab")

# Verwaltung antwortet nicht: Hinweis auf erneuten Aufruf
r = haupt_lauf(VOLUME_DA=1, DOCKER_PS="0123456789ab", SS_TCP=tcp_anlage, SS_UDP=udp_anlage, HEALTH_KAPUTT=1,
               TELRISE_GESUND_WARTEN=0)
aus = r.stdout + r.stderr
check(r.returncode != 0 and "Erneuter Aufruf von install.sh zeigt das Einmal-Passwort wieder" in aus,
      "Hauptablauf: healthz-Zeitüberschreitung mit Hinweis")

# Zwei gleichzeitige Läufe: der zweite bricht ab
import fcntl
with open(anlage / ".install.lock", "w") as sperre:
    fcntl.flock(sperre, fcntl.LOCK_EX)
    r = haupt_lauf(VOLUME_DA=1, DOCKER_PS="0123456789ab", SS_TCP=tcp_anlage, SS_UDP=udp_anlage)
check(r.returncode != 0 and "läuft bereits" in r.stdout + r.stderr, "Hauptablauf: Sperre gegen zweiten Lauf")

# --- Fremde Docker-Installationen ----------------------------------------------------------------------------
attrappe("snap", '[ "$1 $2" = "list docker" ] && [ -n "$SNAP_DOCKER" ] && { echo "docker 24.0.5 2915 latest/stable"; exit 0; }\n'
                 'exit 1\n')
attrappe("dpkg", 'case "$1" in\n'
                 '  --print-architecture) echo amd64 ;;\n'
                 '  -s) [[ " $DPKG_DA " == *" $2 "* ]] || exit 1; echo "Package: $2"; echo "Status: install ok installed" ;;\n'
                 'esac\nexit 0\n')
attrappe("apt-get", 'echo "$*" >>"$APT_LOG"\nexit 0\n')
attrappe("gpg", 'echo "${GNUPGHOME:-}" >>"$GPG_LOG"\nexit 0\n')
apt_log, gpg_log = TMP / "apt.log", TMP / "gpg.log"
fremd = dict(TELRISE_OS_RELEASE=deb12, DOCKER_OHNE_COMPOSE=1, APT_LOG=apt_log, GPG_LOG=gpg_log, CURL_LOG=curl_log,
             DOCKER_LOG=TMP / "docker.log")
for art, mehr, text in (("Snap", {"SNAP_DOCKER": 1}, "Docker aus Snap"),
                        ("docker.io", {"DPKG_DA": "docker.io"}, "docker.io"),
                        ("podman-docker", {"DPKG_DA": "podman-docker"}, "podman-docker")):
    apt_log.write_text("")
    r = lauf("docker_installieren", **fremd, **mehr)
    check(r.returncode != 0 and text in r.stderr and "entfernen" in r.stderr and "download.docker.com" in r.stderr,
          f"docker_installieren: {art} erkannt, Abbruch mit Anleitung ({r.stderr.strip()[:200]})")
    check(art != "docker.io" or "docker-compose-plugin" in r.stderr, f"docker_installieren: {art}: Weg mit Compose-Plugin")
    check(apt_log.read_text() == "", f"docker_installieren: bei {art} nichts installiert")
# Snap und podman-docker bringen ein funktionierendes 'docker compose' mit: trotzdem Abbruch
ohne_compose_fehler = {k: v for k, v in fremd.items() if k != "DOCKER_OHNE_COMPOSE"}
for art, mehr in (("Snap", {"SNAP_DOCKER": 1}), ("podman-docker", {"DPKG_DA": "podman-docker"})):
    apt_log.write_text("")
    r = lauf("docker_installieren", **ohne_compose_fehler, **mehr)
    check(r.returncode != 0 and "entfernen" in r.stderr and apt_log.read_text() == "",
          f"docker_installieren: {art} mit funktionierendem Compose → Abbruch, kein apt")
r = lauf("docker_installieren", **ohne_compose_fehler, DPKG_DA="docker.io")
check(r.returncode == 0 and "vorhanden" in r.stderr, "docker_installieren: docker.io mit Compose v2 ist in Ordnung")
r = haupt_lauf(VOLUME_DA=1, DOCKER_PS="0123456789ab", SS_TCP=tcp_anlage, SS_UDP=udp_anlage, SNAP_DOCKER=1, APT_LOG=apt_log)
aus = r.stdout + r.stderr
check(r.returncode != 0 and "Docker aus Snap" in aus and "Ports frei" not in aus,
      "Hauptablauf: fremdes Docker vor Hilfsprogrammen und Portprüfung erkannt")
apt_log.write_text("")
gpg_log.write_text("")
r = lauf("docker_installieren", **fremd, DPKG_DA="docker.io-doc")
check("update" in apt_log.read_text(), "docker_installieren: ohne fremde Installation geht es los")
g = gpg_log.read_text().strip()
check(g.startswith("/") and ".gnupg" not in g and not Path(g).exists(), f"docker_installieren: gpg mit eigenem, danach gelöschtem GNUPGHOME ({g!r})")
check("unerwarteten Fingerabdruck" in r.stderr, "docker_installieren: falscher Schlüssel → Abbruch")

# --- ss/ip fehlen --------------------------------------------------------------------------------------------
leer = TMP / "bin-leer"
leer.mkdir()
ohne = f"{leer}:/usr/local/bin:/usr/bin:/bin"
for f in ("pruefe_ports", "host_ip", "freies_netz"):
    r = lauf(f, PATH=ohne)
    check(r.returncode != 0 and "iproute2" in r.stderr, f"{f}: ohne ss/ip klare Meldung")
(leer / "apt-get").symlink_to(ATTRAPPEN / "apt-get")
(leer / "curl").symlink_to(ATTRAPPEN / "curl")
apt_log.write_text("")
r = lauf("hilfsprogramme", PATH=ohne, APT_LOG=apt_log)
check(r.returncode == 0 and "iproute2" in apt_log.read_text(), "hilfsprogramme: installiert iproute2, wenn ss/ip fehlen")

# --- Aufruf ---------------------------------------------------------------------------------------------------
r = lauf("main")
check(r.returncode != 0 and "Unbekannte Funktion" in r.stderr, "--nur: nur freigegebene Funktionen")
# B1-Stand: Compose-Datei ohne Dienst traefik, keine traefik.yml: zweiter Lauf holt sie nicht
(anlage / "docker-compose.yml").write_text("name: cme\nservices:\n  web: {}\n")
(anlage / "traefik" / "traefik.yml").unlink()
r = haupt_lauf(VOLUME_DA=1, DOCKER_PS="0123456789ab", SS_TCP=tcp_anlage, SS_UDP=udp_anlage)
check(r.returncode == 0 and not (anlage / "traefik" / "traefik.yml").exists(), "B1-Stand: zweiter Lauf holt traefik.yml nicht")
(anlage / "docker-compose.yml").write_text("name: cme\nservices:\n  web: {}\n  traefik: {}\n")
r = haupt_lauf(VOLUME_DA=1, DOCKER_PS="0123456789ab", SS_TCP=tcp_anlage, SS_UDP=udp_anlage)
check(r.returncode == 0 and (anlage / "traefik" / "traefik.yml").exists(), "Stand mit Dienst traefik: zweiter Lauf holt traefik.yml nach")

# =============================================================================================================
# Standort-Proxy: install.sh --standort <Code> --zentrale <URL>
import base64
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives import serialization

# --- wg_schluessel -------------------------------------------------------------------------------------------
wg_ordner = TMP / "st-schluessel" / "wg"
r = lauf("wg_schluessel", wg_ordner)
pub = r.stdout.strip()
check(r.returncode == 0 and len(pub) == 44 and re.fullmatch(r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=", pub) is not None,
      f"wg_schluessel: öffentlicher Schlüssel, 44 Zeichen Base64 ({pub!r}, {r.stderr.strip()})")
priv_datei = wg_ordner / "private.key"
check(stat.S_IMODE(priv_datei.stat().st_mode) == 0o600 and stat.S_IMODE(wg_ordner.stat().st_mode) == 0o700,
      "wg_schluessel: private.key 0600, Ordner 0700")
priv = priv_datei.read_text().strip()
check(len(base64.b64decode(priv)) == 32, "wg_schluessel: private.key = Base64 der 32 Rohbytes (wie wg genkey)")
gegen = X25519PrivateKey.from_private_bytes(base64.b64decode(priv)).public_key().public_bytes(
    serialization.Encoding.Raw, serialization.PublicFormat.Raw)
check(base64.b64encode(gegen).decode() == pub, "wg_schluessel: öffentlicher Schlüssel passt zum privaten (X25519)")
check(priv not in r.stdout + r.stderr, "wg_schluessel: privater Schlüssel nicht in der Ausgabe")
r = lauf("wg_schluessel", wg_ordner)
check(r.returncode == 0 and r.stdout.strip() == pub and priv_datei.read_text().strip() == priv,
      "wg_schluessel: zweiter Aufruf, gleicher Schlüssel")

# --- curl-Attrappe für die Zentrale: Kopplung, Registry ------------------------------------------------------
# Antworten der Kopplung nacheinander aus KOPPELN_ANTWORTEN (Zeilen „<code> <json>“, die letzte gilt danach weiter);
# Argumente nach CURL_LOG, der Körper (stdin) nach KOPPELN_KOERPER.
(ATTRAPPEN / "curl").write_text(r'''#!/usr/bin/env python3
import os, sys
a = sys.argv[1:]
with open(os.environ["CURL_LOG"], "a") as f:
    f.write(" ".join(a) + "\n")
url = a[-1]
wert = lambda o: a[a.index(o) + 1] if o in a else None
if url.endswith("/client/v1/standort/koppeln"):
    koerper = sys.stdin.read() if "@-" in a else ""
    with open(os.environ["KOPPELN_KOERPER"], "a") as f:
        f.write(koerper + "\n")
    if os.environ.get("KOPPELN_ZUSTAND"):
        import json, stat as st_
        wg = os.path.join(os.environ["TELRISE_ZIEL"], "wg")
        vk, sj = os.path.join(wg, "vorlaeufig.key"), os.path.join(wg, "standort.json")
        z = {"url": url, "vorlaeufig": open(vk).read() if os.path.exists(vk) else None,
             "vorlaeufig_modus": oct(st_.S_IMODE(os.stat(vk).st_mode)) if os.path.exists(vk) else None,
             "standort": json.load(open(sj)) if os.path.exists(sj) else None}
        with open(os.environ["KOPPELN_ZUSTAND"], "a") as f:
            f.write(json.dumps(z) + "\n")
    zaehler = os.environ["KOPPELN_ANTWORTEN"] + ".n"
    n = int(open(zaehler).read()) if os.path.exists(zaehler) else 0
    open(zaehler, "w").write(str(n + 1))
    zeilen = open(os.environ["KOPPELN_ANTWORTEN"]).read().splitlines()
    code, _, text = zeilen[min(n, len(zeilen) - 1)].partition(" ")
    if code == "000":
        sys.stderr.write("curl: (7) Failed to connect\n"); sys.exit(7)
    open(wert("-o"), "w").write(text)
    sys.stdout.write(code)
    sys.exit(0)
if "/v2/" in url and "/manifests/" in url:
    pfad = url.split("/v2/", 1)[1]
    repo, tag = pfad.split("/manifests/")
    sys.stdout.write("200" if os.path.exists(os.path.join(os.environ["FAKE_REG"], repo, tag)) else "404")
    sys.exit(0)
sys.exit(22)
''')
(ATTRAPPEN / "curl").chmod(0o755)

ZPUB = base64.b64encode(bytes(range(32))).decode()
TOKEN = "f" * 30 + "0123456789abcdef0123456789abcdef01"
CODE = "Kop_plungs-Code123456A"
ST_TAG = "d" * 40
erfolg = json.dumps({"ok": True, "wg_ip": "10.99.0.2", "token": TOKEN, "zentrale_pub": ZPUB, "zentrale_wg_ip": "10.99.0.1",
                     "sip_domain": "anlage.test", "standort": 1, "endpunkt": "sip.anlage.test:51820",
                     "zentrale_url": "https://sip.anlage.test", "image_tag": ST_TAG})
belegt = json.dumps({"ok": False, "error": "Tunnel der Zentrale startet noch, bitte gleich erneut versuchen."})
falsch = json.dumps({"ok": False, "error": "Code falsch, abgelaufen oder schon benutzt."})


def antworten(name, *zeilen):
    p = TMP / f"koppeln-{name}"
    p.write_text("".join(z + "\n" for z in zeilen))
    Path(str(p) + ".n").unlink(missing_ok=True)
    return p


def koppeln(name, *zeilen, **mehr):
    ziel_k = TMP / f"st-{name}"
    (ziel_k / "wg").mkdir(parents=True, exist_ok=True)
    log_k, koerper = TMP / f"curl-{name}.log", TMP / f"koerper-{name}"
    for p in (log_k, koerper):
        p.write_text("")
    r = lauf("standort_koppeln", "https://sip.anlage.test", CODE, pub, TELRISE_ZIEL=ziel_k, CURL_LOG=log_k,
             KOPPELN_KOERPER=koerper, KOPPELN_ANTWORTEN=antworten(name, *zeilen), TELRISE_KOPPELN_PAUSE=0, **mehr)
    return r, ziel_k, log_k.read_text(), koerper.read_text()


r, ziel_k, clog, koerper = koppeln("ok", f"503 {belegt}", f"503 {belegt}", f"200 {erfolg}")
check(r.returncode == 0 and r.stdout.strip() == ST_TAG, f"standort_koppeln: 503, 503, 200 → Erfolg, gibt image_tag aus ({r.stdout!r}, {r.stderr[-300:]})")
check(clog.count("/client/v1/standort/koppeln") == 3 and "startet noch" in r.stderr, "standort_koppeln: wiederholt bei 503")
sj = ziel_k / "wg" / "standort.json"
check(sj.exists() and stat.S_IMODE(sj.stat().st_mode) == 0o600, "standort_koppeln: standort.json 0600")
kopplung = json.loads(sj.read_text())
check(kopplung == {"zentrale_url": "https://sip.anlage.test", "token": TOKEN, "wg_ip": "10.99.0.2", "zentrale_pub": ZPUB,
                   "zentrale_wg_ip": "10.99.0.1", "endpunkt": "sip.anlage.test:51820", "sip_domain": "anlage.test"},
      f"standort_koppeln: Felder der standort.json ({kopplung})")
check(TOKEN not in r.stdout + r.stderr, "standort_koppeln: Token nicht in der Ausgabe")
check(CODE not in clog and pub in koerper.splitlines()[0] and json.loads(koerper.splitlines()[0]) == {"code": CODE, "wg_pub": pub},
      "standort_koppeln: Code und Schlüssel nur im Körper (stdin), nicht in den Argumenten von curl")
check("--data-binary @-" in clog and "-L" not in clog.split(), "standort_koppeln: Körper über stdin, keine Umleitungen")
check(not [p for p in (ziel_k / "wg").iterdir() if p.name != "standort.json"], "standort_koppeln: keine Zwischendatei bleibt liegen")

r, ziel_k, clog, _ = koppeln("403", f"403 {falsch}")
check(r.returncode != 0 and "Code falsch, abgelaufen oder schon benutzt." in r.stderr and not (ziel_k / "wg" / "standort.json").exists(),
      f"standort_koppeln: 403 → Abbruch mit Meldung der Zentrale, keine standort.json ({r.stderr.strip()})")
check(not list((ziel_k / "wg").iterdir()), "standort_koppeln: 403 lässt nichts liegen")
r, ziel_k, clog, _ = koppeln("429", '429 {"ok": false, "error": "Zu viele Fehlversuche, bitte später erneut versuchen."}')
check(r.returncode != 0 and "Zu viele Fehlversuche" in r.stderr and clog.count("/standort/koppeln") == 1,
      "standort_koppeln: 429 → Abbruch ohne Wiederholung")
r, ziel_k, clog, _ = koppeln("400", '400 {"ok": false, "error": "Ungültiger WireGuard-Schlüssel."}')
check(r.returncode != 0 and "Ungültiger WireGuard-Schlüssel." in r.stderr, "standort_koppeln: 400 → Abbruch")
r, ziel_k, clog, _ = koppeln("503-immer", f"503 {belegt}", TELRISE_KOPPELN_WARTEN=0)
check(r.returncode != 0 and "startet noch" in r.stderr and not (ziel_k / "wg" / "standort.json").exists(),
      "standort_koppeln: 503 bis zur Frist → Abbruch")
r, ziel_k, clog, _ = koppeln("weg", "000 x")
check(r.returncode != 0 and "nicht erreichbar" in r.stderr, "standort_koppeln: keine Verbindung → Abbruch")
r, ziel_k, clog, _ = koppeln("kaputt", '200 {"ok": true, "wg_ip": "10.99.0.2; rm -rf /", "token": "x"}')
check(r.returncode != 0 and not (ziel_k / "wg" / "standort.json").exists(), "standort_koppeln: unbrauchbare Antwort → Abbruch")
ohne_ep = json.loads(erfolg)
ohne_ep["endpunkt"] = ""
r, ziel_k, clog, _ = koppeln("ohne-endpunkt", f"200 {json.dumps(ohne_ep)}")
check(r.returncode == 0 and json.loads((ziel_k / "wg" / "standort.json").read_text())["endpunkt"] == "sip.anlage.test:51820",
      "standort_koppeln: ohne Endpunkt der Zentrale gilt <Name aus --zentrale>:51820")
r = lauf("standort_compose_adresse", ST_TAG)
check(r.stdout == f"https://raw.githubusercontent.com/Twiederh/telrise/{ST_TAG}/installation/docker-compose.standort.yml",
      f"standort_compose_adresse: GitHub ({r.stdout!r})")
r = lauf("standort_compose_adresse", ST_TAG, TELRISE_QUELLE="/q/")
check(r.stdout == f"/q/{ST_TAG}/docker-compose.standort.yml", "standort_compose_adresse: TELRISE_QUELLE")

# --- Hauptablauf --standort mit Attrappen --------------------------------------------------------------------
# docker: compose exec … ping scheitert mit PING_KAPUTT; up legt wg/abruf.ok an (wie der Abruf im Dienst wg)
attrappe("docker", 'echo "$*" >>"$DOCKER_LOG"\n'
                   'case "$1" in\n'
                   '  ps) echo "${DOCKER_PS:-}" ;;\n'
                   '  compose) case " $* " in\n'
                   '      *" latest-handshakes "*) [ -n "$KEIN_HANDSHAKE" ] || printf "%s\\t%s\\n" "$HANDSHAKE_PUB" "$(( $(date +%s) - ${HANDSHAKE_ALTER:-0} ))" ;;\n'
                   '      *" exec "*) [ -n "$PING_KAPUTT" ] && exit 1 ;;\n'
                   '      *" up -d --remove-orphans "*) [ -n "$KEIN_ABRUF" ] || date >"$TELRISE_ZIEL/wg/abruf.ok" ;;\n'
                   '    esac ;;\n'
                   'esac\nexit 0\n')
st_quelle = TMP / "st-quelle"
for t in (ST_TAG, "e" * 40):
    (st_quelle / t).mkdir(parents=True)
    (st_quelle / t / "docker-compose.standort.yml").write_text(f"name: telrise-standort\nservices:\n  wg: {{}} # {t[:4]}\n")
    for name in ("telrise-kamailio", "telrise-rtpengine", "telrise"):
        (reg / "example" / name).mkdir(parents=True, exist_ok=True)
        (reg / "example" / name / t).touch()
ca = TMP / "ca.pem"
ca.write_text("-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n")
st_ziel = TMP / "standort"
st_log = TMP / "st-log" / "install.log"
st = dict(TELRISE_ZIEL=st_ziel, TELRISE_QUELLE=st_quelle, FAKE_REG=reg, CURL_LOG=TMP / "st-curl.log", DOCKER_LOG=TMP / "st-docker.log",
          KOPPELN_KOERPER=TMP / "st-koerper", TELRISE_LOG=st_log, TELRISE_OS_RELEASE=deb12, TELRISE_MEMINFO=meminfo(4000000),
          SS_TCP=tcp_frei, SS_UDP=udp_frei, IP_GET="1.1.1.1 via 192.168.10.1 dev eth0 src 192.168.10.5",
          IMAGE_PREFIX="localhost:5000/example", AGENT_REGISTRY_HTTP=1, TELRISE_KOPPELN_PAUSE=0, TELRISE_STANDORT_PAUSE=0)


def st_lauf(*args, **mehr):
    env = {"PATH": f"{ATTRAPPEN}:/usr/local/bin:/usr/bin:/bin", "HOME": str(TMP), "TELRISE_SPRACHE": "de"}
    env.update({k: str(v) for k, v in {**st, **mehr}.items()})
    for k in ("CURL_LOG", "DOCKER_LOG", "KOPPELN_KOERPER"):
        Path(env[k]).write_text("")
    return subprocess.run(["bash", str(SKRIPT), *args], capture_output=True, text=True, env=env, timeout=60)


ZENTRALE = "https://sip.anlage.test"
r = st_lauf("--standort", "--zentrale", ZENTRALE, KOPPELN_ANTWORTEN=antworten("st0", f"200 {erfolg}"))
check(r.returncode != 0 and "erst koppeln" in r.stdout + r.stderr and not (st_ziel / ".env").exists()
      and "koppeln" not in (TMP / "st-curl.log").read_text(), "--standort ohne Code und ohne standort.json → „erst koppeln“")
for url in ("http://sip.anlage.test", "HTTPS://sip.anlage.test", "https://sip.anlage.test/x;y", "sip.anlage.test"):
    r = st_lauf("--standort", CODE, "--zentrale", url, KOPPELN_ANTWORTEN=antworten("st0", f"200 {erfolg}"))
    check(r.returncode != 0 and "https://" in r.stdout + r.stderr and "koppeln" not in (TMP / "st-curl.log").read_text(),
          f"--standort: --zentrale {url} abgelehnt")
r = st_lauf("--standort", CODE, KOPPELN_ANTWORTEN=antworten("st0", f"200 {erfolg}"))
check(r.returncode != 0 and "--zentrale" in r.stdout + r.stderr, "--standort mit Code ohne --zentrale abgelehnt")
r = st_lauf("--standort", "Code mit Leerzeichen", "--zentrale", ZENTRALE, KOPPELN_ANTWORTEN=antworten("st0", f"200 {erfolg}"))
check(r.returncode != 0 and "Code" in r.stdout + r.stderr and "Leerzeichen" not in r.stdout + r.stderr,
      "--standort: ungültiger Code abgelehnt, ohne ihn auszugeben")

# Port 5060 belegt: Abbruch vor der Kopplung (der Code bleibt gültig)
tcp_5060 = ss("tcp-5060", ['LISTEN 0 128 0.0.0.0:5060 0.0.0.0:* users:(("asterisk",pid=600,fd=9))'])
udp_rtp_st = ss("udp-rtp-st", ['UNCONN 0 0 0.0.0.0:40150 0.0.0.0:* users:(("baresip",pid=601,fd=9))'])
for name, mehr, text in (("tcp", {"SS_TCP": tcp_5060}, "TCP 5060 (asterisk)"), ("udp", {"SS_UDP": udp_rtp_st}, "UDP 40150 (baresip)")):
    r = st_lauf("--standort", CODE, "--zentrale", ZENTRALE, KOPPELN_ANTWORTEN=antworten("st0", f"200 {erfolg}"),
                TELRISE_ZIEL=TMP / f"standort-belegt-{name}", **mehr)
    check(r.returncode != 0 and text in r.stdout + r.stderr and "koppeln" not in (TMP / "st-curl.log").read_text(),
          f"--standort: {text} belegt → Abbruch vor der Kopplung")
# Ports der Zentrale (443, 8080, 40300) stören am Standort nicht
tcp_zentrale = ss("tcp-zentrale", ['LISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=900,fd=6))',
                                   'LISTEN 0 511 [::]:8080 [::]:* users:(("java",pid=77,fd=9))'])
udp_zentrale = ss("udp-zentrale", ['UNCONN 0 0 0.0.0.0:40300 0.0.0.0:* users:(("x",pid=1,fd=9))'])

r = st_lauf("--standort", CODE, "--zentrale", ZENTRALE + "/", KOPPELN_ANTWORTEN=antworten("st1", f"503 {belegt}", f"200 {erfolg}"),
            TELRISE_CA_DATEI=ca, SS_TCP=tcp_zentrale, SS_UDP=udp_zentrale)
aus = r.stdout + r.stderr
check(r.returncode == 0, f"--standort: erster Lauf ({aus[-600:]})")
check(stat.S_IMODE((st_ziel / "wg").stat().st_mode) == 0o700 and (st_ziel / "wg" / "private.key").exists(),
      "--standort: wg/ 0700 mit private.key")
check(json.loads((st_ziel / "wg" / "standort.json").read_text())["zentrale_url"] == ZENTRALE, "--standort: standort.json, URL ohne / am Ende")
werte = agent.env_lesen(st_ziel / ".env")
check(werte.get("IMAGE_TAG") == ST_TAG and werte.get("IMAGE_PREFIX") == "localhost:5000/example"
      and werte.get("CA_DATEI") == "/data/wg/ca.pem" and stat.S_IMODE((st_ziel / ".env").stat().st_mode) == 0o600,
      f"--standort: .env 0600 mit IMAGE_TAG der Zentrale, IMAGE_PREFIX, CA_DATEI ({werte})")
check((st_ziel / "wg" / "ca.pem").read_text() == ca.read_text(), "--standort: Vertrauensanker nach wg/ca.pem")
check((st_ziel / "docker-compose.yml").read_text().startswith("name: telrise-standort"), "--standort: Compose-Datei des Standorts")
clog = (TMP / "st-curl.log").read_text()
check(f"--cacert {ca}" in clog and f"{ZENTRALE}/client/v1/standort/koppeln" in clog, "--standort: Kopplung mit --cacert an die Zentrale")
check(f"/telrise-kamailio/manifests/{ST_TAG}" in clog and f"/telrise-rtpengine/manifests/{ST_TAG}" in clog and f"/telrise/manifests/{ST_TAG}" in clog, "--standort: Images geprüft")
dlog = (TMP / "st-docker.log").read_text().splitlines()
kopf = f"compose -p telrise-standort --project-directory {st_ziel} -f {st_ziel}/docker-compose.yml"
check(f"{kopf} pull" in dlog and f"{kopf} up -d --remove-orphans" in dlog and f"{kopf} exec -T wg ping -c 1 -W 2 10.99.0.1" in dlog
      and dlog.index(f"{kopf} pull") < dlog.index(f"{kopf} up -d --remove-orphans"), f"--standort: pull, up -d, Ping durch den Tunnel ({dlog})")
check("Telefone am Standort: Server 192.168.10.5:5060, Domain anlage.test, Zugangsdaten wie an der Zentrale." in aus,
      "--standort: Hinweis für die Telefone")
log_text = st_log.read_text()
check(stat.S_IMODE(st_log.stat().st_mode) == 0o600 and "Telefone am Standort" in log_text, "--standort: Protokoll 0600")
for geheim, name in ((TOKEN, "Token"), (CODE, "Code"), ((st_ziel / "wg" / "private.key").read_text().strip(), "privater Schlüssel")):
    check(geheim not in log_text and geheim not in aus and geheim not in "\n".join(dlog) and geheim not in clog,
          f"--standort: {name} nicht im Protokoll, in der Ausgabe oder in Befehlszeilen")

# Zweiter Lauf ohne Code: Version aus notruf.json, keine Kopplung, eigene Prozesse auf den Ports
priv_vorher = (st_ziel / "wg" / "private.key").read_text()
(st_ziel / ".env").write_text((st_ziel / ".env").read_text() + "LAN_IP=192.168.10.77\n")
(st_ziel / "wg" / "notruf.json").write_text(json.dumps({"notruf": None, "absender": {}, "image_tag": "e" * 40}))
tcp_st = ss("tcp-st", ['LISTEN 0 128 192.168.10.5:5060 0.0.0.0:* users:(("kamailio",pid=3100,fd=8))'])
udp_st = ss("udp-st", ['UNCONN 0 0 192.168.10.5:5060 0.0.0.0:* users:(("kamailio",pid=3100,fd=7))',
                       'UNCONN 0 0 192.168.10.5:40000 0.0.0.0:* users:(("rtpengine",pid=3300,fd=40))'])
r = st_lauf("--standort", KOPPELN_ANTWORTEN=antworten("st2", f"403 {falsch}"), SS_TCP=tcp_st, SS_UDP=udp_st, DOCKER_PS="0123456789ab")
aus = r.stdout + r.stderr
werte = agent.env_lesen(st_ziel / ".env")
check(r.returncode == 0 and werte.get("IMAGE_TAG") == "e" * 40 and werte.get("LAN_IP") == "192.168.10.77"
      and werte.get("CA_DATEI") == "/data/wg/ca.pem", f"--standort: zweiter Lauf, Version aus notruf.json, LAN_IP bleibt ({aus[-400:]}, {werte})")
check("koppeln" not in (TMP / "st-curl.log").read_text() and (st_ziel / "wg" / "private.key").read_text() == priv_vorher,
      "--standort: zweiter Lauf ohne Kopplung, Schlüssel bleibt")
check("# eeee" in (st_ziel / "docker-compose.yml").read_text(), "--standort: Compose-Datei der neuen Version")
check("Server 192.168.10.77:5060" in aus, "--standort: Hinweis mit LAN_IP aus .env")
zeilen = [z.split("=", 1)[0] for z in (st_ziel / ".env").read_text().splitlines() if "=" in z and not z.startswith("#")]
check(len(zeilen) == len(set(zeilen)), "--standort: kein Schlüssel doppelt in .env")

# Tunnel steht nicht: Hinweis auf UDP 51820, Installation bleibt
r = st_lauf("--standort", SS_TCP=tcp_st, SS_UDP=udp_st, DOCKER_PS="0123456789ab", PING_KAPUTT=1, TELRISE_STANDORT_WARTEN=0,
            KOPPELN_ANTWORTEN=antworten("st3", f"403 {falsch}"))
aus = r.stdout + r.stderr
check(r.returncode != 0 and "An der Zentrale muss UDP 51820 von außen erreichbar sein." in aus and (st_ziel / ".env").exists(),
      f"--standort: kein Ping → Abbruch mit Hinweis auf UDP 51820 ({aus[-300:]})")
(st_ziel / "wg" / "abruf.ok").unlink()
r = st_lauf("--standort", SS_TCP=tcp_st, SS_UDP=udp_st, DOCKER_PS="0123456789ab", KEIN_ABRUF=1, TELRISE_STANDORT_WARTEN=0,
            KOPPELN_ANTWORTEN=antworten("st4", f"403 {falsch}"))
check(r.returncode != 0 and "UDP 51820" in r.stdout + r.stderr, "--standort: kein Abruf → Abbruch")

# Code mit „-“ bzw. „--“ vorn (token_urlsafe) gilt als Code, nicht als Option
for minus_code in ("--abcdefghijklmnopqrst", "-abcdefghijklmnopqrstu"):
    r = st_lauf("--standort", minus_code, "--zentrale", ZENTRALE, KOPPELN_ANTWORTEN=antworten("st-minus", f"403 {falsch}"),
                TELRISE_ZIEL=TMP / f"standort-minus{len(minus_code)}")
    aus = r.stdout + r.stderr
    koerper_m = (TMP / "st-koerper").read_text().strip()
    check(r.returncode != 0 and "Code falsch" in aus and "Unbekanntes Argument" not in aus and "erst koppeln" not in aus
          and json.loads(koerper_m.splitlines()[0])["code"] == minus_code and minus_code not in aus,
          f"--standort {minus_code[:2]}…: als Code an die Zentrale geschickt ({aus[-200:]})")

# Kopplung abgelehnt: nichts installiert
r = st_lauf("--standort", CODE, "--zentrale", ZENTRALE, KOPPELN_ANTWORTEN=antworten("st5", f"403 {falsch}"),
            TELRISE_ZIEL=TMP / "standort-403")
aus = r.stdout + r.stderr
check(r.returncode != 0 and "Code falsch" in aus and not (TMP / "standort-403" / ".env").exists()
      and "pull" not in (TMP / "st-docker.log").read_text() and not (TMP / "standort-403" / "wg" / "standort.json").exists(),
      "--standort: Code abgelehnt → nichts installiert")

# =============================================================================================================
# Standort-Proxy „Zentrale verbindet“: install.sh --standort <Code> --zentrale-verbindet <ZentralePub>@<WG_IP>
VCODE, VPUB = "AbCdEfGhIjKlMnOpQrStUv", "qF8Lgynbql4bnHg6hux2gS4Ux9bP0kEyoC7a/hie0ho="   # Testvektor aus Aufgabe 1
import hashlib
v_ordner = TMP / "st-vorlaeufig" / "wg"
r = subprocess.run(["bash", str(SKRIPT), "--nur", "vorlaeufiger_schluessel", str(v_ordner)], input=VCODE + "\n",
                   capture_output=True, text=True, timeout=60,
                   env={"PATH": f"{ATTRAPPEN}:/usr/local/bin:/usr/bin:/bin", "HOME": str(TMP), "TELRISE_SPRACHE": "de", "TELRISE_ZIEL": str(TMP / "ziel")})
vk = v_ordner / "vorlaeufig.key"
check(r.returncode == 0 and r.stdout.strip() == VPUB, f"vorlaeufiger_schluessel: Testvektor ({r.stdout!r}, {r.stderr.strip()})")
erwartet_vk = base64.b64encode(hashlib.sha256(b"telrise-standort-vorlaeufig\0" + VCODE.encode()).digest()).decode()
check(vk.read_text().strip() == erwartet_vk and stat.S_IMODE(vk.stat().st_mode) == 0o600
      and stat.S_IMODE(v_ordner.stat().st_mode) == 0o700, "vorlaeufiger_schluessel: vorlaeufig.key = sha256, 0600, Ordner 0700")
check(VCODE not in r.stdout + r.stderr and erwartet_vk not in r.stdout + r.stderr, "vorlaeufiger_schluessel: Code und Schlüssel nicht in der Ausgabe")
check(not [p for p in v_ordner.iterdir() if p.name != "vorlaeufig.key"], "vorlaeufiger_schluessel: keine Zwischendatei")

BOOT = "b" * 40                     # neuester Stand auf main: nur für den Start von wg vor der Kopplung
(st_quelle / BOOT).mkdir(parents=True)
(st_quelle / BOOT / "docker-compose.standort.yml").write_text("name: telrise-standort\nservices:\n  wg: {} # bbbb\n")
(reg / "example" / "telrise-kamailio" / BOOT).touch()
(st_quelle / "versionen.json").write_text(json.dumps([{"sha": "9" * 40}, {"sha": BOOT}]))   # 9999: Images fehlen noch
VERBINDET = f"{ZPUB}@10.99.0.2"
TUNNEL = "http://10.99.0.1:8091"
v_erfolg = json.dumps({"ok": True, "wg_ip": "10.99.0.2", "token": TOKEN, "zentrale_pub": ZPUB, "zentrale_wg_ip": "10.99.0.1",
                       "sip_domain": "anlage.test", "standort": 1, "endpunkt": "", "zentrale_url": TUNNEL,
                       "image_tag": ST_TAG})
vst = dict(HANDSHAKE_PUB=ZPUB, TELRISE_HANDSHAKE_PAUSE=0, KOPPELN_ZUSTAND=TMP / "st-zustand")


def v_lauf(*args, **mehr):
    Path(str(vst["KOPPELN_ZUSTAND"])).write_text("")
    return st_lauf(*args, **{**vst, **mehr})


def zustaende():
    return [json.loads(z) for z in Path(str(vst["KOPPELN_ZUSTAND"])).read_text().splitlines() if z]


# Aufruf prüfen: nichts gekoppelt, nichts gestartet
for wert, grund in (("", "fehlt"), (f"{ZPUB}10.99.0.2", "ohne @"), (f"abc@10.99.0.2", "Schlüssel kaputt"),
                    (f"{ZPUB}@10.99.0.1", ".1 ist die Zentrale"), (f"{ZPUB}@8.8.8.8", "kein privates Netz"),
                    (f"{ZPUB}@10.99.0.256", "Oktett > 255"), (f"{ZPUB}@10.99.0.02", "führende Null"),
                    (f"{ZPUB}@10.99.0.255", "Broadcast"), (f"{ZPUB}@10.99.0.2\n", "Zeilenumbruch"),
                    (f"{ZPUB}@10.99.0.2:51820", "Port"), (f"{ZPUB}@fd00::2", "IPv6")):
    args = ["--standort", VCODE, "--zentrale-verbindet"] + ([wert] if wert else [])
    r = v_lauf(*args, KOPPELN_ANTWORTEN=antworten("v0", f"200 {v_erfolg}"), TELRISE_ZIEL=TMP / "standort-v-falsch")
    aus = r.stdout + r.stderr
    check(r.returncode != 0 and "--zentrale-verbindet" in aus and "koppeln" not in (TMP / "st-curl.log").read_text()
          and "compose -p" not in (TMP / "st-docker.log").read_text() and VCODE not in aus,
          f"--zentrale-verbindet {grund}: abgelehnt ({aus.strip()[-200:]})")
r = v_lauf("--standort", VCODE, "--zentrale", ZENTRALE, "--zentrale-verbindet", VERBINDET,
           KOPPELN_ANTWORTEN=antworten("v0", f"200 {v_erfolg}"), TELRISE_ZIEL=TMP / "standort-v-beide")
check(r.returncode != 0 and "schließen sich aus" in r.stdout + r.stderr and "koppeln" not in (TMP / "st-curl.log").read_text(),
      "--zentrale und --zentrale-verbindet zusammen abgelehnt")
r = v_lauf("--standort", VCODE, "--zentrale-verbindet", VERBINDET, "--zentrale", ZENTRALE,
           KOPPELN_ANTWORTEN=antworten("v0", f"200 {v_erfolg}"), TELRISE_ZIEL=TMP / "standort-v-beide")
check(r.returncode != 0 and "schließen sich aus" in r.stdout + r.stderr, "--zentrale-verbindet und --zentrale (andere Reihenfolge) abgelehnt")
# UDP 51820 belegt (kein eigener Tunnel): Abbruch vor allem anderen
udp_51820 = ss("udp-51820", ['UNCONN 0 0 0.0.0.0:51820 0.0.0.0:*'])
r = v_lauf("--standort", VCODE, "--zentrale-verbindet", VERBINDET, KOPPELN_ANTWORTEN=antworten("v0", f"200 {v_erfolg}"),
           TELRISE_ZIEL=TMP / "standort-v-51820", SS_UDP=udp_51820)
check(r.returncode != 0 and "UDP 51820" in r.stdout + r.stderr and "compose -p" not in (TMP / "st-docker.log").read_text(),
      f"--zentrale-verbindet: UDP 51820 belegt → Abbruch ({(r.stdout + r.stderr)[-500:]}, {(TMP / 'st-docker.log').read_text()})")
r = v_lauf("--standort", VCODE, "--zentrale-verbindet", VERBINDET, KOPPELN_ANTWORTEN=antworten("v0", f"403 {falsch}"),
           TELRISE_ZIEL=TMP / "standort-v-51820b", SS_UDP=udp_51820, TELRISE_WG_DA=1)
check("UDP 51820 (" not in r.stdout + r.stderr and "Ports frei" in r.stdout + r.stderr, "--zentrale-verbindet: 51820 vom eigenen telrise-wg belegt ist in Ordnung")

# Erster Lauf; ein liegengebliebener vorläufiger Schlüssel (anderer Code) wird ersetzt
v_ziel = TMP / "standort-v"
(v_ziel / "wg").mkdir(parents=True)
(v_ziel / "wg" / "vorlaeufig.key").write_text(base64.b64encode(b"x" * 32).decode() + "\n")
r = v_lauf("--standort", VCODE, "--zentrale-verbindet", VERBINDET, TELRISE_ZIEL=v_ziel,
           KOPPELN_ANTWORTEN=antworten("v1", f"503 {belegt}", f"200 {v_erfolg}"))
aus = r.stdout + r.stderr
check(r.returncode == 0, f"--zentrale-verbindet: erster Lauf ({aus[-800:]})")
z = zustaende()
check(len(z) == 2 and all(x["url"] == f"{TUNNEL}/client/v1/standort/koppeln" for x in z),
      f"--zentrale-verbindet: Kopplung durch den Tunnel an {TUNNEL}, 503 wiederholt ({[x['url'] for x in z]})")
check(z[0]["vorlaeufig"].strip() == erwartet_vk and z[0]["vorlaeufig_modus"] == "0o600",
      "--zentrale-verbindet: beim Koppeln liegt der vorläufige Schlüssel aus dem Code (0600), der alte ist ersetzt")
check(z[0]["standort"] == {"wg_ip": "10.99.0.2", "zentrale_pub": ZPUB, "zentrale_wg_ip": "10.99.0.1"},
      f"--zentrale-verbindet: vorläufige standort.json ohne Token und Endpunkt ({z[0]['standort']})")
eigen_priv = (v_ziel / "wg" / "private.key").read_text().strip()
eigen_pub = base64.b64encode(X25519PrivateKey.from_private_bytes(base64.b64decode(eigen_priv)).public_key().public_bytes(
    serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
koerper_v = [json.loads(k) for k in (TMP / "st-koerper").read_text().splitlines() if k.strip()]
check(koerper_v and koerper_v[-1] == {"code": VCODE, "wg_pub": eigen_pub} and eigen_pub != VPUB,
      "--zentrale-verbindet: koppeln mit dem neuen eigenen Schlüssel, nicht dem vorläufigen")
sj_v = json.loads((v_ziel / "wg" / "standort.json").read_text())
check(sj_v == {"zentrale_url": TUNNEL, "token": TOKEN, "wg_ip": "10.99.0.2", "zentrale_pub": ZPUB, "zentrale_wg_ip": "10.99.0.1",
               "endpunkt": "", "sip_domain": "anlage.test"} and stat.S_IMODE((v_ziel / "wg" / "standort.json").stat().st_mode) == 0o600,
      f"--zentrale-verbindet: endgültige standort.json, zentrale_url durch den Tunnel, ohne Endpunkt ({sj_v})")
check(not (v_ziel / "wg" / "vorlaeufig.key").exists(), "--zentrale-verbindet: vorlaeufig.key nach der Kopplung entfernt")
check(not [p for p in (v_ziel / "wg").iterdir() if p.name.startswith(".")], "--zentrale-verbindet: keine Zwischendatei")
werte = agent.env_lesen(v_ziel / ".env")
check(werte.get("IMAGE_TAG") == ST_TAG and "# dddd" in (v_ziel / "docker-compose.yml").read_text(),
      f"--zentrale-verbindet: danach Version der Zentrale ({werte})")
dlog = (TMP / "st-docker.log").read_text().splitlines()
vkopf = f"compose -p telrise-standort --project-directory {v_ziel} -f {v_ziel}/docker-compose.yml"
hs = f"{vkopf} exec -T wg wg show telrise-wg latest-handshakes"
wg_neu = f"{vkopf} up -d --no-deps --force-recreate wg"
check(wg_neu in dlog and hs in dlog and f"{vkopf} up -d --remove-orphans" in dlog
      and dlog.index(wg_neu) < dlog.index(hs) < dlog.index(f"{vkopf} up -d --remove-orphans")
      and f"{vkopf} exec -T wg ping -c 1 -W 2 10.99.0.1" in dlog,
      f"--zentrale-verbindet: erst nur wg, Handshake, dann der ganze Stack und Ping ({dlog})")
clog = (TMP / "st-curl.log").read_text()
check(f"/telrise-kamailio/manifests/{BOOT}" in clog and f"/telrise-kamailio/manifests/{ST_TAG}" in clog,
      "--zentrale-verbindet: Start mit dem neuesten Stand von main, dann Version der Zentrale geprüft")
log_text = st_log.read_text()
for geheim, name in ((TOKEN, "Token"), (VCODE, "Code"), (eigen_priv, "eigener Schlüssel"), (erwartet_vk, "vorläufiger Schlüssel")):
    check(geheim not in log_text and geheim not in aus and geheim not in "\n".join(dlog) and geheim not in clog,
          f"--zentrale-verbindet: {name} nicht im Protokoll, in der Ausgabe oder in Befehlszeilen")

# Zweiter Lauf ohne Code repariert, ein liegengebliebener vorläufiger Schlüssel verschwindet
(v_ziel / "wg" / "vorlaeufig.key").write_text(erwartet_vk + "\n")
r = v_lauf("--standort", TELRISE_ZIEL=v_ziel, KOPPELN_ANTWORTEN=antworten("v2", f"403 {falsch}"), SS_TCP=tcp_st, SS_UDP=udp_st,
           DOCKER_PS="0123456789ab")
check(r.returncode == 0 and not zustaende() and json.loads((v_ziel / "wg" / "standort.json").read_text()) == sj_v
      and not (v_ziel / "wg" / "vorlaeufig.key").exists(),
      f"--zentrale-verbindet: zweiter Lauf ohne Code, keine Kopplung, vorlaeufig.key weg ({(r.stdout + r.stderr)[-300:]})")
r = v_lauf("--standort", TELRISE_ZIEL=v_ziel, KOPPELN_ANTWORTEN=antworten("v3", f"403 {falsch}"), SS_TCP=tcp_st, SS_UDP=udp_st,
           DOCKER_PS="0123456789ab", PING_KAPUTT=1, TELRISE_STANDORT_WARTEN=0)
aus = r.stdout + r.stderr
check(r.returncode != 0 and "Die Zentrale baut den Tunnel auf" in aus and "von außen erreichbar" not in aus,
      f"--zentrale-verbindet: kein Ping → Hinweis passend zur Richtung ({aus[-300:]})")

# Kein Handshake: klare Meldung, keine Kopplung
r = v_lauf("--standort", VCODE, "--zentrale-verbindet", VERBINDET, TELRISE_ZIEL=TMP / "standort-v-hs",
           KOPPELN_ANTWORTEN=antworten("v4", f"200 {v_erfolg}"), KEIN_HANDSHAKE=1, TELRISE_HANDSHAKE_WARTEN=0)
aus = r.stdout + r.stderr
check(r.returncode != 0 and "Die Zentrale hat den Tunnel nicht aufgebaut: Adresse in der Karte Standorte und UDP 51820 zum Proxy prüfen." in aus
      and not zustaende() and not (TMP / "standort-v-hs" / "wg" / "standort.json").read_text().count("token"),
      f"--zentrale-verbindet: kein Handshake → Abbruch ohne Kopplung ({aus[-300:]})")
# Handshake eines anderen Peers zählt nicht
r = v_lauf("--standort", VCODE, "--zentrale-verbindet", VERBINDET, TELRISE_ZIEL=TMP / "standort-v-hs2",
           KOPPELN_ANTWORTEN=antworten("v4", f"200 {v_erfolg}"), HANDSHAKE_PUB=VPUB, TELRISE_HANDSHAKE_WARTEN=0)
check(r.returncode != 0 and "nicht aufgebaut" in r.stdout + r.stderr and not zustaende(),
      "--zentrale-verbindet: Handshake nur mit dem Schlüssel der Zentrale")
# Vorläufige standort.json ohne Code: noch nicht gekoppelt
r = v_lauf("--standort", TELRISE_ZIEL=TMP / "standort-v-hs", KOPPELN_ANTWORTEN=antworten("v5", f"403 {falsch}"))
check(r.returncode != 0 and "erst koppeln" in r.stdout + r.stderr, "--zentrale-verbindet: abgebrochene Kopplung ohne Code → „erst koppeln“")
# Code abgelehnt (durch den Tunnel): Meldung der Zentrale, Stack nicht gestartet
r = v_lauf("--standort", VCODE, "--zentrale-verbindet", VERBINDET, TELRISE_ZIEL=TMP / "standort-v-403",
           KOPPELN_ANTWORTEN=antworten("v6", f"403 {falsch}"))
check(r.returncode != 0 and "Code falsch" in r.stdout + r.stderr
      and "up -d --remove-orphans" not in (TMP / "st-docker.log").read_text(), "--zentrale-verbindet: Code abgelehnt → kein Stack")
# Antwort passt nicht zum Tunnel (andere Adresse der Zentrale): abgelehnt
schief = json.loads(v_erfolg)
schief["zentrale_wg_ip"] = "10.98.0.1"
r = v_lauf("--standort", VCODE, "--zentrale-verbindet", VERBINDET, TELRISE_ZIEL=TMP / "standort-v-schief",
           KOPPELN_ANTWORTEN=antworten("v7", f"200 {json.dumps(schief)}"))
check(r.returncode != 0 and "Unerwartete Antwort" in r.stdout + r.stderr, "--zentrale-verbindet: Antwort mit fremder Tunneladresse abgelehnt")

check("neuen Code" in r.stdout + r.stderr and "Karte Standorte" in r.stdout + r.stderr,
      "--zentrale-verbindet: unerwartete Antwort nach verbrauchtem Code nennt den neuen Code aus der Karte Standorte")

# Erneuter Lauf mit demselben Code, wg lief schon mit dem vorläufigen Schlüssel: der Handshake vor dem Start zählt,
# solange er nach dem Setzen des vorläufigen Schlüssels (wg/if.pub) kam und jünger als 180 s ist
def wiederholung(name, if_pub, if_alter, hs_alter):
    ziel_w = TMP / f"standort-v-wdh-{name}"
    (ziel_w / "wg").mkdir(parents=True, exist_ok=True)
    ifp = ziel_w / "wg" / "if.pub"
    ifp.write_text(if_pub + "\n")
    t = time.time() - if_alter
    os.utime(ifp, (t, t))
    return v_lauf("--standort", VCODE, "--zentrale-verbindet", VERBINDET, TELRISE_ZIEL=ziel_w,
                  KOPPELN_ANTWORTEN=antworten(f"w-{name}", f"200 {v_erfolg}"), HANDSHAKE_ALTER=hs_alter,
                  TELRISE_HANDSHAKE_WARTEN=0)


r = wiederholung("ok", VPUB, 100, 60)
check(r.returncode == 0 and len(zustaende()) == 1,
      f"--zentrale-verbindet: Wiederholung, Sitzung mit vorläufigem Schlüssel noch gültig → gekoppelt ({(r.stdout + r.stderr)[-300:]})")
r = wiederholung("alt", VPUB, 300, 200)
check(r.returncode != 0 and "nicht aufgebaut" in r.stdout + r.stderr and not zustaende(),
      "--zentrale-verbindet: Handshake älter als 180 s zählt nicht")
r = wiederholung("vorher", VPUB, 30, 60)
check(r.returncode != 0 and "nicht aufgebaut" in r.stdout + r.stderr and not zustaende(),
      "--zentrale-verbindet: Handshake vor dem Setzen des vorläufigen Schlüssels zählt nicht")
r = wiederholung("fremd", ZPUB, 100, 60)
check(r.returncode != 0 and "nicht aufgebaut" in r.stdout + r.stderr and not zustaende(),
      "--zentrale-verbindet: alter Handshake mit einem anderen eigenen Schlüssel zählt nicht")

# Neukopplung eines gekoppelten Standorts: scheitert der Handshake, bleibt der alte Stand (Token, Version, Compose)
n_ziel = TMP / "standort-v-neu"
shutil.copytree(v_ziel, n_ziel)
alt_sj = (n_ziel / "wg" / "standort.json").read_text()
alt_env = (n_ziel / ".env").read_text()
alt_compose = (n_ziel / "docker-compose.yml").read_text()
r = v_lauf("--standort", VCODE, "--zentrale-verbindet", VERBINDET, TELRISE_ZIEL=n_ziel, SS_TCP=tcp_st, SS_UDP=udp_st,
           DOCKER_PS="0123456789ab", TELRISE_WG_DA=1, KOPPELN_ANTWORTEN=antworten("n1", f"200 {v_erfolg}"), KEIN_HANDSHAKE=1,
           TELRISE_HANDSHAKE_WARTEN=0)
aus = r.stdout + r.stderr
check(r.returncode != 0 and "nicht aufgebaut" in aus and "bisherige Kopplung ist wiederhergestellt" in aus
      and (n_ziel / "wg" / "standort.json").read_text() == alt_sj and (n_ziel / ".env").read_text() == alt_env
      and (n_ziel / "docker-compose.yml").read_text() == alt_compose and not (n_ziel / "wg" / "vorlaeufig.key").exists()
      and not list(n_ziel.rglob("*.vorher")),
      f"--zentrale-verbindet: Neukopplung ohne Handshake → alter Stand zurück ({aus[-400:]})")
r = v_lauf("--standort", TELRISE_ZIEL=n_ziel, KOPPELN_ANTWORTEN=antworten("n2", f"403 {falsch}"), SS_TCP=tcp_st, SS_UDP=udp_st,
           DOCKER_PS="0123456789ab")
check(r.returncode == 0 and not zustaende(), "--zentrale-verbindet: danach repariert ein Lauf ohne Code den alten Stand")
# Unerwartete Antwort bei der Neukopplung: Code verbraucht, nichts zurücklegen (der alte Token gilt nicht mehr)
r = v_lauf("--standort", VCODE, "--zentrale-verbindet", VERBINDET, TELRISE_ZIEL=n_ziel, SS_TCP=tcp_st, SS_UDP=udp_st,
           DOCKER_PS="0123456789ab", TELRISE_WG_DA=1, KOPPELN_ANTWORTEN=antworten("n3", f"200 {json.dumps(schief)}"))
aus = r.stdout + r.stderr
check(r.returncode != 0 and "neuen Code" in aus and "wiederhergestellt" not in aus
      and "token" not in (n_ziel / "wg" / "standort.json").read_text() and not list(n_ziel.rglob("*.vorher")),
      f"--zentrale-verbindet: Neukopplung mit unerwarteter Antwort → kein Zurücklegen ({aus[-300:]})")
# Neukopplung mit Erfolg: neue standort.json, keine Sicherung bleibt liegen
neu_erfolg = json.loads(v_erfolg)
neu_erfolg["token"] = "a" * 40
r = v_lauf("--standort", VCODE, "--zentrale-verbindet", VERBINDET, TELRISE_ZIEL=n_ziel, SS_TCP=tcp_st, SS_UDP=udp_st,
           DOCKER_PS="0123456789ab", TELRISE_WG_DA=1, KOPPELN_ANTWORTEN=antworten("n4", f"200 {json.dumps(neu_erfolg)}"))
check(r.returncode == 0 and json.loads((n_ziel / "wg" / "standort.json").read_text())["token"] == "a" * 40
      and not list(n_ziel.rglob("*.vorher")) and not (n_ziel / "wg" / ".code-verbraucht").exists(),
      f"--zentrale-verbindet: Neukopplung mit Erfolg ({(r.stdout + r.stderr)[-300:]})")

# =============================================================================================================
# Rand-Proxy (R1): install.sh --rand <Code> --zentrale-verbindet <ZentralePub>@<WG_IP>, Ziel /opt/telrise-rand, Projekt telrise-rand
for t in (BOOT, ST_TAG):
    (st_quelle / t / "docker-compose.rand.yml").write_text(f"name: telrise-rand\nservices:\n  wg: {{}} # rand-{t[:4]}\n")
    (st_quelle / t / "rand.yml").write_text("entryPoints:\n  web: {address: ':80'}\n")
(reg / "example" / "telrise-push-relay" / ST_TAG).touch()
for args, grund in ((["--rand", VCODE], "ohne --zentrale-verbindet"),
                    (["--rand", VCODE, "--zentrale", ZENTRALE], "mit --zentrale")):
    r = v_lauf(*args, KOPPELN_ANTWORTEN=antworten("r0", f"200 {v_erfolg}"), TELRISE_ZIEL=TMP / "rand-falsch")
    aus = r.stdout + r.stderr
    check(r.returncode != 0 and "Der Proxy braucht --zentrale-verbindet" in aus
          and "koppeln" not in (TMP / "st-curl.log").read_text() and "compose -p" not in (TMP / "st-docker.log").read_text()
          and VCODE not in aus, f"--rand {grund}: abgelehnt ({aus.strip()[-300:]})")
r = v_lauf("--rand", "--standort", VCODE, "--zentrale-verbindet", VERBINDET, KOPPELN_ANTWORTEN=antworten("r0", f"200 {v_erfolg}"),
           TELRISE_ZIEL=TMP / "rand-falsch")
check(r.returncode != 0 and "schließen sich aus" in r.stdout + r.stderr, "--rand und --standort zusammen abgelehnt")
# Ports des Rands: TCP 80/443/5060/5061, UDP 5060/51820 und der Medienbereich
for proto, zeile, port in (("tcp", 'LISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=900,fd=6))', "TCP 443"),
                           ("tcp", 'LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=900,fd=7))', "TCP 80"),
                           ("tcp", 'LISTEN 0 511 0.0.0.0:5061 0.0.0.0:* users:(("x",pid=9,fd=7))', "TCP 5061"),
                           ("udp", 'UNCONN 0 0 0.0.0.0:51820 0.0.0.0:*', "UDP 51820"),
                           ("udp", 'UNCONN 0 0 0.0.0.0:40150 0.0.0.0:* users:(("y",pid=8,fd=1))', "UDP 40150")):
    mehr = {"SS_TCP": ss(f"rand-{port}", [zeile])} if proto == "tcp" else {"SS_UDP": ss(f"rand-{port}", [zeile])}
    r = v_lauf("--rand", VCODE, "--zentrale-verbindet", VERBINDET, KOPPELN_ANTWORTEN=antworten("r1", f"200 {v_erfolg}"),
               TELRISE_ZIEL=TMP / f"rand-port-{port.replace(' ', '')}", **mehr)
    aus = r.stdout + r.stderr
    check(r.returncode != 0 and port in aus and "compose -p" not in (TMP / "st-docker.log").read_text(),
          f"--rand: {port} belegt → Abbruch ({aus[-300:]})")
# Erster Lauf: wie „Zentrale verbindet“, Stack des Rands, Traefik-Konfiguration, Image telrise-push-relay
r_ziel = TMP / "rand"
r = v_lauf("--rand", VCODE, "--zentrale-verbindet", VERBINDET, TELRISE_ZIEL=r_ziel, TELRISE_LOG=TMP / "rand-log" / "install.log",
           KOPPELN_ANTWORTEN=antworten("r2", f"200 {v_erfolg}"))
aus = r.stdout + r.stderr
check(r.returncode == 0, f"--rand: erster Lauf ({aus[-800:]})")
check(("Tab Proxy" in aus or "Der Proxy" in aus) and "Telefone am Standort" not in aus, "--rand: Meldungen des Rands")
dlog = (TMP / "st-docker.log").read_text().splitlines()
rkopf = f"compose -p telrise-rand --project-directory {r_ziel} -f {r_ziel}/docker-compose.yml"
check(f"{rkopf} up -d --no-deps --force-recreate wg" in dlog and f"{rkopf} up -d --remove-orphans" in dlog,
      f"--rand: Projekt telrise-rand, erst wg, dann der Stack ({dlog})")
check("# rand-dddd" in (r_ziel / "docker-compose.yml").read_text(), "--rand: docker-compose.rand.yml der Version der Zentrale")
check((r_ziel / "traefik" / "rand.yml").read_text().startswith("entryPoints:"), "--rand: traefik/rand.yml der Version")
clog = (TMP / "st-curl.log").read_text()
check(f"/telrise-push-relay/manifests/{ST_TAG}" in clog, "--rand: Image telrise-push-relay geprüft")
check(json.loads((r_ziel / "wg" / "standort.json").read_text())["zentrale_url"] == TUNNEL, "--rand: gekoppelt durch den Tunnel")
for geheim, name in ((TOKEN, "Token"), (VCODE, "Code")):
    check(geheim not in aus and geheim not in "\n".join(dlog) and geheim not in clog, f"--rand: {name} nicht in Ausgabe/Befehlszeilen")
# Zweiter Lauf ohne Code repariert
r = v_lauf("--rand", TELRISE_ZIEL=r_ziel, TELRISE_LOG=TMP / "rand-log" / "install.log", KOPPELN_ANTWORTEN=antworten("r3", f"403 {falsch}"),
           SS_TCP=tcp_st, SS_UDP=udp_st, DOCKER_PS="0123456789ab")
check(r.returncode == 0 and not zustaende(), f"--rand: zweiter Lauf ohne Code ({(r.stdout + r.stderr)[-300:]})")

# Alter Proxy auf dem Server: nur nach einem Ja entfernen, sonst Abbruch ohne Änderung, der Code bleibt gültig
attrappe("docker", 'echo "$*" >>"$DOCKER_LOG"\n'
                   'case "$1" in\n'
                   '  ps) case " $* " in *" -a "*) printf "%s\\n" "$ALTE" ;; *) echo "${DOCKER_PS:-}" ;; esac ;;\n'
                   '  inspect) case "$*" in\n'
                   '      *compose.project*) echo alt ;;\n'
                   '      *Mounts*) [ "${4##*-}" = kamailio ] && printf "alt_daten\\nfremd\\n" ;;\n'
                   '      *Config.Image*) echo bild:alt ;;\n'
                   '    esac ;;\n'
                   '  volume) [ "$2" = inspect ] && { [ "$5" = alt_daten ] && echo alt || echo anderes; } ;;\n'
                   '  compose) case " $* " in\n'
                   '      *" latest-handshakes "*) printf "%s\\t%s\\n" "$HANDSHAKE_PUB" "$(date +%s)" ;;\n'
                   '      *" up -d --remove-orphans "*) date >"$TELRISE_ZIEL/wg/abruf.ok" ;;\n'
                   '    esac ;;\n'
                   'esac\nexit 0\n')
ALTE = "telrise-standort-wg|/opt/telrise-standort\ntelrise-standort-kamailio|/opt/telrise-standort\nnginx|/x"


def alt_lauf(name, antwort, alte=ALTE, **mehr):
    alt_ziel = TMP / f"alt-{name}"
    alt_ziel.mkdir()
    (alt_ziel / "standort.json").write_text("{}")
    datei = TMP / f"antwort-{name}"
    if antwort is not None:
        datei.write_text(antwort)
    r = v_lauf("--rand", VCODE, "--zentrale-verbindet", VERBINDET, TELRISE_ZIEL=TMP / f"rand-alt-{name}", TELRISE_ALT_ZIEL=alt_ziel,
               TELRISE_ANTWORT_VON=datei, ALTE=alte, KOPPELN_ANTWORTEN=antworten(f"alt-{name}", f"200 {v_erfolg}"),
               TELRISE_LOG=TMP / f"alt-log-{name}", **mehr)
    return r, r.stdout + r.stderr, (TMP / "st-docker.log").read_text().splitlines(), alt_ziel


def eingriff(dlog):
    return [z for z in dlog if z.split()[0] in ("stop", "rm", "run", "compose") and z != "compose version"
            or z.startswith("volume rm")]


for name, antwort, text in (("kein-terminal", None, "Keine Antwort"), ("nein", "n\n", "Abgebrochen"), ("leer", "\n", "Abgebrochen")):
    r, aus, dlog, alt_ziel = alt_lauf(name, antwort)
    check(r.returncode != 0 and text in aus and not [z for z in eingriff(dlog) if " version" not in z]
          and (alt_ziel / "standort.json").exists() and "koppeln" not in (TMP / "st-curl.log").read_text(),
          f"--rand, alter Proxy, {name}: Abbruch, nichts geändert ({aus[-400:]}, {dlog})")
r, aus, dlog, alt_ziel = alt_lauf("port", "j\n", SS_TCP=ss("alt-443", ['LISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=900,fd=6))']))
check(r.returncode != 0 and "TCP 443" in aus and alt_ziel.exists() and not any(z.startswith("stop") for z in dlog),
      "--rand, alter Proxy: anderer Port belegt → Abbruch, alter Proxy bleibt")
r, aus, dlog, alt_ziel = alt_lauf("ja", "j\n", TELRISE_WG_DA=1)
check(r.returncode == 0 and "Alter Proxy entfernt." in aus and not alt_ziel.exists(), f"--rand, alter Proxy, ja: entfernt ({aus[-600:]})")
weg = [i for i, z in enumerate(dlog) if z.startswith(("stop telrise-standort-wg telrise-standort-kamailio", "run --rm --network host",
                                                      "rm telrise-standort-wg telrise-standort-kamailio", "volume rm alt_daten"))]
start = next(i for i, z in enumerate(dlog) if "--force-recreate wg" in z)
check(len(weg) == 4 and max(weg) < start, f"--rand, alter Proxy, ja: stop, telrise-wg, rm, Volume vor dem neuen wg ({dlog})")
check("volume rm fremd" not in dlog, "--rand, alter Proxy: fremdes Volume bleibt")
r, aus, dlog, alt_ziel = alt_lauf("portainer", "ja\n", alte="telrise-rand-kamailio|/data/compose/7")
check(r.returncode == 0 and "in Portainer löschen" in aus and "rm telrise-rand-kamailio" in dlog and alt_ziel.exists(),
      f"--rand, alter Proxy aus Portainer: entfernt mit Hinweis ({aus[-400:]})")
r, aus, dlog, alt_ziel = alt_lauf("eigener", None, alte=f"telrise-rand-kamailio|{TMP / 'rand-alt-eigener'}")
check(r.returncode == 0 and "Alten Proxy" not in aus, f"--rand: der eigene Stack gilt nicht als alter Proxy ({aus[-400:]})")

# --- Zweiter Server der Redundanz ------------------------------------------------------------------------------
attrappe("docker", 'echo "$*" >>"$DOCKER_LOG"\ncat >"$STDIN_LOG"\nprintf "%s" "$KOPPEL_AUS"\nexit "$KOPPEL_RC"\n')
RCODE = "-abcDEF_geheim"                       # darf mit - beginnen


def zweit(aus, rc):
    log, ein = TMP / "zweit-docker.log", TMP / "zweit-stdin"
    log.write_text("")
    r = lauf("zweitserver_koppeln", "192.168.10.5:8080", "--hauptserver", "192.168.10.5:8080", "--code", RCODE,
             DOCKER_LOG=log, STDIN_LOG=ein, KOPPEL_AUS=aus, KOPPEL_RC=rc)
    return r, log.read_text(), ein.read_text()


r, dlog, ein = zweit("gekoppelt", 0)
check(r.returncode == 0 and "Gekoppelt." in r.stderr and ein == f"192.168.10.5:8080\n{RCODE}\n", f"--hauptserver: gekoppelt ({r.stderr})")
check("exec -T web python redundanz.py --koppeln de" in dlog and RCODE not in dlog + r.stderr, "--hauptserver: Code nur über stdin")
r, _, _ = zweit("Der Kopplungscode ist unvollständig.", 1)
check(r.returncode != 0 and "Nicht gekoppelt: Der Kopplungscode ist" in r.stderr, "--hauptserver: Grund von Telrise")
r, _, _ = zweit("", 0)
check(r.returncode != 0 and "erst aktualisieren" in r.stderr, "--hauptserver: ältere Version kennt es nicht")
for args in (["--hauptserver", "192.168.10.5"], ["--hauptserver", "192.168.10.5", "--code", "x", "--standort"]):
    r = subprocess.run(["bash", str(SKRIPT), *args], capture_output=True, text=True, timeout=60,
                       env={"PATH": f"{ATTRAPPEN}:/usr/bin:/bin", "TELRISE_ZIEL": str(TMP / "ziel"), "TELRISE_SPRACHE": "de"})
    check(r.returncode != 0 and "Aufruf: install.sh --hauptserver" in r.stderr, f"--hauptserver: unvollständig {args}")

# --- Sprache --------------------------------------------------------------------------------------------------
quelltext = SKRIPT.read_text(encoding="utf-8")
ohne = [z.strip()[:90] for z in quelltext.splitlines()
        if re.search(r'(?<![\w-])(meldung|fehler|warnung|\$mangel) "', z) and not z.lstrip().startswith("#")
        and not re.search(r'(meldung ""|fehler "\$hilfe"|" "[^"]*)', z)]
check(not ohne, f"Sprache: jede Meldung hat einen englischen Text ({ohne})")


def sprache(*args, **umgebung):
    env = {"PATH": f"{ATTRAPPEN}:/usr/local/bin:/usr/bin:/bin", "HOME": str(TMP), "TELRISE_ZIEL": str(TMP / "ziel"),
           "TELRISE_OS_RELEASE": str(TMP / "gibtsnicht"), **umgebung}
    return subprocess.run(["bash", str(SKRIPT), *args], capture_output=True, text=True, env=env, timeout=60).stderr


PS = ("--nur", "pruefe_system")
for was, aus, englisch in (("ohne Angabe", sprache(*PS), True), ("LANG=C.UTF-8", sprache(*PS, LANG="C.UTF-8"), True),
                           ("LANG=de_DE.UTF-8", sprache(*PS, LANG="de_DE.UTF-8"), False),
                           ("LC_ALL vor LANG", sprache(*PS, LANG="de_DE.UTF-8", LC_ALL="en_US.UTF-8"), True),
                           ("TELRISE_SPRACHE=de", sprache(*PS, TELRISE_SPRACHE="de"), False),
                           ("--sprache de vorn", sprache("--sprache", "de", *PS), False),
                           ("--sprache en hinten", sprache(*PS, "--sprache", "en", LANG="de_DE.UTF-8"), True),
                           ("--lang=de", sprache("--lang=de", *PS), False)):
    check(("ERROR: " in aus and "unknown system" in aus) if englisch else ("FEHLER: " in aus and "unbekanntes System" in aus),
          f"Sprache: {was} → {'englisch' if englisch else 'deutsch'} ({aus.strip()})")

print("alle Prüfungen bestanden")
