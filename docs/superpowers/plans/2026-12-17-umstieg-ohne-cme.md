# Umstieg von der CME auf die Anlage ohne CME (nur Softphones und DECT)

Stand 17.12. Ziel: Die Telefonie läuft ohne Cisco CME. Asterisk meldet sich selbst bei den Providern an, die Apps (iOS, Mac, Windows) und das Gigaset N610 (DECT) melden sich über Kamailio an. Die Cisco-Telefone (8845, 6901, ATA192) fallen weg.

Grundsatz: **Die neue Anlage läuft zuerst daneben.** Die CME bleibt bis zum Ende von Phase 5 unverändert und ist der Rückweg.

## 1. Bestand der CME (ausgelesen am 17.12. per `show running-config`)

| Was | Auf der CME | In der Anlage |
|---|---|---|
| Leitung sipgate | Dial-Peer 1/2, `sipconnect.sipgate.de`, UDP, `asserted-id ppi`, Codec-Klasse 2, Fax per Pass-through | Leitung, Format „ohne +“ möglich. **Nicht echt geprüft**, Anlage schickt PAI statt PPI |
| Leitung Deutsche Giganetz | Dial-Peer 3/4, `tel.dgn.digital`, TCP hinaus, T.38 | Leitung, echt geprüft am 14.12. (`gerufen=fest`, „Nur der Kontoname“) |
| Webex Calling (Local Gateway) | Dial-Peer 100, `sip-server`, SRTP, STUN | **Fehlt.** Es gibt nur Adressen (`name@domain`) über Kamailio, keinen Webex-Trunk |
| Anschlüsse (DN) | 1 Keller (…279), 2 Max (…283), 3 Test2 (…284), 4 Max (…2024990), 5 Petra (…4170058), 6/7 = 300/301 (ATAs), 8 (…2090, Leitungsgruppe am 8845), 9 Windows (…2092) | Anschlüsse mit Durchwahl, Rufnummern je Leitung. DNs sind auf der CME volle E.164-Nummern, in der Anlage kurze Nummern (Zuordnung in 3.2) |
| Weiterleitung bei besetzt/keine Antwort | DN 1 → Voicemail 8000 nach 20 s | Postfach je Anschluss, Klingeldauer einstellbar |
| Voicemail | Asterisk im CME-Stack (Pilot 8000) | `app_voicemail` der Anlage, `*98` |
| Ansagemenü | +…285 → Asterisk (TestIVR) | Ansagemenü, Rufnummer zeigt auf das Menü |
| Konferenz | 3333 → Asterisk | Konferenzraum (ConfBridge) |
| Jitsi | 8888 → Kamailio 5068 → Jigasi, Warteraum in Asterisk | **Fehlt** (nur CME-Betrieb: Dial-Peers, Tab Jitsi nicht in der Anlage) |
| Fax | +…296 → Asterisk (Fax Büro) | **Fehlt** |
| Warteschlange | +…892821 → Asterisk | **Fehlt** (`app_queue` nicht geladen). Nur Klingelgruppen (alle gleichzeitig) |
| Aufzeichnung | `media-class 8999` (SIPREC) auf beiden Leitungen | Aufzeichnung je Leitung (MixMonitor) |
| Rufnummer +…892820 | Dial-Peer 112 (Ziel im Auszug abgeschnitten) | klären |
| Geräte | 8845 (Pool 4, vier DNs), 6901, 2 × ATA190, Gigaset N610 (Pool 1), MOB-Pools 7/8 (Apps) | Apps und N610. Cisco fällt laut Vorgabe weg |

**Entscheidungen vor dem Start** (siehe Abschnitt 6): Webex Calling, Fax, Warteschlange, Jitsi.

## 2. Phase 0 – Vorbereitung (kein Eingriff in den Betrieb)

1. **Host festlegen.** Die Anlage braucht dieselben Ports wie der Stack `cmeconfig` (5062, 5064, 5066, 5068, 5074, 5080, 40000–40399). Auf cme-server mit derselben IP geht das nicht. Möglich sind:
   - eine eigene VM mit Debian 12 (x86-64, Empfehlung), oder
   - eine zweite IP auf cme-server als `HOST_IP` (ungetestet, Traefik 80/443 kollidiert mit dem vorhandenen Traefik).
