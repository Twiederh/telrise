"""Chat mit Adressen draußen (XMPP): Zentrale der Anlage ohne CME.

Die Föderation Server-zu-Server (s2s, TCP 5269) endet am Rand-Proxy (Dienst xmpp: Prosody mit
kamailio/prosody/mod_telrise_rand.lua). Der Rand reicht Nachrichten durch den WireGuard-Tunnel hierher und holt die
ausgehenden hier ab, immer mit dem Token des Rands und nur über den Tunnelport (standort_proxy.TunnelWeg).
Entschieden wird alles hier: Adresse <-> Anschluss (dieselbe Zuordnung wie Anrufe über Adressen), Domain-Regel,
Ratenbegrenzung. Konten für draußen gibt es nicht.

Dokument `xmpp` = {"an": bool, "domains": [...]}. Ohne Rand-Proxy oder ausgeschaltet ist alles wie ohne dieses
Modul. Der Text und die Adressen stehen nie im Protokoll, nur Domain, Nummer und Länge."""
import os
import re
import threading
import time
from collections import deque
from pathlib import Path

from flask import jsonify, request, send_file

import chat
import domains as domainregel

PORT = 5269
WARTEN_MAX = 25                 # s, Long-Poll des Rands
FRISCH = 60                     # s seit dem letzten Abruf: so lange gilt der XMPP-Dienst am Rand als verbunden
LIMIT_ADRESSE, LIMIT_DOMAIN, LIMIT_GESAMT = 20, 60, 300     # eingehende Nachrichten je Minute
MAX_SID = 1000                  # gemerkte Kennungen gegen doppelte Zustellung
RE_LOCAL = re.compile(r"^[^\s\"&'/:<>@\x00-\x1f\x7f]{1,256}$")
OHNE_ADRESSE = ("Für diese Nummer ist keine Adresse eingetragen. Der Administrator trägt sie im Tab Benutzer ein "
                "(E-Mail-Adresse mit einer Domain, die für XMPP eingeschaltet ist).")
GRUENDE = {
    "item-not-found": "Diese Adresse gibt es nicht.",
    "service-unavailable": "Der Empfänger nimmt keine Nachrichten an.",
    "remote-server-not-found": "Der Server der Adresse ist nicht erreichbar.",
    "remote-server-timeout": "Der Server der Adresse antwortet nicht.",
    "forbidden": "Der Empfänger lehnt die Nachricht ab.",
    "not-allowed": "Der Empfänger lehnt die Nachricht ab.",
    "not-authorized": "Der Empfänger lehnt die Nachricht ab.",
    "policy-violation": "Der Empfänger lehnt die Nachricht ab.",
    "resource-constraint": "Der Empfänger nimmt gerade keine Nachrichten an.",
}


def adresse(roh) -> str:
    """name@domain, klein geschrieben, Domain in Punycode, ohne Ressource; ChatFehler bei Unsinn"""
    t = str(roh or "").strip()
    if t.lower().startswith("xmpp:"):
        t = t[5:]
    local, at, dom = t.split("/", 1)[0].rpartition("@")
    local = local.lower()
    try:
        if not at or not RE_LOCAL.match(local):
            raise ValueError
        dom = domainregel.normalisieren(dom)
        if dom.startswith("*.") or chat.ist_gruppe(f"{local}@{dom}"):
            raise ValueError
    except ValueError:
        raise chat.ChatFehler("Keine gültige Adresse (name@domain).") from None
    return f"{local}@{dom}"


class Rate:
    """Gleitende Minute je Schlüssel"""

    def __init__(self, uhr=time.monotonic):
        self.uhr, self.lock, self.q = uhr, threading.Lock(), {}

    def frei(self, *paare) -> bool:
        """paare = (schluessel, grenze): alle unter der Grenze? Dann zählen alle mit."""
        with self.lock:
            jetzt = self.uhr()
            for k in list(self.q):
                q = self.q[k]
                while q and jetzt - q[0] >= 60:
                    q.popleft()
                if not q:
                    del self.q[k]
            if any(len(self.q.get(k, ())) >= g for k, g in paare):
                return False
            for k, _g in paare:
                self.q.setdefault(k, deque()).append(jetzt)
            return True


