#!/usr/bin/env python3
"""Fehlversuche für fail2ban: Zählweise, telrise (welche Antworten zählen), Übergabe an den Rand-Proxy."""
import importlib
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
tmp = Path(tempfile.mkdtemp())
os.environ.update(PHONEAPP_DATA_DIR=str(tmp), TRAEFIK_IP="172.30.0.14", HOST_IP="192.168.10.5", WG_DATA=str(tmp / "wg"),
                  VERWALTUNG_NETZE="")


def check(ok, text):
    print(("ok   " if ok else "FEHLER ") + text)
    if not ok:
        sys.exit(1)


from fehlversuche import Fehlversuche  # noqa: E402
f = Fehlversuche(tmp / "x.log")
check(f.melden("g", "203.0.113.7", "a") and not f.melden("g", "203.0.113.7", "a"), "gleicher Schlüssel zählt einmal")
check(f.melden("g", "203.0.113.7", "b") and f.melden("g", "::ffff:203.0.113.8", "a"), "anderer Schlüssel, andere Adresse")
check(not f.melden("g", "kaputt\nF2B: x von 1.1.1.1", "c"), "keine Adresse: nichts geschrieben")
zeilen = (tmp / "x.log").read_text().splitlines()
check(len(zeilen) == 3 and zeilen[-1].endswith("F2B: g von 203.0.113.8"), "Zeilen")
check(f.fuer_rand() == [], "nichts für den Rand")

from flask import Flask, jsonify, request  # noqa: E402
import auth  # noqa: E402
app = Flask(__name__)
(tmp / "cfg").mkdir()
(tmp / "cfg" / "einmal-passwort").write_text("geheim-1")
auth.setup_auth(app, ROOT, einmal_dir=tmp / "cfg")
app.add_url_rule("/client/v1/info", "i", lambda: (jsonify(ok=False), 401))
c = app.test_client()
log = tmp / "f2b-web.log"


def ruf(pfad, ip="203.0.113.9", proto="https", traefik=True, methode="get", **kw):
    h = {"X-Forwarded-For": ip, "X-Forwarded-Proto": proto, **kw.pop("headers", {})}
    return getattr(c, methode)(pfad, headers=h, environ_overrides={"REMOTE_ADDR": "172.30.0.14" if traefik else ip}, **kw)


def anzahl():
    return len(log.read_text().splitlines()) if log.exists() else 0


ruf("/client/v1/info", headers={"Authorization": "Bearer eins"})
ruf("/client/v1/info", headers={"Authorization": "Bearer eins"})
check(anzahl() == 1, "App mit altem Schlüssel zählt einmal")
ruf("/client/v1/info", headers={"Authorization": "Bearer zwei"})
check(anzahl() == 2 and "eins" not in log.read_text(), "anderer Schlüssel zählt, steht nicht in der Datei")
ruf("/client/v1/info", ip="192.168.10.20", headers={"Authorization": "Bearer drei"})
check(anzahl() == 2, "LAN zählt nicht")
ruf("/api/users")
check(anzahl() == 2, "Oberfläche ohne Anmeldung zählt nicht")
from db import open_db  # noqa: E402
import zugriff  # noqa: E402
zugriff.pause = lambda *_: None
open_db(tmp / "cfg").put("zugriff", {"extern": True})
open_db(tmp / "cfg").put("anmeldung", {"totp": "JBSWY3DPEHPK3PXP"})
r = ruf("/auth/local", methode="post", json={"username": "admin", "password": "falsch"})
check(r.status_code == 401 and anzahl() == 3, "falsches Passwort zählt")
r = ruf("/auth/local", methode="post", json={"username": "admin", "password": "geheim-1"})
check(r.status_code == 401 and anzahl() == 3, "Frage nach dem Code zählt nicht")

sys.path.insert(0, str(ROOT / "kamailio"))
abruf = importlib.import_module("standort_abruf")
rd = tmp / "wg" / "rand"
rd.mkdir(parents=True)
g = Fehlversuche(tmp / "y.log")
g.melden("g", "203.0.113.1", "a", rand=True)
g.melden("g", "203.0.113.1", "b", rand=True)
liste = json.loads(json.dumps(g.fuer_rand()))
abruf.fehlversuche_schreiben(liste)
abruf.fehlversuche_schreiben(liste)
abruf.fehlversuche_schreiben([[9**20, "1.1.1.1\nF2B: x von 2.2.2.2"], None, 5])
abruf.fehlversuche_schreiben(None)
check((rd / "f2b-web.log").read_text().count(" von 203.0.113.1\n") == 2
      and len((rd / "f2b-web.log").read_text().splitlines()) == 2, "Rand: jeder Fehlversuch genau einmal")
print("alle Prüfungen bestanden")
