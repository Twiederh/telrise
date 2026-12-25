"""KI-Empfang, Dienst ki-agent (ki_agent.py): Anweisung, Werkzeuge, Serializer, Protokoll. Ohne Netz, ohne echtes Modell.
Start: tests/run.sh test_ki_agent"""
import asyncio, base64, io, json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import ki_agent

SCHLUESSEL = "sk-geheim-123"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


P = {"modus": "normal", "from": "+4930271111", "fromName": "", "person": "", "personen": "Thomas,Petra"}


def test_anweisung_modi():
    a = ki_agent.anweisung(P, "", "")
    check("Wen möchten Sie sprechen?" in a and "siezen" in a.lower() or "Sie" in a, "Standardtext mit Begrüßung")
    check("Hallo, willkommen bei den Musters." in a, "Standardbegrüßung")
    check("Thomas, Petra" in a, "Personen genannt")
    check("nur das Werkzeug nachricht" not in a, "normal ohne Nacht-Regel")
    n = ki_agent.anweisung({**P, "modus": "nacht"}, "", "")
    check("nur das Werkzeug nachricht" in n, "nacht: nur nachricht")
    check("Wir sind gerade nicht erreichbar. Für wen ist die Nachricht, Thomas oder Petra?" in n, "nacht: Satz mit Personen")
    v = ki_agent.anweisung({**P, "person": "Petra"}, "", "")
    check("Frag nicht, wen" in v and "Petra" in v, "Vorauswahl: nicht nach der Person fragen")
    e = ki_agent.anweisung(P, "Sprich wie ein Pirat.", "Ahoi!")
    check(e.startswith("Sprich wie ein Pirat.") and ki_agent.STANDARD[:40] not in e, "eigene Anweisung ersetzt den Standard")
    check("Ahoi!" in e and "Thomas, Petra" in e, "Begrüßung und Zusatz bleiben")
    en = ki_agent.anweisung({**P, "modus": "nacht"}, "Sprich wie ein Pirat.", "")
    check("nur das Werkzeug nachricht" in en, "Nacht-Zusatz bleibt bei eigener Anweisung")
    check(ki_agent.STANDARD in ki_agent.anweisung(P, "   ", ""), "nur Leerzeichen = Standard")
    f = ki_agent.anweisung({**P, "fromName": "Frau Müller"}, "", "")
    check("Frau Müller" in f, "Name aus dem Telefonbuch")


def test_anweisung_assistent():
    p = {**P, "art": "assistent", "person": "Petra", "personen": "Petra"}
    a = ki_agent.anweisung(p, "", "")
    check("Assistent von Petra" in a and "{person}" not in a and "Muster" not in a and "ruf gleich danach zu_hause auf" in a, a)
    u = ki_agent.anweisung({**p, "umgeleitet": "1"}, "", "Büro Petra.")
    check("Ruf zu_hause nicht für Petra auf" in u and "„Büro Petra.“" in u, u)
    w = ki_agent.anweisung({**p, "personen": "Petra,Thomas,Eva", "umgeleitet": "1"}, "", "")
    check("Zusätzlich erreichbar: Thomas, Eva." in w and "biete Thomas oder Eva, eine Nachricht" in w and "Zusätzlich" not in a, w)
    n = ki_agent.anweisung({**p, "modus": "nacht", "umgeleitet": "1"}, "Kurz.", "")
    check(n.startswith("Kurz.") and "nur das Werkzeug nachricht" in n and "Für wen" not in n, n)


def test_werkzeug_schema():
    w = {s.name: s for s in ki_agent.werkzeuge(["Thomas", "Petra"])}
    check(set(w) == {"zu_hause", "handy", "nachricht"}, "drei Werkzeuge")
    for s in w.values():
        check(s.properties["person"]["enum"] == ["Thomas", "Petra"], f"{s.name}: enum = Personen")
        check("person" in s.required, f"{s.name}: person Pflicht")
    check(w["handy"].properties["ansage"] == {"type": "string", "maxLength": 200, "description": w["handy"].properties["ansage"]["description"]},
          "ansage höchstens 200")
    check(w["handy"].required == ["person", "ansage"], "handy braucht ansage")
    check(ki_agent.werkzeuge([" ", "Thomas"])[0].properties["person"]["enum"] == ["Thomas"], "leere Namen fallen weg")


class Params:
    def __init__(self, name, args):
        self.function_name, self.arguments, self.ergebnis = name, args, None

    async def result_callback(self, r, **kw):
        self.ergebnis = r


