"""Standort-Proxy „Zentrale verbindet“: Weg durch den Tunnel zu telrise (TUNNEL_WEB_PORT, nur koppeln und daten)"""
import json, os, socket, sys, tempfile, threading, time, urllib.error, urllib.request
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="",
                  NOTRUF_TEST="9110", IMAGE_TAG="abc123")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import anlage_asterisk, telrise, standort_proxy


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
app = telrise.create_app(anlage_asterisk.KeineCme())
c = app.test_client()
P = standort_proxy.TUNNEL_WEB_PORT
TUNNEL = f"http://10.99.0.1:{P}"
TUNNEL_ENV = {"REMOTE_ADDR": "10.99.0.2"}
# Rand-Proxy (R1): Tunneladresse 10.99.0.9, vor der ersten Anfrage angelegt (die Hülle merkt sich die Adresse bis 20 s)
an = app.config["ANLAGE"]
_k = an.db.anlage()
_k.execute("INSERT INTO standort (name, art, proxy, wg_ip) VALUES ('Rand', 'rand', 1, '10.99.0.9')")
_k.commit()
RAND_ENV = {"REMOTE_ADDR": "10.99.0.9"}

check(P == 8091, "Tunnelport 8091 (Aufgabe 1)")

# --- normaler Weg unverändert ---
check(c.get("/api/anlage").status_code == 200, "WEB_PORT: /api/anlage wie bisher")
check(c.get("/api/anlage", headers={"X-Forwarded-Port": str(P), "Host": f"10.99.0.1:{P}"}).status_code == 200,
      "WEB_PORT: Host/X-Forwarded-Port mit Tunnelport ändern nichts")
r = c.get("/client/v1/standort/daten")
check(r.status_code == 401, f"WEB_PORT: daten ohne Token 401 ({r.status_code})")


def tunnel(methode, pfad, **kw):
    return c.open(pfad, method=methode, base_url=TUNNEL, environ_base=TUNNEL_ENV, **kw)


# --- durch den Tunnel nur die zwei Pfade ---
for m, pfad in (("GET", "/api/anlage"), ("GET", "/"), ("GET", "/einrichtung"), ("GET", "/healthz"), ("GET", "/login"),
                ("POST", "/api/auth/local"), ("GET", "/client/v1/info"), ("GET", "/client/v1/standort/daten/"),
                ("GET", "//client/v1/standort/daten"), ("GET", "/client/v1/standort/daten/../../../api/anlage"),
                ("GET", "/client/v1/standort"), ("PUT", "/api/anlage/standort/1"), ("GET", "/hooks/jitsi/lobby"),
                ("GET", "/static/anlage.js")):
    r = tunnel(m, pfad)
    check(r.status_code == 404, f"Tunnel: {m} {pfad} -> 404 ({r.status_code})")
r = tunnel("GET", "/api/anlage", headers={"X-Forwarded-Port": "8080", "Host": "192.168.10.110:8080"})
check(r.status_code == 404, f"Tunnel: gefälschter Host/X-Forwarded-Port hilft nicht ({r.status_code})")

r = tunnel("GET", "/client/v1/standort/daten")
check(r.status_code == 401 and "Token" in r.get_json()["error"], f"Tunnel: daten erreicht die Route ({r.status_code})")
r = tunnel("POST", "/client/v1/standort/koppeln", json={"code": "x" * 22, "wg_pub": "A" * 43 + "="})
check(r.status_code == 403 and r.get_json()["error"] == standort_proxy.CODE_UNGUELTIG,
      f"Tunnel: koppeln erreicht die Route über HTTP ({r.status_code} {r.get_json()})")
# X-Forwarded-For aus dem Tunnel wirkt nicht (die Route sähe sonst eine öffentliche Adresse und verlangte HTTPS)
r = tunnel("GET", "/client/v1/standort/daten", headers={"X-Forwarded-For": "8.8.8.8", "X-Forwarded-Proto": "https"})
check(r.status_code == 401, f"Tunnel: X-Forwarded-* entfernt ({r.status_code} {r.get_json()})")