class Xmpp:
    def __init__(self, app, an, db):
        self.app, self.anlage, self.db = app, an, db
        self.bedingung = threading.Condition()
        self.zaehler = 0
        self.zuletzt = 0.0              # letzter Abruf des Rands (time.time)
        self.rate = Rate()
        self.sids: deque = deque(maxlen=MAX_SID)
        self.sid_lock = threading.Lock()

    # ---- Einstellung ----
    def dokument(self) -> dict:
        d = self.db.get("xmpp", {})
        d = d if isinstance(d, dict) else {}
        return {"an": d.get("an") is True, "domains": [x for x in d.get("domains") or [] if isinstance(x, str)]}

    def rand(self) -> bool:
        from standort_proxy import rand_id
        return rand_id(self.anlage.db.anlage()) is not None

    def an(self) -> bool:
        """Eingeschaltet, mit Domain, Rand-Proxy und Modul Chat"""
        return bool(self.dokument()["an"] and self.domains() and self.app.config["CHAT_AN"]() and self.rand())

    def domains(self) -> list[str]:
        moeglich = self.app.config["SIP_DOMAINS"]()
        return [d for d in self.dokument()["domains"] if d in moeglich]

    # ---- Zuordnung Adresse <-> Anschluss ----
    def nummer_zu(self, adr: str) -> str:
        local, _, dom = adr.rpartition("@")
        if dom not in self.domains():
            return ""
        return next((chat.kennung(a["nummer"]) for a in self.app.config["SIP_ADRESSEN"]() if a["local"] == local), "")

    def eigene_adresse(self, nr: str, mit: str = "") -> str:
        doms = self.domains()
        if not doms:
            return ""
        n = chat.kennung(nr)
        meine = [a for a in self.app.config["SIP_ADRESSEN"]() if chat.kennung(a["nummer"]) == n]
        if mit and (zuletzt := self.app.config["CHAT"].eigene_adresse(n, mit)) and self.nummer_zu(zuletzt) == n:
            return zuletzt
        if not meine:
            return ""
        a = meine[0]
        return f"{a['local']}@{a['domain'] if a['domain'] in doms else doms[0]}"

    # ---- nach draußen ----
    def ausgehend(self, nr: str, an: str) -> tuple[str, str]:
        """Prüft den Empfänger; liefert (Adresse des Empfängers, eigene Adresse)"""
        ziel = adresse(an)
        dom = ziel.rpartition("@")[2]
        if dom in self.app.config["EIGENE_DOMAINS"]() or dom in self.app.config["SIP_DOMAINS"]():
            raise chat.ChatFehler("Das ist eine Adresse dieser Anlage. Bitte den Anschluss auswählen.")
        if not self.app.config["DOMAIN_REGEL"](dom)[0]:
            raise chat.ChatFehler("Diese Domain ist nicht erlaubt.")
        eigene = self.eigene_adresse(nr, ziel)
        if not eigene:
            raise chat.ChatFehler(OHNE_ADRESSE)
        return ziel, eigene

    def wecken(self) -> None:
        with self.bedingung:
            self.zaehler += 1
            self.bedingung.notify_all()

    def holen(self, bis: int, warten: float) -> list:
        ende = time.monotonic() + warten
        c = self.app.config["CHAT"]
        self.zuletzt = time.time()
        while True:
            with self.bedingung:
                stand = self.zaehler
            if (liste := c.ausgang(bis)):
                # Zwischen Schreiben und Abholen kann die Domain gesperrt worden sein
                gut = []
                for m in liste:
                    if m["von"] and self.app.config["DOMAIN_REGEL"](m["an"].rpartition("@")[2])[0]:
                        gut.append(m)
                    elif (wer := c.status(m["id"], None, "fehler", "Diese Domain ist nicht erlaubt.")):
                        self.app.config["CHAT_EREIGNIS"]([wer])
                if gut:
                    return gut
                bis = max(bis, liste[-1]["id"])
                continue
            rest = ende - time.monotonic()
            if rest <= 0:
                return []
            with self.bedingung:
                if self.zaehler == stand:
                    self.bedingung.wait(min(rest, 5))

    # ---- von draußen ----
    def eingehend(self, d: dict) -> tuple[dict, int]:
        try:
            von, an = adresse(d.get("von")), adresse(d.get("an"))
        except chat.ChatFehler:
            return {"error": "adresse"}, 400
        dom = von.rpartition("@")[2]
        if dom in self.app.config["EIGENE_DOMAINS"]() or not self.app.config["DOMAIN_REGEL"](dom)[0]:
            print(f"XMPP: Nachricht von Domain {dom} abgelehnt (Domain-Regel)", flush=True)
            return {"error": "domain"}, 403
        if not self.rate.frei(("a:" + von, LIMIT_ADRESSE), ("d:" + dom, LIMIT_DOMAIN), ("", LIMIT_GESAMT)):
            print(f"XMPP: zu viele Nachrichten von Domain {dom}", flush=True)
            return {"error": "rate"}, 429
        nr = self.nummer_zu(an)
        if not nr or not self.app.config["CHAT_GERAETE"](nr):
            print(f"XMPP: unbekannter Empfänger (Domain des Absenders: {dom})", flush=True)
            return {"error": "unbekannt"}, 404
        sid = str(d.get("sid") or "")[:200]
        with self.sid_lock:
            if sid and (von, sid) in self.sids:
                return {}, 200
            try:
                m = self.app.config["CHAT"].senden(von, nr, d.get("text"), an)
            except chat.ChatFehler:
                return {"error": "text"}, 400
            if sid:
                self.sids.append((von, sid))
        print(f"XMPP: Domain {dom} -> {nr} ({len(m['text'])} Zeichen)", flush=True)
        self.app.config["CHAT_EREIGNIS"]([nr])
        try:
            self.app.config["CHAT_PUSH"](von, m)
        except Exception as e:  # noqa: BLE001 - die Nachricht ist gespeichert
            print(f"Chat: Push an {nr} gescheitert: {type(e).__name__}", flush=True)
        return {}, 200

    def rueckmeldung(self, d: dict) -> None:
        was, id_ = d.get("status"), d.get("id")
        if was not in ("zugestellt", "gelesen", "fehler") or isinstance(id_, bool) or not isinstance(id_, int) \
                or not 0 < id_ < 2 ** 63:
            return
        try:
            von = adresse(d.get("von"))
        except chat.ChatFehler:
            # Fehler des fremden Servers selbst (Absender = Domain): der Rand prüft ihn gegen das Ziel der Nachricht
            return
        wer = self.app.config["CHAT"].status(id_, von, was, GRUENDE.get(str(d.get("grund")), "Nicht zugestellt."))
        if wer:
            self.app.config["CHAT_EREIGNIS"]([wer])

    def ablauf(self) -> None:
        """Nicht abgeholte Nachrichten nach 24 h als gescheitert eintragen, bei ausgeschaltetem XMPP sofort"""
        aus = not self.an()
        wer = self.app.config["CHAT"].ausgang_abgelaufen(
            aus, "Nachrichten an Adressen sind ausgeschaltet." if aus else "Der Proxy war nicht erreichbar.")
        if wer:
            self.app.config["CHAT_EREIGNIS"](wer)


