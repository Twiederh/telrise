"""Videokonferenz (nur ohne CME): Räume im gemeinsamen Nummernraum, Tab „Videokonferenz“, Weg zur Brücke (Dienst konferenz).

Räume stehen im DB-Dokument videokonferenz = {"raeume": [{"number", "name", "adresse", "domain", "warteraum", "webinar"}]}.
webinar = {"an", "gast": Code, "praesentatoren": [{"name", "nummer", "code"}], "aufnahme"}: Nur Präsentatoren sind zu sehen und zu hören,
alle anderen hören zu, bis ihnen einer das Wort gibt; im Chat stellen sie Fragen, nur Präsentatoren antworten. Teilnahme im Browser über
https://<Gateway>/client/v1/webinar/#<Code> (static/webinar/, von überall über Traefik oder den Proxy); der Code steht hinter #,
damit er in keinem Protokoll landet. Die WebSocket-Verbindung geht an telrise vorbei gleich zur Brücke (konferenz/webinar.py). Mit
Warteraum (Standard) sehen und hören Anrufer von draußen nichts, bis sie jemand hereinlässt (hier oder *2 am Telefon). Die Adresse (Teil vor dem @,
gilt für alle eigenen SIP-Domains) schreibt phoneapp.write_sip_aliases nach den Benutzern in sip-aliases; Kamailio schickt
Anrufe von draußen an die Adresse eines Raums mit Bild direkt an die Brücke (FROM_EXT, htable vk). Geräte wählen die Nummer, Kamailio schickt
sie mit Bild direkt an die Brücke (Datei videoraeume → htable vk, AsteriskAnlage.videoraeume_schreiben); Anrufer von draußen,
aus Menüs und über Rufnummern kommen über Asterisk (Endpunkt videokonferenz, nur Ton).
Dazu kommen die Webinare aus dem Kalender mit eigenen Links je Termin (reservierung.webinar_termine); Präsentatoren am Raum sind deshalb
nicht Pflicht. In einem Raum läuft immer nur ein Webinar, die anderen warten.
Webinare nimmt die Brücke mit Bild und Ton als MP4 auf, solange ein Präsentator da ist (aufnahme, Standard an).
Status, „nach vorn“, Auflegen, Abschriften und Aufnahmen reicht telrise an die API der Brücke (KONFERENZ_URL, Port 8097) weiter;
die Brücke nimmt Aufrufe nur von telrise an (API_ERLAUBT)."""
from __future__ import annotations

import dataclasses
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from flask import Response, abort, jsonify, request, send_file

import acme
import modul

