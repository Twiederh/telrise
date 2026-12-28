"""Türöffner über Home Assistant (nur ANLAGE=asterisk): Wer gerade mit einer Türklingel spricht, gibt am Telefon die Tür frei.

Dokument `tuer`: tueren = [{id, nummer, name, entitaet, code, seite, bild_url, bild_user, bild_kennwort}], `nummer` = Anschluss der
Türklingel. Adresse und Token von Home Assistant stehen im Dokument des KI-Empfangs und gelten für beides.

Drei Wege, alle nur im laufenden Gespräch mit der Tür (`Gespraeche`, aus dem AMI-Strom: beide Kanäle in einer Bridge, der Kanal
der Person gehört zu einem Gerät der Anlage, nie zu einer Leitung oder einem Anrufer über eine Adresse):
- Seite am Display der Cisco 88xx mit Softkey „Tür öffnen“ und Standbild der Kamera. telrise schickt sie beim Annehmen
  (CGI/Execute), am Telefon steht sie auch unter „Dienste“. Eigene Softkeys mit Adresse kennen die Telefone nicht.
- Taste „Tür öffnen“ (Leitungsvorlage, cisco_tasten.py): ruft /ipphone/tuer/oeffnen auf.
- *5 während des Gesprächs an jedem Gerät ([applicationmap] in features.conf, Kontext tuer-code -> UserEvent TuerCode).
"""
from __future__ import annotations

import base64
import io
import ipaddress
import re
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from urllib.parse import urlparse

import requests
from flask import Response, abort, jsonify, request, send_file

import ki_einstellung
import servername
import sprachen
from sprachen import am_telefon as AT

BASE = Path(__file__).resolve().parent
DOK = "tuer"
CODE = "*5"                              # steht auch in asterisk/etc-anlage/features.conf
SEITEN = ("ohne_video", "alle", "nie")
MIT_VIDEO = ("8845", "8865")             # zeigen das Video der Türklingel selbst, die Seite würde es verdecken
BILD = (559, 265)                        # Fläche der 88xx für CiscoIPPhoneImageFile
BILD_ALLE = 2                            # Sekunden bis zum nächsten Standbild
MAX_BILD = 8_000_000
KANAL = "PJSIP/kamailio-"                # Geräte, nicht die Leitungen
PFAD = "/ipphone/tuer"
DIENST = {"lock": "unlock", "button": "press", "input_button": "press", "cover": "open_cover",
          **{d: "turn_on" for d in ("switch", "input_boolean", "script", "scene", "light")}}
VERLOREN = "TelriseVerbindungVerloren"


class TuerFehler(ValueError):
    pass


def dokument(db) -> list[dict]:
    d = db.get(DOK, {})
    return d.get("tueren", []) if isinstance(d, dict) else []


def mit_code(db) -> list[str]:
    """Anschlüsse der Türklingeln, bei denen *5 gilt (für den Wählplan)"""
    return [t["nummer"] for t in dokument(db) if t.get("code")]


# ---------- Home Assistant ----------

def _ha(url: str, token: str, methode: str, pfad: str, daten=None, timeout: float = 5):
    r = requests.request(methode, f"{url.rstrip('/')}{pfad}", json=daten, timeout=timeout, allow_redirects=False,
                         headers={"Authorization": f"Bearer {token}"})
    if r.status_code in (401, 403):
        raise TuerFehler("Home Assistant lehnt den Token ab.")
    if r.status_code != 200:
        raise TuerFehler(f"Home Assistant meldet Fehler {r.status_code}.")
    return r.json()


def schalten(ha: tuple[str, str] | None, entitaet: str) -> None:
    """Freigeben; kehrt zurück, wenn Home Assistant fertig ist. TuerFehler mit Text für das Display"""
    if not ha:
        raise TuerFehler("Home Assistant ist nicht eingerichtet.")
    domain = entitaet.split(".", 1)[0]
    try:
        _ha(*ha, "POST", f"/api/services/{domain}/{DIENST[domain]}", {"entity_id": entitaet}, 30)
    except requests.Timeout:
        raise TuerFehler("Home Assistant antwortet nicht. Ob die Tür frei ist, ist unklar.") from None
    except (requests.RequestException, ValueError) as e:
        if isinstance(e, TuerFehler):
            raise
        raise TuerFehler("Home Assistant ist nicht erreichbar.") from None


