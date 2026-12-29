"""Standort-Proxy: Daten je Standort in telrise (standort_proxy.py)"""
import base64, contextlib, io, os, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="",
                  NOTRUF_TEST="9110", IMAGE_TAG="abc123")
os.environ.pop("WG_ZENTRALE_PUB", None)
ZPUB = Path(d) / "push" / "wg" / "zentrale.pub"      # schreibt der Dienst wg der Zentrale
os.environ.pop("CME_HOST", None)
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import anlage_asterisk, telrise, standort_proxy, waehlplan


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
app = telrise.create_app(anlage_asterisk.KeineCme())
c = app.test_client()
an = app.config["ANLAGE"]
conn = an.db.anlage()


def schluessel(n):
    return base64.b64encode(bytes([n]) * 32).decode()


def put(art, key, /, **w):
    r = c.put(f"/api/anlage/{art}/{key}", json=w)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def heute(sid):
    return standort_proxy.daten(sid, an.daten(klartext=True))


# --- Migration: neue Spalten, Vorgabe 0 ---
spalten = {r[1] for r in conn.execute("PRAGMA table_info(standort)")}
check({"proxy", "wg_ip", "wg_pub", "token_hash", "gekoppelt", "zuletzt", "kopplung_hash", "kopplung_bis", "proxy_adresse"} <= spalten,
      "Spalten da")
check(conn.execute("PRAGMA user_version").fetchone()[0] >= 9, "DB-Version mindestens 9")
check(conn.execute("SELECT proxy_adresse FROM standort WHERE id = 1").fetchone()[0] is None, "ohne Adresse: NULL (Proxy verbindet)")
check(conn.execute("SELECT proxy FROM standort WHERE id = 1").fetchone()[0] == 0, "Standort ohne Proxy")

# --- Schlüssel prüfen ---
for schlecht in ("abc", "", None, 5, "A" * 44, "A" * 42 + "B=", base64.b64encode(b"x" * 33).decode()):
    try:
        standort_proxy.einrichten(conn, 1, schlecht)
        check(False, f"Schlüssel {schlecht!r} abgelehnt")
    except ValueError:
        check(True, f"Schlüssel {str(schlecht)[:10]!r} abgelehnt")
check(conn.execute("SELECT proxy FROM standort WHERE id = 1").fetchone()[0] == 0, "nach Fehlern nichts gespeichert")

# --- Tunnel der Zentrale noch nicht bereit: zentrale.pub fehlt oder ist leer ---
for inhalt in (None, "", "\n"):
    if inhalt is not None:
        ZPUB.parent.mkdir(parents=True, exist_ok=True)
        ZPUB.write_text(inhalt)
    try:
        standort_proxy.einrichten(conn, 1, schluessel(1))
        check(False, f"zentrale.pub {inhalt!r}: abgelehnt")
    except standort_proxy.TunnelNichtBereit as e:
        check("noch nicht bereit" in str(e), f"zentrale.pub {inhalt!r}: abgelehnt")
r = c.post("/api/anlage/standort/1/proxy", json={"wg_pub": schluessel(1)})
check(r.status_code == 503 and "Tunnel der Zentrale" in r.get_json()["error"], f"POST ohne zentrale.pub: 503 {r.get_json()}")
check(conn.execute("SELECT proxy FROM standort WHERE id = 1").fetchone()[0] == 0, "ohne zentrale.pub nichts gespeichert")
ZPUB.write_text(schluessel(42) + "\n")

# --- Adressen und Token ---
s2 = put("standort", "neu", name="Lager", vorwahl="03027")["id"]
s3 = put("standort", "neu", name="Laden", vorwahl="06181")["id"]
a = standort_proxy.einrichten(conn, 1, schluessel(1))
b = standort_proxy.einrichten(conn, s2, schluessel(2))
check((a["wg_ip"], b["wg_ip"]) == ("10.99.0.2", "10.99.0.3"), f"Adressen {a['wg_ip']} {b['wg_ip']}")
check(len(a["token"]) == 64 and int(a["token"], 16) >= 0 and a["token"] != b["token"], "Token 64 hex, verschieden")
check(a["zentrale_wg_ip"] == "10.99.0.1" and a["sip_domain"] == "anlage.test" and a["zentrale_pub"] == schluessel(42),
      "Antwort vollständig, Schlüssel der Zentrale aus zentrale.pub")
alles = " ".join(str(v) for r in conn.execute("SELECT * FROM standort") for v in tuple(r))
check(a["token"] not in alles and b["token"] not in alles, "Token nirgends in der Tabelle")
check(standort_proxy.zu_token(conn, a["token"]) == 1 and standort_proxy.zu_token(conn, b["token"]) == s2, "zu_token findet")
check(standort_proxy.zu_token(conn, "falsch") is None and standort_proxy.zu_token(conn, "") is None, "falscher Token: None")
a2 = standort_proxy.einrichten(conn, 1, schluessel(3))
check(a2["wg_ip"] == "10.99.0.2" and a2["token"] != a["token"], "Neu koppeln: gleiche Adresse, neuer Token")
check(standort_proxy.zu_token(conn, a["token"]) is None and standort_proxy.zu_token(conn, a2["token"]) == 1, "alter Token tot")
standort_proxy.entkoppeln(conn, 1)
check(standort_proxy.zu_token(conn, a2["token"]) is None, "entkoppelt: Token tot")
check(conn.execute("SELECT proxy, wg_ip, wg_pub, token_hash FROM standort WHERE id = 1").fetchone()[:] == (0, None, None, None),
      "entkoppelt: Felder leer")
neu = standort_proxy.einrichten(conn, s3, schluessel(4))
check(neu["wg_ip"] == "10.99.0.2", "frei gewordene .2 wird wieder vergeben")
standort_proxy.entkoppeln(conn, s3)

# --- peers.conf und standorte ---
p = standort_proxy.peers_conf(conn, "10.99.0")
check("AllowedIPs = 10.99.0.3/32" in p and f"PublicKey = {schluessel(2)}" in p, "peers_conf: Peer des Standorts")
check("0.0.0.0" not in p and "10.99.0.2" not in p, "peers_conf: kein 0.0.0.0, entkoppelter Peer weg")
check(standort_proxy.kamailio_standorte(conn) == f"{s2} 10.99.0.3\n", "Datei standorte")

# --- daten(): Leitungen, Formate ---
PW = "Streng;Geheim-4711"
l1 = put("leitung", "neu", name="Box", art="fritzbox", standort=s2, host="192.168.178.1", benutzer="620", kennwort=PW)["id"]
l2 = put("leitung", "neu", name="Amt", art="provider", standort=1, host="sip.example.net", benutzer="konto1", kennwort="x" + PW)["id"]
# Leitungen an Standorten mit Proxy: Zeile L<leitung> <standort> (Kamailio prüft, dass sie nur von dort kommen);
# Leitung 2 an der Zentrale (ohne Proxy) fehlt
check(standort_proxy.kamailio_standorte(conn) == f"{s2} 10.99.0.3\nL{l1} {s2}\n", f"standorte mit Leitung: {standort_proxy.kamailio_standorte(conn)!r}")
check((Path(d) / "push" / "standorte").read_text() == f"{s2} 10.99.0.3\nL{l1} {s2}\n", "Datei standorte nach dem Anlegen der Leitung neu")
put("anschluss", "21", neu=True, name="Anna", standort=s2)
put("anschluss", "22", neu=True, name="Bert", standort=s2)
put("anschluss", "30", neu=True, name="Zentrale Chef", standort=1)
put("rufnummer", "+4930274191283", neu=True, leitung=l1, ziel="21")
put("anschluss", "21", name="Anna", standort=s2, abgehend="+4930274191283")
put("standort", str(s2), name="Lager", vorwahl="03027", notruf_leitung=l1)
r = heute(s2)
check(r["notruf"] == {"host": "192.168.178.1", "port": 5060, "transport": "udp", "benutzer": "620", "kennwort": PW,
                      "ziele": {"110": "110", "112": "112", "9110": "9110"}, "standard": "030274191283"},
      f"Notruf-Zugang {r['notruf']}")
check(r["absender"]["21"] == "030274191283", f"Absender mit eigener Nummer {r['absender']}")
check(r["absender"]["22"] == "030274191283", "ohne eigene Nummer: erste Nummer der Notrufleitung (wie L_NR)")
nb = r["notbetrieb"]
check([(l["id"], l["benutzer"], l["nummern"]) for l in nb["leitungen"]] == [(l1, "620", ["+4930274191283"])], f"Notbetrieb: nur die Leitung vor Ort {nb}")
check(next(a for a in nb["anschluesse"] if a["nummer"] == "21")["leitung"] == l1
      and next(a for a in nb["anschluesse"] if a["nummer"] == "22")["leitung"] is None, "Notbetrieb: hinaus nur mit eigener Nummer")
