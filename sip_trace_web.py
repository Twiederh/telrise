"""SIP-Trace (nur ohne CME): Kamailio spiegelt per HEPv3 (siptrace) an telrise, telrise behält nur, was zum
gewählten Gerät oder zur gewählten Leitung gehört. Steuerung über Kamailios RPC siptrace.status on|off: an nur
während eines Traces, beim Start von telrise immer aus. Einer gleichzeitig, höchstens 60 min, siehe sip_trace.py."""
import ipaddress
import json
import os
import socket
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable

import sip_trace as T
import traefik_dyn

TRACE_PORT = 9060
TAKT_S = 10                 # Ablauf, Zustand in Kamailio
ADRESSEN_S = 30             # Adressen des Ziels neu (Gerät zieht um, Leitung meldet sich neu an)


class Fehler(Exception):
    def __init__(self, text: str, code: int = 400):
        super().__init__(text)
        self.code = code


def kamailio_rpc(url: str) -> Callable[..., object]:
    """JSON-RPC an Kamailio; jeder Fehler wird OSError"""
    def rpc(methode: str, *params):
        body = json.dumps({"jsonrpc": "2.0", "method": methode, "params": list(params), "id": 1}).encode()
        try:
            import standort_status
            req = urllib.request.Request(url, body, standort_status.rpc_kopf())
            with urllib.request.urlopen(req, timeout=3) as r:      # nur Docker-Netz bzw. HOST_IP
                j = json.loads(r.read(20_000_000))
        except ValueError as e:
            raise OSError(f"Antwort unlesbar: {e}") from None
        if not isinstance(j, dict) or "error" in j:
            raise OSError(str(j.get("error") if isinstance(j, dict) else j))
        return j.get("result")
    return rpc


def _htable(antwort: object) -> dict[str, str]:
    """htable.dump: [{"entry", "size", "slot": [{"name", "value", "type"}]}] -> {name: value}"""
    out = {}
    if isinstance(antwort, list):
        for e in antwort:
            for s in (e.get("slot") or []) if isinstance(e, dict) else []:
                if isinstance(s, dict) and isinstance(s.get("name"), str):
                    out[s["name"]] = str(s.get("value", ""))
    return out


def _ist_an(antwort: object) -> bool:
    if isinstance(antwort, (list, tuple)):
        return any(_ist_an(a) for a in antwort)
    if isinstance(antwort, dict):
        return any(_ist_an(a) for a in antwort.values())
    return isinstance(antwort, str) and antwort.strip().lower() == "enabled"


def _ipv4(host: str) -> set[str]:
    try:
        ipaddress.IPv4Address(host)
        return {host}
    except ValueError:
        pass
    try:
        return {a[4][0] for a in socket.getaddrinfo(host, None, socket.AF_INET)}
    except OSError:
        return set()


