"""Testanlage über die Schnittstelle von telrise einrichten, wie es die Oberfläche macht. Mehrfach aufrufbar."""
import json
import os
import secrets
import time
from pathlib import Path
import urllib.error
import urllib.request

HOST_IP = os.environ["HOST_IP"]
WEB = os.environ.get("WEB", f"http://{HOST_IP}:8080")
ANSCHLUESSE = {"21": "Thomas", "22": "Küche", "23": "Büro"}
GRUPPEN = {"30": ["21", "22"]}
GERAETE = {"LABa": "21", "LABb": "21", "LABc": "22", "LABd": "23"}
TELEFONE = {"LABgig": "21"}
# Adressen <name>@anlage.test (Tab Benutzer, Abläufe D). notruf zeigt absichtlich auf 110: Ein Anruf von draußen
# darf trotzdem nie den Notruf erreichen (Ablauf D7).
ADRESSEN = {"anna@anlage.test": "21", "notruf@anlage.test": "110"}
# Zweiter Standort mit Proxy (Abläufe P): Kopplung wie später die Oberfläche (T2). los.sh gibt den öffentlichen
# Schlüssel des Proxys als STANDORT_PUB, standort.json landet im Volume, das standort-wg unter /data/wg sieht.
STANDORT_NAME = "Außenstelle"
STANDORT_WG = Path("/standort-wg")
STANDORT_ID = 0
# Am zweiten Standort (hinter dem Proxy): Anschluss 41 mit zwei Telefonen, ein Telefon der 21 (Abläufe P)
STANDORT_ANSCHLUESSE = {"41": "Außenstelle"}
STANDORT_TELEFONE = {"LABs1": "41", "LABs2": "41", "LABs3": "21"}
# Rand-Proxy (Abläufe RP): los.sh gibt seinen öffentlichen Schlüssel als RAND_PUB, standort.json landet im Volume
# rand-wg (/rand-wg). Die Zentrale verbindet sich zu RAND_ADRESSE:51820 (Netzwerkraum rand-netz im Netz anlage).
RAND_NAME = "Rand"
RAND_WG = Path("/rand-wg")
RAND_ID = 0
# App draußen am Rand (Abläufe RP): eine App der 21, meldet sich über TLS am Rand an
RAND_GERAETE = {"LABr": "21", "LABr2": "22"}
# Fritz!Box-Leitung am zweiten Standort (Attrappe fritz/, Konto fritz1): Rufnummer und Ziel von draußen
FRITZ_LEITUNG, FRITZ_NR = "Fritz Außenstelle", "+496181900"


