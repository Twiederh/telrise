"""Anmeldung mit dem AD-Kennwort und Admin-Gruppen (ad_anmeldung.py, auth.py) über die Routen. LDAP ist nachgebaut."""
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.update(TELRISE_SECRET_KEY="t", TRAEFIK_IP="10.0.0.14", TELRISE_PUBLIC_URL="https://anlage.example.com")
from flask import Flask, jsonify
import ad_anmeldung
import adsync
import anmeldung
import auth
from db import open_db

fehler = 0


def check(cond, msg):
    global fehler
    if not cond:
        fehler += 1
        print("FEHLER:", msg)


def g(n):
    return bytes([n]) * 16


# Anmeldename -> (GUID, Kennwort, userAccountControl, Mail, Gruppen)
KONTEN = {"anna": [g(1), "anna-pw", 512, "anna@example.com", set()], "adm-max": [g(2), "max-pw", 512, "", {"CN=Admins,DC=x"}],
          "gast": [g(3), "gast-pw", 512, "", set()], "weg": [g(4), "weg-pw", 514, "", {"CN=Admins,DC=x"}]}
kaputt, binds = False, []


class V:
    def unbind(self):
        pass

    def search(self, basis, filter, attributes=None, **_):
        if "objectClass=group" in filter:
            aus = [{"dn": "CN=Admins,DC=x", "raw_attributes": {}}] if "cn=Admins)" in filter else []
        else:
            def passt(name, k):
                if m := re.search(r":1\.2\.840\.113556\.1\.4\.1941:=([^)]*)", filter):
                    return m[1] in k[4]
                if m := re.search(r"objectGUID=([^)]*)", filter):
                    return m[1].replace("\\", "") == k[0].hex()
                return f"(sAMAccountName={name})" in filter or bool(k[3]) and f"(mail={k[3]})" in filter
            aus = [{"dn": f"CN={n},DC=x", "raw_attributes": {"objectGUID": [k[0]], "sAMAccountName": [n.encode()],
                    "userAccountControl": [str(k[2]).encode()]}} for n, k in KONTEN.items() if passt(n, k)]
        self.result, self.response = {"result": 0}, [{"type": "searchResEntry", **x} for x in aus]


def verbinden(w, ende):
    if kaputt:
        raise adsync.AdFehler("AD-Server nicht erreichbar.")
    if w["konto"] != "leser":
        n = w["konto"][3:].split(",")[0]
        binds.append(n)
        if KONTEN[n][1] != w["kennwort"]:
            raise adsync.Abgelehnt("falsch")
    return V()


adsync.verbinden = verbinden
adsync.kennwort_pruefen.__defaults__ = (*adsync.kennwort_pruefen.__defaults__[:-1], verbinden)
auth.time.sleep = lambda s: None
cfg = Path(tempfile.mkdtemp())
db = open_db(cfg)
db.put("anmeldung", {"hash": auth.passwort_hash("eigenes-passwort")})
db.put("telrise-users", {"users": {"anna@example.com": {"numbers": ["21"], "name": "Anna A", "ad": {"guid": g(1).hex()}}}})
e = anmeldung.Einstellungen(cfg)
A = {"an": True, "server": "dc1.example.com", "konto": "leser", "kennwort": "l", "basis": "OU=Leute,DC=x", "anmelden": True,
     "admin_gruppen": "Admins\n\nAdmins"}
try:
    e.ad_schreiben({**A, "an": False})
    check(False, "Anmeldung ohne Abgleich abgelehnt")
except anmeldung.AnmeldungFehler:
    pass
e.ad_schreiben(A)
check(e.ad()["admin_gruppen"] == ["Admins"], "Gruppen: Zeilen, ohne Doppelte")

app = Flask("t")
werkzeug = auth.setup_auth(app, Path(ROOT), einmal_dir=cfg)
app.add_url_rule("/api/wer", "wer", lambda: jsonify(werkzeug["whoami"]()))
HTTPS = {"environ_base": {"REMOTE_ADDR": "10.0.0.14"}, "headers": {"X-Forwarded-For": "192.168.1.5", "X-Forwarded-Proto": "https",
                                                                  "X-Forwarded-Host": "anlage.example.com"}}


