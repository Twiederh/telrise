#!/usr/bin/env python3
"""Videokonferenz-Brücke (MCU) der Anlage ohne CME.

Jeder Teilnehmer ruft die Nummer eines Videoraums an (SIP über UDP; Geräte und Apps über Kamailio, Anrufer von draußen
über Asterisk nur mit Ton). Die Brücke dekodiert alle Bilder, setzt sie zu einem Bild zusammen (Raster, ab mehr
Teilnehmern als Kacheln nur die zuletzt Sprechenden, oder ein Teilnehmer groß vorn), kodiert einmal H.264 und schickt
das Bild an alle mit Video. Ton: je Teilnehmer eine eigene Mischung ohne die eigene Stimme. Abschrift: je Teilnehmer
eigene Tonspur, Sprachabschnitte gehen an whisper, im Text steht der Name.

Steuerung: DTMF *1 = ich vorn, *0 = alle im Raster; HTTP auf API_PORT für telrise (Tab Videokonferenz).
Webinar (webinar.py): Browser kommen als WebTeilnehmer dazu, statt über SIP und RTP über appsrc/appsink. In einem Webinar
sieht und hört man nur Präsentatoren; Zuhörer sind stumm, bis ihnen ein Präsentator das Wort gibt. Alle Zuhörer im Browser
teilen sich ein Bild und eine Mischung (Saal), ein Kodierer reicht deshalb für beliebig viele. Dasselbe Bild und derselbe Ton
gehen, wenn eingeschaltet, ohne neues Kodieren in die Aufnahme (Klasse Aufnahme, MP4 unter /data/aufnahmen).
Ein Prozess, ein GLib-Hauptfaden: SIP, Pipelines und Zeitgeber laufen dort; HTTP und whisper in eigenen Fäden.
"""
import base64
import json
import os
import queue
import re
import secrets
import shutil
import socket
import threading
import time
import urllib.request
import uuid
import wave
import faulthandler
import signal
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import gi
gi.require_version("Gst", "1.0")
gi.require_version("GstVideo", "1.0")
gi.require_version("Gio", "2.0")
from gi.repository import GLib, Gio, GObject, Gst, GstVideo  # noqa: E402

import numpy as np  # noqa: E402

import webinar  # noqa: E402

faulthandler.register(signal.SIGUSR1, all_threads=True)

Gst.init(None)

SIP_PORT = int(os.environ.get("SIP_PORT", "5060"))
API_PORT = int(os.environ.get("API_PORT", "8097"))
WEB_PORT = int(os.environ.get("WEB_PORT", "8098"))
WEB_HOECHSTENS = int(os.environ.get("WEB_HOECHSTENS", "150"))    # Browser gleichzeitig, je rund 2 Mbit/s
RTP_VON, RTP_BIS = (int(x) for x in os.environ.get("RTP_PORTS", "30000-30999").split("-"))
BREITE, HOEHE, BILDER = int(os.environ.get("BREITE", "1280")), int(os.environ.get("HOEHE", "720")), int(os.environ.get("BILDER", "15"))
BITRATE = int(os.environ.get("BITRATE", "1800"))            # kbit/s des gemeinsamen Bildes
MAX_TEILNEHMER = int(os.environ.get("MAX_TEILNEHMER", "30"))
WHISPER_URL = os.environ.get("WHISPER_URL", "").rstrip("/")
ABSCHRIFT = os.environ.get("ABSCHRIFT", "1") != "0" and bool(WHISPER_URL)
DATEN = Path(os.environ.get("DATEN", "/data"))
ABLAGE = DATEN / "abschriften"
AUFNAHMEN = DATEN / "aufnahmen"
PLATZ_START, PLATZ_ENDE = 3 * 1024 ** 3, 1024 ** 3          # so viel muss frei sein, um eine Aufnahme zu beginnen bzw. fortzusetzen
SPRICHT_DB = float(os.environ.get("SPRICHT_DB", "-42"))     # Pegel (RMS, dBFS), ab dem ein Teilnehmer als sprechend gilt


def _liste(name: str) -> set[str]:
    return {x.strip() for x in os.environ.get(name, "").split(",") if x.strip()}


SIP_ERLAUBT = _liste("SIP_ERLAUBT")         # leer = alle (Docker-Netz); sonst nur Kamailio und Asterisk
API_ERLAUBT = _liste("API_ERLAUBT")
WARTEN_HOECHSTENS = 1800                    # s im Warteraum, dann legt die Brücke auf


def eigene_ip() -> str:
    if os.environ.get("MCU_IP"):
        return os.environ["MCU_IP"]
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))       # schickt nichts, wählt nur die Schnittstelle
        return s.getsockname()[0]
    finally:
        s.close()


MEINE_IP = eigene_ip()


def log(text: str) -> None:
    print(f"konferenz: {text}", flush=True)


# ---------------------------------------------------------------- GStreamer-Hilfen

def mk(fabrik: str, name: str | None = None, **props) -> Gst.Element:
    e = Gst.ElementFactory.make(fabrik, name)
    if e is None:
        raise RuntimeError(f"GStreamer-Element {fabrik} fehlt")
    for k, v in props.items():
        k = k.rstrip("_").replace("_", "-")
        spec = e.find_property(k)
        if isinstance(v, str) and spec is not None and spec.value_type != GObject.TYPE_STRING:
            Gst.util_set_object_arg(e, k, v)           # Aufzählungen und Flags als Text
        else:
            e.set_property(k, v)
    return e


def caps(text: str) -> Gst.Element:
    return mk("capsfilter", caps=Gst.Caps.from_string(text))


def kette(pipe: Gst.Pipeline, elemente: list[Gst.Element]) -> list[Gst.Element]:
    for e in elemente:
        pipe.add(e)
    for a, b in zip(elemente, elemente[1:]):
        if not a.link(b):
            raise RuntimeError(f"{a.get_name()} -> {b.get_name()} lässt sich nicht verbinden")
    return elemente


def starten(elemente: list[Gst.Element]) -> None:
    for e in reversed(elemente):                       # von hinten, damit niemand ins Leere schiebt
        e.sync_state_with_parent()


def weg(pipe: Gst.Pipeline, elemente: list[Gst.Element]) -> None:
    """Elemente aus der laufenden Pipeline nehmen. Erst aus dem Bin (trennt die Pads, ein wartender push endet mit
    NOT_LINKED), dann im eigenen Faden auf NULL: set_state wartet auf den Streaming-Faden des Elements; hing der in
    einem Mischer, stand vorher die ganze Brücke (Hauptschleife) still."""
    elemente = [e for e in elemente if e is not None]
    for e in elemente:
        if e.get_parent() is pipe:
            e.set_locked_state(True)            # der Bin soll es beim Entfernen nicht mehr anfassen
            pipe.remove(e)

    def anhalten():
        for e in elemente:
            e.set_state(Gst.State.NULL)
    threading.Thread(target=anhalten, daemon=True, name="abbau").start()


def tee_trennen(pipe: Gst.Pipeline, tee: Gst.Element, pad: Gst.Pad, danach: list[Gst.Element]) -> None:
    """Abzweig eines laufenden tee lösen: im Leerlauf des Pads abtrennen, dann die Elemente dahinter entfernen"""
    def probe(p, _info):
        peer = p.get_peer()
        if peer is not None:
            p.unlink(peer)
        def aufraeumen():
            tee.release_request_pad(p)
            weg(pipe, danach)
            return False
        GLib.idle_add(aufraeumen)
        return Gst.PadProbeReturn.REMOVE
    pad.add_probe(Gst.PadProbeType.IDLE, probe)


