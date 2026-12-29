"""Besetztanzeige: Kalender abrufen (ICS, CalDAV, Fehlertexte, Geheimnisse).
Start: tests/run.sh test_kalender_abruf"""
import contextlib, io, json, logging, os, sys, tempfile, time, threading
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["TZ"] = "Europe/Berlin"
os.environ.pop("KALENDER_HTTP_ERLAUBT", None)
import requests
import db as DB
import geheim
import kalender as K
import praesenz as P


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


T0 = 1_800_000_000.0
GEHEIM_TITEL = "Geheimer Titel XY"
URL = "https://kal.example.org/pfad/privat-abc123.ics"
KENNWORT = "sehr-geheim-777"


_uid = [0]


def ics(*termine):
    ev = ""
    for i, (a, b) in enumerate(termine):
        f = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        _uid[0] += 1
        ev += ("BEGIN:VEVENT\r\nUID:u%d\r\nDTSTART:%s\r\nDTEND:%s\r\nSUMMARY:%s\r\nEND:VEVENT\r\n"
               % (_uid[0], f(a), f(b), GEHEIM_TITEL))
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//t//DE\r\n" + ev + "END:VCALENDAR\r\n").encode()


class Antwort:
    def __init__(self, code=200, content=b""):
        self.status_code, self.content = code, content


class Fake:
    def __init__(self, antwort=None, fehler=None, schlaf=0.0):
        self.antwort, self.fehler, self.schlaf = antwort, fehler, schlaf
        self.aufrufe = []

    def _ein(self, art, url, **kw):
        self.aufrufe.append((art, url, kw))
        if self.schlaf:
            time.sleep(self.schlaf)
        if self.fehler:
            raise self.fehler
        return self.antwort

    def get(self, url, **kw):
        return self._ein("GET", url, **kw)

    def request(self, methode, url, **kw):
        return self._ein(methode, url, **kw)


def neu(http):
    d = Path(tempfile.mkdtemp())
    p = P.Praesenz(DB.open_db(d), lambda: [{"number": "21", "name": "A"}, {"number": "22", "name": "B"}],
                   geheim.Geheim(d / "anlage.key"), uhr=lambda: T0)
    p.http = http
    p.quelle_status("ami", True)
    return p, d


def mitlesen(f):
    """Ausgabe auf stdout und Protokoll während f()."""
    puf = io.StringIO()
    h = logging.StreamHandler(puf)
    h.setLevel(logging.DEBUG)
    wurzel = logging.getLogger()
    alt = wurzel.level
    wurzel.addHandler(h)
    wurzel.setLevel(logging.DEBUG)
    try:
        with contextlib.redirect_stdout(puf), contextlib.redirect_stderr(puf):
            r = f()
    finally:
        wurzel.removeHandler(h)
        wurzel.setLevel(alt)
    return r, puf.getvalue()


def test_ics_ok():
    p, _ = neu(Fake(Antwort(200, ics((T0 - 600, T0 + 1800)))))
    r = p.kalender_quelle_neu("22", "ics", URL, "", "")
    check(r["status"] == "ok" and r["art"] == "ics" and r["host"] == "kal.example.org", "Status ok, Host")
    check(p.zustand("22") == ("termin", T0 + 1800), "Termin gesetzt")
    s = p.kalender_status("22")[0]
    check(s["ok"] and s["fehler"] == "" and s["stand"] == T0, "Status ok")
    kw = p.http.aufrufe[0][2]
    check(kw["timeout"] == 15, "Zeitlimit 15 s")


