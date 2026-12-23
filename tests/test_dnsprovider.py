"""Test: SRV-Einträge beim DNS-Anbieter anlegen (dnsprovider.py) gegen eine nachgebaute KAS-API.
Start: python3 tests/test_dnsprovider.py"""
import json, os, re, sys
from xml.sax.saxutils import unescape
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import dnsprovider as P


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


ENV = ('<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://schemas.xmlsoap.org/soap/envelope/" '
       'xmlns:ns1="urn:xmethodsKasApi" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
       'xmlns:SOAP-ENC="http://schemas.xmlsoap.org/soap/encoding/" xmlns:ns2="http://xml.apache.org/xml-soap">'
       '<SOAP-ENV:Body>{}</SOAP-ENV:Body></SOAP-ENV:Envelope>')


def smap(d):
    return "".join(f"<item><key>{k}</key><value>{sval(v)}</value></item>" for k, v in d.items())


def sval(v):
    if isinstance(v, dict):
        return smap(v)
    if isinstance(v, list):
        return "".join(f'<item xsi:type="ns2:Map">{smap(x)}</item>' for x in v)
    return str(v)


class FakeKas:
    def __init__(self, zones):
        self.zones, self.calls, self.auths, self.flut = zones, [], 0, 0

    def __call__(self, url, body):
        params = json.loads(unescape(re.search(rb"<Params[^>]*>(.*)</Params>", body, re.S).group(1).decode()))
        if url == P.KAS_AUTH:
            self.auths += 1
            if params["kas_auth_data"] != "geheim":
                return ENV.format('<SOAP-ENV:Fault><faultcode>SOAP-ENV:Server</faultcode>'
                                  '<faultstring>kas_password_incorrect</faultstring></SOAP-ENV:Fault>').encode()
            return ENV.format('<ns1:KasAuthResponse><return xsi:type="xsd:string">TOKEN1</return></ns1:KasAuthResponse>').encode()
        assert params["kas_auth_data"] == "TOKEN1" and params["kas_auth_type"] == "session"
        act, rp = params["kas_action"], params["KasRequestParams"]
        self.calls.append((act, rp))
        def antwort(info):
            ret = smap({"Request": {"KasFloodDelay": 0.5}, "Response": {"ReturnInfo": info}})
            return ENV.format(f'<ns1:KasApiResponse><return xsi:type="ns2:Map">{ret}</return></ns1:KasApiResponse>').encode()
        if self.flut:
            self.flut -= 1
            return ENV.format('<SOAP-ENV:Fault><faultstring>flood_protection</faultstring></SOAP-ENV:Fault>').encode()
        if act == "get_domains":
            return antwort([{"domain_name": z.rstrip(".")} for z in self.zones])
        if act == "update_dns_settings":
            r = next(x for z in self.zones.values() for x in z if x.get("record_id") == rp["record_id"])
            r.update(record_name=rp["record_name"], record_data=rp["record_data"], record_aux=str(rp["record_aux"]))
            return antwort("TRUE")
        zone = rp["zone_host"]
        if zone not in self.zones:
            return ENV.format('<SOAP-ENV:Fault><faultstring>zone_not_found</faultstring></SOAP-ENV:Fault>').encode()
        if act == "get_dns_settings":
            info = self.zones[zone]
        else:
            self.zones[zone].append({"record_name": rp["record_name"], "record_type": rp["record_type"],
                                     "record_data": rp["record_data"], "record_aux": str(rp["record_aux"])})
            info = "TRUE"
        ret = smap({"Request": {"KasRequestTime": 1, "KasFloodDelay": 0.5}, "Response": {"ReturnInfo": info}})
        return ENV.format(f'<ns1:KasApiResponse><return xsi:type="ns2:Map">{ret}</return></ns1:KasApiResponse>').encode()


# Ergebnis von dnscheck.check: a.de vollständig, b.de ohne _sips._tcp und mit falschem _sip._udp
CHECK = {"gateway": "gw.example.de", "gateway_ok": True, "all_ok": False, "domains": [
    {"domain": "a.de", "ok": True, "entries": [
        {"name": "_sip._tcp.a.de", "want": "SRV 10 0 5060 gw.example.de.", "found": ["SRV 10 0 5060 gw.example.de."], "ok": True}]},
    {"domain": "b.de", "ok": False, "entries": [
        {"name": "_sip._tcp.b.de", "want": "SRV 10 0 5060 gw.example.de.", "found": [], "ok": False},
        {"name": "_sip._udp.b.de", "want": "SRV 10 0 5060 gw.example.de.", "found": ["SRV 10 0 5060 cucm.b.de."], "ok": False},
        {"name": "_sips._tcp.b.de", "want": "SRV 10 0 5061 gw.example.de.", "found": [], "ok": False}]}]}

