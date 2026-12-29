"""Chat intern, Schnittstellen (chat_web.py): Senden, Abholen, Gelesen, Ereignis, Push, Modul, Aufbewahrung.
Start: tests/run.sh test_chat_api"""
import contextlib, io, json, os, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec",
                  ANLAGE="asterisk", VM_HOST_IP="192.168.10.110", SIP_GW_NAME="gw.eigen.test")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import telrise
from db import open_db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


app = telrise.create_app(telrise.DemoRouter())
c = app.test_client()
DB = open_db(Path(tempfile.gettempdir() + "/telrise-demo-anlage"))
DATA = Path(tempfile.gettempdir()) / "telrise-demo-push"          # im Demo-Betrieb benutzt phoneapp diesen Ordner
OUTBOX = DATA / "outbox"
NUMMERN = [{"number": "21", "name": "Thomas"}, {"number": "22", "name": "Bert"}, {"number": "23", "name": "Cora"},
           {"number": "29", "name": "Tisch"}]
app.config["ANLAGE"].numbers = lambda: list(NUMMERN)
tok = c.post("/api/phoneapp/geheimnisse", json={}).get_json()["token"]
H = {"Authorization": f"Bearer {tok}"}
K = app.config["CHAT"]
PZ = app.config["PRAESENZ"]
MOB = {"MOB21": {"number": "21", "art": "app", "apns": {"token": "a" * 64, "env": "prod"}},
       "MOB22": {"number": "22", "art": "app", "apns": {"token": "b" * 64, "env": "prod"}},
       "MOB23": {"number": "23", "art": "app"},
       "TEL29": {"number": "29", "art": "telefon", "apns": {"token": "c" * 64}}}
DB.put("telrise-phoneapp-mobile", MOB)
ev = {e: c.get(f"/client/v1/events?ext={e}&since=0", headers=H).get_json()["last"] for e in ("21", "22", "23")}


def neue_events(ext):
    j = c.get(f"/client/v1/events?ext={ext}&since={ev[ext]}&wait=0", headers=H).get_json()
    if j["events"]:
        ev[ext] = j["events"][-1]["id"]
    return [e for e in j["events"] if e.get("type") == "chat"]


def outbox():
    return [json.loads(p.read_text()) for p in sorted(OUTBOX.glob("*.json"))] if OUTBOX.exists() else []


def leeren():
    for p in list(OUTBOX.glob("*.json")) if OUTBOX.exists() else []:
        p.unlink()


def senden(von, an, text, **kw):
    return c.post("/client/v1/chat", json={"ext": von, "an": an, "text": text, **kw}, headers=H)


def alert_push(prefix):
    return [o for o in outbox() if o["token"].startswith(prefix) and "chat" in o["payload"]]


def test_senden_und_abholen():
    r = senden("21", "22", "Hallo Bert")
    j = r.get_json()
    check(r.status_code == 200 and j["ok"] and j["nachricht"]["text"] == "Hallo Bert", f"senden {j}")
    e22, e21 = neue_events("22"), neue_events("21")
    check(len(e22) == 1 and len(e21) == 1 and e22[0]["stand"] == K.stand, f"Ereignis an beide mit Stand {e22}")
    check(all("text" not in x and "name" not in x for x in e22 + e21), "Ereignis ohne Text und Namen")
    a = c.get("/client/v1/chat?ext=22&seit=0", headers=H).get_json()
    check(a["ok"] and len(a["nachrichten"]) == 1 and a["nachrichten"][0]["zugestellt"], "Empfänger holt, zugestellt")
    check(a["namen"] == {"21": "Thomas", "22": "Bert"} and a["mehr"] is False, f"namen {a['namen']}")
    check(len(neue_events("21")) == 1, "Absender erfährt zugestellt")
    b = c.get("/client/v1/chat?ext=21&seit=0", headers=H).get_json()
    check(b["nachrichten"][0]["zugestellt"] is not None, "Absender sieht zugestellt")


