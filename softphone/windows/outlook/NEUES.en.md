Pre-release of the Outlook add-in "Telrise-Konferenz", build @BUILD@, commit @COMMIT@. The counterpart to the Apple Calendar plug-in of the Mac app. Its interface is in German.

**New:** the add-in identifies itself to the phone system with the secret of the Windows app. Telrise 1.4.0 requires this; it needs Telrise Softphone for Windows build 1586 or later, started once.

**What it does:** the ribbon of an appointment gets the button **Konferenz** with the released rooms of the audio and video bridge and **Jitsi-Meeting**. One click puts dial-in details and links into the description and location of the appointment, invitees receive them with the invitation. A new choice replaces the old one, "Konferenz entfernen" takes it out.

**Webinar:** rooms marked "(Webinar)" make you the moderator, all invitees are attendees. Under "Moderatoren des Webinars" you choose which invitees moderate with you. The invitation only contains the link for attendees; each moderator receives their own link from Telrise by email. The phone system needs the version of 27 December.

**Requirements:**
- classic Outlook for Windows. The new Outlook, Outlook on the web and Outlook for Mac do not load add-ins of this kind; for those, use the card "Conferences in the calendar" on the user page in Telrise
- Telrise Softphone for Windows set up on the same PC: address and key come from there
- Telrise without CME, with reservations

**Installation:** quit Outlook, open `Telrise-Outlook-@BUILD@.msi`, start Outlook. No administrator rights needed. Remove it under Settings → Apps → "Telrise-Konferenz für Outlook".

**Automatic dial-in:** the phone system calls you at the start if your Outlook calendar is connected in Telrise (card "Besetztanzeige") and "Automatisch einwählen" is on. The time comes from the calendar, so moving the appointment moves the call.

**Signature:** self-signed like the Windows app, so SmartScreen warns ("More info" → "Run anyway"). `Telrise-Softphone-Signatur.cer` is the same certificate as for the app.

**Not verified yet:** button, menu and inserting were tested in Word as a stand-in, not in Outlook itself, nor in 32-bit Office.
