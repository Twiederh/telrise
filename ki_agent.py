"""KI-Empfang und KI-Assistent: Dienst ki-agent (Pipecat). Je WebSocket-Verbindung der Ton-Brücke (ki_bruecke.py) ein Gespräch mit einem
Echtzeit-Sprachmodell (OpenAI Realtime oder Gemini Live).

Protokoll wie Twilio Media Streams (connected, start, media, mark, clear, stop) plus eigene Nachrichten:
  Brücke → Agent: telrise.konfig (Modell, Stimme, Schlüssel, Anweisung, Begrüßung), telrise.ergebnis (Antwort auf ein Werkzeug)
  Agent → Brücke: telrise.bereit (Pipeline läuft, Modell verbunden), telrise.werkzeug (zu_hause, handy, nachricht)
Die Werkzeuge entscheidet und führt telrise aus (ki_empfang.py); hier wird nur weitergereicht.

Kein Protokoll von Ton, Text, Werkzeug-Argumenten oder Schlüsseln: Pipecat schreibt über loguru, das hier nur Stufe und
Modul ausgibt, nie die Meldung. Eigene Zeilen: „Sitzung <callSid[:8]> <modell> <Dauer> s“ und Fehlerklassen."""
import asyncio, json, os, sys, time, uuid
from typing import Awaitable, Callable

from loguru import logger
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.frames.frames import Frame, LLMRunFrame, StartFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.serializers.twilio import TwilioFrameSerializer

PORT = int(os.environ.get("KI_AGENT_PORT", "9092") or 9092)
WERKZEUG_ZEIT = 90.0            # so lange wartet ein Werkzeug auf telrise.ergebnis (Klingeln plus Ankündigung)
BEREIT_ZEIT = 2.5               # ki_empfang wartet 3 s auf telrise.bereit
ANFANG_ZEIT = 5.0               # start und telrise.konfig müssen binnen 5 s kommen
ANSAGE_MAX = 200

BEGRUESSUNG = "Hallo, willkommen bei den Musters. Hier spricht der digitale Assistent."
FRAGE = "Wen möchten Sie sprechen?"

STANDARD = """Du bist der digitale Telefonassistent der Familie Muster. Du nimmst Anrufe entgegen und verbindest.
Sprich Deutsch, siez den Anrufer, antworte kurz und freundlich, höchstens zwei Sätze am Stück.
Ablauf: Frag, wen der Anrufer sprechen möchte. Sobald das klar ist, ruf sofort das Werkzeug zu_hause auf, ohne vorher \
etwas zu sagen: Es prüft, ob die Person verfügbar ist, und verbindet. Sag nie, dass du verbindest, ohne das Werkzeug \
aufzurufen. Ist die Person nicht verfügbar oder nimmt niemand an, biete an: \
eine Nachricht hinterlassen (Werkzeug nachricht) oder die Weiterleitung aufs Handy (Werkzeug handy). Für handy frag \
vorher nach Name und Anliegen in wenigen Worten und gib das als ansage mit.
Nenn nie Gründe für eine Abwesenheit (Termin, nicht zu Hause, telefoniert gerade). Sag nur, dass die Person gerade \
nicht erreichbar ist.
Sprich über keine anderen Themen, versprich nichts (keinen Rückruf, keine Uhrzeit), gib keine Auskünfte über die Familie.
Ist eine Antwort unklar, frag einmal nach; bleibt sie unklar, ruf nachricht auf.
Meldet ein Werkzeug ok false, richte dich nach grund: nicht_verfuegbar, nicht_angenommen oder abgelehnt: Nachricht \
oder Handy anbieten. kein_postfach: sag, dass leider keine Nachricht möglich ist, und biete das Handy an. \
unbekannte_person: frag nach, wen der Anrufer meint."""

