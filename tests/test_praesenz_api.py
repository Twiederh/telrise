"""Besetztanzeige: Schnittstellen für Apps, Benutzerseite, Administrator, Long-Poll. Start: tests/run.sh test_praesenz_api"""
import os, sys, tempfile, threading, time
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec",
                  ANLAGE="asterisk", VM_HOST_IP="192.168.10.110", SIP_GW_NAME="gw.eigen.test",
                  KALENDER_HTTP_ERLAUBT="")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import telrise
from db import open_db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


app = telrise.create_app(telrise.DemoRouter())
c = app.test_client()
DB = open_db(Path(tempfile.gettempdir() + "/telrise-demo-anlage"))
anl = app.config["ANLAGE"]
anl.numbers = lambda: [{"number": "21", "name": "Anna"}, {"number": "22", "name": "Bert"},
                       {"number": "23", "name": "Cora"}, {"number": "24", "name": "Dirk"}]
p = app.config["PRAESENZ"]
p._nr_zeit = None
tok = c.post("/api/phoneapp/geheimnisse", json={}).get_json()["token"]
H = {"Authorization": f"Bearer {tok}"}

# --- Apps ---
check(c.get("/client/v1/praesenz?ext=21").status_code == 401, "ohne Schlüssel 401")
p.quelle_status("ami", True)
j = c.get("/client/v1/praesenz?ext=21", headers=H).get_json()
check(j["ok"] and [k["nummer"] for k in j["kollegen"]] == ["22", "23", "24"], f"Liste ohne eigene Nummer {j}")
check(j["heranholen"] is True and j["unsichtbar"] is False and j["unsichtbar_fest"] is False and isinstance(j["stand"], int),
      "Kopf der Antwort")
check(all(k["zustand"] == "frei" and k["ausgeblendet"] is False and "bis" not in k for k in j["kollegen"]), "alle frei")
r = c.put("/client/v1/praesenz/auswahl", json={"ext": "21", "aus": ["23"], "reihenfolge": ["24", "22"]}, headers=H)
check(r.status_code == 200 and r.get_json()["ok"], "Auswahl gespeichert")
j = c.get("/client/v1/praesenz?ext=21", headers=H).get_json()
check([(k["nummer"], k["ausgeblendet"]) for k in j["kollegen"]] == [("24", False), ("22", False), ("23", True)],
      f"Reihenfolge und Ausblenden {j['kollegen']}")
check(c.put("/client/v1/praesenz/auswahl", json={"ext": "21", "aus": "x", "reihenfolge": []}, headers=H).status_code == 400,
      "Auswahl ungültig 400")
# Gruppen
def G(**w): return c.put("/client/v1/praesenz/gruppe", json={"ext": "21", **w}, headers=H).status_code
def stand():
    j = c.get("/client/v1/praesenz?ext=21", headers=H).get_json()
    return j["gruppen"], {k["nummer"]: k["gruppe"] for k in j["kollegen"]}
check(stand() == ([], {"22": "", "23": "", "24": ""}), "ohne Gruppen")
s0 = p.stand
check(G(nummer="22", gruppe=" Ver\ntrieb ") == G(nummer="23", gruppe="Lager") == G(nummer="24", gruppe="lager") == 200 and p.stand == s0 + 3, "einordnen meldet den Stand")
check(stand() == (["Ver trieb", "Lager"], {"22": "Ver trieb", "23": "Lager", "24": "Lager"}), f"zwei Gruppen {stand()}")
check(G(gruppen=["Lager", "Gibt es nicht"]) == 200 and stand()[0] == ["Lager", "Ver trieb"], "Reihenfolge")
c.put("/client/v1/praesenz/auswahl", json={"ext": "21", "aus": ["23"], "reihenfolge": ["24", "22"]}, headers=H)
check(stand()[0] == ["Lager", "Ver trieb"], "ältere App löscht die Gruppen nicht")
check(G(gruppe="Lager", name="Halle") == 200 and stand() == (["Halle", "Ver trieb"], {"22": "Ver trieb", "23": "Halle", "24": "Halle"}), "umbenennen behält den Platz")
check(G(gruppe="Ver trieb", name="halle") == 200 and stand()[0] == ["Halle"] and stand()[1]["22"] == "Halle", "gleicher Name legt zusammen")
check(G(nummer="22", gruppe="") == 200 and stand()[1]["22"] == "" and G(gruppe="Halle", name="") == 200 and stand()[0] == [], "herausnehmen und auflösen")
check(G() == G(gruppe="x") == G(nummer=["22"], gruppe="x") == G(gruppen="x") == 400, "ungültig 400")
check(c.get("/client/v1/praesenz?ext=22", headers=H).get_json()["gruppen"] == [], "Gruppen gelten nur für die eigene Nummer")
r = c.put("/client/v1/praesenz/unsichtbar", json={"ext": "21", "an": True}, headers=H)
check(r.status_code == 200, "unsichtbar an")
j = c.get("/client/v1/praesenz?ext=21", headers=H).get_json()
check(j["unsichtbar"] is True, "eigene Sicht: unsichtbar")
j2 = c.get("/client/v1/praesenz?ext=22", headers=H).get_json()
check(next(k for k in j2["kollegen"] if k["nummer"] == "21")["zustand"] == "unbekannt", "andere sehen unbekannt")
c.put("/client/v1/praesenz/unsichtbar", json={"ext": "21", "an": False}, headers=H)

