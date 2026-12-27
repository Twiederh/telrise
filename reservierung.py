"""Konferenzen reservieren (nur ohne CME): Zeitfenster für einen Raum der Audio- oder Videobrücke, Einladung als Kalendereintrag
(ICS) und automatische Einwahl: Zum Beginn ruft die Anlage die Teilnehmer an, mit der Taste 1 sind sie in der Konferenz.

Wer angerufen wird: die Nummern aus der Reservierung und jeder Anschluss, in dessen verbundenem Kalender (praesenz.py) der
Eintrag steht und der „automatisch einwählen“ eingeschaltet hat. Die Anlage erkennt ihn an telrise-konferenz:<id> im Text;
es gilt die Zeit im Kalender, ein verschobener Termin zieht die Einwahl also mit.
Offene Reservierungen (beginn 0) legt das Plugin im Apple-Kalender an (Mac-App, TelriseMacJitsi): Der Kalender nennt ihm die Zeit
des Termins nicht. Die Zeit kommt dann allein aus dem in Telrise verbundenen Kalender; bis dahin hält sie keinen Raum frei.
Dokument reservierungen: {"raeume": [Nummern, die Benutzer reservieren dürfen], "auto": [Anschlüsse], "liste": [...]}.
Das Plugin benutzt /client/v1/reservierung (App-Schlüssel, Gerät an seine App gebunden).
Webinar: Ist der Raum ein Webinar-Raum, bekommt jede Reservierung eigene Links (webinar = {"gast": Code, "moderatoren": [{"name", "mail",
"nummern", "code", "ich", "stand"}]}). In der Einladung, die alle lesen, steht nur der Link für Teilnehmer; wer reserviert, ist Moderator
und bekommt seinen Link wie jeder Co-Moderator per Mail. Die Links hängen nicht an der Uhrzeit, ein verschobener Termin ändert nichts."""
from __future__ import annotations

import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from flask import Response, abort, jsonify, request, send_file

import acme
import videokonferenz

DOK = "reservierungen"
ANSAGE = "konferenz-beginnt"
ANSAGE_TEXT = "Ihre Konferenz beginnt. Zum Teilnehmen drücken Sie bitte die 1."
KARENZ = 300                # s nach dem Beginn, in denen eine verpasste Einwahl (Neustart) noch nachgeholt wird
HOECHSTENS = 20             # Nummern je Reservierung
MODERATOREN = 12            # je Webinar, samt dem, der einlädt
MAILS_STUNDE = 60           # Einladungen an Moderatoren je Benutzer
MAIL_WARTEN = 5             # s, die die Antwort auf den Mailserver wartet; danach geht es im Hintergrund weiter
RE_MAIL = re.compile(r"[^\s@<>\",;:\\()\[\]\x00-\x1f\x7f]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")


