"""Recorder: Eingang für fertige Dateien (Betrieb ohne CME) und unveränderter SIPREC-Weg.
Fixture neu schreiben (nur aus dem alten Code sinnvoll): python tests/test_recorder.py --fixture"""
import json, math, os, re, struct, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "recorder"))
_start = tempfile.mkdtemp(prefix="rec-import-")
os.environ.update(REC_DIR=_start + "/rec", REC_CONFIG=_start + "/cfg.json", EINGANG=_start + "/eingang")
import recorder

DATEN = ROOT / "tests" / "daten"
ID = "20261216-101500-a1b2c3"
ID2 = "20261216-101600-d4e5f6"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def neu(**einstellungen):
    """Frische Ordner und Einstellungen (ohne Abschrift und Mail)"""
    d = Path(tempfile.mkdtemp(prefix="rec-"))
    recorder.REC_DIR, recorder.REC_CONFIG, recorder.EINGANG = d / "rec", d / "cfg.json", d / "eingang"
    recorder.EINGANG.mkdir()
    recorder.REC_DIR.mkdir()
    recorder.INFO_WARTEN = 0
    s = {"transcript": False, "mail": False, "min_secs": 1}
    s.update(einstellungen)
    recorder.REC_CONFIG.write_text(json.dumps(s))
    return d


def sinus(sek, freq=440, rate=16000):
    n = int(sek * rate)
    return [int(12000 * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)]


def pcm(werte):
    return struct.pack(f"<{len(werte)}h", *werte)


def stereo(links, rechts):
    out = []
    for a, b in zip(links, rechts):
        out += [a, b]
    return pcm(out)


def eingang_legen(rid, dateien, fertig=None, info=None):
    for name, data in dateien.items():
        (recorder.EINGANG / name).write_bytes(data)
    if info is not None:
        (recorder.EINGANG / f"{rid}.info.json").write_text(json.dumps(info))
    if fertig is not None:
        (recorder.EINGANG / f"{rid}.fertig").write_text(json.dumps(fertig))


def ergebnis(rid=ID):
    return json.loads((recorder.REC_DIR / f"{rid}.json").read_text())


def pegel(mp3, kanal):
    """RMS-Pegel (dB) eines Kanals der MP3; -inf bei Stille"""
    r = subprocess.run(["ffmpeg", "-nostdin", "-i", str(mp3), "-af", f"pan=mono|c0=c{kanal},astats",
                        "-f", "null", "-"], capture_output=True, text=True)
    w = re.findall(r"RMS level dB: (\S+)", r.stderr)
    return float(w[-1])


def eingang_leer():
    return [p.name for p in recorder.EINGANG.iterdir()] == []


FERTIG_OUT = {"richtung": "out", "leitung": "3", "intern": "21", "extern": "+493012345678", "format": "D"}

# --- SIPREC-Weg unverändert ---------------------------------------------------------------


def siprec_lauf():
    """Zwei künstliche Ströme (PCMA) durch process(); Ergebnis ohne id, start, size, file (hängt an der id)"""
    neu(internal=["21"], own=[], min_secs=1)
    msg = recorder.Msg(b"INVITE sip:+493012345678@x SIP/2.0\r\nFrom: <sip:21@x>\r\nTo: <sip:+493012345678@x>\r\n"
                       b"Call-ID: abc\r\n\r\n", ("127.0.0.1", 5070), None)
    call = recorder.Call(msg)
    call.codec = "PCMA"
    call.meta["participants"] = [{"id": "p1", "number": "+493012345678", "name": "Müller"},
                                 {"id": "p2", "number": "21", "name": ""}]
    call.meta["streams"] = {"1": "s1", "2": "s2"}
    call.meta["sends"] = {"s1": "p1", "s2": "p2"}

    class Strom:
        pass
    for i, (label, pos) in enumerate([("1", [0.0, 1.5]), ("2", [0.5])]):
        st = Strom()
        st.index, st.label, st.packets = i, label, 10
        st.segments, st.sizes = [], {"alaw": 0}
        roh = b""
        for p in pos:
            chunk = bytes(((j * (7 + i)) & 0xFF) for j in range(8000))     # 1 s A-law
            st.segments.append({"codec": "alaw", "pos": p, "offset": len(roh), "length": len(chunk)})
            roh += chunk
        st.sizes["alaw"] = len(roh)
        (call.tmp / f"s{i}-alaw.raw").write_bytes(roh)
        call.streams.append(st)
    call.events = [[0.0, True], [2.0, False], [2.5, True]]
    recorder.process(call)
    d = ergebnis(call.id)
    check((recorder.REC_DIR / f"{call.id}.mp3").exists(), "SIPREC: MP3 geschrieben")
    for k in ("id", "start", "size", "file"):
        d.pop(k)
    return d


