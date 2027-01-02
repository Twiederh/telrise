#!/usr/bin/env python3
"""Standort-Proxy: holt alle 60 s (mit zwei Rand-Proxys alle 15 s) die Daten des Standorts von der Zentrale (Notrufleitung, Absender je Anschluss).

GET <zentrale_url>/client/v1/standort/daten mit Authorization: Bearer <token>; beides steht in WG_DATA/standort.json
(Kopplung). HTTP nur an die Tunneladresse der Zentrale (zentrale_wg_ip, Port TUNNEL_WEB_PORT; „Zentrale verbindet“,
der Tunnel verschlüsselt), sonst nur HTTPS. Bei Erfolg: WG_DATA/notruf.json (0600, Antwort der Zentrale) und WG_DATA/abruf.ok (Zeit des Abrufs),
beide atomar. Bei Fehler bleibt die alte Datei stehen, der Notbetrieb arbeitet mit dem letzten Stand.
Der Token und die Zugangsdaten der Notrufleitung erscheinen nie im Protokoll. Nur Standardbibliothek.

Rand-Proxy (R1, wg.sh rand): Trägt die Antwort einen Block "rand", entstehen daraus Dateien unter WG_DATA/rand/
(Ordner 0700, Dateien 0600, atomar, nur bei Änderung): ha1 (Zeilen „geraet ha1 nummer“), leitungen.json,
anschluesse.json, rufnummern.json, push.json, geraete.json (Push-Schlüssel je Instanz), domains.json, oeffentlich, tls/cert.pem und
tls/key.pem (weg, wenn tls null ist), update.json (automatisches Update) und traefik/telrise.yml (dynamische Konfiguration von Traefik am Rand: :443
/client/v1/ und :80 /.well-known/acme-challenge/ an telrise der Zentrale durch den Tunnel, Zertifikat als PEM-Inhalt;
gehört wie alles hier root, Traefik liest als root ohne weitere Rechte als NET_BIND_SERVICE). notruf.json enthält den Block dann nicht (die Geheimnisse liegen nur
einmal auf der Platte). Inhalte nie im Protokoll.
"""
import http.client
import ipaddress
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

WG_DATA = Path(os.environ.get("WG_DATA", "/data/wg"))
TAKT = 60
TAKT_PAAR = 15         # zwei Rand-Proxys: so schnell erfährt der andere, dass er die Leitungen übernimmt
ZEITLIMIT = 15
PAUSE_MAX = 300                        # längste Pause nach HTTP 429 (Retry-After)
TUNNEL_WEB_PORT = 8091                 # telrise der Zentrale durch den Tunnel (standort_proxy.TUNNEL_WEB_PORT)


class Gedrosselt(RuntimeError):
    """HTTP 429 der Zentrale: der nächste Versuch kommt erst nach `pause` Sekunden"""
    def __init__(self, text: str, pause: int):
        super().__init__(text)
        self.pause = pause


class _KeineUmleitung(urllib.request.HTTPRedirectHandler):
    """Den Token nie an eine andere Adresse mitschicken"""
    def redirect_request(self, *args, **kwargs):
        return None


_OEFFNER = urllib.request.build_opener(_KeineUmleitung)


def _oeffner():
    """Mit CA_DATEI (nur Installationstest, z. B. Pebble) ein eigener Vertrauensanker, sonst die Standardprüfung"""
    ca = os.environ.get("CA_DATEI", "").strip()
    if not ca:
        return _OEFFNER
    return urllib.request.build_opener(_KeineUmleitung, urllib.request.HTTPSHandler(
        context=ssl.create_default_context(cafile=ca)))


