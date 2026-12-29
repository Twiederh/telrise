"""
anmeldung.py - Benutzer aus dem AD und Anmeldung über Pocket ID (nur ohne CME): Einstellungen, Geheimnisse, /api/anmeldung

DB-Dokumente „anmeldung-oidc“ und „anmeldung-ad“; Client-Secret und Kennwort des Lesekontos stehen dort verschlüsselt
(geheim.Geheim, Schlüssel wie bei den Leitungen), die API liefert nur „gesetzt“. Ein leeres Feld lässt sie unverändert.
Den Abgleich macht adsync.py, die Anmeldung mit dem AD-Kennwort ad_anmeldung.py, die mit der
Windows-Sitzung windows_anmeldung.py, die Anmeldung auth.py (zulassung() sagt, wer hinein darf).
"""

from __future__ import annotations

import base64
import os
import re
import secrets
import ssl
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
from flask import jsonify, request, send_file

from db import open_db
from geheim import Geheim

BASE = Path(__file__).resolve().parent
DOK_OIDC, DOK_AD, DOK_STAND = "anmeldung-oidc", "anmeldung-ad", "anmeldung-ad-stand"
OIDC_STANDARD = {"an": False, "issuer": "", "client_id": "", "label": "Pocket ID", "admin_gruppe": "telrise-admins", "verwalter_gruppe": "", "gruppe": ""}
AD_STANDARD = {"an": False, "server": [], "tls": "ldaps", "ca": "", "konto": "", "basis": "", "gruppe": "",
               "feld": "telephoneNumber", "anmelden": False, "admin_gruppen": [], "verwalter_gruppen": [],
               # automatisch einrichten (adprov.py): Gruppe als DN, Bereich der internen Nummern, Standort (leer = erster)
               "prov_an": False, "prov_gruppe": "", "prov_von": "", "prov_bis": "", "prov_standort": ""}
FELDER = ("telephoneNumber", "ipPhone")
PORTS = {"ldaps": 636, "starttls": 389}
TAKT = 3600                             # Abstand der selbsttätigen Abgleiche in Sekunden
RE_SERVER = re.compile(r"(?=.{1,253}(:|$))[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*(:[0-9]{1,5})?")
RE_MAIL = re.compile(r"[^@\s]{1,100}@[^@\s]{1,99}")
_SCHREIBEN = threading.Lock()


class AnmeldungFehler(ValueError):
    pass


def _text(b: dict, feld: str, name: str, laenge: int = 300) -> str:
    v = b.get(feld)
    if v is None:
        return ""
    if not isinstance(v, str) or len(v) > laenge or re.search(r"[\x00-\x1f\x7f]", v.strip()):
        raise AnmeldungFehler(f"{name}: Text mit höchstens {laenge} Zeichen erwartet.")
    return v.strip()


def _geheimnis(b: dict, feld: str, name: str) -> str:
    """Wie eingegeben (ohne strip: Leerzeichen können zum Kennwort gehören); nur Leerzeichen = nicht eingegeben"""
    v = b.get(feld)
    if v is None:
        return ""
    if not isinstance(v, str) or len(v) > 500:
        raise AnmeldungFehler(f"{name}: Text mit höchstens 500 Zeichen erwartet.")
    return v if v.strip() else ""