check(nb["rufnummern"] == [{"nummer": "+4930274191283", "ziele": ["21"]}] and {"21", "22", "30"} <= set(nb["intern"]), "Notbetrieb: Rufnummer und interne Nummern")
check("30" not in r["absender"] and r["image_tag"] == "abc123" and r["sip_domain"] == "anlage.test", "nur Anschlüsse des Standorts")
put("leitung", str(l1), format="ohneplus")
check(heute(s2)["absender"]["21"] == "4930274191283", "Format ohneplus")
check(heute(s2)["notruf"]["standard"] == "4930274191283", "Absender für Geräte anderer Anschlüsse im Format der Leitung")
put("leitung", str(l1), format="e164")
check(heute(s2)["absender"]["21"] == "+4930274191283", "Format e164")
put("leitung", str(l1), format="national")
put("standort", str(s2), name="Lager", vorwahl="03027", notruf_leitung=l2)          # Leitung der Zentrale
check(heute(s2)["notruf"] is None, "Notrufleitung an anderem Standort: None")
put("standort", str(s2), name="Lager", vorwahl="03027", notruf_leitung=None)
check(heute(s2)["notruf"] is None, "ohne Notrufleitung: None")
# Mehrfachanmeldung: Leitung der Zentrale, die der Proxy des Standorts ohne Zentrale selbst anmeldet
for falsch, text in (({"orte": [s2]}, "Mehrfachanmeldung"), ({"mehrfach": 1, "orte": [999]}, "gibt es nicht"),
                     ({"mehrfach": 1, "orte": [s2], "transport": "tls"}, "UDP oder TCP")):
    r = c.put(f"/api/anlage/leitung/{l2}", json=falsch)
    check(r.status_code == 400 and text in r.get_json()["error"], f"{falsch}: 400 {r.get_json()}")
put("rufnummer", "+4930275550", neu=True, leitung=l2, ziel="22")
put("leitung", str(l2), mehrfach=1, orte=[s2])
nb = heute(s2)["notbetrieb"]
fern = next(x for x in nb["leitungen"] if x["id"] == l2)
check([x["id"] for x in nb["leitungen"]] == [l1, l2] and fern["fern"] is True and len(fern["kuerzel"]) == 16 and "fern" not in nb["leitungen"][0],
      f"Notbetrieb: Leitung vor Ort zuerst, dann die mit Mehrfachanmeldung {nb['leitungen']}")
n = heute(s2)["notruf"]
check(n["host"] == "sip.example.net" and n["fern"] is True and n["standard"] == "+4930275550", f"ohne Notrufleitung vor Ort: über sie {n}")
put("leitung", str(l2), name="Amt")
check(next(x for x in c.get("/api/anlage").get_json()["leitungen"] if x["id"] == l2)["orte"] == [s2], "ohne Feld bleiben die Standorte")
put("leitung", str(l2), mehrfach=0)
check(heute(s2)["notruf"] is None and [x["id"] for x in heute(s2)["notbetrieb"]["leitungen"]] == [l1], "ohne Mehrfachanmeldung weg")
r = c.delete("/api/anlage/rufnummer/+4930275550")
check(r.status_code == 200, "Rufnummer gelöscht")
put("leitung", str(l1), transport="tls", port=5061)
put("standort", str(s2), name="Lager", vorwahl="03027", notruf_leitung=l1)
check(heute(s2)["notruf"] is None, "TLS-Leitung: None")
put("leitung", str(l1), transport="udp", port=5060)

# --- format_nummer gegen den Kontext format der extensions.conf ---
ext = (Path(ROOT) / "asterisk/etc-anlage/extensions.conf").read_text()
block = ext.split("[format]", 1)[1].split("\n[", 1)[0]
check("exten => e164,1,Return(${ARG1})" in block and "exten => ohneplus,1,Return(${ARG1:1})" in block
      and "Return(00${ARG1:1})" in block and "Return(0${ARG1:3})" in block, "Kontext format wie erwartet")
for fmt, nr, soll in (("e164", "+4930271111", "+4930271111"), ("ohneplus", "+4930271111", "4930271111"),
                      ("national", "+4930271111", "030271111"), ("national", "+43123456", "0043123456")):
    check(waehlplan.format_nummer(fmt, nr) == soll, f"format_nummer {fmt} {nr}")

# --- Abruf ---
dat = Path(d) / "push"
protokoll = io.StringIO()
with contextlib.redirect_stdout(protokoll), contextlib.redirect_stderr(protokoll):
    k = c.post(f"/api/anlage/standort/{s2}/proxy", json={"wg_pub": schluessel(9)})
    j = k.get_json()
    check(k.status_code == 200 and j["wg_ip"] == "10.99.0.3" and len(j["token"]) == 64, f"POST einrichten {k.status_code} {j}")
    check(c.post(f"/api/anlage/standort/{s2}/proxy", json={"wg_pub": "abc"}).status_code == 400, "POST: schlechter Schlüssel 400")
    check(c.post("/api/anlage/standort/99/proxy", json={"wg_pub": schluessel(9)}).status_code == 404, "POST: Standort fehlt 404")
    check(c.get("/client/v1/standort/daten").status_code == 401, "Abruf ohne Token 401")
    check(c.get("/client/v1/standort/daten", headers={"Authorization": "Bearer falsch"}).status_code == 401, "Abruf falscher Token 401")
    check(c.get("/client/v1/standort/daten", headers={"Authorization": j["token"]}).status_code == 401, "Abruf ohne Bearer 401")
    a = c.get("/client/v1/standort/daten", headers={"Authorization": f"Bearer {j['token']}"})
    liste = c.get("/api/anlage").get_data(as_text=True)
check(a.status_code == 200 and a.get_json()["notruf"]["kennwort"] == PW, "Abruf mit Token 200, Kennwort in der Antwort")
check(PW not in protokoll.getvalue() and PW not in liste, "Kennwort nicht im Protokoll und nicht in der Standortliste")
check(conn.execute("SELECT zuletzt FROM standort WHERE id = ?", (s2,)).fetchone()[0], "zuletzt gesetzt")
ort = next(x for x in c.get("/api/anlage").get_json()["standorte"] if x["id"] == s2)
check(ort["proxy"] == 1 and ort["wg_ip"] == "10.99.0.3" and ort["zuletzt"] and "token_hash" not in ort and j["token"] not in liste,
      "Standortliste zeigt proxy, wg_ip, zuletzt, nie token_hash")

# --- Dateien ---
check((dat / "standorte").read_text() == f"{s2} 10.99.0.3\nL{l1} {s2}\n", "Datei standorte geschrieben, mit Leitung")
pc = dat / "wg" / "peers.conf"
check(pc.stat().st_mode & 0o777 == 0o600 and f"PublicKey = {schluessel(9)}" in pc.read_text(), "peers.conf 0600")
check(c.delete("/api/anlage/standort/99/proxy").status_code == 200, "DELETE unbekannter Standort harmlos")
check(c.delete(f"/api/anlage/standort/{s2}/proxy").status_code == 200 and (dat / "standorte").read_text() == ""
      and "[Peer]" not in pc.read_text(), "DELETE entkoppelt, Dateien leer (auch ohne Zeile der Leitung)")
check(c.get("/client/v1/standort/daten", headers={"Authorization": f"Bearer {j['token']}"}).status_code == 401, "Token nach DELETE tot")
# Standort mit Proxy lässt sich nicht löschen
standort_proxy.einrichten(conn, s3, schluessel(7))
r = c.delete(f"/api/anlage/standort/{s3}")
check(r.status_code == 400 and "Standort-Proxy" in r.get_json()["error"], "Standort mit Proxy nicht löschbar")

# ================================================================ T2: Kopplung mit Code
standort_proxy.entkoppeln(conn, s3)
os.environ["SIP_GW_NAME"] = "anlage.test"
T0 = 1_000_000.0

# --- kopplung_erzeugen ---
try:
    standort_proxy.kopplung_erzeugen(conn, 99, T0)
    check(False, "Kopplung für unbekannten Standort")
except KeyError:
    check(True, "Kopplung für unbekannten Standort: KeyError")
code1, bis = standort_proxy.kopplung_erzeugen(conn, 1, T0)
check(len(code1) == 22 and bis == T0 + 1800 == T0 + standort_proxy.KOPPLUNG_GUELTIG, f"Code 22 Zeichen, gültig 1800 s ({bis})")
alles = " ".join(str(v) for r in conn.execute("SELECT * FROM standort") for v in tuple(r))
check(code1 not in alles, "Code nirgends im Klartext in der Tabelle")
code2, _ = standort_proxy.kopplung_erzeugen(conn, 1, T0 + 10)
_echt = standort_proxy.secrets.token_urlsafe
_folge = iter(["--abcdefghijklmnopqrst", "-abcdefghijklmnopqrstu"])
standort_proxy.secrets.token_urlsafe = lambda n: next(_folge, None) or _echt(n)
try:
    code_minus, _ = standort_proxy.kopplung_erzeugen(conn, 1, T0 + 10)
finally:
    standort_proxy.secrets.token_urlsafe = _echt
check(not code_minus.startswith("-") and len(code_minus) == 22, f"Code nie mit „-“ vorn, neu gezogen ({code_minus!r})")
check(all(not standort_proxy.kopplung_erzeugen(conn, 1, T0 + 10)[0].startswith("-") for _ in range(300)),
      "300 Codes, keiner mit „-“ vorn")