def _schreiben(pfad: Path, inhalt: bytes, rechte: int) -> None:
    tmp = pfad.with_name(f".{pfad.name}.tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, rechte)
    with os.fdopen(fd, "wb") as f:
        f.write(inhalt)
        f.flush()
        os.fsync(f.fileno())           # erst auf der Platte, dann umbenennen: nach Stromausfall keine leere Datei
    tmp.replace(pfad)


def _wenn_anders(pfad: Path, inhalt: bytes, rechte: int = 0o600) -> None:
    """Nur schreiben, wenn sich der Inhalt geändert hat (Kamailio und Traefik lesen bei neuer Änderungszeit neu)"""
    try:
        if pfad.read_bytes() == inhalt:
            return
    except OSError:
        pass
    _schreiben(pfad, inhalt, rechte)


def _ordner(pfad: Path) -> None:
    pfad.mkdir(mode=0o700, exist_ok=True)
    os.chmod(pfad, 0o700)


_HA1_TEIL = {"geraet": re.compile(r"[A-Za-z0-9._@+-]{1,128}"), "ha1": re.compile(r"[0-9a-fA-F]{32,64}"),
             "nummer": re.compile(r"[0-9+*#]{1,32}")}


def _ha1_zeilen(liste) -> bytes:
    """Zeilen „geraet ha1 nummer“; Einträge mit Leerzeichen oder fremden Zeichen fallen heraus (sonst verschöbe ein
    Wert die Spalten)"""
    zeilen = []
    for e in liste:
        if isinstance(e, dict) and all(isinstance(e.get(k), str) and m.fullmatch(e[k]) for k, m in _HA1_TEIL.items()):
            zeilen.append(f"{e['geraet']} {e['ha1']} {e['nummer']}\n")
    return "".join(zeilen).encode()


def _json(wert) -> bytes:
    return (json.dumps(wert, ensure_ascii=False, sort_keys=True, indent=1) + "\n").encode()


KONFERENZ_PORT = 8098                       # wie wg.sh
WEBINAR_WS = "/client/v1/webinar/ws"


def traefik_dyn(zentrale_wg_ip: str, tls) -> bytes:
    """Dynamische Konfiguration von Traefik am Rand (JSON in einer .yml-Datei: der File-Provider übergeht .json).
    Nur fünf Router, alles andere beantwortet Traefik mit 404."""
    ziel = f"http://{zentrale_wg_ip}:{TUNNEL_WEB_PORT}"
    http = {
        "routers": {
            "rand-app": {"rule": "PathPrefix(`/client/v1/`)", "entryPoints": ["websecure"], "service": "rand-zentrale",
                         "middlewares": ["rand-rate"], "tls": {}},
            # Dritte Stelle für die Redundanz (rand_zeuge.py hier am Rand), längere Regel = Vorrang vor rand-app
            "rand-zeuge": {"rule": "Path(`/client/v1/zeuge`)", "entryPoints": ["websecure"], "service": "rand-zeuge",
                           "priority": 100, "middlewares": ["rand-rate"], "tls": {}},
            # Webinar im Browser: WebSocket gleich zur Videobrücke der Zentrale (konferenz/webinar.py), telrise reicht keine weiter
            "rand-webinar": {"rule": f"Path(`{WEBINAR_WS}`)", "entryPoints": ["websecure"], "service": "rand-webinar",
                             "priority": 100, "middlewares": ["rand-rate-webinar"], "tls": {}},
            "rand-webinar-seite": {"rule": "PathPrefix(`/client/v1/webinar/`)", "entryPoints": ["websecure"], "service": "rand-zentrale",
                                   "priority": 90, "middlewares": ["rand-rate-webinar"], "tls": {}},
            "rand-acme": {"rule": "PathPrefix(`/.well-known/acme-challenge/`)", "entryPoints": ["web"],
                          "service": "rand-zentrale"},
        },
        "middlewares": {"rand-rate": {"rateLimit": {"average": 10, "burst": 40}},      # wie telrise-rate (traefik_dyn.py)
                        "rand-rate-webinar": {"rateLimit": {"average": 50, "burst": 200}}},    # wie telrise-rate-web
        "services": {"rand-zentrale": {"loadBalancer": {"servers": [{"url": ziel}]}},
                     "rand-webinar": {"loadBalancer": {"servers": [{"url": f"http://{zentrale_wg_ip}:{KONFERENZ_PORT}"}]}},
                     "rand-zeuge": {"loadBalancer": {"servers": [{"url": "http://127.0.0.1:8094"}]}}},
    }
    doc = {"http": http}
    if tls:
        doc["tls"] = {"certificates": [{"certFile": tls["cert"], "keyFile": tls["key"]}]}
    return (json.dumps(doc, sort_keys=True, indent=2) + "\n").encode()


def _rand_pruefen(rand, kopplung: dict) -> None:
    """Ganzer Block brauchbar? Sonst nichts schreiben (der Rand arbeitet mit dem letzten Stand weiter)"""
    ok = (isinstance(rand, dict) and isinstance(rand.get("ha1"), list)
          and all(isinstance(rand.get(k), list) for k in ("leitungen", "anschluesse", "rufnummern"))
          and isinstance(rand.get("geraete_schluessel", {}), dict)
          and (rand.get("push") is None or isinstance(rand["push"], dict))
          and (rand.get("domains") is None or isinstance(rand["domains"], dict))
          and (rand.get("tls") is None or (isinstance(rand["tls"], dict) and isinstance(rand["tls"].get("cert"), str)
                                           and isinstance(rand["tls"].get("key"), str)
                                           and rand["tls"]["cert"] and rand["tls"]["key"])))
    zw = kopplung.get("zentrale_wg_ip")
    try:
        ipaddress.IPv4Address(zw)
    except (ValueError, TypeError):
        ok = False
    if not ok:
        raise RuntimeError("Rand-Daten der Zentrale unbrauchbar")


def rand_schreiben(rand: dict, kopplung: dict) -> None:
    """Dateien des Rands unter WG_DATA/rand/ (siehe oben); erst nach _rand_pruefen"""
    rd = WG_DATA / "rand"
    _ordner(rd)
    _wenn_anders(rd / "ha1", _ha1_zeilen(rand["ha1"]))
    for name, schluessel in (("leitungen.json", "leitungen"), ("anschluesse.json", "anschluesse"),
                             ("rufnummern.json", "rufnummern"), ("push.json", "push"),
                             ("geraete.json", "geraete_schluessel"), ("domains.json", "domains")):
        _wenn_anders(rd / name, _json(rand.get(schluessel, {} if schluessel == "geraete_schluessel" else None)))
    # Notbetrieb (Notrufleitung, RAND_ERSATZ_NACH); ältere Zentrale ohne das Feld: {} (Standardwerte am Rand)
    nb = rand.get("notbetrieb")
    _wenn_anders(rd / "notbetrieb.json", _json(nb if isinstance(nb, dict) else {}))
    # Namen für Kamailio am Rand: Gateway-Name, Realm des Digest, eigene Domains für Adressanrufe von draußen
    _wenn_anders(rd / "name.json", _json({k: rand.get(k) or ("" if k != "eigene_domains" else [])
                                          for k in ("sip_gw_name", "sip_domain", "eigene_domains")}))
    # Chat mit fremden XMPP-Servern (rand_xmpp.py); ohne Angabe aus
    x = rand.get("xmpp")
    _wenn_anders(rd / "xmpp.json", _json(x if isinstance(x, dict) else {"an": False}))
    # Dritte Stelle für die Redundanz (rand_zeuge.py); leer ohne zweiten Server oder bei einer älteren Zentrale
    z = rand.get("zeuge")
    _wenn_anders(rd / "zeuge.json", _json(z if isinstance(z, dict) else {}))
    # VPN der Cisco-Telefone (rand_vpn.py); ohne Angabe aus
    v = rand.get("vpn")
    _wenn_anders(rd / "vpn.json", _json(v if isinstance(v, dict) else {}))
    # Öffentliche Adresse hinter einem Router (Tab der Zentrale); leer = RAND_OEFFENTLICH bzw. Adresse der Standardroute.
    # Kamailio und rtpengine des Rands lesen die Datei und starten bei einer Änderung neu. Fehlt das Feld (ältere
    # Zentrale) oder ist es unbrauchbar, bleibt der alte Stand.
    try:
        o = rand["oeffentlich"]
        _wenn_anders(rd / "oeffentlich", (f"{ipaddress.IPv4Address(o)}\n" if o else "").encode())
    except (KeyError, ValueError, TypeError):
        pass
    tls = rand.get("tls")
    if tls:
        _ordner(rd / "tls")
        _wenn_anders(rd / "tls" / "cert.pem", tls["cert"].encode())
        _wenn_anders(rd / "tls" / "key.pem", tls["key"].encode())
    else:
        for n in ("cert.pem", "key.pem"):
            (rd / "tls" / n).unlink(missing_ok=True)
    _ordner(rd / "traefik")
    _wenn_anders(rd / "traefik" / "telrise.yml", traefik_dyn(kopplung["zentrale_wg_ip"], tls))


def update_schreiben(image_tag, schalter) -> None:
    """Vorgabe für das automatische Update (rand_update.py): Version der Zentrale und die Schalter aus ihrem Tab
    „Proxy“. Eine ältere Zentrale schickt keine Schalter: dann gilt der letzte Stand, sonst „an“."""
    datei = WG_DATA / "rand" / "update.json"
    try:
        alt = json.loads(datei.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        alt = {}
    s = schalter if isinstance(schalter, dict) else alt if isinstance(alt, dict) else {}
    ziel = image_tag if isinstance(image_tag, str) and re.fullmatch(r"[0-9a-f]{40}", image_tag) else None
    jetzt = s.get("jetzt")
    _wenn_anders(datei, _json({"ziel": ziel, "auto": s.get("auto") is not False,
                               "jetzt": jetzt if isinstance(jetzt, int) and not isinstance(jetzt, bool) else 0}))


def fehlversuche_schreiben(liste) -> None:
    """Falsche App-Schlüssel, die telrise der Zentrale über den Rand gesehen hat, für fail2ban am Rand (f2b.sh).
    [[Kennung, Adresse], …]; die Zentrale schickt die letzten 10 min, neu ist nur, was über f2b-web.stand liegt."""
    rd = WG_DATA / "rand"
    try:
        stand = int((rd / "f2b-web.stand").read_text())
    except (OSError, ValueError):
        stand = 0
    neu = []
    for e in liste if isinstance(liste, list) else []:
        try:
            if int(e[0]) > stand:
                neu.append((int(e[0]), str(ipaddress.ip_address(e[1]))))
        except (ValueError, TypeError, IndexError, KeyError):
            continue
    if not neu:
        return
    log = rd / "f2b-web.log"
    voll = log.exists() and log.stat().st_size > 512 * 1024
    with open(log, "w" if voll else "a", encoding="utf-8") as f:
        f.writelines(f"{time.strftime('%Y-%m-%d %H:%M:%S')} F2B: falscher Schlüssel von {ip}\n" for _, ip in neu)
    _schreiben(rd / "f2b-web.stand", str(max(k for k, _ in neu)).encode(), 0o600)


def durch_tunnel(url: str, kopplung: dict) -> bool:
    """Genau http://<zentrale_wg_ip>:TUNNEL_WEB_PORT (ohne Pfad, Zugangsdaten, Abfrage): der Weg durch den Tunnel.
    zentrale_wg_ip muss <WG_NETZ>.1 sein: im /24 der eigenen wg_ip, auf .1, nicht die eigene Adresse."""
    zw, wg = kopplung.get("zentrale_wg_ip"), kopplung.get("wg_ip")
    if not isinstance(zw, str) or not isinstance(wg, str):
        return False
    try:
        z, w = ipaddress.IPv4Address(zw), ipaddress.IPv4Address(wg)
    except (ValueError, TypeError):
        return False
    netz = ipaddress.IPv4Network(f"{w}/24", strict=False)
    if z not in netz or z != netz.network_address + 1 or z == w:
        return False
    return url == f"http://{zw}:{TUNNEL_WEB_PORT}"


ZUSTAND_FRISCH = 90     # s: ältere Zustände (Kamailio des Rands hängt) meldet der Abruf nicht


def zustand_anhang(jetzt: float | None = None) -> str:
    """Rand-Proxy: Anmeldungen der Leitungen beim Anbieter und Notbetrieb (zustand/zustand.json, schreibt Kamailio
    des Rands) als ?leitungen=<id>:<0|1>,…&notbetrieb=<0|1>. Fehlt die Datei oder ist sie alt: nichts (die Zentrale
    zeigt dann „unbekannt“). Nur Nummern der Leitungen, nie Kürzel oder Zugangsdaten."""
    try:
        z = json.loads((WG_DATA / "zustand" / "zustand.json").read_text(encoding="utf-8"))
        zeit = float(z["zeit"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    if (time.time() if jetzt is None else jetzt) - zeit > ZUSTAND_FRISCH:
        return ""
    ln = z.get("leitungen") if isinstance(z.get("leitungen"), dict) else {}
    teile = [f"{int(k)}:{1 if v else 0}" for k, v in sorted(ln.items(), key=lambda kv: str(kv[0]))
             if str(k).isdigit() and len(str(k)) <= 9][:200]
    anhang = "?leitungen=" + ",".join(teile)
    if z.get("notbetrieb") in (0, 1, True, False):
        anhang += f"&notbetrieb={int(bool(z['notbetrieb']))}"
    return anhang


def update_anhang(jetzt: float | None = None) -> str:
    """Rand-Proxy: laufende Version und Stand des automatischen Updates (zustand/update.json, schreibt rand_update.py)
    als version=<sha>&update=<stand>; fehlt die Datei oder ist sie alt (Dienst update läuft nicht): nichts"""
    try:
        z = json.loads((WG_DATA / "zustand" / "update.json").read_text(encoding="utf-8"))
        # während des Updates (Images holen) meldet der Dienst länger nichts
        if (time.time() if jetzt is None else jetzt) - float(z["zeit"]) > (3600 if z["stand"] == "laeuft" else 300):
            return ""
        version, stand = str(z.get("version") or ""), str(z["stand"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    if not re.fullmatch(r"[a-z_]{1,20}", stand):
        return ""
    return (f"version={version}&" if re.fullmatch(r"[0-9a-f]{40}", version) else "") + f"update={stand}"


def abrufen() -> int:
    """Ein Abruf; wirft bei jedem Fehler eine Ausnahme mit Text ohne Geheimnisse"""
    try:
        kopplung = json.loads((WG_DATA / "standort.json").read_text(encoding="utf-8"))
        url, token = kopplung["zentrale_url"].rstrip("/"), kopplung["token"]
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        raise RuntimeError("standort.json fehlt oder ist unvollständig") from None
    if not url.startswith("https://") and not durch_tunnel(url, kopplung) \
            and os.environ.get("STANDORT_HTTP_ERLAUBT") != "1":
        raise RuntimeError("Zentrale nur über HTTPS erreichbar (nur HTTPS erlaubt)")
    anhang = zustand_anhang()
    if u := update_anhang():
        anhang += ("&" if anhang else "?") + u
    anfrage = urllib.request.Request(url + "/client/v1/standort/daten" + anhang,
                                     headers={"Authorization": f"Bearer {token}"})
    try:
        with _oeffner().open(anfrage, timeout=ZEITLIMIT) as antwort:
            koerper = antwort.read(1024 * 1024)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            try:
                pause = int(e.headers.get("Retry-After", ""))
            except (TypeError, ValueError):
                pause = TAKT
            raise Gedrosselt(f"{url}: HTTP 429", max(1, min(pause, PAUSE_MAX))) from None
        raise RuntimeError(f"{url}: HTTP {e.code}") from None
    except (OSError, ValueError, http.client.HTTPException) as e:   # HTTPException: abgebrochene Antwort u. Ä.
        raise RuntimeError(f"{url}: {type(e).__name__} {getattr(e, 'reason', '')}".rstrip()) from None
    try:
        daten = json.loads(koerper)
    except ValueError:
        raise RuntimeError(f"{url}: Antwort ist kein JSON") from None
    if not isinstance(daten, dict) or daten.get("ok") is not True:
        raise RuntimeError(f"{url}: Antwort ohne ok")
    paar = False
    if "rand" in daten:
        _rand_pruefen(daten["rand"], kopplung)
        rand = daten.pop("rand")
        paar = any(isinstance(l, dict) and l.get("paar") is True for l in rand["leitungen"])
        rand_schreiben(rand, kopplung)
        fehlversuche_schreiben(rand.get("fehlversuche"))
        update_schreiben(daten.get("image_tag"), rand.get("update"))
        koerper = json.dumps(daten, ensure_ascii=False).encode()
    _schreiben(WG_DATA / "notruf.json", koerper, 0o600)
    _schreiben(WG_DATA / "abruf.ok", f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n".encode(), 0o644)
    return TAKT_PAAR if paar else TAKT


def main() -> int:
    letzter = None                     # Wechsel ins Protokoll, nicht jeden Fehlversuch
    while True:
        pause = TAKT
        try:
            pause = abrufen() or TAKT
            meldung = "Abruf ok"
        except Gedrosselt as e:
            meldung = f"Abruf fehlgeschlagen: {e}"
            pause = e.pause
        except RuntimeError as e:
            meldung = f"Abruf fehlgeschlagen: {e}"
        except Exception as e:         # nie den Abruf beenden; nur der Typ, der Text könnte Geheimnisse enthalten
            meldung = f"Abruf fehlgeschlagen: unerwarteter Fehler {type(e).__name__}"
        if meldung != letzter:
            print(f"standort_abruf: {meldung}", flush=True)
            letzter = meldung
        time.sleep(pause)


if __name__ == "__main__":
    sys.exit(main())
