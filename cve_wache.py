"""cve_wache.py - Mail an den Administrator bei schwerwiegenden Sicherheitslücken in Asterisk und Kamailio

Einmal am Tag (TAKT) holt telrise die Sicherheitsmeldungen der beiden Projekte bei GitHub (QUELLEN, ohne Anmeldung, gesendet
wird nichts außer der Anfrage) und vergleicht sie mit den Versionen, die gerade laufen: Asterisk über AMI, Kamailio über
JSON-RPC (core.version). Gemeldet wird nur, was die laufende Version betrifft und als „high“ oder „critical“ eingestuft ist:
eine Mail je neuer Meldung (Empfänger wie bei den übrigen Ausfällen, push_zentrale.empfaenger) und eine Zeile auf der
Statusseite, solange die Lücke offen ist. Abschalten: TELRISE_CVE_PRUEFUNG=aus.

Betroffen (betroffen): Nennt die Meldung eine korrigierte Version im Zweig der laufenden (Asterisk 22.x, Kamailio 6.0.x),
entscheidet allein der Vergleich damit. Sonst gelten die genannten Bereiche („>= 21.0.0, < 21.12.3“); Bereiche der
Certified-Ausgaben zählen nicht. Lässt sich ein Bereich nicht lesen, gilt die Meldung als möglicherweise zutreffend.
Einträge zur Bau-Umgebung eines Projekts (ecosystem „ci“, ohne Version) betreffen das Programm nicht und zählen nie.

Der Stand liegt als Datei statt in der DB (wie plattenplatz.py): Der Server in Bereitschaft darf die DB nicht ändern.
Bei zwei Servern schickt nur der aktive die Mail. Der andere prüft für seine Statusseite mit und merkt sich das Gefundene als
gemeldet, sonst käme dieselbe Mail nach dem Umschalten noch einmal.

  python3 cve_wache.py Asterisk=20.6.0 Kamailio=6.0.1     zeigt, was für diese Versionen gemeldet würde"""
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

log = logging.getLogger("telrise.cve_wache")

# zweig: so viele Stellen der Version bilden den Zweig, in dem ein Projekt Korrekturen nachliefert
QUELLEN = (
    {"name": "Asterisk", "repo": "asterisk/asterisk", "zweig": 1},
    {"name": "Kamailio", "repo": "kamailio/kamailio", "zweig": 2},
)
STUFEN = ("high", "critical")
TAKT = 24 * 3600
NACH_FEHLER = 3600
SEITEN = 5                      # je 100 Meldungen
ZEITLIMIT = 20
API = "https://api.github.com/repos/{0}/security-advisories?per_page=100&state=published"

_VERSION = re.compile(r"\d+(?:\.\d+)+")
_BEDINGUNG = re.compile(r"^(<=|>=|<|>|=|==)?\s*v?(\d+(?:\.\d+)*)$")


def zahlen(version: str) -> tuple[int, ...] | None:
    m = _VERSION.search(version or "")
    return tuple(int(x) for x in m[0].split(".")) if m else None


def _korrigiert(eintraege: list[dict]) -> list[tuple[int, ...]]:
    """Korrigierte Versionen aller Einträge, ohne Certified-Ausgaben („20.7-cert11“)"""
    aus = []
    for e in eintraege:
        for m in re.finditer(r"(?<![\w.-])v?(\d+(?:\.\d+)+)(?![\w.]|-cert)", str(e.get("patched_versions") or "")):
            aus.append(tuple(int(x) for x in m[1].split(".")))
    return aus


def _bereich(text: str, v: tuple[int, ...]) -> bool | None:
    """Trifft der Bereich („>= 21.0.0, < 21.12.3“) die Version? None: nicht lesbar. Certified zählt nicht (False)."""
    if "cert" in text.lower():
        return False
    teile = [t.strip() for t in text.split(",") if t.strip()]
    if not teile:
        return None
    for t in teile:
        m = _BEDINGUNG.match(t)
        if not m:
            return None
        w = tuple(int(x) for x in m[2].split("."))
        op = m[1] or "="
        if not {"<": v < w, "<=": v <= w, ">": v > w, ">=": v >= w, "=": v == w, "==": v == w}[op]:
            return False
    return True