def test_ablehnungen():
    def fehler(r, status, text):
        return r.status_code == status and r.get_json() == {"ok": False, "error": text}
    check(fehler(senden("21", "29", "x"), 400, "Dieser Anschluss hat keine App."), "an 29 ohne App")
    check(fehler(senden("21", "+493012345678", "x"), 400, "Nur interne Empfänger."), "extern")
    check(fehler(senden("21", "999", "x"), 400, "Nur interne Empfänger."), "unbekannt")
    check(fehler(senden("21", "21", "x"), 400, "Nachricht an sich selbst geht nicht."), "selbst")
    r = senden("21", "22", "x" * 2001)
    check(r.status_code == 400 and "2000" in r.get_json()["error"] and "xxxx" not in r.get_data(as_text=True), "2001 Zeichen")
    check(senden("21", "22", "   ").status_code == 400, "nur Leerzeichen")
    check(senden("21", "22", "\ud800").status_code == 400, "einzelnes Surrogat -> 400, kein 500")
    check(c.post("/client/v1/chat", json={"ext": "21", "an": "22", "text": 5}, headers=H).status_code == 400, "Text kein String")
    check(c.post("/client/v1/chat", json={"ext": "21", "an": "22", "text": "x"}).status_code == 401, "ohne Schlüssel 401")
    check(c.get("/client/v1/chat?ext=21").status_code == 401, "GET ohne Schlüssel 401")
    check(c.get("/client/v1/chat?ext=21&seit=x", headers=H).status_code == 400, "seit ungültig")


def test_rate():
    for i in range(30):
        assert senden("21", "23", f"n{i}", device="MOBa").status_code == 200
    r = senden("21", "23", "zu viel", device="MOBa")
    check(r.status_code == 429 and r.headers.get("Retry-After", "").isdigit()
          and r.get_json()["error"] == "Zu viele Nachrichten, bitte kurz warten.", "31. -> 429 mit Retry-After")
    check(senden("21", "23", "andere", device="MOBb").status_code == 200, "anderes Gerät derselben Nummer geht")
    check(senden("22", "23", "andere Nummer").status_code == 200, "andere Nummer geht")


def test_gelesen_alle_geraete():
    m = senden("22", "21", "Lies mich").get_json()["nachricht"]
    neue_events("21"), neue_events("22")
    r = c.post("/client/v1/chat/gelesen", json={"ext": "21", "mit": "22", "bis": m["id"]}, headers=H)
    check(r.status_code == 200 and r.get_json() == {"ok": True, "stand": K.stand}, "gelesen ok")
    check(len(neue_events("21")) == 1 and len(neue_events("22")) == 1, "Ereignis an Leser (andere Geräte) und Absender")
    j = c.get("/client/v1/chat?ext=22&seit=0", headers=H).get_json()
    check(next(n for n in j["nachrichten"] if n["id"] == m["id"])["gelesen"], "Absender sieht gelesen")
    neue_events("21"), neue_events("22")
    c.post("/client/v1/chat/gelesen", json={"ext": "21", "mit": "22", "bis": m["id"]}, headers=H)
    check(neue_events("21") == [] and neue_events("22") == [], "nichts Neues gelesen: kein Ereignis")
    check(c.post("/client/v1/chat/gelesen", json={"ext": "21", "mit": "22", "bis": "x"}, headers=H).status_code == 400,
          "bis ungültig")


def test_ziele():
    j = c.get("/client/v1/chat/ziele?ext=21", headers=H).get_json()
    check(j["ok"] and j["ziele"] == [{"nummer": "22", "anzeige": "22", "name": "Bert"},
                                     {"nummer": "23", "anzeige": "23", "name": "Cora"}],
          f"nur Nummern mit App, ohne eigene {j}")


