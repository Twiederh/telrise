Vorabversion der Windows-App Telrise Softphone, Build @BUILD@, Commit @COMMIT@.

**Installation:** ZIP entpacken, `Telrise.exe` und `cacert.pem` im selben Ordner lassen (z. B. `%LOCALAPPDATA%\Programs\Telrise Softphone`), `Telrise.exe` starten. Weitere DLLs braucht die App nicht.

**Signatur:** Die Exe ist mit einem selbstsignierten Zertifikat („Telrise Softphone (selbstsigniert)“) signiert und hat einen Zeitstempel. Ohne weiteres warnt SmartScreen wie bei einer unsignierten App („Weitere Informationen“ → „Trotzdem ausführen“). Damit Windows die Signatur anerkennt, einmal `Telrise-Softphone-Signatur.cer` aus dem ZIP in einer PowerShell als Administrator importieren:

```powershell
Import-Certificate -FilePath .\Telrise-Softphone-Signatur.cer -CertStoreLocation Cert:\LocalMachine\Root
Import-Certificate -FilePath .\Telrise-Softphone-Signatur.cer -CertStoreLocation Cert:\LocalMachine\TrustedPublisher
```
