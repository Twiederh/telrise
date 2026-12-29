"""Chat, interne Gruppen (chat.py, chat_web.py): anlegen, schreiben, gelesen, verlassen, ältere Apps, zweiter Server.
Start: tests/run.sh test_chat_gruppen"""
import os, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec",
                  ANLAGE="asterisk", VM_HOST_IP="192.168.10.110", SIP_GW_NAME="gw.eigen.test")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import chat
import telrise
from db import open_db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


app = telrise.create_app(telrise.DemoRouter())
c = app.test_client()
DB = open_db(Path(tempfile.gettempdir() + "/telrise-demo-anlage"))
app.config["ANLAGE"].numbers = lambda: [{"number": n, "name": x} for n, x in
                                        (("21", "Thomas"), ("22", "Bert"), ("23", "Cora"), ("24", "Dora"), ("29", "Tisch"))]
DB.put("telrise-phoneapp-mobile", {f"MOB{n}": {"number": str(n), "art": "app"} for n in (21, 22, 23, 24)})
H = {"Authorization": f"Bearer {c.post('/api/phoneapp/geheimnisse', json={}).get_json()['token']}"}


def post(pfad, **kw):
    r = c.post("/client/v1/chat" + pfad, json=kw, headers=H)
    return r.status_code, r.get_json()


def holen(ext, seit=0, zusatz="&adressen=1&gruppen=1"):
    return c.get(f"/client/v1/chat?ext={ext}&seit={seit}{zusatz}", headers=H).get_json()


s, j = post("/gruppe", ext="21", name="  Team  Nord ", mitglieder=["22", "23"])
G = j["gruppe"]["id"]
check(s == 200 and j["gruppe"]["name"] == "Team Nord" and j["gruppe"]["mitglieder"] == ["21", "22", "23"], "Gruppe angelegt")
check(chat.ist_gruppe(G) and not chat.ist_adresse(G) and not chat.ist_nummer(G), "Kennung ist weder Nummer noch Adresse")
check(holen("22")["gruppen"][0]["id"] == G and holen("24")["gruppen"] == [], "nur Mitglieder sehen die Gruppe")
check(post("/gruppe", ext="21", name="x", mitglieder=["29"])[0] == 400, "Anschluss ohne App abgelehnt")
check(post("/gruppe", ext="21", name="x", mitglieder=[])[0] == 400, "allein geht nicht")
check(post("/gruppe", ext="21", name="", mitglieder=["22"])[0] == 400, "Name fehlt")
check(post("/gruppe", ext="24", id=G, name="Fremd")[0] == 400, "Fremde ändern nichts")
check(post("", ext="24", an=G, text="hallo")[0] == 400, "Fremde schreiben nicht")

s, j = post("", ext="21", an=G, text="Hallo zusammen")
M = j["nachricht"]["id"]
check(s == 200 and (j["nachricht"]["von"], j["nachricht"]["an"]) == ("21", G), "gesendet")
eigene = lambda: next(m for m in holen("21")["nachrichten"] if m["id"] == M)  # noqa: E731
b = holen("22")
m = b["nachrichten"][0]
check((m["von"], m["an"], m["autor"], m["text"]) == (G, "22", "21", "Hallo zusammen"), "Bert bekommt sie von der Gruppe")
check(b["namen"][G] == "Team Nord" and b["namen"]["21"] == "Thomas", "Namen dabei")
check(eigene()["zugestellt"] is None, "erst einer hat sie: noch nicht zugestellt")
check(holen("23", zusatz="&adressen=1")["nachrichten"][0]["text"] == "Thomas: Hallo zusammen", "ältere App: Name vor dem Text")
check(eigene()["zugestellt"] and not eigene()["gelesen"], "alle haben sie: zugestellt")
check(holen("23", zusatz="")["nachrichten"] == [], "App ohne Adressen sieht keine Gruppen")
post("/gelesen", ext="22", mit=G, bis=2 ** 40)
check(not eigene()["gelesen"], "einer hat gelesen")
post("/gelesen", ext="23", mit=G, bis=2 ** 40)
check(eigene()["gelesen"], "alle haben gelesen")

check(post("/gruppe", ext="22", id=G, name="Nord", mitglieder=["22", "21", "23", "24"])[1]["gruppe"]["mitglieder"] == ["22", "21", "23", "24"],
      "jedes Mitglied darf ändern")
check(holen("24")["nachrichten"] == [], "wer dazukommt, sieht nichts von früher")
check(post("/gruppe", ext="23", id=G, verlassen=True)[1]["gruppe"]["mitglieder"] == ["22", "21", "24"], "verlassen")
j = holen("23")
check(j["gruppen"] == [] and len(j["nachrichten"]) == 1 and j["namen"][G] == "Nord", "Verlauf und Name bleiben")
check(post("", ext="23", an=G, text="x")[0] == 400, "danach nicht mehr schreiben")
post("/loeschen", ext="22", mit=G, aktion="papierkorb", bis=2 ** 40)
check(G in holen("22")["papierkorb"], "Papierkorb")

K = app.config["CHAT"]
K.umnummerieren("21", "31")
check("31" in K.gruppe(G)["mitglieder"] and all(m.get("autor") != "21" for m in K.verlauf("22", 0) + K.verlauf("23", 0)), "umnummeriert")

# zwei Server
h, z = chat.Chat(d + "/h.db"), chat.Chat(d + "/z.db")
h.paritaet, z.paritaet = 0, 1


def abgleich():
    for _ in range(3):
        z.uebernehmen(h.auszug(z.partner_stand()[1]), False, 90)
        h.uebernehmen(z.auszug(h.partner_stand()[1]), True, 90)


# Beide haben vor dem Koppeln Nachrichten mit denselben ids
h.paritaet = z.paritaet = None
h.senden("21", "22", "alt am Hauptserver")
g2 = z.gruppe_speichern("", "Alt", ["21", "22", "23"])["id"]
z.senden_gruppe("21", g2, "alt am Zweitserver", ["22", "23"])
h.paritaet, z.paritaet = 0, 1
abgleich()
g = h.gruppe_speichern("", "Zwei", ["21", "22", "23"])["id"]
o, _ = z.senden_gruppe("21", g, "Text", ["22", "23"])
abgleich()
check({x["id"] for x in z.gruppen()} == {x["id"] for x in h.gruppen()} == {g, g2}, "Gruppen auf beiden Servern")
h.gelesen("22", g, 2 ** 40); z.gelesen("23", g, 2 ** 40)
h.gelesen("22", g2, 2 ** 40); z.gelesen("23", g2, 2 ** 40)
abgleich()
for k, wo in ((h, "Hauptserver"), (z, "Zweitserver")):
    v = {m["text"]: m for m in k.verlauf("21", 0) if chat.ist_gruppe(m["an"])}
    check(v["Text"]["gelesen"] and v["Text"]["id"] == o["id"] and v["alt am Zweitserver"]["gelesen"], f"gelesen von je einem an jedem Server: {wo}")
s1, s2 = h.stand, z.stand
abgleich(); abgleich()
check((h.stand, z.stand) == (max(s1, s2),) * 2, "danach Ruhe")
z.gruppe_speichern(g, "Neu", ["21"])
abgleich()
check(h.gruppe(g) == z.gruppe(g) == {"id": g, "name": "Neu", "mitglieder": ["21"]}, "Änderung am Zweitserver übernommen")