if "--fixture" in sys.argv:
    (DATEN / "recorder-siprec-vorher.json").write_text(json.dumps(siprec_lauf(), ensure_ascii=False, indent=1))
    sys.exit(0)


def test_siprec_unveraendert():
    soll = json.loads((DATEN / "recorder-siprec-vorher.json").read_text())
    check(siprec_lauf() == soll, "SIPREC-Ergebnis gleich dem aus dem alten Code")


def test_eingang_stereo():
    neu()
    eingang_legen(ID, {f"{ID}.sln16": stereo(sinus(2), [0] * 32000)}, FERTIG_OUT)
    recorder.eingang_einmal()
    d = ergebnis()
    check((recorder.REC_DIR / f"{ID}.mp3").exists(), "MP3 da")
    check(d["direction"] == "out" and d["internal"] == "21" and d["external"] == "+493012345678", "Richtung und Nummern")
    check(len(d["channels"]) == 2, "zwei Kanäle")
    check(abs(d["duration"] - 2.0) <= 0.2, f"Dauer {d['duration']}")
    check(d["id"] == ID and d["file"] == f"{ID}.mp3" and d["partial"] is False, "id, file, partial")
    check(d["transcript_status"] == "off", "keine Abschrift")
    mp3 = recorder.REC_DIR / f"{ID}.mp3"
    check(pegel(mp3, 0) < -60, "links (intern, Dateikanal 1) still")
    check(pegel(mp3, 1) > -40, "rechts (extern, Dateikanal 0) mit Ton")
    check(eingang_leer(), "Eingang leer")


def test_eingang_getrennte_dateien():
    neu()
    eingang_legen(ID, {f"{ID}-r.sln16": pcm(sinus(2)), f"{ID}-t.sln16": pcm([0] * 32000)},
                  dict(FERTIG_OUT, format="rt"))
    recorder.eingang_einmal()
    mp3 = recorder.REC_DIR / f"{ID}.mp3"
    check(pegel(mp3, 0) < -60 and pegel(mp3, 1) > -40, "-t links (intern), -r rechts (extern)")
    check(eingang_leer(), "Eingang leer")


def test_eingang_info_vorrang():
    neu()
    eingang_legen(ID, {f"{ID}.sln16": stereo(sinus(2), sinus(2, 880))}, FERTIG_OUT,
                  info={"direction": "in", "internal": "22", "external": "+49301", "parties": [{"number": "22", "name": "Eva"}],
                        "channels": ["Eva", "Extern"], "events": [[0, True], [1.0, False]], "start": 1766000000})
    recorder.eingang_einmal()
    d = ergebnis()
    check(d["internal"] == "22" and d["direction"] == "in" and d["external"] == "+49301", "info.json gewinnt")
    check(d["partial"] is True and d["events"] == [[0.0, True], [1.0, False]], "partial und Ereignisse")
    check(d["channels"] == ["Eva", "Extern"] and d["parties"] == [{"number": "22", "name": "Eva"}], "Kanäle, Teilnehmer")
    check(d["start"] == 1766000000, "start aus info.json")
    check(eingang_leer(), "info.json aufgeräumt")


def test_eingang_wartet_auf_info():
    neu()
    recorder.INFO_WARTEN = 5
    eingang_legen(ID, {f"{ID}.sln16": stereo(sinus(2), sinus(2))}, FERTIG_OUT)
    recorder.eingang_einmal()
    check(not (recorder.REC_DIR / f"{ID}.json").exists(), "frisches .fertig ohne info.json: wartet")
    old = time.time() - 10
    os.utime(recorder.EINGANG / f"{ID}.fertig", (old, old))
    recorder.eingang_einmal()
    check((recorder.REC_DIR / f"{ID}.json").exists(), "nach 5 s ohne info.json ausgewertet")
    check(ergebnis()["internal"] == "21", "Angaben aus .fertig")


