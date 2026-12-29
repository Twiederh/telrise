"""Besetztanzeige, Kern (praesenz.py): Zustand, Einstellungen, Liste.
Start: tests/run.sh test_praesenz"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["TZ"] = "Europe/Berlin"
import db as DB
import geheim
import praesenz as P


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


T0 = 1_800_000_000.0


class Uhr:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


def neu(nummern=None, heranholen=False):
    d = Path(tempfile.mkdtemp())
    uhr = Uhr()
    lst = nummern if nummern is not None else [
        {"number": "21", "name": "Thomas"}, {"number": "22", "name": "Küche"},
        {"number": "23", "name": "Büro"}]
    box = {"n": lst}
    p = P.Praesenz(DB.open_db(d), lambda: box["n"], geheim.Geheim(d / "anlage.key"),
                   uhr=uhr, heranholen=heranholen)
    p.quelle_status("ami", True)
    return p, uhr, box


def warte(p):
    """wartet auf den Lesefaden der Anschlussliste (liest im Hintergrund neu)"""
    t = p._nr_faden
    if t is not None:
        t.join(5)
    return t


def test_normal():
    check(P.normal("+49 3027 4191283") == "74191283", "normal lang")
    check(P.normal("21") == "21", "normal kurz")
    check(P.normal("4191283") == "4191283", "normal sieben Ziffern")


def test_vorrang():
    p, uhr, _ = neu()
    p.gespraech("ami", "22", "k1", "spricht")
    p.gespraech("ami", "22", "k2", "klingelt")
    check(p.zustand("22") == ("spricht", None), "spricht vor klingelt")
    p.gespraech("ami", "22", "k1", "gehalten")
    check(p.zustand("22") == ("gehalten", None), "gehalten vor klingelt")
    p.gespraech("ami", "22", "k1", None)
    p.gespraech("ami", "22", "k2", None)
    p.kalender_intervalle("22", "q1", [(T0 - 60, T0 + 600)])
    check(p.zustand("22") == ("termin", T0 + 600), "termin mit bis")
    p.gespraech("ami", "22", "k2", "klingelt")
    check(p.zustand("22") == ("klingelt", None), "klingelt vor termin")


def test_mehrere_kanaele():
    p, _, _ = neu()
    p.gespraech("ami", "21", "a", "spricht")
    p.gespraech("ami", "21", "b", "klingelt")
    p.gespraech("ami", "21", "b", None)
    check(p.zustand("21")[0] == "spricht", "ein Kanal spricht")
    p.gespraech("ami", "21", "a", None)
    p.gespraech("ami", "21", "b", None)
    check(p.zustand("21")[0] == "frei", "alle weg = frei")


def test_kanal_unbekannt():
    p, _, _ = neu()
    p.gespraech("ami", "22", "22", "unbekannt")
    check(p.zustand("22") == ("unbekannt", None), "Kanal unbekannt: nie frei")
    check(p.zustand("21")[0] == "frei", "andere Nummer unberührt")
    p.kalender_intervalle("22", "q", [(T0 - 60, T0 + 600)])
    check(p.zustand("22") == ("termin", T0 + 600), "Termin läuft: termin")
    p.gespraech("ami", "22", "k", "klingelt")
    check(p.zustand("22")[0] == "klingelt", "echtes Gespräch gewinnt gegen unbekannt und Termin")
    p.gespraech("kamailio", "22", "k2", "spricht")
    check(p.zustand("22")[0] == "spricht", "spricht von Kamailio gewinnt")
    p.gespraech("ami", "22", "k", None)
    p.gespraech("kamailio", "22", "k2", None)
    p.kalender_intervalle("22", "q", [])
    check(p.zustand("22")[0] == "unbekannt", "nach dem Gespräch wieder unbekannt")
    p.gespraech("ami", "22", "22", None)
    check(p.zustand("22")[0] == "frei", "Kanal weg: frei")
    try:
        p.gespraech("ami", "22", "x", "quatsch")
        check(False, "unbekannter Wert abgelehnt")
    except ValueError:
        check(True, "unbekannter Wert abgelehnt")


def test_unbekannt_bleibt_nach_rueckkehr_der_quelle():
    p, _, _ = neu()
    p.quelle_status("ami", False)
    p.gespraech("ami", "21", "21", "spricht")        # A liefert
    p.gespraech("ami", "22", "22", "unbekannt")      # B: Abo 403
    p.quelle_status("ami", True)
    p.quelle_status("ami", False)                    # Ausfall (terminated, Neustart)
    check(p.zustand("21")[0] == "unbekannt", "A: Quelle weg = unbekannt")
    p.quelle_status("ami", True)                     # nur A liefert wieder
    check(p.zustand("22") == ("unbekannt", None), "B bleibt unbekannt, nicht frei")
    check(p.zustand("21")[0] == "frei", "A: altes Gespräch ist weg")
    p.gespraech("ami", "22", "22", None)             # B liefert später doch
    check(p.zustand("22")[0] == "frei", "B nach Abo: frei")


def test_quelle_weg():
    p, _, _ = neu()
    p.gespraech("ami", "22", "a", "spricht")
    p.quelle_status("ami", False)
    check(p.zustand("22")[0] == "unbekannt", "Quelle weg: unbekannt")
    p.kalender_intervalle("23", "q", [(T0 - 1, T0 + 100)])
    check(p.zustand("23")[0] == "termin", "Termin zählt trotzdem")
    p.quelle_status("ami", True)
    check(p.zustand("22")[0] == "frei", "Quelle da, Kanal war gelöscht: frei")


def test_nie_frei_ohne_quelle():
    p, _, _ = neu()
    p.quelle_status("ami", False)
    check(p.zustand("21")[0] == "unbekannt", "ohne Quelle nie frei")
    p.quelle_status("ami", True)
    check(p.zustand("21")[0] == "frei", "Quelle da: frei")


def test_unsichtbar():
    p, _, _ = neu()
    p.setze_unsichtbar("22", True)
    p.gespraech("ami", "22", "a", "spricht")
    k = {e["nummer"]: e for e in p.liste("21")["kollegen"]}
    check("22" in k and k["22"]["zustand"] == "unbekannt" and "bis" not in k["22"],
          "unsichtbar: unbekannt, Eintrag bleibt")
    p.kalender_intervalle("22", "q", [(T0 - 1, T0 + 100)])
    k = {e["nummer"]: e for e in p.liste("21")["kollegen"]}
    check(k["22"]["zustand"] == "unbekannt" and "bis" not in k["22"], "auch mit Termin")
    check(p.liste("22")["unsichtbar"] is True, "eigene Liste zeigt unsichtbar")


def test_fest_unsichtbar():
    p, _, _ = neu()
    p.setze_admin("22", False, True)
    try:
        p.setze_unsichtbar("22", False)
        raise SystemExit("kein Gesperrt")
    except P.Gesperrt:
        pass
    check(p.liste("22")["unsichtbar_fest"] is True, "unsichtbar_fest sichtbar")
    k = {e["nummer"]: e for e in p.liste("21")["kollegen"]}
    check(k["22"]["zustand"] == "unbekannt", "fest unsichtbar: unbekannt")


def test_verborgen():
    p, _, _ = neu()
    p.setze_admin("23", True, False)
    check([e["nummer"] for e in p.liste("21")["kollegen"]] == ["22"], "23 fehlt")
    check(any(a["nummer"] == "23" and a["verborgen"] for a in p.admin()), "admin() zeigt es")
    p.setze_admin("23", True, True)
    p.setze_verborgen("23", False)
    check(not p.verborgene() and p.admin()[-1]["unsichtbar_fest"], "Haken am Anschluss lässt „fest unsichtbar“ stehen")
    p.setze_verborgen("23", True)
    check(p.verborgene() == {"23"} and not p.abonnierbar("23"), "Haken aus: nicht in der Liste, keine BLF")


def test_auswahl():
    p, _, _ = neu()
    p.setze_auswahl("21", aus=["22"], reihenfolge=["23", "22"])
    ks = p.liste("21")["kollegen"]
    check([e["nummer"] for e in ks] == ["23", "22"], "Reihenfolge")
    check(ks[1]["ausgeblendet"] is True and ks[0]["ausgeblendet"] is False, "ausgeblendet")
    check(all(e["nummer"] != "21" for e in ks), "eigene Nummer nie drin")
    r = p.liste("21")
    check(r["ok"] is True and r["heranholen"] is False and "stand" in r, "Kopf der Liste")
    p2, _, _ = neu(heranholen=True)
    check(p2.liste("21")["heranholen"] is True, "heranholen")


def test_nummern_folgen():
    p, uhr, box = neu()
    p.setze_auswahl("21", aus=["22"], reihenfolge=["22"])
    box["n"] = [{"number": "21", "name": "Thomas"}, {"number": "24", "name": "Neu"}]
    check(len(p.liste("21")["kollegen"]) == 2, "vor 60 s noch alt")
    uhr.t += 61
    p.liste("21")        # stößt das Neulesen an, der alte Stand gilt noch
    warte(p)
    ks = p.liste("21")["kollegen"]
    check([e["nummer"] for e in ks] == ["24"], "22/23 weg, 24 neu")
    box["n"].append({"number": "22", "name": "Küche"})
    uhr.t += 61
    p.liste("21")
    warte(p)
    check([e["nummer"] for e in p.liste("21")["kollegen"]] == ["22", "24"], "22 zurück, Auswahl gilt")


def test_stand_und_beobachter():
    p, _, _ = neu()
    n = []
    p.beobachter.append(lambda: n.append(1))
    p.beobachter.append(lambda: n.append(2))
    s0 = p.stand
    p.gespraech("ami", "22", "a", "klingelt")
    check(p.stand == s0 + 1 and n == [1, 2], "ein Wechsel: ein Schritt, beide Beobachter")
    p.gespraech("ami", "22", "a", "klingelt")
    p.gespraech("ami", "22", "b", "klingelt")
    check(p.stand == s0 + 1 and n == [1, 2], "gleicher Zustand: keine Änderung")
    p.gespraech("ami", "22", "a", "spricht")
    check(p.stand == s0 + 2, "neuer Zustand zählt")


def test_termin_ende_und_bis():
    p, uhr, _ = neu()
    # 2027-01-15 11:00 UTC = 12:00 Berlin
    import calendar
    t = calendar.timegm((2027, 1, 15, 11, 0, 0))
    uhr.t = t
    p.kalender_intervalle("22", "q", [(t - 10, t + 1800)])
    k = {e["nummer"]: e for e in p.liste("21")["kollegen"]}
    check(k["22"]["zustand"] == "termin" and k["22"]["bis"] == "12:30", "bis als Ortszeit")
    uhr.t = t + 1801
    check(p.zustand("22")[0] == "frei", "Termin vorbei")
    p.kalender_intervalle("22", "q", [(t, t + 7200)])
    uhr.t = t + 5
    p.kalender_weg("22", "q")
    check(p.zustand("22")[0] == "frei", "kalender_weg")


def test_nummern_fehler_wiederholt_erst_nach_intervall():
    d = Path(tempfile.mkdtemp())
    uhr = Uhr()
    zustand = {"fehler": False, "aufrufe": 0}

    def nummern():
        zustand["aufrufe"] += 1
        if zustand["fehler"]:
            raise OSError("weg")
        return [{"number": "21", "name": "Thomas"}, {"number": "22", "name": "Küche"}]

    p = P.Praesenz(DB.open_db(d), nummern, geheim.Geheim(d / "anlage.key"), uhr=uhr)
    check([e["nummer"] for e in p.liste("21")["kollegen"]] == ["22"], "erstes Lesen gleich")
    zustand["fehler"] = True
    uhr.t += P.NUMMERN_TTL + 1
    n0 = zustand["aufrufe"]
    ks = p.liste("21")["kollegen"]
    warte(p)
    check(zustand["aufrufe"] == n0 + 1 and [e["nummer"] for e in ks] == ["22"], "Fehler: alter Stand bleibt")
    for _ in range(5):
        p.liste("21")
        p.anschluss_nummern()
        warte(p)
    check(zustand["aufrufe"] == n0 + 1, "kein weiterer Versuch innerhalb des Intervalls")
    zustand["fehler"] = False
    uhr.t += P.NUMMERN_TTL + 1
    p.liste("21")
    warte(p)
    check(zustand["aufrufe"] == n0 + 2, "nach dem Intervall wieder ein Versuch")


def test_nummern_fehler_beim_start_blockiert_nicht_weiter():
    d = Path(tempfile.mkdtemp())
    uhr = Uhr()
    n = {"a": 0}

    def nummern():
        n["a"] += 1
        raise OSError("weg")

    p = P.Praesenz(DB.open_db(d), nummern, geheim.Geheim(d / "anlage.key"), uhr=uhr)
    p.anschluss_nummern()
    uhr.t += P.NUMMERN_TTL + 1
    t0 = n["a"]
    p.anschluss_nummern()
    check(p._nr_faden is not None, "nach dem Startfehler liest ein Hintergrundfaden")
    warte(p)
    check(n["a"] == t0 + 1, "ein Versuch")


def test_nummern_lesen_ohne_lock_und_ohne_warten():
    import threading, time
    d = Path(tempfile.mkdtemp())
    uhr = Uhr()
    frei = threading.Event()
    box = {"langsam": False}

    def nummern():
        if box["langsam"]:
            frei.wait(10)
        return [{"number": "21", "name": "Thomas"}, {"number": "22", "name": "Küche"}]

    p = P.Praesenz(DB.open_db(d), nummern, geheim.Geheim(d / "anlage.key"), uhr=uhr)
    box["langsam"] = True
    uhr.t += P.NUMMERN_TTL + 1
    t0 = time.time()
    p.anschluss_nummern()            # stößt das Lesen an, kehrt sofort zurück
    check(time.time() - t0 < 1.0, "Aufrufer wartet nicht auf die Quelle")
    ergebnis = []
    th = threading.Thread(target=lambda: ergebnis.append(p.gespraech("ami", "22", "k", "klingelt")))
    th.start()
    th.join(2)
    check(not th.is_alive(), "globaler Lock frei, während die Quelle noch liest")
    frei.set()
    warte(p)


def test_beobachter_fehler_bricht_nicht_ab():
    p, _, _ = neu()
    n = []

    def kaputt():
        raise RuntimeError("x")
    p.beobachter.append(kaputt)
    p.beobachter.append(lambda: n.append(1))
    p.gespraech("ami", "22", "a", "klingelt")
    check(n == [1], "weitere Beobachter laufen trotz Fehler")


def test_ohne_geraet_nicht_frei():
    d = Path(tempfile.mkdtemp())
    uhr, an, rufe = Uhr(), {"w": {"21"}}, []
    p = P.Praesenz(DB.open_db(d), lambda: [{"number": "21", "name": "A"}, {"number": "22", "name": "B"}],
                   geheim.Geheim(d / "anlage.key"), uhr=uhr, angemeldet=lambda: an["w"])
    p.quelle_status("ami", True)
    p.beobachter.append(lambda: rufe.append(1))
    check(p.zustand("21")[0] == "frei", "mit angemeldetem Gerät frei")
    check(p.zustand("22")[0] == "unbekannt", "ohne angemeldetes Gerät unbekannt statt frei")
    p.gespraech("ami", "22", "k1", "spricht")
    check(p.zustand("22")[0] == "spricht", "ein Gespräch zählt trotzdem")
    p.gespraech("ami", "22", "k1", None)
    an["w"] = {"21", "22"}
    n = len(rufe)
    p.geraete_geaendert()
    check(p.zustand("22")[0] == "frei" and len(rufe) == n + 1, "nach der Anmeldung frei, Beobachter geweckt")
    an["w"] = set()
    uhr.t += 30
    p.tick()
    check(p.zustand("21")[0] == "unbekannt", "Anmeldung abgelaufen: beim nächsten Takt unbekannt")
    an["w"] = None
    uhr.t += 30
    check(p.zustand("21")[0] == "frei", "Anmeldungen nicht bekannt: Regel gilt nicht")


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("alle ok")