def betroffen(version: str, eintraege: list[dict], zweig: int) -> bool | None:
    """True/False, None = nicht zu entscheiden (wird als möglicherweise betroffen gemeldet)"""
    v = zahlen(version)
    if v is None:
        return None
    gleiche = [k for k in _korrigiert(eintraege) if k[:zweig] == v[:zweig]]
    if gleiche:
        return v < min(gleiche)
    offen = False
    for e in eintraege:
        r = _bereich(str(e.get("vulnerable_version_range") or ""), v)
        if r:
            return True
        offen = offen or r is None
    return None if offen or not eintraege else False


def nur_bau(e: dict) -> bool:
    """Eintrag zur Bau-Umgebung des Projekts bei GitHub statt zum Programm: ecosystem „ci“ und nirgends eine Version"""
    paket = e.get("package")
    return (isinstance(paket, dict) and str(paket.get("ecosystem") or "").strip().lower() == "ci"
            and not re.search(r"\d", f"{e.get('vulnerable_version_range') or ''}{e.get('patched_versions') or ''}"))


def auswerten(name: str, version: str, zweig: int, meldungen: list) -> list[dict]:
    """Schwerwiegende Meldungen, die diese Version betreffen (neueste zuerst)"""
    treffer = []
    for m in meldungen:
        if not isinstance(m, dict) or str(m.get("severity", "")).lower() not in STUFEN or m.get("withdrawn_at"):
            continue
        eintraege = [e for e in (m.get("vulnerabilities") or []) if isinstance(e, dict)]
        if eintraege and all(nur_bau(e) for e in eintraege):
            continue
        b = betroffen(version, eintraege, zweig)
        if b is False:
            continue
        v = zahlen(version) or ()
        gleiche = sorted(k for k in _korrigiert(eintraege) if k[:zweig] == v[:zweig])
        andere = sorted(k for k in _korrigiert(eintraege) if k > v)
        fix = gleiche[:1] or andere[:1]
        treffer.append({"komponente": name, "version": version, "id": str(m.get("ghsa_id") or m.get("cve_id") or ""),
                        "cve": str(m.get("cve_id") or ""), "stufe": str(m.get("severity")).lower(),
                        "titel": " ".join(str(m.get("summary") or "").split())[:200],
                        "behoben": ".".join(str(x) for x in fix[0]) if fix else "", "sicher": b is True,
                        "url": str(m.get("html_url") or ""), "datum": str(m.get("published_at") or "")[:10]})
    return sorted((t for t in treffer if t["id"]), key=lambda t: t["datum"], reverse=True)


def abruf(repo: str) -> list:
    """Alle veröffentlichten Sicherheitsmeldungen eines Projekts (höchstens SEITEN Seiten); OSError/ValueError bei Fehlern"""
    url, aus = API.format(repo), []
    for _ in range(SEITEN):
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "telrise"})
        with urllib.request.urlopen(req, timeout=ZEITLIMIT) as r:
            seite = json.loads(r.read(20_000_000))
            weiter = re.search(r'<([^>]+)>;\s*rel="next"', r.headers.get("Link", "") or "")
        if not isinstance(seite, list):
            raise ValueError("unerwartete Antwort")
        aus += seite
        if not weiter or not weiter[1].startswith("https://api.github.com/"):
            break
        url = weiter[1]
    return aus


def version_asterisk() -> str:
    import anlage_asterisk
    ami = anlage_asterisk.ami_verbindung()
    if ami is None:
        return ""
    m = re.search(r"Asterisk (?:certified[/-])?(\d+(?:\.\d+)+)", ami.command("core show version"))
    return m[1] if m else ""


