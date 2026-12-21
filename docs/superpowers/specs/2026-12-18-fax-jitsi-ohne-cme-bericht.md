# Fax und Jitsi ohne CME – Bericht (18.12.2026, Branch `fax-jitsi-ohne-cme`)

Entwurf: `2026-12-18-fax-jitsi-ohne-cme-design.md` („Jigasi nur intern“). Plan: `docs/superpowers/plans/2026-12-18-fax-jitsi-ohne-cme.md`. Ausführliche Fassung der Fakten: CLAUDE.md, Absatz „Fax und Jitsi ohne CME“.

## Gebaut
- Faxnummern als eigene Art der Anlage: Tabelle `fax` (DB-Version 9, dazu `leitung.t38`), gemeinsamer Nummernraum, Ziel „Fax“ für Rufnummern, Empfang `[fax-empfang]` ohne Aufzeichnung, Senden `[fax-raus]` → `[raus]` mit den Rechten des Absenders, T.38 je Leitung.
- `faxablage.py`: Fax-Dateiverwaltung aus `vmapps.py` gelöst, gemeinsam für CME und Anlage (URLs `/api/vmapps/fax/…` gleich). `fax_anlage.py` bindet die Anlage an; Übersicht `GET /api/fax`.
- Jitsi-Räume in der Anlage: `jitsi.register(..., anlage=…)`, Räume im Nummernraum, Wählplan `[von-geraet]` → Warteraum `telrise-confwait`, Menüaktion „Jitsi-Raum“, Räume als Ziel von Rufnummern und Adressen.
- Rückweg von Jigasi nur intern: Kamailio `route[VON_JIGASI]`, Asterisk `[von-jitsi]` (nur Anschlüsse und Gruppen, ohne Rechte, kein REFER).
- Module `fax` und `jitsi`, eigene Tabs „Fax“ und „Jitsi“.
- Compose: `CONFWAIT_HOOK_URL` in `docker-compose.anlage.yml`, `installation/docker-compose.yml` und der Testanlage.
- Testanlage: Faxgerät im Amt (`+493027995`, `ReceiveFAX`), Testseite als G4-TIFF im Amt, Jigasi-Attrappe `tests/anlage/jigasi/jigasi.py` (.33), Abläufe F1–F3 und J1–J7.

## Entscheidungen
Alle Rulings stehen mit Begründung im Ledger der Umsetzung; die wichtigsten:
- Vorwahl einer Faxnummer in `[abgehend]` kommt vom Standort der Leitung ihrer abgehenden Rufnummer (Faxnummern haben keinen Standort).
- Absender ohne „abgehend“ (Faxnummer oder Anschluss): 400 vor dem Anlegen des Auftrags, nicht als gescheiterter Auftrag.
- Jitsi-Rufnummernziele springen nicht durch `[faxziel]`: Ansage und Aufzeichnung der Leitung gelten bis zum Warteraum; dort endet die Aufnahme wie bei Konferenzräumen (J6).
- Kamailio-Ziel des Rückwegs ist `sip:jitsi@CME_IP:CME_PORT` (in der Anlage ist CME_IP Asterisk); in `route[CONF]` fällt mit `WITH_ASTERISK` der CME-Zweig weg.
- Zeilen für Jitsi (`jitsi` in `[von-geraet]`, `[von-jitsi]`) nur mit mindestens einem Raum: Ohne Räume bleibt der Wählplan Zeichen für Zeichen gleich.
- Tabs Fax/Jitsi verschwinden bei Modul aus (wie Aufzeichnung). Im Tab Jitsi ohne CME fehlen „Telefon einladen erlauben“, Codec-Klasse, Dial-Peers und „Name von draußen“.
- Adressen auf Faxnummern gibt es nicht: `phoneapp.write_sip_aliases` lässt Faxnummern aus (schon vorher so), ein Anruf an `faxnr@…` endet bei Kamailio (J7: 407).

