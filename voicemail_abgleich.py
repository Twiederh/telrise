"""
voicemail_abgleich.py - Voicemails, Begrüßungen und PINs auf beiden Servern gleich halten (redundanz.py, nur ohne CME)

Jeder Server holt beim anderen und ändert nur seinen eigenen Spool. Beide arbeiten gleich, egal welcher aktiv ist.

  * Eine Nachricht heißt überall <msg_id>.<Prüfwert>, nie nach ihrer Datei: Asterisk nummeriert beim Löschen um. Der Prüfwert
    (Anrufer, Zeit, Kanal, Dauer) trennt Nachrichten beider Server, die zufällig dieselbe msg_id bekamen.
  * Merkliste <spool>/.abgleich.json, je Postfach: "n" Nachricht -> [Ordner, Zähler], "w" gelöschte -> [Zähler, Zeit],
    "d" Begrüßungen und secret.conf (am Telefon geänderte PIN) -> [Prüfsumme, Zähler], Prüfsumme leer = gibt es nicht.
    Jede Änderung hier erhöht den Zähler, der höhere gilt. Gleichstand: gelöscht vor gehört vor neu, bei "d" der Hauptserver.
  * Sie liegt im Spool, damit sie mit ihm verloren geht oder zurückgespielt wird. Ein leerer Spool holt dann alles neu, statt
    beim anderen Server alles zu löschen. Reihenfolge deshalb immer: erst die Dateien (fsync), dann die Merkliste.
  * Gelöscht gilt etwas erst, wenn es BESTAETIGT s lang fehlt: Beim Umnummerieren ist es kurz nicht zu sehen.
  * Hört jemand das Postfach ab (VoiceMailMain merkt sich Plätze), wird dort nichts gelöscht, verschoben oder ersetzt.
"""

from __future__ import annotations

import base64
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import nachrichten

TAKT = 5
BESTAETIGT = 4           # s
RUHIG = 4                # s unverändert, bevor eine Begrüßung oder PIN als fertig geschrieben gilt
VOLL = 100               # maxmsg in voicemail.conf: Asterisk hat für einen geöffneten Ordner nur so viele Plätze
PAUSE = 60               # s bis zum nächsten Versuch nach einem Fehler oder bei einem Partner ohne diesen Abgleich
VERGESSEN = 30 * 86400   # s, danach verschwinden Gelöschte aus der Merkliste, wenn sie auch der andere nicht mehr hat
SPERRE_ALT = 600         # s: Asterisk hält .lock nur Augenblicke; bleibt es nach einem Absturz liegen, nimmt der Ordner nichts mehr an
STUECK = 4 << 20

# Alle Ordner von app_voicemail; bei gleichem Zähler gilt der frühere
ORDNER = tuple("Old Work Family Friends Cust1 Cust2 Cust3 Cust4 Cust5 Deleted Urgent INBOX".split())
PIN = "secret.conf"
DOKUMENTE = (PIN, *(f"{n}.{e}" for n in ("temp", "unavail", "busy", "greet") for e in ("wav", "h264")))
ENDUNGEN = ("txt", "wav", "h264")
RE_BOX = re.compile(r"[0-9]{1,32}")
RE_ID = re.compile(r"[0-9]{1,20}-[0-9a-f]{8}\.[0-9a-f]{8}")
RE_DATEI = re.compile(r"(msg[0-9]{4})\.([A-Za-z0-9]+)")
MARKE = b"telrise"       # in .lock: Es gehört telrise und darf nach dessen Neustart weg


class Spaeter(Exception):
    """Gerade nicht möglich, beim nächsten Takt wieder"""


class Voll(Exception):
    pass


def kennung(txt: Path) -> str:
    """Name der Nachricht auf beiden Servern, leer = Datei fehlt oder ist unlesbar"""
    i = nachrichten.read_msg(txt)
    if not i.get("msg_id"):
        return ""
    k = i["msg_id"] + "." + hashlib.sha256("\0".join(i.get(f, "") for f in ("callerid", "origtime", "callerchan", "duration")).encode()).hexdigest()[:8]
    return k if RE_ID.fullmatch(k) else ""


