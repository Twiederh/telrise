"""Besetztanzeige: ICS-Kalender zu Belegt-Intervallen (reine Auswertung, ohne Netz).

Titel, Ort und Teilnehmer werden nur im Speicher dieser Funktionen gelesen und
nie zurückgegeben, gespeichert oder protokolliert."""
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


class KalenderFehler(Exception):
    """ICS nicht lesbar."""


def _zone():
    try:
        return ZoneInfo(os.environ.get("TZ") or "Europe/Berlin")
    except Exception:
        return ZoneInfo("Europe/Berlin")


def _epoch(dt, zone):
    """Epoch aus datetime; ohne Zeitzone (floating) gilt die Ortszeit. Datum (ganztägig): None."""
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=zone)
        return dt.timestamp()
    return None


def _mails(wert):
    if wert is None:
        return []
    if not isinstance(wert, list):
        wert = [wert]
    return wert


def _abgelehnt(ev, eigene):
    if not eigene:
        return False
    for a in _mails(ev.get("ATTENDEE")):
        params = getattr(a, "params", {}) or {}
        if str(params.get("PARTSTAT", "")).upper() != "DECLINED":
            continue
        adr = a.strip()
        if adr.lower().startswith("mailto:"):
            adr = adr[7:]
        if adr.lower() in eigene:
            return True
    return False


def _tag(d, zone):
    """Beginn (Ortszeit) eines ganztägigen Datums als Epoch."""
    return datetime(d.year, d.month, d.day, tzinfo=zone).timestamp()


def _zaehlt(ev, schlagworte, eigene, ganztags=False):
    """Ganztägige Termine (Geburtstage, Feiertage) zählen nur mit passendem Schlagwort, dann auch als „Frei“
    eingetragen: So legen Kalender ganztägige Termine meist von selbst an."""
    if ganztags and not any(schlagworte or ()):
        return False
    if str(ev.get("STATUS", "")).upper() == "CANCELLED":
        return False
    if not ganztags and str(ev.get("TRANSP", "")).upper() == "TRANSPARENT":
        return False
    if _abgelehnt(ev, eigene):
        return False
    if schlagworte:
        titel = str(ev.get("SUMMARY", "")).lower()
        if not any(s.lower() in titel for s in schlagworte if s):
            return False
    return True


def _zusammenfassen(paare):
    out = []
    for a, b in sorted(paare):
        if out and a <= out[-1][1]:
            if b > out[-1][1]:
                out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


def intervalle(ics, schlagworte, eigene, von, bis):
    """Zählende Termine im Fenster [von, bis] als Epoch-Paare, sortiert, zusammengefasst.
    `eigene`: kleingeschriebene E-Mail-Adressen (für PARTSTAT=DECLINED)."""
    import icalendar
    import recurring_ical_events
    zone = _zone()
    eigene = {e.lower() for e in (eigene or ())}
    try:
        cal = icalendar.Calendar.from_ical(ics)
        if not getattr(cal, "name", "") == "VCALENDAR":
            raise ValueError("kein VCALENDAR")
        events = recurring_ical_events.of(cal).between(
            datetime.fromtimestamp(von, timezone.utc), datetime.fromtimestamp(bis, timezone.utc))
    except Exception as e:
        raise KalenderFehler("Kalender nicht lesbar (%s)" % type(e).__name__) from None
    paare = []
    for ev in events:
        try:
            ds = ev.get("DTSTART")
            if ds is None:
                continue
            ganztags = not isinstance(ds.dt, datetime)
            if not _zaehlt(ev, schlagworte, eigene, ganztags):
                continue
            if ganztags:
                if ev.get("DTEND") is not None:
                    ende = ev["DTEND"].dt
                elif ev.get("DURATION") is not None:
                    ende = ds.dt + ev["DURATION"].dt
                else:
                    ende = ds.dt + timedelta(days=1)
                a, b = _tag(ds.dt, zone), _tag(max(ende, ds.dt + timedelta(days=1)), zone)
                paare.append((a, b))
                continue
            a = _epoch(ds.dt, zone)
            if a is None:
                continue
            if ev.get("DTEND") is not None:
                b = _epoch(ev["DTEND"].dt, zone)
            elif ev.get("DURATION") is not None:
                b = a + ev["DURATION"].dt.total_seconds()
            else:
                b = a
            if b is None or b <= a:
                continue
            paare.append((a, b))
        except Exception:
            continue
    return _zusammenfassen(paare)