def test_lange_nummern():
    """Mit CME ist ext die volle DN (+49…): Server vergleicht und liefert die letzten 8 Ziffern, Feld ich"""
    lang = [{"number": "+4930274191283", "name": "Lang A"}, {"number": "+4930274191284", "name": "Lang B"}]
    NUMMERN.extend(lang)
    DB.put("telrise-phoneapp-mobile", {**MOB, "MOBA": {"number": "+4930274191283", "art": "app"},
                                   "MOBB": {"number": "+4930274191284", "art": "app"}})
    try:
        z = c.get("/client/v1/chat/ziele?ext=%2B4930274191283", headers=H).get_json()["ziele"]
        b = [x for x in z if x["name"] == "Lang B"]
        check(b == [{"nummer": "74191284", "anzeige": "+4930274191284", "name": "Lang B"}], f"ziele normalisiert {z}")
        check(not any(x["name"] == "Lang A" for x in z), "eigene Nummer fehlt in ziele")
        r = senden("+4930274191283", "0049 3027 4191284", "Hallo lang", device="MOBLANG1")
        j = r.get_json()
        check(r.status_code == 200 and j["ich"] == "74191283", f"POST liefert ich {j}")
        m = j["nachricht"]
        check(m["von"] == j["ich"] and m["an"] == b[0]["nummer"], "von/an in derselben Form wie ich und ziele")
        e = c.get("/client/v1/chat?ext=%2B4930274191284&seit=0", headers=H).get_json()
        check(e["ich"] == "74191284", "GET liefert ich")
        n = [x for x in e["nachrichten"] if x["id"] == m["id"]]
        check(n and n[0]["an"] == e["ich"] and e["namen"].get(n[0]["von"]) == "Lang A", "Empfänger erkennt sich, Name")
        r = c.post("/client/v1/chat/gelesen", json={"ext": "+4930274191284", "mit": n[0]["von"], "bis": m["id"]},
                   headers=H)
        check(r.status_code == 200, "gelesen mit normalisierter Nummer")
        a = c.get("/client/v1/chat?ext=%2B4930274191283&seit=0", headers=H).get_json()
        check(next(x for x in a["nachrichten"] if x["id"] == m["id"])["gelesen"], "Absender sieht gelesen")
    finally:
        del NUMMERN[-2:]
        DB.put("telrise-phoneapp-mobile", MOB)


def test_riesige_zahlen():
    r = c.get("/client/v1/chat?ext=21&seit=" + "9" * 30, headers=H)
    check(r.status_code == 400 and r.get_json()["error"] == "seit ungültig.", f"seit zu groß -> 400 ({r.status_code})")
    r = c.post("/client/v1/chat/gelesen", json={"ext": "21", "mit": "22", "bis": 10 ** 30}, headers=H)
    check(r.status_code == 400 and r.get_json()["error"] == "bis ungültig.", f"bis zu groß -> 400 ({r.status_code})")
    check(c.get("/client/v1/chat?ext=21&seit=" + str(2 ** 63 - 1), headers=H).status_code == 200, "Grenze geht")