def test_caldav_report():
    def teil(a, b):
        return ("<d:response><d:propstat><d:prop><c:calendar-data>%s</c:calendar-data></d:prop></d:propstat></d:response>"
                % ics((a, b)).decode().replace("&", "&amp;"))
    xml = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
           + teil(T0 - 600, T0 + 600) + teil(T0 + 600, T0 + 1200) + "</d:multistatus>").encode()
    f = Fake(Antwort(207, xml))
    p, _ = neu(f)
    r = p.kalender_quelle_neu("22", "caldav", "https://dav.example.org/cal/", "anna", KENNWORT)
    check(r["status"] == "ok" and r["kennwort_gesetzt"] and r["benutzer"] == "anna", "caldav ok")
    art, url, kw = f.aufrufe[0]
    check(art == "REPORT" and url == "https://dav.example.org/cal/", "REPORT an die URL")
    check(kw["headers"]["Depth"] == "1", "Depth 1")
    check(kw["auth"] == ("anna", KENNWORT), "Basic-Auth")
    body = kw["data"].decode()
    check("time-range" in body and "calendar-query" in body, "time-range im Body")
    check(p.zustand("22") == ("termin", T0 + 1200), "beide Termine zählen (nahtlos)")


def test_fehlertexte():
    faelle = [(Fake(Antwort(401)), "Anmeldung abgelehnt (401)"),
              (Fake(Antwort(404)), "Nicht gefunden (404)"),
              (Fake(fehler=requests.Timeout()), "Zeitüberschreitung"),
              (Fake(Antwort(200, b"<html><body>Login</body></html>")), "Kein Kalender"),
              (Fake(Antwort(500)), "Fehler 500")]
    for http, text in faelle:
        p, _ = neu(http)
        p.kalender_intervalle("22", "alt", [(T0 - 60, T0 + 60)])
        check(p.zustand("22")[0] == "termin", "vorher im Termin")
        r = p.kalender_quelle_neu("22", "ics", URL, "", "")
        check(r["status"] == text, "Fehlertext: " + text)
        s = p.kalender_status("22")[0]
        check(not s["ok"] and s["fehler"] == text, "Status enthält Fehler")
        p.kalender_weg("22", "alt")
        check(p.zustand("22")[0] == "frei", "danach ohne termin")


def test_fehler_loescht_intervalle():
    f = Fake(Antwort(200, ics((T0 - 600, T0 + 1800))))
    p, _ = neu(f)
    q = p.kalender_quelle_neu("22", "ics", URL, "", "")
    check(p.zustand("22")[0] == "termin", "erst im Termin")
    f.antwort = Antwort(404)
    qd = p._doc()["anschluesse"]["22"]["kalender"]["quellen"][0]
    p._kalender_abruf("22", qd)
    check(p.zustand("22")[0] == "frei", "nach Fehler nicht im Termin")


class Strom:
    """Antwort mit iter_content; `stuecke` wird lazy erzeugt, `geschlossen` merkt close()."""
    status_code = 200

    def __init__(self, erzeuger):
        self.erzeuger, self.geschlossen, self.gelesen = erzeuger, False, 0

    def iter_content(self, chunk_size=1):
        for s in self.erzeuger():
            self.gelesen += 1
            yield s

    def close(self):
        self.geschlossen = True


def test_gesamtfrist_und_groesse():
    uhr = [0.0]
    K._uhr = lambda: uhr[0]
    try:
        # tröpfelt: jedes Stück kostet 1 s, nie ein Socket-Timeout
        def tropf():
            while True:
                uhr[0] += 1.0
                yield b"BEGIN:VCALENDAR\r\n"
        s = Strom(tropf)
        p, _ = neu(Fake(s))
        r = p.kalender_quelle_neu("22", "ics", URL, "", "")
        check(r["status"] == "Zeitüberschreitung", "Gesamtfrist erzwungen")
        check(s.gelesen <= 17 and s.geschlossen, "vor dem Ende abgebrochen, Antwort geschlossen (%d)" % s.gelesen)
        check(not p._kal_laeuft, "kein Platz belegt")
        # zu groß
        uhr[0] = 0.0
        def gross():
            while True:
                yield b"x" * (4 * 1024 * 1024)
        s = Strom(gross)
        p, _ = neu(Fake(s))
        r = p.kalender_quelle_neu("22", "ics", URL, "", "")
        check(r["status"] == "Kalender zu groß", "Größe begrenzt")
        check(s.gelesen <= 6 and s.geschlossen, "vor dem Ende abgebrochen (%d)" % s.gelesen)
        # normal mit Strom
        uhr[0] = 0.0
        s = Strom(lambda: iter([ics((T0 - 600, T0 + 600))]))
        p, _ = neu(Fake(s))
        check(p.kalender_quelle_neu("22", "ics", URL, "", "")["status"] == "ok" and s.geschlossen, "Strom ok")
        kw = p.http.aufrufe[0][2]
        check(kw.get("stream") is True, "stream=True")
    finally:
        K._uhr = time.monotonic


