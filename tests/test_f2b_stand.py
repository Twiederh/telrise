"""Stand von fail2ban für die Oberflächen (kamailio/f2b_stand.py). Start: tests/run.sh test_f2b_stand"""
import json, os, sys, tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "kamailio"))
import f2b_stand as f

d = Path(tempfile.mkdtemp())
s = f.sperren(["203.0.113.5 \t2026-12-19 13:00:00 + 3600 = 2026-12-19 14:00:00",
               "2001:db8::1 \t2026-12-19 13:30:00 + -1 = 9999-12-31 23:59:59", "Unsinn"])
assert [x["ip"] for x in s] == ["2001:db8::1", "203.0.113.5"] and s[0]["bis"] is None and s[1]["bis"] - s[1]["seit"] == 3600
(d / "sip").write_text("2026-12-19 13:00:01 5(12) WARNING: <script>: F2B: falsches Passwort (REGISTER über udp) von 203.0.113.9\n"
                       " 5(12) WARNING: <script>: F2B: alte Zeile von 203.0.113.8\nF2B: x von keine-ip\n")
(d / "web").write_text("".join(f"2026-12-19 12:00:{i % 60:02d} F2B: falscher Schlüssel von 198.51.100.{i}\n" for i in range(80)))
j = f.stand([("sip", d / "sip"), ("web", d / "web"), ("x", d / "fehlt")], {"telrise": s})
assert j["an"] and j["sperren"][0]["jail"] == "telrise" and len(j["versuche"]) == f.VERSUCHE
assert j["versuche"][0]["grund"] == "falsches Passwort (REGISTER über udp)" and j["versuche"][0]["bereich"] == "sip"
assert f.versuche("sip", d / "sip")[1]["zeit"] is None and not f.stand([], None)["an"]
f.main(["--datei", str(d / "s.json"), f"web={d / 'web'}"])          # ohne fail2ban: an = false
assert json.loads((d / "s.json").read_text())["an"] is False
print("ok")