AUSWERTEN_ZEITLIMIT = 20


def intervalle_sicher(ics, schlagworte, eigene, von, bis, termine=None):
    """intervalle() in einem eigenen Prozess mit Zeit- und Speichergrenze: Eine Serie im Minutentakt oder ein riesiger
    Kalender (von einem Benutzer oder einem abonnierten Anbieter) beschäftigte telrise sonst minutenlang.
    termine: Liste, die dazu die reservierten Konferenzen bekommt (konferenzen())"""
    einzeln = isinstance(ics, (str, bytes))
    teile = [t.decode("utf-8", "replace") if isinstance(t, bytes) else t for t in ([ics] if einzeln else ics)]
    daten = json.dumps({"ics": teile[0] if einzeln else teile, "schlagworte": list(schlagworte or ()),
                        "eigene": list(eigene or ()), "von": von, "bis": bis})
    try:
        r = subprocess.run([sys.executable, str(Path(__file__).resolve())], input=daten.encode(), stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=AUSWERTEN_ZEITLIMIT, env={**os.environ, "OMP_NUM_THREADS": "1"})
        aus = json.loads(r.stdout)
    except subprocess.TimeoutExpired:
        raise KalenderFehler("Kalender zu umfangreich (Auswertung abgebrochen)") from None
    except (OSError, ValueError):
        raise KalenderFehler("Kalender nicht lesbar (Auswertung gescheitert)") from None
    if "fehler" in aus:
        raise KalenderFehler(aus["fehler"])
    if termine is not None:
        termine += [tuple(p) for p in aus.get("konferenzen") or []]
    return [tuple(p) for p in aus["paare"]]


RE_KONFERENZ = re.compile(r"telrise-konferenz:([0-9a-f]{16})")


def konferenzen(ics, eigene, von, bis):
    """[(Beginn, id)] der Termine mit einer reservierten Konferenz (reservierung.py). Aus dem Text kommt nur die id heraus."""
    import icalendar
    import recurring_ical_events
    zone, eigene = _zone(), {e.lower() for e in (eigene or ())}
    aus = []
    for ev in recurring_ical_events.of(icalendar.Calendar.from_ical(ics)).between(
            datetime.fromtimestamp(von, timezone.utc), datetime.fromtimestamp(bis, timezone.utc)):
        m = RE_KONFERENZ.search(" ".join(str(ev.get(k, "")) for k in ("DESCRIPTION", "LOCATION", "URL")))
        ds = ev.get("DTSTART")
        if m and ds is not None and isinstance(ds.dt, datetime) and _zaehlt(ev, (), eigene):
            aus.append((_epoch(ds.dt, zone), m[1]))
    return aus


def _auswerten():
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (AUSWERTEN_ZEITLIMIT, AUSWERTEN_ZEITLIMIT))
    try:
        resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    except (ValueError, OSError):
        pass
    d = json.load(sys.stdin)
    try:
        aus = {"paare": intervalle(d["ics"], d["schlagworte"], d["eigene"], d["von"], d["bis"])}
        try:
            aus["konferenzen"] = konferenzen(d["ics"], d["eigene"], d["von"], d["bis"])
        except Exception:                    # die Besetztanzeige geht auch ohne
            aus["konferenzen"] = []
    except KalenderFehler as e:
        aus = {"fehler": str(e)}
    json.dump(aus, sys.stdout)


def termin_bis(intervalle_, jetzt):
    """Ende des zusammenhängenden Termins, in dem `jetzt` liegt (Ende exklusiv), sonst None."""
    for a, b in _zusammenfassen(intervalle_):
        if a <= jetzt < b:
            return b
    return None


# ---- Abruf (ICS per GET, CalDAV per REPORT) ---------------------------------
ABRUF_ZEITLIMIT = 15
MAX_BYTES = 20 * 1024 * 1024
_uhr = time.monotonic  # Tests ersetzen die Uhr
_REPORT = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
    '<d:prop><c:calendar-data/></d:prop>'
    '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
    '<c:time-range start="%s" end="%s"/>'
    '</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')


