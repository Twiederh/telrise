"""Stack-Datei der Installation (installation/docker-compose.yml) gegen docker-compose.anlage.yml.
Start: tests/run.sh test_install_compose
Das Testimage hat kein PyYAML; die Dateien nutzen nur Einrückung, Listen, Einzeiler {…}/[…] und Kommentare."""
import os, re, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import agent


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def skalar(s):
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    if s.startswith("["):
        return [skalar(x) for x in s[1:-1].split(",") if x.strip()]
    if s.startswith("{"):
        return {k.strip(): skalar(v) for k, v in (p.split(":", 1) for p in s[1:-1].split(",") if p.strip())}
    return s


def ohne_kommentar(z):
    """Kommentar ab ' #' entfernen, außer in Anführungszeichen."""
    q = None
    for i, c in enumerate(z):
        if q:
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c == "#" and (i == 0 or z[i - 1] == " "):
            return z[:i]
    return z


def lesen(pfad):
    zeilen = []
    for roh in open(pfad, encoding="utf-8"):
        z = ohne_kommentar(roh.rstrip("\n")).rstrip()
        if z.strip():
            zeilen.append((len(z) - len(z.lstrip()), z.strip()))
    wert, ende = block(zeilen, 0, 0)
    assert ende == len(zeilen), zeilen[ende]
    return wert


def block(zeilen, i, tiefe):
    if zeilen[i][1].startswith("- "):
        liste = []
        while i < len(zeilen) and zeilen[i][0] == tiefe and zeilen[i][1].startswith("- "):
            inhalt = zeilen[i][1][2:]
            if ": " in inhalt and not inhalt.startswith(("\"", "'", "[", "{")):
                # Listeneintrag ist ein Eintrag einer Zuordnung (- subnet: x, darunter weitere Schlüssel)
                zeilen[i] = (tiefe + 2, inhalt)
                eintrag, i = block(zeilen, i, tiefe + 2)
                liste.append(eintrag)
            else:
                liste.append(skalar(inhalt))
                i += 1
        return liste, i
    d = {}
    while i < len(zeilen) and zeilen[i][0] == tiefe:
        schluessel, _, w = zeilen[i][1].partition(":")
        w = w.strip()
        i += 1
        if w:
            d[schluessel] = skalar(w)
        elif i < len(zeilen) and zeilen[i][0] > tiefe:
            d[schluessel], i = block(zeilen, i, zeilen[i][0])
        else:
            d[schluessel] = None
    return d, i


neu = lesen(os.path.join(ROOT, "installation", "docker-compose.yml"))
alt = lesen(os.path.join(ROOT, "docker-compose.anlage.yml"))

check(neu["name"] == "telrise", "Projektname telrise")
dienste = set(neu["services"])
check(dienste == set(agent.DIENSTE), f"Dienstnamen wie agent.DIENSTE ({sorted(dienste)})")

# Zuordnung Dienst (Installation) -> Dienst (anlage.yml)
ALT = {"web": "anlage-web", "asterisk": "anlage-asterisk", "kamailio": "anlage-kamailio",
       "rtpengine": "anlage-rtpengine", "relay": "anlage-relay", "sprache": "sprache", "recorder": "anlage-recorder",
       "wg": "wg", "ki-agent": "ki-agent"}
# Abweichungen: nur Anmeldung (Einmal-Passwort statt TELRISE_WEB_PASS) und der Agent
ERLAUBT_NEU = {"web": {"AGENT_URL", "AGENT_TOKEN", "TRAEFIK_IP", "VERWALTUNG_NETZE", "SIP_GW_NAME", "SIP_PUBLIC_DOMAIN",
                       "TELRISE_ACME_SERVER", "LEGO_CA_CERTIFICATES",     # beide nur im Ende-zu-Ende-Test gesetzt
                       "HOST_IP",                                     # zählt als Verwaltungsnetz (zugriff.py)
                       "PUSH_ZENTRALE_URL",                           # B4: zentraler Push-Dienst (Überwachung)
                       "APNS_BUNDLE_ID", "SUPPORT_URL",
                       "IMAGE_TAG", "TELRISE_REPO", "WEB_PORT"},                                  # T2: Version für Standort-Proxys
               "relay": {"PUSH_ZENTRALE_URL", "APNS_BUNDLE_ID"},                        # B4: Weiterleitung ohne eigenen APNs-Schlüssel
               "kamailio": {"SIP_GW_NAME", "SIP_PUBLIC_DOMAIN"},
               "rtpengine": {"SIP_GW_NAME", "SIP_PUBLIC_DOMAIN", "SIP_PUBLIC_IP"}}
