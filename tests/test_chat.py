"""Chat intern, Kern (chat.py): Speicher, Senden, Abholen, Status, Aufräumen.
Start: tests/run.sh test_chat"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import chat as C


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


T0 = 1_800_000_000.0


class Uhr:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


def neu():
    pfad = Path(tempfile.mkdtemp()) / "telrise-chat.db"
    uhr = Uhr()
    return C.Chat(pfad, uhr=uhr), uhr, pfad


def fehler(text):
    try:
        C.pruefe_text(text)
    except C.ChatFehler as e:
        return str(e)
    return None


def test_text_pruefung():
    check(C.pruefe_text("a\r\nb ") == "a\nb", "CRLF wird LF, außen getrimmt")
    check(C.pruefe_text("a\rb") == "a\nb", "CR wird LF")
    check(len(C.pruefe_text("😀" * 2000)) == 2000, "2000 Emoji ok")
    check(fehler("x" * 2001) == "Text zu lang (höchstens 2000 Zeichen).", "2001 abgelehnt")
    check(fehler("   ") == "Text fehlt.", "nur Leerzeichen abgelehnt")
    check(fehler("a\x00b") == "Text enthält ungültige Zeichen.", "NUL abgelehnt")
    check(fehler("a\x1bb") == "Text enthält ungültige Zeichen.", "ESC abgelehnt")
    check(C.pruefe_text("a\tb") == "a\tb", "Tab ok")


def test_senden_abholen_zugestellt():
    c, uhr, _ = neu()
    s0 = c.stand
    m = c.senden("21", "22", "Hallo")
    check(m["von"] == "21" and m["an"] == "22" and m["text"] == "Hallo", "Nachricht gespeichert")
    check(m["zugestellt"] is None and m["gelesen"] is None, "noch nicht zugestellt")
    uhr.t += 5
    a = c.abholen("22", 0)
    check(len(a["nachrichten"]) == 1 and a["nachrichten"][0]["zugestellt"] == uhr.t,
          "Empfänger bekommt sie mit zugestellt")
    check(a["zugestellt_an"] == ["21"], "Absender wird gemeldet")
    check(a["stand"] == c.stand and not a["mehr"], "Stand und mehr")
    b = c.abholen("21", s0)
    check(len(b["nachrichten"]) == 1 and b["nachrichten"][0]["zugestellt"] == uhr.t,
          "Absender sieht zugestellt")
    check(b["zugestellt_an"] == [], "Absender stellt nichts zu")
    z = c.abholen("22", 0)
    check(z["zugestellt_an"] == [] and z["stand"] == a["stand"], "zweites Abholen ändert nichts")


def test_gelesen_nur_eigene():
    c, uhr, _ = neu()
    m = c.senden("21", "22", "Hallo")
    check(c.gelesen("23", "21", m["id"]) == [], "Fremder ändert nichts")
    check(c.gelesen("21", "21", m["id"]) == [], "Absender ändert nichts")
    uhr.t += 3
    check(c.gelesen("22", "21", m["id"]) == ["21"], "Empfänger markiert")
    n = c.abholen("21", 0)["nachrichten"][0]
    check(n["gelesen"] == uhr.t and n["zugestellt"] == uhr.t, "gelesen und zugestellt gesetzt")
    check(c.gelesen("22", "21", m["id"]) == [], "Wiederholung ändert nichts")


def test_seiten():
    c, _, _ = neu()
    for i in range(1203):
        c.senden("21", "22", f"n{i}")
    ids, seit, mehr = [], 0, []
    for _ in range(3):
        a = c.abholen("22", seit, grenze=500)
        ids += [n["id"] for n in a["nachrichten"]]
        mehr.append(a["mehr"])
        seit = a["stand"]
    check(len(ids) == 1203 and len(set(ids)) == 1203, "1203 verschiedene IDs")
    check(mehr == [True, True, False], "mehr nur bei den ersten beiden")
    check(c.abholen("22", seit)["nachrichten"] == [], "danach nichts mehr")


def test_stand_sinkt_nie():
    c, uhr, pfad = neu()
    c.senden("21", "22", "a")
    c.senden("21", "22", "b")
    vorher = c.stand
    uhr.t += 2 * 86400
    check(c.aufraeumen(1) == 2, "beide gelöscht")
    check(c.stand == vorher, "Stand bleibt")
    c2 = C.Chat(pfad, uhr=uhr)
    check(c2.stand >= vorher, "nach Neustart nicht kleiner")
    m = c2.senden("21", "22", "c")
    check(c2.stand > vorher and c2.abholen("22", vorher)["nachrichten"][0]["id"] == m["id"],
          "neue Nachricht mit größerem Stand, alter Client sieht sie")


def test_einzelnes_surrogat_abgelehnt():
    check(fehler("a\ud800b") == "Text enthält ungültige Zeichen.", "einzelnes Surrogat abgelehnt")
    c, _, _ = neu()
    try:
        c.senden("21", "22", "\udc00")
        check(False, "senden mit Surrogat muss scheitern")
    except C.ChatFehler:
        check(True, "senden mit Surrogat -> ChatFehler")
    check(C.pruefe_text("😀") == "😀", "Emoji (gültiges Paar) bleibt ok")


def test_normalisierung():
    c, _, _ = neu()
    c.senden("+4930274191283", "22", "Hallo")
    a = c.abholen("030274191283", 0)
    check(len(a["nachrichten"]) == 1 and a["nachrichten"][0]["von"] == "74191283",
          "normalisiert gespeichert und gefunden")


def test_papierkorb():
    c, uhr, _ = neu()
    m1 = c.senden("21", "22", "eins")
    m2 = c.senden("22", "21", "zwei")
    ids = lambda nr: sorted(m["id"] for m in c.abholen(nr, 0)["nachrichten"])
    s = c.stand
    check(c.loeschen("21", "22", "papierkorb", 10**6) > s, "Stand steigt")
    korb, weg = c.loeschungen("21")
    check(korb["22"]["bis"] == m2["id"] and not weg, "Papierkorb endet bei der letzten vorhandenen Nachricht")
    check(c.loeschungen("22") == ({}, {}), "Gegenseite merkt nichts")
    c.loeschen("21", "22", "zurueck")
    check(c.loeschungen("21") == ({}, {}), "wiederhergestellt")
    c.loeschen("21", "22", "papierkorb", m1["id"])
    c.loeschen("21", "22", "endgueltig")
    check(ids("21") == [m2["id"]] and ids("22") == [m1["id"], m2["id"]], "endgültig nur für die eigene Nummer")
    m3 = c.senden("22", "21", "drei")
    check(ids("21") == [m2["id"], m3["id"]], "neue Nachricht erscheint wieder")
    c.loeschen("22", "21", "papierkorb", m1["id"])
    uhr.t += 31 * 86400
    c.aufraeumen(90)
    check(ids("22") == [m2["id"], m3["id"]], "Papierkorb nach 30 Tagen geleert")
    check(c._c.execute("SELECT COUNT(*) FROM nachricht").fetchone()[0] == 2, "von beiden gelöscht: ganz weg")
    try:
        c.loeschen("21", "22", "unsinn"); check(False, "unbekannte Aktion")
    except C.ChatFehler:
        check(True, "unbekannte Aktion abgelehnt")


def test_papierkorb_adresse():
    c, uhr, _ = neu()
    m1 = c.senden("21", "Anna@example.net", "eins", "x@anlage.test")
    c.loeschen("21", "anna@example.net", "papierkorb", m1["id"])
    check(list(c.loeschungen("21")[0]) == ["anna@example.net"], "Adresse im Papierkorb")
    c.loeschen("21", "anna@example.net", "endgueltig")
    check([x["id"] for x in c.ausgang()] == [m1["id"]], "wartende Nachricht geht noch hinaus")
    check(c.abholen("21", 0, adressen=True)["nachrichten"] == [], "für die Nummer weg")
    c.ausgang(bis=m1["id"])
    c.aufraeumen(90)
    check(c._c.execute("SELECT COUNT(*) FROM nachricht").fetchone()[0] == 0, "nach dem Versand ganz weg")


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("alle ok")
