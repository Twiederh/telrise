"""Kommandozeile des Servers sperren (agent.py, dienste.py, telrise-zugang) und Proxy koppeln (telrise-koppeln).
Start: tests/run.sh test_zugang"""
import importlib.machinery
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import agent
import mcp_web
import portal


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


ziel = Path(tempfile.mkdtemp())
(ziel / ".env").write_text("IMAGE_TAG=" + "a" * 40 + "\n")
rufe, antwort = [], [0, 'Warnung\n{"ok": true, "kennwort": "x"}\n']


def docker(args, timeout=0):
    rufe.append(args)
    return tuple(antwort)


a = agent.Agent(ziel, "t", docker, lambda *x, **y: None, lambda *x: True)
check(a._zugang_aendern({"aktion": "auf", "minuten": 60, "von": "Anna; reboot $(id)"})["kennwort"] == "x", "Antwort des Servers gelesen")
check(rufe[-1][-3:] == ["auf", "60", "Anna reboot id"], "Name ohne Sonderzeichen, Werte als eigene Argumente")
check("nsenter" in rufe[-1] and "--rm" in rufe[-1], "läuft im Namensraum des Servers")
for d in ({"aktion": "auf", "minuten": 4}, {"aktion": "auf", "minuten": 481}, {"aktion": "auf", "minuten": "60; id"},
          {"aktion": "auf", "minuten": True}, {"aktion": "konsole"}, {}):
    n = len(rufe)
    try:
        a._zugang_aendern(d)
        check(False, f"angenommen: {d}")
    except agent.Fehler:
        check(len(rufe) == n, f"abgelehnt: {d}")
antwort[:] = [1, "FEHLER: Auf dem Server fehlt sudo (apt install sudo).\n"]
try:
    a.zugang("sperren", "de")
    check(False, "Fehler nicht gemeldet")
except agent.Fehler as e:
    check(str(e) == "Auf dem Server fehlt sudo (apt install sudo).", "Grund kommt an")

check(any(m == "POST" and re.fullmatch(rx, "/api/dienste/zugang") for m, rx in portal.NUR_ADMIN), "Verwalter dürfen nicht öffnen")
check(mcp_web.GESPERRT.fullmatch("/api/dienste/zugang"), "nicht über MCP")
check(subprocess.run(["bash", "-n", str(agent.ZUGANG)]).returncode == 0, "telrise-zugang ist gültiges Bash")
gettys = re.search(r'^GETTYS="([^"]+)"', agent.ZUGANG.read_text(encoding="utf-8"), re.M)[1].split()
check({"getty@", "serial-getty@", "console-getty", "container-getty@"} <= set(gettys), "alle Konsolen gesperrt, auch in LXC-Containern")

lader = importlib.machinery.SourceFileLoader("koppeln", str(ROOT / "installation/iso/system/telrise-koppeln"))
sys.dont_write_bytecode = True
k = importlib.util.module_from_spec(importlib.util.spec_from_loader("koppeln", lader))
lader.exec_module(k)
c, p = "A" * 22, "b" * 43 + "=@10.99.0.7"
check(k.zerlegen(f"curl -fsSL https://x | sudo bash -s -- --standort {c} --zentrale https://sip.example.com")
      == ["--standort", c, "--zentrale", "https://sip.example.com"], "Befehl der Karte Standorte")
check(k.zerlegen(f"--rand {c} --zentrale-verbindet {p}") == ["--rand", c, "--zentrale-verbindet", p], "Befehl des Tabs Proxy")
for t in (f"--rand {c} --zentrale https://a.b", f"--rand {c} --zentrale-verbindet {p}; reboot", f"--standort {c} --zentrale https://a.b/$(id)", ""):
    check(k.zerlegen(t) is None, f"abgelehnt: {t[-30:]}")