def zeitpunkt(wert) -> float:
    """Epoch oder ISO 8601 mit Zeitzone"""
    if isinstance(wert, (int, float)) and not isinstance(wert, bool):
        return float(wert)
    try:
        t = datetime.fromisoformat(str(wert).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Beginn und Ende: Datum und Uhrzeit fehlen.") from None
    if t.tzinfo is None:
        raise ValueError("Beginn und Ende brauchen eine Zeitzone.")
    return t.timestamp()


def _ics_text(t: str) -> str:
    return t.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def _falten(zeile: str) -> str:
    """RFC 5545: höchstens 75 Oktette je Zeile, Fortsetzung mit Leerzeichen"""
    aus, rest = [], zeile.encode()
    while len(rest) > 73:
        n = 73
        while rest[n] & 0xC0 == 0x80:            # nie mitten in einem UTF-8-Zeichen
            n -= 1
        aus.append(rest[:n].decode())
        rest = rest[n:]
    return "\r\n ".join([*aus, rest.decode()])


def ics(r: dict, text: str, ort: str) -> str:
    def t(x):
        return datetime.fromtimestamp(x, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    z = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Telrise//Konferenz//DE", "METHOD:PUBLISH", "BEGIN:VEVENT", f"UID:{r['id']}@telrise",
         f"DTSTAMP:{t(time.time())}", f"DTSTART:{t(r['beginn'])}", f"DTEND:{t(r['ende'])}", f"SUMMARY:{_ics_text(r['titel'])}",
         f"LOCATION:{_ics_text(ort)}", f"DESCRIPTION:{_ics_text(text)}", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_falten(x) for x in z) + "\r\n"


def _name(x) -> str:
    return re.sub(r"[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069\s]+", " ", str(x or "")).strip()[:40].strip()


class Reservierungen:
    def __init__(self, an, kalendertermine=lambda: {}, uhr=time.time):
        self.an, self.kalendertermine, self.uhr = an, kalendertermine, uhr
        self.lock = threading.RLock()
        self.gerufen: dict[tuple, float] = {}       # (id, Beginn, Nummer) -> Zeit: jeder Anruf nur einmal
        self.mails: dict[str, list[float]] = {}     # Benutzer -> Zeiten seiner Mails an Moderatoren

    def dok(self) -> dict:
        d = self.an.db.get(DOK, {})
        d = d if isinstance(d, dict) else {}
        return {"raeume": d.get("raeume"), "auto": d.get("auto") or [], "liste": d.get("liste") or []}

    def raeume(self) -> list[dict]:
        """Alle Räume beider Brücken; frei = Benutzer dürfen reservieren (Standard: Räume ohne PIN)"""
        d, erlaubt = self.an.daten(), self.dok()["raeume"]
        web = {nr for nr, w in videokonferenz.webinare(self.an.db).items() if w.get("an")}
        ruf = {r["ziel"]: r["e164"] for r in d.rufnummern}
        aus = [{"art": "audio", "nummer": r["number"], "id": r["id"], "name": r["name"], "pin": r.get("pin") or "", "adresse": "",
                "rufnummer": ruf.get(r["number"], "")} for r in d.konferenzen]
        aus += [{"art": "video", "nummer": r["number"], "id": 0, "name": r["name"], "pin": "", "rufnummer": ruf.get(r["number"], ""),
                 "adresse": f"{r['adresse']}@{r['domain']}" if r["adresse"] and r["domain"] else ""} for r in videokonferenz.raeume(self.an.db)]
        aus = [{**r, "webinar": r["art"] == "video" and r["nummer"] in web} for r in aus]
        return [{**r, "frei": r["nummer"] in erlaubt if erlaubt is not None else not r["pin"]} for r in aus]

    def raum(self, nummer: str) -> dict | None:
        return next((r for r in self.raeume() if r["nummer"] == nummer), None)

    def einladung(self, r: dict) -> tuple[str, str]:
        """(Text, Ort) für den Kalendereintrag"""
        raum = self.raum(r["raum"])
        if raum is None:
            return "Den Raum dieser Reservierung gibt es nicht mehr.", ""
        if raum["webinar"] and r.get("webinar"):
            return self._webinar_text(r, raum)
        z = [f"{'Videokonferenz' if raum['art'] == 'video' else 'Telefonkonferenz'} {raum['name']}", ""]
        if raum["adresse"]:
            z.append(f"Mit Bild: sip:{raum['adresse']}")
        if raum["rufnummer"]:
            z.append(f"Telefon: {raum['rufnummer']}" + (f", PIN {raum['pin']}" if raum["pin"] else ""))
            z.append(f"Direkt einwählen: tel:{raum['rufnummer']}" + (f",,{raum['pin']}#" if raum["pin"] else ""))
        z.append(f"Im Haus: {raum['nummer']}" + (f", PIN {raum['pin']}" if raum["pin"] else ""))
        z += ["", f"telrise-konferenz:{r['id']}"]
        return "\n".join(z), (f"sip:{raum['adresse']}" if raum["adresse"] else raum["rufnummer"] or f"Telefon {raum['nummer']}")

    # ---- Webinar
    def _link(self, code: str) -> str:
        name = videokonferenz.link_name(self.an)
        return f"https://{name}{videokonferenz.WEBINAR}#{code}" if name else ""

    def _webinar_text(self, r: dict, raum: dict) -> tuple[str, str]:
        """Für alle Eingeladenen, deshalb nie mit einem Link für Moderatoren"""
        link = self._link(r["webinar"]["gast"])
        z = [f"Webinar {raum['name']}", ""]
        if link:
            z.append(f"Teilnehmen im Browser: {link}")
        if raum["rufnummer"]:
            z.append(f"Nur zuhören per Telefon: {raum['rufnummer']}")
        z.append(f"Im Haus: {raum['nummer']}")
        z.append("Moderatoren bekommen ihren eigenen Link per E-Mail.")
        z += ["", f"telrise-konferenz:{r['id']}"]
        return "\n".join(z), link or raum["rufnummer"] or f"Telefon {raum['nummer']}"

    def _benutzer(self, wer: str) -> dict:
        """Name, Mail und interne Nummern eines Benutzers der Anlage"""
        d = self.an.db.get("telrise-users", {})
        u, s = d.get("users", {}).get(wer) or {}, d.get("seen", {}).get(wer) or {}
        mail = str(s.get("email") or wer).strip()
        return {"name": _name(u.get("name") or s.get("name")), "mail": mail if RE_MAIL.fullmatch(mail) else "",
                "nummern": [] if u.get("gesperrt") else [str(n) for n in u.get("numbers", []) if re.fullmatch(r"[0-9]{2,5}", str(n))]}

    def _nummern_zu(self, mail: str) -> list[str]:
        """Interne Nummern zu einer Mailadresse: Am Telefon und in der App ist der Co-Moderator damit auch Moderator"""
        d = self.an.db.get("telrise-users", {})
        wer = next((k for k in d.get("users", {}) if mail.lower() in (k.lower(), str((d.get("seen", {}).get(k) or {}).get("email") or "").lower())), None)
        return self._benutzer(wer)["nummern"] if wer else []

    def _webinar_neu(self, wer: str, nummer: str = "", ich=None) -> dict:
        """ich = {"name", "mail"} aus dem Kalender; gilt nur, wo Telrise selbst nichts weiß"""
        u, ich = self._benutzer(wer), ich if isinstance(ich, dict) else {}
        mail = str(ich.get("mail") or "").strip()
        nummern = list(dict.fromkeys([*([nummer] if re.fullmatch(r"[0-9]{2,5}", nummer) else []), *u["nummern"]]))
        name = u["name"] or _name(ich.get("name")) or next((_name(a["name"]) for a in self.an.daten().anschluesse if a["nummer"] in nummern), "") or "Moderator"
        return {"gast": secrets.token_hex(16), "moderatoren": [{
            "name": name, "mail": u["mail"] or (mail if RE_MAIL.fullmatch(mail) else ""), "nummern": nummern,
            "code": secrets.token_hex(16), "ich": True, "stand": ""}]}

    def finden(self, rid: str, wer: str, admin: bool = False, nummer: str = "") -> dict | None:
        """Eigenes Webinar; ohne Benutzer zur Nummer (App) zählt die Nummer, die es angelegt hat"""
        r = next((r for r in self.dok()["liste"] if r["id"] == rid and r.get("webinar")), None)
        return r if r and (admin or (wer and r["von"] == wer) or (nummer and r.get("nummer") == nummer)) else None

    def moderatoren(self, r: dict) -> list[dict]:
        return [{"name": m["name"], "mail": m["mail"], "ich": bool(m.get("ich")), "stand": m.get("stand") or "", "link": self._link(m["code"])}
                for m in r["webinar"]["moderatoren"]]

    def moderatoren_setzen(self, rid: str, eingabe, wer: str) -> dict:
        """Co-Moderatoren ganz ersetzen: Wer bleibt, behält seinen Link, wer neu ist, bekommt ihn per Mail, wer fehlt, verliert ihn"""
        if not isinstance(eingabe, list) or len(eingabe) > MODERATOREN - 1:
            raise ValueError(f"Höchstens {MODERATOREN - 1} Co-Moderatoren.")
        neu = {}
        for x in eingabe:
            x = x if isinstance(x, dict) else {}
            mail = str(x.get("mail") or "").strip()
            if not RE_MAIL.fullmatch(mail):
                raise ValueError(f"{mail[:80] or 'Co-Moderator'}: keine gültige E-Mail-Adresse.")
            neu[mail.lower()] = (_name(x.get("name")) or _name(mail.partition("@")[0]), mail)
        with self.lock:
            d = self.dok()
            r = next(r for r in d["liste"] if r["id"] == rid)
            da = {m["mail"].lower(): m for m in r["webinar"]["moderatoren"] if not m.get("ich")}
            ich = [m for m in r["webinar"]["moderatoren"] if m.get("ich")]
            r["webinar"]["moderatoren"] = ich + [da.get(k) or {
                "name": name, "mail": mail, "nummern": self._nummern_zu(mail), "code": secrets.token_hex(16), "ich": False, "stand": ""}
                for k, (name, mail) in neu.items() if k not in {m["mail"].lower() for m in ich}]
            self.an.db.put(DOK, d)
        self.geaendert()
        return self.einladen(rid, wer)

    def geaendert(self) -> None:
        """Neue und entzogene Links gleich an die Brücke, sonst erst nach bis zu 15 s"""
        f = getattr(self, "bruecke", None)
        if f:
            threading.Thread(target=f, daemon=True, name="webinar-links").start()

    def einladen(self, rid: str, wer: str, erneut: bool = False) -> dict:
        """Mail mit dem persönlichen Link an alle Moderatoren, die noch keine haben; gibt die Reservierung mit dem Stand zurück"""
        r = next(r for r in self.dok()["liste"] if r["id"] == rid)
        raum, faeden = self.raum(r["raum"]), []
        for m in r["webinar"]["moderatoren"]:
            if not m["mail"] or m.get("stand") == "unterwegs" or (m.get("stand") == "gesendet" and not erneut):
                continue
            link = self._link(m["code"])
            with self.lock:
                zeiten = self.mails[wer] = [t for t in self.mails.get(wer, []) if t > self.uhr() - 3600]
                darf = bool(link) and mail_moeglich() and len(zeiten) < MAILS_STUNDE
                if darf:
                    zeiten.append(self.uhr())
            self._stand(rid, m["code"], "unterwegs" if darf else "fehler")
            if darf:
                faeden.append(threading.Thread(target=self._mail, args=(r, raum, m, link), daemon=True, name="webinar-mail"))
                faeden[-1].start()
        bis = time.monotonic() + MAIL_WARTEN
        for f in faeden:
            f.join(max(0, bis - time.monotonic()))
        return next((r for r in self.dok()["liste"] if r["id"] == rid), r)

    def _stand(self, rid: str, code: str, stand: str) -> None:
        with self.lock:
            d = self.dok()
            for r in d["liste"]:
                for m in (r.get("webinar") or {}).get("moderatoren", []) if r["id"] == rid else []:
                    if m["code"] == code:
                        m["stand"] = stand
            self.an.db.put(DOK, d)

    def _mail(self, r: dict, raum: dict | None, m: dict, link: str) -> None:
        titel = r["titel"]
        z = [f"Sie moderieren das Webinar {titel}.", "", f"Ihr persönlicher Link: {link}", "",
             "Mit diesem Link sind Sie zu sehen und zu hören, geben Teilnehmern das Wort und beantworten Fragen. Bitte geben Sie ihn nicht weiter.",
             "Die Uhrzeit steht im Kalendertermin. Der Link dort ist für Teilnehmer, benutzen Sie als Moderator diesen hier."]
        if raum and m["nummern"]:
            z.append(f"Am Telefon oder in der App sind Sie unter der Nummer {raum['nummer']} ebenfalls Moderator.")
        if m.get("ich"):
            z.append("Co-Moderatoren wählen Sie im Kalender-Add-in für Outlook oder in Telrise unter „Konferenz reservieren“.")
        try:
            import jitsi
            jitsi.send_mail([m["mail"]], f"Webinar moderieren: {titel}", "\n".join(z) + "\n")
            stand = "gesendet"
        except Exception as e:  # noqa: BLE001 - der Link steht auch in Telrise
            print(f"Reservierung {r['id']}: Mail an einen Moderator gescheitert ({type(e).__name__})", flush=True)
            stand = "fehler"
        self._stand(r["id"], m["code"], stand)

    def webinar_termine(self) -> dict[str, dict]:
        """Raum -> {"termine": [{"id", "titel", "gast", "praesentatoren"}], "telefon": {Nummer: Termin-id}} für die Brücke. telefon: welches
        Webinar gemeint ist, wenn ein Moderator den Raum anruft und noch keines läuft: das nächste laut Kalender, sonst das neueste"""
        jetzt, beginn, aus = self.uhr(), {}, {}
        for t in self.kalendertermine().values():
            for b, rid in t:
                if rid not in beginn or abs(b - jetzt) < abs(beginn[rid] - jetzt):
                    beginn[rid] = b

        def rang(r):
            b = r["beginn"] or beginn.get(r["id"])
            return (0, abs(b - jetzt)) if b else (1, -r.get("angelegt", 0))
        for r in sorted((r for r in reversed(self.dok()["liste"]) if r.get("webinar") and (not r["beginn"] or r["ende"] > jetzt - 86400)), key=rang):
            e = aus.setdefault(r["raum"], {"termine": [], "telefon": {}})
            e["termine"].append({"id": r["id"], "titel": r["titel"], "gast": r["webinar"]["gast"], "praesentatoren": [
                {"name": m["name"], "nummern": m["nummern"], "code": m["code"]} for m in r["webinar"]["moderatoren"]]})
            for m in r["webinar"]["moderatoren"]:
                for n in m["nummern"]:
                    e["telefon"].setdefault(n, r["id"])
        return aus

    def anlegen(self, b: dict, wer: str, nummern: set[str], admin: bool) -> dict:
        raum = self.raum(str(b.get("raum") or ""))
        if raum is None or not (raum["frei"] or admin):
            raise ValueError("Diesen Raum können Sie nicht reservieren.")
        titel = re.sub(r"[\x00-\x1f\x7f]+", " ", str(b.get("titel") or "")).strip()[:120] or "Konferenz"
        beginn, ende = zeitpunkt(b.get("beginn")), zeitpunkt(b.get("ende"))
        jetzt = self.uhr()
        if not beginn < ende <= beginn + 86400:
            raise ValueError("Das Ende muss nach dem Beginn liegen, höchstens 24 Stunden.")
        if ende < jetzt or beginn > jetzt + 2 * 365 * 86400:
            raise ValueError("Der Termin liegt in der Vergangenheit oder zu weit in der Zukunft.")
        anwahl = []
        for x in b.get("anwahl") or []:
            nr = re.sub(r"[\s()/.-]", "", str(x))
            if not re.fullmatch(r"\+?[0-9]{2,20}", nr) or re.fullmatch(r"0*11[02]", nr):
                raise ValueError(f"Rufnummer {x}: nur Ziffern, zum Beispiel 0171 1234567.")
            if nr not in anwahl:
                anwahl.append(nr)
        if len(anwahl) > HOECHSTENS:
            raise ValueError(f"Höchstens {HOECHSTENS} Teilnehmer anrufen.")
        absender = str(b.get("absender") or "")
        if anwahl and absender not in ({a["nummer"] for a in self.an.daten().anschluesse} if admin else nummern):
            raise ValueError("Bitte den eigenen Anschluss wählen, über den angerufen wird.")
        with self.lock:
            d = self.dok()
            d["liste"] = [r for r in d["liste"] if not r["beginn"] or r["ende"] > jetzt - 30 * 86400]
            for r in d["liste"]:
                if r["raum"] == raum["nummer"] and r["beginn"] < ende and beginn < r["ende"]:
                    raise ValueError("Der Raum ist von {} bis {} schon reserviert.".format(
                        *(time.strftime("%d.%m. %H:%M", time.localtime(r[k])) for k in ("beginn", "ende"))))
            r = {"id": secrets.token_hex(8), "raum": raum["nummer"], "titel": titel, "beginn": beginn, "ende": ende, "anwahl": anwahl,
                 "absender": absender if anwahl else "", "von": wer, **({"webinar": self._webinar_neu(wer), "angelegt": jetzt} if raum["webinar"] else {})}
            self.an.db.put(DOK, {**d, "liste": [*d["liste"], r]})
        return self._fertig(r, wer)

    def _fertig(self, r: dict, wer: str) -> dict:
        if not r.get("webinar"):
            return r
        self.geaendert()
        return self.einladen(r["id"], wer)

    def anlegen_offen(self, raum_nr: str, wer: str, nummer: str = "", b=None) -> dict:
        """Reservierung ohne Zeit für das Kalender-Plugin; die Zeit steht im Kalendereintrag. b kann bei Webinaren titel und ich nennen"""
        b = b if isinstance(b, dict) else {}
        raum = self.raum(raum_nr)
        if raum is None or not raum["frei"]:
            raise ValueError("Diesen Raum können Sie nicht reservieren.")
        with self.lock:
            d = self.dok()
            jetzt = self.uhr()
            r = {"id": secrets.token_hex(8), "raum": raum["nummer"], "titel": raum["name"], "beginn": 0, "ende": 0, "anwahl": [],
                 "absender": "", "von": wer, "angelegt": jetzt}
            if raum["webinar"]:
                r.update(titel=re.sub(r"[\x00-\x1f\x7f]+", " ", str(b.get("titel") or "")).strip()[:120] or raum["name"], nummer=nummer,
                         webinar=self._webinar_neu(wer, nummer, b.get("ich")))
            offen = [x for x in d["liste"] if not x["beginn"] and x.get("angelegt", 0) > jetzt - 400 * 86400][-499:]
            self.an.db.put(DOK, {**d, "liste": [*(x for x in d["liste"] if x["beginn"]), *offen, r]})
        return self._fertig(r, wer)

    def loeschen(self, rid: str, wer: str, admin: bool) -> bool:
        with self.lock:
            d = self.dok()
            neu = [r for r in d["liste"] if r["id"] != rid or not (admin or r["von"] == wer)]
            if len(neu) == len(d["liste"]):
                return False
            self.an.db.put(DOK, {**d, "liste": neu})
        self.geaendert()
        return True

    # ---- automatische Einwahl
    def faellig(self) -> list[tuple[dict, str, str]]:
        """[(Reservierung, Nummer, Absender)], die jetzt angerufen werden"""
        jetzt, d = self.uhr(), self.dok()
        aus = []
        nach_id = {r["id"]: r for r in d["liste"]}
        plan = [(r, r["beginn"], nr, r["absender"]) for r in d["liste"] for nr in r["anwahl"]]
        anschluesse = {a["nummer"] for a in self.an.daten().anschluesse}
        for nummer, termine in self.kalendertermine().items():
            if nummer in d["auto"] and nummer in anschluesse:
                plan += [(nach_id[rid], beginn, nummer, nummer) for beginn, rid in termine if rid in nach_id]
        for r, beginn, nr, absender in plan:
            k = (r["id"], int(beginn), nr)
            if beginn <= jetzt < beginn + KARENZ and k not in self.gerufen:
                self.gerufen[k] = jetzt
                aus.append((r, nr, absender))
        self.gerufen = {k: t for k, t in self.gerufen.items() if t > jetzt - 86400}
        return aus

    def anrufen(self, r: dict, nr: str, absender: str) -> None:
        raum = self.raum(r["raum"])
        if raum is None:
            return
        ziel = "00" + nr[1:] if nr.startswith("+") else nr
        self.an.ami.run({"Action": "Originate", "Channel": f"Local/{ziel}@konferenz-wahl/n", "Context": "konferenz-einwahl",
                         "Exten": f"a{raum['id']}" if raum["art"] == "audio" else f"v{raum['nummer']}", "Priority": "1", "Timeout": "45000",
                         "Async": "true", "CallerID": f'"Konferenz" <{raum["nummer"]}>', "Variable": f"__KONFNR={absender},KONFZIEL={ziel}"})

    def takt(self) -> None:
        for r, nr, absender in self.faellig():
            try:
                self.anrufen(r, nr, absender)
            except Exception as e:  # noqa: BLE001
                print(f"Reservierung {r['id']}: Einwahl nicht gestartet ({type(e).__name__})", flush=True)
            else:
                print(f"Reservierung {r['id']}: Einwahl gestartet", flush=True)

    def ansage(self) -> None:
        import ki_einstellung
        if not (self.an.sounds / f"{ANSAGE}.wav").exists():
            s = self.an.sprache
            t, stimme, tempo = s.eingabe({"text": ANSAGE_TEXT})
            ki_einstellung.wav_schreiben(self.an.sounds, ANSAGE, s.fuer_telefon(s.vorlesen(t, stimme, tempo)))

    def ansage_sicher(self) -> None:
        try:
            self.ansage()
        except Exception as e:  # noqa: BLE001 – ohne Ansage hört der Angerufene einen Signalton
            print(f"Reservierungen: Ansage nicht erzeugt ({type(e).__name__})", flush=True)

    def start(self) -> None:
        def lauf():
            while True:
                time.sleep(5)
                try:
                    if not getattr(self.an, "passiv", False):       # Redundanz: nur der aktive Server ruft an
                        self.takt()
                except Exception as e:  # noqa: BLE001
                    print(f"Reservierungen: {type(e).__name__}: {e}", flush=True)
        threading.Thread(target=lauf, daemon=True, name="reservierungen").start()


def mail_moeglich() -> bool:
    return bool(os.environ.get("VM_SMTP_HOST", "").strip() and os.environ.get("VM_SMTP_USER", "").strip())


def raum_aussen(r: dict) -> dict:
    """Raum für die Kalender; webinar nur, wenn es einer ist"""
    return {**{k: r[k] for k in ("art", "nummer", "name")}, **({"webinar": True} if r["webinar"] else {})}


def register(app, an, demo: bool = False) -> Reservierungen:
    def termine() -> dict:
        p = app.config.get("PRAESENZ")
        return p.konferenztermine() if p is not None else {}
    v = Reservierungen(an, termine)
    app.config["RESERVIERUNG"] = v
    v.bruecke = app.config.get("VK_EINSTELLUNGEN")
    basis = Path(__file__).resolve().parent

    def wer() -> tuple[str, set[str], bool]:
        """(Kennung, eigene Anschlüsse, Administrator)"""
        f = (app.config.get("AUTH") or {}).get("whoami")
        u = (f() if f else None) or {"admin": True, "key": ""}
        nummern = an.db.get("telrise-users", {}).get("users", {}).get(u.get("key", ""), {}).get("numbers", [])
        return str(u.get("key") or ""), {str(n) for n in nummern}, bool(u.get("admin"))

    def aussen(r: dict) -> dict:
        text, ort = v.einladung(r)
        aus = {**{k: x for k, x in r.items() if k != "webinar"}, "text": text, "ort": ort}
        return {**aus, "moderatoren": v.moderatoren(r)} if r.get("webinar") else aus

    @app.get("/static/reservierung.js")
    def reservierung_js():
        return send_file(basis / "static" / "reservierung.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/reservierung")
    def res_lesen():
        kennung, nummern, admin = wer()
        d, jetzt = v.dok(), time.time()
        # offene Reservierungen: Beginn aus dem Kalender, sobald der Termin dort steht (Kalender reichen 24 h voraus)
        bekannt: dict[str, float] = {}
        for t in v.kalendertermine().values():
            for beginn, rid in t:
                bekannt[rid] = min(beginn, bekannt.get(rid, beginn))
        for r in d["liste"]:
            if not r["beginn"] and r["id"] in bekannt:
                r["kalender"] = bekannt[r["id"]]
        anschluesse = [{"nummer": a["nummer"], "name": a["name"]} for a in an.daten().anschluesse if admin or a["nummer"] in nummern]
        return jsonify(ok=True, admin=admin, mail=mail_moeglich(), anschluesse=[{**a, "auto": a["nummer"] in d["auto"]} for a in anschluesse],
                       raeume=[r if admin else raum_aussen(r) for r in v.raeume() if admin or r["frei"]],
                       liste=[aussen(r) if admin or r["von"] == kennung else {k: r[k] for k in ("raum", "beginn", "ende")}
                              for r in sorted(d["liste"], key=lambda r: r["beginn"] or r.get("kalender") or 1e12)
                              if (r["ende"] > jetzt if r["beginn"] else admin or r["von"] == kennung)])

    @app.post("/api/reservierung")
    def res_anlegen():
        b = request.get_json(silent=True)
        kennung, nummern, admin = wer()
        try:
            r = v.anlegen(b if isinstance(b, dict) else {}, kennung, nummern, admin)
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        if not demo:
            threading.Thread(target=v.ansage_sicher, daemon=True, name="ansage").start()
        return jsonify(ok=True, **aussen(r))

    @app.delete("/api/reservierung/<rid>")
    def res_loeschen(rid):
        kennung, _, admin = wer()
        if not v.loeschen(rid, kennung, admin):
            abort(404)
        return jsonify(ok=True)

    @app.put("/api/reservierung/<rid>/moderatoren")
    def res_moderatoren(rid):
        """{"moderatoren": [{"name", "mail"}]}: Co-Moderatoren eines Webinars"""
        kennung, _, admin = wer()
        if v.finden(rid, kennung, admin) is None:
            abort(404)
        try:
            r = v.moderatoren_setzen(rid, (request.get_json(silent=True) or {}).get("moderatoren"), kennung)
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, moderatoren=v.moderatoren(r), mail=mail_moeglich())

    @app.get("/api/reservierung/<rid>.ics")
    def res_ics(rid):
        kennung, _, admin = wer()
        r = next((r for r in v.dok()["liste"] if r["id"] == rid and r["beginn"] and (admin or r["von"] == kennung)), None)
        if r is None:
            abort(404)
        return Response(ics(r, *v.einladung(r)), mimetype="text/calendar",
                        headers={"Content-Disposition": f'attachment; filename="konferenz-{rid[:6]}.ics"'})

    # ---- Plugin im Apple-Kalender (Mac-App); den App-Schlüssel prüft phoneapp.client_guard
    def app_nummer() -> str:
        """Anschluss des Geräts; ValueError, wenn es nicht zu dieser App gehört (X-Telrise-Geheim)"""
        geraet = str(request.args.get("device") or "")
        p = app.config["PHONEAPP_MOBILE"]
        m = p["account"](geraet)
        if not m:
            raise ValueError("Dieses Gerät ist in Telrise nicht angelegt.")
        p["pruefen"](geraet)
        return str(m["number"])

    def benutzer(nummer: str) -> str:
        """Benutzer mit dieser Nummer, damit die Reservierung auf seiner Seite steht"""
        nutzer = an.db.get("telrise-users", {}).get("users", {})
        return next((k for k in sorted(nutzer) if nummer in map(str, nutzer[k].get("numbers", []))), "")

    @app.get("/client/v1/reservierung")
    def res_app_raeume():
        try:
            app_nummer()
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        dom = str(an.db.get("telrise-jitsi", {}).get("domain") or "")
        return jsonify(ok=True, jitsi=f"https://{dom}" if dom else "",
                       raeume=[raum_aussen(r) for r in v.raeume() if r["frei"]])

    @app.post("/client/v1/reservierung")
    def res_app_anlegen():
        b = request.get_json(silent=True)
        try:
            nummer = app_nummer()
            r = v.anlegen_offen(str((b if isinstance(b, dict) else {}).get("raum") or ""), benutzer(nummer), nummer, b)
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        if not demo:
            threading.Thread(target=v.ansage_sicher, daemon=True, name="ansage").start()
        raum, (text, ort) = v.raum(r["raum"]), v.einladung(r)
        if r.get("webinar"):                         # der Kalender zeigt das allen Eingeladenen
            wege = [{"titel": "Webinar", "url": ort}] if ort.startswith("https:") else []
            wege.append({"titel": "Nur zuhören", "url": f"tel:{raum['rufnummer'] or raum['nummer']}"})
            return jsonify(ok=True, titel=r["titel"], wege=wege, text=text, id=r["id"], moderatoren=v.moderatoren(r), mail=mail_moeglich())
        wege = [{"titel": "Mit Bild", "url": f"sip:{raum['adresse']}"}] if raum["adresse"] else []
        if raum["rufnummer"]:
            wege.append({"titel": "Telefon", "url": f"tel:{raum['rufnummer']}" + (f",,{raum['pin']}" if raum["pin"] else "")})
        if not wege:                                 # nur im Haus erreichbar
            wege.append({"titel": "Im Haus", "url": f"tel:{raum['nummer']}"})
        return jsonify(ok=True, titel=raum["name"], wege=wege, text=text)

    @app.route("/client/v1/reservierung/<rid>/moderatoren", methods=["GET", "PUT"])
    def res_app_moderatoren(rid):
        try:
            nummer = app_nummer()
            kennung = benutzer(nummer)
            r = v.finden(rid, kennung, nummer=nummer)
            if r is None:
                raise ValueError("Dieses Webinar gibt es in Telrise nicht mehr oder es gehört jemand anderem.")
            if request.method == "PUT":
                r = v.moderatoren_setzen(rid, (request.get_json(silent=True) or {}).get("moderatoren"), kennung or nummer)
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, moderatoren=v.moderatoren(r), mail=mail_moeglich())

    @app.put("/api/reservierung/auto/<nr>")
    def res_auto(nr):
        """{"an": bool}: diesen Anschluss zum Beginn der Konferenzen aus seinem Kalender anrufen"""
        _, nummern, admin = wer()
        an_ = (request.get_json(silent=True) or {}).get("an")
        if not isinstance(an_, bool) or nr not in {a["nummer"] for a in an.daten().anschluesse} or not (admin or nr in nummern):
            abort(404)
        with v.lock:
            d = v.dok()
            d["auto"] = sorted((set(d["auto"]) | {nr}) if an_ else (set(d["auto"]) - {nr}))
            an.db.put(DOK, d)
        return jsonify(ok=True)

    @app.put("/api/reservierung/raeume")
    def res_raeume():
        """{"raeume": [Nummern]}: was Benutzer reservieren dürfen (nur Administrator, portal.py lässt andere nicht durch)"""
        b = (request.get_json(silent=True) or {}).get("raeume")
        da = {r["nummer"] for r in v.raeume()}
        if not isinstance(b, list) or not set(map(str, b)) <= da:
            return jsonify(ok=False, error="Unbekannter Raum."), 400
        with v.lock:
            an.db.put(DOK, {**v.dok(), "raeume": sorted(set(map(str, b)))})
        return jsonify(ok=True)

    if not demo:
        v.start()
    return v