# VERWALTUNG_NETZE ohne Tunnelnetz: 10.99.0.x gilt als öffentlich; durch den Tunnel trotzdem HTTP (Merkmal der Hülle)
import zugriff
os.environ["VERWALTUNG_NETZE"] = "192.168.10.0/24"
check(zugriff.oeffentlich("10.99.0.2"), "VERWALTUNG_NETZE ohne Tunnelnetz: 10.99.0.2 öffentlich")
r = tunnel("GET", "/client/v1/standort/daten")
check(r.status_code == 401 and "Token" in r.get_json()["error"], f"Tunnel mit VERWALTUNG_NETZE: daten 401 ({r.status_code} {r.get_json()})")
r = tunnel("POST", "/client/v1/standort/koppeln", json={"code": "x" * 22, "wg_pub": "A" * 43 + "="})
check(r.status_code == 403 and r.get_json()["error"] == standort_proxy.CODE_UNGUELTIG,
      f"Tunnel mit VERWALTUNG_NETZE: koppeln CODE_UNGUELTIG ({r.status_code} {r.get_json()})")
# dieselbe Adresse am normalen Port: weiter nur HTTPS; das Merkmal lässt sich nicht von außen setzen
r = c.get("/client/v1/standort/daten", environ_base={"REMOTE_ADDR": "10.99.0.2"})
check(r.status_code == 403 and r.get_json()["error"] == zugriff.NUR_HTTPS, f"WEB_PORT öffentlich: daten nur HTTPS ({r.status_code})")
r = c.get("/client/v1/standort/daten", environ_base={"REMOTE_ADDR": "10.99.0.2", standort_proxy.TUNNEL_MERKMAL: True},
          headers={"Cme-Tunnel": "1"})
check(r.status_code == 403 and r.get_json()["error"] == zugriff.NUR_HTTPS,
      f"WEB_PORT: Merkmal aus der Umgebung des normalen Ports gelöscht ({r.status_code})")
r = c.post("/client/v1/standort/koppeln", json={"code": "x" * 22, "wg_pub": "A" * 43 + "="}, environ_base={"REMOTE_ADDR": "10.99.0.2"})
check(r.status_code == 403 and r.get_json()["error"] == zugriff.NUR_HTTPS, f"WEB_PORT öffentlich: koppeln nur HTTPS ({r.status_code})")
del os.environ["VERWALTUNG_NETZE"]

# --- waitress: zwei Ports, SERVER_PORT kommt vom Socket ---
check(telrise.listen_adressen("0.0.0.0", 8080) == "0.0.0.0:8080", "listen: nur WEB_PORT (Tunnelport hat eigenen Server)")
check(telrise.listen_adressen("::", 8080) == "[::]:8080", "listen IPv6 in Klammern")
check(telrise.WAITRESS_THREADS == 128 and telrise.WAITRESS_VERBINDUNGEN == 1000, "waitress: 128 Threads, 1000 Verbindungen (Long-Polls)")


def frei():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


from waitress.server import create_server


def mini(environ, start_response):
    start_response("200 OK", [("Content-Type", "text/plain")])
    return [b"ok"]


p1, p2 = frei(), frei()
srv = create_server(standort_proxy.TunnelWeg(mini, p2), listen=f"127.0.0.1:{p1} 127.0.0.1:{p2}")
threading.Thread(target=srv.run, daemon=True).start()
time.sleep(0.3)


