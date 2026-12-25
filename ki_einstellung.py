"""
ki_einstellung.py - Einstellung des KI-Empfangs (nur ohne CME): DB-Dokument „ki-empfang“, Geheimnisse, Home Assistant,
feste Ansagen, /api/ki

Geheimnisse (API-Schlüssel, Home-Assistant-Token) stehen verschlüsselt im Dokument (geheim.Geheim, Schlüssel wie bei
Leitungen und Kalendern); die API liefert nur, ob sie gesetzt sind. Ansagen „Einen Moment, ich verbinde mit …“ und die
Rückfall-Ansage entstehen beim Speichern im Ordner sounds (für Asterisk /etc/asterisk/telrise/sounds).
"""

from __future__ import annotations

import base64
import os
import re
import socket
import threading
from pathlib import Path
from urllib.parse import urlparse

import requests
from flask import abort, jsonify, request, send_file

import assistenz
import ki_regeln
import modul
import praesenz

DOK = "ki-empfang"
GEHEIM = ("schluessel_openai", "schluessel_gemini", "ha_token")
GEMEINSAM = ("schluessel_openai", "schluessel_gemini")      # gelten auch für das KI-Protokoll, nur einmal einzutragen
DOK_PROTOKOLL = "protokoll"                                 # dort lagen sie bis 22.12.2026 getrennt, wird noch gelesen
DOK_LOCK = threading.RLock()                                # KI-Empfang und Protokoll schreiben dasselbe Dokument
TEXTE = ("begruessung", "anweisung")                        # KI-Assistent je Person
RE_ENTITAET = re.compile(r"[a-z_]+\.[a-z0-9_]+")
RUECKFALL_TEXT = "Leider ist gerade niemand erreichbar. Bitte hinterlassen Sie eine Nachricht nach dem Signalton."
VERBINDE_TEXT = "Einen Moment, ich verbinde mit {name}."


def gemeinsamer_schluessel(db, feld: str) -> str | None:
    """Verschlüsselter API-Schlüssel (GEMEINSAM) für KI-Empfang und KI-Protokoll"""
    for dok in (DOK, DOK_PROTOKOLL):
        d = db.get(dok, {})
        if isinstance(d, dict) and d.get(feld):
            return d[feld]
    return None


def gemeinsamen_schluessel_setzen(db, feld: str, blob: str) -> None:
    with DOK_LOCK:
        d = db.get(DOK, {})
        d[feld] = blob
        db.put(DOK, d)


def zu_hause(url: str, token: str, entitaet: str, timeout: float = 2.0) -> bool | None:
    """Zustand einer Person in Home Assistant: True = home, False = anderswo, None = unbekannt/nicht erreichbar"""
    if not RE_ENTITAET.fullmatch(entitaet or "") or urlparse(url or "").scheme not in ("http", "https"):
        return None
    try:
        r = requests.get(f"{url.rstrip('/')}/api/states/{entitaet}", headers={"Authorization": f"Bearer {token}"},
                         timeout=timeout, allow_redirects=False)
        if r.status_code != 200:
            return None
        state = r.json().get("state")
    except (requests.RequestException, ValueError, AttributeError):
        return None
    if state in (None, "unknown", "unavailable"):
        return None
    return state == "home"


def wav_schreiben(sounds: Path, name: str, audio: bytes, endung: str = ".wav") -> None:
    """<sounds>/<name>.wav atomar ablegen (endung .wav16: 16 kHz)"""
    sounds.mkdir(parents=True, exist_ok=True)
    tmp = sounds / f".{name}-{os.getpid()}-{threading.get_ident()}.tmp"
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), "wb") as f:
        f.write(audio)
    os.replace(tmp, sounds / f"{name}{endung}")


def gleicher_server(alt: str, neu: str) -> bool:
    """Darf ein gespeicherter Token an die neue Adresse? Nur derselbe Host, nie von https auf http"""
    a, n = urlparse(alt), urlparse(neu)
    return (a.hostname or "") == (n.hostname or "") and not (a.scheme == "https" and n.scheme != "https")


