"""
modul.py - Module der Anlage ein- und ausschalten (Betrieb ohne CME)

Module ohne Container (voicemail, ansagemenue, konferenzen, telefonbuch, chat) stehen im DB-Dokument module als {"aus": [...]},
Standard an. „Aus“ filtert die Daten vor dem Wählplan (fuer_waehlplan), die Daten selbst bleiben. Module mit Container
(sprache, aufzeichnung, abschrift = agent.MODULE) schaltet der Dienste-Agent; telrise merkt sich seinen Stand in
container_an (beim Start, bei jedem GET /api/module und nach jedem Schalten). Fehlt der Stand noch, gelten sie wie in B1
als aus. Ohne Agent (Testanlage) gelten sie als an und sind nicht schaltbar.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import threading
import time
from pathlib import Path

from flask import abort, jsonify, request

import agent
import waehlplan

MB = 1048576
ZEITLIMIT_AGENT = 600       # s, PUT /module: der Agent holt dabei womöglich ein Image (whisper ist groß)
ABGLEICH_PAUSE = 60         # s zwischen zwei Versuchen, den Stand beim Start vom Agenten zu holen


def _modul(name: str, container: bool, speicher_mb: int = 0, platz_mb: int = 0, hinweis: str = "") -> dict:
    return {"name": name, "container": container,
            "bedarf": {"speicher_mb": speicher_mb, "platz_mb": platz_mb, "ports": [], "hinweis": hinweis}}


MODULE: dict[str, dict] = {
    "voicemail": _modul("Voicemail", False, hinweis="etwa 1 MB je Minute Nachricht"),
    "ansagemenue": _modul("Ansagemenü", False, hinweis="Ansagen je Menü unter 1 MB"),
    "konferenzen": _modul("Konferenzräume", False, hinweis="Rechenzeit je Teilnehmer"),
    "warteschlangen": _modul("Warteschlangen", False, hinweis="Wartemusik geht auch ohne"),
    "telefonbuch": _modul("Telefonbuch", False),
    "chat": _modul("Chat", False, hinweis="Nachrichten zwischen den Apps"),
    "fax": _modul("Fax", False, hinweis="empfangene und gesendete Faxe als PDF"),
    "jitsi": _modul("Jitsi", False, hinweis="Telefon in Jitsi-Räume (Jigasi im LAN)"),
    "sprache": _modul("Spracherkennung", True, 300, 150),
    "aufzeichnung": _modul("Aufzeichnung", True, 100, 0, "etwa 0,5 MB je Gesprächsminute"),
    "abschrift": _modul("Abschrift", True, 1500, 3000, "2 Prozessorkerne"),
    "cisco": _modul("Cisco-Telefone", True, 50, 50, "TFTP/HTTP für Cisco-Telefone im LAN (Ports 69, 6970)"),
    "cisco-vpn": _modul("VPN für Cisco-Telefone", True, 30, 0, "Telefone der Reihe 8800 im Homeoffice, TCP 4433 und UDP 443 müssen von außen erreichbar sein"),
    "ki": _modul("KI-Empfang und KI-Assistent", True, 300, 400, "Ton der Gespräche mit dem Assistenten geht an OpenAI bzw. Google"),
    "videokonferenz": _modul("Videokonferenz", True, 800, 400, "Bild für alle Teilnehmer, 2 bis 4 Kerne je Raum (Quick Sync entlastet)"),
}
INTERN = tuple(k for k, m in MODULE.items() if not m["container"])
CONTAINER = tuple(k for k, m in MODULE.items() if m["container"])
assert set(CONTAINER) == set(agent.MODULE)


class ModulFehler(ValueError):
    pass


def _dokument(db) -> dict:
    doc = db.get("module", {})
    return doc if isinstance(doc, dict) else {}


def mit_agent() -> bool:
    """Installation mit Dienste-Agent (AGENT_URL gesetzt)"""
    return bool(os.environ.get("AGENT_URL", "").strip())


def aus(db, agent: bool | None = None) -> set[str]:
    """Ausgeschaltete Module: aus dem Dokument, dazu Container-Module, die laut zuletzt gesehenem Stand des Agenten
    (container_an) nicht laufen. Ohne Agent (agent=False) gelten alle Container-Module als an; mit Agent, aber noch ohne
    gemerkten Stand, als aus (Standard der Installation). agent=None: nach AGENT_URL."""
    if agent is None:
        agent = mit_agent()
    doc = _dokument(db)
    weg = {m for m in doc.get("aus") or [] if m in INTERN}
    an = doc.get("container_an")
    if agent:
        weg |= {m for m in CONTAINER if not isinstance(an, list) or m not in an}
    return weg


def fuer_waehlplan(d: waehlplan.Daten, weg: set[str]) -> waehlplan.Daten:
    """Daten, wie sie mit den ausgeschalteten Modulen in den Wählplan gehen"""
    neu = {}
    if "voicemail" in weg:
        neu.update(postfaecher=(), voicemail=False)
    if "ansagemenue" in weg:
        neu["menues"] = ()
    elif "sprache" in weg:
        neu["menues"] = [{**m, "sprache": False, "namen": False} for m in d.menues]
    if "konferenzen" in weg:
        neu.update(konferenzen=(), adhoc=False)
    if "aufzeichnung" in weg:
        neu["aufnahme"] = {}
    if "telefonbuch" in weg:
        neu.update(telefonbuch=(), bekannte=(), buecher={})
    if "fax" in weg:
        nummern = {f["nummer"] for f in d.faxe}
        neu.update(faxe=(), rufnummern=[r for r in d.rufnummern if r["ziel"] not in nummern])
    if "jitsi" in weg:
        nummern = {j["number"] for j in d.jitsi}
        neu.update(jitsi=(), rufnummern=[r for r in neu.get("rufnummern", d.rufnummern) if r["ziel"] not in nummern])
    if "warteschlangen" in weg and d.warteschlangen:
        nummern = {q["number"] for q in d.warteschlangen}
        neu.update(warteschlangen=(), rufnummern=[r for r in neu.get("rufnummern", d.rufnummern) if r["ziel"] not in nummern])
    if "videokonferenz" in weg and d.video:
        nummern = {v["number"] for v in d.video}
        neu.update(video=(), rufnummern=[r for r in neu.get("rufnummern", d.rufnummern) if r["ziel"] not in nummern])
    if "ki" in weg and (d.ki or d.ki_nummer):
        neu["ki_nummer"] = ""
        neu["ki"] = False           # Rufnummern mit Ziel ki gehen in den Rückfall
    return dataclasses.replace(d, **neu) if neu else d


def _aktionen(m: dict) -> list[dict]:
    """Aktionen eines Menüs (gespeichert oder Eingabe); was kein Objekt ist, zählt nicht"""
    tasten = m.get("keys")
    alle = [*(tasten.values() if isinstance(tasten, dict) else []), m.get("on_timeout"), m.get("on_invalid")]
    return [a for a in alle if isinstance(a, dict)]


def _menues_mit(d: waehlplan.Daten, art: str) -> list[str]:
    return [f"Menü {m['name']}" for m in d.menues if any(a.get("action") == art for a in _aktionen(m))]


def nutzer(kennung: str, d: waehlplan.Daten) -> list[str]:
    """Was auf das Modul zeigt und es deshalb nicht ausschalten lässt"""
    if kennung == "ansagemenue":
        nummern = {m["number"] for m in d.menues}
        return [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] in nummern]
    if kennung == "konferenzen":
        nummern = {r["number"] for r in d.konferenzen}
        return [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] in nummern] + _menues_mit(d, "conf")
    if kennung == "voicemail":
        return _menues_mit(d, "voicemail")
    if kennung == "fax":
        nummern = {f["nummer"] for f in d.faxe}
        return [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] in nummern]
    if kennung == "jitsi":
        nummern = {j["number"] for j in d.jitsi}
        return [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] in nummern] + _menues_mit(d, "jitsi")
    if kennung == "warteschlangen":
        nummern = {q["number"] for q in d.warteschlangen}
        return [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] in nummern] + _menues_mit(d, "queue")
    if kennung == "videokonferenz":
        nummern = {v["number"] for v in d.video}
        return [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] in nummern]
    if kennung == "ki":
        return [f"Rufnummer {r['e164']}" for r in d.rufnummern if waehlplan.ki_ziel(r["ziel"])[0]]
    return []


def _ausgeschaltet(kennung: str) -> ModulFehler:
    return ModulFehler(f"Das Modul {MODULE[kennung]['name']} ist ausgeschaltet.")


def pruefen(weg: set[str], art: str, b: dict, d: waehlplan.Daten) -> None:
    """Vor dem Speichern: nichts anlegen oder ändern, was zu einem ausgeschalteten Modul gehört oder darauf zeigt.
    Löschen prüft das nicht."""
    selbst = {"menue": "ansagemenue", "konferenz": "konferenzen", "postfach": "voicemail", "fax": "fax"}.get(art)
    if selbst in weg:
        raise _ausgeschaltet(selbst)
    if art == "rufnummer":
        ziel = str(b.get("ziel") or "")
        for kennung, liste in (("ansagemenue", d.menues), ("konferenzen", d.konferenzen)):
            if kennung in weg and any(x["number"] == ziel for x in liste):
                raise _ausgeschaltet(kennung)
        if "fax" in weg and any(f["nummer"] == ziel for f in d.faxe):
            raise _ausgeschaltet("fax")
        if "jitsi" in weg and any(j["number"] == ziel for j in d.jitsi):
            raise _ausgeschaltet("jitsi")
        if "warteschlangen" in weg and any(q["number"] == ziel for q in d.warteschlangen):
            raise _ausgeschaltet("warteschlangen")
        if "ki" in weg and waehlplan.ki_ziel(ziel)[0]:
            raise _ausgeschaltet("ki")
        if "videokonferenz" in weg and any(v["number"] == ziel for v in d.video):
            raise _ausgeschaltet("videokonferenz")
    if art == "menue":
        for a in _aktionen(b):
            kennung = {"conf": "konferenzen", "voicemail": "voicemail", "jitsi": "jitsi", "queue": "warteschlangen"}.get(a.get("action"))
            if kennung in weg:
                raise _ausgeschaltet(kennung)


def _speicher_frei() -> int | None:
    """Verfügbarer Arbeitsspeicher in MB (MemAvailable) oder None"""
    try:
        for zeile in Path("/proc/meminfo").read_text().splitlines():
            if zeile.startswith("MemAvailable:"):
                return int(zeile.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


ARBEITET_NOCH = "Der Dienste-Agent arbeitet noch; der Stand wird beim nächsten Laden übernommen."
SCHALTET_SCHON = "Gerade wird schon ein Modul geschaltet, bitte gleich noch einmal."


def register(app, an, client):
    """GET /api/module, PUT /api/module/<id>. an: AsteriskAnlage, client: dienste.Client oder None (ohne Agent).
    Mit Agent: holt seinen Stand im Hintergrund, alle ABGLEICH_PAUSE s bis zum ersten Erfolg (Thread in
    app.config["MODULE_ABGLEICH"]). Ergebnis: Funktion abgleichen() (Stand vom Agenten holen, merken, bei Änderung
    Wählplan schreiben; True bei Erfolg) oder None ohne Agent."""
    from dienste import AgentFehler

    # Container-Module: /status lesen und PUT /module gehören zusammen, sonst überschreibt ein zweiter Schaltvorgang
    # mit seiner alten Liste den ersten. Nicht warten: waitress hat nur wenige Threads, der PUT dauert bis zu 600 s.
    schalten_lock = threading.Lock()

    def container_merken(liste: list[str]) -> bool:
        """Stand des Agenten speichern; True, wenn er sich geändert hat"""
        with an.lock:
            doc = _dokument(an.db)
            if doc.get("container_an") == liste:
                return False
            an.db.put("module", {**doc, "container_an": liste})
            return True

    def nein(text: str):
        return jsonify(ok=False, error=text), 400

    def nur_container(liste) -> list[str]:
        return [m for m in dict.fromkeys(liste) if m in CONTAINER]

    def uebernehmen(status) -> None:
        """Stand aus /status merken, bei Änderung den Wählplan schreiben"""
        if isinstance(status, dict) and isinstance(status.get("module"), list):
            if container_merken(nur_container(status["module"])):
                an.schreiben()

    def abgleichen() -> bool:
        """Stand vom Agenten holen; Fehler nur ins Protokoll (das nächste Laden versucht es wieder)"""
        try:
            uebernehmen(client.aufruf("GET", "/status"))
            return True
        except AgentFehler as e:
            print(f"Module: Stand des Dienste-Agenten nicht abgeglichen ({e.text})", flush=True)
            return False
        except Exception as e:  # noqa: BLE001 – z. B. „database is locked“: der Faden beim_start darf daran nicht sterben
            import nebenlauf
            nebenlauf.melden("Module: Stand des Dienste-Agenten nicht abgeglichen", e)
            return False

    def beim_start() -> None:
        """Bis zum ersten Erfolg wiederholen (der Agent startet womöglich später als telrise), dann Schluss"""
        while not abgleichen():
            time.sleep(ABGLEICH_PAUSE)

    @app.get("/api/module")
    def module_get():
        status, fehler = None, ""
        if client:
            try:
                status = client.aufruf("GET", "/status")
            except AgentFehler as e:
                fehler = e.text
        uebernehmen(status)
        frei = status.get("frei") if isinstance(status, dict) else None
        if not isinstance(frei, int) or isinstance(frei, bool):
            try:
                frei = shutil.disk_usage(an.dir).free
            except OSError:
                frei = None
        d, weg = an.daten(), aus(an.db, client is not None)
        aus_liste = [{"id": k, "name": m["name"], "container": m["container"], "an": k not in weg, "bedarf": m["bedarf"],
                      "nutzer": nutzer(k, d)} for k, m in MODULE.items()]
        antwort = {"ok": True, "module": aus_liste, "agent": client is not None,
                   "frei": frei // MB if isinstance(frei, int) else None, "speicher_frei": _speicher_frei()}
        if fehler:
            antwort["agent_fehler"] = fehler
        return jsonify(antwort)

    @app.put("/api/module/<kennung>")
    def module_put(kennung):
        if kennung not in MODULE:
            abort(404)
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict) or not isinstance(b.get("an"), bool):
            return nein("Ungültige Anfrage: an muss wahr oder falsch sein.")
        ein = b["an"]
        if not MODULE[kennung]["container"]:
            with an.lock:
                if not ein and (stoert := nutzer(kennung, an.daten())):
                    return nein("Wird noch benutzt: " + ", ".join(stoert) + ".")
                doc = _dokument(an.db)
                weg = [m for m in INTERN if m in (doc.get("aus") or []) and m != kennung] + ([] if ein else [kennung])
                an.db.put("module", {**doc, "aus": [m for m in INTERN if m in weg]})
                an.schreiben()
            return jsonify(ok=True, warnung=an.meldung)
        if client is None:
            return nein("Nur in der Installation mit Dienste-Agent.")
        try:
            schalten(kennung, ein)
        except AgentFehler as e:
            if e.zeitablauf:        # Auftrag kam an, dauert aber länger als das Zeitlimit (Image-Pull)
                return jsonify(ok=False, error=ARBEITET_NOCH), 504
            return jsonify(ok=False, error=e.text), e.status
        if z := app.config.get("ZWEITSERVER"):
            z.eigenes_modul(kennung, ein)
        return jsonify(ok=True, warnung=an.meldung)

    def schalten(kennung: str, ein: bool) -> None:
        """Modul mit eigenem Dienst über den Agenten schalten und den Wählplan schreiben"""
        if not schalten_lock.acquire(blocking=False):
            raise AgentFehler(409, SCHALTET_SCHON)
        try:
            vorher = nur_container(client.aufruf("GET", "/status").get("module") or [])
            liste = [m for m in vorher if m != kennung] + ([kennung] if ein else [])
            client.aufruf("PUT", "/module", {"an": liste}, zeitlimit=ZEITLIMIT_AGENT)
            container_merken(nur_container(liste))
        finally:
            schalten_lock.release()
        an.schreiben()

    if client is None:
        return None
    app.config["MODUL_SCHALTEN"] = schalten      # zweitserver.py
    t = threading.Thread(target=beim_start, daemon=True, name="module")
    app.config["MODULE_ABGLEICH"] = t
    t.start()
    return abgleichen
