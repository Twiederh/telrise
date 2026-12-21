"""Betrieb ohne CME: Faxnummern (anlage_asterisk.py, fax_anlage.py)"""
import os, sqlite3, sys, tempfile
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="")
os.environ.pop("CME_HOST", None)
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import anlage_asterisk
import telrise
import db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    """Asterisk-Attrappe: merkt sich Befehle und Aktionen"""
    def __init__(self):
        self.befehle, self.aktionen = [], []

    def command(self, cmd):
        if " show " in cmd or cmd == "confbridge list":
            return ""
        self.befehle.append(cmd)
        return ""

    antwort = None

    def run(self, aktion):
        self.aktionen.append(aktion)
        return self.antwort or [{"Response": "Success"}]


ami = Ami()
anlage_asterisk.ami_verbindung = lambda: ami
anlage_asterisk.Halten.start = lambda self: None

app = telrise.create_app(anlage_asterisk.KeineCme())
c = app.test_client()
an = app.config["ANLAGE"]


def put(art, key, /, **w):
    r = c.put(f"/api/anlage/{art}/{key}", json=w)
    return r.status_code, r.get_json()


def ok(art, key, /, **w):
    s, j = put(art, key, **w)
    check(s == 200 and j["ok"], f"{art} {key} gespeichert {j.get('error', '')}")
    return j


def nein(art, key, teil, /, **w):
    s, j = put(art, key, **w)
    check(s == 400 and teil in j["error"], f"abgelehnt: {art} {key} {w} -> {j.get('error')}")


# --- Datenbank Stand 10 ---
con = an.db.anlage()
check(con.execute("PRAGMA user_version").fetchone()[0] == db.VERSION == 13, "Datenbank auf Stand 13")
check("t38" in [r[1] for r in con.execute("PRAGMA table_info(leitung)")], "Spalte leitung.t38")
check([r[1] for r in con.execute("PRAGMA table_info(fax)")] == ["nummer", "name", "mail", "abgehend"], "Tabelle fax")

# Stand 8 wird ergänzt
alt = tempfile.mkdtemp()
from pathlib import Path
dbalt = db.Db(Path(alt))
if dbalt is not None:
    ca = dbalt.connect()
    ca.execute("BEGIN IMMEDIATE")
    for schritt in db.SCHEMA[:8]:
        for sql in schritt:
            ca.execute(sql)
    ca.execute("PRAGMA user_version = 8")
    ca.execute("COMMIT")
    ca = dbalt.anlage()
    check(ca.execute("PRAGMA user_version").fetchone()[0] == db.VERSION
          and "t38" in [r[1] for r in ca.execute("PRAGMA table_info(leitung)")], "Stand 8 auf den neuen Stand ergänzt")

# --- Faxnummern ---
ok("anschluss", "21", neu=True, name="Thomas", standort=1)
ok("fax", "8100", neu=True, name="Fax Büro", mail="fax@example.invalid")
f = an.daten().faxe
check([dict(x) for x in f] == [{"nummer": "8100", "name": "Fax Büro", "mail": "fax@example.invalid", "abgehend": None}],
      "Faxnummer angelegt")
check(c.get("/api/anlage").get_json()["faxe"][0]["nummer"] == "8100", "/api/anlage liefert faxe")
nein("fax", "21", "Die Nummer 21 gibt es schon (Anschluss)", neu=True, name="x")
nein("anschluss", "8100", "Die Nummer 8100 gibt es schon (Fax)", neu=True, name="x", standort=1)
nein("fax", "8100", "schon", neu=True, name="x")
nein("fax", "8101", "E-Mail-Adresse ungültig", neu=True, name="x", mail="kein-at")
ok("fax", "8101", neu=True, name="Fax ohne Mail", mail="")
nein("fax", "8101", "Die Rufnummer +499999 gibt es nicht", name="x", abgehend="+499999")
nein("fax", "8102", "gibt es nicht", name="x")
nein("fax", "110", "Nummer", neu=True, name="x")
nein("fax", "8102", "Name", neu=True, name="")

