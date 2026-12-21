# Standort-Proxy „Zentrale verbindet“: Bericht (18.12.)

Branch `standort-umgekehrt` (Entwurf `2026-12-18-standort-zentrale-verbindet-design.md`, Plan in
`docs/superpowers/plans/`). Anlass: Am Standort proxy.example.com (192.168.30.0/24) darf das Netz kein anderes Netz
erreichen. Die Zentrale (telefon2, 192.168.20.112) erreicht den Proxy aber. Mit einer Adresse des Proxys baut deshalb
die Zentrale den WireGuard-Tunnel auf. Kopplung, Abruf und SIP laufen danach nur durch den Tunnel. Ohne Adresse bleibt
alles wie in T2, Zeichen für Zeichen: dieselben Befehle, `peers.conf`-Blöcke und Dateien. Mit `ANLAGE=cme` ändert sich
nichts.

## Gebaut

**Zentrale (telrise, Aufgabe 1)**

- DB-Version 9 bringt zwei neue Spalten:
  - `standort.proxy_adresse`: IPv4 oder DNS-Name, optional `:Port`, Standard 51820. Geprüft wird sie mit
    `standort_proxy.adresse_pruefen`.
  - `standort.kopplung_pub`: der öffentliche vorläufige Schlüssel des offenen Codes. Der Code selbst steht nirgends.
- Feld in der Karte „Standorte“ und `PUT /api/anlage/standort/<id>` mit `proxy_adresse`. Eine Änderung schreibt
  `peers.conf` sofort neu; neu koppeln ist dafür nicht nötig.
- Ableitung: privater Schlüssel = sha256(`"telrise-standort-vorlaeufig\0" + Code`), öffentlicher = X25519.
- Ein Code für einen Standort mit Adresse macht drei Dinge:
  - Er reserviert die Tunneladresse.
  - Er schreibt einen vorläufigen Peer `# Standort <id> (vorläufig)` mit `Endpoint = <Adresse>` und
    `PersistentKeepalive = 25`.
  - Der Befehl lautet `--standort <Code> --zentrale-verbindet <Schlüssel der Zentrale>@<Tunneladresse>`, ohne Namen
    der Zentrale.
- Der vorläufige Peer verschwindet, wenn der Code benutzt, verworfen oder abgelaufen ist. Nach dem Ablauf schreibt
  telrise die Peers spätestens nach 60 s neu.
- Nach der Kopplung gilt der echte Peer: eigener Schlüssel des Proxys, gleiche Adresse, Endpoint und Keepalive.

**Weg durch den Tunnel (Aufgabe 2)**

- telrise lauscht ohne CME zusätzlich auf 8091.
  - `standort_proxy.TunnelWeg` erkennt den Port am Socket und lässt nur `/client/v1/standort/koppeln` und `/daten`
    durch, sonst 404.
  - Sie entfernt `X-Forwarded-*` und setzt das Merkmal `telrise.tunnel`. Damit gilt HTTP auch, wenn `VERWALTUNG_NETZE` das
    Tunnelnetz nicht enthält.
- `wg` der Zentrale leitet `<WG_NETZ>.1:8091` per DNAT an `WG_WEB_ZIEL` (`<NETZ>.11:8091`). Aus dem Tunnel gilt sonst
  nur, was T2 erlaubt.
- Endpoints mit DNS-Namen löst `wg_hilfe.py aufloesen` alle 10 s auf, mit 3 s Frist je Name.
- Der Proxy hat einen festen ListenPort 51820 und einen Peer der Zentrale ohne Endpoint. Liegt `vorlaeufig.key` da,
  ist sie der eigene Schlüssel.
- Der Abruf nimmt HTTP nur an genau `http://<zentrale_wg_ip>:8091`, und nur wenn `zentrale_wg_ip` im /24 der eigenen
  `wg_ip` auf `.1` endet. Sonst gilt weiter nur HTTPS.

**`install.sh --standort <Code> --zentrale-verbindet <Pub>@<WG_IP>` (Aufgabe 3, Nachbesserung in Aufgabe 4)**

Ablauf:

1. Vorläufigen Schlüssel aus dem Code ableiten.
2. Vorläufige `standort.json` schreiben.
3. Nur `wg` starten, in der neuesten Version auf `main` mit `telrise-kamailio`. Gestartet wird immer mit
   `--force-recreate`.
4. Höchstens 120 s auf den Handshake der Zentrale warten.
5. Durch den Tunnel koppeln. Dabei wird `vorlaeufig.key` gelöscht.
6. Den ganzen Stack in der Version der Zentrale starten.

Einzelheiten:

- **Wann ein Handshake zählt:** wenn er ab dem Start von wg kam, oder als laufende Sitzung des vorläufigen Schlüssels.
  Laufend heißt: `wg/if.pub` ist der vorläufige Schlüssel, der Handshake ist nicht älter als dessen Setzen und jünger
  als 180 s. Das ist nötig, weil `wg.sh` ein eigenes `telrise-wg` übernimmt. `--force-recreate` allein erzwingt also keinen
  neuen Handshake.