# ---------- Kamera ----------

def _privat(url: str) -> bool:
    try:
        return ipaddress.ip_address(urlparse(url).hostname or "").is_private
    except ValueError:
        return False


def bild_holen(url: str, user: str, kennwort: str) -> bytes:
    """Standbild der Kamera (Basic, sonst Digest). An einer privaten Adresse gilt auch ein selbst signiertes Zertifikat"""
    ende = time.monotonic() + 6
    for auth in ((requests.auth.HTTPBasicAuth, requests.auth.HTTPDigestAuth) if user else (None,)):
        with requests.get(url, auth=auth(user, kennwort) if auth else None, timeout=4, stream=True, allow_redirects=False,
                          verify=not _privat(url)) as r:
            if r.status_code == 401 and auth is requests.auth.HTTPBasicAuth and "digest" in r.headers.get("WWW-Authenticate", "").lower():
                continue
            if r.status_code == 401:
                raise TuerFehler("Die Kamera lehnt Benutzer oder Kennwort ab.")
            if r.status_code != 200:
                raise TuerFehler(f"Die Kamera antwortet mit {r.status_code}.")
            daten = b""
            for teil in r.iter_content(65536):
                daten += teil
                if len(daten) > MAX_BILD or time.monotonic() > ende:
                    raise TuerFehler("Das ist kein Standbild (zu groß oder zu langsam).")
            return daten
    raise TuerFehler("Die Kamera lehnt Benutzer oder Kennwort ab.")


def bild_png(daten: bytes) -> bytes:
    """Für das Display der 88xx: PNG, höchstens BILD"""
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(daten))
        im.draft("RGB", (BILD[0] * 2, BILD[1] * 2))
        im = im.convert("RGB")
    except Exception:  # noqa: BLE001
        raise TuerFehler("Die Kamera liefert kein lesbares Bild.") from None
    im.thumbnail(BILD)
    buf = io.BytesIO()
    im.save(buf, "PNG", compress_level=3)
    return buf.getvalue()


# ---------- Gespräche ----------