code2, _ = standort_proxy.kopplung_erzeugen(conn, 1, T0 + 10)
check(code2 != code1, "zweiter Code ist ein anderer")
try:
    standort_proxy.koppeln(conn, code1, schluessel(11), T0 + 20)
    check(False, "erster Code nach dem zweiten ungültig")
except standort_proxy.KopplungUngueltig:
    check(True, "erster Code nach dem zweiten ungültig")

# --- koppeln ---
k = standort_proxy.koppeln(conn, code2, schluessel(11), T0 + 20)
check(k["wg_ip"] == "10.99.0.2" and k["endpunkt"] == "anlage.test:51820" and k["zentrale_url"] == "https://anlage.test"
      and k["image_tag"] == "abc123" and k["standort"] == 1 and len(k["token"]) == 64 and k["zentrale_pub"] == schluessel(42),
      f"koppeln: Antwort {dict(k, token='…')}")
check(standort_proxy.zu_token(conn, k["token"]) == 1, "koppeln: Token gilt")
check(tuple(conn.execute("SELECT kopplung_hash, kopplung_bis FROM standort WHERE id = 1").fetchone()) == (None, None), "Code verbraucht")
try:
    standort_proxy.koppeln(conn, code2, schluessel(12), T0 + 30)
    check(False, "derselbe Code zweimal")
except standort_proxy.KopplungUngueltig:
    check(standort_proxy.zu_token(conn, k["token"]) == 1, "derselbe Code zweimal: abgelehnt, erste Kopplung bleibt")
code3, _ = standort_proxy.kopplung_erzeugen(conn, s2, T0)
try:
    standort_proxy.koppeln(conn, code3, schluessel(13), T0 + 1801)
    check(False, "abgelaufener Code")
except standort_proxy.KopplungUngueltig:
    check(True, "Code nach 1801 s abgelaufen")
for falsch in ("", "x" * 22, None):
    try:
        standort_proxy.koppeln(conn, falsch, schluessel(13), T0)
        check(False, f"Code {falsch!r}")
    except standort_proxy.KopplungUngueltig:
        check(True, f"Code {falsch!r}: ungültig")
code4, _ = standort_proxy.kopplung_erzeugen(conn, s2, T0)
try:
    standort_proxy.koppeln(conn, code4, "abc", T0 + 1)
    check(False, "koppeln mit schlechtem Schlüssel")
except ValueError:
    check(conn.execute("SELECT kopplung_hash FROM standort WHERE id = ?", (s2,)).fetchone()[0] is not None,
          "schlechter Schlüssel: ValueError, Code bleibt")
ZPUB.unlink()
try:
    standort_proxy.koppeln(conn, code4, schluessel(13), T0 + 2)
    check(False, "koppeln ohne zentrale.pub")
except standort_proxy.TunnelNichtBereit:
    check(conn.execute("SELECT kopplung_hash FROM standort WHERE id = ?", (s2,)).fetchone()[0] is not None,
          "ohne zentrale.pub: TunnelNichtBereit, Code bleibt")
ZPUB.write_text(schluessel(42) + "\n")
k2 = standort_proxy.koppeln(conn, code4, schluessel(13), T0 + 3)
check(k2["wg_ip"] == "10.99.0.3" and k2["standort"] == s2, "mit zentrale.pub gelingt derselbe Code")
standort_proxy.entkoppeln(conn, 1)
standort_proxy.entkoppeln(conn, s2)

# --- befehl, zentrale_url, voraussetzung ---
check(standort_proxy.zentrale_url() == "https://anlage.test", "zentrale_url")
check(standort_proxy.befehl("C0DE", "https://anlage.test", "abc123") ==
      "curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/abc123/installation/install.sh | "
      "sudo bash -s -- --standort C0DE --zentrale https://anlage.test", "befehl mit Tag")
check("/telrise/main/installation/" in standort_proxy.befehl("C0DE", "https://anlage.test", ""), "befehl ohne Tag: main")
os.environ.pop("AGENT_URL", None)
check(standort_proxy.voraussetzung() == "Kopplung braucht die Installation mit Dienste-Agent.", "voraussetzung ohne Agent")
os.environ["AGENT_URL"] = "http://agent.test:9095"
check(standort_proxy.voraussetzung() == "", "voraussetzung erfüllt")
os.environ["SIP_GW_NAME"] = ""
check(standort_proxy.voraussetzung().startswith("Erst ein Zertifikat ausstellen") and standort_proxy.zentrale_url() == "",
      "voraussetzung ohne SIP_GW_NAME")
os.environ["SIP_GW_NAME"] = "anlage.test"

# --- Sperre ---
sp = standort_proxy.Sperre(grenze=3, fenster=60, dauer=300)
for i in range(3):
    sp.fehlschlag("1.2.3.4", T0 + i)
check(not sp.gesperrt("1.2.3.4", T0 + 3), "Sperre: 3 Fehlschläge erlaubt")
sp.fehlschlag("1.2.3.4", T0 + 4)
check(sp.gesperrt("1.2.3.4", T0 + 5) and not sp.gesperrt("5.6.7.8", T0 + 5), "Sperre: der vierte sperrt nur diese Adresse")
check(sp.gesperrt("1.2.3.4", T0 + 303) and not sp.gesperrt("1.2.3.4", T0 + 305), "Sperre: 300 s")
for i in range(4):
    sp.fehlschlag("9.9.9.9", T0 + i * 30)
check(not sp.gesperrt("9.9.9.9", T0 + 91), "Sperre: Fehlschläge außerhalb von 60 s zählen nicht")

# --- Agent-Attrappe ---
class Attrappe:
    def __init__(self):
        self.werte, self.aufrufe, self.fehler = {"STANDORTE": ""}, [], None

    def aufruf(self, methode, pfad, daten=None, zeitlimit=5):
        if self.fehler:
            raise self.fehler
        self.aufrufe.append((methode, pfad, daten))
        if methode == "GET" and pfad == "/umgebung":
            return {"werte": dict(self.werte), "gesetzt": {}}
        if methode == "PUT" and pfad == "/umgebung":
            return {"auftrag": "a1"}
        raise AssertionError(pfad)


att = Attrappe()
standort_proxy._agent = lambda: att
uhr = [T0]
standort_proxy._uhr = lambda: uhr[0]


def kopplung(sid, **b):
    return c.post(f"/api/anlage/standort/{sid}/kopplung", json=b)


r = kopplung(s2)
j = r.get_json()
check(r.status_code == 409 and j["bestaetigen"] == "Der Tunnel zu Standort-Proxys wird eingeschaltet: Kamailio und rtpengine "
      "starten neu, laufende Gespräche brechen ab." and not any(m == "PUT" for m, *_ in att.aufrufe), f"STANDORTE aus: Rückfrage {j}")
r = kopplung(s2, bestaetigt=True)
j = r.get_json()
check(r.status_code == 200 and ("PUT", "/umgebung", {"STANDORTE": "1"}) in att.aufrufe and j["auftrag"] == "a1",
      f"bestätigt: Agent bekommt genau STANDORTE=1 {att.aufrufe}")
check(len(j["code"]) == 22 and f"--standort {j['code']} --zentrale https://anlage.test" in j["befehl"]
      and j["gueltig_bis"] == T0 + 1800 and r.headers.get("Cache-Control") == "no-store", "Antwort: Code, Befehl, gültig bis")
att.werte["STANDORTE"], att.aufrufe = "1", []
r = kopplung(s2)
check(r.status_code == 200 and "auftrag" not in r.get_json() and not any(m == "PUT" for m, *_ in att.aufrufe),
      "STANDORTE=1: kein Agent-Auftrag")
code_ui = r.get_json()["code"]
ort = next(x for x in c.get("/api/anlage").get_json()["standorte"] if x["id"] == s2)
check(ort["kopplung_bis"] == T0 + 1800 and "kopplung_hash" not in ort, "Standortliste: kopplung_bis, nie der Hash")
check(kopplung(99).status_code == 404, "Kopplung für unbekannten Standort: 404")
os.environ["SIP_GW_NAME"] = ""
r = kopplung(s2, bestaetigt=True)
check(r.status_code == 409 and r.get_json()["error"].startswith("Erst ein Zertifikat ausstellen"), "ohne SIP_GW_NAME: 409")
os.environ["SIP_GW_NAME"] = "anlage.test"
os.environ.pop("AGENT_URL")
r = kopplung(s2, bestaetigt=True)
check(r.status_code == 409 and "Dienste-Agent" in r.get_json()["error"], "ohne AGENT_URL: 409")
os.environ["AGENT_URL"] = "http://agent.test:9095"
import dienste
att.werte["STANDORTE"], att.fehler = "", dienste.AgentFehler(503, dienste.NICHT_ERREICHBAR)
r = kopplung(s2, bestaetigt=True)
check(r.status_code == 503 and r.get_json()["error"] == dienste.NICHT_ERREICHBAR, "Agent nicht erreichbar: 503")
att.fehler, att.werte["STANDORTE"] = None, "1"
# Der letzte Code (code_ui) gilt noch: die gescheiterten Versuche haben keinen neuen erzeugt
check(c.delete(f"/api/anlage/standort/{s2}/kopplung").status_code == 200
      and conn.execute("SELECT kopplung_hash FROM standort WHERE id = ?", (s2,)).fetchone()[0] is None, "DELETE …/kopplung verwirft")

