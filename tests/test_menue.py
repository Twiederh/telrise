"""Gemeinsamer Kern der Ansagemenüs (menue.py) und der unveränderte Wählplan mit CME"""
import difflib, json, os, re, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["MENUE_SPRACHE_ERSATZ"] = "1"
import menue
import vmapps
from menue import MenueFehler, Sprache, ivr_ziele, kontexte, pruefen

DATEN = Path(__file__).parent / "daten"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def fehler(f, *teile):
    try:
        f()
    except MenueFehler as e:
        return all(t in str(e) for t in teile)
    return False


# --- Wählplan mit CME gleich dem aufgenommenen
vorher = json.loads((DATEN / "ivr-cme-vorher.json").read_text())
soll = (DATEN / "ivr-cme-vorher.conf").read_text()
with tempfile.TemporaryDirectory() as tmp:
    for i in vorher["mit_ansage"]:
        (Path(tmp) / f"ivr-{i}.wav").write_bytes(b"x")
    ist = vmapps.wahlplan(vorher["apps"], vorher["durchwahl"], Path(tmp), lambda n: f"mb{n}")
if ist != soll:
    print("".join(difflib.unified_diff(soll.splitlines(True), ist.splitlines(True), "vorher", "jetzt")))
check(ist == soll, "Wählplan mit CME unverändert")
check(vmapps.AppError is MenueFehler, "AppError ist MenueFehler")

# --- pruefen
MENUES = [{"id": 1, "name": "A", "keys": {}}, {"id": 2, "name": "B", "keys": {}}]
ZIELE = {"dial": (lambda t: t.isdigit(), "Zielnummer fehlt."),
         "voicemail": (lambda t: t == "21", "Postfach auswaehlen.")}


def p(body, eigenes=None, ziele=ZIELE, frei=lambda n: None, pflicht=False):
    return pruefen({"name": "Neu", **body}, MENUES, eigenes, ziele, frei, pflicht)


check(fehler(lambda: p({"keys": {"1": {"action": "ivr", "target": "1"}}}, MENUES[0]), "wiederholen"),
      "Untermenü auf sich selbst abgelehnt")
check(fehler(lambda: p({"keys": {"1": {"action": "ivr", "target": "9"}}}), "Untermenue auswaehlen"),
      "unbekanntes Untermenü abgelehnt")
check(p({"keys": {"1": {"action": "ivr", "target": "2"}}}, MENUES[0])["keys"]["1"] == {"action": "ivr", "target": "2"},
      "Untermenü erlaubt")
check(p({"keys": {"1": {"action": "ivr", "target": "02"}}}, MENUES[0])["keys"]["1"] == {"action": "ivr", "target": "2"},
      "Untermenü 02 wird zu 2")
for t in ("١", "٢", "²", "+2", "-2"):
    check(fehler(lambda: p({"keys": {"1": {"action": "ivr", "target": t}}}, MENUES[0]), "Untermenue auswaehlen"), f"Untermenü {t!r} abgelehnt")
check(fehler(lambda: p({"keys": {"1": {"action": "ivr", "target": "01"}}}, MENUES[0]), "wiederholen"), "01 ist dasselbe Menü")
check(fehler(lambda: p({"timeout": "0"}), "Wartezeit"), "Wartezeit 0 abgelehnt")
check(fehler(lambda: p({"timeout": 31}), "Wartezeit"), "Wartezeit 31 abgelehnt")
for falsch in ([5], {"a": 1}, "x"):
    check(fehler(lambda: p({"timeout": falsch}), "Zahlen") and fehler(lambda: p({"repeats": falsch}), "Zahlen"),
          f"Wartezeit/Wiederholungen {falsch!r} abgelehnt")
