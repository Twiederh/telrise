"""
vmapps.py - Fax-Empfang und Sprachmenues (IVR) mit Asterisk fuer telrise

Asterisk-Seite (Container telrise-voicemail):
  telrise/extensions_cme.conf   von hier erzeugt: [telrise-numbers] mit den Fax- und IVR-Nummern,
                            je IVR ein Kontext [ivr-<id>]
  telrise/sounds/ivr-<id>.wav   Ansagen (hochgeladen, mit ffmpeg auf 8 kHz mono umgerechnet)
  voicemail/fax/            empfangene Faxe als PDF + JSON (fax-mail.py), per Mail verschickt
  voicemail/fax/out/        zu sendende Faxe (PDF, Fax-TIFF, Auftrag als JSON, Ergebnis vom Dialplan)

Router-Seite: je Fax- und IVR-Nummer ein Dial-Peer zu Asterisk.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

from flask import jsonify, request, send_file

import faxablage
import menue
from db import open_db
from faxablage import fax_text

RE_NUM = re.compile(r"^\+?[0-9*#]{1,32}$")
RE_EMAIL = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
RE_NAME = menue.RE_NAME
KEYS = menue.TASTEN
FAX_DESC = "Fax (Asterisk)"
IVR_DESC = "IVR (Asterisk)"


AppError = menue.MenueFehler


def dial_target(num: str) -> str:
    # Anruf zurueck an CME (Endpunkt "cme" in pjsip.conf)
    return f"Dial(PJSIP/{num}@cme,60)"


def action_lines(a: dict, mbid) -> list[str]:
    kind, target = a.get("action", ""), a.get("target", "")
    if kind == "dial":
        return ["Playback(transfer)", dial_target(target), "Hangup()"]
    if kind == "ivr":
        return [f"Goto(ivr-{target},s,1)"]
    if kind == "queue":
        return [f"Goto(queue-run,q{target},1)"]
    if kind == "conf":
        return [f"Goto(conf-{target},s,1)"]       # Konferenzraum (features.py), mit PIN-Abfrage
    if kind == "voicemail":
        return [f"VoiceMail({mbid(target)}@default,u)", "Hangup()"]
    if kind == "repeat":
        return ["Goto(s,menu)"]
    return ["Playback(vm-goodbye)", "Hangup()"]


def wahlplan(d: dict, dn_numbers: list[str], sounds: Path, mbid, namen: dict[str, str] | None = None) -> str:
    """extensions_cme.conf: [telrise-numbers] mit Fax- und Menue-Nummern, dazu je Menue ein Kontext [ivr-<id>].
    namen: Nummer -> Name der DNs (Spracherkennung); Saetze ivr-<id>-<v|f>-<ext>.wav nur, wenn die Datei da ist."""
    def satz(i: dict, art: str, ext: str) -> str | None:
        datei = menue.satz_datei("ivr", i["id"], art, ext)
        return f"/etc/asterisk/telrise/sounds/{datei}" if (sounds / f"{datei}.wav").exists() else None

    out = ["; Von telrise erzeugt - Aenderungen hier gehen verloren.", "", "[telrise-numbers]"]
    for f in d["fax"]:
        out += [f"exten => {f['number']},1,Set(FAXMAIL={f['email']})",
                f" same => n,Set(FAXNAME={re.sub(r'[,()]', ' ', f['name']) or f['number']})",
                f" same => n,Set(FAXNUM={f['number']})",
                " same => n,Goto(telrise-fax,s,1)"]
    for ivr in d["ivrs"]:
        if ivr.get("number"):
            out.append(f"exten => {ivr['number']},1,Goto(ivr-{ivr['id']},s,1)")
    out += menue.kontexte(
        d["ivrs"], dn_numbers, lambda a: action_lines(a, mbid),
        lambda i: (f"/etc/asterisk/telrise/sounds/ivr-{i['id']}" if (sounds / f"ivr-{i['id']}.wav").exists() else "beep"),
        namen=namen or {}, satz=satz)
    return "\n".join(out) + "\n"


def register(app, router, apply, demo: bool, ctx: dict) -> dict:
    cfgdir: Path = ctx["cfgdir"]
    db = open_db(cfgdir)
    faxdir: Path = ctx["spool"] / "fax"
    outdir: Path = faxdir / "out"         # gesendete Faxe
    sounds = cfgdir / "sounds"
    host_ip = ctx["host_ip"]
    ami = ctx["ami"]
    sprache = menue.Sprache(cfgdir / "tts-voices")

    # ---------------- Daten ----------------

    def data() -> dict:
        d = {"fax": [], "ivrs": []}
        d.update(db.get("telrise-apps", {}, strict=True))
        return d

    def dn_namen() -> dict[str, str]:
        """Nummer -> Name der DNs: was ein Menue per Durchwahl erreicht, fuer die Spracherkennung"""
        return {n["number"]: n.get("name") or "" for n in ctx["numbers"]()}

    def save(d: dict) -> None:
        cfgdir.mkdir(parents=True, exist_ok=True)
        dn_numbers = [n["number"] for n in ctx["numbers"]()]
        files = {"extensions_cme.conf": wahlplan(d, dn_numbers, sounds, ctx["mbid"], dn_namen())}
        db.put("telrise-apps", d)
        for name, text in files.items():
            tmp = cfgdir / f".{name}.tmp"
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(cfgdir / name)
        if not demo:
            ami.command("dialplan reload")

    # ---------------- Router ----------------

    def peers() -> list[dict]:
        out = router.show("show running-config | section dial-peer voice")
        res, cur = [], None
        for line in out.splitlines():
            m = re.match(r"^dial-peer voice (\d+)", line)
            if m:
                cur = {"tag": m.group(1), "pattern": "", "target": "", "desc": ""}
                res.append(cur)
                continue
            if cur is None:
                continue
            t = line.strip()
            if t.startswith("destination-pattern "):
                cur["pattern"] = t.split()[1]
            elif t.startswith("description "):
                cur["desc"] = t[12:]
            mm = re.match(r"session target ipv4:([\d.]+)", t)
            if mm:
                cur["target"] = mm.group(1)
        return res

    def peer_lines(number: str, desc: str, fax: bool, existing: list[dict]) -> list[str]:
        p = next((x for x in existing if x["pattern"] == number and x["target"] == host_ip), None)
        used = {int(x["tag"]) for x in existing}
        tag = p["tag"] if p else str(next(t for t in range(8100, 9000) if t not in used))
        if not p:
            existing.append({"tag": tag, "pattern": number, "target": host_ip, "desc": desc})
        lines = [f"dial-peer voice {tag} voip", f" description {desc}", f" destination-pattern {number}",
                 " session protocol sipv2", f" session target ipv4:{host_ip}:5060", " dtmf-relay rtp-nte",
                 " no vad"]
        if fax:
            # Fax nur unkomprimiert durchreichen (Asterisk empfaengt per G.711)
            lines += [" codec g711alaw", " fax protocol pass-through g711alaw"]
        else:
            lines.append(ctx["codec_line"]())
        return lines

    def remove_peer(number: str, existing: list[dict]) -> list[str]:
        p = next((x for x in existing if x["pattern"] == number and x["target"] == host_ip
                  and x["desc"].startswith((FAX_DESC, IVR_DESC))), None)
        if not p:
            return []
        existing.remove(p)
        return [f"no dial-peer voice {p['tag']} voip"]

    def sync_router(old_numbers: dict[str, tuple[str, bool]], new_numbers: dict[str, tuple[str, bool]]) -> dict:
        """old/new: {nummer: (beschreibung, fax)} -> Dial-Peers anlegen/entfernen."""
        existing = peers()
        lines = []
        for num in old_numbers:
            if num not in new_numbers:
                lines += remove_peer(num, existing)
        for num, (desc, fax) in new_numbers.items():
            have = any(x["pattern"] == num and x["target"] == host_ip for x in existing)
            if have and old_numbers.get(num) == (desc, fax):
                continue      # unveraendert und am Router vorhanden
            lines += peer_lines(num, desc, fax, existing)
        return apply(lines) if lines else {"ok": True, "error": None, "config": []}

    def ascii_desc(text: str) -> str:
        # IOS-Beschreibungen nur in ASCII
        for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("Ä", "Ae"), ("Ö", "Oe"), ("Ü", "Ue"), ("ß", "ss")):
            text = text.replace(a, b)
        return re.sub(r"[^A-Za-z0-9 _.,()/+\-]", "", text).strip()[:60]

    def routed(d: dict) -> dict[str, tuple[str, bool]]:
        r = {f["number"]: (ascii_desc(f"{FAX_DESC} {f['name'] or ''}"), True) for f in d["fax"]}
        r.update({i["number"]: (ascii_desc(f"{IVR_DESC} {i['name']}"), False) for i in d["ivrs"] if i.get("number")})
        return r

    def queue_list() -> list[dict]:
        return db.get("telrise-queues", {}, strict=True).get("queues", [])

    def conf_list() -> list[dict]:
        return db.get("telrise-conf", {}).get("rooms", [])

    def dial_targets() -> list[dict]:
        import queues
        return queues.dial_targets(ctx["numbers"](), cfgdir)

    def check_free(number: str, d: dict, own: str) -> None:
        taken = {f["number"]: f"Fax {f['number']}" for f in d["fax"]}
        taken.update({i["number"]: f"IVR {i['name']}" for i in d["ivrs"] if i.get("number")})
        taken.update({q["number"]: f"Warteschlange {q['name']}" for q in queue_list() if q.get("number")})
        for r in conf_list():
            taken.update({n: f"Konferenz {r['name']}" for n in (r.get("number"), r.get("external")) if n})
        taken.pop(own, None)
        if number in taken:
            raise AppError(f"{number} ist schon vergeben ({taken[number]}).")
        if any(n["number"] == number for n in ctx["numbers"]()):
            raise AppError(f"{number} ist eine Rufnummer (DN) eines Telefons.")
        if number == ctx["settings"]()["pilot"]:
            raise AppError(f"{number} ist die Voicemail-Nummer.")

    def apply_change(old: dict, new: dict) -> dict:
        res = sync_router(routed(old), routed(new))
        if res["ok"]:
            save(new)
        return res

    # ---------------- API ----------------

    @app.errorhandler(AppError)
    def on_err(e):
        return jsonify(ok=False, error=str(e)), 400

    def need():
        if not ctx["enabled"]:
            raise AppError("Asterisk ist nicht eingerichtet (VM_HOST_IP, VM_AMI_SECRET).")

    @app.get("/static/vmapps.js")
    def vmapps_js():
        return send_file(Path(__file__).resolve().parent / "static" / "vmapps.js",
                         mimetype="text/javascript", max_age=0)

    @app.get("/static/menue.js")
    def menue_js():
        return send_file(Path(__file__).resolve().parent / "static" / "menue.js",
                         mimetype="text/javascript", max_age=0)

    @app.get("/api/vmapps")
    def get_apps():
        if not ctx["enabled"]:
            return jsonify(ok=True, enabled=False)
        d = data()
        try:
            ps = {x["pattern"]: x["tag"] for x in peers() if x["target"] == host_ip}
        except Exception:
            ps = {}
        for f in d["fax"]:
            f["dialpeer"] = ps.get(f["number"], "")
        namen = dn_namen()
        erkennung = menue.erkennung() if any(i.get("sprache") for i in d["ivrs"]) else None   # sonst den Dienst nicht fragen
        unbekannt = menue.unbekannte(d["ivrs"], namen) if erkennung else {}
        for i in d["ivrs"]:
            i["dialpeer"] = ps.get(i.get("number", ""), "")
            i["greeting"] = (sounds / f"ivr-{i['id']}.wav").exists()
            i["ansage_veraltet"] = bool(saetze_offen(i, namen))
            i["unbekannt"] = unbekannt.get(i["id"], [])
            i["unbekannt_namen"] = menue.unbekannte_namen(i, i["unbekannt"])
            i.pop("erzeugt_saetze", None)
        boxes = [{"number": n, "id": ctx["mbid"](n)} for n in ctx["settings"]()["mailboxes"]]
        return jsonify(ok=True, enabled=True, mail=ctx["mail_ready"], fax=d["fax"], received=received(), sent=sent_list(),
                       ivrs=d["ivrs"], numbers=ctx["numbers"](), dial_targets=dial_targets(), mailboxes=boxes, keys=KEYS,
                       tts={**sprache.info(), "erkennung": erkennung},
                       queues=[{"id": q["id"], "name": q["name"]} for q in queue_list()],
                       confs=[{"id": str(r["id"]), "name": r["name"], "number": r["number"]} for r in conf_list()])

    # Fax-Nummern

    def fax_input(body: dict, d: dict, own: str) -> dict:
        number = str(body.get("number") or "").strip()
        if not RE_NUM.match(number):
            raise AppError("Ungueltige Faxnummer.")
        email = str(body.get("email") or "").strip()
        if not RE_EMAIL.match(email):
            raise AppError("Ungueltige E-Mail-Adresse.")
        name = str(body.get("name") or "").strip()
        if name and not RE_NAME.match(name):
            raise AppError("Name: Buchstaben, Ziffern und . , ( ) / + - erlaubt.")
        check_free(number, d, own)
        return {"number": number, "email": email, "name": name}

    @app.post("/api/vmapps/fax")
    def add_fax():
        need()
        d = data()
        old = json.loads(json.dumps(d))
        d["fax"].append(fax_input(request.get_json(force=True) or {}, d, ""))
        res = apply_change(old, d)
        return jsonify(res), (200 if res["ok"] else 400)

    @app.put("/api/vmapps/fax/<number>")
    def edit_fax(number):
        need()
        d = data()
        old = json.loads(json.dumps(d))
        i = next((k for k, f in enumerate(d["fax"]) if f["number"] == number), None)
        if i is None:
            raise AppError(f"Faxnummer {number} gibt es nicht.")
        d["fax"][i] = fax_input(request.get_json(force=True) or {}, d, number)
        res = apply_change(old, d)
        return jsonify(res), (200 if res["ok"] else 400)

    @app.delete("/api/vmapps/fax/<number>")
    def delete_fax(number):
        need()
        d = data()
        old = json.loads(json.dumps(d))
        d["fax"] = [f for f in d["fax"] if f["number"] != number]
        res = apply_change(old, d)
        return jsonify(res), (200 if res["ok"] else 400)

    # ---------------- Fax senden ----------------
    # Ablage und Routen in faxablage.py (gemeinsam mit der Anlage ohne CME). Mit CME ruft Asterisk über die CME an
    # (Kontext telrise-faxout).

    def originate(job: dict) -> None:
        if demo:
            (outdir / f"{job['id']}.result").write_text(f"SUCCESS|{job['pages']}||DEMO\n")
            return
        station = fax_text(job["from"], 20)
        r = ami.run({"Action": "Originate", "Channel": f"PJSIP/{job['to']}@cme", "Context": "telrise-faxout",
                     "Exten": "s", "Priority": "1", "Timeout": "60000", "Async": "true",
                     "CallerID": f"\"{fax_text(job['header'] or job['from'], 30)}\" <{job['from']}>",
                     "Codecs": "alaw,ulaw",
                     "Variable": f"FAXJOB={job['id']},FAXSTATION={station},FAXHDR={fax_text(job['header'], 50)}"})[0]
        if r.get("Response") != "Success":
            raise AppError(f"Asterisk hat den Anruf abgelehnt: {r.get('Message', r.get('Response'))}")

    ablage = faxablage.register(
        app, faxdir=faxdir, outdir=outdir, need=need, originate=originate, numbers=lambda: data()["fax"],
        absender=lambda: {f["number"] for f in data()["fax"]} | {n["number"] for n in ctx["numbers"]()},
        enabled=ctx["enabled"])
    received, sent_list = ablage["received"], ablage["sent"]

    # Sprachmenues

    def ivr_input(body: dict, d: dict, own: dict | None) -> dict:
        def frei(number: str) -> None:
            if not RE_NUM.match(number):
                raise AppError("Ungueltige Rufnummer fuer das Menue.")
            check_free(number, d, (own or {}).get("number", ""))

        boxes = set(ctx["settings"]()["mailboxes"])
        ziele = {"dial": (lambda t: bool(RE_NUM.match(t)), "Zielnummer fehlt."),
                 "queue": (lambda t: t in {q["id"] for q in queue_list()}, "Warteschlange auswaehlen."),
                 "conf": (lambda t: t in {str(r["id"]) for r in conf_list()}, "Konferenzraum auswaehlen."),
                 "voicemail": (lambda t: t in boxes, "Postfach auswaehlen.")}
        return menue.pruefen(body, d["ivrs"], own, ziele, frei, namen=dn_namen())

    def saetze_offen(ivr: dict, namen: dict[str, str]) -> dict[str, str]:
        return menue.saetze_offen("ivr", ivr, namen, lambda datei: (sounds / f"{datei}.wav").exists())

    def saetze(iid: int) -> dict:
        """Fehlende oder veraltete Saetze der Spracherkennung vorlesen (ivr-<id>-<v|f>-<ext>.wav), nicht mehr gebrauchte
        entfernen. Scheitert die Sprachausgabe, bleibt das Menue gespeichert (wie die Ansage ohne CME): Ergebnis
        ansage_fehler, ansage_veraltet und unbekannt (Woerter, die die Erkennung nicht kennt) fuer die Antwort."""
        d, namen = data(), dn_namen()
        ivr = next((i for i in d["ivrs"] if i["id"] == iid), None)
        if ivr is None:
            return {"ansage_fehler": "", "ansage_veraltet": False, "unbekannt": []}
        offen, tts = saetze_offen(ivr, namen), ivr.get("tts")
        fehler, audio = "", {}
        gescheitert = []
        for datei, t in offen.items():          # einzeln: was gelang, bleibt
            try:
                audio.update(sprache.saetze({datei: t}, tts))
            except Exception as e:  # noqa: BLE001 – Piper und ffmpeg: das Menue bleibt trotzdem gespeichert
                print(f"vmapps: Satz {datei} fuer Menue {iid} nicht erzeugt ({type(e).__name__}: {e})", flush=True)
                gescheitert.append(f"{datei} ({str(e) if isinstance(e, menue.MenueFehler) else type(e).__name__ + ': ' + str(e)})")
        if gescheitert:
            fehler = "Die Sätze ließen sich nicht erzeugen: " + "; ".join(gescheitert)
        # Piper brauchte Sekunden: neu lesen, nur ablegen, was das Menue jetzt noch so braucht
        d, namen = data(), dn_namen()
        ivr = next((i for i in d["ivrs"] if i["id"] == iid), None)
        if ivr is None:                     # inzwischen geloescht: nichts ablegen, nichts zurueckschreiben
            return {"ansage_fehler": "", "ansage_veraltet": False, "unbekannt": []}
        soll = menue.satz_texte("ivr", ivr, namen)
        neu = {datei: wav for datei, wav in audio.items() if ivr.get("tts") == tts and soll.get(datei) == offen[datei]}
        weg = [p for p in sounds.glob(f"ivr-{iid}-*.wav") if p.stem not in soll]
        if neu or weg:
            sounds.mkdir(parents=True, exist_ok=True)
            for datei, wav in neu.items():
                tmp = sounds / f".{datei}-{os.getpid()}-{threading.get_ident()}.tmp"
                try:
                    tmp.write_bytes(wav)
                    tmp.replace(sounds / f"{datei}.wav")
                finally:
                    tmp.unlink(missing_ok=True)
            for p in weg:
                p.unlink(missing_ok=True)
            stempel = {k: v for k, v in (ivr.get("erzeugt_saetze") or {}).items() if k in soll}
            stempel |= {datei: menue.satz_stempel(offen[datei], tts) for datei in neu}
            if stempel:
                ivr["erzeugt_saetze"] = stempel
            else:
                ivr.pop("erzeugt_saetze", None)
            save(d)
        return {"ansage_fehler": fehler, "ansage_veraltet": bool(saetze_offen(ivr, namen)),
                "unbekannt": (unb := menue.unbekannte([ivr], namen)[iid]), "unbekannt_namen": menue.unbekannte_namen(ivr, unb)}

    def find_ivr(d: dict, iid: str) -> dict:
        ivr = next((i for i in d["ivrs"] if str(i["id"]) == iid), None)
        if not ivr:
            raise AppError("Menue gibt es nicht.")
        return ivr

    @app.post("/api/vmapps/ivr")
    def add_ivr():
        need()
        d = data()
        old = json.loads(json.dumps(d))
        ivr = ivr_input(request.get_json(force=True) or {}, d, None)
        ivr["id"] = max([i["id"] for i in d["ivrs"]] + [0]) + 1
        d["ivrs"].append(ivr)
        res = apply_change(old, d)
        res["id"] = ivr["id"]
        if res["ok"]:
            res.update(saetze(ivr["id"]))
        return jsonify(res), (200 if res["ok"] else 400)

    @app.put("/api/vmapps/ivr/<iid>")
    def edit_ivr(iid):
        need()
        d = data()
        old = json.loads(json.dumps(d))
        cur = find_ivr(d, iid)
        new = ivr_input(request.get_json(force=True) or {}, d, cur)
        new["id"] = cur["id"]
        for k in ("tts", "erzeugt_saetze"):
            if cur.get(k):
                new[k] = cur[k]
        d["ivrs"] = [new if i is cur else i for i in d["ivrs"]]
        res = apply_change(old, d)
        res["id"] = cur["id"]
        if res["ok"]:
            res.update(saetze(cur["id"]))
        return jsonify(res), (200 if res["ok"] else 400)

    @app.delete("/api/vmapps/ivr/<iid>")
    def delete_ivr(iid):
        need()
        d = data()
        old = json.loads(json.dumps(d))
        cur = find_ivr(d, iid)
        users = [i["name"] for i in d["ivrs"] if i is not cur and str(cur["id"]) in menue.ivr_ziele(i)]
        if users:
            raise AppError(f"Das Menue wird noch verwendet von: {', '.join(users)}.")
        d["ivrs"] = [i for i in d["ivrs"] if i is not cur]
        res = apply_change(old, d)
        if res["ok"]:
            (sounds / f"ivr-{cur['id']}.wav").unlink(missing_ok=True)
            for p in sounds.glob(f"ivr-{cur['id']}-*.wav"):
                p.unlink(missing_ok=True)
        return jsonify(res), (200 if res["ok"] else 400)

    @app.post("/api/vmapps/ivr/<iid>/greeting")
    def upload_greeting(iid):
        need()
        d = data()
        ivr = find_ivr(d, iid)
        f = request.files.get("file")
        if not f:
            raise AppError("Keine Datei.")
        raw = f.read()
        if not raw or len(raw) > 30 * 1024 * 1024:
            raise AppError("Datei leer oder groesser als 30 MB.")
        sounds.mkdir(parents=True, exist_ok=True)
        (sounds / f"ivr-{ivr['id']}.wav").write_bytes(sprache.fuer_telefon(raw))
        ivr["greeting"] = True
        ivr.pop("tts", None)
        save(d)
        return jsonify(ok=True, **saetze(ivr["id"]))      # Stimme der Saetze jetzt die Vorgabe

    @app.post("/api/vmapps/ivr/<iid>/greeting/tts")
    def tts_greeting(iid):
        need()
        d = data()
        ivr = find_ivr(d, iid)
        text, voice, speed = sprache.eingabe(request.get_json(force=True) or {})
        audio = sprache.fuer_telefon(sprache.vorlesen(text, voice, speed))
        sounds.mkdir(parents=True, exist_ok=True)
        (sounds / f"ivr-{ivr['id']}.wav").write_bytes(audio)
        ivr["greeting"] = True
        ivr["tts"] = {"text": text, "voice": voice, "speed": speed}
        save(d)
        return jsonify(ok=True, **saetze(ivr["id"]))

    @app.post("/api/vmapps/tts/preview")
    def tts_preview():
        need()
        text, voice, speed = sprache.eingabe(request.get_json(force=True) or {})
        return sprache.fuer_telefon(sprache.vorlesen(text, voice, speed)), 200, {"Content-Type": "audio/wav", "Cache-Control": "no-store"}

    @app.get("/api/vmapps/ivr/<iid>/greeting")
    def get_greeting(iid):
        need()
        ivr = find_ivr(data(), iid)
        p = sounds / f"ivr-{ivr['id']}.wav"
        if not p.exists():
            return jsonify(ok=False, error="Keine Ansage"), 404
        return send_file(p, mimetype="audio/wav", max_age=0)

    @app.delete("/api/vmapps/ivr/<iid>/greeting")
    def delete_greeting(iid):
        need()
        d = data()
        ivr = find_ivr(d, iid)
        (sounds / f"ivr-{ivr['id']}.wav").unlink(missing_ok=True)
        ivr["greeting"] = False
        ivr.pop("tts", None)
        save(d)
        return jsonify(ok=True, **saetze(ivr["id"]))

    # Gespraechsaufzeichnung (recording.py) nutzt denselben Asterisk und die Sprachausgabe
    tools = {"tts_info": sprache.info, "tts_input": sprache.eingabe, "synthesize": sprache.vorlesen,
             "to_phone": sprache.fuer_telefon}
    import recording
    recording.register(app, router, apply, demo, {**ctx, "tools": tools})
    # Warteschlangen mit Wartemusik (queues.py)
    import queues
    queues.register(app, router, apply, demo, ctx)
    # Rufuebernahme, Berechtigungen (COR) und Konferenzraeume (features.py)
    import features
    features.register(app, router, apply, demo, ctx)
    # Lesen, Ändern und Schreiben der Einstellungen nacheinander: Sonst gewinnt der letzte Schreiber
    import nebenlauf
    nebenlauf.routen_sperren(app, threading.RLock(), "add_fax", "edit_fax", "delete_fax", "add_ivr", "edit_ivr", "delete_ivr", "upload_greeting", "tts_greeting", "delete_greeting")

    return tools
