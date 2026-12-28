"""Stimme der Voicemail (nur ohne CME): feste Ansagen und Begrüßung je Postfach. Karte „Voicemail-Ansagen“ (static/vm_ansagen.js).

Die festen Ansagen liegen je Stimme fertig im Image von Asterisk (asterisk/ansagen/de_<stimme>, englisch en_<stimme>, erzeugt mit
tools/ansagen_erzeugen.py) und gelten über die Sprache des Kanals: Fehlt dort eine Datei, nimmt Asterisk die aus „de“ bzw. „en“.
Die Begrüßung mit dem Namen entsteht hier (sounds/vm-gruss-<nummer>.wav), dafür braucht es den Schlüssel für Gemini. Fehlt sie,
spielt der Wählplan die allgemeine Begrüßung der Stimme (vm-gruss). Weitere Stimmen kommen aus Sprachpaketen (plugins.py). Eine am Telefon selbst aufgenommene Begrüßung geht immer vor.
Dokument „voicemail-ansagen“: {"stimme", "texte": {nummer: text}, "erzeugt": {nummer: [stimme, text]}}, leer = Ansagen wie bisher.
"""
from __future__ import annotations

import io
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from flask import abort, jsonify, request, send_file

import ki_einstellung
import menue

BASE = Path(__file__).resolve().parent
DOK = "voicemail-ansagen"
LOCK = threading.RLock()                    # Dokument lesen, ändern, schreiben
# Stimmen mit vollständigem Satz: Kennung (steht im Dokument) -> Ordner in asterisk/ansagen, also Sprache des Kanals
FERTIG = {"sulafat": "de_sulafat", "en_sulafat": "en_sulafat"}
STIMMEN = {k: next(g for g in menue.GEMINI_STIMMEN if g.removeprefix(menue.GEMINI).lower() == o[3:]) for k, o in FERTIG.items()}
PAKETE: dict[str, dict] = {}                # Stimmen aus Sprachpaketen, Kennung paket-<kürzel>: siehe paket_stimme()


def paket_stimme(m: dict) -> dict:
    """Stimme aus der geprüften plugin.json eines Sprachpakets"""
    a = m["ansagen"]
    return {"sprache": m["kuerzel"], "sprachname": m["name"], "name": a["stimme"], "gruss": a["gruss"], "gemini": menue.GEMINI + a["gemini"],
            "stil": a["stil"] or f"professional telephone announcement, calm, friendly, clearly articulated, native speaker, language: {m['name']}",
            "probe": m["ordner"] / "ansagen"}


def pakete_setzen(pakete: dict[str, dict]) -> None:
    """Aus plugins.py: {kürzel: plugin.json} der eingeschalteten Sprachpakete mit Ansagen"""
    neu = {f"paket-{k}": paket_stimme(m) for k, m in pakete.items()}
    PAKETE.clear()
    PAKETE.update(neu)


def stil(s: str) -> str:
    if s in PAKETE:
        return PAKETE[s]["stil"]
    return menue.GEMINI_STIL_EN if sprache(s) == "en" else menue.GEMINI_STIL


class AnsagenFehler(ValueError):
    pass


def standardtext(name: str, gruppe: bool, sprache: str = "de") -> str:
    if p := next((p for p in list(PAKETE.values()) if p["sprache"] == sprache), None):
        return p["gruss"].replace("{0}", name)
    if sprache == "en":
        wer = f"You have reached {name}." if gruppe else f"You have reached the extension of {name}."
        return f"Hello. {wer} No one is available at the moment. Please leave your message after the tone."
    wer = f"Sie haben {name} erreicht." if gruppe else f"Sie haben den Anschluss von {name} erreicht."
    return f"Guten Tag. {wer} Im Moment ist niemand erreichbar. Bitte hinterlassen Sie Ihre Nachricht nach dem Signalton."


def stimme(db) -> str:
    """Gewählte Stimme (klein geschrieben), leer = Ansagen wie bisher"""
    s = db.get(DOK, {}).get("stimme") or ""
    return s if s in STIMMEN or s in PAKETE else ""


def kanalsprache(db) -> str:
    """Sprache des Kanals für die gewählte Stimme, z. B. de_sulafat; leer = Ansagen wie bisher"""
    s = stimme(db)
    return PAKETE[s]["sprache"] if s in PAKETE else FERTIG.get(s, "")


def sprache(s: str) -> str:
    return PAKETE[s]["sprache"] if s in PAKETE else FERTIG.get(s, "de")[:2]