# --- öffentlicher Endpunkt ---
class aussen:
    """Client von einer öffentlichen Adresse, über HTTPS (Traefik) oder nicht"""
    def __init__(self, ip, https=True):
        self.k = app.test_client()
        self.k.environ_base["REMOTE_ADDR"] = ip
        self.basis = "https://localhost" if https else "http://localhost"

    def get(self, pfad, **w):
        return self.k.get(pfad, base_url=self.basis, **w)

    def post(self, pfad, **w):
        return self.k.post(pfad, base_url=self.basis, **w)


def koppeln(code, wg_pub, ip="203.0.113.5", https=True):
    return aussen(ip, https).post("/client/v1/standort/koppeln", json={"code": code, "wg_pub": wg_pub})


code_ui = kopplung(s2).get_json()["code"]
r = koppeln(code_ui, schluessel(21), https=False)
check(r.status_code == 403 and r.get_json()["error"] == "Von außen nur über HTTPS (Port 443).", "Kopplung von außen über HTTP: 403")
r = aussen("203.0.113.5", https=False).get("/client/v1/standort/daten", headers={"Authorization": "Bearer x"})
check(r.status_code == 403 and r.get_json()["error"] == "Von außen nur über HTTPS (Port 443).", "Abruf von außen über HTTP: 403")
r = koppeln("falsch-falsch-falsch12", schluessel(21))
check(r.status_code == 403 and r.get_json()["error"] == "Code falsch, abgelaufen oder schon benutzt.", "falscher Code: 403")
check(koppeln(code_ui, "abc").status_code == 400, "schlechter Schlüssel: 400")
ZPUB.unlink()
r = koppeln(code_ui, schluessel(21))
check(r.status_code == 503 and r.get_json()["error"] == "Tunnel der Zentrale startet noch, bitte gleich erneut versuchen.",
      "Tunnel nicht bereit: 503")
ZPUB.write_text(schluessel(42) + "\n")
r = koppeln(code_ui, schluessel(21))
j = r.get_json()
check(r.status_code == 200 and j["wg_ip"] == "10.99.0.2" and j["standort"] == s2 and j["endpunkt"] == "anlage.test:51820"
      and r.headers.get("Cache-Control") == "no-store", f"Kopplung: 200 {r.status_code}")
check(f"PublicKey = {schluessel(21)}" in pc.read_text() and (dat / "standorte").read_text() == f"{s2} 10.99.0.2\nL{l1} {s2}\n",
      "peers.conf und standorte nach der Kopplung")
check(koppeln(code_ui, schluessel(22), ip="203.0.113.6").status_code == 403, "derselbe Code noch einmal: 403")
tok = j["token"]
check(c.get("/client/v1/standort/daten", headers={"Authorization": f"Bearer {tok}"}).status_code == 200, "Abruf mit dem neuen Token")

# Sperre: elf falsche Codes von einer Adresse binnen 60 s, die zwölfte Anfrage 429, auch mit gültigem Code
code_ok = kopplung(1).get_json()["code"]
stati = []
for i in range(11):
    uhr[0] = T0 + i
    stati.append(koppeln(f"falsch{i:016d}", schluessel(30), ip="198.51.100.7").status_code)
check(stati == [403] * 11, f"elf falsche Codes: 403 {stati}")
uhr[0] = T0 + 12
r = koppeln(code_ok, schluessel(30), ip="198.51.100.7")
check(r.status_code == 429 and int(r.headers["Retry-After"]) > 0, f"zwölfte Anfrage: 429 auch mit gültigem Code {r.status_code}")
k = aussen("198.51.100.7")
check(k.get("/client/v1/standort/daten", headers={"Authorization": f"Bearer {tok}"}).status_code == 429, "Abruf von gesperrter Adresse: 429")
uhr[0] = T0 + 10 + 301
check(koppeln("noch-falsch-0000000000", schluessel(30), ip="198.51.100.7").status_code == 403, "nach 301 s: wieder 403")
check(koppeln(code_ok, schluessel(30), ip="198.51.100.7").status_code == 200, "nach 301 s: gültiger Code 200")
standort_proxy.entkoppeln(conn, 1)
# falsche Token beim Abruf zählen auch
for i in range(11):
    k2 = aussen("198.51.100.9")
    k2.get("/client/v1/standort/daten", headers={"Authorization": f"Bearer falsch{i}"})
check(k2.get("/client/v1/standort/daten", headers={"Authorization": f"Bearer {tok}"}).status_code == 429, "elf falsche Token: Abruf 429")

# --- Entkoppeln eines gekoppelten Proxys, dann erneut koppeln ---
offen = kopplung(s2).get_json()["code"]
check(c.delete(f"/api/anlage/standort/{s2}/proxy").status_code == 200, "entkoppeln")
check(c.get("/client/v1/standort/daten", headers={"Authorization": f"Bearer {tok}"}).status_code == 401, "nach Entkoppeln: alter Token 401")
check(f"PublicKey = {schluessel(21)}" not in pc.read_text(), "nach Entkoppeln: Schlüssel nicht mehr in peers.conf")
check(koppeln(offen, schluessel(23)).status_code == 403, "nach Entkoppeln: offener Code ungültig")
neu = kopplung(s2).get_json()["code"]
r = koppeln(neu, schluessel(23))
check(r.status_code == 200 and f"PublicKey = {schluessel(23)}" in pc.read_text(), "erneut koppeln gelingt")
standort_proxy.entkoppeln(conn, s2)

# ================================================================ Zentrale verbindet (Adresse des Proxys)
import hashlib

# --- Ableitung des vorläufigen Schlüssels: Testvektor, einmal mit openssl berechnet (X25519 aus den 32 Rohbytes,
# PKCS#8-DER-Kopf 302e020100300506032b656e04220420) und mit cryptography, beide gleich ---
TCODE = "AbCdEfGhIjKlMnOpQrStUv"
check(standort_proxy.vorlaeufig_priv(TCODE) == hashlib.sha256(b"telrise-standort-vorlaeufig\0" + TCODE.encode()).digest()
      and len(standort_proxy.vorlaeufig_priv(TCODE)) == 32, "vorläufiger privater Schlüssel = sha256 mit Präfix")
check(standort_proxy.vorlaeufig_pub(TCODE) == "qF8Lgynbql4bnHg6hux2gS4Ux9bP0kEyoC7a/hie0ho=", "vorläufiger öffentlicher Schlüssel: Testvektor")
check(standort_proxy._schluessel_ok(standort_proxy.vorlaeufig_pub("x" * 22)), "vorläufiger Schlüssel im Format von wg pubkey")

# --- Adresse prüfen ---
for roh, soll in (("proxy.example.com", "proxy.example.com"), ("Proxy.Example.DE", "proxy.example.de"),
                  ("192.168.30.10", "192.168.30.10"), ("192.168.30.10:51821", "192.168.30.10:51821"),
                  (" 192.168.30.10 ", "192.168.30.10"), ("proxy:05182", "proxy:5182"), ("lager-1.firma.test:1", "lager-1.firma.test:1"),
                  ("", None), (None, None), ("   ", None)):
    check(standort_proxy.adresse_pruefen(roh) == soll, f"Adresse {roh!r} → {soll!r}")
for schlecht in ("proxy example.de", "https://proxy.de", "http://1.2.3.4", "[::1]", "::1", "2001:db8::1", "[2001:db8::1]:51820",
                 "fe80::1", "proxy:0", "proxy:70000", "proxy:", ":51820", "proxy:12:13", "proxy\n", "proxy\nEndpoint = 1.2.3.4",
                 "proxy\r", "pro\txy", "-proxy.de", "proxy-.de", "a..b", ".proxy", "proxy.de.", "999.1.1.1", "1.2.3", "10",
                 "01.2.3.4", "proxy/x", "proxy;x", "proxy#x", "a" * 64 + ".de", ("a" * 60 + ".") * 5 + "de", "prox_y.de", 5, ["x"]):
    try:
        standort_proxy.adresse_pruefen(schlecht)
        check(False, f"Adresse {schlecht!r} abgelehnt")
    except ValueError as e:
        check(str(e).startswith("Adresse des Proxys"), f"Adresse {str(schlecht)[:30]!r} abgelehnt ({e})")

# --- Adresse über die Standort-API ---
s4 = put("standort", "neu", name="Werk", vorwahl="06182", proxy_adresse="proxy.werk.test:51821")["id"]
check(conn.execute("SELECT proxy_adresse FROM standort WHERE id = ?", (s4,)).fetchone()[0] == "proxy.werk.test:51821", "Adresse beim Anlegen")
r = c.put(f"/api/anlage/standort/{s4}", json={"name": "Werk", "vorwahl": "06182", "proxy_adresse": "https://x"})
check(r.status_code == 400 and r.get_json()["error"].startswith("Adresse des Proxys")
      and conn.execute("SELECT proxy_adresse FROM standort WHERE id = ?", (s4,)).fetchone()[0] == "proxy.werk.test:51821",
      "ungültige Adresse: 400, alte bleibt")