def rein(name, pw, **kw):
    c = app.test_client()
    r = c.post("/auth/local", json={"username": name, "password": pw}, **{**HTTPS, **kw})
    return c, r.status_code, r.get_json() or {}


def wer(c):
    r = c.get("/api/wer", **HTTPS)
    return r.get_json() if r.status_code == 200 else None


check(app.test_client().get("/api/auth/info", **HTTPS).get_json()["ad"] is True, "Anmeldeseite bietet das AD an")
c, code, _ = rein("anna", "anna-pw")
u = wer(c)
check(code == 200 and u and u["email"] == "anna@example.com" and not u["admin"] and u["name"] == "Anna A" and "ad" not in u, f"Benutzer {code} {u}")
m, code, _ = rein("X\\adm-max", "max-pw")
u = wer(m)
check(code == 200 and u and u["admin"] and not u["email"], f"Administrator ohne E-Mail-Adresse {code} {u}")
check(rein("anna@example.com", "anna-pw")[1] == 200, "Anmeldung mit E-Mail-Adresse")
check(rein("gast", "gast-pw")[1] == 403, "nicht abgeglichen, kein Administrator")
check(rein("weg", "weg-pw")[1] == 401 and rein("niemand", "x")[1] == 401 and rein("*", "x")[1] == 401, "deaktiviert, unbekannt, Stern")
check(rein("anna", "")[1] == 401, "leeres Kennwort")
lan = {"environ_base": {"REMOTE_ADDR": "192.168.1.5"}, "headers": {}}
check(rein("anna", "anna-pw", **lan)[1] == 403, "ohne HTTPS abgelehnt")
check(rein("admin", "eigenes-passwort", **lan)[1] == 200, "admin geht weiter über HTTP im LAN")
aussen = {**HTTPS, "headers": {**HTTPS["headers"], "X-Forwarded-For": "203.0.113.9"}}
check(rein("anna", "anna-pw", **aussen)[1] != 200, "von außen nicht")
check(c.get("/api/wer", **aussen).status_code != 200, "Sitzung gilt von außen nicht")

# Fehlversuche: höchstens drei Fragen, dasselbe falsche nur einmal
binds.clear()
codes = [rein("anna", p)[1] for p in ("f1", "f1", "f2", "f3", "f4", "anna-pw")]
check(codes == [401, 401, 401, 401, 429, 429] and len(binds) == 3, f"Drossel {codes} {binds}")
ad_anmeldung.FALSCH.clear()

# AD weg: Sitzungen und Rollen bleiben, neue Anmeldung geht nicht, admin schon
kaputt = True
o = ad_anmeldung.AdAnmeldung(e)
check(o.admins_holen() and wer(m)["admin"] and wer(c), "AD weg: Stand bleibt")
check(rein("anna", "anna-pw")[1] == 503 and rein("admin", "eigenes-passwort")[1] == 200, "AD weg: nur admin")
kaputt = False

# Rolle folgt dem AD, ohne neue Anmeldung
KONTEN["anna"][4].add("CN=Admins,DC=x")
KONTEN["adm-max"][4].clear()
check(o.admins_holen() == "" and wer(c)["admin"] and wer(m) is None, "Gruppe gewechselt")
check(o.rolle("anna@example.com") and not o.rolle("fremd@example.com"), "Rolle für Pocket ID")
d = db.get("telrise-users", {})
d["users"]["anna@example.com"]["gesperrt"] = True
db.put("telrise-users", d)
KONTEN["anna"][4].clear()
o.admins_holen()
check(wer(c) is None, "gesperrt beendet die Sitzung")
e.ad_schreiben({**A, "admin_gruppen": "Gibtsnicht"})
check("Gibtsnicht" in o.admins_holen(), "unbekannte Gruppe wird genannt")
e.ad_schreiben({**A, "anmelden": False})
check(rein("anna", "anna-pw")[1] == 401 and app.test_client().get("/api/auth/info", **HTTPS).get_json()["ad"] is False, "ausgeschaltet")
print("FEHLER" if fehler else "ALLE OK")
sys.exit(1 if fehler else 0)
