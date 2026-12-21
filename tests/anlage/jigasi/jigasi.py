#!/usr/bin/env python3
"""Jigasi-Attrappe der Testanlage (Abläufe J): ohne Registrar wie das echte Jigasi, Kamailio kennt es an seiner IP.

Nimmt Anrufe von Kamailio an (Raum aus Jitsi-Conference-Room), schickt dabei einen festen Ton (TON) und hört mit. Ruft
auf Befehl über Kamailio (HOST_IP:CONF_PORT) eine Nummer an ("Telefon einladen"). Steuerung per HTTP auf Port 8099:
  GET  /anrufe              eingegangene Anrufe [{cid, raum, ruri, kopf, zustand}]
  GET  /hoeren/<cid>        Töne, die die Attrappe im Gespräch hört (eingehend oder eigener Ruf)
  POST /ablehnen/<n>        die nächsten n Anrufe mit 486 ablehnen (kein Gastgeber, Warteraum)
  POST /ruf/<nummer>        Nummer anrufen, Ergebnis {cid}
  GET  /ruf/<cid>           {zustand, status}
  POST /refer/<cid>/<nr>    REFER im eigenen Gespräch, Ergebnis {status}
  POST /auflegen            alle Gespräche beenden, Liste leeren
"""
import json
import os
import re
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/anlage")
from sipclient import Phone  # noqa: E402

TON = 0x5B
HOST_IP, CONF_PORT = os.environ["HOST_IP"], int(os.environ.get("CONF_PORT", "5068"))
EIGENE = os.environ["JIGASI_IP"]

p = Phone("jigasi", "jigasi", "", (HOST_IP, CONF_PORT), HOST_IP, EIGENE, 5060, TON)
lock = threading.Lock()
anrufe: list[dict] = []
dialoge: dict = {}
ablehnen = [0]


def annehmen() -> None:
    while True:
        d = p.incoming.get()
        m = d.invite
        eintrag = {"cid": d.call_id, "raum": m.header("jitsi-conference-room"), "ruri": m.start.split()[1],
                   "kopf": {k: v for k, v in m.headers if k.lower().startswith("x-telrise")}, "zustand": "angenommen"}
        with lock:
            dialoge[d.call_id] = d
            if ablehnen[0] > 0:
                ablehnen[0] -= 1
                eintrag["zustand"] = "abgelehnt"
                d.reject(486, "Kein Gastgeber")
            else:
                d.answer()
            anrufe.append(eintrag)
        print(f"Jigasi: {eintrag['zustand']} {eintrag['raum']} ({eintrag['ruri']})", flush=True)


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

    def do_GET(self):
        teile = self.path.strip("/").split("/")
        if teile == ["anrufe"]:
            with lock:
                return self.antwort([{**a, "zustand": "beendet" if a["zustand"] == "angenommen" and dialoge[a["cid"]].state == "ended" else a["zustand"]}
                                     for a in anrufe])
        d = dialoge.get(teile[-1]) if len(teile) == 2 else None
        if d is None:
            return self.antwort({"fehler": "unbekannt"}, 404)
        if teile[0] == "hoeren":
            return self.antwort(sorted(d.hears()))
        if teile[0] == "ruf":
            return self.antwort({"zustand": d.state, "status": d.status})
        self.antwort({"fehler": "unbekannt"}, 404)

    def do_POST(self):
        teile = [urllib.parse.unquote(x) for x in self.path.strip("/").split("/")]
        if teile[0] == "ablehnen" and len(teile) == 2:
            ablehnen[0] = int(teile[1])
            return self.antwort({})
        if teile[0] == "ruf" and len(teile) == 2 and re.fullmatch(r"[0-9*#+a-z]{1,30}", teile[1]):
            d = p.call(teile[1])
            dialoge[d.call_id] = d
            return self.antwort({"cid": d.call_id})
        if teile[0] == "refer" and len(teile) == 3 and teile[1] in dialoge:
            return self.antwort({"status": dialoge[teile[1]].refer(teile[2])})
        if teile == ["auflegen"]:
            with lock:
                for d in dialoge.values():
                    if d.state != "ended":
                        d.hangup()
                dialoge.clear()
                anrufe.clear()
                ablehnen[0] = 0
            return self.antwort({})
        self.antwort({"fehler": "unbekannt"}, 404)


threading.Thread(target=annehmen, daemon=True).start()
print(f"Jigasi-Attrappe auf {EIGENE}:5060, Kamailio {HOST_IP}:{CONF_PORT}", flush=True)
ThreadingHTTPServer((EIGENE, 8099), Steuerung).serve_forever()