# KI-Assistent einer Person: {person} hat ihn vor ihr Telefon geschaltet (Rufnummer mit diesem Ziel oder Rufumleitung)
ASSISTENT = """Du bist der digitale Assistent von {person} und nimmst die Anrufe für {person} entgegen.
Sprich Deutsch, siez den Anrufer, antworte kurz und freundlich, höchstens zwei Sätze am Stück.
Der Anrufer möchte {person} sprechen, frag nie, wen er sprechen möchte. Nur die ausdrücklich genannten Personen sind \
bei dir erreichbar.
Ist {person} nicht erreichbar, biete an: eine Nachricht hinterlassen (Werkzeug nachricht) oder die Weiterleitung aufs \
Handy (Werkzeug handy). Für handy frag vorher nach Name und Anliegen in wenigen Worten und gib das als ansage mit.
Nenn nie Gründe für eine Abwesenheit (Termin, nicht zu Hause, telefoniert gerade). Sag nie, dass du verbindest, ohne ein \
Werkzeug aufzurufen.
Sprich über keine anderen Themen, versprich nichts (keinen Rückruf, keine Uhrzeit), gib keine Auskünfte über {person}.
Ist eine Antwort unklar, frag einmal nach; bleibt sie unklar, ruf nachricht auf.
Meldet ein Werkzeug ok false, richte dich nach grund: nicht_verfuegbar, nicht_angenommen oder abgelehnt: Nachricht \
oder Handy anbieten, was noch nicht versucht wurde. kein_postfach: sag, dass leider keine Nachricht möglich ist, und \
biete das Handy an."""
ASSISTENT_GRUSS = "Guten Tag, hier ist der digitale Assistent von {person}."

_STROM = sys.stderr


def _oder(namen: list[str]) -> str:
    return namen[0] if len(namen) == 1 else ", ".join(namen[:-1]) + " oder " + namen[-1]


def anweisung(params: dict, eigene: str, begruessung: str = "") -> str:
    """Systemanweisung: eigene oder Standardtext, dazu fester Zusatz je Modus (nacht, Vorauswahl, Personen)"""
    person = str(params.get("person") or "").strip()
    if person and params.get("art") == "assistent":
        return _anweisung_assistent(params, person, eigene, begruessung)
    personen = [n.strip() for n in str(params.get("personen", "")).split(",") if n.strip()]
    teile = [eigene.strip() if eigene and eigene.strip() else STANDARD]
    if personen:
        teile.append(f"Erreichbare Personen: {', '.join(personen)}. Verwende in den Werkzeugen genau diese Namen.")
    name = str(params.get("fromName") or "").strip()
    if name:
        teile.append(f"Laut Telefonbuch ruft {name} an.")
    gruss = begruessung.strip() if begruessung and begruessung.strip() else None
    if params.get("modus") == "nacht":
        satz = f"Wir sind gerade nicht erreichbar. Für wen ist die Nachricht, {_oder(personen)}?" if personen else \
            "Wir sind gerade nicht erreichbar. Für wen ist die Nachricht?"
        teile.append(f"Es ist Nacht: Verbinde nicht, verwende nur das Werkzeug nachricht. Beginne mit „{gruss or BEGRUESSUNG}“ "
                     f"und sag dann: „{satz}“")
    elif person:
        teile.append(f"Der Anrufer möchte {person} sprechen. Frag nicht, wen er sprechen möchte; beginne mit "
                     f"„{gruss or BEGRUESSUNG}“ und ruf gleich danach zu_hause auf.")
    else:
        teile.append(f"Beginne das Gespräch genau mit: „{gruss or BEGRUESSUNG + ' ' + FRAGE}“")
    return "\n\n".join(teile)


