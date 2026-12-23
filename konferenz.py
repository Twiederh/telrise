"""Gemeinsamer Kern der Konferenzräume (Asterisk ConfBridge), mit und ohne CME.

Prüfung der Einstellungen, ConfBridge-Profile, Kontext [conf-<id>] und die
Auswertung von `confbridge list`. features.py (mit CME) und waehlplan.py
(ohne CME) benutzen ihn, die Ausgabe mit CME bleibt Zeichen für Zeichen gleich
(tests/daten/konferenz-cme-vorher.*).
"""
from __future__ import annotations

import re
from typing import Callable

RE_PIN = re.compile(r"^[0-9]{3,8}$")


class KonferenzFehler(ValueError):
    pass


def einstellungen(b: dict, musik: set[str]) -> dict:
    """PIN, Moderator-PIN, Höchstzahl, Wartemusik und Ansage aus einer Eingabe prüfen."""
    pin, mpin = str(b.get("pin") or "").strip(), str(b.get("mpin") or "").strip()
    for p, was in ((pin, "PIN"), (mpin, "Moderator-PIN")):
        if p and not RE_PIN.match(p):
            raise KonferenzFehler(f"{was}: 3–8 Ziffern.")
    if pin and pin == mpin:
        raise KonferenzFehler("PIN und Moderator-PIN müssen verschieden sein.")
    mx = str(b.get("max") or "").strip()
    if mx and (not mx.isdigit() or not 2 <= int(mx) <= 50):
        raise KonferenzFehler("Höchstens 2–50 Teilnehmer (oder leer lassen).")
    mus = str(b.get("music") or "")
    if mus and mus not in musik:
        raise KonferenzFehler("Unbekannte Wartemusik.")
    return {"pin": pin, "mpin": mpin, "max": int(mx) if mx else 0, "music": mus,
            "announce": bool(b.get("announce", True))}


def profile(r: dict, klasse: Callable[[str], str], aufnahme: tuple[str, str] | None = None) -> str:
    """ConfBridge-Profile (Brücke, Teilnehmer, Moderator) eines Raums.

    aufnahme (nur ohne CME) = (Ordner, Skript): Die Brücke zeichnet auf. Geprüft mit Asterisk 20.6 (Testanlage, Ablauf R7):
    ConfBridge reicht record_command an MixMonitor weiter und hängt an record_file einen Zeitstempel an
    (konf-<id>-<epoch>.wav); ${MIXMONITOR_FILENAME} ist beim Aufruf die wirkliche Datei. Das Skript sucht sie sonst über den
    Namen konf-<id>*.wav."""
    i = r["id"]
    moh = ["music_on_hold_when_empty=yes", f"music_on_hold_class={klasse(r['music'])}"] if r.get("music") \
        else ["music_on_hold_when_empty=no"]
    ann = ["announce_user_count=yes", "announce_only_user=yes"] if r.get("announce", True) \
        else ["quiet=yes"]
    out = [f"; {r['name']}", f"[telrise-{i}-bridge]", "type=bridge"]
    if r.get("max"):
        out.append(f"max_members={int(r['max'])}")
    if aufnahme:
        ordner, skript = aufnahme
        out += ["record_conference=yes", f"record_file={ordner}/konf-{i}.wav",
                f"record_command={skript} 'konf-{i}' 'conf' '' '{_ziffern(r.get('number'))}' '' '${{MIXMONITOR_FILENAME}}'"]
    out += ["", f"[telrise-{i}-user]", "type=user", "dsp_drop_silence=yes", *moh, *ann]
    if r.get("mpin"):
        out += ["wait_marked=yes", "end_marked=yes"]
    out += ["", f"[telrise-{i}-admin]", "type=user", "admin=yes", "marked=yes", "dsp_drop_silence=yes", *moh, *ann, ""]
    return "\n".join(out)


def _ziffern(wert) -> str:
    return re.sub(r"[^0-9+]", "", str(wert or ""))


def kontext(r: dict, hinweis: str | None = None, vorher: list[str] | None = None) -> list[str]:
    """Zeilen des Kontexts [conf-<id>] (beginnt mit Leerzeile und Namen). hinweis (nur ohne CME) = Ansage ohne Endung, die
    vor dem Betreten läuft, wenn der Raum aufgezeichnet wird. vorher (nur ohne CME) = Anwendungen nach dem Annehmen, vor
    Ansage und PIN (Ende der Aufnahme einer Leitung)."""
    i = r["id"]
    user = f"ConfBridge(telrise-{i},telrise-{i}-bridge,telrise-{i}-user,telrise-user-menu)"
    admin = f"ConfBridge(telrise-{i},telrise-{i}-bridge,telrise-{i}-admin,telrise-admin-menu)"
    out = ["", f"; {r['name']}", f"[conf-{i}]",
           "exten => s,1,Answer()",
           " same => n,Wait(0.5)"]
    out += [f" same => n,{x}" for x in vorher or []]
    if hinweis:
        out.append(f" same => n,Playback({hinweis})")
    if not r.get("pin") and not r.get("mpin"):
        return out + [f" same => n,{user}", " same => n,Hangup()"]
    out += [" same => n,Set(CTRY=0)",
            " same => n(pin),Read(CPIN,conf-getpin,8,,1,10)"]
    if r.get("mpin"):
        out.append(f' same => n,GotoIf($["${{CPIN}}" = "{r["mpin"]}"]?admin)')
    out.append(f' same => n,GotoIf($["${{CPIN}}" = "{r.get("pin", "")}"]?user)')
    return out + [" same => n,Set(CTRY=$[${CTRY} + 1])",
                  " same => n,Playback(conf-invalidpin)",
                  " same => n,GotoIf($[${CTRY} < 3]?pin)",
                  " same => n,Playback(vm-goodbye)",
                  " same => n,Hangup()",
                  f" same => n(user),{user}",
                  " same => n,Hangup()",
                  f" same => n(admin),{admin}",
                  " same => n,Hangup()"]


def teilnehmer(ausgabe: str) -> dict[str, int]:
    """Teilnehmer je Raum aus der Ausgabe von `confbridge list`."""
    res = {}
    for line in ausgabe.splitlines():
        m = re.match(r"^(telrise-\d+)\s+(\d+)", line.strip())
        if m:
            res[m.group(1)] = int(m.group(2))
    return res