def test_push_inhalt():
    leeren()                                                        # ohne eigenen APNs-Schlüssel
    senden("21", "22", "Geheimer Text ohne Schlüssel", device="MOBx1")
    p = alert_push("b")
    check(len(p) == 1 and p[0]["payload"]["aps"]["alert"] == {"title": "Neue Nachricht", "body": "Tippen zum Lesen"},
          "ohne Schlüssel: nur „Neue Nachricht“")
    check(all("Geheimer Text" not in json.dumps(o) for o in outbox()), "Text in keiner Outbox-Datei")
    aps = p[0]["payload"]["aps"]
    check(aps["category"] == "CHAT" and aps["thread-id"] == "chat-21" and aps["sound"] == "default"
          and p[0]["payload"]["chat"]["von"] == "21", "Kategorie, Thread, Ton")
    check(alert_push("a") == [] and alert_push("c") == [], "nicht an den Absender, nicht an das Tischtelefon")
    (DATA / "apns").mkdir(parents=True, exist_ok=True)              # mit eigenem APNs-Schlüssel
    (DATA / "apns" / "AuthKey.p8").write_text("x")
    (DATA / "apns" / "apns.json").write_text(json.dumps({"key_id": "ABCDE12345"}))
    try:
        leeren()
        senden("21", "22", "L" * 101, device="MOBx2")
        al = alert_push("b")[0]["payload"]["aps"]["alert"]
        check(al["title"] == "Thomas" and al["body"] == "L" * 100 + "…", "Titel Name, Text auf 100 gekürzt")
        leeren()
        senden("21", "22", "k" * 100, device="MOBx3")
        check(alert_push("b")[0]["payload"]["aps"]["alert"]["body"] == "k" * 100, "100 Zeichen bleiben ganz")
        leeren()                                                    # 22 im Gespräch: passiv
        PZ.quelle_status("ami", True)
        PZ.gespraech("ami", "22", "k1", "spricht")
        senden("21", "22", "während des Gesprächs", device="MOBx4")
        aps = alert_push("b")[0]["payload"]["aps"]
        check(aps.get("interruption-level") == "passive" and "sound" not in aps, "im Gespräch: passiv, ohne Ton")
        PZ.gespraech("ami", "22", "k1", None)
        leeren()                                                    # „Nicht stören“
        (DATA / "app-abgemeldet.json").write_text(json.dumps(["MOB22"]))
        senden("21", "22", "abgemeldet", device="MOBx5")
        aps = alert_push("b")[0]["payload"]["aps"]
        check(aps.get("interruption-level") == "passive" and "sound" not in aps, "abgemeldet: passiv")
        (DATA / "app-abgemeldet.json").write_text("[]")
        leeren()
        c.get("/client/v1/chat?ext=22&seit=0", headers=H)
        check(alert_push("b") == [], "Abholen: kein Push")
    finally:
        (DATA / "apns" / "apns.json").unlink()
        (DATA / "apns" / "AuthKey.p8").unlink()


def test_kein_text_im_protokoll():
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m = senden("22", "21", "TOPSECRET-Inhalt", device="MOBy1").get_json()["nachricht"]
        c.get("/client/v1/chat?ext=21&seit=0", headers=H)
        c.post("/client/v1/chat/gelesen", json={"ext": "21", "mit": "22", "bis": m["id"]}, headers=H)
        r1 = senden("22", "999", "TOPSECRET-Inhalt")
        r2 = senden("22", "21", "TOPSECRET" + "x" * 2000)
    out = buf.getvalue()
    check("TOPSECRET" not in out, "Text nicht im Protokoll")
    check("Chat: 22 -> 21 (16 Zeichen)" in out, f"Protokollzeile {out!r}")
    check("TOPSECRET" not in r1.get_data(as_text=True) + r2.get_data(as_text=True), "Text nicht in Fehlermeldungen")


def test_geloeschter_empfaenger():
    senden("21", "23", "Alt", device="MOBz1")
    NUMMERN[:] = [n for n in NUMMERN if n["number"] != "23"]
    try:
        j = c.get("/client/v1/chat?ext=21&seit=0", headers=H).get_json()
        check(any(n["text"] == "Alt" for n in j["nachrichten"]), "Verlauf bleibt lesbar")
        check("23" not in j["namen"], "unbekannter Name fehlt, keine Ausnahme")
        r = senden("21", "23", "Neu", device="MOBz2")
        check(r.status_code == 400 and r.get_json()["error"] == "Nur interne Empfänger.", "neue Nachricht -> 400")
        m = c.post("/client/v1/chat/gelesen", json={"ext": "21", "mit": "23", "bis": 10 ** 6}, headers=H)
        check(m.status_code == 200, "Markieren geht weiter")
    finally:
        NUMMERN.insert(2, {"number": "23", "name": "Cora"})
    mobs = {k: v for k, v in MOB.items() if k != "MOB22"}           # App-Gerät entfernt
    DB.put("telrise-phoneapp-mobile", mobs)
    try:
        r = senden("21", "22", "keine App mehr", device="MOBz3")
        check(r.status_code == 400 and r.get_json()["error"] == "Dieser Anschluss hat keine App.", "Gerät entfernt -> 400")
        check(c.get("/client/v1/chat?ext=22&seit=0", headers=H).get_json()["nachrichten"], "Verlauf bleibt")
    finally:
        DB.put("telrise-phoneapp-mobile", MOB)