class KiEinstellung:
    def __init__(self, db, geheim, sounds: Path, anschluesse=lambda: {}):
        self.anschluesse = anschluesse          # () -> {Nummer: Name}
        self.db, self.geheim, self.sounds = db, geheim, Path(sounds)
        self.lock = DOK_LOCK

    def _roh(self) -> dict:
        return self.db.get(DOK, {})

    def _blob(self, feld: str) -> str | None:
        return gemeinsamer_schluessel(self.db, feld) if feld in GEMEINSAM else self._roh().get(feld)

    def einstellung(self) -> dict:
        """Gespeicherte Einstellung ohne Geheimnisse (Standardwerte für Fehlendes)"""
        roh = self._roh()
        e = {**ki_regeln.STANDARD, **{k: v for k, v in roh.items() if k in ki_regeln.STANDARD}}
        ass = assistenz.eintraege(self.db)      # Nummern, die am KI-Assistenten vorbei durchkommen, stehen bei der Assistenz
        return {**e, "personen": [{**p, "durch": ass.get(p["anschluss"], {}).get("durch") or []} for p in e["personen"]],
                "assistenz": self._assistenz(e["personen"], ass) if ass else {}}

    def _assistenz(self, personen: list[dict], ass: dict) -> dict:
        """Je Anschluss mit Assistenz: ki (eingeschaltet), person (er selbst) und personen (eingeschaltete Personen) wie in „personen“.
        Name: der beim KI-Empfang, sonst der des Anschlusses; das Modell nennt Personen mit dem Namen, er muss eindeutig sein."""
        namen, bekannt = self.anschluesse(), {p["anschluss"]: p for p in personen}
        aus = {}
        for nr, a in ass.items():
            liste = []
            for n in (nr, *(n for n in a.get("personen") or [] if n not in (a.get("aus") or ()) and (n in namen or n in bekannt))):
                name = (bekannt.get(n) or {}).get("name") or " ".join(str(namen.get(n) or n).replace(",", " ").split())[:30]
                if any(name.casefold() == x["name"].casefold() for x in liste):
                    name = f"{name} {n}"
                liste.append({"entitaet": "", "ankuendigen": True, **bekannt.get(n, {}), "name": name, "anschluss": n, "alle": True})
            aus[nr] = {"ki": bool(a.get("ki")), "person": {**liste[0], "alle": False, "durch": a.get("durch") or []}, "personen": liste[1:]}
        return aus

    def lesen(self) -> dict:
        roh = self._roh()
        e = self.einstellung()
        return {**{k: v for k, v in e.items() if k != "assistenz"},
                "personen": [{k: v for k, v in p.items() if k not in ("durch", "weitere")} for p in e["personen"]], "ha_url": roh.get("ha_url", ""),
                **{g: {"gesetzt": bool(self._blob(g))} for g in GEHEIM}}

    def _klartext(self, feld: str) -> str | None:
        blob = self._blob(feld)
        return self.geheim.auf(base64.b64decode(blob)) if blob else None

    def schluessel(self, modell: str) -> str | None:
        return self._klartext(f"schluessel_{modell}") if modell in ki_regeln.MODELLE else None

    def ha(self) -> tuple[str, str] | None:
        url, token = self._roh().get("ha_url", ""), self._klartext("ha_token")
        return (url, token) if url and token else None

    def schreiben(self, b: dict, anschluesse: set[str]) -> dict:
        if isinstance(b, dict):         # Texte des KI-Assistenten, die der Aufrufer nicht mitschickt, bleiben (stellt auch der Benutzer ein)
            alte = {p["anschluss"]: p for p in self.einstellung()["personen"]}
            b = {**b, "personen": [{**{k: v for k, v in alte.get(str(p.get("anschluss")), {}).items() if k in TEXTE}, **p} for p in b.get("personen") or []]}
            b.setdefault("benutzer", self.einstellung()["benutzer"])
        neu = ki_regeln.pruefen(b, anschluesse)
        url = str(b.get("ha_url") or "").strip()
        if url and (len(url) > 200 or urlparse(url).scheme not in ("http", "https") or not urlparse(url).hostname):
            raise ValueError("Home Assistant: Adresse mit http:// oder https://, zum Beispiel http://homeassistant.local:8123.")
        neu["ha_url"] = url
        for g in GEHEIM:
            if g in b and b[g] is not None and not isinstance(b[g], str):
                raise ValueError(f"{g}: Text erwartet.")
            if isinstance(b.get(g), str) and len(b[g]) > 500:
                raise ValueError(f"{g}: höchstens 500 Zeichen.")
        with self.lock:
            alt = self._roh()
            for g in GEHEIM:
                if g in b and b[g] is None:
                    continue                                    # null = löschen
                if isinstance(b.get(g), str) and b[g].strip():
                    neu[g] = base64.b64encode(self.geheim.zu(b[g].strip())).decode()
                elif alt.get(g):
                    if g == "ha_token" and url and not gleicher_server(alt.get("ha_url", ""), url):
                        raise ValueError("Neue Adresse von Home Assistant: Bitte auch den Token neu eingeben.")
                    neu[g] = alt[g]                             # leer oder fehlt = unverändert
            neu["erzeugt"] = alt.get("erzeugt", {})
            self.db.put(DOK, neu)
            alt = self.db.get(DOK_PROTOKOLL, {})
            weg = [g for g in GEMEINSAM if g in b and b[g] is None and alt.get(g)]
            if weg:                                             # gelöscht heißt auch die frühere Kopie des Protokolls
                self.db.put(DOK_PROTOKOLL, {k: v for k, v in alt.items() if k not in weg})
        return neu

    def assistenten(self, nummern: set[str]) -> list[dict]:
        """KI-Assistenten dieser Anschlüsse für die Benutzerseite; leer, wenn aus oder vom Administrator ausgeblendet"""
        e = self.einstellung()
        if not (e["an"] and e["benutzer"]):
            return []
        return [{"nummer": p["anschluss"], "name": p["name"], **{t: p.get(t, "") for t in TEXTE}}
                for p in e["personen"] if praesenz.normal(p["anschluss"]) in nummern]

    def assistent_setzen(self, nr: str, b: dict) -> None:
        """Begrüßung und Anweisung vom Benutzer selbst; das Recht an der Nummer prüft portal.guard"""
        neu = {t: ki_regeln._text(b, t, was, ki_regeln.MAX_TEXT) for t, was in zip(TEXTE, ("Begrüßung", "Anweisung")) if t in b}
        with self.lock:
            if not self.assistenten({praesenz.normal(nr)}):
                raise ValueError("Der KI-Assistent lässt sich hier nicht einstellen.")
            roh = self._roh()
            for p in roh["personen"]:
                if praesenz.normal(p["anschluss"]) == praesenz.normal(nr):
                    p.update(neu)
            self.db.put(DOK, roh)

    def ansagen_soll(self) -> dict[str, str]:
        e = self.einstellung()
        soll = {"ki-rueckfall": RUECKFALL_TEXT}
        for p in e["personen"]:
            soll[f"ki-verbinde-{p['anschluss']}"] = VERBINDE_TEXT.format(name=p["name"])
        return soll

    def ansagen_schreiben(self, sprache) -> str:
        """Fehlende oder veraltete Ansagen vorlesen, entfernte löschen. Rückgabe: Fehlertext oder ''"""
        soll = self.ansagen_soll()
        erzeugt = dict(self._roh().get("erzeugt") or {})
        fehler = []
        for name, text in soll.items():
            if erzeugt.get(name) == text and (self.sounds / f"{name}.wav").exists():
                continue
            try:
                t, voice, speed = sprache.eingabe({"text": text})
                wav_schreiben(self.sounds, name, sprache.fuer_telefon(sprache.vorlesen(t, voice, speed)))
                erzeugt[name] = text
            except Exception as e:  # noqa: BLE001 – Piper und ffmpeg: die Einstellung bleibt trotzdem gespeichert
                print(f"KI-Empfang: Ansage {name} nicht erzeugt ({type(e).__name__})", flush=True)
                fehler.append(f"{name}: {type(e).__name__}: {e}")
        if self.sounds.exists():
            for f in self.sounds.glob("ki-verbinde-*.wav"):
                if f.stem not in soll:
                    f.unlink(missing_ok=True)
                    erzeugt.pop(f.stem, None)
        with self.lock:
            roh = self._roh()
            roh["erzeugt"] = {k: v for k, v in erzeugt.items() if k in soll}
            self.db.put(DOK, roh)
        return ("Die Ansage ließ sich nicht erzeugen: " + "; ".join(fehler)) if fehler else ""


