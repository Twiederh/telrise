#!/usr/bin/env python3
"""Attrappen der Testanlage für den KI-Assistenten (Abläufe KE), laufen im telrise-Image (websockets).

Agent (WebSocket 9092, Twilio-Format wie ki_bruecke): schickt nach "start" telrise.bereit, dann alle 20 ms einen festen
Ton (TON, μ-law), hört mit und führt das zuletzt gesetzte Skript aus (Werkzeugaufrufe telrise.werkzeug).
Home Assistant (HTTP 8123): GET /api/states/<entität> mit Bearer HA_TOKEN, Zustände aus POST /ha.
Steuerung (HTTP 8097):
  POST /skript      [{"name", "args", "warten": s vor dem Aufruf, "ergebnis": auf das Ergebnis warten (Standard ja)}]
                    gilt für die nächste Verbindung
  GET  /stand       {"verbindungen", "sitzungen": [{"parameter", "konfig", "ergebnisse", "stop", "zu"}]}
  GET  /hoeren      Töne (μ-law-Bytes), die in der letzten Sekunde ankamen
  POST /tot         nimmt keine Verbindungen mehr an; POST /lebt wieder
  POST /ha          {"person.thomas": "home"}
  POST /reset       Skript, Sitzungen und Zustände leeren
"""
import asyncio
import base64
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from websockets.asyncio.server import serve

TON = 0x5B
STILLE = {0xFF, 0x7F}
HA_TOKEN = os.environ.get("HA_TOKEN", "ha-test-token")

lock = threading.Lock()
skript: list = []
sitzungen: list[dict] = []
gehoert: list[tuple[float, int]] = []
ha: dict[str, str] = {}
zustand = {"verbindungen": 0, "server": None, "loop": None}


def log(text: str) -> None:
    print(f"KI-Attrappe: {text}", flush=True)


async def ton_senden(ws, sid: str) -> None:
    nachricht = json.dumps({"event": "media", "streamSid": sid,
                            "media": {"payload": base64.b64encode(bytes([TON]) * 160).decode()}})
    naechstes = time.monotonic()
    while True:
        await ws.send(nachricht)
        naechstes += 0.02
        await asyncio.sleep(max(0.0, naechstes - time.monotonic()))


async def skript_ausfuehren(ws, s: dict, schritte: list) -> None:
    for i, schritt in enumerate(schritte):
        await asyncio.sleep(float(schritt.get("warten", 0.5)))
        wid = f"w{i + 1}"
        s["ergebnisse"].append({"id": wid, "name": schritt["name"], "args": schritt.get("args", {}), "ergebnis": None})
        await ws.send(json.dumps({"event": "telrise.werkzeug", "id": wid, "name": schritt["name"],
                                  "args": schritt.get("args", {})}))
        log(f"Werkzeug {schritt['name']}")
        if schritt.get("ergebnis", True):
            ende = time.monotonic() + 90
            while time.monotonic() < ende and not next(e for e in s["ergebnisse"] if e["id"] == wid)["ergebnis"]:
                await asyncio.sleep(0.1)


async def verbindung(ws) -> None:
    with lock:
        zustand["verbindungen"] += 1
        schritte = list(skript)
        s = {"parameter": {}, "konfig": {}, "ergebnisse": [], "stop": False, "zu": False}
        sitzungen.append(s)
    aufgaben = []
    try:
        async for roh in ws:
            d = json.loads(roh)
            art = d.get("event")
            if art == "start":
                s["parameter"] = d["start"].get("customParameters", {})
                await ws.send(json.dumps({"event": "telrise.bereit"}))
                aufgaben.append(asyncio.create_task(ton_senden(ws, d.get("streamSid", ""))))
                aufgaben.append(asyncio.create_task(skript_ausfuehren(ws, s, schritte)))
                log(f"Sitzung {s['parameter'].get('modus')}")
            elif art == "telrise.konfig":
                s["konfig"] = {k: v for k, v in d.items() if k != "schluessel"} | {"schluessel": bool(d.get("schluessel"))}
            elif art == "media":
                p = base64.b64decode(d["media"]["payload"])
                if len(p) >= 80 and len(set(p)) == 1 and p[0] not in STILLE:
                    with lock:
                        gehoert.append((time.time(), p[0]))
                        del gehoert[:-500]
            elif art == "telrise.ergebnis":
                for e in s["ergebnisse"]:
                    if e["id"] == d.get("id"):
                        e["ergebnis"] = {k: v for k, v in d.items() if k not in ("event", "id")}
                log(f"Ergebnis {d.get('ok')} {d.get('grund', '')}")
            elif art == "stop":
                s["stop"] = True
    except Exception as e:  # noqa: BLE001
        log(f"Verbindung weg ({type(e).__name__})")
    finally:
        s["zu"] = True
        for a in aufgaben:
            a.cancel()


