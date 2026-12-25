"""Voicemail in Jabber (jabber_voicemail.py): Liste, Ton, gelesen, löschen, Zugang und Meldungen über den Dienst „cisco“ (Bayeux)."""
import http.client
import json
import os
import pathlib
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import types
import xml.etree.ElementTree as ET

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from flask import Flask  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

import cisco_dienst  # noqa: E402
import jabber  # noqa: E402
import jabber_sso  # noqa: E402
import telefondienst  # noqa: E402

fehler = 0


def check(ok, text):
    global fehler
    print(("ok      " if ok else "FEHLER  ") + text)
    fehler += not ok


ordner = pathlib.Path(tempfile.mkdtemp())
geraete = {n: {"number": nr, "password": f"Geraet{n}12345", "art": "telefon", "cisco": {"modell": "jabber", "mac": "CSF" + n.upper()}}
           for n, nr in (("Anna", "21"), ("Bea", "22"))}
db = types.SimpleNamespace(get=lambda k, d=None: {"telrise-users": {"users": {"anna@example.net": {"numbers": ["21"]}}}}.get(k, d), put=None)


def nachricht(box, ordner_, file, name, nummer):
    return {"box": box, "folder": ordner_, "file": file, "time": 1766599999 + int(file[1]), "duration": 7, "caller_name": name, "caller": nummer}


spool = []
spool += [nachricht("21", "INBOX", "m1-aaaaaaaa", "Müller & <Söhne>\x07", "+49301234"), nachricht("21", "Old", "m2-bbbbbbbb", "", "22"),
          nachricht("60", "INBOX", "m3-cccccccc", "", "23"), nachricht("22", "INBOX", "m4-dddddddd", "Fremd", "24")]
(ordner / "ton.wav").write_bytes(b"RIFF" + b"x" * 2_000_000)


def aktion(box, folder, file, a):
    m = next(m for m in spool if (m["box"], m["file"]) == (box, file))
    if a["Action"] == "VoicemailRemove":
        spool.remove(m)
    else:
        m["folder"] = a["ToFolder"]


app = Flask("t")
app.secret_key = "nur-im-test"
app.config.update(PHONEAPP_MOBILE={"mobiles": lambda: geraete}, VOICEMAIL={
    "boxes": lambda nr: [nr, "60"] if nr == "21" else [nr], "gruppe": lambda b: "Zentrale" if b == "60" else "",
    "messages": lambda b: [{k: v for k, v in m.items() if k != "box"} for m in spool if m["box"] == b],
    "msg_path": lambda b, o, f: ordner / "ton", "msg_action": aktion})
jabber.register(app, types.SimpleNamespace(geheim=1, numbers=lambda: [], db=db))
c = app.test_client()
B = {"Authorization": "Bearer " + jabber_sso.token("Anna", "GeraetAnna12345")}


def hole(pfad, methode="GET", status=200, **kw):
    r = c.open(pfad, method=methode, headers=kw.pop("kopf", B), **kw)
    check(r.status_code == status, f"{methode} {pfad[:60]} -> {r.status_code}")
    return r


def baum(pfad):
    return ET.fromstring(hole(pfad).data)


# Zugang
hole("/vmrest/version", status=401, kopf={})
hole("/vmrest/version", status=401, kopf={"Authorization": "Bearer Anna." + "0" * 40})
check(c.get("/vmrest/version", auth=("anna@example.net", "GeraetAnna12345")).status_code == 200, "Benutzername und Kennwort des Geräts")
check(c.get("/vmrest/version", headers=B, environ_overrides={"REMOTE_ADDR": "8.8.8.8"}).status_code == 404, "von draußen nichts")
v = baum("/vmrest/version")
check(v.findtext("name") == "vmrest" and v.findtext("version") == "10.5.1", "Version, mit dem Namen, den Jabber verlangt")
check(baum("/vmrest/sslconnectioncheck").findtext("Response") == "true", "Meldungen über HTTPS")

# Liste
w = baum("/vmrest/mailbox/folders/inbox/messages")
check(w.tag == "Messages" and [m.findtext("CallerId/CallerName") for m in w] == ["Zentrale: 23", "", "Müller & <Söhne>"],
      "Anrufer, Gruppe, neueste zuerst")
check([m.findtext("Read") for m in w] == ["false", "true", "false"], "gelesen")
alt = w[2]
mid = alt.findtext("MsgId")
check(alt.findtext("Duration") == "7000" and alt.findtext("ArrivalTime") == "1766600000000" and alt.findtext("CallerId/CallerNumber") == "+49301234"
      and int(alt.findtext("Size")) > 2_000_000, "Dauer, Zeit, Nummer, Größe")
check(len(baum("/vmrest/messages")) == 3, "alle Nachrichten")
for o in ("deleted", "sent"):
    check(len(baum(f"/vmrest/mailbox/folders/{o}/messages")) == 0, f"Ordner {o} leer")
check(len(baum("/vmrest/mailbox/broadcastmessages/")) == 0 and baum("/vmrest/mailbox").tag == "Mailbox" and baum("/vmrest/user").tag == "User", "übrige Abfragen")

# eine Nachricht, Ton
n = baum(f"/vmrest/messages/{mid}")
check(n.tag == "Message" and n.find("Recipients/Recipient") is not None, "einzelne Nachricht")
r = hole(n.findtext("Attachments/Attachment/URI"))
check(r.mimetype == "audio/wav" and len(r.data) == 2_000_004, "Ton vollständig")
fremd = __import__("jabber_voicemail").kennung("22", "m4-dddddddd")
hole(f"/vmrest/messages/{fremd}", status=404)
hole(f"/vmrest/messages/{fremd}/attachments/0", status=404)
hole(f"/vmrest/messages/{fremd}", "DELETE", 404)

