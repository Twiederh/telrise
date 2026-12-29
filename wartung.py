"""Zeitgesteuerte Wartung im Dienste-Agent: Sicherung auf eine SMB-Freigabe und automatische Updates, jeweils in
einem Zeitfenster an gewählten Wochentagen. Einstellungen und Stand in <ziel>/agent/wartung.json (0600, nur root;
enthält das Kennwort der Freigabe und das Kennwort für Sicherungen, die nie in einer Antwort stehen).
Mit dem „Kennwort für Sicherungen“ (archiv_kennwort) gehen Kopien auf die Freigabe und Downloads verschlüsselt hinaus
(sicherung_krypto.py, Endung .tar.gz.tse); die örtlichen Sicherungen für „Zurück“ bleiben, wie sie sind (0600, root).
Maßgeblich ist das Dokument „wartung“ in der Datenbank von telrise (wartung_gemeinsam.py), bei zwei Servern für beide.

Ablauf je Minute (Thread im Agent):
- Sicherung: im Fenster einmal je Fenster-Tag ein Auftrag „sicherung_smb“ (Sicherung wie „Jetzt sichern“, dann
  Kopie auf die Freigabe, dort die ältesten über „behalten“ löschen). Scheitert es, im selben Fenster nach 15 min neu.
- Update: im Fenster, wenn es auf dem Branch der Updates eine neuere Version gibt und Asterisk kein Gespräch hat,
  ein normaler Update-Auftrag (der sichert vorher selbst). Gespräche bis zum Fensterende: kein Update an dem Tag.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import traceback
from datetime import datetime, timedelta

import sicherung_krypto

ZEIT = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
TAGE = range(7)                                     # 0 = Montag
STANDARD = {
    "sicherung": {"an": False, "tage": [0, 1, 2, 3, 4, 5, 6], "von": "02:00", "bis": "04:00",
                  "ziel": "", "benutzer": "", "kennwort": "", "behalten": 14, "archiv_kennwort": ""},
    "update": {"an": False, "tage": [1, 2, 3, 4], "von": "03:00", "bis": "05:00"},
}
WIEDERHOLEN = 900          # s nach einer gescheiterten Sicherung im selben Fenster
TAKT = 60
TEIL = ".teil"
ARCHIV_MIN = 8             # Zeichen im Kennwort für Sicherungen
VERSATZ_HAUPT = 1800       # s: bei zwei Servern aktualisiert erst der Zweitserver, der Hauptserver frühestens danach


def ziel_zerlegen(ziel: str):
    r"""\\server\freigabe\ordner oder //server/freigabe/ordner → (server, UNC-Pfad ohne Endstrich)"""
    t = (ziel or "").strip().replace("/", "\\")
    m = re.fullmatch(r"\\\\([A-Za-z0-9.\-\[\]:]+)\\([^\\]+)((?:\\[^\\]+)*)\\?", t)
    if not m:
        raise ValueError("Ziel bitte als \\\\server\\freigabe\\ordner angeben.")
    return m[1], f"\\\\{m[1]}\\{m[2]}{m[3]}"


