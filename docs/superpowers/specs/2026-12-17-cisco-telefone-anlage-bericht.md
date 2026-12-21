# Cisco-Telefone in der Anlage ohne CME – Bericht (17.12.2026)

Branch `cisco-telefone` (nicht gepusht), Entwurf `2026-12-17-cisco-telefone-anlage-design.md`, Plan
`docs/superpowers/plans/2026-12-17-cisco-telefone-anlage.md`, Grundlage Prüfbericht `2026-12-16-cisco-telefone-pruefung.md`.

## Ergebnis

Cisco 8845/88xx, 6901 und ATA192 (Port 1/2) lassen sich in telrise anlegen. telrise erzeugt Telefondatei und Zugang,
der neue Dienst `cisco` liefert die Dateien per TFTP und HTTP aus und meldet unbekannte Geräte. Das 8845 bekommt die
Gespräche der anderen Geräte seiner Nummer als dialog-NOTIFY im Format der CME (Belegt, Gehalten, „Forts.“). Der
Hinweis-Anruf beim Halten lässt Telefone mit Leitungsanzeige aus. Alles nur mit `ANLAGE=asterisk`; mit CME bleibt
`kamailio.cfg` Zeichen für Zeichen gleich, Feld `cisco` und Routen gibt es dort nicht.

In der Testanlage laufen alle Abläufe dazu grün (Z1–Z7, S28, S29). Mit echten Geräten ist noch nichts geprüft.

## Was gebaut wurde (Tasks 1–8)

| Teil | Dateien | Kurz |
|---|---|---|
| Telefondatei | `cisco_geraete.py`, `cisco/vorlagen/{8845,6901,ata}.xml`, `tests/daten/cisco/` | Vorlagen ohne Kennwörter, MACs, Adressen; Ersetzen nur in `<sipLines>`; `loadInformation` leer ohne Firmware; `dialplan.xml`, `softkey_cme.xml`, `SIP_Germany/g3-tones.xml` |
| Daten und Oberfläche | `cisco_web.py`, `phoneapp.py`, `static/anlage.html/.js` | Feld `cisco` am Tischtelefon, Neustart nach Änderung, gesehene Geräte, Hochladen von Firmware/Tönen/Hintergründen, eigener Tab „Cisco-Telefone“ |
| Dienst `cisco` | `cisco_dienst.py`, Compose (Installation: Modul/Profil `cisco`, Anlagen-Stack, Testanlage), `agent.py`, `modul.py` | TFTP 69, HTTP/1.1 6970, nur `HOST_IP`, nur private Absender, root nur zum Binden, dann uid 10001 |
| Kamailio | `kamailio/kamailio.cfg.template` (`WITH_ASTERISK`) | Alarm-REFER 202, `DIALOG_ABO`, `NEUSTART`, `ANGENOMMEN_MELDEN`, Auslassen im `HINWEIS_RUF` |
| Leitungsanzeige | `cisco_dialog.py`, `sharedline.py`, `anlage_asterisk.py`, `halten.py` | Abos, NOTIFY im CME-Format, nur Gespräche der anderen Geräte, Abos überleben Neustart |
| Testanlage | `tests/anlage/szenarien.py`, `sipclient.py`, `los.sh` | S28, S29, Z1–Z7 |

## Entscheidungen während der Umsetzung

- **Eigener Tab „Cisco-Telefone“** statt Karten im Tab Anlage (Vorgabe des Nutzers am 17.12.: inhaltlich abgegrenzte
  Tabs statt Scrollen). „+ Gerät“ im Tab Anlage bekam die Art „Cisco-Telefon“.
- **Rechte des Dienstes:** Er startet als root, bindet Port 69 und 6970 und wechselt dann per `setgroups([])`, `setgid`,
  `setuid` auf uid 10001. Compose: `cap_drop ALL`, `cap_add NET_BIND_SERVICE, SETUID, SETGID`, kein `DAC_OVERRIDE`.
  Das Volume `cisco` ist nur lesbar eingehängt, schreibbar ist allein `gesehen/` (`volume.subpath`, Compose ≥ 2.26).
- **Neustart-NOTIFY:** Kamailio nimmt `NOTIFY Event: service-control` nur per UDP von Quellport 5074 an `APP_PORT`
  (5062) und nur von `HOST_IP` oder 172.16/12 an (dieselbe Vertrauensgrenze wie für Asterisk und den Warteraum),
  und nur mit `X-Telrise-Geraet`. Es geht allein an den Contact dieses Geräts.