class Einstellungen:
    def __init__(self, cfgdir: Path):
        self.dir = Path(cfgdir)
        self.geheim = Geheim(Path(os.environ.get("ANLAGE_KEY_FILE", "").strip() or self.dir / "anlage.key"))

    @property
    def db(self):
        return open_db(self.dir)

    def _auf(self, dok: str, feld: str) -> str:
        blob = self.db.get(dok, {}).get(feld)
        return (self.geheim.auf(base64.b64decode(blob)) or "") if blob else ""

    def _zu(self, text: str) -> str:
        return base64.b64encode(self.geheim.zu(text)).decode()

    # ---------------- Pocket ID ----------------

    def oidc(self) -> dict:
        roh = self.db.get(DOK_OIDC, {})
        return {**OIDC_STANDARD, **{k: roh[k] for k in OIDC_STANDARD if k in roh},
                "stand": roh.get("stand", ""), "secret_gesetzt": bool(roh.get("secret"))}

    def oidc_secret(self) -> str:
        return self._auf(DOK_OIDC, "secret")

    def oidc_schreiben(self, b: dict) -> None:
        neu = {"an": b.get("an") is True, "issuer": issuer_pruefen(_text(b, "issuer", "Adresse")),
               "client_id": _text(b, "client_id", "Client-ID"),
               "label": _text(b, "label", "Beschriftung", 40) or OIDC_STANDARD["label"],
               "admin_gruppe": _text(b, "admin_gruppe", "Administrator-Gruppe", 100),
               "verwalter_gruppe": _text(b, "verwalter_gruppe", "Verwalter-Gruppe", 100),
               "gruppe": _text(b, "gruppe", "Erlaubte Gruppe", 100)}
        if neu["label"].lower() == "lokal":     # „lokal“ kennzeichnet in der Sitzung den Administrator admin
            raise AnmeldungFehler("Die Beschriftung „lokal“ ist vergeben.")
        if neu["an"] and not (neu["issuer"] and neu["client_id"]):
            raise AnmeldungFehler("Zum Einschalten braucht es Adresse und Client-ID.")
        secret = _geheimnis(b, "secret", "Client-Secret").strip()
        with _SCHREIBEN:
            alt = self.db.get(DOK_OIDC, {})
            if b.get("secret_loeschen") is True:
                pass
            elif secret:
                neu["secret"] = self._zu(secret)
            elif alt.get("secret"):
                if alt.get("issuer") != neu["issuer"]:
                    raise AnmeldungFehler("Neue Adresse: Bitte das Client-Secret neu eingeben oder löschen.")
                neu["secret"] = alt["secret"]
            # neuer Stand beendet die Sitzungen über Pocket ID: Zulassung und Rolle gelten ab der Anmeldung
            gleich = alt.get("stand") and all(alt.get(k, OIDC_STANDARD[k]) == neu[k] for k in
                                              ("an", "issuer", "client_id", "admin_gruppe", "verwalter_gruppe", "gruppe"))
            neu["stand"] = alt["stand"] if gleich else secrets.token_hex(8)
            self.db.put(DOK_OIDC, neu)

    # ---------------- Active Directory ----------------

    def ad(self) -> dict:
        roh = self.db.get(DOK_AD, {})
        return {**AD_STANDARD, **{k: roh[k] for k in AD_STANDARD if k in roh},
                "frei": bool(roh.get("frei")), "prov_frei": roh.get("prov_frei", ""), "prov_url": roh.get("prov_url", ""),
                "kennwort_gesetzt": bool(roh.get("kennwort"))}

    def ad_kennwort(self) -> str:
        return self._auf(DOK_AD, "kennwort")

    def db_gesperrt(self) -> bool:
        """Redundanz: Der Server in Bereitschaft gleicht nicht selbst ab, er bekommt die Benutzer vom aktiven"""
        try:
            if self.db.sperre:
                self.db.sperre(DOK_AD)
        except Exception:  # noqa: BLE001
            return True
        return False

    def ad_aktiv(self) -> bool:
        """Entscheidet das AD, wer sich anmelden darf? Erst, wenn es durch eine übernommene Vorschau Benutzer gibt."""
        e = self.ad()
        return e["an"] and e["frei"]

    def ad_werte(self, b: dict | None = None) -> dict:
        """Gespeicherte Werte, bei b die des Formulars, geprüft, mit Kennwort; speichert nichts"""
        alt = self.ad()
        if b is None:
            return {**alt, "kennwort": self.ad_kennwort()}
        neu = {"an": b.get("an") is True, "server": _server(b.get("server")), "tls": b.get("tls") or "ldaps",
               "ca": _ca(b.get("ca")), "konto": _text(b, "konto", "Lesekonto"), "basis": _text(b, "basis", "Suchbasis"),
               "gruppe": _text(b, "gruppe", "Gruppe"), "feld": b.get("feld") or FELDER[0], "frei": alt["frei"],
               "prov_frei": alt["prov_frei"], "prov_url": alt["prov_url"], **_prov(b)}
        import ad_anmeldung
        neu["anmelden"], neu["admin_gruppen"] = b.get("anmelden") is True, ad_anmeldung.gruppen(b.get("admin_gruppen"))
        neu["verwalter_gruppen"] = ad_anmeldung.gruppen(b.get("verwalter_gruppen"), "Verwalter-Gruppen")
        if neu["tls"] not in PORTS:
            raise AnmeldungFehler("Verschlüsselung: LDAPS oder StartTLS.")
        if neu["feld"] not in FELDER:
            raise AnmeldungFehler("Feld der Telefonnummer: telephoneNumber oder ipPhone.")
        neu["kennwort"] = _geheimnis(b, "kennwort", "Kennwort")
        if not neu["kennwort"] and alt["kennwort_gesetzt"]:
            # ein gespeichertes Kennwort geht nie an einen anderen Server
            if set(neu["server"]) - set(alt["server"]):
                raise AnmeldungFehler("Neuer Server: Bitte das Kennwort des Lesekontos neu eingeben.")
            neu["kennwort"] = self.ad_kennwort()
        return neu

    def ad_schreiben(self, b: dict) -> None:
        w = self.ad_werte(b)
        if w["an"]:
            ad_vollstaendig(w)
        elif w["anmelden"]:
            raise AnmeldungFehler("Für die Anmeldung mit dem AD-Kennwort bitte auch den Abgleich einschalten.")
        if w["prov_an"]:
            if not w["an"]:
                raise AnmeldungFehler("Automatisch einrichten geht nur mit eingeschaltetem Abgleich.")
            if not (os.environ.get("VM_SMTP_HOST", "").strip() and os.environ.get("VM_SMTP_USER", "").strip()):
                raise AnmeldungFehler("Der QR-Code kommt per Mail: Bitte zuerst den E-Mail-Versand im Tab Einstellungen einrichten.")
        with _SCHREIBEN:
            alt = self.db.get(DOK_AD, {})
            neu = {k: w[k] for k in AD_STANDARD}
            neu["frei"] = bool(alt.get("frei"))
            if w["prov_an"] and alt.get("prov_frei") == w["prov_gruppe"]:      # neue Gruppe: erst wieder die Vorschau übernehmen
                neu |= {k: alt[k] for k in ("prov_frei", "prov_url") if k in alt}
            if w["kennwort"]:
                neu["kennwort"] = self._zu(w["kennwort"])
            elif alt.get("kennwort"):           # nicht lesbar (Schlüssel fehlt): stehen lassen
                neu["kennwort"] = alt["kennwort"]
            self.db.put(DOK_AD, neu)

    def ad_frei_setzen(self, url: str = "") -> None:
        with _SCHREIBEN:
            d = self.db.get(DOK_AD, {})
            neu = {**d, "frei": True}
            if d.get("prov_an"):
                neu |= {"prov_frei": d.get("prov_gruppe", ""), "prov_url": url}
            if neu != d:
                self.db.put(DOK_AD, neu)

    # ---------------- Wer darf hinein ----------------

    def zulassung(self, benutzer: dict, mail: str, issuer: str, sub: str, laufend: bool = False) -> str:
        """Grund der Ablehnung oder "". benutzer: Dokument telrise-users. laufend: Sitzung besteht schon, dann muss auch die
        Bindung noch stehen (gelöste Bindung beendet die Sitzung)."""
        u = benutzer.get("users", {}).get(mail) or {}
        if u.get("gesperrt"):
            return "Dieser Benutzer ist gesperrt."
        if self.ad_aktiv() and not u.get("ad"):
            return "Dieser Benutzer ist in der Anlage nicht bekannt."
        b = u.get("sub") or {}
        if b.get("issuer") == issuer and b.get("sub"):
            return "" if b["sub"] == sub else \
                "Diese E-Mail-Adresse gehört zu einem anderen Konto in Pocket ID. Der Administrator kann die Bindung lösen."
        return "Die Bindung an Pocket ID wurde gelöst." if laufend else ""


