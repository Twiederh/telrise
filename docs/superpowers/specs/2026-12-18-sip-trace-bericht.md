# SIP-Trace in der Anlage ohne CME – Bericht (18.12.)

Branch `sip-trace`, Entwurf `2026-12-18-sip-trace-design.md`, Plan `docs/superpowers/plans/2026-12-18-sip-trace.md`.

## Was es gibt

Neuer Tab „SIP-Trace“ (nur `ANLAGE=asterisk`):

- Trace für ein Gerät oder eine Leitung starten, Dauer 1–60 min (Standard 10). Es läuft immer nur ein Trace, höchstens 10 bleiben gespeichert, jeder höchstens 20 MB.
- Liste der Traces mit Zustand: läuft, beendet, Zeit abgelaufen, 20 MB erreicht, telrise neu gestartet, Lücken. Dazu Öffnen, pcap und Löschen.
- Gesprächsliste je Call-ID mit Zeit, Methode, Von, An, Status und Anzahl der Nachrichten. Verbundene Abschnitte bei Asterisk stehen eingerückt darunter („Abschnitt bei Asterisk“). OPTIONS sind standardmäßig ausgeblendet (Schalter), dazu eine Suche nach Nummer, Methode oder Call-ID.
- Ablaufdiagramm eines Gesprächs:
  - Spalten für Gerät, Kamailio, Asterisk, telrise und Anbieter.
  - Pfeile mit Methode bzw. Status und Transport, Ports darunter, Zeit relativ zum Anfang.
  - Ein Klick zeigt die Nachricht vollständig im Klartext.
- pcap-Download (LinkType 101, für Wireshark).

## Wie es läuft

Kamailio lädt `siptrace` (`trace_mode 1`, HEPv3, `trace_on 0`):

- Es spiegelt bei eingeschaltetem Trace jede empfangene und gesendete Nachricht an `TRACE_ZIEL`. Standard ist `<NETZ>.11:9060`, die feste Adresse von web.
- telrise schaltet per JSON-RPC `siptrace.status on|off|check`. Beim Start schaltet es immer aus.
- Alle 30 s gleicht telrise den Zustand ab. Hat Kamailio neu gestartet und meldet `Disabled`, schaltet telrise wieder ein und vermerkt die Lücke.

telrise (`sip_trace_web.py`) nimmt an UDP 9060 nur Pakete an, die alle Bedingungen erfüllen:

- Absender ist `HOST_IP` oder `<NETZ>.1`.
- Es ist gültiges HEPv3.
- Der Inhalt ist SIP.
- Port 5069 (RPC) ist nicht beteiligt.

`sip_trace.Zuordnung` entscheidet je Nachricht, ob sie zum Ziel gehört:

- **Gerät:** Adresse aus htable `adr`, Anmeldename im Digest, Benutzer in From und To. Am Standort-Proxy zählt die Tunneladresse plus `X-Telrise-Quelle`; die Tunneladresse allein trifft nie.
- **Leitung:** Adressen des Anbieters und `line`-Kürzel.
- Ein Treffer nimmt die ganze Call-ID auf.
- Abschnitte bei Asterisk (B2BUA) kommen über ein Zeitfenster von 5 s und eine gemeinsame Nummer dazu, auch rückwirkend aus einem Puffer von 10 s.

## Entscheidungen unterwegs

- **Testanlage `TRACE_ZIEL=${HOST_IP}:9060`:** web läuft dort im Netz von `netz`, nicht auf .11. Ohne diese Einstellung blieben T1, T2, T4 und T5 leer. Installation und Anlagen-Stack behalten den Standard .11.
- **Nummernvergleich:** Asterisk nennt das Amt `+493027999`, das Telefon wählt `03027999`. Die letzten 8 Ziffern (`praesenz.normal`) unterscheiden sich. `_gleiche_nummer` vergleicht deshalb ohne `+` und führende Nullen, ab 6 Ziffern auch das Endstück der längeren Nummer.
- **Status nach 407:** Der Status eines Gesprächs ist die Antwort auf den höchsten CSeq unter den dialogbeginnenden Anfragen. Vorher zeigte jeder Anruf mit Digest den Status 407.
- **Adresse nach Neustart von Kamailio:** `adr` ist nicht dauerhaft. Ist es leer, bleibt die bekannte Adresse; sonst fehlte gerade das REGISTER nach dem Neustart.
- **Diagramm:** Geräte der Testanlage und telrise haben dieselbe IP wie Kamailio. Die Spalte heißt deshalb nur an Kamailios Ports „Kamailio“ (`kamailio_ports` in `GET /api/sip-trace`), Port 5074 heißt „telrise“.
- **trace.js:** Die Datei braucht eine eigene Flask-Route (`static_folder=None`).
- **T2:** Der Ablauf wartet nach `pjsip send register` auf die Bindung beim Amt. Die Attrappe löscht sie kurz, sonst kam es zu einem Wettlauf.

## Getestet

- `tests/run.sh`: 71/71, rc 0.
- Testanlage T1–T5 einzeln grün:
  - **T1:** Anruf 21 → Amt mit Status 200, Abschnitt bei Asterisk mit der Adresse des Amts, ohne OPTIONS weniger Gespräche.
  - **T2:** Leitung des Amts mit REGISTER und eingehendem Anruf, ohne den gleichzeitigen internen Anruf 22 → 23.
  - **T3:** Beenden meldet `Disabled`, WEBAUS/WEBAN → `unterbrochen`, Kamailio aus.
  - **T4:** KAMAILIONEU → Lücke, wieder `Enabled`, REGISTER danach im Trace.
  - **T5:** zwei Geräte hinter einer IP.
- Voller Lauf: 168/168 (163 vorher plus T1–T5), `OHNE_EXT=1` 5/5, `OHNE_STANDORTE=1` 11/11, rc 0.
- Im Browser gegen die Testanlage geprüft:
  - Tab, Starten und Beenden mit Countdown, Liste mit Lücke und „telrise neu gestartet“.
  - Gesprächsliste mit eingerücktem Abschnitt bei Asterisk, OPTIONS-Schalter.
  - Diagramm mit getrennten Spalten, Klartext der 407 beim Klick, pcap (200, `application/vnd.tcpdump.pcap`).

## Nicht geprüft

- Echter Server: cme-server bzw. Installation mit web auf .11.
- Echte Geräte und echte Leitungen.
- Geräte über TLS: Die Testanlage nutzt nur UDP. `trace_mode 1` hängt an den Nachrichten im Kern; erwartet ist der entschlüsselte Text, gesehen ist das nicht.
- Wie topos sich im Trace zeigt.
- Standort-Proxy Ende zu Ende (nur Unit-Test).

TLS-Leitungen laufen an Kamailio vorbei und sind bewusst nicht im Trace; der Tab weist beim Auswählen darauf hin.

## Bekannt

- Vorhandenes Rauschen, nicht vom Trace: Kamailio meldet bei Antworten auf REGISTER ohne Contact `lval_pvar_assign(): non existing right pvar` (`$(hdr(Contact)[*]{s.tolower})`).
- T4: Die Lücke gilt bis zum nächsten Abgleich nach dem Wiedereinschalten als offen (bis 30 s).
- Ein Gerät, das sich ganz abmeldet, bleibt bis zum Ende des Trace zugeordnet.
- Zwei kurze Nummern mit gleichem Ende (ab 6 Ziffern) im selben 5-s-Fenster können einen fremden Abschnitt bei Asterisk dazuholen.