check(fehler(lambda: p({"repeats": 6}), "Wiederholungen"), "Wiederholungen 6 abgelehnt")
r = p({})
check(r["on_timeout"] == {"action": "hangup"} and r["on_invalid"] == {"action": "hangup"}, "Vorgabe hangup")
check(r["timeout"] == 5 and r["repeats"] == 2 and "id" not in r, "Vorgaben, keine id")
check(fehler(lambda: p({"on_invalid": {"action": "repeat"}}), "ungueltige Aktion"), "repeat bei Falsche Eingabe abgelehnt")
check(p({"keys": {"9": {"action": "repeat"}}})["keys"]["9"] == {"action": "repeat", "target": ""}, "repeat auf Taste erlaubt")
check(fehler(lambda: p({"keys": {"1": {"action": "queue", "target": "q1"}}}), "ungueltige Aktion"),
      "Aktion nicht in ziele abgelehnt")
check(fehler(lambda: p({"keys": {"1": {"action": "dial", "target": "x"}}}), "Taste 1", "Zielnummer fehlt"),
      "Ziel ungültig: Text des Ziels")
check(fehler(lambda: p({"name": ""}), "Name"), "Name Pflicht")
check(fehler(lambda: p({}, pflicht=True), "Rufnummer"), "Nummer Pflicht")
check(p({}, pflicht=False)["number"] == "", "Nummer optional")
gesehen = []
check(p({"number": " 200 "}, frei=gesehen.append)["number"] == "200" and gesehen == ["200"], "nummer_frei bekommt Nummer")


def belegt(n):
    raise MenueFehler("belegt")


check(fehler(lambda: p({"number": "200"}, frei=belegt), "belegt"), "nummer_frei wirft")

# --- kontexte
AUF = {"on_timeout": {"action": "hangup"}, "on_invalid": {"action": "hangup"}}
kreis = [{"id": 1, "name": "Eins", "keys": {"1": {"action": "ivr", "target": "2"}}, **AUF},
         {"id": 2, "name": "Zwei", "keys": {"1": {"action": "ivr", "target": "1"}}, "direct": True, **AUF}]
z = kontexte(kreis, ["21"], lambda a: [f"Goto({a['action']},{a.get('target', '')})"], lambda m: "beep", vorspann=["Set(X=1)"])
check(z.count("[ivr-1]") == 1 and z.count("[ivr-2]") == 1, "Kreis: beide Kontexte je einmal")
check(z[z.index("[ivr-1]") + 1:z.index("[ivr-1]") + 3] == ["exten => s,1,Answer()", " same => n,Set(X=1)"], "Vorspann nach Answer")
check("exten => 21,1,Goto(dial,21)" in z, "Durchwahl über aktion(dial)")
check("exten => 1,1,Goto(ivr,2)" in z, "Taste")

# --- ivr_ziele
m = {"keys": {"1": {"action": "ivr", "target": "2"}, "2": {"action": "dial", "target": "3"}},
     "on_timeout": {"action": "ivr", "target": "4"}, "on_invalid": {"action": "ivr", "target": "5"}}
check(ivr_ziele(m) == {"2", "4", "5"}, "ivr_ziele: Tasten, Timeout, Invalid")
check(ivr_ziele({"keys": {}, "on_timeout": {"action": "hangup"}}) == set(), "ivr_ziele leer")

# --- Sprache
with tempfile.TemporaryDirectory() as tmp:
    s = Sprache(Path(tmp))
    check(s.info()["available"] is True, "Sprache: Ersatz verfügbar")
    check(len(s.info()["voices"]) == len(menue.STIMMEN), "Sprache: Stimmenliste")
    w = s.vorlesen("Hallo", "de_DE-thorsten-medium", 1.0)
    check(w[:4] == b"RIFF" and len(w) > 40000, "vorlesen liefert WAV")
    check(s.eingabe({"text": " Hallo  Welt "}) == ("Hallo Welt", "de_DE-thorsten-medium", 1.0), "eingabe normalisiert")
    check(fehler(lambda: s.eingabe({"text": ""}), "Text fehlt"), "leerer Text")
    check(fehler(lambda: s.eingabe({"text": "x" * 1501}), "1500"), "Text zu lang")
    check(fehler(lambda: s.eingabe({"text": "a", "speed": 1.5}), "Tempo"), "Tempo 1,5")
    check(fehler(lambda: s.eingabe({"text": "a", "voice": "x"}), "Stimme"), "unbekannte Stimme")