ERLAUBT_ALT = {"web": {"TELRISE_WEB_USER", "TELRISE_WEB_PASS"}}
for d, a in ALT.items():
    en, ea = set(neu["services"][d]["environment"]), set(alt["services"][a]["environment"])
    check(en - ea == ERLAUBT_NEU.get(d, set()), f"{d}: nur erlaubte neue Variablen ({sorted(en - ea)})")
    check(ea - en == ERLAUBT_ALT.get(d, set()), f"{d}: keine Variable gegenüber anlage.yml verloren ({sorted(ea - en)})")
    check(neu["services"][d]["container_name"] == f"telrise-{d}", f"{d}: Container telrise-{d}")
    for k in ("cpu_shares", "cpus", "network_mode", "cap_add", "ulimits"):
        if k in alt["services"][a]:
            check(neu["services"][d].get(k) == alt["services"][a][k], f"{d}: {k} wie anlage.yml")

check("TELRISE_WEB_PASS" not in neu["services"]["web"]["environment"], "web: kein TELRISE_WEB_PASS")
for k in ("TELRISE_ACME_SERVER", "LEGO_CA_CERTIFICATES"):
    alt_k = k.replace("TELRISE_", "CME_")
    check(neu["services"]["web"]["environment"][k] in ("${%s:-}" % k, "${%s:-${%s:-}}" % (k, alt_k)),
          f"web: {k} im Betrieb leer (Testhilfe)")
check(neu["services"]["web"]["environment"]["AGENT_URL"] == "http://${NETZ}.13:9095", "web: AGENT_URL")
check(neu["services"]["web"]["environment"]["AGENT_TOKEN"].startswith("${AGENT_TOKEN"), "web: AGENT_TOKEN aus .env")
check(neu["services"]["web"]["environment"].get("IMAGE_TAG") == "${IMAGE_TAG}", "web: IMAGE_TAG (Version für Standort-Proxys)")

# Module: Profile laut agent.MODULE
for modul, dienst in agent.MODULE.items():
    check(neu["services"][dienst].get("profiles") == [modul], f"{dienst}: Profil {modul}")
for d in agent.KERN:
    check("profiles" not in neu["services"][d], f"{d}: Kerndienst ohne Profil")

# Docker-Zugriff nur für den Agent
for d, s in neu["services"].items():
    sock = any("docker.sock" in str(v) for v in s.get("volumes", []))
    check(sock == (d == "agent"), f"{d}: docker.sock {'ja' if sock else 'nein'}")
agent_s = neu["services"]["agent"]
check("ports" not in agent_s, "agent: keine Ports")
check(agent_s["user"] == "0", "agent: root")
check(agent_s["restart"] == "unless-stopped", "agent: restart unless-stopped")
check(agent_s["networks"]["anlage"]["ipv4_address"] == "${NETZ}.13", "agent: feste IP .13")
check(agent_s["command"] == ["python3", "agent.py"], "agent: Startbefehl")
check("${TELRISE_ZIEL:-${CME_ZIEL:-/opt/telrise}}:${TELRISE_ZIEL:-${CME_ZIEL:-/opt/telrise}}" in agent_s["volumes"], "agent: Ziel unter gleichem Pfad")
for k in ("TELRISE_QUELLE", "AGENT_REGISTRY_HTTP", "AGENT_GESUND_WARTEN"):   # nur Ende-zu-Ende-Test, im Betrieb leer
    check(agent_s["environment"].get(k) in ("${" + k + ":-}", "${%s:-${%s:-}}" % (k, k.replace("TELRISE_", "CME_"))),
          f"agent: {k} nur aus der Umgebung, sonst leer")
check(neu["services"]["asterisk"]["networks"]["anlage"]["ipv4_address"] == "${NETZ}.10", "asterisk: .10")
# Port 5080 nur im Docker-Netz: Leitungen laufen über Kamailio (Task 6b), Asterisk veröffentlicht nur die Medien
for name, c_ in (("installation", neu["services"]["asterisk"]), ("anlage.yml", alt["services"]["anlage-asterisk"])):
    check(not any("5080" in str(x) or "5082" in str(x) for x in c_.get("ports", [])), f"asterisk ({name}): 5080 nicht auf dem Host")
    check(any("40200-40399" in str(x) for x in c_.get("ports", [])), f"asterisk ({name}): Medien weiter veröffentlicht")