def _utc(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _pruefe_status(r):
    code = getattr(r, "status_code", 0)
    if code in (401, 403):
        raise KalenderFehler("Anmeldung abgelehnt (%d)" % code)
    if code == 404:
        raise KalenderFehler("Nicht gefunden (404)")
    if not 200 <= code < 300:
        raise KalenderFehler("Fehler %s" % code)


def _lesen(r, ende):
    """Body mit Gesamtfrist und Größengrenze lesen (stream), Antwort danach schließen."""
    try:
        if not hasattr(r, "iter_content"):
            teile = [r.content or b""]
            if len(teile[0]) > MAX_BYTES:
                raise KalenderFehler("Kalender zu groß")
            return teile[0]
        teile, gesamt = [], 0
        for stueck in r.iter_content(chunk_size=65536):
            if _uhr() > ende:
                raise KalenderFehler("Zeitüberschreitung")
            gesamt += len(stueck)
            if gesamt > MAX_BYTES:
                raise KalenderFehler("Kalender zu groß")
            teile.append(stueck)
        if _uhr() > ende:
            raise KalenderFehler("Zeitüberschreitung")
        return b"".join(teile)
    finally:
        close = getattr(r, "close", None)
        if close:
            close()


def _caldav_zusammen(*antworten):
    """Alle calendar-data der multistatus-Antworten zu einem VCALENDAR."""
    import re
    import xml.etree.ElementTree as ET
    try:
        wurzeln = [ET.fromstring(x) for x in antworten]
    except ET.ParseError:
        raise KalenderFehler("Kein Kalender") from None
    if any(not w.tag.lower().endswith("multistatus") for w in wurzeln):
        raise KalenderFehler("Kein Kalender")
    teile, gesehen = [], set()
    for el in (x for w in wurzeln for x in w.iter()):
        if not el.tag.endswith("}calendar-data") or not (el.text or "").strip():
            continue
        text = el.text.replace("\r\n", "\n")
        m = re.search(r"BEGIN:VCALENDAR\n(.*)END:VCALENDAR", text, re.S)
        if not m:
            continue
        inner = re.sub(r"^(VERSION|PRODID|CALSCALE|METHOD):.*\n", "", m.group(1), flags=re.M)
        # gleiche Zeitzonendefinitionen nur einmal
        for tz in re.findall(r"BEGIN:VTIMEZONE\n.*?END:VTIMEZONE\n", inner, re.S):
            if tz in gesehen:
                inner = inner.replace(tz, "", 1)
            else:
                gesehen.add(tz)
        teile.append(inner)
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//telrise//Besetztanzeige//DE\r\n"
            + "".join(teile) + "END:VCALENDAR\r\n").replace("\n", "\r\n").replace("\r\r\n", "\r\n").encode()


NICHT_ERLAUBT = "Ziel nicht erlaubt"
# Nie Ziel eines Abrufs: der Server selbst, Link-Local samt Metadaten-Adressen der Cloud-Anbieter, Multicast
_NIE = ("0.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "100.100.100.200/32", "192.0.0.0/24", "224.0.0.0/3",
        "::/127", "fe80::/10", "fd00:ec2::/32", "ff00::/8")


def _gesperrte_netze():
    """Dazu die Netze der Anlage: Docker-Netz (aus den Adressen der Nachbardienste, sonst ganz 172.16/12, solange der Server
    nicht selbst dort steht) und Tunnelnetz der Standort-Proxys. Das übrige LAN bleibt erlaubt (Kalenderserver im Haus)."""
    import ipaddress
    from urllib.parse import urlsplit
    netze = [ipaddress.ip_network(n) for n in _NIE]

    def adresse(text):
        try:
            return ipaddress.ip_address((text or "").strip())
        except ValueError:
            return None
    host = adresse(os.environ.get("HOST_IP") or os.environ.get("VM_HOST_IP") or "")
    docker = ipaddress.ip_network("172.16.0.0/12")
    if host is None or host not in docker:
        netze.append(docker)
    for name in ("TRAEFIK_IP", "VM_AMI_HOST", "SPRACHE_HOST", "KI_RTP_HOST"):
        if (a := adresse(os.environ.get(name, ""))) and a.version == 4:
            netze.append(ipaddress.ip_network(f"{a}/24", strict=False))
    if (a := adresse(urlsplit(os.environ.get("AGENT_URL", "")).hostname or "")) and a.version == 4:
        netze.append(ipaddress.ip_network(f"{a}/24", strict=False))
    try:
        wg = ipaddress.ip_network((os.environ.get("WG_NETZ", "").strip() or "10.99.0") + ".0/24")
        if host is None or host not in wg:
            netze.append(wg)
    except ValueError:
        pass
    return netze