# --- Spracherkennung: Stichworte prüfen
NAMEN = {"21": "Thomas", "22": "Küche", "23": "Büro 2", "24": "21"}
check(menue.SICHER == 700, "SICHER = 700")


def ps(body, namen=NAMEN):
    return pruefen({"name": "Neu", **body}, MENUES, None, ZIELE, lambda n: None, False, namen=namen)


r = ps({"keys": {"1": {"action": "dial", "target": "21"}}})
check(r["sprache"] is False and r["namen"] is False and "stichworte" not in r["keys"]["1"], "ohne Felder: aus, keine Stichworte")
r = ps({"sprache": True, "namen": True, "keys": {
    "1": {"action": "dial", "target": "21", "stichworte": [" Chef ", "Thomas", "chef"]},
    "2": {"action": "ivr", "target": "2", "stichworte": "Verkauf, Bestellung"},
    "3": {"action": "repeat", "stichworte": []}}})
check(r["sprache"] is True and r["namen"] is True, "sprache und namen an")
check(r["keys"]["1"]["stichworte"] == ["Chef", "Thomas"], "Stichworte bereinigt, doppelte in einer Taste einmal, eigener Name erlaubt")
check(r["keys"]["2"]["stichworte"] == ["Verkauf", "Bestellung"], "Stichworte als Text mit Komma")
check("stichworte" not in r["keys"]["3"], "leere Stichworte nicht gespeichert")
r = ps({"sprache": False, "keys": {"1": {"action": "hangup", "stichworte": ["Ende"]}}})
check(r["sprache"] is False and r["keys"]["1"]["stichworte"] == ["Ende"], "sprache aus: Stichworte bleiben")
check(fehler(lambda: ps({"sprache": True, "keys": {"1": {"action": "hangup", "stichworte": ["Verkauf"]},
                                  "2": {"action": "repeat", "stichworte": ["verkauf"]}}}), "Stichwort", "verkauf", "doppelt"),
      "Stichwort an zwei Tasten abgelehnt")
check(fehler(lambda: ps({"namen": True, "sprache": True, "keys": {"1": {"action": "hangup", "stichworte": ["Küche"]}}}),
             "Küche", "Name"), "Stichwort = Name eines erreichbaren Ziels abgelehnt")
check(fehler(lambda: ps({"namen": True, "sprache": True, "keys": {"1": {"action": "dial", "target": "22", "stichworte": ["Thomas"]}}}),
             "Thomas"), "Stichwort = Name eines anderen Ziels als dem eigenen abgelehnt")
check(ps({"sprache": True, "namen": False, "keys": {"1": {"action": "hangup", "stichworte": ["Küche"]}}})["keys"]["1"]["stichworte"] == ["Küche"],
      "Namen aus: Stichwort gleich Name erlaubt")
r = ps({"sprache": False, "namen": True, "keys": {"1": {"action": "hangup", "stichworte": ["Küche"]},
                                                 "2": {"action": "repeat", "stichworte": ["küche"]}}})
check(r["keys"]["1"]["stichworte"] == ["Küche"] and r["keys"]["2"]["stichworte"] == ["küche"],
      "sprache aus: kein Abgleich (doppelt, Name), Stichworte bleiben")
check(fehler(lambda: ps({"keys": {"1": {"action": "hangup", "stichworte": ["aa", "bb", "cc", "dd", "ee", "ff"]}}}), "5"), "höchstens 5 Stichworte")
for falsch in ("a", "x" * 31, "Büro 2", "a,b;", "Café", "--"):
    check(fehler(lambda: ps({"keys": {"1": {"action": "hangup", "stichworte": [falsch]}}}), "Stichwort"),
          f"Stichwort {falsch!r} abgelehnt")
check(ps({"keys": {"1": {"action": "hangup", "stichworte": ["Groß-Straße"]}}})["keys"]["1"]["stichworte"] == ["Groß-Straße"],
      "Bindestrich und ß erlaubt")
check(fehler(lambda: ps({"keys": {"1": {"action": "hangup", "stichworte": 5}}}), "Stichwort"), "Stichworte keine Liste abgelehnt")

