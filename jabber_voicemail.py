"""Voicemail in Cisco Jabber (Betrieb ohne CME): Telrise antwortet wie Cisco Unity Connection.

Liste, Abhören, gelesen/ungelesen und Löschen holt Jabber unter https://<Server>/vmrest/… (immer Port 443, also über Traefik),
mit denselben Zugangsdaten wie beim Verzeichnis: Token der Anmeldeseite oder Benutzername und Kennwort. Den Server nennt
jabber-config.xml (jabber.dateien). Neue Nachrichten meldet der Dienst „cisco“ über HTTPS 7443 (/vmevents/cometd, Bayeux mit
Long-Poll); er fragt dafür hier den Stand ab (/ipphone/uds-vm/stand/…) und weist sich mit der Kennung des Abos aus.

Gelöscht wird endgültig, einen Papierkorb hat die Anlage nicht: Der Ordner „Gelöscht“ ist immer leer. Nicht dabei: Nachrichten
aus Jabber verschicken oder weiterleiten, Begrüßungen, PIN und Kennwort ändern. Pfade und Felder aus libVoicemailService.dylib.
"""
from __future__ import annotations

import hmac
import re
import uuid
from xml.sax.saxutils import escape

from flask import Response, jsonify, request, send_file

import jabber_sso

VERSION = "10.5.1"                 # Jabber verlangt mindestens 8.5
_RAUM = uuid.UUID("5b0f5f0e-6d1c-4c55-9d6b-0a7f7c1f2d11")
_STEUER = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")


def kennung(box: str, file: str) -> str:
    """Kennung wie bei Unity, für eine Nachricht immer gleich und in jedem Ordner"""
    return f"0:{uuid.uuid5(_RAUM, f'{box}/{file}')}"


