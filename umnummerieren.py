"""
umnummerieren.py - Interne Nummer eines Anschlusses ändern (nur Anlage ohne CME)

Alle Stellen, an denen die Nummer eines Anschlusses steht. Wer eine neue anlegt (Tabelle, Dokument, Datei), trägt sie hier
ein. Tabellen und Dokumente liegen in derselben Datenbank: in_db() läuft in der Transaktion des Aufrufers, ganz oder gar
nicht. Danach dateien(), Geräte (phoneapp) und Chat (chat.py).
Nicht geändert: Aufnahmen, Faxe und Protokolle, die es schon gibt; sie behalten die alte Nummer.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import nachrichten
import video_ansage

# Dokument -> Wege zur Nummer. "*" = jeder Wert (Liste oder Objekt), am Ende: "#" = Schlüssel des Objekts, sonst der Wert selbst
DOKUMENTE = {
    "telrise-users": ("users.*.numbers.*", "users.*.numbers_gesperrt.*"),
    "telrise-recording": ("internal.*", "emails.#"),
    "telrise-jitsi": ("rooms.*.notify.*",),
    "praesenz": ("anschluesse.#", "admin.#", "anschluesse.*.aus.*", "anschluesse.*.reihenfolge.*",
                 "anschluesse.*.zuordnung.#"),
    "rufumleitung": ("#", "*.immer", "*.besetzt", "*.keine"),
    "wahlrechte": ("#",),
    "anschluss-mail": ("#",),
    "voicemail-ansagen": ("texte.#", "erzeugt.#"),
    "medien-eigen": ("ton.#",),
    "ki-empfang": ("personen.*.anschluss", "personen.*.weitere.*", "anrufer.*.nummer", "liste.*.nummer"),
    "assistenz": ("anschluesse.#", "anschluesse.*.personen.*", "anschluesse.*.aus.*", "anschluesse.*.darf.*", "anschluesse.*.durch.*.nummer"),
    "warteschlangen": ("queues.*.members.*",),
    "reservierungen": ("auto.*", "liste.*.absender", "liste.*.anwahl.*"),
    # Dokumente der Plugins trägt plugins.py ein (nummern in plugin.json)
    "cisco": ("kurzwahl.*.*.number",),
    "phonebook": ("entries.*.number",),
    "telefonbuch-eigen": ("*.*.number",),
    "jabber-kontakte": ("#",),
}
AKTIONEN = ("dial", "voicemail")        # nur dort ist target eine Nummer, bei ivr die ID eines Menüs


def _ersetzen(x, weg: list[str], alt: str, neu: str) -> None:
    kopf, rest = weg[0], weg[1:]
    if kopf == "#":
        if isinstance(x, dict) and alt in x:
            x[neu] = x.pop(alt)
        return
    if not isinstance(x, (dict, list)):
        return
    for k in (list(x) if isinstance(x, dict) else range(len(x))) if kopf == "*" else [kopf] if isinstance(x, dict) and kopf in x else []:
        if rest:
            _ersetzen(x[k], rest, alt, neu)
        elif x[k] == alt:
            x[k] = neu


def _aktion(a, alt: str, neu: str) -> None:
    if isinstance(a, dict) and a.get("action") in AKTIONEN and a.get("target") == alt:
        a["target"] = neu


def _satz(name: str, alt: str, neu: str) -> str:
    """Satz der Spracherkennung (menue.satz_datei): menue-<id>-<v|f>-[n]<Nummer>"""
    return re.sub(rf"^(menue-\d+-[vf]-n?){alt}$", rf"\g<1>{neu}", name)


def in_db(db, c, alt: str, neu: str) -> None:
    """In der Transaktion von c (Verbindung dieses Threads, db.get und db.put benutzen dieselbe)"""
    c.execute("UPDATE anschluss SET nummer = ? WHERE nummer = ?", (neu, alt))
    c.execute("DELETE FROM postfach WHERE nummer = ?", (neu,))       # Rest ohne Anschluss
    c.execute("UPDATE postfach SET nummer = ? WHERE nummer = ?", (neu, alt))
    for vor in ("", "ki:"):                 # ki:<Anschluss> = KI-Empfang mit Vorauswahl der Person
        c.execute("UPDATE rufnummer SET ziel = ? WHERE ziel = ?", (vor + neu, vor + alt))
    c.execute("UPDATE rufnummer SET notbetrieb_an = ? WHERE notbetrieb_an = ?", (neu, alt))
    for g in c.execute("SELECT nummer, mitglieder FROM gruppe").fetchall():
        m = json.loads(g["mitglieder"])
        if alt in m:
            c.execute("UPDATE gruppe SET mitglieder = ? WHERE nummer = ?", (json.dumps([neu if x == alt else x for x in m]), g["nummer"]))
    for z in c.execute("SELECT id, inhalt FROM menue").fetchall():
        m = json.loads(z["inhalt"])
        for a in [*(m.get("keys") or {}).values(), m.get("on_timeout"), m.get("on_invalid")]:
            _aktion(a, alt, neu)
        if m.get("erzeugt_saetze"):
            m["erzeugt_saetze"] = {_satz(k, alt, neu): v for k, v in m["erzeugt_saetze"].items()}
        if m != json.loads(z["inhalt"]):
            c.execute("UPDATE menue SET inhalt = ? WHERE id = ?", (json.dumps(m), z["id"]))
    for name, wege in DOKUMENTE.items():
        vorher, d = db.get(name, None), db.get(name, None)
        if d is None:
            continue
        for w in wege:
            _ersetzen(d, w.split("."), alt, neu)
        if name == "warteschlangen":
            for q in d.get("queues") or []:
                _aktion(q.get("fallback"), alt, neu)
        if name == "ki-empfang":
            _ersetzen(d.get("erzeugt"), ["#"], f"ki-verbinde-{alt}", f"ki-verbinde-{neu}")
        if d != vorher:
            db.put(name, d)


def dateien(spool: Path, sounds: Path, alt: str, neu: str) -> str:
    """Nachrichten und Ansagen mitnehmen. Ergebnis: Warnung"""
    paare = [(spool / "default" / alt, spool / "default" / neu),
             (sounds / f"vm-gruss-{alt}.wav16", sounds / f"vm-gruss-{neu}.wav16"),
             (sounds / f"ki-verbinde-{alt}.wav", sounds / f"ki-verbinde-{neu}.wav"),
             *zip(video_ansage.dateien(sounds, alt), video_ansage.dateien(sounds, neu)),
             *((f, f.with_name(_satz(f.stem, alt, neu) + ".wav")) for f in sounds.glob("menue-*.wav") if _satz(f.stem, alt, neu) != f.stem)]
    fehler = []
    for von, nach in paare:
        try:
            if not von.exists():
                continue
            with nachrichten.SPERRE:
                if nach.is_dir():           # leer, sonst hätte telrise vorher abgelehnt
                    shutil.rmtree(nach)
                von.rename(nach)
        except OSError as e:
            fehler.append(f"{von.name} ({type(e).__name__})")
    return "Nicht umbenannt: " + ", ".join(fehler) + "." if fehler else ""