# fest: 409
p.setze_admin("22", False, True)
r = c.put("/client/v1/praesenz/unsichtbar", json={"ext": "22", "an": False}, headers=H)
check(r.status_code == 409 and r.get_json() == {"ok": False, "error": "Vom Administrator festgelegt."}, f"fest -> 409 {r.get_json()}")
check(c.put("/client/v1/praesenz/unsichtbar", json={"ext": "22", "an": "ja"}, headers=H).status_code == 400, "an muss bool sein")
p.setze_admin("22", False, False)

# --- Long-Poll ---
ev0 = c.get("/client/v1/events?ext=21&since=0", headers=H).get_json()
check("praesenz" in ev0 and ev0["praesenz"] == p.stand, "erster Aufruf nennt praesenz")
last = ev0["last"]
t0 = time.time()
threading.Timer(0.3, lambda: p.gespraech("ami", "22", "k1", "spricht")).start()
j = c.get(f"/client/v1/events?ext=21&since={last}&wait=1.5", headers=H).get_json()
check(time.time() - t0 >= 1.4 and j["events"] == [] and j["praesenz"] == p.stand,
      f"alte App: Präsenz weckt nicht ({time.time() - t0:.2f}s)")
alt = p.stand
t0 = time.time()
threading.Timer(0.3, lambda: p.gespraech("ami", "22", "k1", None)).start()
j = c.get(f"/client/v1/events?ext=21&since={last}&praesenz={alt}&wait=5", headers=H).get_json()
check(time.time() - t0 < 1.5 and j["praesenz"] != alt and j["praesenz"] == p.stand, f"praesenz weckt ({time.time() - t0:.2f}s)")
j = c.get(f"/client/v1/events?ext=21&since={last}&praesenz={p.stand}&wait=0", headers=H).get_json()
check(j["events"] == [] and j["praesenz"] == p.stand, "gleicher Stand: nichts")
check(c.get(f"/client/v1/events?ext=21&since={last}&praesenz=x", headers=H).status_code == 400, "praesenz ungültig 400")

# held geht nicht verloren
for i in range(150):
    p.gespraech("ami", "22", "k1", "spricht" if i % 2 == 0 else None)
mob = app.config["PHONEAPP_MOBILE"]
mob["notify_event"]("21", {"type": "held", "callId": "X1"})
j = c.get(f"/client/v1/events?ext=21&since={last}&praesenz=0&wait=0", headers=H).get_json()
check([e["type"] for e in j["events"]] == ["held"], f"held kommt an {j['events']}")

# --- Benutzer ---
DB.put("telrise-users", {"users": {"eins": {"numbers": ["21"]}}, "seen": {}})
admin = {"key": "root", "name": "Root", "admin": True}
wer = {"key": "eins", "name": "Eins", "admin": False}
app.config["AUTH"] = {**(app.config.get("AUTH") or {}), "whoami": lambda: wer}
j = c.get("/api/praesenz/mein").get_json()
check(j["ok"] and [n["nummer"] for n in j["nummern"]] == ["21"] and j["nummern"][0]["name"] == "Anna"
      and j["nummern"][0]["schlagworte"] == [] and j["nummern"][0]["quellen"] == [], f"nur eigene Nummern {j}")
r = c.put("/api/praesenz/mein/21", json={"unsichtbar": True, "schlagworte": ["Urlaub", "Kunde"]})
check(r.status_code == 200 and r.get_json()["unsichtbar"] is True and r.get_json()["schlagworte"] == ["Urlaub", "Kunde"],
      f"PUT eigene Nummer {r.get_json()}")