check(neu["services"]["web"]["networks"]["anlage"]["ipv4_address"] == "${NETZ}.11", "web: .11")
check(neu["services"]["sprache"]["networks"]["anlage"]["ipv4_address"] == "${NETZ}.12", "sprache: .12")

# Traefik (B2)
t = neu["services"]["traefik"]
check(t["image"] == "${TRAEFIK_IMAGE:-traefik:v3.7.23}", "traefik: Image fest, für den Test überschreibbar")
check(t["container_name"] == "telrise-traefik", "traefik: Container")
check(t["networks"]["anlage"]["ipv4_address"] == "${NETZ}.14", "traefik: feste IP .14")
check(t["ports"] == ["0.0.0.0:80:80", "0.0.0.0:443:443"], "traefik: Ports 80 und 443 nur IPv4 (kein docker-proxy für IPv6)")
check(set(t["volumes"]) == {"./traefik/traefik.yml:/etc/traefik/traefik.yml:ro", "traefik:/data/traefik:ro",
                            "softphone:/data/push:ro"}, "traefik: Konfiguration, dynamische Datei und Zertifikat nur lesend")
check("ping" in " ".join(t["healthcheck"]["test"]), "traefik: Healthcheck über ping")
check("docker.sock" not in str(t), "traefik: kein Docker-Zugriff")
check(t["security_opt"] == ["no-new-privileges:true"] and t["cap_drop"] == ["ALL"] and "cap_add" not in t,
      "traefik: no-new-privileges, keine Capabilities")
check(t["user"] == "10001:10001", "traefik: als uid 10001 (liest key.pem von telrise)")
check(str(t["sysctls"]["net.ipv4.ip_unprivileged_port_start"]) == "0", "traefik: Ports < 1024 ohne Capability")
w_env = neu["services"]["web"]["environment"]
check(w_env["TRAEFIK_IP"] == "${NETZ}.14" and w_env["VERWALTUNG_NETZE"] == "${VERWALTUNG_NETZE:-}", "web: TRAEFIK_IP, VERWALTUNG_NETZE")
check(w_env["SIP_GW_NAME"] == "${SIP_GW_NAME:-}" and w_env["SIP_PUBLIC_DOMAIN"] == "${SIP_PUBLIC_DOMAIN:-}",
      "web: Gateway-Name aus .env (Vergleich im Haken)")
check("traefik:/data/traefik" in neu["services"]["web"]["volumes"], "web: Volume traefik schreibbar")
check(w_env["HOST_IP"] == "${HOST_IP}", "web: HOST_IP (Absender des Servers selbst zählt als Verwaltungsnetz)")
r_env = neu["services"]["rtpengine"]["environment"]
check(r_env["SIP_GW_NAME"] == "${SIP_GW_NAME:-}" and r_env["SIP_PUBLIC_DOMAIN"] == "${SIP_PUBLIC_DOMAIN:-}"
      and r_env["SIP_PUBLIC_IP"] == "${SIP_PUBLIC_IP:-}",
      "rtpengine: SIP_GW_NAME, SIP_PUBLIC_DOMAIN, SIP_PUBLIC_IP wie im CME-Stack (öffentliche Adresse im SDP)")
check("traefik" in neu["volumes"], "Volume traefik vorhanden")
k_env = neu["services"]["kamailio"]["environment"]
check(k_env["SIP_GW_NAME"] == "${SIP_GW_NAME:-}" and k_env["SIP_PUBLIC_DOMAIN"] == "${SIP_PUBLIC_DOMAIN:-}",
      "kamailio: SIP_GW_NAME und SIP_PUBLIC_DOMAIN leer, solange kein Zertifikat da ist")
check(not any(str(v).startswith("traefik:") for d_, s_ in neu["services"].items() if d_ not in ("web", "traefik")
              for v in s_.get("volumes", [])), "Volume traefik nur in web und traefik")