# Meldungen: Dienst cisco -> telefondienst -> jabber_voicemail
(ordner / ".uds").mkdir()
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=x", "-addext", "subjectAltName=DNS:tel.example,DNS:zwei.example",
                "-keyout", str(ordner / ".uds/key.pem"), "-out", str(ordner / ".uds/cert.pem")], check=True, capture_output=True)
web = make_server("127.0.0.1", 0, telefondienst.NurTelefone(app, {"127.0.0.1"}), threaded=True)
threading.Thread(target=web.serve_forever, daemon=True).start()
(ordner / ".telefondienst").write_text(f"127.0.0.1:{web.server_port}")
cisco_dienst.VM_WARTEN, cisco_dienst.VM_TAKT = 3, 0.1
dienst = cisco_dienst.Dienst(ordner, "127.0.0.1")
dienst.uds_port = dienst.vm_port = 0
dienst._weiter = True
dienst.uds_abgleich()


def comet(kanal, **kw):
    k = http.client.HTTPSConnection("127.0.0.1", dienst.vm_port, context=ssl._create_unverified_context(), timeout=8)
    try:
        k.request("POST", "/vmevents/cometd/" + kanal, json.dumps([{"channel": "/meta/" + kanal, "id": "1", **kw}]), {"Content-Type": "application/json"})
        a = k.getresponse().read()
        assert b"\n" not in a
        return json.loads(a)
    finally:
        k.close()


def arten(a):
    return [(x["data"]["EventType"], x["data"]["MessageInfo"][0]["MsgId"]) for x in a if "data" in x]


abo = hole("/vmrest/mailbox?method=requestnotification").get_data(as_text=True)
check(abo.startswith("Anna.") and "GeraetAnna" not in abo and abo != B["Authorization"][7:], "Kennung des Abos ist nicht das Token")
hole("/vmrest/version", status=401, kopf={"Authorization": "Bearer " + abo})
cid = comet("handshake")[0]["clientId"]
t = time.monotonic()
check(comet("connect", clientId=cid)[0]["successful"] and time.monotonic() - t < 1, "erste Verbindung antwortet sofort")
check(not comet("subscribe", clientId=cid, subscription="/vmrest/mailbox/Anna.falsch")[0]["successful"], "falsches Abo abgelehnt")
ziel = "/vmrest/mailbox/" + abo
check(comet("subscribe", clientId=cid, subscription=ziel)[0]["successful"], "Abo")
threading.Timer(0.5, lambda: spool.append(nachricht("21", "INBOX", "m5-eeeeeeee", "Neu", "25"))).start()
a = comet("connect", clientId=cid)
check([x[0] for x in arten(a)] == ["NEW_MESSAGE"] and a[0]["channel"] == ziel and a[-1]["channel"] == "/meta/connect", "neue Nachricht gemeldet")
neu = arten(a)[0][1]
check(baum(f"/vmrest/messages/{neu}").findtext("CallerId/CallerName") == "Neu", "gemeldete Nachricht abrufbar")
hole(f"/vmrest/messages/{neu}", "PUT", 204, data='{"Read":"true"}', content_type="application/json")
comet("subscribe", clientId=cid, subscription=ziel)
check(arten(comet("connect", clientId=cid)) == [("SAVED_MESSAGE", neu)], "gelesen gemeldet, Abo erneuern verliert nichts")
hole(f"/vmrest/messages/{neu}", "PUT", 204, data='{"Read":"false"}', content_type="application/json")
check(arten(comet("connect", clientId=cid)) == [("UNREAD_MESSAGE", neu)], "ungelesen gemeldet")
hole(f"/vmrest/messages/{neu}", "DELETE", 204)
check(arten(comet("connect", clientId=cid)) == [("DELETED_MESSAGE", neu), ("DELETED_MESSAGE_DELETE", neu)] and all(m["file"] != "m5-eeeeeeee" for m in spool), "gelöscht")
t = time.monotonic()
check(arten(comet("connect", clientId=cid)) == [] and time.monotonic() - t > 2.5, "ohne Änderung hält der Dienst die Anfrage")
check(comet("connect", clientId="x")[0]["advice"]["reconnect"] == "handshake", "unbekannter Client: neu beginnen")
check(comet("disconnect", clientId=cid)[0]["successful"] and not comet("connect", clientId=cid)[0]["successful"], "Abmelden")
hole("/vmrest/messages", "POST", 404)
check(app.test_client().get("/ipphone/uds-vm/stand/" + abo).status_code == 404, "Stand nur für den Dienst")

# Einstellungen für Jabber
cert = (ordner / ".uds/cert.pem").read_text()
check(jabber.servername(cert, "zwei.example") == "zwei.example" and jabber.servername(cert, "drei.example") == "tel.example", "Servername aus dem Zertifikat")
k = ET.fromstring(jabber.dateien("tel.example")["jabber-config.xml"].encode())
check(k.findtext("Policies/Voicemail_Enabled") == "true" and k.findtext("Voicemail/VVM_Mailstore_Server_0") == "tel.example"
      and k.findtext("Directory/DirectoryServerType") == "UDS", "jabber-config.xml mit Voicemail")
k = ET.fromstring(jabber.dateien()["jabber-config.xml"].encode())
check(k.findtext("Policies/Voicemail_Enabled") == "false" and k.find("Voicemail") is None, "jabber-config.xml ohne Postfach")

print("FEHLER" if fehler else "alles ok")
os._exit(1 if fehler else 0)