def register(app, an, db, demo=False) -> Xmpp:
    from standort_proxy import TUNNEL_MERKMAL, aus_tunnel, rand_ids, rand_verteilung, zu_token
    x = Xmpp(app, an, db)
    app.config["XMPP"] = x
    datadir = Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push"))

    def schleife() -> None:
        while True:
            time.sleep(60)
            try:
                x.ablauf()
            except Exception as e:  # noqa: BLE001 - der nächste Lauf versucht es wieder
                print(f"XMPP: Ausgang nicht geprüft ({type(e).__name__})", flush=True)
    if not demo:
        threading.Thread(target=schleife, daemon=True, name="xmpp-ausgang").start()

    # ---- Rand-Proxy (nur durch den Tunnel, Token des Rands) ----
    def rand_pruefen():
        if request.environ.get(TUNNEL_MERKMAL) is not True:
            return jsonify(ok=False, error="Nicht gefunden"), 404
        kopf = request.headers.get("Authorization", "")
        c = an.db.anlage()
        sid = zu_token(c, kopf[7:].strip()) if kopf[:7].lower() == "bearer " else None
        if sid is None or sid not in rand_ids(c):
            return jsonify(ok=False, error="Token fehlt oder ist falsch."), 401
        if not aus_tunnel(c, sid, request.environ):          # nur von der Tunneladresse dieses Rands
            return jsonify(ok=False, error="Abruf nur durch den Tunnel."), 403
        if not x.an():
            return jsonify(ok=False, error="aus"), 409
        request.environ["cme.rand"] = sid
        return None

    def koerper() -> dict:
        d = request.get_json(force=True, silent=True)
        return d if isinstance(d, dict) else {}

    @app.get("/client/v1/standort/xmpp/aus")
    def xmpp_aus():
        if (r := rand_pruefen()) is not None:
            return r
        try:
            bis = min(max(int(request.args.get("bis", "0")), 0), 2 ** 63 - 1)
            warten = min(max(float(request.args.get("warten", "0")), 0), WARTEN_MAX)
        except ValueError:
            return jsonify(ok=False, error="bis ungültig"), 400
        # Zwei Proxys: nur der aktive verschickt, sonst ginge jede Nachricht doppelt hinaus
        v = rand_verteilung(an.db.anlage())
        if v["paar"] and v["aktiv"] != request.environ["cme.rand"]:
            time.sleep(min(warten, 10))
            return jsonify(ok=True, nachrichten=[]), 200, {"Cache-Control": "no-store"}
        return jsonify(ok=True, nachrichten=x.holen(bis, warten)), 200, {"Cache-Control": "no-store"}

    @app.post("/client/v1/standort/xmpp/ein")
    def xmpp_ein():
        if (r := rand_pruefen()) is not None:
            return r
        aus, status = x.eingehend(koerper())
        return jsonify(ok=status == 200, **aus), status

    @app.post("/client/v1/standort/xmpp/status")
    def xmpp_status():
        if (r := rand_pruefen()) is not None:
            return r
        x.rueckmeldung(koerper())
        return jsonify(ok=True)

    # ---- Verwaltung ----
    @app.get("/static/xmpp.js")
    def xmpp_js():
        return send_file(Path(__file__).parent / "static" / "xmpp.js", mimetype="text/javascript", max_age=0)

    def zert_namen() -> list[str]:
        import acme
        try:
            return [n.lower() for n in acme.cert_info((datadir / "tls" / "cert.pem").read_bytes())["names"]]
        except (OSError, ValueError):
            return []

    def stand() -> dict:
        dok, gw = x.dokument(), os.environ.get("SIP_GW_NAME", "").strip().lower()
        namen, aktiv = zert_namen(), x.domains()
        doms = [{"name": d, "aktiv": d in aktiv, "dns": f"_xmpp-server._tcp.{d}",
                 "srv": f"5 0 {PORT} {gw}." if gw else "",
                 "zertifikat": d in namen or "*." + d.split(".", 1)[1] in namen} for d in app.config["SIP_DOMAINS"]()]
        return {"rand": x.rand(), "an": dok["an"], "aktiv": x.an(), "chat": app.config["CHAT_AN"](), "gateway": gw,
                "port": PORT, "domains": doms, "adressen": len(app.config["SIP_ADRESSEN"]()),
                "verbunden": x.an() and time.time() - x.zuletzt < FRISCH}

    @app.get("/api/xmpp")
    def xmpp_lesen():
        return jsonify(ok=True, **stand())

    @app.put("/api/xmpp")
    def xmpp_speichern():
        b = request.get_json(silent=True)
        if not isinstance(b, dict) or not isinstance(b.get("an"), bool) or not isinstance(b.get("domains"), list):
            return jsonify(ok=False, error="Ungültige Anfrage."), 400
        moeglich = app.config["SIP_DOMAINS"]()
        doms = [d for d in moeglich if d in b["domains"]]
        if len(doms) != len(set(map(str, b["domains"]))):
            return jsonify(ok=False, error="Nur eigene SIP-Domains."), 400
        if b["an"]:
            if not x.rand():
                return jsonify(ok=False, error="Dafür braucht die Anlage einen Proxy (Tab Proxy)."), 400
            if not doms:
                return jsonify(ok=False, error="Mindestens eine Domain auswählen."), 400
        db.put("xmpp", {"an": b["an"], "domains": doms})
        x.ablauf()
        x.wecken()
        return jsonify(ok=True, **stand())

    @app.post("/api/xmpp/dns")
    def xmpp_dns():
        """SRV-Einträge im öffentlichen DNS prüfen"""
        import dnscheck
        gw, aus = os.environ.get("SIP_GW_NAME", "").strip().lower(), []
        b = request.get_json(silent=True)
        wahl = b.get("domains") if isinstance(b, dict) and isinstance(b.get("domains"), list) else None
        for d in app.config["SIP_DOMAINS"]():
            if d not in (wahl if wahl is not None else x.domains()):
                continue
            try:
                recs = dnscheck.query(f"_xmpp-server._tcp.{d}", dnscheck.T_SRV)
                gefunden = [f"{p} {w} {pt} {t}." for p, w, pt, t in recs]
                ok = any(pt == PORT and str(t).rstrip(".").lower() == gw for _p, _w, pt, t in recs)
                aus.append({"name": d, "ok": ok, "gefunden": gefunden})
            except Exception as e:  # noqa: BLE001 - Netzfehler je Domain melden
                aus.append({"name": d, "ok": False, "gefunden": [], "fehler": type(e).__name__})
        return jsonify(ok=True, domains=aus)

    return x