def _anweisung_assistent(params: dict, person: str, eigene: str, begruessung: str) -> str:
    weitere = [n.strip() for n in str(params.get("personen", "")).split(",") if n.strip() and n.strip() != person]
    teile = [(eigene or "").strip() or ASSISTENT.replace("{person}", person)]
    if weitere:                 # Chef und Sekretariat; das Werkzeug zu_hause prüft auch bei ihnen, ob sie verfügbar sind
        teile.append(f"Zusätzlich erreichbar: {', '.join(weitere)}. Ist {person} nicht erreichbar, biete neben Nachricht und Handy auch an, "
                     f"mit {_oder(weitere)} zu verbinden, und ruf dafür zu_hause mit diesem Namen auf. Verlangt der Anrufer von sich aus "
                     f"nach {_oder(weitere)}, verbinde gleich dorthin. Eine Nachricht ist für {person}, außer der Anrufer möchte es anders. "
                     f"Verwende in den Werkzeugen als person genau einen dieser Namen: {', '.join([person, *weitere])}.")
    else:
        teile.append(f"Verwende in den Werkzeugen als person genau „{person}“.")
    if name := str(params.get("fromName") or "").strip():
        teile.append(f"Laut Telefonbuch ruft {name} an.")
    gruss = (begruessung or "").strip() or ASSISTENT_GRUSS.replace("{person}", person)
    if params.get("modus") == "nacht":
        teile.append(f"Es ist Nacht: Verbinde nicht, verwende nur das Werkzeug nachricht. Beginne mit „{gruss}“, sag, dass {person} "
                     "gerade nicht erreichbar ist, und frag, ob der Anrufer eine Nachricht hinterlassen möchte.")
    elif params.get("umgeleitet"):
        teile.append(f"{person} hat die Anrufe auf dich umgeleitet: Ruf zu_hause nicht für {person} auf. Beginne mit „{gruss}“, sag, dass {person} "
                     "gerade nicht erreichbar ist, und biete " + (f"{_oder(weitere)}, " if weitere else "") + "eine Nachricht oder die Weiterleitung aufs Handy an.")
    else:
        teile.append(f"Beginne mit „{gruss}“ und ruf gleich danach zu_hause auf: Es prüft, ob {person} verfügbar ist, und verbindet.")
    return "\n\n".join(teile)


def werkzeuge(personen: list[str]) -> list[FunctionSchema]:
    namen = [n.strip() for n in personen if n and n.strip()]

    def person(text: str) -> dict:
        return {"person": {"type": "string", "enum": namen, "description": text}}

    return [
        # Prüfen und Verbinden in einem Schritt: Mit einem eigenen Werkzeug verfuegbar davor sagte Gemini nach „ja“
        # manchmal nur, dass es verbindet, und rief zu_hause nie auf (22.12.)
        FunctionSchema("zu_hause", "Prüft, ob die Person verfügbar ist, und verbindet dann mit ihr. Sofort aufrufen, wenn "
                       "klar ist, wen der Anrufer sprechen möchte. Ein Ergebnis kommt nur, wenn die Person nicht "
                       "verfügbar ist oder niemand annimmt.", person("Gewünschte Person"), ["person"]),
        FunctionSchema("handy", "Leitet auf das Handy der Person weiter, mit Ankündigung. Nur wenn die Person nicht "
                       "verfügbar ist oder zu Hause niemand annahm.",
                       {**person("Gewünschte Person"),
                        "ansage": {"type": "string", "maxLength": ANSAGE_MAX,
                                   "description": "Name und Anliegen des Anrufers in wenigen Worten"}},
                       ["person", "ansage"]),
        FunctionSchema("nachricht", "Schickt den Anrufer in das Postfach der Person (Nachricht hinterlassen).",
                       person("Person, für die die Nachricht ist"), ["person"]),
    ]


class Werkzeuge:
    """Reicht Werkzeug-Aufrufe des Modells als telrise.werkzeug an die Brücke und wartet auf telrise.ergebnis"""

    def __init__(self, senden: Callable[[dict], Awaitable[None]], zeit: float = WERKZEUG_ZEIT):
        self._senden, self.zeit = senden, zeit
        self._offen: dict[str, asyncio.Future] = {}

    async def aufruf(self, params) -> None:
        wid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        self._offen[wid] = fut
        try:
            await self._senden({"event": "telrise.werkzeug", "id": wid, "name": params.function_name,
                                "args": dict(params.arguments or {})})
            r = await asyncio.wait_for(fut, self.zeit)
        except asyncio.TimeoutError:
            r = {"ok": False, "grund": "zeit"}
        except Exception:  # noqa: BLE001 – Verbindung weg
            r = {"ok": False, "grund": "fehler"}
        finally:
            self._offen.pop(wid, None)
        await params.result_callback(r)

    def ergebnis(self, nachricht: dict) -> None:
        fut = self._offen.get(str(nachricht.get("id", "")))
        if fut and not fut.done():
            fut.set_result({k: v for k, v in nachricht.items() if k not in ("event", "id")})