put("standort", str(s4), name="Werk", vorwahl="06182")
check(conn.execute("SELECT proxy_adresse FROM standort WHERE id = ?", (s4,)).fetchone()[0] == "proxy.werk.test:51821",
      "ohne Feld proxy_adresse bleibt die Adresse")
put("standort", str(s4), name="Werk", vorwahl="06182", proxy_adresse="")
check(conn.execute("SELECT proxy_adresse FROM standort WHERE id = ?", (s4,)).fetchone()[0] is None, "leere Adresse löscht")
put("standort", str(s4), name="Werk", vorwahl="06182", proxy_adresse="Proxy.Werk.Test")
ort = next(x for x in c.get("/api/anlage").get_json()["standorte"] if x["id"] == s4)
check(ort["proxy_adresse"] == "proxy.werk.test", "Standortliste zeigt die Adresse (normalisiert)")

# --- Code mit Adresse reserviert die Tunneladresse und trägt einen vorläufigen Peer ein ---
T1 = T0 + 5000
vorher = standort_proxy.peers_conf(conn, "10.99.0", T1)
code_s1, _ = standort_proxy.kopplung_erzeugen(conn, 1, T1)               # Standort 1 ohne Adresse: wie T2
check(conn.execute("SELECT wg_ip FROM standort WHERE id = 1").fetchone()[0] is None
      and standort_proxy.peers_conf(conn, "10.99.0", T1) == vorher, "Code ohne Adresse: keine Reservierung, keine Peers")
standort_proxy.kopplung_verwerfen(conn, 1)
code_w, bis_w = standort_proxy.kopplung_erzeugen(conn, s4, T1)
z = conn.execute("SELECT proxy, wg_ip, wg_pub FROM standort WHERE id = ?", (s4,)).fetchone()
belegt = {r[0] for r in conn.execute("SELECT wg_ip FROM standort WHERE proxy = 1 AND id != ?", (s4,))}
check(z["proxy"] == 0 and z["wg_ip"] and z["wg_ip"].startswith("10.99.0.") and z["wg_ip"] not in belegt and z["wg_pub"] is None,
      f"Code mit Adresse reserviert {z['wg_ip']} (proxy bleibt 0)")
wip = z["wg_ip"]
alles = " ".join(str(v) for r in conn.execute("SELECT * FROM standort") for v in tuple(r))
check(code_w not in alles, "Code auch mit Adresse nirgends im Klartext")
p = standort_proxy.peers_conf(conn, "10.99.0", T1 + 1)
vpub = standort_proxy.vorlaeufig_pub(code_w)
check(f"[Peer]\n# Standort {s4} (vorläufig)\nPublicKey = {vpub}\nAllowedIPs = {wip}/32\nEndpoint = proxy.werk.test:51820\n"
      "PersistentKeepalive = 25\n" in p, f"vorläufiger Peer mit Endpoint (Standardport) und Keepalive: {p!r}")
check(p.startswith(vorher) or vorher == "", "übrige Peers unverändert")
check(vpub not in standort_proxy.peers_conf(conn, "10.99.0", bis_w), "Code abgelaufen: vorläufiger Peer weg")
check(vpub not in standort_proxy.peers_conf(conn, "10.99.0", bis_w + 60), "Code abgelaufen (+60 s): vorläufiger Peer weg")
code_w2, _ = standort_proxy.kopplung_erzeugen(conn, s4, T1 + 10)
check(conn.execute("SELECT wg_ip FROM standort WHERE id = ?", (s4,)).fetchone()[0] == wip, "neuer Code: dieselbe reservierte Adresse")
p = standort_proxy.peers_conf(conn, "10.99.0", T1 + 11)
check(vpub not in p and standort_proxy.vorlaeufig_pub(code_w2) in p, "neuer Code ersetzt den vorläufigen Peer des alten")
# Reservierung zählt als belegt: ein anderer Standort bekommt eine andere Adresse
s5 = put("standort", "neu", name="Halle", vorwahl="06183", proxy_adresse="10.20.30.40:51830")["id"]
standort_proxy.kopplung_erzeugen(conn, s5, T1 + 12)
wip5 = conn.execute("SELECT wg_ip FROM standort WHERE id = ?", (s5,)).fetchone()[0]
check(wip5 and wip5 != wip, f"zweite Reservierung: andere Adresse ({wip5})")
check(f"AllowedIPs = {wip5}/32\nEndpoint = 10.20.30.40:51830\nPersistentKeepalive = 25\n" in standort_proxy.peers_conf(conn, "10.99.0", T1 + 13),
      "eigener Port im Endpoint")
standort_proxy.kopplung_verwerfen(conn, s5)
check(f"AllowedIPs = {wip5}/32" not in standort_proxy.peers_conf(conn, "10.99.0", T1 + 13), "verworfener Code: vorläufiger Peer weg")

# --- koppeln mit Adresse: Antwort, echter Peer mit Endpoint und Keepalive ---
os.environ["WG_NETZ"] = ""
k = standort_proxy.koppeln(conn, code_w2, schluessel(51), T1 + 20)
check(k["wg_ip"] == wip and k["standort"] == s4 and k["zentrale_url"] == f"http://10.99.0.1:{standort_proxy.TUNNEL_WEB_PORT}"
      and k["endpunkt"] == "" and k["zentrale_pub"] == schluessel(42) and len(k["token"]) == 64, f"koppeln mit Adresse: {dict(k, token='…')}")
p = standort_proxy.peers_conf(conn, "10.99.0", T1 + 21)
check(f"[Peer]\n# Standort {s4}\nPublicKey = {schluessel(51)}\nAllowedIPs = {wip}/32\nEndpoint = proxy.werk.test:51820\n"
      "PersistentKeepalive = 25\n" in p and standort_proxy.vorlaeufig_pub(code_w2) not in p, "nach koppeln: echter Peer, vorläufiger weg")
check(standort_proxy.kamailio_standorte(conn).count(f"{s4} {wip}\n") == 1, "Datei standorte nennt den gekoppelten Standort")
try:
    standort_proxy.koppeln(conn, code_w2, schluessel(52), T1 + 22)
    check(False, "benutzter Code mit Adresse")
except standort_proxy.KopplungUngueltig:
    check(True, "benutzter Code mit Adresse: ungültig")
# Ohne Adresse: Peer genau wie in T2 (ohne Endpoint und Keepalive)
code_t2, _ = standort_proxy.kopplung_erzeugen(conn, 1, T1 + 30)
k1 = standort_proxy.koppeln(conn, code_t2, schluessel(53), T1 + 31)
check(k1["endpunkt"] == "anlage.test:51820" and k1["zentrale_url"] == "https://anlage.test", "koppeln ohne Adresse: Antwort wie T2")
check(f"[Peer]\n# Standort 1\nPublicKey = {schluessel(53)}\nAllowedIPs = {k1['wg_ip']}/32\n\n" in standort_proxy.peers_conf(conn, "10.99.0", T1 + 32),
      "Peer ohne Adresse wie T2")
standort_proxy.entkoppeln(conn, 1)

# --- Adresse ändern nach der Kopplung: Peer bekommt den neuen Endpoint, ohne neues Koppeln (Datei peers.conf) ---
uhr[0] = T1 + 40
put("standort", str(s4), name="Werk", vorwahl="06182", proxy_adresse="192.168.30.77:51999")
check(f"PublicKey = {schluessel(51)}\nAllowedIPs = {wip}/32\nEndpoint = 192.168.30.77:51999\nPersistentKeepalive = 25\n" in pc.read_text(),
      "Adresse geändert: peers.conf mit neuem Endpoint")
put("standort", str(s4), name="Werk", vorwahl="06182", proxy_adresse="")
check(f"PublicKey = {schluessel(51)}\nAllowedIPs = {wip}/32\n\n" in pc.read_text() + "\n" and "192.168.30.77" not in pc.read_text(),
      "Adresse gelöscht: Peer ohne Endpoint (Proxy verbindet)")
put("standort", str(s4), name="Werk", vorwahl="06182", proxy_adresse="proxy.werk.test")

# --- Zweite Kopplung desselben Standorts mit Adresse (Proxy neu aufgesetzt): gleiche Adresse, alter Schlüssel raus ---
code_neu, bis_neu = standort_proxy.kopplung_erzeugen(conn, s4, T1 + 50)
p = standort_proxy.peers_conf(conn, "10.99.0", T1 + 51)
check(standort_proxy.vorlaeufig_pub(code_neu) in p and schluessel(51) not in p and p.count(f"AllowedIPs = {wip}/32") == 1,
      "offener Code bei gekoppeltem Standort: vorläufiger Peer statt des alten (eine Adresse, ein Peer)")
check(schluessel(51) in standort_proxy.peers_conf(conn, "10.99.0", bis_neu), "Code abgelaufen: alter Peer wieder da")
k = standort_proxy.koppeln(conn, code_neu, schluessel(54), T1 + 52)
p = standort_proxy.peers_conf(conn, "10.99.0", T1 + 53)
check(k["wg_ip"] == wip and schluessel(54) in p and schluessel(51) not in p and standort_proxy.vorlaeufig_pub(code_neu) not in p,
      "zweite Kopplung: gleiche Tunneladresse, neuer Schlüssel, alter raus")