class Gespraeche:
    """Wer gerade mit welcher Türklingel verbunden ist"""

    def __init__(self, ami, tueren, geraet_nummer, neu=lambda tuer, uid, kanal: None, ende=lambda uid: None, code=lambda uid: None):
        self.ami, self.tueren, self.geraet_nummer = ami, tueren, geraet_nummer
        self.neu, self.ende, self.code = neu, ende, code       # laufen im eigenen Faden
        self.lock = threading.RLock()
        self.nummer: dict[str, str] = {}                 # Uniqueid -> Anschluss (UserEvent AnlageNr)
        self.bridge: dict[str, tuple[str, str]] = {}     # Uniqueid -> (Bridge, Kanal)
        self.gemeldet: set[str] = set()

    def _faden(self, f, *a) -> None:
        threading.Thread(target=f, args=a, daemon=True, name="tuer").start()

    def handle(self, event: dict) -> None:
        art, uid = event.get("Event"), event.get("Uniqueid", "")
        if art == VERLOREN:
            with self.lock:
                self.nummer.clear()
                self.bridge.clear()
                self.gemeldet.clear()
        elif not uid:
            return
        elif art == "UserEvent" and event.get("UserEvent") == "AnlageNr":
            with self.lock:
                self.nummer[uid] = str(event.get("Nummer") or "").strip()
        elif art == "UserEvent" and event.get("UserEvent") == "TuerCode":
            self._faden(self.code, uid)
        elif art in ("BridgeEnter", "CoreShowChannel"):
            b = event.get("BridgeUniqueid") or event.get("BridgeId")
            if not b:
                return
            with self.lock:
                self.bridge[uid] = (b, event.get("Channel", ""))
            if art == "BridgeEnter":
                self._pruefen(b)
        elif art in ("BridgeLeave", "Hangup"):
            with self.lock:
                b = self.bridge.pop(uid, ("", ""))[0]
                if art == "Hangup":
                    self.nummer.pop(uid, None)
                weg = {uid} & self.gemeldet
                nummern = {t["nummer"] for t in self.tueren()} if self.gemeldet else set()
                if self.gemeldet and not any(self.nummer.get(u) in nummern for u, (x, _) in self.bridge.items() if x == b):
                    weg |= {u for u, (x, _) in self.bridge.items() if x == b and u in self.gemeldet}
                self.gemeldet -= weg
            for u in weg:
                self._faden(self.ende, u)

    def _pruefen(self, b: str) -> None:
        tueren = {t["nummer"]: t for t in self.tueren()}
        with self.lock:
            drin = [(u, k) for u, (x, k) in self.bridge.items() if x == b and k.startswith(KANAL)]
            tuer = next((tueren[self.nummer[u]] for u, _ in drin if self.nummer.get(u) in tueren), None)
            neu = [(u, k) for u, k in drin if tuer and self.nummer.get(u) and self.nummer[u] not in tueren and u not in self.gemeldet]
            self.gemeldet |= {u for u, _ in neu}
        for u, k in neu:
            self._faden(self.neu, tuer, u, k)

    def _nr(self, uid: str, kanal: str) -> str:
        """Anschluss des Kanals. Unbekannt nach einem Neustart von telrise oder dem Übernehmen (Replaces, ohne Wählplan)"""
        if uid not in self.nummer:
            if self.ami.getvar(kanal, "ADRESSE") or self.ami.getvar(kanal, "JITSI"):
                return ""                                # Anrufer von draußen ohne Leitung
            nr = self.ami.getvar(kanal, "ANLAGE_NR") or self.geraet_nummer(self.ami.getvar(kanal, "PJSIP_HEADER(read,X-Telrise-Geraet)"))
            with self.lock:
                if nr and uid in self.bridge:
                    self.nummer[uid] = nr
            return nr or ""
        return self.nummer[uid]

    def laufend(self) -> list[tuple[dict, str, str]]:
        """[(Tür, Nummer der Person, Uniqueid ihres Kanals)]"""
        tueren = {t["nummer"]: t for t in self.tueren()}
        if not tueren:
            return []
        with self.lock:
            alle = [(u, b, k) for u, (b, k) in self.bridge.items() if k.startswith(KANAL)]
        nr = {u: self._nr(u, k) for u, _, k in alle}
        an = {b: tueren[nr[u]] for u, b, _ in alle if nr[u] in tueren}
        return [(an[b], nr[u], u) for u, b, _ in alle if b in an and nr[u] and nr[u] not in tueren]


# ---------- Türöffner ----------

