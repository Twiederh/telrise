#!/usr/bin/env python3
"""Spracherkennung für die Ansagemenüs: AEAP-Server (Asterisk res_speech_aeap, Protokoll speech_to_text) mit Vosk.

Asterisk verbindet sich je SpeechCreate() per WebSocket (Unterprotokoll speech_to_text) und schickt JSON als Text,
den Ton als Binärrahmen (slin, Rate laut aeap.conf: codecs=slin16 → 16 kHz). Ablauf (geprüft gegen den Quelltext
von Asterisk 20.6, res/res_speech_aeap.c):
  setup  {"request":"setup","id":…,"version":"0.1.0","codecs":[{"name":"slin"}],"params":{…}}
         Antwort mit demselben Codec-Namen, sonst lehnt Asterisk ab. Der Name sagt nichts über die Rate (slin16
         heißt auch "slin"), deshalb gilt 16000 oder params.rate (aeap.conf: @rate=…).
  set    {"request":"set","params":{"ziele":"wort:ext|…"}} aus Set(SPEECH_ENGINE(ziele)=…), ebenso "dtmf" nach
         Tasten in SpeechBackground. Antwort binnen 1 s, sonst meldet Asterisk einen Fehler.
  get    {"request":"get","params":["results"]} → {"response":"get","params":{"results":[…]}}
Ergebnis: Der Dienst schickt selbst {"request":"set","params":{"results":[{"text","score","grammar","best"}]}};
Asterisk setzt den Zustand auf DONE, SpeechBackground bricht die Ansage ab.
Text = Extension aus ziele, Bewertung 0–1000, Grammatik "sprache". Gesprochen, aber kein Wort der Liste: Text leer
(Wählplan: ungültig), aber nur, wenn der Erkenner ohne Grammatik ein Wort gehört hat und die Äußerung mindestens
GESPROCHEN_MIN s dauerte; Husten, Lachen, kurze Laute verwirft der Dienst und hört weiter. Nichts gehört: kein
Ergebnis. Nach einer Taste ("set dtmf") schickt der Dienst bis zum nächsten "set ziele" (vor jedem
SpeechBackground) kein Ergebnis mehr.

Bewertung: Mit Grammatik nennt Vosk jedes erkannte Wort mit conf 1,0. Deshalb zählt der Abstand der besten zur
zweitbesten Alternative (SetMaxAlternatives), und ein zweiter Erkenner ohne Grammatik hört denselben Ton mit:
Hört er das Wort nicht, ist der Treffer höchstens UNSICHER_HOECHSTENS wert.

Derselbe Port beantwortet einfaches HTTP: GET / → {"ok": true}, GET /woerter?w=a,b → {"unbekannt": [...]}
(Wörter, die das Modell nicht kennt; Vosk überginge sie in der Grammatik still).
Aufnahmen werden nicht gespeichert, protokolliert wird je Ergebnis nur Menü, Wort, Bewertung.
"""
import array
import asyncio
import json
import logging
import os
import urllib.parse
import uuid

PORT = int(os.environ.get("SPRACHE_PORT", "9091"))
MODELL = os.environ.get("SPRACHE_MODELL", "/opt/vosk/de")
GRAMMATIK = "sprache"
MODELL_RATE = 16000              # das kleine deutsche Modell; Vosk rechnet selbst nicht um
ALTERNATIVEN = 3
ABSTAND_SICHER = 10.0            # Abstand der Alternativen (Vosk "confidence"), ab dem die Bewertung 1000 ist
UNSICHER_HOECHSTENS = 500        # Erkenner ohne Grammatik hört etwas anderes
STILLE = 0.7                     # s ohne Ton bei angefangenem Wort: Wort zu Ende
GESPROCHEN_MIN = 0.4             # s, die ein unbekanntes Wort mindestens dauert, damit es als „ungültig“ zählt
log = logging.getLogger("sprache")
_modell = None
kennt = None                     # Wort → bool; None: das Modell fragen (Tests setzen eine Liste)


def ziele_lesen(text: str) -> dict:
    """"wort:ext|wort:ext" → {wort: ext}; Wörter klein, leere und kaputte Teile fallen heraus, das erste gewinnt"""
    ziele = {}
    for teil in (text or "").split("|"):
        wort, sep, ext = teil.partition(":")
        wort, ext = " ".join(wort.split()).lower(), ext.strip()
        if sep and wort and ext and ":" not in ext and wort not in ziele:
            ziele[wort] = ext
    return ziele