# --- wort
check(menue.wort("Büro 2") == "büro", "wort: Büro 2")
check(menue.wort("21") is None, "wort: 21")
check(menue.wort("Fax-Gerät") == "fax gerät", "wort: Fax-Gerät, Bindestrich wird Leerzeichen")
check(menue.wort("ABC") == "abc", "wort: ABC")
check(menue.wort("Küche") == "küche" and menue.wort("Straße") == "straße", "wort: Umlaute und ß bleiben")
check(menue.wort("  Thomas   Muster ") == "thomas muster", "wort: Leerzeichen")
check(menue.wort("X 1") is None and menue.wort("") is None and menue.wort("-") is None, "wort: zu kurz")
check(menue.wort("Fax - Gerät:|") == "fax gerät", "wort: Sonderzeichen raus")

# --- treffer, saetze, satz_datei
BSP = {"id": 7, "name": "Haupt", "sprache": True, "namen": True, "direct": False, "timeout": 5, "repeats": 2,
       "keys": {"1": {"action": "dial", "target": "21", "stichworte": ["Chef"]},
                "2": {"action": "ivr", "target": "3", "stichworte": ["Verkauf"]}}, **AUF}
NB = {"21": "Thomas"}
check(menue.treffer(BSP, NB) == {"chef": "1", "thomas": "n21", "verkauf": "2"}, "treffer: Stichworte und Namen (n<Nr> ohne Durchwahl)")
check(menue.treffer({**BSP, "direct": True}, NB) == {"chef": "1", "thomas": "21", "verkauf": "2"}, "treffer: mit Durchwahl deren Nummer")
check(menue.treffer({**BSP, "namen": False}, NB) == {"chef": "1", "verkauf": "2"}, "treffer: ohne Namen")
check(menue.treffer({**BSP, "keys": {"5": {"action": "hangup", "stichworte": ["Thomas"]}}}, NB) == {"thomas": "5"},
      "treffer: Stichwort hat Vorrang vor Name")
check(menue.treffer(BSP, {"21": "Thomas", "25": "Thomas", "26": "42"}) == {"chef": "1", "verkauf": "2"},
      "treffer: doppelte und unsprechbare Namen fallen heraus")
s = menue.saetze(BSP, NB)
check(s == {"1": {"verbinden": "Ich verbinde mit Thomas.", "frage": "Thomas, richtig? Sagen Sie Ja oder drücken Sie die 1."},
            "n21": {"verbinden": "Ich verbinde mit Thomas.", "frage": "Thomas, richtig? Sagen Sie Ja oder drücken Sie die 1."},
            "2": {"verbinden": None, "frage": "Verkauf, richtig? Sagen Sie Ja oder drücken Sie die 1."}}, "saetze")
check(menue.satz_datei("/s/menue", 7, "v", "21") == "/s/menue-7-v-21", "satz_datei")
check(menue.satz_datei("/s/menue", 7, "v", "n21") == "/s/menue-7-v-n21", "satz_datei: Name ohne Durchwahl")
check(menue.satz_datei("ivr", 3, "f", "*") == "ivr-3-f-stern" and menue.satz_datei("ivr", 3, "f", "#") == "ivr-3-f-raute",
      "satz_datei: * und #")

# --- kontexte mit Spracherkennung
def akt(a):
    return [f"Goto({a['action']},{a.get('target', '')})"]


def satz(m, art, ext):
    return None if ext == "2" or art == "u" else f"/s/menue-{m['id']}-{art}-{ext}"


ohne = {**BSP, "sprache": False}
check(kontexte([ohne], ["21"], akt, lambda m: "beep", namen=NB, satz=satz) == kontexte([ohne], ["21"], akt, lambda m: "beep"),
      "Menü ohne sprache: Ausgabe wie bisher")
