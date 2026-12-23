"""
dnsprovider.py - SRV-Einträge der SIP-Domains beim DNS-Anbieter anlegen (Tab Einrichtung)

Zugangsdaten und Anbieter kommen aus den Einstellungen für das Gateway-Zertifikat (acme.py, telrise-acme.json),
also dieselben wie für lego. Zwei Wege:
  - Tab Einrichtung mit CME (missing, create): legt nur an, was ganz fehlt.
  - Weitere SIP-Domains (soll, plan, anwenden): vergleicht mit den Einträgen beim Anbieter, legt Fehlendes an und ändert
    falsche SRV-Einträge an ihrem Platz. Gelöscht wird nie, überzählige Einträge werden nur genannt.

Unterstützt: All-Inkl (KAS-API, SOAP). Andere Anbieter: Die Statusseite zeigt die anzulegenden Einträge.

KAS: Anmeldung über KasAuth (Sitzung), dann KasApi mit kas_action get_domains / get_dns_settings / add_dns_settings /
update_dns_settings (record_id aus get_dns_settings).
SRV im KAS: record_aux = Priorität, record_data = "<Gewicht> <Port> <Ziel>.", record_name relativ zur Zone.
Zwischen zwei Aufrufen verlangt KAS eine Pause (KasFloodDelay, meist 0,5–2 s), sonst „flood_protection“.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

KAS_AUTH = "https://kasapi.kasserver.com/soap/KasAuth.php"
KAS_API = "https://kasapi.kasserver.com/soap/KasApi.php"
SUPPORTED = {"allinkl": "All-Inkl (KAS)"}


class DnsProviderError(RuntimeError):
    pass


def envelope(ns: str, method: str, params: dict) -> bytes:
    body = escape(json.dumps(params))
    return (f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ns1="{ns}" '
            f'xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            f'xmlns:SOAP-ENC="http://schemas.xmlsoap.org/soap/encoding/" '
            f'SOAP-ENV:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            f'<SOAP-ENV:Body><ns1:{method}><Params xsi:type="xsd:string">{body}</Params></ns1:{method}>'
            f'</SOAP-ENV:Body></SOAP-ENV:Envelope>').encode()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def soap_value(el: ET.Element):
    """SOAP-encoded Map/Array -> dict/list, sonst Text"""
    items = [c for c in el if _local(c.tag) == "item"]
    if not items:
        return (el.text or "").strip()
    keyed = all(any(_local(x.tag) == "key" for x in it) for it in items)
    if keyed:
        out = {}
        for it in items:
            k = next(x for x in it if _local(x.tag) == "key")
            v = next((x for x in it if _local(x.tag) == "value"), None)
            out[(k.text or "").strip()] = soap_value(v) if v is not None else ""
        return out
    return [soap_value(it) for it in items]


def parse_response(xml: bytes):
    root = ET.fromstring(xml)
    for el in root.iter():
        if _local(el.tag) == "Fault":
            fs = next((x.text for x in el.iter() if _local(x.tag) == "faultstring"), "") or "SOAP-Fehler"
            raise DnsProviderError(f"KAS: {fs.strip()}")
    ret = next((el for el in root.iter() if _local(el.tag) == "return"), None)
    if ret is None:
        raise DnsProviderError("KAS: unerwartete Antwort")
    return soap_value(ret)


def http_post(url: str, body: bytes) -> bytes:
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "text/xml; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read()
    except urllib.error.HTTPError as e:        # SOAP-Fehler kommen mit HTTP 500
        return e.read()


class Kas:
    def __init__(self, login: str, password: str, post=http_post, sleep=time.sleep):
        if not login or not password:
            raise DnsProviderError("ALL_INKL_LOGIN / ALL_INKL_PASSWORD fehlen in den Zertifikats-Einstellungen.")
        self.login, self.password, self.post, self.sleep = login, password, post, sleep
        self.token, self.delay = "", 0.0

    def auth(self) -> None:
        r = parse_response(self.post(KAS_AUTH, envelope("urn:xmethodsKasApiAuthentication", "KasAuth", {
            "kas_login": self.login, "kas_auth_data": self.password, "kas_auth_type": "plain",
            "session_lifetime": 600, "session_update_lifetime": "Y"})))
        if not isinstance(r, str) or not r:
            raise DnsProviderError("KAS: keine Sitzung erhalten")
        self.token = r

    def call(self, action: str, params: dict):
        if not self.token:
            self.auth()
        for versuch in range(4):
            if self.delay:
                self.sleep(self.delay)
            try:
                r = parse_response(self.post(KAS_API, envelope("urn:xmethodsKasApi", "KasApi", {
                    "kas_login": self.login, "kas_auth_type": "session", "kas_auth_data": self.token,
                    "kas_action": action, "KasRequestParams": params})))
                break
            except DnsProviderError as e:       # abgelehnt, nichts ausgeführt: nach einer Pause noch einmal
                if "flood_protection" not in str(e) or versuch == 3:
                    raise
                self.delay = 3.0
        resp = r.get("Response", {}) if isinstance(r, dict) else {}
        try:
            self.delay = float(r.get("Request", {}).get("KasFloodDelay", 0) or 0) + 0.2
        except (AttributeError, ValueError):
            self.delay = 2.0
        return resp.get("ReturnInfo") if isinstance(resp, dict) else None

    def records(self, zone: str) -> list[dict]:
        r = self.call("get_dns_settings", {"zone_host": zone.rstrip(".") + "."})
        return r if isinstance(r, list) else ([r] if isinstance(r, dict) else [])

    def add_srv(self, zone: str, name: str, prio: int, weight: int, port: int, target: str):
        return self.call("add_dns_settings", {"zone_host": zone.rstrip(".") + ".", "record_type": "SRV",
                                              "record_name": name, "record_aux": prio,
                                              "record_data": f"{weight} {port} {target.rstrip('.')}."})

    def update_srv(self, record_id: str, name: str, prio: int, weight: int, port: int, target: str):
        return self.call("update_dns_settings", {"record_id": record_id, "record_name": name, "record_aux": prio,
                                                 "record_data": f"{weight} {port} {target.rstrip('.')}."})

    def zonen(self) -> list[str]:
        """Domains des Kontos"""
        r = self.call("get_domains", {})
        r = r if isinstance(r, list) else [r]
        return [str(x["domain_name"]).lower().rstrip(".") for x in r if isinstance(x, dict) and x.get("domain_name")]


def missing(check_result: dict) -> list[dict]:
    """Aus dnscheck.check: Einträge, die ganz fehlen -> [{zone, name, fqdn, prio, weight, port, target, text}]"""
    gw = check_result.get("gateway", "")
    out = []
    for d in check_result.get("domains", []):
        for e in d.get("entries", []):
            if e.get("ok") or e.get("found"):
                continue
            port = int(e["want"].split()[3])
            name = e["name"][: -len(d["domain"]) - 1]
            out.append({"zone": d["domain"], "name": name, "fqdn": e["name"], "prio": 10, "weight": 0, "port": port,
                        "target": gw, "text": f"{e['name']}. SRV 10 0 {port} {gw}."})
    return out


def client(settings: dict, post=http_post, sleep=time.sleep):
    """Client für den Anbieter aus den Zertifikats-Einstellungen, sonst DnsProviderError"""
    prov = (settings or {}).get("provider", "")
    env = (settings or {}).get("env", {}) or {}
    if prov == "allinkl":
        return Kas(env.get("ALL_INKL_LOGIN", "").strip(), env.get("ALL_INKL_PASSWORD", ""), post, sleep)
    if not prov:
        raise DnsProviderError("Kein DNS-Anbieter eingetragen (Tab Softphone → Zertifikat für das SIP-Gateway).")
    raise DnsProviderError(f"Anbieter „{prov}“ kann telrise nicht selbst ändern (nur {', '.join(SUPPORTED.values())}).")


def ready(settings: dict) -> tuple[bool, str]:
    try:
        client(settings)
        return True, SUPPORTED[settings["provider"]]
    except DnsProviderError as e:
        return False, str(e)


def create(settings: dict, recs: list[dict], post=http_post, sleep=time.sleep) -> list[str]:
    """Fehlende Einträge anlegen; vorher je Zone nachsehen, ob es sie inzwischen gibt. -> Protokollzeilen"""
    c = client(settings, post, sleep)
    log, have = [], {}
    for r in recs:
        if r["zone"] not in have:
            have[r["zone"]] = {(x.get("record_name", ""), x.get("record_type", "")) for x in c.records(r["zone"])
                               if isinstance(x, dict)}
        if (r["name"], "SRV") in have[r["zone"]]:
            log.append(f"{r['fqdn']}: gibt es schon beim Anbieter (DNS noch nicht aktualisiert?)")
            continue
        c.add_srv(r["zone"], r["name"], r["prio"], r["weight"], r["port"], r["target"])
        have[r["zone"]].add((r["name"], "SRV"))
        log.append(f"{r['fqdn']}: angelegt")
    return log


# ---- Weitere SIP-Domains: Einträge anlegen und korrigieren ----
_abgleich = threading.Lock()


def soll(domains: list[str], xmpp: list[str], gateway: str, reserve: str, ports: dict[str, int], xmpp_port: int = 5269) -> list[dict]:
    """Gewünschte SRV-Einträge je Domain. reserve: Name des zweiten Proxys oder leer. xmpp: Domains mit eingeschaltetem XMPP"""
    aus = []
    for d in domains:
        dienste = [("_sip._tcp", ports["tcp"], 10, 20), ("_sip._udp", ports["udp"], 10, 20), ("_sips._tcp", ports["tls"], 10, 20)]
        if d in xmpp:
            dienste.append(("_xmpp-server._tcp", xmpp_port, 5, 10))
        for svc, port, p1, p2 in dienste:
            ziele = [(p1, 0, port, gateway.lower().rstrip("."))]
            if reserve:
                ziele.append((p2, 0, port, reserve.lower().rstrip(".")))
            aus.append({"domain": d, "dienst": svc, "ziele": ziele})
    return aus


def _srv(r: dict):
    """Eintrag des Anbieters -> (Priorität, Gewicht, Port, Ziel), None = nicht lesbar"""
    try:
        gewicht, port, ziel = str(r.get("record_data", "")).split()
        return int(r.get("record_aux") or 0), int(gewicht), int(port), ziel.lower().rstrip(".")
    except ValueError:
        return None


def _text(name: str, s) -> str:
    return f"{name}. SRV {s[0]} {s[1]} {s[2]} {s[3]}."


def _planen(c: Kas, wunsch: list[dict]) -> dict:
    zonen, eintraege = c.zonen(), {}
    schritte, hinweise, fremd = [], [], []
    for w in wunsch:
        d = w["domain"]
        zone = max((z for z in zonen if d == z or d.endswith("." + z)), key=len, default="")
        if not zone:
            if d not in fremd:
                fremd.append(d)
            continue
        if zone not in eintraege:
            eintraege[zone] = [x for x in c.records(zone) if isinstance(x, dict) and x.get("record_type") == "SRV"]
        name = w["dienst"] + ("." + d[: -len(zone) - 1] if d != zone else "")
        fqdn = f"{w['dienst']}.{d}"
        da = [(x, _srv(x)) for x in eintraege[zone] if str(x.get("record_name", "")).lower() == name]
        fehlt, falsch = list(w["ziele"]), []
        for x, s in da:
            if s in fehlt:
                fehlt.remove(s)
            else:
                falsch.append((x, s))
        # Am ehesten denselben Server ändern, dann erst andere Ziele
        for z in list(fehlt):
            if not falsch:
                break
            nr = next((i for i, (_, s) in enumerate(falsch) if s and s[3] == z[3]), None)
            if nr is None:
                # Einen Eintrag, der zu einem anderen gewünschten Server gehört, nicht wegnehmen
                nr = next((i for i, (_, s) in enumerate(falsch) if not s or s[3] not in [f[3] for f in fehlt]), None)
            if nr is None:
                continue
            x, s = falsch.pop(nr)
            fehlt.remove(z)
            schritte.append({"art": "aendern", "zone": zone, "name": name, "id": str(x.get("record_id", "")), "ziel": list(z),
                             "alt": _text(fqdn, s) if s else f"{fqdn}. SRV {x.get('record_aux', '')} {x.get('record_data', '')}",
                             "neu": _text(fqdn, z)})
        schritte += [{"art": "anlegen", "zone": zone, "name": name, "id": "", "ziel": list(z), "alt": "", "neu": _text(fqdn, z)}
                     for z in fehlt]
        hinweise += [_text(fqdn, s) if s else f"{fqdn}. SRV {x.get('record_data', '')}" for x, s in falsch]
    kennung = hashlib.sha256(json.dumps(schritte, sort_keys=True).encode()).hexdigest()[:16]
    return {"schritte": schritte, "ueberzaehlig": hinweise, "fremd": fremd, "kennung": kennung}


def plan(settings: dict, wunsch: list[dict], post=http_post, sleep=time.sleep) -> dict:
    """Was beim Anbieter zu ändern wäre; ändert nichts"""
    return _planen(client(settings, post, sleep), wunsch)


def anwenden(settings: dict, wunsch: list[dict], kennung: str, post=http_post, sleep=time.sleep) -> dict:
    """Genau den angezeigten Plan ausführen (kennung aus plan), danach noch einmal lesen: rest = was noch nicht stimmt"""
    if not _abgleich.acquire(blocking=False):
        raise DnsProviderError("Die DNS-Einträge werden gerade schon geändert.")
    try:
        c = client(settings, post, sleep)
        p = _planen(c, wunsch)
        if p["kennung"] != kennung:
            raise DnsProviderError("Die Einträge beim Anbieter haben sich seit der Vorschau geändert. Bitte noch einmal prüfen.")
        fertig = 0
        try:
            for s in p["schritte"]:
                if s["art"] == "aendern":
                    c.update_srv(s["id"], s["name"], *s["ziel"])
                else:
                    c.add_srv(s["zone"], s["name"], *s["ziel"])
                fertig += 1
        except (DnsProviderError, OSError) as e:
            raise DnsProviderError(f"Nach {fertig} von {len(p['schritte'])} Einträgen abgebrochen: {e}") from None
        return {"fertig": fertig, "rest": len(_planen(c, wunsch)["schritte"])}
    finally:
        _abgleich.release()
