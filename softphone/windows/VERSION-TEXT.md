Vorabversion der Windows-App Telrise Softphone, Build @BUILD@, Commit @COMMIT@.

**Installation mit dem MSI:** `Telrise-Windows-@BUILD@.msi` öffnen. Es installiert ohne Administratorrechte nach `%LOCALAPPDATA%\Programs\Telrise Softphone`, legt einen Eintrag im Startmenü an und startet die App. Eine ältere Fassung in diesem Ordner wird ersetzt, die Einstellungen bleiben.

**Oder mit dem ZIP:** ZIP entpacken, `Telrise.exe` und `cacert.pem` im selben Ordner lassen (z. B. `%LOCALAPPDATA%\Programs\Telrise Softphone`), `Telrise.exe` starten. Weitere DLLs braucht die App nicht.

**Signatur:** Exe und MSI sind mit einem selbstsignierten Zertifikat („Telrise Softphone (selbstsigniert)“) signiert und haben einen Zeitstempel. Ohne weiteres warnt SmartScreen wie bei einer unsignierten App („Weitere Informationen“ → „Trotzdem ausführen“). Damit Windows die Signatur anerkennt, einmal `Telrise-Softphone-Signatur.cer` aus dem ZIP in einer PowerShell als Administrator importieren:

```powershell
Import-Certificate -FilePath .\Telrise-Softphone-Signatur.cer -CertStoreLocation Cert:\LocalMachine\Root
Import-Certificate -FilePath .\Telrise-Softphone-Signatur.cer -CertStoreLocation Cert:\LocalMachine\TrustedPublisher
```
