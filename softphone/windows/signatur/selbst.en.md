**Signature:** EXE and MSI are signed with a self-signed certificate ("Telrise Softphone (selbstsigniert)") and time-stamped. By default SmartScreen warns as it does for an unsigned app ("More info" → "Run anyway"). For Windows to accept the signature, import `Telrise-Softphone-Signatur.cer` from the ZIP once in a PowerShell run as administrator:

```powershell
Import-Certificate -FilePath .\Telrise-Softphone-Signatur.cer -CertStoreLocation Cert:\LocalMachine\Root
Import-Certificate -FilePath .\Telrise-Softphone-Signatur.cer -CertStoreLocation Cert:\LocalMachine\TrustedPublisher
```