class SipTrace:
    def __init__(self, speicher: T.Speicher, rpc: Callable[..., object], ziele: Callable[[], dict], host_ip: str,
                 cme_ip: str, uhr: Callable[[], float] = time.time):
        self.speicher, self.rpc, self.ziele, self.uhr = speicher, rpc, ziele, uhr
        self.host_ip, self.cme_ip = host_ip, cme_ip
        self.absender = {a for a in (host_ip, self._gateway(cme_ip)) if a} | traefik_dyn.route_gateways()
        self.lock = threading.RLock()
        self.zuordnung: T.Zuordnung | None = None
        self.aufgeloest = 0.0
        self.lebenszeichen = 0.0       # letzte Bestätigung, dass Kamailio spiegelt (Prüfung „an“ oder Paket): Beginn einer Lücke

    @staticmethod
    def _gateway(ip: str) -> str:
        try:
            return str(ipaddress.IPv4Network(f"{ip}/24", strict=False).network_address + 1)
        except ValueError:
            return ""

    # --- Ziele ---
    def ziele_liste(self) -> dict:
        z = self.ziele()
        return {"geraete": [{"id": g["id"], "name": g["name"], "nummer": g.get("nummer", "")} for g in z["geraete"]],
                "leitungen": [{"id": l["id"], "name": l["name"], "tls": bool(l.get("tls"))} for l in z["leitungen"]]}

    def ziel_aufloesen(self, art: str, id: str) -> T.Ziel:
        z = self.ziele()
        proxys = dict(z.get("proxys") or {})
        if art == "geraet":
            g = next((g for g in z["geraete"] if g["id"] == id), None)
            if g is None:
                raise Fehler("Unbekanntes Gerät.")
            ziel = T.Ziel("geraet", g["id"], g["name"], geraet=g["id"].lower(), proxys=proxys)
            adr = self._tabelle("adr").get(ziel.geraet, "")
            if adr.startswith("st"):
                ziel.quellen.add(adr)
            elif adr:
                ziel.adressen.add(adr)
            return ziel
        if art == "leitung":
            l = next((l for l in z["leitungen"] if l["id"] == id), None)
            if l is None:
                raise Fehler("Unbekannte Leitung.")
            ziel = T.Ziel("leitung", l["id"], l["name"], leitung=l["id"], proxys=proxys)
            ziel.anbieter |= _ipv4(l.get("host") or "") if l.get("host") else set()
            lr = self._tabelle("lr")
            if lr.get(f"q={id}"):
                ziel.anbieter.add(lr[f"q={id}"])
            ziel.kuerzel = {k[2:] for k, v in lr.items() if k.startswith("k=") and v == id}
            ziel.anbieter |= {k[3:] for k, v in self._tabelle("lip").items() if k.startswith("ip=") and v == id}
            return ziel
        raise Fehler("Unbekannte Art des Ziels.")

    def _tabelle(self, name: str) -> dict[str, str]:
        try:
            return _htable(self.rpc("htable.dump", name))
        except OSError:
            return {}

    def _eigene(self) -> set[str]:
        return {a for a in (self.host_ip, self.cme_ip) if a}

    # --- Steuerung ---
    def _schalten(self, an: bool) -> None:
        try:
            self.rpc("siptrace.status", "on" if an else "off")
        except OSError as e:
            if an:
                raise
            print(f"SIP-Trace: Kamailio nicht ausgeschaltet ({e})", flush=True)

    def starten(self, art: str, id: str, minuten: int) -> dict:
        if not isinstance(minuten, int) or isinstance(minuten, bool) or not 1 <= minuten <= T.MAX_MINUTEN:
            raise Fehler(f"Dauer 1 bis {T.MAX_MINUTEN} Minuten.")
        if not isinstance(art, str) or not isinstance(id, str):
            raise Fehler("Ziel fehlt.")
        with self.lock:
            if self.speicher.aktiv():
                raise Fehler("Es läuft schon ein Trace.", 409)
            ziel = self.ziel_aufloesen(art, id)
            try:
                self._schalten(True)
            except OSError as e:
                raise Fehler(f"Kamailio nicht erreichbar ({e}).", 502) from None
            jetzt = self.uhr()
            m = self.speicher.starten({"art": ziel.art, "id": ziel.id, "name": ziel.name}, minuten, jetzt)
            self.zuordnung = T.Zuordnung(ziel, self._eigene())
            self.aufgeloest = self.lebenszeichen = jetzt
        print(f"SIP-Trace: gestartet für {ziel.art} {ziel.name}, {minuten} min", flush=True)
        return m

    def stoppen(self, grund: str = "knopf") -> None:
        with self.lock:
            m = self.speicher.aktiv()
            self.speicher.beenden(grund, self.uhr())
            self.zuordnung = None
        if m:
            print(f"SIP-Trace: beendet ({grund}), {m['anzahl']} Nachrichten", flush=True)
        self._schalten(False)

    def takt(self) -> None:
        jetzt = self.uhr()
        m = self.speicher.aktiv()
        if m and jetzt >= m["bis"]:
            self.stoppen("ablauf")
            return
        try:
            an = _ist_an(self.rpc("siptrace.status", "check"))
        except OSError:
            if m:                       # Kamailio gerade weg (Neustart): Lücke offen, weiter versuchen
                self.speicher.luecke(self._lueckenbeginn(jetzt), None)
            return
        if not m:
            if an:
                self._schalten(False)
            return
        if not an:                      # Kamailio neu gestartet: trace_on 0 aus der Vorlage
            self.speicher.luecke(self._lueckenbeginn(jetzt), None)
            try:
                self._schalten(True)
            except OSError:
                return
            print("SIP-Trace: Kamailio war aus, wieder eingeschaltet (Lücke)", flush=True)
        else:
            self.lebenszeichen = max(self.lebenszeichen, jetzt)
            if m["luecken"] and m["luecken"][-1][1] is None:
                self.speicher.luecke(None, jetzt)
        if jetzt - self.aufgeloest >= ADRESSEN_S:
            z = self.zuordnung
            if z is not None:
                # RPC und DNS ohne Sperre: der Empfänger soll währenddessen weiterlesen
                try:
                    neu = self.ziel_aufloesen(z.ziel.art, z.ziel.id)
                except Fehler:              # Ziel gelöscht: mit den bekannten Adressen weiter
                    neu = None
                with self.lock:
                    # adr ist nach einem Neustart von Kamailio leer, bis sich das Gerät meldet: bekannte Adresse behalten
                    if (self.zuordnung is z and neu is not None
                            and not (neu.art == "geraet" and not neu.adressen and not neu.quellen)):
                        z.ziel_setzen(neu)
                    self.aufgeloest = jetzt

    def _lueckenbeginn(self, jetzt: float) -> float:
        return self.lebenszeichen or jetzt

    def empfangen(self, daten: bytes, absender: str) -> None:
        if absender not in self.absender:
            return
        with self.lock:
            z, m = self.zuordnung, self.speicher.aktiv()
            if z is None or m is None or self.uhr() >= m["bis"]:
                return
            n = T.hep_lesen(daten)
            if n is None:
                return
            self.lebenszeichen = max(self.lebenszeichen, self.uhr())
            eintraege = z.pruefen(n)
            if not eintraege or self.speicher.anhaengen(eintraege):
                return
            self.zuordnung = None
        print("SIP-Trace: Größe erreicht, beendet", flush=True)
        self._schalten(False)

    # --- Hintergrund ---
    def empfaenger(self, port: int = TRACE_PORT) -> None:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
        s.bind(("0.0.0.0", port))

        def schleife():
            while True:
                try:
                    daten, (ip, _p) = s.recvfrom(65535)
                    self.empfangen(daten, ip)
                except Exception as e:      # der Empfänger darf nie stehen bleiben
                    print(f"SIP-Trace: Empfang ({type(e).__name__}: {e})", flush=True)
        threading.Thread(target=schleife, name="sip-trace-empfang", daemon=True).start()

    def taktgeber(self) -> None:
        def schleife():
            while True:
                time.sleep(TAKT_S)
                try:
                    self.takt()
                except Exception as e:
                    print(f"SIP-Trace: Takt ({type(e).__name__}: {e})", flush=True)
        threading.Thread(target=schleife, name="sip-trace-takt", daemon=True).start()


