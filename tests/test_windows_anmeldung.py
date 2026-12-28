"""Windows-Anmeldung (windows_anmeldung.py): Keytab, Route /auth/windows, Zuordnung zum Konto. Ticketprüfung und LDAP sind nachgebaut."""
import base64
import os
import struct
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.update(TELRISE_SECRET_KEY="t", TRAEFIK_IP="10.0.0.14", TELRISE_PUBLIC_URL="https://anlage.example.com")
from flask import Flask, jsonify
import ad_anmeldung
import anmeldung
import auth
import windows_anmeldung as wa
from db import open_db

fehler = 0


def check(cond, msg):
    global fehler
    if not cond:
        fehler += 1
        print("FEHLER:", msg)


def scheitert(tun, text):
    try:
        tun()
    except anmeldung.AnmeldungFehler as f:
        check(text in str(f), f"{text!r} erwartet, kam {f}")
    else:
        check(False, f"{text!r} erwartet, kam kein Fehler")


def eintrag(dienst, art=18, kvno=2):
    def t(s):
        return struct.pack(">H", len(s)) + s.encode()
    teile = dienst.split("/")
    e = struct.pack(">H", len(teile)) + t("EXAMPLE.COM") + b"".join(map(t, teile)) + struct.pack(">IIBHH", 1, 0, kvno & 255, art, 32) + b"k" * 32 \
        + struct.pack(">I", kvno)
    return struct.pack(">i", len(e)) + e


KOPF = b"\x05\x02"
gut = KOPF + eintrag("HTTP/anlage.example.com") + struct.pack(">i", -8) + b"x" * 8 + eintrag("HTTP/zwei.example.com", 17, 300)
check(wa.keytab_lesen(gut) == [{"name": "HTTP/anlage.example.com@EXAMPLE.COM", "kvno": 2, "art": "AES-256"},
                               {"name": "HTTP/zwei.example.com@EXAMPLE.COM", "kvno": 300, "art": "AES-128"}], "Keytab mit Lücke")
scheitert(lambda: wa.keytab_lesen(gut + eintrag("krbtgt/EXAMPLE.COM")), "krbtgt")
scheitert(lambda: wa.keytab_lesen(KOPF + eintrag("HTTP/a.b", 23)), "AES")
scheitert(lambda: wa.keytab_lesen(gut[:-5]), "keine gültige")
scheitert(lambda: wa.keytab_lesen(b"unsinn"), "keine gültige")
check(wa.realm("OU=Leute, DC=example, DC=com") == "EXAMPLE.COM", "Realm")
check(wa.rid_lesen(b"\x01\x10" + bytes(118) + struct.pack("<I", 1105)) == 1105, "RID")
scheitert(lambda: wa.rid_lesen(b"\x01\x10"), "keine Angaben")
scheitert(lambda: wa.ticket_pruefen(b"NTLMSSP\x00abc", gut), "NTLM")
scheitert(lambda: wa.ticket_pruefen(b"unsinn", gut), "nicht angenommen")        # über die echte Bibliothek

KONTEN = {"anna": {"guid": "01" * 16, "konto": "anna", "rid": 1105}, "gast": {"guid": "02" * 16, "konto": "gast", "rid": 1106}}
ad_anmeldung.finden = lambda w, name: KONTEN.get(name)
cfg = Path(tempfile.mkdtemp())
db = open_db(cfg)
db.put("telrise-users", {"users": {"anna@example.com": {"numbers": ["21"], "name": "Anna A", "ad": {"guid": "01" * 16}}}})
e = anmeldung.Einstellungen(cfg)
AD = {"an": True, "server": "dc1.example.com", "konto": "leser", "kennwort": "l", "basis": "OU=Leute,DC=example,DC=com", "anmelden": True}
w = wa.WindowsAnmeldung(e, ad_anmeldung.AdAnmeldung(e))
KT = base64.b64encode(gut).decode()
scheitert(lambda: w.schreiben({"an": True}), "Keytab")
scheitert(lambda: w.schreiben({"an": True, "keytab": KT}), "AD-Kennwort")
e.ad_schreiben(AD)
w.schreiben({"an": True, "keytab": KT})
check(w.an() and KT not in str(db.get(wa.DOK, {})) and "keytab" not in w.anzeige(), "eingeschaltet, Keytab verschlüsselt und nie in der Antwort")

app = Flask("t")
werkzeug = auth.setup_auth(app, Path(ROOT), einmal_dir=cfg)
app.add_url_rule("/api/wer", "wer", lambda: jsonify(werkzeug["whoami"]()))


def holen(c, pfad, von="192.168.1.5", schema="https", **kopf):
    return c.get(pfad, environ_base={"REMOTE_ADDR": "10.0.0.14"},
                 headers={"X-Forwarded-For": von, "X-Forwarded-Proto": schema, "X-Forwarded-Host": "anlage.example.com", **kopf})


TICKET = ("anna@EXAMPLE.COM", 1105)
wa.ticket_pruefen = lambda token, keytab: TICKET if keytab == gut else None
N = {"Authorization": "Negotiate " + base64.b64encode(b"t").decode()}
check(holen(app.test_client(), "/api/auth/info").get_json()["windows"] is True, "Anmeldeseite bietet es an")
c = app.test_client()
r = holen(c, "/auth/windows?next=/me'><script>")
check(r.status_code == 401 and r.headers["WWW-Authenticate"] == "Negotiate" and b"windows=nein" in r.data and b"<script" not in r.data, "401 mit Rückweg")
r = holen(c, "/auth/windows?next=/me", **N)
check(r.status_code == 302 and r.headers["Location"] == "/me", "angemeldet")
u = holen(c, "/api/wer").get_json()
check(u["email"] == "anna@example.com" and not u["admin"] and "windows" not in u and "ad" not in u, f"Benutzer {u}")
check(holen(c, "/logout").headers["Location"] == "/login?abgemeldet=1", "Abmelden")
for t, warum in ((("anna@EXAMPLE.COM", 1106), "Name und RID verschieden"), (("anna@FREMD.COM", 1105), "fremde Domäne"),
                 (("HTTP/x@EXAMPLE.COM", 1105), "Dienst"), (("weg@EXAMPLE.COM", 1), "unbekannt"), (("gast@EXAMPLE.COM", 1106), "nicht freigeschaltet")):
    TICKET, c = t, app.test_client()
    r = holen(c, "/auth/windows", **N)
    check("/login?error=" in r.headers.get("Location", "") and holen(c, "/api/wer").status_code == 401, warum)
check(w.anzeige()["letzter"]["text"], "letzter Fehler für die Karte")
TICKET = ("anna@EXAMPLE.COM", 1105)
for kw, warum in (({"von": "203.0.113.9"}, "von außen"), ({"schema": "http"}, "ohne HTTPS")):
    check("/login?error=" in holen(app.test_client(), "/auth/windows", **kw, **N).headers.get("Location", ""), warum)
c = app.test_client()
holen(c, "/auth/windows", **N)
w.schreiben({"an": False})
check(holen(c, "/api/wer").status_code == 401, "Ausschalten beendet die Sitzung")
print("FEHLER" if fehler else "ALLE OK")
sys.exit(1 if fehler else 0)
