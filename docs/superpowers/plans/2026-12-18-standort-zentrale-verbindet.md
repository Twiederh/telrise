# Standort-Proxy „Zentrale verbindet“ Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein Standort-Proxy kann so gekoppelt werden, dass die Zentrale den WireGuard-Tunnel aufbaut und Kopplung und Abruf durch den Tunnel laufen.

**Architecture:** Optionale Adresse des Proxys je Standort; aus dem Einmalcode leiten beide Seiten einen vorläufigen Schlüssel ab, die Zentrale trägt ihn als Peer mit Endpoint/Keepalive ein, der Proxy koppelt durch den Tunnel und tauscht den Schlüssel. Ohne Adresse bleibt T2 unverändert.

**Tech Stack:** Python/Flask (telrise), Bash (install.sh, wg.sh), nftables, WireGuard, openssl, `cryptography`.

**Spec:** docs/superpowers/specs/2026-12-18-standort-zentrale-verbindet-design.md (Grundlage: …-standort-proxy-design.md und Bericht …-standort-proxy-t2-bericht.md)

## Global Constraints

- Ohne Adresse am Standort: Befehl, Peers, `standort.json`, Abruf exakt wie T2 (bestehende Tests unverändert grün).
- Mit `ANLAGE=cme` bleibt `kamailio.cfg` Zeichen für Zeichen gleich; ohne `STANDORTE=1` ändert sich nichts.
- DB-Version 9, Spalte `standort.proxy_adresse` (TEXT, NULL = Proxy verbindet).
- Ableitung: privater Schlüssel = sha256(`b"telrise-standort-vorlaeufig\0" + code.encode()`), öffentlicher = X25519 davon (Base64 wie `wg pubkey`).
- Befehl: `curl -fsSL <INSTALL_URL> | sudo bash -s -- --standort <Code> --zentrale-verbindet <ZentralePub>@<WG_IP>`.
- Zentrale-Peer mit Adresse: `Endpoint = <adresse>:<port, Standard 51820>`, `PersistentKeepalive = 25`, `AllowedIPs = <wg_ip>/32`. Vorläufiger Peer nur solange der Code gilt (spätestens 60 s nach Ablauf weg).
- Proxy: fester `ListenPort = 51820`, Peer der Zentrale ohne Endpoint, Handshake-Wartezeit bis 120 s.
- HTTP nur an `<WG_NETZ>.1` (Tunneladresse der Zentrale), sonst bleibt HTTPS Pflicht (`standort_abruf.py`, install.sh).
- Aus `telrise-wg` erreicht der Proxy an der Zentrale nur SIP 5060, RTP und telrise für `/client/v1/standort/koppeln` und `/client/v1/standort/daten`; jeder andere Pfad aus dem Tunnel 403/404.
- Keine E-Mail-Adressen, keine Passwörter in Code/Doku/Commits; `.github/workflows` nicht ändern; Commits deutsch mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Testanlage nur mit `PROJEKT=anlagetest-t2 NETZ=172.30.88 STANDORT_NETZ=172.30.89`; nie `anlagetest`/`anlagetest-st` anfassen.

## Review Focus

- Abgelaufener oder benutzter Code: vorläufiger Peer muss weg sein; wer den alten Code kennt, kommt nicht mehr in den Tunnel.
- Adresse ändern nach der Kopplung: Peer bekommt neuen Endpoint ohne neues Koppeln.
- Zweite Kopplung desselben Standorts mit Adresse (Proxy neu aufgesetzt): gleiche Tunneladresse, alter Schlüssel raus.
- Ungültige Adressen (Leerzeichen, Schema, IPv6, Port 0/70000, Zeilenumbruch) werden abgelehnt, nie in `peers.conf` geschrieben.
- Pfade außer koppeln/daten aus dem Tunnel (z. B. `/api/…`, `/einrichtung`) sind nicht erreichbar.

---

### Task 1: Zentrale – Adresse, vorläufiger Peer, Befehl

**Files:** Modify `db.py`, `standort_proxy.py`, `anlage_asterisk.py` (Standort-API, falls dort gespeichert), `static/anlage.js` (Karte Standorte); Test `tests/test_standort_proxy.py` (und vorhandene DB-Tests).

**Interfaces – Produces:**
- `vorlaeufig_pub(code: str) -> str` und `vorlaeufig_priv(code: str) -> bytes` in `standort_proxy.py`.
- `adresse_pruefen(text: str) -> str | None` (normalisiert `host[:port]`, ValueError mit deutscher Meldung).
- `peers_conf(conn, wg_netz, jetzt)` liefert zusätzlich vorläufige Peers (offener, gültiger Code mit Adresse) und für gekoppelte Standorte mit Adresse `Endpoint`/`PersistentKeepalive`.
- `befehl(...)` mit Adresse → Form `--zentrale-verbindet <pub>@<wg_ip>`; ohne Adresse unverändert.
- `koppeln()` Antwort mit Adresse: `zentrale_url = http://<WG_NETZ>.1:<TUNNEL_WEB_PORT>`, `endpunkt = ""`.

