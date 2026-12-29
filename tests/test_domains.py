"""Domain-Regeln (domains.py): Normalisieren, Prüfen, Zeilen für sip-aliases.
Start: tests/run.sh test_domains"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import domains as D


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def test_normalisieren():
    check(D.normalisieren(" Fremd.TEST. ") == "fremd.test", "Kleinschreibung, Punkt, Leerraum")
    check(D.normalisieren("*.Example.com") == "*.example.com", "Stern bleibt")
    check(D.normalisieren("bücher.de") == "xn--bcher-kva.de", "IDN als Punycode")
    for schlecht in ("1.2.3.4", "*", "*.com", "a b.de", "", "example", "-x.de", "x..de"):
        try:
            D.normalisieren(schlecht)
            raise SystemExit(f"angenommen: {schlecht}")
        except ValueError as e:
            assert "Keine gültige Domain" in str(e), str(e)
    check(True, "ungültige Einträge abgelehnt")
    # wie Kamailio (re.subst /\.$//): genau ein Punkt am Ende fällt weg, zwei sind ungültig
    check(D.normalisieren("x.test.") == "x.test", "ein Punkt am Ende")
    for schlecht in ("x.test..", "*.x.test..", "x.test..."):
        try:
            D.normalisieren(schlecht)
            raise SystemExit(f"angenommen: {schlecht}")
        except ValueError:
            pass
    check(True, "zwei Punkte am Ende ungültig")


def test_regel():
    r = D.pruefen_regel({"modus": "ausser", "liste": "*.example.com, Spam.TEST; spam.test"})
    check(r == {"modus": "ausser", "liste": ["*.example.com", "spam.test"]}, "Regel normalisiert")
    eig = ["anlage.test", "sip.anlage.test"]
    check(D.erlaubt(r, "a.example.com", eig) == (False, "gesperrt durch *.example.com"), "Unterdomain gesperrt")
    check(D.erlaubt(r, "example.com", eig)[0] is True, "*.x trifft x nicht")
    check(D.erlaubt(r, "badexample.com", eig)[0] is True, "*.x trifft fooexample nicht")
    check(D.erlaubt(r, "SPAM.test.", eig)[0] is False, "Schreibweise egal")
    check(D.erlaubt(r, "spam.test..", eig)[0] is True, "zwei Punkte: nicht spam.test (wie Kamailio)")
    nur = D.pruefen_regel({"modus": "nur", "liste": []})
    check(D.erlaubt(nur, "fremd.test", eig) == (False, "nicht in der Liste"), "nur mit leerer Liste sperrt alles")
    check(D.erlaubt(D.pruefen_regel({"modus": "ausser", "liste": ["anlage.test"]}), "anlage.test", eig)
          == (True, "eigene Domain"), "eigene Domain immer erlaubt")
    check(D.erlaubt({"modus": "alle", "liste": []}, "x.de", eig) == (True, ""), "alle")
    nur2 = D.pruefen_regel({"modus": "nur", "liste": ["*.partner.de", "a.de"]})
    check(D.erlaubt(nur2, "x.partner.de", eig) == (True, "erlaubt durch *.partner.de"), "erlaubt durch Muster")
    check(D.erlaubt(nur2, "a.de", eig) == (True, "erlaubt durch a.de"), "erlaubt durch Eintrag")
    check(D.erlaubt(nur2, "partner.de", eig) == (False, "nicht in der Liste"), "nur: Basis nicht erlaubt")
    check(D.zeilen(r) == ["@m ausser", "@x *.example.com", "@x spam.test"], "Zeilen")
    check(D.zeilen({"modus": "alle", "liste": ["a.de"]}) == [], "alle: keine Zeilen")
    check(D.zeilen(nur) == ["@m nur"], "nur ohne Liste")


def test_grenzen():
    for schlecht in ({"modus": "x", "liste": []}, {"modus": "nur", "liste": [f"a{i}.de" for i in range(201)]}):
        try:
            D.pruefen_regel(schlecht)
            raise SystemExit("angenommen")
        except ValueError:
            pass
    check(len(D.pruefen_regel({"modus": "nur", "liste": [f"a{i}.de" for i in range(200)]})["liste"]) == 200, "200 gehen")
    check(D.pruefen_regel({"liste": ["a.de"]})["modus"] == "alle", "Standardmodus alle")


def test_htable():
    import importlib.util, tempfile
    from pathlib import Path
    sp = importlib.util.spec_from_file_location("p2h", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "kamailio", "passwd2htable.py"))
    p2h = importlib.util.module_from_spec(sp); sp.loader.exec_module(p2h)
    d = Path(tempfile.mkdtemp())
    (d / "al").write_text("version:1\n@m nur\n@x *.example.com\n@x fremd.test\n@x 1.2.3.4\n@m quatsch\n")
    check(p2h.aliases(d / "al", d) == 0, "aliases ok")
    tab = (d / "sip_alias").read_text()
    check("@m:0:0:nur:0\n" in tab, f"@m nur {tab}")
    check("@x=*.example.com:0:0:1:0\n" in tab and "@x=fremd.test:0:0:1:0\n" in tab, "@x-Einträge")
    check("1.2.3.4" not in tab and "quatsch" not in tab, "IP und ungültiger Modus fehlen")
    (d / "al2").write_text("version:1\n@m ausser\n")
    p2h.aliases(d / "al2", d)
    check("@m:0:0:ausser:0\n" in (d / "sip_alias").read_text(), "@m ausser")
    # Wahlberechtigung „Nur intern“: @i <nummer>, nur Ziffern; eine Adresse "i" bleibt davon unberührt
    (d / "al3").write_text("version:1\nanna 21 Anna\n@i 22\n@i 2x\n@i\ni 23\n")
    p2h.aliases(d / "al3", d)
    tab = (d / "sip_alias").read_text()
    check("@i=22:0:0:1:0\n" in tab and "@i=2x" not in tab and "@i=21" not in tab, "@i nur mit Ziffern")
    check("\ni:0:0:23:0\n" in tab and "anna:0:0:21:0\n" in tab, "Adressen neben @i")


def test_falsche_typen():
    for schlecht in (["x"], "nur", 5, {"modus": 5}, {"liste": 5}, {"liste": [5]}, {"liste": [None]}, {"liste": {"a": 1}},
                     {"modus": ["nur"]}):
        try:
            D.pruefen_regel(schlecht)
            raise SystemExit(f"angenommen: {schlecht!r}")
        except ValueError:
            pass
    check(D.pruefen_regel(None) == {"modus": "alle", "liste": []}, "None = Standard")
    check(D.pruefen_regel({"modus": "nur", "liste": None})["liste"] == [], "liste None = leer")


test_falsche_typen()
test_normalisieren()
test_htable()
test_regel()
test_grenzen()
print("ok")