def pruefen(neu: dict, alt: dict) -> dict:
    """Eingaben der Oberfläche → gespeicherte Einstellungen; leeres Kennwort = unverändert. ValueError mit Text."""
    aus = {}
    for art in ("sicherung", "update"):
        e, a = neu.get(art) or {}, {**STANDARD[art], **(alt.get(art) or {})}
        if not isinstance(e, dict):
            raise ValueError("Ungültige Angaben")
        s = dict(a)
        s["an"] = bool(e.get("an", a["an"]))
        tage = e.get("tage", a["tage"])
        if not isinstance(tage, list) or not all(isinstance(t, int) and t in TAGE for t in tage):
            raise ValueError("Ungültige Wochentage")
        s["tage"] = sorted(set(tage))
        for k in ("von", "bis"):
            v = e.get(k, a[k])
            if not isinstance(v, str) or not ZEIT.fullmatch(v):
                raise ValueError("Zeiten bitte als HH:MM angeben.")
            s[k] = v
        if s["von"] == s["bis"]:
            raise ValueError("Beginn und Ende des Zeitfensters sind gleich.")
        if s["an"] and not s["tage"]:
            raise ValueError("Mindestens einen Wochentag wählen.")
        if art == "sicherung":
            s["ziel"] = str(e.get("ziel", a["ziel"]) or "").strip()
            s["benutzer"] = str(e.get("benutzer", a["benutzer"]) or "").strip()
            if e.get("kennwort"):
                s["kennwort"] = str(e["kennwort"])
            elif s["kennwort"] and a["ziel"] and s["ziel"] and \
                    ziel_zerlegen(s["ziel"])[0].lower() != ziel_zerlegen(a["ziel"])[0].lower():
                raise ValueError("Neuer Server für die Sicherung: Bitte auch das Kennwort neu eingeben.")
            if e.get("kennwort_loeschen"):
                s["kennwort"] = ""
            if e.get("archiv_kennwort"):
                s["archiv_kennwort"] = str(e["archiv_kennwort"])
                if not ARCHIV_MIN <= len(s["archiv_kennwort"]) <= 200:
                    raise ValueError("Kennwort für Sicherungen: 8 bis 200 Zeichen.")
            if e.get("archiv_kennwort_loeschen"):
                s["archiv_kennwort"] = ""
            try:
                s["behalten"] = int(e.get("behalten", a["behalten"]))
            except (TypeError, ValueError):
                raise ValueError("„Behalten“ muss eine Zahl sein.")
            if not 1 <= s["behalten"] <= 365:
                raise ValueError("„Behalten“: 1 bis 365 Sicherungen.")
            if s["ziel"] or s["an"]:
                ziel_zerlegen(s["ziel"])
            if len(s["benutzer"]) > 200 or len(s["kennwort"]) > 200:
                raise ValueError("Benutzer oder Kennwort zu lang.")
        aus[art] = s
    return aus


def fenster_beginn(einst: dict, jetzt: datetime):
    """Tag, an dem das gerade laufende Fenster begann (Fenster über Mitternacht zählen zum Starttag), sonst None."""
    von = datetime.strptime(einst["von"], "%H:%M").time()
    bis = datetime.strptime(einst["bis"], "%H:%M").time()
    t = jetzt.time()
    if von < bis:
        tag = jetzt.date() if von <= t < bis else None
    elif t >= von:
        tag = jetzt.date()
    elif t < bis:
        tag = jetzt.date() - timedelta(days=1)
    else:
        tag = None
    if tag is None or tag.weekday() not in einst["tage"]:
        return None
    return tag


