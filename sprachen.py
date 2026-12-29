"""Sprachen der Weboberfläche: static/i18n.js und die Wörterbücher static/sprachen/<kürzel>.json.

Der Quelltext ist deutsch. Eine neue Sprache ist nur eine neue Datei dort ("@name": Name in der Auswahl, "@locale" für Datum
und Uhrzeit, dann deutscher Text → Übersetzung) oder ein Sprachpaket (plugins.py, zusatz_setzen()). Ausgeliefert unter /login/, weil /static/ erst nach der Anmeldung geht.

Texte, die nicht über den Browser laufen:
  text(sprache, "… {0}", wert)    ein Text in einer bestimmten Sprache (Mitteilungen der Apps)
  satz(sprache, fertiger_text)    fertigen Text Zeile für Zeile übersetzen, ein Eintrag mit {0} passt als Muster (Mails, Protokolle)
  mail(fertiger_text)             dasselbe in der Sprache der Anlage (Karte „Sprache der Mails und Telefone“, Dokument sprache)
  am_telefon("… {0}", wert)       in der Sprache des Cisco-Telefons, das die Seite gerade abruft, sonst der Anlage
Asterisk und Recorder haben eigene Images: Sie lesen die Datei `sprache` im Konfigurationsordner und ihre sprachen/<kürzel>.json.
Protokolle der Container bleiben deutsch; static/protokolle/<kürzel>.json übersetzt sie beim Anzeigen in der Oberfläche.
"""
import json
import re
import threading
import time
import zlib
from functools import lru_cache
from pathlib import Path

from flask import Response, abort, current_app, g, has_request_context, jsonify, request, send_from_directory

STATIC = Path(__file__).resolve().parent / "static"
ORDNER = STATIC / "sprachen"

# Aus plugins.py: pakete = {kürzel: Ordner eines Sprachpakets}, woerter = Ordner sprachen/ der laufenden Plugins
_zusatz: dict = {"pakete": {}, "woerter": []}


def zusatz_setzen(pakete: dict, woerter: list) -> None:
    _zusatz.update(pakete=dict(pakete), woerter=list(woerter))


def _quellen(sprache: str, ordner: Path) -> tuple:
    """((datei, stand), …): eigenes Wörterbuch, Sprachpaket, Plugins; bei gleichem Text gilt das erste"""
    dateien = [ordner / f"{sprache}.json"]
    if sprache in _zusatz["pakete"] and ordner in PAKET_DATEI:
        dateien.append(_zusatz["pakete"][sprache] / PAKET_DATEI[ordner])
    if ordner == ORDNER:
        dateien += [o / f"{sprache}.json" for o in _zusatz["woerter"]]
    aus = []
    for p in dateien:
        try:
            aus.append((str(p), p.stat().st_mtime))
        except OSError:
            continue
    return tuple(aus)


def verfuegbar(ordner: Path = ORDNER) -> tuple:
    """({kürzel: name}, stand) – Deutsch immer zuerst; stand ändert sich mit jeder Datei"""
    namen, stand = {"de": "Deutsch"}, 0
    for p in sorted(ordner.glob("*.json")):
        if not re.fullmatch(r"[a-z]{2}", p.stem):
            continue
        try:
            namen[p.stem] = str(json.loads(p.read_text(encoding="utf-8")).get("@name") or p.stem)
        except (OSError, ValueError, AttributeError):
            continue            # kaputte Datei: Sprache fehlt in der Auswahl
        s = p.stat()
        stand = max(stand, int(s.st_mtime)) + s.st_size
    if ordner == ORDNER and (_zusatz["pakete"] or _zusatz["woerter"]):
        for k in sorted(_zusatz["pakete"]):
            namen.setdefault(k, _roh(_quellen(k, ordner)).get("@name") or k)
        stand += zlib.crc32(repr([_quellen(k, ordner) for k in namen]).encode())
    return namen, stand


@lru_cache(maxsize=16)
def _roh(quellen: tuple) -> dict:
    """Wörterbücher zusammengelegt, samt @name und @locale; Leeres fehlt, eine kaputte Datei zählt nicht"""
    aus: dict = {}
    for datei, _stand in reversed(quellen):
        try:
            aus.update({k: v for k, v in json.loads(Path(datei).read_text(encoding="utf-8")).items() if isinstance(v, str) and v})
        except (OSError, ValueError, AttributeError):
            continue
    return aus


@lru_cache(maxsize=16)
def _lesen(quellen: tuple) -> dict:
    return {k: v for k, v in _roh(quellen).items() if not k.startswith("@")}


def buch(sprache: str, ordner: Path = ORDNER) -> dict:
    """Wörterbuch; leer für Deutsch, unbekannte Sprachen und kaputte Dateien"""
    if not sprache or sprache == "de" or not re.fullmatch(r"[a-z]{2}", sprache):
        return {}
    return _lesen(_quellen(sprache, ordner))


