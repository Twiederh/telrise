Pre-release of the Windows app Telrise Softphone, build @BUILD@, commit @COMMIT@. The app's interface is in German.

**Installation with the MSI:** open `Telrise-Windows-@BUILD@.msi`. It installs without administrator rights to `%LOCALAPPDATA%\Programs\Telrise Softphone`, creates a Start menu entry and starts the app. An older version in this folder is replaced, the settings are kept.

**Or with the ZIP:** unpack the ZIP, keep `Telrise.exe` and `cacert.pem` in the same folder (e.g. `%LOCALAPPDATA%\Programs\Telrise Softphone`) and start `Telrise.exe`. The app needs no other DLLs.

**Signature:** EXE and MSI are signed with a self-signed certificate ("Telrise Softphone (selbstsigniert)") and time-stamped. By default SmartScreen warns as it does for an unsigned app ("More info" → "Run anyway"). For Windows to accept the signature, import `Telrise-Softphone-Signatur.cer` from the ZIP once in a PowerShell run as administrator:

```powershell
Import-Certificate -FilePath .\Telrise-Softphone-Signatur.cer -CertStoreLocation Cert:\LocalMachine\Root
Import-Certificate -FilePath .\Telrise-Softphone-Signatur.cer -CertStoreLocation Cert:\LocalMachine\TrustedPublisher
```