2. Zahlenplan festlegen (3.2) und als Tabelle hier eintragen.
3. Bei sipgate und Deutscher Giganetz nachsehen bzw. anfragen:
   - ob ein **zweites Konto oder eine Testnummer** möglich ist (für den Parallelbetrieb), und
   - ob ein Konto zwei Anmeldungen gleichzeitig zulässt (dann könnte die Anlage es ohne Umzug mitbenutzen; eingehend klingelt dann nur einer).
   - wie der Provider einen **Notruf** testen lässt (nie selbst 110/112 an einer echten Leitung wählen).
4. Voicemail-Nachrichten, die bleiben sollen, sichern (Spool im Volume des CME-Stacks). Eine Übernahme in die Anlage ist nicht gebaut.

## 3. Phase 1 – Anlage aufsetzen

1. Auf dem neuen Host: `curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/installation/install.sh | sudo bash`.
2. Mit dem Einmal-Passwort anmelden, eigenes Passwort setzen, danach `/var/log/telrise-install.log` löschen (enthält das Einmal-Passwort).
3. Assistent `/einrichtung`: Name, Anbindung, Nummern, Module, Push, Testanruf (`*43`).

### 3.1 Leitungen

- **Erst eine Testleitung** (zweites Konto/Testnummer aus Phase 0). Die Hauptkonten bleiben auf der CME.
- Deutsche Giganetz: `tel.dgn.digital`, TCP, `gerufen=fest`, Anrufer kommen als `0049…`.
- sipgate: `sipconnect.sipgate.de`, UDP, Format prüfen (`e164` oder `ohneplus`). Offen: ob sipgate die Absendernummer per PAI annimmt (CME schickt PPI).
- Grenzen je Leitung setzen: Minuten pro Tag, gleichzeitige Gespräche (CME: sipgate 4, DGN 2), Ausland nur mit Freigabe.
- Notrufleitung je Standort festlegen.

### 3.2 Zahlenplan (Vorschlag, vom Nutzer zu bestätigen)

| Durchwahl | Name | Rufnummer | Postfach |
|---|---|---|---|
| 279 | Keller | +4930274191279 | ja, nach 20 s |
| 283 | Max | +4930274191283 | ja |
| 284 | Test2 | +4930274191284 | nein |
| ? | Max (2. Nummer) | +4930272024990 | ? |
| ? | Petra | +4930274170058 | ? |
| ? | Windows | +4930274192092 | ? |
| ? | Gruppe (bisher DN 8) | +4930274192090 | – |

Die Apps vergleichen Nummern über die letzten 8 Ziffern (`praesenz.normal`). Kurze Durchwahlen sind dafür unkritisch.

### 3.3 Dienste

Ansagemenü (+…285), Konferenzraum (3333), Aufzeichnung je Leitung, Benutzer und Telefonbuch neu anlegen (kein Import aus der CME).

### 3.4 Zugang von außen und Push

- Für die Testphase einen **eigenen Namen** verwenden (nicht `sip.example.com`, das bleibt bei der CME): Zertifikat per DNS-Challenge (All-Inkl), SRV-Einträge erst in Phase 5 umstellen.
- Push: eigenen APNs-Schlüssel eintragen (wie im CME-Stack) oder den zentralen Push-Dienst nutzen (nicht ausgerollt, also eigener Schlüssel).

**Abnahme Phase 1:** Statusseite (Tab Einrichtung) ohne rote Zeilen, Testleitung „angemeldet“, `*43` mit einer App.

## 4. Phase 2 – Geräte gegen die Anlage testen

Testgeräte: ein zweites iPhone oder das iPad, der Mac mit eigenem Profil, ein **zusätzliches** Mobilteil am N610 (die übrigen bleiben an der CME).

- Apps: neues Konto auf den neuen Server (QR/Provisionierung von `/client/v1/`). Build-Nummer im Testprotokoll notieren.
- N610: zweites Konto im Webinterface der Basis auf den Kamailio der Anlage (Port 5062), dem Testmobilteil zuweisen.

Abläufe (je Gerät, Ergebnis hier abhaken):