# --- Leitung mit T.38, Rufnummer auf Fax ---
s, j = put("leitung", "neu", name="Amt", art="trunk", standort=1, host="10.0.0.5")
check(s == 200, f"Leitung angelegt {j}")
lid = j["id"]
check(an.daten().leitungen[0]["t38"] == 1, "T.38 ab Werk an")
ok("leitung", str(lid), t38=False)
check(an.daten().leitungen[0]["t38"] == 0, "T.38 ausgeschaltet")
ok("leitung", str(lid), name="Amt neu")
check(an.daten().leitungen[0]["t38"] == 0, "ohne Feld bleibt T.38 aus")
ok("leitung", str(lid), t38=True)
nein("leitung", str(lid), "T.38", t38="vielleicht")
ok("rufnummer", "+4930274191296", neu=True, leitung=lid, ziel="8100")
r = c.delete("/api/anlage/fax/8100")
check(r.status_code == 400 and "Wird noch benutzt: Rufnummer +4930274191296" in r.get_json()["error"], "benutzte Faxnummer bleibt")
ok("fax", "8100", name="Fax Büro", mail="fax@example.invalid", abgehend="+4930274191296")
check(an.daten().faxe[0]["abgehend"] == "+4930274191296", "Faxnummer mit Rufnummer nach draußen")
check(c.delete("/api/anlage/fax/8101").get_json()["ok"], "unbenutzte Faxnummer gelöscht")
check([x["nummer"] for x in an.daten().faxe] == ["8100"], "nur noch 8100")
r = c.delete("/api/anlage/rufnummer/+4930274191296")
check(r.status_code == 400 and "Fax 8100" in r.get_json()["error"], "Rufnummer, die eine Faxnummer nach draußen nutzt, bleibt")

# --- Rufnummer gleich im Fax-Formular (wie beim Anschluss) ---
fax = lambda n: next(f for f in c.get("/api/anlage").get_json()["faxe"] if f["nummer"] == n)
nrn = lambda: {r["e164"]: r["ziel"] for r in an.daten().rufnummern}
ok("fax", "8200", neu=True, name="Neu", rufnummer="+4930274191297", leitung=lid)
check(nrn()["+4930274191297"] == "8200" and fax("8200")["rufnummer"] == fax("8200")["abgehend"] == "+4930274191297", "Faxnummer mit neuer Rufnummer")
ok("anschluss", "298", neu=True, name="Versehen", standort=1, rufnummer="+4930274191298", leitung=lid)
nein("fax", "8201", "gehört schon zu 298", neu=True, name="x", rufnummer="+4930274191298", leitung=lid)
check("8201" not in [f["nummer"] for f in an.daten().faxe], "nichts halb angelegt")
ok("fax", "8201", neu=True, name="Umzug", rufnummer="+4930274191298", leitung=lid, umziehen=True)
check(nrn()["+4930274191298"] == "8201", "Rufnummer vom Anschluss übernommen")
ok("fax", "8200", name="Neu", rufnummer="+4930274191299", leitung=lid)
check("+4930274191297" not in nrn() and nrn()["+4930274191299"] == "8200", "Rufnummer gewechselt")
ok("fax", "8200", name="Neu", rufnummer="", leitung=lid, abgehend=None)
check("+4930274191299" not in nrn() and fax("8200")["abgehend"] is None, "Rufnummer weggenommen")
check(c.delete("/api/anlage/fax/8200").get_json()["ok"], "Fax ohne Rufnummer gelöscht")
r = c.delete("/api/anlage/fax/8201").get_json()
check(not r["ok"] and "Anschluss 298" in r["error"], "Nummer, unter der noch ein Anschluss anruft, bleibt")
check(c.delete("/api/anlage/anschluss/298").get_json()["ok"] and c.delete("/api/anlage/fax/8201").get_json()["ok"]
      and "+4930274191298" not in nrn(), "Löschen nimmt die eigene Rufnummer mit")


# --- Senden (fax_anlage.py) ---
import io, json, subprocess
from pathlib import Path
pdf = Path(d) / "probe.pdf"
subprocess.run(["gs", "-q", "-sDEVICE=pdfwrite", "-o", str(pdf), "-c", "showpage"], check=True)
def senden(von, an_="+4930123", **w):
    return c.post("/api/vmapps/fax/send", data={"to": an_, "from": von, "header": "Büro", "file": (io.BytesIO(pdf.read_bytes()), "a.pdf"), **w},
                  content_type="multipart/form-data")
r = senden("8100")
check(r.status_code == 200 and r.get_json()["ok"], f"Fax von 8100 gesendet {r.get_json()}")
o = ami.aktionen[-1]
check(o["Action"] == "Originate" and o["Channel"] == "Local/+4930123@fax-raus/n" and o["Context"] == "fax-senden" and o["Exten"] == "s",
      f"Originate über fax-raus: {o}")
check("FAXNR=8100" in o["Variable"] and "FAXJOB=" in o["Variable"] and "FAXSTATION=+4930274191296" in o["Variable"], f"Variablen: {o['Variable']}")
job = r.get_json()["job"]
check((Path(d) / "spool/fax/out" / f"{job['id']}.tif").exists(), "TIFF im Spool der Anlage")
ok("anschluss", "21", name="Thomas", standort=1, abgehend="+4930274191296")
r = senden("21")
check(r.status_code == 200 and "FAXNR=21" in ami.aktionen[-1]["Variable"], "Anschluss als Absender")
ok("fax", "8101", neu=True, name="Fax ohne Amt", mail="")
r = senden("8101")
check(r.status_code == 400 and r.get_json()["error"] == "Für diese Faxnummer ist keine Rufnummer nach draußen eingestellt.",
      f"Fax ohne abgehend: {r.get_json()}")
