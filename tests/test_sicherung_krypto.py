"""Verschlüsselung der Sicherungen (sicherung_krypto.py) und ihr Weg durch wartung.py: hin und zurück, falsches
Kennwort, abgeschnittene und veränderte Datei, Kopie auf die Freigabe, Kennwort nie in einer Antwort.
Start: tests/run.sh test_sicherung_krypto"""
import io, json, os, subprocess, sys, tempfile
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sicherung_krypto as k
import wartung


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def scheitert(f, teil=""):
    try:
        f()
    except k.Fehler as e:
        return teil in str(e)
    return False


ordner = Path(tempfile.mkdtemp())
KW = "probe-kennwort-1"


def hin(daten, kennwort=KW, block=k.BLOCK):
    return b"".join(k.verschluesselt(io.BytesIO(daten).read, kennwort, block))


def zurueck(roh, kennwort=KW):
    return b"".join(k.entschluesselt(io.BytesIO(roh).read, kennwort))


# hin und zurück, Länge
for n, block in ((0, 4096), (1, 4096), (4095, 4096), (4096, 4096), (4097, 4096), (3 * 4096, 4096), (10000, 4096),
                 (k.BLOCK + 17, k.BLOCK)):
    daten = os.urandom(n)
    roh = hin(daten, block=block)
    check(zurueck(roh) == daten and len(roh) == k.laenge(n, block), f"{n} Byte hin und zurück, Länge vorhergesagt")
daten = os.urandom(10000)
roh = hin(daten, block=4096)
check(k.ist_verschluesselt(roh) and not k.ist_verschluesselt(b"\x1f\x8b\x08") and daten[:64] not in roh,
      "Kennung am Anfang, Klartext nicht in der Datei")
check(hin(daten, block=4096) != roh, "jedes Mal ein anderes Salz")

# falsches Kennwort, kaputte Dateien
check(scheitert(lambda: zurueck(roh, "anderes-kennwort"), "Kennwort für Sicherungen falsch"), "falsches Kennwort abgelehnt")
check(scheitert(lambda: zurueck(roh, "")), "leeres Kennwort abgelehnt")
grenze = k.KOPF.size + 4096 + k.TAG
check(scheitert(lambda: zurueck(roh[:grenze])), "an der Blockgrenze abgeschnitten fällt auf")
check(scheitert(lambda: zurueck(roh[:grenze * 2 - k.KOPF.size]), "abgeschnitten"), "nach zwei Blöcken abgeschnitten fällt auf")
check(scheitert(lambda: zurueck(roh[:-1])), "letztes Byte fehlt fällt auf")
check(scheitert(lambda: zurueck(roh[:k.KOPF.size])), "nur der Kopf fällt auf")
check(scheitert(lambda: zurueck(roh[:10]), "Kennung"), "kürzer als der Kopf abgelehnt")
kaputt = bytearray(roh); kaputt[grenze + 100] ^= 1
check(scheitert(lambda: zurueck(bytes(kaputt)), "beschädigt"), "veränderter Block fällt auf")
b1, b2 = roh[k.KOPF.size:grenze], roh[grenze:grenze + 4096 + k.TAG]
check(scheitert(lambda: zurueck(roh[:k.KOPF.size] + b2 + b1 + roh[grenze + 4096 + k.TAG:])), "vertauschte Blöcke fallen auf")
check(scheitert(lambda: zurueck(roh + roh[grenze:])), "angehängte Blöcke fallen auf")
kopf = bytearray(roh); kopf[len(k.KENNUNG) + 4] ^= 1          # Salz
check(scheitert(lambda: zurueck(bytes(kopf))), "veränderter Kopf fällt auf")
kopf = bytearray(roh); kopf[len(k.KENNUNG) + 1] = 30          # scrypt mit 2^30: nicht einmal versuchen
check(scheitert(lambda: zurueck(bytes(kopf)), "Kopf"), "unsinnige scrypt-Werte abgelehnt")
kopf = bytearray(roh); kopf[len(k.KENNUNG)] = 9
check(scheitert(lambda: zurueck(bytes(kopf)), "Fassung"), "unbekannte Fassung abgelehnt")
check(scheitert(lambda: zurueck(b"\x1f\x8b" + bytes(100)), "Kennung"), "gewöhnliches tar.gz ist keine verschlüsselte Sicherung")

# Dateien: nur für den Besitzer, bei Fehler bleibt nichts liegen
q, v, z = ordner / "a.tar.gz", ordner / "a.tar.gz.tse", ordner / "b.tar.gz"
q.write_bytes(daten)
k.verschluesseln(q, v, KW)
k.entschluesseln(v, z, KW)
check(z.read_bytes() == daten and oct(z.stat().st_mode & 0o777) == "0o600" and oct(v.stat().st_mode & 0o777) == "0o600",
      "Dateien hin und zurück, 0600")