## Schlussprüfung
Gesamtprüfung durch einen frischen Reviewer: „mit Korrekturen“. Behoben, jeweils mit vorher rotem Test:
- Kamailio `route[CONF]`: Der Warteraum durfte Jigasi von jeder Adresse in 172.16/12 und von `HOST_IP` aus anwählen, in jeden Raum. Seit dieser Zweig in der Anlage aktiv ist, hätte jeder andere Container auf dem Host Jigasi in fremde Jitsi-Konferenzen schicken können. Jetzt nur `CME_IP` (Asterisk) und nur eingerichtete Räume (`~<jid>` in der htable `conf`, nur ohne CME); `test_kamailio_cfg`, `test_jitsi`; J1, J2, J6 grün.
- T.38: Es gab keinen UDPTL-Bereich, Asterisk hätte 4000–4999 genommen (nicht veröffentlicht), jede T.38-Übertragung wäre gescheitert. Jetzt `udptl.conf` 40380–40399, RTP 40200–40379; `test_fax_anlage` prüft Bereich und Veröffentlichung. T.38 selbst bleibt ungetestet.
- `[von-jitsi]` übernahm die Nummer aus dem From von Jigasi; jetzt immer `"Jitsi" <jitsi>`; `test_waehlplan`, J3.
Bewusst nicht geändert: `dialout` gilt ohne CME nicht (bekannte Grenze). Zurückgestellt: kleinere Punkte (Modul jitsi aus lässt `/api/jitsi` erreichbar, FILTER mit Bindestrich am Ende von telrise-fax geerbt, Warteraum mit CME per Timer, Meldung bei gelöschtem Absender, `wahlplan_neu`).

## Getestet
- `tests/run.sh`: 66/66 (ein früherer Lauf parallel zur Testanlage: `test_sharedline` rot, allein dreimal grün)
- Testanlage einzeln: F1 (Amt faxt über eine aufgezeichnete Leitung mit Ansage an 8100: 1 Seite, PDF, keine Ansage, keine Aufnahme), F2 (8100 faxt ans Amt über [raus] mit NR1: SUCCESS, Seite beim Amt, Minuten der Leitung gezählt, keine Aufnahme), F3 (Ausland ohne Freigabe und 110: FAILED, nichts beim Amt; 8101 ohne abgehende Rufnummer: 400), J1 (Raum vom Amt, Raum im Kopf `Jitsi-Conference-Room`, keine `X-Telrise-*` bei Jigasi, Ton beidseitig), J2 (Jigasi lehnt ab, Warteraum mit `conf-waitforleader`, Hook im Protokoll, zweiter Versuch verbunden), J3 (Jigasi ruft 21: „Jitsi“, Ton beidseitig), J4 (110, 112, `*98`, 0049…, Ortsnummer, Menü 200, Raum 300, Fax 8100, Jitsi 8888: alles 404, niemand klingelt, nichts beim Amt; REFER im Gespräch 403), J5 (gefälschtes `X-Telrise-Room`/`X-Telrise-Ziel` wirkungslos, `jitsi` direkt: 404), J6 (Ansage, Aufnahme der Leitung endet vor dem Warteraum), J7 (Adresse → Raum; Adresse auf Faxnummer abgewiesen).
- Testanlage, voller Lauf: 163/163, rc 0, angehängt `OHNE_EXT=1` 5/5 und `OHNE_STANDORTE=1` 11/11.
- `kamailio -c` mit frisch gebautem Image: Anlage mit und ohne `WITH_EXT`, CME.

## Nicht geprüft
- Echte Faxgeräte, T.38 über eine echte Leitung (getestet nur spandsp gegen spandsp im simulierten Amt, seit 19.12. mit T.38 und G.711), Faxmail Ende zu Ende.
- Echter Jigasi/Jicofo in der Anlage (nur die Attrappe; Gastgeber-Warten von Jicofo nur nachgestellt durch Ablehnen).
- Tabs Fax und Jitsi mit echten Daten im Browser.
- Installation (Agent, Module `fax`/`jitsi` über den Agent) nur über `test_install_compose`, nicht über `tests/installation/los.sh`.

## Bekannte Grenzen
- `test_sharedline` scheiterte einmal unter Last (Testanlage lief parallel), allein dreimal grün; die Datei ist im Branch unverändert.
- Ein Raum ohne `@` (Muc leer) wird von Kamailio mit 400 „Bad Room“ abgewiesen; die Testanlage nutzt deshalb `testraum@conference.jitsi.test`.
