"""Konferenzen reservieren (nur ohne CME): Zeitfenster für einen Raum der Audio- oder Videobrücke, Einladung als Kalendereintrag
(ICS) und automatische Einwahl: Zum Beginn ruft die Anlage die Teilnehmer an, mit der Taste 1 sind sie in der Konferenz.

Wer angerufen wird: die Nummern aus der Reservierung und jeder Anschluss, in dessen verbundenem Kalender (praesenz.py) der
Eintrag steht und der „automatisch einwählen“ eingeschaltet hat. Die Anlage erkennt ihn an telrise-konferenz:<id> im Text;
es gilt die Zeit im Kalender, ein verschobener Termin zieht die Einwahl also mit.
Offene Reservierungen (beginn 0) legt das Plugin im Apple-Kalender an (Mac-App, TelriseMacJitsi): Der Kalender nennt ihm die Zeit
des Termins nicht. Die Zeit kommt dann allein aus dem in Telrise verbundenen Kalender; bis dahin hält sie keinen Raum frei.
Dokument reservierungen: {"raeume": [Nummern, die Benutzer reservieren dürfen], "auto": [Anschlüsse], "liste": [...]}.
Das Plugin benutzt /client/v1/reservierung (App-Schlüssel, Gerät an seine App gebunden)."""
from __future__ import annotations

import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from flask import Response, abort, jsonify, request, send_file

import videokonferenz

DOK = "reservierungen"
ANSAGE = "konferenz-beginnt"
ANSAGE_TEXT = "Ihre Konferenz beginnt. Zum Teilnehmen drücken Sie bitte die 1."
KARENZ = 300                # s nach dem Beginn, in denen eine verpasste Einwahl (Neustart) noch nachgeholt wird
HOECHSTENS = 20             # Nummern je Reservierung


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


class Reservierungen:
    def __init__(self, an, kalendertermine=lambda: {}, uhr=time.time):
        self.an, self.kalendertermine, self.uhr = an, kalendertermine, uhr
        self.lock = threading.RLock()
        self.gerufen: dict[tuple, float] = {}       # (id, Beginn, Nummer) -> Zeit: jeder Anruf nur einmal

    def dok(self) -> dict:
        d = self.an.db.get(DOK, {})
        d = d if isinstance(d, dict) else {}
        return {"raeume": d.get("raeume"), "auto": d.get("auto") or [], "liste": d.get("liste") or []}

    def raeume(self) -> list[dict]:
        """Alle Räume beider Brücken; frei = Benutzer dürfen reservieren (Standard: Räume ohne PIN)"""
        d, erlaubt = self.an.daten(), self.dok()["raeume"]
        ruf = {r["ziel"]: r["e164"] for r in d.rufnummern}
        aus = [{"art": "audio", "nummer": r["number"], "id": r["id"], "name": r["name"], "pin": r.get("pin") or "", "adresse": "",
                "rufnummer": ruf.get(r["number"], "")} for r in d.konferenzen]
        aus += [{"art": "video", "nummer": r["number"], "id": 0, "name": r["name"], "pin": "", "rufnummer": ruf.get(r["number"], ""),
                 "adresse": f"{r['adresse']}@{r['domain']}" if r["adresse"] and r["domain"] else ""} for r in videokonferenz.raeume(self.an.db)]
        return [{**r, "frei": r["nummer"] in erlaubt if erlaubt is not None else not r["pin"]} for r in aus]

    def raum(self, nummer: str) -> dict | None:
        return next((r for r in self.raeume() if r["nummer"] == nummer), None)

    def einladung(self, r: dict) -> tuple[str, str]:
        """(Text, Ort) für den Kalendereintrag"""
        raum = self.raum(r["raum"])
        if raum is None:
            return "Den Raum dieser Reservierung gibt es nicht mehr.", ""
        z = [f"{'Videokonferenz' if raum['art'] == 'video' else 'Telefonkonferenz'} {raum['name']}", ""]
        if raum["adresse"]:
            z.append(f"Mit Bild: sip:{raum['adresse']}")
        if raum["rufnummer"]:
            z.append(f"Telefon: {raum['rufnummer']}" + (f", PIN {raum['pin']}" if raum["pin"] else ""))
            z.append(f"Direkt einwählen: tel:{raum['rufnummer']}" + (f",,{raum['pin']}#" if raum["pin"] else ""))
        z.append(f"Im Haus: {raum['nummer']}" + (f", PIN {raum['pin']}" if raum["pin"] else ""))
        z += ["", f"telrise-konferenz:{r['id']}"]
        return "\n".join(z), (f"sip:{raum['adresse']}" if raum["adresse"] else raum["rufnummer"] or f"Telefon {raum['nummer']}")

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
                 "absender": absender if anwahl else "", "von": wer}
            self.an.db.put(DOK, {**d, "liste": [*d["liste"], r]})
        return r

    def anlegen_offen(self, raum_nr: str, wer: str) -> dict:
        """Reservierung ohne Zeit für das Kalender-Plugin; die Zeit steht im Kalendereintrag"""
        raum = self.raum(raum_nr)
        if raum is None or not raum["frei"]:
            raise ValueError("Diesen Raum können Sie nicht reservieren.")
        with self.lock:
            d = self.dok()
            jetzt = self.uhr()
            r = {"id": secrets.token_hex(8), "raum": raum["nummer"], "titel": raum["name"], "beginn": 0, "ende": 0, "anwahl": [],
                 "absender": "", "von": wer, "angelegt": jetzt}
            offen = [x for x in d["liste"] if not x["beginn"] and x.get("angelegt", 0) > jetzt - 400 * 86400][-499:]
            self.an.db.put(DOK, {**d, "liste": [*(x for x in d["liste"] if x["beginn"]), *offen, r]})
        return r

    def loeschen(self, rid: str, wer: str, admin: bool) -> bool:
        with self.lock:
            d = self.dok()
            neu = [r for r in d["liste"] if r["id"] != rid or not (admin or r["von"] == wer)]
            if len(neu) == len(d["liste"]):
                return False
            self.an.db.put(DOK, {**d, "liste": neu})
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