BASE = Path(__file__).resolve().parent
RE_ADRESSE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
RE_DATEI = re.compile(r"[0-9A-Za-z._-]{1,120}\.(txt|jsonl)")
RE_AUFNAHME = re.compile(r"[0-9]{2,8}-[0-9_-]{19}\.mp4")
HOECHSTENS = 50
PRAESENTATOREN = 12
WEBINAR = "/client/v1/webinar/"
SEITE = {"": "seite.html", "seite.js": "seite.js", "ton.js": "ton.js"}
SEITE_CSP = ("default-src 'none'; script-src 'self'; worker-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; img-src data:; "
             "media-src blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def _url() -> str:
    return os.environ.get("KONFERENZ_URL", "").rstrip("/")


def _bruecke(methode: str, pfad: str, daten: dict | None = None, zeit: float = 5):
    """Aufruf der Brücke: (Status, Body-Bytes, Content-Type). Nicht erreichbar → (0, Meldung, "")"""
    if not _url():
        return 0, b"KONFERENZ_URL ist nicht gesetzt", ""
    body = json.dumps(daten).encode() if daten is not None else None
    req = urllib.request.Request(_url() + pfad, data=body, method=methode,
                                 headers={"Content-Type": "application/json"} if body else {})
    try:
        with urllib.request.urlopen(req, timeout=zeit) as r:
            return r.status, r.read(), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type", "")
    except OSError as e:
        return 0, f"Brücke nicht erreichbar ({type(e).__name__})".encode(), ""


def raeume(db) -> list[dict]:
    s = db.get("videokonferenz", {})
    s = s if isinstance(s, dict) else {}
    return [{"number": str(x["number"]), "name": str(x.get("name") or ""), "adresse": str(x.get("adresse") or ""),
             "domain": str(x.get("domain") or ""), "warteraum": x.get("warteraum") is not False}
            for x in s.get("raeume") or [] if isinstance(x, dict) and x.get("number")]


def eigener_link_name(db) -> str:
    s = db.get("videokonferenz", {})
    return str((s.get("link_name") if isinstance(s, dict) else "") or "")


def link_name_pruefen(wert) -> str:
    """Eigener Name für die Links, leer = Name der Anlage. Auch eingefügte Adressen (https://…/) werden angenommen."""
    name = re.sub(r"^https?://", "", str(wert or "").strip().lower()).split("/")[0].rstrip(".")
    if name and not (len(name) <= 253 and re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]", name)):
        raise ValueError("Name in den Links: bitte einen Namen wie meeting.example.com eingeben.")
    return name


def link_name_warnung(name: str) -> str:
    """Was am eigenen Namen noch fehlt, so weit es von hier zu sehen ist (ein Proxy davor hat eigene Zertifikate)"""
    if not name:
        return ""
    fehlt = []
    if not any(acme.aufloesen(name)):
        fehlt.append("Im Netz der Anlage ist er nicht im DNS eingetragen.")
    try:
        da = {n.lower() for n in acme.cert_info((Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")) / "tls" / "cert.pem").read_bytes())["names"]}
    except (OSError, ValueError):
        da = set()
    if name not in da and "*." + name.partition(".")[2] not in da:
        fehlt.append("Das Zertifikat der Anlage gilt nicht für ihn (Tab Einstellungen, Zertifikat).")
    return " ".join(["Der Name in den Links ist gespeichert.", *fehlt]) if fehlt else ""


def link_name(an) -> str:
    """Name in den Links für den Browser: der eingestellte, sonst der der Anlage, mit zweitem Server der des Hauptservers (redundanz.link_name)"""
    if eigen := eigener_link_name(an.db):
        return eigen
    red = getattr(an, "redundanz", None)
    return red.link_name() if red else acme.gateway_name(an.db)


def webinare(db) -> dict[str, dict]:
    """Nummer → webinar samt Codes; nur für die Verwaltung und die Brücke"""
    s = db.get("videokonferenz", {})
    return {str(x["number"]): x["webinar"] for x in (s.get("raeume") if isinstance(s, dict) else None) or []
            if isinstance(x, dict) and x.get("number") and isinstance(x.get("webinar"), dict)}


def _webinar(nr: str, w, alt: dict) -> dict:
    """Eingabe prüfen; Codes kommen nie vom Browser, sondern bleiben (gleicher Präsentator) oder entstehen neu"""
    w = w if isinstance(w, dict) else {}
    liste, namen = w.get("praesentatoren") or [], set()
    if not isinstance(liste, list) or len(liste) > PRAESENTATOREN:
        raise ValueError(f"Raum {nr}: Höchstens {PRAESENTATOREN} Präsentatoren.")
    if w.get("neu"):
        alt = {}
    codes = {p["name"]: p["code"] for p in alt.get("praesentatoren") or []}
    neu = []
    for p in liste:
        p = p if isinstance(p, dict) else {}
        name = re.sub(r"\s+", " ", str(p.get("name") or "")).strip()
        nummer = str(p.get("nummer") or "").strip()
        if not name and (not nummer or not w.get("an")):               # leere Zeile
            continue
        if not name or len(name) > 40 or re.search(r"[\x00-\x1f]", name):
            raise ValueError(f"Raum {nr}: Name des Präsentators 1 bis 40 Zeichen.")
        if name in namen:
            raise ValueError(f"Raum {nr}: Der Präsentator {name} steht doppelt in der Liste.")
        if nummer and not re.fullmatch(r"[0-9]{2,5}", nummer):
            raise ValueError(f"Raum {nr}: Nummer des Präsentators nur als interne Nummer, zum Beispiel 21.")
        namen.add(name)
        neu.append({"name": name, "nummer": nummer, "code": codes.get(name) or secrets.token_urlsafe(16)})
    return {"an": bool(w.get("an")), "aufnahme": w.get("aufnahme") is not False, "gast": alt.get("gast") or secrets.token_urlsafe(16), "praesentatoren": neu}


def pruefen(an, eingabe, benutzer: set | frozenset = frozenset(), domains: list | tuple = ()) -> list[dict]:
    """Neue Raumliste prüfen (ganz ersetzt). `benutzer` = Adressen der Benutzer (Teil vor dem @),
    `domains` = eigene SIP-Domains (Auswahl der Domain, unter der die Adresse angezeigt wird; erreichbar ist sie unter allen). ValueError mit Text
    für die Oberfläche."""
    from anlage_asterisk import AnlageError
    if not isinstance(eingabe, list) or len(eingabe) > HOECHSTENS:
        raise ValueError(f"Höchstens {HOECHSTENS} Räume.")
    d = dataclasses.replace(an.daten(), video=())
    neu, gesehen, adressen, bisher = [], set(), set(), webinare(an.db)
    for x in eingabe:
        if not isinstance(x, dict):
            raise ValueError("Ungültiger Raum.")
        nr = str(x.get("number") or "").strip()
        name = re.sub(r"\s+", " ", str(x.get("name") or "")).strip()
        if not name or len(name) > 60 or re.search(r"[\x00-\x1f\"\\;,]", name):
            raise ValueError(f"Raum {nr or '?'}: Name 1 bis 60 Zeichen, ohne Anführungszeichen, Komma, Semikolon.")
        if nr in gesehen:
            raise ValueError(f"Die Nummer {nr} steht doppelt in der Liste.")
        try:
            an._frei(d, nr)
        except AnlageError as e:
            raise ValueError(str(e)) from None
        adresse = str(x.get("adresse") or "").strip().lower()
        if adresse:
            if not RE_ADRESSE.fullmatch(adresse):
                raise ValueError(f"Raum {nr}: Adresse nur aus a-z, 0-9, Punkt, Bindestrich, Unterstrich (ohne @ und Domain).")
            if adresse in adressen:
                raise ValueError(f"Die Adresse {adresse} steht doppelt in der Liste.")
            if adresse in benutzer:
                raise ValueError(f"Die Adresse {adresse} gehört schon einem Benutzer.")
            adressen.add(adresse)
        domain = str(x.get("domain") or "").strip().lower() if adresse else ""
        if domain and domains and domain not in domains:
            raise ValueError(f"Raum {nr}: Die Domain {domain} ist keine eigene SIP-Domain.")
        gesehen.add(nr)
        neu.append({"number": nr, "name": name, "adresse": adresse, "domain": domain, "warteraum": x.get("warteraum") is not False})
        w = x.get("webinar")
        if isinstance(w, dict) and (w.get("an") or w.get("praesentatoren")):
            neu[-1]["webinar"] = _webinar(nr, w, bisher.get(nr) or {})
    weg = {r["number"] for r in raeume(an.db)} - gesehen
    stoert = [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] in weg]
    for nr in sorted(weg):
        stoert += [s for s in an.menue_nutzer(d, nr) if s not in stoert]
    if stoert:
        raise ValueError("Wird noch benutzt: " + ", ".join(stoert) + ".")
    return neu


def register(app, an, demo: bool = False) -> None:
    def need() -> None:
        if "videokonferenz" in modul.aus(an.db):
            abort(404)

    def einstellungen_schicken() -> None:
        """Einstellungen der Räume an die Brücke (sie merkt sich nichts über einen Neustart)"""
        w, res = webinare(an.db), app.config.get("RESERVIERUNG")
        termine = res.webinar_termine() if res else {}         # eigene Links je Termin aus dem Kalender
        red = getattr(an, "redundanz", None)
        ziel = red.webinar_ziel() if red else None             # anderer Server aktiv: Browser dorthin
        _bruecke("POST", "/einstellungen", {**({"weiter": ziel} if ziel else {}), **{r["number"]: {"warteraum": r["warteraum"], **(
            {"webinar": {"name": r["name"], **w[r["number"]], **termine.get(r["number"], {})}} if w.get(r["number"], {}).get("an") else {})} for r in raeume(an.db)}}, zeit=3)

    app.config["VK_EINSTELLUNGEN"] = einstellungen_schicken

    def mit_webinar() -> list[dict]:
        w = webinare(an.db)
        return [{**r, **({"webinar": w[r["number"]]} if r["number"] in w else {})} for r in raeume(an.db)]

    def wache() -> None:
        while True:
            try:
                if "videokonferenz" not in modul.aus(an.db):
                    einstellungen_schicken()
            except Exception as e:  # noqa: BLE001
                print(f"Videokonferenz: Einstellungen nicht übergeben ({type(e).__name__})", flush=True)
            time.sleep(15)
    if not demo and _url():
        threading.Thread(target=wache, daemon=True, name="videokonferenz").start()

    def link() -> str:
        name = link_name(an)
        return f"https://{name}{WEBINAR}#" if name else ""

    def weiter(methode: str, pfad: str, daten: dict | None = None):
        status, body, typ = _bruecke(methode, pfad, daten)
        if not status:
            return jsonify({"ok": False, "error": body.decode()}), 502
        return Response(body, status=status, content_type=typ or "application/json")

    @app.get("/static/videokonferenz.js")
    def videokonferenz_js():
        return send_file(BASE / "static" / "videokonferenz.js", mimetype="text/javascript", max_age=0)

    # Seite für Präsentatoren und Gäste: ohne Anmeldung ladbar, enthält nichts von der Anlage
    @app.get(WEBINAR)
    @app.get(WEBINAR + "<name>")
    def webinar_seite(name=""):
        need()
        if name not in SEITE:
            abort(404)
        a = send_file(BASE / "static" / "webinar" / SEITE[name], max_age=0)
        a.headers["Content-Security-Policy"] = SEITE_CSP
        a.headers["Referrer-Policy"] = "no-referrer"
        return a

    @app.get("/api/videokonferenz")
    def vk_lesen():
        need()
        status, body, _ = _bruecke("GET", "/status", zeit=3)
        bruecke = None
        if status == 200:
            try:
                bruecke = json.loads(body)
            except ValueError:
                bruecke = None
        return jsonify({"ok": True, "raeume": mit_webinar(), "bruecke": bruecke, "webinar_link": link(), "link_name": eigener_link_name(an.db),
                        "fehler": "" if bruecke else (body.decode(errors="replace") if not status else f"Brücke antwortet {status}"),
                        "mit_bild": bool(os.environ.get("KONFERENZ_SIP")),
                        "absender": [{"nummer": a["nummer"], "name": a["name"]} for a in an.daten().anschluesse if a["abgehend"]],
                        "domains": list((app.config.get("SIP_DOMAINS") or list)())})

    @app.put("/api/videokonferenz")
    def vk_schreiben():
        need()
        b = request.get_json(silent=True)
        try:
            benutzer = {a["local"] for a in (app.config.get("SIP_ADRESSEN") or list)()}
            neu = pruefen(an, (b or {}).get("raeume") if isinstance(b, dict) else None, benutzer,
                          list((app.config.get("SIP_DOMAINS") or list)()))
            bisher = eigener_link_name(an.db)
            name = link_name_pruefen(b["link_name"]) if "link_name" in b else bisher
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        with an.lock:
            an.db.put("videokonferenz", {"raeume": neu, **({"link_name": name} if name else {})})
        einstellungen_schicken()
        an.schreiben()                   # Wählplan, pjsip (Endpunkt videokonferenz), Datei videoraeume für Kamailio
        if app.config.get("SIP_ALIASES"):
            app.config["SIP_ALIASES"]()  # Adressen der Räume (sip-aliases)
        return jsonify({"ok": True, "raeume": mit_webinar(), "warnung": " ".join(filter(None, [an.meldung, link_name_warnung(name) if name != bisher else ""]))})

    @app.post("/api/videokonferenz/raum/<nr>/<aktion>")
    def vk_raum(nr: str, aktion: str):
        need()
        if not re.fullmatch(r"[0-9]{2,5}", nr) or aktion not in ("vorne", "auflegen", "hereinlassen", "rede"):
            abort(404)
        b = request.get_json(silent=True)
        t = b.get("teilnehmer") if isinstance(b, dict) else None
        return weiter("POST", f"/raum/{nr}/{aktion}", {"teilnehmer": None if t is None else str(t),
                                                              **({"an": bool(b.get("an"))} if aktion == "rede" else {})})

    @app.post("/api/videokonferenz/raum/<nr>/anrufen")
    def vk_anrufen(nr: str):
        """{"nummer", "absender"}: Teilnehmer anrufen; nimmt er an, ist er im Raum (nur Ton). Mit Leitung, Rechten und
        Rufnummer des Anschlusses `absender`; 110/112 gehen so nicht (Wählplan konferenz-wahl)."""
        need()
        b = request.get_json(silent=True)
        b = b if isinstance(b, dict) else {}
        if nr not in {r["number"] for r in raeume(an.db)}:
            abort(404)
        ziel = re.sub(r"[\s()/.-]", "", str(b.get("nummer") or ""))
        ziel = "00" + ziel[1:] if ziel.startswith("+") else ziel
        absender = str(b.get("absender") or "")
        if not re.fullmatch(r"[0-9]{2,20}", ziel):
            return jsonify({"ok": False, "error": "Rufnummer: nur Ziffern, zum Beispiel 0171 1234567."}), 400
        if absender not in {a["nummer"] for a in an.daten().anschluesse}:
            return jsonify({"ok": False, "error": "Bitte den Anschluss wählen, über den angerufen wird."}), 400
        an.ami.run({"Action": "Originate", "Channel": f"Local/{ziel}@konferenz-wahl/n", "Context": "vk-raum", "Exten": nr,
                    "Priority": "1", "Timeout": "45000", "Async": "true", "CallerID": f'"Konferenz" <{nr}>',
                    "Variable": f"__KONFNR={absender},KONFZIEL={ziel}"})
        return jsonify({"ok": True})

    @app.get("/api/videokonferenz/abschriften")
    def vk_abschriften():
        need()
        return weiter("GET", "/abschriften")

    @app.route("/api/videokonferenz/abschriften/<datei>", methods=["GET", "DELETE"])
    def vk_abschrift(datei: str):
        need()
        if not RE_DATEI.fullmatch(datei) or ".." in datei:
            abort(404)
        return weiter(request.method, f"/abschriften/{datei}")

    @app.get("/api/videokonferenz/aufnahmen")
    def vk_aufnahmen():
        need()
        return weiter("GET", "/aufnahmen")

    @app.route("/api/videokonferenz/aufnahmen/<datei>", methods=["GET", "DELETE"])
    def vk_aufnahme(datei: str):
        """MP4 stückweise durchreichen (oft über 1 GB), mit Range zum Springen; ?laden=1 = speichern statt abspielen"""
        need()
        if not RE_AUFNAHME.fullmatch(datei):
            abort(404)
        if request.method == "DELETE":
            return weiter("DELETE", f"/aufnahmen/{datei}")
        kopf = {"Range": request.headers["Range"]} if request.headers.get("Range") else {}
        try:
            a = urllib.request.urlopen(urllib.request.Request(f"{_url()}/aufnahmen/{datei}", headers=kopf), timeout=30)
        except urllib.error.HTTPError as e:
            return Response(status=e.code, headers={k: v for k, v in e.headers.items() if k == "Content-Range"})
        except (OSError, ValueError):
            return jsonify({"ok": False, "error": "Brücke nicht erreichbar"}), 502

        def stuecke():
            with a:
                while d := a.read(262144):
                    yield d
        antwort = Response(stuecke(), status=a.status, content_type="video/mp4",
                           headers={k: a.headers[k] for k in ("Content-Length", "Content-Range", "Accept-Ranges") if a.headers.get(k)})
        antwort.call_on_close(a.close)
        if request.args.get("laden"):
            antwort.headers["Content-Disposition"] = f'attachment; filename="Webinar-{datei}"'
        return antwort