def _server(verhalten, tls=False):
    """Lokaler Socket-Server auf 127.0.0.1; verhalten(conn) läuft je Verbindung. Gibt (port, stop) zurück."""
    import socket
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    ende = threading.Event()
    ctx = None
    if tls:
        import ssl
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "daten", "kalender")
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(os.path.join(d, "test-tls.pem"), os.path.join(d, "test-tls.key"))

    def lauf():
        srv.settimeout(0.2)
        while not ende.is_set():
            try:
                c, _ = srv.accept()
            except OSError:
                continue

            def bedienen(c=c):
                try:
                    if ctx:
                        c.settimeout(5)
                        c = ctx.wrap_socket(c, server_side=True)
                        c.settimeout(None)
                    c.recv(65536)
                    verhalten(c, ende)
                except OSError:
                    pass
                finally:
                    c.close()
            threading.Thread(target=bedienen, daemon=True).start()
    threading.Thread(target=lauf, daemon=True).start()

    def stop():
        ende.set()
        srv.close()
    return srv.getsockname()[1], stop


def test_echter_server_gesamtfrist():
    def tropf_body(c, ende):
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/calendar\r\n\r\n")
        while not ende.is_set():
            c.sendall(b"B")
            time.sleep(0.3)

    def tropf_header(c, ende):
        while not ende.is_set():
            c.sendall(b"H")
            time.sleep(0.3)

    alt = K.ABRUF_ZEITLIMIT
    K.ABRUF_ZEITLIMIT = 1
    base = threading.active_count()
    os.environ["KALENDER_HTTP_ERLAUBT"] = "1"       # der Testserver steht auf 127.0.0.1
    try:
        for name, v, tls in (("Body", tropf_body, False), ("Header", tropf_header, False),
                             ("HTTPS-Body", tropf_body, True), ("HTTPS-Header", tropf_header, True)):
            port, stop = _server(v, tls)
            try:
                t = time.time()
                try:
                    K.holen({"art": "ics"}, "%s://127.0.0.1:%d/x.ics" % ("https" if tls else "http", port),
                            "", 0, 1, verify=False)
                    check(False, "Fehler erwartet")
                except K.KalenderFehler as e:
                    dauer = time.time() - t
                    check(str(e) == "Zeitüberschreitung", "tröpfelnde %s: Zeitüberschreitung" % name)
                    check(dauer < 2.0, "tröpfelnde %s: nach %.1f s zurück (Frist 1 s)" % (name, dauer))
            finally:
                stop()
        time.sleep(0.5)
        check(threading.active_count() <= base + 1, "kein Thread bleibt hängen")
    finally:
        K.ABRUF_ZEITLIMIT = alt
        os.environ.pop("KALENDER_HTTP_ERLAUBT", None)