def holen(port, pfad, kopf=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{pfad}", headers=kopf or {}), timeout=5) as a:
            return a.status
    except urllib.error.HTTPError as e:
        return e.code


check(holen(p1, "/api/anlage") == 200, "waitress: normaler Port lässt alles durch")
check(holen(p2, "/api/anlage") == 404, "waitress: Tunnelport sperrt /api/anlage")
check(holen(p2, "/api/anlage", {"Host": f"127.0.0.1:{p1}", "X-Forwarded-Port": str(p1)}) == 404,
      "waitress: Tunnelport trotz Host/X-Forwarded-Port des normalen Ports")
check(holen(p2, "/client/v1/standort/daten") == 200, "waitress: Tunnelport lässt daten durch")
srv.close()

# Tunnelport mit eigenem waitress-Server (telrise.tunnel_server): X-Forwarded-* kommen bei TunnelWeg an, auch ohne
# Einmal-Modus (hier: TELRISE_WEB_PASS gesetzt, waitress_optionen leer). Der Rand ist hier 127.0.0.1.
import auth
check(auth.waitress_optionen(app.config["AUTH"]) == {}, "Testaufbau: nicht im Einmal-Modus")
gesehen = {}


def merk_app(environ, start_response):
    gesehen.clear()
    gesehen.update({k: v for k, v in environ.items() if isinstance(v, (str, bool))})
    return app.wsgi_app.app(environ, start_response)     # innere App (hinter TunnelWeg)


p3 = frei()
t_srv = telrise.tunnel_server(standort_proxy.TunnelWeg(merk_app, p3, rand_adresse=lambda: "127.0.0.1"), "127.0.0.1", p3)
check(t_srv.adj.threads == telrise.WAITRESS_THREADS, f"Tunnelport: so viele Threads wie WEB_PORT ({t_srv.adj.threads})")
threading.Thread(target=t_srv.run, daemon=True).start()
time.sleep(0.3)
st = holen(p3, "/client/v1/info?ext=21", {"X-Forwarded-For": "1.2.3.4, 203.0.113.7", "X-Forwarded-Proto": "https"})
check(st != 404 and gesehen.get("REMOTE_ADDR") == "203.0.113.7" and gesehen.get("wsgi.url_scheme") == "https"
      and gesehen.get(auth.UEBER_TRAEFIK) is True, f"waitress-Tunnelport: Rand mit XFF erreicht /client/v1/info ({st}, {gesehen.get('REMOTE_ADDR')})")
t_srv.close()
p4 = frei()
t_srv = telrise.tunnel_server(standort_proxy.TunnelWeg(merk_app, p4, rand_adresse=lambda: "10.99.0.9"), "127.0.0.1", p4)
threading.Thread(target=t_srv.run, daemon=True).start()
time.sleep(0.3)
gesehen.clear()
check(holen(p4, "/client/v1/info?ext=21", {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"}) == 404 and not gesehen,
      "waitress-Tunnelport: andere Tunneladresse mit XFF → 404")
holen(p4, "/client/v1/standort/daten", {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https", "Forwarded": "for=1.2.3.4"})
check(gesehen.get("REMOTE_ADDR") == "127.0.0.1" and not any(k.startswith("HTTP_X_FORWARDED") or k == "HTTP_FORWARDED" for k in gesehen)
      and gesehen.get(standort_proxy.TUNNEL_MERKMAL) is True, "waitress-Tunnelport: andere Tunneladresse, X-Forwarded-* entfernt")
t_srv.close()


# =============================================================================================================
# Rand-Proxy: von der Tunneladresse des Rands zusätzlich /client/v1/ und /.well-known/acme-challenge/ mit X-Forwarded-*
import auth
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def rand(methode, pfad, kopf=None, env=None, **kw):
    return c.open(pfad, method=methode, base_url=TUNNEL, environ_base=env or RAND_ENV, headers=kopf or {}, **kw)


XFF = {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"}
r = rand("GET", "/client/v1/info?ext=21", XFF)
check(r.status_code != 404, f"Rand: /client/v1/info mit X-Forwarded-For erreicht die Route ({r.status_code} {r.get_data()[:80]})")
r = tunnel("GET", "/client/v1/info?ext=21", headers=XFF)
check(r.status_code == 404, f"Standort-Adresse: /client/v1/info weiter 404 ({r.status_code})")
for pfad in ("/api/anlage", "/", "/hooks/jitsi/lobby", "/client/v1/../api/anlage", "/client/v1/./info", "//client/v1/info",
             "/client/v1", "/.well-known/acme", "/static/anlage.js"):
    r = rand("GET", pfad, XFF)
    check(r.status_code == 404, f"Rand: {pfad} -> 404 ({r.status_code})")
r = rand("GET", "/client/v1/info?ext=21")
check(r.status_code == 404, f"Rand ohne X-Forwarded-For: wie ein Standort, /client/v1/info 404 ({r.status_code})")
r = rand("GET", "/client/v1/standort/daten")
check(r.status_code == 401, f"Rand ohne X-Forwarded-For: eigener Abruf daten erreicht die Route ({r.status_code})")
r = rand("GET", "/client/v1/info?ext=21", {"X-Forwarded-For": "kaputt", "X-Forwarded-Proto": "https"})
check(r.status_code == 404, f"Rand mit unbrauchbarem X-Forwarded-For: 404 ({r.status_code})")
# lego läuft nicht (kein Zertifikatsauftrag): acme-challenge 404
r = rand("GET", "/.well-known/acme-challenge/abc", {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "http"})
check(r.status_code == 404, f"Rand: acme-challenge ohne lego 404 ({r.status_code})")
# Geräteschlüssel nur über https: über den Rand gilt wie von Traefik UEBER_TRAEFIK + Schema
gesehen_env = []


def merken(environ, start_response):
    gesehen_env.append(dict(environ))
    start_response("200 OK", [("Content-Type", "text/plain")])
    return [b"ok"]


hw = standort_proxy.TunnelWeg(merken, P, rand_adresse=lambda: "10.99.0.9")


def roh(pfad, remote, kopf, methode="GET", hw=hw):
    env = {"REQUEST_METHOD": methode, "PATH_INFO": pfad, "SCRIPT_NAME": "", "QUERY_STRING": "", "SERVER_PORT": str(P),
           "SERVER_NAME": "10.99.0.1", "REMOTE_ADDR": remote, "wsgi.url_scheme": "http", "HTTP_HOST": "sip.example.test"}
    env.update({"HTTP_" + k.upper().replace("-", "_"): v for k, v in kopf.items()})
    status = []
    teile = hw(env, lambda s, h, *a: status.append(s))
    körper = b"".join(teile)
    return status[0], körper


gesehen_env.clear()
st, _ = roh("/client/v1/info", "10.99.0.9", {"X-Forwarded-For": "198.51.100.1, 203.0.113.7", "X-Forwarded-Proto": "https",
                                             "X-Forwarded-Host": "fremd.test", "Forwarded": "for=1.2.3.4"})
e = gesehen_env[-1]
check(st.startswith("200") and e["REMOTE_ADDR"] == "203.0.113.7" and e["wsgi.url_scheme"] == "https",
      f"Rand: Adresse = letzter Eintrag von X-Forwarded-For, Schema https ({st} {e.get('REMOTE_ADDR')} {e.get('wsgi.url_scheme')})")
check(e.get(auth.UEBER_TRAEFIK) is True and e.get(standort_proxy.RAND_MERKMAL) is True
      and standort_proxy.TUNNEL_MERKMAL not in e, "Rand: gilt wie Traefik (UEBER_TRAEFIK), nicht als Tunnel-Merkmal (kein HTTP ohne TLS)")
check(not [k for k in e if k.startswith("HTTP_X_FORWARDED_") or k == "HTTP_FORWARDED"], "Rand: X-Forwarded-* danach entfernt")
roh("/client/v1/info", "10.99.0.9", {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "ftp"})
check(gesehen_env[-1]["wsgi.url_scheme"] == "http", "Rand: unbekanntes Proto gilt als http")
roh("/client/v1/info", "10.99.0.9", {"X-Forwarded-For": "203.0.113.7"})
check(gesehen_env[-1]["wsgi.url_scheme"] == "http", "Rand: ohne Proto http")
n = len(gesehen_env)
st, _ = roh("/client/v1/info", "10.99.0.2", {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"})
check(st.startswith("404") and len(gesehen_env) == n, "Standort-Adresse mit X-Forwarded-For: 404, App nicht aufgerufen")
# kein Rand eingerichtet: alles wie bisher
hw0 = standort_proxy.TunnelWeg(merken, P, rand_adresse=lambda: None)
st, _ = roh("/client/v1/info", "10.99.0.9", {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"}, hw=hw0)
check(st.startswith("404"), "ohne Rand: /client/v1/info durch den Tunnel 404")
# Merkmal von außen nicht setzbar (normaler Port löscht es)
gesehen_env.clear()
env = {"REQUEST_METHOD": "GET", "PATH_INFO": "/x", "SERVER_PORT": "8080", "REMOTE_ADDR": "1.2.3.4", "wsgi.url_scheme": "http",
       standort_proxy.RAND_MERKMAL: True}
hw(env, lambda *a: None)
check(standort_proxy.RAND_MERKMAL not in gesehen_env[-1], "normaler Port: Rand-Merkmal gelöscht")
# _NurVonTraefik (Installation) lässt die Werte der Rand-Hülle stehen
w = auth._NurVonTraefik(merken, "172.31.0.14")
gesehen_env.clear()
w({"REMOTE_ADDR": "203.0.113.7", "wsgi.url_scheme": "https", auth.UEBER_TRAEFIK: True, standort_proxy.RAND_MERKMAL: True,
   "REQUEST_METHOD": "GET", "PATH_INFO": "/client/v1/info"}, lambda *a: None)
check(gesehen_env[-1].get(auth.UEBER_TRAEFIK) is True and gesehen_env[-1]["REMOTE_ADDR"] == "203.0.113.7",
      "_NurVonTraefik: über den Rand bleibt UEBER_TRAEFIK und die Adresse")
gesehen_env.clear()
w({"REMOTE_ADDR": "203.0.113.7", "wsgi.url_scheme": "https", auth.UEBER_TRAEFIK: True, "REQUEST_METHOD": "GET",
   "PATH_INFO": "/client/v1/info"}, lambda *a: None)
check(not gesehen_env[-1].get(auth.UEBER_TRAEFIK), "_NurVonTraefik: ohne Rand-Merkmal weiter gelöscht")

# acme-challenge: an lego (127.0.0.1:<acme>) mit dem Host der CA-Anfrage, nur GET/HEAD
lego = []


class Lego(BaseHTTPRequestHandler):
    def do_GET(self):
        lego.append((self.path, self.headers.get("Host"), self.headers.get("X-Forwarded-For")))
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"tok.schluessel")

    def log_message(self, *a):
        pass


lsrv = ThreadingHTTPServer(("127.0.0.1", 0), Lego)
threading.Thread(target=lsrv.serve_forever, daemon=True).start()
hwa = standort_proxy.TunnelWeg(merken, P, rand_adresse=lambda: "10.99.0.9", acme_port=lsrv.server_port)
st, k = roh("/.well-known/acme-challenge/tok", "10.99.0.9", {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "http"}, hw=hwa)
check(st.startswith("200") and k == b"tok.schluessel" and lego[-1][:2] == ("/.well-known/acme-challenge/tok", "sip.example.test"),
      f"acme-challenge an lego mit Host der Anfrage ({st} {k!r} {lego})")
st, _ = roh("/.well-known/acme-challenge/tok", "10.99.0.9", {"X-Forwarded-For": "203.0.113.7"}, methode="POST", hw=hwa)
check(st.startswith("404"), f"acme-challenge: POST 404 ({st})")
n = len(lego)
st, _ = roh("/.well-known/acme-challenge/tok", "10.99.0.2", {"X-Forwarded-For": "203.0.113.7"}, hw=hwa)
check(st.startswith("404") and len(lego) == n, "acme-challenge von einer Standort-Adresse: 404, lego nicht gefragt")
# ACME-Pfad mit Leer- und Steuerzeichen (dekodiert in PATH_INFO): kein InvalidURL/500, lego sieht ihn kodiert
for schlecht in ("/.well-known/acme-challenge/a b", "/.well-known/acme-challenge/a\r\nX: y", "/.well-known/acme-challenge/a\x00"):
    n = len(lego)
    st, _ = roh(schlecht, "10.99.0.9", {"X-Forwarded-For": "203.0.113.7"}, hw=hwa)
    check(not st.startswith("5") and (len(lego) == n or not any(c in lego[-1][0] for c in " \r\n\x00")),
          f"acme-challenge {schlecht!r}: kein Fehler 500, Pfad kodiert ({st}, {lego[-1:]})")
lsrv.shutdown()
print("alle Prüfungen bestanden")
