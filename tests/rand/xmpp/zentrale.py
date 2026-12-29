"""Probelauf XMPP: echtes telrise ohne Asterisk, Tunnelport 8091. Steuerung und Prüfung über den Test-Client."""
import hashlib, json, os, sys, tempfile, threading, time
from pathlib import Path
d = tempfile.mkdtemp()
TOKEN = "probelauf-token-0123456789abcdef"
GW = "sip-gw.a.example.net"
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="172.28.77.10", HOST_IP="172.28.77.10", SIP_DOMAIN="a.example.net",
                  SIP_PUBLIC_DOMAIN="a.example.net", VM_AMI_SECRET="probe", SIP_GW_NAME=GW, IMAGE_TAG="abc123")
sys.path.insert(0, "/app")
import anlage_asterisk, telrise, standort_proxy


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
app = telrise.create_app(anlage_asterisk.KeineCme())
c = app.test_client()
an, DB = app.config["ANLAGE"], app.config["XMPP"].db
k = an.db.anlage()
k.execute("INSERT INTO standort (name, art, proxy, wg_ip, token_hash) VALUES ('Rand', 'rand', 1, '172.28.77.11', ?)",
          (hashlib.sha256(TOKEN.encode()).hexdigest(),))
k.execute("INSERT INTO anschluss (nummer, name, standort) VALUES ('21', 'Anna', (SELECT MIN(id) FROM standort))")
k.commit()
DB.put("telrise-users", {"users": {"anna@a.example.net": {"name": "Anna", "numbers": ["21"]}}})
DB.put("telrise-phoneapp-mobile", {"MOB21": {"number": "21", "art": "app", "apns": {"token": "a" * 64, "env": "prod"}}})
H = {"Authorization": "Bearer " + c.post("/api/phoneapp/geheimnisse", json={}).get_json()["token"]}
fehler = 0


def check(ok, text):
    global fehler
    fehler += not ok
    print("OK     " if ok else "FEHLER ", text, flush=True)


def warte(f, s=40):
    ende = time.time() + s
    while time.time() < ende:
        if (x := f()):
            return x
        time.sleep(0.5)
    return f()


def verlauf():
    return c.get("/client/v1/chat?ext=21&seit=0&adressen=1", headers=H).get_json()["nachrichten"]


def senden(an_, text="Hallo draußen"):
    return c.post("/client/v1/chat", json={"ext": "21", "an": an_, "text": text}, headers=H)


def von_fremd(*a):
    """Auftrag an den fremden Benutzer (fremd.py beobachtet den Ordner)"""
    (Path("/austausch") / f"{time.time_ns()}.auftrag").write_text(json.dumps(a))


def fremd_log():
    p = Path("/austausch/fremd.log")
    return p.read_text() if p.exists() else ""


threading.Thread(target=telrise.tunnel_server(app, "0.0.0.0").run, daemon=True).start()
check(c.get("/api/xmpp").get_json()["an"] is False, "ab Werk aus")
check(senden("bob@b.example.net").status_code == 400, "aus: Adresse als Empfänger abgelehnt")
r = c.put("/api/xmpp", json={"an": True, "domains": ["a.example.net"]})
check(r.status_code == 200 and r.get_json()["aktiv"], f"eingeschaltet {r.get_json()}")
check(bool(warte(lambda: c.get("/api/xmpp").get_json()["verbunden"], 60)), "Prosody am Rand ruft ab")
check(bool(warte(lambda: "bereit" in fremd_log())), "fremder Server bereit")
j = senden("bob@b.example.net").get_json()
check(j["ok"], f"senden {j}")
check(bool(warte(lambda: "Hallo draußen" in fremd_log())), "kommt beim fremden Benutzer an")
check("von anna@a.example.net" in fremd_log(), "Absender ist die Adresse des Anschlusses")
check(bool(warte(lambda: [m for m in verlauf() if m.get("gelesen")])), f"zugestellt und gelesen {verlauf()[-1]}")
von_fremd("anna@a.example.net", "Antwort von draußen")
check(bool(warte(lambda: [m for m in verlauf() if m["text"] == "Antwort von draußen" and m["von"] == "bob@b.example.net"])), "Antwort kommt an")
check(bool(warte(lambda: "quittung" in fremd_log())), "fremder Benutzer bekommt die Quittung")
push = [p.read_text() for p in Path(d, "push", "outbox").glob("*.json")]
check(any('"chat"' in p for p in push), "Push für die App")
von_fremd("niemand@a.example.net", "x")
check(bool(warte(lambda: "fehler item-not-found" in fremd_log())), "unbekannter Empfänger abgelehnt")
von_fremd("anna@c.example.net", "x")
check(bool(warte(lambda: "fehler remote-server" in fremd_log() or "fehler not-allowed" in fremd_log())), "fremde Zieldomain: keine Weiterleitung")
von_fremd("anna@a.example.net", "OMEMO")
check(bool(warte(lambda: "fehler not-acceptable" in fremd_log())), "verschlüsselte Nachricht mit Hinweis abgelehnt")
n = len(verlauf())
senden("gibtsnicht@b.example.net", "y")
m = warte(lambda: [m for m in verlauf() if m.get("fehler") and m["an"].startswith("gibtsnicht@")])
check(bool(m), f"unbekannter fremder Empfänger: Fehler in der App {m}")
check(senden("otto@a.example.net").status_code == 400, "eigene Domain ist kein Ziel draußen")
c.put("/api/domains", json={"modus": "ausser", "liste": ["b.example.net"]})
check(senden("bob@b.example.net").status_code == 400, "Domain-Regel nach draußen")
von_fremd("anna@a.example.net", "gesperrt")
check(bool(warte(lambda: "fehler forbidden" in fremd_log())), "Domain-Regel von draußen")
c.put("/api/domains", json={"modus": "alle", "liste": []})
for i in range(25):
    von_fremd("anna@a.example.net", f"flut {i}")
check(bool(warte(lambda: "fehler resource-constraint" in fremd_log())), "Ratenbegrenzung")
check(len([m for m in verlauf() if m["text"].startswith("flut")]) <= 20, "höchstens 20 je Minute angenommen")
c.put("/api/xmpp", json={"an": False, "domains": ["a.example.net"]})
check(senden("bob@b.example.net").status_code == 400, "ausgeschaltet: Adresse abgelehnt")
print(f"{fehler} Fehler", flush=True)
os._exit(1 if fehler else 0)
