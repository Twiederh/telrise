"""KI-Protokoll (protokoll.py): Einstellung, Zuordnung der Stimmen, Ablauf mit Attrappen, Aufruf von Claude gegen einen Server im Haus"""
import json
import os
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import protokoll as P


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Db:
    def __init__(self):
        self.d = {}

    def get(self, k, s=None):
        return json.loads(json.dumps(self.d.get(k, s)))

    def put(self, k, v):
        self.d[k] = json.loads(json.dumps(v))


class Ami:
    def __init__(self):
        self.a = []

    def command(self, c):
        return "Channel   User Profile\n PJSIP/kamailio-1  adhoc-haus"

    def run(self, *a):
        self.a += a
        return [{"Response": "Success", "Value": "Anna"} for _ in a]


T = Path(tempfile.mkdtemp())
(T / "sounds").mkdir()
(T / "sounds" / f"{P.ANSAGE}.wav").write_bytes(b"x")
an = SimpleNamespace(db=Db(), ami=Ami(), sounds=T / "sounds", sprache=None,
                     geheim=SimpleNamespace(zu=lambda s: s.encode()[::-1], auf=lambda b: b[::-1].decode()),
                     daten=lambda: SimpleNamespace(anschluesse=[{"nummer": "21", "name": "Anna"}], konferenzen=[]))
p = P.Protokolle(an, T / "prot", T)
check("Schlüssel" in p.fehlt(), "ohne Schlüssel nicht bereit")
for b, was in (({"anbieter": "x"}, "Anbieter"), ({"anbieter": "openai"}, "Modell fehlt"), ({"anbieter": "claude", "mail": "a@b"}, "Mail")):
    try:
        p.schreiben(b)
        check(False, was)
    except ValueError:
        check(True, f"abgelehnt: {was}")
p.schreiben({"anbieter": "claude", "schluessel": "geheim-1", "tage": 30})
check(p.schluessel() == "geheim-1" and "geheim-1" not in json.dumps(an.db.d) and p.lesen()["schluessel"]["claude"] is True, "Schlüssel verschlüsselt")
an2 = SimpleNamespace(db=Db(), geheim=an.geheim, sounds=T / "sounds")
p2, k2 = P.Protokolle(an2, T / "prot2", T), P.ki_einstellung.KiEinstellung(an2.db, an2.geheim, T / "sounds")
an2.db.put("ki-empfang", {"schluessel_openai": P.base64.b64encode(an.geheim.zu("sk-ki")).decode()})
check(p2.lesen()["anbieter"] == "openai" and p2.lesen()["schluessel"]["openai"] and p2.schluessel() == "sk-ki", "Schlüssel des KI-Assistenten gilt")
p2.schreiben({"anbieter": "gemini", "modell_id": "m", "schluessel": "g-1"})
check(k2.schluessel("gemini") == "g-1" and k2.schluessel("openai") == "sk-ki", "Schlüssel des Protokolls gilt für den KI-Assistenten")
an2.db.put("ki-empfang", {})
an2.db.put("protokoll", {"anbieter": "gemini", "schluessel_gemini": P.base64.b64encode(an.geheim.zu("alt")).decode()})
check(k2.schluessel("gemini") == "alt" and p2.schluessel() == "alt", "früher getrennt gespeicherter Schlüssel gilt weiter")
check("Abschrift" in p.fehlt(), "ohne whisper nicht bereit")
p.whisper_da = lambda: True
check(p.fehlt() == "", "bereit")

z = P.sprecher([{"start": 0, "ende": 4, "text": "Guten Tag"}, {"start": 5, "ende": 8, "text": "Hallo"}, {"start": 20, "ende": 21, "text": "Rest"}],
               [(0, 3.5, "Anna"), (3, 4, "Bernd"), (5, 9, "Bernd")])
check([x["name"] for x in z] == ["Anna", "Bernd", ""], "Stimmen zugeordnet")
check(P.abschrift_text(z).splitlines()[0] == "[0:00:00] Anna: Guten Tag", "Abschrift")

gesehen = []
P.whisper = lambda url, wav: [{"start": 0.0, "ende": 5.0, "text": "Wir liefern am Freitag."}]
echt, P.zusammenfassen = P.zusammenfassen, lambda *a: gesehen.append(a) or "# Protokoll"
P.time.sleep = lambda s, echt=time.sleep: echt(min(s, 0.01))
p.audio_an("adhoc-21")
check(any(a.get("Action") == "ConfbridgeStartRecord" for a in an.ami.a) and any(a.get("Application") == "Playback" for a in an.ami.a), "Aufnahme und Ansage")
l = p.laeuft["a:adhoc-21"]
(T / f"{l['datei']}-1797888572.wav").write_bytes(b"wav")
p.ereignis({"Event": "ConfbridgeJoin", "Conference": "adhoc-21", "Channel": "PJSIP/leitung-1-2", "CallerIDName": "Kunde"})
p.ereignis({"Event": "ConfbridgeTalking", "Conference": "adhoc-21", "Channel": "PJSIP/leitung-1-2", "TalkingStatus": "on"})
p.ereignis({"Event": "ConfbridgeEnd", "Conference": "adhoc-21"})
for _ in range(300):
    if p.liste() and p.liste()[0]["zustand"] in ("fertig", "fehler"):
        break
    threading.Event().wait(0.02)
d = p.laden(p.liste()[0]["id"])
check(d["zustand"] == "fertig" and d["protokoll"] == "# Protokoll" and d["teilnehmer"] == ["Anna", "Kunde"], f"fertig {d['zustand']} {d['fehler']} {d['teilnehmer']}")
check("Kunde: Wir liefern am Freitag." in gesehen[0][4], "Abschrift mit Namen an das Modell")
check(not list(T.glob("prot-*.wav")), "Tonaufnahme gelöscht")
check(oct((T / "prot" / f"{d['id']}.json").stat().st_mode)[-3:] == "600", "Datei 0600")
check(p.laden("../../x") is None, "keine fremden Pfade")


# Claude: echter Aufruf des SDK gegen einen Server hier
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        H.kopf, H.b = dict(self.headers), json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ev = [("message_start", {"message": {"id": "m", "type": "message", "role": "assistant", "content": [], "model": H.b["model"],
                                             "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 0}}}),
              ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
              ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": "# Ergebnis"}}), ("content_block_stop", {"index": 0}),
              ("message_delta", {"delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 3}}), ("message_stop", {})]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for n, w in ev:
            self.wfile.write(f"event: {n}\ndata: {json.dumps({'type': n, **w})}\n\n".encode())


s = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=s.serve_forever, daemon=True).start()
os.environ["ANTHROPIC_BASE_URL"] = f"http://127.0.0.1:{s.server_port}"
check(echt("claude", "", "sk-test", "System", "Text") == "# Ergebnis", "Claude: Antwort gelesen")
check(H.b["model"] == "claude-opus-5-5" and H.b["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in H.kopf.get("anthropic-beta", ""),
      "Claude: Modell und Fallback")
print("alle ok")