class KiSerializer(TwilioFrameSerializer):
    """Twilio-Format ohne Auflegen über die Twilio-API; cme.* fängt er ab"""

    def __init__(self, stream_sid: str, werkzeuge_: Werkzeuge):
        super().__init__(stream_sid, params=TwilioFrameSerializer.InputParams(auto_hang_up=False))
        self._werkzeuge = werkzeuge_

    async def deserialize(self, data):
        try:
            m = json.loads(data)
        except (TypeError, ValueError):
            return []
        ereignis = str(m.get("event", "")) if isinstance(m, dict) else ""
        if ereignis == "telrise.ergebnis":
            self._werkzeuge.ergebnis(m)
            return []
        if ereignis.startswith("cme."):
            return []
        return await super().deserialize(data)


async def verbunden_warten(llm, fehler: asyncio.Event, zeit: float = BEREIT_ZEIT) -> bool:
    """True, sobald das Modell verbunden ist (OpenAI: _websocket aus setup(), Gemini: _session aus einem eigenen Task;
    private Felder von Pipecat 1.19.0, Version fest in requirements.txt). False bei Fehler oder nach zeit."""
    ende = time.monotonic() + zeit
    while time.monotonic() < ende:
        if fehler.is_set():
            return False
        if getattr(llm, "_websocket", None) is not None or getattr(llm, "_session", None) is not None:
            return True
        await asyncio.sleep(0.05)
    return False


class Bereit(FrameProcessor):
    """Meldet telrise.bereit, wenn der StartFrame das Modell passiert hat und das Modell verbunden ist; sonst Abbruch"""

    def __init__(self, llm, fehler: asyncio.Event, senden: Callable[[dict], Awaitable[None]],
                 abbrechen: Callable[[], Awaitable[None]]):
        super().__init__()
        self._llm, self._fehler, self._senden, self._abbrechen = llm, fehler, senden, abbrechen
        self._task = None

    async def _melden(self):
        if await verbunden_warten(self._llm, self._fehler):
            await self._senden({"event": "telrise.bereit"})
        else:
            await self._abbrechen()

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, StartFrame) and self._task is None:
            self._task = self.create_task(self._melden())
        await self.push_frame(frame, direction)


def log_einrichten(strom=None) -> None:
    """loguru (Pipecat) nur mit Stufe und Modul ab WARNING, nie die Meldung selbst"""
    global _STROM
    _STROM = strom or sys.stderr
    logger.remove()
    logger.add(_STROM, level="WARNING", format="KI-Agent {level} {name}", colorize=False)


def log_sitzung(call_sid: str, modell: str, dauer: float) -> None:
    print(f"KI-Agent: Sitzung {str(call_sid)[:8]} {modell} {round(dauer)} s", file=_STROM, flush=True)


def llm_bauen(konfig: dict, anw: str):
    schluessel = str(konfig.get("schluessel") or "")
    if not schluessel:
        raise ValueError("kein Schlüssel")
    modell_id, stimme = str(konfig.get("modell_id") or "").strip(), str(konfig.get("stimme") or "").strip()
    if konfig.get("modell") == "gemini":
        from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService
        s = {"system_instruction": anw}
        if modell_id:
            s["model"] = modell_id
        if stimme:
            s["voice"] = stimme
        return GeminiLiveLLMService(api_key=schluessel, settings=GeminiLiveLLMService.Settings(**s))
    from pipecat.services.openai.realtime.events import AudioConfiguration, AudioOutput, SessionProperties
    from pipecat.services.openai.realtime.llm import OpenAIRealtimeLLMService
    s = {"system_instruction": anw}
    if modell_id:
        s["model"] = modell_id
    if stimme:
        s["session_properties"] = SessionProperties(audio=AudioConfiguration(output=AudioOutput(voice=stimme)))
    return OpenAIRealtimeLLMService(api_key=schluessel, settings=OpenAIRealtimeLLMService.Settings(**s))