- **Annehmendes Gerät:** Asterisk weiß nicht, welches Gerät hinter Kamailio angenommen hat. Kamailio meldet es bei der
  200 mit `NOTIFY Event: x-telrise-angenommen` (`X-Telrise-Call`, `X-Telrise-Geraet`) an telrise, das Gespräch geht dann nur an die
  anderen Geräte. Ohne Meldung bekommen alle Abos das Gespräch (lieber doppelt als „frei“ trotz Gespräch).
- **Abos überleben einen Neustart von telrise:** `cisco-dialog-abos.json` im Konfigurationsordner (0600, atomar, ohne
  Gespräche). Danach bekommt jedes Abo einmal ein volles NOTIFY aus dem Bestand.
- **`DIALOG_NOTIFY_PAUSE` 0,2 s:** Das erste NOTIFY direkt nach der 200 auf das SUBSCRIBE beantwortete Kamailio mit
  `404 Not here`, weil topos den Abo-Dialog in dem Augenblick noch nicht kannte (Mitschnitt; dasselbe NOTIFY später: 200).
- **Wählplan des Telefons:** statt Mustern je erster Ziffer eine genaue Regel je interner Nummer; 110/112 zuerst ohne
  Wartezeit; eine Nummer, die Präfix einer anderen oder von 110/112 ist, wartet 3 s.
- **Gesehene Geräte** meldet der Dienst als Datei `gesehen/<MAC>.json` im Volume, nicht per `POST` an telrise wie im
  Entwurf.

## Testanlage

Test-Cisco-Telefon `LABcis` (Nummer 21, fiktive lokal verwaltete MAC, `+sip.instance` aus der MAC), über die
Schnittstelle angelegt wie ein echtes. Abläufe (Buchstabe Z):

| Ablauf | Prüft |
|---|---|
| Z1 | Datei per TFTP (Antwort von neuem Port) und HTTP/1.1 `text/xml`, Nummer drin, kein fremdes Kennwort; unbekannte MAC binnen 15 s unter `GET /api/cisco/gesehen` |
| Z2 | Alarm-REFER → 202, Log „Cisco-Alarm von … bestätigt“, kein `F2B`; REFER ohne Dialog sonst 403 |
| Z3 | Abo auf 21; A (21) ruft 22 → `confirmed`, Halten → `pval="no"`, Auflegen → `terminated` |
| Z4 | Abo auf eine fremde Nummer → 403, ohne Anmeldung → 407 |
| Z5 | A (21) ruft nach draußen und hält; B schickt „Forts.“ (INVITE mit Replaces aus dem NOTIFY) → B hat das Gespräch, Ton in beide Richtungen, A bekommt BYE, beim Amt kein neuer Anruf, Anzeige `terminated` |
| Z6 | Hinweis-Anruf: Cisco mit Abo klingelt nicht, die Gigaset-Attrappe (21, ohne Abo) schon; Fortsetzen beendet das Klingeln |
| Z7 | `POST /api/cisco/neustart/<name>` → `action=restart` nur an dieses Gerät, ohne `X-Telrise-Geraet`; das andere Telefon der Nummer bekommt nichts; Nicht-Cisco-Gerät → 400 |
| S28 | Leitungsanzeige: das annehmende Gerät sieht sein eigenes Gespräch nicht |
| S29 | Hinweis-Anruf mit und ohne Abo, nach Abo-Ende klingelt das Telefon wieder |

Gefunden beim ersten Lauf (beides Fehler im Test, nicht im Produkt):
- Z2 verglich eine gemischt geschriebene Zeichenkette mit einer klein geschriebenen.
- Z5: Der Testton von `LABcis` war 0x55, in A-law Stille; `sipclient` filtert Stille. Jetzt 0x5A. Gegenprobe mit einer
  App (Übernehmen eines Gesprächs nach draußen mit und ohne Halten) hatte Ton.

Ergebnisse:
- Z1–Z7 einzeln: alle grün (zweiter Lauf, nach den beiden Testkorrekturen), rc 0.
- Voller Lauf: 145/145 grün, dazu angehängt `OHNE_EXT=1` 5/5 und `OHNE_STANDORTE=1` 11/11, rc 0 (Projekt `anlagetest-c8`).
- `tests/run.sh`: 64/64 ok, rc 0.

Der Dienst `cisco` lief in der Testanlage im echten Stack (Override im Netzwerkraum der Anlage, `volume.subpath`
für `gesehen/`) ohne Änderung an den Compose-Dateien.

## Nicht geprüft