def fuer_telefon(wav: bytes) -> bytes:
    """WAV 16 kHz mono, damit die Begrüßung mit G.722 so klingt wie die festen Ansagen"""
    with tempfile.TemporaryDirectory() as tmp:
        ein, aus = Path(tmp) / "ein.wav", Path(tmp) / "aus.wav"
        ein.write_bytes(wav)
        r = subprocess.run([shutil.which("ffmpeg") or "ffmpeg", "-v", "error", "-y", "-i", str(ein), "-af", "loudnorm=I=-20:TP=-2",
                            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(aus)], capture_output=True, timeout=60)
        if r.returncode or not aus.exists():
            raise AnsagenFehler("Die Ansage ließ sich nicht umwandeln.")
        return aus.read_bytes()


def probe(ordner: Path) -> bytes:
    p = next(p for p in sorted(ordner.glob("vm-gruss.*")))
    vorn = {".g722": ["-f", "g722"], ".sln16": ["-f", "s16le", "-ar", "16000", "-ac", "1"]}.get(p.suffix, ["-f", "wav"])
    r = subprocess.run([shutil.which("ffmpeg") or "ffmpeg", "-v", "error", *vorn, "-i", str(p), "-f", "wav", "-"], capture_output=True, timeout=30)
    if r.returncode or not r.stdout:
        raise AnsagenFehler("Die Ansage ließ sich nicht umwandeln.")
    return r.stdout


class Ansagen:
    def __init__(self, an):
        self.an = an
        self.lauf = threading.Lock()        # nur ein Durchgang gleichzeitig
        self.fehler = ""

    def datei(self, nummer: str) -> Path:
        return self.an.sounds / f"vm-gruss-{nummer}.wav16"

    def postfaecher(self) -> list[dict]:
        d = self.an.daten()
        an = {p["nummer"] for p in d.postfaecher if p["eingeschaltet"]}
        return [{"nummer": x["nummer"], "name": x["name"], "standards": {s: standardtext(x["name"] or x["nummer"], g, s) for s in ("de", "en", *(p["sprache"] for p in list(PAKETE.values())))}}
                for liste, g in ((d.anschluesse, False), (d.gruppen, True)) for x in liste if x["nummer"] in an]

    def lesen(self) -> dict:
        dok = self.an.db.get(DOK, {})
        texte, erzeugt, s = dok.get("texte") or {}, dok.get("erzeugt") or {}, stimme(self.an.db)
        faecher = []
        for p in self.postfaecher():
            nr, text = p["nummer"], texte.get(p["nummer"]) or p["standards"][sprache(s)]
            faecher.append({**p, "text": texte.get(nr, ""), "fertig": erzeugt.get(nr) == [s, text] and self.datei(nr).exists(),
                            "eigene": (self.an.spool / "default" / nr / "unavail.wav").exists()})
        return {"stimme": s, "stimmen": [{"id": k, "name": menue.GEMINI_STIMMEN[v], "sprache": sprache(k), "sprachname": ""} for k, v in STIMMEN.items()]
                + [{"id": k, "name": p["name"], "sprache": p["sprache"], "sprachname": p["sprachname"]} for k, p in list(PAKETE.items())], "postfaecher": faecher,
                "schluessel": bool(self.an.sprache._gemini()), "laeuft": self.lauf.locked(), "fehler": self.fehler}

    def schreiben(self, b: dict) -> None:
        s, neu = b.get("stimme"), b.get("texte")
        if s not in ("", *STIMMEN, *PAKETE):
            raise AnsagenFehler("Unbekannte Stimme.")
        if not isinstance(neu, dict):
            raise AnsagenFehler("Ungültige Anfrage.")
        standard, texte = {p["nummer"]: p["standards"].values() for p in self.postfaecher()}, {}
        for nr, t in neu.items():
            t = " ".join(t.split()) if isinstance(t, str) else ""
            if len(t) > 500:
                raise AnsagenFehler(f"Begrüßung für {nr}: höchstens 500 Zeichen.")
            if nr in standard and t and t not in standard[nr]:
                texte[nr] = t
        with LOCK:
            dok = self.an.db.get(DOK, {})
            self.an.db.put(DOK, {**dok, "stimme": s, "texte": texte})

    def abgleichen(self) -> None:
        """Fehlende und veraltete Begrüßungen vorlesen, die übrigen löschen. Ohne Schlüssel bleibt die allgemeine."""
        with self.lauf:
            dok, s = self.an.db.get(DOK, {}), stimme(self.an.db)
            soll = {p["nummer"]: (dok.get("texte") or {}).get(p["nummer"]) or p["standards"][sprache(s)] for p in self.postfaecher()} if s else {}
            erzeugt = {nr: v for nr, v in (dok.get("erzeugt") or {}).items() if soll.get(nr) and v == [s, soll[nr]] and self.datei(nr).exists()}
            if self.an.sounds.exists():
                for f in self.an.sounds.glob("vm-gruss-*.wav16"):
                    if f.stem.removeprefix("vm-gruss-") not in erzeugt:
                        f.unlink(missing_ok=True)            # nie eine Begrüßung mit altem Namen oder alter Stimme
            fehler = ""
            if self.an.sprache._gemini():
                for nr, text in soll.items():
                    if nr in erzeugt:
                        continue
                    try:
                        sprecher = PAKETE[s]["gemini"] if s in PAKETE else STIMMEN[s]
                        ton = fuer_telefon(self.an.sprache.vorlesen(text, sprecher, 1.0, geduld=True, stil=stil(s)))
                        ki_einstellung.wav_schreiben(self.an.sounds, f"vm-gruss-{nr}", ton, ".wav16")
                        erzeugt[nr] = [s, text]
                    except Exception as e:  # noqa: BLE001 – Google, ffmpeg, Platte: die allgemeine Begrüßung bleibt
                        fehler = str(e) if isinstance(e, (AnsagenFehler, menue.MenueFehler)) else type(e).__name__
                        print(f"Voicemail-Ansagen: Begrüßung {nr} nicht erzeugt ({type(e).__name__})", flush=True)
            self.fehler = fehler
            with LOCK:
                jetzt = self.an.db.get(DOK, {})
                if jetzt.get("erzeugt", {}) != erzeugt:
                    self.an.db.put(DOK, {**jetzt, "erzeugt": erzeugt})

    def anstossen(self) -> None:
        threading.Thread(target=self.abgleichen, daemon=True, name="voicemail-ansagen").start()

    def nachholen(self) -> None:
        """Stündlich: Begrüßungen, die an der Grenze von Google oder am Netz gescheitert sind. Nicht am Server in Bereitschaft,
        der bekommt sie vom aktiven."""
        while True:
            time.sleep(3600)
            try:
                if stimme(self.an.db) and not self.an.passiv and any(not p["fertig"] for p in self.lesen()["postfaecher"]):
                    self.abgleichen()
            except Exception as e:  # noqa: BLE001 – nächste Stunde wieder
                print(f"Voicemail-Ansagen: Nachholen gescheitert ({type(e).__name__})", flush=True)


