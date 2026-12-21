"""Test des FCM-Zweigs im push-relay (Nachrichtenform, Schlüssel fehlt). Start: python3 tests/test_fcm.py
Braucht die Pakete des Relays (httpx, aiohttp, PyJWT, cryptography) – im Container oder in einer venv."""
import os, sys, tempfile
os.environ.update(RELAY_DATA_DIR=tempfile.mkdtemp(), APNS_KEY_PATH="/nonexistent")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "push-relay"))
import relay

m = relay.fcm_body("tok:123", {"call-id": "c1", "video": 1, "cancel": "0"})["message"]
assert m["token"] == "tok:123"
assert m["data"] == {"call-id": "c1", "video": "1", "cancel": "0"}, m["data"]
assert m["android"]["priority"] == "high"
cfg = relay.Config()
assert not relay.FCMSender(cfg).configured, "ohne Schlüsseldatei nicht eingerichtet"

# Outbox: FCM-Auftrag von telrise (gehaltenes Gespraech) geht an FCMSender, nicht an APNs
import asyncio, json, time
from pathlib import Path


class FakeFCM:
    configured = True
    sent = []

    async def send(self, token, project, data):
        self.sent.append((token, project, data))
        return 200, "{}"


class FakeAPNs:
    configured = False


box = Path(cfg.data_dir) / "outbox"
box.mkdir(parents=True, exist_ok=True)
(box / "1.json").write_text(json.dumps({"time": time.time(), "provider": "fcm", "token": "tok:9",
                                        "data": {"type": "held", "callId": "c9"}}))
fake = FakeFCM()


async def run_once():
    t = asyncio.create_task(relay.outbox_loop(cfg, FakeAPNs(), every=0.01, fcm=fake))
    await asyncio.sleep(0.2)
    t.cancel()

asyncio.run(run_once())
assert fake.sent == [("tok:9", cfg.fcm_project, {"type": "held", "callId": "c9"})], fake.sent
assert not list(box.glob("*.json")), "Auftrag geloescht"
print("ALLE FCM-TESTS OK")
