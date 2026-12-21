"""Voicemail der CME: Nachrichten anzeigen, anhören, verschieben, löschen."""
import os
import shutil
import tempfile
from pathlib import Path

os.environ["TELRISE_DEMO"] = "true"
shutil.rmtree(Path(tempfile.gettempdir()) / "telrise-demo-vm", ignore_errors=True)

from telrise import DemoRouter, create_app  # noqa: E402

app = create_app(DemoRouter())
c = app.test_client()


def postfach() -> dict:
    return next(b for b in c.get("/api/voicemail").get_json()["mailboxes"] if b["enabled"])


p = postfach()
box = p["id"]
assert box == "101" and p["new"] == 2 and p["old"] == 0, p
assert [m["file"] for m in p["messages"]] == ["msg0000", "msg0001"]
assert p["messages"][0]["caller_name"] == "Max Muster" and p["messages"][0]["caller"] == "030271234567"
assert p["messages"][0]["duration"] == 4 and p["messages"][0]["audio"]

r = c.get(f"/api/voicemail/audio/{box}/INBOX/msg0000")
assert r.status_code == 200 and r.mimetype == "audio/wav" and r.data[:4] == b"RIFF"
assert c.get(f"/api/voicemail/audio/{box}/INBOX/msg0007").status_code == 404

# Unsinn in der Adresse
for pfad in (f"{box}/..x/msg0000", f"{box}/INBOX/msg1", f"{box}/INBOX/msg00000", "1a/INBOX/msg0000"):
    r = c.delete(f"/api/voicemail/messages/{pfad}")
    assert r.status_code == 400 and r.get_json()["error"] == "Ungueltige Nachricht", (pfad, r.get_json())
r = c.delete(f"/api/voicemail/messages/{box}/INBOX/msg0009")
assert r.status_code == 400 and r.get_json()["error"] == "Nachricht nicht gefunden."

# gehört, wieder neu, löschen
assert c.post(f"/api/voicemail/messages/{box}/INBOX/msg0000/move", json={}).get_json() == {"ok": True}
p = postfach()
assert (p["new"], p["old"]) == (1, 1), p
assert [m["file"] for m in p["messages"] if m["folder"] == "INBOX"] == ["msg0000"], "nicht neu nummeriert"
assert c.post(f"/api/voicemail/messages/{box}/Old/msg0000/move", json={}).get_json() == {"ok": True}
p = postfach()
assert (p["new"], p["old"]) == (2, 0), p
assert c.delete(f"/api/voicemail/messages/{box}/INBOX/msg0000").get_json() == {"ok": True}
p = postfach()
assert (p["new"], p["old"]) == (1, 0) and p["messages"][0]["caller"] == "030271234567", p

# Schnittstelle für Benutzerseite und Apps
assert set(app.config["VOICEMAIL"]) == {"settings", "numbers", "mbid", "enabled", "messages", "msg_path", "msg_action"}
assert app.config["VOICEMAIL"]["messages"](box)[0]["file"] == "msg0000"
print("ok")
