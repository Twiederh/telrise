"""
einrichtung.py - Einrichtungsassistent im Betrieb ohne CME (/einrichtung)

Der Stand liegt im DB-Dokument einrichtung: Zustand je Schritt, abgeschlossen, Anbindung (leitung/intern, liest auch
setupstatus.register_anlage) und der laufende Testanruf. Der Testanruf gilt, wenn das gewählte Gerät *43 wählt: Der
Kontext [echotest] meldet UserEvent Echotest, telrise hört über den gemeinsamen AMI-Strom mit (anlage_asterisk.Mithoerer).
Im Installationsstack (AGENT_URL gesetzt) leitet / auf den Assistenten um, bis er abgeschlossen ist.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from flask import jsonify, redirect, request, send_from_directory

import waehlplan

BASE = Path(__file__).resolve().parent
SCHRITTE: tuple[tuple[str, str], ...] = (
    ("name", "Domain, Name und Zertifikat"),
    ("anbindung", "Anbindung"),
    ("ad", "Active Directory"),              # vor den Benutzern: dort lassen sie sich dann auswählen
    ("nummern", "Nummern und Benutzer"),
    ("module", "Module"),
    ("push", "Push"),
    ("mail", "E-Mail"),
    ("testanruf", "Testanruf"),
)
ZUSTAENDE = ("offen", "erledigt", "uebersprungen")
ANBINDUNGEN = ("leitung", "intern")
DOKUMENT = "einrichtung"


class EinrichtungFehler(ValueError):
    pass


class Einrichtung:
    """Stand des Assistenten; alles unter einer Sperre, gespeichert im Dokument einrichtung"""

    def __init__(self, db):
        self.db = db
        self.lock = threading.Lock()

    def _lesen(self) -> dict:
        doc = self.db.get(DOKUMENT, {})
        doc = doc if isinstance(doc, dict) else {}
        roh = doc.get("schritte") if isinstance(doc.get("schritte"), dict) else {}
        test = doc.get("testanruf")
        if not (isinstance(test, dict) and isinstance(test.get("geraet"), str) and isinstance(test.get("seit"), (int, float))):
            test = None
        else:
            test = {"geraet": test["geraet"], "seit": test["seit"],
                    "echo": test.get("echo") if isinstance(test.get("echo"), (int, float)) else None}
        return {"schritte": {s: roh.get(s) if roh.get(s) in ZUSTAENDE else "offen" for s, _ in SCHRITTE},
                "abgeschlossen": doc.get("abgeschlossen") is True,
                "anbindung": doc.get("anbindung") if doc.get("anbindung") in ANBINDUNGEN else None,
                "testanruf": test}

    def stand(self) -> dict:
        with self.lock:
            return self._lesen()

    def setzen(self, schritt: str, zustand: str, wahl: str | None = None) -> dict:
        if schritt not in dict(SCHRITTE):
            raise EinrichtungFehler("Unbekannter Schritt.")
        if zustand not in ZUSTAENDE:
            raise EinrichtungFehler("Zustand: offen, erledigt oder uebersprungen.")
        if wahl is not None and (schritt != "anbindung" or wahl not in ANBINDUNGEN):
            raise EinrichtungFehler("Wahl nur bei der Anbindung: leitung oder intern.")
        with self.lock:
            s = self._lesen()
            s["schritte"][schritt] = zustand
            if wahl is not None:
                s["anbindung"] = wahl
            self.db.put(DOKUMENT, s)
            return s

    def abschliessen(self) -> dict:
        """Offene Schritte gelten als übersprungen"""
        with self.lock:
            s = self._lesen()
            s["schritte"] = {k: "uebersprungen" if v == "offen" else v for k, v in s["schritte"].items()}
            s["abgeschlossen"] = True
            self.db.put(DOKUMENT, s)
            return s

    def erster_start(self, eingerichtet: bool) -> bool:
        """Beim Start: Fehlt das Dokument noch, wird es jetzt angelegt. Ist die Anlage schon eingerichtet (Anschlüsse da,
        Update einer Installation von vor dem Assistenten), gilt der Assistent als abgeschlossen; die Schritte bleiben
        offen. Danach zählt nur noch das Dokument. True, wenn es angelegt wurde."""
        with self.lock:
            if self.db.get(DOKUMENT, None) is not None:
                return False
            s = self._lesen()
            s["abgeschlossen"] = bool(eingerichtet)
            self.db.put(DOKUMENT, s)
            return True

    def neu(self) -> dict:
        """Assistent noch einmal durchlaufen; die Schritte behalten ihren Zustand"""
        with self.lock:
            s = self._lesen()
            s["abgeschlossen"] = False
            self.db.put(DOKUMENT, s)
            return s

    def warten(self, geraet: str, jetzt: float) -> dict:
        """Ab jetzt auf den Echotest von geraet warten; ein früheres Echo zählt nicht mehr"""
        with self.lock:
            s = self._lesen()
            s["testanruf"] = {"geraet": geraet, "seit": jetzt, "echo": None}
            self.db.put(DOKUMENT, s)
            return s

    def echo(self, nummer: str, geraet: str, jetzt: float) -> bool:  # noqa: ARG002 – die Nummer steht nur im Protokoll
        """Ereignis Echotest: zählt nur, wenn auf dieses Gerät gewartet wird und es nach dem Start kam"""
        with self.lock:
            s = self._lesen()
            t = s["testanruf"]
            if not t or t["echo"] is not None or jetzt < t["seit"] or t["geraet"].lower() != (geraet or "").lower():
                return False
            t["echo"] = jetzt
            s["schritte"]["testanruf"] = "erledigt"
            s["schritte"] = {k: "uebersprungen" if v == "offen" else v for k, v in s["schritte"].items()}
            s["abgeschlossen"] = True
            self.db.put(DOKUMENT, s)
            return True


class Echotest:
    """Hört im gemeinsamen AMI-Strom auf UserEvent Echotest (Kontext [echotest])"""

    def __init__(self, e: Einrichtung):
        self.e = e

    def handle(self, event: dict) -> None:
        if event.get("Event") != "UserEvent" or event.get("UserEvent") != "Echotest":
            return
        nummer, geraet = event.get("Nummer", ""), event.get("Geraet", "")
        if self.e.echo(nummer, geraet, time.time()):
            print(f"Einrichtung: Echotest von {geraet} ({nummer}) erkannt", flush=True)


def apns_da(data: Path) -> bool:
    """Wie phoneapp (apns.configured): Schlüssel hochgeladen und Key-ID eingetragen"""
    try:
        meta = json.loads((data / "apns" / "apns.json").read_text())
    except (OSError, ValueError):
        return False
    return (data / "apns" / "AuthKey.p8").exists() and isinstance(meta, dict) and bool(meta.get("key_id"))


def register(app, an, cfgdir: Path, installation: bool) -> Einrichtung:
    """Routen des Assistenten (nur ohne CME). installation: AGENT_URL gesetzt, dann leitet / um (anlage_asterisk.index)"""
    import acme
    import push_zentrale
    import servername
    from anlage_asterisk import RE_HOST
    from db import open_db

    db = open_db(cfgdir)
    e = Einrichtung(db)
    try:
        if e.erster_start(bool(an.daten().anschluesse)) and e.stand()["abgeschlossen"]:
            print("Einrichtung: Anlage hat schon Anschlüsse, Assistent gilt als abgeschlossen", flush=True)
    except (OSError, sqlite3.Error) as x:     # Datenbank noch nicht bereit: beim nächsten Start
        print(f"Einrichtung: Stand beim Start nicht geprüft ({x})", flush=True)
    data = Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push"))

    def nein(text: str):
        return jsonify(ok=False, error=text), 400

    def erfuellt(s: dict) -> dict[str, bool]:
        d = an.daten()
        intern = s["anbindung"] == "intern"
        return {
            "name": (data / "tls" / "cert.pem").exists(),
            "anbindung": bool(d.leitungen) or intern,
            "nummern": bool(d.anschluesse) and (bool(d.rufnummern) or intern),
            "module": s["schritte"]["module"] == "erledigt",
            "push": apns_da(data) or push_zentrale.gesetzt(db),
            "mail": all(os.environ.get(k, "").strip() for k in ("VM_SMTP_HOST", "VM_SMTP_USER")),   # wie der Versand der QR-Codes
            "ad": bool(app.config.get("ANMELDUNG") and app.config["ANMELDUNG"].ad_aktiv()),      # anmeldung.py, erste Vorschau übernommen
            "testanruf": bool(s["testanruf"] and s["testanruf"]["echo"] is not None),
        }

    def mit_stand(s: dict):
        return jsonify(ok=True, stand=s)

    @app.get("/einrichtung")
    def einrichtung_seite():
        red = app.config.get("REDUNDANZ")
        if red and red.zweiter:
            return redirect("/?anlage=1#redundanz")
        # Kopf und Stile aus der Oberfläche der CME, wie die Startseite (anlage_asterisk.index)
        kopf = (BASE / "static" / "index.html").read_text(encoding="utf-8").split("</head>", 1)[0]
        return (kopf.replace("<title>Telrise</title>", "<title>Telefonanlage – Einrichtung</title>") + "</head>\n"
                + (BASE / "static" / "einrichtung.html").read_text(encoding="utf-8")), 200, {
            "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"}

    @app.get("/static/einrichtung.js")
    def einrichtung_js():
        return send_from_directory(BASE / "static", "einrichtung.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/einrichtung")
    def einrichtung_get():
        s = e.stand()
        erf = erfuellt(s)
        red = app.config.get("REDUNDANZ")
        # Erste Frage „erster oder zweiter Server?“: nur solange noch nichts eingerichtet und nichts gekoppelt ist
        frage = bool(red and not red.rolle and not s["abgeschlossen"] and set(s["schritte"].values()) == {"offen"} and not an.daten().anschluesse)
        return jsonify(ok=True, frage_server=frage, stand=s, installation=installation, host_ip=an.host_ip,
                       adresse=servername.adresse(db, an.host_ip), leer=not an.daten().anschluesse,
                       namen={"domain": servername.domain(db), "name": servername.eigener(db),
                              "sip_domain": os.environ.get("SIP_DOMAIN", "").strip()},
                       schritte=[{"id": k, "titel": t, "zustand": s["schritte"][k], "erfuellt": erf[k]} for k, t in SCHRITTE
                                 if k != "ad" or app.config.get("ANMELDUNG")])      # ohne eigenes Passwort gibt es kein AD (anmeldung.py)

    @app.put("/api/einrichtung/schritt/<schritt>")
    def einrichtung_schritt(schritt):
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict) or not isinstance(b.get("zustand"), str) or not isinstance(b.get("wahl"), (str, type(None))):
            return nein("Ungültige Anfrage.")
        try:
            return mit_stand(e.setzen(schritt, b["zustand"], b.get("wahl")))
        except EinrichtungFehler as f:
            return nein(str(f))

    @app.post("/api/einrichtung/abschliessen")
    def einrichtung_abschliessen():
        return mit_stand(e.abschliessen())

    @app.post("/api/einrichtung/neu")
    def einrichtung_neu():
        return mit_stand(e.neu())

    @app.put("/api/einrichtung/namen")
    def einrichtung_namen():
        """Domain und Name dieses Servers. Die SIP-Domain (Realm) setzt danach die Oberfläche über /api/umgebung"""
        b = request.get_json(force=True, silent=True)
        b = b if isinstance(b, dict) else {}
        try:
            name, dom = servername.pruefen(b.get("name"), b.get("domain"))
        except servername.NameFehler as f:
            return nein(str(f))
        servername.speichern(db, name, dom, b.get("zweiter") is True)
        warnung, _ = acme.a_pruefung([name], an.host_ip)
        return jsonify(ok=True, name=name, domain=dom, da=servername.zeigt_hierher(name, an.host_ip), warnung=warnung)

    @app.get("/api/einrichtung/dns")
    def einrichtung_dns():
        name = request.args.get("name", "").strip()
        if not RE_HOST.fullmatch(name):
            return nein("Ungültiger Name.")
        v4, v6 = acme.aufloesen(name)
        warnung, hinweis = acme.a_pruefung([name], an.host_ip)
        return jsonify(ok=True, ips=v4 + v6, warnung=warnung, hinweis=hinweis)

    @app.post("/api/einrichtung/testanruf")
    def einrichtung_testanruf():
        b = request.get_json(force=True, silent=True)
        geraet = b.get("geraet") if isinstance(b, dict) else None
        if not isinstance(geraet, str) or not geraet.strip():
            return nein("Gerät fehlt.")
        mobil = db.get("telrise-phoneapp-mobile", {})
        name = next((k for k in (mobil if isinstance(mobil, dict) else {}) if k.lower() == geraet.strip().lower()), None)
        if name is None:
            return nein("Unbekanntes Gerät.")
        nummer = str((mobil[name] or {}).get("number", "")) if isinstance(mobil[name], dict) else ""
        if not any(a["nummer"] == nummer for a in an.daten().anschluesse):
            return nein("Die Nummer des Geräts hat keinen Anschluss.")
        e.warten(name, time.time())
        return jsonify(ok=True, nummer=waehlplan.ECHOTEST)

    @app.get("/api/einrichtung/testanruf")
    def einrichtung_testanruf_stand():
        t = e.stand()["testanruf"]
        if t is None:
            return jsonify(ok=True, geraet=None, seit=None, echo=None)
        return jsonify(ok=True, **t)

    return e