- [ ] Eingehend über die Testleitung, Annehmen an App und N610, Abbruch-Push an die übrigen
- [ ] Ausgehend: Absendernummer beim Angerufenen richtig (sipgate: PAI)
- [ ] Halten, Übernehmen App ↔ App ↔ N610, Hinweis-Anruf am N610
- [ ] Voicemail: Aufsprechen, Abfragen `*98`, Nachrichtenanzeige am N610, Liste in den Apps
- [ ] DTMF über die echte Leitung ins Ansagemenü (offen seit 15.12.)
- [ ] Konferenzraum von draußen
- [ ] Aufzeichnung über die Testleitung, MP3 und Mail
- [ ] Kollegen-Liste und Chat zwischen zwei Apps
- [ ] iOS nach Ruhezustand und Push von unterwegs (Mobilnetz, TLS 5061, SRTP)
- [ ] Adressanruf (`name@domain`) hin und zurück
- [ ] Notruf nur nach Absprache mit dem Provider (Phase 0)

**Abnahme Phase 2:** alles grün oder bewusst akzeptiert und hier begründet.

## 5. Phase 3 – Lücken schließen (je nach Entscheidung in Abschnitt 6)

Jede Lücke ist ein eigener Entwurf mit Testablauf in `tests/anlage/` (wie bisher). Reihenfolge nach Bedarf: Webex, Fax, Warteschlange, Jitsi.

## 6. Offene Entscheidungen

1. **Webex Calling:** weglassen, nur über Adressen (`name@domain`, schon vorhanden), oder als Leitung der Anlage nachbauen (Local Gateway mit TLS, SRTP und Zertifikat; großer Umbau).
2. **Fax +…296:** weglassen, zum Provider (Fax-to-Mail) verlegen oder in Asterisk nachbauen (`res_fax`, T.38 nur über DGN).
3. **Warteschlange +…892821:** durch eine Klingelgruppe ersetzen oder `app_queue` einbauen.
4. **Jitsi 8888:** weglassen oder für die Anlage nachbauen (Weg über Kamailio 5068 gibt es, die Konfiguration hängt an Dial-Peers der CME).
5. **+…892820:** Zweck klären.
6. **Host:** eigene VM oder zweite IP auf cme-server.

## 7. Phase 4 – Umstieg (ruhige Zeit, nicht während eines Gesprächs)

1. Am Vortag: Durchwahlen, Postfächer, Menüs, Gruppen in der Anlage vollständig; alle Apps und Mobilteile vorbereitet (zweites Konto angelegt, aber aus).
2. Leitungen umziehen, eine nach der anderen:
   1. Auf der CME die Registrierung des Kontos abschalten (`sip-ua`/Tenant; nur nach Freigabe des Nutzers).
   2. In der Anlage die Leitung mit dem echten Konto anlegen, warten bis „angemeldet“.
   3. Anruf von draußen herein und hinaus, Absendernummer prüfen.
3. Geräte umstellen: Apps auf den neuen Server, N610-Mobilteile auf das Konto der Anlage.
4. Von außen: SRV `_sips._tcp` und `sip.example.com` auf den neuen Host, Portweiterleitungen (5061, 5060, UDP 5067→5060, 443) umstellen, Nginx-Proxy-Host `sip.example.com` auf den Traefik der Anlage.
5. Notruftest wie mit dem Provider vereinbart.

**Rückweg:** Leitung in der Anlage ausschalten, Registrierung auf der CME wieder einschalten, Geräte auf das alte Konto. Die CME bleibt dafür bis zum Ende von Phase 5 unverändert.

## 8. Phase 5 – Nachlauf und Abbau

- Eine Woche Betrieb beobachten (Statusseite, Mails der Wache, Minuten je Leitung).
- Danach: Stack `cmeconfig` anhalten (nicht löschen, Volumes sichern), CME abschalten, Cisco-Geräte abbauen.
- CLAUDE.md: Abschnitt „Netz und Geräte“ und „Eigenheiten der CME“ als historisch markieren.

## Bekannte Risiken

- sipgate und die Anlage sind nie zusammen gelaufen (PAI statt PPI, Format der Nummern).
- Notruf nie an einer echten Leitung geprüft.
- Mehrere Bausteine der Anlage sind noch nicht auf einem echten Server gelaufen (Installation, Traefik, Let's Encrypt, Agent-Updates).
- Mit Kamailio-Anmeldungen alle 20 s neu geladen: neues Gerät bis zu 20 s 401.
- Ein Update der Anlage über den Agent startet Dienste neu und bricht Gespräche ab.
