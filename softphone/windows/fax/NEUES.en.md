Pre-release of the fax printer “Telrise Fax” for Mac and Windows, build @BUILD@, commit @COMMIT@.

**What it does:** Print from any program and choose the printer **Telrise Fax**. Instead of paper, a window opens: enter the recipient's fax number, choose your own fax, send. The same window then shows whether the fax was delivered.

**Requirements:**
- Telrise without CME with the fax API and the Fax module switched on; a fax number or an extension with an outgoing number is assigned to the user
- Windows 10 or 11, or a Mac with Apple silicon and macOS 14 or later

**Windows:** Open `Telrise-Fax-Windows-@BUILD@.msi`. It needs administrator rights because it adds a printer. Removing it under Settings → Apps also removes the printer. The MSI is self-signed like the Windows app, so Windows shows a warning (“More info” → “Run anyway”).

**Mac:** Open `Telrise-Fax-Mac-@BUILD@.dmg`, drag “Telrise Fax” to Applications and start it, then click “Set up” next to the printer in the settings. Notarised by Apple. Click “Remove” there before deleting the app, otherwise the printer stays.

**Access:** In Telrise, create a key on the user page, card “Fax API”, and paste it into the settings of Telrise Fax.

**Good to know:** No special driver is needed, the print system simply hands a PDF to the program on the same computer. The program must be running for this; it starts at login.

**Not yet tested:** sending over a real fax line and, on the Mac, the “Set up” button and printing from a program. Tested on Windows is the whole way from printing to sending, on the Mac from handing over the PDF onwards, both against a simulated phone system.