def ziel_gesperrt(ip) -> bool:
    """Darf der Abruf zu dieser Adresse verbinden? Mit KALENDER_HTTP_ERLAUBT=1 (nur Testanlage: Kalender im Docker-Netz) alles."""
    import ipaddress
    if os.environ.get("KALENDER_HTTP_ERLAUBT") == "1":
        return False
    try:
        a = ipaddress.ip_address(str(ip).split("%")[0].strip("[]"))
    except ValueError:
        return False                        # ein Name: geprüft wird die Adresse, zu der verbunden wird
    if a.version == 6 and (a.ipv4_mapped or a.sixtofour):
        a = a.ipv4_mapped or a.sixtofour
    return any(a.version == n.version and a in n for n in _gesperrte_netze())


class _Waechter:
    """Bricht den Abruf nach der Gesamtfrist von außen ab: schließt alle Sockets der Sitzung,
    das blockierende Lesen kehrt dann mit Fehler zurück."""

    def __init__(self, frist):
        import threading
        self.abgelaufen = threading.Event()
        self.socks = []
        self._timer = threading.Timer(frist, self._abbruch)
        self._timer.daemon = True

    def start(self):
        self._timer.start()

    def stop(self):
        self._timer.cancel()

    def _abbruch(self):
        import socket
        self.abgelaufen.set()
        for s in list(self.socks):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _sitzung(waechter, verify=True):
    """Eigene requests-Sitzung, deren Verbindungen der Wächter kennt."""
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

    def merke(basis):
        class C(basis):
            def _new_conn(self):
                # Vor dem Verbinden auflösen und prüfen (sonst verriete die Meldung, ob dort ein Port offen ist), danach
                # die Adresse, zu der wirklich verbunden wurde (ein Name kann beim zweiten Auflösen woandershin zeigen)
                import socket
                if getattr(self, "proxy", None):          # über einen Proxy: Er verbindet, hier ist nur er zu sehen
                    sock = super()._new_conn()
                    waechter.socks.append(sock)
                    if waechter.abgelaufen.is_set():
                        waechter._abbruch()
                    return sock
                try:
                    ziele = {a[4][0] for a in socket.getaddrinfo(self._dns_host, self.port, type=socket.SOCK_STREAM)}
                except (OSError, UnicodeError):
                    ziele = set()
                if any(ziel_gesperrt(z) for z in ziele):
                    raise KalenderFehler(NICHT_ERLAUBT)
                sock = super()._new_conn()  # roher Socket: deckt den Handshake ab
                try:
                    gegen = sock.getpeername()[0]
                except OSError:
                    gegen = ""
                if ziel_gesperrt(gegen):
                    sock.close()
                    raise KalenderFehler(NICHT_ERLAUBT)
                waechter.socks.append(sock)
                if waechter.abgelaufen.is_set():
                    waechter._abbruch()
                return sock

            def connect(self):
                super().connect()
                # TLS-Socket: der rohe Socket ist danach abgelöst (fileno -1)
                if self.sock is not None:
                    waechter.socks.append(self.sock)
                    if waechter.abgelaufen.is_set():
                        waechter._abbruch()
        return C

    class PH(HTTPConnectionPool):
        ConnectionCls = merke(HTTPConnection)

    class PS(HTTPSConnectionPool):
        ConnectionCls = merke(HTTPSConnection)

    klassen = {"http": PH, "https": PS}

    class Adapter(HTTPAdapter):
        def init_poolmanager(self, *a, **kw):
            super().init_poolmanager(*a, **kw)
            self.poolmanager.pool_classes_by_scheme = dict(klassen)

        def proxy_manager_for(self, proxy, **kw):
            m = super().proxy_manager_for(proxy, **kw)
            m.pool_classes_by_scheme = dict(klassen)
            return m

    sess = requests.Session()
    sess.verify = verify
    sess.mount("http://", Adapter())
    sess.mount("https://", Adapter())
    return sess