def _worte(text: str) -> list:
    return [w for w in (text or "").lower().split() if w != "[unk]"]


def bewertung(ergebnis: dict, frei: str | None = None) -> int:
    """0–1000. Mit Alternativen: Abstand der besten zur zweitbesten (eine einzige Alternative: 1000), sonst Mittel
    der Wort-conf. frei = Text des Erkenners ohne Grammatik: enthält er die erkannten Wörter nicht, höchstens
    UNSICHER_HOECHSTENS."""
    alt = ergebnis.get("alternatives")
    if isinstance(alt, list) and alt:
        if len(alt) == 1:
            punkte = 1000
        else:
            abstand = float(alt[0].get("confidence", 0)) - float(alt[1].get("confidence", 0))
            punkte = max(0, min(1000, int(round(abstand / ABSTAND_SICHER * 1000))))
    else:
        worte = ergebnis.get("result") or []
        if not worte:
            return 0
        punkte = int(round(sum(float(w.get("conf", 0)) for w in worte) / len(worte) * 1000))
    if frei is not None:
        gesucht, gehoert = " ".join(_worte(text_von(ergebnis))), f" {' '.join(_worte(frei))} "
        if not gesucht or f" {gesucht} " not in gehoert:
            punkte = min(punkte, UNSICHER_HOECHSTENS)
    return punkte


def text_von(ergebnis: dict) -> str:
    alt = ergebnis.get("alternatives")
    if isinstance(alt, list):
        return str((alt[0] or {}).get("text", "")) if alt else ""
    return str(ergebnis.get("text", ""))


def treffer(ziele: dict, text: str, punkte: int):
    """(Extension, Bewertung) oder None; [unk] zählt nicht"""
    wort = " ".join(_worte(text))
    return (ziele[wort], punkte) if wort in ziele else None


def gesprochen(frei_erg: dict | None) -> float:
    """s vom Anfang des ersten bis zum Ende des letzten Worts, das der Erkenner ohne Grammatik gehört hat
    (0: kein Wort, kein Erkenner)"""
    worte = [w for w in ((frei_erg or {}).get("result") or [])
             if isinstance(w, dict) and str(w.get("word", "")).strip() not in ("", "[unk]")]
    if not worte:
        return 0.0
    try:
        return max(float(w["end"]) for w in worte) - min(float(w["start"]) for w in worte)
    except (KeyError, TypeError, ValueError):
        return 0.0


def frei_zusammen(teile: list[dict]) -> dict:
    """Ergebnisse des freien Erkenners (abgeschlossene Teile und der Rest) zu einem: Text und Wörter hintereinander"""
    return {"text": " ".join(t["text"] for t in teile if t.get("text")),
            "result": [w for t in teile for w in (t.get("result") or [])]}


