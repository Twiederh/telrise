"""
plugins.py - Plugins und Sprachpakete (nur Anlage ohne CME), Beschreibung für Autoren: docs/plugins.md

Ein Plugin ist ein Ordner mit plugin.json. Mitgelieferte liegen in plugins/<id>/ im Image, hochgeladene (ZIP, Tab Module) in
<Konfigurationsordner>/plugins/<id>/ und damit in der Sicherung. Zwei Arten:
- "plugin": Python-Paket mit start(p). p (Klasse Plugin) hängt es ein: Schnittstelle, Seiten am Telefon, Ereignisse der Anlage,
  Einstellungen; Oberfläche in static/, Übersetzungen in sprachen/<kürzel>.json.
- "sprache": Wörterbücher (oberflaeche.json, protokolle.json, asterisk.json, recorder.json) und Ansagen der Voicemail (ansagen/), kein Programm.

Ein- und Ausschalten wirkt ohne Neustart. Dazu nimmt die Weiche /api/plugin/<id>/… und /ipphone/<id>/… die Anfragen an, Flask
lässt nach dem Start keine neuen Routen mehr zu. Was an ist, steht im Dokument plugins ({"an": {id: true/false}}, bei
hochgeladenen Programmen statt true der Prüfwert des Inhalts: Eine andere Fassung läuft erst, wenn sie neu bestätigt ist). Bei zwei
Servern gleicht die Redundanz nur dieses Dokument ab, die Dateien lädt man an jedem Server hoch.

Ein Plugin läuft im Prozess von telrise und darf alles, was telrise darf. Deshalb: hochladen nur aus dem Verwaltungsnetz, nie über
den MCP-Server, zuerst immer ausgeschaltet, einschalten nur nach ausdrücklicher Bestätigung.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from html import escape
from pathlib import Path

from flask import abort, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.routing import Map, Rule

import menue
import sprachen
import umnummerieren
import vm_ansagen

BASE = Path(__file__).resolve().parent
MITGELIEFERT = BASE / "plugins"
API = 1                                  # steigt nur, wenn alte Plugins nicht mehr laufen
DOK = "plugins"
ARTEN = ("plugin", "sprache")
MAX_ZIP, MAX_INHALT, MAX_DATEIEN = 10 << 20, 50 << 20, 500
RE_ID = re.compile(r"[a-z][a-z0-9-]{1,30}")
RE_DATEI = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
RE_WEG = re.compile(r"[\w#*-]+(\.[\w#*-]+)*")
WOERTER = ("oberflaeche", "protokolle", "asterisk", "recorder")
TON = (".g722", ".wav16", ".sln16", ".wav")     # was Asterisk hier laden kann (modules.conf); .g722 klingt mit und ohne HD am besten
RE_TON = re.compile(r"([A-Za-z0-9-]+/)?[A-Za-z0-9_-]+")
MARKE = ".laedt"                         # Datei im Ordner plugins: Plugin, das gerade startet
TAKT = 60


class PluginFehler(ValueError):
    pass


# ---------- Paket prüfen ----------

def _text(d: dict, feld: str, hoechstens: int, pflicht: bool = True) -> str:
    w = d.get(feld, "")
    if not isinstance(w, str) or len(w) > hoechstens or (pflicht and not w.strip()):
        raise PluginFehler(f"plugin.json: {feld} fehlt oder ist ungültig (höchstens {hoechstens} Zeichen).")
    return w.strip()


def _json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise PluginFehler(f"{p.name} fehlt oder ist kein lesbares JSON.") from None
    if not isinstance(d, dict):
        raise PluginFehler(f"{p.name} fehlt oder ist kein lesbares JSON.")
    return d


def woerterbuch_pruefen(p: Path) -> int:
    """Platzhalter und Auszeichnungen passen zum Original, sonst fehlen Werte in der Anzeige. Ergebnis: Zahl der Übersetzungen"""
    n = 0
    for de, neu in _json(p).items():
        if not isinstance(neu, str):
            raise PluginFehler(f"{p.name}: Übersetzung ist kein Text: {de[:80]}")
        if de.startswith("@") or not neu:            # leer = noch nicht übersetzt, bleibt deutsch
            continue
        if set(re.findall(r"\{(\d+)", de)) != set(re.findall(r"\{(\d+)", neu)):
            raise PluginFehler(f"{p.name}: Platzhalter passen nicht: {de[:80]}")
        if sorted(re.findall(r"<[^<>]*>", de)) != sorted(re.findall(r"<[^<>]*>", neu)):
            raise PluginFehler(f"{p.name}: Auszeichnungen passen nicht: {de[:80]}")
        n += 1
    return n


def ansagen_pruefen(ordner: Path, d: dict) -> dict:
    """Abschnitt ansagen der plugin.json und Ordner ansagen/. Ergebnis {} = Paket ohne Ansagen"""
    a, wurzel = d.get("ansagen"), ordner / "ansagen"
    if a is None and not wurzel.is_dir():
        return {}
    if not isinstance(a, dict) or not wurzel.is_dir():
        raise PluginFehler("Ansagen brauchen den Ordner ansagen/ und den Abschnitt ansagen in plugin.json.")
    dateien = [p.relative_to(wurzel) for p in wurzel.rglob("*") if p.is_file()]
    for p in dateien:
        if p.suffix not in TON or not RE_TON.fullmatch(p.with_suffix("").as_posix()):
            raise PluginFehler(f"Ansage mit unzulässigem Namen oder Format: {str(p)[:80]} (erlaubt: {', '.join(TON)}).")
    if not any(p.with_suffix("").as_posix() == "vm-gruss" for p in dateien):
        raise PluginFehler("In ansagen/ fehlt vm-gruss, die allgemeine Begrüßung.")
    m = {"stimme": _text(a, "stimme", 60), "gruss": " ".join(_text(a, "gruss", 300).split()), "gemini": _text(a, "gemini", 20, False) or "Sulafat",
         "stil": _text(a, "stil", 200, False), "dateien": len(dateien)}
    if "{0}" not in m["gruss"]:
        raise PluginFehler("plugin.json: In gruss fehlt der Platzhalter für den Namen.")
    if menue.GEMINI + m["gemini"] not in menue.GEMINI_STIMMEN:
        raise PluginFehler("plugin.json: gemini nennt keine bekannte Stimme.")
    return m


def lesen(ordner: Path, eigen: bool = False) -> dict:
    """plugin.json geprüft. eigen: mitgeliefert, darf ein Dokument mit altem Namen behalten"""
    d = _json(ordner / "plugin.json")
    kennung = d.get("id")
    if not isinstance(kennung, str) or not RE_ID.fullmatch(kennung):
        raise PluginFehler("plugin.json: id aus Kleinbuchstaben, Ziffern und Bindestrich, 2 bis 31 Zeichen.")
    if d.get("art") not in ARTEN:
        raise PluginFehler("plugin.json: art ist plugin oder sprache.")
    if d.get("api") != API:
        raise PluginFehler(f"Das Paket ist für eine andere Fassung der Schnittstelle gebaut ({str(d.get('api'))[:10]} statt {API}).")
    m = {"id": kennung, "art": d["art"], "name": _text(d, "name", 40), "version": _text(d, "version", 20),
         "beschreibung": _text(d, "beschreibung", 300, False), "autor": _text(d, "autor", 60, False), "eigen": eigen, "ordner": ordner}
    if d["art"] == "sprache":
        k = d.get("kuerzel")
        if not isinstance(k, str) or not re.fullmatch(r"[a-z]{2}", k):
            raise PluginFehler("plugin.json: kuerzel ist die Sprache mit zwei Buchstaben, zum Beispiel fr.")
        if k == "de" or (sprachen.ORDNER / f"{k}.json").exists():
            raise PluginFehler(f"Die Sprache {k} gehört schon zu Telrise.")
        m |= {"kuerzel": k, "texte": woerterbuch_pruefen(ordner / "oberflaeche.json"), "ansagen": ansagen_pruefen(ordner, d)}
        for w in WOERTER[1:]:
            if (ordner / f"{w}.json").exists():
                woerterbuch_pruefen(ordner / f"{w}.json")
        return m
    if not (ordner / "__init__.py").is_file():
        raise PluginFehler("Im Paket fehlt __init__.py mit start(p).")
    skripte, nummern = d.get("skripte", []), d.get("nummern", [])
    if not isinstance(skripte, list) or not all(isinstance(s, str) and RE_DATEI.fullmatch(s) and (ordner / "static" / s).is_file() for s in skripte):
        raise PluginFehler("plugin.json: skripte nennt Dateien, die nicht in static/ liegen.")
    if not isinstance(nummern, list) or not all(isinstance(w, str) and RE_WEG.fullmatch(w) for w in nummern):
        raise PluginFehler("plugin.json: nummern ist ungültig.")
    for p in sorted((ordner / "sprachen").glob("*.json")):
        woerterbuch_pruefen(p)
    return m | {"tab": _text(d, "tab", 40, False), "suche": _text(d, "suche", 300, False), "skripte": skripte, "nummern": nummern,
                "dokument": d.get("dokument") if eigen and d.get("dokument") else f"plugin-{kennung}",
                "an_mit_daten": bool(eigen and d.get("an_mit_daten"))}


def pruefwert(ordner: Path) -> str:
    """sha256 über alle Dateien des Pakets"""
    h = hashlib.sha256()
    for p in sorted(p for p in ordner.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        name, inhalt = p.relative_to(ordner).as_posix().encode(), p.read_bytes()
        h.update(b"%d:%s%d:" % (len(name), name, len(inhalt)) + inhalt)
    return h.hexdigest()


def auspacken(roh: bytes, ziel: Path) -> None:
    """ZIP ohne Pfadflucht, Links und Übergröße; ein gemeinsamer Ordner ganz oben (wie ihn der Finder packt) fällt weg"""
    try:
        z = zipfile.ZipFile(io.BytesIO(roh))
        infos = [i for i in z.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX/")
                 and i.filename.rsplit("/", 1)[-1] != ".DS_Store" and "__pycache__" not in i.filename.split("/")]
        if not infos or len(infos) > MAX_DATEIEN:
            raise PluginFehler(f"Das Paket ist leer oder hat mehr als {MAX_DATEIEN} Dateien.")
        oben = {i.filename.split("/", 1)[0] for i in infos}
        vorn = f"{oben.pop()}/" if len(oben) == 1 and all("/" in i.filename for i in infos) else ""
        rest = MAX_INHALT
        for i in infos:
            name = i.filename.removeprefix(vorn)
            if not all(RE_DATEI.fullmatch(t) for t in name.split("/")) or stat.S_ISLNK(i.external_attr >> 16):
                raise PluginFehler(f"Unzulässiger Dateiname im Paket: {name[:80]}")
            p = ziel / name
            p.parent.mkdir(parents=True, exist_ok=True)
            with z.open(i) as f:                     # die Größe im Verzeichnis des ZIP kann lügen
                inhalt = f.read(rest + 1)
            rest -= len(inhalt)
            if rest < 0:
                raise PluginFehler("Das Paket ist ausgepackt zu groß.")
            p.write_bytes(inhalt)
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError) as e:
        raise PluginFehler(f"Die Datei ist kein lesbares ZIP-Paket ({type(e).__name__}).") from None


# ---------- Was ein Plugin benutzen darf ----------

class Plugin:
    """Bekommt start(p). Alles, was hier eingehängt wird, hängt telrise beim Ausschalten wieder aus.

    Fest zugesagt (API 1) sind die Methoden und Eigenschaften unten. p.app und p.an sind das Innere von telrise: Sie gehen, können
    sich aber mit jeder Version ändern."""

    def __init__(self, verwalter: "Plugins", m: dict):
        self._v, self.id, self.ordner = verwalter, m["id"], m["ordner"]
        self._dokument = m["dokument"]
        self._karte = {"api": Map(), "telefon": Map()}
        self._ziele: dict[str, object] = {}
        self._ereignis, self._menue, self._ende, self._fehler = [], [], [], []
        self._beitrag: dict[str, object] = {}
        self._schluss = threading.Event()

    app = property(lambda self: self._v.app)
    an = property(lambda self: self._v.an)

    # Einstellungen: ein JSON-Dokument je Plugin, in Sicherung und Abgleich der Redundanz enthalten

    def lesen(self) -> dict:
        d = self.an.db.get(self._dokument, {})
        return d if isinstance(d, dict) else {}

    def schreiben(self, d: dict) -> None:
        self.an.db.put(self._dokument, d)

    def verschluesseln(self, text: str) -> str:
        """Für Kennwörter in den Einstellungen"""
        import base64
        return base64.b64encode(self.an.geheim.zu(text)).decode()

    def entschluesseln(self, wert: str) -> str:
        import base64
        return self.an.geheim.auf(base64.b64decode(wert)) or "" if wert else ""

    # Anlage

    def anschluesse(self) -> list[dict]:
        return [{"nummer": a["nummer"], "name": a["name"]} for a in self.an.daten().anschluesse]

    def ereignis(self, f) -> None:
        """f(event: dict) für jedes AMI-Ereignis von Asterisk. Läuft im gemeinsamen Faden: nichts Langsames, dafür faden()"""
        self._ereignis.append(f)

    def variable(self, kanal: str, name: str) -> str:
        """Variable oder Funktion eines Kanals, leer ohne Verbindung zu Asterisk"""
        return (self._v.ami.getvar(kanal, name) or "") if self._v.ami else ""

    def waehlplan(self, feld: str, f) -> None:
        """Beitrag zum Wählplan. Es gibt „tueren“: f() -> Anschlüsse von Türklingeln, bei denen *5 im Gespräch TuerCode meldet"""
        if feld not in Plugins.BEITRAEGE:
            raise PluginFehler(f"Beitrag zum Wählplan unbekannt: {feld}")
        self._beitrag[feld] = f

    def neu_schreiben(self) -> None:
        """Wählplan neu schreiben, nachdem sich ein Beitrag geändert hat"""
        self.an.schreiben()

    # Schnittstelle und Telefone

    def _weg(self, art: str, pfad: str, methoden) -> object:
        def merken(f):
            ziel = f"{art}{len(self._ziele)}"
            self._ziele[ziel] = f
            self._karte[art].add(Rule(pfad, endpoint=ziel, methods=list(methoden)))
            return f
        return merken

    def route(self, pfad: str, methoden=("GET",)):
        """@p.route("/x/<id>") -> /api/plugin/<Plugin>/x/<id>, nur angemeldete Administratoren"""
        return self._weg("api", pfad, methoden)

    def telefonseite(self, pfad: str):
        """@p.telefonseite("/x") -> /ipphone/<Plugin>/x, nur für die Cisco-Telefone der Anlage"""
        return self._weg("telefon", pfad, ("GET",))

    def telefonmenue(self, f) -> None:
        """f(ip) -> (Text, Adresse, vorn: bool) oder None: Eintrag unter „Dienste“ am Cisco-Telefon"""
        self._menue.append(f)

    def telefon_nummern(self) -> list[str]:
        """In einer Telefonseite: Nummern des Telefons, das gerade fragt"""
        return self.app.config["TELEFON_NUMMERN"](request.remote_addr or "")

    def fehler(self, klasse) -> None:
        """Ausnahmen dieser Klasse werden zu {ok: false, error: Text} mit Status 400 (ValueError gilt immer)"""
        self._fehler.append(klasse)

    # Ablauf

    def faden(self, f, *a) -> threading.Thread:
        def lauf():
            try:
                f(*a)
            except Exception:  # noqa: BLE001
                self._v.melden(self.id, "Faden")
        t = threading.Thread(target=lauf, daemon=True, name=f"plugin-{self.id}")
        t.start()
        return t

    def takt(self, sekunden: float, f) -> None:
        """f() alle sekunden, bis das Plugin ausgeschaltet wird; erstes Mal sofort"""
        def lauf():
            while not self._schluss.is_set():
                try:
                    f()
                except Exception:  # noqa: BLE001
                    self._v.melden(self.id, "Takt")
                self._schluss.wait(max(1, sekunden))
        self.faden(lauf)

    def ende(self, f) -> None:
        """f() beim Ausschalten"""
        self._ende.append(f)

    def log(self, text: str) -> None:
        print(f"Plugin {self.id}: {text}", flush=True)


# ---------- Verwaltung ----------

class Plugins:
    BEITRAEGE = ("tueren",)

    def __init__(self, app, an, cfgdir: Path, mitgeliefert: Path = MITGELIEFERT):
        self.app, self.an, self.db, self.ami = app, an, an.db, None
        self.cfgdir, self.mitgeliefert, self.eigene = Path(cfgdir), mitgeliefert, Path(cfgdir) / "plugins"
        self.lock = threading.RLock()
        self.da: dict[str, dict] = {}                # geprüfte plugin.json je id
        self.kaputt: dict[str, str] = {}             # id -> warum sie nicht zu lesen ist
        self.laeuft: dict[str, Plugin] = {}
        self.fehler: dict[str, str] = {}             # id -> warum es nicht läuft
        self.gesperrt: set[str] = set()              # Namen, die telrise selbst unter /ipphone/ benutzt

    # Bestand

    def suchen(self) -> None:
        with self.lock:
            da, kaputt = {}, {}
            for wurzel, eigen in ((self.mitgeliefert, True), (self.eigene, False)):
                for o in sorted(wurzel.iterdir()) if wurzel.is_dir() else ():
                    if not o.is_dir() or not RE_ID.fullmatch(o.name) or o.name in da:
                        continue
                    try:
                        m = lesen(o, eigen)
                        if m["id"] != o.name:
                            raise PluginFehler("Der Ordner heißt anders als die id.")
                        if m["art"] == "plugin" and not eigen:
                            m["pruefwert"] = pruefwert(o)
                        da[o.name] = m
                    except PluginFehler as e:
                        kaputt[o.name] = str(e)
            self.da, self.kaputt = da, kaputt
            for m in da.values():                    # auch ausgeschaltet: Die Nummer steht trotzdem in den Einstellungen
                if m.get("nummern"):
                    umnummerieren.DOKUMENTE[m["dokument"]] = tuple(m["nummern"])

    def gewollt(self, kennung: str) -> bool:
        an = (self.db.get(DOK, {}) or {}).get("an") or {}
        m = self.da[kennung]
        if m.get("pruefwert"):
            return an.get(kennung) == m["pruefwert"]
        if kennung in an:
            return bool(an[kennung])
        # vor den Plugins eingerichtet: läuft nach dem Update weiter
        return bool(m.get("an_mit_daten") and any((self.db.get(m["dokument"], {}) or {}).values()))

    # Ein und aus

    def melden(self, kennung: str, wo: str) -> None:
        print(f"Plugin {kennung}: Fehler ({wo})\n{traceback.format_exc()}", flush=True)

    def _starten(self, kennung: str) -> None:
        m = self.da[kennung]
        name = f"telrise_plugin_{kennung.replace('-', '_')}"
        p, marke = Plugin(self, m), self.eigene / MARKE
        try:
            if not m["eigen"]:                       # bleibt liegen, wenn das Plugin telrise beim Start mitreißt
                self.eigene.mkdir(parents=True, exist_ok=True)
                marke.write_text(kennung)
            self._vergessen(name)
            spec = importlib.util.spec_from_file_location(name, m["ordner"] / "__init__.py", submodule_search_locations=[str(m["ordner"])])
            modul = importlib.util.module_from_spec(spec)
            sys.modules[name] = modul
            spec.loader.exec_module(modul)
            modul.start(p)
        except (Exception, SystemExit) as e:  # noqa: BLE001   die Anlage läuft ohne das Plugin weiter
            self.melden(kennung, "Start")
            self.fehler[kennung] = f"{type(e).__name__}: {e}"[:300]
            self._aushaengen(p, name)
            return
        finally:
            if not m["eigen"]:
                marke.unlink(missing_ok=True)
        self.fehler.pop(kennung, None)
        self.laeuft = {**self.laeuft, kennung: p}
        print(f"Plugin {kennung} {m['version']} läuft", flush=True)

    @staticmethod
    def _vergessen(name: str) -> None:
        for n in [n for n in sys.modules if n == name or n.startswith(name + ".")]:
            del sys.modules[n]

    def _aushaengen(self, p: Plugin, name: str) -> None:
        p._schluss.set()
        for f in p._ende:
            try:
                f()
            except Exception:  # noqa: BLE001
                self.melden(p.id, "Ende")
        self._vergessen(name)

    def _anhalten(self, kennung: str) -> None:
        p = self.laeuft[kennung]
        self.laeuft = {k: v for k, v in self.laeuft.items() if k != kennung}
        self._aushaengen(p, f"telrise_plugin_{kennung.replace('-', '_')}")
        print(f"Plugin {kennung} ausgeschaltet", flush=True)

    def abgleichen(self, start: bool = False) -> bool:
        """Starten und anhalten, bis es zum Dokument passt. True, wenn sich etwas geändert hat"""
        with self.lock:
            vorher = set(self.laeuft)
            haengt = ""
            if start:
                try:
                    haengt = (self.eigene / MARKE).read_text().strip()
                    (self.eigene / MARKE).unlink()
                except OSError:
                    pass
                if haengt:
                    self.fehler[haengt] = "Telrise ist beim Start dieses Plugins stehen geblieben. Aus- und wieder einschalten versucht es neu."
            for k in list(self.laeuft):
                if k not in self.da or not self.gewollt(k):
                    self._anhalten(k)
            for k, m in self.da.items():
                if not self.gewollt(k):
                    self.fehler.pop(k, None)
                elif m["art"] == "plugin" and k not in self.laeuft and k not in self.fehler:
                    self._starten(k)
            return self._sprachen() or set(self.laeuft) != vorher

    def _sprachen(self) -> bool:
        """Wörterbücher und Stimmen der eingeschalteten Pakete und Plugins anmelden, was Asterisk und Recorder brauchen, in den gemeinsamen
        Ordner legen. True, wenn sich die Stimmen geändert haben: Sie stehen im Wählplan."""
        pakete = {m["kuerzel"]: m["ordner"] for k, m in self.da.items() if m["art"] == "sprache" and self.gewollt(k)}
        sprachen.zusatz_setzen(pakete, [p.ordner / "sprachen" for p in self.laeuft.values()])
        for dienst in ("asterisk", "recorder"):
            ziel = self.cfgdir / "sprachen" / dienst
            soll = {f"{k}.json": (o / f"{dienst}.json").read_bytes() for k, o in pakete.items() if (o / f"{dienst}.json").exists()}
            for p in ziel.glob("*.json") if ziel.is_dir() else ():
                if p.name not in soll:
                    p.unlink()
            for name, roh in soll.items():
                if not (ziel / name).exists() or (ziel / name).read_bytes() != roh:
                    ziel.mkdir(parents=True, exist_ok=True)
                    neu = ziel / f".{name}.neu"
                    neu.write_bytes(roh)
                    neu.chmod(0o644)
                    neu.replace(ziel / name)
        return self._ansagen()

    def _ansagen(self) -> bool:
        """Asterisk sucht Ansagen unter sounds/<kürzel>, im Image ein Verweis auf sprachen/ansagen/<kürzel> (asterisk/Dockerfile)"""
        pakete = {m["kuerzel"]: m for k, m in self.da.items() if m.get("ansagen") and self.gewollt(k)}
        ziel = self.cfgdir / "sprachen" / "ansagen"
        for p in ziel.iterdir() if ziel.is_dir() else ():
            if p.name not in pakete:
                p.unlink()
        for k, m in pakete.items():                  # relativ: Der Ordner heißt bei Asterisk anders als hier
            weg = Path("../../plugins") / m["id"] / "ansagen"
            if not (ziel / k).is_symlink() or (ziel / k).readlink() != weg:
                ziel.mkdir(parents=True, exist_ok=True)
                (ziel / k).unlink(missing_ok=True)
                (ziel / k).symlink_to(weg)
        vorher = set(vm_ansagen.PAKETE)
        vm_ansagen.pakete_setzen(pakete)
        return set(vm_ansagen.PAKETE) != vorher

    def schalten(self, kennung: str, ein: bool) -> None:
        with self.lock:
            d = self.db.get(DOK, {}) or {}
            wert = self.da[kennung].get("pruefwert") or True
            self.db.put(DOK, {**d, "an": {**(d.get("an") or {}), kennung: wert if ein else False}})
            self.fehler.pop(kennung, None)
            self.abgleichen()
        self.an.schreiben()

    def installieren(self, roh: bytes) -> dict:
        """Hochgeladenes Paket ablegen. Ein Programm ist danach aus, auch eine neue Fassung (gewollt()), bis es jemand bestätigt"""
        self.eigene.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".neu-", dir=self.eigene) as t:
            neu = Path(t) / "paket"
            neu.mkdir()
            auspacken(roh, neu)
            m = lesen(neu)
            k = m["id"]
            with self.lock:
                if k in self.gesperrt or (self.mitgeliefert / k).exists():
                    raise PluginFehler(f"Die id {k} benutzt Telrise schon selbst.")
                anderes = next((x["name"] for x in self.da.values() if m["art"] == "sprache" and x.get("kuerzel") == m["kuerzel"] and x["id"] != k), "")
                if anderes:
                    raise PluginFehler(f"Für diese Sprache gibt es schon das Paket {anderes}.")
                ziel = self.eigene / k
                if ziel.exists():
                    ziel.replace(Path(t) / "alt")
                neu.replace(ziel)
                self.fehler.pop(k, None)
                self.suchen()
                geaendert = self.abgleichen()
        if geaendert:
            self.an.schreiben()
        return m

    def entfernen(self, kennung: str) -> None:
        with self.lock:
            shutil.rmtree(self.eigene / kennung)
            self.fehler.pop(kennung, None)
            self.suchen()
            geaendert = self.abgleichen()
            d = self.db.get(DOK, {}) or {}
            red = getattr(self.an, "redundanz", None)
            if kennung in (d.get("an") or {}) and not (red and red.gesperrt):      # in Bereitschaft gilt das Dokument des aktiven Servers
                self.db.put(DOK, {**d, "an": {k: w for k, w in d["an"].items() if k != kennung}})
        if geaendert:
            self.an.schreiben()

    # Aufrufe aus telrise

    def ereignis(self, event: dict) -> None:
        for p in self.laeuft.values():
            for f in p._ereignis:
                try:
                    f(event)
                except Exception:  # noqa: BLE001   die anderen Zuhörer gehen weiter
                    self.melden(p.id, "Ereignis")

    def beitrag(self, feld: str) -> list:
        aus = []
        for p in self.laeuft.values():
            if f := p._beitrag.get(feld):
                try:
                    aus += f()
                except Exception:  # noqa: BLE001
                    self.melden(p.id, "Wählplan")
        return aus

    def menue(self, ip: str):
        """Einträge für vvm.py, das je Funktion nur einen nimmt: der erste gewinnt"""
        for p in self.laeuft.values():
            for f in p._menue:
                try:
                    if x := f(ip):
                        return x
                except Exception:  # noqa: BLE001
                    self.melden(p.id, "Telefonmenü")
        return None

    def anfrage(self, kennung: str, art: str, pfad: str):
        """Anfrage an das Plugin weitergeben"""
        p = self.laeuft.get(kennung)
        if p is None:
            abort(404)
        try:
            ziel, werte = p._karte[art].bind("").match("/" + pfad, method=request.method)
            return p._ziele[ziel](**werte)
        except HTTPException as e:                   # telrise macht aus 405 sonst 500
            if e.response is not None:
                return e.response
            return jsonify(ok=False, error="Nicht gefunden." if e.code == 404 else str(e.description)), e.code
        except (ValueError, *p._fehler) as e:
            return jsonify(ok=False, error=str(e)), 400
        except Exception as e:  # noqa: BLE001
            self.melden(kennung, "Anfrage")
            return jsonify(ok=False, error=f"Fehler im Plugin {self.da[kennung]['name']}: {type(e).__name__}"), 500

    def seite(self, html: str) -> str:
        """Tabs und Skripte der laufenden Plugins in anlage.html einsetzen"""
        tabs = skripte = ""
        for k in self.laeuft:
            m = self.da[k]
            if m["tab"]:
                tabs += (f'<section class="tab-panel" id="tab-plugin-{k}" data-label="{escape(m["tab"])}"><section class="card" id="plugin-{k}-card"'
                         f' data-suche="{escape(m["suche"])}" data-titel="{escape(m["name"])}"></section></section>\n')
            skripte += "".join(f'<script src="/static/plugin/{k}/{s}?v={escape(m["version"])}"></script>\n' for s in m["skripte"])
        return html.replace("<!-- PLUGIN-TABS -->", tabs).replace("<!-- PLUGIN-SKRIPTE -->", skripte)

    def liste(self) -> list[dict]:
        with self.lock:
            an_dok = (self.db.get(DOK, {}) or {}).get("an") or {}

            def grund(k: str, m: dict, an: bool) -> str:
                if not an and m.get("pruefwert") and an_dok.get(k):
                    return "Eine andere Fassung war eingeschaltet. Diese hier läuft erst, wenn du sie einschaltest."
                return self.fehler.get(k, "") if an else ""
            aus = [{**{f: m[f] for f in ("id", "art", "name", "version", "beschreibung", "autor", "eigen")}, "an": (an := self.gewollt(k)),
                    "laeuft": k in self.laeuft or (an and m["art"] == "sprache"), "fehler": grund(k, m, an),
                    "tab": f"plugin-{k}" if m.get("tab") and k in self.laeuft else "", "kuerzel": m.get("kuerzel", ""), "texte": m.get("texte", 0),
                    "ansagen": bool(m.get("ansagen"))}
                   for k, m in self.da.items()]
            aus += [{"id": k, "art": "", "name": k, "version": "", "beschreibung": "", "autor": "", "eigen": (self.mitgeliefert / k).is_dir(), "an": False,
                     "laeuft": False, "fehler": f, "tab": "", "kuerzel": "", "texte": 0} for k, f in self.kaputt.items()]
            # eingeschaltet, aber hier nicht vorhanden: am anderen Server der Redundanz hochgeladen
            fehlt = [k for k, an in an_dok.items() if an and k not in self.da and k not in self.kaputt]
            return aus + [{"id": k, "art": "", "name": k, "version": "", "beschreibung": "", "autor": "", "eigen": True, "an": False, "laeuft": False,
                           "fehler": "Auf diesem Server nicht vorhanden. Das Paket bitte auch hier hochladen.", "tab": "", "kuerzel": "", "texte": 0} for k in fehlt]


def register(app, an, cfgdir: Path, demo: bool) -> Plugins:
    """Einmal beim Start, vor dem ersten an.schreiben()"""
    v = an.plugins = app.config["PLUGINS"] = Plugins(app, an, cfgdir)
    v.gesperrt = {r.rule.split("/")[2] for r in app.url_map.iter_rules() if r.rule.startswith("/ipphone/") and "<" not in r.rule.split("/")[2]}
    v.suchen()
    v.abgleichen(start=True)
    app.config.setdefault("PHONE_MENU", []).insert(0, v.menue)

    @app.errorhandler(PluginFehler)
    def plugin_fehler(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.route("/api/plugin/<kennung>/", defaults={"pfad": ""}, methods=["GET", "POST", "PUT", "DELETE"])
    @app.route("/api/plugin/<kennung>/<path:pfad>", methods=["GET", "POST", "PUT", "DELETE"])
    def plugin_anfrage(kennung, pfad):
        return v.anfrage(kennung, "api", pfad)

    @app.get("/ipphone/<kennung>/<path:pfad>")
    def plugin_telefonseite(kennung, pfad):
        if request.environ.get("cme.phone") != "1" or (kennung not in v.da and kennung not in v.kaputt):
            abort(404)
        if kennung not in v.laeuft:                  # Taste am Telefon ist noch belegt
            import vvm
            return vvm.xml_resp(vvm.xml_text(v.da.get(kennung, {}).get("name", kennung), "", sprachen.am_telefon("Diese Funktion ist ausgeschaltet."),
                                             [(sprachen.am_telefon("Schließen"), vvm.EXIT)]))
        return v.anfrage(kennung, "telefon", pfad)

    @app.get("/static/plugin/<kennung>/<path:datei>")
    def plugin_datei(kennung, datei):
        if kennung not in v.laeuft:
            abort(404)
        return send_from_directory(v.laeuft[kennung].ordner / "static", datei, max_age=0)

    @app.get("/static/plugins.js")
    def plugins_js():
        return send_from_directory(BASE / "static", "plugins.js", mimetype="text/javascript", max_age=0)

    def nur_im_haus() -> None:
        import auth
        import zugriff
        if request.environ.get(auth.MCP) or request.environ.get(auth.SUPPORT) or zugriff.oeffentlich(auth.client_ip(request)):
            raise PluginFehler("Plugins lassen sich nur aus dem eigenen Netz hochladen und einschalten.")

    @app.get("/api/plugins")
    def plugins_lesen():
        gesamt = len(sprachen.buch("en"))
        return jsonify(ok=True, plugins=v.liste(), texte=gesamt)

    @app.post("/api/plugins/datei")
    def plugins_hochladen():
        nur_im_haus()
        f = request.files.get("datei")
        roh = f.read(MAX_ZIP + 1) if f else b""
        if not roh or len(roh) > MAX_ZIP:
            raise PluginFehler("Bitte ein ZIP-Paket bis 10 MB wählen.")
        m = v.installieren(roh)
        return jsonify(ok=True, id=m["id"], name=m["name"], art=m["art"])

    @app.delete("/api/plugins/datei/<kennung>")
    def plugins_entfernen(kennung):
        if not RE_ID.fullmatch(kennung) or not (v.eigene / kennung).is_dir():
            abort(404)
        v.entfernen(kennung)
        return jsonify(ok=True)

    @app.put("/api/plugins/<kennung>")
    def plugins_schalten(kennung):
        b = request.get_json(force=True, silent=True)
        if kennung not in v.da:
            abort(404)
        if not isinstance(b, dict) or not isinstance(b.get("an"), bool):
            raise PluginFehler("Ungültige Anfrage: an muss wahr oder falsch sein.")
        m = v.da[kennung]
        if b["an"] and m["art"] == "plugin" and not m["eigen"]:
            nur_im_haus()
            if b.get("bestaetigt") is not True:
                return jsonify(ok=False, bestaetigen=True, error="Das Plugin ist ein fremdes Programm mit allen Rechten von Telrise. "
                               "Es kann Kennwörter und Gespräche lesen. Nur einschalten, wenn du dem Autor vertraust."), 409
        v.schalten(kennung, b["an"])
        return jsonify(ok=True, fehler=v.fehler.get(kennung, ""), warnung=an.meldung)

    if not demo:
        def takt():
            while True:
                time.sleep(TAKT)
                try:                                 # am zweiten Server ändert die Redundanz das Dokument
                    if v.abgleichen():
                        an.schreiben()
                except Exception:  # noqa: BLE001
                    v.melden("-", "Abgleich")
        threading.Thread(target=takt, daemon=True, name="plugins").start()
    return v