# Tunnel zu den Standort-Proxys: aus dem Kamailio-Image, ohne Standorte aus (Exit 0, kein Neustart)
for datei, dienste_ in (("neu", neu), ("alt", alt)):
    g = dienste_["services"]["wg"]
    check(g["entrypoint"] == ["/usr/local/bin/wg.sh", "zentrale"] and "/telrise-kamailio:" in g["image"], f"wg ({datei}): wg.sh zentrale aus telrise-kamailio")
    check(g["network_mode"] == "host" and g["cap_add"] == ["NET_ADMIN"] and g["restart"] == "on-failure",
          f"wg ({datei}): Host-Netz, NET_ADMIN, restart on-failure")
    netz = "${NETZ}" if datei == "neu" else "${NETZ:-172.30.77}"
    check(g["environment"] == {"STANDORTE": "${STANDORTE:-}", "WG_NETZ": "${WG_NETZ:-10.99.0}",
                               "WG_WEB_ZIEL": f"{netz}.11:8091", "WG_KONFERENZ_ZIEL": f"{netz}.16:8098", "TZ": "Europe/Berlin"},
          f"wg ({datei}): STANDORTE leer, WG_NETZ mit Standard, DNAT an telrise (.11:8091)")
    w_ = dienste_["services"][ALT["web"] if datei == "alt" else "web"]
    check(w_["networks"]["anlage"]["ipv4_address"] == f"{netz}.11" and "127.0.0.1:8091:8091" in w_["ports"],
          f"web ({datei}): feste Adresse .11, Tunnelport 8091 nur auf 127.0.0.1 veröffentlicht")
    k_ = dienste_["services"]["konferenz"]
    check(k_["networks"]["anlage"]["ipv4_address"] == f"{netz}.16" and k_["ports"] == ["127.0.0.1:8098:8098"],
          f"konferenz ({datei}): feste Adresse .16, Webinar 8098 nur auf 127.0.0.1 veröffentlicht")
    check(g["volumes"] == ["softphone:/data/push"] and "ports" not in g and "profiles" not in g, f"wg ({datei}): Volume softphone, keine Ports, kein Profil")
    check(dienste_["services"][ALT["web"] if datei == "alt" else "web"]["environment"]["WG_NETZ"] == "${WG_NETZ:-10.99.0}",
          f"web ({datei}): WG_NETZ wie wg")
check("wg" not in agent.KERN and {"STANDORTE", "WG_NETZ"} <= set(agent.UMGEBUNG_ERLAUBT),
      "wg: kein Kerndienst, STANDORTE und WG_NETZ über den Agent (Karte Standorte)")

# statische Traefik-Konfiguration: Text prüfen (kein YAML-Parser im Testimage)
tt = open(os.path.join(ROOT, "installation", "traefik", "traefik.yml"), encoding="utf-8").read()
tz = [ohne_kommentar(z).rstrip() for z in tt.splitlines()]
tz = [z for z in tz if z.strip()]
check("  web:" in tz and '    address: ":80"' in tz and "  websecure:" in tz and '    address: ":443"' in tz, "traefik.yml: Entrypoints web und websecure")
check(not any(w_ in "\n".join(tz) for w_ in ("forwardedHeaders", "trustedIPs", "proxyProtocol", "insecure")),
      "traefik.yml: kein forwardedHeaders, trustedIPs, proxyProtocol, insecure")
check("api:" not in tz and "accessLog:" not in tz and "certificatesResolvers:" not in tz, "traefik.yml: kein Dashboard, kein Zugriffsprotokoll, kein ACME")
check("  file:" in tz and "    directory: /data/traefik/dyn" in tz and "    watch: true" in tz, "traefik.yml: File-Provider mit watch")
check("ping:" in tz and "  entryPoint: ping" in tz and '    address: ":8082"' in tz, "traefik.yml: ping auf eigenem Entrypoint")
check("  level: INFO" in tz, "traefik.yml: Protokollstufe INFO")

# Images: fester Tag aus .env, nie latest (außer whisper mit fester Version)
for d, s in neu["services"].items():
    img = s["image"]
    if d == "traefik":
        check(re.fullmatch(r"\$\{TRAEFIK_IMAGE:-traefik:v\d+\.\d+\.\d+\}", img), f"traefik: feste Version ({img})")
    elif d == "whisper":
        check(re.fullmatch(r"onerahmet/openai-whisper-asr-webservice:v\d+\.\d+\.\d+", img), f"whisper: feste Version ({img})")
    else:
        check(re.search(r":\$\{IMAGE_TAG:\?[^}]+\}$", img) is not None, f"{d}: Tag ${{IMAGE_TAG:?…}}")
    check("latest" not in img, f"{d}: kein latest")