def ruf(methode: str, pfad: str, daten=None, schluessel: str = "") -> dict:
    r = urllib.request.Request(WEB + pfad, method=methode, data=None if daten is None else json.dumps(daten).encode(),
                               headers={"Content-Type": "application/json", "Authorization": f"Bearer {schluessel}"})
    try:
        with urllib.request.urlopen(r, timeout=35) as a:
            return json.loads(a.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{methode} {pfad}: {e.code} {e.read().decode()[:300]}") from None


def einrichten() -> tuple[str, dict[str, tuple[str, str]]]:
    """(App-Schlüssel, {Gerät: (Nummer, Kennwort)})"""
    for _ in range(60):
        try:
            urllib.request.urlopen(WEB + "/healthz", timeout=2).read()
            break
        except OSError:
            time.sleep(1)
    da = ruf("GET", "/api/anlage")
    for nr, name in ANSCHLUESSE.items():
        if nr not in {a["nummer"] for a in da["anschluesse"]}:
            ruf("PUT", f"/api/anlage/anschluss/{nr}", {"neu": True, "name": name, "standort": 1})
    for nr, wer in GRUPPEN.items():
        if nr not in {g["nummer"] for g in da["gruppen"]}:
            ruf("PUT", f"/api/anlage/gruppe/{nr}", {"neu": True, "name": "Alle", "mitglieder": wer, "sekunden": 20})
    haben = {g["name"] for g in ruf("GET", "/api/phoneapp/mobiles")["devices"]}
    for art, liste in (("app", GERAETE), ("telefon", TELEFONE)):
        for name, nr in liste.items():
            if name not in haben:
                ruf("POST", "/api/phoneapp/mobiles", {"name": name, "dn": nr, "art": art})
    benutzer = {u["key"]: u["numbers"] for u in ruf("GET", "/api/users")["users"]}
    for adresse, nr in ADRESSEN.items():
        if benutzer.get(adresse) != [nr]:
            ruf("PUT", f"/api/users/{adresse}", {"numbers": [nr]})
    for _ in range(60):                       # Asterisk braucht beim ersten Start etwas
        if not ruf("GET", "/api/anlage")["meldung"]:
            break
        time.sleep(1)
    else:
        raise RuntimeError(ruf("GET", "/api/anlage")["meldung"])
    telefone = dict(TELEFONE)
    if os.environ.get("STANDORT_PUB"):
        global STANDORT_ID
        STANDORT_ID = standort_koppeln()
        da = ruf("GET", "/api/anlage")
        for nr, name in STANDORT_ANSCHLUESSE.items():
            if nr not in {a["nummer"] for a in da["anschluesse"]}:
                ruf("PUT", f"/api/anlage/anschluss/{nr}", {"neu": True, "name": name, "standort": STANDORT_ID})
        for name, nr in STANDORT_TELEFONE.items():
            if name not in haben:
                ruf("POST", "/api/phoneapp/mobiles", {"name": name, "dn": nr, "art": "telefon"})
        telefone.update(STANDORT_TELEFONE)
    geraete = dict(GERAETE)
    if os.environ.get("RAND_PUB"):
        global RAND_ID
        RAND_ID = rand_koppeln()
        # Push im Notbetrieb des Rands über die Attrappe des zentralen Push-Dienstes (Schlüssel nur in der Testanlage)
        if not ruf("GET", "/api/push-zentrale").get("gesetzt"):
            ruf("PUT", "/api/push-zentrale", {"schluessel": "cpz1." + secrets.token_hex(4) + "." + secrets.token_urlsafe(32)[:43]})
        for name, nr in RAND_GERAETE.items():
            if name not in haben:
                ruf("POST", "/api/phoneapp/mobiles", {"name": name, "dn": nr, "art": "app"})
        geraete.update(RAND_GERAETE)
    key = ruf("POST", "/api/phoneapp/geheimnisse", {})["token"]
    kennwort = {}
    for name, nr in geraete.items():
        i = ruf("GET", f"/client/v1/info?ext={nr}&device={name}", schluessel=key)
        kennwort[name] = (nr, i["mobile_auth"]["password"])
    for name, nr in telefone.items():
        if name in haben:                     # das Kennwort eines Telefons gibt es nur einmal zu sehen
            ruf("POST", f"/api/phoneapp/mobiles/{name}/password", {})
        kennwort[name] = (nr, ruf("GET", f"/api/phoneapp/mobiles/{name}/zugang")["password"])
    return key, kennwort


def standort_koppeln() -> int:
    """Standort „Außenstelle“ anlegen und mit dem Proxy koppeln; standort.json für standort-wg. Gibt die ID zurück."""
    da = ruf("GET", "/api/anlage")
    sid = next((x["id"] for x in da["standorte"] if x["name"] == STANDORT_NAME), None)
    if sid is None:
        sid = ruf("PUT", "/api/anlage/standort/neu", {"name": STANDORT_NAME, "vorwahl": "6181", "notruf_leitung": None})["id"]
    for _ in range(60):                       # der Dienst wg der Zentrale legt seinen Schlüssel beim Start ab
        try:
            k = ruf("POST", f"/api/anlage/standort/{sid}/proxy", {"wg_pub": os.environ["STANDORT_PUB"]})
            break
        except RuntimeError as e:
            if ": 503 " not in str(e):
                raise
            time.sleep(1)
    else:
        raise RuntimeError("Tunnel der Zentrale nicht bereit (zentrale.pub fehlt)")
    kopplung = {"zentrale_url": WEB, "token": k["token"], "wg_ip": k["wg_ip"], "zentrale_pub": k["zentrale_pub"],
                "zentrale_wg_ip": k["zentrale_wg_ip"], "endpunkt": f"{HOST_IP}:51820", "sip_domain": k["sip_domain"]}
    tmp = STANDORT_WG / ".standort.json.tmp"
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump(kopplung, f)
    tmp.replace(STANDORT_WG / "standort.json")
    return sid


def rand_koppeln() -> int:
    """Standort „Rand“ (Art rand, Adresse des Proxys RAND_ADRESSE) anlegen und koppeln wie „Zentrale verbindet“:
    standort.json für rand-wg mit dem Abruf durch den Tunnel (http://<zentrale_wg_ip>:8091). Gibt die ID zurück."""
    da = ruf("GET", "/api/anlage")
    sid = next((x["id"] for x in da["standorte"] if x["name"] == RAND_NAME), None)
    if sid is None:
        sid = ruf("PUT", "/api/anlage/standort/neu", {"name": RAND_NAME, "vorwahl": "6182", "notruf_leitung": None,
                                                      "art": "rand", "proxy_adresse": os.environ["RAND_ADRESSE"]})["id"]
    for _ in range(60):
        try:
            k = ruf("POST", f"/api/anlage/standort/{sid}/proxy", {"wg_pub": os.environ["RAND_PUB"]})
            break
        except RuntimeError as e:
            if ": 503 " not in str(e):
                raise
            time.sleep(1)
    else:
        raise RuntimeError("Tunnel der Zentrale nicht bereit (zentrale.pub fehlt)")
    kopplung = {"zentrale_url": f"http://{k['zentrale_wg_ip']}:8091", "token": k["token"], "wg_ip": k["wg_ip"],
                "zentrale_pub": k["zentrale_pub"], "zentrale_wg_ip": k["zentrale_wg_ip"], "endpunkt": "",
                "sip_domain": k["sip_domain"]}
    tmp = RAND_WG / ".standort.json.tmp"
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump(kopplung, f)
    tmp.replace(RAND_WG / "standort.json")
    # Kamailio der Zentrale startet mit WITH_RAND neu (binnen 20 s): los.sh wartet auf die Meldung im Protokoll
    (RAND_WG / "gekoppelt").unlink(missing_ok=True)
    print("RANDWARTEN", flush=True)
    for _ in range(120):
        if (RAND_WG / "gekoppelt").exists():
            break
        time.sleep(1)
    else:
        raise RuntimeError("Kamailio der Zentrale meldet den Rand-Proxy nicht")
    return sid


def fritz_leitung(sid: int) -> int:
    """Fritz!Box-Leitung am Standort sid anlegen (mehrfach aufrufbar), Rufnummer FRITZ_NR -> 41, 41 wählt über sie
    hinaus. Nicht in einrichten(): die Abläufe A rechnen mit den Leitungen 1 und 2 (leitungen_anlegen), deshalb erst
    danach. Gibt die ID zurück."""
    def lid():
        return next((x["id"] for x in ruf("GET", "/api/anlage")["leitungen"] if x["name"] == FRITZ_LEITUNG), None)
    if lid() is None:
        ruf("PUT", "/api/anlage/leitung/neu", {"name": FRITZ_LEITUNG, "art": "fritzbox", "standort": sid,
                                               "host": os.environ["FRITZ"], "benutzer": "fritz1",
                                               "kennwort": os.environ["AMT_KENNWORT"]})
    nr = lid()
    if FRITZ_NR not in {x["e164"] for x in ruf("GET", "/api/anlage")["rufnummern"]}:
        ruf("PUT", f"/api/anlage/rufnummer/{FRITZ_NR}", {"neu": True, "leitung": nr, "ziel": "41"})
    ruf("PUT", "/api/anlage/anschluss/41", {"name": STANDORT_ANSCHLUESSE["41"], "standort": sid, "abgehend": FRITZ_NR})
    return nr