check(c.put("/api/praesenz/mein/22", json={"unsichtbar": True}).status_code == 403, "fremde Nummer 403")
check(c.post("/api/praesenz/mein/22/quellen", json={"art": "ics", "url": "https://x.test/a"}).status_code == 403, "Quelle fremd 403")
check(c.delete("/api/praesenz/mein/22/quellen/ab12").status_code == 403, "Quelle löschen fremd 403")
check(c.get("/api/praesenz/admin").status_code == 403, "admin gesperrt")
check(c.put("/api/praesenz/admin/21", json={"verborgen": True, "unsichtbar_fest": False}).status_code == 403, "admin PUT gesperrt")
r = c.put("/api/praesenz/mein/21", json={"schlagworte": "kein array"})
check(r.status_code == 400, "Schlagworte ungültig 400")
wer["admin"] = False
wer["key"] = "eins"
r = c.put("/api/praesenz/mein/21", json={"unsichtbar": False})
check(r.status_code == 200, "unsichtbar aus")

# Quellen ohne Geheimnis
URL = "https://kal.example.test/geheimerpfad/abc123.ics"
r = c.post("/api/praesenz/mein/21/quellen", json={"art": "ics", "url": URL, "benutzer": "u1", "kennwort": "pw-geheim-77"})
txt = r.get_data(as_text=True)
check(r.status_code == 200 and "geheimerpfad" not in txt and "pw-geheim-77" not in txt and "kal.example.test" in txt,
      f"POST Quelle ohne Geheimnis {txt[:200]}")
qid = r.get_json()["quelle"]["id"]
txt = c.get("/api/praesenz/mein").get_data(as_text=True)
check("geheimerpfad" not in txt and "pw-geheim-77" not in txt and qid in txt, "GET ohne Geheimnis")
r = c.post("/api/praesenz/mein/21/quellen", json={"art": "ics", "url": "http://x.test/a.ics"})
check(r.status_code == 400 and r.get_json()["ok"] is False, f"http abgelehnt {r.get_json()}")
for i in range(4):
    r = c.post("/api/praesenz/mein/21/quellen", json={"art": "ics", "url": f"https://k{i}.example.test/a.ics"})
    check(r.status_code == 200, f"Quelle {i + 2}")
r = c.post("/api/praesenz/mein/21/quellen", json={"art": "ics", "url": "https://k9.example.test/a.ics"})
check(r.status_code == 400 and r.get_json() == {"ok": False, "error": "Höchstens 5 Kalender."}, f"Grenze 5 {r.get_json()}")
check(c.delete(f"/api/praesenz/mein/21/quellen/{qid}").status_code == 200, "Quelle löschen")
check(all(q["id"] != qid for q in c.get("/api/praesenz/mein").get_json()["nummern"][0]["quellen"]), "Quelle weg")

# Administrator darf jede Nummer
app.config["AUTH"] = {**app.config["AUTH"], "whoami": lambda: admin}
check(c.put("/api/praesenz/mein/23", json={"unsichtbar": True}).status_code == 200, "Admin darf fremde Nummer")
check(c.get("/api/praesenz/mein").get_json()["nummern"] == [], "Admin ohne eigene Nummern: leer")
j = c.get("/api/praesenz/admin").get_json()
check(j["ok"] and [(a["nummer"], a["name"], a["verborgen"], a["unsichtbar_fest"]) for a in j["anschluesse"]][:2]
      == [("21", "Anna", False, False), ("22", "Bert", False, False)], f"admin Liste {j}")
r = c.put("/api/praesenz/admin/24", json={"verborgen": True, "unsichtbar_fest": True})
check(r.status_code == 200, "admin PUT")
j = c.get("/client/v1/praesenz?ext=21", headers=H).get_json()
check("24" not in [k["nummer"] for k in j["kollegen"]], "verborgen fehlt in der Liste")
check(c.put("/api/praesenz/admin/24", json={"verborgen": "x"}).status_code == 400, "admin PUT ungültig")
check(c.put("/api/praesenz/admin/99", json={"verborgen": True, "unsichtbar_fest": False}).status_code == 404, "unbekannte Nummer 404")
check(c.put("/api/praesenz/titel", json={"titel": " Familie "}).get_json()["titel"] == "Familie", "Name der Liste")
check(c.get("/client/v1/praesenz?ext=21", headers=H).get_json()["titel"] == "Familie" == c.get("/api/praesenz/admin").get_json()["titel"], "Apps bekommen ihn")
check(c.put("/api/praesenz/titel", json={}).status_code == 400 and c.put("/api/praesenz/titel", json={"titel": ""}).get_json()["titel"] == "", "leer = Kollegen")
print("alle ok")