# --- Oberfläche: Code erzeugen mit Adresse, Befehl, peers.conf, Verwerfen, Benutzen durch den Tunnel, Ablauf ---
check(standort_proxy.befehl("C0DE", "", "abc123", zentrale_verbindet=f"{schluessel(42)}@10.99.0.5") ==
      "curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/abc123/installation/install.sh | "
      f"sudo bash -s -- --standort C0DE --zentrale-verbindet {schluessel(42)}@10.99.0.5", "befehl mit Adresse")
pt = standort_proxy.portainer("C0DE", "abc123", f"{schluessel(42)}@10.99.0.5")
check(pt["stack"].endswith("/telrise/abc123/installation/docker-compose.rand.portainer.yml")
      and f"KOPPEL_CODE=C0DE\nZENTRALE={schluessel(42)}@10.99.0.5\n" in pt["variablen"]
      and pt["variablen"].startswith("IMAGE_TAG=abc123\n"), "portainer: Stack-Datei der Version und Variablen")
check(standort_proxy.befehl("C0DE", "https://anlage.test", "abc123", zentrale_verbindet="") ==
      standort_proxy.befehl("C0DE", "https://anlage.test", "abc123"), "befehl ohne Adresse unverändert")
standort_proxy.entkoppeln(conn, s4)
uhr[0] = T1 + 100
r = kopplung(s4)
j = r.get_json()
wip = conn.execute("SELECT wg_ip FROM standort WHERE id = ?", (s4,)).fetchone()[0]
check(r.status_code == 200 and j["befehl"].endswith(f"--standort {j['code']} --zentrale-verbindet {schluessel(42)}@{wip}")
      and "--zentrale " not in j["befehl"], f"Oberfläche: Befehl mit --zentrale-verbindet ({j.get('befehl')})")
vpub = standort_proxy.vorlaeufig_pub(j["code"])
check(f"PublicKey = {vpub}\nAllowedIPs = {wip}/32\nEndpoint = proxy.werk.test:51820\n" in pc.read_text(), "Code erzeugt: peers.conf sofort mit vorläufigem Peer")
check(c.delete(f"/api/anlage/standort/{s4}/kopplung").status_code == 200 and vpub not in pc.read_text(), "Verwerfen: vorläufiger Peer sofort weg")
j = kopplung(s4).get_json()
vpub = standort_proxy.vorlaeufig_pub(j["code"])
uhr[0] = j["gueltig_bis"] + 1
an.standort_proxy_schreiben()                       # das macht der 60-s-Abgleich
check(vpub not in pc.read_text(), "Abgleich nach Ablauf: vorläufiger Peer weg")
uhr[0] = T1 + 200
j = kopplung(s4).get_json()
r = koppeln(j["code"], schluessel(55), ip=wip, https=False)       # durch den Tunnel: HTTP an die Tunneladresse
jj = r.get_json()
check(r.status_code == 200 and jj["zentrale_url"] == f"http://10.99.0.1:{standort_proxy.TUNNEL_WEB_PORT}" and jj["endpunkt"] == ""
      and jj["wg_ip"] == wip, f"Kopplung durch den Tunnel: {r.status_code}")
check(f"PublicKey = {schluessel(55)}\nAllowedIPs = {wip}/32\nEndpoint = proxy.werk.test:51820\nPersistentKeepalive = 25\n" in pc.read_text()
      and standort_proxy.vorlaeufig_pub(j["code"]) not in pc.read_text(), "benutzt: echter Peer in peers.conf, vorläufiger weg")
check(koppeln(j["code"], schluessel(56), ip=wip, https=False).status_code == 403, "alter Code öffnet nichts mehr")
# Tunnel der Zentrale noch nicht da (zentrale.pub fehlt): kein Code, kein Peer
standort_proxy.entkoppeln(conn, s4)
ZPUB.unlink()
r = kopplung(s4)
check(r.status_code == 503 and "Tunnel der Zentrale" in r.get_json()["error"]
      and conn.execute("SELECT kopplung_hash FROM standort WHERE id = ?", (s4,)).fetchone()[0] is None, "ohne zentrale.pub: 503, kein Code")
ZPUB.write_text(schluessel(42) + "\n")
# Reservierung aus einem früheren WG_NETZ (nicht gekoppelt) gilt nicht: neue Adresse im aktuellen Netz
conn.execute("UPDATE standort SET wg_ip = '10.98.0.5' WHERE id = ?", (s5,))
standort_proxy.kopplung_erzeugen(conn, s5, T1 + 300)
check(conn.execute("SELECT wg_ip FROM standort WHERE id = ?", (s5,)).fetchone()[0].startswith("10.99.0."), "alte Reservierung aus anderem Netz ersetzt")
standort_proxy.entkoppeln(conn, s4)
standort_proxy.entkoppeln(conn, s5)
check(conn.execute("SELECT wg_ip, kopplung_pub FROM standort WHERE id = ?", (s5,)).fetchone()[:] == (None, None), "entkoppeln löscht die Reservierung")

# ================================================================ Rand-Proxy (R1): Standortart rand, Abruf mit Rand-Block
import hashlib, json as _json
att.werte["STANDORTE"], att.aufrufe = "1", []
uhr[0] = T1 + 1000
t3 = standort_proxy.einrichten(conn, s3, schluessel(60))["token"]
def abruf(tok):
    return c.get("/client/v1/standort/daten", headers={"Authorization": f"Bearer {tok}"})
def ohne_nb(x):          # „notbetrieb“ nennt alle Anschlüsse und Rufnummern der Anlage, ändert sich also mit ihnen
    return {k: v for k, v in x.items() if k != "notbetrieb"}
vorher_s3, vorher_s2 = ohne_nb(abruf(t3).get_json()), ohne_nb(heute(s2))
check(standort_proxy.rand_id(conn) is None, "ohne Rand: rand_id None")
check(all(s["art"] == "standort" for s in c.get("/api/anlage").get_json()["standorte"]), "Standorte: art = standort")

# test_rand_braucht_adresse
r = c.put("/api/anlage/standort/neu", json={"name": "Rand", "art": "rand"})
check(r.status_code == 400 and "braucht eine Adresse" in r.get_json()["error"], f"Rand ohne Adresse: 400 {r.get_json()}")
r = c.put("/api/anlage/standort/neu", json={"name": "Rand", "art": "insel", "proxy_adresse": "rand.example.test"})
check(r.status_code == 400 and "Art" in r.get_json()["error"], "unbekannte Art: 400")
rid = put("standort", "neu", name="Rand", art="rand", proxy_adresse="rand.example.test")["id"]
check(standort_proxy.rand_id(conn) == rid, "rand_id findet den Rand")
ort = next(x for x in c.get("/api/anlage").get_json()["standorte"] if x["id"] == rid)
check(ort["art"] == "rand" and ort["proxy_adresse"] == "rand.example.test", "Standortliste: art rand")
# test_rand_hoechstens_zwei
r = c.put("/api/anlage/standort/neu", json={"name": "Rand 2", "art": "rand", "proxy_adresse": "rand2.example.test"})
check(r.status_code == 200, f"zweiter Rand erlaubt {r.get_json()}")
rid2 = r.get_json()["id"]
check(standort_proxy.rand_id(conn) == rid, "erster Rand bleibt der erste")
r = c.put("/api/anlage/standort/neu", json={"name": "Rand 3", "art": "rand", "proxy_adresse": "rand3.example.test"})
check(r.status_code == 400 and r.get_json()["error"] == "Es gibt schon zwei Proxys.", f"dritter Rand: 400 {r.get_json()}")
r = c.delete(f"/api/anlage/standort/{rid2}")
check(r.status_code == 200, f"zweiten Rand löschen {r.get_json()}")
r = c.put(f"/api/anlage/standort/{s3}", json={"name": "Laden", "art": "rand", "proxy_adresse": "x.example.test"})
check(r.status_code == 400 and "Art" in r.get_json()["error"], "Art eines Standorts lässt sich nicht ändern")
r = c.put(f"/api/anlage/standort/{rid}", json={"name": "Rand", "proxy_adresse": ""})
check(r.status_code == 400 and "braucht eine Adresse" in r.get_json()["error"], "Adresse des Rands lässt sich nicht leeren")
put("standort", str(rid), name="Rand am Netz")
check(next(x for x in c.get("/api/anlage").get_json()["standorte"] if x["id"] == rid)["art"] == "rand", "Speichern ohne art behält rand")
r = c.put("/api/anlage/anschluss/41", json={"neu": True, "name": "Rand", "standort": rid})
check(r.status_code == 400 and "Am Proxy" in r.get_json()["error"], "keine Anschlüsse am Rand")

# test_rand_ohne_standorte_bestaetigen: Kopplung wie „Zentrale verbindet“, STANDORTE aus → Rückfrage, dann Agent-Auftrag
att.werte["STANDORTE"], att.aufrufe = "", []
r = kopplung(rid)
check(r.status_code == 409 and r.get_json()["bestaetigen"] == standort_proxy.STANDORTE_EIN
      and not any(m == "PUT" for m, *_ in att.aufrufe), f"Rand, STANDORTE aus: Rückfrage {r.get_json()}")