def kamailio_ports() -> list[int]:
    """Ports, auf denen Kamailio lauscht (Standardwerte wie in kamailio/entrypoint.sh). Geräte der Testanlage und
    telrise haben dieselbe IP: Im Diagramm heißt nur eine Adresse an diesen Ports "Kamailio"."""
    e = os.environ.get
    werte = (e("SIP_PORT") or 5062, e("CME_SIDE_PORT") or e("B2BUA_PORT") or 5064, e("EXT_SIP_PORT") or 5060,
             e("EXT_TLS_PORT") or 5061, e("EXT_UDP_PORT") or 5067, e("CME_EXT_PORT") or 5066, e("CONF_PORT") or 5068,
             e("LEITUNG_PORT") or 5080)
    return sorted({int(w) for w in werte if str(w).isdigit()})


def _nachricht(e: dict) -> dict:
    n = T.aus_dict(e)
    return {"zeit": n.zeit, "quelle": n.quelle, "ziel": n.ziel, "transport": n.transport, "erste": n.erste_zeile,
            "call_id": n.call_id, "bezug": e.get("b"), "text": n.text}


def routen(app, tr: SipTrace) -> None:
    from flask import Response, jsonify, request, send_file

    def fehler(e: Fehler):
        return jsonify(ok=False, error=str(e)), e.code

    def meta(id: str) -> dict | None:
        try:
            return tr.speicher.meta(id)
        except KeyError:
            return None

    nicht_da = (lambda: (jsonify(ok=False, error="Trace nicht gefunden."), 404))

    @app.get("/static/trace.js")
    def sip_trace_js():                  # Tab SIP-Trace
        return send_file(Path(__file__).resolve().parent / "static" / "trace.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/sip-trace")
    def sip_trace_liste():
        namen = {ip: name for ip, name in ((tr.host_ip, "Kamailio"), (tr.cme_ip, "Asterisk")) if ip}
        if tr.host_ip:
            namen[f"{tr.host_ip}:{os.environ.get('SHARED_LINE_PORT') or 5074}"] = "telrise"
        return jsonify(ok=True, ziele=tr.ziele_liste(), aktiv=tr.speicher.aktiv(), traces=tr.speicher.liste(), namen=namen,
                       kamailio_ports=kamailio_ports())

    @app.post("/api/sip-trace")
    def sip_trace_starten():
        j = request.get_json(silent=True) or {}
        try:
            m = tr.starten(j.get("art"), j.get("id"), j.get("minuten", 10))
        except Fehler as e:
            return fehler(e)
        return jsonify(ok=True, trace=m)

    @app.post("/api/sip-trace/<id>/stopp")
    def sip_trace_stopp(id):
        a = tr.speicher.aktiv()
        if not a or a["id"] != id:
            return nicht_da() if meta(id) is None else jsonify(ok=True)
        tr.stoppen()
        return jsonify(ok=True)

    @app.delete("/api/sip-trace/<id>")
    def sip_trace_loeschen(id):
        a = tr.speicher.aktiv()
        try:
            if a and a["id"] == id:
                tr.stoppen()
            tr.speicher.loeschen(id)
        except KeyError:
            return nicht_da()
        return jsonify(ok=True)

    @app.get("/api/sip-trace/<id>/gespraeche")
    def sip_trace_gespraeche(id):
        if (m := meta(id)) is None:
            return nicht_da()
        return jsonify(ok=True, trace=m, gespraeche=T.gespraeche(tr.speicher.lesen(id), request.args.get("options") == "1"))

    @app.get("/api/sip-trace/<id>/gespraech")
    def sip_trace_gespraech(id):
        if meta(id) is None:
            return nicht_da()
        ci = request.args.get("callid", "")
        return jsonify(ok=True, nachrichten=[_nachricht(e) for e in T.gespraech(tr.speicher.lesen(id), ci)])

    @app.get("/api/sip-trace/<id>.pcap")
    def sip_trace_pcap(id):
        if meta(id) is None:
            return nicht_da()
        return Response(T.pcap(tr.speicher.lesen(id)), mimetype="application/vnd.tcpdump.pcap",
                        headers={"Content-Disposition": f'attachment; filename="sip-trace-{id}.pcap"'})