class Tueroeffner:
    def __init__(self, app, an):
        self.app, self.an, self.db = app, an, an.db
        self.lock = threading.RLock()
        self.gespraeche: Gespraeche | None = None
        self.stand: dict[str, dict] = {}                 # Tür -> {"zustand": laeuft|frei|fehler, "text", "zeit"}
        self.letzte: deque = deque(maxlen=20)
        self.seiten: dict[str, str] = {}                 # Uniqueid -> Adresse des Telefons mit offener Seite
        self.bilder: dict[str, tuple[float, bytes]] = {}
        self.bildlock: dict[str, threading.Lock] = {}

    # Einstellung

    def tueren(self) -> list[dict]:
        return dokument(self.db)

    def ha(self) -> tuple[str, str] | None:
        return self.app.config["KI"].ha()

    def lesen(self) -> dict:
        roh = self.db.get(ki_einstellung.DOK, {})
        return {"tueren": [{**{k: v for k, v in t.items() if k != "bild_kennwort"}, "bild_kennwort": bool(t.get("bild_kennwort"))}
                           for t in self.tueren()],
                "ha_url": roh.get("ha_url", ""), "ha_token": bool(roh.get("ha_token")), "code": CODE, "letzte": list(self.letzte),
                "anschluesse": [{"nummer": a["nummer"], "name": a["name"]} for a in self.an.daten().anschluesse]}

    def schreiben(self, b: dict) -> None:
        alt = {t["id"]: t for t in self.tueren()}
        da = {a["nummer"] for a in self.an.daten().anschluesse}
        neu = []
        for t in b.get("tueren") or []:
            if not isinstance(t, dict):
                raise TuerFehler("Ungültige Anfrage.")
            name = " ".join(str(t.get("name") or "").split())
            nummer, entitaet = str(t.get("nummer") or ""), str(t.get("entitaet") or "").strip()
            url = str(t.get("bild_url") or "").strip()
            if not 1 <= len(name) <= 30:
                raise TuerFehler("Tür: Name mit 1 bis 30 Zeichen.")
            if nummer not in da:
                raise TuerFehler(f"{name}: Anschluss der Türklingel wählen.")
            if any(x["nummer"] == nummer for x in neu):
                raise TuerFehler(f"Der Anschluss {nummer} ist schon einer Tür zugeordnet.")
            if not ki_einstellung.RE_ENTITAET.fullmatch(entitaet) or entitaet.split(".")[0] not in DIENST:
                raise TuerFehler(f"{name}: Entität aus Home Assistant, zum Beispiel lock.haustuer oder switch.tuer.")
            u = urlparse(url)
            if url and (len(url) > 300 or u.scheme not in ("http", "https") or not u.hostname or u.username or u.password):
                raise TuerFehler(f"{name}: Adresse des Standbilds mit http:// oder https://, ohne Benutzer und Kennwort darin.")
            e = {"id": t["id"] if t.get("id") in alt else uuid.uuid4().hex[:8], "nummer": nummer, "name": name, "entitaet": entitaet,
                 "code": bool(t.get("code")), "seite": t.get("seite") if t.get("seite") in SEITEN else SEITEN[0],
                 "bild_url": url, "bild_user": str(t.get("bild_user") or "").strip()[:100]}
            pw, vorher = str(t.get("bild_kennwort_neu") or ""), alt.get(e["id"], {})
            if pw:
                e["bild_kennwort"] = base64.b64encode(self.an.geheim.zu(pw[:200])).decode()
            elif vorher.get("bild_kennwort") and url and urlparse(vorher["bild_url"]).hostname == u.hostname:
                e["bild_kennwort"] = vorher["bild_kennwort"]     # nie an einen anderen Host schicken
            neu.append(e)
        ha_url, token = str(b.get("ha_url") or "").strip(), str(b.get("ha_token") or "").strip()
        if ha_url and (len(ha_url) > 200 or urlparse(ha_url).scheme not in ("http", "https") or not urlparse(ha_url).hostname):
            raise TuerFehler("Home Assistant: Adresse mit http:// oder https://, zum Beispiel http://homeassistant.local:8123.")
        if len(token) > 500:
            raise TuerFehler("Token: höchstens 500 Zeichen.")
        with ki_einstellung.DOK_LOCK:
            k = self.db.get(ki_einstellung.DOK, {})
            vorher = dict(k)
            if ha_url and not token and k.get("ha_token") and not ki_einstellung.gleicher_server(k.get("ha_url", ""), ha_url):
                raise TuerFehler("Neue Adresse von Home Assistant: Bitte auch den Token neu eingeben.")
            if ha_url:
                k["ha_url"] = ha_url
            if token:
                k["ha_token"] = base64.b64encode(self.an.geheim.zu(token)).decode()
            if k != vorher:
                self.db.put(ki_einstellung.DOK, k)
        self.db.put(DOK, {"tueren": neu})
        self.bilder.clear()
        self.an.schreiben()                              # *5 steht im Wählplan

    # Öffnen

    def freigeben(self, tuer: dict, wer: str) -> None:
        """Anstoßen, das Ergebnis steht in self.stand; ein zweiter Druck währenddessen zählt nicht"""
        tid = tuer["id"]
        with self.lock:
            if self.stand.get(tid, {}).get("zustand") == "laeuft":
                return
            self.stand[tid] = {"zustand": "laeuft", "text": "", "zeit": time.time()}
        threading.Thread(target=self._schalten, args=(tuer, wer), daemon=True, name="tuer-oeffnen").start()

    def _schalten(self, tuer: dict, wer: str) -> None:
        zustand, text = "fehler", "Unerwarteter Fehler."
        try:
            schalten(self.ha(), tuer["entitaet"])
            zustand, text = "frei", ""
        except TuerFehler as e:
            text = str(e)
        finally:
            with self.lock:
                self.stand[tuer["id"]] = {"zustand": zustand, "text": text, "zeit": time.time()}
                self.letzte.appendleft({"zeit": int(time.time()), "tuer": tuer["name"], "wer": wer, "ok": zustand == "frei", "text": text})
            print(f"Türöffner: {tuer['name']} von {wer} " + ("freigegeben" if zustand == "frei" else f"nicht freigegeben ({text})"), flush=True)

    def warten(self, tid: str, sek: float) -> dict:
        ende = time.monotonic() + sek
        while self.stand.get(tid, {}).get("zustand") == "laeuft" and time.monotonic() < ende:
            time.sleep(0.1)
        return self.stand.get(tid, {})

    def per_code(self, uid: str) -> None:
        for tuer, nr, u in self.gespraeche.laufend():
            if u == uid and tuer.get("code"):
                self.freigeben(tuer, f"{nr} ({CODE})")

    def bild(self, tuer: dict) -> bytes:
        if not tuer.get("bild_url"):
            raise TuerFehler("Für diese Tür ist kein Standbild eingetragen.")
        with self.bildlock.setdefault(tuer["id"], threading.Lock()):       # mehrere Telefone: nur ein Abruf
            t, png = self.bilder.get(tuer["id"], (0.0, b""))
            if time.monotonic() - t > 1 or not png:
                pw = self.an.geheim.auf(base64.b64decode(tuer["bild_kennwort"])) if tuer.get("bild_kennwort") else ""
                try:
                    png = bild_png(bild_holen(tuer["bild_url"], tuer.get("bild_user", ""), pw or ""))
                except requests.RequestException:
                    raise TuerFehler("Die Kamera ist nicht erreichbar.") from None
                self.bilder[tuer["id"]] = (time.monotonic(), png)
            return png

    # Seite am Telefon

    def _ausfuehren(self, ip: str, url: str) -> bool:
        import vvm
        z = self.app.config["PHONEAPP_MOBILE"]["tischtelefone"]("0")
        try:
            r = requests.post(f"http://{ip}/CGI/Execute", data={"XML": vvm.xml_execute(url)}, auth=(z["user"], z["password"]),
                              timeout=5, allow_redirects=False)
            return r.status_code == 200 and "CiscoIPPhoneError" not in r.text and 'Status="0"' in r.text.replace("'", '"')
        except requests.RequestException:
            return False

    def _geraet(self, kanal: str) -> str:
        """Gerät der Person: Anrufer aus dem Wählplan, sonst das annehmende Gerät (meldet Kamailio kurz nach dem Abheben)"""
        ami, abos = self.gespraeche.ami, self.app.config.get("CISCO_DIALOG")
        geraet = ami.getvar(kanal, "GERAET")
        call_id = "" if geraet or abos is None else ami.getvar(kanal, "CHANNEL(pjsip,call-id)")
        for _ in range(20 if call_id else 0):
            if geraet := abos.angenommen_von.get(call_id, ("",))[0]:
                break
            time.sleep(0.1)
        return geraet or ""

    def seite_zeigen(self, tuer: dict, uid: str, kanal: str) -> None:
        if tuer.get("seite") == "nie":
            return
        nummer = self.gespraeche.nummer.get(uid, "")
        telefone = [t for t in self.app.config["PHONEAPP_MOBILE"]["tischtelefone"](nummer)["telefone"]
                    if t["adresse"] and t["modell"].startswith("88") and (tuer.get("seite") == "alle" or t["modell"] not in MIT_VIDEO)]
        if not telefone:
            return
        geraet = self._geraet(kanal).lower()
        t = next((t for t in telefone if t["name"].lower() == geraet), None)
        if t is None:
            return
        time.sleep(0.5)                                  # das Telefon baut erst seine Gesprächsanzeige auf
        ok = self._ausfuehren(t["adresse"], f"http://{servername.adresse(self.an.db, self.an.host_ip)}:6970{PFAD}/{tuer['id']}")
        print(f"Türöffner: Seite {'an' if ok else 'nicht an'} {t['name']} geschickt", flush=True)
        if ok:
            self.seiten[uid] = t["adresse"]
            if uid not in self.gespraeche.gemeldet:      # inzwischen aufgelegt
                self.seite_weg(uid)

    def seite_weg(self, uid: str) -> None:
        import vvm
        if ip := self.seiten.pop(uid, None):
            self._ausfuehren(ip, vvm.EXIT)