def test_echter_server_ok():
    ics_b = ics((T0 - 600, T0 + 600))

    def gut(c, ende):
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(ics_b) + ics_b)
    port, stop = _server(gut)
    try:
        # Ziele auf dem Server selbst, im Docker-Netz, Link-Local und Metadaten sind gesperrt, das LAN nicht
        for ziel in ("http://127.0.0.1:%d/x.ics" % port, "http://localhost:%d/x.ics" % port, "https://169.254.169.254/x",
                     "https://172.17.0.1/x", "https://[::1]/x", "https://[::ffff:127.0.0.1]/x", "https://10.99.0.1:8091/x"):
            try:
                K.holen({"art": "ics"}, ziel, "", 0, 1)
                check(False, "gesperrtes Ziel erwartet: %s" % ziel)
            except K.KalenderFehler as e:
                check(str(e) == K.NICHT_ERLAUBT, "gesperrtes Ziel %s: %s" % (ziel.split("/")[2], e))
        check(not K.ziel_gesperrt("192.168.1.20") and not K.ziel_gesperrt("10.0.0.5") and not K.ziel_gesperrt("93.184.216.34"),
              "LAN und Internet bleiben erlaubt")
        os.environ["KALENDER_HTTP_ERLAUBT"] = "1"
        try:
            r = K.holen({"art": "ics"}, "http://127.0.0.1:%d/x.ics" % port, "", 0, 1)
        finally:
            del os.environ["KALENDER_HTTP_ERLAUBT"]
        check(r == ics_b, "normaler Abruf gegen echten Server")
    finally:
        stop()


def test_langsam_blockiert_nicht():
    p, _ = neu(Fake(Antwort(200, ics((T0 - 600, T0 + 1800)))))
    p.kalender_quelle_neu("22", "ics", URL, "", "")
    p.http = Fake(Antwort(200, ics()), schlaf=2.0)
    p._kal_faellig.clear()
    p._kal_faellig[("22", p.kalender_status("22")[0]["id"])] = 0.0
    t = time.time()
    fut = p.kalender_lauf()
    check(len(fut) == 1 and time.time() - t < 0.2, "Lauf kehrt sofort zurück")
    t = time.time()
    p.liste("21")
    p.zustand("22")
    check(time.time() - t < 0.2, "liste() wartet nicht")
    for f in fut:
        f.result(10)
    check(p.zustand("22")[0] == "frei", "danach Ergebnis übernommen")


def test_parallel_hoechstens_vier():
    class Zaehl(Fake):
        def __init__(self):
            super().__init__(Antwort(200, ics()))
            self.jetzt = self.max = 0
            self.l = threading.Lock()

        def get(self, url, **kw):
            with self.l:
                self.jetzt += 1
                self.max = max(self.max, self.jetzt)
            time.sleep(0.2)
            with self.l:
                self.jetzt -= 1
            return self.antwort
    z = Zaehl()
    p, _ = neu(z)
    p.http = Fake(Antwort(200, ics()))
    for i in range(7):
        p.kalender_quelle_neu("22", "ics", URL + str(i), "", "")
    p.http = z
    for s in list(p._kal_faellig):
        p._kal_faellig[s] = 0.0
    for f in p.kalender_lauf():
        f.result(10)
    check(1 < z.max <= 4, "höchstens 4 gleichzeitig (%d)" % z.max)


def test_takt_versatz():
    p, _ = neu(Fake(Antwort(200, ics())))
    p.kalender_quelle_neu("22", "ics", URL, "", "")
    f = list(p._kal_faellig.values())[0]
    check(T0 + 300 <= f <= T0 + 360, "nächster Abruf in 300 bis 360 s")


def test_geheim():
    d = None
    p, d = neu(Fake(Antwort(200, ics())))
    r = p.kalender_quelle_neu("22", "caldav", "https://dav.example.org/geheimpfad/", "anna", KENNWORT)
    roh = json.dumps(p.db.get("praesenz", {}), ensure_ascii=False)
    check("geheimpfad" not in roh and KENNWORT not in roh, "Dokument ohne Klartext")
    check("geheimpfad" not in json.dumps(r) and KENNWORT not in json.dumps(r), "Rückgabe ohne Klartext")
    s = p.kalender_status("22")[0]
    check(s["host"] == "dav.example.org" and s["kennwort_gesetzt"] is True, "nur Host und gesetzt")
    check("geheimpfad" not in json.dumps(s) and KENNWORT not in json.dumps(s), "Status ohne Klartext")
    q = p.db.get("praesenz", {})["anschluesse"]["22"]["kalender"]["quellen"][0]
    g = geheim.Geheim(d / "anlage.key")
    check(g.auf(q["url"].encode()) == "https://dav.example.org/geheimpfad/", "Token ergibt URL")
    check(g.auf(q["kennwort"].encode()) == KENNWORT, "Token ergibt Kennwort")


