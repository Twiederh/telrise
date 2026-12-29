"""
ami.py - ständige Verbindung zum Asterisk Manager Interface: Ereignisse empfangen, dazwischen Aktionen schicken

Für einzelne Befehle ohne Ereignisse gibt es AMIBefehl (unten).
"""

from __future__ import annotations

import itertools
import queue
import socket
import threading
import time
from typing import Callable

STILLE = 20         # s ohne Daten, dann nachfragen; kommt darauf nichts, gilt die Verbindung als tot


class AMI:
    def __init__(self, host: str, port: int, user: str, secret: str, pause: float = 2.0):
        self.addr, self.user, self.secret, self.pause = (host, port), user, secret, pause
        self._ids = itertools.count(1)
        self._waiting: dict[str, queue.Queue] = {}
        self._events: queue.Queue = queue.Queue()       # None = neu verbunden
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()
        self._fehler = ""

    # ---------- Aktionen ----------

    def action(self, name: str, **felder) -> dict[str, str]:
        """Antwort von Asterisk, {} ohne Verbindung oder Antwort"""
        aid = str(next(self._ids))
        q = self._waiting[aid] = queue.Queue()
        zeilen = [f"Action: {name}", f"ActionID: {aid}"] + [f"{k}: {v}" for k, v in felder.items()]
        if any("\r" in z or "\n" in z for z in zeilen):
            raise ValueError("Zeilenumbruch in einer AMI-Aktion")
        try:
            with self._lock:
                if self._sock is None:
                    return {}
                self._sock.sendall(("\r\n".join(zeilen) + "\r\n\r\n").encode())
            return q.get(timeout=3)
        except (OSError, queue.Empty):
            return {}
        finally:
            self._waiting.pop(aid, None)

    def getvar(self, channel: str, name: str) -> str:
        return self.action("Getvar", Channel=channel, Variable=name).get("Value", "")

    def dbput(self, family: str, key: str, value: str) -> None:
        self.action("DBPut", Family=family, Key=key, Val=value)

    def dbdel(self, family: str, key: str) -> None:
        self.action("DBDel", Family=family, Key=key)

    def dbdeltree(self, family: str) -> None:
        self.action("DBDelTree", Family=family)

    # ---------- Empfang ----------

    def run(self, handler: Callable[[dict], None], on_connect: Callable[[], None]) -> None:
        """Kehrt nicht zurück. handler und on_connect laufen hier nacheinander und dürfen selbst Aktionen schicken."""
        threading.Thread(target=self._lesen, daemon=True, name="ami").start()
        while True:
            e = self._events.get()
            try:
                on_connect() if e is None else handler(e)
            except Exception as ex:  # noqa: BLE001
                print(f"AMI: Ereignis nicht verarbeitet ({type(ex).__name__}: {ex})", flush=True)

    def _melden(self, text: str) -> None:
        if text != self._fehler:
            self._fehler = text
            print(f"AMI: {text or 'verbunden'}", flush=True)

    def _lesen(self) -> None:
        while True:
            try:
                self._verbindung()
            except OSError as e:
                self._melden(f"keine Verbindung zu Asterisk ({e})")
            except Exception as e:  # noqa: BLE001 – der Lesefaden darf nicht sterben, sonst bleibt die Anlage ohne Ereignisse
                self._melden(f"Fehler beim Lesen ({type(e).__name__}: {e})")
            time.sleep(self.pause)

    def _anmelden(self) -> None:
        r = self.action("Login", Username=self.user, Secret=self.secret, Events="call,user")
        if r.get("Response") == "Success":
            self._melden("")
            self._events.put(None)
        elif r:
            self._melden("Anmeldung abgelehnt (VM_AMI_SECRET prüfen)")

    def _verbindung(self) -> None:
        with socket.create_connection(self.addr, timeout=5) as s:
            s.settimeout(STILLE)
            with self._lock:
                self._sock = s
            try:
                threading.Thread(target=self._anmelden, daemon=True).start()
                buf, gefragt = b"", False
                while True:
                    try:
                        data = s.recv(65536)
                    except TimeoutError:
                        if gefragt:
                            raise OSError("keine Antwort") from None
                        gefragt = True
                        threading.Thread(target=self.action, args=("Ping",), daemon=True).start()
                        continue
                    if not data:
                        raise OSError("Verbindung beendet")
                    gefragt = False
                    buf += data
                    if buf.startswith(b"Asterisk Call Manager") and b"\r\n" in buf:
                        buf = buf.partition(b"\r\n")[2]
                    while b"\r\n\r\n" in buf:
                        block, _, buf = buf.partition(b"\r\n\r\n")
                        self._block(block.decode("utf-8", "replace"))
            finally:
                with self._lock:
                    self._sock = None
                self._events.put({"Event": "TelriseVerbindungVerloren"})   # Mithörer lassen ihren Stand fallen

    def _block(self, block: str) -> None:
        m: dict[str, str] = {}
        for k, _, v in (z.partition(":") for z in block.split("\r\n")):
            if k == "Output" and k in m:            # Action Command: eine Zeile der Ausgabe je Output
                m[k] += "\n" + v
            elif k:
                m[k] = v.lstrip(" ")
        if "Event" in m:
            self._events.put(m)
        elif q := self._waiting.get(m.get("ActionID", "")):
            q.put(m)


class AMIBefehl:
    """Einzelne Befehle ohne Ereignisse: je Aufruf eine eigene Verbindung (anmelden, Aktionen, abmelden)"""
    def __init__(self, host: str, port: int, user: str, secret: str):
        self.host, self.port, self.user, self.secret = host, port, user, secret
        self.lock = threading.Lock()

    def _read(self, f) -> dict:
        """Liest eine Antwort (Block mit Response:), ueberspringt Events."""
        while True:
            block: dict = {"_lines": []}
            while True:
                line = f.readline()
                if not line:
                    raise ConnectionError("AMI-Verbindung geschlossen")
                line = line.decode("utf-8", "replace").rstrip("\r\n")
                if line == "":
                    if block["_lines"]:
                        break
                    continue
                block["_lines"].append(line)
                if ":" in line:
                    k, v = line.split(":", 1)
                    if k == "Output":
                        block.setdefault("Output", []).append(v.strip())
                    else:
                        block[k] = v.strip()
            if "Response" in block:
                return block

    def run(self, *actions: dict) -> list[dict]:
        with self.lock:
            with socket.create_connection((self.host, self.port), timeout=6) as s:
                f = s.makefile("rwb")
                f.readline()  # Begruessung
                res = []
                for a in [{"Action": "Login", "Username": self.user, "Secret": self.secret}, *actions,
                          {"Action": "Logoff"}]:
                    f.write(("".join(f"{k}: {v}\r\n" for k, v in a.items()) + "\r\n").encode())
                    f.flush()
                    r = self._read(f)
                    if a["Action"] == "Login" and r.get("Response") != "Success":
                        raise PermissionError("AMI-Anmeldung abgelehnt (VM_AMI_SECRET pruefen)")
                    res.append(r)
                return res[1:-1]

    def command(self, cmd: str) -> str:
        r = self.run({"Action": "Command", "Command": cmd})[0]
        return "\n".join(r.get("Output", []))
