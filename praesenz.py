"""Besetztanzeige, Kern: Zustand je Anschluss, Einstellungen, Liste für die Apps.

Reiner Kern ohne Netz und ohne Import aus phoneapp. Quellen (AMI, CME, Kamailio,
Kalender) melden hier ihre Kanäle und Termine, die Apps holen `liste()`.
Zustände: frei, klingelt, spricht, gehalten, termin, unbekannt.
Von Terminen wird nur „bis“ gespeichert, nie Titel, Ort oder Teilnehmer.
"""
import copy
import os
import logging
import random
import re
import secrets
import threading
import time
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from typing import Callable
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ZUSTAENDE = ("frei", "klingelt", "spricht", "gehalten", "termin", "unbekannt")
GESPRAECHSZUSTAENDE = ("klingelt", "spricht", "gehalten")
# Kanalwert „unbekannt“: die Quelle ist da, kann für diese Nummer aber nichts sagen (Abo gescheitert o. ä.);
# gilt unter jedem echten Gespräch, vor frei (nie frei) und zeigt einen laufenden Termin als termin
KANALZUSTAENDE = GESPRAECHSZUSTAENDE + ("unbekannt",)
# Quellen, die über Gespräche Auskunft geben (kamailio liefert nur Ergänzungen)
GESPRAECHSQUELLEN = ("ami",)
VORRANG = {"spricht": 3, "gehalten": 2, "klingelt": 1}
NUMMERN_TTL = 60.0
KALENDER_TAKT = 300.0
KALENDER_VERSATZ = 60.0
KALENDER_PARALLEL = 4
log = logging.getLogger("praesenz")


GRUPPE_LANG, GRUPPEN_MAX = 60, 50
TITEL_LANG = 20              # steht in den Apps unter einem Symbol


class Gesperrt(Exception):
    """Der Administrator hat „unsichtbar“ für diese Nummer festgelegt."""


def normal(nr: str) -> str:
    """Wie phoneapp.tail: letzte 8 Ziffern, kürzere unverändert."""
    ziffern = re.sub(r"\D", "", str(nr or ""))
    return ziffern[-8:]


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(os.environ.get("TZ") or "Europe/Berlin")
    except Exception:
        return ZoneInfo("Europe/Berlin")


def _strlist(werte) -> list[str]:
    aus: list[str] = []
    for w in werte or []:
        n = normal(w)
        if n and n not in aus:
            aus.append(n)
    return aus


