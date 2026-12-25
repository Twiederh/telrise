"""Standort-Proxy: Werte für den Notbetrieb über die Leitungen vor Ort (kamailio/standort_tabellen.py)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "kamailio"))
import standort_tabellen as st

fehler = 0


def check(ok, text):
    global fehler
    if not ok:
        fehler += 1
        print("FEHLER:", text)


L = {"id": 3, "host": "192.168.178.1", "port": 5060, "transport": "udp", "benutzer": "620", "kennwort": "a:b", "format": "national",
     "absender": "from", "gerufen": "to", "nummern": ["+4961811", "+49618122"]}
NB = {"leitungen": [L], "intern": ["21", "30"], "gruppen": [{"nummer": "30", "ziele": ["21", "22"]}], "amt": True,
      "anschluesse": [{"nummer": "21", "leitung": 3, "absender": "+49618122", "ausland": 1, "recht": "neu", "vorwahl": "6181"},
                      {"nummer": "22", "leitung": None, "absender": "", "ausland": 0, "recht": "", "vorwahl": "6181"}],
      "rufnummern": [{"nummer": "+49618122", "ziele": ["21", "22"]}]}
w = st.werte(NB)
check(w["ll"] == "3" and w["lz:3"] == "192.168.178.1|5060|udp|national|from" and w["lk:3"] == "a:b", f"Leitung {w}")
check(w["al:21"] == "3" and w["as:21"] == "0618122" and w["au:21"] == "1" and w["ar:21"] == "intern", "Anschluss 21, unbekannte Stufe sperrt")
check("al:22" not in w and w["av:22"] == "6181", "ohne Nummer nach draußen keine Leitung")
check(w["gz:30"] == "21,22" and w["in:30"] == "1" and w["amt"] == "1", "Gruppe, interne Nummern, Amtsholung")
check(all(w.get(f"rz:3:{x}") == "21,22" for x in ("+49618122", "49618122", "0049618122", "0618122")) and "rf:3" not in w, "gerufene Nummer")
w = st.werte({**NB, "leitungen": [{**L, "nummern": ["+49618122"]}]})
check(w["rf:3"] == "21,22", "einzige Nummer der Leitung gilt immer")
check(st.werte(None) == {} and st.werte({}) == {}, "ältere Zentrale: nichts")
check("ll" not in st.werte({**NB, "leitungen": [{**L, "transport": "tls"}, {"id": "x"}]}), "TLS und Unbrauchbares fallen heraus")
F = {**L, "id": 5, "host": "sip.anbieter.test", "benutzer": "k5", "fern": True, "ziel": "px.anbieter.test", "kuerzel": "0123456789abcdef"}
w = st.werte({**NB, "leitungen": [L, F]})
check(w["lz:5"] == "sip.anbieter.test|5060|udp|national|from|1|px.anbieter.test" and w["fk:0123456789abcdef"] == "5"
      and w["fi:5"] == "0123456789abcdef" and "fi:3" not in w, f"Leitung mit Mehrfachanmeldung {w}")
check("lz:5" not in st.werte({**NB, "leitungen": [L, {**F, "kuerzel": "x"}]}), "ohne gültiges Kürzel fällt sie heraus")
if fehler:
    sys.exit(f"{fehler} Prüfung(en) gescheitert")
print("alle Prüfungen ok")