MAX_UMLEITUNGEN = 3


def _schemata():
    return ("https", "http") if os.environ.get("KALENDER_HTTP_ERLAUBT") == "1" else ("https",)


def _anfrage(http, methode, url, ende, **kw):
    """Eine Anfrage, Umleitungen von Hand: jede Station mit derselben Prüfung wie die Start-URL
    (Schema, Host), kein Wechsel von https auf http, höchstens MAX_UMLEITUNGEN. Beim Wechsel auf einen
    anderen Host gehen die Zugangsdaten nicht mit."""
    from urllib.parse import urljoin, urlsplit
    sp = urlsplit(url)
    host0 = sp.hostname
    for n in range(MAX_UMLEITUNGEN + 1):
        if ziel_gesperrt(urlsplit(url).hostname or ""):      # Adresse im Link; Namen prüft die Verbindung (_sitzung)
            raise KalenderFehler(NICHT_ERLAUBT)
        r = http.request(methode, url, allow_redirects=False, **kw) if methode != "GET" \
            else http.get(url, allow_redirects=False, **kw)
        code = getattr(r, "status_code", 0)
        if code not in (301, 302, 303, 307, 308):
            return r
        ort = (getattr(r, "headers", None) or {}).get("Location") or ""
        close = getattr(r, "close", None)
        if close:
            close()
        if n >= MAX_UMLEITUNGEN:
            raise KalenderFehler("Zu viele Umleitungen")
        neu = urlsplit(urljoin(url, ort))
        if not ort or neu.scheme not in _schemata() or not neu.hostname:
            raise KalenderFehler("Umleitung nicht erlaubt")
        if urlsplit(url).scheme == "https" and neu.scheme != "https":
            raise KalenderFehler("Umleitung nicht erlaubt")
        if neu.hostname != host0:
            kw = dict(kw)
            kw.pop("auth", None)
        if code == 303 and methode != "GET":
            methode = "GET"
            kw = {k: v for k, v in kw.items() if k not in ("data", "headers")}
        url = neu.geturl()
        if _uhr() > ende:
            raise KalenderFehler("Zeitüberschreitung")
    raise KalenderFehler("Zu viele Umleitungen")


MAX_KALENDER = 30
_PROPFIND = ('<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:" '
             'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>%s</d:prop></d:propfind>')


def _konto_adresse(url):
    """Nur der Server ohne Kalender (https://caldav.icloud.com/): Die Kalender sucht telrise selbst."""
    from urllib.parse import urlsplit
    return urlsplit(url).path.rstrip("/") in ("", "/.well-known/caldav")


def _gleicher_betreiber(host, host0):
    """iCloud verweist von caldav.icloud.com auf p12-caldav.icloud.com; dorthin dürfen die Zugangsdaten mit."""
    oben = host0.partition(".")[2]
    return host == host0 or ("." in oben and host.endswith("." + oben))


