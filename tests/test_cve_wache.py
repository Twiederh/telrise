"""Prüfung auf Sicherheitslücken (cve_wache.py): Auswertung der Meldungen, Mail je neuer Meldung, Statuszeile"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cve_wache as c          # noqa: E402
import setupstatus             # noqa: E402


def e(bereich, fix):
    return {"vulnerable_version_range": bereich, "patched_versions": fix}


ZWEIGE = [e("< 20.20.1", "20.20.1"), e(">= 21.0.0, < 21.12.3", "21.12.3"), e(">= 22.0.0, < 22.10.1", "22.10.1"),
          e("< 20.7-cert11", "20.7-cert11")]
# korrigierte Version im eigenen Zweig entscheidet
assert c.betroffen("20.6.0", ZWEIGE, 1) is True
assert c.betroffen("20.22.0", ZWEIGE, 1) is False
assert c.betroffen("22.10.0", ZWEIGE, 1) is True
assert c.betroffen("22.10.1", ZWEIGE, 1) is False
# neuerer Zweig als alle Korrekturen: Bereiche treffen nicht
assert c.betroffen("24.0.0", ZWEIGE, 1) is False
# Lücke erst ab 21: 20.x nicht betroffen
assert c.betroffen("20.22.0", [e(">= 21.0.0, < 21.12.3", "21.12.3")], 1) is False
assert c.betroffen("21.5.0", [e(">= 21.0.0, < 21.12.3", "21.12.3")], 1) is True
# alter Zweig ohne eigene Korrektur
assert c.betroffen("18.9.0", [e("< 20.20.1", "20.20.1")], 1) is True
# Certified-Ausgaben zählen nicht
assert c.betroffen("20.22.0", [e("< 20.7-cert11", "20.7-cert11")], 1) is False
# nicht lesbar: nicht zu entscheiden
assert c.betroffen("22.12.0", [e("all versions", "")], 1) is None
assert c.betroffen("22.12.0", [], 1) is None
assert c.betroffen("unbekannt", ZWEIGE, 1) is None
# Kamailio: Zweig = zwei Stellen
K = [e("< 6.0.5", "6.0.5, 6.1.1")]
assert c.betroffen("6.0.1", K, 2) is True and c.betroffen("6.0.9", K, 2) is False
assert c.betroffen("6.1.0", K, 2) is True and c.betroffen("6.1.6", K, 2) is False
assert c.betroffen("5.8.2", K, 2) is True
assert c.betroffen("6.0.1", [e("<= 6.0.1", "")], 2) is True and c.betroffen("6.0.2", [e("<= 6.0.1", "")], 2) is False


def meldung(nr, stufe, eintraege, **mehr):
    return {"ghsa_id": f"GHSA-{nr}", "cve_id": f"CVE-2026-{nr}", "severity": stufe, "summary": f"Titel {nr}",
            "html_url": f"https://github.com/x/security/advisories/GHSA-{nr}", "published_at": f"2026-10-{nr:02d}T00:00:00Z",
            "vulnerabilities": eintraege, **mehr}


M = [meldung(1, "high", ZWEIGE), meldung(2, "critical", [e("< 22.13.0", "22.13.0")]), meldung(3, "medium", [e("< 99.0.0", "")]),
     meldung(4, "high", [e("< 99.0.0", "")], withdrawn_at="2026-11-01T00:00:00Z"), meldung(5, "low", ZWEIGE), "kaputt"]
t = c.auswerten("Asterisk", "22.12.0", 1, M)
assert [x["id"] for x in t] == ["GHSA-2"] and t[0]["behoben"] == "22.13.0" and t[0]["stufe"] == "critical" and t[0]["sicher"]
t = c.auswerten("Asterisk", "20.6.0", 1, M)
assert [x["id"] for x in t] == ["GHSA-2", "GHSA-1"] and t[1]["behoben"] == "20.20.1", t    # neueste zuerst
assert t[0]["behoben"] == "22.13.0"     # kein Zweig 20 genannt: nächste höhere

# Bau-Umgebung des Projekts (GHSA-h382-r257-mcc7): nicht melden; mit Version oder anderem Eintrag daneben schon
CI = {"package": {"ecosystem": "ci", "name": "Asterisk"}, **e("N/A", "N/A")}
assert c.auswerten("Asterisk", "22.12.0", 1, [meldung(9, "critical", [CI])]) == []
for eintraege in ([{**CI, **e("< 22.13.0", "")}], [CI, e("< 22.13.0", "22.13.0")], [e("N/A", "N/A")], []):
    assert len(c.auswerten("Asterisk", "22.12.0", 1, [meldung(9, "critical", eintraege)])) == 1, eintraege


class Db:
    def get(self, name, standard=None):
        return {"email": "admin@example.org"} if name == "telrise-acme" else standard


os.environ["VM_SMTP_HOST"], os.environ["VM_SMTP_USER"] = "smtp.example.org", "anlage"
with tempfile.TemporaryDirectory() as tmp:
    mails, quelle, version = [], {"asterisk/asterisk": M, "kamailio/kamailio": []}, {"Asterisk": "22.12.0", "Kamailio": "6.0.9"}

    def abruf(repo):
        if quelle[repo] is None:
            raise OSError("kein Netz")
        return quelle[repo]

    def wache():
        return c.Wache(Db(), Path(tmp), senden=lambda an, betreff, text: mails.append((an, betreff, text)), abruf=abruf,
                       versionen={k: (lambda k=k: version[k]) for k in version})

    w = wache()
    assert w.zustand()["zeit"] is None
    assert w.pruefen(1000.0) is True
    assert len(mails) == 1 and mails[0][0] == ["admin@example.org"], mails
    assert "1 schwerwiegende" in mails[0][1] and "CVE-2026-2" in mails[0][2] and "22.13.0" in mails[0][2] and "kritisch" in mails[0][2]
    assert "CVE-2026-1" not in mails[0][2]
    z = w.zustand()
    assert z["zeit"] == 1000.0 and [x["id"] for x in z["treffer"]] == ["GHSA-2"] and z["versionen"]["Kamailio"] == "6.0.9"
    # dieselbe Meldung nicht noch einmal, auch nicht nach einem Neustart
    assert w.pruefen(2000.0) and len(mails) == 1
    w = wache()
    assert w.pruefen(3000.0) and len(mails) == 1
    # neue Meldung: nur sie
    M.append(meldung(6, "high", [e("< 22.12.1", "22.12.1")]))
    assert w.pruefen(4000.0) and len(mails) == 2 and "CVE-2026-6" in mails[1][2] and "CVE-2026-2 " not in mails[1][2]
    # Abruf scheitert: Stand bleibt, keine Mail, Rückgabe False
    quelle["asterisk/asterisk"] = None
    assert w.pruefen(5000.0) is False and len(mails) == 2
    z = w.zustand()
    assert len(z["treffer"]) == 2 and z["fehler"] and z["zeit"] == 5000.0      # Kamailio wurde geprüft
    quelle["asterisk/asterisk"] = M
    # Update eingespielt: nichts mehr offen; nach einem Rückschritt wieder melden
    version["Asterisk"] = "22.13.0"
    assert w.pruefen(6000.0) and len(mails) == 2 and w.zustand()["treffer"] == [] and w.gemeldet == set()
    version["Asterisk"] = "22.12.0"
    assert w.pruefen(7000.0) and len(mails) == 3 and "2 schwerwiegende" in mails[2][1]
    # Version nicht lesbar (Dienst startet noch): Fehler, letzter Stand bleibt
    version["Asterisk"] = ""
    assert w.pruefen(8000.0) is False and len(w.zustand()["treffer"]) == 2 and len(mails) == 3
    version["Asterisk"] = "22.12.0"
    # ohne Empfänger oder Mailversand: nichts gemerkt, später nachgeholt
    del os.environ["VM_SMTP_HOST"]
    M.append(meldung(7, "high", [e("< 22.12.1", "22.12.1")]))
    assert w.pruefen(9000.0) and len(mails) == 3 and "GHSA-7" not in w.gemeldet
    os.environ["VM_SMTP_HOST"] = "smtp.example.org"
    assert w.pruefen(9500.0) and len(mails) == 4 and "CVE-2026-7" in mails[3][2]

    # Zweiter Server in Bereitschaft: prüft, schickt aber nichts, auch nicht nach dem Umschalten; Neues danach schon
    with tempfile.TemporaryDirectory() as t2:
        passiv, m2 = [True], []
        b = c.Wache(w.db, Path(t2), senden=lambda *a: m2.append(a), abruf=w.abruf, versionen=w.versionen, bereitschaft=lambda: passiv[0])
        assert b.pruefen(9600.0) and not m2 and b.zustand()["treffer"] and "GHSA-7" in b.gemeldet
        passiv[0] = False
        assert b.pruefen(9700.0) and not m2
        M.append(meldung(8, "high", [e("< 22.12.1", "22.12.1")]))
        assert b.pruefen(9800.0) and len(m2) == 1 and "CVE-2026-8" in m2[0][2]
        M.pop()

    # Statuszeile
    def zeile_aus(z, jetzt):
        rows = []
        setupstatus.cve_zeile(lambda id_, area, title, state, detail, **m: rows.append((id_, state, detail)), z, jetzt)
        return rows[0]

    r = zeile_aus(w.zustand(), 9600.0)
    assert r[0] == "cve" and r[1] == setupstatus.BAD and "Asterisk 22.12.0: 3" in r[2] and "22.13.0" in r[2], r
    version["Asterisk"] = "22.13.0"
    w.pruefen(10000.0)
    r = zeile_aus(w.zustand(), 10100.0)
    assert r[1] == setupstatus.OK and "Asterisk 22.13.0" in r[2] and "Kamailio 6.0.9" in r[2], r
    assert zeile_aus(w.zustand(), 10000.0 + 4 * 86400)[1] == setupstatus.WARN
    assert zeile_aus(wache().zustand(), 1.0)[1] == setupstatus.INFO

for wert, an in (("", True), ("aus", False), ("AUS", False), ("0", False), ("an", True)):
    os.environ["TELRISE_CVE_PRUEFUNG"] = wert
    assert c.aktiv() is an, wert
print("alle Prüfungen ok")
