Vorabversion des Faxdruckers „Telrise Fax“ für Mac und Windows, Build @BUILD@, Commit @COMMIT@.

**Was er macht:** Im Programm auf Drucken gehen, den Drucker **Telrise Fax** wählen. Statt Papier öffnet sich ein Fenster: Faxnummer des Empfängers eingeben, das eigene Fax wählen, senden. Ob das Fax angekommen ist, steht danach im selben Fenster.

**Voraussetzungen:**
- Telrise ohne CME mit der Fax-API und eingeschaltetem Modul Fax; dem Benutzer ist eine Faxnummer oder ein Anschluss mit Rufnummer nach draußen zugeordnet
- Windows 10 oder 11, oder ein Mac mit Apple-Chip ab macOS 14

**Windows:** `Telrise-Fax-Windows-@BUILD@.msi` öffnen. Braucht Administratorrechte, weil es einen Drucker anlegt. Beim Entfernen über Einstellungen → Apps verschwindet auch der Drucker. Das MSI ist selbstsigniert wie die Windows-App, deshalb warnt Windows („Weitere Informationen“ → „Trotzdem ausführen“).

**Mac:** `Telrise-Fax-Mac-@BUILD@.dmg` öffnen, „Telrise Fax“ nach Programme ziehen und starten, in den Einstellungen beim Drucker auf „Einrichten“ klicken. Von Apple beglaubigt. Vor dem Löschen der App dort „Entfernen“ klicken, sonst bleibt der Drucker stehen.

**Zugang:** In Telrise auf der Benutzerseite, Karte „Fax-API“, einen Schlüssel erzeugen und in den Einstellungen von Telrise Fax einfügen.

**Gut zu wissen:** Es ist kein eigener Treiber nötig, das Drucksystem übergibt nur ein PDF an das Programm auf demselben Rechner. Das Programm muss dafür laufen, es startet bei der Anmeldung.

**Noch ungeprüft:** Versand über eine echte Faxleitung und auf dem Mac der Knopf „Einrichten“ samt Drucken aus einem Programm. Geprüft ist unter Windows der ganze Weg vom Drucken bis zum Senden, auf dem Mac ab der Übergabe des PDFs, beides gegen eine nachgestellte Anlage.