- **Echte Geräte.** Am Prüfstand: erst `tools/cisco_pruef.py` beenden (sonst ist Port 69 belegt), dann die Geräte über
  „Anlegen → vorhandenes Tischtelefon“ übernehmen: 8845 (21), 6901 + ATA-Port 1 (22), ATA-Port 2 (23). Zu prüfen:
  Bereitstellung über den Dienst, deutsche Töne, Wählplan (`dialplan.xml`) und Softkey-IDs (nur am Gerät prüfbar),
  LED und „Forts.“ am 8845 bei einem Gespräch auf 21 über eine App, Neustart per Knopf, Hochladen einer Firmware.
- Installation mit Modul `cisco` auf einem echten Server (Agent, Profil), Port 69 im Host-Netz eines echten Servers.
- Tab „Cisco-Telefone“ nur in einem Wegwerf-Container im Browser gesehen, nicht in der Testanlage.

## Bekannte Grenzen und offene Kleinigkeiten

- Behoben (Nachbesserung 1): Bei Anrufen nach draußen meldet Asterisk als Gegenseite `s` (`ConnectedLineNum` des
  Dial mit `b(amt-kanal^s^1)`), das NOTIFY nannte `sip:s@…`. Jetzt nimmt `Quelle._gegen` in `cisco_dialog.py` dann
  die gewählte Nummer aus `AUFNAHME_EXTERN` am Gerätekanal (gesetzt in `[raus]`), BridgeEnter überschreibt eine
  Nummer nie mit `s`, ohne Ersatz steht `anonymous`. Wählplan unverändert. Unit-Test in `tests/test_cisco_dialog.py`;
  Z5 prüft `+493027999` (vor dem Fix rot mit `'s'`). Der Anzeigename bleibt leer, wenn Asterisk nur `s` meldet.
- Ein aus der Datei geladenes Abo gilt bis zu seinem Ablauf als aktiv. Hat das Telefon es in Wahrheit nicht mehr,
  klingelt es so lange beim Hinweis-Anruf nicht.
- Quelle 172.16/12 für das Neustart-NOTIFY ist zu breit, wenn `HOST_IP` selbst in 172.16/12 liegt (`install.sh`
  erlaubt das): Ein LAN-Gerät, das von Port 5074 sendet, könnte Tischtelefone neu starten. Besser: nur `HOST_IP` oder
  eine feste Adresse von telrise.
- Behoben (Gesamtprüfung): 481 und andere Antworten auf NOTIFYs gelten nur von Kamailio; `DIALOG_NOTIFY_PAUSE` nur
  beim neuen Abo und per Timer (nicht mehr `sleep` im Empfangsthread unter der Sperre), spätere NOTIFYs desselben
  Abos warten dahinter; 404 auf das erste NOTIFY → einmal ein neues volles. Sonst NOTIFYs über UDP ohne Wiederholung.
- Behoben (Gesamtprüfung): Absenderprüfung `_von_kamailio` per `ipaddress` (HOST_IP, 127.0.0.1, 172.16.0.0/12 statt
  jedes `172.*`, also nicht mehr öffentliche Netze wie 172.104/14); NOTIFYs gehen nur an Record-Route/Contact mit der
  IP des Absenders oder HOST_IP, sonst an den Absender.
- Behoben (Gesamtprüfung): `dialplan.xml` kennt alle internen Nummern der Anlage (Anschlüsse, Gruppen, Menüs,
  Konferenzräume), nicht nur die Leitungen der Cisco-Telefone; sonst war z. B. Gruppe 210 an einem Telefon auf 21
  nicht wählbar. **Die Telefone lesen `dialplan.xml` nur beim Neustart.**
- Behoben (Gesamtprüfung): Die Telefondateien schreibt telrise erst nach dem Speichern der Geräte und liest im
  Abgleich alle 60 s die Geräte unter der Sperre (vorher konnte der Abgleich eine frische Datei mit altem Kennwort
  überschreiben). Hochladen entpackt ohne die Sperre. Platzhalter in einem Durchgang (Name `{{KENNWORT}}` zeigte das
  Kennwort). `gesehen/` höchstens 200 Dateien, HTTP mit 10 s Zeitlimit. Ohne Abo keine getvar-Rundreisen in
  `Quelle`. ATA Port 2 (gemeldet als `ATA<MAC[2:]>01`): „Anlegen“ setzt MAC und Port 2 ein, wenn Port 1 bekannt ist.
- Das annehmende Gerät wird nicht gesichert: nach einem Neustart von telrise sieht es sein laufendes Gespräch wieder.
- Testtelefone teilen eine IP. Die Anmeldung eines Geräts mit `+sip.instance` entfernt Contacts derselben Nummer von
  derselben privaten Adresse (gewollt für neu installierte Apps); in der Testanlage trifft das `LABa` beim Abmelden von
  `LABcis`. Jeder Ablauf meldet seine Telefone neu an.
