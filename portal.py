"""
portal.py - Benutzerseite und Rechte fuer telrise

Zwei Rollen:
  * Administratoren (lokaler Benutzer, OIDC-Gruppe aus TELRISE_ADMIN_GROUPS): die bisherige Seite "/" mit allem
  * Benutzer: nur die Seite "/me" mit den eigenen Rufnummern:
      - Voicemail der eigenen Postfaecher anhoeren, als gehoert markieren, loeschen
      - Faxe senden (Absender: eigene Nummern) und die empfangenen Faxe der eigenen Faxnummern
      - Kurzwahltasten der eigenen Telefone
      - Telefonbuch (gemeinsam fuer alle): Namen zu Rufnummern eintragen
      - Gespraechsaufzeichnungen, an denen eine der eigenen Rufnummern beteiligt war (anhoeren, herunterladen)

Welche Rufnummern (Durchwahlen, Faxnummern) zu welchem Benutzer gehoeren, legt der Administrator fest
(Tab Benutzer). Ablage: Datenbank (db.py, telrise-users).

Benutzervorlagen legen fest, welche Leistungsmerkmale die Benutzerseite zeigt (MERKMALE); Voicemail und Rufumleitung
gibt es immer. Ohne Vorlage gilt die Standardvorlage, gibt es keine, sieht der Benutzer alles.

Die Benutzerseite nutzt fuer Aktionen die vorhandenen API-Aufrufe; guard() laesst fuer Benutzer nur diese
zu und prueft, dass Postfach, Fax oder Telefon zu den eigenen Rufnummern gehoert.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from pathlib import Path

from flask import jsonify, redirect, request, send_file

from auth import OPEN_PATHS
from db import open_db
from praesenz import normal as praesenz_normal

BASE = Path(__file__).resolve().parent
RE_NUM = re.compile(r"^\+?[0-9*#]{1,32}$")


# Waehlbare Leistungsmerkmale der Benutzerseite: Name, Karte in user.html, Aufrufe (nur dafuer), letzter Wert ohne Bedeutung.
# Eine neue Karte in user.html hier eintragen, sonst sehen sie alle.
MERKMALE = {
    "besetztanzeige": ("Besetztanzeige und Kalender", "u-bz", r"/api/praesenz/.*", False),
    "assistenz": ("Assistenz mit KI-Assistent", "u-assistenz", r"/api/(?:assistenz|ki)/.*", True),
    "reservierung": ("Konferenz reservieren", "reservierung-card", r"/api/reservierung(?:/.*)?", True),
    "outlook": ("Konferenzen im Kalender", "outlook-card", r"/api/outlook(?:/.*)?", True),
    "aufzeichnungen": ("Gesprächsaufzeichnungen", "u-rec", r"/api/recording/.*", False),
    "fax": ("Fax", "u-fax", r"/api/vmapps/fax/.*", False),
    "faxapi": ("Fax-API", "faxapi-card", r"/api/fax-api(?:/.*)?", True),
    "kurzwahl": ("Kurzwahltasten", "u-sd", r"/api/phonebook/speeddials/.*", False),
    "telefone": ("Meine Telefone", "u-tel", r"/api/cisco/neustart/.*", True),
    "medien": ("Klingeltöne und Hintergründe", "u-med",
               r"/api/(?:cisco/(?:medien|hintergrund|klingelton)|eigen/klingelton)(?:/.*)?", True),
    "eigenbuch": ("Mein Telefonbuch", "u-eb", r"/api/eigen/telefonbuch(?:/.*)?", True),
    "telefonbuch": ("Zentrales Telefonbuch", "u-pb", r"/api/phonebook/entries(?:/.*)?", False),
}


# Wer telrise-users ändert (diese Datei, adsync.py, auth.py), liest, ändert und schreibt unter dieser Sperre
LOCK = threading.RLock()


class PortalError(ValueError):
    pass


# Drei Stufen (auth.whoami, Feld „rolle“): benutzer, verwalter, admin. Verwalter dürfen alles außer dem, was hier steht:
# Versionen wechseln (Update, Zurück, Sicherung einspielen, auch am anderen Server) und Rollen vergeben. Weitere Stellen
# prüfen im Aufruf selbst mit app.config["NUR_ADMIN"](): automatische Updates (dienste.py), Update des Proxys
# (standort_proxy.py), Gruppen für Administratoren und Verwalter (anmeldung.py).
NUR_ADMIN = [("POST", r"/api/dienste/((partner/)?(update|zurueck|einspielen)|zugang|support)"),
             ("PUT", r"/api/users/.+/rolle")]
NUR_ADMIN_TEXT = "Keine Berechtigung (nur für Administratoren, nicht für Verwalter)."


def laden(db) -> dict:
    d = db.get("telrise-users", {})
    d.setdefault("users", {})
    d.setdefault("seen", {})
    d.setdefault("vorlagen", {})            # id -> {"name", "merkmale": [...], "standard": bool}
    return d


def ausgeblendet(d: dict, u: dict) -> set[str]:
    """Merkmale, die der Benutzer nicht sieht. Die Standardvorlage gilt nicht für Administratoren."""
    vid = d["users"].get(u.get("key", ""), {}).get("vorlage")
    v = d["vorlagen"].get(vid) if vid else None
    if v is None and not u.get("admin"):
        v = next((x for x in d["vorlagen"].values() if x.get("standard")), None)
    return set() if v is None else set(MERKMALE) - set(v["merkmale"])


def nummer_entfernen(db, nummer: str) -> None:
    """Anschluss gelöscht: Niemand behält die Nummer, sonst käme er an Voicemail und Aufnahmen dessen, der sie später
    bekommt. Einem Benutzer aus dem AD ohne weitere Nummer ordnet der Abgleich danach wieder selbst zu."""
    with LOCK:
        d, neu = laden(db), False
        for u in d["users"].values():
            for feld in ("numbers", "numbers_gesperrt"):
                if nummer in (u.get(feld) or []):
                    u[feld], neu = [n for n in u[feld] if n != nummer], True
                    if u.get("ad") and u.get("zuordnung") == "hand" and not u[feld]:
                        u["zuordnung"] = "ad"
        if neu:
            db.put("telrise-users", d)


def speichern(app, db, d: dict) -> None:
    db.put("telrise-users", d)
    # Adressen für Anrufe von draußen (phoneapp.write_sip_aliases) neu schreiben
    f = app.config.get("SIP_ALIASES")
    if f:
        f()
    if app.config.get("EIGENBUCH"):         # Anschlüsse eines Benutzers geändert: sein Telefonbuch zieht mit
        app.config["EIGENBUCH"]["benutzer_geaendert"]()


def register(app, router, demo: bool, cfgdir: Path) -> None:  # noqa: ARG001
    db = open_db(cfgdir)
    lock = LOCK

    def load() -> dict:
        return laden(db)

    def save(d: dict) -> None:
        speichern(app, db, d)

    def me() -> dict | None:
        auth = app.config.get("AUTH") or {}
        f = auth.get("whoami")
        return f() if f else {"admin": True, "key": "", "name": ""}

    app.config["ANGEMELDET"] = me

    def verwalter(key: str) -> bool:
        """Im Tab Benutzer zum Verwalter gemacht (auth.whoami fragt für jeden, der nicht schon Administrator ist)"""
        v = load()["users"].get(key, {})
        return v.get("rolle") == "verwalter" and not v.get("gesperrt")

    app.config["VERWALTER"] = verwalter

    def nur_admin():
        """Antwort 403 für Verwalter, sonst None: für Aufrufe, die nur zum Teil gesperrt sind"""
        if (me() or {}).get("rolle") == "verwalter":
            return jsonify(ok=False, error=NUR_ADMIN_TEXT), 403
        return None

    app.config["NUR_ADMIN"] = nur_admin

    def sip_domains() -> list[str]:
        f = app.config.get("SIP_DOMAINS")
        return f() if f else []

    def my_numbers(u: dict) -> list[str]:
        return list(load()["users"].get(u.get("key", ""), {}).get("numbers", []))

    # ---------------- was gehoert dem Benutzer ----------------

    def vm():
        return app.config.get("VOICEMAIL") or {}

    def fax():
        return app.config.get("FAX") or {}

    def pb():
        return app.config.get("PHONEBOOK") or {}

    def rec():
        return app.config.get("RECORDING") or {}

    def box_numbers(nums: list[str]) -> list[str]:
        """Nummern mit Postfach, ohne CME auch die Gruppen des Benutzers (postfach.py)"""
        v = vm()
        if not v:
            return []
        if "boxes" in v:
            return list(dict.fromkeys(b for n in nums for b in v["boxes"](n)))
        boxes = v["settings"]()["mailboxes"]
        return [n for n in nums if n in boxes]

    def my_boxes(nums: list[str]) -> set[str]:
        return {vm()["mbid"](n) for n in box_numbers(nums)}

    def my_pools(nums: list[str]) -> list[dict]:
        try:
            pools = pb()["pools"]()
        except Exception:
            return []
        return [p for p in pools if set(p["lines"]) & set(nums)]

    def my_phones(nums: list[str]) -> list[dict]:
        """Cisco-Telefone (nur ohne CME) mit einer Leitung des Benutzers"""
        f = (app.config.get("CISCO") or {}).get("telefone")
        return [g for g in f() if set(g["nummern"]) & set(nums)] if f else []

    def fax_meta(path: Path) -> dict:
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return {}

    # ---------------- Rechte ----------------

    # Fuer Benutzer erlaubte vorhandene Aufrufe: (Methode, Muster, Pruefung)
    def chk_box(m, nums):
        return m.group(1) in my_boxes(nums)

    def chk_fax_in(m, nums):
        d = fax().get("faxdir")
        return bool(d) and fax_meta(d / f"{m.group(1)}.json").get("number") in nums

    def chk_fax_out(m, nums):
        d = fax().get("outdir")
        return bool(d) and fax_meta(d / f"{m.group(1)}.json").get("from") in nums

    def chk_fax_send(m, nums):  # noqa: ARG001
        return (request.form.get("from") or "").strip() in nums

    def chk_pool(m, nums):
        return any(p["tag"] == m.group(1) for p in my_pools(nums))

    def chk_geraet(m, nums):
        return any(g["name"] == m.group(1) for g in my_phones(nums))

    def chk_rec(m, nums):
        r = rec()
        return bool(r) and r["may"](m.group(1), nums)

    def always(m, nums):  # noqa: ARG001
        return True

    def zentral_erlaubt() -> bool:
        """Dürfen Benutzer das zentrale Telefonbuch ändern? (Tab Telefonbuch, ab Werk ja)"""
        return bool(pb().get("benutzer") and pb()["benutzer"]())

    def chk_buch(m, nums):  # noqa: ARG001
        return zentral_erlaubt()

    def medien():
        return app.config.get("MEDIEN") or {}

    def chk_medien(m, nums):  # noqa: ARG001
        return bool(medien()) and medien()["erlaubt"]()

    def chk_medium(m, nums):  # noqa: ARG001
        return bool(medien()) and medien()["von"](m.group(1)) == (me() or {}).get("key")

    def chk_nummer(m, nums):
        """Besetztanzeige: die Nummer im Pfad gehört dem Benutzer (letzte 8 Ziffern wie phoneapp.tail)"""
        n = praesenz_normal(m.group(1))
        return bool(n) and n in {praesenz_normal(x) for x in nums}

    RULES = [
        ("GET", r"/api/voicemail/audio/(\d+)/[A-Za-z]+/(?:msg\d{4}|m\d+-[0-9a-f]+)", chk_box),
        ("GET", r"/api/voicemail/video/(\d+)/[A-Za-z]+/m\d+-[0-9a-f]+", chk_box),
        ("GET", r"/api/voicemail/ansage/([0-9]{1,20})", chk_nummer),       # Video-Ansage (video_ansage.py)
        ("POST", r"/api/voicemail/ansage/([0-9]{1,20})", chk_nummer),
        ("DELETE", r"/api/voicemail/ansage/([0-9]{1,20})", chk_nummer),
        ("DELETE", r"/api/voicemail/messages/(\d+)/[A-Za-z]+/(?:msg\d{4}|m\d+-[0-9a-f]+)", chk_box),
        ("POST", r"/api/voicemail/messages/(\d+)/[A-Za-z]+/(?:msg\d{4}|m\d+-[0-9a-f]+)/move", chk_box),
        ("GET", r"/api/vmapps/fax/files/([0-9A-Za-z._\-]{1,80})\.pdf", chk_fax_in),
        ("DELETE", r"/api/vmapps/fax/files/([0-9A-Za-z._\-]{1,80})", chk_fax_in),
        ("POST", r"/api/vmapps/fax/send", chk_fax_send),
        ("GET", r"/api/vmapps/fax/sent/([0-9a-f]{10,40})\.pdf", chk_fax_out),
        ("POST", r"/api/vmapps/fax/sent/([0-9a-f]{10,40})/retry", chk_fax_out),
        ("DELETE", r"/api/vmapps/fax/sent/([0-9a-f]{10,40})", chk_fax_out),
        ("GET", r"/api/recording/files/([0-9]{8}-[0-9]{6}-[0-9a-f]{6})", chk_rec),
        ("PUT", r"/api/phonebook/speeddials/([^/]{1,60})", chk_pool),
        ("POST", r"/api/cisco/neustart/([^/]{1,60})", chk_geraet),
        ("PUT", r"/api/voicemail/mein/([0-9]{1,20})", chk_nummer),
        ("POST", r"/api/phonebook/entries", chk_buch),
        ("PUT", r"/api/phonebook/entries/[0-9A-Za-z]{1,40}", chk_buch),
        ("DELETE", r"/api/phonebook/entries/[0-9A-Za-z]{1,40}", chk_buch),
        # persönliches Telefonbuch (eigenbuch.py): immer nur das eigene
        ("GET", r"/api/eigen/telefonbuch", always),
        ("POST", r"/api/eigen/telefonbuch(?:/import)?", always),
        ("PUT", r"/api/eigen/telefonbuch/[0-9a-f]{1,40}", always),
        ("DELETE", r"/api/eigen/telefonbuch/[0-9a-f]{1,40}", always),
        # Hintergründe und Klingeltöne (cisco_medien.py): löschen nur eigene
        ("GET", r"/api/cisco/medien", always),
        ("GET", r"/api/cisco/medien/bild/[^/]{1,80}", always),
        ("GET", r"/api/cisco/klingelton/[^/]{1,80}", always),
        ("POST", r"/api/cisco/(?:hintergrund|klingelton)", chk_medien),
        ("DELETE", r"/api/cisco/(?:hintergrund|klingelton)/([^/]{1,80})", chk_medium),
        ("PUT", r"/api/eigen/klingelton/([0-9]{1,20})", chk_nummer),
        # Reservierungen: Der Server zeigt und löscht für Benutzer nur eigene; Räume freigeben darf nur der Administrator
        ("GET", r"/api/reservierung", always),
        ("POST", r"/api/reservierung", always),
        ("DELETE", r"/api/reservierung/[0-9a-f]{16}", always),
        ("PUT", r"/api/reservierung/[0-9a-f]{16}/moderatoren", always),
        ("GET", r"/api/reservierung/[0-9a-f]{16}\.ics", always),
        ("PUT", r"/api/reservierung/auto/([0-9]{1,20})", chk_nummer),
        # Outlook-Add-in (outlook_web.py): Manifest und eigene Schlüssel
        ("GET", r"/api/outlook(?:/manifest\.xml)?", always),
        ("POST", r"/api/outlook", always),
        ("DELETE", r"/api/outlook/[0-9a-f]{8}", always),
        # Fax-API (fax_api.py): eigene Schlüssel
        ("GET", r"/api/fax-api", always),
        ("POST", r"/api/fax-api", always),
        ("DELETE", r"/api/fax-api/[0-9a-f]{8}", always),
        ("GET", r"/api/umleitung/mein", always),
        ("PUT", r"/api/umleitung/mein/([0-9]{1,20})", chk_nummer),
        ("GET", r"/api/assistenz/(?:mein|buch)", always),
        ("PUT", r"/api/assistenz/mein/([0-9]{1,20})", chk_nummer),
        ("PUT", r"/api/assistenz/chef/[0-9]{1,20}", always),       # prüft assistenz.py: nur, wem der Chef es erlaubt
        ("GET", r"/api/ki/mein", always),
        ("PUT", r"/api/ki/mein/([0-9]{1,20})", chk_nummer),
        ("GET", r"/api/praesenz/mein", always),
        ("PUT", r"/api/praesenz/mein/(\+?[0-9]{1,20})", chk_nummer),
        ("POST", r"/api/praesenz/mein/(\+?[0-9]{1,20})/quellen", chk_nummer),
        ("PUT", r"/api/praesenz/mein/(\+?[0-9]{1,20})/quellen/[0-9a-f]{1,16}", chk_nummer),
        ("DELETE", r"/api/praesenz/mein/(\+?[0-9]{1,20})/quellen/[0-9a-f]{1,16}", chk_nummer),
    ]
    OPEN_PREFIX = ("/static/", "/login", "/logout", "/auth/", "/healthz", "/ipphone/")
    OPEN_EXACT = {"/me", "/me/jabber", "/api/me", "/api/user", "/api/auth/info"}

    def remember(u: dict) -> None:
        """Angemeldete Benutzer merken (Auswahlliste fuer die Zuordnung), hoechstens einmal pro Stunde."""
        key = u.get("key")
        if not key:
            return
        with lock:
            d = load()
            s = d["seen"].get(key, {})
            if time.time() - s.get("ts", 0) < 3600 and s.get("admin") == u.get("admin") and s.get("rolle") == u.get("rolle"):
                return
            d["seen"][key] = {"name": u.get("name", ""), "email": u.get("email", ""), "provider": u.get("provider", ""),
                              "admin": bool(u.get("admin")), "rolle": u.get("rolle", ""), "ts": int(time.time())}
            save(d)

    @app.before_request
    def guard():
        path = request.path
        if path.startswith(("/ipphone/", "/static/", "/healthz", "/login", "/auth/", "/client/", "/vmrest/")):
            return None
        u = me()
        if u is None:
            # Nicht angemeldet: auth.require_login hat schon abgewiesen. Endet die Sitzung genau zwischen beiden
            # Prüfungen (Sperre durch den AD-Abgleich), darf die Anfrage nicht ungeprüft weiterlaufen.
            if path.startswith(OPEN_PATHS):
                return None
            if path.startswith("/api/"):
                return jsonify(ok=False, error="Nicht angemeldet", login="/login"), 401
            return redirect("/login")
        try:
            remember(u)
        except Exception:
            pass
        if u.get("admin"):
            if u.get("rolle") == "verwalter" and any(request.method == m and re.fullmatch(rx, path) for m, rx in NUR_ADMIN):
                return jsonify(ok=False, error=NUR_ADMIN_TEXT), 403
            return None
        if path == "/":
            return redirect("/me")
        if path.startswith(OPEN_PREFIX) or path in OPEN_EXACT:
            return None
        if any(re.fullmatch(MERKMALE[k][2], path) for k in ausgeblendet(load(), u)):
            return jsonify(ok=False, error="Dieses Leistungsmerkmal ist für dich nicht freigeschaltet."), 403
        nums = my_numbers(u)
        for method, rx, check in RULES:
            m = re.fullmatch(rx, path)
            if m and request.method == method:
                if check(m, nums):
                    return None
                break
        if path.startswith("/api/"):
            return jsonify(ok=False, error="Keine Berechtigung (nur für Administratoren)."), 403
        return redirect("/me")

    @app.errorhandler(PortalError)
    def on_err(e):
        return jsonify(ok=False, error=str(e)), 400

    # ---------------- Benutzerseite ----------------

    @app.get("/static/user.js")
    def user_js():
        return send_file(BASE / "static" / "user.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/users.js")
    def users_js():
        return send_file(BASE / "static" / "users.js", mimetype="text/javascript", max_age=0)

    @app.get("/me")
    def user_page():
        # gleiche Gestaltung wie die Administration: <head> (Stile) aus kopf.html
        head = (BASE / "static" / "kopf.html").read_text(encoding="utf-8").replace("<title>Telrise</title>", "<title>Telefon</title>")
        body = (BASE / "static" / "user.html").read_text(encoding="utf-8")
        aus = ausgeblendet(load(), me() or {})      # per Stil: die Skripte der Karten blenden sich selbst ein und aus
        if aus:
            head += "<style>" + ",".join("#" + MERKMALE[k][1] for k in sorted(aus)) + "{display:none!important}</style>\n"
        return head + "</head>\n" + body, 200, {"Content-Type": "text/html; charset=utf-8",
                                                "Cache-Control": "no-cache"}

    @app.get("/api/user")
    def user_data():
        u = me() or {}
        nums = my_numbers(u)
        aus = ausgeblendet(load(), u)
        out = {"ok": True, "user": {k: u.get(k) for k in ("name", "email", "provider", "admin", "rolle")}, "numbers": [],
               "voicemail": [], "fax": {"enabled": False}, "pools": [], "phonebook": [], "recordings": None, "umleitung": "UMLEITUNG" in app.config,
               "ausgeblendet": sorted(aus)}
        v = vm()
        dns = {}
        try:
            dns = {n["number"]: n for n in app.config["ANLAGE"].numbers()}
        except Exception as e:
            out["error"] = f"Router: {type(e).__name__}: {e}"
        f = fax()
        faxnums = {x["number"]: x for x in (f["numbers"]() if f else [])}
        for n in nums:
            kind = "fax" if n in faxnums else ("phone" if n in dns else "unknown")
            name = (dns.get(n) or {}).get("name") or (faxnums.get(n) or {}).get("name", "")
            out["numbers"].append({"number": n, "name": name, "kind": kind})
        if v and v.get("enabled"):
            boxes = v["settings"]()["mailboxes"]
            for n in box_numbers(nums):
                msgs = v["messages"](v["mbid"](n))
                name = v["name"](n) if "name" in v else (dns.get(n) or {}).get("name", "")
                out["voicemail"].append({"number": n, "id": v["mbid"](n), "name": name,
                                         "email": boxes[n].get("email", ""), "messages": msgs,
                                         "new": sum(m["folder"] == "INBOX" for m in msgs)})
        an = f.get("enabled") if f else None
        if "fax" not in aus and (an() if callable(an) else an):       # ohne CME: Funktion (Modul Fax)
            mine = set(nums)
            out["fax"] = {"enabled": True,
                          "numbers": [x for x in faxnums.values() if x["number"] in mine],
                          "received": [r for r in f["received"]() if r.get("number") in mine],
                          "sent": [j for j in f["sent"]() if j.get("from") in mine],
                          "senders": [{"number": n["number"], "name": n["name"],
                                       **({"gesperrt": not f["abgehend"](n["number"])} if "abgehend" in f else {})}
                                      for n in out["numbers"] if n["kind"] in ("fax", "phone")]}
        out["pools"] = [{"tag": p["tag"], "desc": p["desc"], "type": p["type"], "lines": p["lines"], "speed": p["speed"],
                         **{k: p[k] for k in ("frei", "tasten", "modul") if k in p}} for p in (my_pools(nums) if "kurzwahl" not in aus else [])]
        if app.config.get("CISCO"):             # ohne CME: BLF-Tasten, eigene Telefone neu starten
            out["intern"] = [{"number": n, "name": d.get("name", "")} for n, d in sorted(dns.items())]
            out["telefone"] = my_phones(nums) if not {"telefone", "medien"} <= aus else []
        if v and "einstellungen" in v:          # ohne CME: PIN, E-Mail und Klingelzeit des eigenen Postfachs
            out["postfaecher"] = v["einstellungen"](nums)
            # voicemail.<name>@<Domain>: ohne Klingeln in dieses Postfach (phoneapp.write_sip_aliases)
            dom, adr = (sip_domains() or [""])[0], app.config.get("SIP_ADRESSEN", list)()
            for p in out["postfaecher"]:
                p["direkt"] = next((f"voicemail.{a['local']}@{dom}" for a in adr if dom and a["nummer"] == p["nummer"]), "")
        r = rec()
        if "aufzeichnungen" not in aus and r and r["enabled"]():
            try:
                out["recordings"] = r["list"](nums)
            except Exception as e:
                out["recordings"] = []
                out["error"] = f"Aufzeichnungen: {type(e).__name__}: {e}"
        if "telefonbuch" not in aus and pb().get("entries"):
            out["phonebook"] = sorted(pb()["entries"](), key=lambda e: (bool(e.get("name")), -e.get("last", 0)))
        out["zentral_aendern"] = bool(u.get("admin")) or zentral_erlaubt()
        if "eigenbuch" not in aus and app.config.get("EIGENBUCH"):         # ohne CME
            out["eigenbuch"] = app.config["EIGENBUCH"]["eintraege"]()
        if "medien" not in aus and medien():
            mit_app = {str(v.get("number") or "") for v in (app.config.get("PHONEAPP_MOBILE") or {"mobiles": dict})["mobiles"]().values()
                       if v.get("art") != "telefon"}
            out["medien"] = {**medien()["liste"](), "hochladen": bool(u.get("admin")) or medien()["erlaubt"](),
                             "app": {n: medien()["ton"](n) for n in nums if n in mit_app}}
        return jsonify(out)

    # ---------------- Administration: Zuordnung Benutzer -> Rufnummern ----------------

    @app.get("/api/users")
    def users_get():
        d = load()
        f = fax()
        try:
            dns = [{**n, "kind": "phone"} for n in app.config["ANLAGE"].numbers()]
        except Exception:
            dns = []
        faxes = [{"number": x["number"], "name": x.get("name", ""), "kind": "fax"} for x in (f["numbers"]() if f else [])]
        keys = sorted(set(d["users"]) | set(d["seen"]))
        users = [{"key": k, "numbers": d["users"].get(k, {}).get("numbers", []),
                  "sip_domain": d["users"].get(k, {}).get("sip_domain", ""),
                  "vorlage": d["users"].get(k, {}).get("vorlage", ""), **d["seen"].get(k, {}),
                  # rolle: Stand der letzten Anmeldung (auch aus Gruppen); verwalter: hier im Tab eingetragen
                  "rolle": "verwalter" if d["users"].get(k, {}).get("rolle") == "verwalter" and not d["seen"].get(k, {}).get("admin")
                  else d["seen"].get(k, {}).get("rolle") or ("admin" if d["seen"].get(k, {}).get("admin") else "benutzer"),
                  "verwalter": d["users"].get(k, {}).get("rolle") == "verwalter"} for k in keys]
        zusatz = {}
        if app.config.get("ANMELDUNG"):         # nur ohne CME: Abgleich mit dem AD und Anmeldung über Pocket ID
            for u in users:
                v = d["users"].get(u["key"], {})
                ad, nums = v.get("ad"), v.get("numbers", [])
                u.update(name=v.get("name") or u.get("name", ""), ad=bool(ad), ad_nummer=(ad or {}).get("nummer", ""),
                         hand=bool(ad) and v.get("zuordnung") == "hand", gesperrt=bool(v.get("gesperrt")),
                         gebunden=bool(v.get("sub")),
                         kein_anschluss=bool(ad and not v.get("gesperrt") and not nums and v.get("zuordnung") == "ad"))
            zusatz = {"anmeldung": True, "ad_an": app.config["ANMELDUNG"].ad()["an"]}
        return jsonify(ok=True, users=users, numbers=dns + faxes, me=(me() or {}).get("key", ""), domains=sip_domains(),
                       rolle=(me() or {}).get("rolle", "admin"),
                       vorlagen=[{"id": i, **v} for i, v in sorted(d["vorlagen"].items(), key=lambda x: x[1]["name"].lower())],
                       merkmale=[{"id": k, "name": m[0]} for k, m in MERKMALE.items()], **zusatz)

    # ---------------- Benutzervorlagen: welche Leistungsmerkmale die Benutzerseite zeigt ----------------

    @app.post("/api/benutzervorlagen")
    @app.put("/api/benutzervorlagen/<vid>")
    def vorlage_speichern(vid=None):
        b = request.get_json(force=True) or {}
        name = " ".join(str(b.get("name") or "").split())
        merkmale = b.get("merkmale")
        if not name or len(name) > 60:
            raise PortalError("Name der Vorlage: 1 bis 60 Zeichen.")
        if not isinstance(merkmale, list) or any(m not in MERKMALE for m in merkmale):
            raise PortalError("Unbekanntes Leistungsmerkmal.")
        with lock:
            d = load()
            if vid is not None and vid not in d["vorlagen"]:
                raise PortalError("Diese Vorlage gibt es nicht.")
            if any(v["name"].lower() == name.lower() for i, v in d["vorlagen"].items() if i != vid):
                raise PortalError(f"Eine Vorlage „{name}“ gibt es schon.")
            if b.get("standard"):               # höchstens eine
                for v in d["vorlagen"].values():
                    v["standard"] = False
            vid = vid or secrets.token_hex(4)
            d["vorlagen"][vid] = {"name": name, "merkmale": [m for m in MERKMALE if m in merkmale],
                                  "standard": bool(b.get("standard"))}
            save(d)
        return jsonify(ok=True, id=vid)

    @app.delete("/api/benutzervorlagen/<vid>")
    def vorlage_loeschen(vid):
        with lock:
            d = load()
            if vid not in d["vorlagen"]:
                raise PortalError("Diese Vorlage gibt es nicht.")
            wer = sorted(u.get("name") or k for k, u in d["users"].items() if u.get("vorlage") == vid)
            if wer:                             # sonst sähen diese Benutzer plötzlich mehr
                raise PortalError(f"Wird noch benutzt: {', '.join(wer[:5])}{' …' if len(wer) > 5 else ''}")
            del d["vorlagen"][vid]
            save(d)
        return jsonify(ok=True)

    @app.put("/api/users/<path:key>/vorlage")
    def users_vorlage(key):
        key = key.strip().lower()
        vid = str((request.get_json(force=True) or {}).get("vorlage") or "")
        with lock:
            d = load()
            if vid and vid not in d["vorlagen"]:
                raise PortalError("Diese Vorlage gibt es nicht.")
            if key not in d["users"] and key not in d["seen"]:
                raise PortalError("Diesen Benutzer gibt es nicht.")
            u = d["users"].setdefault(key, {"numbers": []})
            u.pop("vorlage", None)
            if vid:
                u["vorlage"] = vid
            elif not any(u.values()):           # sonst nichts gespeichert
                del d["users"][key]
            save(d)
        return jsonify(ok=True)

    @app.put("/api/users/<path:key>/rolle")
    def users_rolle(key):
        """{"rolle": "verwalter" | "benutzer"}: Verwalter darf alles außer Updates. Administratoren kommen aus den Gruppen
        (Tab Anmeldung) oder sind der lokale Benutzer; nur sie rufen das auf (NUR_ADMIN)."""
        key = key.strip().lower()
        rolle = str((request.get_json(force=True) or {}).get("rolle") or "")
        if rolle not in ("verwalter", "benutzer"):
            raise PortalError("Rolle: Benutzer oder Verwalter.")
        if not key or len(key) > 200:
            raise PortalError("Ungültiger Benutzer.")
        with lock:
            d = load()
            u = d["users"].setdefault(key, {"numbers": []})         # auch vorab eingetragene, die sich noch nie angemeldet haben
            if u.get("gesperrt"):
                raise PortalError("Dieser Benutzer ist gesperrt: Er fehlt im AD oder ist dort deaktiviert.")
            u.pop("rolle", None)
            if rolle == "verwalter":
                u["rolle"] = rolle
            elif not any(u.values()):
                del d["users"][key]
            save(d)
        print(f"Benutzer {key}: Rolle {rolle}", flush=True)
        return jsonify(ok=True)

    @app.put("/api/users/<path:key>")
    def users_put(key):
        key = key.strip().lower()
        if not key or len(key) > 200:
            raise PortalError("Ungültiger Benutzer.")
        b = request.get_json(force=True) or {}
        nums = []
        for n in b.get("numbers") or []:
            n = str(n).strip()
            if not RE_NUM.match(n):
                raise PortalError(f"Ungültige Rufnummer: {n}")
            if n not in nums:
                nums.append(n)
        # Absender-Domain für Anrufe nach draußen (leer = wie die E-Mail-Adresse), siehe phoneapp.write_sip_aliases
        sd = str(b.get("sip_domain") or "").strip().lower()
        if sd and sd not in sip_domains():
            raise PortalError(f"Unbekannte SIP-Domain: {sd}")
        with lock:
            d = load()
            old = d["users"].get(key, {})
            if old.get("gesperrt"):
                raise PortalError("Dieser Benutzer ist gesperrt: Er fehlt im AD oder ist dort deaktiviert.")
            if nums or sd or old.get("ad") or old.get("sub") or old.get("vorlage") or old.get("rolle"):
                d["users"][key] = {**old, "numbers": nums, "sip_domain": sd}
                if old.get("ad") and nums != old.get("numbers", []):
                    d["users"][key]["zuordnung"] = "hand"       # ab jetzt ändert der Abgleich die Nummern nicht mehr
                if not sd:
                    d["users"][key].pop("sip_domain")
            else:
                d["users"].pop(key, None)
            save(d)
        return jsonify(ok=True)

    @app.delete("/api/users/<path:key>")
    def users_delete(key):
        key = key.strip().lower()
        with lock:
            d = load()
            old = d["users"].get(key, {})
            if old.get("ad") and not old.get("gesperrt") and app.config.get("ANMELDUNG") and app.config["ANMELDUNG"].ad()["an"]:
                raise PortalError("Dieser Benutzer kommt aus dem AD, der nächste Abgleich brächte ihn zurück.")
            d["users"].pop(key, None)
            d["seen"].pop(key, None)
            save(d)
        return jsonify(ok=True)
