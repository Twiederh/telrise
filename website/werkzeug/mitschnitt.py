#!/usr/bin/env python3
"""Proxy vor einer lokalen Telrise-Instanz, der alle GET-Antworten unter /api/ als JSON mitschreibt.

Damit entstehen die Demo-Daten: Oberfläche über den Proxy öffnen, alle Tabs durchklicken, dann liegt
in der Ausgabedatei je Pfad (mit Query) die Antwort. Aufruf:
  python3 mitschnitt.py <ziel, z. B. http://127.0.0.1:18080> <port> <ausgabe.json> [benutzer:kennwort]
"""
import base64
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ZIEL, PORT, AUSGABE = sys.argv[1].rstrip("/"), int(sys.argv[2]), sys.argv[3]
# optional: Benutzer:Kennwort für TELRISE_WEB_USER/-PASS (Benutzerseite /me mit einem Demo-Benutzer)
AUTH = base64.b64encode(sys.argv[4].encode()).decode() if len(sys.argv) > 4 else ""
sperre = threading.Lock()
try:
    with open(AUSGABE) as f:
        daten = json.load(f)
except (OSError, ValueError):
    daten = {}


class Proxy(BaseHTTPRequestHandler):
    def _weiter(self):
        laenge = int(self.headers.get("Content-Length") or 0)
        rumpf = self.rfile.read(laenge) if laenge else None
        kopf = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "accept-encoding", "connection")}
        if AUTH:
            kopf["Authorization"] = "Basic " + AUTH
        req = urllib.request.Request(ZIEL + self.path, data=rumpf, method=self.command, headers=kopf)
        try:
            r = urllib.request.urlopen(req, timeout=60)
            code, hdr, inhalt = r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            code, hdr, inhalt = e.code, e.headers, e.read()
        if self.command == "GET" and (self.path.startswith("/api/") or self.path.startswith("/client/")) \
                and "json" in (hdr.get("Content-Type") or ""):
            try:
                with sperre:
                    daten[self.path] = {"status": code, "body": json.loads(inhalt)}
                    with open(AUSGABE, "w") as f:
                        json.dump(daten, f, ensure_ascii=False, indent=1, sort_keys=True)
            except ValueError:
                pass
        self.send_response(code)
        for k, v in hdr.items():
            if k.lower() not in ("transfer-encoding", "connection", "content-length"):
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(inhalt)))
        self.end_headers()
        self.wfile.write(inhalt)

    do_GET = do_POST = do_PUT = do_DELETE = _weiter

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("127.0.0.1", PORT), Proxy).serve_forever()