def issuer_pruefen(s: str) -> str:
    """Adresse ohne / am Ende; nur https:// (OIDC_HTTP_ERLAUBT=1 nur für Tests)"""
    if not s:
        return ""
    s = s.rstrip("/").removesuffix("/.well-known/openid-configuration")
    try:
        u = urlparse(s)
        ok = u.hostname and (u.scheme == "https" or u.scheme == "http" and os.environ.get("OIDC_HTTP_ERLAUBT") == "1") \
            and not (u.username or u.password or u.query or u.fragment) and (u.port or 1)
    except ValueError:
        ok = False
    if not ok:
        raise AnmeldungFehler("Adresse: mit https://, zum Beispiel https://id.example.com.")
    return s


def _server(v) -> list[str]:
    teile = v if isinstance(v, list) else re.split(r"[\s,;]+", v) if isinstance(v, str) else []
    out: list[str] = []
    for s in teile:
        s = str(s).strip().lower().removeprefix("ldaps://").removeprefix("ldap://").rstrip("/")
        if not s:
            continue
        if not RE_SERVER.fullmatch(s) or int((s.split(":") + ["1"])[1]) not in range(1, 65536):
            raise AnmeldungFehler(f"Server: Name oder Adresse erwartet, zum Beispiel dc1.example.com ({s[:80]}).")
        if s not in out:
            out.append(s)
    if len(out) > 5:
        raise AnmeldungFehler("Höchstens fünf Server.")
    return out