def register(app, an) -> Ansagen:
    a = Ansagen(an)
    threading.Thread(target=a.nachholen, daemon=True, name="voicemail-ansagen-nachholen").start()

    @app.errorhandler(AnsagenFehler)
    def ansagen_fehler(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/vm_ansagen.js")
    def vm_ansagen_js():
        return send_file(BASE / "static" / "vm_ansagen.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/voicemail-ansagen")
    def vm_ansagen_lesen():
        return jsonify(ok=True, **a.lesen())

    @app.put("/api/voicemail-ansagen")
    def vm_ansagen_schreiben():
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            raise AnsagenFehler("Ungültige Anfrage.")
        a.schreiben(b)
        an.schreiben()                       # die Stimme steht im Wählplan ([vm-stimme])
        a.anstossen()
        return jsonify(ok=True, **a.lesen())

    @app.get("/api/voicemail-ansagen/probe/<s>")
    def vm_ansagen_probe(s):
        if s in PAKETE:                      # allgemeine Begrüßung, den Browsern fehlt G.722
            return send_file(io.BytesIO(probe(PAKETE[s]["probe"])), mimetype="audio/wav", max_age=0)
        if s not in STIMMEN:
            abort(404)
        return send_file(BASE / "static" / "hoerproben" / f"{s}.mp3", mimetype="audio/mpeg", max_age=86400)

    @app.get("/api/voicemail-ansagen/gruss/<nr>")
    def vm_ansagen_gruss(nr):
        if not re.fullmatch(r"\d{1,32}", nr) or not a.datei(nr).exists():
            abort(404)
        return send_file(a.datei(nr), mimetype="audio/wav", max_age=0)

    return a
