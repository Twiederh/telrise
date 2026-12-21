"""Domain-Regeln: mit welchen fremden Domains über Adressen telefoniert werden darf.

Dokument `domains` = {"modus": "alle"|"nur"|"ausser", "liste": [...]}. telrise hängt die Regel
als Zeilen an `sip-aliases` (`zeilen`), Kamailio entscheidet danach (route DOMAIN_PRUEFEN).
Einträge: `example.com` oder `*.example.com` (trifft nur Unterdomains)."""
import ipaddress
import re

MODI = ("alle", "nur", "ausser")
MAX_EINTRAEGE = 200
_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


def _labels(text: str) -> list[str]:
    """Labels in Kleinschreibung und Punycode; ValueError bei Unsinn."""
    out = []
    for l in text.split("."):
        l = l.lower()
        if l and not l.isascii():
            l = l.encode("idna").decode("ascii")
        if not _LABEL.match(l):
            raise ValueError
        out.append(l)
    return out


def _ohne_punkt(text: str) -> str:
    """Genau einen Punkt am Ende entfernen, wie Kamailio (re.subst /\\.$//); "x.de.." bleibt ungültig."""
    return text[:-1] if text.endswith(".") else text


def normalisieren(eintrag: str) -> str:
    roh = (eintrag or "").strip()
    try:
        text = _ohne_punkt(roh.lower())
        stern = text.startswith("*.")
        if stern:
            text = text[2:]
        try:
            ipaddress.ip_address(text)
        except ValueError:
            pass
        else:
            raise ValueError
        labels = _labels(text)
        if len(labels) < 2:
            raise ValueError
    except (ValueError, UnicodeError):
        raise ValueError(f"Keine gültige Domain: {roh}") from None
    return ("*." if stern else "") + ".".join(labels)


def pruefen_regel(d: dict) -> dict:
    if d is None:
        d = {}
    if not isinstance(d, dict):
        raise ValueError("Ungültige Regel")
    modus = d.get("modus", "alle")
    if not isinstance(modus, str) or modus not in MODI:
        raise ValueError(f"Unbekannter Modus: {modus}")
    liste = d.get("liste") or []
    if isinstance(liste, str):
        liste = [t for t in re.split(r"[,;\s]+", liste) if t]
    if not isinstance(liste, list) or not all(isinstance(e, str) for e in liste):
        raise ValueError("Die Domains müssen als Liste oder Text kommen")
    norm = sorted({normalisieren(e) for e in liste})
    if len(norm) > MAX_EINTRAEGE:
        raise ValueError(f"Höchstens {MAX_EINTRAEGE} Einträge")
    return {"modus": modus, "liste": norm}


def _treffer(liste: list[str], domain: str) -> str:
    """Der Eintrag, der die Domain trifft, sonst ''."""
    if domain in liste:
        return domain
    labels = domain.split(".")
    for i in range(1, len(labels) - 1):          # echte Suffixe mit mindestens zwei Labels
        muster = "*." + ".".join(labels[i:])
        if muster in liste:
            return muster
    return ""


def erlaubt(regel: dict, domain: str, eigene: list[str]) -> tuple[bool, str]:
    d = _ohne_punkt((domain or "").strip().lower())
    if d in {_ohne_punkt((e or "").strip().lower()) for e in eigene}:
        return True, "eigene Domain"
    modus = (regel or {}).get("modus", "alle")
    if modus == "alle":
        return True, ""
    treffer = _treffer(regel.get("liste") or [], d)
    if modus == "ausser":
        return (False, f"gesperrt durch {treffer}") if treffer else (True, "")
    return (True, f"erlaubt durch {treffer}") if treffer else (False, "nicht in der Liste")


def zeilen(regel: dict) -> list[str]:
    modus = (regel or {}).get("modus", "alle")
    if modus not in ("nur", "ausser"):
        return []
    return [f"@m {modus}"] + [f"@x {e}" for e in regel.get("liste") or []]


def register(app, db) -> None:
    """GET/PUT /api/domains, POST /api/domains/pruefen (Regel im DB-Dokument `domains`)"""
    import os
    from flask import jsonify, request

    def gespeichert() -> dict:
        try:
            return pruefen_regel(db.get("domains", {}))
        except ValueError:
            return {"modus": "alle", "liste": []}

    def eigene() -> list[str]:
        # wie Kamailio (DOMAIN_PRUEFEN): auch der Realm SIP_DOMAIN gilt als eigene Domain
        roh = list(app.config["SIP_DOMAINS"]()) + [os.environ.get("SIP_GW_NAME", ""), os.environ.get("SIP_DOMAIN", "")]
        return list(dict.fromkeys(_ohne_punkt(d.strip().lower()) for d in roh if d and d.strip()))

    app.config["DOMAIN_REGEL"] = lambda d: erlaubt(gespeichert(), d, eigene())   # auch für XMPP (xmpp.py)
    app.config["EIGENE_DOMAINS"] = eigene

    def antwort():
        r = gespeichert()
        return jsonify(ok=True, modus=r["modus"], liste=r["liste"], eigene=eigene(),
                       aktiv=bool(os.environ.get("SIP_PUBLIC_DOMAIN", "").strip()))

    @app.get("/static/domains.js")
    def domains_js():
        from pathlib import Path
        from flask import send_file
        return send_file(Path(__file__).parent / "static" / "domains.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/domains")
    def domains_lesen():
        return antwort()

    @app.put("/api/domains")
    def domains_speichern():
        try:
            roh = request.get_json(silent=True)
            if not isinstance(roh, dict):
                raise ValueError("Erwartet wird ein JSON-Objekt mit modus und liste.")
            regel = pruefen_regel(roh)
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        db.put("domains", regel)
        app.config["SIP_ALIASES"]()
        return antwort()

    @app.post("/api/domains/pruefen")
    def domains_pruefen():
        roh = request.get_json(silent=True)
        if not isinstance(roh, dict):
            return jsonify(ok=False, error="Erwartet wird ein JSON-Objekt mit adresse."), 400
        text = str(roh.get("adresse") or "").strip()
        dom = text.rpartition("@")[2]
        try:
            dom = normalisieren(dom)
        except ValueError:
            return jsonify(ok=False, error="Keine gültige Adresse oder Domain."), 400
        ok, grund = erlaubt(gespeichert(), dom, eigene())
        return jsonify(ok=True, erlaubt=ok, grund=grund)
