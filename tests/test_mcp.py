"""MCP-Server (mcp_web.py) an der Anlage im Demo-Betrieb. Start: tests/run.sh test_mcp"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.update(ANLAGE="asterisk", TELRISE_DEMO="true", VERWALTUNG_NETZE="192.168.0.0/16,127.0.0.0/8")
import mcp_web
import telrise


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


app = telrise.create_app(telrise.DemoRouter(), "admin", "geheim-12345")
c = app.test_client()
LAN = {"REMOTE_ADDR": "192.168.5.5", "HTTP_AUTHORIZATION": "Basic YWRtaW46Z2VoZWltLTEyMzQ1"}
check(c.post("/api/mcp", json={"name": "x"}).status_code == 401, "Schlüssel anlegen nur angemeldet")


def ruf(methode, params=None, key="", adr="192.168.5.5", nr=1, **kopf):
    return c.post("/mcp", json={"jsonrpc": "2.0", "id": nr, "method": methode, "params": params or {}},
                  headers={"Authorization": f"Bearer {key}", **kopf}, environ_base={"REMOTE_ADDR": adr})


def werkzeug(name, key, **a):
    e = ruf("tools/call", {"name": name, "arguments": a}, key).get_json()["result"]
    return bool(e.get("isError")), e["content"][0]["text"]


def anlegen(name, aendern):
    r = c.post("/api/mcp", json={"name": name, "aendern": aendern}, environ_base=LAN).get_json()
    check(r["ok"] and r["neu"].startswith("tmcp_") and "hash" not in json.dumps(r), f"Schlüssel {name}")
    return r["neu"], r["schluessel"][-1]["id"]


lesend, lid = anlegen("Lesen", False)
voll, _ = anlegen("Voll", True)
check(c.post("/api/mcp", json={"name": " "}, environ_base=LAN).status_code == 400, "ohne Namen 400")

check(ruf("ping").status_code == 401 and ruf("ping", key="tmcp_x").status_code == 401, "ohne und mit falschem Schlüssel 401")
check(ruf("ping", key=voll, adr="203.0.113.9").status_code == 403, "von öffentlicher Adresse 403")
check(ruf("ping", key=voll, Origin="https://boese.example").status_code == 403, "fremde Webseite 403")
check(c.get("/mcp", environ_base=LAN).status_code == 405, "GET 405 (kein Ereignisstrom)")
check(ruf("ping", key=voll, nr=None).status_code == 202, "Benachrichtigung 202")
i = ruf("initialize", {"protocolVersion": "2025-03-26"}, lesend).get_json()["result"]
check(i["protocolVersion"] == "2025-03-26" and i["serverInfo"]["name"] == "telrise", "initialize")
check(ruf("initialize", {"protocolVersion": "2099-01-01"}, lesend).get_json()["result"]["protocolVersion"] == mcp_web.FASSUNGEN[0], "unbekannte Fassung")
check(ruf("gibtsnicht", key=voll).get_json()["error"]["code"] == -32601, "unbekannte Methode")
namen = lambda k: {t["name"] for t in ruf("tools/list", key=k).get_json()["result"]["tools"]}
check(namen(voll) - namen(lesend) == {"api_aendern", "sip_trace_steuern"}, "lesender Schlüssel sieht nur lesende Werkzeuge")

for w in ("uebersicht", "anlage", "geraete"):
    f, t = werkzeug(w, lesend)
    check(not f and json.loads(t), f"{w}: {t[:120]}")
f, t = werkzeug("api_liste", lesend, suche="umleitung")
check("GET /api/umleitung" in t and "/api/mcp" not in werkzeug("api_liste", lesend)[1], "api_liste ohne gesperrte Bereiche")

neu = {"methode": "PUT", "pfad": "/api/anlage/anschluss/77", "daten": {"neu": True, "name": "Mcp", "standort": 1}}
check(werkzeug("api_aendern", lesend, **neu)[0], "lesender Schlüssel ändert nichts")
f, t = werkzeug("api_aendern", voll, **neu)
check(not f, f"Anschluss angelegt: {t}")
check(any(a["nummer"] == "77" for a in json.loads(werkzeug("anlage", lesend, teil="anschluesse")[1])), "Anschluss ist da")
check(werkzeug("api_aendern", voll, **{**neu, "daten": {"pin": "***"}})[0], "*** wird nicht gespeichert")
check("HTTP 400" in werkzeug("api_aendern", voll, **{**neu, "pfad": "/api/anlage/anschluss/110"})[1], "Fehler der Anlage kommt an")
check(not werkzeug("api_aendern", voll, methode="DELETE", pfad="/api/anlage/anschluss/77")[0], "Löschen")
benutzer = c.get("/api/users", environ_base=LAN).get_data(as_text=True)
check("MCP" not in benutzer and "mcp" not in benutzer, "kein Benutzer MCP gemerkt")

for p in ("/api/mcp", "/api/auth/info", "/API/../api/mcp", "/api/anlage/../mcp", "/api/%6dcp", "/api/%256dcp", "/api//mcp", "/api/mcp/", "/api/zugriff",
          "/static/anlage.js", "http://x.example/api/anlage", "//x/api/anlage", "/api/cisco/konfig/SEP1.cnf.xml",
          "/api/phoneapp/mobiles/LABa/zugang", "/api/phoneapp/geheimnisse", "/api/dienste/sicherungen/x", "/api/anmeldung/oidc", "/api/anlage\\..\\mcp", "/client/v1/info"):
    f, t = werkzeug("api_lesen", voll, pfad=p)
    check(f, f"{p} gesperrt: {t[:60]}")
f, t = werkzeug("api_lesen", voll, pfad="/api/phoneapp")
check(not f and json.loads(t)["token"] == "***" and json.loads(t)["secret"] == "***", "App-Schlüssel geschwärzt")
s = mcp_web.schwaerzen({"pin": "1234", "ohne": {"kennwort": True, "password": ""}, "liste": [{"api_key": "x"}], "name": "Pinneberg",
                        "text": 'Digest response="ab12", nc=1'})
check(s == {"pin": "***", "ohne": {"kennwort": True, "password": ""}, "liste": [{"api_key": "***"}], "name": "Pinneberg",
            "text": 'Digest response="***", nc=1'}, "Schwärzen")
s = mcp_web.schwaerzen({"verwalter": "12345", "datei": "<a><phonePassword>1234</phonePassword></a>", "einladung": "Raum 700, PIN 4711, +4930123,,4711#"})
check("1234<" not in str(s) and "4711" not in str(s) and s["verwalter"] == "***" and "Raum 700" in s["einladung"], f"Kennwörter in Texten: {s}")
for p, m in (("/api/umgebung", "PUT"), ("/api/acme", "PUT"), ("/api/dienste/wartung", "PUT")):
    check("esperrt" in werkzeug("api_aendern", voll, methode=m, pfad=p, daten={"VERWALTUNG_NETZE": "0.0.0.0/0"})[1], f"{p} ändern gesperrt")
for p, m in (("/api/dienste/partner/einspielen", "POST"), ("/api/dienste/partner/zurueck", "POST"), ("/api/dienste/partner/sicherungen/x.tar", "DELETE"),
             ("/api/dienste/Partner/einspielen", "POST"), ("/api/dienste/partner/wartung", "PUT")):
    check("esperrt" in werkzeug("api_aendern", voll, methode=m, pfad=p, daten={})[1], f"{p} über den anderen Server gesperrt")
check("Vorhanden" in werkzeug("api_lesen", lesend, pfad="/api/anlage", feld="quatsch")[1], "falsches Feld nennt die vorhandenen")

check(c.delete(f"/api/mcp/{lid}", json={}, environ_base=LAN).get_json()["ok"] and ruf("ping", key=lesend).status_code == 401
      and ruf("ping", key=voll).status_code == 200, "gelöschter Schlüssel gilt nicht mehr")
check(c.get("/static/mcp.js", environ_base=LAN).status_code == 200, "Karte wird ausgeliefert")
print("ok")