# Satz „ungültig“: ersetzt die Asterisk-Ansage invalid nur, wenn er da ist
mit_u = "\n".join(kontexte([ohne], ["21"], akt, lambda m: "beep", satz=lambda m, art, ext: "/s/menue-7-u" if art == "u" else None))
check("exten => i,1,Set(IVR_TRY=$[${IVR_TRY} + 1])\n same => n,Playback(/s/menue-7-u)" in mit_u and "invalid" not in mit_u,
      "Satz ungültig da: Playback des Satzes")
check("Playback(invalid)" in "\n".join(kontexte([ohne], ["21"], akt, lambda m: "beep")), "ohne Satz: Asterisk-Ansage invalid")
check(menue.satz_datei("ivr", 3, "u", "") == "ivr-3-u", "satz_datei: ungültig je Menü")
z = kontexte([BSP], ["21", "22"], akt, lambda m: "/s/menue-7", vorspann=["Set(X=1)"], namen=NB, satz=satz)
txt = "\n".join(z)
print(txt)
check("SpeechCreate(sprache)" in txt, "SpeechCreate")
check("Set(SPEECH_ENGINE(ziele)=chef:1|thomas:n21|verkauf:2)" in txt, "ziele sortiert, Name als n21")
check("Set(IVR_WAHL=${FILTER(0123456789*#n+,${SPEECH_TEXT(0)})})" in txt, "Ergebnis gefiltert")
# Mit CME sind die Ziele Rufnummern mit +: Der Filter darf kein Zeichen eines Ziels entfernen
zc = "\n".join(kontexte([BSP], ["+4930274191283"], akt, lambda m: "/s/menue-7", namen={"+4930274191283": "Thomas"}, satz=satz))
erlaubt = set(re.search(r"FILTER\(([^,]+),", zc).group(1))
ziele_cme = re.search(r"SPEECH_ENGINE\(ziele\)=([^)]*)\)", zc).group(1)
check("thomas:n+4930274191283" in ziele_cme and all(set(z.split(":")[1]) <= erlaubt for z in ziele_cme.split("|")),
      "Filter lässt Ziele mit + (CME) unverändert")
check("DIALPLAN_EXISTS(ivr-7," in txt, "Ergebnis nur auf vorhandene Zeile")
i_create, i_bg = txt.index("SpeechCreate(sprache)"), txt.index("Background(/s/menue-7)")
check('GotoIf($["${ERROR}" = "1"]?aus)' in txt and txt.index("(aus)") < i_bg and "(ohne),Background(/s/menue-7)" in txt
      and txt.index("WaitExten(5)") > i_bg, "Rückfall Background/WaitExten nach gescheitertem SpeechCreate")
check("SpeechBackground(/s/menue-7,5)" in txt, "Ansage mit SpeechBackground")
te = txt.split("exten => t,1,")[1].split("exten => i,1,")[0].splitlines()
check(te[0].startswith("Set(IVR_TRY=") and "SpeechDestroy()" in te[1] and "Set(IVR_SPRACHE=)" in te[2]
      and te[3].startswith(" same => n,GotoIf($[${IVR_TRY} < 2]?s,menu)"), f"Wiederholung baut die Sitzung ab, bevor es zurück zum Menü geht {te[:4]}")
check("ExecIf($[\"${IVR_SPRACHE}\" = \"1\"]?Set(IVR_SPRACHE=))" in te[2], "0 (Dienst nicht erreichbar) bleibt über Wiederholungen stehen")
check("Set(SPEECH_ENGINE(ziele)=ja:1|nein:0)" in txt and "SpeechBackground(${IVR_FRAGE},5)" in txt, "Nachfrage mit ja/nein")
check("Set(IVR_FRAGE=/s/menue-7-f-n21)" in txt and "Playback(/s/menue-7-v-n21)" in txt and "-v-2)" not in txt
      and "-f-2)" not in txt, "Sätze nur, wo vorhanden")
check("$[0${SPEECH_SCORE(0)} >= 700]" in txt, "Schwelle SICHER")
check("exten => n21,1,Goto(dial,21)" in z, "Name ohne Durchwahl: eigene Zeile n21")
check(not any(l.startswith(("exten => 21,", "exten => 22,", "exten => n22,")) for l in z),
      "ohne Durchwahl keine Zeile, die Tasten erreichen; n nur für Namen")