# Volumes: die gesicherten müssen es geben
for v in agent.VOLUMES:
    check(v in neu["volumes"], f"Volume {v} vorhanden")
for v, wo in (("config", "web"), ("softphone", "web"), ("kamailio", "kamailio"), ("asterisk", "asterisk"), ("spool", "web")):
    check(any(str(x).startswith(v + ":") for x in neu["services"][wo]["volumes"]), f"Volume {v} wird in {wo} benutzt")

# Zentraler Push-Dienst (B4): Standard-URL in relay und web; seit den Einstellungen in der Oberfläche über den Agent
for d in ("relay", "web"):
    check(neu["services"][d]["environment"].get("PUSH_ZENTRALE_URL") == "${PUSH_ZENTRALE_URL:-}",
          f"{d}: PUSH_ZENTRALE_URL ohne Standard")
check("PUSH_ZENTRALE_URL" in agent.UMGEBUNG_ERLAUBT, "PUSH_ZENTRALE_URL über den Agent änderbar (Karte Push-Zentrale)")

# Image des Relays: alle Module (pushenc, zentrale, weiterleitung) per Glob, keine Testdateien im Ordner
df = [z.strip() for z in open(os.path.join(ROOT, "push-relay", "Dockerfile"), encoding="utf-8")]
check("COPY *.py ./" in df, "push-relay/Dockerfile: COPY *.py ./")
py = sorted(f for f in os.listdir(os.path.join(ROOT, "push-relay")) if f.endswith(".py"))
check(py == ["fehlversuche.py", "oberflaeche.py", "oberflaeche_seite.py", "pushenc.py", "relay.py", "support.py", "support_seite.py", "tickets.py", "tickets_mcp.py", "weiterleitung.py", "zentrale.py"], f"push-relay: nur die Module des Relays ({py})")

# Stack der Zentrale (nur vorbereitet, Ausrollen macht Thomas)
zs = lesen(os.path.join(ROOT, "push-zentrale", "docker-compose.yml"))
check(set(zs["services"]) == {"zentrale", "fail2ban", "update"}, "push-zentrale: Dienste zentrale, fail2ban, update")
zf = zs["services"]["fail2ban"]
check(zf["entrypoint"] == ["/usr/local/bin/f2b.sh", "dienst"] and zf["cap_add"] == ["NET_ADMIN"] and zf["network_mode"] == "host"
      and zf["volumes"] == ["fehlversuche:/fehlversuche", "fail2ban:/data/fail2ban"],
      "push-zentrale fail2ban: f2b.sh, NET_ADMIN, sieht nur die Fehlversuche, nicht die Schlüssel")
check(open(os.path.join(ROOT, "fehlversuche.py")).read() == open(os.path.join(ROOT, "push-relay", "fehlversuche.py")).read(),
      "fehlversuche.py: in push-relay gleich")
z = zs["services"]["zentrale"]
check(re.fullmatch(r"\$\{IMAGE_PREFIX:-ghcr\.io/twiederh\}/telrise-push-relay:\$\{IMAGE_TAG:\?[^}]+\}", z["image"]) is not None,
      f"zentrale: Image telrise-push-relay mit Tag ${{IMAGE_TAG:?…}} ({z['image']})")
check(z["container_name"] == "telrise-push-zentrale", "zentrale: Container telrise-push-zentrale")
ze = z["environment"]
check(ze["RELAY_ROLLE"] == "zentral", "zentrale: RELAY_ROLLE zentral")
check(ze["RELAY_HTTP_HOST"] == "0.0.0.0" and str(ze["RELAY_HTTP_PORT"]) == "8093", "zentrale: hört auf 0.0.0.0:8093 (hinter Traefik)")
check(ze["RELAY_DATA_DIR"] == "/data", "zentrale: Daten unter /data")
check({"PUBLIC_URL", "OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_GRUPPE", "TZ"} <= set(ze), "zentrale: Anmeldung über Pocket ID")
check("PUSH_ZENTRALE_URL" not in ze, "zentrale: leitet nicht weiter")
check("ports" not in z and "network_mode" not in z, "zentrale: kein Port auf dem Host")
check(z["volumes"] == ["daten:/data", "fehlversuche:/fehlversuche", "wunsch:/wunsch", "stand:/stand:ro"] and {"daten", "fehlversuche"} <= set(zs["volumes"]),
      "zentrale: Volumes daten und fehlversuche")