def test_nur_https():
    p, _ = neu(Fake(Antwort(200, ics())))
    for u in ("http://kal.example.org/a.ics", "ftp://x/y", "kal.example.org/a.ics"):
        try:
            p.kalender_quelle_neu("22", "ics", u, "", "")
            check(False, "abgelehnt: " + u)
        except ValueError as e:
            check(str(e) == "Nur https-Links.", "abgelehnt: " + u)
    check(p.kalender_status("22") == [], "nichts gespeichert")
    os.environ["KALENDER_HTTP_ERLAUBT"] = "1"
    try:
        r = p.kalender_quelle_neu("22", "ics", "http://127.0.0.1:1/a.ics", "", "")
        check(r["status"] == "ok", "mit Ausnahme erlaubt")
    finally:
        del os.environ["KALENDER_HTTP_ERLAUBT"]
    try:
        p.kalender_quelle_neu("22", "geraet", URL, "", "")
        check(False, "geraet")
    except ValueError as e:
        check(str(e) == "Quelle nicht unterstützt.", "art geraet abgelehnt")


def test_schlagworte():
    p, _ = neu(Fake(Antwort(200, ics())))
    p.setze_schlagworte("22", [" Kunde ", "kunde", "", "Plan"])
    check(p.einstellungen("22")["kalender"]["schlagworte"] == ["Kunde", "Plan"], "getrimmt, ohne Doppelte")
    for schlecht in (["x" * 41], ["w%d" % i for i in range(31)]):
        try:
            p.setze_schlagworte("22", schlecht)
            check(False, "abgelehnt")
        except ValueError:
            check(True, "abgelehnt")
    p.setze_schlagworte("22", ["w%d" % i for i in range(30)])
    check(len(p.einstellungen("22")["kalender"]["schlagworte"]) == 30, "30 erlaubt")
    # Schlagworte wirken beim nächsten Abruf
    p.setze_schlagworte("22", ["gibtsnicht"])
    p.http = Fake(Antwort(200, ics((T0 - 600, T0 + 600))))
    p.kalender_quelle_neu("22", "ics", URL, "", "")
    check(p.zustand("22")[0] == "frei", "Schlagwort ohne Treffer: kein Termin")


class Folge:
    """Antworten der Reihe nach; merkt sich die angefragten URLs"""
    def __init__(self, *antworten):
        self.antworten, self.urls, self.kws = list(antworten), [], []

    def _ein(self, url, kw):
        self.urls.append(url)
        self.kws.append(kw)
        return self.antworten.pop(0)

    def get(self, url, **kw):
        return self._ein(url, kw)

    def request(self, methode, url, **kw):
        return self._ein(url, kw)


def umleitung(ort, code=302):
    a = Antwort(code)
    a.headers = {"Location": ort}
    return a