check(not any(l.startswith(("exten => 110", "exten => 112", "exten => *98", "exten => _")) for l in z),
      "keine Zeile 110/112/*98/Muster")
check("(menu)" in txt and "Set(SPEECH_DTMF_MAXLEN=1)" in txt and "Set(SPEECH_DTMF_TERMINATOR=#)" in txt,
      "menu-Marke, eine Taste ohne Durchwahl, # beendet")
check(txt.count("SpeechDestroy()") == 3, "SpeechDestroy beim Durchstellen, bei t und i")
mit_dw = "\n".join(kontexte([{**BSP, "direct": True, "keys": {**BSP["keys"], "#": {"action": "hangup"}}}],
                             ["21", "22"], akt, lambda m: "beep", namen=NB, satz=satz))
check("Set(SPEECH_DTMF_MAXLEN=)" in mit_dw and "Set(SPEECH_DTMF_TERMINATOR=A)" in mit_dw and "exten => 22,1" in mit_dw,
      "Durchwahl: mehrere Ziffern, # als Taste")
check("thomas:21|" in mit_dw and "exten => 21,1,Goto(dial,21)" in mit_dw and "n21" not in mit_dw,
      "Durchwahl: Name springt auf die Zeile der Nummer")
leer = {**BSP, "namen": False, "keys": {"1": {"action": "hangup"}}}
check("Speech" not in "\n".join(kontexte([leer], [], akt, lambda m: "beep", namen=NB)), "sprache ohne Wörter: wie bisher")

# --- Sätze je Menü (beide Betriebsarten) ---
F = "Thomas, richtig? Sagen Sie Ja oder drücken Sie die 1."
st = menue.satz_texte("menue", BSP, NB)
check(st == {"menue-7-v-1": "Ich verbinde mit Thomas.", "menue-7-f-1": F, "menue-7-f-2": "Verkauf, richtig? Sagen Sie Ja oder drücken Sie die 1.",
             "menue-7-v-n21": "Ich verbinde mit Thomas.", "menue-7-f-n21": F}, f"satz_texte: Datei -> Text {st}")
check(menue.satz_texte("ivr", {**BSP, "sprache": False}, NB) == {}, "satz_texte: ohne Spracherkennung keine Sätze")
check(menue.satz_texte("ivr", {**BSP, "sprache": False, "tts": {"text": "Hallo"}}, NB) == {"ivr-7-u": menue.UNGUELTIG},
      "satz_texte: mit Ansagetext der Satz ungültig")
check(menue.satz_texte("ivr", {**BSP, "sprache": False, "tts": {"text": " "}}, NB) == {}, "satz_texte: leerer Ansagetext ohne Satz")
check(menue.satz_texte("ivr", {**BSP, "namen": False, "keys": {"1": {"action": "hangup"}}}, NB) == {},
      "satz_texte: Erkennung ohne Wörter keine Sätze")
check(set(menue.satz_texte("ivr", BSP, NB)) == {s.replace("menue-", "ivr-") for s in st}, "satz_texte: Präfix ivr mit CME")
TT = {"text": "x", "voice": "de_DE-kerstin-low", "speed": 1.1}
check(menue.satz_stempel("A", TT) == {"text": "A", "voice": "de_DE-kerstin-low", "speed": 1.1}, "Stempel: Text, Stimme, Tempo")
check(menue.satz_stempel("A", None) == {"text": "A", "voice": "de_DE-thorsten-medium", "speed": 1.0}, "Stempel ohne tts: Vorgabe")
st_tt = menue.satz_texte("menue", {**BSP, "tts": TT}, NB)      # mit Ansagetext: dazu der Satz ungültig
check(st_tt == {**st, "menue-7-u": menue.UNGUELTIG}, "satz_texte mit Ansagetext")
alle = set(st_tt)
erz = {d: menue.satz_stempel(t, TT) for d, t in st_tt.items()}
check(menue.saetze_offen("menue", {**BSP, "tts": TT, "erzeugt_saetze": erz}, NB, alle.__contains__) == {}, "alle Sätze aktuell")
check(menue.saetze_offen("menue", {**BSP, "tts": TT, "erzeugt_saetze": erz}, NB, (alle - {"menue-7-f-2"}).__contains__)
      == {"menue-7-f-2": st["menue-7-f-2"]}, "fehlende Datei: offen")