def test_push_scheitert():
    import shutil
    leeren()
    shutil.rmtree(OUTBOX, ignore_errors=True)
    OUTBOX.write_text("blockiert")                                  # Outbox nicht beschreibbar
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            r = senden("21", "22", "GEHEIM-Pushfehler", device="MOBp1")
    finally:
        OUTBOX.unlink()
    check(r.status_code == 200 and r.get_json()["ok"], "Push scheitert: trotzdem 200")
    n = [x for x in K.abholen("22", 0)["nachrichten"] if x["text"] == "GEHEIM-Pushfehler"]
    check(len(n) == 1 and n[0]["id"] == r.get_json()["nachricht"]["id"], "genau einmal gespeichert")
    out = buf.getvalue()
    check("Chat: Push an 22 gescheitert" in out and "GEHEIM" not in out, f"Protokoll ohne Text {out!r}")


def test_modul_aus():
    DB.put("module", {"aus": ["chat"]})
    try:
        for r in (c.get("/client/v1/chat?ext=21", headers=H),
                  c.post("/client/v1/chat", json={"ext": "21", "an": "22", "text": "x"}, headers=H),
                  c.post("/client/v1/chat/gelesen", json={"ext": "21", "mit": "22", "bis": 1}, headers=H),
                  c.get("/client/v1/chat/ziele?ext=21", headers=H)):
            check(r.status_code == 404 and r.get_json() == {"ok": False, "error": "Das Modul Chat ist ausgeschaltet."},
                  f"404 {r.get_json()}")
    finally:
        DB.put("module", {"aus": []})
    check(c.get("/client/v1/info?ext=21", headers=H).get_json()["chat"] is True, "Modul wieder an: info chat true")
    check(any(n["text"] == "Hallo Bert" for n in c.get("/client/v1/chat?ext=21&seit=0", headers=H).get_json()["nachrichten"]),
          "Daten bleiben")


def test_aufbewahrung():
    check(c.get("/api/chat").get_json() == {"ok": True, "tage": 90, "modul_an": True}, "Standard 90 Tage")
    for t in (0, 3651, "7", True, None, 1.5):
        check(c.put("/api/chat", json={"tage": t}).status_code == 400, f"tage={t!r} abgelehnt")
    check(c.put("/api/chat", json={}).status_code == 400, "ohne tage abgelehnt")
    check(c.put("/api/chat", json={"tage": 1}).status_code == 200 and c.get("/api/chat").get_json()["tage"] == 1,
          "tage=1 gespeichert")
    stand = K.stand
    uhr = K.uhr
    K.uhr = lambda: uhr() + 2 * 86400
    try:
        n = app.config["CHAT_AUFRAEUMEN"]()
    finally:
        K.uhr = uhr
    check(n > 0 and not c.get("/client/v1/chat?ext=21&seit=0", headers=H).get_json()["nachrichten"],
          f"alles älter als 1 Tag gelöscht ({n})")
    check(K.stand == stand, "Stand sinkt nicht")
    check(c.put("/api/chat", json={"tage": 3650}).status_code == 200, "3650 ok")
    c.put("/api/chat", json={"tage": 90})


def test_chat_js():
    r = c.get("/static/chat.js")
    check(r.status_code == 200 and "javascript" in r.mimetype and b"chatKarte" in r.data, "chat.js ausgeliefert")


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("alle ok")
