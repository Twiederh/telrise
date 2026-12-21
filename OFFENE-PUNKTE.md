# Übergabe an einen neuen Chat – telrise / Telrise Softphone (Stand 02.12.)

Arbeitsverzeichnis: `~/Projekte/telrise`. Lies zuerst `CLAUDE.md` (Aufbau, CME-Eigenheiten, Kamailio, Bauen und Testen).
Letzter Commit: 412a54f. Server, Mac und iPhone laufen auf diesem Stand (Apps: Build 424).

## Arbeitsweise

- Selbst committen und pushen (deutsch, Trailer `Co-Authored-By`). `.github/workflows` nur nach Rückfrage ändern.
- Keine E-Mail-Adressen und Passwörter in Befehle, Code, Commits oder CLAUDE.md.
- Ein Push von Kamailio, telrise, Compose-Dateien oder CLAUDE.md startet den Stack neu und bricht Gespräche ab: nicht während eines Tests pushen. Reine App-Änderungen starten nichts neu.
- Bei Tests immer die Build-Nummer nennen und sagen, ob der Fix drin ist. Vor dem Bauen committen (sonst `+` am Hash).
- Bauen: `cd softphone; SIGN=1 zsh build.command` (Mac wird installiert und gestartet; danach prüfen, dass `/Applications/Telrise.app` läuft).
- iPhone (UDID <UDID>) installieren:
  `DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer xcrun devicectl device install app --device <UDID> softphone/build/DerivedData/Build/Products/Debug-iphoneos/Telrise.app`
  Protokoll live: `xcrun devicectl device process launch --device <UDID> --terminate-existing --console org.telrise.softphone` (im Hintergrund, iPhone muss entsperrt sein).
- Änderungen an der CME-Konfiguration nur nach Freigabe. Downloads vorher ansagen. Testcontainer nur als `telrise-kamailio-test`.

## Offene Punkte

1. **Video nach Übernehmen eines Webex-Gesprächs (Build 424, ungetestet).**
   Die CME beantwortet das INVITE mit Replaces sofort mit `m=video 0` aus dem gehaltenen Gespräch. `SIPManager.takeOver` merkt sich die Call-ID (`videoAfterTakeover`). Bei `TELRISESIP_CALL_ESTABLISHED` schickt die App nach 1,5 s ein re-INVITE mit Video, falls noch keins läuft. Im Protokoll steht dann „Übernommen ohne Video – Video nachfordern“.
   Test: Webex-Anruf auf dem Mac annehmen, halten, auf dem iPhone übernehmen. Das Bild sollte ohne Schalten kommen.
2. **iPad und Vision Pro auf Build 424 bringen.** Sie laufen noch mit Build 397, damit klappt das Übernehmen nicht zuverlässig.
3. **Webex:** Rückruf an die Adresse unter `SIP_GW_NAME` testen. Entscheiden, ob mit Namen (zwei Einträge in der Webex-Anrufliste) oder mit der weiteren Domain ohne Namen. Dass Webex in der Anrufliste die Adresse statt des Namens zeigt, liegt an Webex, nicht an Kamailio (Abhilfe: Kontakt in Webex anlegen).
4. **Anruf aus dem Internet** (nicht Webex, z. B. anderes SIP-Konto) ist noch nicht getestet. OPTIONS über TCP/TLS gibt 200.
5. **Video allgemein:** Test mit 8845/CME (Pools brauchen evtl. `video`). Video erst im Gespräch zuschalten geht nur, wenn beim Wählen Video an war.
6. **push-relay:** Nach Annahme am Mac darf das iPhone nicht weiterklingeln; Annehmen am iPhone prüfen.
7. **Veraltete Contacts in Kamailio** (alte `+sip.instance` nach Neuinstallation, tote TLS-Verbindungen). Harmlos, nur `tcp_send failed` im Protokoll. Evtl. aufräumen.
8. **Aufräumen:** Testkonfiguration auf der CME, veraltete Swift-APIs, Passwörter erneuern, die im Chat standen. In Python-Kommentaren von `sharedline.py`/`phoneapp.py` und in `push-relay/relay.py` steht noch Flexisip (die Weboberfläche ist seit 412a54f bereinigt; der Dateiname `flexisip-passwd` bleibt, Kamailio liest ihn).
9. **Entscheidung App Store / Android / Windows** (mit baresip/BSD entschärft).

## Dokumente

- Testliste aller Leistungsmerkmale zum Abhaken: https://claude.ai/artifact/KdEo1PoE2QB3GZryivv19Z
- Konzept Einrichtung automatisieren / Betrieb mit Fritzbox: https://claude.ai/artifact/BLD2xTPkwQhFo3P2spQDSY