def register(app, an, demo: bool = False) -> Reservierungen:
    def termine() -> dict:
        p = app.config.get("PRAESENZ")
        return p.konferenztermine() if p is not None else {}
    v = Reservierungen(an, termine)
    app.config["RESERVIERUNG"] = v
    basis = Path(__file__).resolve().parent

    def wer() -> tuple[str, set[str], bool]:
        """(Kennung, eigene Anschlüsse, Administrator)"""
        f = (app.config.get("AUTH") or {}).get("whoami")
        u = (f() if f else None) or {"admin": True, "key": ""}
        nummern = an.db.get("telrise-users", {}).get("users", {}).get(u.get("key", ""), {}).get("numbers", [])
        return str(u.get("key") or ""), {str(n) for n in nummern}, bool(u.get("admin"))

    def aussen(r: dict) -> dict:
        text, ort = v.einladung(r)
        return {**r, "text": text, "ort": ort}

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
        return jsonify(ok=True, admin=admin, anschluesse=[{**a, "auto": a["nummer"] in d["auto"]} for a in anschluesse],
                       raeume=[r if admin else {k: r[k] for k in ("art", "nummer", "name")} for r in v.raeume() if admin or r["frei"]],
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
                       raeume=[{k: r[k] for k in ("art", "nummer", "name")} for r in v.raeume() if r["frei"]])

    @app.post("/client/v1/reservierung")
    def res_app_anlegen():
        b = request.get_json(silent=True)
        try:
            nummer = app_nummer()
            r = v.anlegen_offen(str((b if isinstance(b, dict) else {}).get("raum") or ""), benutzer(nummer))
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        if not demo:
            threading.Thread(target=v.ansage_sicher, daemon=True, name="ansage").start()
        raum, (text, _ort) = v.raum(r["raum"]), v.einladung(r)
        wege = [{"titel": "Mit Bild", "url": f"sip:{raum['adresse']}"}] if raum["adresse"] else []
        if raum["rufnummer"]:
            wege.append({"titel": "Telefon", "url": f"tel:{raum['rufnummer']}" + (f",,{raum['pin']}" if raum["pin"] else "")})
        if not wege:                                 # nur im Haus erreichbar
            wege.append({"titel": "Im Haus", "url": f"tel:{raum['nummer']}"})
        return jsonify(ok=True, titel=raum["name"], wege=wege, text=text)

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
