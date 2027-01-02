"""Tickets im Support-Server (support.py): Anlagen schreiben sie aus der Weboberfläche von Telrise, mit Protokollen und
Bildschirmfotos als Anhang, der Support beantwortet sie unter /_support/.

Wer schreiben darf: Telrise meldet die Anlage einmal mit Name und E-Mail-Adresse an (eigener Schlüssel je Anlage, hier nur
sha256). Erst wenn der Support sie freigibt, nimmt der Server Tickets und Anhänge von ihr an. Eine Anlage sieht nur ihre eigenen.

Ablage: tickets.db und anhaenge/<id> im Ordner SUPPORT_DATEN. Anhänge erledigter Tickets verschwinden nach 90 Tagen, denn
Protokolle enthalten Rufnummern und Namen; Löschen geht jederzeit.

Mails (optional, SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM, MAIL_AN): Hinweis an den Support bei Neuem und an
den Kunden bei einer Antwort, ohne den Text der Nachricht.

Schutz der Seite: Die Anlagen erscheinen unter derselben Adresse wie diese Seite. Damit das Skript einer fremden Anlage nicht
mit der Sitzung des Supports Tickets anderer Kunden liest, verlangt alles hier zusätzlich den Seitenschlüssel. Der steht nur in
der Seite selbst, und die gibt es mit Schlüssel nur als geöffnetes Fenster (Sec-Fetch-Dest, kann ein Skript nicht setzen), ohne
Verbindung zum öffnenden Fenster (COOP), siehe support.seite.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import smtplib
import sqlite3
import ssl
import time
from collections import deque
from email.message import EmailMessage
from pathlib import Path

from aiohttp import web

log = logging.getLogger("support")

MB = 1024 * 1024
DATEIEN, DATEI_MAX, SENDUNG_MAX, KUNDE_MAX, FREI_MIN = 10, 15 * MB, 40 * MB, 1024 * MB, 2048 * MB
TEXT_MAX, BETREFF_MAX = 20000, 150
SENDUNGEN_JE_STUNDE = 30
WARTENDE, WARTEND_TAGE, ANHANG_TAGE = 200, 30, 90
ART = ("frage", "fehler", "wunsch")
ZUSTAND = ("offen", "wartet", "erledigt")             # offen: Support ist dran, wartet: Kunde ist dran
RE_SCHLUESSEL = re.compile(r"Bearer (cst1\.[A-Za-z0-9_-]{43})")
RE_MAIL = re.compile(r"[^\s@<>,;\"]{1,64}@[A-Za-z0-9.-]{1,180}\.[A-Za-z]{2,}")
BILDER = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"))

TABELLEN = """
CREATE TABLE IF NOT EXISTS kunde (id TEXT PRIMARY KEY, schluessel TEXT UNIQUE NOT NULL, name TEXT NOT NULL, mail TEXT NOT NULL,
  sprache TEXT NOT NULL DEFAULT 'de', version TEXT NOT NULL DEFAULT '', zustand TEXT NOT NULL DEFAULT 'neu', seit REAL NOT NULL,
  gesehen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS ticket (nr INTEGER PRIMARY KEY AUTOINCREMENT, kunde TEXT NOT NULL, betreff TEXT NOT NULL, art TEXT NOT NULL,
  zustand TEXT NOT NULL DEFAULT 'offen', neu_support INTEGER NOT NULL DEFAULT 1, neu_kunde INTEGER NOT NULL DEFAULT 0,
  seit REAL NOT NULL, geaendert REAL NOT NULL);
CREATE TABLE IF NOT EXISTS beitrag (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket INTEGER NOT NULL, von TEXT NOT NULL, name TEXT NOT NULL,
  text TEXT NOT NULL, version TEXT NOT NULL DEFAULT '', zeit REAL NOT NULL);
CREATE TABLE IF NOT EXISTS anhang (id TEXT PRIMARY KEY, ticket INTEGER NOT NULL, beitrag INTEGER NOT NULL, name TEXT NOT NULL,
  typ TEXT NOT NULL, groesse INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS beitrag_ticket ON beitrag (ticket);
CREATE INDEX IF NOT EXISTS anhang_ticket ON anhang (ticket);
"""


class TicketFehler(ValueError):
    def __init__(self, text: str, status: int = 400):
        super().__init__(text)
        self.status = status


def zeile(x, hoechstens: int) -> str:
    return " ".join(re.sub(r"[\x00-\x1f\x7f\u2028\u2029]", " ", str(x or "")).split())[:hoechstens]


def absatz(x) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(x or "").replace("\r\n", "\n")).strip()[:TEXT_MAX]


def dateiname(x) -> str:
    return re.sub(r"[^\w .()+-]", "_", zeile(x, 200).replace("\\", "/").split("/")[-1]).strip(". ")[-100:] or "anhang"


def typ(anfang: bytes) -> str:
    """Nur was wirklich ein Bild ist, zeigt die Seite als Bild, alles andere wird heruntergeladen"""
    if anfang[:4] == b"RIFF" and anfang[8:12] == b"WEBP":
        return "image/webp"
    return next((t for m, t in BILDER if anfang.startswith(m)), "application/octet-stream")


class Tickets:
    def __init__(self, ordner: Path, uhr=time.time):
        self.uhr, self.ordner = uhr, ordner / "anhaenge"
        self.ordner.mkdir(mode=0o700, parents=True, exist_ok=True)
        datei = ordner / "tickets.db"
        os.close(os.open(datei, os.O_CREAT | os.O_RDWR, 0o600))
        self.db = sqlite3.connect(datei, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(TABELLEN)
        self.sendungen: dict[str, deque] = {}

    def _alle(self, sql: str, *w) -> list[dict]:
        return [dict(r) for r in self.db.execute(sql, w)]

    def _eins(self, sql: str, *w) -> dict | None:
        return next(iter(self._alle(sql, *w)), None)

    # --- Kunden ---

    def kunde(self, schluessel: str) -> dict | None:
        return self._eins("SELECT * FROM kunde WHERE schluessel = ?", hashlib.sha256(schluessel.encode()).hexdigest())

    def gesehen(self, k: dict, version: str) -> None:
        with self.db:
            self.db.execute("UPDATE kunde SET gesehen = ?, version = ? WHERE id = ?",
                            (self.uhr(), zeile(version, 60) or k["version"], k["id"]))

    def anmelden(self, schluessel: str, d: dict) -> tuple[dict, bool]:
        name, mail = zeile(d.get("name"), 80), zeile(d.get("mail"), 200)
        if not name:
            raise TicketFehler("Bitte einen Namen angeben.")
        if not RE_MAIL.fullmatch(mail):
            raise TicketFehler("Bitte eine gültige E-Mail-Adresse angeben.")
        sprache, k = "en" if d.get("sprache") == "en" else "de", self.kunde(schluessel)
        with self.db:
            if k:
                self.db.execute("UPDATE kunde SET name = ?, mail = ?, sprache = ? WHERE id = ?", (name, mail, sprache, k["id"]))
            else:
                if self._eins("SELECT COUNT(*) AS n FROM kunde WHERE zustand = 'neu'")["n"] >= WARTENDE:
                    raise TicketFehler("Der Support nimmt gerade keine neuen Anmeldungen an.", 429)
                self.db.execute("INSERT INTO kunde (id, schluessel, name, mail, sprache, seit, gesehen) VALUES (?,?,?,?,?,?,?)",
                                (secrets.token_hex(8), hashlib.sha256(schluessel.encode()).hexdigest(), name, mail, sprache, self.uhr(), self.uhr()))
        return self.kunde(schluessel), not k

    def kunde_setzen(self, id_: str, zustand: str) -> None:
        if zustand not in ("frei", "gesperrt"):
            raise TicketFehler("Anfrage nicht lesbar.")
        with self.db:
            if not self.db.execute("UPDATE kunde SET zustand = ? WHERE id = ?", (zustand, id_)).rowcount:
                raise TicketFehler("Diesen Kunden gibt es nicht.", 404)

    def kunde_loeschen(self, id_: str) -> None:
        for t in self._alle("SELECT nr FROM ticket WHERE kunde = ?", id_):
            self.loeschen(t["nr"])
        with self.db:
            self.db.execute("DELETE FROM kunde WHERE id = ?", (id_,))

    # --- Tickets; kunde = None: der Support, sonst nur die eigenen ---

    def liste(self, kunde: str | None = None) -> list[dict]:
        if kunde:
            return self._alle("SELECT nr, betreff, art, zustand, neu_kunde AS neu, seit, geaendert FROM ticket WHERE kunde = ? "
                              "ORDER BY geaendert DESC LIMIT 500", kunde)
        return self._alle("SELECT t.nr, t.betreff, t.art, t.zustand, t.neu_support AS neu, t.seit, t.geaendert, k.name AS kunde "
                          "FROM ticket t LEFT JOIN kunde k ON k.id = t.kunde ORDER BY t.geaendert DESC LIMIT 1000")

    def _ticket(self, nr: int, kunde: str | None) -> dict:
        t = self._eins("SELECT * FROM ticket WHERE nr = ?", nr)
        if not t or kunde and t["kunde"] != kunde:
            raise TicketFehler("Dieses Ticket gibt es nicht.", 404)
        return t

    def lesen(self, nr: int, kunde: str | None = None, merken: bool = True) -> dict:
        """merken: gilt danach als gelesen (nicht über MCP)"""
        t = self._ticket(nr, kunde)
        if merken:
            with self.db:
                self.db.execute(f"UPDATE ticket SET {'neu_kunde' if kunde else 'neu_support'} = 0 WHERE nr = ?", (nr,))
        anh = self._alle("SELECT id, beitrag, name, typ, groesse FROM anhang WHERE ticket = ? ORDER BY rowid", nr)
        beitraege = self._alle("SELECT id, von, name, text, version, zeit FROM beitrag WHERE ticket = ? ORDER BY id", nr)
        for b in beitraege:
            b["anhaenge"] = [{k: a[k] for k in ("id", "name", "typ", "groesse")} for a in anh if a["beitrag"] == b["id"]]
        aus = {k: t[k] for k in ("nr", "betreff", "art", "zustand", "seit", "geaendert")} | {"beitraege": beitraege}
        if not kunde:
            k = self._eins("SELECT id, name, mail, version, gesehen FROM kunde WHERE id = ?", t["kunde"])
            aus["kunde"] = k or {"id": "", "name": "–", "mail": "", "version": "", "gesehen": 0}
        return aus

    def bremse(self, k: dict) -> None:
        """Vor dem Annehmen der Dateien: nicht zu oft, nicht zu viel, Platz da?"""
        jetzt, z = self.uhr(), self.sendungen.setdefault(k["id"], deque())
        while z and z[0] < jetzt - 3600:
            z.popleft()
        if len(z) >= SENDUNGEN_JE_STUNDE:
            raise TicketFehler("Zu viele Nachrichten, bitte später erneut versuchen.", 429)
        belegt = self._eins("SELECT COALESCE(SUM(a.groesse), 0) AS n FROM anhang a JOIN ticket t ON t.nr = a.ticket WHERE t.kunde = ?", k["id"])["n"]
        if belegt > KUNDE_MAX or shutil.disk_usage(self.ordner).free < FREI_MIN:
            raise TicketFehler("Auf dem Support-Server ist kein Platz für weitere Anhänge.", 507)
        z.append(jetzt)

    def schreiben(self, d: dict, dateien: list[dict], von: str, name: str, nr: int | None = None, kunde: dict | None = None) -> int:
        """Neues Ticket (nr = None) oder Antwort; dateien: schon abgelegt, {"id", "name", "typ", "groesse"}"""
        text, kid = absatz(d.get("text")), kunde["id"] if kunde else None
        zustand = d.get("zustand") if d.get("zustand") in ZUSTAND else ""
        if kunde:
            zustand = "erledigt" if zustand == "erledigt" and nr else "offen"
        jetzt = self.uhr()
        if nr is None:
            betreff, art = zeile(d.get("betreff"), BETREFF_MAX), d.get("art") if d.get("art") in ART else "frage"
            if not betreff or not text:
                raise TicketFehler("Bitte Betreff und Beschreibung ausfüllen.")
        else:
            alt = self._ticket(nr, kid)
            zustand = zustand or alt["zustand"]
            if not text and not dateien and zustand == alt["zustand"]:
                raise TicketFehler("Bitte einen Text schreiben.")
        with self.db:
            if nr is None:
                nr = self.db.execute("INSERT INTO ticket (kunde, betreff, art, seit, geaendert) VALUES (?,?,?,?,?)",
                                     (kid, betreff, art, jetzt, jetzt)).lastrowid
            else:
                self.db.execute(f"UPDATE ticket SET zustand = ?, geaendert = ?, {'neu_support' if kunde else 'neu_kunde'} = 1 WHERE nr = ?",
                                (zustand, jetzt, nr))
            if text or dateien:
                b = self.db.execute("INSERT INTO beitrag (ticket, von, name, text, version, zeit) VALUES (?,?,?,?,?,?)",
                                    (nr, von, zeile(name, 80), text, zeile(d.get("version"), 60) if kunde else "", jetzt)).lastrowid
                self.db.executemany("INSERT INTO anhang VALUES (?,?,?,?,?,?)",
                                    [(a["id"], nr, b, a["name"], a["typ"], a["groesse"]) for a in dateien])
        return nr

    def anhang(self, id_: str, kunde: str | None = None) -> dict:
        a = self._eins("SELECT a.*, t.kunde FROM anhang a JOIN ticket t ON t.nr = a.ticket WHERE a.id = ?", id_)
        if not a or kunde and a["kunde"] != kunde or not (self.ordner / a["id"]).is_file():
            raise TicketFehler("Diesen Anhang gibt es nicht mehr.", 404)
        return a

    def _anhaenge_weg(self, nr: int) -> None:
        for a in self._alle("SELECT id FROM anhang WHERE ticket = ?", nr):
            (self.ordner / a["id"]).unlink(missing_ok=True)
        with self.db:
            self.db.execute("DELETE FROM anhang WHERE ticket = ?", (nr,))

    def loeschen(self, nr: int) -> None:
        self._anhaenge_weg(nr)
        with self.db:
            self.db.execute("DELETE FROM beitrag WHERE ticket = ?", (nr,))
            self.db.execute("DELETE FROM ticket WHERE nr = ?", (nr,))

    def aufraeumen(self) -> None:
        jetzt = self.uhr()
        for t in self._alle("SELECT DISTINCT t.nr FROM ticket t JOIN anhang a ON a.ticket = t.nr WHERE t.zustand = 'erledigt' "
                            "AND t.geaendert < ?", jetzt - ANHANG_TAGE * 86400):
            self._anhaenge_weg(t["nr"])
        with self.db:
            self.db.execute("DELETE FROM kunde WHERE zustand = 'neu' AND gesehen < ?", (jetzt - WARTEND_TAGE * 86400,))
        bekannt = {a["id"] for a in self._alle("SELECT id FROM anhang")}
        for p in self.ordner.iterdir():             # abgebrochene Übertragungen
            if p.name not in bekannt and p.stat().st_mtime < time.time() - 3600:
                p.unlink(missing_ok=True)


async def sendung(request, ordner: Path) -> tuple[dict, list[dict]]:
    """Formular aus Feld daten (JSON) und Dateien datei. Bei einem Fehler bleibt nichts liegen."""
    if not request.content_type.startswith("multipart/"):
        raise TicketFehler("Anfrage nicht lesbar.")
    daten, dateien, summe = {}, [], 0
    try:
        async for teil in await request.multipart():
            if teil.name == "daten":
                roh = b""
                while stueck := await teil.read_chunk():
                    roh += stueck
                    if len(roh) > 8 * TEXT_MAX:
                        raise TicketFehler("Der Text ist zu lang.", 413)
                daten = json.loads(roh)
            elif teil.name == "datei" and teil.filename:
                if len(dateien) >= DATEIEN:
                    raise TicketFehler(f"Höchstens {DATEIEN} Anhänge je Nachricht.", 413)
                a = {"id": secrets.token_hex(16), "name": dateiname(teil.filename), "typ": "", "groesse": 0}
                dateien.append(a)
                with open(os.open(ordner / a["id"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                    anfang = b""
                    while stueck := await teil.read_chunk(65536):
                        anfang = anfang or stueck[:16]
                        a["groesse"] += len(stueck)
                        summe += len(stueck)
                        if a["groesse"] > DATEI_MAX or summe > SENDUNG_MAX:
                            raise TicketFehler(f"Anhänge: höchstens {DATEI_MAX // MB} MB je Datei und {SENDUNG_MAX // MB} MB zusammen.", 413)
                        f.write(stueck)
                a["typ"] = typ(anfang)
        if not isinstance(daten, dict):
            raise TicketFehler("Anfrage nicht lesbar.")
        return daten, dateien
    except BaseException as f:
        verwerfen(ordner, dateien)
        if isinstance(f, ValueError) and not isinstance(f, TicketFehler):
            raise TicketFehler("Anfrage nicht lesbar.") from None
        raise


def verwerfen(ordner: Path, dateien: list[dict]) -> None:
    for a in dateien:
        (ordner / a["id"]).unlink(missing_ok=True)


class Post:
    """Hinweise per Mail, im Hintergrund; ohne SMTP_HOST passiert nichts"""
    TEXTE = {
        "de": ("Antwort auf Ihr Telrise-Ticket #{nr}", "Zu Ihrem Ticket #{nr} „{betreff}“ gibt es etwas Neues vom Support.\n\n"
               "Sie finden es in Telrise im Tab „Support-Tickets“."),
        "en": ("Reply to your Telrise ticket #{nr}", "There is news from support on your ticket #{nr} “{betreff}”.\n\n"
               "You will find it in Telrise in the “Support tickets” tab.")}
    FREI = {
        "de": ("Telrise-Support freigegeben", "Ihre Anlage „{name}“ ist für den Support freigegeben. Tickets schreiben Sie in Telrise im Tab „Support-Tickets“."),
        "en": ("Telrise support enabled", "Your phone system “{name}” has been enabled for support. Write tickets in Telrise in the “Support tickets” tab.")}

    def __init__(self, seite: str, env=os.environ):
        g = lambda n: env.get(n, "").strip()  # noqa: E731
        self.seite, self.host, self.port = seite, g("SMTP_HOST"), int(g("SMTP_PORT") or 587)
        self.user, self.kennwort, self.an = g("SMTP_USER"), env.get("SMTP_PASSWORD", ""), g("MAIL_AN")
        self.von = g("SMTP_FROM") or self.user
        self.laufend: set = set()

    def _senden(self, an: str, betreff: str, text: str) -> None:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = self.von, an, betreff
        m.set_content(text)
        ctx = ssl.create_default_context()
        with (smtplib.SMTP_SSL(self.host, self.port, timeout=20, context=ctx) if self.port == 465
              else smtplib.SMTP(self.host, self.port, timeout=20)) as s:
            if self.port != 465:
                s.starttls(context=ctx)
            if self.user:
                s.login(self.user, self.kennwort)
            s.send_message(m)

    def _los(self, an: str, betreff: str, text: str) -> None:
        if not (self.host and self.von and an):
            return

        async def lauf():
            try:
                await asyncio.to_thread(self._senden, an, betreff, text)
            except (OSError, smtplib.SMTPException, ValueError) as f:
                log.warning("Mail nicht verschickt: %s", type(f).__name__)
        a = asyncio.create_task(lauf())
        self.laufend.add(a)
        a.add_done_callback(self.laufend.discard)

    def support(self, betreff: str, text: str) -> None:
        self._los(self.an, betreff, f"{text}\n\n{self.seite}/_support/")

    def kunde(self, k: dict | None, t: dict) -> None:
        if k:
            b, text = self.TEXTE[k["sprache"]]
            self._los(k["mail"], b.format(nr=t["nr"]), text.format(nr=t["nr"], betreff=t["betreff"]))

    def frei(self, k: dict) -> None:
        b, text = self.FREI[k["sprache"]]
        self._los(k["mail"], b, text.format(name=k["name"]))


def routen(app: web.Application, tk: Tickets, post: Post, antwort, geschuetzt, bremse_ip) -> None:
    """geschuetzt: Hülle für den Support (Sitzung und Seitenschlüssel), bremse_ip: Anmeldungen je Adresse"""
    sperre = asyncio.Semaphore(4)               # gleichzeitige Übertragungen

    def datei(a: dict):
        bild = a["typ"].startswith("image/")
        return web.FileResponse(tk.ordner / a["id"], headers={
            "Content-Type": a["typ"], "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox", "Cross-Origin-Resource-Policy": "same-origin",
            "Content-Disposition": "inline" if bild else "attachment"})

    def fehler(fn):
        async def huelle(request, *a):
            try:
                return await fn(request, *a)
            except TicketFehler as f:
                return antwort({"fehler": str(f)}, f.status)
        return huelle

    def anlage(fn, frei: bool = True):
        """Anfrage einer Anlage mit ihrem Schlüssel"""
        @fehler
        async def huelle(request):
            m = RE_SCHLUESSEL.fullmatch(request.headers.get("Authorization", ""))
            k = tk.kunde(m[1]) if m else None
            if not k:
                return antwort({"fehler": "Diese Anlage ist beim Support nicht angemeldet."}, 401)
            if frei and k["zustand"] != "frei":
                return antwort({"fehler": "Diese Anlage ist beim Support nicht freigegeben."}, 403)
            return await fn(request, k)
        return huelle

    def nummer(request) -> int:
        return int(request.match_info["nr"])

    @fehler
    async def k_anmelden(request):
        m = RE_SCHLUESSEL.fullmatch(request.headers.get("Authorization", ""))
        try:
            d = json.loads(await request.content.read(5000))
        except ValueError:
            d = None
        if not m or not isinstance(d, dict):
            raise TicketFehler("Anfrage nicht lesbar.")
        if not tk.kunde(m[1]) and not bremse_ip(request):
            raise TicketFehler("Zu viele Anfragen, bitte später erneut versuchen.", 429)
        k, neu = tk.anmelden(m[1], d)
        if neu:
            log.info("Tickets: Anlage %s (%s) wartet auf Freigabe", k["id"], k["name"])
            post.support(f"Telrise-Support: {k['name']} wartet auf Freigabe", f"Die Anlage „{k['name']}“ ({k['mail']}) möchte Tickets schreiben.")
        return antwort({"zustand": k["zustand"]})

    async def k_liste(request, k):
        tk.gesehen(k, request.headers.get("X-Telrise-Version", ""))
        return antwort({"zustand": k["zustand"], "tickets": tk.liste(k["id"]) if k["zustand"] == "frei" else []})

    async def k_lesen(request, k):
        return antwort(tk.lesen(nummer(request), k["id"]))

    async def k_schreiben(request, k):
        nr = nummer(request) if "nr" in request.match_info else None
        tk.bremse(k)
        async with sperre:
            d, dateien = await sendung(request, tk.ordner)
        try:
            neu = tk.schreiben(d, dateien, "kunde", d.get("name") or k["name"], nr, k)
        except BaseException:
            verwerfen(tk.ordner, dateien)
            raise
        t = tk._ticket(neu, k["id"])
        log.info("Tickets: #%d von %s, %d Anhänge", neu, k["name"], len(dateien))
        post.support(f"Telrise-Ticket #{neu}: {t['betreff']}", f"{'Neues Ticket' if nr is None else 'Neue Nachricht'} von {k['name']}.")
        return antwort({"nr": neu})

    async def k_anhang(request, k):
        return datei(tk.anhang(request.match_info["id"], k["id"]))

    @fehler
    async def s_liste(_, s):
        kunden = tk._alle("SELECT id, name, mail, version, zustand, seit, gesehen FROM kunde ORDER BY zustand = 'neu' DESC, name COLLATE NOCASE")
        return antwort({"tickets": tk.liste(), "kunden": kunden, "mail": bool(post.host and post.an)})

    @fehler
    async def s_lesen(request, s):
        return antwort(tk.lesen(nummer(request)))

    @fehler
    async def s_schreiben(request, s):
        nr = nummer(request)
        d, dateien = await sendung(request, tk.ordner)
        try:
            tk.schreiben(d, dateien, "support", s["name"] or "Support", nr)
        except BaseException:
            verwerfen(tk.ordner, dateien)
            raise
        t = tk._ticket(nr, None)
        post.kunde(tk._eins("SELECT * FROM kunde WHERE id = ?", t["kunde"]), t)
        return antwort({"ok": True})

    @fehler
    async def s_loeschen(request, s):
        tk.loeschen(nummer(request))
        log.info("Tickets: #%d gelöscht von %s", nummer(request), s["name"] or s["sub"])
        return antwort({"ok": True})

    @fehler
    async def s_kunde(request, s):
        id_ = request.match_info["id"]
        if request.method == "DELETE":
            tk.kunde_loeschen(id_)
            wie = "gelöscht"
        else:
            try:
                wie = str(json.loads(await request.content.read(1000)).get("zustand"))
            except (ValueError, AttributeError):
                raise TicketFehler("Anfrage nicht lesbar.") from None
            vorher = tk._eins("SELECT * FROM kunde WHERE id = ?", id_)
            tk.kunde_setzen(id_, wie)
            if wie == "frei" and vorher["zustand"] == "neu":
                post.frei(vorher)
        log.info("Tickets: Anlage %s %s von %s", id_, wie, s["name"] or s["sub"])
        return antwort({"ok": True})

    @fehler
    async def s_anhang(request, s):
        return datei(tk.anhang(request.match_info["id"]))

    NR, ID, HEX = "{nr:[0-9]{1,9}}", "{id:[0-9a-f]{32}}", "{id:[0-9a-f]{16}}"
    r = app.router
    r.add_post("/_support/v1/kunde", k_anmelden)
    r.add_get("/_support/v1/tickets", anlage(k_liste, frei=False))
    r.add_post("/_support/v1/tickets", anlage(k_schreiben))
    r.add_get(f"/_support/v1/tickets/{NR}", anlage(k_lesen))
    r.add_post(f"/_support/v1/tickets/{NR}", anlage(k_schreiben))
    r.add_get(f"/_support/v1/anhang/{ID}", anlage(k_anhang))
    r.add_get("/_support/tickets", geschuetzt(s_liste))
    r.add_get(f"/_support/tickets/{NR}", geschuetzt(s_lesen))
    r.add_post(f"/_support/tickets/{NR}", geschuetzt(s_schreiben))
    r.add_delete(f"/_support/tickets/{NR}", geschuetzt(s_loeschen))
    r.add_post(f"/_support/kunden/{HEX}", geschuetzt(s_kunde))
    r.add_delete(f"/_support/kunden/{HEX}", geschuetzt(s_kunde))
    r.add_get(f"/_support/anhang/{ID}", geschuetzt(s_anhang))
