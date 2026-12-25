"""Gemeinsamer Kern der Ansagemenüs (Sprachmenüs): Prüfen, Wählplan-Kontexte [ivr-<id>], Sprachausgabe.

Wird von vmapps.py (mit CME) und anlage_asterisk.py (ohne CME) benutzt. Die Unterschiede je
Betriebsart kommen als Parameter: erlaubte Ziele und der Wählplan je Aktion.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Iterable, Sequence
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

RE_NAME = re.compile(r"^[A-Za-z0-9 äöüÄÖÜß_.,()/+\-]{1,40}$")
TASTEN = [*"1234567890", "*", "#"]
# Spracherkennung: Bewertung des Dienstes (0-1000), ab der ohne Nachfrage verbunden wird
SICHER = 700
RE_STICHWORT = re.compile(r"^[A-Za-zÄÖÜäöüß \-]{2,30}$")
STICHWORTE_HOECHSTENS = 5
VERBINDEN = "Ich verbinde mit {}."
FRAGE = "{}, richtig? Sagen Sie Ja oder drücken Sie die 1."
# Bei falscher Eingabe statt der Asterisk-Ansage „invalid“ (deutscher Satz: „Dies ist nicht eine …“)
UNGUELTIG = "Diese Eingabe ist ungültig."
# Stimmen fuer die Sprachausgabe (Piper, laeuft lokal; Modelle werden beim ersten Gebrauch geladen)
STIMMEN = {
    "de_DE-thorsten-medium": "Thorsten (männlich)",
    "de_DE-thorsten-high": "Thorsten (männlich, beste Qualität, langsamer)",
    "de_DE-kerstin-low": "Kerstin (weiblich)",
    "de_DE-ramona-low": "Ramona (weiblich)",
    "de_DE-eva_k-x_low": "Eva (weiblich, einfach)",
}
# Stimmen von Google (Gemini), nur mit dem Schlüssel aus KI-Assistent/Protokoll. Der Text der Ansage geht dabei an Google.
GEMINI = "gemini-"
GEMINI_STIMMEN = {f"{GEMINI}{n}": f"{n} (KI, {art})" for n, art in (("Sulafat", "warm"), ("Vindemiatrix", "sanft"), ("Kore", "bestimmt"), ("Iapetus", "klar"), ("Charon", "sachlich"))}
GEMINI_MODELL = "gemini-3.8-flash-tts"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
GEMINI_STIL = "professionelle deutsche Telefonansage, ruhig, freundlich, klar artikuliert, Hochdeutsch"
GEMINI_STIL_EN = "professional English telephone announcement, calm, friendly, clearly articulated, native British English"


class MenueFehler(ValueError):
    pass


def pruefen(body: dict, menues: list[dict], eigenes: dict | None,
            ziele: dict[str, tuple[Callable[[str], bool], str]],
            nummer_frei: Callable[[str], None], nummer_pflicht: bool = False,
            namen: dict[str, str] = {}) -> dict:
    """Eingabe eines Menüs prüfen. Ergebnis ohne `id`. `ziele`: Aktion -> (gültig?, Fehlertext).
    `namen`: Nummer -> Name der per Durchwahl erreichbaren Ziele (für den Abgleich mit Stichworten)."""
    name = str(body.get("name") or "").strip()
    if not RE_NAME.match(name):
        raise MenueFehler("Name fehlt oder enthaelt unzulaessige Zeichen.")
    number = str(body.get("number") or "").strip()
    if number:
        nummer_frei(number)
    elif nummer_pflicht:
        raise MenueFehler("Rufnummer fuer das Menue fehlt.")
    try:
        timeout, repeats = int(body.get("timeout") or 5), int(body.get("repeats") or 2)
    except (TypeError, ValueError):     # TypeError: Liste oder Objekt statt Zahl
        raise MenueFehler("Wartezeit und Wiederholungen muessen Zahlen sein.") from None
    if not 1 <= timeout <= 30 or not 1 <= repeats <= 5:
        raise MenueFehler("Wartezeit 1-30 s, Wiederholungen 1-5.")
    ivr_ids = {i["id"] for i in menues}
    erlaubt = {*ziele, "ivr", "repeat", "hangup"}

    def act(a, where: str, allow_repeat: bool = True) -> dict:
        a = a or {}
        kind, target = str(a.get("action") or ""), str(a.get("target") or "").strip()
        if not kind:
            return {}
        if kind not in erlaubt or (kind == "repeat" and not allow_repeat):
            raise MenueFehler(f"{where}: ungueltige Aktion.")
        if kind == "ivr":
            # nur ASCII-Ziffern, gespeichert ohne führende Null: sonst Goto(ivr-01) ins Leere und Bezüge unerkannt
            if not (target.isascii() and target.isdigit()) or int(target) not in ivr_ids:
                raise MenueFehler(f"{where}: Untermenue auswaehlen.")
            target = str(int(target))
            if eigenes and int(target) == eigenes["id"]:
                raise MenueFehler(f"{where}: Fuer dasselbe Menue \"wiederholen\" nehmen.")
        elif kind in ziele:
            gueltig, text = ziele[kind]
            if not gueltig(target):
                raise MenueFehler(f"{where}: {text}")
        else:
            target = ""
        return {"action": kind, "target": target}

    keys = {}
    for k in TASTEN:
        roh = (body.get("keys") or {}).get(k)
        a = act(roh, f"Taste {k}")
        if a:
            if worte := _stichworte((roh or {}).get("stichworte"), f"Taste {k}"):
                a["stichworte"] = worte
            keys[k] = a
    mit_namen, sprache = bool(body.get("namen")), bool(body.get("sprache"))
    if sprache:     # aus: Stichworte bleiben gespeichert, geprüft wird beim Einschalten
        _stichworte_abgleichen(keys, namen if mit_namen else {})
    return {"name": name, "number": number, "timeout": timeout, "repeats": repeats,
            "direct": bool(body.get("direct")), "sprache": sprache, "namen": mit_namen, "keys": keys,
            "on_timeout": act(body.get("on_timeout"), "Keine Eingabe", False) or {"action": "hangup"},
            "on_invalid": act(body.get("on_invalid"), "Falsche Eingabe", False) or {"action": "hangup"}}


def _stichworte(roh, where: str) -> list[str]:
    """Stichworte einer Taste: Liste oder Text mit Komma; bereinigt, je Wort (ohne Groß/Klein) einmal."""
    if roh is None or roh == "":
        return []
    if isinstance(roh, str):
        roh = roh.split(",")
    if not isinstance(roh, list) or not all(isinstance(w, str) for w in roh):
        raise MenueFehler(f"{where}: Stichworte ungültig.")
    out: list[str] = []
    for w in roh:
        w = " ".join(w.split())
        if not w:
            continue
        if not RE_STICHWORT.match(w) or wort(w) is None:
            raise MenueFehler(f"{where}: Stichwort \"{w}\" ungültig (2-30 Buchstaben, Leerzeichen, Bindestrich).")
        if wort(w) not in {wort(x) for x in out}:
            out.append(w)
    if len(out) > STICHWORTE_HOECHSTENS:
        raise MenueFehler(f"{where}: höchstens {STICHWORTE_HOECHSTENS} Stichworte.")
    return out


def _stichworte_abgleichen(keys: dict, namen: dict[str, str]) -> None:
    """Ein Stichwort darf nur ein Ziel haben: nicht an zwei Tasten, nicht gleich dem Namen eines anderen Ziels."""
    gesehen: dict[str, str] = {}
    for k, a in keys.items():
        for w in a.get("stichworte", []):
            if (frueher := gesehen.get(wort(w))) is not None:
                raise MenueFehler(f"Stichwort \"{w}\" doppelt (Taste {frueher} und Taste {k}).")
            gesehen[wort(w)] = k
            eigenes = a.get("target") if a.get("action") == "dial" else None
            for nr, n in namen.items():
                if nr != eigenes and wort(n) == wort(w):
                    raise MenueFehler(f"Taste {k}: Stichwort \"{w}\" ist schon der Name von {n} ({nr}).")


def wort(s: str) -> str | None:
    """Name oder Stichwort für die Wortliste der Erkennung: klein, Umlaute und ß bleiben, nur Buchstaben und
    einzelne Leerzeichen (Bindestriche werden Leerzeichen, Vosk kennt keine Wörter mit Bindestrich).
    Weniger als 2 Buchstaben: None (lässt sich nicht sprechen)."""
    t = " ".join("".join(c if c.isalpha() else " " for c in str(s or "").lower()).split())
    return t if sum(c.isalpha() for c in t) >= 2 else None


def treffer(m: dict, namen: dict[str, str]) -> dict[str, str]:
    """Wortliste eines Menüs: Wort -> Extension. Stichworte -> ihre Taste; bei m["namen"] Name -> Nummer
    (mit Durchwahl deren Zeile, sonst eine eigene Zeile n<Nummer>, die keine Taste erreicht).
    Stichworte haben Vorrang. Namen, die zwei Nummern hätten oder sich nicht sprechen lassen, fallen heraus."""
    out: dict[str, str] = {}
    if m.get("namen"):
        nummern: dict[str, set[str]] = {}
        for nr, n in namen.items():
            if (w := wort(n)) is not None:
                nummern.setdefault(w, set()).add(nr)
        vor = "" if m.get("direct") else "n"
        out = {w: vor + next(iter(nrs)) for w, nrs in nummern.items() if len(nrs) == 1}
    for k, a in m.get("keys", {}).items():
        if a.get("action"):
            for s in a.get("stichworte", []):
                if (w := wort(s)) is not None:
                    out[w] = k
    return out


def saetze(m: dict, namen: dict[str, str]) -> dict[str, dict]:
    """Je Extension der Wortliste: "verbinden" (nur beim Durchstellen, sonst None) und "frage" (Nachfrage)."""
    out: dict[str, dict] = {}
    for ext in sorted(set(treffer(m, namen).values())):
        a = m.get("keys", {}).get(ext)
        if a and a.get("action"):
            dial = a["action"] == "dial"
            erstes = (a.get("stichworte") or [None])[0]
            name = (namen.get(a.get("target", "")) if dial else None) or erstes or namen.get(ext) or ext
        else:
            dial, name = True, namen.get(ext.removeprefix("n")) or ext
        out[ext] = {"verbinden": VERBINDEN.format(name) if dial else None, "frage": FRAGE.format(name)}
    return out


def satz_datei(prefix: str, mid: int, art: str, ext: str) -> str:
    """Dateiname (ohne Endung) eines Satzes: art "v" = Ich verbinde mit …, "f" = Nachfrage, "u" = ungültige Eingabe
    (je Menü einer, ext leer)."""
    if art == "u":
        return f"{prefix}-{mid}-u"
    if art not in ("v", "f"):
        raise ValueError(f"art {art!r}")
    return f"{prefix}-{mid}-{art}-{ext.replace('*', 'stern').replace('#', 'raute')}"


def satz_texte(prefix: str, m: dict, namen: dict[str, str]) -> dict[str, str]:
    """Alle Sätze eines Menüs: Dateiname (ohne Endung) -> Text. Mit Ansagetext (vorgelesen) der Satz „ungültig“, mit
    Spracherkennung dazu je Wort „Ich verbinde mit …“ und die Nachfrage. Hochgeladene Ansage ohne Erkennung: leer.
    `namen` wie für kontexte() (nur Nummern mit Durchwahl-Zeile)."""
    out: dict[str, str] = {}
    if ((m.get("tts") or {}).get("text") or "").strip():
        out[satz_datei(prefix, m["id"], "u", "")] = UNGUELTIG
    if not m.get("sprache"):
        return out
    for ext, s in saetze(m, namen).items():
        if s["verbinden"]:
            out[satz_datei(prefix, m["id"], "v", ext)] = s["verbinden"]
        out[satz_datei(prefix, m["id"], "f", ext)] = s["frage"]
    return out


def satz_stempel(text: str, tts: dict | None) -> dict:
    """Woraus ein Satz entsteht: Text, Stimme und Tempo der Ansage (ohne Ansagetext die Vorgaben)"""
    tts = tts or {}
    return {"text": text, "voice": tts.get("voice") or "de_DE-thorsten-medium", "speed": tts.get("speed") or 1.0}


def saetze_offen(prefix: str, m: dict, namen: dict[str, str], vorhanden: Callable[[str], bool]) -> dict[str, str]:
    """Sätze, die fehlen oder aus einem anderen Text, einer anderen Stimme oder einem anderen Tempo entstanden
    (m["erzeugt_saetze"]: Dateiname -> satz_stempel). Ergebnis wie satz_texte()."""
    erzeugt = m.get("erzeugt_saetze") or {}
    return {d: t for d, t in satz_texte(prefix, m, namen).items()
            if not vorhanden(d) or erzeugt.get(d) != satz_stempel(t, m.get("tts"))}


def _dienst(pfad: str) -> dict:
    """Einfaches HTTP an den Erkennungsdienst (sprache_dienst.py), höchstens 1 s, ohne Proxy"""
    host = os.environ.get("SPRACHE_HOST", "").strip() or "sprache"
    port = int(os.environ.get("SPRACHE_PORT", "").strip() or 9091)
    with build_opener(ProxyHandler({})).open(f"http://{host}:{port}{pfad}", timeout=1) as r:
        return json.loads(r.read())


_CACHE: dict = {}
CACHE_S = 30.0


def _gemerkt(key, holen: Callable, ok: Callable = lambda v: True):
    """Ergebnis von holen() ~CACHE_S Sekunden merken (die Statusseiten fragen alle 15 s); nur, wenn ok(Ergebnis)"""
    jetzt = time.monotonic()
    if (z := _CACHE.get(key)) and jetzt - z[0] < CACHE_S:
        return z[1]
    v = holen()
    if ok(v):
        _CACHE[key] = (jetzt, v)
    return v


def erkennung() -> bool:
    """Ist der Erkennungsdienst erreichbar? (30 s gemerkt, nur ein „ja“)"""
    def holen() -> bool:
        try:
            return _dienst("/").get("ok") is True
        except Exception:  # noqa: BLE001 – Netz, Zeitlimit, kaputte Antwort: nicht erreichbar
            return False
    return _gemerkt("erkennung", holen, bool)


def unbekannte(menues: Iterable[dict], namen: dict[str, str]) -> dict[int, list[str]]:
    """Je Menü die Wörter (Stichworte, Namen; wie in der Wortliste), die das Modell nicht kennt. Eine Anfrage für
    alle Menüs (je Wortmenge 30 s gemerkt); ist der Dienst nicht erreichbar, überall leer. Menüs ohne Spracherkennung
    kosten nichts."""
    menues = list(menues)
    worte = {m["id"]: sorted(treffer(m, namen)) if m.get("sprache") else [] for m in menues}
    alle = sorted({w for ws in worte.values() for w in ws})
    unbekannt: set[str] = set()
    if alle:
        def holen() -> set[str] | None:
            try:
                return set(_dienst("/woerter?" + urlencode({"w": ",".join(alle)})).get("unbekannt") or [])
            except Exception:  # noqa: BLE001 – wie erkennung()
                return None
        unbekannt = _gemerkt(("woerter", tuple(alle)), holen, lambda v: v is not None) or set()
    return {mid: [w for w in ws if w in unbekannt] for mid, ws in worte.items()}


def unbekannte_namen(m: dict, unbekannt: list[str]) -> list[str]:
    """Die unbekannten Wörter eines Menüs, die Namen von Anschlüssen oder Gruppen sind (nicht Stichworte): Der
    Editor sagt dazu „umbenennen“ statt „ein anderes Wort wählen“."""
    stich = {wort(s) for a in m.get("keys", {}).values() if a.get("action") for s in a.get("stichworte", [])}
    return [w for w in unbekannt if w not in stich]


def ivr_ziele(m: dict) -> set[str]:
    """IDs (als Text) der Untermenüs, auf die das Menü zeigt (Tasten, keine/falsche Eingabe)."""
    return {str(a.get("target")) for a in [*m["keys"].values(), m.get("on_timeout") or {}, m.get("on_invalid") or {}]
            if a.get("action") == "ivr"}


def kontexte(menues: list[dict], durchwahl: list[str], aktion: Callable[[dict], list[str]],
             ansage: Callable[[dict], str], vorspann: Sequence[str] = (), namen: dict[str, str] = {},
             satz: Callable[[dict, str, str], str | None] = lambda m, art, ext: None) -> list[str]:
    """Wählplan-Zeilen: je Menü ein Kontext [ivr-<id>]. `aktion` liefert die Befehle je Aktion.
    Mit Spracherkennung: `namen` = Nummer -> Name der per Durchwahl erreichbaren Ziele, `satz(m, art, ext)` =
    Pfad des Satzes ("v" verbinden, "f" Nachfrage) oder None, wenn er fehlt."""
    out: list[str] = []
    for ivr in menues:
        ziele = treffer(ivr, {n: namen[n] for n in durchwahl if n in namen}) if ivr.get("sprache") else {}
        out += ["", f"; {ivr['name']}", f"[ivr-{ivr['id']}]",
                "exten => s,1,Answer()",
                *[f" same => n,{v}" for v in vorspann],
                " same => n,Wait(0.5)",
                f" same => n,Set(TIMEOUT(digit)={2 if ivr.get('direct') else 1})",
                " same => n,Set(IVR_TRY=0)"]
        if ziele:
            out += _hoeren(ivr, ziele, ansage(ivr), satz)
        else:
            out += [f" same => n(menu),Background({ansage(ivr)})",
                    f" same => n,WaitExten({int(ivr.get('timeout', 5))})"]
        for key, a in ivr["keys"].items():
            if a.get("action"):
                lines = aktion(a)
                out.append(f"exten => {key},1,{lines[0]}")
                out += [f" same => n,{l}" for l in lines[1:]]
        if ivr.get("direct"):
            # Durchwahl: nur die internen Rufnummern, keine beliebigen Ziele
            for num in durchwahl:
                if num not in ivr["keys"] or not ivr["keys"][num].get("action"):
                    lines = aktion({"action": "dial", "target": num})
                    out.append(f"exten => {num},1,{lines[0]}")
                    out += [f" same => n,{l}" for l in lines[1:]]
        else:
            # erkannte Namen ohne Durchwahl: eigene Zeile n<Nummer>, Tasten erreichen sie nicht
            for ext in sorted({e for e in ziele.values() if e.startswith("n")}):
                lines = aktion({"action": "dial", "target": ext[1:]})
                out.append(f"exten => {ext},1,{lines[0]}")
                out += [f" same => n,{l}" for l in lines[1:]]
        repeats = int(ivr.get("repeats", 2))
        # „ungültig“ in der Stimme des Menüs, wenn der Satz da ist (sonst wie bisher die Asterisk-Ansage)
        unguelt = satz(ivr, "u", "") if satz else None
        for ex, act, pre in (("t", ivr.get("on_timeout") or {}, None),
                             ("i", ivr.get("on_invalid") or {}, f"Playback({unguelt or 'invalid'})")):
            out.append(f"exten => {ex},1,Set(IVR_TRY=$[${{IVR_TRY}} + 1])")
            if ziele:
                # Sitzung vor jeder Wiederholung und vor dem Ende abbauen: War der Dienst inzwischen weg, versucht
                # der nächste Durchgang SpeechCreate neu und fällt auf „ohne Erkennung“ zurück, statt mit toter
                # Sitzung sofort alle Wiederholungen zu verbrauchen. 0 (Dienst nicht erreichbar) bleibt stehen.
                out += [' same => n,ExecIf($["${IVR_SPRACHE}" = "1"]?SpeechDestroy())',
                        ' same => n,ExecIf($["${IVR_SPRACHE}" = "1"]?Set(IVR_SPRACHE=))']
            if pre:
                out.append(f" same => n,{pre}")
            out.append(f" same => n,GotoIf($[${{IVR_TRY}} < {repeats}]?s,menu)")
            if ziele:
                out.append(" same => n,Set(IVR_SPRACHE=)")
            out += [f" same => n,{l}" for l in aktion(act)]
    return out


def _hoeren(ivr: dict, ziele: dict[str, str], ansage: str, satz: Callable[[dict, str, str], str | None]) -> list[str]:
    """Ablauf von s ab der Marke menu mit Spracherkennung (Asterisk SpeechBackground, Dienst über AEAP).
    IVR_SPRACHE: leer = keine Sitzung, 1 = Sitzung offen, 0 = Dienst nicht erreichbar (Tasten wie ohne Erkennung).
    Tasten sammelt SpeechBackground selbst (Grammatik dtmf). Jedes Ergebnis springt nur auf eine vorhandene
    Zeile des Kontexts, sonst i."""
    ctx, timeout = f"ivr-{ivr['id']}", int(ivr.get("timeout", 5))
    exts = sorted(set(ziele.values()))
    # "Ich verbinde mit …" nur beim Durchstellen (Taste mit dial oder Name ohne eigene Taste), wie saetze()
    tasten = {k: a for k, a in ivr["keys"].items() if a.get("action")}
    v = [(e, p) for e in exts if (e not in tasten or tasten[e]["action"] == "dial") and (p := satz(ivr, "v", e))]
    f = [(e, p) for e in exts if (p := satz(ivr, "f", e))]
    zeilen = [
        f"Set(SPEECH_DTMF_MAXLEN={'' if ivr.get('direct') else 1})",
        # '#' beendet sonst die Eingabe; ist es eine Taste, beendet A (kommt praktisch nie). Immer setzen: die
        # Variable geht ins nächste Menü mit, leer schaltete das Ende per # ab
        f"Set(SPEECH_DTMF_TERMINATOR={'A' if '#' in tasten else '#'})",
        "Set(IVR_SPRACHE=)",
        '(menu)GotoIf($["${IVR_SPRACHE}" = "1"]?hoeren)',
        'GotoIf($["${IVR_SPRACHE}" = "0"]?ohne)',
        "SpeechCreate(sprache)",
        'GotoIf($["${ERROR}" = "1"]?aus)',
        "Set(IVR_SPRACHE=1)",
        # Länge wächst mit den Namen; Asterisks Puffer für Anwendungsdaten ist begrenzt (vermutlich ~8 KB):
        # bei Hunderten Anschlüssen und Gruppen mit Namen prüfen
        "(hoeren)Set(SPEECH_ENGINE(ziele)=" + "|".join(f"{w}:{e}" for w, e in sorted(ziele.items())) + ")",
        f"SpeechBackground({ansage},{timeout})",
        "GotoIf($[0${SPEECH(results)} = 0]?t,1)",
        # + gehört dazu: Mit CME heißen Namen n+49… (Rufnummer des DN), ohne + fand DIALPLAN_EXISTS sie nicht
        "Set(IVR_WAHL=${FILTER(0123456789*#n+,${SPEECH_TEXT(0)})})",
        f"GotoIf(${{DIALPLAN_EXISTS({ctx},${{IVR_WAHL}},1)}}?:i,1)",
        'GotoIf($["${SPEECH_GRAMMAR(0)}" = "dtmf"]?gehe)',
        f"GotoIf($[0${{SPEECH_SCORE(0)}} >= {SICHER}]?sicher)",
        "Set(IVR_FRAGE=)",
        *[f'ExecIf($["${{IVR_WAHL}}" = "{e}"]?Set(IVR_FRAGE={p}))' for e, p in f],
        'GotoIf($["${IVR_FRAGE}" = ""]?i,1)',
        "Set(SPEECH_ENGINE(ziele)=ja:1|nein:0)",
        f"SpeechBackground(${{IVR_FRAGE}},{timeout})",
        'GotoIf($["${SPEECH_TEXT(0)}" = "1"]?gehe:i,1)',
        "(sicher)NoOp(sicher)",
        *[f'ExecIf($["${{IVR_WAHL}}" = "{e}"]?Playback({p}))' for e, p in v],
        "(gehe)SpeechDestroy()",
        "Set(IVR_SPRACHE=)",
        "Goto(${IVR_WAHL},1)",
        "(aus)Set(IVR_SPRACHE=0)",
        f"(ohne)Background({ansage})",
        f"WaitExten({timeout})"]
    # "(marke)Befehl" -> " same => n(marke),Befehl"
    return [re.sub(r"^(?:\((\w+)\))?", lambda x: f" same => n({x[1]})," if x[1] else " same => n,", z, count=1)
            for z in zeilen]


def _stille_wav(sekunden: float = 1.0) -> bytes:
    """Stille, 16 bit mono 22050 Hz (Ersatz für die Sprachausgabe in Tests)."""
    rate = 22050
    n = int(rate * sekunden)
    daten = b"\x00\x00" * n
    return (b"RIFF" + struct.pack("<I", 36 + len(daten)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
            + b"data" + struct.pack("<I", len(daten)) + daten)


class Sprache:
    """Sprachausgabe mit Piper; Stimmen liegen im Ordner `stimmen`."""

    def __init__(self, stimmen: Path, gemini=None):
        """gemini: Funktion, die den Schlüssel für Gemini liefert (oder None)"""
        self.stimmen = stimmen
        self._gemini = gemini or (lambda: None)
        self._lock = threading.Lock()
        self._cache: dict = {}

    @staticmethod
    def _ersatz() -> float:
        """MENUE_SPRACHE_ERSATZ = Sekunden Stille statt Piper (Tests ohne Internet), sonst 0. Die Testanlage nimmt
        mehr als 1 s, damit Sprechen während der Ansage sie hörbar früher abbricht."""
        try:
            return max(0.0, float(os.environ.get("MENUE_SPRACHE_ERSATZ") or 0))
        except ValueError:
            return 0.0

    def _verfuegbar(self) -> bool:
        if self._ersatz():
            return True
        try:
            import piper  # noqa: F401
            return True
        except ImportError:
            return False

    def info(self) -> dict:
        voices = [{"id": v, "label": label, "installed": (self.stimmen / f"{v}.onnx").exists()}
                  for v, label in STIMMEN.items()]
        if self._gemini():
            voices += [{"id": v, "label": label, "installed": True} for v, label in GEMINI_STIMMEN.items()]
        return {"available": self._verfuegbar(), "voices": voices}

    def eingabe(self, body: dict) -> tuple[str, str, float]:
        text = " ".join(str(body.get("text") or "").split())
        if not text:
            raise MenueFehler("Text fehlt.")
        if len(text) > 1500:
            raise MenueFehler("Höchstens 1500 Zeichen.")
        voice = str(body.get("voice") or "de_DE-thorsten-medium")
        if voice not in STIMMEN and voice not in GEMINI_STIMMEN:
            raise MenueFehler("Unbekannte Stimme.")
        try:
            speed = float(body.get("speed") or 1.0)
        except ValueError:
            raise MenueFehler("Ungültiges Tempo.")
        if not 0.7 <= speed <= 1.4:
            raise MenueFehler("Tempo zwischen 0,7 und 1,4.")
        return text, voice, round(speed, 2)

    def saetze(self, texte: dict[str, str], tts: dict | None) -> dict[str, bytes]:
        """Sätze (Dateiname -> Text) mit Stimme und Tempo der Ansage vorlesen, als WAV für Asterisk"""
        out = {}
        for datei, t in texte.items():
            st = satz_stempel(t, tts)
            text, voice, speed = self.eingabe(st)
            wav = self.vorlesen(text, voice, speed)
            if self._ersatz():
                wav = _stille_wav()          # Sätze sind kurz: 1 s, auch wenn die Ansage länger still ist
            out[datei] = self.fuer_telefon(wav)
        return out

    def fuer_telefon(self, raw: bytes) -> bytes:
        """Beliebige Audiodatei -> WAV 8 kHz mono 16 bit (fuer Asterisk), Lautstaerke angeglichen."""
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise MenueFehler("ffmpeg fehlt auf dem Server.")
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "in", Path(tmp) / "out.wav"
            src.write_bytes(raw)
            r = subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(src), "-t", "300", "-ac", "1", "-ar", "8000",
                                "-c:a", "pcm_s16le", "-af", "loudnorm=I=-18:TP=-2", str(dst)],
                               capture_output=True, timeout=120)
            if r.returncode != 0 or not dst.exists():
                raise MenueFehler("Die Datei konnte nicht umgewandelt werden: " +
                                  r.stderr.decode(errors="replace")[-300:])
            return dst.read_bytes()

    def _vorlesen_gemini(self, text: str, stimme: str, speed: float, geduld: bool, stil: str = GEMINI_STIL) -> bytes:
        """WAV 24 kHz von Google. Fehler nennen nie den Schlüssel. Google erlaubt je nach Tarif nur wenige Anfragen je Minute
        (Dezember 2026, Tier 1: 10, am Tag 100); geduld wartet das ab, für Abläufe im Hintergrund."""
        import base64
        import requests
        key = self._gemini()
        if not key:
            raise MenueFehler("Für diese Stimme fehlt der Schlüssel für Gemini (Einstellungen des KI-Assistenten).")
        stil += (", etwas schneller" if speed > 1.05 else ", etwas langsamer" if speed < 0.95 else "")
        body = {"model": GEMINI_MODELL, "response_format": {"type": "audio"},
                "input": [{"type": "user_input", "content": [{"type": "text", "text": text,
                           "annotations": [{"type": "speech_metadata", "style": stil}]}]}],
                "generation_config": {"speech_config": [{"voice": stimme}]}}
        versuche = 8 if geduld else 3
        for versuch in range(versuche):
            try:
                r = requests.post(GEMINI_URL, json=body, headers={"x-goog-api-key": key}, timeout=60)
            except requests.RequestException as e:
                raise MenueFehler(f"Google ist nicht erreichbar ({type(e).__name__}).") from None
            if r.status_code not in (429, 500, 503) or versuch == versuche - 1:
                break
            warten = r.headers.get("Retry-After", "")
            if warten.isdigit() and int(warten) > 90:        # Tagesgrenze: Warten hilft nicht
                break
            time.sleep(min(int(warten), 90) + 1 if geduld and warten.isdigit() else 3 * (versuch + 1))
        if r.status_code == 429:
            raise MenueFehler("Google nimmt gerade keine weiteren Ansagen an (Grenze je Minute oder Tag).")
        if r.status_code != 200:
            raise MenueFehler(f"Google hat die Ansage abgelehnt (HTTP {r.status_code}).")
        try:
            ton = [c["data"] for s in r.json()["steps"] for c in s.get("content") or [] if c.get("type") == "audio"]
            return base64.b64decode(ton[-1])
        except (ValueError, KeyError, IndexError, TypeError):
            raise MenueFehler("Google hat keine Ansage geliefert.") from None

    def vorlesen(self, text: str, voice: str, speed: float, geduld: bool = False, stil: str = GEMINI_STIL) -> bytes:
        """Text mit Piper vorlesen; die Stimme wird beim ersten Mal heruntergeladen (60-110 MB). stil: nur für Gemini."""
        if sekunden := self._ersatz():
            return _stille_wav(sekunden)
        if voice in GEMINI_STIMMEN:
            return self._vorlesen_gemini(text, voice.removeprefix(GEMINI), speed, geduld, stil)
        try:
            import wave
            from piper import PiperVoice, SynthesisConfig
            from piper.download_voices import download_voice
        except ImportError:
            raise MenueFehler("Die Sprachausgabe (piper-tts) ist auf dem Server nicht installiert.")
        tts_dir = self.stimmen
        with self._lock:
            model = tts_dir / f"{voice}.onnx"
            if not model.exists() or not model.with_suffix(".onnx.json").exists():
                tts_dir.mkdir(parents=True, exist_ok=True)
                part = Path(tempfile.mkdtemp(dir=tts_dir, prefix=".dl-"))
                try:
                    download_voice(voice, part)
                    for f in part.iterdir():
                        f.replace(tts_dir / f.name)
                except Exception as e:
                    raise MenueFehler(f"Die Stimme konnte nicht geladen werden: {type(e).__name__}: {e}")
                finally:
                    shutil.rmtree(part, ignore_errors=True)
            if voice not in self._cache:
                self._cache.clear()      # nur eine Stimme im Speicher halten
                self._cache[voice] = PiperVoice.load(str(model))
            pv = self._cache[voice]
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "tts.wav"
                with wave.open(str(out), "wb") as w:
                    pv.synthesize_wav(text, w, syn_config=SynthesisConfig(length_scale=1.0 / speed))
                return out.read_bytes()