z.unlink()
check(scheitert(lambda: k.entschluesseln(v, z, "falsch-falsch")) and not z.exists(), "falsches Kennwort: kein Ziel bleibt liegen")
v.write_bytes(v.read_bytes()[:-5])
check(scheitert(lambda: k.entschluesseln(v, z, KW)) and not z.exists(), "abgeschnittene Datei: kein halbes Ziel bleibt liegen")

# Befehlszeile: Kennwort aus der Umgebung, nie als Argument
k.verschluesseln(q, v, KW)
modul = str(Path(k.__file__).resolve())
r = subprocess.run([sys.executable, modul, "entschluesseln", str(v), str(z)], env={**os.environ, k.UMGEBUNG: KW},
                   capture_output=True, text=True)
check(r.returncode == 0 and z.read_bytes() == daten, "Befehlszeile entschlüsselt")
z.unlink()
r = subprocess.run([sys.executable, modul, "entschluesseln", str(v), str(z)], env={**os.environ, k.UMGEBUNG: "falsch-falsch"},
                   capture_output=True, text=True)
check(r.returncode == 1 and not z.exists() and "falsch" in r.stderr, "Befehlszeile: falsches Kennwort, Exit 1, kein Ziel")
r = subprocess.run([sys.executable, modul, "entschluesseln", str(v)], capture_output=True, text=True)
check(r.returncode == 2, "Befehlszeile ohne Ziel: Aufruf erklärt")


# wartung.py: Einstellung, Kopie auf die Freigabe
class Smb:
    """Ersatz für smbclient: Dateien im Speicher"""
    def __init__(self):
        self.dateien = {}

    def register_session(self, *a, **kw): pass
    def makedirs(self, *a, **kw): pass
    def listdir(self, pfad): return [n.rsplit("\\", 1)[1] for n in self.dateien if n.startswith(pfad + "\\")]
    def remove(self, n): del self.dateien[n]
    def rename(self, a, b): self.dateien[b] = self.dateien.pop(a)

    def open_file(self, name, mode="wb"):
        smb = self

        class Datei(io.BytesIO):
            def close(self):
                smb.dateien[name] = self.getvalue()
                super().close()
        return Datei()


schritte = []
ag = SimpleNamespace(ordner=ordner, sicherungen=ordner, _schritt=lambda aid, t: schritte.append(t),
                     env_lesen_aktuell=lambda: {"HOST_IP": "192.0.2.10"})
smb = Smb()
w = wartung.Wartung(ag, smb=smb)
name = "20261229-020000-abcdef0.tar.gz"
(ordner / name).write_bytes(daten)
w.setzen({"sicherung": {"ziel": r"\\nas\backup", "behalten": 2}})
check(w.fuer_oberflaeche()["sicherung"]["archiv_kennwort_gesetzt"] is False and w.archiv_kennwort() == "", "ab Werk kein Kennwort")
ziel = w.hochladen("a1", name)
check(ziel.endswith(".tar.gz") and smb.dateien[ziel] == daten and "unverschlüsselt" in schritte[0],
      "ohne Kennwort liegt die Kopie wie bisher auf der Freigabe")

try:
    w.setzen({"sicherung": {"archiv_kennwort": "kurz"}})
    ok = False
except ValueError:
    ok = True
check(ok and w.archiv_kennwort() == "", "zu kurzes Kennwort abgelehnt")
j = w.setzen({"sicherung": {"archiv_kennwort": KW}})
check(j["sicherung"]["archiv_kennwort_gesetzt"] is True and KW not in json.dumps(j) and "archiv_kennwort" not in j["sicherung"],
      "Antwort nennt nur „gesetzt“")
check(oct(w.datei.stat().st_mode & 0o777) == "0o600", "wartung.json nur für root")
w.setzen({"sicherung": {"an": False}})
check(w.archiv_kennwort() == KW, "leeres Feld = unverändert")

schritte.clear()
name2 = "20261229-030000-abcdef0.tar.gz"
(ordner / name2).write_bytes(daten)
ziel2 = w.hochladen("a2", name2)
check(ziel2.endswith(".tar.gz.tse") and daten[:64] not in smb.dateien[ziel2] and zurueck(smb.dateien[ziel2]) == daten,
      "mit Kennwort liegt die Kopie verschlüsselt auf der Freigabe (.tar.gz.tse)")
check(KW not in " ".join(schritte) and "verschlüsselt" in schritte[0], "Kennwort nicht in den Schritten des Auftrags")
name3 = "20261229-040000-abcdef0.tar.gz"
(ordner / name3).write_bytes(daten)
ziel3 = w.hochladen("a3", name3)
check(sorted(smb.dateien) == sorted([ziel2, ziel3]), "„behalten“ zählt verschlüsselte und unverschlüsselte Kopien zusammen")

j = w.setzen({"sicherung": {"archiv_kennwort_loeschen": True}})
check(j["sicherung"]["archiv_kennwort_gesetzt"] is False and w.archiv_kennwort() == "", "Kennwort ausdrücklich entfernt")
print("fertig")