hc = z["healthcheck"]["test"]
check(hc[:2] == ["CMD", "python3"] and "http://127.0.0.1:8093/health" in " ".join(hc), "zentrale: Healthcheck GET /health mit python3")
check(z["networks"] == ["proxy"] and zs["networks"]["proxy"]["external"] == "true", "zentrale: nur Netz proxy (extern)")
lab = set(z["labels"])
for l in ("traefik.enable=true", "traefik.docker.network=proxy",
          "traefik.http.routers.push-zentrale.rule=Host(`${PUSH_HOST}`)",
          "traefik.http.routers.push-zentrale.entrypoints=https",
          "traefik.http.routers.push-zentrale.tls.certresolver=letsencrypt",
          "traefik.http.services.push-zentrale.loadbalancer.server.port=8093"):
    check(l in lab, f"zentrale: Label {l}")
check(all("docker.sock" not in str(s) for d, s in zs["services"].items() if d != "update"), "push-zentrale: Docker-Zugriff nur für update")
zu = zs["services"]["update"]
check("ports" not in zu and zu["cap_drop"] == ["ALL"] and "daten:/data" not in str(zu["volumes"]), "push-zentrale update: kein Port, keine Rechte, keine Push-Schlüssel")
# jede Variable des Stacks muss der Dienst update kennen, sonst ginge sie beim ersten Update verloren
sys.path.insert(0, os.path.join(ROOT, "kamailio"))
import push_update
gebraucht = set(re.findall(r"\$\{([A-Z0-9_]+)", str(zs["services"]))) - {"IMAGE_TAG"}
check(gebraucht == set(push_update.ru.VARIABLEN) and gebraucht <= set(zu["environment"]), f"push-zentrale update: alle Variablen ({gebraucht ^ set(push_update.ru.VARIABLEN)})")

# Container ohne Namen des CME-Stacks
for d, s in neu["services"].items():
    check(s["container_name"] == f"telrise-{d}", f"{d}: Containername")

# Stack des Standort-Proxys (installation/docker-compose.standort.yml)
st = lesen(os.path.join(ROOT, "installation", "docker-compose.standort.yml"))
check(st["name"] == "telrise-standort", "Standort: Projekt telrise-standort")
check(set(st["services"]) == {"wg", "kamailio", "rtpengine", "cisco"}, "Standort: wg, kamailio, rtpengine, cisco")
for d, s in st["services"].items():
    check(s["container_name"] == f"telrise-standort-{d}", f"Standort {d}: Containername")
    check(s["network_mode"] == "host" and "ports" not in s, f"Standort {d}: Host-Netz")
    check(s["environment"]["WG_DATA"] == "/data/wg" and s["volumes"][0].startswith("./wg:/data/wg"), f"Standort {d}: Kopplung im Ordner ./wg")
check(st["services"]["wg"]["entrypoint"] == ["/usr/local/bin/wg.sh", "standort"], "Standort wg: wg.sh standort")
check(st["services"]["kamailio"]["environment"]["KAMAILIO_ROLLE"] == "standort", "Standort kamailio: Rolle standort")
check(st["services"]["rtpengine"]["environment"]["RTPENGINE_ROLLE"] == "standort", "Standort rtpengine: Rolle standort")
# LAN_IP nur als Überschreibung: ohne .env leer, dann ermitteln Kamailio und rtpengine das LAN selbst
check(all(st["services"][d]["environment"]["LAN_IP"] == "${LAN_IP:-}" for d in ("kamailio", "rtpengine")),
      "Standort: LAN_IP nicht Pflicht")
check("volumes" not in st or "wg" not in st["volumes"], "Standort: kein Volume wg")
check(all(v.startswith("./wg:/data/wg") for d in ("kamailio", "rtpengine") for v in st["services"][d]["volumes"] if "/data/wg" in v)
      and st["services"]["wg"]["volumes"] == ["./wg:/data/wg"], "Standort: ./wg (kamailio, rtpengine nur lesend)")
check(all(v.endswith(":ro") for d in ("kamailio", "rtpengine") for v in st["services"][d]["volumes"] if "/data/wg" in v),
      "Standort: ./wg nur lesend bei kamailio und rtpengine")
check(st["services"]["wg"]["environment"]["CA_DATEI"] == "${CA_DATEI:-}", "Standort wg: CA_DATEI")
check(all(k in ("KAMAILIO_ROLLE", "RTPENGINE_ROLLE", "LAN_IP", "WG_DATA", "TZ", "CA_DATEI")
          for s in st["services"].values() for k in s["environment"]), "Standort: keine weiteren Einstellungen über .env")
