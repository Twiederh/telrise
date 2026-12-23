"""Prüfung der DNS-Einträge für die SIP-Domains (Tab Softphone → „DNS prüfen“).

Je Domain müssen _sip._tcp, _sip._udp und _sips._tcp als SRV auf das Gateway (SIP_GW_NAME) mit den Ports von
draußen zeigen, und das Gateway braucht einen A-Eintrag. Gefragt wird ein öffentlicher DNS-Server (Standard
1.1.1.1): Der interne DNS kennt die Zone selbst und zeigt mit _sip._tcp auf CUCM/CME. Eigener kleiner Resolver
(SRV und A über UDP), damit keine weitere Bibliothek nötig ist.
"""
from __future__ import annotations

import secrets
import socket
import struct

T_A, T_SRV = 1, 33
RCODES = {1: "Formatfehler", 2: "Serverfehler", 3: "Name existiert nicht", 5: "abgelehnt"}


class DnsError(Exception):
    pass


def build_query(name: str, qtype: int, qid: int) -> bytes:
    q = b"".join(bytes([len(p)]) + p.encode("idna") for p in name.rstrip(".").split(".")) + b"\0"
    return struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + q + struct.pack(">HH", qtype, 1)


def _name(buf: bytes, off: int) -> tuple[str, int]:
    """Name ab off lesen (mit Kompression); gibt Name und Position nach dem Namen zurück"""
    parts, end, jumps = [], None, 0
    while True:
        if off >= len(buf):
            raise DnsError("Antwort abgeschnitten")
        n = buf[off]
        if n & 0xC0 == 0xC0:
            if end is None:
                end = off + 2
            off = ((n & 0x3F) << 8) | buf[off + 1]
            jumps += 1
            if jumps > 20:
                raise DnsError("Schleife in der Antwort")
            continue
        if n == 0:
            return ".".join(parts), (end if end is not None else off + 1)
        parts.append(buf[off + 1:off + 1 + n].decode("ascii", "replace"))
        off += 1 + n


def parse_response(buf: bytes, qid: int, qtype: int) -> list:
    """Antworten vom Typ qtype: SRV -> [(prio, weight, port, target)], A -> [ip]"""
    if len(buf) < 12:
        raise DnsError("Antwort zu kurz")
    rid, flags, qd, an, _, _ = struct.unpack(">HHHHHH", buf[:12])
    if rid != qid:
        raise DnsError("falsche Antwort-ID")
    rcode = flags & 0xF
    if rcode == 3:
        return []
    if rcode:
        raise DnsError(RCODES.get(rcode, f"Fehler {rcode}"))
    off = 12
    for _ in range(qd):
        _, off = _name(buf, off)
        off += 4
    out = []
    for _ in range(an):
        _, off = _name(buf, off)
        rtype, _, _, rdlen = struct.unpack(">HHIH", buf[off:off + 10])
        off += 10
        rdata = off
        off += rdlen
        if rtype != qtype:
            continue          # z. B. CNAME vor dem A-Eintrag
        if rtype == T_SRV:
            prio, weight, port = struct.unpack(">HHH", buf[rdata:rdata + 6])
            target, _ = _name(buf, rdata + 6)
            out.append((prio, weight, port, target.lower().rstrip(".")))
        elif rtype == T_A and rdlen == 4:
            out.append(socket.inet_ntoa(buf[rdata:rdata + 4]))
    return out


def query(name: str, qtype: int, server: str = "1.1.1.1", port: int = 53, timeout: float = 3.0) -> list:
    qid = secrets.randbelow(65536)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        for _ in range(2):
            s.sendto(build_query(name, qtype, qid), (server, port))
            try:
                buf, _ = s.recvfrom(4096)
            except socket.timeout:
                continue
            return parse_response(buf, qid, qtype)
    raise DnsError(f"keine Antwort von {server}")


def check(domains: list[str], gateway: str, ports: dict[str, int], server: str = "1.1.1.1",
          resolve=query, reserve: str = "") -> dict:
    """Ergebnis je Domain: Einträge mit Soll, Ist und Meldung; dazu der A-Eintrag des Gateways. reserve: Name des zweiten
    Proxys, darf zusätzlich eingetragen sein"""
    zweiter = reserve.lower().rstrip(".")
    gw = gateway.lower().rstrip(".")
    res = {"gateway": gw, "server": server, "domains": [], "all_ok": True}
    try:
        ips = resolve(gw, T_A, server)
        res["gateway_ips"] = ips
        res["gateway_ok"] = bool(ips)
        if not ips:
            res["gateway_msg"] = f"{gw} hat keinen A-Eintrag im öffentlichen DNS."
    except (DnsError, OSError) as e:
        res.update(gateway_ips=[], gateway_ok=False, gateway_msg=f"{gw}: {e}")
    res["all_ok"] &= res["gateway_ok"]
    for d in domains:
        d = d.lower().rstrip(".")
        entries = []
        for svc, key in (("_sip._tcp", "tcp"), ("_sip._udp", "udp"), ("_sips._tcp", "tls")):
            name, want = f"{svc}.{d}", ports[key]
            e = {"name": name, "want": f"SRV 10 0 {want} {gw}.", "found": [], "ok": False}
            try:
                recs = resolve(name, T_SRV, server)
                e["found"] = [f"SRV {p} {w} {pt} {t}." for p, w, pt, t in recs]
                good = [r for r in recs if r[3] == gw and r[2] == want]
                if good:
                    e["ok"] = True
                    others = [r for r in recs if r not in good and not (zweiter and r[3] == zweiter and r[2] == want)]
                    e["msg"] = f"zusätzlich {len(others)} weiterer Eintrag – Anrufer landen evtl. dort" if others else "passt"
                    if not others and zweiter and not any(r[3] == zweiter for r in recs):
                        e["msg"] = f"passt, aber der zweite Proxy {zweiter} fehlt als Reserve"
                elif not recs:
                    e["msg"] = f"fehlt – anlegen: {name}. SRV 10 0 {want} {gw}."
                elif any(r[3] == gw for r in recs):
                    e["msg"] = f"falscher Port – erwartet {want}"
                else:
                    e["msg"] = f"zeigt nicht auf {gw}"
            except (DnsError, OSError) as ex:
                e["msg"] = f"Abfrage fehlgeschlagen: {ex}"
            res["all_ok"] &= e["ok"]
            entries.append(e)
        res["domains"].append({"domain": d, "entries": entries, "ok": all(e["ok"] for e in entries)})
    return res