r = kopplung(rid, bestaetigt=True)
j = r.get_json()
check(r.status_code == 200 and ("PUT", "/umgebung", {"STANDORTE": "1"}) in att.aufrufe and j["auftrag"] == "a1",
      f"Rand bestätigt: Agent bekommt STANDORTE=1 {att.aufrufe}")
rip = conn.execute("SELECT wg_ip FROM standort WHERE id = ?", (rid,)).fetchone()[0]
check(f"--rand {j['code']} --zentrale-verbindet {schluessel(42)}@{rip}" in j["befehl"] and "--standort" not in j["befehl"],
      f"Befehl für den Rand: {j['befehl']}")
att.werte["STANDORTE"] = "1"
k = koppeln(j["code"], schluessel(61), ip=rip, https=False)
check(k.status_code == 200 and k.get_json()["standort"] == rid, f"Rand gekoppelt durch den Tunnel {k.status_code}")
trand = k.get_json()["token"]
check(standort_proxy.kamailio_standorte(conn).endswith(f"R {rid}\n") and f"{rid} {rip}\n" in standort_proxy.kamailio_standorte(conn),
      f"Datei standorte: Zeile R <id> {standort_proxy.kamailio_standorte(conn)!r}")

# Leitungen am Rand, Eigenschaften
PW2 = "Rand;Geheim-0815"
lr = put("leitung", "neu", name="Easybell", art="provider", standort=rid, host="sip.easybell.test", benutzer="eb1",
         kennwort=PW2, mehrfach=1)["id"]
lt = put("leitung", "neu", name="Sipgate", art="provider", standort=rid, host="sip.sipgate.test", benutzer="sg1",
         kennwort=PW2 + "x", ersatz=1, reserve=1)["id"]
lz = {x["id"]: x for x in c.get("/api/anlage").get_json()["leitungen"]}
check((lz[lr]["mehrfach"], lz[lr]["ersatz"], lz[lr]["reserve"]) == (1, 0, 0)
      and (lz[lt]["mehrfach"], lz[lt]["ersatz"], lz[lt]["reserve"]) == (0, 1, 1), "Leitungseigenschaften gespeichert")
r = c.put(f"/api/anlage/leitung/{lr}", json={"ersatz": 1})
check(r.status_code == 400 and "Mehrfachanmeldung" in r.get_json()["error"], f"Ersatz Zentrale mit Mehrfachanmeldung: 400 {r.get_json()}")
for feld in ("mehrfach", "ersatz", "reserve"):
    r = c.put(f"/api/anlage/leitung/{lt}", json={feld: "ja"})
    check(r.status_code == 400, f"{feld}: nur ja oder nein")
check(f"L{lr} {rid}\nL{lt} {rid}\n" in standort_proxy.kamailio_standorte(conn), "standorte: Leitungen am Rand")
put("anschluss", "35", neu=True, name="Rand-Test", standort=1)
put("rufnummer", "+4930275555", neu=True, leitung=lr, ziel="21")
put("rufnummer", "+4930276666", neu=True, leitung=lr, ziel="35")
# test_notbetrieb_an_nur_anschluss
put("gruppe", "60", neu=True, name="Alle", mitglieder=["21", "22"])
r = c.put("/api/anlage/rufnummer/+4930277777", json={"neu": True, "leitung": lr, "ziel": "60", "notbetrieb_an": "60"})
check(r.status_code == 400 and "Anschluss" in r.get_json()["error"], f"Im Notbetrieb an: Gruppe 400 {r.get_json()}")
r = c.put("/api/anlage/rufnummer/+4930277777", json={"neu": True, "leitung": lr, "ziel": "60", "notbetrieb_an": "99"})
check(r.status_code == 400, "Im Notbetrieb an: unbekannte Nummer 400")
put("rufnummer", "+4930277777", neu=True, leitung=lr, ziel="60", notbetrieb_an="35")
put("rufnummer", "+4930276666", leitung=lr, ziel="35")
check(next(x for x in c.get("/api/anlage").get_json()["rufnummern"] if x["e164"] == "+4930277777")["notbetrieb_an"] == "35",
      "notbetrieb_an gespeichert")
put("rufnummer", "+4930277777", leitung=lr, ziel="60")
check(next(x for x in c.get("/api/anlage").get_json()["rufnummern"] if x["e164"] == "+4930277777")["notbetrieb_an"] == "35",
      "ohne Feld bleibt notbetrieb_an")
put("anschluss", "35", name="Rand-Test", standort=1, abgehend="+4930276666")

# Geräte, Push, Zertifikat
G = "/api/phoneapp/mobiles"
check(c.post(G, json={"name": "LABr1", "dn": "21"}).get_json()["ok"] and c.post(G, json={"name": "LABr2", "dn": "35"}).get_json()["ok"]
      and c.post(G, json={"name": "LABtisch", "dn": "21", "art": "telefon"}).get_json()["ok"], "Geräte angelegt")
mob = an.db.get("telrise-phoneapp-mobile", {})
mob["LABr1"].update(instanz="11111111-2222-3333-4444-555555555555", push_key=schluessel(70))
mob["LABtisch"].update(instanz="99999999-2222-3333-4444-555555555555", push_key=schluessel(71))
an.db.put("telrise-phoneapp-mobile", mob)
pws = [v["password"] for v in mob.values()]

def rand_heute():
    return standort_proxy.daten(rid, an.daten(klartext=True), db=an.db, datadir=dat, tunnel=True)

# Befund 9: Rand und „Zentrale verbindet“ rufen nur durch den Tunnel ab, und nur von der eigenen Tunneladresse
RAND_WG = conn.execute("SELECT wg_ip FROM standort WHERE id = ?", (rid,)).fetchone()[0]
def tunnel_abruf(tok, quelle, **kw):
    return c.get("/client/v1/standort/daten", base_url=f"http://10.99.0.1:{standort_proxy.TUNNEL_WEB_PORT}",
                 environ_base={"REMOTE_ADDR": quelle}, headers={"Authorization": f"Bearer {tok}", **kw})
with contextlib.redirect_stdout(protokoll):
    a = abruf(trand)
    check(a.status_code == 403 and a.get_json()["error"] == standort_proxy.NUR_TUNNEL and "ha1" not in a.get_data(as_text=True),
          f"Rand: Abruf ohne Tunnel 403 {a.status_code}")
    a = aussen("203.0.113.9").get("/client/v1/standort/daten", headers={"Authorization": f"Bearer {trand}"})
    check(a.status_code == 403 and a.get_json()["error"] == standort_proxy.NUR_TUNNEL, f"Rand: von außen über HTTPS 403 {a.status_code}")
    a = tunnel_abruf(trand, "10.99.0.250")
    check(a.status_code == 403, f"Rand: Tunnelport, aber fremde Tunneladresse 403 {a.status_code}")
    a = tunnel_abruf(trand, "127.0.0.1")
    check(a.status_code == 403, f"Rand: Tunnelport vom Host (veröffentlichter Port) 403 {a.status_code}")
    # über Traefik am Rand durchgereicht (X-Forwarded-For): gilt als Anfrage von draußen, nicht als Abruf des Rands
    a = tunnel_abruf(trand, RAND_WG, **{"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"})
    check(a.status_code == 403, f"Rand: über den Rand durchgereicht 403 {a.status_code}")
    check("rand" not in standort_proxy.daten(rid, an.daten(klartext=True), db=an.db, datadir=dat), "daten ohne tunnel: kein Rand-Block")
    a = tunnel_abruf(t3, "10.99.0.250")
    check(a.status_code == 200 and "rand" not in a.get_json(), f"T2-Standort: Abruf unverändert, auch am Tunnelport {a.status_code}")
    a = aussen("203.0.113.10").get("/client/v1/standort/daten", headers={"Authorization": f"Bearer {t3}"})
    check(a.status_code == 200 and "rand" not in a.get_json(), f"T2-Standort: von außen über HTTPS weiter 200 {a.status_code}")
    a = tunnel_abruf(trand, RAND_WG)
check(a.status_code == 200 and "rand" in a.get_json(), f"Abruf des Rands mit Rand-Block {a.status_code}")
rb = a.get_json()["rand"]
roh = a.get_data(as_text=True)
# test_rand_daten_ohne_klartext
check(not any(p in roh for p in pws) and not any(p in _json.dumps(rand_heute()) for p in pws), "kein Gerätekennwort im Abruf")
check(sorted(rb["ha1"], key=lambda x: x["geraet"]) == [
          {"geraet": "LABr1", "nummer": "21", "ha1": hashlib.md5(f"LABr1:anlage.test:{mob['LABr1']['password']}".encode()).hexdigest()},
          {"geraet": "LABr2", "nummer": "35", "ha1": hashlib.md5(f"LABr2:anlage.test:{mob['LABr2']['password']}".encode()).hexdigest()}],
      f"HA1 nur der Apps, Realm SIP_DOMAIN {rb['ha1']}")