class Praesenz:
    def __init__(self, db, nummern: Callable[[], list[dict]], geheim, uhr=time.time,
                 heranholen: bool = False, angemeldet: Callable[[], set[str] | None] | None = None):
        self.db = db
        # Nummern mit angemeldetem Gerät (Tischtelefon oder App); None = nicht bekannt, dann gilt die Regel nicht
        self._angemeldet_fn = angemeldet
        self._angemeldet: tuple[float, set[str] | None] | None = None
        self._nummern_fn = nummern
        self.geheim = geheim
        self.uhr = uhr
        self.heranholen = bool(heranholen)
        self.stand = 0
        self.beobachter: list[Callable[[], None]] = []
        self._lock = threading.RLock()
        self._kanaele: dict[tuple[str, str], tuple[str, str]] = {}
        self._da: set[str] = set()  # Gesprächsquellen, die gerade Auskunft geben
        self._termine: dict[str, dict[str, list[tuple[float, float]]]] = {}
        self._nr_cache: list[dict] = []
        self._nr_zeit: float | None = None
        self._nr_lock = threading.Lock()   # nur für Cache und Zeit, nie während des Lesens gehalten
        self._nr_faden: threading.Thread | None = None
        self._schnappschuss: dict | None = None
        self.http = None  # None: requests (Tests setzen einen Fake)
        self._kal_status: dict[tuple[str, str], dict] = {}
        self._konferenzen: dict = {}           # (Nummer, Quelle) -> [(Beginn, id)] reservierter Konferenzen
        self._kal_faellig: dict[tuple[str, str], float] = {}
        self._kal_laeuft: set[tuple[str, str]] = set()
        self._kal_pool = ThreadPoolExecutor(max_workers=KALENDER_PARALLEL, thread_name_prefix="kalender")
        self._kal_stop = threading.Event()
        self._schnappschuss = self._aufnahme()

    # ---- Nummern -----------------------------------------------------
    def _nummern(self) -> list[dict]:
        """Anschlussliste aus dem Zwischenspeicher. Ist er älter als NUMMERN_TTL, liest ein Hintergrundfaden neu
        (nie unter `_lock`, nie im Aufrufer: die Quelle kann SSH zur CME sein); bis dahin gilt der alte Stand.
        Der Zeitstempel wird beim Anstoßen gesetzt, ein Fehler führt also frühestens nach NUMMERN_TTL zu einer
        Wiederholung. Nur das allererste Lesen (`_nr_zeit` None) geschieht gleich."""
        jetzt = self.uhr()
        with self._nr_lock:
            if self._nr_zeit is not None and jetzt - self._nr_zeit < NUMMERN_TTL:
                return self._nr_cache
            if self._nr_faden is not None and self._nr_faden.is_alive():
                return self._nr_cache
            erstes = self._nr_zeit is None
            self._nr_zeit = jetzt
            if not erstes:
                self._nr_faden = threading.Thread(target=self._nr_lesen, name="praesenz-nummern", daemon=True)
                self._nr_faden.start()
                return self._nr_cache
        self._nr_lesen()
        return self._nr_cache

    def _nr_lesen(self) -> None:
        try:
            neu = [dict(n) for n in (self._nummern_fn() or [])]
        except Exception as e:  # noqa: BLE001
            log.warning("Anschlussliste nicht lesbar (%s), alter Stand bleibt", type(e).__name__)
            return
        with self._nr_lock:
            self._nr_cache = neu

    def anschluss_nummern(self) -> set[str]:
        """Normalisierte Nummern aller Anschlüsse (für die Quellen)"""
        return {normal(e.get("number")) for e in self._nummern()}

    def abonnierbar(self, nummer: str) -> bool:
        """Anschluss der Anlage und nicht verborgen (BLF-Tasten der Cisco-Telefone)"""
        n = normal(nummer)
        with self._lock:
            return n in self.anschluss_nummern() and not (self._doc()["admin"].get(n) or {}).get("verborgen")

    # ---- Dokument ----------------------------------------------------
    def _doc(self) -> dict:
        d = self.db.get("praesenz", {})
        if not isinstance(d, dict):
            d = {}
        d.setdefault("anschluesse", {})
        d.setdefault("admin", {})
        return d

    def _anschluss(self, d: dict, nr: str) -> dict:
        a = d["anschluesse"].setdefault(normal(nr), {})
        a.setdefault("unsichtbar", False)
        a.setdefault("aus", [])
        a.setdefault("reihenfolge", [])
        a.setdefault("kalender", {"schlagworte": [], "quellen": []})
        return a

    def _admin(self, d: dict, nr: str) -> dict:
        return d["admin"].get(normal(nr)) or {}

    # ---- Zustand -----------------------------------------------------
    def _termin_bis(self, n: str, jetzt: float) -> float | None:
        iv = sorted(i for liste in self._termine.get(n, {}).values() for i in liste)
        bis = None
        for von, ende in iv:
            if bis is None:
                if von <= jetzt < ende:
                    bis = ende
            elif von <= bis and ende > bis:
                bis = ende  # nahtlos oder überlappend anschließende Termine
        return bis

    def _zustand(self, nummer: str, doc: dict) -> tuple[str, float | None]:
        n = normal(nummer)
        a = doc["anschluesse"].get(n) or {}
        ad = doc["admin"].get(n) or {}
        if a.get("unsichtbar") or ad.get("unsichtbar_fest"):
            return "unbekannt", None
        bis = self._termin_bis(n, self.uhr())
        if not self._da:
            return ("termin", bis) if bis is not None else ("unbekannt", None)
        best = None
        unklar = False
        for (_q, _k), (nr, z) in self._kanaele.items():
            if nr == n and z == "unbekannt":
                unklar = True
            elif nr == n and z in VORRANG and (best is None or VORRANG[z] > VORRANG[best]):
                best = z
        if best:
            return best, None
        if bis is not None:
            return "termin", bis
        if unklar:
            return "unbekannt", None
        # ohne angemeldetes Gerät klingelt dort nichts: nicht „frei“, sondern grau
        geraete = self._geraete()
        if geraete is not None and n not in geraete:
            return "unbekannt", None
        return "frei", None

    def _geraete(self) -> set[str] | None:
        """Nummern mit angemeldetem Gerät, 2 s zwischengespeichert (eine Aufnahme fragt je Anschluss)"""
        if self._angemeldet_fn is None:
            return None
        jetzt = self.uhr()
        if self._angemeldet is None or not 0 <= jetzt - self._angemeldet[0] < 2:
            try:
                self._angemeldet = (jetzt, self._angemeldet_fn())
            except Exception as e:  # noqa: BLE001
                log.warning("Anmeldungen der Geräte nicht lesbar (%s)", type(e).__name__)
                self._angemeldet = (jetzt, None)
        return self._angemeldet[1]

    def geraete_geaendert(self) -> None:
        """Ein Gerät hat sich an- oder abgemeldet"""
        with self._lock:
            self._angemeldet = None
            g = self._pruefen()
        self._melden(g)

    def zustand(self, nummer: str) -> tuple[str, float | None]:
        with self._lock:
            return self._zustand(nummer, self._doc())

    # ---- Änderungen melden -------------------------------------------
    def _aufnahme(self) -> dict:
        doc = self._doc()
        s = {}
        for e in self._nummern():
            n = normal(e.get("number"))
            ad = doc["admin"].get(n) or {}
            s[n] = (e.get("name"), self._zustand(n, doc), bool(ad.get("verborgen")))
        return s

    def _pruefen(self) -> bool:
        """Vergleicht mit dem letzten Stand; True, wenn er sich sichtbar geändert hat."""
        neu = self._aufnahme()
        if neu != self._schnappschuss:
            self._schnappschuss = neu
            self.stand += 1
            return True
        return False

    def _melden(self, geaendert: bool) -> None:
        if geaendert:
            for b in list(self.beobachter):
                try:
                    b()
                except Exception as e:
                    log.warning("Beobachter der Besetztanzeige fehlgeschlagen (%s)", type(e).__name__)

    def tick(self) -> None:
        """Zeit weiterdrehen (Termine enden, Nummern neu lesen); für den Taktgeber."""
        with self._lock:
            g = self._pruefen()
        self._melden(g)

    # ---- Quellen -----------------------------------------------------
    def gespraech(self, quelle: str, nummer: str, kennung: str, zustand: str | None) -> None:
        n = normal(nummer)
        with self._lock:
            if zustand is None:
                self._kanaele.pop((quelle, kennung), None)
            else:
                if zustand not in KANALZUSTAENDE:
                    raise ValueError(f"Unbekannter Zustand: {zustand}")
                self._kanaele[(quelle, kennung)] = (n, zustand)
            g = self._pruefen()
        self._melden(g)

    def quelle_status(self, quelle: str, verfuegbar: bool) -> None:
        with self._lock:
            if verfuegbar:
                if quelle in GESPRAECHSQUELLEN:
                    self._da.add(quelle)
            else:
                self._da.discard(quelle)
                # echte Gespräche sind nach einem Ausfall veraltet; „unbekannt“ (Abo einer Nummer ohne Zustand) bleibt,
                # sonst zeigt die Nummer nach der Rückkehr der Quelle frei
                for k in [k for k in self._kanaele if k[0] == quelle and self._kanaele[k][1] != "unbekannt"]:
                    del self._kanaele[k]
            g = self._pruefen()
        self._melden(g)

    def kalender_intervalle(self, nummer: str, quelle_id: str,
                            intervalle: list[tuple[float, float]]) -> None:
        iv = [(float(a), float(b)) for a, b in intervalle if b > a]
        with self._lock:
            self._termine.setdefault(normal(nummer), {})[quelle_id] = iv
            g = self._pruefen()
        self._melden(g)

    def kalender_weg(self, nummer: str, quelle_id: str) -> None:
        with self._lock:
            self._termine.get(normal(nummer), {}).pop(quelle_id, None)
            g = self._pruefen()
        self._melden(g)

    # ---- Einstellungen -----------------------------------------------
    def einstellungen(self, nummer: str) -> dict:
        with self._lock:
            d = self._doc()
            a = self._anschluss(d, nummer)
            fest = bool(self._admin(d, nummer).get("unsichtbar_fest"))
            return {"unsichtbar": bool(a["unsichtbar"]) or fest, "unsichtbar_fest": fest,
                    "aus": list(a["aus"]), "reihenfolge": list(a["reihenfolge"]),
                    "kalender": copy.deepcopy(a["kalender"])}

    def setze_unsichtbar(self, nummer: str, an: bool) -> None:
        with self._lock:
            d = self._doc()
            if not an and self._admin(d, nummer).get("unsichtbar_fest"):
                raise Gesperrt("Unsichtbar ist vom Administrator festgelegt.")
            self._anschluss(d, nummer)["unsichtbar"] = bool(an)
            self.db.put("praesenz", d)
            g = self._pruefen()
        self._melden(g)

    def setze_auswahl(self, nummer: str, aus: list[str], reihenfolge: list[str]) -> None:
        with self._lock:
            d = self._doc()
            a = self._anschluss(d, nummer)
            a["aus"] = _strlist(aus)
            a["reihenfolge"] = _strlist(reihenfolge)
            self.db.put("praesenz", d)
            g = self._pruefen()
        self._melden(g)

    # Gruppen der Kontaktliste: nur für die eigene Nummer sichtbar, jeder Kollege in höchstens einer. Leere gibt es nicht
    def _gruppen(self, a: dict) -> dict[str, str]:
        """Räumt a["gruppen"] (Namen in ihrer Reihenfolge) nach a["zuordnung"] (Nummer -> Name) auf"""
        z = a.setdefault("zuordnung", {})
        namen = list(dict.fromkeys(z.values()))
        a["gruppen"] = [g for g in a.get("gruppen", []) if g in namen]
        a["gruppen"] += [g for g in namen if g not in a["gruppen"]]
        return z

    def _gruppen_aendern(self, nummer: str, tun) -> None:
        with self._lock:
            d = self._doc()
            a = self._anschluss(d, nummer)
            self._gruppen(a)
            vorher = copy.deepcopy((a["zuordnung"], a["gruppen"]))
            tun(a)
            self._gruppen(a)
            if (a["zuordnung"], a["gruppen"]) == vorher:
                return
            if len(a["gruppen"]) > GRUPPEN_MAX:
                raise ValueError("Höchstens 50 Gruppen.")
            self.db.put("praesenz", d)
            self.stand += 1                  # die anderen Geräte der Nummer laden die Liste neu
        self._melden(True)

    @staticmethod
    def gruppenname(name) -> str:
        return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", str(name or "")).split())[:GRUPPE_LANG].strip()

    def _vorhanden(self, a: dict, name: str) -> str:
        """„team“ meint die Gruppe „Team“, wenn es sie gibt"""
        return next((g for g in a["gruppen"] if g.lower() == name.lower()), name)

    def gruppen(self, nummer: str) -> dict[str, str]:
        """{Nummer (normal): Gruppe}"""
        with self._lock:
            return dict((self._doc()["anschluesse"].get(normal(nummer)) or {}).get("zuordnung") or {})

    def setze_gruppe(self, nummer: str, kollegen: list[str], gruppe: str) -> None:
        """Kollegen in eine Gruppe legen (neu, wenn es sie nicht gibt), leer = in keine"""
        g = self.gruppenname(gruppe)

        def tun(a):
            for n in _strlist(kollegen):
                if g:
                    a["zuordnung"][n] = self._vorhanden(a, g)
                else:
                    a["zuordnung"].pop(n, None)
        self._gruppen_aendern(nummer, tun)

    def gruppe_umbenennen(self, nummer: str, alt: str, neu: str) -> None:
        """Leerer Name löst die Gruppe auf, ein vorhandener legt beide zusammen"""
        g = self.gruppenname(neu)

        def tun(a):
            if alt not in a["gruppen"]:
                return
            ziel = next((x for x in a["gruppen"] if x != alt and x.lower() == g.lower()), g)
            a["zuordnung"] = {n: ziel if x == alt else x for n, x in a["zuordnung"].items() if ziel or x != alt}
            a["gruppen"] = [ziel if x == alt else x for x in a["gruppen"]] if ziel not in a["gruppen"] else a["gruppen"]
        self._gruppen_aendern(nummer, tun)

    def gruppen_ordnen(self, nummer: str, namen: list[str]) -> None:
        def tun(a):
            a["gruppen"] = list(dict.fromkeys([g for g in namen if g in a["gruppen"]] + a["gruppen"]))
        self._gruppen_aendern(nummer, tun)

    def admin(self) -> list[dict]:
        with self._lock:
            d = self._doc()
            out = []
            for e in self._nummern():
                ad = self._admin(d, e.get("number"))
                out.append({"nummer": e.get("number"), "name": e.get("name"),
                            "verborgen": bool(ad.get("verborgen")),
                            "unsichtbar_fest": bool(ad.get("unsichtbar_fest"))})
            return out

    def setze_admin(self, nummer: str, verborgen: bool, unsichtbar_fest: bool) -> None:
        with self._lock:
            d = self._doc()
            n = normal(nummer)
            if verborgen or unsichtbar_fest:
                d["admin"][n] = {"verborgen": bool(verborgen),
                                 "unsichtbar_fest": bool(unsichtbar_fest)}
            else:
                d["admin"].pop(n, None)
            self.db.put("praesenz", d)
            g = self._pruefen()
        self._melden(g)

    def titel(self) -> str:
        """Eigener Name der Liste „Kollegen“ (z. B. „Familie“), leer = der übliche"""
        with self._lock:
            return str(self._doc().get("titel") or "")

    def setze_titel(self, titel: str) -> None:
        with self._lock:
            d = self._doc()
            d["titel"] = self.gruppenname(titel)[:TITEL_LANG].strip()
            self.db.put("praesenz", d)
            self.stand += 1
        self._melden(True)

    def verborgene(self) -> set[str]:
        """Nummern, die in keiner Liste „Kollegen“ stehen"""
        with self._lock:
            return {n for n, ad in self._doc()["admin"].items() if ad.get("verborgen")}

    def setze_verborgen(self, nummer: str, verborgen: bool) -> None:
        """Haken „Verfügbarkeit anzeigen“ am Anschluss; „fest unsichtbar“ bleibt"""
        with self._lock:
            fest = bool(self._admin(self._doc(), nummer).get("unsichtbar_fest"))
            self.setze_admin(nummer, verborgen, fest)

    # ---- Kalender: Quellen, Abruf -------------------------------------
    def _eigene_mails(self, nummer: str) -> set[str]:
        n = normal(nummer)
        try:
            users = (self.db.get("telrise-users", {}) or {}).get("users", {})
            return {k.lower() for k, u in users.items()
                    if "@" in k and any(normal(x) == n for x in (u or {}).get("numbers", []))}
        except Exception:
            return set()

    @staticmethod
    def _kalender_url(url: str) -> tuple[str, str]:
        url = (url or "").strip()
        sp = urlsplit(url)
        erlaubt = ("https", "http") if os.environ.get("KALENDER_HTTP_ERLAUBT") == "1" else ("https",)
        if sp.scheme not in erlaubt:
            raise ValueError("Nur https-Links.")
        if not sp.hostname:
            raise ValueError("Ungültiger Link.")
        return url, sp.hostname

    def kalender_quelle_neu(self, nummer: str, art: str, url: str, benutzer: str = "",
                            kennwort: str = "") -> dict:
        if art == "geraet":
            raise ValueError("Quelle nicht unterstützt.")
        if art not in ("ics", "caldav"):
            raise ValueError("Unbekannte Art.")
        url, host = self._kalender_url(url)
        q = {"id": secrets.token_hex(4), "art": art,
             "url": self.geheim.zu(url).decode(), "host": host,
             "benutzer": (benutzer or "").strip(),
             "kennwort": self.geheim.zu(kennwort).decode() if kennwort else ""}
        with self._lock:
            d = self._doc()
            self._anschluss(d, nummer)["kalender"]["quellen"].append(q)
            self.db.put("praesenz", d)
        self._kalender_abruf(nummer, q)
        s = self._kal_status.get((normal(nummer), q["id"])) or {}
        return {"id": q["id"], "art": art, "host": q["host"], "benutzer": q["benutzer"],
                "kennwort_gesetzt": bool(q["kennwort"]),
                "status": "ok" if s.get("ok") else s.get("fehler", "")}

    def kalender_quelle_aendern(self, nummer: str, quelle_id: str, url: str, benutzer: str, kennwort: str) -> None:
        """Zugang ändern und gleich abrufen. Leere Adresse und leeres Kennwort bleiben, wie sie sind; auf einen
        anderen Server geht das gespeicherte Kennwort nicht mit."""
        neu = self._kalender_url(url) if (url or "").strip() else None
        with self._lock:
            d = self._doc()
            q = next((x for x in self._anschluss(d, nummer)["kalender"]["quellen"] if x["id"] == quelle_id), None)
            if q is None:
                raise ValueError("Kalender nicht gefunden.")
            benutzer = (benutzer or "").strip()
            if neu and neu[1] != q["host"] and q.get("kennwort") and benutzer and not kennwort:
                raise ValueError("Neuer Server: bitte auch das Kennwort neu eingeben.")
            if neu:
                q["url"], q["host"] = self.geheim.zu(neu[0]).decode(), neu[1]
            q["benutzer"] = benutzer
            if kennwort:
                q["kennwort"] = self.geheim.zu(kennwort).decode()
            elif not benutzer:
                q["kennwort"] = ""
            self.db.put("praesenz", d)
        self._kalender_abruf(nummer, dict(q))

    def kalender_quelle_weg(self, nummer: str, quelle_id: str) -> None:
        with self._lock:
            d = self._doc()
            k = self._anschluss(d, nummer)["kalender"]
            k["quellen"] = [q for q in k["quellen"] if q.get("id") != quelle_id]
            self.db.put("praesenz", d)
            self._kal_status.pop((normal(nummer), quelle_id), None)
            self._kal_faellig.pop((normal(nummer), quelle_id), None)
        self.kalender_weg(nummer, quelle_id)

    def setze_schlagworte(self, nummer: str, liste: list[str]) -> None:
        if len(liste or []) > 30 * 4:
            raise ValueError("Zu viele Schlagworte.")
        aus: list[str] = []
        for w in liste or []:
            w = str(w).strip()
            if not w:
                continue
            if len(w) > 40:
                raise ValueError("Schlagwort zu lang (höchstens 40 Zeichen).")
            if w.lower() not in (x.lower() for x in aus):
                aus.append(w)
        if len(aus) > 30:
            raise ValueError("Höchstens 30 Schlagworte.")
        with self._lock:
            d = self._doc()
            k = self._anschluss(d, nummer)["kalender"]
            k["schlagworte"] = aus
            self.db.put("praesenz", d)
            for q in k["quellen"]:  # neu auswerten: beim nächsten Takt abrufen
                self._kal_faellig[(normal(nummer), q["id"])] = 0.0

    def kalender_status(self, nummer: str) -> list[dict]:
        with self._lock:
            k = self._anschluss(self._doc(), nummer)["kalender"]
            out = []
            for q in k["quellen"]:
                s = self._kal_status.get((normal(nummer), q["id"])) or {}
                out.append({"id": q["id"], "art": q["art"], "host": q["host"],
                            "benutzer": q.get("benutzer", ""),
                            "kennwort_gesetzt": bool(q.get("kennwort")),
                            "ok": bool(s.get("ok")), "fehler": s.get("fehler", ""),
                            "stand": s.get("stand")})
            return out

    def konferenztermine(self) -> dict[str, list[tuple[float, str]]]:
        """Reservierte Konferenzen aus den Kalendern: Nummer -> [(Beginn, id)] (reservierung.py)"""
        with self._lock:
            doc = self._doc()["anschluesse"]
            aus: dict[str, set] = {}
            for (n, qid), termine in self._konferenzen.items():
                if any(x.get("id") == qid for x in (doc.get(n) or {}).get("kalender", {}).get("quellen", [])):
                    aus.setdefault(n, set()).update(termine)
        return {n: sorted(t) for n, t in aus.items()}

    def _kalender_abruf(self, nummer: str, q: dict) -> None:
        """Ein Abruf samt Auswertung; setzt Intervalle und Status. Wirft nie."""
        import kalender
        n = normal(nummer)
        schluessel = (n, q["id"])
        fehler = ""
        iv: list[tuple[float, float]] = []
        termine: list[tuple[float, str]] = []
        try:
            url = self.geheim.auf(q["url"].encode())
            if not url:
                raise kalender.KalenderFehler("Zugangsdaten nicht lesbar")
            kw = ""
            if q.get("kennwort"):
                kw = self.geheim.auf(q["kennwort"].encode())
                if kw is None:
                    raise kalender.KalenderFehler("Zugangsdaten nicht lesbar")
            jetzt = self.uhr()
            von, bis = jetzt - 3600, jetzt + 86400
            with self._lock:
                schlag = list(self._anschluss(self._doc(), n)["kalender"]["schlagworte"])
            ics = kalender.holen(q, url, kw, von, bis, http=self.http)
            iv = kalender.intervalle_sicher(ics, schlag, self._eigene_mails(n), von, bis, termine)
        except kalender.KalenderFehler as e:
            fehler = str(e)
        except Exception as e:
            fehler = "Fehler (%s)" % type(e).__name__
        with self._lock:
            noch = any(x.get("id") == q["id"] for x in
                       (self._doc()["anschluesse"].get(n) or {}).get("kalender", {}).get("quellen", []))
            if not noch:  # inzwischen entfernt
                return
            if not fehler:                   # bei einem Fehler gilt der letzte Stand weiter, sonst fiele eine Einwahl aus
                self._konferenzen[schluessel] = termine
            self._kal_status[schluessel] = {"ok": not fehler, "fehler": fehler, "stand": self.uhr()}
            self._kal_faellig[schluessel] = self.uhr() + KALENDER_TAKT + random.uniform(0, KALENDER_VERSATZ)
        self.kalender_intervalle(n, q["id"], iv)  # bei Fehler leer
        log.info("Kalender %s/%s %s: %s", n, q["id"], q["host"], fehler or "ok")

    def _kalender_fertig(self, schluessel) -> None:
        with self._lock:
            self._kal_laeuft.discard(schluessel)

    def kalender_lauf(self) -> list:
        """Reicht fällige Quellen an den Pool (höchstens 4 gleichzeitig) und kehrt sofort zurück."""
        jetzt = self.uhr()
        futures = []
        with self._lock:
            d = self._doc()
            alle = [(n, q) for n, a in d["anschluesse"].items()
                    for q in (a.get("kalender") or {}).get("quellen", [])]
            for n, q in alle:
                s = (n, q["id"])
                if s in self._kal_laeuft:
                    continue
                if s not in self._kal_faellig:  # erster Abruf mit Zufallsversatz
                    self._kal_faellig[s] = jetzt + random.uniform(0, KALENDER_VERSATZ)
                if self._kal_faellig[s] <= jetzt:
                    self._kal_laeuft.add(s)
                    f = self._kal_pool.submit(self._kalender_abruf, n, dict(q))
                    f.add_done_callback(lambda _f, s=s: self._kalender_fertig(s))
                    futures.append(f)
        return futures

    def kalender_starten(self) -> threading.Thread:
        def lauf():
            while not self._kal_stop.is_set():
                try:
                    self.kalender_lauf()
                except Exception as e:
                    log.warning("Kalendertakt fehlgeschlagen (%s)", type(e).__name__)
                self._kal_stop.wait(5.0)
        t = threading.Thread(target=lauf, name="kalender-takt", daemon=True)
        t.start()
        return t

    # ---- Liste -------------------------------------------------------
    def liste(self, ext: str) -> dict:
        eigen = normal(ext)
        with self._lock:
            g = self._pruefen()  # Zeit und Nummern nachziehen
            d = self._doc()
            a = d["anschluesse"].get(eigen) or {}
            fest = bool(self._admin(d, eigen).get("unsichtbar_fest"))
            aus = set(_strlist(a.get("aus")))
            reihenfolge = _strlist(a.get("reihenfolge"))
            eintraege = {}
            for e in self._nummern():
                n = normal(e.get("number"))
                if not n or n == eigen or self._admin(d, n).get("verborgen"):
                    continue
                eintraege.setdefault(n, e)
            ordnung = [n for n in reihenfolge if n in eintraege]
            rest = sorted((n for n in eintraege if n not in ordnung),
                          key=lambda n: (len(str(eintraege[n].get("number"))),
                                         str(eintraege[n].get("number"))))
            zuordnung = a.get("zuordnung") or {}
            kollegen = []
            for n in ordnung + rest:
                e = eintraege[n]
                z, bis = self._zustand(n, d)
                k = {"nummer": e.get("number"), "name": e.get("name"), "zustand": z,
                     "ausgeblendet": n in aus, "gruppe": zuordnung.get(n, "")}
                if z == "termin" and bis is not None:
                    k["bis"] = datetime.fromtimestamp(bis, _tz()).strftime("%H:%M")
                kollegen.append(k)
            r = {"ok": True, "stand": self.stand, "titel": str(d.get("titel") or ""), "heranholen": self.heranholen,
                 "unsichtbar": bool(a.get("unsichtbar")) or fest, "unsichtbar_fest": fest,
                 "gruppen": [g for g in a.get("gruppen") or [] if any(k["gruppe"] == g for k in kollegen)], "kollegen": kollegen}
        self._melden(g)
        return r
