"""
dnsprovider.py - SRV-Einträge der SIP-Domains beim DNS-Anbieter anlegen (Tab Einrichtung)

Zugangsdaten und Anbieter kommen aus den Einstellungen für das Gateway-Zertifikat (acme.py, telrise-acme.json),
also dieselben wie für lego. Angelegt werden nur Einträge, die ganz fehlen; falsche Einträge bleiben unangetastet
(die Statusseite zeigt sie, ändern muss man sie selbst).

Unterstützt: All-Inkl (KAS-API, SOAP). Andere Anbieter: Die Statusseite zeigt die anzulegenden Einträge.

KAS: Anmeldung über KasAuth (Sitzung), dann KasApi mit kas_action get_dns_settings / add_dns_settings.
SRV im KAS: record_aux = Priorität, record_data = "<Gewicht> <Port> <Ziel>.", record_name relativ zur Zone.
Zwischen zwei Aufrufen verlangt KAS eine Pause (KasFloodDelay, meist 0,5–2 s).
"""

from __future__ import annotations

import json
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
        if self.delay:
            self.sleep(self.delay)
        r = parse_response(self.post(KAS_API, envelope("urn:xmethodsKasApi", "KasApi", {
            "kas_login": self.login, "kas_auth_type": "session", "kas_auth_data": self.token,
            "kas_action": action, "KasRequestParams": params})))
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