ok("anschluss", "22", neu=True, name="Küche", standort=1)
r = senden("22")
check(r.status_code == 400 and "keine Rufnummer nach draußen" in r.get_json()["error"], "Anschluss ohne abgehend")
n = len(ami.aktionen)
r = senden("99")
check(r.status_code == 400 and "Absender" in r.get_json()["error"] and len(ami.aktionen) == n, "fremder Absender")
ami.antwort = [{"Response": "Error", "Message": "kaputt"}]
r = senden("8100")
check(r.status_code == 400 and "abgelehnt" in r.get_json()["error"], "Ablehnung von Asterisk gemeldet")
ami.antwort = None
check(app.config["FAX"]["numbers"]() == [{"number": "8100", "name": "Fax Büro"}, {"number": "8101", "name": "Fax ohne Amt"}],
      f"Faxnummern für Benutzer: {app.config['FAX']['numbers']()}")
fd = Path(d) / "spool/fax"
(fd / "20261218-1-1.json").write_text(json.dumps({"number": "8100", "pages": 1}))
check([x["id"] for x in app.config["FAX"]["received"]()] == ["20261218-1-1"], "empfangene Faxe")
check(c.get("/api/vmapps/fax/files/20261218-1-1.pdf").status_code == 404, "PDF fehlt: 404")
check(c.get("/static/fax.js").status_code == 200, "fax.js wird ausgeliefert")
l = c.get("/api/fax").get_json()
check(l["ok"] and [x["id"] for x in l["received"]] == ["20261218-1-1"] and isinstance(l["sent"], list), f"Übersicht für den Tab Fax: {l}")
en = app.config["FAX"]["enabled"]
check(en() if callable(en) else en, "Fax an")

# --- Modul fax aus ---
r = c.put("/api/module/fax", json={"an": False})
check(r.status_code == 400 and "Rufnummer +4930274191296" in r.get_json()["error"], f"benutztes Modul bleibt an: {r.get_json()}")
ok("fax", "8100", name="Fax Büro", mail="fax@example.invalid", abgehend="+4930274191296")
ok("fax", "8100", name="Fax Büro", mail="fax@example.invalid", abgehend=None)
ok("rufnummer", "+4930274191296", leitung=lid, ziel="21")
r = c.put("/api/module/fax", json={"an": False})
check(r.status_code == 200, f"Modul fax aus {r.get_json()}")
check(senden("21").status_code == 404, "Senden bei Modul aus: 404")
check(c.get("/api/vmapps/fax/files/x.pdf").status_code == 404, "Ablage bei Modul aus: 404")
check(c.get("/api/fax").status_code == 404, "Übersicht bei Modul aus: 404")
en = app.config["FAX"]["enabled"]
check(not (en() if callable(en) else en), "Benutzerseite: Fax aus")
nein("fax", "8102", "ausgeschaltet", neu=True, name="x")
nein("rufnummer", "+4930274191297", "ausgeschaltet", neu=True, leitung=lid, ziel="8100")
import modul, waehlplan
w = waehlplan.extensions(modul.fuer_waehlplan(an.daten(), modul.aus(an.db)))
check("fax-empfang" not in w and "8100" not in w, "Modul aus: keine Faxzeilen im Wählplan")
check(c.put("/api/module/fax", json={"an": True}).status_code == 200 and "8100" in waehlplan.extensions(modul.fuer_waehlplan(an.daten(), modul.aus(an.db))),
      "Modul wieder an")

# T.38 je Leitung: Asterisk muss UDPTL aus einem veröffentlichten Bereich nehmen (Standard 4000-4999 kommt nie an)
import re as _re
from pathlib import Path as _P
_u = (_P(ROOT) / "asterisk/etc-anlage/udptl.conf").read_text() if (_P(ROOT) / "asterisk/etc-anlage/udptl.conf").exists() else ""
_us, _ue = (int(_re.search(r"^udptl%s=(\d+)" % k, _u, _re.M).group(1)) if _re.search(r"^udptl%s=" % k, _u, _re.M) else 0 for k in ("start", "end"))
_ep = (_P(ROOT) / "asterisk/entrypoint.sh").read_text()
_re_end = int(_re.search(r'RTP_END="\$\{RTP_END:-(\d+)\}"', _ep).group(1))
for _f in ("docker-compose.anlage.yml", "installation/docker-compose.yml"):
    _m = _re.search(r'(\d+)-(\d+):\d+-\d+/udp', (_P(ROOT) / _f).read_text())
    check(_m and int(_m.group(1)) <= _us <= _ue <= int(_m.group(2)), f"{_f}: UDPTL {_us}-{_ue} veröffentlicht")
check(_re_end < _us, f"RTP endet ({_re_end}) vor UDPTL ({_us})")
print("ok")
