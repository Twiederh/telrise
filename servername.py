"""Domain der Anlage und Name dieses Servers (nur ohne CME): Nach außen, also gegenüber Telefonen, Apps und Anbietern,
nennt telrise Namen statt IP-Adressen.

  * Dokument „server-namen“ {"domain"}: im Assistenten eingetragen, gilt für beide Server der Redundanz. Fehlt es (ältere
    Installationen), bleibt es bei Telefonen bei der IP-Adresse.
  * Name des Servers: SIP_GW_NAME (mit Zertifikat), vorher der erste Name in telrise-acme. Er ist je Server verschieden.

Einen Namen gibt telrise nur heraus, wenn der DNS im eigenen Netz ihn zur Adresse des Servers auflöst, sonst die
IP-Adresse: Ein Telefon mit einem Namen, den es nicht auflösen kann, wäre tot. Untereinander reden die beiden Server und
die Dienste weiter über Adressen, das hängt nicht am DNS."""
from __future__ import annotations

import ipaddress
import threading
import time

import acme

DOKUMENT = "server-namen"
GUT, SCHLECHT = 600, 30        # s, bis der DNS wieder gefragt wird
_stand: dict[tuple[str, str], tuple[float, bool]] = {}
_lock = threading.Lock()


class NameFehler(ValueError):
    pass


def ist_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def domain(db) -> str:
    return str((db.get(DOKUMENT, {}) or {}).get("domain") or "")


def eigener(db) -> str:
    """Name dieses Servers, leer = noch keiner"""
    name = acme.gateway_name(db)
    if name:
        return name
    namen = [d for d in (db.get("telrise-acme", {}) or {}).get("domains") or [] if not d.startswith("*.") and d != domain(db)]
    return next((d for d in namen if acme.domaene(d) != d), namen[0] if namen else "")      # telefon.example.de vor example.de


def zeigt_hierher(name: str, ip: str) -> bool:
    """Löst der DNS den Namen zu ip auf? Antwortet er gerade nicht, gilt die letzte Antwort"""
    if not name or not ip:
        return False
    with _lock:
        zeit, gut = _stand.get((name, ip), (0.0, False))
        if zeit and time.monotonic() - zeit < (GUT if gut else SCHLECHT):
            return gut
        v4 = acme.aufloesen(name, 2.0)[0]
        gut = ip in v4 if v4 else gut
        _stand[name, ip] = (time.monotonic(), gut)
        return gut


def adresse(db, ip: str, name: str | None = None) -> str:
    """Was Telefone und Anleitungen als Server bekommen. name: Name eines anderen Servers, sonst der eigene"""
    if not domain(db):
        return ip
    name = eigener(db) if name is None else name
    return name if zeigt_hierher(name, ip) else ip


def pruefen(name, dom) -> tuple[str, str]:
    """(Name, Domain) aus dem Formular; ein Name ohne Punkt gehört zur Domain"""
    def sauber(x) -> str:
        return str(x or "").strip().lower().rstrip(".")
    name, dom = sauber(name), sauber(dom)
    if "." not in name and name and dom:
        name = f"{name}.{dom}"
    dom = dom or acme.domaene(name)
    for x, was in ((dom, "Domain"), (name, "Name des Servers")):
        if not acme.RE_DOMAIN.match(x) or x.startswith("*.") or ist_ip(x):
            raise NameFehler(f"{was}: bitte einen Namen wie {'example.de' if was == 'Domain' else 'telefon.example.de'} eintragen, keine IP-Adresse.")
    if name == dom and acme.domaene(name) != name:
        raise NameFehler("Die Domain ist der Teil hinter dem Namen des Servers, zum Beispiel example.de bei telefon.example.de.")
    return name, dom


def speichern(db, name: str, dom: str, zweiter: bool = False) -> None:
    """Name vorn in die Angaben für das Zertifikat, weitere Namen dort bleiben. zweiter: wird gleich gekoppelt und stellt
    sich sein Zertifikat danach mit den Zugangsdaten des Hauptservers aus (zweitserver.py)"""
    alt = eigener(db)
    s = dict(db.get("telrise-acme", {}) or {})
    s["domains"] = [name] + [d for d in s.get("domains") or [] if d not in (name, alt)]
    if zweiter:
        s["vom_haupt"] = True
    db.put("telrise-acme", s)
    if domain(db) != dom:
        db.put(DOKUMENT, {"domain": dom})