recs = P.missing(CHECK)
check([r["fqdn"] for r in recs] == ["_sip._tcp.b.de", "_sips._tcp.b.de"], "nur ganz fehlende Einträge, falsche bleiben")
check(recs[1]["name"] == "_sips._tcp" and recs[1]["zone"] == "b.de" and recs[1]["port"] == 5061
      and recs[1]["text"] == "_sips._tcp.b.de. SRV 10 0 5061 gw.example.de.", "Name relativ zur Zone, Port, Anzeige")

S = {"provider": "allinkl", "env": {"ALL_INKL_LOGIN": "w0123", "ALL_INKL_PASSWORD": "geheim"}}
check(P.ready(S) == (True, "All-Inkl (KAS)"), "All-Inkl mit Zugangsdaten bereit")
check(not P.ready({})[0] and "Kein DNS-Anbieter" in P.ready({})[1], "ohne Anbieter")
check(not P.ready({"provider": "cloudflare", "env": {}})[0], "anderer Anbieter: nur Anzeige")
check(not P.ready({"provider": "allinkl", "env": {"ALL_INKL_LOGIN": "x"}})[0], "Passwort fehlt")

# _sip._tcp gibt es beim Anbieter schon (öffentlicher DNS noch alt), _sips._tcp fehlt
kas = FakeKas({"b.de.": [{"record_name": "_sip._tcp", "record_type": "SRV", "record_data": "0 5060 gw.example.de.",
                          "record_aux": "10"}, {"record_name": "", "record_type": "A", "record_data": "1.2.3.4"}]})
pauses = []
log = P.create(S, recs, post=kas, sleep=pauses.append)
check(log == ["_sip._tcp.b.de: gibt es schon beim Anbieter (DNS noch nicht aktualisiert?)", "_sips._tcp.b.de: angelegt"], "Protokoll")
check(kas.auths == 1 and [c[0] for c in kas.calls] == ["get_dns_settings", "add_dns_settings"], "eine Anmeldung, je Zone einmal lesen")
add = kas.calls[1][1]
check(add == {"zone_host": "b.de.", "record_type": "SRV", "record_name": "_sips._tcp", "record_aux": 10,
              "record_data": "0 5061 gw.example.de."}, "SRV im KAS-Format (Priorität in record_aux)")
check(pauses and pauses[0] >= 0.5, "Pause nach KasFloodDelay")

# Einzelner Eintrag in der Zone (Map statt Liste) und leere Zone
k = P.Kas("w0123", "geheim", post=FakeKas({"c.de.": [{"record_name": "x", "record_type": "A"}], "d.de.": []}), sleep=lambda s: None)
check(k.records("c.de") == [{"record_name": "x", "record_type": "A"}], "ein Eintrag")
check(k.records("d.de") == [], "leere Zone")

# Fehler
try:
    P.create({"provider": "allinkl", "env": {"ALL_INKL_LOGIN": "w0123", "ALL_INKL_PASSWORD": "falsch"}}, recs,
             post=FakeKas({"b.de.": []}), sleep=lambda s: None)
    check(False, "falsches Passwort")
except P.DnsProviderError as e:
    check("kas_password_incorrect" in str(e), "falsches Passwort gemeldet")
try:
    P.create(S, recs, post=FakeKas({}), sleep=lambda s: None)
    check(False, "Zone fehlt")
except P.DnsProviderError as e:
    check("zone_not_found" in str(e), "unbekannte Zone gemeldet")