async def ws_starten() -> None:
    zustand["server"] = await serve(verbindung, "0.0.0.0", 9092)


class Steuerung(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def antwort(self, daten, code: int = 200) -> None:
        raw = json.dumps(daten).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def daten(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"null")

    def do_GET(self):
        if self.server.server_port == 8123:
            if self.headers.get("Authorization") != f"Bearer {HA_TOKEN}":
                return self.antwort({"message": "Unauthorized"}, 401)
            ent = self.path.removeprefix("/api/states/")
            with lock:
                st = ha.get(ent)
            if st is None:
                return self.antwort({"message": "Entity not found."}, 404)
            return self.antwort({"entity_id": ent, "state": st})
        with lock:
            if self.path == "/stand":
                return self.antwort({"verbindungen": zustand["verbindungen"], "sitzungen": sitzungen})
            if self.path == "/protokoll":
                return self.antwort({"asr": zustand.get("asr", 0), "frage": zustand.get("frage", "")})
            if self.path == "/hoeren":
                jetzt = time.time()
                return self.antwort(sorted({b for t, b in gehoert if t > jetzt - 1}))
        self.antwort({"fehler": "unbekannt"}, 404)

    def do_POST(self):
        if self.server.server_port == 8123:
            return self.antwort({"fehler": "unbekannt"}, 404)
        loop = zustand["loop"]
        if self.path.startswith("/asr"):                 # whisper (KI-Protokoll, Ablauf PR1): Größe der Datei, zwei feste Sätze
            zustand["asr"] = len(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            return self.antwort({"text": "x", "segments": [{"start": 0.0, "end": 600.0, "text": "Wir liefern am Freitag."}]})
        if self.path == "/v1/chat/completions":          # Sprachmodell im Format von OpenAI
            zustand["frage"] = self.daten()["messages"][-1]["content"]
            return self.antwort({"id": "x", "object": "chat.completion", "created": 0, "model": "test", "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "# Protokoll\nLieferung am Freitag."}}]})
        if self.path == "/skript":
            with lock:
                skript[:] = self.daten()
        elif self.path == "/ha":
            with lock:
                ha.update(self.daten())
        elif self.path == "/reset":
            with lock:
                skript.clear()
                sitzungen.clear()
                gehoert.clear()
                ha.clear()
                zustand["verbindungen"] = 0
        elif self.path == "/tot":
            if zustand["server"] is not None:
                asyncio.run_coroutine_threadsafe(self._schliessen(), loop).result(5)
        elif self.path == "/lebt":
            if zustand["server"] is None:
                asyncio.run_coroutine_threadsafe(ws_starten(), loop).result(5)
        else:
            return self.antwort({"fehler": "unbekannt"}, 404)
        self.antwort({"ok": True})

    @staticmethod
    async def _schliessen():
        s, zustand["server"] = zustand["server"], None
        s.close()
        await s.wait_closed()


async def main() -> None:
    zustand["loop"] = asyncio.get_running_loop()
    await ws_starten()
    for port in (8097, 8123):
        h = ThreadingHTTPServer(("0.0.0.0", port), Steuerung)
        threading.Thread(target=h.serve_forever, daemon=True).start()
    log("bereit (WS 9092, HA 8123, Steuerung 8097)")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
