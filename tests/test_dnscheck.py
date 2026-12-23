"""Test der DNS-Prüfung (dnscheck.py) ohne Netz. Start: python3 tests/test_dnscheck.py"""
import os, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import dnscheck as D


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


# Antwort mit Namenskompression bauen und lesen
q = D.build_query("_sips._tcp.example.net", D.T_SRV, 0x1234)
tgt = b"\x06sip-gw\x07example\x02de\x00"
ans = b"\xc0\x0c" + struct.pack(">HHIH", D.T_SRV, 1, 300, 6 + len(tgt)) + struct.pack(">HHH", 10, 0, 5061) + tgt
resp = struct.pack(">HHHHHH", 0x1234, 0x8180, 1, 1, 0, 0) + q[12:] + ans
check(D.parse_response(resp, 0x1234, D.T_SRV) == [(10, 0, 5061, "sip-gw.example.de")], "SRV gelesen")
nx = struct.pack(">HHHHHH", 0x1234, 0x8183, 1, 0, 0, 0) + q[12:]
check(D.parse_response(nx, 0x1234, D.T_SRV) == [], "NXDOMAIN = kein Eintrag")
try:
    D.parse_response(resp, 0x9999, D.T_SRV)
    check(False, "falsche ID")
except D.DnsError:
    check(True, "falsche ID abgelehnt")

# Prüfung mit Attrappe
recs = {"sip-gw.example.de": ["1.2.3.4"],
        "_sip._tcp.a.de": [(10, 0, 5060, "sip-gw.example.de")], "_sip._udp.a.de": [(10, 0, 5060, "sip-gw.example.de")],
        "_sips._tcp.a.de": [(10, 0, 5061, "sip-gw.example.de")],
        "_sip._tcp.b.de": [(10, 0, 5062, "sip-gw.example.de")], "_sip._udp.b.de": [(10, 0, 5060, "cucm.b.de")]}
r = D.check(["a.de", "B.de"], "sip-gw.example.de", {"tcp": 5060, "udp": 5060, "tls": 5061}, resolve=lambda n, t, s: recs.get(n, []))
a, b = r["domains"]
check(r["gateway_ok"] and a["ok"] and not r["all_ok"], "a.de passt, Gesamt nicht")
check("ok" not in r, "kein Schlüssel ok (sonst Konflikt mit jsonify(ok=True, **…))")
msgs = {e["name"]: e["msg"] for e in b["entries"]}
check("falscher Port" in msgs["_sip._tcp.b.de"] and "zeigt nicht" in msgs["_sip._udp.b.de"]
      and msgs["_sips._tcp.b.de"].startswith("fehlt – anlegen: _sips._tcp.b.de. SRV 10 0 5061 sip-gw.example.de."), "Meldungen für b.de")
recs["_sip._tcp.a.de"].append((20, 0, 5060, "edge.example.de"))
r = D.check(["a.de"], "sip-gw.example.de", {"tcp": 5060, "udp": 5060, "tls": 5061}, resolve=lambda n, t, s: recs.get(n, []), reserve="edge.example.de")
m = [e["msg"] for e in r["domains"][0]["entries"]]
check(m[0] == "passt" and "fehlt als Reserve" in m[1] and r["all_ok"], "zweiter Proxy als Reserve")
print("alles ok")