def _fuellen(vorlage: str, werte) -> str:
    """{0} = Wert, {1:e=s,en=s} = Endung (war der Wert „e“, dann „s“)"""
    def ersatz(m):
        w = str(werte[int(m[1])]) if int(m[1]) < len(werte) else ""
        return w if m[2] is None else dict(x.partition("=")[::2] for x in m[2].split(",")).get(w, w)
    return re.sub(r"\{(\d+)(?::([^}]*))?\}", ersatz, vorlage)


def text(sprache: str, deutsch: str, *werte) -> str:
    """Text in einer Sprache; {0} … = Werte. Ohne Wörterbuch oder Eintrag deutsch."""
    return _fuellen(buch(sprache).get(deutsch) or deutsch, werte)


@lru_cache(maxsize=16)
def _muster(quellen: tuple) -> list:
    """[(längstes festes Stück, Ausdruck, Nummern der Werte, Übersetzung, feste Buchstaben)], das genaueste zuerst"""
    aus = []
    for de, neu in _lesen(quellen).items():
        teile = re.split(r"\{(\d+)\}", de)
        fest = teile[::2]
        if len(teile) == 1 or sum(len(re.findall(r"[^\W\d_]", t)) for t in fest) < 4:
            continue
        ausdruck = "".join(re.escape(t) if i % 2 == 0 else "(.*?)" for i, t in enumerate(teile))
        aus.append((sum(map(len, fest)), max(fest, key=len), re.compile(ausdruck), [int(n) for n in teile[1::2]], neu,
                    sum(len(re.findall(r"[^\W\d_]", t)) for t in fest)))
    return [x[1:] for x in sorted(aus, key=lambda x: -x[0])]


def _zeile(quellen: tuple, z: str, buchstaben: int = 4) -> str | None:
    """Übersetzung einer Zeile oder None; Muster nur mit so vielen festen Buchstaben (sonst trifft „{0} Zeilen“ fremde Sätze)"""
    genau = _lesen(quellen).get(z)
    if genau:
        return genau
    for stueck, ausdruck, nummern, neu, fest in _muster(quellen):
        if fest >= buchstaben and stueck in z and (m := ausdruck.fullmatch(z)):
            werte = [""] * (max(nummern) + 1)
            for nr, w in zip(nummern, m.groups()):
                werte[nr] = _lesen(quellen).get(w, w)      # „eingehend“ als Wert
            return _fuellen(neu, werte)
    return None


@lru_cache(maxsize=4096)
def _satz(quellen: tuple, z: str) -> str:
    kern = z.strip()
    if not re.search(r"[^\W\d_]{2}", kern):
        return z
    neu = _zeile(quellen, kern, 10)
    if neu is None:             # mehrere Sätze in einer Zeile: jeden für sich
        teile = re.split(r"(?<=[.!?]) (?=[A-ZÄÖÜ])", kern)
        neu = " ".join(_zeile(quellen, t, 10) or t for t in teile) if len(teile) > 1 else kern
    return z.replace(kern, neu, 1)


def satz(sprache: str, fertig: str, ordner: Path = ORDNER) -> str:
    """Fertiger deutscher Text, Zeile für Zeile übersetzt; was das Wörterbuch nicht kennt, bleibt stehen"""
    if not buch(sprache, ordner):
        return fertig
    quellen = _quellen(sprache, ordner)
    return "\n".join(_satz(quellen, z) for z in fertig.split("\n"))


# ---------------------------------------------------------------- Protokolle der Container (Anzeige in der Oberfläche)

PROTOKOLLE = STATIC / "protokolle"
PAKET_DATEI = {ORDNER: "oberflaeche.json", PROTOKOLLE: "protokolle.json"}
# Zeit und Name vorn: Docker-Compose („web-1  | “), Python-Logging, Kamailio („ 5(27) INFO: <script>: “)
_VORSPANN = re.compile(r"^(?:[\w.-]+\s*\| )?(?:\[?\d{4}-\d\d-\d\d[T ][\d:.,]+\S*\s+)?(?:\[?(?:DEBUG|INFO|WARNING|ERROR|CRITICAL)\]?:?\s+)?"
                       r"(?:\s*\d+\(\d+\) [A-Z]+: (?:\{[^}]*\} )?(?:<\w+>: )?)?")


def protokoll(sprache: str, roh: str) -> str:
    """Protokoll eines Containers übersetzen; Vorspann (Zeit, Stufe) und unbekannte Zeilen bleiben"""
    b = buch(sprache, PROTOKOLLE)
    if not b:
        return roh
    quellen = _quellen(sprache, PROTOKOLLE)

    def eine(z: str) -> str:
        vorn = _VORSPANN.match(z)[0]
        rest = z[len(vorn):]
        neu = _zeile(quellen, rest)
        if neu is None and (m := re.match(r"[\w.-]+: ", rest)) and (t := _zeile(quellen, rest[m.end():])):
            neu = m[0] + t          # „kamailio: …“, „recorder: …“
        return vorn + (neu if neu is not None else rest)
    return "\n".join(eine(z) for z in roh.split("\n"))


