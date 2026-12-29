"""Betriebsart (anlage.py): Es gibt nur noch die Anlage ohne CME. Start: tests/run.sh test_anlage"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


check(anlage.betrieb({}) == "asterisk" and anlage.betrieb({"ANLAGE": " Asterisk "}) == "asterisk", "Standard und asterisk")
for wert, text in (("cme", "gibt es nicht mehr"), ("fritz", "gibt es nicht")):
    try:
        anlage.betrieb({"ANLAGE": wert})
        check(False, f"ANLAGE={wert} abgelehnt")
    except SystemExit as e:
        check(text in str(e), f"ANLAGE={wert}: {e}")
check(not hasattr(anlage, "CmeAnlage"), "kein Treiber für die CME mehr")

os.environ.update(ANLAGE="cme", TELRISE_DEMO="true")
import telrise
try:
    telrise.create_app(telrise.DemoRouter())
    check(False, "Start mit ANLAGE=cme abgelehnt")
except SystemExit as e:
    check("ANLAGE=cme gibt es nicht mehr" in str(e), "Start mit ANLAGE=cme endet mit klarer Meldung")
print("alles ok")
