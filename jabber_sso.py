"""Anmeldeseite für Cisco Jabber (Betrieb ohne CME), eingeschaltet im Tab „Anmeldung“ (Dokument „jabber“, {"sso": bool}).

Ohne sie fragt Jabber selbst nach dem Kennwort und schickt es auch an Kamailio, der nur das Kennwort des Geräts kennt: Mit dem
AD-Kennwort geht dann kein Telefon. Mit ihr öffnet Jabber /ssosp/oauth/authorize (Dienst „cisco“, HTTPS 8443) in einem eigenen
Fenster, auf dem Mac im Browser des Systems (nur dort gehen Passkeys). Nach der Anmeldung (AD-Kennwort, Kennwort des Geräts
oder Pocket ID) schickt telrise das Fenster nach /ssosp/public/oauthcb#code=… (Browser: ciscojabber://oauthcb#…). Den Code
tauscht Jabber unter /ssosp/token/access_token gegen das Token, das es bei UDS und bei SIP als „Bearer“ mitschickt.

Das Token (token()) ist aus dem Kennwort des Geräts abgeleitet, gilt also an beiden Servern der Redundanz und so lange wie
das Kennwort. Kamailio kennt nur dessen MD5 (phoneapp.write_flexisip_passwd, route JABBER_TOKEN).

Jabber ruft die Seite womöglich je Dienst (Verzeichnis, Telefon …) auf. Ein Cookie merkt sich deshalb eine Stunde lang das
Gerät, die weiteren Aufrufe beantwortet telrise ohne neue Eingabe.

Pocket ID läuft über die Weboberfläche (/auth/login/oidc, dieselbe Callback-Adresse), die danach /me/jabber aufruft. Wohin das
Token geht, steht dort in einem signierten Wert (v), nie in einer Adresse von außen.
"""
from __future__ import annotations

import auth
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from html import escape
from urllib.parse import quote, urlencode

from flask import Response, jsonify, redirect, request, session

import sprachen

DOK = "jabber"
_SCHREIBEN = threading.Lock()   # Lesen-Ändern-Schreiben des Dokuments
GILT_S = 86400                # danach holt Jabber von selbst ein neues Token
NEU_S = 60 * 86400            # danach verlangt Jabber eine neue Anmeldung
CODE_S = 60                   # so lange gilt der Code
SEITE_S = 900                 # so lange gilt eine geöffnete Anmeldeseite
COOKIE, COOKIE_S = "telrise-jabber", 3600    # so lange bekommt Jabber weitere Token ohne neue Eingabe
VON_SELBST = 8                # höchstens so viele je Minute und Gerät, dann wieder die Seite: Ein abgelehntes Token fragt sofort neu an
_STATE = re.compile(r"^[A-Za-z0-9+/=_.%~-]{0,300}$")

CSS = """:root{color-scheme:light dark}body{font:15px system-ui,"Segoe UI",sans-serif;margin:0;display:flex;justify-content:center;
background:light-dark(#f4f6f8,#1b1e22);color:light-dark(#1d2329,#e6e9ec)}main{width:min(340px,calc(100vw - 32px));margin:32px 0}
h1{font-size:20px;margin:0 0 18px}label{display:block;font-size:13px;margin:12px 0 4px}input{width:100%;box-sizing:border-box;font:inherit;
padding:9px;border:1px solid light-dark(#b9c1c9,#4a525a);border-radius:7px;background:light-dark(#fff,#24282d);color:inherit}
button,.k{display:block;width:100%;box-sizing:border-box;font:inherit;text-align:center;text-decoration:none;padding:10px;margin-top:14px;
border-radius:7px;border:1px solid #0b6bcb;background:#0b6bcb;color:#fff;cursor:pointer}.k{background:none;color:light-dark(#0b6bcb,#7db8f5)}
p{font-size:13px;opacity:.8}.f{color:light-dark(#b3261e,#ff8a80);opacity:1}.o{text-align:center;margin:16px 0 0}"""


def token(name: str, kennwort: str, zweck: str = "zugang") -> str:
    """Token eines Geräts: „<name>.<40 hex>“, ohne Rückschluss auf das Kennwort. zweck „neu“: zum Erneuern"""
    return f"{name}." + hmac.new(kennwort.encode(), f"telrise-jabber-{zweck}\0{name}".encode(), hashlib.sha256).hexdigest()[:40]


def an_sein(db) -> bool:
    return bool(db.get(DOK, {}).get("sso"))