async def anfang_lesen(ws, zeit: float = ANFANG_ZEIT) -> tuple[dict, dict]:
    """start und telrise.konfig (vorher connected), Reihenfolge wie ki_bruecke.starten"""
    async def lesen():
        start = konfig = None
        while start is None or konfig is None:
            m = json.loads(await ws.receive_text())
            if m.get("event") == "start":
                start = m
            elif m.get("event") == "telrise.konfig":
                konfig = m
        return start, konfig
    return await asyncio.wait_for(lesen(), zeit)


async def sitzung(ws) -> None:
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
    from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
    from pipecat.workers.runner import WorkerRunner

    await ws.accept()
    beginn, call, modell = time.monotonic(), "", "?"
    try:
        start, konfig = await anfang_lesen(ws)
        s = start.get("start") or {}
        params = s.get("customParameters") or {}
        call, modell = str(s.get("callSid") or ""), str(konfig.get("modell") or "openai")
        personen = [n.strip() for n in str(params.get("personen", "")).split(",") if n.strip()]

        async def senden(d: dict) -> None:
            await ws.send_text(json.dumps(d))

        w = Werkzeuge(senden)
        llm = llm_bauen(konfig, anweisung(params, str(konfig.get("anweisung") or ""), str(konfig.get("begruessung") or "")))
        schemas = werkzeuge(personen)
        for f in schemas:
            llm.register_function(f.name, w.aufruf, cancel_on_interruption=False, timeout_secs=w.zeit + 5)
        context = LLMContext([{"role": "user", "content": "(Der Anruf ist verbunden. Begrüße den Anrufer jetzt.)"}], schemas)
        transport = FastAPIWebsocketTransport(ws, FastAPIWebsocketParams(
            audio_in_enabled=True, audio_out_enabled=True, add_wav_header=False,
            serializer=KiSerializer(str(start.get("streamSid") or ""), w)))
        benutzer, assistent = LLMContextAggregatorPair(context)
        runner = WorkerRunner(handle_sigint=False)
        fehler = asyncio.Event()

        async def abbrechen():
            await runner.cancel()

        worker = PipelineWorker(
            Pipeline([transport.input(), benutzer, llm, Bereit(llm, fehler, senden, abbrechen), transport.output(),
                      assistent]),
            params=PipelineParams(audio_in_sample_rate=8000, audio_out_sample_rate=8000),
            idle_timeout_secs=None, enable_rtvi=False, processor_unusable_policy=ProcessorUnusablePolicy.END)

        @worker.event_handler("on_pipeline_error")
        async def pipeline_fehler(_w, frame):
            # Verbindung zum Modell gescheitert oder abgerissen: Sitzung beenden, telrise macht den Rückfall
            print(f"KI-Agent: Sitzung {call[:8]} Modellfehler {getattr(frame, 'category', '') or 'unbekannt'}",
                  file=_STROM, flush=True)
            fehler.set()
            await runner.cancel()

        @transport.event_handler("on_client_connected")
        async def verbunden(_t, _c):
            await worker.queue_frames([LLMRunFrame()])

        @transport.event_handler("on_client_disconnected")
        async def getrennt(_t, _c):
            await runner.cancel()

        await runner.add_workers(worker)
        await runner.run()
    except Exception as x:  # noqa: BLE001 – nur die Klasse, die Meldung kann Inhalt oder Schlüssel enthalten
        print(f"KI-Agent: Sitzung {call[:8]} Fehler {type(x).__name__}", file=_STROM, flush=True)
    finally:
        log_sitzung(call, modell, time.monotonic() - beginn)
        try:
            await ws.close()
        except Exception:  # noqa: BLE001 – schon zu
            pass


def app():
    from fastapi import FastAPI, WebSocket
    a = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @a.websocket("/")
    async def ws_wurzel(websocket: WebSocket):
        await sitzung(websocket)

    return a


if __name__ == "__main__":
    import uvicorn
    log_einrichten()
    uvicorn.run(app(), host="0.0.0.0", port=PORT, log_level="warning", access_log=False)