def _ziele_anlage(app, an) -> Callable[[], dict]:
    def ziele() -> dict:
        mob = app.config["PHONEAPP_MOBILE"]["mobiles"]()
        geraete = sorted(({"id": k.lower(), "name": k, "nummer": str(v.get("number", ""))} for k, v in mob.items()),
                         key=lambda g: g["name"].lower())
        c = an.db.anlage()
        leitungen = [{"id": str(r["id"]), "name": r["name"], "host": r["host"], "tls": r["transport"] == "tls"}
                     for r in c.execute("SELECT id, name, host, transport FROM leitung ORDER BY name")]
        proxys = {r["wg_ip"]: str(r["id"]) for r in c.execute("SELECT id, wg_ip FROM standort WHERE wg_ip IS NOT NULL")}
        return {"geraete": geraete, "leitungen": leitungen, "proxys": proxys}
    return ziele


def _asterisk_ip() -> str:
    h = os.environ.get("CME_IP", "").strip() or os.environ.get("VM_AMI_HOST", "").strip()
    return next(iter(_ipv4(h)), "") if h else ""


def register(app, an, cfgdir: Path, demo: bool, rpc=None, ziele=None) -> SipTrace:
    """Nur ANLAGE=asterisk. Beim Start Kamailio aus und laufende Traces als unterbrochen beenden."""
    import standort_status
    tr = SipTrace(T.Speicher(Path(cfgdir) / "sip-trace"), rpc or kamailio_rpc(standort_status.rpc_url()),
                  ziele or _ziele_anlage(app, an),
                  os.environ.get("HOST_IP", "").strip() or os.environ.get("VM_HOST_IP", "").strip(), _asterisk_ip())
    tr.speicher.beim_start(time.time())
    tr._schalten(False)
    routen(app, tr)
    app.config["SIP_TRACE"] = tr
    if not demo:
        try:
            tr.empfaenger(int(os.environ.get("TRACE_PORT", TRACE_PORT)))
        except OSError as e:
            print(f"SIP-Trace: UDP {TRACE_PORT} nicht gebunden ({e})", flush=True)
        tr.taktgeber()
    return tr
