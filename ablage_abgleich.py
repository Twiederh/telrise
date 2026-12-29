"""
ablage_abgleich.py - Aufnahmen und Faxe auf beiden Servern gleich halten (redundanz.py, nur ohne CME)

Wie bei den Voicemails (voicemail_abgleich.py) holt jeder Server beim anderen und ändert nur seine eigenen Ordner.

  * Ein Eintrag ist eine <id>.json mit ihren Dateien (Ton, PDF, TIFF, Abschrift): "r" Aufnahmen, "f" empfangene,
    "o" gesendete Faxe. Die ids enthalten Zeit und Zufall und sind auf beiden Servern verschieden.
  * Merkliste je Ablage in <Ordner>/.abgleich/liste: "n" Eintrag -> [Prüfsumme, Zähler, Merkmal der Dateien hier],
    "w" gelöschte -> [Zähler, Zeit]. Jede Änderung hier erhöht den Zähler, der höhere gilt, bei Gleichstand gelöscht
    vor geändert und sonst der Hauptserver.
  * Sie liegt neben den Dateien, damit sie mit ihnen verloren geht: Ein leerer Ordner holt dann alles neu, statt beim
    anderen Server alles zu löschen.
  * Was noch läuft (Abschrift, Fax wird gesendet), wartet, bis es fertig ist. Eine Änderung gilt erst, wenn sie zwei
    Takte lang gleich aussieht.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

TAKT = 10
PAUSE = 60               # s bis zum nächsten Versuch nach einem Fehler oder bei einem Partner ohne diesen Abgleich
STUECK = 4 << 20
VERGESSEN = 90 * 86400
HAENGT = 86400           # s, nach denen eine nie fertig gewordene Abschrift trotzdem übertragen wird
FREI = 1 << 30           # so viel bleibt auf der Platte mindestens frei
RE_ID = re.compile(r"[0-9A-Za-z][0-9A-Za-z._-]{0,79}")
ENDUNGEN = {"r": ("mp3", "wav", "txt", "json"), "f": ("pdf", "tif", "json"), "o": ("pdf", "tif", "json")}     # json zuletzt


class Spaeter(Exception):
    """Gerade nicht möglich, beim nächsten Takt wieder"""


class Voll(Exception):
    pass


def _sichern(p: Path) -> None:
    fd = os.open(p, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Ablage:
    """Ein Ordner mit Einträgen und seine Merkliste"""

    def __init__(self, art: str, ordner: Path, lager: Path):
        self.art, self.ordner, self.lager = art, ordner, lager       # lager: .abgleich auf demselben Dateisystem
        self.datei = lager / f"liste-{art}"
        self.n: dict[str, list] = {}
        self.w: dict[str, list] = {}
        self._gesehen: dict[str, object] = {}
        self._geschrieben = ""

    def laden(self) -> None:
        self.lager.mkdir(parents=True, exist_ok=True)
        for p in self.lager.glob("neu-*"):
            shutil.rmtree(p, ignore_errors=True)
        try:
            z = json.loads(self.datei.read_text(encoding="utf-8"))
            self.n, self.w = dict(z["n"]), dict(z["w"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"Abgleich der Ablage: Merkliste unlesbar ({type(e).__name__}), sie wird neu angelegt", flush=True)

    def schreiben(self) -> None:
        text = json.dumps({"n": self.n, "w": self.w}, sort_keys=True)
        if text == self._geschrieben:
            return
        tmp = self.datei.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(self.datei)
        _sichern(self.lager)
        self._geschrieben = text

    def dateien(self, k: str) -> list[Path]:
        return [p for e in ENDUNGEN[self.art] if (p := self.ordner / f"{k}.{e}").is_file()]

    def merkmal(self, k: str) -> list:
        return [[p.suffix, s.st_mtime_ns, s.st_size] for p in self.dateien(k) for s in (p.stat(),)]

    def fertig(self, k: str) -> bool:
        try:
            p = self.ordner / f"{k}.json"
            d = json.loads(p.read_text(encoding="utf-8"))
            if self.art == "r":
                return d.get("transcript_status") != "pending" or time.time() - p.stat().st_mtime > HAENGT
            return self.art == "f" or d.get("status") != "calling"
        except (OSError, ValueError, AttributeError):
            return False

    def summen(self, k: str) -> dict:
        out = {}
        for p in self.dateien(k):
            with p.open("rb") as f:
                h = hashlib.file_digest(f, "sha256").hexdigest()
                out[p.suffix[1:]] = [os.fstat(f.fileno()).st_size, h]
        return out

    @staticmethod
    def summe(s: dict) -> str:
        return hashlib.sha256(json.dumps(s, sort_keys=True).encode()).hexdigest()

    def lesen(self) -> None:
        """Änderungen im eigenen Ordner in die Merkliste"""
        self.ordner.mkdir(parents=True, exist_ok=True)
        da = {f[:-5] for f in os.listdir(self.ordner) if f.endswith(".json") and RE_ID.fullmatch(f[:-5])}
        for k in da:
            try:
                m = self.merkmal(k)
                alt = self.n.get(k)
                if alt and alt[2] == m:
                    self._gesehen.pop(k, None)
                    continue
                if self._gesehen.get(k) != m or not self.fertig(k):
                    self._gesehen[k] = m
                    continue
                s = self.summe(self.summen(k))
                if self.merkmal(k) != m:
                    continue
                for p in self.dateien(k):
                    _sichern(p)
            except FileNotFoundError:
                continue                      # eben gelöscht oder umbenannt
            weg = self.w.pop(k, None)
            zaehler = alt[1] if alt else weg[0] if weg else 0
            self.n[k] = [s, zaehler + (not alt or alt[0] != s), m]
            self._gesehen.pop(k, None)
        for k in set(self.n) - da:
            if self._gesehen.get(k) == "weg":
                self.w[k] = [self.n.pop(k)[1] + 1, time.time()]
                del self._gesehen[k]
            else:
                self._gesehen[k] = "weg"

    def unveraendert(self, k: str) -> None:
        """Hier eben geändert oder noch in Arbeit: erst wieder lesen"""
        if self.merkmal(k) != (self.n[k][2] if k in self.n else []):
            raise Spaeter

    def ablegen(self, k: str, tmp: Path, soll: dict) -> None:
        self.unveraendert(k)
        for e in ENDUNGEN[self.art]:
            if e in soll:
                (tmp / e).replace(self.ordner / f"{k}.{e}")
            else:
                (self.ordner / f"{k}.{e}").unlink(missing_ok=True)
        _sichern(self.ordner)

    def loeschen(self, k: str) -> None:
        self.unveraendert(k)
        for p in self.dateien(k):
            p.unlink(missing_ok=True)
        _sichern(self.ordner)


class Abgleich:
    def __init__(self, app, red, aufnahmen: Path, faxe: Path, gesendet: Path):
        self.app, self.red = app, red
        self.ablagen = {"r": Ablage("r", aufnahmen, aufnahmen / ".abgleich"),
                        "f": Ablage("f", faxe, faxe / ".abgleich"),
                        "o": Ablage("o", gesendet, faxe / ".abgleich")}
        self.liste: tuple[str, bytes] = ("", b"")
        self.er: dict = {}
        self.er_stand = ""
        self.pause: dict[tuple, float] = {}
        self._alt_bis = -1e9
        self._meldung = ""
        self.zustand, self.offen, self.voll, self.zeit = "start", 0, False, 0.0
        red.ablage = self
        red.aktionen.update({"ab-liste": self.a_liste, "ab-info": self.a_info, "ab-datei": self.a_datei})

    def laden(self) -> None:
        for a in self.ablagen.values():
            a.laden()

    def veroeffentlichen(self) -> None:
        for a in self.ablagen.values():
            a.schreiben()
        roh = json.dumps({x: {"n": {k: v[:2] for k, v in a.n.items()}, "w": {k: v[0] for k, v in a.w.items()}}
                          for x, a in self.ablagen.items()}, sort_keys=True).encode()
        self.liste = (hashlib.sha256(roh).hexdigest(), roh)

    # ---------- Anfragen des anderen Servers ----------

    def a_liste(self, d: dict) -> dict:
        stand, roh = self.liste
        return {"stand": stand, **({} if d.get("stand") == stand else {"_roh": roh})}

    def _quelle(self, d: dict) -> tuple[Ablage, str]:
        import redundanz
        a, k = self.ablagen.get(str(d.get("art"))), str(d.get("k") or "")
        if not a or k not in a.n:
            raise redundanz.RedundanzFehler("Nicht gefunden.")
        return a, k

    def a_info(self, d: dict) -> dict:
        import redundanz
        a, k = self._quelle(d)
        try:
            return {"dateien": a.summen(k)}
        except OSError:
            raise redundanz.RedundanzFehler("Nicht gefunden.") from None

    def a_datei(self, d: dict) -> dict:
        import redundanz
        a, k = self._quelle(d)
        ab, e = int(d.get("ab") or 0), str(d.get("endung") or "")
        if ab < 0 or e not in ENDUNGEN[a.art]:
            raise redundanz.RedundanzFehler("Unzulässige Datei.")
        try:
            with (a.ordner / f"{k}.{e}").open("rb") as f:
                f.seek(ab)
                return {"_roh": f.read(STUECK)}
        except OSError:
            raise redundanz.RedundanzFehler("Nicht gefunden.") from None

    # ---------- vom anderen Server holen ----------

    def _holen(self, a: Ablage, k: str, summe: str) -> None:
        d = {"art": a.art, "k": k}
        soll = {e: x for e, x in self.red.rufen("ab-info", d, 120)[0]["dateien"].items() if e in ENDUNGEN[a.art]}
        if "json" not in soll or a.summe(soll) != summe:
            raise Spaeter                     # dort inzwischen geändert
        if shutil.disk_usage(a.ordner).free < sum(x[0] for x in soll.values()) + FREI:
            raise Voll
        tmp = a.lager / f"neu-{secrets.token_hex(8)}"
        tmp.mkdir()
        try:
            for e, x in soll.items():
                h, ab = hashlib.sha256(), 0
                with (tmp / e).open("wb") as f:
                    while ab < x[0]:
                        roh = self.red.rufen("ab-datei", {**d, "endung": e, "ab": ab}, 60)[1]
                        if not roh:
                            break
                        f.write(roh)
                        h.update(roh)
                        ab += len(roh)
                    f.flush()
                    os.fsync(f.fileno())
                (tmp / e).chmod(0o664)
                if [ab, h.hexdigest()] != list(x):
                    raise Spaeter
            a.ablegen(k, tmp, soll)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def anwenden(self) -> None:
        import redundanz
        wartet, self.voll = 0, False
        haupt = self.red.rolle == "haupt"

        def versuch(a: Ablage, k: str, f, *w) -> bool:
            nonlocal wartet
            if self.pause.get((a.art, k), -1e9) <= time.monotonic():
                try:
                    f(*w)
                    self.pause.pop((a.art, k), None)
                    return True
                except Spaeter:
                    pass
                except Voll:
                    self.voll = True
                except redundanz.NichtErreichbar:
                    raise
                except (redundanz.RedundanzFehler, OSError, KeyError, ValueError) as e:
                    self.pause[(a.art, k)] = time.monotonic() + PAUSE
                    self._melden(f"{k}: {e if isinstance(e, redundanz.RedundanzFehler) else type(e).__name__}")
            wartet += 1
            return False

        for x, a in self.ablagen.items():
            sein = self.er[x]
            for k, v in sein["w"].items():
                if k in a.w:
                    a.w[k][0] = max(v, a.w[k][0])
                elif k in a.n and v >= a.n[k][1] and versuch(a, k, a.loeschen, k):
                    del a.n[k]
                    a.w[k] = [v, time.time()]
            for k in [k for k, w in a.w.items() if time.time() - w[1] > VERGESSEN and k not in sein["n"]]:
                del a.w[k]
            for k, (summe, v) in sorted(sein["n"].items(), reverse=True):       # die neuesten zuerst
                mein, weg = a.n.get(k), a.w.get(k)
                if mein and mein[0] == summe:
                    mein[1] = max(mein[1], v)
                elif (v > mein[1] or v == mein[1] and not haupt) if mein else (not weg or v > weg[0]):
                    if versuch(a, k, self._holen, a, k, summe):
                        a.n[k] = [summe, v, a.merkmal(k)]
                        a.w.pop(k, None)
        self.offen = wartet

    def _faxe_abschliessen(self) -> None:
        """Das Ergebnis eines gesendeten Faxes übernimmt telrise sonst erst, wenn jemand die Liste ansieht"""
        o = self.ablagen["o"].ordner
        for p in o.glob("*.result") if "FAX" in self.app.config else []:
            try:
                self.app.config["FAX"]["auftrag"](p.stem)
            except Exception as e:  # noqa: BLE001 - ein Rest ohne Auftrag hält den Abgleich nicht auf
                self._melden(f"{p.stem}: {type(e).__name__}")

    # ---------- Takt ----------

    def takt(self) -> None:
        import redundanz
        if not self.red.gekoppelt or not self.red.z.get("schluessel"):
            self.liste, self.er, self.er_stand, self.zustand = ("", b""), {}, "", "start"
            return
        self._faxe_abschliessen()
        for a in self.ablagen.values():
            a.lesen()
        self.veroeffentlichen()
        if time.monotonic() < self._alt_bis:
            return
        try:
            x, roh = self.red.rufen("ab-liste", {"stand": self.er_stand}, 30)
            if not x.get("stand"):
                self.zustand = "start"
                return
            if x["stand"] != self.er_stand:
                self.er, self.er_stand = _pruefen(json.loads(roh)), x["stand"]
            try:
                self.anwenden()
            finally:
                self.veroeffentlichen()
            self.zustand, self.zeit = "offen" if self.offen else "gleich", time.time()
            if not self.offen:
                self._melden("")
        except redundanz.NichtErreichbar:
            self.zustand = "weg"
        except redundanz.RedundanzFehler as e:
            self.zustand = "alt" if str(e) == "Unbekannt." else "fehler"
            self._alt_bis = time.monotonic() + PAUSE
            if self.zustand == "fehler":
                self._melden(str(e))

    def _melden(self, text: str) -> None:
        if text != self._meldung:
            self._meldung = text
            if text:
                print(f"Abgleich der Ablage: {text}", flush=True)

    def anzeige(self) -> dict:
        return {"zustand": self.zustand, "offen": self.offen, "voll": self.voll, "zeit": self.zeit}

    def schleife(self) -> None:
        geladen = False
        while True:
            try:
                if not geladen:
                    self.laden()
                    geladen = True
                self.takt()
            except Exception as e:  # noqa: BLE001 – auch „database is locked“: der Faden läuft weiter
                self.zustand = "fehler"
                self._melden(f"{type(e).__name__}: {e}")
            time.sleep(TAKT)


def _pruefen(d: dict) -> dict:
    """Liste des anderen Servers: nur, was in Dateinamen und Zähler passt"""
    zahl = lambda v: isinstance(v, int) and 0 <= v < 1 << 40  # noqa: E731
    return {x: {"n": {k: v for k, v in d[x]["n"].items() if RE_ID.fullmatch(k) and re.fullmatch(r"[0-9a-f]{64}", v[0]) and zahl(v[1])},
                "w": {k: v for k, v in d[x]["w"].items() if RE_ID.fullmatch(k) and zahl(v)}} for x in ENDUNGEN}


def starten(app, red) -> Abgleich:
    fax = app.config["FAX"]
    a = Abgleich(app, red, Path(os.environ.get("VM_REC_DIR", "/data/recordings")), Path(fax["faxdir"]), Path(fax["outdir"]))
    threading.Thread(target=a.schleife, name="ablage-abgleich", daemon=True).start()
    return a
