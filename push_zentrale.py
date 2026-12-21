"""
push_zentrale.py - Zentraler Push-Dienst (Installation B4, nur ohne CME)

Installationen ohne eigenen APNs-Schlüssel wecken iPhones über den zentralen Push-Dienst (PUSH_ZENTRALE_URL). telrise
verwaltet den Schlüssel der Installation (DB-Dokument push-zentrale {"schluessel", "name", "meldung_an"}) und legt ihn
für den örtlichen Relay in <PHONEAPP_DATA_DIR>/zentrale/zentrale.json ab (0600, atomar). Die Wache prüft den Dienst
alle PRUEF_TAKT s (GET /health, dann GET /v1/ich mit dem Schlüssel: merkt so auch einen gesperrten Schlüssel), meldet
einen Ausfall ab AUSFALL_MELDEN s einmal per Mail und lässt die Zentrale alle
PORT_TAKT s die Ports von außen prüfen (POST /v1/erreichbar). Der Schlüssel geht nie in Antworten, Protokoll oder Mail.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from flask import jsonify, request

import acme
import jitsi
from db import open_db

log = logging.getLogger("telrise.push-zentrale")

RE_SCHLUESSEL = re.compile(r"^cpz1\.[0-9a-f]{8}\.[A-Za-z0-9_-]{43}$")
DOKUMENT = "push-zentrale"
PRUEF_TAKT = 300            # s zwischen zwei Prüfungen von /health
PORT_TAKT = 3600            # s zwischen zwei Prüfungen der Ports von außen
AUSFALL_MELDEN = 600        # s Ausfall, bis eine Mail hinausgeht
ZEITLIMIT = 5               # s je Anfrage an die Zentrale
BETREFF = "Telefonanlage: zentraler Push-Dienst nicht erreichbar"
BETREFF_SCHLUESSEL = "Telefonanlage: Schlüssel für den zentralen Push-Dienst ungültig"
SCHLUESSEL_UNGUELTIG = "Schlüssel ungültig oder gesperrt"     # Fehlertext der Wache (setupstatus.py, phoneapp.js)


class PushZentraleFehler(ValueError):
    pass


def url() -> str:
    return os.environ.get("PUSH_ZENTRALE_URL", "").strip().rstrip("/")


class _KeineWeiterleitung(urllib.request.HTTPRedirectHandler):
    """3xx nie folgen: der Bearer-Header geht an kein anderes Ziel, die Antwort zählt als Fehler (HTTPError)"""

    def redirect_request(self, *a, **k):
        return None


_OEFFNER = urllib.request.build_opener(_KeineWeiterleitung)


def _abruf(methode: str, adresse: str, schluessel: str = "", zeitlimit: float = ZEITLIMIT) -> tuple[int, dict | None]:
    """Eine Anfrage an die Zentrale: (Status, JSON oder None). Netzfehler: OSError."""
    req = urllib.request.Request(adresse, method=methode, data=b"" if methode == "POST" else None)
    if schluessel:
        req.add_header("Authorization", f"Bearer {schluessel}")
    try:
        with _OEFFNER.open(req, timeout=zeitlimit) as r:
            status, roh = r.status, r.read(65536)
    except urllib.error.HTTPError as e:
        status, roh = e.code, e.read(65536)
    try:
        j = json.loads(roh or b"null")
    except ValueError:
        j = None
    return status, j if isinstance(j, dict) else None


def _netzfehler(e: OSError) -> str:
    grund = getattr(e, "reason", None) or e
    return str(grund) or type(e).__name__


def ich(adresse: str, schluessel: str, zeitlimit: float = ZEITLIMIT) -> str:
    """Name der Installation zum Schlüssel (GET /v1/ich)"""
    try:
        status, j = _abruf("GET", adresse.rstrip("/") + "/v1/ich", schluessel, zeitlimit)
    except OSError as e:
        raise PushZentraleFehler(f"Zentraler Push-Dienst nicht erreichbar: {_netzfehler(e)}") from None
    if status == 401:
        raise PushZentraleFehler("Der Schlüssel ist ungültig oder gesperrt.")
    if status != 200 or not j or not isinstance(j.get("name"), str):
        raise PushZentraleFehler(f"Zentraler Push-Dienst nicht erreichbar: HTTP {status}")
    return j["name"]


def _dokument(db) -> dict:
    d = db.get(DOKUMENT, {})
    return d if isinstance(d, dict) else {}


def gesetzt(db) -> bool:
    return bool(RE_SCHLUESSEL.fullmatch(str(_dokument(db).get("schluessel", ""))))


def schluessel(db) -> str | None:
    """Gespeicherter Schlüssel für den zentralen Push-Dienst, nur wenn gültig (sonst None); nie ins Protokoll"""
    return _dokument(db)["schluessel"] if gesetzt(db) else None


def empfaenger(db) -> str:
    """Empfänger der Mails zu Ausfällen: „Meldung an“ der Push-Karte, sonst die E-Mail aus telrise-acme (leer: niemand)"""
    acme = db.get("telrise-acme", {})
    return (str(_dokument(db).get("meldung_an", "")).strip()
            or str(acme.get("email", "") if isinstance(acme, dict) else "").strip())


def _datei(data: Path) -> Path:
    return Path(data) / "zentrale" / "zentrale.json"


def datei_schreiben(data: Path, schluessel: str) -> None:
    ziel = _datei(data)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(ziel.parent, 0o700)
    tmp = ziel.with_name("." + ziel.name + ".neu")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"schluessel": schluessel}, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, ziel)


def datei_loeschen(data: Path) -> None:
    try:
        _datei(data).unlink()
    except FileNotFoundError:
        pass


def datei_abgleichen(db, data: Path) -> None:
    """Beim Start: Datei für den Relay aus dem Dokument (z. B. nach geleertem Volume)"""
    if gesetzt(db):
        try:
            datei_schreiben(data, _dokument(db)["schluessel"])
        except OSError as e:
            log.warning("Schlüsseldatei für den Relay nicht geschrieben: %s", e)


class Wache:
    """Überwacht den zentralen Push-Dienst und prüft über ihn die Ports von außen"""

    def __init__(self, db, adresse: str, senden=jitsi.send_mail, abruf=_abruf):
        self.db, self.url, self.senden, self.abruf = db, adresse.rstrip("/"), senden, abruf
        self._lock = threading.Lock()
        self._z = {"ok": None, "seit": None, "fehler": "", "gemeldet": False, "erreichbar": None}

    def zustand(self) -> dict:
        with self._lock:
            z = dict(self._z)
            if z["erreichbar"] is not None:
                z["erreichbar"] = dict(z["erreichbar"])
            return z

    def _gesund(self) -> str:
        """Leer, wenn der Dienst gesund ist, sonst der Fehler"""
        try:
            status, j = self.abruf("GET", self.url + "/health", "", ZEITLIMIT)
        except OSError as e:
            return f"nicht erreichbar ({_netzfehler(e)})"
        if status != 200:
            return f"HTTP {status}"
        if not j or j.get("ok") is not True:
            return "meldet sich nicht bereit"
        if j.get("apns") is not True:
            return "kein Zugang zu APNs"
        # /health kennt den Schlüssel nicht: ein gesperrter fiele sonst erst beim nächsten Push auf (502)
        try:
            status, _ = self.abruf("GET", self.url + "/v1/ich", _dokument(self.db).get("schluessel", ""), ZEITLIMIT)
        except OSError as e:
            return f"nicht erreichbar ({_netzfehler(e)})"
        if status in (401, 403):
            return SCHLUESSEL_UNGUELTIG
        if status != 200:
            return f"HTTP {status} beim Prüfen des Schlüssels"
        return ""

    def pruefen(self, jetzt: float) -> None:
        if not self.url or not gesetzt(self.db):    # kein Schlüssel (mehr): nichts bekannt, auch keine Ports
            with self._lock:
                self._z.update(ok=None, seit=None, fehler="", gemeldet=False, erreichbar=None)
            return
        fehler = self._gesund()
        with self._lock:
            if not fehler:
                if self._z["ok"] is not True:
                    self._z.update(ok=True, seit=jetzt)
                self._z.update(fehler="", gemeldet=False)
                return
            if self._z["ok"] is not False:
                log.warning("Zentraler Push-Dienst: %s", fehler)
                self._z.update(ok=False, seit=jetzt, gemeldet=False)
            self._z["fehler"] = fehler
            faellig = not self._z["gemeldet"] and jetzt - self._z["seit"] >= AUSFALL_MELDEN
            seit = self._z["seit"]
        if faellig and self._melden(seit, fehler):
            with self._lock:
                if self._z["ok"] is False:
                    self._z["gemeldet"] = True

    def _melden(self, seit: float, fehler: str) -> bool:
        """Eine Mail je Ausfall; ohne SMTP oder Empfänger still nichts. Wahr, wenn sie hinausging."""
        if not os.environ.get("VM_SMTP_HOST", "").strip() or not os.environ.get("VM_SMTP_USER", "").strip():
            return False
        an = empfaenger(self.db)
        if not an:
            return False
        zeit = time.strftime('%d.%m.%Y %H:%M', time.localtime(seit))
        if fehler == SCHLUESSEL_UNGUELTIG:
            betreff = BETREFF_SCHLUESSEL
            text = (f"Der zentrale Push-Dienst ({self.url}) lehnt seit {zeit} den Schlüssel dieser Anlage ab "
                    "(ungültig oder gesperrt). Bitte im Tab Einstellungen einen neuen Schlüssel eintragen.\n\n")
        else:
            betreff = BETREFF
            text = f"Der zentrale Push-Dienst ({self.url}) ist seit {zeit} nicht erreichbar.\nFehler: {fehler}\n\n"
        text += ("Folge: iPhones werden für Anrufe nicht mehr geweckt. Sie klingeln nur bei laufender App oder "
                 "im WLAN mit Local Push.\n")
        try:
            self.senden([an], betreff, text)
        except Exception as e:      # SMTP weg: beim nächsten Takt noch einmal
            log.warning("Mail zum Ausfall des Push-Dienstes nicht gesendet: %s", e)
            return False
        log.info("Ausfall des zentralen Push-Dienstes per Mail gemeldet")
        return True

    def ports_pruefen(self, jetzt: float) -> None:
        if not self.url or not gesetzt(self.db):
            return
        try:
            status, j = self.abruf("POST", self.url + "/v1/erreichbar", _dokument(self.db)["schluessel"], ZEITLIMIT)
        except OSError as e:
            log.info("Ports von außen nicht geprüft: %s", _netzfehler(e))
            return
        if status != 200 or not j or not isinstance(j.get("ports"), dict):
            log.info("Ports von außen nicht geprüft: HTTP %s", status)      # 429: alter Stand bleibt
            return
        ports = {str(k): v is True for k, v in j["ports"].items()}
        with self._lock:
            self._z["erreichbar"] = {"ip": str(j.get("ip", "")), "ports": ports, "zeit": jetzt}

    def starten(self) -> None:
        threading.Thread(target=self._schleife, name="push-zentrale", daemon=True).start()

    def _schleife(self) -> None:
        naechste_pruefung = naechste_ports = 0.0
        while True:
            try:
                jetzt = time.time()
                if not self.url or not gesetzt(self.db):
                    naechste_pruefung = naechste_ports = 0.0   # sobald ein Schlüssel da ist, gleich prüfen
                else:
                    if jetzt >= naechste_pruefung:
                        self.pruefen(jetzt)
                        naechste_pruefung = jetzt + PRUEF_TAKT
                    if jetzt >= naechste_ports:
                        self.ports_pruefen(jetzt)
                        naechste_ports = jetzt + PORT_TAKT
            except Exception:
                log.exception("Überwachung des zentralen Push-Dienstes")
            time.sleep(30)


def register(app, cfgdir: Path, data: Path) -> Wache:
    """Routen /api/push-zentrale (nur ohne CME, aus anlage_asterisk.register)"""
    db = open_db(cfgdir)
    wache = Wache(db, url())
    app.config["PUSH_ZENTRALE"] = wache
    datei_abgleichen(db, data)

    def antwort():
        d = _dokument(db)
        return jsonify(ok=True, url=url(), gesetzt=gesetzt(db), name=str(d.get("name", "")),
                       meldung_an=str(d.get("meldung_an", "")), zustand=wache.zustand())

    def fehler(text: str):
        return jsonify(ok=False, error=text), 400

    @app.get("/api/push-zentrale")
    def push_zentrale_get():
        return antwort()

    @app.put("/api/push-zentrale")
    def push_zentrale_put():
        adresse = url()
        if not adresse:
            return fehler("Kein zentraler Push-Dienst eingetragen (PUSH_ZENTRALE_URL).")
        e = request.get_json(silent=True)
        if not isinstance(e, dict):
            return fehler("Ungültige Anfrage.")
        neu = dict(_dokument(db))
        if "meldung_an" in e:
            an = e["meldung_an"].strip() if isinstance(e["meldung_an"], str) else None
            if an is None or (an and not acme.RE_EMAIL.match(an)):
                return fehler("Ungültige E-Mail-Adresse.")
            neu["meldung_an"] = an
        schluessel = None
        if "schluessel" in e:
            schluessel = e["schluessel"].strip() if isinstance(e["schluessel"], str) else ""
            if not RE_SCHLUESSEL.fullmatch(schluessel):
                return fehler("Ungültiger Schlüssel.")
            try:
                neu["name"] = ich(adresse, schluessel)
            except PushZentraleFehler as x:
                return fehler(str(x))
            neu["schluessel"] = schluessel
        neu.setdefault("meldung_an", "")
        neu.setdefault("name", "")
        if schluessel:      # erst die Datei für den Relay, dann das Dokument: nie ein gespeicherter Schlüssel ohne Datei
            try:
                datei_schreiben(data, schluessel)
            except OSError as x:
                log.warning("Schlüsseldatei für den Relay nicht geschrieben: %s", x.strerror or type(x).__name__)
                return jsonify(ok=False, error="Schlüsseldatei für den Relay nicht geschrieben "
                                               f"({x.strerror or x}). Nichts gespeichert."), 500
        db.put(DOKUMENT, neu)
        if schluessel:
            wache.url = adresse
            wache.pruefen(time.time())
            log.info("Schlüssel für den zentralen Push-Dienst gesetzt (%s)", neu["name"])
        return antwort()

    @app.delete("/api/push-zentrale")
    def push_zentrale_delete():
        db.connect().execute("DELETE FROM dokument WHERE name = ?", (DOKUMENT,))
        datei_loeschen(data)
        wache.pruefen(time.time())
        return antwort()

    return wache