def test_eingang_ohne_fertig_wartet():
    neu()
    eingang_legen(ID, {f"{ID}.sln16": stereo(sinus(2), sinus(2))})
    alt = recorder.EINGANG / f"{ID2}.sln16"
    alt.write_bytes(b"\0" * 400)
    t = time.time() - 25 * 3600
    os.utime(alt, (t, t))
    recorder.eingang_einmal()
    check((recorder.EINGANG / f"{ID}.sln16").exists(), "ohne .fertig: bleibt liegen")
    check(not alt.exists(), "älter als 24 h: gelöscht")
    check(not list(recorder.REC_DIR.glob("*.json")), "keine Aufnahme")


def test_eingang_doppelt():
    neu()
    daten = {f"{ID}.sln16": stereo(sinus(2), sinus(2))}
    eingang_legen(ID, daten, FERTIG_OUT)
    recorder.eingang_einmal()
    recorder.eingang_einmal()
    check(len(list(recorder.REC_DIR.glob("*.json"))) == 1, "genau eine Aufnahme")
    erstes = ergebnis()
    eingang_legen(ID, daten, dict(FERTIG_OUT, intern="99"))
    recorder.eingang_einmal()
    check(len(list(recorder.REC_DIR.glob("*.json"))) == 1 and ergebnis() == erstes, "zweites .fertig verworfen")
    check(eingang_leer(), "Eingang leer")


def test_eingang_neustart_waehrend_arbeit():
    neu()
    eingang_legen(ID, {f"{ID}.sln16": stereo(sinus(2), sinus(2))})
    (recorder.EINGANG / f"{ID}.arbeit").write_text(json.dumps(FERTIG_OUT))
    recorder.eingang_wiederaufnehmen()
    check((recorder.EINGANG / f"{ID}.fertig").exists() and not (recorder.EINGANG / f"{ID}.arbeit").exists(),
          ".arbeit ohne Ergebnis wird wieder .fertig")
    recorder.eingang_einmal()
    check(len(list(recorder.REC_DIR.glob("*.json"))) == 1, "danach ausgewertet")
    (recorder.EINGANG / f"{ID}.arbeit").write_text("{}")
    recorder.eingang_wiederaufnehmen()
    check(eingang_leer(), ".arbeit mit vorhandenem Ergebnis wird verworfen")


def test_eingang_kurz():
    neu(min_secs=3)
    eingang_legen(ID, {f"{ID}.sln16": stereo(sinus(2), sinus(2))}, FERTIG_OUT)
    recorder.eingang_einmal()
    check(not list(recorder.REC_DIR.glob("*.json")) and not list(recorder.REC_DIR.glob("*.mp3")), "keine Aufnahme")
    check(eingang_leer(), "Eingang leer")


def test_eingang_konferenz():
    neu()
    eingang_legen(ID, {f"{ID}.sln16": pcm(sinus(2))}, {"richtung": "conf", "leitung": "", "intern": "", "extern": "", "format": "mono"})
    recorder.eingang_einmal()
    d = ergebnis()
    check(d["direction"] == "conf" and d["channels"] == ["Konferenz"], "conf, ein Kanal")
    check(abs(d["duration"] - 2.0) <= 0.2, "Dauer")
    eingang_legen(ID2, {f"{ID2}.wav": subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "s16le", "-ar", "16000", "-ac", "1", "-i", "pipe:0", "-f", "wav", "pipe:1"],
        input=pcm(sinus(2)), capture_output=True, check=True).stdout}, {"richtung": "conf", "format": "mono"})
    recorder.eingang_einmal()
    check(ergebnis(ID2)["channels"] == ["Konferenz"], "auch als WAV")
    check(eingang_leer(), "Eingang leer")


def test_eingang_ungueltige_id():
    neu()
    for name in ("x.fertig", "20261216-101500-A1B2C3.fertig", "20261216-101500-a1b2c3x.fertig"):
        (recorder.EINGANG / name).write_text(json.dumps(FERTIG_OUT))
    (recorder.EINGANG / "x.sln16").write_bytes(stereo(sinus(2), sinus(2)))
    recorder.eingang_einmal()
    check(not list(recorder.REC_DIR.glob("*.json")), "nichts ausgewertet")
    check(len(list(recorder.EINGANG.iterdir())) == 4, "Dateien unberührt")


