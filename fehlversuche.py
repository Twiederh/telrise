"""Fehlversuche von öffentlichen Adressen für fail2ban (Jail telrise im Kamailio-Image, kamailio/f2b.sh).

Eine Zeile `F2B: <Grund> von <Adresse>` je Fehlversuch. Derselbe falsche Schlüssel von derselben Adresse zählt nur
einmal: Ein Gerät mit alten Zugangsdaten fragt alle paar Sekunden an und sperrte sonst den ganzen Anschluss; wer
rät, schickt jedes Mal etwas anderes. Gemerkt wird dafür nur ein HMAC im Speicher, Schlüssel stehen nie in der Datei.
Gleiche Datei in push-relay/ (eigenes Image)."""
import hashlib
import hmac
import ipaddress
import os
import threading
import time
from collections import deque
from pathlib import Path

DATEI = "f2b-web.log"
GROESSE = 512 * 1024        # danach von vorn (fail2ban bzw. tail merkt das Kürzen)
GEMERKT = 5000
ALTER = 600                 # so lange bekommt der Rand-Proxy einen Fehlversuch mit dem Abruf


class Fehlversuche:
    def __init__(self, datei: Path, uhr=time.time):
        self.datei, self.uhr = Path(datei), uhr
        self._salz = os.urandom(16)
        self._bekannt: set[bytes] = set()
        self._rand: deque = deque(maxlen=500)       # (Kennung, Adresse), nur über den Rand-Proxy gekommene
        self._letzte = 0
        self._lock = threading.Lock()
        self._gemeldet = False

    def melden(self, grund: str, ip: str, geheimnis: str = "", rand: bool = False) -> bool:
        """True = gezählt. Wirft nie: Eine volle Platte darf keine Antwort verhindern."""
        try:
            a = ipaddress.ip_address(str(ip).split("%")[0])
        except ValueError:
            return False
        a = getattr(a, "ipv4_mapped", None) or a
        merkmal = hmac.new(self._salz, f"{a}\0{geheimnis}".encode("utf-8", "replace"), hashlib.sha256).digest()
        with self._lock:
            if merkmal in self._bekannt:
                return False
            if len(self._bekannt) >= GEMERKT:
                self._bekannt.clear()
            self._bekannt.add(merkmal)
            if rand:
                self._letzte = max(self._letzte + 1, int(self.uhr() * 1000))
                self._rand.append((self._letzte, str(a)))
            try:
                voll = self.datei.exists() and self.datei.stat().st_size > GROESSE
                with open(self.datei, "w" if voll else "a", encoding="utf-8") as f:
                    f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} F2B: {grund} von {a}\n")
            except OSError as e:
                if not self._gemeldet:
                    self._gemeldet = True
                    print(f"fail2ban: {self.datei} nicht beschreibbar ({type(e).__name__})", flush=True)
        return True

    def fuer_rand(self) -> list:
        ab = (self.uhr() - ALTER) * 1000
        with self._lock:
            return [[k, ip] for k, ip in self._rand if k >= ab]