def register(app, an, basis_host, anmelden, geraete_von, name_von) -> None:
    """anmelden(benutzer, kennwort) -> Geräte [(name, gerät)] oder None, geraete_von(mail) -> Geräte dieses Benutzers,
    name_von(gerät) -> Benutzername in Jabber (alle aus jabber.py)"""
    from itsdangerous import BadSignature, URLSafeTimedSerializer

    def siegel() -> URLSafeTimedSerializer:
        return URLSafeTimedSerializer(app.secret_key or os.environ.get("TELRISE_SECRET_KEY", ""), salt="jabber-sso")

    def merker() -> URLSafeTimedSerializer:
        return URLSafeTimedSerializer(app.secret_key or os.environ.get("TELRISE_SECRET_KEY", ""), salt="jabber-cookie")

    def fingerabdruck(kennwort: str) -> str:
        return hashlib.sha256(b"telrise-jabber\0" + kennwort.encode()).hexdigest()[:32]

    def codes() -> URLSafeTimedSerializer:
        return URLSafeTimedSerializer(app.secret_key or os.environ.get("TELRISE_SECRET_KEY", ""), salt="jabber-code")

    von_selbst: dict[str, list[float]] = {}
    benutzt: dict[str, float] = {}          # eingelöste Codes

    def jabber_geraet(name) -> dict | None:
        g = app.config["PHONEAPP_MOBILE"]["mobiles"]().get(name) if isinstance(name, str) else None
        return g if g and (g.get("cisco") or {}).get("modell") == "jabber" else None

    def gemerkt() -> tuple[str, dict] | None:
        """Gerät aus dem Cookie; ein neues Kennwort des Geräts beendet es"""
        try:
            name, finger = merker().loads(request.cookies.get(COOKIE, ""), max_age=COOKIE_S)
        except (BadSignature, TypeError, ValueError):
            return None
        g = jabber_geraet(name)
        if g is None or not hmac.compare_digest(fingerabdruck(g["password"]), finger):
            return None
        jetzt = time.monotonic()
        liste = von_selbst[name] = [x for x in von_selbst.get(name, []) if jetzt - x < 60]
        if len(liste) >= VON_SELBST:
            print(f"Jabber: {name} fragt immer wieder nach einem Token, neue Anmeldung nötig", flush=True)
            return None
        liste.append(jetzt)
        return name, g

    def oeffnen(wert: str) -> dict | None:
        try:
            return siegel().loads(wert or "", max_age=SEITE_S)
        except BadSignature:              # auch abgelaufen
            return None

    def t(text: str, *w) -> str:
        return sprachen.text(request.accept_languages.best_match(["de", "en"], "de"), text, *w)

    def seite(inhalt: str, status: int = 200) -> Response:
        r = Response(f'<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                     f"<title>Telrise</title><style>{CSS}</style></head><body><main>{inhalt}</main></body></html>", status,
                     content_type="text/html; charset=UTF-8")
        return sicher(r)

    def sicher(r: Response) -> Response:
        r.headers["Cache-Control"] = "no-store"
        r.headers["Referrer-Policy"] = "no-referrer"
        r.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"
        return r

    def meldung(text: str, status: int = 400) -> Response:
        return seite(f"<h1>{escape(t('Anmeldung für Jabber'))}</h1><p class=\"f\">{escape(t(text))}</p>", status)

    def pocket_id() -> str:
        """Beschriftung des Knopfs, leer ohne Pocket ID oder ohne https-Adresse (die verlangt der Rücksprung)"""
        e = app.config.get("ANMELDUNG")
        if e is None or not auth.https_adresse().startswith("https://"):
            return ""
        o = e.oidc()
        return o["label"] if o["an"] else ""

    def formular(v: str, wer: str = "", fehler: str = "", status: int = 200) -> Response:
        e = app.config.get("ANMELDUNG")
        ad = e is not None and e.ad()["an"]
        label = pocket_id()
        fenster = "Macintosh" in request.headers.get("User-Agent", "") and not im_browser()
        knopf = t("Anmelden mit {0}", label)
        return seite(
            f"<h1>{escape(t('Anmeldung für Jabber'))}</h1>" + (f'<p class="f">{escape(t(fehler))}</p>' if fehler else "")
            + f'<form method="post" action="/ssosp/oauth/authorize"><input type="hidden" name="v" value="{escape(v)}">'
            f'<label for="b">{escape(t("E-Mail-Adresse"))}</label><input id="b" name="benutzer" value="{escape(wer)}" autocomplete="username" '
            f'autocapitalize="none" required {"" if wer else "autofocus"}>'
            f'<label for="k">{escape(t("Kennwort"))}</label><input id="k" name="kennwort" type="password" autocomplete="current-password" '
            f'required {"autofocus" if wer else ""}>'
            f"<p>{escape(t('Das Kennwort aus dem Active Directory oder das des Jabber-Geräts.' if ad else 'Kennwort des Jabber-Geräts.'))}</p>"
            f"<button>{escape(t('Anmelden'))}</button></form>"
            + (f'<p class="o">{escape(t("oder"))}</p><a class="k" href="/ssosp/oauth/pocketid?{urlencode({"v": v})}">'
               f"{escape(knopf)}</a>" if label else "")
            + (f"<p>{escape(t('Passkeys gehen in diesem Fenster nicht.'))}</p>" if label and fenster else ""), status)

    def fertig(d: dict, geraet: tuple[str, dict], eingabe: bool = True) -> Response:
        """Zurück an Jabber, der Code steht nur hinter # und erreicht so keinen Server und kein Protokoll"""
        name, g = geraet
        if eingabe:
            print(f"Jabber: {name} über die Anmeldeseite angemeldet", flush=True)
        else:
            print(f"Jabber: weiterer Code für {name}", flush=True)
        code = codes().dumps([name, fingerabdruck(g["password"]), d.get("p", ""), secrets.token_hex(8)])
        teile = {"code": code, **({"state": d["s"]} if d.get("s") else {})}
        ziel = "ciscojabber://oauthcb" if d.get("b") else f"https://{d['h']}:8443/ssosp/public/oauthcb"
        r = sicher(redirect(f"{ziel}#{urlencode(teile)}", 302))
        if eingabe:
            r.set_cookie(COOKIE, merker().dumps([name, fingerabdruck(g["password"])]), max_age=COOKIE_S, path="/ssosp/",
                         secure=True, httponly=True, samesite="Lax")
        return r

    def wahl(v: str, geraete: list, ziel: str) -> Response:
        """Mehrere Jabber eines Benutzers: Der Code gehört zu genau einem"""
        return seite(f"<h1>{escape(t('Welches Gerät ist das hier?'))}</h1>" + "".join(
            f'<a class="k" href="{ziel}?{escape(urlencode({"v": v, "g": siegel().dumps(n)}))}">{escape(n)}</a>' for n, _ in geraete))

    def im_browser() -> bool:
        """Browser des Systems auf dem Mac statt des Fensters in Jabber (dem fehlt im User-Agent „Safari/“)"""
        ua = request.headers.get("User-Agent", "")
        return "Macintosh" in ua and "Safari/" in ua

    def telefonweg() -> bool:
        return request.environ.get("cme.phone") == "1" and bool(getattr(an, "geheim", None))

    def weiter(v: str, d: dict, geraete: list) -> Response:
        if len(geraete) == 1:
            return fertig(d, geraete[0])
        # die Auswahl ist selbst signiert und nennt die Geräte, die dieser Benutzer nehmen darf
        return wahl(siegel().dumps({**d, "g": [n for n, _ in geraete]}), geraete, "/ssosp/oauth/geraet")

    @app.get("/ipphone/uds-sso/ws/public/singleSignOn")
    def jabber_sso_stand():
        if not telefonweg():
            return Response("Not found", 404, content_type="text/plain")
        ein = "true" if an_sein(an.db) else "false"
        return sicher(Response(
            '<?xml version="1.0" encoding="UTF-8"?><SSOResult><ErrorCode>0</ErrorCode><Response><SingleSignOn>'
            f'<Status enabled="{ein}"></Status><Token reuse="true"></Token>'
            # reuse="true" heißt für Jabber: Verfahren mit Code und „Bearer“ bei SIP. Mit "false" bekäme SIP gar kein Kennwort.
            # RefreshToken ist nur die Verlängerung des Tokens zum Erneuern („auto_renew“), erneuert wird auch ohne.
            # redirectUriSupported: zusammen mit UseExternalBrowserLogin (jabber-config.xml) nimmt Jabber den Browser des Systems
            + (f'<RefreshToken enabled="false"></RefreshToken><Uri>https://{escape(basis_host())}:8443/ssosp/oauth/authorize</Uri>'
               # Windows: ungeprüft, dort bleibt es beim Fenster in Jabber
               f'<redirectUriSupported>{"false" if "windows" in request.headers.get("User-Agent", "").lower() else "true"}</redirectUriSupported>'
               if ein == "true" else "") + "</SingleSignOn></Response></SSOResult>", content_type="text/xml; charset=UTF-8"))

    @app.route("/ipphone/uds-sso/oauth/authorize", methods=["GET", "POST"])
    def jabber_sso_seite():
        if not telefonweg() or not an_sein(an.db):
            return Response("Not found", 404, content_type="text/plain")
        if request.method == "GET":
            s, art = request.args.get("state", ""), request.args.get("response_type", "")
            if art != "code":
                print(f"Jabber: Anmeldeseite mit response_type „{re.sub('[^a-z_]', '', art)[:20]}“ statt „code“", flush=True)
            browser = im_browser() or request.args.get("redirect_uri", "").startswith("ciscojabber:")
            d = {"h": basis_host(), "s": s if _STATE.match(s) else "", "p": request.args.get("code_challenge", "")[:128],
                 **({"b": 1} if browser else {})}
            schon = gemerkt()
            return fertig(d, schon, eingabe=False) if schon else formular(siegel().dumps(d))
        v = request.form.get("v", "")
        d = oeffnen(v)
        if d is None:
            return meldung("Die Anmeldeseite ist abgelaufen. Bitte in Jabber noch einmal beginnen.")
        wer = request.form.get("benutzer", "").strip()[:200]
        geraete = anmelden(wer, request.form.get("kennwort", "")[:200])
        if not geraete:
            return formular(v, wer, "Benutzername oder Kennwort stimmt nicht.", 403)
        return weiter(v, d, geraete)

    @app.route("/ipphone/uds-sso/token/access_token", methods=["GET", "POST"])
    def jabber_sso_token():
        """Code oder Token zum Erneuern gegen das Token des Geräts; Jabber fragt mit GET und allem in der Adresse"""
        if not telefonweg() or not an_sein(an.db):
            return Response("Not found", 404, content_type="text/plain")
        w = request.values

        def nein(grund: str):
            print(f"Jabber: Token abgelehnt ({grund})", flush=True)
            return sicher(jsonify(error="invalid_grant")), 400

        name, art = "", w.get("grant_type", "")
        if art == "authorization_code":
            code = w.get("code", "")
            try:
                name, finger, pruef, _ = codes().loads(code, max_age=CODE_S)
            except (BadSignature, TypeError, ValueError):
                return nein("Code ungültig oder abgelaufen")
            jetzt = time.monotonic()
            for k in [k for k, t in list(benutzt.items()) if jetzt - t > 2 * CODE_S]:
                benutzt.pop(k, None)
            if benutzt.setdefault(code, jetzt) != jetzt:
                return nein("Code schon benutzt")
            g = jabber_geraet(name)
            if g is None or not hmac.compare_digest(fingerabdruck(g["password"]), finger):
                return nein("Gerät geändert")
            if pruef:
                h = hashlib.sha256(w.get("code_verifier", "").encode())
                # S256 nach RFC 7636; ob Jabber den Hash roh oder als Hex kodiert, ist ungeprüft
                if pruef.rstrip("=") not in [base64.urlsafe_b64encode(x).decode().rstrip("=") for x in (h.digest(), h.hexdigest().encode())]:
                    return nein("code_verifier passt nicht")
        elif art == "refresh_token":
            alt = w.get("refresh_token", "")
            name = alt.split(".")[0]
            g = jabber_geraet(name)
            if g is None or not hmac.compare_digest(token(name, g["password"], "neu").encode(), alt.encode()):
                return nein("Token zum Erneuern ungültig")
        else:
            return nein("unbekannte Art")
        print(f"Jabber: Token für {name} {'ausgestellt' if art == 'authorization_code' else 'erneuert'}", flush=True)
        return sicher(jsonify(access_token=token(name, g["password"]), token_type="Bearer", expires_in=GILT_S,
                              refresh_token=token(name, g["password"], "neu"), refresh_token_expires_in=NEU_S,
                              scope="UnifiedCommunications:readwrite"))

    @app.get("/ipphone/uds-sso/oauth/geraet")
    def jabber_sso_geraet():
        if not telefonweg() or not an_sein(an.db):
            return Response("Not found", 404, content_type="text/plain")
        d = oeffnen(request.args.get("v", ""))
        name = oeffnen(request.args.get("g", ""))
        g = jabber_geraet(name)
        if not isinstance(d, dict) or g is None or name not in d.get("g", []):
            return meldung("Die Anmeldeseite ist abgelaufen. Bitte in Jabber noch einmal beginnen.")
        return fertig(d, (name, g))

    @app.get("/ipphone/uds-sso/oauth/pocketid")
    def jabber_sso_pocketid():
        v = request.args.get("v", "")
        if not telefonweg() or not an_sein(an.db) or not pocket_id():
            return Response("Not found", 404, content_type="text/plain")
        if oeffnen(v) is None:
            return meldung("Die Anmeldeseite ist abgelaufen. Bitte in Jabber noch einmal beginnen.")
        web = auth.https_adresse()
        return sicher(redirect(f"{web}/auth/login/oidc?next=" + quote("/me/jabber?" + urlencode({"v": v}), safe="")))

    @app.get("/me/jabber")
    def jabber_sso_rueckweg():
        """Nach Pocket ID, in der Weboberfläche: Die Sitzung sagt, wer es ist. Sie endet hier, Jabber braucht sie nicht"""
        d = oeffnen(request.args.get("v", ""))
        if d is None or not an_sein(an.db):
            return meldung("Die Anmeldeseite ist abgelaufen. Bitte in Jabber noch einmal beginnen.")
        mail = str((session.get("user") or {}).get("email") or "").lower()
        geraete = geraete_von(mail) if mail else []
        if not d.get("b"):                # im Browser des Systems ist es vielleicht die Sitzung der Weboberfläche
            session.clear()
        if not geraete:
            return meldung("Zu deinem Konto gibt es kein Jabber-Gerät.", 403)
        # weiter über den Dienst „cisco“: Dort hinterlässt die Anmeldung ihr Cookie
        ziel = f"https://{d['h']}:8443/ssosp/oauth/geraet"
        v = siegel().dumps({**d, "g": [n for n, _ in geraete]})
        if len(geraete) == 1:
            return sicher(redirect(f"{ziel}?" + urlencode({"v": v, "g": siegel().dumps(geraete[0][0])})))
        return wahl(v, geraete, ziel)

    @app.get("/ipphone/uds-sso/public/oauthcb")
    def jabber_sso_ende():
        if not telefonweg():
            return Response("Not found", 404, content_type="text/plain")
        return seite(f"<h1>{escape(t('Angemeldet'))}</h1><p>{escape(t('Jabber macht jetzt von selbst weiter.'))}</p>")

    @app.get("/ipphone/uds-sso/user/whoami")
    def jabber_sso_wer():
        if not telefonweg():
            return Response("Not found", 404, content_type="text/plain")
        wer = name_von()
        if wer is None:
            return Response("Unauthorized", 401, {"WWW-Authenticate": "Bearer"}, content_type="text/plain")
        # Im Verfahren mit Code liest Jabber hier JSON mit user_id (getUCWhoAmIDoneWithCode), sonst den Text zwischen
        # USERID=' und '/> (getUserNameFromResponse, kein XML-Baum). Die Antwort enthält beides.
        return sicher(Response(json.dumps({"user_id": wer, "xml": f"<SSOUser USERID='{escape(wer)}'/>"}),
                               content_type="application/json; charset=UTF-8"))

    # ---- Schalter (Tab Anmeldung) ----

    def stand():
        m = app.config["PHONEAPP_MOBILE"]["mobiles"]()
        n = sum((g.get("cisco") or {}).get("modell") == "jabber" for g in m.values())
        return jsonify(ok=True, sso=an_sein(an.db), geraete=n, pocket_id=pocket_id(), chat=an.db.get(DOK, {}).get("chat") is True,
                       kalender=an.db.get(DOK, {}).get("kalender") is True,
                       chat_modul=bool(app.config.get("CHAT_AN", bool)()))

    @app.get("/api/anmeldung/jabber")
    def jabber_sso_lesen():
        return stand()

    @app.put("/api/anmeldung/jabber")
    def jabber_sso_schreiben():
        d = request.get_json(silent=True)
        neu = {k: d[k] for k in ("sso", "chat", "kalender") if k in d} if isinstance(d, dict) else {}
        if not neu or not all(isinstance(v, bool) for v in neu.values()):
            return jsonify(ok=False, error="Ungültige Anfrage."), 400
        with _SCHREIBEN:      # Lesen und Schreiben zusammen: Zwei Schalter zugleich überschrieben sich sonst
            an.db.put(DOK, {**an.db.get(DOK, {}), **neu})
        if ("chat" in neu or "kalender" in neu) and (f := app.config.get("CISCO_DATEIEN_NEU")):       # beides steht in jabber-config.xml
            f()
        return stand()