- **Neukoppeln eines gekoppelten Standorts:** `standort.json`, `.env` und die Compose-Datei werden vorher gesichert
  (`*.vorher`).
  - Scheitert der Lauf, bevor der Code verbraucht ist, legt der EXIT-Trap die Sicherung zurück. Ein Lauf ohne Code
    repariert dann.
  - Erst nach gelungener Kopplung wird die Sicherung gelöscht.
- **Unerwartete Antwort nach verbrauchtem Code:** Die Meldung sagt, dass ein neuer Code aus der Karte Standorte nötig
  ist. Die Merkdatei `wg/.code-verbraucht` verhindert dann das Zurücklegen.

## Entscheidungen

- **wg vor der Kopplung aus `main`:** Die Version der Zentrale kommt erst mit der Kopplung. install.sh (curl | bash)
  kennt seinen eigenen Commit nicht, und `main` ist ohne Zentrale erreichbar. Die Zentrale, die den Befehl erzeugt, ist
  mindestens so neu. Danach läuft der ganze Stack in der Version der Zentrale. Risiko: Ein künftiger Bruch in
  `wg.sh standort` auf `main` stört die Kopplung.
- **Port `127.0.0.1:8091` immer veröffentlicht:** Compose kennt keine bedingten Ports. Ohne Veröffentlichung verwirft
  Dockers FORWARD-Kette die per DNAT umgeleiteten Pakete trotz unseres `accept`. Deshalb ist der Port auch ohne
  `STANDORTE` veröffentlicht, nur an 127.0.0.1. `install.sh` der Zentrale bricht ab, wenn TCP 8091 belegt ist.
- **Docker < 28: LAN-Zugriff auf `<NETZ>.11:8091`:** Ältere Docker-Versionen lassen aus dem LAN, mit einer Route ins
  Docker-Netz, auch `<NETZ>.11:8091` direkt zu. Auch dort gibt es nur koppeln und daten mit Code bzw. Token. Das ist
  nur dokumentiert, nicht gesperrt.
- **Der vorläufige Peer ersetzt den echten:** Ein Code für einen schon gekoppelten Standort mit Adresse ersetzt dessen
  Peer, solange der Code gilt. WireGuard erlaubt eine AllowedIPs-Adresse nur bei einem Peer. Der laufende Proxy
  verliert den Tunnel bis zur Kopplung, zum Verwerfen oder zum Ablauf.
- **Kein Neuschreiben der Peers durch den Proxy:** Die Zentrale hält den Tunnel mit Keepalive 25. Der Proxy schickt
  selbst nur Antworten und eigene Handshakes an den Endpunkt, den er aus dem Handshake kennt.

## Tests

- **`tests/test_install_sh.py`:** neue Prüfungen für die Nachbesserung.
  - Start von wg mit `--force-recreate`.
  - Handshake: laufende Sitzung des vorläufigen Schlüssels ok; zu alt, vor dem Setzen oder fremder Schlüssel nicht.
  - Neukoppeln ohne Handshake: alter Stand zurück, Meldung, keine `*.vorher`. Danach repariert ein Lauf ohne Code.
  - Neukoppeln mit unerwarteter Antwort: „neuen Code“, kein Zurücklegen.
  - Neukoppeln mit Erfolg: neue `standort.json`, keine Sicherung.
  - Vor dem Fix ist der Test rot.