# Statusseite: Einrichten nur mit Anbieter
import setupstatus as St
E = {"SIP_GW_NAME": "gw.example.de", "SIP_PUBLIC_DOMAIN": "b.de"}
r = St.dns_row(E, CHECK, "", (True, "All-Inkl (KAS)"))
check(r["state"] == "bad" and r.get("fix") and "All-Inkl" in r["detail"], "DNS-Zeile: Einrichten angeboten")
r = St.dns_row(E, CHECK, "", (False, "Kein DNS-Anbieter eingetragen"))
check(not r.get("fix") and r.get("hint") == "Kein DNS-Anbieter eingetragen", "ohne Anbieter: Hinweis statt Knopf")
only_wrong = json.loads(json.dumps(CHECK))
only_wrong["domains"][1]["entries"] = [only_wrong["domains"][1]["entries"][1]]
check(not St.dns_row(E, only_wrong, "", (True, "x")).get("fix"), "nur falsche Einträge: kein Einrichten")
# Weitere SIP-Domains: anlegen und korrigieren
def srv(i, name, prio, data):
    return {"record_id": i, "record_name": name, "record_type": "SRV", "record_aux": str(prio), "record_data": data}


PORTS = {"tcp": 5060, "udp": 5060, "tls": 5061}
w = P.soll(["a.de", "tel.b.de", "fremd.de"], ["a.de"], "gw.x.de", "edge.x.de", PORTS)
check(len(w) == 10 and w[3] == {"domain": "a.de", "dienst": "_xmpp-server._tcp",
                                "ziele": [(5, 0, 5269, "gw.x.de"), (10, 0, 5269, "edge.x.de")]}, "Soll mit Reserve, XMPP nur wo an")
kas = FakeKas({"a.de.": [srv("1", "_sip._tcp", 10, "0 5060 alt.x.de."), srv("2", "_sip._udp", 10, "0 5060 GW.x.de."),
                         srv("3", "_sips._tcp", 20, "0 5061 edge.x.de."), srv("4", "_sips._tcp", 10, "0 5062 gw.x.de."),
                         srv("5", "_sips._tcp", 30, "0 5061 dritter.x.de."), srv("6", "_sipfederationtls._tcp", 1, "1 5061 teams.example."),
                         {"record_id": "7", "record_name": "", "record_type": "A", "record_aux": "0", "record_data": "1.2.3.4"}],
               "b.de.": []})
kas.flut = 2
p = P.plan(S, w, post=kas, sleep=lambda s: None)
aend = {s["id"]: s["ziel"] for s in p["schritte"] if s["art"] == "aendern"}
check(aend == {"1": [10, 0, 5060, "gw.x.de"], "4": [10, 0, 5061, "gw.x.de"]}, "falsches Ziel und falscher Port werden geändert")
check(p["fremd"] == ["fremd.de"] and p["ueberzaehlig"] == ["_sips._tcp.a.de. SRV 30 0 5061 dritter.x.de."], "fremde Domain, überzähliger Eintrag")
check(any(s["zone"] == "b.de" and s["name"] == "_sip._tcp.tel" for s in p["schritte"]), "Unterdomain in der Zone des Kontos")
check(not any(c[0] in ("add_dns_settings", "update_dns_settings") for c in kas.calls), "Vorschau ändert nichts")
try:
    P.anwenden(S, w, "falsch", post=kas, sleep=lambda s: None)
    check(False, "alte Vorschau")
except P.DnsProviderError as e:
    check("seit der Vorschau" in str(e), "andere Einträge als in der Vorschau: abgelehnt")
r = P.anwenden(S, w, p["kennung"], post=kas, sleep=lambda s: None)
check(r == {"fertig": len(p["schritte"]), "rest": 0}, "ausgeführt, danach stimmt alles")
check({x["record_id"]: x["record_data"] for x in kas.zones["a.de."] if x.get("record_id") in ("5", "6", "7")}
      == {"5": "0 5061 dritter.x.de.", "6": "1 5061 teams.example.", "7": "1.2.3.4"}, "andere Einträge unberührt")
# vertauschte Prioritäten: beide an ihrem Platz ändern, nichts doppelt
kas = FakeKas({"c.de.": [srv("1", "_sip._tcp", 20, "0 5060 gw.x.de."), srv("2", "_sip._tcp", 10, "0 5060 edge.x.de.")]})
p = P.plan(S, P.soll(["c.de"], [], "gw.x.de", "edge.x.de", PORTS)[:1], post=kas, sleep=lambda s: None)
check({s["id"]: s["ziel"][0] for s in p["schritte"]} == {"1": 10, "2": 20}, "vertauschte Prioritäten")
print("alles ok")