check(set(menue.saetze_offen("menue", {**BSP, "tts": TT, "erzeugt_saetze": erz}, {"21": "Anna"}, alle.__contains__))
      == {"menue-7-v-1", "menue-7-f-1", "menue-7-v-n21", "menue-7-f-n21"}, "umbenannt: Sätze mit dem Namen offen")
check(len(menue.saetze_offen("menue", {**BSP, "tts": {**TT, "speed": 1.0}, "erzeugt_saetze": erz}, NB, alle.__contains__)) == 6,
      "andere Stimme oder Tempo: alle offen")
check(menue.saetze_offen("menue", {**BSP, "sprache": False}, NB, lambda d: False) == {}, "ohne Erkennung nichts offen")
s = Sprache(Path(tempfile.mkdtemp()))
wavs = s.saetze({"menue-7-f-2": "Verkauf?"}, TT)
check(list(wavs) == ["menue-7-f-2"] and wavs["menue-7-f-2"][:4] == b"RIFF", "Sätze vorlesen (Ersatz: Stille)")

# --- Dienst erreichbar? Wörter unbekannt? (HTTP auf demselben Port wie AEAP) ---
import http.server, threading, sprache_dienst
sprache_dienst.kennt = lambda w: w not in ("zzz", "qqq")
class Dienst(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        code, j = sprache_dienst.http_antwort(self.path)
        roh = json.dumps(j).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)
    def log_message(self, *a):
        pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Dienst)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(SPRACHE_HOST="127.0.0.1", SPRACHE_PORT=str(srv.server_address[1]))
check(menue.erkennung() is True, "Dienst erreichbar")
M2 = {**BSP, "id": 8, "keys": {"1": {"action": "hangup", "stichworte": ["Zzz", "Hallo"]}}}
MA = {**BSP, "id": 9, "sprache": False, "keys": {"1": {"action": "hangup", "stichworte": ["Qqq"]}}}
u = menue.unbekannte([BSP, M2, MA], {"21": "Thomas Zzz"})
check(u == {7: ["thomas zzz"], 8: ["thomas zzz", "zzz"], 9: []}, f"unbekannte Wörter je Menü (Name aus zwei Wörtern) {u}")
check(menue.unbekannte_namen(BSP, u[7]) == ["thomas zzz"] and menue.unbekannte_namen(M2, u[8]) == ["thomas zzz"],
      f"Namen unter den unbekannten Wörtern: Stichwort zzz nicht dabei {menue.unbekannte_namen(M2, u[8])}")
# Zwischenspeicher: gleiche Wörter, keine zweite Anfrage; ohne Menü mit Erkennung keine Anfrage
anfragen = []
_dienst = menue._dienst
menue._dienst = lambda pfad: (anfragen.append(pfad), _dienst(pfad))[1]
menue._CACHE.clear()
menue.erkennung(), menue.erkennung(), menue.unbekannte([M2], {}), menue.unbekannte([M2], {})
check(len(anfragen) == 2, f"Zwischenspeicher: je eine Anfrage {anfragen}")
anfragen.clear()
menue.unbekannte([MA], {"21": "Thomas"})
check(anfragen == [], "kein Menü mit Erkennung: keine Anfrage")
menue._dienst = _dienst
srv.shutdown()
srv.server_close()
check(menue.erkennung() is True, "Dienst aus, aber erst nach dem Zwischenspeichern bemerkt (30 s)")
menue._CACHE.clear()
check(menue.erkennung() is False, "Dienst aus: nicht erreichbar")
check(menue.unbekannte([BSP], NB) == {7: []}, "Dienst aus: keine unbekannten Wörter")
os.environ["SPRACHE_HOST"] = "host.invalid"
check(menue.erkennung() is False, "Name lässt sich nicht auflösen: nicht erreichbar")
print("ok")