# test_rand_daten_leitungen_nur_am_rand
check(sorted(l["id"] for l in rb["leitungen"]) == sorted([lr, lt]), f"nur Leitungen am Rand {[l['id'] for l in rb['leitungen']]}")
le = next(l for l in rb["leitungen"] if l["id"] == lr)
check({k: le[k] for k in ("server", "port", "transport", "benutzer", "kennwort", "format", "gerufen", "mehrfach", "ersatz")}
      == {"server": "sip.easybell.test", "port": 5060, "transport": "udp", "benutzer": "eb1", "kennwort": PW2, "format": "e164",
          "gerufen": "to", "mehrfach": 1, "ersatz": 0} and sorted(le["nummern"]) == ["+4930275555", "+4930276666", "+4930277777"],
      f"Leitung mit Zugang {le}")
check(len(le["kuerzel"]) == 16 and le["kuerzel"] != next(l for l in rb["leitungen"] if l["id"] == lt)["kuerzel"]
      and le["kuerzel"] == rand_heute()["rand"]["leitungen"][0]["kuerzel"], "Kürzel je Leitung, gleichbleibend")
check(PW2 not in protokoll.getvalue(), "Kennwort der Leitung nicht im Protokoll")
an_ = {x["nummer"]: x for x in rb["anschluesse"]}
check(an_["21"]["apps"] == ["LABr1"] and an_["35"]["apps"] == ["LABr2"] and an_["35"]["abgehend"] == "+4930276666"
      and an_["35"]["ausland"] == 0 and all("LABtisch" not in x["apps"] for x in rb["anschluesse"]), f"Anschlüsse {rb['anschluesse']}")
ru = {x["nummer"]: x for x in rb["rufnummern"]}
check(set(ru) == {"+4930275555", "+4930276666", "+4930277777"}
      and ru["+4930277777"] == {"nummer": "+4930277777", "anschluss": None, "notbetrieb_an": "35"}
      and ru["+4930275555"] == {"nummer": "+4930275555", "anschluss": "21", "notbetrieb_an": None}, f"Rufnummern nur am Rand {ru}")
# Zwei gekoppelte Rands: Der zweite meldet nur Leitungen mit Mehrfachanmeldung an, die übrigen hält der erste
import rand_paar
_v = rand_paar.verteilung
rand_paar.verteilung = lambda _s: {"primaer": rid, "ids": [rid, 98], "paar": True, "aktiv": rid, "halter": {rid}, "krank": set()}
zwei = {l["id"]: l for l in standort_proxy.rand_block({"id": 98}, an.daten(klartext=True), an.db, dat)["leitungen"]}
rand_paar.verteilung = _v
check(zwei[lr]["ersatz_aktiv"] is False and "paar" not in zwei[lr], f"Mehrfachanmeldung: auch der zweite Proxy meldet an {zwei[lr]['ersatz_aktiv']}")
check(zwei[lt]["ersatz_aktiv"] is True and zwei[lt]["paar"] is True, "ohne Mehrfachanmeldung ruht sie am zweiten Proxy")
# Notbetrieb am Rand: Notrufleitung nur, wenn sie am Rand liegt; Frist für „Ersatz Zentrale“; Vorwahl je Anschluss
nb = rb["notbetrieb"]
check(set(nb) == {"notruf_leitung", "ersatz_nach", "notrufe"} and nb["ersatz_nach"] == 300 and nb["notrufe"][:2] == ["110", "112"]
      and (nb["notruf_leitung"] is None or nb["notruf_leitung"] in (lr, lt)), f"notbetrieb im Abruf {nb}")
check(all("vorwahl" in x for x in rb["anschluesse"]), "Vorwahl je Anschluss")
_alt = os.environ.get("RAND_ERSATZ_NACH")
for wert, soll in (("20", 20), ("1", 5), ("x", 300), ("999999", 86400)):
    os.environ["RAND_ERSATZ_NACH"] = wert
    check(rand_heute()["rand"]["notbetrieb"]["ersatz_nach"] == soll, f"RAND_ERSATZ_NACH={wert} -> {soll}")
if _alt is None:
    os.environ.pop("RAND_ERSATZ_NACH")
else:
    os.environ["RAND_ERSATZ_NACH"] = _alt
check(rb["geraete_schluessel"] == {"11111111-2222-3333-4444-555555555555": schluessel(70)}, "Push-Schlüssel nur der Apps")
check(rb["push"] is None and rb["tls"] is None and rb["sip_gw_name"] == "anlage.test" and rb["sip_domain"] == "anlage.test"
      and rb["domains"]["modus"] == "alle", f"ohne Push und Zertifikat {rb['push']} {rb['tls']}")
_oeff = os.environ.get("SIP_PUBLIC_DOMAIN")
os.environ["SIP_PUBLIC_DOMAIN"] = "Example.Test"
an.db.put("telrise-phoneapp", dict(an.db.get("telrise-phoneapp", {}) or {}, sip_domains=["zweite.test", "example.test"]))
check(rand_heute()["rand"]["eigene_domains"] == ["example.test", "zweite.test"], "eigene Domains: öffentliche zuerst, ohne doppelte")
os.environ.pop("SIP_PUBLIC_DOMAIN")
check(rand_heute()["rand"]["eigene_domains"] == [], "ohne SIP_PUBLIC_DOMAIN keine eigenen Domains")
if _oeff is not None:
    os.environ["SIP_PUBLIC_DOMAIN"] = _oeff
os.environ["PUSH_ZENTRALE_URL"] = "https://push.example.test"
an.db.put("push-zentrale", {"schluessel": "cpz1.0123abcd." + "A" * 43})
check(rand_heute()["rand"]["push"] == {"zentrale_url": "https://push.example.test", "schluessel": "cpz1.0123abcd." + "A" * 43},
      "Push über die Zentrale")
(dat / "apns").mkdir(parents=True, exist_ok=True)
(dat / "apns" / "AuthKey.p8").write_text("-----BEGIN PRIVATE KEY-----\nAPNS\n-----END PRIVATE KEY-----\n")
(dat / "apns" / "apns.json").write_text('{"key_id": "KEY123", "team_id": "TEAM45", "env": "prod"}')
check(rand_heute()["rand"]["push"] == {"apns_key": "-----BEGIN PRIVATE KEY-----\nAPNS\n-----END PRIVATE KEY-----\n",
                                       "key_id": "KEY123", "team_id": "TEAM45", "env": "prod"}, "eigener APNs-Schlüssel geht vor")
(dat / "tls").mkdir(parents=True, exist_ok=True)
(dat / "tls" / "cert.pem").write_text("ZERT")
(dat / "tls" / "key.pem").write_text("SCHL")
check(rand_heute()["rand"]["tls"] == {"cert": "ZERT", "key": "SCHL"}, "Zertifikat im Abruf")
os.environ.pop("PUSH_ZENTRALE_URL")

# Oberfläche: eigener Tab, die Karte „Standorte“ blendet den Rand aus
seite = c.get("/?anlage=1").get_data(as_text=True)
check('id="tab-rand"' in seite and "/static/rand.js" in seite and c.get("/static/rand.js").status_code == 200, "Tab Rand-Proxy mit rand.js")
check('s.art !== "rand"' in c.get("/static/anlage.js").get_data(as_text=True), "anlage.js: Karte Standorte ohne den Rand")
# test_ohne_rand_unveraendert: Abruf eines normalen Standorts byteweise wie vorher, ohne Rand-Block
vor_oeff_ = standort_proxy.rand_oeffentlich(an.db, rid)
# Schalter „Push-Schlüssel an den Proxy geben“ (ab Werk an)
check(standort_proxy.rand_push(an.db) and rand_heute()["rand"]["geraete_schluessel"], "Push-Schlüssel ab Werk an")
r = c.put(f"/api/anlage/standort/{rid}/update", json={"push": False})
aus_ = rand_heute()["rand"]
check(r.status_code == 200 and aus_["push"] is None and aus_["geraete_schluessel"] == {} and aus_["ha1"]
      and standort_proxy.rand_oeffentlich(an.db, rid) == vor_oeff_, f"Push aus: keine Push- und Geräteschlüssel im Block {r.status_code}")
c.put(f"/api/anlage/standort/{rid}/update", json={"push": True})
check(standort_proxy.rand_push(an.db) and rand_heute()["rand"]["geraete_schluessel"], "Push wieder an")
check(ohne_nb(abruf(t3).get_json()) == vorher_s3 and ohne_nb(heute(s2)) == vorher_s2 and "rand" not in heute(s3), "normaler Standort unverändert")
# hinweise: Leitung am Rand, Rand nicht gekoppelt
standort_proxy.entkoppeln(conn, rid)
check(any(h["stufe"] == "bad" and "Easybell" in h["text"] and "liegt am Proxy" in h["text"] for h in c.get("/api/anlage").get_json()["hinweise"]),
      "Hinweis: Leitung am Rand, Rand nicht gekoppelt")
check("R " not in standort_proxy.kamailio_standorte(conn), "entkoppelt: keine Zeile R")
standort_proxy.entkoppeln(conn, s3)

# --- ANLAGE=cme: keine Routen ---
os.environ["ANLAGE"] = "cme"
cme = telrise.create_app(telrise.DemoRouter())
check(all("standort" not in str(u) for u in cme.url_map.iter_rules()), "ANLAGE=cme: keine Standort-Routen")
print("alle Prüfungen ok")
