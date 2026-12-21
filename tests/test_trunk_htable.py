"""Leitungen vor der CME: kamailio/passwd2htable.py --trunk und --uacreg. Start: tests/run.sh test_trunk_htable"""
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = f"{ROOT}/kamailio/passwd2htable.py"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def lauf(*args):
    r = subprocess.run([sys.executable, "-I", TOOL, *map(str, args)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


tmp = Path(tempfile.mkdtemp())
db = tmp / "db"

# --trunk: htable tk, Schlüssel = erstes Wort, Wert = Rest; Unsinn fällt weg
src = tmp / "trunk"
src.write_text("L1 sip.giganetz.de 5060 udp plus 3027 fest from,pai,ppi +493027999 +493027999 -\n"
               "L2 sip.sipgate.de 5060 udp ohneplus 3027 ruri ppi - +4930279990 1234567e0\n"
               "N+493027999 1\nB+4930279990 2\nA217.10.68.150 2\nKtk1 1\nKkonto1 1\nU1 konto1 -\nS 1\nF 2\nP 203.0.113.5\n"
               "kaputt\nX:y 1\nN+49 1;drop 2\n")
check(lauf("--trunk", src, db) == "changed", "trunk geschrieben")
t = (db / "trunk").read_text()
check(t.splitlines()[0].startswith("key_name(str)"), "Kopfzeile wie die übrigen htables")
check("N+493027999:0:0:1:0" in t and "S:0:0:1:0" in t and "F:0:0:2:0" in t, "Nummer, Standard, Notrufleitung")
check("L1:0:0:sip.giganetz.de 5060 udp plus 3027 fest from,pai,ppi +493027999 +493027999 -:0" in t, "Leitung")
check("L2:0:0:sip.sipgate.de 5060 udp ohneplus 3027 ruri ppi - +4930279990 1234567e0:0" in t, "Leitung mit Kennung")
check("kaputt" not in t and "X" not in t.replace("X-", "") and "drop" not in t, "ungültige Zeilen weg")
check(lauf("--trunk", src, db) == "unchanged", "zweiter Lauf unverändert")

# --uacreg: Tabelle uacreg mit der Kopfzeile von Kamailio 6, trunk_auth mit Kennwörtern, beide 0600. realm, auth_ha1
# und auth_proxy sind oft leer: ohne ",null" lehnt db_text die ganze Tabelle ab ("null value not allowed - field 6"),
# dann meldet sich keine Leitung an (Ablauf TK1)
src = tmp / "trunk-uacreg"
src.write_text("tk1\tkonto1\tsip.giganetz.de\t\tkonto1\tge:h ei\\m\tsip:sip.giganetz.de:5060;transport=udp\t600\t0\t0"
               "\tudp:${HOST_IP}:5080\t203.0.113.5:5080\n"
               "tk3\tk3\tsip.x.de\t\tk3\tzwei\tsip:sip.x.de:5060;transport=tcp\t0\t0\t0\ttcp:${HOST_IP}:5080\t"
               "203.0.113.5:5080\n"
               "zu\twenig\n")
check(lauf("--uacreg", src, db, "192.168.10.110") == "changed", "uacreg geschrieben")
u = (db / "uacreg").read_text().splitlines()
kopf = ("id(int,auto) l_uuid(string) l_username(string) l_domain(string) r_username(string) r_domain(string) "
        "realm(string,null) auth_username(string) auth_password(string) auth_ha1(string,null) auth_proxy(string,null) "
        "expires(int) "
        "flags(int) reg_delay(int) contact_addr(string) socket(string) ")
check(u[0] == kopf, "Kopfzeile wie /usr/share/kamailio/dbtext/kamailio/uacreg, leere Spalten mit null")
check(len(u) == 2, "nur Leitungen mit Anmeldung (expires > 0)")
check(u[1] == "1:tk1:konto1:sip.giganetz.de:konto1:sip.giganetz.de::konto1:ge\\:h ei\\\\m::"
              "sip\\:sip.giganetz.de\\:5060;transport=udp:600:0:0:203.0.113.5\\:5080:udp\\:192.168.10.110\\:5080",
      "Zeile escaped, HOST_IP eingesetzt")
a = (db / "trunk_auth").read_text()
check("P1:0:0:ge\\:h ei\\\\m:0" in a and "P3:0:0:zwei:0" in a, "Kennwörter in trunk_auth")
for f in ("uacreg", "trunk_auth"):
    check(stat.S_IMODE(os.stat(db / f).st_mode) == 0o600, f"{f} 0600")
check(lauf("--uacreg", src, db, "192.168.10.110") == "unchanged", "zweiter Lauf unverändert")
src.write_text("")
check(lauf("--uacreg", src, db, "192.168.10.110") == "changed", "leere Datei: Tabellen leer")
check(len((db / "uacreg").read_text().splitlines()) == 1, "nur Kopfzeile")
print("alles gut")