# Stack des Rand-Proxys (installation/docker-compose.rand.yml, R1)
rd = lesen(os.path.join(ROOT, "installation", "docker-compose.rand.yml"))
check(rd["name"] == "telrise-rand", "Rand: Projekt telrise-rand")
check(set(rd["services"]) == {"wg", "kamailio", "rtpengine", "traefik", "relay", "xmpp", "update", "zeuge", "vpn"}, "Rand: wg, kamailio, rtpengine, traefik, relay, xmpp, update, zeuge, vpn")
xm = rd["services"]["xmpp"]
check("telrise-kamailio:" in xm["image"] and xm["volumes"] == ["./wg:/data/wg:ro"] and xm["cap_drop"] == ["ALL"]
      and "no-new-privileges:true" in xm["security_opt"], "Rand xmpp: vorhandenes Image, ./wg nur lesend, wenige Capabilities")
for d, s in rd["services"].items():
    check(s["container_name"] == f"telrise-rand-{d}", f"Rand {d}: Containername")
    check(s["network_mode"] == "host" and "ports" not in s, f"Rand {d}: Host-Netz")
    check(s["labels"]["com.centurylinklabs.watchtower.enable"] == "false", f"Rand {d}: ohne Watchtower")
check(rd["services"]["wg"]["entrypoint"] == ["/usr/local/bin/wg.sh", "rand"] and rd["services"]["wg"]["volumes"] == ["./wg:/data/wg"],
      "Rand wg: wg.sh rand, Ordner ./wg")
check(rd["services"]["kamailio"]["environment"]["KAMAILIO_ROLLE"] == "rand"
      and rd["services"]["kamailio"]["cap_add"] == ["NET_ADMIN"], "Rand kamailio: Rolle rand, NET_ADMIN für fail2ban")
check(rd["services"]["rtpengine"]["environment"]["RTPENGINE_ROLLE"] == "rand"
      and rd["services"]["rtpengine"]["environment"]["RAND_OEFFENTLICH"] == "${RAND_OEFFENTLICH:-}", "Rand rtpengine: Rolle rand, RAND_OEFFENTLICH")
check(rd["services"]["relay"]["environment"]["RELAY_ROLLE"] == "rand"
      and rd["services"]["relay"]["environment"]["RELAY_HTTP_HOST"] == "127.0.0.1"
      and rd["services"]["relay"]["environment"]["RELAY_LOCALPUSH_HOST"] == "127.0.0.1", "Rand relay: Rolle rand, nur 127.0.0.1")
rl = rd["services"]["relay"]
check(rl["environment"]["RELAY_RAND_DIR"] == "/data/wg/rand" and "./wg/rand:/data/wg/rand:ro" in rl["volumes"]
      and rl.get("cap_drop") == ["ALL"] and not rl.get("cap_add"), "Rand relay: rand/ nur lesend, ohne Capabilities")
tr = rd["services"]["traefik"]
check(tr["image"] == "${TRAEFIK_IMAGE:-traefik:v3.7.23}" and tr["cap_drop"] == ["ALL"] and tr["cap_add"] == ["NET_BIND_SERVICE"]
      and "no-new-privileges:true" in tr["security_opt"], "Rand traefik: Image, nur NET_BIND_SERVICE, no-new-privileges")
check(tr["volumes"] == ["./traefik/rand.yml:/etc/traefik/traefik.yml:ro", "./wg/rand/traefik:/etc/traefik/dyn:ro"],
      "Rand traefik: statische Datei und dynamische aus dem Abruf, nur lesend")
check(all(v.endswith(":ro") for d in ("kamailio", "rtpengine") for v in rd["services"][d]["volumes"] if "/data/wg" in v),
      "Rand: ./wg nur lesend bei kamailio und rtpengine")
check([d for d, s in rd["services"].items() if "docker.sock" in str(s)] == ["update"], "Rand: Docker-Zugriff nur für update")
check(rd["services"]["update"]["cap_drop"] == ["ALL"] and ".:/ziel" in rd["services"]["update"]["volumes"], "Rand update: ohne Capabilities, Ordner der Installation")
tstat = lesen(os.path.join(ROOT, "installation", "traefik", "rand.yml"))
check(tstat["entryPoints"]["web"]["address"] == ":80" and tstat["entryPoints"]["websecure"]["address"] == ":443"
      and tstat["entryPoints"]["ping"]["address"].startswith("127.0.0.1:") and tstat["providers"]["file"]["directory"] == "/etc/traefik/dyn"
      and "forwardedHeaders" not in str(tstat) and "certificatesResolvers" not in tstat, "Rand traefik.yml: 80/443, Ping lokal, kein ACME")