def _agent_erreichbar(url: str) -> bool | None:
    if not url:
        return None
    u = urlparse(url)
    try:
        with socket.create_connection((u.hostname, u.port or 80), timeout=2):
            return True
    except OSError:
        return False


def register(app, an) -> KiEinstellung:
    k = KiEinstellung(an.db, an.geheim, an.sounds, lambda: {a["nummer"]: a["name"] for a in an.daten().anschluesse})
    app.config["KI"] = k

    def need() -> None:
        if "ki" in modul.aus(an.db):
            abort(404)

    def anschluesse() -> set[str]:
        return {a["nummer"] for a in an.daten().anschluesse}

    @app.get("/static/ki.js")
    def ki_js():                         # Tab KI-Empfang
        return send_file(Path(__file__).resolve().parent / "static" / "ki.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/ki")
    def ki_lesen():
        need()
        return jsonify(k.lesen())

    @app.put("/api/ki")
    def ki_schreiben():
        need()
        b = request.get_json(silent=True)
        try:
            nr = str((b if isinstance(b, dict) else {}).get("nummer") or "").strip()
            if nr and nr != str(k.einstellung()["nummer"]):
                an._frei(an.daten(), nr)     # ValueError, wenn die Nummer vergeben ist
            k.schreiben(b if isinstance(b, dict) else None, anschluesse())
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        an.schreiben()                   # an/aus und Rückfall-Person stehen im Wählplan ([eigene])
        antwort = {"ok": True, **k.lesen()}
        if fehler := k.ansagen_schreiben(an.sprache):
            antwort["ansage_fehler"] = fehler
        return jsonify(antwort)

    # Benutzerseite: nur eigene Nummern, das Recht im Pfad prüft portal.guard

    @app.get("/api/ki/mein")
    def ki_mein():
        f = (app.config.get("AUTH") or {}).get("whoami")
        u = (f() if f else None) or {}
        users = (an.db.get("telrise-users", {}) or {}).get("users", {})
        mein = {praesenz.normal(n) for n in (users.get(u.get("key", ""), {}) or {}).get("numbers", [])} - {""}
        return jsonify(ok=True, assistenten=[] if "ki" in modul.aus(an.db) else k.assistenten(mein))

    @app.put("/api/ki/mein/<nr>")
    def ki_mein_setzen(nr):
        b = request.get_json(silent=True)
        try:
            if "ki" in modul.aus(an.db):
                raise ValueError("Der KI-Assistent ist ausgeschaltet.")
            k.assistent_setzen(nr, b if isinstance(b, dict) else {})
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify(ok=True)

    @app.post("/api/ki/pruefen")
    def ki_pruefen():
        need()
        e, ha = k.einstellung(), k.ha()
        stand = {}
        for p in e["personen"]:
            z = zu_hause(*ha, p["entitaet"]) if ha and p["entitaet"] else None
            stand[p["name"]] = {True: "zu Hause", False: "nicht zu Hause", None: "nicht erreichbar"}[z]
        return jsonify({"agent": _agent_erreichbar(os.environ.get("KI_AGENT_URL", "").strip()),
                        "schluessel": bool(k.schluessel(e["modell"])), "ha": stand})

    return k