def _probe_pipeline(beschreibung: str) -> bool:
    try:
        p = Gst.parse_launch(beschreibung)
    except GLib.Error:
        return False
    p.set_state(Gst.State.PLAYING)
    msg = p.get_bus().timed_pop_filtered(10 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
    p.set_state(Gst.State.NULL)
    return msg is not None and msg.type == Gst.MessageType.EOS


H264_CAPS = "video/x-h264,profile=constrained-baseline,stream-format=byte-stream,alignment=au"
H265_CAPS = "video/x-h265,stream-format=byte-stream,alignment=au"


def kodierer_waehlen() -> str:
    """va (Intel Quick Sync über VA-API), sonst x264. KODIERER=x264 erzwingt Software."""
    wunsch = os.environ.get("KODIERER", "auto")
    if wunsch != "x264" and Path("/dev/dri").exists() and Gst.ElementFactory.find("vah264enc"):
        if _probe_pipeline(f"videotestsrc num-buffers=5 ! video/x-raw,width=320,height=240 ! videoconvert ! video/x-raw,format=NV12 "
                           f"! vah264enc ! h264parse ! {H264_CAPS} ! fakesink"):
            return "va"
        log("VA-API vorhanden, aber H.264 baseline geht nicht: x264")
    return "x264"


KODIERER = kodierer_waehlen()


def h265_waehlen() -> bool:
    """H.265 für jeden, der es anbietet (Standard H265=an; ohne Hardware über x265). H265=auto nur mit
    Hardware-Kodierer, H265=aus nie."""
    wunsch = os.environ.get("H265", "an")
    if wunsch == "an" and Gst.ElementFactory.find("x265enc"):
        return True
    if wunsch == "aus" or KODIERER != "va" or not Gst.ElementFactory.find("vah265enc"):
        return False
    if _probe_pipeline(f"videotestsrc num-buffers=5 ! video/x-raw,width=320,height=240 ! videoconvert ! video/x-raw,format=NV12 "
                       f"! vah265enc ! h265parse ! {H265_CAPS} ! fakesink"):
        return True
    log("VA-API vorhanden, aber H.265 geht nicht: nur H.264")
    return False


H265_HW = h265_waehlen()
BITRATE_H265 = int(os.environ.get("BITRATE_H265", str(BITRATE * 2 // 3)))


def kerne() -> int:
    try:
        n = len(os.sched_getaffinity(0))
    except AttributeError:
        n = os.cpu_count() or 2
    try:                                                # Grenze des Containers (cpus:)
        q, p = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if q != "max":
            n = min(n, max(1, round(int(q) / int(p))))
    except (OSError, ValueError):
        pass
    return n


def max_kacheln() -> int:
    if int(os.environ.get("MAX_KACHELN", "0") or 0) > 0:
        return int(os.environ["MAX_KACHELN"])
    k = kerne()
    if KODIERER == "va":
        return 9 if k >= 6 else 6
    return 4 if k <= 4 else 6 if k <= 8 else 9


MAX_KACHELN = max_kacheln()


def encoder(name: str, codec: str = "H264") -> list[Gst.Element]:
    """Ein Kodierer je Teilnehmer (eigene Sicht ohne Eigenbild), deshalb höchstens 2 Fäden je x264/x265"""
    if codec == "H265":
        if KODIERER == "va" and Gst.ElementFactory.find("vah265enc"):
            return [caps("video/x-raw,format=NV12"), mk("vah265enc", name, bitrate=BITRATE_H265, key_int_max=BILDER * 2)]
        # nur für Gegenstellen, die ausschließlich H.265 können: teuer
        return [caps("video/x-raw,format=I420"),
                mk("x265enc", name, tune="zerolatency", speed_preset="ultrafast", bitrate=BITRATE_H265,
                   key_int_max=BILDER * 2, option_string="pools=none:frame-threads=2")]
    if KODIERER == "va":
        return [caps("video/x-raw,format=NV12"), mk("vah264enc", name, bitrate=BITRATE, key_int_max=BILDER * 2)]
    return [caps("video/x-raw,format=I420"),
            mk("x264enc", name, tune="zerolatency", speed_preset="ultrafast", bitrate=BITRATE, key_int_max=BILDER * 2,
               threads=max(1, min(2, kerne() - 1)))]


AUDIO = {   # Codec: (Depayloader, Decoder, Encoder, Payloader, Abtastrate des Codecs)
    "G722": ("rtpg722depay", "avdec_g722", "avenc_g722", "rtpg722pay", 16000),
    "PCMA": ("rtppcmadepay", "alawdec", "alawenc", "rtppcmapay", 8000),
    "PCMU": ("rtppcmudepay", "mulawdec", "mulawenc", "rtppcmupay", 8000),
}
STATISCH = {"0": ("PCMU", 8000), "8": ("PCMA", 8000), "9": ("G722", 8000)}
ROH16 = "audio/x-raw,format=S16LE,rate=16000,channels=1,layout=interleaved"


# ---------------------------------------------------------------- SDP

def sdp_lesen(text: str) -> list[dict]:
    sess_ip, medien, cur = None, [], None
    for zeile in text.replace("\r\n", "\n").split("\n"):
        k, _, v = zeile.partition("=")
        if k == "m":
            teile = v.split()
            cur = {"art": teile[0], "port": int(teile[1]), "proto": teile[2], "pts": teile[3:], "rtpmap": {}, "fmtp": {},
                   "attr": [], "ip": None, "richtung": "sendrecv"}
            medien.append(cur)
        elif k == "c":
            ip = v.split()[-1].split("/")[0]
            if cur is None:
                sess_ip = ip
            else:
                cur["ip"] = ip
        elif k == "a" and cur is not None:
            cur["attr"].append(v)
            if v.startswith("rtpmap:"):
                pt, _, rest = v[7:].partition(" ")
                name, _, rate = rest.partition("/")
                cur["rtpmap"][pt] = (name.upper(), int(rate.split("/")[0] or 0))
            elif v.startswith("fmtp:"):
                pt, _, rest = v[5:].partition(" ")
                cur["fmtp"][pt] = rest
            elif v in ("sendrecv", "sendonly", "recvonly", "inactive"):
                cur["richtung"] = v
    for m in medien:
        m["ip"] = m["ip"] or sess_ip
        for pt in m["pts"]:
            if pt not in m["rtpmap"] and pt in STATISCH:
                m["rtpmap"][pt] = STATISCH[pt]
    return medien


def angebot_waehlen(medien: list[dict]) -> dict | None:
    """Ton (G.722 vor G.711) und Bild (H.265 nur mit Hardware-Kodierer, sonst H.264 mit packetization-mode 1
    und baseline bevorzugt; bietet die Gegenstelle nur H.265, dann H.265 auch ohne Hardware)"""
    wahl = {"audio": None, "video": None}
    for i, m in enumerate(medien):
        if m["port"] == 0:
            continue
        if m["art"] == "audio" and wahl["audio"] is None:
            for codec in ("G722", "PCMA", "PCMU"):
                pt = next((p for p in m["pts"] if m["rtpmap"].get(p, ("",))[0] == codec), None)
                if pt is not None:
                    dtmf = next((p for p in m["pts"] if m["rtpmap"].get(p, ("",))[0] == "TELEPHONE-EVENT"
                                 and m["rtpmap"][p][1] == 8000), None)
                    wahl["audio"] = {"index": i, "pt": int(pt), "codec": codec, "dtmf": int(dtmf) if dtmf else None,
                                     "ip": m["ip"], "port": m["port"], "richtung": m["richtung"]}
                    break
        elif m["art"] == "video" and wahl["video"] is None and not any(a.startswith("content:") and "main" not in a for a in m["attr"]):
            kandidaten = [p for p in m["pts"] if m["rtpmap"].get(p, ("",))[0] == "H264"]
            h265 = [p for p in m["pts"] if m["rtpmap"].get(p, ("",))[0] in ("H265", "HEVC")]
            def guete(p):
                f = m["fmtp"].get(p, "")
                return ("packetization-mode=1" in f) * 2 + bool(re.search(r"profile-level-id=42", f, re.I))
            if h265 and (H265_HW or not kandidaten):
                pt = h265[0]
                wahl["video"] = {"index": i, "pt": int(pt), "ip": m["ip"], "port": m["port"], "richtung": m["richtung"],
                                 "codec": "H265", "name": m["rtpmap"][pt][0], "mode1": True}
            elif kandidaten:
                pt = max(kandidaten, key=guete)
                wahl["video"] = {"index": i, "pt": int(pt), "ip": m["ip"], "port": m["port"], "richtung": m["richtung"],
                                 "codec": "H264", "mode1": "packetization-mode=1" in m["fmtp"].get(pt, "")}
    return wahl if wahl["audio"] else None


GEGEN = {"sendonly": "recvonly", "recvonly": "sendonly", "inactive": "inactive", "sendrecv": "sendrecv"}


def sdp_antwort(t: "Teilnehmer") -> str:
    out = ["v=0", f"o=telrise {t.sitzung} {t.sdp_version} IN IP4 {MEINE_IP}", "s=telrise-videokonferenz",
           f"c=IN IP4 {MEINE_IP}", "t=0 0"]
    for i, m in enumerate(t.medien):
        a, v = t.wahl["audio"], t.wahl["video"]
        if a and i == a["index"]:
            pts = [str(a["pt"])] + ([str(a["dtmf"])] if a["dtmf"] is not None else [])
            out += [f"m=audio {t.aport} {m['proto']} {' '.join(pts)}",
                    f"a=rtpmap:{a['pt']} {a['codec']}/8000"]
            if a["dtmf"] is not None:
                out += [f"a=rtpmap:{a['dtmf']} telephone-event/8000", f"a=fmtp:{a['dtmf']} 0-16"]
            out += ["a=ptime:20", f"a={GEGEN.get(a['richtung'], 'sendrecv')}"]
        elif v and i == v["index"]:
            if v.get("codec") == "H265":
                out += [f"m=video {t.vport} {m['proto']} {v['pt']}", f"a=rtpmap:{v['pt']} {v.get('name', 'H265')}/90000"]
            else:
                out += [f"m=video {t.vport} {m['proto']} {v['pt']}", f"a=rtpmap:{v['pt']} H264/90000",
                        f"a=fmtp:{v['pt']} profile-level-id=42e01f;packetization-mode={1 if v['mode1'] else 0}"]
            out += [f"a={GEGEN.get(v['richtung'], 'sendrecv')}"]
        else:
            out += [f"m={m['art']} 0 {m['proto']} {m['pts'][0] if m['pts'] else '0'}"]
    return "\r\n".join(out) + "\r\n"


# ---------------------------------------------------------------- SIP-Nachrichten

KURZ = {"v": "via", "f": "from", "t": "to", "i": "call-id", "m": "contact", "l": "content-length", "c": "content-type"}


class Nachricht:
    def __init__(self, roh: bytes, quelle: tuple[str, int]):
        text = roh.decode("utf-8", "replace")
        kopf, _, body = text.partition("\r\n\r\n")
        zeilen = kopf.split("\r\n")
        self.quelle, self.erste, self.kopf = quelle, zeilen[0], []
        for z in zeilen[1:]:
            if z[:1] in (" ", "\t") and self.kopf:
                self.kopf[-1][1] += " " + z.strip()
                continue
            name, _, wert = z.partition(":")
            n = name.strip().lower()
            self.kopf.append([KURZ.get(n, n), wert.strip()])
        laenge = self.h("content-length")
        self.body = body[:int(laenge)] if laenge and laenge.isdigit() else body
        teile = self.erste.split(" ", 2)
        self.antwort = teile[0].startswith("SIP/")
        self.code = int(teile[1]) if self.antwort else 0
        self.methode = "" if self.antwort else teile[0]
        self.uri = "" if self.antwort else teile[1]

    def h(self, name: str) -> str:
        return next((w for n, w in self.kopf if n == name), "")

    def alle(self, name: str) -> list[str]:
        return [w for n, w in self.kopf if n == name]

    @property
    def cseq_methode(self) -> str:
        return self.h("cseq").split()[-1] if self.h("cseq") else ""


def uri_aus(kopf: str) -> str:
    m = re.search(r"<([^>]*)>", kopf)
    return (m.group(1) if m else kopf.split(";")[0]).strip()


def host_port(uri: str) -> tuple[str, int]:
    m = re.match(r"sips?:(?:[^@;>]*@)?(\[[^\]]+\]|[^:;>]+)(?::(\d+))?", uri)
    if not m:
        raise ValueError(uri)
    return m.group(1).strip("[]"), int(m.group(2) or 5060)


def anzeige(kopf: str) -> tuple[str, str]:
    """From: Name und Nummer (Benutzerteil der URI)"""
    m = re.match(r'\s*(?:"((?:[^"\\]|\\.)*)"|([^<"]*?))\s*<', kopf)
    name = ((m.group(1) or m.group(2) or "") if m else "").replace('\\"', '"').strip()
    nr = re.search(r"sips?:([^@;>]+)@", kopf)
    nummer = nr.group(1) if nr else ""
    return (name if name and name != nummer else nummer or "Gast"), nummer


def routen_aus(werte: list[str]) -> list[str]:
    out = []
    for w in werte:
        out += [x.strip() for x in re.findall(r"<[^>]*>[^,]*", w)]
    return out


# ---------------------------------------------------------------- Abschrift

class Abschrift:
    """Sprachabschnitte je Teilnehmer (einfache Pegelgrenze) an whisper; ein Faden, damit whisper nicht überläuft"""

    def __init__(self):
        self.auftraege: queue.Queue = queue.Queue(maxsize=200)
        self.lock = threading.Lock()
        threading.Thread(target=self._lauf, daemon=True, name="whisper").start()

    def abgeben(self, raum: "Raum", name: str, beginn: float, pcm: bytes) -> None:
        try:
            self.auftraege.put_nowait((raum, name, beginn, pcm))
        except queue.Full:
            log(f"Abschrift Raum {raum.nummer}: whisper kommt nicht nach, Abschnitt verworfen")

    def _lauf(self):
        while True:
            raum, name, beginn, pcm = self.auftraege.get()
            try:
                text = self._whisper(pcm)
            except Exception as e:  # noqa: BLE001
                log(f"Abschrift: whisper {type(e).__name__}: {e}")
                continue
            if text:
                raum.zeile(name, beginn, text)

    @staticmethod
    def _whisper(pcm: bytes) -> str:
        wav = io.BytesIO()
        with wave.open(wav, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(pcm)
        grenze = uuid.uuid4().hex
        body = (f"--{grenze}\r\nContent-Disposition: form-data; name=\"audio_file\"; filename=\"abschnitt.wav\"\r\n"
                f"Content-Type: audio/wav\r\n\r\n").encode() + wav.getvalue() + f"\r\n--{grenze}--\r\n".encode()
        req = urllib.request.Request(
            f"{WHISPER_URL}/asr?task=transcribe&language={os.environ.get('WHISPER_LANGUAGE', 'de')}&output=json&encode=true&vad_filter=true",
            data=body, method="POST", headers={"Content-Type": f"multipart/form-data; boundary={grenze}"})
        with urllib.request.urlopen(req, timeout=300) as r:
            j = json.loads(r.read().decode("utf-8", "replace") or "{}")
        return " ".join(str(j.get("text") or "").split())


ABSCHRIFT_DIENST = Abschrift() if ABSCHRIFT else None


class Sprache:
    """Pegelgrenze mit Nachlauf: Abschnitt endet nach 0,8 s Stille, mindestens 0,5 s, höchstens 20 s"""
    RATE, VORLAUF, STILLE, MIN, MAX = 16000, 0.3, 0.8, 0.5, 20.0

    def __init__(self, raum: "Raum", t: "Teilnehmer"):
        self.raum, self.t = raum, t
        self.vor: list[bytes] = []
        self.puffer: list[bytes] = []
        self.dauer = self.still = 0.0
        self.beginn = 0.0
        self.aktiv = False

    def daten(self, pcm: bytes) -> None:
        s = np.frombuffer(pcm, dtype=np.int16)
        if not len(s) or self.t.wartet or not self.t.redet:
            return
        dauer = len(s) / self.RATE
        db = 20 * np.log10(max(1e-9, float(np.sqrt(np.mean(s.astype(np.float32) ** 2))) / 32768))
        laut = db > SPRICHT_DB
        if not self.aktiv:
            self.vor.append(pcm)
            while sum(len(x) for x in self.vor) > self.VORLAUF * self.RATE * 2:
                self.vor.pop(0)
            if laut:
                self.aktiv, self.puffer, self.dauer, self.still = True, list(self.vor), self.VORLAUF + dauer, 0.0
                self.beginn = time.time() - self.VORLAUF
                self.vor = []
            return
        self.puffer.append(pcm)
        self.dauer += dauer
        self.still = 0.0 if laut else self.still + dauer
        if self.still >= self.STILLE or self.dauer >= self.MAX:
            self.ende()

    def ende(self) -> None:
        if self.aktiv and self.dauer - self.still >= self.MIN and ABSCHRIFT_DIENST:
            ABSCHRIFT_DIENST.abgeben(self.raum, self.t.name, self.beginn, b"".join(self.puffer))
        self.aktiv, self.puffer, self.dauer, self.still = False, [], 0.0, 0.0


# ---------------------------------------------------------------- Ports

class Ports:
    def __init__(self):
        self.frei = list(range(RTP_VON - RTP_VON % 2, RTP_BIS - 3, 4))

    def nehmen(self) -> int:
        if not self.frei:
            raise RuntimeError("keine RTP-Ports frei")
        return self.frei.pop(0)

    def zurueck(self, p: int) -> None:
        self.frei.append(p)


PORTS = Ports()


def udp_socket(port: int) -> Gio.Socket:
    s = Gio.Socket.new(Gio.SocketFamily.IPV4, Gio.SocketType.DATAGRAM, Gio.SocketProtocol.UDP)
    s.bind(Gio.InetSocketAddress.new_from_string("0.0.0.0", port), True)
    return s


# ---------------------------------------------------------------- Teilnehmer und Raum

class Teilnehmer:
    zaehler = 0
    web = None                                  # Verbindung des Browsers (webinar.Verbindung)
    rolle = "praesentator"                      # im Webinar auch "zuhoerer"; "saal" = gemeinsames Bild der Browser
    redet = True                                # Stimme geht an die anderen
    kamera = True
    schirm = 0.0                                # seit wann der Bildschirm geteilt wird (nur Browser), 0 = nicht

    def __init__(self, invite: Nachricht, wahl: dict, medien: list[dict], raum: "Raum"):
        Teilnehmer.zaehler += 1
        self.id = str(Teilnehmer.zaehler)
        self.raum = raum
        self.name, self.nummer = anzeige(invite.h("from"))
        self.callid = invite.h("call-id")
        self.fern = invite.h("from")
        self.tag = secrets.token_hex(6)
        # Aus dem Haus oder von hier angerufen: Kamailio und Asterisk setzen die Kopfzeile, Geräten und Anrufern draußen
        # nehmen sie sie weg. Alle anderen warten, bis jemand sie hereinlässt.
        self.intern = invite.h("x-telrise-intern") == "1"
        self.wartet = not self.intern and raum.warteraum
        if raum.webinar and not (self.intern and self.nummer and raum.telefon_praesentator(self.nummer)):
            self.rolle, self.redet = "zuhoerer", False
        to = invite.h("to")
        self.lokal = to if ";tag=" in to else f"{to};tag={self.tag}"
        self.kontakt = uri_aus(invite.h("contact")) or uri_aus(invite.h("from"))
        self.routen = routen_aus(invite.alle("record-route"))
        self.quelle = invite.quelle
        self.cseq = 1
        self.sitzung = str(int(time.time()))
        self.sdp_version = 1
        self.wahl, self.medien = wahl, medien
        self.basis = PORTS.nehmen()
        self.aport, self.vport = self.basis, self.basis + 2
        self.asock, self.vsock = udp_socket(self.aport), udp_socket(self.vport)
        self._grund()

    def _grund(self) -> None:
        self.hinweis = None                         # Textzeile oben im eigenen Bild
        self.seit = time.time()
        self.zuletzt_gesprochen = 0.0
        self.zuletzt_ton = time.time()
        self.pegel = -100.0
        self.bild_da = False
        self.pfu = 0
        self.dtmf: list[tuple[int, float]] = []
        self.bestaetigt = False
        # GStreamer
        self.ain: list = []
        self.aout: list = []
        self.vin: list = []
        self.platz: list = []
        self.vout: list = []
        self.atee = self.mix = None
        self.btee = self.ptee = None                # Bild und Platzhalter dieses Teilnehmers, an alle Sichten
        self.sicht: list = []                      # eigenes Bild ohne Eigenbild: Compositor, Kodierer, hinaus
        self.comp = self.enc = None
        self.zweige: dict[str, dict] = {}          # Quelle id -> {"bild"|"platz": (tee-Pad dort, queue, comp-Pad hier)}
        self.sichtbar: tuple = ()
        self.letzter_key = 0.0
        self.ovl = None
        self.mischungen: dict[str, tuple] = {}      # andere id -> (tee-Pad dort, queue, Mixer-Pad hier)
        self.sprache = None

    @property
    def video(self) -> bool:
        return self.wahl["video"] is not None

    @property
    def sieht(self) -> bool:
        """bekommt ein eigenes Bild"""
        return self.video

    def schliessen(self) -> None:
        for s in (self.asock, self.vsock):
            try:
                s.close()
            except GLib.Error:
                pass
        PORTS.zurueck(self.basis)


class WebTeilnehmer(Teilnehmer):
    """Browser: Präsentator mit Bild und Ton oder Zuhörer mit Rederecht (nur Ton)"""

    def __init__(self, raum: "Raum", v: "webinar.Verbindung"):
        Teilnehmer.zaehler += 1
        self.id = str(Teilnehmer.zaehler)
        self.raum, self.web, self.name, self.nummer, self.callid = raum, v, v.name, "", ""
        self.rolle, self.redet = v.rolle, True
        self.intern, self.wartet = v.rolle == "praesentator", False
        self.wahl = {"audio": {"codec": "Browser", "richtung": "sendrecv", "dtmf": None},
                     "video": {"codec": "H264"} if v.rolle == "praesentator" else None}
        self.kamera = False
        self.asrc = self.vsrc = None
        self.pts = 0
        self._grund()

    def _jetzt(self) -> int:
        return self.raum.pipe.get_clock().get_time() - self.raum.pipe.get_base_time()

    def ton(self, pcm: bytes) -> None:
        """Über TCP kommt der Ton stoßweise: lückenlos stempeln, 80 ms Vorrat, was mehr als 200 ms voraus ist, verwerfen"""
        if self.asrc is None or len(pcm) % 2:
            return
        jetzt = self._jetzt()
        if self.pts < jetzt:
            self.pts = jetzt + 80 * Gst.MSECOND
        if self.pts > jetzt + 200 * Gst.MSECOND:
            return
        b = Gst.Buffer.new_wrapped(pcm)
        b.pts, b.duration = self.pts, len(pcm) // 2 * Gst.SECOND // 16000
        self.pts += b.duration
        self.asrc.emit("push-buffer", b)

    def bild(self, daten: bytes, schluessel: bool) -> None:
        if self.vsrc is None or not self.kamera:
            return
        b = Gst.Buffer.new_wrapped(daten)
        if not schluessel:
            b.set_flags(Gst.BufferFlags.DELTA_UNIT)
        self.vsrc.emit("push-buffer", b)

    def ton_hinaus(self, daten: bytes, _zeit: int) -> None:
        self.web.medien(webinar.TON, daten)

    def bild_hinaus(self, daten: bytes, schluessel: bool, _zeit: int) -> None:
        self.web.medien(webinar.SCHLUESSEL if schluessel else webinar.BILD, daten)

    def schliessen(self) -> None:
        pass


class Saal(WebTeilnehmer):
    """Gemeinsames Bild und gemeinsamer Ton aller Zuhörer im Browser; bringt selbst nichts ein"""

    def __init__(self, raum: "Raum"):
        Teilnehmer.zaehler += 1
        self.id = str(Teilnehmer.zaehler)
        self.raum, self.web, self.name, self.nummer, self.callid = raum, None, "Saal", "", ""
        self.rolle, self.redet, self.intern, self.wartet, self.kamera = "saal", False, False, False, False
        self.wahl = {"audio": {"codec": "Browser", "richtung": "recvonly", "dtmf": None}, "video": None}
        self.asrc = self.vsrc = None
        self._grund()

    @property
    def sieht(self) -> bool:
        return True

    def ton_hinaus(self, daten: bytes, zeit: int) -> None:
        a = self.raum.aufnahme
        if a is not None:
            a.ton(daten, zeit)
        self.raum.bruecke.web.an_zuhoerer(self.raum.nummer, self.raum.termin, webinar.TON, daten)

    def bild_hinaus(self, daten: bytes, schluessel: bool, zeit: int) -> None:
        a = self.raum.aufnahme
        if a is not None:
            a.bild(daten, schluessel, zeit)
        self.raum.bruecke.web.an_zuhoerer(self.raum.nummer, self.raum.termin, webinar.SCHLUESSEL if schluessel else webinar.BILD, daten)


def senke_web(fn) -> Gst.Element:
    """appsink, der jeden Puffer als (Bytes, Schlüsselbild, Laufzeit der Pipeline in ns) an fn gibt"""
    s = mk("appsink", emit_signals=True, sync=False, async_=False, drop=True, max_buffers=50)

    def neu(e):
        p = e.emit("pull-sample")
        b = p.get_buffer()
        fn(b.extract_dup(0, b.get_size()), not b.has_flags(Gst.BufferFlags.DELTA_UNIT), p.get_segment().to_running_time(Gst.Format.TIME, b.pts))
        return Gst.FlowReturn.OK
    s.connect("new-sample", neu)
    return s


class Aufnahme:
    """Bild und Ton des Saals als MP4. Eigene Pipeline, damit sie sauber abschließen kann, während der Raum abgebaut wird.
    Geschrieben wird in Stücken (<name>.mp4.teil, auch nach einem Absturz abspielbar), am Ende wird daraus eine normale MP4"""
    offen: list[threading.Thread] = []

    def __init__(self, nummer: str):
        AUFNAHMEN.mkdir(parents=True, exist_ok=True)
        self.ziel = AUFNAHMEN / f"{nummer}-{time.strftime('%Y-%m-%d_%H-%M-%S')}.mp4"
        self.teil = self.ziel.with_name(self.ziel.name + ".teil")
        self.start: int | None = None               # Laufzeit des ersten Schlüsselbilds = Anfang der Aufnahme
        self.lock = threading.Lock()
        self.zu = False
        self.pipe = Gst.Pipeline.new(f"aufnahme-{nummer}")
        self.vsrc = mk("appsrc", caps=Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"), format="time")
        self.asrc = mk("appsrc", caps=Gst.Caps.from_string(ROH16), format="time")
        mux = mk("mp4mux", fragment_duration=2000, fragment_mode="first-moov-then-finalise")
        bild = kette(self.pipe, [self.vsrc, mk("h264parse")])
        ton = kette(self.pipe, [self.asrc, mk("audioconvert"), mk("audioresample"), caps("audio/x-raw,rate=48000,channels=1"),
                                mk("avenc_aac", bitrate=96000), mk("aacparse")])
        kette(self.pipe, [mux, mk("filesink", location=str(self.teil))])
        for e in (bild[-1], ton[-1]):
            if not e.link(mux):
                raise RuntimeError("Aufnahme: MP4 nicht verbunden")
        self.pipe.set_state(Gst.State.PLAYING)

    def _hinein(self, src: Gst.Element, daten: bytes, zeit: int, schluessel: bool = True) -> None:
        b = Gst.Buffer.new_wrapped(daten)
        b.pts = b.dts = zeit - self.start
        if not schluessel:
            b.set_flags(Gst.BufferFlags.DELTA_UNIT)
        src.emit("push-buffer", b)

    def bild(self, daten: bytes, schluessel: bool, zeit: int) -> None:
        with self.lock:
            if self.zu or (self.start is None and not schluessel):
                return
            if self.start is None:
                self.start = zeit
            self._hinein(self.vsrc, daten, zeit, schluessel)

    def ton(self, daten: bytes, zeit: int) -> None:
        with self.lock:
            if not self.zu and self.start is not None and zeit >= self.start:
                self._hinein(self.asrc, daten, zeit)

    def fehler(self) -> str:
        m = self.pipe.get_bus().pop_filtered(Gst.MessageType.ERROR)
        return m.parse_error()[0].message if m else ""

    def beenden(self) -> None:
        """Abschließen im eigenen Faden, die Hauptschleife wartet nicht"""
        with self.lock:
            if self.zu:
                return
            self.zu = True

        def lauf():
            if self.start is not None:
                self.vsrc.emit("end-of-stream")
                self.asrc.emit("end-of-stream")
                m = self.pipe.get_bus().timed_pop_filtered(15 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
                if m is None or m.type == Gst.MessageType.ERROR:
                    log(f"Aufnahme {self.ziel.name}: nicht sauber abgeschlossen ({m.parse_error()[0].message if m else 'Zeitablauf'})")
            self.pipe.set_state(Gst.State.NULL)
            if self.start is None:
                self.teil.unlink(missing_ok=True)
            elif self.teil.exists():
                self.teil.rename(self.ziel)
                log(f"Aufnahme {self.ziel.name}: fertig, {self.ziel.stat().st_size // 1024 ** 2} MB")
        f = threading.Thread(target=lauf, name="aufnahme")
        Aufnahme.offen = [x for x in Aufnahme.offen if x.is_alive()] + [f]
        f.start()

    @staticmethod
    def aufraeumen() -> None:
        """Beim Start: Was ein Absturz übrig ließ, ist abspielbar und bekommt seinen Namen"""
        for p in AUFNAHMEN.glob("*.mp4.teil"):
            if p.stat().st_size > 10000:
                p.rename(p.with_suffix(""))
            else:
                p.unlink()


class Raum:
    def __init__(self, nummer: str, brueecke: "Bruecke"):
        self.nummer, self.bruecke = nummer, brueecke
        self.warteraum = brueecke.einstellung(nummer).get("warteraum", True)
        w = brueecke.einstellung(nummer).get("webinar")
        self.webinar: dict | None = w if isinstance(w, dict) else None      # gilt, bis der Raum leer ist
        self.termin = ""                            # welches Webinar läuft (webinar.py), bestimmt der erste Präsentator
        self.saal: Saal | None = None
        self.aufnahme: Aufnahme | None = None
        self.aufnahme_soll = bool(self.webinar) and self.webinar.get("aufnahme") is not False
        self.aufnahme_fehler = ""
        self.ohne_praesentator = 0.0
        self.teilnehmer: dict[str, Teilnehmer] = {}
        self.vorne: str | None = None
        self.beginn = time.time()
        self.zeilen: list[dict] = []
        self.letzte = 0.0                           # Beginn der spätesten Zeile der Abschrift
        self.datei = ABLAGE / f"{nummer}-{time.strftime('%Y-%m-%d_%H-%M-%S', time.localtime(self.beginn))}.txt"
        self.lock = threading.Lock()
        self.sichtbar: tuple = ()
        self.protokoll = 0.0                        # Zeit, seit der der KI-Bot mitschreibt (0 = nicht)
        self.protokoll_wunsch = False               # *3 am Telefon: telrise prüft und schaltet (POST …/protokoll)
        self.pipe = Gst.Pipeline.new(f"raum-{nummer}")
        bus = self.pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._bus)
        # Bild: je Teilnehmer mit Video eine eigene Sicht (aufnehmen), ohne sein Eigenbild
        self.pipe.set_state(Gst.State.PLAYING)
        self.takt = GLib.timeout_add(500, self._takt)
        log(f"Raum {nummer} eröffnet ({KODIERER}, höchstens {MAX_KACHELN} Kacheln)")

    # ---- mehrere Webinare im selben Raum
    def praesentiert(self) -> bool:
        return any(t.rolle == "praesentator" for t in self.teilnehmer.values())

    def termin_nehmen(self, termin: str) -> bool:
        """Webinar für diesen Präsentator; False, solange ein anderes läuft"""
        if termin == self.termin:
            return True
        if self.praesentiert():
            return False
        if self.saal is not None:                   # vom vorigen ist noch jemand am Telefon: Aufnahme und Abschrift trennen
            self.aufnahme_ende()
            with self.lock:
                self.beginn, self.letzte, self.aufnahme_fehler, self.ohne_praesentator = time.time(), 0.0, "", 0.0
                self.zeilen.clear()
                self.datei = ABLAGE / f"{self.nummer}-{time.strftime('%Y-%m-%d_%H-%M-%S', time.localtime(self.beginn))}.txt"
        self.termin = termin
        return True

    def telefon_praesentator(self, nummer: str) -> bool:
        """Anrufer aus dem Haus: Ist er in dem Webinar, das läuft oder das er meint, Präsentator?"""
        w = self.bruecke.einstellung(self.nummer).get("webinar") or self.webinar
        liste = {"": [str(p.get("nummer") or "") for p in w.get("praesentatoren") or []],
                 **{t["id"]: [n for p in t["praesentatoren"] for n in p["nummern"]] for t in w.get("termine") or []}}
        if self.praesentiert():
            return nummer in liste.get(self.termin, [])
        termin = (w.get("telefon") or {}).get(nummer, "")
        return nummer in liste.get(termin, []) and self.termin_nehmen(termin)

    # ---- Abschrift
    def zeile(self, name: str, beginn: float, text: str) -> None:
        z = {"zeit": beginn, "name": name, "text": text}
        with self.lock:
            self.zeilen.append(z)
            self.zeilen.sort(key=lambda x: x["zeit"])
            del self.zeilen[:-200]
            ABLAGE.mkdir(parents=True, exist_ok=True)
            with self.datei.with_suffix(".jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(z, ensure_ascii=False) + "\n")
            # whisper wird nicht in der Reihenfolge des Sprechens fertig: kommt etwas Früheres nach, den Text neu ordnen
            alt = beginn < self.letzte
            self.letzte = max(self.letzte, beginn)
            zeilen = sorted((json.loads(x) for x in self.datei.with_suffix(".jsonl").read_text("utf-8").splitlines()),
                            key=lambda x: x["zeit"]) if alt else [z]
            neu = alt or not self.datei.exists()
            with self.datei.open("w" if alt else "a", encoding="utf-8") as f:
                if neu:
                    f.write(f"{('Webinar ' + str(self.webinar.get('name') or '')).strip() if self.webinar else 'Videokonferenz'} {self.nummer}, Beginn {time.strftime('%d.%m.%Y %H:%M', time.localtime(self.beginn))}\n\n")
                for x in zeilen:
                    f.write(f"[{time.strftime('%H:%M:%S', time.localtime(x['zeit']))}] {x['name']}: {x['text']}\n")

    # ---- Teilnehmer
    def _ton_sip(self, t: Teilnehmer) -> list:
        """RTP herein bis zum tee; Liste, in der neue_pad weitere Elemente ablegt"""
        a = t.wahl["audio"]
        depay, dec, _enc, _pay, _rate = AUDIO[a["codec"]]
        # Ton herein: udpsrc -> Puffer -> nach Payload-Typ getrennt (Ton, DTMF, Rest verworfen) -> 16 kHz -> tee
        src = mk("udpsrc", f"asrc_{t.id}", caps=Gst.Caps.from_string("application/x-rtp,media=audio,clock-rate=8000"))
        src.set_property("socket", t.asock)
        src.set_property("close-socket", False)
        jb = mk("rtpjitterbuffer", latency=60, drop_on_latency=True)
        demux = mk("rtpptdemux")

        def pt_map(_el, pt, *_):
            if pt == a["pt"]:
                return Gst.Caps.from_string(f"application/x-rtp,media=audio,clock-rate=8000,encoding-name={a['codec']},payload={pt}")
            if pt == a["dtmf"]:
                return Gst.Caps.from_string(f"application/x-rtp,media=audio,clock-rate=8000,encoding-name=TELEPHONE-EVENT,payload={pt}")
            return None
        jb.connect("request-pt-map", pt_map)
        demux.connect("request-pt-map", pt_map)
        kette(self.pipe, [src, jb, demux])
        ton = kette(self.pipe, [mk(depay), mk(dec), mk("audioconvert"), mk("audioresample"), caps(ROH16),
                                mk("level", f"lvl_{t.id}", interval=100 * Gst.MSECOND, post_messages=True),
                                mk("tee", f"atee_{t.id}", allow_not_linked=True)])
        dtmf = kette(self.pipe, [mk("rtpdtmfdepay", f"dtmf_{t.id}"), mk("fakesink", sync=False, async_=False)]) \
            if a["dtmf"] is not None else []
        rest: list = []

        def neues_pad(_d, pad):
            m = re.match(r"src_(\d+)", pad.get_name())
            pt = int(m.group(1)) if m else -1
            if pt == a["pt"]:
                pad.link(ton[0].get_static_pad("sink"))
            elif dtmf and pt == a["dtmf"]:
                pad.link(dtmf[0].get_static_pad("sink"))
            else:
                f = mk("fakesink", sync=False, async_=False)
                self.pipe.add(f)
                f.sync_state_with_parent()
                pad.link(f.get_static_pad("sink"))
                rest.append(f)
        demux.connect("pad-added", neues_pad)
        t.atee = ton[-1]
        t.ain = [src, jb, demux, *ton, *dtmf]
        return rest

    def aufnehmen(self, t: Teilnehmer) -> None:
        if self.webinar and self.saal is None and t.rolle != "saal":
            self.saal = Saal(self)
            self.aufnehmen(self.saal)
        a = t.wahl["audio"]
        rest: list = []
        if t.rolle == "saal":
            pass
        elif t.web:
            t.asrc = mk("appsrc", caps=Gst.Caps.from_string(ROH16), is_live=True, format="time")
            t.ain = kette(self.pipe, [t.asrc, mk("audioconvert"), mk("level", f"lvl_{t.id}", interval=100 * Gst.MSECOND, post_messages=True),
                                      mk("tee", f"atee_{t.id}", allow_not_linked=True)])
            t.atee = t.ain[-1]
        else:
            rest = self._ton_sip(t)
        t._rest = rest
        if ABSCHRIFT_DIENST and t.atee is not None:
            senke = mk("appsink", emit_signals=True, sync=False, async_=False, drop=True, max_buffers=50)
            t.sprache = Sprache(self, t)

            def probe(s):
                buf = s.emit("pull-sample").get_buffer()
                t.sprache.daten(buf.extract_dup(0, buf.get_size()))
                return Gst.FlowReturn.OK
            senke.connect("new-sample", probe)
            q = mk("queue", leaky="downstream", max_size_time=2 * Gst.SECOND, max_size_buffers=0, max_size_bytes=0)
            kette(self.pipe, [q, senke])
            t.atee.request_pad_simple("src_%u").link(q.get_static_pad("sink"))
            t.ain += [q, senke]
        # Ton hinaus: eigene Mischung (alle anderen), Stille als Takt
        t.mix = mk("audiomixer", f"mix_{t.id}", ignore_inactive_pads=True, latency=40 * Gst.MSECOND,
                   output_buffer_duration=20 * Gst.MSECOND, start_time_selection="first")
        stille = kette(self.pipe, [mk("audiotestsrc", is_live=True, wave="silence", samplesperbuffer=320), caps(ROH16)])
        if a["codec"] == "Browser":
            hinaus = kette(self.pipe, [t.mix, caps(ROH16), senke_web(lambda d, _s, z: t.ton_hinaus(d, z))])
        else:
            _depay, _dec, enc, pay, rate = AUDIO[a["codec"]]
            hinaus = kette(self.pipe, [t.mix, caps(ROH16), mk("audioconvert"), mk("audioresample"),
                                       caps(f"audio/x-raw,format=S16LE,rate={rate},channels=1"), mk(enc),
                                       mk(pay, pt=a["pt"], min_ptime=20 * Gst.MSECOND, max_ptime=20 * Gst.MSECOND),
                                       mk("udpsink", f"asink_{t.id}", host=a["ip"], port=a["port"], sync=False, async_=False)])
            hinaus[-1].set_property("socket", t.asock)
            hinaus[-1].set_property("close-socket", False)
        stille[-1].link(t.mix)
        t.aout = [*stille, *hinaus]
        # Bild herein und Platzhalter mit Namen
        if t.video:
            v = t.wahl["video"]
            hevc = v.get("codec") == "H265"
            if t.web:
                t.vsrc = mk("appsrc", caps=Gst.Caps.from_string("video/x-h264,stream-format=byte-stream,alignment=au"),
                            is_live=True, do_timestamp=True, format="time", max_bytes=4_000_000)
                herein = [t.vsrc, mk("queue", leaky="downstream", max_size_buffers=30, max_size_time=0, max_size_bytes=0)]
            else:
                vsrc = mk("udpsrc", f"vsrc_{t.id}", caps=Gst.Caps.from_string(
                    f"application/x-rtp,media=video,clock-rate=90000,encoding-name={'H265' if hevc else 'H264'},payload={v['pt']}"))
                vsrc.set_property("socket", t.vsock)
                vsrc.set_property("close-socket", False)
                herein = [vsrc, mk("rtpjitterbuffer", latency=120, drop_on_latency=True), mk("rtph265depay" if hevc else "rtph264depay")]
            t.ovl = mk("textoverlay", text=t.name, valignment="bottom", halignment="left", font_desc="Sans Bold 20",
                       shaded_background=True)
            dekoder = mk("avdec_h265" if hevc else "avdec_h264", max_threads=2)
            t.vin = kette(self.pipe, [*herein, mk("h265parse" if hevc else "h264parse"), dekoder, mk("videoconvert"), t.ovl,
                                      mk("tee", f"btee_{t.id}", allow_not_linked=True)])
            dec_src = dekoder.get_static_pad("src")

            def erstes(_p, _i):
                if not t.bild_da and t.kamera:
                    t.bild_da = True
                    GLib.idle_add(self.anordnen, True)
                return Gst.PadProbeReturn.OK
            dec_src.add_probe(Gst.PadProbeType.BUFFER, erstes)
            t.btee = t.vin[-1]
        if t.rolle != "saal":
            t.platz = kette(self.pipe, [mk("videotestsrc", is_live=True, pattern="solid-color", foreground_color=0xff2b2f36),
                                        caps("video/x-raw,width=640,height=360,framerate=5/1"),
                                        mk("textoverlay", text=t.name, valignment="center", halignment="center", font_desc="Sans 30"),
                                        mk("tee", f"ptee_{t.id}", allow_not_linked=True)])
            t.ptee = t.platz[-1]
        # Bild hinaus: eigene Sicht (schwarzer Hintergrund treibt den Takt, Kacheln der anderen darüber), eigener Kodierer
        if t.sieht:
            v = t.wahl["video"] or {}
            t.comp = mk("compositor", f"comp_{t.id}", background="black", ignore_inactive_pads=True, latency=50 * Gst.MSECOND,
                        start_time_selection="first")
            hinten = kette(self.pipe, [mk("videotestsrc", is_live=True, pattern="black"),
                                       caps(f"video/x-raw,width={BREITE},height={HOEHE},framerate={BILDER}/1")])
            hevc = v.get("codec") == "H265"
            browser = a["codec"] == "Browser"
            if browser:
                vsink = senke_web(lambda d, s, z: t.bild_hinaus(d, s, z))
            else:
                vsink = mk("udpsink", f"vsink_{t.id}", host=v["ip"], port=v["port"], sync=False, async_=False)
                vsink.set_property("socket", t.vsock)
                vsink.set_property("close-socket", False)
            kodierer = encoder(f"enc_{t.id}", v.get("codec", "H264"))
            t.hinweis = mk("textoverlay", text="", silent=True, valignment="top", halignment="center", font_desc="Sans Bold 22",
                           shaded_background=True)
            if browser:
                packer = [mk("h264parse", config_interval=-1), caps(H264_CAPS)]
            elif hevc:
                packer = [mk("h265parse", config_interval=-1), caps(H265_CAPS),
                          mk("queue", leaky="downstream", max_size_buffers=60, max_size_time=0, max_size_bytes=0),
                          mk("rtph265pay", pt=v["pt"], config_interval=-1, mtu=1200, aggregate_mode="zero-latency")]
            else:
                packer = [mk("h264parse", config_interval=-1), caps(H264_CAPS),
                          mk("queue", leaky="downstream", max_size_buffers=60, max_size_time=0, max_size_bytes=0),
                          mk("rtph264pay", pt=v["pt"], config_interval=-1, mtu=1200, aggregate_mode="zero-latency")]
            hinaus_b = kette(self.pipe, [t.comp, caps(f"video/x-raw,width={BREITE},height={HOEHE},framerate={BILDER}/1"),
                                         t.hinweis, mk("videoconvert"), *kodierer, *packer, vsink])
            p = t.comp.request_pad_simple("sink_%u")
            p.set_property("zorder", 0)
            hinten[-1].get_static_pad("src").link(p)
            t.enc = kodierer[-1]
            t.sicht = [*hinten, *hinaus_b]
        # Mischungen und Bilder mit den anderen
        self.teilnehmer[t.id] = t
        self._zeigen(t, t)
        if not t.wartet:
            self._verbinden(t)
        starten([*t.aout, *t.ain, *t.vin, *t.platz, *t.sicht, *rest])
        self._zweige_starten()
        self.anordnen(True)
        self.schluesselbild()
        log(f"Raum {self.nummer}: {t.name} ({t.nummer}) {'wartet auf Einlass' if t.wartet else 'dabei'}, "
            f"{('mit Bild ' + t.wahl['video'].get('codec', 'H264')) if t.video else 'ohne Bild'}, {a['codec']}, {len(self.teilnehmer)} Teilnehmer")
        self._hinweise()
        if t.wartet:
            self.signal([o for o in self.teilnehmer.values() if o.intern])

    def _verbinden(self, t: Teilnehmer) -> None:
        """Ton und Bild mit allen anderen, die nicht warten"""
        for o in self.teilnehmer.values():
            if o is not t and not o.wartet:
                self._mischen(o, t)
                self._mischen(t, o)
                self._zeigen(t, o)
                self._zeigen(o, t)

    def _zweige_starten(self) -> None:
        """Neue Zweige starten und erst dann an den laufenden tee hängen: Trifft ein Puffer auf eine queue, die noch nicht läuft, gibt
        sie FLUSHING zurück, und die Quelle dahinter (appsrc) hört für immer auf. Ton und Bild des Sprechenden wären dann weg."""
        for o in self.teilnehmer.values():
            for tp, q, _p in [*o.mischungen.values(), *(x for z in o.zweige.values() for x in z.values())]:
                q.sync_state_with_parent()
                if not tp.is_linked():
                    tp.link(q.get_static_pad("sink"))

    # ---- Warteraum
    def hereinlassen(self, tid: str | None = None) -> int:
        """Einen Wartenden zuschalten, ohne tid alle"""
        dran = [t for t in self.teilnehmer.values() if t.wartet and (tid is None or t.id == tid)]
        for t in dran:
            t.wartet = False
            self._verbinden(t)
            self._zweige_starten()
            t.zuletzt_ton = time.time()
            log(f"Raum {self.nummer}: {t.name} hereingelassen")
        if dran:
            self.anordnen(True)
            self.schluesselbild()
            self._hinweise()
            self.signal(dran)
        return len(dran)

    def _hinweise(self) -> None:
        """Zeile oben im Bild: wer wartet (für Leute aus dem Haus) bzw. dass man selbst wartet, und das Protokoll"""
        warten = [t.name for t in self.teilnehmer.values() if t.wartet]
        for t in self.teilnehmer.values():
            if t.hinweis is None:
                continue
            teile = []
            if t.wartet:
                teile.append("Bitte warten, Sie werden gleich zugeschaltet")
            else:
                if warten and t.intern:
                    teile.append(f"Wartet: {', '.join(warten)[:80]}   *2 = hereinlassen")
                if self.protokoll:
                    teile.append("KI-Protokoll läuft")
                if self.aufnahme and t is not self.saal and not t.web:   # Browser zeigen es neben dem Bild; der Saal ist die Aufnahme
                    teile.append("Aufnahme läuft")
            t.hinweis.set_property("text", "   |   ".join(teile))
            t.hinweis.set_property("silent", not teile)

    def protokoll_setzen(self, an: bool, ansage: bytes) -> str:
        """KI-Bot an oder aus; an erst nach der Ansage für alle. Fehlertext oder leer"""
        self.protokoll_wunsch = False
        if an and ABSCHRIFT_DIENST is None:
            return "Die Brücke hat keine Abschrift (Modul Abschrift)."
        if an and not self.protokoll:
            dauer = self.ansagen(ansage)

            def ab():
                self.protokoll = time.time()
                self._hinweise()
                log(f"Raum {self.nummer}: KI-Protokoll läuft")
                return False
            GLib.timeout_add(int(dauer * 1000) + 300, ab)
        elif not an and self.protokoll:
            self.protokoll = 0.0
            self._hinweise()
            log(f"Raum {self.nummer}: KI-Protokoll beendet")
        return ""

    def ansagen(self, wav: bytes) -> float:
        """WAV (PCM 16 bit mono) allen vorspielen, die nicht warten; Dauer in Sekunden"""
        with wave.open(io.BytesIO(wav)) as w:
            if w.getsampwidth() != 2 or w.getnchannels() != 1:
                raise ValueError("Ansage: 16 bit mono erwartet")
            rate, pcm = w.getframerate(), w.readframes(w.getnframes())
        wege = []
        for t in self.teilnehmer.values():
            if t.wartet:
                continue
            src = mk("appsrc", caps=Gst.Caps.from_string(f"audio/x-raw,format=S16LE,rate={rate},channels=1,layout=interleaved"),
                     is_live=True, do_timestamp=True, format="time")
            z = kette(self.pipe, [src, mk("audioconvert"), mk("audioresample"), caps(ROH16),
                                  mk("queue", leaky="downstream", max_size_time=200 * Gst.MSECOND, max_size_buffers=0, max_size_bytes=0)])
            pad = t.mix.request_pad_simple("sink_%u")
            z[-1].get_static_pad("src").link(pad)
            starten(z)
            wege.append((t, src, z, pad))
        stueck, stand = rate // 50 * 2, {"pos": 0}

        def takt():
            teil = pcm[stand["pos"]:stand["pos"] + stueck]
            stand["pos"] += stueck
            if teil:
                for t, src, _z, _p in wege:
                    if t.id in self.teilnehmer:
                        src.emit("push-buffer", Gst.Buffer.new_wrapped(teil))
                return True
            for t, _src, z, pad in wege:
                if t.id in self.teilnehmer:
                    t.mix.release_request_pad(pad)
                weg(self.pipe, z)
            return False
        GLib.timeout_add(20, takt)
        return len(pcm) / 2 / rate

    def signal(self, wer: list[Teilnehmer]) -> None:
        """kurzer Ton bei diesen Teilnehmern (jemand wartet, hereingelassen)"""
        for t in wer:
            q = t.aout[0]
            q.set_property("freq", 660.0)
            q.set_property("volume", 0.12)
            Gst.util_set_object_arg(q, "wave", "sine")

        def aus():
            for t in wer:
                if t.id in self.teilnehmer:
                    Gst.util_set_object_arg(t.aout[0], "wave", "silence")
            return False
        GLib.timeout_add(350, aus)

    def rede(self, t: Teilnehmer, an: bool) -> None:
        """Zuhörer am Telefon oder in der App das Wort geben oder entziehen (Browser: Bruecke.web_rede)"""
        if t.redet == an or t.wartet:
            return
        t.redet = an
        for o in self.teilnehmer.values():
            if o is t or o.wartet:
                continue
            if an:
                self._mischen(t, o)
            elif t.id in o.mischungen:
                tp, q, mp = o.mischungen.pop(t.id)
                o.mix.release_request_pad(mp)
                tee_trennen(self.pipe, t.atee, tp, [q])
        self._zweige_starten()
        log(f"Raum {self.nummer}: {t.name} {'hat das Wort' if an else 'ist wieder stumm'}")

    def _mischen(self, von: Teilnehmer, zu: Teilnehmer) -> None:
        """Stimme von 'von' in die Mischung von 'zu'"""
        if not von.redet or von.atee is None or von.id in zu.mischungen:
            return
        q = mk("queue", leaky="downstream", max_size_time=200 * Gst.MSECOND, max_size_buffers=0, max_size_bytes=0)
        self.pipe.add(q)
        tp = von.atee.request_pad_simple("src_%u")
        mp = zu.mix.request_pad_simple("sink_%u")
        q.get_static_pad("src").link(mp)          # an den tee erst in _zweige_starten
        zu.mischungen[von.id] = (tp, q, mp)

    def _zeigen(self, von: Teilnehmer, zu: Teilnehmer) -> None:
        """Bild und Platzhalter von 'von' in die Sicht von 'zu'"""
        if zu.comp is None or (von is not zu and von.rolle != "praesentator"):
            return
        zweig = {}
        for art, tee, z in (("bild", von.btee, 2), ("platz", von.ptee, 1)):
            if tee is None:
                continue
            q = mk("queue", leaky="downstream", max_size_buffers=2, max_size_time=0, max_size_bytes=0)
            self.pipe.add(q)
            tp = tee.request_pad_simple("src_%u")
            cp = zu.comp.request_pad_simple("sink_%u")
            cp.set_property("zorder", z)
            cp.set_property("alpha", 0.0)
            q.get_static_pad("src").link(cp)      # an den tee erst in _zweige_starten
            zweig[art] = (tp, q, cp)
        zu.zweige[von.id] = zweig
        zu.sichtbar = ()

    def entfernen(self, t: Teilnehmer) -> None:
        if self.teilnehmer.pop(t.id, None) is None:
            return
        if t.sprache:
            t.sprache.ende()
        if self.vorne == t.id:
            self.vorne = None
        # eigene Stimme bei den anderen: Quelle (unser tee) hält an, dann queue und Mixer-Pad dort weg
        # Zuerst die Eingänge an Mischern und Bild freigeben: ein Faden, der dort wartet, kommt damit frei
        for o in self.teilnehmer.values():
            eintrag = o.mischungen.pop(t.id, None)
            if eintrag:
                _tp, q, mp = eintrag
                o.mix.release_request_pad(mp)
                weg(self.pipe, [q])
        # eigenes Bild in den Sichten der anderen: dort Compositor-Pad frei, queue weg (unser tee geht mit t.vin)
        for o in self.teilnehmer.values():
            for _tp, q, cp in o.zweige.pop(t.id, {}).values():
                o.comp.release_request_pad(cp)
                weg(self.pipe, [q])
            o.sichtbar = ()
        weg(self.pipe, t.ain + getattr(t, "_rest", []))
        # Stimmen der anderen in unserer Mischung: an deren tee im Leerlauf lösen
        for oid, (tp, q, _mp) in t.mischungen.items():
            o = self.teilnehmer.get(oid)
            if o is not None:
                tee_trennen(self.pipe, o.atee, tp, [q])
            else:
                weg(self.pipe, [q])
        t.mischungen.clear()
        weg(self.pipe, t.aout)
        # Bilder der anderen in unserer Sicht: Compositor-Pad frei, an deren tee im Leerlauf lösen
        for oid, zweig in t.zweige.items():
            o = self.teilnehmer.get(oid)
            for art, (tp, q, cp) in zweig.items():
                t.comp.release_request_pad(cp)
                tee = (o.btee if art == "bild" else o.ptee) if o is not None else None
                if tee is not None:
                    tee_trennen(self.pipe, tee, tp, [q])
                else:
                    weg(self.pipe, [q])
        t.zweige.clear()
        weg(self.pipe, t.vin + t.platz + t.sicht)
        GLib.timeout_add(2000, lambda: (t.schliessen(), False)[1])
        log(f"Raum {self.nummer}: {t.name} gegangen, {len(self.teilnehmer)} bleiben")
        self._hinweise()
        if t is self.saal:
            self.saal = None
        if self.webinar and t.rolle == "praesentator" and not any(o.rolle == "praesentator" for o in self.teilnehmer.values()):
            self.bruecke.wort_entziehen(self)          # ohne Präsentator spricht niemand
        if any(o is not self.saal for o in self.teilnehmer.values()):
            self.anordnen(True)
        elif self.saal is not None:
            self.entfernen(self.saal)
        elif not self.teilnehmer and self.bruecke.raeume.get(self.nummer) is self:
            self.schliessen()

    def _aufnahme_takt(self, jetzt: float) -> None:
        """Aufnahme, solange ein Präsentator da ist; 60 s Geduld, falls seine Verbindung nur kurz weg ist"""
        a = self.aufnahme
        if a is None:
            if not self.aufnahme_soll or self.aufnahme_fehler or self.saal is None \
                    or not any(t.rolle == "praesentator" and not t.wartet for t in self.teilnehmer.values()):
                return
            try:
                AUFNAHMEN.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(AUFNAHMEN).free < PLATZ_START:
                    raise OSError("zu wenig Platz auf der Platte")
                self.aufnahme = Aufnahme(self.nummer)
                self.ohne_praesentator = 0.0
                log(f"Raum {self.nummer}: Aufnahme {self.aufnahme.ziel.name} läuft")
            except Exception as e:  # noqa: BLE001 - das Webinar geht auch ohne Aufnahme weiter
                self.aufnahme_fehler = str(e)
                log(f"Raum {self.nummer}: keine Aufnahme: {e}")
            self._hinweise()
            self.schluesselbild(self.saal)
            return
        fehler = a.fehler() or ("zu wenig Platz auf der Platte" if shutil.disk_usage(AUFNAHMEN).free < PLATZ_ENDE else "")
        if fehler:
            self.aufnahme_fehler = fehler
            log(f"Raum {self.nummer}: Aufnahme abgebrochen: {fehler}")
        if any(t.rolle == "praesentator" for t in self.teilnehmer.values()):
            self.ohne_praesentator = 0.0
        else:
            self.ohne_praesentator = self.ohne_praesentator or jetzt
        if fehler or (self.ohne_praesentator and jetzt - self.ohne_praesentator > 60):
            self.aufnahme_ende()
            self._hinweise()

    def aufnahme_ende(self) -> None:
        a, self.aufnahme = self.aufnahme, None
        if a is not None:
            a.beenden()

    def schliessen(self) -> None:
        self.aufnahme_ende()
        GLib.source_remove(self.takt)
        self.pipe.get_bus().remove_signal_watch()
        pipe = self.pipe                        # Anhalten im eigenen Faden, die Hauptschleife bleibt frei (siehe weg)
        threading.Thread(target=lambda: pipe.set_state(Gst.State.NULL), daemon=True, name="abbau").start()
        self.bruecke.raeume.pop(self.nummer, None)
        log(f"Raum {self.nummer} geschlossen")

    # ---- Bild
    def schluesselbild(self, nur: "Teilnehmer | None" = None) -> None:
        """Schlüsselbild in der Sicht eines Teilnehmers (Anforderung von ihm) oder in allen"""
        jetzt = time.monotonic()
        for t in ([nur] if nur is not None else list(self.teilnehmer.values())):
            if t.enc is None or jetzt - t.letzter_key < 1.0:
                continue
            t.letzter_key = jetzt
            ev = GstVideo.video_event_new_upstream_force_key_unit(Gst.CLOCK_TIME_NONE, True, 0)
            t.enc.get_static_pad("src").send_event(ev)

    def anordnen(self, immer: bool = False) -> bool:
        alle = list(self.teilnehmer.values())             # Reihenfolge des Eintritts
        for sicht in alle:
            if sicht.comp is not None:
                self._anordnen(sicht, [t for t in alle if t is not sicht and t.rolle == "praesentator" and not t.wartet and not sicht.wartet] or [sicht], immer)
        return False

    def _anordnen(self, sicht: Teilnehmer, alle: list[Teilnehmer], immer: bool) -> None:
        """Kacheln in der Sicht eines Teilnehmers: alle anderen, das Eigenbild nur, solange er allein ist"""
        rechtecke: dict[str, tuple] = {}
        vorne = self.teilnehmer.get(self.vorne) if self.vorne else None
        if vorne is not None and vorne not in alle:
            vorne = None
        geteilt = [t for t in alle if t.schirm]
        if geteilt:                              # geteilter Bildschirm geht vor, der zuletzt begonnene; daneben nur, wer Bild schickt
            vorne = max(geteilt, key=lambda t: t.schirm)
            alle = [t for t in alle if t is vorne or t.bild_da]
        if vorne:
            andere = sorted((t for t in alle if t is not vorne), key=lambda t: -t.zuletzt_gesprochen)[:5]
            gross_h = HOEHE * 4 // 5 if andere else HOEHE
            rechtecke[vorne.id] = (0, 0, BREITE, gross_h)
            if andere:
                h = HOEHE - gross_h
                w = min(BREITE // len(andere), h * 16 // 9)
                x0 = (BREITE - w * len(andere)) // 2
                for i, t in enumerate(andere):
                    rechtecke[t.id] = (x0 + i * w, gross_h, w, h)
        else:
            if len(alle) > MAX_KACHELN:      # nur die zuletzt Sprechenden, in fester Reihenfolge
                oben = set(t.id for t in sorted(alle, key=lambda t: (-t.zuletzt_gesprochen, int(t.id)))[:MAX_KACHELN])
                zeigen = [t for t in alle if t.id in oben]
            else:
                zeigen = alle
            n = len(zeigen)
            spalten = 1 if n == 1 else 2 if n <= 4 else 3 if n <= 9 else 4
            zeilen = -(-n // spalten)
            w, h = BREITE // spalten, HOEHE // zeilen
            for i, t in enumerate(zeigen):
                r, s = divmod(i, spalten)
                rest = n - r * spalten                   # letzte Zeile mittig
                x0 = (BREITE - min(rest, spalten) * w) // 2 if rest < spalten else 0
                rechtecke[t.id] = (x0 + s * w, r * h, w, h)
        stand = tuple(sorted((k, v, self.teilnehmer[k].bild_da) for k, v in rechtecke.items()))
        if stand == sicht.sichtbar and not immer:
            return
        sicht.sichtbar = stand
        for tid, zweig in sicht.zweige.items():
            quelle = self.teilnehmer.get(tid)
            if quelle is None:
                continue
            r = rechtecke.get(tid)
            for art, (_tp, _q, pad) in zweig.items():
                zeigen = r is not None and (art == "bild") == quelle.bild_da       # sonst bliebe nach dem Abschalten das letzte Bild stehen
                x, y, w, h = r if r else (0, 0, 2, 2)
                pad.set_property("xpos", x + 2)
                pad.set_property("ypos", y + 2)
                pad.set_property("width", max(2, w - 4))
                pad.set_property("height", max(2, h - 4))
                pad.set_property("alpha", 1.0 if zeigen else 0.0)
                Gst.util_set_object_arg(pad, "sizing-policy", "keep-aspect-ratio")

    def _takt(self) -> bool:
        jetzt = time.time()
        for t in list(self.teilnehmer.values()):
            if t.ovl is not None:
                t.ovl.set_property("color", 0xffffd24a if jetzt - t.zuletzt_gesprochen < 1.0 else 0xffffffff)
            if t.video and not t.bild_da and t.pfu < 8 and jetzt - t.seit > t.pfu * 2:
                t.pfu += 1
                self.bruecke.bild_anfordern(t)
            ruhig = t.wahl["audio"]["richtung"] in ("inactive", "recvonly")
            if t.wartet and jetzt - t.seit > WARTEN_HOECHSTENS:
                log(f"Raum {self.nummer}: {t.name} wartete {WARTEN_HOECHSTENS // 60} min, beendet")
                self.bruecke.beenden(t)
            elif not ruhig and not t.web and jetzt - t.zuletzt_ton > 120:
                log(f"Raum {self.nummer}: von {t.name} kommt seit 120 s kein Ton, beendet")
                self.bruecke.beenden(t)
        self._aufnahme_takt(jetzt)
        self.anordnen()
        return True

    def _bus(self, _bus, msg) -> None:
        if msg.type == Gst.MessageType.ELEMENT:
            s = msg.get_structure()
            name = msg.src.get_name() if msg.src else ""
            if s.get_name() == "level" and name.startswith("lvl_"):
                t = self.teilnehmer.get(name[4:])
                if t:
                    rms = s.get_value("rms")
                    t.pegel = float(rms[0]) if rms else -100.0
                    t.zuletzt_ton = time.time()
                    if t.pegel > SPRICHT_DB:
                        t.zuletzt_gesprochen = time.time()
            elif s.get_name() == "dtmf-event" and name.startswith("dtmf_"):
                t = self.teilnehmer.get(name[5:])
                if t:
                    self._dtmf(t, s.get_value("number"))
        elif msg.type == Gst.MessageType.ERROR:
            err, info = msg.parse_error()
            log(f"Raum {self.nummer}: Fehler in {msg.src.get_name() if msg.src else '?'}: {err.message} ({info})")
        elif msg.type == Gst.MessageType.WARNING:
            err, _ = msg.parse_warning()
            log(f"Raum {self.nummer}: Warnung {msg.src.get_name() if msg.src else '?'}: {err.message}")

    def _dtmf(self, t: Teilnehmer, nummer: int) -> None:
        jetzt = time.monotonic()
        if t.dtmf and t.dtmf[-1][0] == nummer and jetzt - t.dtmf[-1][1] < 0.3:
            return
        t.dtmf.append((nummer, jetzt))
        del t.dtmf[:-2]
        if len(t.dtmf) == 2 and t.dtmf[0][0] == 10 and jetzt - t.dtmf[0][1] < 3:
            if t.wartet or t.rolle != "praesentator":
                return
            if nummer == 2 and t.intern:
                self.hereinlassen()
            elif nummer == 3 and t.intern:
                self.protokoll_wunsch = True
            elif nummer == 1:
                self.nach_vorn(t.id)
            elif nummer == 0:
                self.nach_vorn(None)

    def nach_vorn(self, tid: str | None) -> None:
        self.vorne = tid if tid in self.teilnehmer and not self.teilnehmer[tid].wartet else None
        log(f"Raum {self.nummer}: {'vorn ' + self.teilnehmer[tid].name if self.vorne else 'Raster'}")
        self.anordnen(True)
        self.schluesselbild()

    def status(self) -> dict:
        jetzt = time.time()
        return {"nummer": self.nummer, "protokoll": self.protokoll, "protokoll_wunsch": self.protokoll_wunsch, "seit": self.beginn, "vorne": self.vorne, "datei": self.datei.name,
                "teilnehmer": [{"id": t.id, "name": t.name, "nummer": t.nummer, "video": t.video, "bild": t.bild_da, "wartet": t.wartet, "intern": t.intern,
                                "rolle": t.rolle, "redet": t.redet, "browser": t.web is not None, "codec": t.wahl["audio"]["codec"], "spricht": jetzt - t.zuletzt_gesprochen < 1.0,
                                "sichtbar": any(k == t.id for o in self.teilnehmer.values() for k, _r, _b in o.sichtbar), "seit": t.seit}
                               for t in self.teilnehmer.values() if t is not self.saal],
                "webinar": self.webinar is not None, "aufnahme": self.aufnahme is not None, "aufnahme_fehler": self.aufnahme_fehler, "zuhoerer_browser": sum(v.rolle == "zuhoerer" and v.termin == self.termin for v in self.bruecke.web.alle(self.nummer)),
                "abschrift": self.zeilen[-30:]}


# ---------------------------------------------------------------- SIP-Seite

class Bruecke:
    def __init__(self):
        self.raeume: dict[str, Raum] = {}
        self.einstellungen: dict[str, dict] = {}   # Raumnummer -> {"warteraum": bool}, schickt telrise (POST /einstellungen)
        self.dialoge: dict[str, Teilnehmer] = {}
        self.offen: dict[str, int] = {}            # branch -> GLib-Zeitgeber unserer Anfragen
        self.ok_wdh: dict[str, int] = {}           # Call-ID -> Zeitgeber für 200 auf INVITE bis ACK
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("0.0.0.0", SIP_PORT))
        GLib.io_add_watch(self.sock.fileno(), GLib.IO_IN, self._lesen)
        self.web_stand: dict[tuple, str] = {}         # (Raum, Termin)
        self.web = webinar.Dienst(self, lambda fn: GLib.idle_add(lambda: (fn(), False)[1]), WEB_PORT, WEB_HOECHSTENS, log)
        GLib.timeout_add(1000, self._web_takt)
        log(f"SIP auf {MEINE_IP}:{SIP_PORT}, Kodierer {KODIERER}{' mit H.265' if H265_HW else ''}, {kerne()} Kerne, höchstens {MAX_KACHELN} Kacheln, "
            f"Abschrift {'an' if ABSCHRIFT_DIENST else 'aus'}")

    def einstellung(self, nummer: str) -> dict:
        return self.einstellungen.get(nummer) or {}

    # ---- Webinar im Browser (Aufrufe aus webinar.Dienst, immer im Hauptfaden)
    def web_kommt(self, v: "webinar.Verbindung") -> None:
        if v.zu:
            return
        self.web_stand.pop((v.nummer, v.termin), None)
        if v.rolle == "praesentator":
            self._web_teilnehmer(v)
        else:
            raum = self.raeume.get(v.nummer)
            if raum is not None and raum.saal is not None and raum.termin == v.termin:
                raum.schluesselbild(raum.saal)

    def _web_teilnehmer(self, v: "webinar.Verbindung") -> None:
        raum = self.raeume.get(v.nummer)
        if raum is not None and len(raum.teilnehmer) >= MAX_TEILNEHMER:
            v.schliessen("voll")
            return
        try:
            if raum is None:
                raum = self.raeume[v.nummer] = Raum(v.nummer, self)
            if v.rolle == "praesentator" and not raum.termin_nehmen(v.termin):
                v.schliessen("belegt")
                return
            t = WebTeilnehmer(raum, v)
            raum.aufnehmen(t)
            v.t = t
        except Exception as e:  # noqa: BLE001
            log(f"Raum {v.nummer}: Browser nicht aufgenommen: {type(e).__name__}: {e}")
            v.schliessen("fehler")

    def web_geht(self, v: "webinar.Verbindung") -> None:
        t, v.t = v.t, None
        if t is not None:
            t.raum.entfernen(t)

    def web_kamera(self, v: "webinar.Verbindung", an: bool, schirm: bool = False) -> None:
        t = v.t
        schirm = an and schirm
        if t is None or (t.kamera, bool(t.schirm)) == (an, schirm):
            return
        if t.kamera != an:
            t.kamera, t.pfu = an, 0
            if not an:
                t.bild_da = False
        if bool(t.schirm) != schirm:
            t.schirm = time.time() if schirm else 0.0
            if t.ovl is not None:
                t.ovl.set_property("text", "" if schirm else t.name)      # der Name verdeckte sonst eine Ecke des Bildschirms
        t.raum.anordnen(True)

    def web_rede(self, nummer: str, wer: str, an: bool) -> None:
        """wer = Kennung eines Browsers (w…) oder eines Teilnehmers am Telefon"""
        raum = self.raeume.get(nummer)
        if raum is None or not raum.webinar:
            return
        v = next((x for x in self.web.alle(nummer) if x.id == wer and x.rolle == "zuhoerer" and x.termin == raum.termin and not x.zu), None)
        if v is not None:
            v.hand = False
            if an and v.t is None:
                self._web_teilnehmer(v)
            elif not an:
                self.web_geht(v)
            v.json(typ="rede", an=v.t is not None)
            return
        t = raum.teilnehmer.get(wer)
        if t is not None and t.rolle == "zuhoerer" and not t.web:
            raum.rede(t, an)

    def wort_entziehen(self, raum: Raum) -> None:
        for t in list(raum.teilnehmer.values()):
            if t.rolle == "zuhoerer" and t.redet:
                self.web_rede(raum.nummer, t.web.id if t.web else t.id, False)

    def web_pruefen(self) -> None:
        """Nach neuen Einstellungen: Browser, deren Link nicht mehr gilt, hinaus. Ist der andere Server aktiv, ziehen Wartende dorthin
        um: Ohne Grund geschlossen, verbindet sich die Seite nach 3 s neu."""
        for nr in list(self.web.verbindungen):
            for v in self.web.alle(nr):
                w = self.web.finden(v.code)
                if w is None or w[:2] != (v.nummer, v.rolle) or w[3] != v.termin:
                    v.schliessen("code")
                elif self.web.weiter and nr not in self.raeume:
                    v.schliessen()

    def _web_takt(self) -> bool:
        """Jede Sekunde: Stand an die Browser, wenn er sich geändert hat; Schlüsselbild für alle, die darauf warten"""
        gruppen: dict[tuple, list] = {}
        for nr in list(self.web.verbindungen):
            for v in self.web.alle(nr):
                gruppen.setdefault((nr, v.termin), []).append(v)
        for k in {*self.web_stand, *list(self.web.chat)} - set(gruppen):
            self.web_stand.pop(k, None)
            if k[0] not in self.raeume or self.raeume[k[0]].termin != k[1]:
                self.web.chat_leeren(*k)
        for (nr, termin), vs in gruppen.items():
            raum = self.raeume.get(nr)
            if raum is not None and raum.termin != termin:
                raum = None                              # dort läuft ein anderes Webinar
            laeuft = raum is not None and raum.saal is not None and any(t.rolle == "praesentator" for t in raum.teilnehmer.values())
            tel = [t for t in raum.teilnehmer.values() if t.web is None and t is not raum.saal and not t.wartet] if raum else []
            zuhoerer = [{"id": v.id, "name": v.name, "hand": v.hand, "redet": v.t is not None} for v in vs if v.rolle == "zuhoerer"]
            zuhoerer += [{"id": t.id, "name": t.name, "hand": False, "redet": t.redet} for t in tel if t.rolle == "zuhoerer"]
            stand = {"typ": "stand", "laeuft": laeuft, "anzahl": len(zuhoerer), "aufnahme": bool(raum and raum.aufnahme),
                     "mitschrift": laeuft and ABSCHRIFT_DIENST is not None,
                     "praesentatoren": [v.name for v in vs if v.rolle == "praesentator"] + [t.name for t in tel if t.rolle == "praesentator"]}
            alles = json.dumps([stand, zuhoerer, bool(raum and raum.aufnahme_fehler)])
            if alles != self.web_stand.get((nr, termin)):
                self.web_stand[(nr, termin)] = alles
                for v in vs:
                    v.json(**stand, **({"zuhoerer": zuhoerer, "aufnahme_fehler": bool(raum and raum.aufnahme_fehler)} if v.rolle == "praesentator" else {}))
            if laeuft and any(v.rolle == "zuhoerer" and v.warte_schluessel for v in vs):
                raum.schluesselbild(raum.saal)
            for v in vs:
                if v.rolle == "praesentator" and v.t is not None and v.warte_schluessel:
                    v.t.raum.schluesselbild(v.t)
        return True

    def senden(self, text: str, ziel: tuple[str, int]) -> None:
        try:
            self.sock.sendto(text.encode("utf-8"), ziel)
        except OSError as e:
            log(f"SIP an {ziel}: {e}")

    def _lesen(self, _fd, _cond) -> bool:
        try:
            roh, quelle = self.sock.recvfrom(65535)
        except OSError:
            return True
        if not roh.strip():
            return True                                  # Keepalive
        if SIP_ERLAUBT and quelle[0] not in SIP_ERLAUBT:
            return True
        try:
            m = Nachricht(roh, quelle)
            if m.antwort:
                self._antwort_erhalten(m)
            else:
                self._anfrage(m)
        except Exception as e:  # noqa: BLE001
            log(f"SIP von {quelle[0]}: {type(e).__name__}: {e}")
        return True

    def antworten(self, req: Nachricht, code: int, grund: str, extra: list[str] = (), body: str = "",
                  to_tag: str | None = None) -> str:
        to = req.h("to")
        if to_tag and ";tag=" not in to:
            to = f"{to};tag={to_tag}"
        z = [f"SIP/2.0 {code} {grund}", *(f"Via: {v}" for v in req.alle("via")), f"From: {req.h('from')}", f"To: {to}",
             f"Call-ID: {req.h('call-id')}", f"CSeq: {req.h('cseq')}"]
        if req.methode == "INVITE" and 200 <= code < 300:
            z += [f"Record-Route: {r}" for r in req.alle("record-route")]
        z += [*extra, "Server: telrise-videokonferenz"]
        if body:
            z += ["Content-Type: application/sdp"]
        text = "\r\n".join(z + [f"Content-Length: {len(body.encode())}", "", body])
        self.senden(text, req.quelle)
        return text

    def _anfrage(self, m: Nachricht) -> None:
        cid = m.h("call-id")
        t = self.dialoge.get(cid)
        if m.methode == "INVITE":
            if t is not None:
                self._reinvite(m, t)
            elif ";tag=" in m.h("to"):
                self.antworten(m, 481, "Call/Transaction Does Not Exist")
            else:
                self._invite(m)
        elif m.methode == "ACK":
            if cid in self.ok_wdh:
                GLib.source_remove(self.ok_wdh.pop(cid))
            if t is not None:
                t.bestaetigt = True
        elif m.methode == "BYE":
            self.antworten(m, 200 if t else 481, "OK" if t else "Call/Transaction Does Not Exist")
            if t is not None:
                self._weg(t)
        elif m.methode == "CANCEL":
            self.antworten(m, 200 if t else 481, "OK" if t else "Call/Transaction Does Not Exist")
        elif m.methode == "INFO":
            self.antworten(m, 200 if t else 481, "OK" if t else "Call/Transaction Does Not Exist")
            if t is not None and "picture_fast_update" in m.body:
                t.raum.schluesselbild(t)
        elif m.methode == "OPTIONS":
            self.antworten(m, 200, "OK", ["Allow: INVITE, ACK, BYE, CANCEL, INFO, OPTIONS", "Accept: application/sdp"])
        elif m.methode in ("UPDATE", "NOTIFY", "REFER", "MESSAGE", "SUBSCRIBE"):
            self.antworten(m, 405 if m.methode != "UPDATE" or not t else 200, "Method Not Allowed" if m.methode != "UPDATE" or not t else "OK")
        else:
            self.antworten(m, 501, "Not Implemented")

    def _invite(self, m: Nachricht) -> None:
        raum_nr = re.sub(r"^sips?:", "", m.uri).split("@")[0].split(";")[0]
        if not re.fullmatch(r"[0-9]{2,8}", raum_nr):
            self.antworten(m, 404, "Not Found")
            return
        self.antworten(m, 100, "Trying")
        medien = sdp_lesen(m.body) if m.body else []
        wahl = angebot_waehlen(medien)
        if not wahl:
            self.antworten(m, 488, "Not Acceptable Here")
            return
        raum = self.raeume.get(raum_nr)
        if raum and len(raum.teilnehmer) >= MAX_TEILNEHMER:
            self.antworten(m, 486, "Busy Here")
            return
        try:
            if raum is None:
                raum = self.raeume[raum_nr] = Raum(raum_nr, self)
            t = Teilnehmer(m, wahl, medien, raum)
        except Exception as e:  # noqa: BLE001
            log(f"Raum {raum_nr}: Teilnehmer nicht angelegt: {type(e).__name__}: {e}")
            self.antworten(m, 503, "Service Unavailable")
            if raum is not None and not raum.teilnehmer:
                raum.schliessen()
            return
        try:
            raum.aufnehmen(t)
        except Exception as e:  # noqa: BLE001
            log(f"Raum {raum_nr}: {type(e).__name__}: {e}")
            self.antworten(m, 500, "Server Internal Error")
            t.schliessen()
            if not raum.teilnehmer:
                raum.schliessen()
            return
        self.dialoge[t.callid] = t
        text = self.antworten(m, 200, "OK", [f"Contact: <sip:mcu@{MEINE_IP}:{SIP_PORT}>",
                                             "Allow: INVITE, ACK, BYE, CANCEL, INFO, OPTIONS"], sdp_antwort(t), t.tag)
        self._ok_wiederholen(t, text, m.quelle)

    def _ok_wiederholen(self, t: Teilnehmer, text: str, ziel) -> None:
        stand = {"n": 0, "pause": 500}

        def wieder():
            if t.bestaetigt or t.callid not in self.dialoge:
                self.ok_wdh.pop(t.callid, None)
                return False
            stand["n"] += 1
            if stand["n"] > 7:
                self.ok_wdh.pop(t.callid, None)
                log(f"Raum {t.raum.nummer}: kein ACK von {t.name}, beendet")
                self.beenden(t)
                return False
            self.senden(text, ziel)
            stand["pause"] = min(stand["pause"] * 2, 4000)
            self.ok_wdh[t.callid] = GLib.timeout_add(stand["pause"], wieder)
            return False
        self.ok_wdh[t.callid] = GLib.timeout_add(500, wieder)

    def _reinvite(self, m: Nachricht, t: Teilnehmer) -> None:
        self.antworten(m, 100, "Trying")
        if m.body:
            medien = sdp_lesen(m.body)
            wahl = angebot_waehlen(medien)
            if wahl:
                a = wahl["audio"]
                t.wahl["audio"].update(ip=a["ip"], port=a["port"], richtung=a["richtung"])
                sink = t.raum.pipe.get_by_name(f"asink_{t.id}")
                if sink is not None and a["port"]:
                    sink.set_property("host", a["ip"])
                    sink.set_property("port", a["port"])
                if t.video and wahl["video"]:
                    v = wahl["video"]
                    t.wahl["video"].update(ip=v["ip"], port=v["port"], richtung=v["richtung"])
                    vs = t.raum.pipe.get_by_name(f"vsink_{t.id}")
                    if vs is not None and v["port"]:
                        vs.set_property("host", v["ip"])
                        vs.set_property("port", v["port"])
                t.medien = medien
            t.sdp_version += 1
        if m.h("contact"):
            t.kontakt = uri_aus(m.h("contact"))
        text = self.antworten(m, 200, "OK", [f"Contact: <sip:mcu@{MEINE_IP}:{SIP_PORT}>"], sdp_antwort(t), t.tag)
        t.bestaetigt = False
        self._ok_wiederholen(t, text, m.quelle)
        t.raum.schluesselbild(t)

    def _antwort_erhalten(self, m: Nachricht) -> None:
        via = m.alle("via")
        b = re.search(r"branch=([^;,\s]+)", via[0]) if via else None
        if b and m.code >= 200 and b.group(1) in self.offen:
            GLib.source_remove(self.offen.pop(b.group(1)))
            if m.cseq_methode == "INFO" and m.code >= 400:
                t = self.dialoge.get(m.h("call-id"))
                if t:
                    t.pfu = 99                           # versteht kein INFO: nicht weiter fragen

    def anfrage(self, t: Teilnehmer, methode: str, body: str = "", typ: str = "") -> None:
        t.cseq += 1
        branch = "z9hG4bK" + secrets.token_hex(8)
        hop = uri_aus(t.routen[0]) if t.routen else t.kontakt
        try:
            ziel = host_port(hop)
        except ValueError:
            ziel = t.quelle
        z = [f"{methode} {t.kontakt} SIP/2.0", f"Via: SIP/2.0/UDP {MEINE_IP}:{SIP_PORT};branch={branch};rport",
             "Max-Forwards: 70", f"From: {t.lokal}", f"To: {t.fern}", f"Call-ID: {t.callid}", f"CSeq: {t.cseq} {methode}",
             *(f"Route: {r}" for r in t.routen), f"Contact: <sip:mcu@{MEINE_IP}:{SIP_PORT}>"]
        if body:
            z.append(f"Content-Type: {typ}")
        text = "\r\n".join(z + [f"Content-Length: {len(body.encode())}", "", body])
        self.senden(text, ziel)
        stand = {"n": 0, "pause": 500}

        def wieder():
            stand["n"] += 1
            if stand["n"] > 6:
                self.offen.pop(branch, None)
                return False
            self.senden(text, ziel)
            stand["pause"] = min(stand["pause"] * 2, 4000)
            self.offen[branch] = GLib.timeout_add(stand["pause"], wieder)
            return False
        self.offen[branch] = GLib.timeout_add(500, wieder)

    def bild_anfordern(self, t: Teilnehmer) -> None:
        """Schlüsselbild beim Teilnehmer anfordern (Cisco/Webex/Apps verstehen SIP-INFO, RTCP-PLI reicht dort nicht)"""
        if t.web:
            t.web.json(typ="schluesselbild")
        elif t.bestaetigt:
            self.anfrage(t, "INFO", '<?xml version="1.0" encoding="utf-8" ?><media_control><vc_primitive><to_encoder>'
                                    "<picture_fast_update/></to_encoder></vc_primitive></media_control>",
                         "application/media_control+xml")

    def beenden(self, t: Teilnehmer) -> None:
        if t.web:
            t.web.schliessen("beendet")
            return
        if t.callid in self.dialoge:
            self.anfrage(t, "BYE")
            self._weg(t)

    def _weg(self, t: Teilnehmer) -> None:
        self.dialoge.pop(t.callid, None)
        if t.callid in self.ok_wdh:
            GLib.source_remove(self.ok_wdh.pop(t.callid))
        t.raum.entfernen(t)

    def status(self) -> dict:
        return {"kodierer": KODIERER, "h265": H265_HW, "kerne": kerne(), "max_kacheln": MAX_KACHELN, "max_teilnehmer": MAX_TEILNEHMER,
                "abschrift": bool(ABSCHRIFT_DIENST), "raeume": [r.status() for r in self.raeume.values()]}


# ---------------------------------------------------------------- HTTP für telrise

def im_hauptfaden(fn):
    fertig, ergebnis = threading.Event(), {}

    def lauf():
        try:
            ergebnis["wert"] = fn()
        except Exception as e:  # noqa: BLE001
            ergebnis["fehler"] = e
        fertig.set()
        return False
    GLib.idle_add(lauf)
    if not fertig.wait(5):
        raise TimeoutError("Hauptfaden antwortet nicht")
    if "fehler" in ergebnis:
        raise ergebnis["fehler"]
    return ergebnis.get("wert")


DATEINAME = re.compile(r"^[0-9]{2,8}-[0-9_-]{19}\.(txt|jsonl)$")
AUFNAHMENAME = re.compile(r"^[0-9]{2,8}-[0-9_-]{19}\.mp4$")


def dateiliste(ordner: Path, endung: str) -> list[dict]:
    dateien = sorted(ordner.glob("*" + endung), key=lambda p: p.stat().st_mtime, reverse=True) if ordner.exists() else []
    return [{"datei": p.name, "raum": p.name.split("-")[0], "zeit": p.stat().st_mtime, "groesse": p.stat().st_size} for p in dateien[:200]]


class Api(BaseHTTPRequestHandler):
    bruecke: Bruecke

    def log_message(self, *_):
        pass

    def _json(self, code: int, wert) -> None:
        body = json.dumps(wert, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _erlaubt(self) -> bool:
        if API_ERLAUBT and self.client_address[0] not in API_ERLAUBT and self.path != "/gesund":
            self._json(403, {"ok": False, "error": "nicht erlaubt"})
            return False
        return True

    def do_GET(self):
        if not self._erlaubt():
            return
        if self.path == "/gesund":
            self._json(200, {"ok": True})
        elif self.path == "/status":
            self._json(200, {"ok": True, **im_hauptfaden(self.bruecke.status)})
        elif self.path == "/abschriften":
            self._json(200, {"ok": True, "dateien": dateiliste(ABLAGE, ".txt")})
        elif self.path == "/aufnahmen":
            self._json(200, {"ok": True, "dateien": dateiliste(AUFNAHMEN, ".mp4")})
        elif self.path.startswith("/aufnahmen/") and AUFNAHMENAME.match(self.path[11:]):
            self._aufnahme(AUFNAHMEN / self.path[11:])
        elif self.path.startswith("/abschriften/") and DATEINAME.match(self.path[13:]):
            p = ABLAGE / self.path[13:]
            if not p.exists():
                self._json(404, {"ok": False, "error": "nicht gefunden"})
                return
            body = p.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self._json(404, {"ok": False, "error": "nicht gefunden"})

    def _aufnahme(self, p: Path) -> None:
        """Datei stückweise, mit Range (Springen im Video)"""
        try:
            f = p.open("rb")
        except OSError:
            self._json(404, {"ok": False, "error": "nicht gefunden"})
            return
        with f:
            ganz = os.fstat(f.fileno()).st_size
            von, bis = 0, ganz - 1
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
            teil = bool(m and (m[1] or m[2]))
            if teil:
                von, bis = (int(m[1]), min(int(m[2] or bis), bis)) if m[1] else (max(0, ganz - int(m[2])), bis)
                if von > bis:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{ganz}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            self.send_response(206 if teil else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            if teil:
                self.send_header("Content-Range", f"bytes {von}-{bis}/{ganz}")
            self.send_header("Content-Length", str(bis - von + 1))
            self.end_headers()
            f.seek(von)
            rest = bis - von + 1
            try:
                while rest > 0 and (d := f.read(min(rest, 262144))):
                    self.wfile.write(d)
                    rest -= len(d)
            except OSError:
                pass                                   # Browser hat abgebrochen

    def do_DELETE(self):
        if not self._erlaubt():
            return
        if self.path.startswith("/aufnahmen/") and AUFNAHMENAME.match(self.path[11:]):
            (AUFNAHMEN / self.path[11:]).unlink(missing_ok=True)
            self._json(200, {"ok": True})
            return
        name = self.path[13:] if self.path.startswith("/abschriften/") else ""
        if not DATEINAME.match(name) or not name.endswith(".txt"):
            self._json(404, {"ok": False, "error": "nicht gefunden"})
            return
        for p in (ABLAGE / name, (ABLAGE / name).with_suffix(".jsonl")):
            p.unlink(missing_ok=True)
        self._json(200, {"ok": True})

    def do_POST(self):
        if not self._erlaubt():
            return
        m = re.fullmatch(r"/raum/([0-9]{2,8})/(vorne|auflegen|hereinlassen|protokoll|rede)", self.path)
        try:
            laenge = int(self.headers.get("Content-Length") or 0)
            b = json.loads(self.rfile.read(min(laenge, 4000000 if self.path.endswith("/protokoll") else 100000)) or b"{}")
        except ValueError:
            b = None
        if self.path == "/einstellungen" and isinstance(b, dict):
            weiter = b.pop("weiter", None)

            def setzen():
                self.bruecke.web.weiter = weiter if isinstance(weiter, dict) and weiter.get("host") and weiter.get("name") else None
                self.bruecke.einstellungen = {str(k): v for k, v in b.items() if isinstance(v, dict)}
                for r in self.bruecke.raeume.values():
                    r.warteraum = self.bruecke.einstellung(r.nummer).get("warteraum", True)
                self.bruecke.web_pruefen()
            im_hauptfaden(setzen)
            self._json(200, {"ok": True})
            return
        if not m or not isinstance(b, dict):
            self._json(400, {"ok": False, "error": "ungültig"})
            return
        nr, was = m.groups()
        tid = b.get("teilnehmer")
        tid = str(tid) if tid is not None else None

        def tun():
            raum = self.bruecke.raeume.get(nr)
            if raum is None:
                return "Raum ist leer."
            if was == "protokoll":
                return raum.protokoll_setzen(bool(b.get("an")), base64.b64decode(b.get("ansage") or ""))
            if was == "hereinlassen":
                return "" if raum.hereinlassen(tid) else "Niemand wartet."
            if was == "rede":
                t = raum.teilnehmer.get(tid or "")
                if t is None or t.rolle != "zuhoerer":
                    return "Teilnehmer nicht gefunden."
                self.bruecke.web_rede(nr, t.web.id if t.web else t.id, bool(b.get("an")))
                return ""
            if was == "vorne":
                if tid is not None and tid not in raum.teilnehmer:
                    return "Teilnehmer nicht gefunden."
                raum.nach_vorn(tid)
            else:
                t = raum.teilnehmer.get(tid or "")
                if t is None:
                    return "Teilnehmer nicht gefunden."
                self.bruecke.beenden(t)
            return ""
        fehler = im_hauptfaden(tun)
        self._json(400 if fehler else 200, {"ok": not fehler, **({"error": fehler} if fehler else {})})


def main() -> None:
    ABLAGE.mkdir(parents=True, exist_ok=True)
    Aufnahme.aufraeumen()
    bruecke = Bruecke()
    Api.bruecke = bruecke
    server = ThreadingHTTPServer(("0.0.0.0", API_PORT), Api)
    threading.Thread(target=server.serve_forever, daemon=True, name="api").start()
    schleife = GLib.MainLoop()

    def ende() -> bool:
        """Anhalten (Update): alle Teilnehmer auflegen, sonst blieben ihre Geräte in der Konferenz stehen"""
        for r in list(bruecke.raeume.values()):
            for t in list(r.teilnehmer.values() if isinstance(r.teilnehmer, dict) else r.teilnehmer):
                bruecke.beenden(t)
        GLib.timeout_add(1500, schleife.quit)
        return False
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, ende)
    schleife.run()
    for r in list(bruecke.raeume.values()):
        r.aufnahme_ende()
    for f in Aufnahme.offen:                    # laufende Aufnahmen noch abschließen
        f.join(12)


if __name__ == "__main__":
    main()
