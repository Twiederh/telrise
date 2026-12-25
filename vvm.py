"""Visual Voicemail am Telefon: Cisco-IP-Phone-Dienst (XML) fuer die Asterisk-Mailboxen.

Nachbau der Visual Voicemail von Unity Connection, so weit das mit den XML-Diensten der
Cisco-Telefone geht:
  - Liste der Nachrichten (neu/alt) mit Anrufer, Zeit und Dauer
  - Abspielen direkt am Telefon (RTP-Strom an das Telefon, RTPRx), Stopp
  - Rueckruf, Loeschen, als gehoert/ungehoert markieren
Das Telefon wird an seiner IP-Adresse erkannt (show voice register pool all brief); es sieht nur
die Mailboxen seiner eigenen Leitungen.

Die Telefone sprechen nur einfaches HTTP ohne Anmeldung. Deshalb laeuft der Dienst auf einem
eigenen Port (TELRISE_PHONE_PORT, Standard 8081), der nur die Pfade /ipphone/... ausliefert.
Ueber den normalen Port (Traefik/Login) sind diese Pfade gesperrt.

Wird aus voicemail.register() eingehaengt; Oberflaeche: static/vvm.js (Tab Voicemail).
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from flask import Response, jsonify, request, send_file

from sprachen import am_telefon as AT

BASE = Path(__file__).resolve().parent
PHONE_PORT = int(os.environ.get("TELRISE_PHONE_PORT", "8081"))                 # Port im Container
URL_PORT = int(os.environ.get("TELRISE_PHONE_URL_PORT") or PHONE_PORT)          # Port auf dem Docker-Host
RTP_PORT = int(os.environ.get("VVM_RTP_PORT", "20480"))
PREFIX = "/ipphone/vvm"
RE_ID = re.compile(r"^[\w.+-]{1,64}$")
RE_IP = r"\d+\.\d+\.\d+\.\d+"
# Dienst ganz schliessen (78xx/88xx); SoftKey:Exit geht dort nur eine Seite zurueck
EXIT = os.environ.get("VVM_EXIT_URI", "App:Close:0")


# --------------------------------------------------------------------------
# XML fuer die Telefone
# --------------------------------------------------------------------------

def _keys(softkeys) -> str:
    return "".join(f"<SoftKeyItem><Name>{escape(n)}</Name><URL>{escape(u)}</URL><Position>{i}</Position></SoftKeyItem>"
                   for i, (n, u) in enumerate(softkeys, 1))


def xml_menu(title: str, prompt: str, items, softkeys) -> str:
    body = "".join(f"<MenuItem><Name>{escape(n[:64])}</Name><URL>{escape(u)}</URL></MenuItem>" for n, u in items[:100])
    return (f'<CiscoIPPhoneMenu><Title>{escape(title)}</Title><Prompt>{escape(prompt)}</Prompt>'
            f"{body}{_keys(softkeys)}</CiscoIPPhoneMenu>")


def xml_text(title: str, prompt: str, text: str, softkeys) -> str:
    return (f"<CiscoIPPhoneText><Title>{escape(title)}</Title><Prompt>{escape(prompt)}</Prompt>"
            f"<Text>{escape(text)}</Text>{_keys(softkeys)}</CiscoIPPhoneText>")


def xml_execute(*urls: str) -> str:
    return ("<CiscoIPPhoneExecute>" + "".join(f"<ExecuteItem Priority=\"0\" URL={quoteattr(u)}/>" for u in urls)
            + "</CiscoIPPhoneExecute>")


def xml_resp(body: str, refresh: str | None = None) -> Response:
    r = Response('<?xml version="1.0" encoding="UTF-8"?>\n' + body, mimetype="text/xml")
    r.headers["Content-Type"] = "text/xml; charset=utf-8"
    r.headers["Cache-Control"] = "no-cache"
    r.headers["Expires"] = "-1"
    if refresh:
        r.headers["Refresh"] = refresh
    return r


def dial_number(caller: str) -> str:
    """Anrufernummer in eine waehlbare Nummer (mit Amtsholung 0) umwandeln."""
    n = re.sub(r"[^\d+*#]", "", caller or "")
    if n.startswith("+49"):
        return "00" + n[3:]
    if n.startswith("+"):
        return "000" + n[1:]
    return n


def fmt_dur(s: int) -> str:
    return f"{s // 60}:{s % 60:02d}"


def fmt_time(ts: int) -> str:
    if not ts:
        return "?"
    d = datetime.fromtimestamp(ts)
    today = datetime.now().date()
    if d.date() == today:
        return AT("heute {0}", d.strftime("%H:%M"))
    if (today - d.date()).days == 1:
        return AT("gestern {0}", d.strftime("%H:%M"))
    return d.strftime("%d.%m. %H:%M")


def parse_pool_ips(out: str) -> dict[str, str]:
    """show voice register pool all brief -> {ip: pool}"""
    res: dict[str, str] = {}
    mac_re = r"[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}"
    for line in out.splitlines():
        m = re.match(rf"^\s*(\d+)\s+(?:{mac_re}|{RE_IP}|[A-Za-z][\w-]+)\s+({RE_IP})\s", line)
        if m:
            res.setdefault(m.group(2), m.group(1))
    return res


def parse_pool_numbers(cfg: str) -> dict[str, list[str]]:
    """show running-config | section voice register -> {pool: [Rufnummern der Leitungen]}"""
    dns: dict[str, str] = {}
    pool_dns: dict[str, list[str]] = {}
    kind = tag = None
    for line in cfg.splitlines():
        m = re.match(r"^voice register (dn|pool)\s+(\d+)\s*$", line)
        if m:
            kind, tag = m.groups()
            if kind == "pool":
                pool_dns.setdefault(tag, [])
            continue
        if not line.startswith(" "):
            kind = tag = None
            continue
        t = line.strip()
        if kind == "dn":
            mm = re.match(r"^number\s+(\S+)", t)
            if mm:
                dns[tag] = mm.group(1)
        elif kind == "pool":
            mm = re.match(r"^number\s+\d+\s+dn\s+(\d+)", t)
            if mm:
                pool_dns[tag].append(mm.group(1))
    return {p: [dns[d] for d in ds if d in dns] for p, ds in pool_dns.items()}


# --------------------------------------------------------------------------
# Einhaengen
# --------------------------------------------------------------------------

def register(app, router, demo: bool, ctx: dict) -> None:
    spool: Path = ctx["spool"]
    list_messages = ctx["list_messages"]
    msg_action = ctx["msg_action"]
    settings = ctx["settings"]
    mbid = ctx["mbid"]
    host_ip = ctx["host_ip"]
    players: dict[str, subprocess.Popen] = {}
    plock = threading.Lock()
    cache = {"t": 0.0, "map": {}}
    anlage = "lookup" in ctx            # Betrieb ohne CME (telefondienst.py): kein Router, eigener Port dort
    waehlbar = ctx.get("dial", dial_number)

    # ------------- Telefon -> Mailboxen -------------

    def phone_map() -> tuple[dict[str, str], dict[str, list[str]]]:
        """({ip: pool}, {pool: [Rufnummern]}), 20 s zwischengespeichert"""
        if time.time() - cache["t"] > 20:
            cache["map"] = (parse_pool_ips(router.show("show voice register pool all brief")),
                            parse_pool_numbers(router.show("show running-config | section voice register")))
            cache["t"] = time.time()
        return cache["map"]

    def cme_lookup(ip: str) -> tuple[str | None, list[str], list[str]]:
        """-> (pool, Rufnummern des Telefons, davon mit Mailbox)"""
        ips, nums = phone_map()
        pool = ips.get(ip)
        if pool is None and demo:
            pool = next(iter(ips.values()), None)
        numbers = list(dict.fromkeys(nums.get(pool, []))) if pool else []
        have = {mbid(k): k for k in settings()["mailboxes"]}
        return pool, numbers, [have[mbid(n)] for n in numbers if mbid(n) in have]

    lookup = ctx.get("lookup", cme_lookup)

    def my_boxes(ip: str) -> list[str]:
        return lookup(ip)[2]

    def phone_ip() -> str:
        return request.remote_addr or ""

    def base() -> str:
        return request.host_url.rstrip("/") + PREFIX

    def guard(box: str | None = None):
        """Nur ueber den Telefon-Port und nur fuer die eigenen Mailboxen."""
        if request.environ.get("cme.phone") != "1":
            return Response("Nicht gefunden", status=404)
        if not ctx["enabled"]:
            return xml_resp(xml_text("Voicemail", "", AT("Die Voicemail ist nicht eingerichtet."), [(AT("Beenden"), EXIT)]))
        if box is not None and (not RE_ID.match(box) or box not in my_boxes(phone_ip())):
            return xml_resp(xml_text("Voicemail", "", AT("Diese Mailbox gehört nicht zu diesem Telefon."),
                                     [(AT("Zurück"), "SoftKey:Exit")]))
        return None

    def find(box: str, mid: str) -> dict | None:
        return next((m for m in list_messages(spool, mbid(box)) if m["id"] == mid), None)

    def who(m: dict) -> str:
        return m["caller_name"] or m["caller"] or AT("Unbekannt")

    # ------------- Abspielen (RTP an das Telefon) -------------

    def stop_player(ip: str) -> None:
        with plock:
            p = players.pop(ip, None)
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(2)
            except subprocess.TimeoutExpired:
                p.kill()

    def start_player(ip: str, wav: Path, after=None) -> None:
        """Aufnahme als G.711 u-law (20-ms-Pakete) per RTP an das Telefon schicken."""
        stop_player(ip)

        def run():
            time.sleep(0.6)     # dem Telefon Zeit geben, den Empfang zu oeffnen
            p = subprocess.Popen(
                ["ffmpeg", "-nostdin", "-loglevel", "error", "-re", "-i", str(wav),
                 "-af", "aresample=8000,adelay=300,asetnsamples=n=160:p=0", "-ac", "1", "-ar", "8000",
                 "-acodec", "pcm_mulaw", "-payload_type", "0", "-f", "rtp", f"rtp://{ip}:{RTP_PORT}?pkt_size=172"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            with plock:
                players[ip] = p
            if after:
                time.sleep(1)   # ffmpeg hat die Datei geoeffnet; jetzt darf sie umbenannt werden
                try:
                    after()
                except Exception:
                    pass
        threading.Thread(target=run, daemon=True).start()

    # ------------- Seiten -------------

    def box_menu(box: str, note: str = "") -> Response:
        msgs = list_messages(spool, mbid(box))
        new = sum(m["folder"] == "INBOX" for m in msgs)
        items = [(f"{'● ' if m['folder'] == 'INBOX' else '   '}{fmt_time(m['time'])}  {who(m)}  ({fmt_dur(m['duration'])})",
                  f"{base()}/{box}/{m['id']}") for m in msgs if m["id"]]
        prompt = note or (AT("{0} neu, {1} alt", new, len(msgs) - new) if msgs else AT("Keine Nachrichten"))
        keys = [(AT("Auswahl"), "SoftKey:Select"), (AT("Mailbox"), f"Dial:{settings().get('pilot', '')}"),
                (AT("Aktual."), f"{base()}/{box}"), (AT("Beenden"), EXIT)]
        if not items:
            return xml_resp(xml_text(f"Voicemail {box}", prompt, AT("Keine Nachrichten vorhanden."), keys[1:]))
        return xml_resp(xml_menu(f"Voicemail {box}", prompt, items, keys))

    def msg_page(box: str, m: dict, note: str = "") -> Response:
        u = f"{base()}/{box}/{m['id']}"
        lines = [AT("Von: {0}", who(m))]
        if m["caller_name"] and m["caller"]:
            lines.append(AT("Nummer: {0}", m["caller"]))
        lines += [AT("Zeit: {0}", datetime.fromtimestamp(m["time"]).strftime("%d.%m.%Y %H:%M") if m["time"] else "?"),
                  AT("Dauer: {0}", fmt_dur(m["duration"])),
                  AT("Status: neu") if m["folder"] == "INBOX" else AT("Status: gehört")]
        keys = [(AT("Abspielen"), f"{u}/play"), (AT("Stopp"), f"{u}/stop")]
        if waehlbar(m["caller"]):
            keys.append((AT("Rückruf"), f"Dial:{waehlbar(m['caller'])}"))
        keys += [(AT("Löschen"), f"{u}/delete"),
                 (AT("Ungehört") if m["folder"] == "Old" else AT("Gehört"), f"{u}/toggle"),
                 (AT("Zurück"), f"{base()}/{box}")]
        return xml_resp(xml_text(who(m)[:32], note or f"Voicemail {box}", "\n".join(lines), keys))

    @app.get(PREFIX)
    def vvm_root():
        g = guard()
        if g:
            return g
        pool, numbers, boxes = lookup(phone_ip())
        # weitere Eintraege anderer Module (z. B. Gespraechsaufnahme ein/aus aus recording.py)
        extra = []
        for fn in app.config.get("PHONE_MENU", []) if request.args.get("nur") != "voicemail" else []:
            try:
                it = fn(phone_ip())
            except Exception:
                it = None
            if it:
                extra.append(it)
        if extra and pool is not None:
            items = [(n, u) for n, u, first in extra if first]
            for b in boxes:
                msgs = list_messages(spool, mbid(b))
                new = sum(m["folder"] == "INBOX" for m in msgs)
                items.append((f"Voicemail {b}  –  " + AT("{0} neu, {1} alt", new, len(msgs) - new), f"{base()}/{b}"))
            items += [(n, u) for n, u, first in extra if not first]
            return xml_resp(xml_menu(AT("Dienste"), AT("Auswahl"), items, [(AT("Auswahl"), "SoftKey:Select"), (AT("Beenden"), EXIT)]))
        if not boxes:
            if pool is None:
                why = AT("Kein angemeldetes Telefon mit der Adresse {0} gefunden.", phone_ip())
            elif not numbers:
                why = AT("Telefon {0} ({1}) hat keine Rufnummern.", phone_ip(), f"{'' if anlage else 'Pool '}{pool}")
            else:
                why = AT("Telefon {0} ({1}): für {2} ist keine Mailbox eingerichtet.", phone_ip(), f"{'' if anlage else 'Pool '}{pool}", ", ".join(numbers))
            return xml_resp(xml_text("Voicemail", "", why, [(AT("Beenden"), EXIT)]))
        if len(boxes) == 1:
            return box_menu(boxes[0])
        items = []
        for b in boxes:
            msgs = list_messages(spool, mbid(b))
            new = sum(m["folder"] == "INBOX" for m in msgs)
            items.append((f"{b}  –  " + AT("{0} neu, {1} alt", new, len(msgs) - new), f"{base()}/{b}"))
        return xml_resp(xml_menu("Voicemail", AT("Mailbox wählen"), items,
                                 [(AT("Auswahl"), "SoftKey:Select"), (AT("Beenden"), EXIT)]))

    @app.get(f"{PREFIX}/<box>")
    def vvm_box(box):
        return guard(box) or box_menu(box)

    @app.get(f"{PREFIX}/<box>/<mid>")
    def vvm_msg(box, mid):
        g = guard(box)
        if g:
            return g
        m = find(box, mid) if RE_ID.match(mid) else None
        return msg_page(box, m) if m else box_menu(box, AT("Nachricht nicht mehr vorhanden"))

    @app.get(f"{PREFIX}/<box>/<mid>/play")
    def vvm_play(box, mid):
        g = guard(box)
        if g:
            return g
        m = find(box, mid) if RE_ID.match(mid) else None
        if not m:
            return box_menu(box, AT("Nachricht nicht mehr vorhanden"))
        if request.environ.get("telrise.standort") is not None:     # der Ton käme von hier direkt ans Telefon, nicht durch den Tunnel
            return msg_page(box, m, AT("Zum Abhören *98 wählen"))
        wav = ctx["msg_path"](box, m["folder"], m["file"]).with_suffix(".wav") if anlage \
            else spool / "default" / mbid(box) / m["folder"] / (m["file"] + ".wav")
        if not wav.exists():
            return msg_page(box, m, AT("Keine Aufnahme gefunden"))
        ip = phone_ip()
        mark = (lambda: msg_action(mbid(box), m["folder"], m["file"], {"Action": "VoicemailMove", "ToFolder": "Old"})) \
            if m["folder"] == "INBOX" else None
        start_player(ip, wav, mark)
        return xml_resp(xml_execute(f"RTPRx:{ip}:{RTP_PORT}"))

    @app.get(f"{PREFIX}/<box>/<mid>/stop")
    def vvm_stop(box, mid):
        g = guard(box)
        if g:
            return g
        stop_player(phone_ip())
        return xml_resp(xml_execute("RTPRx:Stop"))

    @app.get(f"{PREFIX}/<box>/<mid>/delete")
    def vvm_delete(box, mid):
        g = guard(box)
        if g:
            return g
        m = find(box, mid) if RE_ID.match(mid) else None
        if not m:
            return box_menu(box, AT("Nachricht nicht mehr vorhanden"))
        stop_player(phone_ip())
        try:
            msg_action(mbid(box), m["folder"], m["file"], {"Action": "VoicemailRemove"})
            note = AT("Nachricht gelöscht")
        except Exception as e:
            note = AT("Fehler: {0}", e)[:60]
        return box_menu(box, note)

    @app.get(f"{PREFIX}/<box>/<mid>/toggle")
    def vvm_toggle(box, mid):
        g = guard(box)
        if g:
            return g
        m = find(box, mid) if RE_ID.match(mid) else None
        if not m:
            return box_menu(box, AT("Nachricht nicht mehr vorhanden"))
        to = "Old" if m["folder"] == "INBOX" else "INBOX"
        try:
            msg_action(mbid(box), m["folder"], m["file"], {"Action": "VoicemailMove", "ToFolder": to})
        except Exception as e:
            return msg_page(box, m, AT("Fehler: {0}", e)[:60])
        m2 = find(box, mid) or m
        return msg_page(box, m2, AT("Als gehört markiert") if to == "Old" else AT("Als neu markiert"))

    if anlage:
        return

    # ------------- Weboberflaeche -------------

    def service_url() -> str:
        return f"http://{host_ip or '<docker-host>'}:{URL_PORT}{PREFIX}"

    @app.get("/static/vvm.js")
    def vvm_js():
        return send_file(BASE / "static" / "vvm.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/vvm")
    def vvm_info():
        pc = app.config.get("PHONECFG")
        state = pc["state"](["device/servicesURL[1]", "device/messagesURL[1]"]) if pc else {}
        return jsonify(ok=True, enabled=bool(ctx["enabled"]), url=service_url(), port=URL_PORT,
                       rtp_port=RTP_PORT, host_ip=host_ip, phonecfg=bool(pc), state=state)

    @app.post("/api/vvm/install")
    def vvm_install():
        pc = app.config.get("PHONECFG")
        if not pc:
            return jsonify(ok=False, error="Telefon-Konfiguration nicht verfügbar"), 400
        if not host_ip:
            return jsonify(ok=False, error="VM_HOST_IP ist nicht gesetzt – die Telefone kennen sonst die Adresse nicht."), 400
        d = request.get_json(silent=True) or {}
        url = service_url()
        rules = {"device/servicesURL[1]": url if d.get("services") else None,
                 "device/messagesURL[1]": url if d.get("messages") else None}
        res = pc["set_all"](rules, bool(d.get("restart")))
        return jsonify(ok=True, url=url, **res)

    # ------------- eigener Port fuer die Telefone -------------

    def phone_only(environ, start_response):
        if not environ.get("PATH_INFO", "").startswith("/ipphone/"):
            start_response("404 Not Found", [("Content-Type", "text/plain")])
            return [b"Nicht gefunden"]
        environ["cme.phone"] = "1"
        # Kein Proxy davor: X-Forwarded-* verwerfen, sonst liesse sich die IP eines Telefons vortaeuschen
        for k in [k for k in environ if k.startswith("HTTP_X_FORWARDED") or k == "HTTP_FORWARDED"]:
            del environ[k]
        return app.wsgi_app(environ, start_response)

    def serve_phones():
        try:
            from waitress import serve
            serve(phone_only, host="0.0.0.0", port=PHONE_PORT, threads=4, ident="telrise-phone")
        except ImportError:
            from werkzeug.serving import make_server
            make_server("0.0.0.0", PHONE_PORT, phone_only, threaded=True).serve_forever()
        except OSError as e:
            print(f"Telefon-Dienste: Port {PHONE_PORT} nicht verfügbar ({e})", flush=True)

    if os.environ.get("TELRISE_PHONE_PORT", "") != "0":
        threading.Thread(target=serve_phones, daemon=True, name="phone-services").start()
        print(f"Telefon-Dienste (Visual Voicemail): http://0.0.0.0:{PHONE_PORT}{PREFIX}", flush=True)
