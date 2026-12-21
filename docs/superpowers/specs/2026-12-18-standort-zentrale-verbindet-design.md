# Standort-Proxy: Kopplung „Zentrale verbindet“ (Kurzentwurf, 18.12.)

## Warum

Bisher baut der Proxy am Standort alles auf: HTTPS zur Zentrale (Kopplung, Abruf alle 60 s) und den
WireGuard-Tunnel (Endpunkt `<SIP_GW_NAME>:51820`). In Max' Netz darf 192.168.30.0/24 (proxy.example.com)
kein anderes Netz erreichen, die Zentrale telefon2 (192.168.20.112) erreicht den Proxy aber. Der Nutzer will,
dass in solchen Netzen die Zentrale die Verbindung aufbaut (Entscheidung 18.12.).

## Ziele, Nicht-Ziele

- Ziel: Ein Standort kann wahlweise so gekoppelt werden, dass die Zentrale den Tunnel aufbaut und hält; danach läuft
  alles (Kopplung, Abruf, SIP) durch den Tunnel. Der Proxy braucht keinen Weg zur Zentrale außerhalb des Tunnels.
- Nicht-Ziel: den bisherigen Weg ersetzen. Eine Zentrale in der Cloud erreicht einen Standort hinter NAT nicht;
  ohne Adresse bleibt alles wie in T2 (Zeichen für Zeichen dieselben Befehle und Dateien).
- Anti-Ziel: ein Schlüssel oder Code, der nach der Kopplung noch etwas öffnet.

## Ansätze

1. **Vorläufiger Schlüssel aus dem Code (gewählt):** Beide Seiten leiten aus dem Einmalcode einen vorläufigen
   WireGuard-Schlüssel des Proxys ab. Die Zentrale trägt ihn mit Adresse und Keepalive als Peer ein, der Tunnel steht,
   der Proxy koppelt durch ihn und tauscht dabei den vorläufigen gegen einen eigenen Schlüssel. Ein Befehl wie bisher.
2. Proxy zeigt seinen Schlüssel, der Administrator trägt ihn in der Zentrale ein: zwei Schritte hin und her, fehleranfällig.
3. Zentrale koppelt den Proxy über einen eigenen Dienst am Proxy (HTTP am Standort): neue offene Stelle am Proxy.

## Entwurf

- **Oberfläche (Karte „Standorte“, Abschnitt Proxy):** Feld „Adresse des Proxys (die Zentrale verbindet sich)“,
  leer = wie bisher. Erlaubt: IPv4 oder DNS-Name, optional `:Port` (Standard 51820). Gespeichert in der Spalte
  `standort.proxy_adresse` (DB-Version 9). Ändern der Adresse wirkt sofort auf die Peers (kein neues Koppeln).
- **Kopplungscode mit Adresse:** Die Zentrale vergibt die Tunneladresse schon beim Erzeugen des Codes (reserviert für
  den Standort), leitet den vorläufigen Schlüssel ab und schreibt einen Peer mit `Endpoint = <adresse>`,
  `PersistentKeepalive = 25`, `AllowedIPs = <wg_ip>/32`. Der Peer verschwindet, wenn der Code abläuft, verworfen oder
  benutzt wird (telrise schreibt die Peers spätestens 60 s nach Ablauf neu).
- **Ableitung:** privater Schlüssel = sha256(`"telrise-standort-vorlaeufig\0" + code`) (32 Byte, WireGuard klemmt selbst),
  öffentlicher = X25519. Zentrale mit `cryptography`, Proxy mit openssl wie `wg_schluessel` in install.sh.
- **Befehl:** `… | sudo bash -s -- --standort <Code> --zentrale-verbindet <Schlüssel der Zentrale>@<Tunneladresse>`.
  Kein Name der Zentrale nötig. Proxy: vorläufigen Schlüssel setzen, nur `wg` starten (fester ListenPort 51820,
  Peer ohne Endpoint), auf den Handshake warten (bis 120 s), dann `POST http://<WG_NETZ>.1:<Port>/client/v1/standort/koppeln`
  durch den Tunnel mit dem neuen eigenen Schlüssel. Die Zentrale ersetzt den vorläufigen Peer durch den echten
  (gleiche Adresse, Endpoint, Keepalive), der Proxy schaltet auf seinen Schlüssel um, dann der Rest des Stacks.
- **Abruf:** `standort_abruf.py` nimmt `zentrale_url = http://<WG_NETZ>.1:<Port>`; HTTP ist nur an die Tunneladresse
  der Zentrale erlaubt (der Tunnel verschlüsselt), sonst weiter nur HTTPS.
- **Zentrale, Weg durch den Tunnel:** aus `telrise-wg` nur TCP auf den festen Port für telrise (nur
  `/client/v1/standort/koppeln` und `/daten`), dazu wie bisher SIP 5060 und RTP. Technischer Weg (DNAT im Dienst
  `wg` o. Ä.) bleibt dem Umsetzer; alles andere aus dem Tunnel bleibt gesperrt.
- **Statusseite, Mail, Notbetrieb, Entkoppeln:** unverändert.

## Dem Umsetzer überlassen

Name des Ports durch den Tunnel, wie telrise Pfade außer den zwei Standort-Pfaden aus dem Tunnel abweist,
Zeitpunkt des Neuschreibens der Peers, Form der Prüfung der Adresse.