def _ca(v) -> str:
    v = v.strip() if isinstance(v, str) else ""
    if not v:
        return ""
    if len(v) > 100_000 or "PRIVATE KEY" in v:
        raise AnmeldungFehler("CA-Zertifikat: nur Zertifikate (PEM), kein privater Schlüssel.")
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations(cadata=v)
        if not ctx.cert_store_stats()["x509"]:
            raise ValueError
    except (ValueError, ssl.SSLError):
        raise AnmeldungFehler("CA-Zertifikat: kein gültiges Zertifikat im PEM-Format.") from None
    return v + "\n"


def _prov(b: dict) -> dict:
    """Felder „Automatisch einrichten“ aus dem Formular"""
    p = {"prov_an": b.get("prov_an") is True, "prov_gruppe": _text(b, "prov_gruppe", "Gruppe", 1000),
         "prov_von": _text(b, "prov_von", "Interne Nummern", 5), "prov_bis": _text(b, "prov_bis", "Interne Nummern", 5),
         "prov_standort": _text(b, "prov_standort", "Standort", 9)}
    von, bis = p["prov_von"], p["prov_bis"]
    if (von or bis) and not (re.fullmatch(r"[1-9][0-9]{1,4}", von) and re.fullmatch(r"[1-9][0-9]{1,4}", bis)
                             and len(von) == len(bis) and von <= bis):
        raise AnmeldungFehler("Interne Nummern: von und bis mit je 2 bis 5 Ziffern, gleich lang, zum Beispiel 200 bis 299.")
    if p["prov_an"] and "=" not in p["prov_gruppe"]:
        raise AnmeldungFehler("Automatisch einrichten: Bitte die Gruppe auswählen.")
    return p


def ad_vollstaendig(w: dict) -> None:
    fehlt = [n for k, n in (("server", "Server"), ("konto", "Lesekonto"), ("kennwort", "Kennwort"), ("basis", "Suchbasis"))
             if not w[k]]
    if fehlt:
        raise AnmeldungFehler("Es fehlt: " + ", ".join(fehlt) + ".")


def discovery(issuer: str) -> dict:
    """Beschreibung des Anbieters abrufen und den Issuer vergleichen"""
    url = f"{issuer}/.well-known/openid-configuration"
    try:
        r = requests.get(url, timeout=10, allow_redirects=False)
    except requests.exceptions.SSLError:
        raise AnmeldungFehler("Pocket ID: Das Zertifikat ist nicht gültig.") from None
    except requests.RequestException as e:
        raise AnmeldungFehler(f"Pocket ID nicht erreichbar ({type(e).__name__}).") from None
    try:
        d = r.json() if r.status_code == 200 else None
    except ValueError:
        d = None
    if not isinstance(d, dict) or not d.get("authorization_endpoint"):
        raise AnmeldungFehler(f"Unter dieser Adresse antwortet kein OpenID-Anbieter (Status {r.status_code}).")
    if str(d.get("issuer", "")).rstrip("/") != issuer:
        raise AnmeldungFehler(f"Der Anbieter nennt sich anders: {str(d.get('issuer', ''))[:200]}. Bitte diese Adresse eintragen.")
    return d