def hochrechnen(daten: bytes, faktor: int, vorher: int = 0) -> tuple[bytes, int]:
    """slin um einen ganzzahligen Faktor hochrechnen (linear), vorher = letzter Wert des vorigen Stücks"""
    ein, aus = array.array("h", daten[:len(daten) // 2 * 2]), array.array("h")
    for s in ein:
        aus.extend(vorher + (s - vorher) * j // faktor for j in range(1, faktor + 1))
        vorher = s
    return aus.tobytes(), vorher


def grammatik(ziele: dict) -> str:
    return json.dumps(list(ziele) + ["[unk]"], ensure_ascii=False)


def im_wortschatz(wort: str) -> bool:
    if kennt is not None:
        return kennt(wort)
    return modell().vosk_model_find_word(wort) >= 0


def unbekannt(eintraege) -> list:
    """Einträge (auch aus mehreren Wörtern), von denen ein Wort nicht im Wortschatz des Modells steht"""
    return [e for e in eintraege if any(not im_wortschatz(w) for w in e.lower().split())]


def http_antwort(pfad: str):
    """(Status, JSON) für einfache HTTP-Anfragen"""
    teile = urllib.parse.urlsplit(pfad)
    if teile.path == "/":
        return 200, {"ok": True}
    if teile.path == "/woerter":
        w = urllib.parse.parse_qs(teile.query).get("w", [""])[0]
        eintraege = [" ".join(e.split()).lower() for e in w.split(",") if e.strip()]
        return 200, {"unbekannt": unbekannt(eintraege)}
    return 404, {"fehler": "unbekannter Pfad"}


class Sitzung:
    """Eine Verbindung von Asterisk (ein SpeechCreate). senden(str) schickt JSON als Textrahmen."""

    def __init__(self, senden):
        self.senden = senden
        self.rate = 16000
        self.ziele: dict = {}
        self.werte: dict = {}
        self.menue = ""
        self.letzte: list = []
        self.rec = None
        self.frei = None
        self.frei_teile: list = []    # was der freie Erkenner schon abgeschlossen hat (AcceptWaveform war True)
        self.offen = False            # ein Wort hat angefangen, Vosk hat es noch nicht abgeschlossen
        self.tasten = False           # Asterisk meldete eine Taste: bis zum nächsten "set ziele" kein Ergebnis
        self._vorher = 0

    def _schicke(self, **m) -> None:
        self.senden(json.dumps(m, ensure_ascii=False))

    def erkenner(self):
        import vosk
        rec = vosk.KaldiRecognizer(modell(), MODELL_RATE, grammatik(self.ziele))
        rec.SetMaxAlternatives(ALTERNATIVEN)
        rec.SetWords(True)
        return rec

    def frei_erkenner(self):
        import vosk
        rec = vosk.KaldiRecognizer(modell(), MODELL_RATE)
        rec.SetWords(True)            # Zeiten der Wörter: Dauer einer Äußerung ohne Treffer
        return rec

    def text(self, roh: str) -> None:
        try:
            m = json.loads(roh)
        except ValueError:
            return
        if not isinstance(m, dict) or "request" not in m:
            return                                   # Antworten von Asterisk auf unser "set results"
        art, mid = m.get("request"), m.get("id")

        def fehler(text):
            self._schicke(response=art, id=mid, error_msg=text)
        if art == "setup":
            codecs, params = m.get("codecs"), m.get("params") or {}
            if not isinstance(codecs, list) or not codecs or not isinstance(codecs[0], dict) \
                    or not isinstance(params, dict):
                return fehler("setup: codecs/params falsch")
            codec = codecs[0].get("name", "")
            if codec != "slin":
                return fehler(f"Codec {codec} nicht unterstützt")
            try:
                rate = int(params.get("rate", self.rate))
            except (TypeError, ValueError):
                rate = 0
            if rate <= 0 or MODELL_RATE % rate:
                return fehler(f"Rate {rate} nicht unterstützt")
            self.rate = rate
            return self._schicke(response="setup", id=mid, codecs=[{"name": codec}])
        if art == "set":
            params = m.get("params")
            if not isinstance(params, dict):
                return fehler("set: params muss ein Objekt sein")
            for name, wert in params.items():
                wert = "" if wert is None else str(wert)
                self.werte[name] = wert
                if name == "ziele":
                    self.ziele = ziele_lesen(wert)
                    for w in unbekannt(self.ziele):
                        log.info("Sprache: Wort nicht im Wortschatz: %s", w)
                    self.letzte, self.offen, self.tasten = [], False, False
                    self.rec = self.erkenner() if self.ziele else None
                    self.frei = self.frei_erkenner() if self.ziele else None
                elif name == "dtmf":
                    self.tasten = True
                elif name == "menue":
                    self.menue = wert
            return self._schicke(response="set", id=mid)
        if art == "get":
            namen = m.get("params")
            if not isinstance(namen, list) or not namen or not isinstance(namen[0], str):
                return fehler("get: params muss eine Liste sein")
            name = namen[0]
            wert = self.letzte if name == "results" else self.werte.get(name, "")
            return self._schicke(response="get", id=mid, params={name: wert})
        fehler("Unbekannte Anfrage")

    def ton(self, daten: bytes) -> None:
        if self.rec is None:
            return
        if self.rate != MODELL_RATE:
            daten, self._vorher = hochrechnen(daten, MODELL_RATE // self.rate, self._vorher)
        if self.frei is not None and self.frei.AcceptWaveform(daten):
            # Der freie Erkenner hat den Satz schon abgeschlossen; FinalResult() lieferte später nichts mehr
            self.frei_teile.append(json.loads(self.frei.Result()))
        if self.rec.AcceptWaveform(daten):
            self.offen = False
            self.ergebnis(json.loads(self.rec.Result()))
        else:
            teil = json.loads(self.rec.PartialResult()).get("partial", "")
            self.offen = bool(teil.strip())

    def stille(self) -> None:
        """Seit STILLE kein Ton, aber ein angefangenes Wort: abschließen und auswerten"""
        if self.rec is None or not self.offen:
            return
        self.offen = False
        log.info("Sprache: Wortende nach %.1f s ohne Ton", STILLE)
        self.ergebnis(json.loads(self.rec.FinalResult()))

    def _zuruecksetzen(self) -> None:
        self.frei_teile = []
        for r in (self.rec, self.frei):
            if r is not None:
                r.Reset()

    def ergebnis(self, erg: dict) -> None:
        text = text_von(erg)
        frei_erg = frei_zusammen([*self.frei_teile, json.loads(self.frei.FinalResult())]) if self.frei is not None else None
        frei = frei_erg.get("text", "") if frei_erg is not None else None
        self.letzte = []
        self._zuruecksetzen()
        if not text.strip() or self.tasten:
            return
        punkte = bewertung(erg, frei)
        t = treffer(self.ziele, text, punkte)
        menue = f"Menü {self.menue}: " if self.menue else ""
        # Gesprochen, aber kein Wort der Liste ([unk]): Ergebnis ohne Text. Der Wählplan hat dafür keine Zeile und
        # behandelt es wie eine falsche Taste ("ungültig", Wiederholung). Nur bei einem echten Wort: Geräusche
        # (Husten, Lachen, Echo der Leitung) brächen sonst die Ansage ab und zählten als falsche Eingabe.
        if t is None and gesprochen(frei_erg) < GESPROCHEN_MIN:
            log.info("Sprache: %sWort %s verworfen (kein Wort gehört)", menue, text)
            return
        log.info("Sprache: %sWort %s Bewertung %d -> %s", menue, text, punkte, t[0] if t else "-")
        self.letzte = [{"text": t[0] if t else "", "score": t[1] if t else 0, "grammar": GRAMMATIK, "best": 0}]
        self._schicke(request="set", id=str(uuid.uuid4()), params={"results": self.letzte})


def modell():
    global _modell
    if _modell is None:
        import vosk
        vosk.SetLogLevel(-1)
        _modell = vosk.Model(MODELL)
    return _modell


async def verbindung(ws) -> None:
    from websockets.exceptions import ConnectionClosed
    raus: list = []
    s = Sitzung(raus.append)
    try:
        while True:
            try:
                nachricht = await asyncio.wait_for(ws.recv(), STILLE)
            except TimeoutError:
                if not s.offen:
                    continue
                await asyncio.to_thread(s.stille)
            else:
                await asyncio.to_thread(s.ton if isinstance(nachricht, bytes) else s.text, nachricht)
            while raus:
                await ws.send(raus.pop(0))
    except ConnectionClosed:
        pass
    except Exception as e:
        log.warning("Sprache: Verbindung abgebrochen: %s: %s", type(e).__name__, e)


def http(connection, request):
    """Kein WebSocket (z. B. Prüfung aus telrise): einfache JSON-Antwort"""
    if request.headers.get("Upgrade", "").lower() == "websocket":
        return None
    from websockets.datastructures import Headers
    from websockets.http11 import Response
    status, daten = http_antwort(request.path)
    body = json.dumps(daten, ensure_ascii=False).encode()
    return Response(status, "OK" if status == 200 else "Not Found",
                    Headers([("Content-Type", "application/json"), ("Content-Length", str(len(body)))]), body)


async def main() -> None:
    from websockets.asyncio.server import serve
    modell()
    async with serve(verbindung, "0.0.0.0", PORT, subprotocols=["speech_to_text"], ping_interval=30,
                     max_size=2 ** 20, process_request=http):
        log.info("Spracherkennung bereit auf Port %d (Modell %s)", PORT, MODELL)
        await asyncio.Future()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    asyncio.run(main())
