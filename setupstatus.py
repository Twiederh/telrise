"""
setupstatus.py - Tab "Einrichtung": Statusseite der Anlage

Prüft die Schritte, die eine neue Umgebung braucht (Zertifikat, DNS, Leitungen, Proxys, Anmeldung, Push ...), und zeigt
je Schritt: ok / Hinweis / fehlt / von Hand / aus. Die Prüflogik (evaluate_anlage) ist ohne Flask testbar
(tests/test_setupstatus.py).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from db import open_db


# Zustände (Reihenfolge = Schwere)
OK, INFO, OFF, MANUAL, WARN, BAD = "ok", "info", "off", "manual", "warn", "bad"


# ---------------------------------------------------------------- Prüfungen


# ---------------------------------------------------------------- Flask


# ---------------------------------------------------------------- Betrieb ohne CME

GIB = 1024 ** 3


def rand_zeile(zeile, st: dict, jetzt: float) -> None:
    """Zeile „Rand-Proxy“ (id rand) aus standort_status.bewerten: Tunnel, Abruf, Anmeldungen der Leitungen beim Anbieter
    laut Rand, Notbetrieb, Ersatz Zentrale"""
    import standort_status
    r = st.get("rand") or {}
    # Zwei Proxys: je eine Zeile; Leitungen zählen nur bei dem, der sie anmeldet
    reserve = bool(r.get("paar")) and not r.get("halter")
    kopf = (f"rand_{st['id']}" if r.get("paar") and not r.get("erster") else "rand", "Proxy", f"Proxy {st['name']}")
    alle = r.get("leitungen") or []
    ln = [l for l in alle if l.get("mehrfach")] if reserve else alle      # die melden immer beide an
    ersatz = [l for l in ln if l.get("ersatz_aktiv")]
    ersatz_text = f" Die Zentrale hält {len(ersatz)} Leitung(en) selbst (Ersatz Zentrale)." if ersatz else ""
    if st["tunnel"] == "fehler":
        zeile(*kopf, BAD, "Zustand nicht lesbar (Einzelheiten im Protokoll von telrise).", tab="rand")
    elif st["tunnel"] == "unbekannt":
        zeile(*kopf, BAD, "Dienst wg meldet keinen Stand." + ersatz_text, tab="rand")
    elif st["tunnel"] == "weg":
        seit = st.get("seit")
        lang = isinstance(seit, (int, float)) and jetzt - seit >= standort_status.AUSFALL_MELDEN
        if reserve:
            zeile(*kopf, BAD if lang else WARN, "Tunnel unterbrochen. Der andere Proxy hält die Leitungen.", tab="rand")
            return
        zeile(*kopf, BAD if lang else WARN, "Tunnel unterbrochen: Apps von unterwegs im Notbetrieb am Proxy, Anrufe über "
              "die Leitungen am Proxy erreichen die Zentrale nicht." + ersatz_text, tab="rand")
    else:
        a = standort_status.alter(st.get("zuletzt"), jetzt)
        if st["abruf"] != "ok":
            zeile(*kopf, WARN, f"Tunnel steht, aber der Proxy ruft nicht ab ({'noch nie' if a is None else f'zuletzt vor {int(a)} s'})."
                  + ersatz_text, tab="rand")
            return
        aus = [l for l in ln if l.get("anbieter") is False and not l.get("ersatz_aktiv")]
        unbekannt = [l for l in ln if l.get("anbieter") is None and not l.get("ersatz_aktiv")]
        teile = [f"Tunnel steht, Abruf vor {int(a)} s."]
        if r.get("paar"):
            if not reserve or len(ln) < len(alle) or not alle:
                teile.append("In Reserve: Der andere Proxy hält die Leitungen." if reserve else "Hält die Leitungen.")
        if r.get("krank"):
            teile.append("Kamailio auf dem Proxy antwortet nicht.")
        if r.get("notbetrieb"):
            teile.append("Der Proxy meldet Notbetrieb (erreicht Kamailio der Zentrale nicht).")
        if aus:
            teile.append("Beim Anbieter nicht angemeldet: " + ", ".join(l["name"] or str(l["id"]) for l in aus) + ".")
        if unbekannt:
            teile.append(f"{len(unbekannt)} Leitung(en) ohne Meldung des Proxys.")
        if ln and not aus and not unbekannt and not ersatz:
            teile.append("Alle Leitungen am Proxy angemeldet.")
        zeile(*kopf, WARN if aus or r.get("krank") or r.get("notbetrieb") or ersatz else OK, " ".join(teile) + ersatz_text, tab="rand")


def cve_zeile(zeile, cve: dict, jetzt: float) -> None:
    """Zeile „Sicherheitslücken“ (id cve) aus cve_wache.Wache.zustand()"""
    kopf = ("cve", "Server", "Sicherheitslücken")
    laeuft = ", ".join(f"{k} {v}" for k, v in sorted((cve.get("versionen") or {}).items()))
    treffer = cve.get("treffer") or []
    if treffer:
        teile = []
        for k in sorted({t["komponente"] for t in treffer}):
            eigene = [t for t in treffer if t["komponente"] == k]
            ab = sorted({t["behoben"] for t in eigene if t.get("behoben")},
                        key=lambda v: tuple(int(x) for x in v.split(".")))
            teile.append(f"{k} {eigene[0]['version']}: {len(eigene)}" + (f" (behoben ab {ab[-1]})" if ab else ""))
        zeile(*kopf, BAD if any(t["stufe"] == "critical" for t in treffer) else WARN,
              "Schwerwiegende Sicherheitslücken in der laufenden Version – " + "; ".join(teile) +
              ". Update einspielen, sobald eine Version mit der Korrektur bereitsteht. Meldungen: " +
              ", ".join((t["cve"] or t["id"]) for t in treffer[:5]) + (" …" if len(treffer) > 5 else ""))
    elif cve.get("zeit") is None:
        zeile(*kopf, INFO, "Noch nicht geprüft." + (" " + "; ".join(cve["fehler"]) + "." if cve.get("fehler") else ""))
    elif jetzt - cve["zeit"] > 3 * 86400:
        zeile(*kopf, WARN, f"Seit mehr als drei Tagen nicht geprüft ({laeuft}): Die Sicherheitsmeldungen bei GitHub "
              "sind von diesem Server aus nicht abrufbar.")
    else:
        zeile(*kopf, OK, f"Keine schwerwiegenden Sicherheitslücken bekannt ({laeuft}).")


def standort_zeile(zeile, st: dict, jetzt: float) -> None:
    """Zeile „Standort <Name>“ aus standort_status.bewerten (der Rand-Proxy bekommt die Zeile rand)"""
    import standort_status
    if st.get("art") == "rand":
        rand_zeile(zeile, st, jetzt)
        return
    kopf = ("standort_%s" % st["id"], "Standorte", f"Standort {st['name']}")
    kein_notruf = "" if st.get("notruf") else " Bei Internetausfall kein Notruf: keine Notrufleitung am Standort."
    if st["tunnel"] == "fehler":
        if st["id"] == 0:
            zeile("standorte", "Standorte", "Standorte", BAD, "Zustand nicht lesbar.", tab="einstellungen")
        else:
            zeile(*kopf, BAD, "Zustand nicht lesbar (Einzelheiten im Protokoll von telrise).", tab="einstellungen")
    elif st["tunnel"] == "unbekannt":
        zeile(*kopf, BAD, "Dienst wg meldet keinen Stand." + kein_notruf, tab="einstellungen")
    elif st["tunnel"] == "weg":
        seit = st.get("seit")
        lang = isinstance(seit, (int, float)) and jetzt - seit >= standort_status.AUSFALL_MELDEN
        zeile(*kopf, BAD if lang else WARN, "Tunnel unterbrochen, die Telefone dort laufen im Notbetrieb." + kein_notruf,
              tab="einstellungen")
    else:
        a = standort_status.alter(st.get("zuletzt"), jetzt)
        n = st.get("geraete")
        geraete = "Geräte unbekannt" if n is None else f"{n} Geräte angemeldet"
        if st["abruf"] == "ok":
            text = f"Tunnel steht, Abruf vor {int(a)} s, {geraete}."
        else:
            text = f"Tunnel steht, aber der Proxy ruft nicht ab ({'noch nie' if a is None else f'zuletzt vor {int(a)} s'}), {geraete}."
        zeile(*kopf, OK if st["abruf"] == "ok" and not kein_notruf else WARN, text + kein_notruf, tab="einstellungen")


def evaluate_anlage(env: dict, cert: dict | None, name: str, dns: tuple[str, str] | None, leitungen: list[dict],
                    zustand: dict[int, str], standorte: list[dict], intern: bool, apns: bool, agent: dict | None,
                    agent_fehler: str, frei: int | None, abgeschlossen: bool, zentrale: dict | None = None,
                    jetzt: float | None = None, standorte_status: list[dict] | None = None,
                    cve: dict | None = None) -> list[dict]:
    """Statusseite ohne CME. Reine Funktion, die Daten holt register_anlage.
    dns: (Warnung, Hinweis) von acme.a_pruefung oder None (nicht geprüft). zustand: Leitung -> Zustand wie
    AsteriskAnlage.zustand. agent: Antwort von /status, None ohne Agent. zentrale: push_zentrale.Wache.zustand(),
    None ohne Schlüssel für den zentralen Push-Dienst. standorte_status: standort_status.bewerten (mit „seit“ =
    Beginn eines Tunnelausfalls), None = keine Zeilen für Standort-Proxys. cve: cve_wache.Wache.zustand(), None = Prüfung
    abgeschaltet (keine Zeile)."""
    if jetzt is None:
        jetzt = time.time()
    rows: list[dict] = []

    def zeile(id_, area, title, state, detail, **mehr):
        rows.append({"id": id_, "area": area, "title": title, "state": state, "detail": detail, **mehr})

    # Einrichtung
    if abgeschlossen:
        zeile("einrichtung", "Einrichtung", "Einrichtungs-Assistent", OK, "Die Einrichtung ist abgeschlossen.")
    else:
        zeile("einrichtung", "Einrichtung", "Einrichtungs-Assistent", INFO, "Die Einrichtung ist noch nicht abgeschlossen.",
              link="/einrichtung")

    # Zertifikat
    if cert is None:
        zeile("cert", "Netz", "Zertifikat", WARN, "Noch kein Zertifikat: Der Browser warnt, Apps erreichen die Anlage "
              "von außen nicht.", tab="softphone")
    elif cert["days"] < 0:
        zeile("cert", "Netz", "Zertifikat", BAD, f"Abgelaufen ({cert.get('issuer', '')}).", tab="softphone")
    elif cert["days"] < 21:
        zeile("cert", "Netz", "Zertifikat", WARN, f"Läuft in {cert['days']} Tagen ab, die Verlängerung hat offenbar "
              "nicht geklappt.", tab="softphone")
    elif cert.get("fehlt"):
        zeile("cert", "Netz", "Zertifikat", WARN, f"Nicht vollständig, es fehlt: {', '.join(cert['fehlt'])}. Bitte neu ausstellen.", tab="softphone")
    else:
        zeile("cert", "Netz", "Zertifikat", OK, f"{cert.get('issuer', '')}, gültig noch {cert['days']} Tage.", tab="softphone")

    # DNS
    if not name:
        zeile("dns", "Netz", "Name der Anlage im DNS", INFO, "Noch kein Name eingerichtet.", tab="softphone")
    elif dns is None:
        zeile("dns", "Netz", "Name der Anlage im DNS", INFO, f"{name}: noch nicht geprüft.", tab="softphone")
    elif dns[0]:
        zeile("dns", "Netz", "Name der Anlage im DNS", WARN, dns[0], tab="softphone")
    else:
        zeile("dns", "Netz", "Name der Anlage im DNS", OK, f"{name} zeigt auf die Anlage.", tab="softphone",
              **({"hint": dns[1]} if dns[1] else {}))

    # Ports von außen: der zentrale Push-Dienst prüft sie (push_zentrale.Wache.ports_pruefen)
    erreichbar = zentrale.get("erreichbar") if zentrale else None
    ports = erreichbar.get("ports") if isinstance(erreichbar, dict) else None
    if zentrale is None:
        zeile("ports", "Netz", "Erreichbarkeit der Ports von außen", OFF,
              "Prüfung von außen braucht den zentralen Push-Dienst als Gegenstelle (kein Schlüssel eingetragen).")
    elif not ports:
        zeile("ports", "Netz", "Erreichbarkeit der Ports von außen", INFO, "Noch nicht geprüft.")
    else:
        liste = sorted(ports, key=lambda p: int(p) if str(p).isdigit() else 0)
        zu = [p for p in liste if ports[p] is not True]
        ip = erreichbar.get("ip", "")
        if zu:
            zeile("ports", "Netz", "Erreichbarkeit der Ports von außen", WARN,
                  f"Von {ip} aus nicht erreichbar: TCP {', '.join(zu)}. Portweiterleitung im Router prüfen.")
        else:
            zeile("ports", "Netz", "Erreichbarkeit der Ports von außen", OK,
                  f"Von {ip} aus erreichbar: TCP {', '.join(liste)}.")

    # Leitungen und Notruf (Texte wie anlage_asterisk.hinweise)
    import waehlplan
    from anlage_asterisk import notruf_pruefung
    if not leitungen:
        if intern:
            zeile("leitung", "Telefonie", "Leitung nach draußen", WARN,
                  "Nur intern eingerichtet: keine Leitung nach draußen, 110 und 112 gehen nicht.", tab="anlage")
        else:
            zeile("leitung", "Telefonie", "Leitung nach draußen", BAD,
                  "Es gibt keine Leitung nach draußen, auch 110 und 112 sind nicht erreichbar.", tab="anlage")
        zeile("notruf", "Telefonie", "Notruf 110/112", OFF if intern else BAD,
              "Ohne Leitung gehen 110 und 112 nicht.", tab="anlage")
    else:
        kaputt = []
        for l in leitungen:
            z = zustand.get(l["id"], "")
            if l.get("kennwort_lesbar", True) is False:
                kaputt.append(f"Leitung {l['name']}: Das Kennwort ist nicht mehr lesbar.")
            elif z in ("abgelehnt", "nicht erreichbar"):
                kaputt.append(f"Leitung {l['name']}: {z}.")
        if kaputt:
            zeile("leitung", "Telefonie", "Leitung nach draußen", BAD, " ".join(kaputt), tab="anlage")
        else:
            zeile("leitung", "Telefonie", "Leitung nach draußen", OK,
                  ", ".join(f"{l['name']}: {zustand.get(l['id']) or 'Zustand unbekannt'}" for l in leitungen), tab="anlage")
        d = waehlplan.Daten(standorte=standorte, anschluesse=[], gruppen=[], rufnummern=[], leitungen=leitungen)
        probleme = notruf_pruefung(d, zustand)
        if any(st == "bad" for st, *_ in probleme):
            zeile("notruf", "Telefonie", "Notruf 110/112", BAD, " ".join(x for st, x, _ in probleme if st == "bad"), tab="einstellungen")
        elif probleme:
            zeile("notruf", "Telefonie", "Notruf 110/112", WARN, " ".join(x for _, x, _ in probleme), tab="einstellungen")
        else:
            zeile("notruf", "Telefonie", "Notruf 110/112", OK, "Notrufleitung je Standort gewählt und erreichbar.", tab="einstellungen")

    if apns:
        zeile("push", "Dienste", "Push für iPhones (APNs)", OK, "Schlüssel ist hochgeladen.", tab="softphone")
    elif zentrale is not None:
        zeile("push", "Dienste", "Push für iPhones (APNs)", OK, "Über den zentralen Push-Dienst.", tab="softphone")
    else:
        zeile("push", "Dienste", "Push für iPhones (APNs)", INFO,
              "Kein APNs-Schlüssel: iPhones klingeln nur, solange die App läuft.", tab="softphone")
    if zentrale is not None:
        ok, seit = zentrale.get("ok"), zentrale.get("seit")
        if ok is None:
            zeile("push_zentrale", "Dienste", "Zentraler Push-Dienst", INFO, "Noch nicht geprüft.", tab="softphone")
        elif ok:
            zeile("push_zentrale", "Dienste", "Zentraler Push-Dienst", OK, "Erreichbar.", tab="softphone")
        else:
            seit = seit if isinstance(seit, (int, float)) else jetzt
            fehler = zentrale.get("fehler") or "unbekannt"
            # push_zentrale.SCHLUESSEL_UNGUELTIG: der Dienst ist da, lehnt aber den Schlüssel ab
            was = fehler if fehler == "Schlüssel ungültig oder gesperrt" else f"nicht erreichbar: {fehler}"
            zeile("push_zentrale", "Dienste", "Zentraler Push-Dienst", WARN if jetzt - seit < 600 else BAD,
                  f"Seit {time.strftime('%H:%M', time.localtime(seit))} {was}", tab="softphone")
    for st in standorte_status or []:
        standort_zeile(zeile, st, jetzt)
    mail = bool(env.get("VM_SMTP_HOST", "").strip() and env.get("VM_SMTP_USER", "").strip())
    zeile("smtp", "Dienste", "E-Mail-Versand (Voicemail, Aufzeichnung)", OK if mail else INFO,
          "Mailserver eingetragen." if mail else "Kein Mailserver eingetragen: Voicemails und Aufnahmen kommen nicht per Mail.")

    # Server
    if agent_fehler:
        zeile("agent", "Server", "Dienste-Agent", BAD, agent_fehler)
    elif agent is None:
        zeile("agent", "Server", "Dienste-Agent", OFF, "Kein Agent eingerichtet (kein AGENT_URL).")
    else:
        zeile("agent", "Server", "Dienste-Agent", OK, f"Version {str(agent.get('version') or '–')[:7]}")
    if frei is None:
        zeile("platz", "Server", "Freier Platz", INFO, "Unbekannt.")
    else:
        text = f"{frei / GIB:.1f} GB frei.".replace(".", ",")
        zeile("platz", "Server", "Freier Platz", BAD if frei < 2 * GIB else WARN if frei < 5 * GIB else OK, text)
    if cve is not None:
        cve_zeile(zeile, cve, jetzt)
    return rows


def register_anlage(app, an, cfgdir: Path) -> None:
    """GET /api/setup und /static/setup.js im Betrieb ohne CME"""
    import shutil
    from flask import jsonify, request, send_from_directory

    import einrichtung      # Push: dieselbe Prüfung wie der Assistent (Schlüssel und Key-ID)
    import push_zentrale

    base = Path(__file__).resolve().parent
    data = Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push"))
    dns_cache: dict = {"ts": 0.0, "res": None, "name": None}
    lock = threading.Lock()

    def name() -> str:
        doms = open_db(cfgdir).get("telrise-acme", {}).get("domains") or []
        return str(doms[0]).strip() if doms else os.environ.get("SIP_GW_NAME", "").strip()

    def dns(n: str, force: bool) -> tuple[str, str] | None:
        if not n:
            return None
        with lock:
            if force or dns_cache["name"] != n or time.time() - dns_cache["ts"] > 600:
                import acme
                host = os.environ.get("VM_HOST_IP", "").strip()
                try:
                    dns_cache["res"] = acme.a_pruefung([n], host) if host else None
                except Exception as e:  # noqa: BLE001
                    dns_cache["res"] = (f"Prüfung fehlgeschlagen: {type(e).__name__}: {e}", "")
                dns_cache.update(ts=time.time(), name=n)
            return dns_cache["res"]

    def cert() -> dict | None:
        import acme
        try:
            return {**acme.cert_info((data / "tls" / "cert.pem").read_bytes()), "fehlt": acme.fehlende_namen(open_db(cfgdir))}
        except Exception:  # noqa: BLE001
            return None

    def agent() -> tuple[dict | None, str]:
        url = os.environ.get("AGENT_URL", "").strip()
        if not url:
            return None, ""
        import dienste
        try:
            return dienste.Client(url, os.environ.get("AGENT_TOKEN", "")).aufruf("GET", "/status", zeitlimit=5), ""
        except dienste.AgentFehler as e:
            return None, e.text

    def zentrale() -> dict | None:
        """Zustand der Überwachung, None ohne Schlüssel für den zentralen Push-Dienst"""
        wache = app.config.get("PUSH_ZENTRALE")
        if wache is None or not push_zentrale.gesetzt(open_db(cfgdir)):
            return None
        return wache.zustand()

    def standorte_status() -> list[dict]:
        """Zustand der Standort-Proxys. Scheitert das Sammeln, zeigt jeder Proxy eine BAD-Zeile (nie stilles Fehlen)."""
        import standort_status
        try:
            return standort_status.anzeige(an, data, time.time(), app.config.get("STANDORT_WACHE"))
        except Exception:  # noqa: BLE001
            logging.getLogger("setupstatus").exception("Zustand der Standort-Proxys nicht lesbar")
            try:
                orte = [s for s in an.daten().standorte if s.get("proxy")]
            except Exception:  # noqa: BLE001
                return [{"id": 0, "name": "", "tunnel": "fehler", "notruf": True}]
            return [{"id": s["id"], "name": s.get("name", ""), "tunnel": "fehler", "notruf": True,
                     **({"art": "rand"} if s.get("art") == "rand" else {})} for s in orte]

    @app.get("/static/setup.js")
    def setup_js():
        return send_from_directory(base / "static", "setup.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/setup")
    def setup_status():
        doc = open_db(cfgdir).get("einrichtung", {})
        doc = doc if isinstance(doc, dict) else {}
        n = name()
        d = an.daten()
        ag, fehler = agent()
        frei = ag.get("frei") if ag and isinstance(ag.get("frei"), int) else None
        if frei is None:
            try:
                frei = shutil.disk_usage(cfgdir).free
            except OSError:
                frei = None
        rows = evaluate_anlage(dict(os.environ), cert(), n, dns(n, request.args.get("dns") == "1"), d.leitungen,
                               an.anzeige(d.leitungen)[0], d.standorte, doc.get("anbindung") == "intern",
                               einrichtung.apns_da(data), ag, fehler, frei, bool(doc.get("abgeschlossen")),
                               zentrale(), time.time(), standorte_status(),
                               app.config["CVE_WACHE"].zustand() if app.config.get("CVE_WACHE") else None)
        return jsonify(ok=True, rows=rows, ts=time.time())