# ---------------------------------------------------------------- Sprache der Anlage (Mails, Anzeige an den Telefonen)

_anlage = {"db": None}


def anlage() -> str:
    """Gewählte Sprache der Mails und Telefone, Standard Deutsch"""
    db = _anlage["db"]
    d = db.get("sprache", {}) if db else {}
    s = d.get("anlage") if isinstance(d, dict) else ""
    return s if isinstance(s, str) and s in verfuegbar()[0] else "de"


def mail(fertig: str) -> str:
    return satz(anlage(), fertig)


def telefonsprache() -> str:
    """Menüsprache des Telefons, das gerade fragt (telefondienst.py setzt TELEFON_SPRACHE), sonst die der Anlage"""
    if not has_request_context():
        return anlage()
    if "telefonsprache" not in g:
        fn = current_app.config.get("TELEFON_SPRACHE")
        try:
            s = fn(request.remote_addr or "") if fn else ""
        except Exception:       # noqa: BLE001 – die Seite kommt trotzdem
            s = ""
        g.telefonsprache = s if s in verfuegbar()[0] else anlage()
    return g.telefonsprache


def am_telefon(deutsch: str, *werte) -> str:
    """Text am Display. Ein Eintrag „… (Telefon)“ geht vor, wo die Oberfläche dasselbe Wort anders meint („Beenden“)."""
    b = buch(telefonsprache())
    return _fuellen(b.get(f"{deutsch} (Telefon)") or b.get(deutsch) or deutsch, werte)


def einhaengen(app, db, cfgdir: Path, demo: bool = False) -> None:
    """GET/PUT /api/sprache; Datei `sprache` für Asterisk und Recorder (auch auf dem Zweitserver, der nur das Dokument bekommt)"""
    _anlage["db"] = db
    datei = Path(cfgdir) / "sprache"

    def schreiben() -> None:
        s = anlage() + "\n"
        try:
            if datei.exists() or s != "de\n":
                if not datei.exists() or datei.read_text() != s:
                    neu = datei.with_name(".sprache.neu")
                    neu.write_text(s)
                    neu.chmod(0o644)
                    neu.replace(datei)
        except OSError as e:
            print(f"Sprache: {datei} nicht geschrieben ({type(e).__name__})", flush=True)

    @app.get("/static/sprache.js")
    def sprache_js():
        return send_from_directory(STATIC, "sprache.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/sprache")
    def sprache_lesen():
        return jsonify(ok=True, anlage=anlage(), gewaehlt=bool(db.get("sprache", {})), auswahl=verfuegbar()[0])

    @app.put("/api/sprache")
    def sprache_setzen():
        b = request.get_json(silent=True)
        s = b.get("anlage") if isinstance(b, dict) else None
        if not isinstance(s, str) or s not in verfuegbar()[0]:
            return jsonify(ok=False, error="Diese Sprache gibt es nicht."), 400
        db.put("sprache", {"anlage": s})
        schreiben()
        return sprache_lesen()

    if demo:
        return

    def takt():
        while True:
            try:
                schreiben()
            except Exception as e:  # noqa: BLE001 – der Faden läuft weiter
                import nebenlauf
                nebenlauf.melden("Sprache der Anlage nicht geschrieben", e)
            time.sleep(60)
    threading.Thread(target=takt, daemon=True, name="sprache").start()


def register(app):
    @app.get("/login/i18n.js")
    def i18n_js():
        namen, stand = verfuegbar()
        kopf = f"window.TELRISE_SPRACHEN={json.dumps(namen, ensure_ascii=False)};window.TELRISE_SPRACHEN_STAND={stand};\n"
        return Response(kopf + (STATIC / "i18n.js").read_text(encoding="utf-8"), mimetype="text/javascript",
                        headers={"Cache-Control": "no-cache"})

    @app.get("/login/sprachen/<datei>")
    def sprachdatei(datei):
        if not re.fullmatch(r"[a-z]{2}\.json", datei):
            abort(404)
        quellen = _quellen(datei[:2], ORDNER)
        if not quellen or datei[:2] not in verfuegbar()[0]:
            abort(404)
        if len(quellen) == 1 and quellen[0][0] == str(ORDNER / datei):
            return send_from_directory(ORDNER, datei, mimetype="application/json", max_age=86400)
        return Response(json.dumps(_roh(quellen), ensure_ascii=False), mimetype="application/json", headers={"Cache-Control": "max-age=86400"})
