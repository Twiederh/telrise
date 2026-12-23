"""Prüfer „von außen“ für den Ende-zu-Ende-Test der Installation (tests/installation/los.sh): läuft in einem eigenen
Container im äußeren Testnetz (nicht im Server), seine Adresse liegt nicht in VERWALTUNG_NETZE und gilt deshalb als
öffentlich. Nur Standardbibliothek.

  pruefer.py i9     Verwaltung über Traefik gesperrt, /client/v1/ offen, gefälschtes X-Forwarded-For hilft nicht
  pruefer.py i11    Anmeldung von außen mit zweitem Faktor (stdin: JSON von ablaeufe.py mit passwort, totp, schritt)

Umgebung: SERVER (Adresse des Servers).
"""
import base64
import hashlib
import hmac
import http.cookiejar
import json
import os
import ssl
import struct
import sys
import time
import urllib.error
import urllib.request

SERVER = os.environ.get("SERVER", "")      # ablaeufe.py importiert nur totp()
KEIN_TLS_CHECK = ssl.create_default_context()
KEIN_TLS_CHECK.check_hostname = False
KEIN_TLS_CHECK.verify_mode = ssl.CERT_NONE      # vor I10 Traefiks eigenes Zertifikat, danach eins von Pebble


class OhneUmleitung(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def ruf(url, methode="GET", daten=None, kopf=None, oeffner=None):
    """(Status, JSON oder {}); folgt keinen Umleitungen (302 auf /login zählt als Antwort)."""
    oeffner = oeffner or urllib.request.build_opener(OhneUmleitung, urllib.request.HTTPSHandler(context=KEIN_TLS_CHECK))
    r = urllib.request.Request(url, method=methode, data=None if daten is None else json.dumps(daten).encode(),
                               headers={"Content-Type": "application/json", **(kopf or {})})
    try:
        with oeffner.open(r, timeout=20) as a:
            body = a.read()
            status = a.status
    except urllib.error.HTTPError as e:
        body, status = e.read(), e.code
    try:
        return status, json.loads(body or b"{}")
    except ValueError:
        return status, {}


def totp(geheimnis, schritt):
    """RFC 6238 (SHA-1, 6 Ziffern), eigene Umsetzung des Tests, unabhängig von totp.py"""
    k = base64.b32decode(geheimnis + "=" * (-len(geheimnis) % 8))
    h = hmac.new(k, struct.pack(">Q", schritt), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000).zfill(6)


def pruefe(bedingung, text):
    if not bedingung:
        print(f"✗ {text}", flush=True)
        sys.exit(1)


def i9():
    s, _ = ruf(f"https://{SERVER}/")
    pruefe(s == 403, f"I9: https://{SERVER}/ von außen: {s} statt 403")
    s, _ = ruf(f"http://{SERVER}/")
    pruefe(s == 403, f"I9: http://{SERVER}/ von außen: {s} statt 403")
    s, _ = ruf(f"https://{SERVER}/auth/local", "POST", {"username": "admin", "password": "x"})
    pruefe(s == 403, f"I9: Anmeldung über Traefik von außen: {s} statt 403")
    for kopf in ({"X-Forwarded-For": "127.0.0.1"}, {"X-Forwarded-For": "192.168.10.5", "X-Real-Ip": "192.168.10.5"}):
        s, _ = ruf(f"https://{SERVER}/", kopf=kopf)
        pruefe(s == 403, f"I9: gefälschtes {kopf}: {s} statt 403")
    # direkt an telrise (:8080, an Traefik vorbei): X-Forwarded-For übernimmt telrise nur von Traefiks Adresse
    s, d = ruf(f"http://{SERVER}:8080/auth/local", "POST", {"username": "admin", "password": "x"},
               kopf={"X-Forwarded-For": "127.0.0.1", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "localhost"})
    pruefe(s == 403, f"I9: direkt :8080 mit X-Forwarded-For 127.0.0.1: {s} {d} statt 403")
    s, _ = ruf(f"https://{SERVER}/client/v1/info?ext=21")
    pruefe(s in (200, 401), f"I9: /client/v1/info von außen: {s} statt 200/401")
    print(f"✓ I9 von außen: Verwaltung 403 (HTTPS, HTTP, Anmeldung, gefälschtes X-Forwarded-For, auch direkt an :8080), "
          f"/client/v1/info {s}", flush=True)


def i11():
    z = json.load(sys.stdin)
    # Der Code aus dem Zeitschritt des Einrichtens gilt nicht mehr (totp_letzter): auf den nächsten warten
    while int(time.time()) // 30 <= z["schritt"]:
        time.sleep(1)
    url = f"https://{SERVER}/auth/local"
    s, d = ruf(url, "POST", {"username": "admin", "password": z["passwort"]})
    pruefe(s == 401 and d.get("totp") is True, f"I11: ohne Code {s} {d} statt 401 mit totp")
    # direkt an :8080 (an Traefik vorbei, ohne TLS), auch mit gefälschtem X-Forwarded-For/-Proto: von außen nur HTTPS
    s, d = ruf(f"http://{SERVER}:8080/auth/local", "POST", {"username": "admin", "password": z["passwort"]},
               kopf={"X-Forwarded-For": "127.0.0.1", "X-Forwarded-Proto": "https"})
    pruefe(s == 403 and "HTTPS" in d.get("error", ""), f"I11: direkt :8080 mit X-Forwarded-For 127.0.0.1 {s} {d} statt 403 nur HTTPS")
    code = totp(z["totp"], int(time.time()) // 30)
    dose = http.cookiejar.CookieJar()
    oeffner = urllib.request.build_opener(OhneUmleitung, urllib.request.HTTPSHandler(context=KEIN_TLS_CHECK),
                                          urllib.request.HTTPCookieProcessor(dose))
    s, d = ruf(url, "POST", {"username": "admin", "password": z["passwort"], "code": code}, oeffner=oeffner)
    pruefe(s == 200 and d.get("ok"), f"I11: mit Code {s} {d} statt 200")
    keks = [c for c in dose if c.name == "telrise_session"]
    pruefe(keks and keks[0].secure, f"I11: Sitzungs-Cookie über HTTPS ohne Secure ({keks})")
    s, d = ruf(f"https://{SERVER}/api/zugriff", oeffner=oeffner)
    pruefe(s == 200 and d.get("extern") is True, f"I11: API mit der Sitzung von außen {s} {d}")
    # dieselbe Sitzung direkt an :8080 (HTTP): abgelehnt
    s, d = ruf(f"http://{SERVER}:8080/api/zugriff", kopf={"Cookie": f"telrise_session={keks[0].value}"})
    pruefe(s == 403 and "HTTPS" in d.get("error", ""), f"I11: Sitzung von außen direkt an :8080 {s} {d} statt 403")
    s, d = ruf(url, "POST", {"username": "admin", "password": z["passwort"], "code": code})
    pruefe(s == 401 and d.get("totp") is True, f"I11: derselbe Code nochmal {s} {d} statt 401")
    print("✓ I11 von außen: ohne Code 401 (totp), direkt :8080 403 (auch mit X-Forwarded-For 127.0.0.1 und mit Sitzung), "
          "mit Code 200, Cookie Secure, API offen, derselbe Code nochmal 401", flush=True)


if __name__ == "__main__":
    {"i9": i9, "i11": i11}[sys.argv[1]]()