def test_eingang_ohne_info_neustart_telrise():
    """telrise kennt die Aufnahme nicht (Neustart): .fertig allein genügt"""
    neu()
    eingang_legen(ID, {f"{ID}.sln16": stereo(sinus(2), sinus(2))}, FERTIG_OUT)
    recorder.eingang_einmal()
    d = ergebnis()
    check(d["internal"] == "21" and d["parties"] == [{"number": "21", "name": ""}, {"number": "+493012345678", "name": ""}],
          "Teilnehmer aus .fertig")


def test_eingang_ohne_ganzen_speicher():
    """Befund 3: Gespräche können lang sein. Der Eingang wird nicht als Ganzes gelesen (read_bytes), die Konferenz-WAV
    nicht über eine Pipe gewandelt; die Kanäle sind trotzdem gleich lang (aufgefüllt mit Stille)."""
    neu()
    gelesen, pipes = [], []
    orig_rb, orig_ff = Path.read_bytes, recorder.ffmpeg

    def rb(self):
        if self.parent == recorder.EINGANG and self.suffix in (".sln16", ".wav"):
            gelesen.append(self.name)
        return orig_rb(self)

    def ff(args, data=None, timeout=900):
        if "pipe:1" in args:
            pipes.append(args)
        return orig_ff(args, data, timeout)
    Path.read_bytes, recorder.ffmpeg = rb, ff
    try:
        tmp = Path(tempfile.mkdtemp(prefix="rec-pcm-"))
        eingang_legen(ID, {f"{ID}-r.sln16": pcm(sinus(2)), f"{ID}-t.sln16": pcm(sinus(1, 880))})
        pcms, fehler = recorder.eingang_pcm(ID, {"richtung": "out"}, tmp)
        check(not fehler and [p.stat().st_size for p in pcms] == [64000, 64000], f"rt: zwei gleich lange Kanäle {fehler}")
        check(orig_rb(pcms[0])[32000:] == b"\0" * 32000 and orig_rb(pcms[1]) == pcm(sinus(2)), "links intern aufgefüllt, rechts extern")
        tmp2 = Path(tempfile.mkdtemp(prefix="rec-pcm-"))
        eingang_legen(ID2, {f"{ID2}.sln16": stereo(sinus(2), [7] * 32000)})
        pcms, fehler = recorder.eingang_pcm(ID2, {"richtung": "in"}, tmp2)
        check(not fehler and orig_rb(pcms[0]) == pcm([7] * 32000) and orig_rb(pcms[1]) == pcm(sinus(2)), "Stereo: Kanäle getrennt")
        wav = subprocess.run(["ffmpeg", "-v", "error", "-f", "s16le", "-ar", "16000", "-ac", "1", "-i", "pipe:0", "-f", "wav", "pipe:1"],
                             input=pcm(sinus(2)), capture_output=True, check=True).stdout
        tmp3 = Path(tempfile.mkdtemp(prefix="rec-pcm-"))
        (recorder.EINGANG / "20261216-101700-a0a0a0.wav").write_bytes(wav)
        pcms, fehler = recorder.eingang_pcm("20261216-101700-a0a0a0", {"richtung": "conf"}, tmp3)
        check(not fehler and len(pcms) == 1 and abs(pcms[0].stat().st_size - 64000) <= 64, f"Konferenz-WAV {fehler}")
        tmp4 = Path(tempfile.mkdtemp(prefix="rec-pcm-"))
        pcms, fehler = recorder.eingang_pcm("20261216-101800-b0b0b0", {"richtung": "out"}, tmp4)
        check(pcms == [] and fehler == "keine Sprachdatei", "nichts da")
    finally:
        Path.read_bytes, recorder.ffmpeg = orig_rb, orig_ff
    check(gelesen == [] and pipes == [], f"nichts ganz in den Speicher gelesen {gelesen} {pipes}")


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_") and callable(f):
            print("--", name)
            f()
    print("alle Tests grün")
