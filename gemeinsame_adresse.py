"""Gemeinsame Adresse der beiden Server (Redundanz): Der aktive trägt sie, für alles im eigenen Netz, das nur einen Server
kennt (Browser, Türklingel, Windows-App, VPN der Cisco-Telefone, Portweiterleitungen). Ab Werk aus.

Dokument „gemeinsame-adresse“ {"ip", "name"}, gilt auf beiden Servern, änderbar am Hauptserver. Der Name ist ein eigener,
nicht der eines Servers: Apps und Cisco-Telefone kennen beide Server unter ihren Namen und meldeten sich sonst nach einem
Ausfall zweimal am selben an. Er steht im Zertifikat beider Server.

Getragen wird sie neben Kamailio (kamailio/adresse_tragen.py), telrise sagt nur, ob dieser Server es tun soll."""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import urllib.request
from pathlib import Path

import acme

DOKUMENT = "gemeinsame-adresse"


class AdresseFehler(ValueError):
    pass


def ip(db) -> str:
    return str((db.get(DOKUMENT, {}) or {}).get("ip") or "")


def name(db) -> str:
    return str((db.get(DOKUMENT, {}) or {}).get("name") or "") if ip(db) else ""


def im_zertifikat(name_: str) -> bool:
    try:
        da = {n.lower() for n in acme.cert_info((Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")) / "tls" / "cert.pem").read_bytes())["names"]}
    except (OSError, ValueError):
        return False
    return name_ in da or "*." + name_.partition(".")[2] in da


def pruefen(d: dict, server: list[str], namen: list[str]) -> dict:
    """{"ip", "name"} aus dem Formular; leere Adresse = aus. server, namen: Adressen und Namen der beiden Server"""
    adr, n = str(d.get("ip") or "").strip(), str(d.get("name") or "").strip().lower().rstrip(".")
    if not adr:
        return {}
    try:
        a = ipaddress.IPv4Address(adr)
    except ValueError:
        raise AdresseFehler("Gemeinsame Adresse: bitte eine IPv4-Adresse eintragen, zum Beispiel 192.168.1.50.")
    if a.is_multicast or a.is_loopback or a.is_unspecified or a.is_reserved or a.is_link_local:
        raise AdresseFehler("Gemeinsame Adresse: bitte eine freie Adresse aus dem Netz der beiden Server eintragen.")
    if adr in server:
        raise AdresseFehler("Das ist schon die Adresse eines der beiden Server. Gebraucht wird eine dritte, freie Adresse.")
    if n and (not acme.RE_DOMAIN.match(n) or n.startswith("*.") or n.replace(".", "").isdigit()):
        raise AdresseFehler("Name: bitte einen Namen wie telrise.example.de eintragen.")
    if n and n in {x.lower() for x in namen if x}:
        raise AdresseFehler("Das ist schon der Name eines der beiden Server. Gebraucht wird ein eigener Name, sonst melden sich Apps nach einem Ausfall doppelt an.")
    return {"ip": adr, "name": n}


def _hier() -> str:
    """Adresse dieses Containers im Docker-Netz (UDP-connect schickt nichts)"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect((os.environ.get("HOST_IP", "").strip() or os.environ.get("VM_HOST_IP", "").strip() or "192.0.2.1", 9))
        except OSError:                       # ohne Netz: nur der Weg zum WEB_PORT fehlt dann
            return "127.0.0.1"
        return s.getsockname()[0]


def melden(db, datei: Path, hier: bool) -> None:
    """Jede Runde neu schreiben: Steht die Datei still, gibt Kamailio die Adresse ab"""
    adr = ip(db)
    if not adr:
        datei.unlink(missing_ok=True)
        return
    tmp = datei.with_suffix(".tmp")
    tmp.write_text(f"{adr} {int(hier)} {os.environ.get('WEB_PORT', '').strip() or 8080} {_hier()}\n")
    tmp.replace(datei)


def stand() -> str:
    """da, belegt, netz, fehler, aus; leer = Kamailio antwortet nicht oder kennt sie noch nicht"""
    import standort_status
    body = json.dumps({"jsonrpc": "2.0", "method": "htable.get", "params": ["va", "stand"], "id": 1}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(standort_status.rpc_url(), body, standort_status.rpc_kopf()), timeout=2) as r:
            return str(json.loads(r.read(20_000))["result"]["item"]["value"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def zertifikat_namen(acme_dok: dict, alt: str, neu: str) -> dict:
    """telrise-acme mit dem neuen statt dem alten Namen. Nur mit der Prüfung über DNS: Über HTTP müsste er von außen hierher
    zeigen. Gilt schon ein Platzhalter für ihn, kommt er nicht dazu."""
    namen = [d for d in acme_dok.get("domains") or [] if d != alt or d == neu]
    if neu and namen and acme_dok.get("methode", "dns") == "dns" and neu not in namen and "*." + neu.partition(".")[2] not in namen:
        namen.append(neu)
    return {**acme_dok, "domains": namen}
