"""Standardmuster für die interne Nummer eines Anschlusses (kurznummer.py)"""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import kurznummer
from kurznummer import KurzError, aus_muster, muster_normal


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def fehler(f, *a) -> str:
    try:
        f(*a)
    except KurzError as e:
        return str(e)
    return ""


check(aus_muster("XXX", "+4930274191286") == "286", "XXX nimmt die letzten drei Ziffern")
check(aus_muster("1XX", "+4930274191078") == "178", "1XX ersetzt die erste Stelle")
check(aus_muster("XXXX", "+4930274191286") == "1286", "XXXX nimmt vier Ziffern")
check(aus_muster("2X3", "+4930274191286") == "283", "X an derselben Stelle vom Ende")
check(not hasattr(kurznummer, "vorschau") and not hasattr(kurznummer, "eingabe"), "Vorschau und Kurznummer-Eingabe entfallen")

for m in ("0XX", "XX", "XXXXX", "XAX", "X X"):
    check(fehler(muster_normal, m) != "", f"Muster {m!r} abgelehnt")
check(muster_normal(" xxx ") == "XXX" and muster_normal("") == "" and muster_normal("1XX") == "1XX", "Muster normalisiert")

import db
with tempfile.TemporaryDirectory() as d:
    b = db.Db(d)
    check(kurznummer.standard(b) == "", "ohne Dokument kein Standard")
    check(kurznummer.standard_setzen(b, "1xx") == "1XX" and kurznummer.standard(b) == "1XX", "Standard gespeichert")
    check(fehler(kurznummer.standard_setzen, b, "0XX") != "" and kurznummer.standard(b) == "1XX", "ungültiges Muster ändert nichts")
    check(kurznummer.standard_setzen(b, "") == "" and kurznummer.standard(b) == "", "Standard löschen")