def register(app, an) -> Tueroeffner:
    import vvm
    o = Tueroeffner(app, an)
    app.config["TUER"] = o

    @app.errorhandler(TuerFehler)
    def tuer_fehler(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/tuer.js")
    def tuer_js():
        return send_file(BASE / "static" / "tuer.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/tuer")
    def tuer_lesen():
        return jsonify(ok=True, **o.lesen())

    @app.put("/api/tuer")
    def tuer_schreiben():
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            raise TuerFehler("Ungültige Anfrage.")
        o.schreiben(b)
        return jsonify(ok=True, **o.lesen())

    @app.get("/api/tuer/entitaeten")
    def tuer_entitaeten():
        ha = o.ha()
        if not ha:
            raise TuerFehler("Erst Adresse und Token von Home Assistant speichern.")
        try:
            liste = _ha(*ha, "GET", "/api/states")
        except TuerFehler:
            raise
        except (requests.RequestException, ValueError):
            raise TuerFehler("Home Assistant ist nicht erreichbar.") from None
        return jsonify(ok=True, entitaeten=sorted(
            ({"id": s["entity_id"], "name": str((s.get("attributes") or {}).get("friendly_name") or "")} for s in liste
             if s["entity_id"].split(".")[0] in DIENST), key=lambda x: (not x["id"].startswith("lock."), x["id"])))

    @app.get("/api/tuer/<tid>/bild")
    def tuer_bild_test(tid):
        t = next((t for t in o.tueren() if t["id"] == tid), None) or abort(404)
        return Response(o.bild(t), mimetype="image/png", headers={"Cache-Control": "no-store"})

    # ---------- am Telefon ----------

    def meine() -> list[tuple[dict, str]]:
        """Türen, mit denen eine Nummer dieses Telefons gerade spricht"""
        nummern = app.config["TELEFON_NUMMERN"](request.remote_addr or "") if o.gespraeche else []
        return [(t, nr) for t, nr, _ in o.gespraeche.laufend() if nr in nummern] if nummern else []

    def eine(tid: str = ""):
        if request.environ.get("cme.phone") != "1":
            abort(404)
        return next(((t, nr) for t, nr in meine() if not tid or t["id"] == tid), None)

    def adresse(pfad: str = "") -> str:
        return request.host_url.rstrip("/") + PFAD + pfad

    def kein():
        return vvm.xml_resp(vvm.xml_text(AT("Tür öffnen"), "", AT("Kein laufendes Gespräch mit der Türklingel."), [(AT("Schließen"), vvm.EXIT)]))

    def tasten(t: dict) -> list[tuple[str, str]]:
        return [(AT("Tür öffnen"), adresse(f"/{t['id']}/oeffnen")), (AT("Schließen"), vvm.EXIT)]

    def ergebnis(t: dict, stand: dict):
        u = adresse(f"/{t['id']}")
        zurueck = f"4; url={u}" if t.get("bild_url") else None
        if stand.get("zustand") == "laeuft":
            return vvm.xml_resp(vvm.xml_text(t["name"], "", AT("Die Tür wird freigegeben …"), [(AT("Schließen"), vvm.EXIT)]), f"1; url={u}/stand")
        if stand.get("zustand") == "frei":
            return vvm.xml_resp(vvm.xml_text(t["name"], "", AT("Die Tür ist freigegeben und lässt sich jetzt öffnen."), tasten(t)), zurueck)
        return vvm.xml_resp(vvm.xml_text(t["name"], AT("Nicht freigegeben"), sprachen.satz(sprachen.telefonsprache(), stand.get("text") or "Noch nicht freigegeben."), tasten(t)))

    def oeffnen(x):
        if x is None:
            return kein()
        o.freigeben(x[0], f"{x[1]} (Telefon)")
        return ergebnis(x[0], o.warten(x[0]["id"], 3))

    @app.get(f"{PFAD}/oeffnen")
    def tuer_taste():                    # Taste am Telefon (Leitungsvorlage), Eintrag unter „Dienste“
        return oeffnen(eine())

    @app.get(f"{PFAD}/<tid>")
    def tuer_seite(tid):
        x = eine(tid)
        if x is None:
            return kein()
        t = x[0]
        if not t.get("bild_url"):
            return vvm.xml_resp(vvm.xml_text(t["name"], "", AT("Der Besucher kann die Tür nach der Freigabe selbst öffnen."), tasten(t)))
        # Zeit in der Adresse: das Telefon soll kein altes Bild aus seinem Speicher zeigen
        return vvm.xml_resp(f"<CiscoIPPhoneImageFile><Title>{vvm.escape(t['name'])}</Title><Prompt></Prompt><LocationX>-1</LocationX>"
                            f"<LocationY>-1</LocationY><URL>{vvm.escape(adresse(f'/{tid}/bild/{int(time.time() * 10)}.png'))}</URL>"
                            f"{vvm._keys(tasten(t))}</CiscoIPPhoneImageFile>", f"{BILD_ALLE}; url={adresse(f'/{tid}')}")

    @app.get(f"{PFAD}/<tid>/bild/<_zeit>")
    def tuer_bild(tid, _zeit):
        x = eine(tid) or abort(404)
        try:
            png = o.bild(x[0])
        except TuerFehler as e:          # Bild fehlt: leere Fläche, der Softkey bleibt
            print(f"Türöffner: {x[0]['name']}: {e}", flush=True)
            from PIL import Image
            buf = io.BytesIO()
            Image.new("RGB", BILD, (40, 40, 40)).save(buf, "PNG")
            png = buf.getvalue()
        return Response(png, mimetype="image/png", headers={"Cache-Control": "no-cache"})

    @app.get(f"{PFAD}/<tid>/oeffnen")
    def tuer_oeffnen(tid):
        return oeffnen(eine(tid))

    @app.get(f"{PFAD}/<tid>/stand")
    def tuer_stand(tid):
        x = eine(tid)
        return ergebnis(x[0], o.warten(tid, 3)) if x else kein()

    def menue(_ip: str):
        x = next(iter(meine()), None)
        return (AT("Tür öffnen: {0}", x[0]["name"]), adresse("/oeffnen"), True) if x else None

    app.config.setdefault("PHONE_MENU", []).insert(0, menue)
    return o


def mithoeren(o: Tueroeffner, ami) -> Gespraeche:
    """An den gemeinsamen AMI-Strom hängen (anlage_asterisk.Mithoerer)"""
    def nummer(geraet: str) -> str:
        klein = (geraet or "").lower()
        return next((str(g.get("number") or "") for n, g in o.app.config["PHONEAPP_MOBILE"]["mobiles"]().items() if n.lower() == klein), "") \
            if klein else ""

    o.gespraeche = Gespraeche(ami, o.tueren, nummer, neu=o.seite_zeigen, ende=o.seite_weg, code=o.per_code)
    return o.gespraeche