def version_kamailio() -> str:
    import standort_status
    body = json.dumps({"jsonrpc": "2.0", "method": "core.version", "id": 1}).encode()
    req = urllib.request.Request(standort_status.rpc_url(), body, standort_status.rpc_kopf())
    with urllib.request.urlopen(req, timeout=5) as r:
        j = json.loads(r.read(100_000))
    m = re.search(r"kamailio (\d+(?:\.\d+)+)", str(j.get("result", "")) if isinstance(j, dict) else "")
    return m[1] if m else ""


VERSIONEN = {"Asterisk": version_asterisk, "Kamailio": version_kamailio}


def _senden(to, betreff, text):
    import jitsi
    jitsi.send_mail(to, betreff, text)


class Wache:
    def __init__(self, db, ordner: Path, senden=_senden, abruf=abruf, versionen=None, bereitschaft=lambda: False):
        self.db, self.ordner, self.senden, self.abruf = db, Path(ordner), senden, abruf
        self.bereitschaft = bereitschaft
        self.versionen = VERSIONEN if versionen is None else versionen
        self._datei = self.ordner / "cve_wache.json"
        self._lock = threading.Lock()
        self._ohne_mail = False
        self._z: dict = {"zeit": None, "treffer": [], "versionen": {}, "fehler": []}
        try:
            self.gemeldet = {str(x) for x in json.loads(self._datei.read_text())["gemeldet"]}
        except (OSError, ValueError, KeyError, TypeError):
            self.gemeldet = set()

    def zustand(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._z))

    def _merken(self, ids: set) -> None:
        self.gemeldet = set(ids)
        tmp = self._datei.with_name(".cve_wache.json.tmp")
        try:
            tmp.write_text(json.dumps({"gemeldet": sorted(ids)}))
            tmp.replace(self._datei)
        except OSError as e:
            log.warning("cve_wache.json nicht geschrieben: %s", e)

    def pruefen(self, jetzt: float | None = None) -> bool:
        """Ein Durchlauf. False: mindestens eine Komponente ließ sich nicht prüfen (bald noch einmal)."""
        jetzt = time.time() if jetzt is None else jetzt
        treffer, versionen, fehler, geprueft = [], {}, [], set()
        for q in QUELLEN:
            try:
                v = self.versionen[q["name"]]()
            except Exception as e:                  # noqa: BLE001 – Dienst läuft (noch) nicht
                v = ""
                log.info("Version von %s nicht lesbar: %s", q["name"], e)
            if not v:
                fehler.append(f"Version von {q['name']} nicht lesbar")
                continue
            versionen[q["name"]] = v
            try:
                meldungen = self.abruf(q["repo"])
            except (OSError, ValueError) as e:
                log.info("Sicherheitsmeldungen zu %s nicht abrufbar: %s", q["name"], e)
                fehler.append(f"Sicherheitsmeldungen zu {q['name']} nicht abrufbar")
                continue
            geprueft.add(q["name"])
            treffer += auswerten(q["name"], v, q["zweig"], meldungen)
        with self._lock:
            # was sich diesmal nicht prüfen ließ, bleibt mit dem letzten Stand stehen
            alt = [t for t in self._z["treffer"] if t["komponente"] not in geprueft]
            self._z = {"zeit": jetzt if geprueft else self._z["zeit"], "treffer": treffer + alt,
                       "versionen": {**self._z["versionen"], **versionen}, "fehler": fehler}
            alle = list(self._z["treffer"])
        offen = {t["id"] for t in alle}
        neu = [t for t in treffer if t["id"] not in self.gemeldet]
        if neu and (self.bereitschaft() or self._melden(neu)):
            self._merken((self.gemeldet & offen) | {t["id"] for t in neu})
        elif not neu and self.gemeldet - offen and len(geprueft) == len(QUELLEN):
            self._merken(self.gemeldet & offen)     # behoben: bei einem Rückschritt wieder melden
        return not fehler

    def _melden(self, neu: list[dict]) -> bool:
        import push_zentrale
        an = push_zentrale.empfaenger(self.db)
        if not an or not os.environ.get("VM_SMTP_HOST", "").strip() or not os.environ.get("VM_SMTP_USER", "").strip():
            if not self._ohne_mail:
                log.warning("%d schwerwiegende Sicherheitslücke(n), aber E-Mail-Versand oder Empfänger fehlt", len(neu))
                self._ohne_mail = True
            return False
        server = os.environ.get("SIP_GW_NAME", "").strip() or "Telrise"
        zeilen = []
        for t in neu[:30]:
            kennung = t["cve"] or t["id"]
            stufe = "kritisch" if t["stufe"] == "critical" else "hoch"
            zeilen.append(f"{t['komponente']} {t['version']}: {kennung} ({stufe})\n  {t['titel']}\n" +
                          (f"  Behoben ab {t['behoben']}.\n" if t["behoben"] else "") +
                          ("" if t["sicher"] else "  Ob diese Version betroffen ist, ließ sich nicht sicher feststellen.\n") +
                          f"  {t['url']}\n")
        if len(neu) > 30:
            zeilen.append(f"… und {len(neu) - 30} weitere, alle auf der Statusseite.\n")
        text = (f"Für die Telefonanlage {server} sind neue schwerwiegende Sicherheitslücken bekannt:\n\n" + "\n".join(zeilen) +
                "\nAbhilfe: Update von Telrise einspielen (Dienste und Updates), sobald eine Version mit der Korrektur "
                "bereitsteht.\n")
        try:
            self.senden([an], f"Telefonanlage {server}: {len(neu)} schwerwiegende Sicherheitslücke(n)", text)
        except Exception as e:                      # noqa: BLE001 – SMTP weg: beim nächsten Takt noch einmal
            log.warning("Mail zu Sicherheitslücken nicht gesendet: %s", e)
            return False
        log.info("%d schwerwiegende Sicherheitslücke(n) per Mail gemeldet", len(neu))
        return True

    def starten(self) -> None:
        threading.Thread(target=self._schleife, name="cve-wache", daemon=True).start()

    def _schleife(self) -> None:
        time.sleep(120)                             # Asterisk und Kamailio erst starten lassen
        while True:
            ok = False
            try:
                ok = self.pruefen()
            except Exception:                       # noqa: BLE001
                log.exception("Prüfung auf Sicherheitslücken")
            time.sleep(TAKT if ok else NACH_FEHLER)