- **I16 in `tests/installation/los.sh`** (`ablaeufe.py i16*`, `standort_verbindet.py`, `telefone.py` mit Parametern):
  - **Aufbau:** dritter „leerer Server“ `telriseinst-standort2` (.12, LAN `telriseinst-lan2` 172.28.252.0/24, Standardroute
    dorthin). Die iptables-Kette `TELRISEINST-SPERRE` verwirft neue Verbindungen zur Zentrale (.3) und zählt sie;
    Antworten sind erlaubt, die Registry ist erreichbar. Das Telefon `telriseinst-telefon` hängt zusätzlich im LAN2 (.20).
  - **Zentrale:**
    - Ungültige Adresse ergibt 400.
    - Standort mit falscher Adresse.
    - Code A: vorläufiger Peer (Schlüssel aus dem Code, Endpoint, Keepalive) in `peers.conf` und `wg`. Nach dem
      Verwerfen ist er aus beiden weg.
    - Code B: Befehl mit `--zentrale-verbindet <Schlüssel der Zentrale>@<Tunneladresse>`.
  - **Falsche Adresse:** install.sh bricht mit „Die Zentrale hat den Tunnel nicht aufgebaut …“ ab
    (`TELRISE_HANDSHAKE_WARTEN=40`). Der Code steht weder in der Ausgabe noch im Protokoll. wg läuft mit dem vorläufigen
    Schlüssel, ListenPort 51820, Peer ohne Endpoint.
  - **Adresse korrigiert:** Der Peer bekommt den neuen Endpoint, Code B gilt weiter.
  - **Derselbe Befehl gelingt:**
    - Dienste laufen.
    - `standort.json` hat `zentrale_url` `http://<WG_NETZ>.1:8091` und keinen Endpunkt.
    - `vorlaeufig.key` ist weg, `.env` hat die Version der Zentrale (wg startete mit einer anderen).
    - Kein Token und kein Code im Protokoll, `abruf.ok` ist frisch.
  - **Durch den Tunnel:**
    - daten ohne Token → 401.
    - `/api/anlage` und `/einrichtung` → 404.
    - `<WG_NETZ>.1:8080` ist nicht erreichbar.
    - koppeln mit dem benutzten Code → 403.
  - **Reparaturlauf ohne Code:** Exit 0, `standort.json` unverändert.
  - **Zentrale nach der Kopplung:**
    - Tunnel und Abruf sind ok.
    - Der echte Peer trägt den Schlüssel aus `public.key` des Proxys, Endpoint .12:51820 und Keepalive 25.
    - Der vorläufige Schlüssel steht weder in `peers.conf` noch in `wg`.
    - Die DNAT-Regel zu `<NETZ>.11:8091` steht. Damit ist der echte Docker-Weg `<WG_NETZ>.1:8091` → web im Docker
      der Installation (dind, Docker 27.5.1) geprüft.
  - **Telefone:** ST51 → 33 durch den Tunnel mit Ton beidseitig. Notbetrieb: ST51 → 52 vor Ort, → 33 ergibt 503.
    Danach ZT33 → 51.
  - **Statusseite:** zählt 2 Geräte über den Proxy.
  - **Sperre:** Der Zähler der Sperre ist seit dem Start unverändert. Der Standort hat die Zentrale außerhalb des
    Tunnels nie angefragt; nur eigene Handshakes an UDP 51820 zählt eine eigene Regel.
- **Ergebnisse:** siehe unten (Läufe).

## Läufe

- `tests/run.sh`: 68/68, rc 0.
- `tests/installation/los.sh` (I1–I16): alle Abläufe grün nach 1001 s, rc 0 (17 I16-Schritte). Kopplung nach der
  Korrektur in 13 s (die Zentrale hielt die Sitzung mit dem vorläufigen Schlüssel schon). Notbetrieb nach 13 s, Tunnel
  danach sofort wieder da. Sperre: die Probe von Hand (4 SYN) gezählt, danach 0; die Regel für eigene Handshakes des
  Proxys an UDP 51820 blieb ebenfalls bei 0.
- Testanlage (`PROJEKT=anlagetest-t2 NETZ=172.30.88 STANDORT_NETZ=172.30.89 tests/anlage/los.sh`): 153/153 ok, angehängt `OHNE_EXT=1` 5/5 und `OHNE_STANDORTE=1` 11/11, rc 0;
  danach `--weg` mit denselben Werten.

## Nicht geprüft

- Echte Netze: Zentrale telefon2 und Standort proxy.example.com mit der Sperre zwischen den Netzen, Router dazwischen,
  DNS-Name als Adresse des Proxys.
- Docker ≥ 28 mit eigenen raw-Regeln gegen direkte Zugriffe auf Containeradressen. Der Weiterleitungsweg ist in dind
  (Docker 27.5.1) und in der Docker-Desktop-VM geprüft, nicht auf einem Debian/Ubuntu-Server.
- Ablauf eines Codes von selbst. Im Test wird er verworfen (`DELETE`); dabei wird dieselbe Funktion `peers_conf` mit
  der Uhr benutzt, das Neuschreiben nach Ablauf ist per Unit-Test geprüft.
- Neukoppeln eines gekoppelten Standorts mit `--zentrale-verbindet` Ende zu Ende (nur `test_install_sh.py`).
- Karte „Standorte“ mit dem Feld Adresse im Browser.

## Offen

- Ein Code für einen gekoppelten Standort mit Adresse unterbricht dessen Tunnel, solange der Code gilt. Die Karte bietet
  dann „Entkoppeln“, per API ist es möglich.
- Geht die Antwort der Kopplung verloren (Tunnel bricht genau dann ab), ist der Code verbraucht. Der Proxy hat dann nur
  die vorläufige `standort.json` und braucht einen neuen Code.
- Nach einem gescheiterten Handshake läuft wg weiter mit dem vorläufigen Schlüssel, bis zum nächsten Lauf oder zum
  Ablauf des Codes.
- `127.0.0.1:8091` ist auf dem Host der Zentrale für lokale Prozesse offen (nur koppeln und daten).
- Auflösen der Endpoints alle 10 s verlängert bei langsamem DNS den Takt von `wg`.