- Weitere kleine Punkte aus den Reviews (TFTP-Fristen und -Plätze, alte Firmware-Dateien bleiben beim Ersetzen
  liegen, Gerätenamen mit `-`/`_` fallen still aus `X-Telrise-Ohne`) stehen im Ledger der Umsetzung. Bewusst offen:
  `NEUSTART` 172.16/12 in Kamailio (wie `AST_CONTACT`/`CONF`), globales `MAX_CONTENT_LENGTH`, `_bestand` überschreibt
  Hold, annehmendes Gerät nach einem Neustart von Kamailio nicht gemeldet.
- Der Commit `777cbef` (Transporte TCP und TLS immer anlegen) kam von außerhalb dieses Plans auf den Branch: Asterisk
  hat jetzt immer `transport-tcp` (5080) und `transport-tls` (5081), nur im Docker-Netz (veröffentlicht bleibt
  5080/udp). Eine Änderung an Transporten braucht einen Neustart von Asterisk, ein reload reicht nicht.

## Zurückgestellte Kleinigkeiten (aus den Einzelprüfungen)

Behoben in der Gesamtprüfung (d26b2a5): Platzhalter in einem Durchgang, dateien_neu unter der Sperre, gesehen/ begrenzt, HTTP-Timeout, NOTIFY-Ziel und Quellprüfung samt 481, Pause per Zeitgeber mit einer Wiederholung bei 404, Entpacken ohne Sperre, Kommentar zu 777cbef. Noch offen:

- Task 1: Steuerzeichen in Namen machen XML ungültig
- Task 1: ATA-Port nicht auf 1/2 geprüft
- Task 1: doppelte MAC überschreibt still; ungültige MAC bricht mitten im Schreiben ab
- Task 1: SIP_PORT unbenutzt; Test ohne __main__-Wächter; userLocale SIP_German_Germany fragt nicht vorhandenes Paket an
- Task 2: Test ">22<" or "22" immer wahr; falscher Kommentar test_cisco_web.py:738; doppelte Schlüsselsuche cisco_neustart; Schreibfehler CISCO_DIR nicht in der Oberfläche
- Task 2: Hakenfehler → kein Neustart des geänderten Telefons (nur protokolliert)
- Task 3: TFTP-Worker ohne Gesamtfrist bei falschen ACKs; ACK nur IP, nicht Port geprüft
- Task 3: 32 TFTP-Plätze von einem Absender belegbar; Überlauf ohne Protokoll
- Task 4: NEUSTART-Quelle 172.16/12 zu breit, wenn HOST_IP selbst in 172.16/12 (install.sh erlaubt das) → besser HOST_IP oder feste telrise-IP (TELRISE_WEB_IP)
- Task 4: alle Zweige verworfen → 480 ungetestet; nur erste Event-Kopfzeile geprüft
- Task 5: Bestand kann frischeres Halten überschreiben (_bestand prüft laufend nicht erneut)
- Task 5: sendto und DB-Zugriffe unter Sperren (_bestand, abgelaufen → nummer_von)
- Task 5: Abruf mit Expires 0 liefert leeren Body; Tags aus random statt secrets; kein Expires-Minimum
- Task 5: annehmendes Gerät nicht gesichert → nach Neustart sieht es sein laufendes Gespräch wieder (sichere Richtung)
- Task 5: volles NOTIFY nach Neustart entfällt bei Ausnahme in _bestand oder Agent nach 30 s nicht bereit
- Task 5: Abo-Datei bei jedem NOTIFY neu geschrieben, ohne fsync
- Task 6: übrig gebliebene .hochladen-*-Ordner nach Absturz nicht aufgeräumt
- Task 6: alte Firmware-Dateien bleiben beim Ersetzen liegen
- Task 6: Knopf nach 401 nicht wieder aktiv; Cisco-Dateien als Abschnitt statt eigener Karte
- Task 6: ZIP-intern Datei a und Ordner a/b nicht gegeneinander vorgeprüft (meldet „teilweise abgelegt“)
- Task 7: Gerätenamen mit -/_/Umlaut still aus X-Telrise-Ohne gefiltert, ohne Protokollzeile
- Task 7: Nummernvergleich nr == nummer exakt statt praesenz.normal()
- Task 7: HINWEIS_RUF mit allgemeinen $var-Namen ($var(ok) auch in TO_APP)
- Task 8: Z4 „telrise sieht nichts“ nur indirekt geprüft
- BridgeEnter zwischen Schnappschuss und Nachholen eines neuen Abos geht verloren (nur Anzeige); ziel() ignoriert Hostnamen im Record-Route (heute immer HOST_IP).