def register(app, an, cfgdir: Path, demo: bool) -> None:
    """Routen, Seite und Stundentakt. Nur im Einmal-/Eigen-Modus (Installation), sonst gibt es nichts davon."""
    if not (app.config.get("AUTH") or {}).get("einmal"):
        return
    import ad_anmeldung
    import adprov
    import adsync
    import portal
    import windows_anmeldung
    e = Einstellungen(cfgdir)
    ad = ad_anmeldung.AdAnmeldung(e)
    abgleich = adsync.Abgleich(app, e, an.daten)
    abgleich.prov = adprov.Provisionierung(app, an, e)
    windows_anmeldung.register(app, windows_anmeldung.WindowsAnmeldung(e, ad))
    app.config["ANMELDUNG"] = e

    @app.errorhandler(AnmeldungFehler)
    def on_err(f):
        return jsonify(ok=False, error=str(f)), getattr(f, "status", 400)

    def b() -> dict:
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            raise AnmeldungFehler("Ungültige Anfrage.")
        return d

    def rollen_fest(d: dict, alt: dict, *felder) -> dict:
        """Wer Administrator oder Verwalter ist, ändert nur ein Administrator: Für Verwalter bleiben die Gruppen stehen."""
        if ((app.config.get("ANGEMELDET") or dict)() or {}).get("rolle") == "verwalter":
            d = {**d, **{k: alt[k] for k in felder}}
        return d

    @app.get("/static/anmeldung.js")
    def anmeldung_js():
        return send_file(BASE / "static" / "anmeldung.js", mimetype="text/javascript", max_age=0)

    def callbacks() -> tuple[list[str], list[str]]:
        """(Callback-Adressen, Namen, für die das Zertifikat noch fehlt). Mit Namen, sobald einer eingetragen ist, auch
        schon vor dem Zertifikat: Pocket ID nimmt keine IP-Adresse"""
        import auth
        import servername
        fest, offen = auth.https_adresse(), []
        name = "" if fest else servername.eigener(e.db)
        if name:
            offen.append(name)
            fest = f"https://{name}"
        basen = [fest] if fest.startswith("https://") else [request.host_url.rstrip("/"), fest]
        # zweiter Server: gleiche Einstellungen, eigener Name
        red = app.config.get("REDUNDANZ")
        p = (red.z if red else {}).get("partner_info") or {}
        web, name = str(p.get("web") or ""), str(p.get("name") or "")
        if web.startswith("https://"):
            basen.append(web)
        elif name:
            offen.append(name)
            basen.append(f"https://{name}")
        return [f"{x}/auth/callback/oidc" for x in dict.fromkeys(x for x in basen if x)], offen

    def oidc_antwort():
        d = e.oidc()
        d.pop("stand")
        adressen, offen = callbacks()
        return jsonify(ok=True, **d, callbacks=adressen, ohne_zertifikat=offen)

    @app.get("/api/anmeldung/oidc")
    def anmeldung_oidc_lesen():
        return oidc_antwort()

    @app.put("/api/anmeldung/oidc")
    def anmeldung_oidc_schreiben():
        e.oidc_schreiben(rollen_fest(b(), e.oidc(), "admin_gruppe", "verwalter_gruppe"))
        return oidc_antwort()

    @app.post("/api/anmeldung/oidc/pruefen")
    def anmeldung_oidc_pruefen():
        issuer = issuer_pruefen(_text(b(), "issuer", "Adresse"))
        if not issuer:
            raise AnmeldungFehler("Bitte die Adresse eintragen.")
        discovery(issuer)
        return jsonify(ok=True, text="Pocket ID antwortet, die Adresse stimmt. Client-ID und Secret prüft erst eine Anmeldung.")

    def ad_antwort():
        a = e.db.get(ad_anmeldung.DOK_ADMINS, {})
        return jsonify(ok=True, **e.ad(), stand=e.db.get(DOK_STAND, {}),
                       standorte=[{"id": s["id"], "name": s["name"]} for s in an.daten().standorte if s["art"] != "rand"],
                       admins={"anzahl": len(a.get("guids") or []), "verwalter": len(a.get("verwalter") or []),
                               "ts": a.get("ts", 0), "fehler": a.get("fehler", "")})

    @app.get("/api/anmeldung/ad")
    def anmeldung_ad_lesen():
        return ad_antwort()

    @app.put("/api/anmeldung/ad")
    def anmeldung_ad_schreiben():
        vorher = ad.liest()
        e.ad_schreiben(rollen_fest(b(), e.ad(), "admin_gruppen", "verwalter_gruppen"))
        if ad.liest() or vorher:
            ad.admins_holen()                   # ein Fehler steht in der Antwort, gespeichert ist trotzdem
        return ad_antwort()

    @app.post("/api/anmeldung/ad/pruefen")
    def anmeldung_ad_pruefen():
        w = e.ad_werte(b())
        ad_vollstaendig(w)
        g = adsync.lesen(w)
        n = len(ad_anmeldung.admins_lesen(w))
        ad_anmeldung.admins_lesen(w, "verwalter_gruppen")       # eine falsch geschriebene Gruppe fällt hier auf
        return jsonify(ok=True, admins=n if w["admin_gruppen"] else None, text=f"Verbindung steht: {len(g.personen)} Benutzer mit E-Mail-Adresse, "
                                     f"{sum(1 for p in g.personen if p['nummer'])} davon mit Telefonnummer, "
                                     f"{len(g.uebersprungen)} übersprungen.")

    @app.post("/api/anmeldung/ad/gruppen")
    def anmeldung_ad_gruppen():
        """Gruppen für die Auswahl, mit den Werten des Formulars (auch vor dem Speichern)"""
        w = e.ad_werte({**b(), "prov_an": False})
        ad_vollstaendig(w)
        return jsonify(ok=True, gruppen=ad_anmeldung.gruppen_lesen(w))

    @app.post("/api/anmeldung/ad/vorschau")
    def anmeldung_ad_vorschau():
        return jsonify(ok=True, **abgleich.vorschau())

    @app.post("/api/anmeldung/ad/abgleich")
    def anmeldung_ad_abgleich():
        r = abgleich.ausfuehren(str(b().get("kennung") or ""), app.config["PHONEAPP_MOBILE"]["server_url"]())
        if ad.liest():
            ad.admins_holen()
        return jsonify(ok=True, **r)

    def eintrag(key: str, aendern) -> None:
        with portal.LOCK:
            d = portal.laden(e.db)
            u = d["users"].get(key.strip().lower())
            if not u:
                raise AnmeldungFehler("Diesen Benutzer gibt es nicht.")
            aendern(u)
            if not (u.get("numbers") or u.get("sip_domain") or u.get("ad") or u.get("sub") or u.get("vorlage")):
                d["users"].pop(key.strip().lower())
            portal.speichern(app, e.db, d)

    @app.delete("/api/users/<path:key>/bindung")
    def users_bindung(key):
        eintrag(key, lambda u: u.pop("sub", None))
        return jsonify(ok=True)

    @app.delete("/api/users/<path:key>/zuordnung")
    def users_zuordnung(key):
        daten = an.daten()

        def aendern(u):
            if not u.get("ad") or u.get("gesperrt"):
                raise AnmeldungFehler("Das geht nur bei einem nicht gesperrten Benutzer aus dem AD.")
            nr = adsync.nummer_finden(u["ad"].get("nummer", ""), daten)
            wem = adsync.inhaber(portal.laden(e.db)["users"], nr, key.strip().lower()) if nr else ""
            if wem and nr not in u.get("numbers", []):
                raise AnmeldungFehler(f"Anschluss {nr} gehört schon zu {wem}. Ist das gewollt, bitte von Hand zuordnen.")
            u["zuordnung"], u["numbers"] = "ad", [nr] if nr else []
        eintrag(key, aendern)
        return jsonify(ok=True)

    if not demo:
        def takt():
            time.sleep(60)
            while True:
                try:
                    if e.ad_aktiv() and not e.db_gesperrt() and time.time() - e.db.get(DOK_STAND, {}).get("ts", 0) >= TAKT:
                        abgleich.ausfuehren()
                except AnmeldungFehler:
                    pass                        # steht im Stand, die Karte zeigt ihn
                except Exception as f:  # noqa: BLE001 – der Takt läuft weiter
                    print(f"AD-Abgleich: {type(f).__name__}", flush=True)
                try:
                    if not e.db_gesperrt():
                        ad.takt(TAKT)
                except AnmeldungFehler:
                    pass                        # steht im Stand, die Karte zeigt ihn
                except Exception as f:  # noqa: BLE001 – der Takt läuft weiter
                    print(f"AD-Administratoren: {type(f).__name__}", flush=True)
                time.sleep(60)
        threading.Thread(target=takt, name="ad-abgleich", daemon=True).start()