def register(app, an, alle, pruefen, nein) -> None:
    """alle() -> [(Name, Jabber-Gerät)], pruefen(None) -> (Name, Gerät) zu den Zugangsdaten der Anfrage, nein() -> 401"""

    def vm() -> dict:
        return app.config["VOICEMAIL"]

    def nachrichten(nummer: str) -> list[dict]:
        """Nachrichten aller Postfächer der Nummer, neueste zuerst; bei Gruppen steht deren Name vor dem Anrufer"""
        v, aus = vm(), []
        for box in v["boxes"](str(nummer)):
            gruppe = v["gruppe"](box)
            for m in v["messages"](box):
                wer = m["caller_name"] or (m["caller"] if gruppe else "")
                aus.append({**m, "box": box, "mid": kennung(box, m["file"]), "wer": ": ".join(x for x in (gruppe, wer) if x)})
        return sorted(aus, key=lambda m: -m["time"])

    def x(wert) -> str:
        return escape(_STEUER.sub("", str(wert)))

    def xml(text: str) -> Response:
        r = Response('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' + text, content_type="application/xml; charset=UTF-8")
        r.headers["Cache-Control"] = "no-store"
        return r

    def fehler(status: int, code: str, text: str) -> Response:
        r = xml(f"<ErrorDetails><errors><code>{code}</code><message>{x(text)}</message></errors></ErrorDetails>")
        r.status_code = status
        return r

    def groesse(m: dict) -> int:
        try:
            return vm()["msg_path"](m["box"], m["folder"], m["file"]).with_suffix(".wav").stat().st_size
        except (OSError, ValueError, RuntimeError):
            return 0

    def eintrag(m: dict, anhang: str = "") -> str:
        return (f"<Message><Subject>{x(m['wer'] or m['caller'])}</Subject><Read>{'false' if m['folder'] == 'INBOX' else 'true'}</Read>"
                "<Dispatch>false</Dispatch><Secure>false</Secure><Priority>Normal</Priority><Sensitivity>Normal</Sensitivity>"
                f"<URI>/vmrest/messages/{m['mid']}</URI><MsgId>{m['mid']}</MsgId>"
                f"<From><DisplayName>{x(m['wer'])}</DisplayName><SmtpAddress></SmtpAddress></From>"
                f"<CallerId><CallerNumber>{x(m['caller'])}</CallerNumber><CallerName>{x(m['wer'])}</CallerName></CallerId>"
                f"<ArrivalTime>{m['time'] * 1000}</ArrivalTime><Size>{groesse(m)}</Size><Duration>{m['duration'] * 1000}</Duration>"
                f"<FromSub>false</FromSub><MsgType>Voice</MsgType><IMAPUid>{m['time']}</IMAPUid>{anhang}</Message>")

    def wer() -> tuple[str, dict] | None:
        return pruefen(None)

    @app.before_request
    def jabber_vm_netz():
        """Nur aus dem eigenen Netz, wie der Rest von Jabber: Traefik lässt mit „Verwaltung von außen“ auch andere durch"""
        if request.path.startswith("/vmrest/"):
            from auth import UEBER_RAND, _privat
            if not getattr(an, "geheim", None) or not _privat(request.remote_addr) or request.environ.get(UEBER_RAND):
                return Response("Not found", 404, content_type="text/plain")
        return None

    @app.get("/vmrest/version")
    def jabber_vm_version():
        if wer() is None:
            return nein()
        # ohne genau diesen Namen meldet Jabber „VMREST protocol not found“
        return xml(f"<VersionInformation><name>vmrest</name><version>{VERSION}</version></VersionInformation>")

    @app.get("/vmrest/sslconnectioncheck")
    def jabber_vm_ssl():
        """Darf Jabber die Meldungen über HTTPS (7443) holen? Sonst nähme es HTTP 7080, das gibt es hier nicht"""
        return nein() if wer() is None else xml("<SslConnectionCheck><Response>true</Response></SslConnectionCheck>")

    @app.route("/vmrest/mailbox", methods=["GET", "POST", "PUT"])
    def jabber_vm_postfach():
        g = wer()
        if g is None:
            return nein()
        if request.args.get("method") in ("requestnotification", "subscribe"):
            return Response(jabber_sso.token(g[0], g[1]["password"], "meldungen"), content_type="text/plain",
                            headers={"Cache-Control": "no-store"})
        voll = sum(groesse(m) for m in nachrichten(g[1]["number"]))
        return xml(f"<Mailbox><DisplayName>{x(g[1]['number'])}</DisplayName><CurrentSizeInBytes>{voll}</CurrentSizeInBytes>"
                   "<IsPrimary>true</IsPrimary><IsStoreMounted>true</IsStoreMounted><IsMailboxMounted>true</IsMailboxMounted>"
                   "<IsWarningQuotaExceeded>false</IsWarningQuotaExceeded><IsReceiveQuotaExceeded>false</IsReceiveQuotaExceeded>"
                   "<IsSendQuotaExceeded>false</IsSendQuotaExceeded></Mailbox>")

    @app.get("/vmrest/user")
    def jabber_vm_benutzer():
        g = wer()
        return nein() if g is None else xml(f"<User><DisplayName>{x(g[1]['number'])}</DisplayName><DtmfAccessId>{x(g[1]['number'])}"
                                            "</DtmfAccessId><ListInDirectory>false</ListInDirectory></User>")

    def liste(alle_: list[dict]) -> Response:
        return xml(f"<Messages total=\"{len(alle_)}\">" + "".join(map(eintrag, alle_)) + "</Messages>")

    @app.get("/vmrest/messages", strict_slashes=False)
    @app.get("/vmrest/mailbox/folders/inbox/messages", strict_slashes=False)
    def jabber_vm_liste():
        g = wer()
        return nein() if g is None else liste(nachrichten(g[1]["number"]))

    @app.route("/vmrest/mailbox/folders/<ordner>/messages", methods=["GET", "POST", "PUT", "DELETE"], strict_slashes=False)
    def jabber_vm_leer(ordner):
        return nein() if wer() is None else liste([])

    @app.get("/vmrest/mailbox/broadcastmessages", strict_slashes=False)
    def jabber_vm_rundruf():
        return nein() if wer() is None else xml('<BroadcastMessages total="0"></BroadcastMessages>')

    @app.get("/vmrest/mailbox/addresses")
    def jabber_vm_adressen():
        return nein() if wer() is None else xml('<Addresses total="0"></Addresses>')

    def finden(g, mid: str) -> dict | None:
        return next((m for m in nachrichten(g[1]["number"]) if m["mid"] == mid), None)

    @app.route("/vmrest/messages/<mid>", methods=["GET", "PUT", "POST", "DELETE"])
    def jabber_vm_nachricht(mid):
        g = wer()
        if g is None:
            return nein()
        m = finden(g, mid)
        if m is None:
            return fehler(404, "NOT_FOUND", "Nachricht nicht gefunden.")
        if request.method == "DELETE":
            vm()["msg_action"](m["box"], m["folder"], m["file"], {"Action": "VoicemailRemove"})
            return Response(status=204)
        if request.method in ("PUT", "POST"):
            t = re.search(r'Read"?\s*[:>]\s*"?(true|false)', request.get_data(as_text=True), re.I)
            if request.args.get("method") or not t:
                return fehler(400, "NOT_SUPPORTED", "Das geht an dieser Anlage nicht.")
            ziel = "Old" if t[1].lower() == "true" else "INBOX"
            vm()["msg_action"](m["box"], m["folder"], m["file"], {"Action": "VoicemailMove", "ToFolder": ziel})
            return Response(status=204)
        return xml(eintrag(m, "<Recipients><Recipient><Type>TO</Type><Address>"
                           f"<DisplayName>{x(m['box'])}</DisplayName><SmtpAddress></SmtpAddress><DtmfAccessId>{x(m['box'])}</DtmfAccessId>"
                           "</Address></Recipient></Recipients><Attachments><Attachment>"
                           f"<URI>/vmrest/messages/{mid}/attachments/0</URI><contentType>audio/wav</contentType>"
                           "<contentTransferEncoding>binary</contentTransferEncoding><contentDisposition>voicemail.wav</contentDisposition>"
                           "</Attachment></Attachments>"))

    @app.get("/vmrest/messages/<mid>/attachments/0")
    def jabber_vm_ton(mid):
        g = wer()
        if g is None:
            return nein()
        m = finden(g, mid)
        p = m and vm()["msg_path"](m["box"], m["folder"], m["file"]).with_suffix(".wav")
        if not p or not p.exists():
            return fehler(404, "NOT_FOUND", "Aufnahme nicht gefunden.")
        return send_file(p, mimetype="audio/wav", max_age=0)

    @app.route("/vmrest/<path:_>", methods=["GET", "POST", "PUT", "DELETE"])
    def jabber_vm_rest(_):
        return nein() if wer() is None else fehler(404, "NOT_SUPPORTED", "Das gibt es an dieser Anlage nicht.")

    @app.get("/ipphone/uds-vm/stand/<abo>")
    def jabber_vm_stand(abo):
        """Für den Dienst „cisco“: {Kennung: gelesen} der Nachrichten, zu denen das Abo gehört"""
        if request.environ.get("cme.phone") != "1" or not getattr(an, "geheim", None):
            return Response("Not found", 404, content_type="text/plain")
        for name, g in alle():
            if hmac.compare_digest(jabber_sso.token(name, g["password"], "meldungen").encode(), abo.encode()):
                return jsonify({m["mid"]: m["folder"] != "INBOX" for m in nachrichten(g["number"])})
        return Response("Unauthorized", 401, content_type="text/plain")
