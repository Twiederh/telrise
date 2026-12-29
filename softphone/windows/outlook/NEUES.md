Vorabversion des Outlook-Add-ins „Telrise-Konferenz“, Build @BUILD@, Commit @COMMIT@. Das Gegenstück zum Plugin im Apple-Kalender der Mac-App.

**Neu:** Das Add-in weist sich an der Anlage mit dem Geheimnis der Windows-App aus. Telrise 1.4.0 verlangt das; dafür braucht es Telrise Softphone für Windows ab Build 1586, einmal gestartet.

**Was es macht:** Im Termin steht im Menüband der Knopf **Konferenz** mit den freigegebenen Räumen der Audio- und Videobrücke und **Jitsi-Meeting**. Ein Klick setzt Einwahl und Links in die Beschreibung und den Ort des Termins, Eingeladene bekommen sie mit der Einladung. Eine neue Wahl ersetzt die alte, „Konferenz entfernen“ nimmt sie heraus.

**Webinar:** Räume mit dem Zusatz „(Webinar)“ machen dich zum Moderator, alle Eingeladenen sind Teilnehmer. Unter „Moderatoren des Webinars“ wählst du aus den Eingeladenen, wer mitmoderiert. In der Einladung steht nur der Link für Teilnehmer; jeder Moderator bekommt seinen eigenen Link per E-Mail von Telrise. Die Anlage braucht den Stand vom 27. Dezember.

**Voraussetzungen:**
- klassisches Outlook für Windows. Das neue Outlook, Outlook im Web und Outlook für Mac laden solche Add-ins nicht; dafür gibt es in Telrise (Benutzerseite) die Karte „Konferenzen im Kalender“
- Telrise Softphone für Windows auf demselben PC eingerichtet: Von dort kommen Adresse und Schlüssel
- Telrise ohne CME mit den Reservierungen

**Installation:** Outlook beenden, `Telrise-Outlook-@BUILD@.msi` öffnen, Outlook starten. Administratorrechte braucht es nicht. Entfernen über Einstellungen → Apps → „Telrise-Konferenz für Outlook“.

**Automatisch einwählen:** Zum Beginn ruft die Anlage an, wenn der Outlook-Kalender in Telrise verbunden ist (Karte Besetztanzeige) und „Automatisch einwählen“ eingeschaltet ist. Die Zeit kommt aus dem Kalender, ein verschobener Termin zieht die Einwahl mit.

**Signatur:** selbstsigniert wie die Windows-App, deshalb warnt SmartScreen („Weitere Informationen“ → „Trotzdem ausführen“). `Telrise-Softphone-Signatur.cer` ist dasselbe Zertifikat wie bei der App.

**Noch ungeprüft:** das Webinar samt Auswahl der Moderatoren; Knopf, Menü und Einsetzen sind in Word als Ersatz geprüft, in Outlook selbst noch nicht, ebenso wenig in 32-Bit-Office.