class Wartung:
    def __init__(self, agent, jetzt=datetime.now, smb=None):
        self.ag = agent
        self.datei = agent.ordner / "wartung.json"
        self.jetzt = jetzt
        self.smb = smb                       # für Tests: Ersatz für das Modul smbclient
        self._sperre = threading.Lock()
        self._versuch = {}                   # art → monotonic des nächsten Versuchs

    # -- Speicher --------------------------------------------------------------------------------------------

    def laden(self) -> dict:
        try:
            d = json.loads(self.datei.read_text())
        except (OSError, ValueError):
            d = {}
        return d if isinstance(d, dict) else {}

    def _schreiben(self, d):
        tmp = self.datei.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, self.datei)

    def _stand(self, art, **werte):
        with self._sperre:
            d = self.laden()
            d.setdefault("stand", {}).setdefault(art, {}).update(werte)
            self._schreiben(d)

    def einstellungen(self) -> dict:
        d = self.laden()
        return {art: {**STANDARD[art], **(d.get(art) or {})} for art in ("sicherung", "update")}

    def fuer_oberflaeche(self) -> dict:
        e = self.einstellungen()
        s = dict(e["sicherung"])
        s["kennwort_gesetzt"] = bool(s.pop("kennwort", ""))
        s["archiv_kennwort_gesetzt"] = bool(s.pop("archiv_kennwort", ""))
        return {"sicherung": s, "update": e["update"], "stand": self.laden().get("stand", {}),
                "jetzt": self.jetzt().isoformat("T", "seconds")}

    def setzen(self, neu: dict) -> dict:
        with self._sperre:
            d = self.laden()
            geprueft = pruefen(neu, d)
            anders = any(d.get(art) != geprueft[art] for art in geprueft)
            if anders:                       # telrise schickt sie jede Minute (wartung_gemeinsam.py)
                d.update(geprueft)
                self._schreiben(d)
        if anders:
            self._versuch.clear()
        return self.fuer_oberflaeche()

    def archiv_kennwort(self) -> str:
        """Kennwort für Sicherungen; leer = Kopien und Downloads unverschlüsselt"""
        return self.einstellungen()["sicherung"].get("archiv_kennwort") or ""

    # -- SMB -------------------------------------------------------------------------------------------------

    def _smb(self):
        if self.smb is None:
            import smbclient           # smbprotocol, nur im Agent gebraucht
            self.smb = smbclient
        return self.smb

    def _verbinden(self, s):
        server, pfad = ziel_zerlegen(s["ziel"])
        smb = self._smb()
        if hasattr(smb, "reset_connection_cache"):      # sonst gilt nach einer Änderung noch die alte Anmeldung
            smb.reset_connection_cache()
        smb.register_session(server, username=s["benutzer"] or None, password=s["kennwort"] or None,
                             connection_timeout=20)
        smb.makedirs(pfad, exist_ok=True)
        return smb, pfad

    def smb_pruefen(self, neu: dict | None = None) -> str:
        """Schreibt und löscht eine Probedatei; Text für die Oberfläche, Fehler als Exception"""
        s = self.einstellungen()["sicherung"]
        if neu:
            s = pruefen({"sicherung": {**neu, "an": False}, "update": {}}, {"sicherung": s})["sicherung"]
        smb, pfad = self._verbinden(s)
        probe = f"{pfad}\\telrise-probe-{os.getpid()}.txt"
        with smb.open_file(probe, mode="wb") as f:
            f.write(b"telrise-anlage\n")
        smb.remove(probe)
        frei = ""
        try:
            st = smb.stat_volume(pfad)
            frei = f", frei {st.caller_available_size / 1073741824:.1f} GB".replace(".", ",")
        except Exception:  # noqa: BLE001 – nicht jeder Server meldet es
            pass
        return f"Freigabe erreichbar und beschreibbar{frei}."

    def praefix(self, name="telrise"):
        env = self.ag.env_lesen_aktuell()
        return name + "-" + re.sub(r"[^0-9A-Za-z]+", "-", env.get("HOST_IP") or "anlage") + "-"

    def _alte_umbenennen(self, aid, smb, pfad):
        """Kopien dieses Servers aus cme-web (cme-<IP>-…) heißen telrise-<IP>-…, sonst zählt „behalten“ sie nicht mit"""
        alt, neu = self.praefix("cme"), self.praefix()
        namen = set(smb.listdir(pfad))
        for n in sorted(namen):
            ziel = neu + n[len(alt):]
            if not n.startswith(alt) or not n.endswith(".tar.gz") or ziel in namen:
                continue
            try:
                smb.rename(f"{pfad}\\{n}", f"{pfad}\\{ziel}")
            except Exception as e:  # noqa: BLE001 – die neue Kopie liegt trotzdem
                self.ag._schritt(aid, f"{n} nicht umbenannt: {e}")

    def hochladen(self, aid, name):
        s = self.einstellungen()["sicherung"]
        smb, pfad = self._verbinden(s)
        geheim = s.get("archiv_kennwort") or ""
        ziel = f"{pfad}\\{self.praefix()}{name}" + (sicherung_krypto.ENDUNG if geheim else "")
        self.ag._schritt(aid, f"Kopie auf {s['ziel']}" + (", verschlüsselt" if geheim else ", unverschlüsselt"))
        quelle = self.ag.sicherungen / name
        with open(quelle, "rb") as q, smb.open_file(ziel + TEIL, mode="wb") as z:
            if geheim:
                for stueck in sicherung_krypto.verschluesselt(q.read, geheim):
                    z.write(stueck)
            else:
                while stueck := q.read(1 << 20):
                    z.write(stueck)
        try:
            smb.remove(ziel)
        except Exception:  # noqa: BLE001 – gibt es meist nicht
            pass
        smb.rename(ziel + TEIL, ziel)
        self._alte_umbenennen(aid, smb, pfad)
        alte = sorted(n for n in smb.listdir(pfad) if n.startswith(self.praefix())
                      and n.endswith((".tar.gz", ".tar.gz" + sicherung_krypto.ENDUNG)))
        for n in alte[:-s["behalten"]]:
            try:
                smb.remove(f"{pfad}\\{n}")
            except Exception as e:  # noqa: BLE001
                self.ag._schritt(aid, f"{n} nicht gelöscht: {e}")
        weg = max(0, len(alte) - s["behalten"])
        self.ag._schritt(aid, f"Auf der Freigabe {min(len(alte), s['behalten'])} Sicherungen" + (f", {weg} alte gelöscht" if weg else ""))
        return ziel

    # -- Zeitplan --------------------------------------------------------------------------------------------

    def schleife(self):
        while True:
            try:
                self.takt()
            except Exception:  # noqa: BLE001 – der Thread läuft weiter
                traceback.print_exc()
            time.sleep(TAKT)

    def _faellig(self, art, einst, stand):
        if not einst["an"]:
            return None
        tag = fenster_beginn(einst, self.jetzt())
        if tag is None or stand.get("erledigt") == tag.isoformat():
            return None
        if time.monotonic() < self._versuch.get(art, 0):
            return None
        return tag

    def takt(self):
        e, stand = self.einstellungen(), self.laden().get("stand", {})
        tag = self._faellig("sicherung", e["sicherung"], stand.get("sicherung", {}))
        if tag and e["sicherung"]["ziel"] and not self.ag.beschaeftigt():
            a = self.ag.auftrag_anlegen("sicherung_smb", geplant=True, fenster=tag.isoformat())
            self._versuch["sicherung"] = time.monotonic() + WIEDERHOLEN
            print(f"Wartung: geplante Sicherung (Auftrag {a['id']})", flush=True)
            return
        tag = self._faellig("update", e["update"], stand.get("update", {}))
        if tag and not self.ag.beschaeftigt():
            self._update(tag)

    def _update(self, tag):
        self._versuch["update"] = time.monotonic() + 300
        try:
            liste = self.ag.versionen_holen(frisch=True)
        except Exception as e:  # noqa: BLE001
            self._stand("update", zeit=self.jetzt().isoformat("T", "seconds"), ok=False, meldung=f"Versionen nicht abrufbar: {e}")
            return
        aktuell = self.ag.env_lesen_aktuell().get("IMAGE_TAG", "")
        if not liste or liste[0]["sha"] == aktuell:
            self._stand("update", erledigt=tag.isoformat(), zeit=self.jetzt().isoformat("T", "seconds"), ok=True,
                        meldung="Kein neueres Update.")
            return
        if liste[0]["sha"] in self.ag.verworfen():
            self._stand("update", erledigt=tag.isoformat(), zeit=self.jetzt().isoformat("T", "seconds"), ok=True,
                        meldung=f"Version {liste[0]['sha'][:7]} übersprungen: Sie ist gescheitert oder wurde zurückgenommen.")
            return
        if self.ag.rolle() == "haupt":
            von = datetime.combine(tag, datetime.strptime(self.einstellungen()["update"]["von"], "%H:%M").time())
            if (self.jetzt() - von).total_seconds() < VERSATZ_HAUPT:
                self._versuch["update"] = time.monotonic() + 60
                self._stand("update", zeit=self.jetzt().isoformat("T", "seconds"), ok=True,
                            meldung="Wartet: Hauptserver aktualisiert 30 min nach dem Zweitserver.")
                return
        n = self.ag.gespraeche()
        if n:
            self._versuch["update"] = time.monotonic() + 60
            self._stand("update", zeit=self.jetzt().isoformat("T", "seconds"), ok=True,
                        meldung=f"Wartet: {n} Gespräch(e) laufen.")
            return
        sha = liste[0]["sha"]
        status, antwort = self.ag._versionsauftrag("update", version=sha, geplant=True)
        if status != 202:
            self._stand("update", zeit=self.jetzt().isoformat("T", "seconds"), ok=False, meldung=antwort.get("fehler", ""))
            return
        self._stand("update", erledigt=tag.isoformat(), zeit=self.jetzt().isoformat("T", "seconds"), ok=True,
                    meldung=f"Update auf {sha[:7]} gestartet.", auftrag=antwort["auftrag"], version=sha)
        print(f"Wartung: geplantes Update auf {sha[:7]} (Auftrag {antwort['auftrag']})", flush=True)

    def sicherung_fertig(self, a, name, ziel, fehler=None):
        werte = {"zeit": self.jetzt().isoformat("T", "seconds"), "auftrag": a["id"], "ok": fehler is None,
                 "meldung": fehler or f"{name} auf der Freigabe."}
        if fehler is None and a.get("fenster"):
            werte["erledigt"] = a["fenster"]
        self._stand("sicherung", **werte)
