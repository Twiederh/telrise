"""
setupstatus.py - Tab "Einrichtung": Statusseite mit Einrichtungs-Assistent

Prüft die Schritte, die eine neue Umgebung braucht (Umgebungsvariablen, Zertifikat, DNS, Router, Proxy,
Anmeldung, APNs, CME), und zeigt je Schritt: ok / Hinweis / fehlt / von Hand / aus.
Wo telrise an der CME schreiben darf, gibt es "Einrichten": erst eine Vorschau der Befehle, dann auf Knopfdruck
an den Router (ohne Speichern; das geht wie sonst über "Konfiguration speichern").

Selbst eingerichtet werden nur Teile, die sonst kein Tab anlegt:
  - Docker-Host in der Trusted-Liste (voice service voip)
  - Codec-Klasse 3 (G.722 + G.711) für Apps, Kamailio und Asterisk
  - Anrufe aus dem Internet: voice class uri KAMAILIOEXT + Dial-Peer "incoming uri via" (VM_HOST_IP:CME_EXT_PORT)
  - Rückruf an Adressen: Dial-Peer *9........ -> VM_HOST_IP:CME_EXT_PORT
Voicemail, Aufzeichnung (media-class an den Trunks) und Jitsi richten ihre Tabs ein; hier steht nur der Zustand.

Die Prüflogik (evaluate, fix_lines) ist ohne Flask testbar (tests/test_setupstatus.py).
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import threading
import time
from pathlib import Path

from db import open_db

CODEC_TAG = "3"
CODEC_LINES = ["voice class codec 3", " codec preference 1 g722-64", " codec preference 2 g711alaw",
               " codec preference 3 g711ulaw"]
EXT_URI = "KAMAILIOEXT"
EXT_DESC = "Anrufe aus dem Internet (Kamailio)"
CB_DESC = "Rueckruf an URI ueber Kamailio (*9 + 8 Ziffern)"
CB_PATTERN = "*9........"
TRUNK_URI = "TELRISE-TRUNK"
TRUNK_DESC_EIN = "telrise Leitungen eingehend"
TRUNK_DESC_AUS = "telrise Leitungen abgehend"
# vom Dial-Peer des Anbieters übernommen (Codec immer Klasse 3, Übersetzung nur called)
# max-conn nicht: über den Trunk laufen am Ende alle Anrufe nach draußen, die Grenze eines Anbieters gälte für alle
TRUNK_UEBERNEHMEN = ("corlist outgoing", "destination-pattern", "destination e164-pattern-map", "media-class",
                     "voice-class sip options-keepalive")
# vom eingehenden Dial-Peer des Anbieters übernommen (Namen der Anrufer, Aufzeichnung)
TRUNK_EIN_UEBERNEHMEN = ("voice-class sip profiles", "media-class")
# REFER und 302 erledigt die CME selbst, nicht über Kamailio beim Anbieter
TRUNK_OHNE_DIENSTE = [" no supplementary-service sip moved-temporarily", " no supplementary-service sip refer"]

# Zustände (Reihenfolge = Schwere)
OK, INFO, OFF, MANUAL, WARN, BAD = "ok", "info", "off", "manual", "warn", "bad"


# ---------------------------------------------------------------- running-config

def sections(cfg: str) -> list[tuple[str, list[str]]]:
    """Abschnitte der running-config: [(Kopfzeile, [Unterzeilen ohne Einrückung, auch verschachtelte])]"""
    out: list[tuple[str, list[str]]] = []
    for line in (cfg or "").splitlines():
        if not line.strip() or line.startswith("!"):
            continue
        if not line.startswith(" "):
            out.append((line.strip(), []))
        elif out:
            out[-1][1].append(" ".join(line.split()))
    return out


def dial_peers(cfg: str) -> dict[str, list[str]]:
    res = {}
    for head, lines in sections(cfg):
        m = re.match(r"dial-peer voice (\d+) voip$", head)
        if m:
            res[m.group(1)] = lines
    return res


def uri_classes(cfg: str) -> dict[str, list[str]]:
    res = {}
    for head, lines in sections(cfg):
        m = re.match(r"voice class uri (\S+) sip$", head)
        if m:
            res[m.group(1)] = lines
    return res


def block(cfg: str, head: str) -> list[str] | None:
    for h, lines in sections(cfg):
        if h == head:
            return lines
    return None


def value(lines: list[str], key: str) -> str:
    for l in lines:
        if l.startswith(key + " "):
            return l[len(key) + 1:].strip()
    return ""


def uri_matches(lines: list[str], hostport: str) -> bool:
    """Passt eine URI-Klasse auf <ip>:<port>? (pattern = Regex wie bei der CME, host ipv4:<ip>)"""
    for l in lines:
        if l.startswith("pattern "):
            try:
                if re.search(l[8:].strip(), hostport):
                    return True
            except re.error:
                continue
    return False


def cme_pattern(ip: str, port: int) -> str:
    return ip.replace(".", r"\.") + f":{port}"


def free_tag(used: set[str], start: int, stop: int = 9999) -> str:
    for t in range(start, stop):
        if str(t) not in used:
            return str(t)
    raise ValueError("kein freier Dial-Peer")


def free_name(used: set[str], base: str) -> str:
    if base not in used:
        return base
    i = 2
    while f"{base}{i}" in used:
        i += 1
    return f"{base}{i}"


def trusted(cfg: str, ip: str) -> bool:
    lines = block(cfg, "voice service voip") or []
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for l in lines:
        m = re.match(r"ipv4 (\S+)(?: (\S+))?$", l)
        if not m:
            continue
        try:
            net = ipaddress.ip_network(f"{m.group(1)}/{m.group(2) or '255.255.255.255'}", strict=False)
        except ValueError:
            continue
        if addr in net:
            return True
    return False


def target_of(lines: list[str]) -> str:
    return value(lines, "session target").removeprefix("ipv4:")


def is_trunk(lines: list[str], host: str, uris: dict[str, list[str]]) -> bool:
    """Dial-Peer zum bzw. vom Anbieter (nicht zu den eigenen Diensten auf dem Docker-Host)"""
    tgt = value(lines, "session target")
    if host and host in tgt:
        return False
    inc = value(lines, "incoming uri via") or value(lines, "incoming uri to")
    if inc and host and any(l.startswith("pattern ") and cme_pattern(host, 0)[:-2] in l for l in uris.get(inc, [])):
        return False          # kommt von Asterisk, Kamailio oder Jigasi
    return bool(value(lines, "voice-class sip tenant") or tgt.startswith(("dns:", "sip-server")) or (inc and not tgt))


# ---------------------------------------------------------------- Prüfungen

def env_check(env: dict) -> dict:
    groups = [
        ("CME", ["CME_HOST", "CME_USER", "CME_PASSWORD"]),
        ("Docker-Host und Dienste", ["VM_HOST_IP", "VM_AMI_SECRET", "SIP_DOMAIN"]),
    ]
    missing = [k for _, keys in groups for k in keys if not env.get(k, "").strip()]
    if not (env.get("OIDC_PROVIDERS", "").strip() or env.get("TELRISE_WEB_PASS", "").strip()):
        missing.append("OIDC_PROVIDERS oder TELRISE_WEB_USER/TELRISE_WEB_PASS")
    ext = [k for k in ("SIP_GW_NAME", "SIP_PUBLIC_DOMAIN", "TELRISE_PUBLIC_URL") if not env.get(k, "").strip()]
    if missing:
        return {"state": BAD, "detail": "Es fehlen: " + ", ".join(missing)}
    if env.get("OIDC_PROVIDERS", "").strip() and not env.get("TELRISE_SECRET_KEY", "").strip():
        return {"state": WARN, "detail": "TELRISE_SECRET_KEY fehlt: Nach jedem Neustart müssen sich alle neu anmelden."}
    if ext:
        return {"state": INFO, "detail": "Grundausstattung vollständig. Für den Zugang von außen leer: " + ", ".join(ext)}
    return {"state": OK, "detail": "Alle nötigen Werte gesetzt."}


def ext_on(env: dict) -> bool:
    return bool(env.get("SIP_GW_NAME", "").strip() and env.get("SIP_PUBLIC_DOMAIN", "").strip())


def ports(env: dict) -> dict[str, int]:
    def p(k, d):
        try:
            return int(env.get(k, "") or d)
        except ValueError:
            return d
    return {"ext": p("CME_EXT_PORT", 5066), "conf": p("CONF_PORT", 5068), "tcp": p("EXT_SIP_PORT", 5060),
            "tls": p("EXT_TLS_PORT", 5061), "udp": p("EXT_UDP_PORT", 5067), "vm": 5060,
            "trunk": p("TRUNK_PORT", 5065)}


def _ziel_host(lines: list[str]) -> str:
    """Host aus session target (dns:x[:port], ipv4:x[:port])"""
    t = value(lines, "session target").split(":")
    return t[1].lower() if len(t) > 1 else ""


def _uri_trifft(lines: list[str], server: str) -> bool:
    """Passt eine URI-Klasse eines Anbieters auf seinen Server? (host dns:/ipv4:, pattern als Regex)"""
    for l in lines:
        if l.startswith("host ") and l[5:].strip().split(":")[-1].lower() == server:
            return True
        if l.startswith("pattern "):
            try:
                if re.search(l[8:].strip(), server):
                    return True
            except re.error:
                continue
    return False


def _anbieter_peer(peers: dict, host: str, uris: dict, server: list[str] | None = None) -> str | None:
    """Abgehender Dial-Peer zum Anbieter: der zum Server einer Leitung in telrise, sonst der kleinste Tag mit Ziel"""
    tags = sorted((t for t, l in peers.items() if is_trunk(l, host, uris) and value(l, "session target")), key=int)
    sv = {x.lower() for x in server or []}
    passend = [t for t in tags if _ziel_host(peers[t]) in sv]
    return (passend or tags or [None])[0]


def _anbieter_ein(peers: dict, host: str, uris: dict, server: list[str] | None = None) -> str | None:
    """Eingehender Dial-Peer vom Anbieter (incoming uri): der zum Server einer Leitung, sonst der kleinste Tag"""
    def klasse(l):
        return value(l, "incoming uri via") or value(l, "incoming uri to")
    tags = sorted((t for t, l in peers.items() if is_trunk(l, host, uris) and not value(l, "session target")
                   and klasse(l)), key=int)
    passend = [t for t in tags if any(_uri_trifft(uris.get(klasse(peers[t]), []), x.lower()) for x in server or [])]
    return (passend or tags or [None])[0]


def _trunk_teile(peers: dict, uris: dict, host: str, port: int) -> tuple[list[str], list[str], list[str]]:
    """(URI-Klassen auf Kamailio :port, eingehende Dial-Peers darüber, abgehende Dial-Peers zu Kamailio :port)"""
    hp = f"{host}:{port}"
    kl = [n for n, l in uris.items() if host and uri_matches(l, hp)]
    ein = [t for t, l in peers.items() if value(l, "incoming uri via") in kl]
    aus = [t for t, l in peers.items() if host and target_of(l) == hp]
    return kl, ein, aus


def cme_rows(cfg: str, env: dict, pilot: str = "8000", trunk_aktiv: bool = False) -> list[dict]:
    host = env.get("VM_HOST_IP", "").strip()
    pt = ports(env)
    peers, uris = dial_peers(cfg), uri_classes(cfg)
    rows = []

    # Trusted-Liste
    r = {"id": "cme-trusted", "area": "CME", "title": "Docker-Host in der Trusted-Liste (voice service voip)"}
    if not host:
        r.update(state=BAD, detail="VM_HOST_IP fehlt.")
    elif trusted(cfg, host):
        r.update(state=OK, detail=f"{host} ist eingetragen.")
    else:
        r.update(state=BAD, fix=True, detail=f"{host} fehlt: Die CME lehnt Anrufe von Kamailio und Asterisk ab.")
    rows.append(r)

    # Codec-Klasse 3
    r = {"id": "cme-codec", "area": "CME", "title": "Codec-Klasse 3 (G.722 + G.711) für Apps und Dienste"}
    cl = block(cfg, f"voice class codec {CODEC_TAG}")
    if cl is None:
        r.update(state=BAD, fix=True, detail="Fehlt. Ohne sie bekommen die Apps G.729 angeboten (488).")
    elif any("g722" in l for l in cl) and any("g711" in l for l in cl):
        r.update(state=OK, detail=", ".join(l.split()[-1] for l in cl if l.startswith("codec preference")))
    else:
        r.update(state=WARN, detail="Vorhanden, aber ohne G.722 oder G.711: " + "; ".join(cl))
    rows.append(r)

    # Voicemail (Tab Voicemail)
    r = {"id": "telrise-voicemail", "area": "CME", "title": f"Voicemail: Dial-Peer {pilot} zu Asterisk und zurück", "tab": "voicemail"}
    to_vm = [t for t, l in peers.items() if value(l, "destination-pattern") == pilot and host and target_of(l) == f"{host}:{pt['vm']}"]
    from_ast = [t for t, l in peers.items() if (u := value(l, "incoming uri via")) and uri_matches(uris.get(u, []), f"{host}:{pt['vm']}")]
    if not host:
        r.update(state=BAD, detail="VM_HOST_IP fehlt.")
    elif to_vm and from_ast:
        r.update(state=OK, detail=f"Dial-Peer {', '.join(to_vm)} hin, {', '.join(from_ast)} zurück.")
    else:
        miss = ([] if to_vm else [f"Dial-Peer {pilot} → {host}:{pt['vm']}"]) + ([] if from_ast else ["Dial-Peer für Anrufe von Asterisk"])
        r.update(state=WARN, detail="Fehlt: " + ", ".join(miss) + ". Einrichten im Tab Voicemail.")
    rows.append(r)

    # Aufzeichnung (Tab Aufzeichnung): media-class an den Trunk-Dial-Peers
    r = {"id": "telrise-trunks", "area": "CME", "title": "Trunk-Dial-Peers mit media-class (Aufzeichnung)", "tab": "recording"}
    trunks = {t: l for t, l in peers.items() if is_trunk(l, host, uris)}
    with_mc = [t for t, l in trunks.items() if value(l, "media-class")]
    without = [t for t in trunks if t not in with_mc]
    if not trunks:
        r.update(state=INFO, detail="Keine Trunk-Dial-Peers gefunden.")
    elif not with_mc:
        r.update(state=OFF, detail="Aufzeichnung aus (kein Trunk mit media-class). Einschalten im Tab Aufzeichnung.")
    elif without:
        r.update(state=INFO, detail=f"Mit media-class: {', '.join(with_mc)}; ohne: {', '.join(without)} "
                                    "(z. B. Webex – nur nötig, wenn diese aufgezeichnet werden sollen).")
    else:
        r.update(state=OK, detail=f"Alle Trunks ({', '.join(with_mc)}) mit media-class.")
    rows.append(r)

    # Anrufe aus dem Internet
    r = {"id": "cme-ext", "area": "CME", "title": f"Anrufe aus dem Internet: URI-Klasse und Dial-Peer (Kamailio :{pt['ext']})"}
    hp = f"{host}:{pt['ext']}"
    ext_uris = [n for n, l in uris.items() if host and uri_matches(l, hp)]
    ext_peers = [t for t, l in peers.items() if value(l, "incoming uri via") in ext_uris]
    if not ext_on(env):
        r.update(state=OFF, detail="Zugang von außen ist aus (SIP_GW_NAME / SIP_PUBLIC_DOMAIN leer).")
    elif not host:
        r.update(state=BAD, detail="VM_HOST_IP fehlt.")
    elif ext_peers:
        r.update(state=OK, detail=f"Dial-Peer {', '.join(ext_peers)} (incoming uri via {value(peers[ext_peers[0]], 'incoming uri via')}).")
    else:
        r.update(state=BAD, fix=True, detail=f"Fehlt: Anrufe von {hp} landen sonst auf einem falschen Dial-Peer.")
    rows.append(r)

    # Rückruf an Adressen
    r = {"id": "cme-callback", "area": "CME", "title": f"Rückruf an Adressen: Dial-Peer {CB_PATTERN} → Kamailio"}
    cb = [t for t, l in peers.items() if value(l, "destination-pattern") == CB_PATTERN]
    cb_ok = [t for t in cb if target_of(peers[t]) == hp]
    if not ext_on(env):
        r.update(state=OFF, detail="Zugang von außen ist aus.")
    elif cb_ok:
        r.update(state=OK, detail=f"Dial-Peer {', '.join(cb_ok)} → {hp}.")
    elif cb:
        r.update(state=WARN, detail=f"Dial-Peer {', '.join(cb)} zeigt auf {target_of(peers[cb[0]]) or '–'}, erwartet {hp}.")
    else:
        r.update(state=BAD, fix=True, detail="Fehlt: Rückrufe vom Tischtelefon an Webex-/SIP-Adressen gehen ins Leere.")
    rows.append(r)

    # Jitsi (Tab Jitsi)
    r = {"id": "telrise-jitsi", "area": "CME", "title": f"Jitsi: Anrufe von Jigasi (Kamailio :{pt['conf']})", "tab": "jitsi"}
    hpc = f"{host}:{pt['conf']}"
    j_uris = [n for n, l in uris.items() if host and uri_matches(l, hpc)]
    j_in = [t for t, l in peers.items() if value(l, "incoming uri via") in j_uris]
    rooms = [t for t, l in peers.items() if host and target_of(l) == hpc]
    if not j_in and not rooms:
        r.update(state=OFF, detail="Keine Jitsi-Räume eingerichtet.")
    elif j_in:
        r.update(state=OK, detail=f"Dial-Peer {', '.join(j_in)} von Jigasi, {len(rooms)} Raum/Räume.")
    else:
        r.update(state=WARN, detail="Räume vorhanden, aber kein Dial-Peer für Anrufe von Jigasi. Im Tab Jitsi neu speichern.")
    rows.append(r)

    # Leitungen vor der CME (Tab Leitungen): Trunk zu Kamailio :TRUNK_PORT
    r = {"id": "telrise-trunk", "area": "CME", "title": f"Trunk zu telrise (Leitungen, Kamailio :{pt['trunk']})", "tab": "trunk"}
    kl, ein, aus = _trunk_teile(peers, uris, host, pt["trunk"])
    hand = "" if _anbieter_peer(peers, host, uris) else " Kein Dial-Peer zum Anbieter gefunden: Ziel-Nummern von Hand."
    if not trunk_aktiv:
        r.update(state=OFF, detail="Keine aktive Leitung (Tab Leitungen).")
    elif not host:
        r.update(state=BAD, detail="VM_HOST_IP fehlt.")
    elif ein and aus:
        r.update(state=OK, detail=f"Dial-Peer {', '.join(ein)} von telrise, {', '.join(aus)} zu telrise "
                                  f"(preference {value(peers[aus[0]], 'preference') or '0'}).")
    elif ein or aus:
        r.update(state=WARN, fix=True, detail=("Abgehender" if ein else "Eingehender") + " Dial-Peer fehlt." + hand)
    else:
        r.update(state=BAD, fix=True, detail="Fehlt: Die CME bekommt keine Anrufe der Leitungen und schickt keine hinaus. "
                 "Der abgehende Dial-Peer kommt mit schlechterer preference neben den heutigen; Umschalten = "
                 "preferences tauschen." + hand)
    rows.append(r)
    return rows


def fix_lines(row_id: str, cfg: str, env: dict, server: list[str] | None = None) -> list[str]:
    """Befehle für "Einrichten" (Konfigurationsmodus, Einrückung = Untermodus). server: Server der aktiven Leitungen
    in telrise; telrise-trunk nimmt die Dial-Peers dieses Anbieters als Vorlage."""
    host = env.get("VM_HOST_IP", "").strip()
    if not host:
        raise ValueError("VM_HOST_IP fehlt.")
    pt = ports(env)
    peers, uris = dial_peers(cfg), uri_classes(cfg)
    need_codec = block(cfg, f"voice class codec {CODEC_TAG}") is None
    if row_id == "cme-trusted":
        return ["voice service voip", " ip address trusted list", f"  ipv4 {host}"]
    if row_id == "cme-codec":
        if not need_codec:
            raise ValueError("Codec-Klasse 3 gibt es schon; sie wird nicht überschrieben.")
        return list(CODEC_LINES)
    if row_id == "cme-ext":
        hp = f"{host}:{pt['ext']}"
        lines = list(CODEC_LINES) if need_codec else []
        name = next((n for n, l in uris.items() if uri_matches(l, hp)), None)
        if not name:
            name = free_name(set(uris), EXT_URI)
            lines += [f"voice class uri {name} sip", f" pattern {cme_pattern(host, pt['ext'])}"]
        tag = free_tag(set(peers), pt["ext"])
        return lines + [f"dial-peer voice {tag} voip", f" description {EXT_DESC}", " session protocol sipv2",
                        " session transport udp", f" incoming uri via {name}", f" voice-class codec {CODEC_TAG}",
                        " dtmf-relay rtp-nte", " no vad"]
    if row_id == "cme-callback":
        if any(value(l, "destination-pattern") == CB_PATTERN for l in peers.values()):
            raise ValueError(f"Es gibt schon einen Dial-Peer mit {CB_PATTERN}; bitte im Tab Dial-Peers anpassen.")
        lines = list(CODEC_LINES) if need_codec else []
        tag = free_tag(set(peers), pt["ext"] + 1)
        return lines + [f"dial-peer voice {tag} voip", f" description {CB_DESC}", f" destination-pattern {CB_PATTERN}",
                        " session protocol sipv2", f" session target ipv4:{host}:{pt['ext']}", " session transport udp",
                        f" voice-class codec {CODEC_TAG}", " dtmf-relay rtp-nte", " no vad"]
    if row_id == "telrise-trunk":
        return trunk_lines(cfg, host, pt["trunk"], peers, uris, need_codec, server)
    raise ValueError(f"Für „{row_id}“ gibt es kein Einrichten.")


def trunk_lines(cfg: str, host: str, port: int, peers: dict, uris: dict, need_codec: bool,
                server: list[str] | None = None) -> list[str]:
    """URI-Klasse, eingehender und abgehender Dial-Peer zu Kamailio :port (nur was fehlt).
    Vorlage sind die Dial-Peers des Anbieters, dessen Server eine Leitung in telrise hat (sonst der erste Anbieter):
    abgehend Ziel (destination-pattern bzw. e164-pattern-map), corlist, Codec-Klasse, DTMF, media-class,
    preference + 1; eingehend Codec-Klasse, DTMF, sip-profiles (Namen der Anrufer), media-class. Nicht übernommen:
    Ziel, Tenant, Profile und bind abgehend und die Übersetzung des Absenders (Kamailio normalisiert, setzt die
    Kennung und wählt die Leitung), nur die der gerufenen Nummer (Amtsholung). PPI immer: Kamailio liest den
    Absender daraus."""
    kl, ein, aus = _trunk_teile(peers, uris, host, port)
    if ein and aus:
        raise ValueError("Den Trunk zu telrise gibt es schon.")
    used = set(peers)
    vor = _anbieter_peer(peers, host, uris, server)
    vl = peers.get(vor, []) if vor else []
    vi = _anbieter_ein(peers, host, uris, server)
    il = peers.get(vi, []) if vi else []
    codec_aus = value(vl, "voice-class codec") or CODEC_TAG
    codec_ein = value(il, "voice-class codec") or codec_aus
    dtmf_aus = "dtmf-relay " + (value(vl, "dtmf-relay") or "rtp-nte")
    dtmf_ein = "dtmf-relay " + (value(il, "dtmf-relay") or value(vl, "dtmf-relay") or "rtp-nte")
    lines = list(CODEC_LINES) if need_codec and CODEC_TAG in (codec_aus, codec_ein) else []
    # media-class (Aufzeichnung über SIPREC) gilt für beide Richtungen, wie bisher an den Dial-Peers zum Anbieter
    mc = [l for l in vl if l.startswith("media-class")] if vor else ["media-class 8999"]
    if not ein:
        name = kl[0] if kl else free_name(set(uris), TRUNK_URI)
        if not kl:
            lines += [f"voice class uri {name} sip", f" pattern {cme_pattern(host, port)}"]
        tag = free_tag(used, port)
        used.add(tag)
        uebern = [l for l in il if l.startswith(TRUNK_EIN_UEBERNEHMEN)]
        if not any(l.startswith("media-class") for l in uebern):
            uebern += mc
        lines += [f"dial-peer voice {tag} voip", f" description {TRUNK_DESC_EIN}", " session protocol sipv2",
                  " session transport udp", f" incoming uri via {name}", f" voice-class codec {codec_ein}",
                  " " + dtmf_ein, " no vad"] + [" " + l for l in uebern] + TRUNK_OHNE_DIENSTE
    if not aus:
        eigen = [l for l in vl if l.startswith(TRUNK_UEBERNEHMEN)] if vor else ["media-class 8999"]
        try:
            pref = int(value(vl, "preference") or 0) + 1 if vor else 2
        except ValueError:
            pref = 2
        prof = value(vl, "translation-profile outgoing")
        called = value(block(cfg, f"voice translation-profile {prof}") or [], "translate called") if prof else ""
        if called:
            pname = free_name({h.split()[-1] for h, _ in sections(cfg) if h.startswith("voice translation-profile ")},
                              TRUNK_URI)
            lines += [f"voice translation-profile {pname}", f" translate called {called}"]
        tag = free_tag(used, port + 4)
        lines += [f"dial-peer voice {tag} voip", f" description {TRUNK_DESC_AUS}"] + [" " + l for l in eigen] + [
            " voice-class sip asserted-id ppi", f" preference {pref}", " session protocol sipv2",
            f" session target ipv4:{host}:{port}", " session transport udp", f" voice-class codec {codec_aus}",
            " " + dtmf_aus, " no vad"] + TRUNK_OHNE_DIENSTE
        if called:
            lines.append(f" translation-profile outgoing {pname}")
    return lines


def manual_rows(env: dict) -> list[dict]:
    """Schritte außerhalb von telrise: nur Anleitung"""
    gw = env.get("SIP_GW_NAME", "").strip() or "sip-gw.example.de"
    host = env.get("VM_HOST_IP", "").strip() or "<VM_HOST_IP>"
    pt = ports(env)
    rtp = env.get("APP_RTP_PORTS", "").strip() or "40000-40199"
    on = ext_on(env)
    rows = [
        {"id": "router", "area": "Router", "title": "Portweiterleitungen", "state": MANUAL if on else OFF,
         "detail": "Zugang von außen ist aus." if not on else
         f"An {host}: TCP {pt['tcp']}, TCP {pt['tls']}, UDP 5060 → {pt['udp']}, UDP {rtp}, TCP 443 → Reverse Proxy.",
         "hint": "Die Prüfung von außen geht nur aus einem fremden Netz (z. B. Mobilfunk): "
                 f"OPTIONS an {gw}:{pt['tls']} per TLS muss 200 liefern."},
        {"id": "proxy", "area": "Reverse Proxy", "title": "Nur /client/v1/ nach außen", "state": MANUAL if on else OFF,
         "detail": "Zugang von außen ist aus." if not on else
         f"Proxy Host {gw} → https zum Traefik dieses Stacks. Traefik-Regel und Ratenbegrenzung sind im Stack.",
         "hint": "Advanced: if ($uri !~ ^/client/v1/) { return 403; }  proxy_ssl_server_name on; "
                 f"proxy_ssl_name {gw};  ($uri statt $request_uri, sonst kommt /client/v1/../../api durch)"},
        {"id": "vpn", "area": "VPN", "title": "WireGuard für die Weboberfläche von unterwegs", "state": MANUAL,
         "detail": "Außerhalb des Stacks. Für die Apps nicht nötig: Klingeln unterwegs läuft über APNs und das Gateway."},
    ]
    return rows


def oidc_row(env: dict) -> dict:
    provs = [p.strip() for p in env.get("OIDC_PROVIDERS", "").split(",") if p.strip()]
    base = env.get("TELRISE_PUBLIC_URL", "").strip().rstrip("/")
    r = {"id": "oidc", "area": "Anmeldung", "title": "OIDC-Client im Identity Provider"}
    if provs:
        uris = [f"{base or '<TELRISE_PUBLIC_URL>'}/auth/callback/{p}" for p in provs]
        r.update(state=MANUAL if base else WARN,
                 detail=("Redirect-URIs im Identity Provider eintragen: " if base else "TELRISE_PUBLIC_URL fehlt. Redirect-URIs: ")
                 + ", ".join(uris))
    elif env.get("TELRISE_WEB_PASS", "").strip():
        r.update(state=INFO, detail="Anmeldung mit Benutzer und Passwort (TELRISE_WEB_USER/TELRISE_WEB_PASS), kein OIDC.")
    else:
        r.update(state=BAD, detail="Weder OIDC noch Passwort: Die Seite ist ohne Anmeldung erreichbar.")
    return r


def cert_row(env: dict, info: dict | None) -> dict:
    r = {"id": "cert", "area": "Zertifikat", "title": "Zertifikat für das SIP-Gateway", "tab": "softphone"}
    gw = env.get("SIP_GW_NAME", "").strip().lower()
    if not ext_on(env):
        r.update(state=OFF, detail="Zugang von außen ist aus.")
    elif not info:
        r.update(state=BAD, detail="Kamailio liefert kein Zertifikat aus, und in /data/push/tls liegt keins. "
                                   "Ohne Zertifikat startet Kamailio ohne TLS. Im Tab Softphone beantragen.")
    elif gw and gw not in [n.lower() for n in info.get("names", [])]:
        r.update(state=BAD, detail=f"Zertifikat lautet auf {', '.join(info.get('names', []))}, nicht auf {gw}.")
    elif info["days"] < 0:
        r.update(state=BAD, detail=f"Abgelaufen ({info.get('issuer', '')}).")
    elif info["days"] < 21:
        r.update(state=WARN, detail=f"Läuft in {info['days']} Tagen ab, die Verlängerung hat offenbar nicht geklappt.")
    else:
        src = {"Kamailio": " (von Kamailio ausgeliefert)", "Datei": " (Datei, Kamailio nicht erreichbar)"}.get(info.get("source", ""), "")
        r.update(state=OK, detail=f"{info.get('issuer', '')}, gültig noch {info['days']} Tage{src}.")
    return r


def dns_row(env: dict, res: dict | None, err: str = "", provider: tuple[bool, str] = (False, "")) -> dict:
    """provider: (telrise kann beim Anbieter anlegen, Name bzw. Grund)"""
    r = {"id": "dns", "area": "DNS", "title": "SRV-Einträge der SIP-Domains, A-Eintrag des Gateways", "tab": "softphone"}
    if not ext_on(env):
        r.update(state=OFF, detail="Zugang von außen ist aus.")
    elif err:
        r.update(state=WARN, detail=f"Prüfung fehlgeschlagen: {err}")
    elif res is None:
        r.update(state=INFO, detail="Noch nicht geprüft.")
    elif res.get("all_ok"):
        r.update(state=OK, detail=f"{len(res['domains'])} Domain(s) passen, {res['gateway']} → {', '.join(res.get('gateway_ips', []))}.")
    else:
        bad = ([res.get("gateway_msg", "")] if not res.get("gateway_ok") else []) + \
              [f"{e['name']}: {e.get('msg', '')}" for d in res["domains"] for e in d["entries"] if not e["ok"]]
        r.update(state=BAD, detail="; ".join(b for b in bad if b))
        import dnsprovider
        if dnsprovider.missing(res):
            if provider[0]:
                r.update(fix=True, detail=r["detail"] + f". Fehlende Einträge kann telrise bei {provider[1]} anlegen.")
            elif provider[1]:
                r["hint"] = provider[1]
    return r


def apns_row(configured: bool, team: str) -> dict:
    r = {"id": "apns", "area": "Apple", "title": "APNs-Schlüssel (Push für iOS)", "tab": "softphone"}
    if configured:
        r.update(state=OK, detail="Schlüssel ist hochgeladen.")
    else:
        r.update(state=BAD, detail="Fehlt: iPhones klingeln nur, solange die App läuft. Schlüssel (.p8) aus dem "
                                   "Apple-Entwicklerkonto im Tab Softphone hochladen" + ("" if team else ", APNS_TEAM_ID setzen") + ".")
    return r


def evaluate(env: dict, cfg: str | None, cfg_err: str = "", cert: dict | None = None, dns: dict | None = None,
             dns_err: str = "", apns: bool = False, pilot: str = "8000", passwd: bool | None = None,
             dns_provider: tuple[bool, str] = (False, ""), trunk_aktiv: bool = False) -> list[dict]:
    rows = [{"id": "env", "area": "Stack", "title": "Umgebungsvariablen", **env_check(env)}]
    rows.append({"id": "cme", "area": "CME", "title": "Verbindung zur CME (SSH)",
                 **({"state": BAD, "detail": cfg_err} if cfg_err or cfg is None else
                    {"state": OK, "detail": f"{env.get('CME_HOST', '')}: running-config gelesen."})})
    rows.append(cert_row(env, cert))
    rows.append(dns_row(env, dns, dns_err, dns_provider))
    rows += manual_rows(env)
    rows.append(oidc_row(env))
    rows.append(apns_row(apns, env.get("APNS_TEAM_ID", "").strip()))
    if passwd is not None:
        rows.append({"id": "kamailio", "area": "Kamailio", "title": "Konten der Apps für Kamailio", "tab": "softphone",
                     "state": OK if passwd else INFO,
                     "detail": "Passwortdatei geschrieben." if passwd else "Noch kein Mobilgerät angelegt (Tab Softphone)."})
    if cfg is not None and not cfg_err:
        rows += cme_rows(cfg, env, pilot, trunk_aktiv)
    return rows


# ---------------------------------------------------------------- Flask

def register(app, router, apply, demo: bool, cfgdir: Path) -> None:
    from flask import jsonify, request, send_from_directory

    base = Path(__file__).resolve().parent
    data = Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push"))
    dns_cache: dict = {"ts": 0.0, "res": None, "err": ""}
    dns_lock = threading.Lock()

    class SetupError(ValueError):
        pass

    @app.errorhandler(SetupError)
    def on_err(e):
        return jsonify(ok=False, error=str(e)), 400

    def env() -> dict:
        return dict(os.environ)

    def running() -> tuple[str | None, str]:
        try:
            out = router.show("show running-config")
            if not out.strip():
                return None, "Leere Antwort der CME."
            return out, ""
        except Exception as e:  # noqa: BLE001
            return None, f"{type(e).__name__}: {e}"

    def cert() -> dict | None:
        """Zertifikat, das Kamailio an TLS ausliefert (eigenes aus /data/push/tls oder Traefiks acme.json);
        geht das nicht, das aus /data/push/tls"""
        import acme
        import socket
        import ssl
        e = env()
        if ext_on(e) and not demo:
            try:
                ctx = ssl.create_default_context()
                ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
                with socket.create_connection((e.get("VM_HOST_IP", "").strip(), ports(e)["tls"]), timeout=3) as s, \
                        ctx.wrap_socket(s, server_hostname=e["SIP_GW_NAME"].strip()) as t:
                    return {**acme.cert_info(ssl.DER_cert_to_PEM_cert(t.getpeercert(True)).encode()), "source": "Kamailio"}
            except Exception:  # noqa: BLE001
                pass
        try:
            return {**acme.cert_info((data / "tls" / "cert.pem").read_bytes()), "source": "Datei"}
        except Exception:  # noqa: BLE001
            return None

    def dns(force: bool) -> tuple[dict | None, str]:
        e = env()
        if not ext_on(e) or demo:
            return None, ""
        with dns_lock:
            if force or time.time() - dns_cache["ts"] > 600:
                import dnscheck
                doms_fn = app.config.get("SIP_DOMAINS")
                doms = doms_fn() if doms_fn else [e["SIP_PUBLIC_DOMAIN"].strip().lower()]
                pt = {"tcp": int(e.get("EXT_SIP_PUBLIC_PORT", "5060") or 5060),
                      "udp": int(e.get("EXT_UDP_PUBLIC_PORT", "5060") or 5060),
                      "tls": int(e.get("EXT_TLS_PUBLIC_PORT", "5061") or 5061)}
                try:
                    dns_cache.update(res=dnscheck.check(doms, e["SIP_GW_NAME"].strip(), pt,
                                                        e.get("DNS_CHECK_SERVER", "1.1.1.1").strip()), err="")
                except Exception as ex:  # noqa: BLE001
                    dns_cache.update(res=None, err=f"{type(ex).__name__}: {ex}")
                dns_cache["ts"] = time.time()
            return dns_cache["res"], dns_cache["err"]

    def acme_settings() -> dict:
        return open_db(cfgdir).get("telrise-acme", {})

    def pilot() -> str:
        vm = app.config.get("VOICEMAIL") or {}
        try:
            return str(vm["settings"]().get("pilot") or "8000")
        except Exception:  # noqa: BLE001
            return "8000"

    def trunk_server() -> list[str]:
        """Server der aktiven Leitungen (Vorlage für den Trunk: die Dial-Peers dieses Anbieters)"""
        doc = open_db(cfgdir).get("trunk", {}) or {}
        return [str(l.get("server") or "") for l in doc.get("leitungen", [])
                if isinstance(l, dict) and l.get("aktiv", True) and l.get("server")]

    def trunk_aktiv() -> bool:
        """Gibt es im Tab Leitungen eine aktive Leitung? (dann Zeile telrise-trunk)"""
        doc = open_db(cfgdir).get("trunk", {}) or {}
        return any(l.get("aktiv", True) for l in doc.get("leitungen", []) if isinstance(l, dict))

    @app.get("/static/setup.js")
    def setup_js():
        return send_from_directory(base / "static", "setup.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/setup")
    def setup_status():
        cfg, err = running()
        res, derr = dns(request.args.get("dns") == "1")
        import dnsprovider
        rows = evaluate(env(), cfg, err, cert(), res, derr, (data / "apns" / "AuthKey.p8").exists(), pilot(),
                        (data / "flexisip-passwd").exists(), dnsprovider.ready(acme_settings()), trunk_aktiv())
        return jsonify(ok=True, rows=rows, ts=time.time())

    def dns_fix(do: bool):
        import dnsprovider
        res, derr = dns(True)
        if derr or res is None:
            raise SetupError(derr or "DNS-Prüfung nicht möglich (Zugang von außen aus?).")
        recs = dnsprovider.missing(res)
        if not recs:
            raise SetupError("Es fehlt kein Eintrag (falsche Einträge bitte beim Anbieter selbst ändern).")
        ok, name = dnsprovider.ready(acme_settings())
        if not ok:
            raise SetupError(name)
        lines = [r["text"] for r in recs]
        if not do:
            return jsonify(ok=True, config=lines, target=f"Einträge bei {name}")
        try:
            log = dnsprovider.create(acme_settings(), recs)
        except dnsprovider.DnsProviderError as e:
            raise SetupError(str(e)) from None
        dns_cache["ts"] = 0.0
        return jsonify(ok=True, config=lines, output="\n".join(log)
                       + "\nDer öffentliche DNS zeigt neue Einträge oft erst nach einigen Minuten.")

    @app.post("/api/setup/fix/<row_id>")
    def setup_fix(row_id):
        if row_id == "dns":
            return dns_fix(bool((request.get_json(silent=True) or {}).get("apply")))
        cfg, err = running()
        if err:
            raise SetupError(err)
        try:
            lines = fix_lines(row_id, cfg, env(), trunk_server() if row_id == "telrise-trunk" else None)
        except ValueError as e:
            raise SetupError(str(e)) from None
        if (request.get_json(silent=True) or {}).get("apply"):
            return jsonify(apply(lines))
        return jsonify(ok=True, config=lines, target="Befehle für die CME")


# ---------------------------------------------------------------- Betrieb ohne CME

GIB = 1024 ** 3


def rand_zeile(zeile, st: dict, jetzt: float) -> None:
    """Zeile „Rand-Proxy“ (id rand) aus standort_status.bewerten: Tunnel, Abruf, Anmeldungen der Leitungen beim Anbieter
    laut Rand, Notbetrieb, Ersatz Zentrale"""
    import standort_status
    r = st.get("rand") or {}
    # Zwei Proxys: je eine Zeile; Leitungen zählen nur bei dem, der sie anmeldet
    reserve = bool(r.get("paar")) and not r.get("halter")
    kopf = (f"rand_{st['id']}" if r.get("paar") and not r.get("erster") else "rand", "Proxy", f"Proxy {st['name']}")
    alle = r.get("leitungen") or []
    ln = [l for l in alle if l.get("mehrfach")] if reserve else alle      # die melden immer beide an
    ersatz = [l for l in ln if l.get("ersatz_aktiv")]
    ersatz_text = f" Die Zentrale hält {len(ersatz)} Leitung(en) selbst (Ersatz Zentrale)." if ersatz else ""
    if st["tunnel"] == "fehler":
        zeile(*kopf, BAD, "Zustand nicht lesbar (Einzelheiten im Protokoll von telrise).", tab="rand")
    elif st["tunnel"] == "unbekannt":
        zeile(*kopf, BAD, "Dienst wg meldet keinen Stand." + ersatz_text, tab="rand")
    elif st["tunnel"] == "weg":
        seit = st.get("seit")
        lang = isinstance(seit, (int, float)) and jetzt - seit >= standort_status.AUSFALL_MELDEN
        if reserve:
            zeile(*kopf, BAD if lang else WARN, "Tunnel unterbrochen. Der andere Proxy hält die Leitungen.", tab="rand")
            return
        zeile(*kopf, BAD if lang else WARN, "Tunnel unterbrochen: Apps von unterwegs im Notbetrieb am Proxy, Anrufe über "
              "die Leitungen am Proxy erreichen die Zentrale nicht." + ersatz_text, tab="rand")
    else:
        a = standort_status.alter(st.get("zuletzt"), jetzt)
        if st["abruf"] != "ok":
            zeile(*kopf, WARN, f"Tunnel steht, aber der Proxy ruft nicht ab ({'noch nie' if a is None else f'zuletzt vor {int(a)} s'})."
                  + ersatz_text, tab="rand")
            return
        aus = [l for l in ln if l.get("anbieter") is False and not l.get("ersatz_aktiv")]
        unbekannt = [l for l in ln if l.get("anbieter") is None and not l.get("ersatz_aktiv")]
        teile = [f"Tunnel steht, Abruf vor {int(a)} s."]
        if r.get("paar"):
            if not reserve or len(ln) < len(alle) or not alle:
                teile.append("In Reserve: Der andere Proxy hält die Leitungen." if reserve else "Hält die Leitungen.")
        if r.get("krank"):
            teile.append("Kamailio auf dem Proxy antwortet nicht.")
        if r.get("notbetrieb"):
            teile.append("Der Proxy meldet Notbetrieb (erreicht Kamailio der Zentrale nicht).")
        if aus:
            teile.append("Beim Anbieter nicht angemeldet: " + ", ".join(l["name"] or str(l["id"]) for l in aus) + ".")
        if unbekannt:
            teile.append(f"{len(unbekannt)} Leitung(en) ohne Meldung des Proxys.")
        if ln and not aus and not unbekannt and not ersatz:
            teile.append("Alle Leitungen am Proxy angemeldet.")
        zeile(*kopf, WARN if aus or r.get("krank") or r.get("notbetrieb") or ersatz else OK, " ".join(teile) + ersatz_text, tab="rand")


def standort_zeile(zeile, st: dict, jetzt: float) -> None:
    """Zeile „Standort <Name>“ aus standort_status.bewerten (der Rand-Proxy bekommt die Zeile rand)"""
    import standort_status
    if st.get("art") == "rand":
        rand_zeile(zeile, st, jetzt)
        return
    kopf = ("standort_%s" % st["id"], "Standorte", f"Standort {st['name']}")
    kein_notruf = "" if st.get("notruf") else " Bei Internetausfall kein Notruf: keine Notrufleitung am Standort."
    if st["tunnel"] == "fehler":
        if st["id"] == 0:
            zeile("standorte", "Standorte", "Standorte", BAD, "Zustand nicht lesbar.", tab="einstellungen")
        else:
            zeile(*kopf, BAD, "Zustand nicht lesbar (Einzelheiten im Protokoll von telrise).", tab="einstellungen")
    elif st["tunnel"] == "unbekannt":
        zeile(*kopf, BAD, "Dienst wg meldet keinen Stand." + kein_notruf, tab="einstellungen")
    elif st["tunnel"] == "weg":
        seit = st.get("seit")
        lang = isinstance(seit, (int, float)) and jetzt - seit >= standort_status.AUSFALL_MELDEN
        zeile(*kopf, BAD if lang else WARN, "Tunnel unterbrochen, die Telefone dort laufen im Notbetrieb." + kein_notruf,
              tab="einstellungen")
    else:
        a = standort_status.alter(st.get("zuletzt"), jetzt)
        n = st.get("geraete")
        geraete = "Geräte unbekannt" if n is None else f"{n} Geräte angemeldet"
        if st["abruf"] == "ok":
            text = f"Tunnel steht, Abruf vor {int(a)} s, {geraete}."
        else:
            text = f"Tunnel steht, aber der Proxy ruft nicht ab ({'noch nie' if a is None else f'zuletzt vor {int(a)} s'}), {geraete}."
        zeile(*kopf, OK if st["abruf"] == "ok" and not kein_notruf else WARN, text + kein_notruf, tab="einstellungen")


def evaluate_anlage(env: dict, cert: dict | None, name: str, dns: tuple[str, str] | None, leitungen: list[dict],
                    zustand: dict[int, str], standorte: list[dict], intern: bool, apns: bool, agent: dict | None,
                    agent_fehler: str, frei: int | None, abgeschlossen: bool, zentrale: dict | None = None,
                    jetzt: float | None = None, standorte_status: list[dict] | None = None) -> list[dict]:
    """Statusseite ohne CME. Reine Funktion, die Daten holt register_anlage.
    dns: (Warnung, Hinweis) von acme.a_pruefung oder None (nicht geprüft). zustand: Leitung -> Zustand wie
    AsteriskAnlage.zustand. agent: Antwort von /status, None ohne Agent. zentrale: push_zentrale.Wache.zustand(),
    None ohne Schlüssel für den zentralen Push-Dienst. standorte_status: standort_status.bewerten (mit „seit“ =
    Beginn eines Tunnelausfalls), None = keine Zeilen für Standort-Proxys."""
    if jetzt is None:
        jetzt = time.time()
    rows: list[dict] = []

    def zeile(id_, area, title, state, detail, **mehr):
        rows.append({"id": id_, "area": area, "title": title, "state": state, "detail": detail, **mehr})

    # Einrichtung
    if abgeschlossen:
        zeile("einrichtung", "Einrichtung", "Einrichtungs-Assistent", OK, "Die Einrichtung ist abgeschlossen.")
    else:
        zeile("einrichtung", "Einrichtung", "Einrichtungs-Assistent", INFO, "Die Einrichtung ist noch nicht abgeschlossen.",
              link="/einrichtung")

    # Zertifikat
    if cert is None:
        zeile("cert", "Netz", "Zertifikat", WARN, "Noch kein Zertifikat: Der Browser warnt, Apps erreichen die Anlage "
              "von außen nicht.", tab="softphone")
    elif cert["days"] < 0:
        zeile("cert", "Netz", "Zertifikat", BAD, f"Abgelaufen ({cert.get('issuer', '')}).", tab="softphone")
    elif cert["days"] < 21:
        zeile("cert", "Netz", "Zertifikat", WARN, f"Läuft in {cert['days']} Tagen ab, die Verlängerung hat offenbar "
              "nicht geklappt.", tab="softphone")
    elif cert.get("fehlt"):
        zeile("cert", "Netz", "Zertifikat", WARN, f"Nicht vollständig, es fehlt: {', '.join(cert['fehlt'])}. Bitte neu ausstellen.", tab="softphone")
    else:
        zeile("cert", "Netz", "Zertifikat", OK, f"{cert.get('issuer', '')}, gültig noch {cert['days']} Tage.", tab="softphone")

    # DNS
    if not name:
        zeile("dns", "Netz", "Name der Anlage im DNS", INFO, "Noch kein Name eingerichtet.", tab="softphone")
    elif dns is None:
        zeile("dns", "Netz", "Name der Anlage im DNS", INFO, f"{name}: noch nicht geprüft.", tab="softphone")
    elif dns[0]:
        zeile("dns", "Netz", "Name der Anlage im DNS", WARN, dns[0], tab="softphone")
    else:
        zeile("dns", "Netz", "Name der Anlage im DNS", OK, f"{name} zeigt auf die Anlage.", tab="softphone",
              **({"hint": dns[1]} if dns[1] else {}))

    # Ports von außen: der zentrale Push-Dienst prüft sie (push_zentrale.Wache.ports_pruefen)
    erreichbar = zentrale.get("erreichbar") if zentrale else None
    ports = erreichbar.get("ports") if isinstance(erreichbar, dict) else None
    if zentrale is None:
        zeile("ports", "Netz", "Erreichbarkeit der Ports von außen", OFF,
              "Prüfung von außen braucht den zentralen Push-Dienst als Gegenstelle (kein Schlüssel eingetragen).")
    elif not ports:
        zeile("ports", "Netz", "Erreichbarkeit der Ports von außen", INFO, "Noch nicht geprüft.")
    else:
        liste = sorted(ports, key=lambda p: int(p) if str(p).isdigit() else 0)
        zu = [p for p in liste if ports[p] is not True]
        ip = erreichbar.get("ip", "")
        if zu:
            zeile("ports", "Netz", "Erreichbarkeit der Ports von außen", WARN,
                  f"Von {ip} aus nicht erreichbar: TCP {', '.join(zu)}. Portweiterleitung im Router prüfen.")
        else:
            zeile("ports", "Netz", "Erreichbarkeit der Ports von außen", OK,
                  f"Von {ip} aus erreichbar: TCP {', '.join(liste)}.")

    # Leitungen und Notruf (Texte wie anlage_asterisk.hinweise)
    import waehlplan
    from anlage_asterisk import notruf_pruefung
    if not leitungen:
        if intern:
            zeile("leitung", "Telefonie", "Leitung nach draußen", WARN,
                  "Nur intern eingerichtet: keine Leitung nach draußen, 110 und 112 gehen nicht.", tab="anlage")
        else:
            zeile("leitung", "Telefonie", "Leitung nach draußen", BAD,
                  "Es gibt keine Leitung nach draußen, auch 110 und 112 sind nicht erreichbar.", tab="anlage")
        zeile("notruf", "Telefonie", "Notruf 110/112", OFF if intern else BAD,
              "Ohne Leitung gehen 110 und 112 nicht.", tab="anlage")
    else:
        kaputt = []
        for l in leitungen:
            z = zustand.get(l["id"], "")
            if l.get("kennwort_lesbar", True) is False:
                kaputt.append(f"Leitung {l['name']}: Das Kennwort ist nicht mehr lesbar.")
            elif z in ("abgelehnt", "nicht erreichbar"):
                kaputt.append(f"Leitung {l['name']}: {z}.")
        if kaputt:
            zeile("leitung", "Telefonie", "Leitung nach draußen", BAD, " ".join(kaputt), tab="anlage")
        else:
            zeile("leitung", "Telefonie", "Leitung nach draußen", OK,
                  ", ".join(f"{l['name']}: {zustand.get(l['id']) or 'Zustand unbekannt'}" for l in leitungen), tab="anlage")
        d = waehlplan.Daten(standorte=standorte, anschluesse=[], gruppen=[], rufnummern=[], leitungen=leitungen)
        probleme = notruf_pruefung(d, zustand)
        if any(st == "bad" for st, *_ in probleme):
            zeile("notruf", "Telefonie", "Notruf 110/112", BAD, " ".join(x for st, x, _ in probleme if st == "bad"), tab="einstellungen")
        elif probleme:
            zeile("notruf", "Telefonie", "Notruf 110/112", WARN, " ".join(x for _, x, _ in probleme), tab="einstellungen")
        else:
            zeile("notruf", "Telefonie", "Notruf 110/112", OK, "Notrufleitung je Standort gewählt und erreichbar.", tab="einstellungen")

    if apns:
        zeile("push", "Dienste", "Push für iPhones (APNs)", OK, "Schlüssel ist hochgeladen.", tab="softphone")
    elif zentrale is not None:
        zeile("push", "Dienste", "Push für iPhones (APNs)", OK, "Über den zentralen Push-Dienst.", tab="softphone")
    else:
        zeile("push", "Dienste", "Push für iPhones (APNs)", INFO,
              "Kein APNs-Schlüssel: iPhones klingeln nur, solange die App läuft.", tab="softphone")
    if zentrale is not None:
        ok, seit = zentrale.get("ok"), zentrale.get("seit")
        if ok is None:
            zeile("push_zentrale", "Dienste", "Zentraler Push-Dienst", INFO, "Noch nicht geprüft.", tab="softphone")
        elif ok:
            zeile("push_zentrale", "Dienste", "Zentraler Push-Dienst", OK, "Erreichbar.", tab="softphone")
        else:
            seit = seit if isinstance(seit, (int, float)) else jetzt
            fehler = zentrale.get("fehler") or "unbekannt"
            # push_zentrale.SCHLUESSEL_UNGUELTIG: der Dienst ist da, lehnt aber den Schlüssel ab
            was = fehler if fehler == "Schlüssel ungültig oder gesperrt" else f"nicht erreichbar: {fehler}"
            zeile("push_zentrale", "Dienste", "Zentraler Push-Dienst", WARN if jetzt - seit < 600 else BAD,
                  f"Seit {time.strftime('%H:%M', time.localtime(seit))} {was}", tab="softphone")
    for st in standorte_status or []:
        standort_zeile(zeile, st, jetzt)
    mail = bool(env.get("VM_SMTP_HOST", "").strip() and env.get("VM_SMTP_USER", "").strip())
    zeile("smtp", "Dienste", "E-Mail-Versand (Voicemail, Aufzeichnung)", OK if mail else INFO,
          "Mailserver eingetragen." if mail else "Kein Mailserver eingetragen: Voicemails und Aufnahmen kommen nicht per Mail.")

    # Server
    if agent_fehler:
        zeile("agent", "Server", "Dienste-Agent", BAD, agent_fehler)
    elif agent is None:
        zeile("agent", "Server", "Dienste-Agent", OFF, "Kein Agent eingerichtet (kein AGENT_URL).")
    else:
        zeile("agent", "Server", "Dienste-Agent", OK, f"Version {str(agent.get('version') or '–')[:7]}")
    if frei is None:
        zeile("platz", "Server", "Freier Platz", INFO, "Unbekannt.")
    else:
        text = f"{frei / GIB:.1f} GB frei.".replace(".", ",")
        zeile("platz", "Server", "Freier Platz", BAD if frei < 2 * GIB else WARN if frei < 5 * GIB else OK, text)
    return rows


def register_anlage(app, an, cfgdir: Path) -> None:
    """GET /api/setup und /static/setup.js im Betrieb ohne CME"""
    import shutil
    from flask import jsonify, request, send_from_directory

    import einrichtung      # Push: dieselbe Prüfung wie der Assistent (Schlüssel und Key-ID)
    import push_zentrale

    base = Path(__file__).resolve().parent
    data = Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push"))
    dns_cache: dict = {"ts": 0.0, "res": None, "name": None}
    lock = threading.Lock()

    def name() -> str:
        doms = open_db(cfgdir).get("telrise-acme", {}).get("domains") or []
        return str(doms[0]).strip() if doms else os.environ.get("SIP_GW_NAME", "").strip()

    def dns(n: str, force: bool) -> tuple[str, str] | None:
        if not n:
            return None
        with lock:
            if force or dns_cache["name"] != n or time.time() - dns_cache["ts"] > 600:
                import acme
                host = os.environ.get("VM_HOST_IP", "").strip()
                try:
                    dns_cache["res"] = acme.a_pruefung([n], host) if host else None
                except Exception as e:  # noqa: BLE001
                    dns_cache["res"] = (f"Prüfung fehlgeschlagen: {type(e).__name__}: {e}", "")
                dns_cache.update(ts=time.time(), name=n)
            return dns_cache["res"]

    def cert() -> dict | None:
        import acme
        try:
            return {**acme.cert_info((data / "tls" / "cert.pem").read_bytes()), "fehlt": acme.fehlende_namen(open_db(cfgdir))}
        except Exception:  # noqa: BLE001
            return None

    def agent() -> tuple[dict | None, str]:
        url = os.environ.get("AGENT_URL", "").strip()
        if not url:
            return None, ""
        import dienste
        try:
            return dienste.Client(url, os.environ.get("AGENT_TOKEN", "")).aufruf("GET", "/status", zeitlimit=5), ""
        except dienste.AgentFehler as e:
            return None, e.text

    def zentrale() -> dict | None:
        """Zustand der Überwachung, None ohne Schlüssel für den zentralen Push-Dienst"""
        wache = app.config.get("PUSH_ZENTRALE")
        if wache is None or not push_zentrale.gesetzt(open_db(cfgdir)):
            return None
        return wache.zustand()

    def standorte_status() -> list[dict]:
        """Zustand der Standort-Proxys. Scheitert das Sammeln, zeigt jeder Proxy eine BAD-Zeile (nie stilles Fehlen)."""
        import standort_status
        try:
            zeilen = standort_status.zustand(an, data, time.time())
        except Exception:  # noqa: BLE001
            logging.getLogger("setupstatus").exception("Zustand der Standort-Proxys nicht lesbar")
            try:
                orte = [s for s in an.daten().standorte if s.get("proxy")]
            except Exception:  # noqa: BLE001
                return [{"id": 0, "name": "", "tunnel": "fehler", "notruf": True}]
            return [{"id": s["id"], "name": s.get("name", ""), "tunnel": "fehler", "notruf": True,
                     **({"art": "rand"} if s.get("art") == "rand" else {})} for s in orte]
        wache = app.config.get("STANDORT_WACHE")
        for z in zeilen:
            z["seit"] = wache.ausfall_seit(z["id"]) if wache else None
        return zeilen

    @app.get("/static/setup.js")
    def setup_js():
        return send_from_directory(base / "static", "setup.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/setup")
    def setup_status():
        doc = open_db(cfgdir).get("einrichtung", {})
        doc = doc if isinstance(doc, dict) else {}
        n = name()
        d = an.daten()
        ag, fehler = agent()
        frei = ag.get("frei") if ag and isinstance(ag.get("frei"), int) else None
        if frei is None:
            try:
                frei = shutil.disk_usage(cfgdir).free
            except OSError:
                frei = None
        rows = evaluate_anlage(dict(os.environ), cert(), n, dns(n, request.args.get("dns") == "1"), d.leitungen,
                               an.zustand(d.leitungen), d.standorte, doc.get("anbindung") == "intern",
                               einrichtung.apns_da(data), ag, fehler, frei, bool(doc.get("abgeschlossen")),
                               zentrale(), time.time(), standorte_status())
        return jsonify(ok=True, rows=rows, ts=time.time())