def test_werkzeug_hin_und_zurueck():
    async def lauf():
        gesendet = []

        async def senden(d):
            gesendet.append(d)

        w = ki_agent.Werkzeuge(senden, zeit=2)
        ser = ki_agent.KiSerializer("MZ1", w)
        ser._sample_rate = 8000  # setzt sonst die Pipeline in setup()
        p = Params("handy", {"person": "Thomas", "ansage": "Frau Müller"})
        t = asyncio.create_task(w.aufruf(p))
        for _ in range(50):
            if gesendet:
                break
            await asyncio.sleep(0.01)
        g = gesendet[0]
        check(g["event"] == "telrise.werkzeug" and g["name"] == "handy" and g["args"] == {"person": "Thomas", "ansage": "Frau Müller"}
              and g["id"], f"telrise.werkzeug {g}")
        frames = await ser.deserialize(json.dumps({"event": "telrise.ergebnis", "id": g["id"], "ok": False, "grund": "abgelehnt"}))
        check(frames == [], "telrise.ergebnis wird kein Frame")
        await asyncio.wait_for(t, 1)
        check(p.ergebnis == {"ok": False, "grund": "abgelehnt"}, f"Ergebnis an das Modell {p.ergebnis}")
        # fremde/unbekannte Ergebnisse stören nicht
        check(await ser.deserialize(json.dumps({"event": "telrise.ergebnis", "id": "nix", "ok": True})) == [], "unbekannte id egal")
        check(await ser.deserialize(json.dumps({"event": "telrise.konfig", "schluessel": SCHLUESSEL})) == [], "telrise.konfig kein Frame")
        # Zeitablauf
        w2 = ki_agent.Werkzeuge(senden, zeit=0.1)
        p2 = Params("verfuegbar", {"person": "Petra"})
        await w2.aufruf(p2)
        check(p2.ergebnis == {"ok": False, "grund": "zeit"}, "nach Zeitablauf grund zeit")
        # media wird weiter Audio
        ulaw = base64.b64encode(b"\xff" * 160).decode()
        f = await ser.deserialize(json.dumps({"event": "media", "media": {"track": "inbound", "payload": ulaw}}))
        check(len(f) == 1 and type(f[0]).__name__ == "InputAudioRawFrame", f"media → Audio {f}")
        check(ser._params.auto_hang_up is False, "kein Auflegen über Twilio")
    asyncio.run(lauf())


def test_kein_schluessel_im_log():
    puffer = io.StringIO()
    ki_agent.log_einrichten(puffer)
    from loguru import logger
    logger.debug(f"Calling function handy with arguments {{'ansage': 'Frau Geheimnis'}}")
    logger.error(f"Error connecting: 401 bearer {SCHLUESSEL}")
    ki_agent.log_sitzung("CA1234567890abcdef", "openai", 74.4)
    t = puffer.getvalue()
    check(SCHLUESSEL not in t and "Geheimnis" not in t, f"kein Inhalt im Protokoll: {t!r}")
    check("ERROR" in t, "Fehlerklasse bleibt sichtbar")
    check("Sitzung CA123456 openai 74 s" in t, f"Sitzungszeile {t!r}")


def test_konfig_lesen():
    async def lauf():
        class WS:
            def __init__(self, nachrichten):
                self.n = list(nachrichten)

            async def receive_text(self):
                if not self.n:
                    await asyncio.sleep(10)
                return self.n.pop(0)

        ws = WS([json.dumps({"event": "connected"}),
                 json.dumps({"event": "start", "streamSid": "MZ1", "start": {"callSid": "CA1", "customParameters": P}}),
                 json.dumps({"event": "telrise.konfig", "modell": "openai", "schluessel": SCHLUESSEL})])
        start, konfig = await ki_agent.anfang_lesen(ws, zeit=1)
        check(start["streamSid"] == "MZ1" and start["start"]["customParameters"]["personen"] == "Thomas,Petra", "start gelesen")
        check(konfig["schluessel"] == SCHLUESSEL, "konfig gelesen")
        try:
            await ki_agent.anfang_lesen(WS([json.dumps({"event": "connected"})]), zeit=0.2)
            check(False, "ohne start kein Beginn")
        except asyncio.TimeoutError:
            check(True, "ohne start Zeitablauf")
    asyncio.run(lauf())


def test_verbunden_warten():
    async def lauf():
        class L:
            _websocket = None
        l = L()
        fehler = asyncio.Event()

        async def spaeter():
            await asyncio.sleep(0.1)
            l._websocket = object()
        asyncio.create_task(spaeter())
        check(await ki_agent.verbunden_warten(l, fehler, 1) is True, "bereit erst nach Verbindung")
        class G:
            _session = None
        g = G()
        fehler2 = asyncio.Event()

        async def scheitern():
            await asyncio.sleep(0.1)
            fehler2.set()
        asyncio.create_task(scheitern())
        t = time.monotonic()
        check(await ki_agent.verbunden_warten(g, fehler2, 2) is False and time.monotonic() - t < 1, "Fehler beendet sofort")
        check(await ki_agent.verbunden_warten(G(), asyncio.Event(), 0.2) is False, "Zeitablauf: nicht bereit")
    asyncio.run(lauf())


def test_llm_bauen():
    o = ki_agent.llm_bauen({"modell": "openai", "modell_id": "", "stimme": "alloy", "schluessel": SCHLUESSEL}, "Anw")
    check(type(o).__name__ == "OpenAIRealtimeLLMService", "OpenAI")
    g = ki_agent.llm_bauen({"modell": "gemini", "modell_id": "", "stimme": "", "schluessel": SCHLUESSEL}, "Anw")
    check(type(g).__name__ == "GeminiLiveLLMService", "Gemini")
    try:
        ki_agent.llm_bauen({"modell": "openai", "schluessel": ""}, "Anw")
        check(False, "ohne Schlüssel Fehler")
    except ValueError:
        check(True, "ohne Schlüssel ValueError")


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("alle ok")