def test_umleitungen_werden_geprueft():
    gut = Antwort(200, ics((T0 - 600, T0 + 1800)))
    q = {"art": "ics", "benutzer": "u"}
    # https -> https: erlaubt, jede Station einzeln angefragt, Zugang nur beim gleichen Host
    f = Folge(umleitung("https://kal.example.org/neu.ics"), umleitung("https://anders.example.net/x.ics"), gut)
    K.holen(q, URL, "pw", T0 - 3600, T0 + 3600, http=f)
    check(f.urls == [URL, "https://kal.example.org/neu.ics", "https://anders.example.net/x.ics"], "alle Stationen")
    check(all(kw["allow_redirects"] is False for kw in f.kws), "nie automatisch folgen")
    check("auth" in f.kws[1] and "auth" not in f.kws[2], "Zugang geht nicht zu einem anderen Host mit")
    # https -> http: abgelehnt (auch mit KALENDER_HTTP_ERLAUBT)
    for erlaubt in (None, "1"):
        if erlaubt:
            os.environ["KALENDER_HTTP_ERLAUBT"] = "1"
        f = Folge(umleitung("http://kal.example.org/x.ics"), gut)
        try:
            K.holen(q, URL, "", T0, T0 + 1, http=f)
            check(False, "https->http muss scheitern")
        except K.KalenderFehler as e:
            check("Umleitung nicht erlaubt" in str(e) and len(f.urls) == 1, f"https->http abgelehnt ({erlaubt})")
        os.environ.pop("KALENDER_HTTP_ERLAUBT", None)
    # anderes Schema
    f = Folge(umleitung("file:///etc/passwd"), gut)
    try:
        K.holen(q, URL, "", T0, T0 + 1, http=f)
        check(False, "file muss scheitern")
    except K.KalenderFehler as e:
        check("nicht erlaubt" in str(e) and len(f.urls) == 1, "fremdes Schema abgelehnt")
    # ohne Ziel
    f = Folge(umleitung(""), gut)
    try:
        K.holen(q, URL, "", T0, T0 + 1, http=f)
        check(False, "ohne Location muss scheitern")
    except K.KalenderFehler as e:
        check("nicht erlaubt" in str(e), "Umleitung ohne Ziel abgelehnt")
    # höchstens drei
    f = Folge(*[umleitung("https://kal.example.org/%d" % i) for i in range(5)], gut)
    try:
        K.holen(q, URL, "", T0, T0 + 1, http=f)
        check(False, "vier Umleitungen müssen scheitern")
    except K.KalenderFehler as e:
        check("Zu viele" in str(e) and len(f.urls) == 4, "höchstens 3 Umleitungen")
    f = Folge(*[umleitung("https://kal.example.org/%d" % i) for i in range(3)], gut)
    check(b"BEGIN:VCALENDAR" in K.holen(q, URL, "", T0 - 3600, T0 + 3600, http=f), "drei Umleitungen gehen")
    # CalDAV: REPORT behält Methode
    f = Folge(umleitung("https://kal.example.org/dav/", 307), Antwort(200, b"<multistatus xmlns='DAV:'/>"))
    try:
        K.holen({"art": "caldav"}, URL, "", T0, T0 + 1, http=f)
    except K.KalenderFehler:
        pass
    check(len(f.urls) == 2 and "data" in f.kws[1], "REPORT folgt mit Inhalt (307)")


def test_quelle_weg():
    p, _ = neu(Fake(Antwort(200, ics((T0 - 600, T0 + 600)))))
    r = p.kalender_quelle_neu("22", "ics", URL, "", "")
    check(p.zustand("22")[0] == "termin", "Termin da")
    p.kalender_quelle_weg("22", r["id"])
    check(p.zustand("22")[0] == "frei" and p.kalender_status("22") == [], "weg")


def test_kein_titel_im_protokoll():
    for http in (Fake(Antwort(200, ics((T0 - 600, T0 + 600)))), Fake(Antwort(500)),
                 Fake(fehler=requests.Timeout())):
        p, _ = neu(http)
        r, aus = mitlesen(lambda: p.kalender_quelle_neu("22", "ics", URL, "anna", KENNWORT))
        check(GEHEIM_TITEL not in aus and "privat-abc123" not in aus and "/pfad/" not in aus
              and KENNWORT not in aus and "anna" not in aus, "Protokoll ohne Titel, Pfad, Zugang")
        check("kal.example.org" in aus, "Host im Protokoll")


def test_takt_thread():
    p, _ = neu(Fake(Antwort(200, ics())))
    p.kalender_quelle_neu("22", "ics", URL, "", "")
    t = p.kalender_starten()
    check(t.is_alive() and t.daemon, "Thread läuft als Daemon")
    p._kal_stop.set()


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("alle ok")