def _kalender_suchen(http, start, auth, ende, frist):
    """Adressen aller Terminkalender des Kontos (RFC 4791/6764: Konto, Ordner der Kalender, Kalender)."""
    import xml.etree.ElementTree as ET
    from urllib.parse import urljoin, urlsplit
    d, c = "{DAV:}", "{urn:ietf:params:xml:ns:caldav}"
    host0 = urlsplit(start).hostname

    def ziel(basis, href):
        neu = urljoin(basis, (href or "").strip())
        sp = urlsplit(neu)
        if sp.scheme not in _schemata() or (urlsplit(start).scheme == "https" and sp.scheme != "https") \
                or not sp.hostname or not _gleicher_betreiber(sp.hostname, host0):
            raise KalenderFehler("Umleitung nicht erlaubt")
        return neu

    def propfind(url, felder, tiefe):
        r = _anfrage(http, "PROPFIND", url, ende, data=(_PROPFIND % felder).encode(),
                     headers={"Depth": tiefe, "Content-Type": "application/xml; charset=utf-8"},
                     auth=auth, timeout=frist, stream=True)
        _pruefe_status(r)
        try:
            return ET.fromstring(_lesen(r, ende))
        except ET.ParseError:
            raise KalenderFehler("Keine Kalender gefunden") from None

    def verweis(wurzel, feld):
        el = wurzel.find(f".//{feld}/{d}href")
        if el is None or not (el.text or "").strip():
            raise KalenderFehler("Keine Kalender gefunden")
        return el.text

    konto = ziel(start, verweis(propfind(start, "<d:current-user-principal/>", "0"), d + "current-user-principal"))
    ordner = ziel(konto, verweis(propfind(konto, "<c:calendar-home-set/>", "0"), c + "calendar-home-set"))
    liste = []
    for a in propfind(ordner, "<d:resourcetype/><c:supported-calendar-component-set/>", "1").iter(d + "response"):
        if a.find(f".//{d}resourcetype/{c}calendar") is None:
            continue
        arten = {(x.get("name") or "").upper() for x in a.iter(c + "comp")}
        if arten and "VEVENT" not in arten:      # Erinnerungen
            continue
        liste.append(ziel(ordner, a.findtext(d + "href")))
    if not liste:
        raise KalenderFehler("Keine Kalender gefunden")
    return liste[:MAX_KALENDER]


def holen(quelle, klartext_url, kennwort, von, bis, http=None, verify=True):
    """Ruft den Kalender ab und gibt ICS-Bytes zurück. Fehler: KalenderFehler mit kurzem Text
    (ohne URL, Benutzer oder Kennwort). Ohne `http` gilt die Gesamtfrist ABRUF_ZEITLIMIT ab
    dem Verbindungsaufbau (`verify` nur für Tests abschaltbar), auch bei tröpfelnden Headern oder Daten (Wächter schließt die Sockets)."""
    import requests
    frist = ABRUF_ZEITLIMIT
    ende = _uhr() + frist
    wd = sess = None
    if http is None:
        wd = _Waechter(frist)
        sess = http = _sitzung(wd, verify)
        wd.start()
    auth = (quelle.get("benutzer") or "", kennwort or "") if quelle.get("benutzer") else None

    def zu_spaet():
        if wd is not None and wd.abgelaufen.is_set():
            raise KalenderFehler("Zeitüberschreitung")
    try:
        if quelle.get("art") == "caldav":
            # Scheitert einer der gefundenen Kalender, gilt der ganze Abruf als gescheitert (sonst fehlten Termine still)
            urls = _kalender_suchen(http, klartext_url, auth, ende, frist) if _konto_adresse(klartext_url) \
                else [klartext_url]
            antworten = []
            for u in urls:
                r = _anfrage(http, "REPORT", u, ende, data=(_REPORT % (_utc(von), _utc(bis))).encode(),
                             headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
                             auth=auth, timeout=frist, stream=True)
                _pruefe_status(r)
                antworten.append(_lesen(r, ende))
                zu_spaet()
            return _caldav_zusammen(*antworten)
        r = _anfrage(http, "GET", klartext_url, ende, auth=auth, timeout=frist, stream=True)
        _pruefe_status(r)
        inhalt = _lesen(r, ende)
        zu_spaet()
        if b"BEGIN:VCALENDAR" not in inhalt:
            raise KalenderFehler("Kein Kalender")
        return inhalt
    except KalenderFehler:
        raise
    except requests.Timeout:
        raise KalenderFehler("Zeitüberschreitung") from None
    except (requests.RequestException, OSError):
        if wd is not None and wd.abgelaufen.is_set():
            raise KalenderFehler("Zeitüberschreitung") from None
        raise KalenderFehler("Nicht erreichbar") from None
    finally:
        if wd is not None:
            wd.stop()
        if sess is not None:
            sess.close()


if __name__ == "__main__":
    _auswerten()