def aktiv() -> bool:
    return os.environ.get("TELRISE_CVE_PRUEFUNG", "").strip().lower() not in ("aus", "off", "0", "false", "nein")


def register(app, cfgdir: Path, an=None) -> Wache | None:
    """Startet die Prüfung (nur ohne Demo, aus anlage_asterisk.register); app.config["CVE_WACHE"] für die Statusseite"""
    if not aktiv():
        return None
    from db import open_db
    wache = Wache(open_db(cfgdir), cfgdir, bereitschaft=lambda: bool(getattr(getattr(an, "redundanz", None), "passiv", False)))
    app.config["CVE_WACHE"] = wache
    wache.starten()
    return wache


if __name__ == "__main__":
    import sys
    for arg in sys.argv[1:]:
        komponente, _, version = arg.partition("=")
        q = next((x for x in QUELLEN if x["name"].lower() == komponente.lower()), None)
        if q is None or not zahlen(version):
            sys.exit(f"unbekannt: {arg} (erwartet z. B. Asterisk=22.12.0)")
        gefunden = auswerten(q["name"], version, q["zweig"], abruf(q["repo"]))
        print(f"{q['name']} {version}: {len(gefunden)} schwerwiegende Meldung(en)")
        for t in gefunden:
            print(f"  {t['datum']} {t['cve'] or t['id']} {t['stufe']}{'' if t['sicher'] else ' (unsicher)'}"
                  f"{' behoben ab ' + t['behoben'] if t['behoben'] else ''}: {t['titel'][:90]}")