# Rand-Proxy als Portainer-Stack hinter vorhandenem Traefik
rp = lesen(os.path.join(ROOT, "installation", "docker-compose.rand.portainer.yml"))
check(rp["name"] == "telrise-rand" and set(rp["services"]) == {"wg", "kamailio", "rtpengine", "relay", "xmpp", "weg-innen", "weg-aussen", "update", "zeuge", "vpn"},
      "Rand Portainer: Dienste ohne eigenen Traefik")
check([v for s in rp["services"].values() for v in s.get("volumes", []) if v.startswith((".", "/"))] == ["/var/run/docker.sock:/var/run/docker.sock"],
      "Rand Portainer: nur benannte Volumes (kein Projektordner im Web-Editor)")
for d in ("wg", "kamailio", "rtpengine", "relay", "xmpp"):
    weg = {"RAND_TEST_DRAUSSEN", "CA_DATEI"}
    a, b = rd["services"][d], rp["services"][d]
    check({k: v for k, v in a.items() if k not in ("volumes", "environment")} == {k: v for k, v in b.items() if k not in ("volumes", "environment")}
          and {k: v for k, v in a["environment"].items() if k not in weg}.items() <= b["environment"].items(),
          f"Rand Portainer {d}: wie im Stack von install.sh")
check([d for d, s in rp["services"].items() if s.get("network_mode") != "host"] == ["weg-aussen"]
      and not any("ports" in s for s in rp["services"].values()), "Rand Portainer: nur weg-aussen im Netz von Traefik, keine Ports")
check("KOPPEL_CODE" in rp["services"]["wg"]["environment"]
      and not any("KOPPEL_CODE" in s["environment"] for d, s in rp["services"].items() if d != "wg"), "Rand Portainer: Code nur bei wg")
check([d for d, s in rp["services"].items() if "docker.sock" in str(s)] == ["update"], "Rand Portainer: Docker-Zugriff nur für update")

# Härtung: no-new-privileges bei jedem Dienst aller Stacks; cap_drop ALL überall außer dort, wo root mit vielen Rechten
# arbeitet (Kamailio mit fail2ban, wg, fail2ban, Agent) – dort bewusst nur no-new-privileges
NNP = ["no-new-privileges:true"]
MIT_RECHTEN = {"kamailio", "anlage-kamailio", "wg", "fail2ban", "agent"}
for name, stack in (("Installation", neu), ("anlage.yml", alt), ("Standort", st), ("Rand", rd), ("Rand Portainer", rp), ("push-zentrale", zs)):
    for d, s in stack["services"].items():
        check(s.get("security_opt") == NNP, f"{name} {d}: no-new-privileges")
        check(s.get("cap_drop") == ["ALL"] or d in MIT_RECHTEN, f"{name} {d}: cap_drop ALL")
for stack in (neu, alt):
    for d, s in stack["services"].items():
        if d.endswith("asterisk"):
            check(s["cap_add"] == ["CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID", "SETUID", "SETGID", "KILL"], f"{d}: Capabilities des Entrypoints")
        elif d.endswith("recorder"):
            check(s["cap_add"] == ["CHOWN", "FOWNER", "SETUID", "SETGID"], f"{d}: chown, dann setpriv auf uid 10001")
        elif s.get("cap_drop") == ["ALL"] and d not in ("cisco", "cisco-vpn", "support"):
            check("cap_add" not in s, f"{d}: ohne Capabilities")
for d, s in neu["services"].items():
    # ein Gerät, das auf dem Server fehlt, ließe „up -d“ für alle Dienste scheitern (02.01.: /dev/net/tun)
    check("devices" not in s, f"{d}: verlangt kein Gerät des Servers")
w = neu["services"]["whisper"]
check(w["volumes"] == ["whisper-cache:/root/.cache"] and "ports" not in w and "docker.sock" not in str(w),
      "whisper (fremdes Image): nur der eigene Zwischenspeicher, kein Port")
print("alle Prüfungen bestanden")