- [ ] Tests zuerst (rot zeigen): Ableitung gegen festen Testvektor (openssl-Ergebnis im Test festhalten), Adressprüfung (gültig/ungültig wie Review Focus), Code mit Adresse reserviert wg_ip, peers_conf mit vorläufigem Peer, ohne nach Ablauf (Uhr stellen), nach `koppeln` echter Peer mit Endpoint/Keepalive, ohne Adresse Ausgabe identisch zu vorher, DB-Migration 8→9.
- [ ] Umsetzen; telrise schreibt `peers.conf` neu beim Erzeugen/Verwerfen/Benutzen eines Codes, beim Ändern der Adresse und im 60-s-Abgleich (Ablauf).
- [ ] Karte: Feld „Adresse des Proxys (die Zentrale verbindet sich)“, Hinweis, wann man es braucht.
- [ ] `tests/run.sh` grün, commit.

### Task 2: Weg durch den Tunnel und Proxy-Seite von wg/Abruf

**Files:** Modify `kamailio/wg.sh`, `kamailio/standort_abruf.py`, ggf. `installation/docker-compose.yml`, `standort_proxy.py`/`auth.py` (Pfadsperre aus dem Tunnel); Tests `tests/test_standort_abruf.py`, `tests/test_wg_sh*.py` o. Ä.

**Interfaces – Consumes:** `TUNNEL_WEB_PORT` aus Task 1. **Produces:** Zentrale erreichbar unter `http://<WG_NETZ>.1:<TUNNEL_WEB_PORT>` aus `telrise-wg`, nur die zwei Standort-Pfade; `wg.sh standort` mit festem ListenPort 51820 und Peer ohne Endpoint, wenn `standort.json` kein `endpunkt` hat.

- [ ] Tests zuerst: Abruf erlaubt `http://<WG_NETZ>.1:…`, lehnt `http://` an andere Adressen weiter ab; wg.sh-Konfiguration mit/ohne Endpunkt; Pfadsperre (anderer Pfad aus dem Tunnel → 403/404).
- [ ] Umsetzen (Weg frei wählbar, z. B. nft-DNAT im Dienst `wg` auf telrise; Forward-Regel nur dafür).
- [ ] Testanlage `P0 P1 P2 P5 P9 P13 P17` mit den Werten oben grün (T2-Weg unverändert), commit.

### Task 3: install.sh `--zentrale-verbindet`

**Files:** Modify `installation/install.sh`; Test `tests/test_install_sh.py`.

**Interfaces – Consumes:** Ableitung (Task 1), Tunnelweg (Task 2).

- [ ] Tests zuerst: Parser (`--standort <Code> --zentrale-verbindet <pub>@<ip>`, Fehlermeldungen, `--zentrale` und `--zentrale-verbindet` schließen sich aus), Ableitung des vorläufigen Schlüssels mit openssl = Testvektor aus Task 1, vorläufige `standort.json` ohne Token.
- [ ] Ablauf: Docker wie bisher, vorläufigen Schlüssel schreiben (0600, nie in argv), nur `wg` starten, Handshake bis 120 s abwarten (sonst klare Meldung: „Die Zentrale hat den Tunnel nicht aufgebaut: Adresse in der Karte Standorte und UDP 51820 zum Proxy prüfen.“), neuen eigenen Schlüssel erzeugen, koppeln durch den Tunnel, `standort.json` endgültig, `wg` mit eigenem Schlüssel neu, übriger Stack. Zweiter Lauf ohne Code wie bisher.
- [ ] `tests/run.sh` grün, commit.

### Task 4: Installationstest I16, Doku

**Files:** Modify `tests/installation/los.sh` (und Hilfen), `CLAUDE.md`, neuer Bericht `docs/superpowers/specs/2026-12-18-standort-zentrale-verbindet-bericht.md`.

- [ ] I16: zweiter „leerer Server“ als Standort, dessen Weg zur Zentrale gesperrt ist (nur Antworten auf Verbindungen der Zentrale erlaubt); Standort in der Zentrale mit Adresse anlegen, Code holen, `install.sh --standort … --zentrale-verbindet …`, Tunnel steht, Abruf frisch, Telefon am Standort ruft die Zentrale an, ohne Tunnel geht ein interner Anruf vor Ort (wie I15). Dazu: abgelaufener Code → vorläufiger Peer weg.
- [ ] Voller `tests/installation/los.sh` grün, `tests/run.sh` grün, Testanlage voller Lauf grün (mit den Werten oben), Bericht und CLAUDE.md (Abschnitt Standort-Proxy), commit.