def sichern(p: Path) -> None:
    """Auf die Platte (auch Ordner): Nach einem Stromausfall darf nichts fehlen, was schon in der Merkliste steht"""
    fd = os.open(p, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def summe(p: Path) -> list:
    with p.open("rb") as f:
        return [os.fstat(f.fileno()).st_size, hashlib.file_digest(f, "sha256").hexdigest()]


# ---------- Ordner ändern (nur in gesperrt()) ----------

def _sperren(ordner: Path) -> bool:
    """Ein Versuch, wie ast_lock_path in Asterisk: eigene Datei anlegen, mit link() zu .lock machen"""
    ordner.mkdir(parents=True, exist_ok=True)
    tmp, ziel = ordner / f".lock-{secrets.token_hex(4)}", ordner / ".lock"
    tmp.write_bytes(MARKE)
    try:
        os.link(tmp, ziel)
        return True
    except FileExistsError:
        try:
            if time.time() - ziel.stat().st_mtime > SPERRE_ALT:
                print(f"Voicemail-Abgleich: alte Sperre in {ordner.parent.name}/{ordner.name} entfernt", flush=True)
                ziel.unlink(missing_ok=True)
        except FileNotFoundError:
            pass
        return False
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def gesperrt(*ordner: Path):
    """Nie auf eine Sperre warten, während man eine andere hält: Asterisk hält beim Auflegen selbst schon zwei"""
    with nachrichten.SPERRE:
        ende = time.monotonic() + 3
        while True:
            halte = []
            for o in ordner:
                if not _sperren(o):
                    break
                halte.append(o)
            if len(halte) == len(ordner):
                break
            for o in halte:
                (o / ".lock").unlink(missing_ok=True)
            if time.monotonic() > ende:
                raise Spaeter
            time.sleep(0.05)
        try:
            yield
        finally:
            for o in halte:
                (o / ".lock").unlink(missing_ok=True)


def _staemme(ordner: Path) -> list[str]:
    return sorted(m.group(1) for f in os.listdir(ordner) if (m := RE_DATEI.fullmatch(f)) and m.group(2) == "txt")


def _dateien(ordner: Path, stamm: str) -> list[Path]:
    """Dateien einer Nachricht, .txt zuletzt: Erst mit ihr gilt eine Nachricht"""
    return sorted((ordner / f for f in os.listdir(ordner) if (m := RE_DATEI.fullmatch(f)) and m.group(1) == stamm),
                  key=lambda p: (p.suffix == ".txt", p.name))


def _raeumen(ordner: Path, stamm: str) -> None:
    for f in reversed(_dateien(ordner, stamm)):
        f.unlink(missing_ok=True)


def _aufruecken(ordner: Path) -> None:
    for i, stamm in enumerate(_staemme(ordner)):
        neu = f"msg{i:04d}"
        if stamm != neu:
            _raeumen(ordner, neu)               # Reste ohne .txt
            for f in _dateien(ordner, stamm):
                f.rename(ordner / (neu + f.suffix))


def _platz(ordner: Path, abgehoert: bool) -> str:
    st = _staemme(ordner)
    if len(st) >= VOLL:
        raise Voll
    if st and st[-1] != f"msg{len(st) - 1:04d}":
        if abgehoert:
            raise Spaeter
        _aufruecken(ordner)
    neu = f"msg{len(st):04d}"
    _raeumen(ordner, neu)
    return neu


class Abgleich:
    def __init__(self, an, red):
        self.an, self.red = an, red
        self.spool = Path(an.spool)
        self.wurzel = self.spool / "default"
        self.datei, self.ablage = self.spool / ".abgleich.json", self.spool / ".abgleich"
        self.z = {"kopplung": "", "fertig": False, "boxen": {}}
        self._geschrieben = ""
        self._gelesen: dict[Path, tuple] = {}        # Ordner -> (mtime, {Kennung: [Stämme]}, unklar)
        self._summen: dict[Path, tuple] = {}
        self.fehlt: dict[tuple, float] = {}          # (Postfach, Kennung oder Dokument) -> seit wann nicht zu sehen
        self.pause: dict[tuple, float] = {}
        self.liste: tuple[str, bytes] = ("", b"")    # was der andere bekommt: (Stand, JSON); erst, wenn die Merkliste gesichert ist
        self.er: dict = {}
        self.er_stand = ""
        self._erledigt: tuple = ()
        self._alt_bis = -1e9
        self._meldung = ""
        self.zustand, self.offen, self.voll, self.zeit = "start", 0, False, 0.0
        red.voicemail = self
        red.aktionen.update({"vm-liste": self.a_liste, "vm-info": self.a_info, "vm-datei": self.a_datei})
        neustart = red.neustart

        def neu_starten():                           # nicht mitten in einer Änderung, sonst bliebe .lock liegen
            nachrichten.SPERRE.acquire(timeout=10)
            neustart()
        red.neustart = neu_starten

    # ---------- Merkliste ----------

    def laden(self) -> None:
        shutil.rmtree(self.ablage, ignore_errors=True)
        for o in ORDNER:
            for p in [*self.wurzel.glob(f"*/{o}/.lock"), *self.wurzel.glob(f"*/{o}/.lock-*")]:
                try:
                    if p.read_bytes() == MARKE:
                        p.unlink()
                except OSError:
                    pass
        try:
            z = json.loads(self.datei.read_text(encoding="utf-8"))
            self.z = {"kopplung": str(z["kopplung"]), "fertig": bool(z["fertig"]), "boxen": z["boxen"]}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"Voicemail-Abgleich: Merkliste unlesbar ({type(e).__name__}), sie wird neu angelegt", flush=True)

    def schreiben(self) -> None:
        text = json.dumps(self.z, sort_keys=True)
        if text == self._geschrieben:
            return
        tmp = self.datei.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(self.datei)
        sichern(self.spool)
        self._geschrieben = text

    def veroeffentlichen(self) -> None:
        self.schreiben()
        roh = json.dumps({"kopplung": self.z["kopplung"], "neu": not self.z["fertig"], "boxen": {
            b: {"n": e["n"], "w": {k: x[0] for k, x in e["w"].items()}, "d": e["d"]} for b, e in self.z["boxen"].items()}},
            sort_keys=True).encode()
        self.liste = (hashlib.sha256(roh).hexdigest(), roh)

    # ---------- eigenen Spool lesen ----------

    def _ordner(self, p: Path) -> tuple[dict, bool]:
        """({Kennung: [Stämme]}, unklar = eine .txt ohne lesbare Kennung ist dabei)"""
        try:
            zeit = p.stat().st_mtime_ns
            alt = self._gelesen.get(p)
            if alt and alt[0] == zeit:
                return alt[1], alt[2]
            funde, unklar = {}, False
            for stamm in _staemme(p):
                txt = p / f"{stamm}.txt"
                if k := kennung(txt):
                    funde.setdefault(k, []).append(stamm)
                elif txt.exists():
                    unklar = True
        except FileNotFoundError:
            self._gelesen.pop(p, None)
            return {}, False
        if time.time_ns() - zeit > 2_000_000_000:    # eben erst geändert: Die Zeit könnte beim nächsten Mal dieselbe sein
            self._gelesen[p] = (zeit, funde, unklar)
        else:
            self._gelesen.pop(p, None)
        return funde, unklar

    def _summe(self, p: Path, st) -> str:
        merkmal = (st.st_mtime_ns, st.st_size, st.st_ino)
        if self._summen.get(p, (None,))[0] != merkmal:
            self._summen[p] = (merkmal, summe(p)[1])
        return self._summen[p][1]

    def _lange_weg(self, box: str, was: str) -> bool:
        jetzt = time.monotonic()
        return jetzt - self.fehlt.setdefault((box, was), jetzt) >= BESTAETIGT

    def lesen(self, eingerichtet: set[str]) -> None:
        """Änderungen im eigenen Spool in die Merkliste"""
        da = {p.name for p in self.wurzel.iterdir() if RE_BOX.fullmatch(p.name) and p.is_dir()}
        for box in sorted(da | set(self.z["boxen"])):
            alt = self.z["boxen"].get(box)
            if box not in da and box in eingerichtet and alt and (alt["n"] or any(x[0] for x in alt["d"].values())):
                # Asterisk und telrise entfernen den Ordner eines bestehenden Postfachs nie: verloren, nicht gelöscht
                del self.z["boxen"][box]
                continue
            try:
                self._postfach(box, self.z["boxen"].setdefault(box, {"n": {}, "w": {}, "d": {}}), box in eingerichtet)
            except OSError as e:
                self._melden(f"Postfach {box}: {type(e).__name__}")

    def _postfach(self, box: str, e: dict, eingerichtet: bool) -> None:
        orte, unklar = {}, False
        for o in ORDNER:
            funde, u = self._ordner(self.wurzel / box / o)
            unklar |= u
            for k in funde:
                orte.setdefault(k, []).append(o)
        for k, wo in orte.items():
            self.fehlt.pop((box, k), None)
            alt = e["n"].get(k)
            if alt and alt[0] in wo:          # beim Verschieben steht sie bis zum Auflegen in beiden Ordnern
                continue
            o = wo[0]
            if not alt:
                for stamm in self._ordner(self.wurzel / box / o)[0].get(k, []):
                    for f in _dateien(self.wurzel / box / o, stamm):
                        sichern(f)
            weg = e["w"].pop(k, None)         # wieder da, zum Beispiel nach dem Zurückändern der Nummer
            e["n"][k] = [o, (alt[1] if alt else weg[0] if weg else 0) + 1]
        for k in set(e["n"]) - set(orte):
            if not unklar and self._lange_weg(box, k):
                e["w"][k] = [e["n"].pop(k)[1] + 1, time.time()]
                self.fehlt.pop((box, k), None)
        for name in DOKUMENTE:
            p, alt = self.wurzel / box / name, e["d"].get(name)
            try:
                st = p.stat()
            except FileNotFoundError:
                if alt is None and name == PIN and eingerichtet:
                    e["d"][name] = ["", 0]
                elif alt and alt[0] and self._lange_weg(box, name):
                    e["d"][name] = ["", alt[1] + 1]
                    self.fehlt.pop((box, name), None)
                continue
            self.fehlt.pop((box, name), None)
            if not st.st_size or 0 <= time.time() - st.st_mtime < RUHIG:
                continue
            x = self._summe(p, st)
            if not alt or alt[0] != x:
                sichern(p)
                e["d"][name] = [x, (alt[1] if alt else 0) + 1]

    def _neue_kopplung(self, eingerichtet: set[str]) -> None:
        """Beim ersten Zusammentreffen zählt nicht, wie oft an einem Server etwas geändert wurde: Der Hauptserver gilt"""
        k = hashlib.sha256(b"telrise-voicemail\0" + base64.b64decode(self.red.z["schluessel"])).hexdigest()[:16]
        if self.z["kopplung"] == k:
            return
        for box in eingerichtet:
            self.z["boxen"].setdefault(box, {"n": {}, "w": {}, "d": {}})
        for box, e in self.z["boxen"].items():
            e["d"] = {n: [x[0], 1] for n, x in e["d"].items() if x[0]}
            if box in eingerichtet and PIN not in e["d"]:
                e["d"][PIN] = ["", int(self.red.rolle == "haupt")]
        self.z.update(kopplung=k, fertig=False)
        self.er, self.er_stand = {}, ""

    # ---------- Anfragen des anderen Servers ----------

    def a_liste(self, d: dict) -> dict:
        stand, roh = self.liste
        return {"stand": stand, **({} if d.get("stand") == stand else {"_roh": roh})}

    def _quelle(self, d: dict) -> tuple[Path, str, str]:
        """(Ordner, Stamm, Kennung) einer Nachricht oder (Ordner, "", Name) eines Dokuments"""
        import redundanz
        box, k, name = str(d.get("box")), str(d.get("k") or ""), str(d.get("name") or "")
        if RE_BOX.fullmatch(box):
            if name in DOKUMENTE:
                return self.wurzel / box, "", name
            if RE_ID.fullmatch(k):
                for o in ORDNER:
                    if stamm := self._ordner(self.wurzel / box / o)[0].get(k):
                        return self.wurzel / box / o, stamm[0], k
        raise redundanz.RedundanzFehler("Nicht gefunden.")

    def _versuche(self, d: dict, f):
        """Asterisk kann zwischen Suchen und Lesen umnummerieren: danach prüfen, sonst noch einmal"""
        import redundanz
        for _ in range(3):
            ordner, stamm, k = self._quelle(d)
            try:
                x = f(ordner, stamm)
                if not stamm or kennung(ordner / f"{stamm}.txt") == k:
                    return x
            except FileNotFoundError:
                if not stamm:
                    break
            self._gelesen.pop(ordner, None)
            time.sleep(0.05)
        raise redundanz.RedundanzFehler("Nicht gefunden.")

    def a_info(self, d: dict) -> dict:
        def f(ordner, stamm):
            if not stamm:
                return {d["name"]: summe(ordner / d["name"])}
            return {p.suffix[1:]: summe(p) for p in _dateien(ordner, stamm) if p.suffix[1:] in ENDUNGEN}
        return {"dateien": self._versuche(d, f)}

    def a_datei(self, d: dict) -> dict:
        import redundanz
        ab, endung = int(d.get("ab") or 0), str(d.get("endung") or "")
        if ab < 0 or not d.get("name") and endung not in ENDUNGEN:
            raise redundanz.RedundanzFehler("Unzulässige Datei.")

        def f(ordner, stamm):
            with (ordner / (f"{stamm}.{endung}" if stamm else d["name"])).open("rb") as g:
                g.seek(ab)
                return g.read(STUECK)
        return {"_roh": self._versuche(d, f)}

    # ---------- vom anderen Server holen ----------

    def _holen(self, d: dict) -> tuple[Path, dict]:
        """Nachricht oder Dokument in einen Ordner unter .abgleich, auf demselben Dateisystem wie der Spool"""
        a, _ = self.red.rufen("vm-info", d, 60)
        soll = {n: x for n, x in a["dateien"].items() if n in ENDUNGEN or n == d.get("name")}
        ordner = self.ablage / secrets.token_hex(8)
        ordner.mkdir(parents=True)
        try:
            for n, x in soll.items():
                h, ab = hashlib.sha256(), 0
                with (ordner / n).open("wb") as f:
                    while ab < x[0]:
                        _, roh = self.red.rufen("vm-datei", {**d, "endung": n, "ab": ab}, 60)
                        if not roh:
                            break
                        f.write(roh)
                        h.update(roh)
                        ab += len(roh)
                    f.flush()
                    os.fsync(f.fileno())
                (ordner / n).chmod(0o644 if n != PIN else 0o640)
                if [ab, h.hexdigest()] != list(x):
                    raise Spaeter             # hat sich beim Übertragen geändert
            return ordner, soll
        except BaseException:
            shutil.rmtree(ordner, ignore_errors=True)
            raise

    def _nachricht_holen(self, box: str, k: str, o: str) -> None:
        tmp, _ = self._holen({"box": box, "k": k})
        try:
            if kennung(tmp / "txt") != k:
                raise Spaeter
            ziel = self.wurzel / box / o
            hoert = self._abgehoert(box)
            with gesperrt(ziel):
                if k not in self._frisch(ziel):
                    stamm = _platz(ziel, hoert)
                    for f in sorted(tmp.iterdir(), key=lambda p: p.name == "txt"):
                        f.rename(ziel / f"{stamm}.{f.name}")
                    sichern(ziel)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _frisch(self, ordner: Path) -> dict:
        self._gelesen.pop(ordner, None)
        return self._ordner(ordner)[0]

    def _verschieben(self, box: str, k: str, von: str, nach: str) -> None:
        if self._abgehoert(box):
            raise Spaeter
        q, ziel = self.wurzel / box / von, self.wurzel / box / nach
        with gesperrt(ziel, q):
            alt = self._frisch(q).get(k)
            if not alt:
                raise Spaeter                 # hier eben geändert, erst wieder lesen
            if k not in self._frisch(ziel):
                stamm = _platz(ziel, False)
                for f in _dateien(q, alt[0]):   # erst verknüpfen, dann löschen: ein Absturz verdoppelt höchstens
                    try:
                        os.link(f, ziel / (stamm + f.suffix))
                    except OSError as e:
                        if e.errno not in (errno.EPERM, errno.ENOTSUP, errno.EXDEV):
                            raise
                        shutil.copyfile(f, ziel / (stamm + f.suffix))
                sichern(ziel)
            for s in alt:
                _raeumen(q, s)
            _aufruecken(q)

    def _loeschen(self, box: str, k: str) -> None:
        if self._abgehoert(box):
            raise Spaeter
        for o in ORDNER:
            p = self.wurzel / box / o
            if k in self._ordner(p)[0]:
                with gesperrt(p):
                    for s in self._frisch(p).get(k, []):
                        _raeumen(p, s)
                    _aufruecken(p)

    def _dokument(self, box: str, name: str, mein: list | None, sein: list) -> None:
        """Begrüßung oder PIN ersetzen oder entfernen"""
        if self._abgehoert(box):              # sie werden dort gerade vielleicht geändert
            raise Spaeter
        p = self.wurzel / box / name
        tmp = None
        try:
            if sein[0]:
                tmp, soll = self._holen({"box": box, "name": name})
                if soll.get(name, ["", ""])[1] != sein[0]:
                    raise Spaeter
            with nachrichten.SPERRE:
                if (summe(p)[1] if p.exists() else "") != (mein[0] if mein else ""):
                    raise Spaeter
                if tmp:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    (tmp / name).replace(p)
                else:
                    p.unlink(missing_ok=True)
                if p.parent.exists():
                    sichern(p.parent)
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)

    def _abgehoert(self, box: str) -> bool:
        """Ohne Antwort von Asterisk gilt es als abgehört"""
        try:
            return box in nachrichten.abgehoert(self.an.ami)
        except (OSError, AttributeError):
            return True

    def _gilt_seins(self, mein: list | None, sein: list) -> bool:
        if mein is None:
            return bool(sein[0])
        ich_neu, er_neu = not self.z["fertig"], self.er["neu"]
        if ich_neu != er_neu:                 # wer seine Merkliste verloren hat, richtet sich nach dem anderen
            return ich_neu
        return sein[1] > mein[1] or sein[1] == mein[1] and self.red.rolle == "zweit"

    def anwenden(self, eingerichtet: set[str], geaendert: set[str]) -> None:
        """Was am anderen Server neuer ist, hier nachziehen. geaendert: Postfächer, in denen sich Nachrichten geändert haben"""
        import redundanz
        pin, wartet = False, 0
        self.voll = False
        leer = {"n": {}, "w": {}, "d": {}}

        def versuch(box, was, f, *a) -> bool:
            nonlocal wartet
            if self.pause.get((box, was), -1e9) > time.monotonic():
                wartet += 1
                return False
            try:
                f(*a)
                self.pause.pop((box, was), None)
                return True
            except Spaeter:
                pass
            except Voll:
                self.voll = True
            except redundanz.NichtErreichbar:
                raise
            except (redundanz.RedundanzFehler, OSError, KeyError, ValueError) as e:
                self.pause[(box, was)] = time.monotonic() + PAUSE
                self._melden(f"Postfach {box}: {e if isinstance(e, redundanz.RedundanzFehler) else type(e).__name__}")
            wartet += 1
            return False

        for box in sorted(self.er["boxen"]):  # erst holen
            if box not in eingerichtet:
                continue
            sein, e = self.er["boxen"][box], self.z["boxen"].setdefault(box, {"n": {}, "w": {}, "d": {}})
            for k, (o, v) in sorted(sein["n"].items()):          # beginnt mit der Zeit: in der Reihenfolge der Anrufe
                mein, weg = e["n"].get(k), e["w"].get(k)
                if mein:
                    if v > mein[1] or v == mein[1] and ORDNER.index(o) < ORDNER.index(mein[0]):
                        if o == mein[0] or versuch(box, k, self._verschieben, box, k, mein[0], o):
                            if o != mein[0]:
                                geaendert.add(box)
                            e["n"][k] = [o, v]
                elif (not weg or v > weg[0]) and versuch(box, k, self._nachricht_holen, box, k, o):
                    e["n"][k] = [o, v]
                    e["w"].pop(k, None)
                    geaendert.add(box)
            for name, x in sein["d"].items():
                mein = e["d"].get(name)
                if mein and mein[0] == x[0]:
                    e["d"][name] = [x[0], max(x[1], mein[1])]
                elif self._gilt_seins(mein, x) and versuch(box, name, self._dokument, box, name, mein, x):
                    e["d"][name] = list(x)
                    pin |= name == PIN
        for box, e in self.z["boxen"].items():
            sein = self.er["boxen"].get(box, leer)
            for k, v in sein["w"].items():
                if k in e["w"]:
                    e["w"][k][0] = max(v, e["w"][k][0])
                elif k in e["n"] and v >= e["n"][k][1]:
                    # Nummer des Postfachs geändert: hier erst löschen, wenn sie unter der neuen angekommen ist
                    if any(k in x["n"] and k not in self.z["boxen"].get(b, leer)["n"] for b, x in self.er["boxen"].items() if b != box):
                        wartet += 1
                    elif versuch(box, k, self._loeschen, box, k):
                        del e["n"][k]
                        e["w"][k] = [v, time.time()]
                        geaendert.add(box)
            if box not in eingerichtet:       # Postfach gelöscht, eingerichtete sind oben erledigt
                for name, x in sein["d"].items():
                    if not x[0] and e["d"].get(name, [""])[0] and x[1] > e["d"][name][1] \
                            and versuch(box, name, self._dokument, box, name, e["d"][name], x):
                        e["d"][name] = list(x)
            for k in [k for k, x in e["w"].items() if time.time() - x[1] > VERGESSEN and k not in sein["n"]]:
                del e["w"][k]
        if pin:
            self._pin_laden()
        if not wartet:
            self.z["fertig"] = True
        self.offen = max(wartet, sum(self._verschieden(b) for b in eingerichtet))

    def _verschieden(self, box: str) -> int:
        a, b = self.z["boxen"].get(box, {}), self.er["boxen"].get(box, {})
        n, m, c, d = a.get("n", {}), b.get("n", {}), a.get("d", {}), b.get("d", {})
        return sum(n.get(k, [""])[0] != m.get(k, [""])[0] for k in {*n, *m}) + sum(c.get(k, [""])[0] != d.get(k, [""])[0] for k in {*c, *d})

    def _pin_laden(self) -> None:
        """Asterisk liest secret.conf nur, wenn sich mailboxes.conf geändert hat"""
        with self.an.lock:
            datei = self.an.dir / "mailboxes.conf"
            if datei.exists():
                os.utime(datei)
            self.an.offen.add(datei.name)
        self.an.schreiben()

    # ---------- Takt ----------

    def takt(self) -> None:
        import redundanz
        if not self.red.gekoppelt or not self.red.z.get("schluessel"):
            self.liste, self.er, self.er_stand, self.zustand = ("", b""), {}, "", "start"
            return
        eingerichtet = {r[0] for r in self.an.db.anlage().execute("SELECT nummer FROM postfach")}
        self.wurzel.mkdir(parents=True, exist_ok=True)
        self.lesen(eingerichtet)
        self._neue_kopplung(eingerichtet)
        self.veroeffentlichen()
        if time.monotonic() < self._alt_bis:
            return
        try:
            a, roh = self.red.rufen("vm-liste", {"stand": self.er_stand}, 15)
            if not a.get("stand"):
                self.zustand = "start"        # er hat seinen Spool noch nicht gelesen
                return
            if a["stand"] != self.er_stand:
                self.er, self.er_stand = _pruefen(json.loads(roh)), a["stand"]
            if self.er["kopplung"] != self.z["kopplung"]:
                self.er_stand, self.zustand = "", "start"
                return
            if self._erledigt == (self.liste[0], self.er_stand) and not self.offen:
                self.zustand, self.zeit = "gleich", time.time()
                return
            geaendert = set()
            try:
                self.anwenden(eingerichtet, geaendert)
            finally:                          # auch, wenn die Verbindung mittendrin abbricht
                self.veroeffentlichen()
                if geaendert:
                    self._anzeigen(geaendert)
            self._erledigt = (self.liste[0], self.er_stand)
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

    def _anzeigen(self, boxen: set[str]) -> None:
        for box in boxen:
            try:
                self.an.ami.run({"Action": "VoicemailRefresh", "Context": "default", "Mailbox": box})
            except (OSError, AttributeError):
                pass
        if self.an.lampe:
            self.an.lampe.alle()

    def _melden(self, text: str) -> None:
        if text != self._meldung:
            self._meldung = text
            if text:
                print(f"Voicemail-Abgleich: {text}", flush=True)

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
    out = {}
    for box, e in d["boxen"].items():
        if RE_BOX.fullmatch(box):
            out[box] = {"n": {k: x for k, x in e["n"].items() if RE_ID.fullmatch(k) and x[0] in ORDNER and zahl(x[1])},
                        "w": {k: v for k, v in e["w"].items() if RE_ID.fullmatch(k) and zahl(v)},
                        "d": {k: x for k, x in e["d"].items() if k in DOKUMENTE and re.fullmatch(r"([0-9a-f]{64})?", x[0]) and zahl(x[1])}}
    return {"kopplung": str(d["kopplung"]), "neu": bool(d["neu"]), "boxen": out}


def starten(an, red) -> Abgleich:
    a = Abgleich(an, red)
    threading.Thread(target=a.schleife, name="voicemail-abgleich", daemon=True).start()
    return a
