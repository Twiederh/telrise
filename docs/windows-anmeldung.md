**Deutsch** · [English](windows-anmeldung.en.md)

# Windows-Anmeldung (Kerberos) einrichten

Wer an einem PC der Domäne angemeldet ist, kommt ohne Kennwort in die Weboberfläche von Telrise. Nur Anlage ohne CME, nur aus dem
eigenen Netz.

| Ihre Domäne | Dienstkonto und Keytab | Browser einstellen |
|---|---|---|
| **Windows Server** (Active Directory) | [Schritt 2A](#2a-dienstkonto-und-keytab-mit-windows-server) | [Schritt 4A](#4a-gruppenrichtlinie-mit-windows-server) |
| **Samba-AD** (Linux) | [Schritt 2B](#2b-dienstkonto-und-keytab-mit-samba) | [Schritt 4B](#4b-gruppenrichtlinie-mit-samba) |

Es gilt immer nur eine Zeile: `ktpass`, `setspn` und PowerShell laufen auf dem Windows-Domänencontroller, `samba-tool` und `net ads`
auf dem Samba-Domänencontroller.

In den Beispielen heißt die Weboberfläche `telrise.example.com`, die Domäne `example.com`. Setzen Sie überall Ihre Namen ein.

## 1. Voraussetzungen

- Telrise ist über HTTPS mit einem Namen erreichbar, nicht nur mit der IP-Adresse. Der Name ist im DNS ein A-Eintrag, kein CNAME.
- Im Tab „Anmeldung“ ist das Active Directory eingetragen und **Anmeldung mit dem AD-Kennwort** eingeschaltet. Wer sich damit anmelden
  kann, kann es auch mit der Windows-Anmeldung.
- Die Uhren von Domänencontroller, PCs und Telrise-Server weichen höchstens 5 Minuten voneinander ab.

## 2A. Dienstkonto und Keytab mit Windows Server

Auf einem Domänencontroller, in einer PowerShell als Administrator. Die Keytab ist eine kleine Datei mit dem Schlüssel des
Dienstkontos; `ktpass` erzeugt sie in dem Ordner, in dem Sie gerade sind.

1. Dienstkonto anlegen. Das Kennwort ist nur vorläufig, `ktpass` ersetzt es durch ein zufälliges:

   ```powershell
   New-ADUser -Name svc-telrise -SamAccountName svc-telrise -AccountPassword (Read-Host -AsSecureString "Vorläufiges Kennwort") -PasswordNeverExpires $true -KerberosEncryptionType AES256 -Enabled $true
   ```

   Ohne PowerShell: in „Active Directory-Benutzer und -Computer“ einen Benutzer `svc-telrise` anlegen, „Kennwort läuft nie ab“ ankreuzen,
   „Benutzer muss Kennwort bei der nächsten Anmeldung ändern“ abwählen und in den Eigenschaften unter Konto → Kontooptionen „Dieses Konto
   unterstützt Kerberos-AES-256-Bit-Verschlüsselung“ ankreuzen.

2. Prüfen, dass kein anderes Konto den Namen schon hat:

   ```powershell
   setspn -Q HTTP/telrise.example.com
   ```

3. Keytab erzeugen. Hinter dem `@` steht die Domäne in Großbuchstaben:

   ```powershell
   ktpass -out telrise.keytab -princ HTTP/telrise.example.com@EXAMPLE.COM -mapuser svc-telrise -crypto AES256-SHA1 -ptype KRB5_NT_PRINCIPAL +rndPass
   ```

   `ktpass` trägt dabei den Namen am Konto ein und setzt ein neues Kennwort. Jeder weitere Aufruf für dasselbe Konto macht die vorige
   Keytab ungültig.

### Zwei Telrise-Server

`ktpass` kann einem Konto nur einen Namen geben. Legen Sie deshalb für den zweiten Server ein eigenes Konto an, zum Beispiel
`svc-telrise2`, und nehmen Sie die erste Datei mit `-in` dazu:

```powershell
ktpass -in telrise.keytab -out telrise-beide.keytab -princ HTTP/telrise2.example.com@EXAMPLE.COM -mapuser svc-telrise2 -crypto AES256-SHA1 -ptype KRB5_NT_PRINCIPAL +rndPass
```

`telrise-beide.keytab` enthält danach beide Namen. Nur diese Datei laden Sie hoch.

Weiter mit [Schritt 3](#3-keytab-in-telrise-hochladen).

## 2B. Dienstkonto und Keytab mit Samba

Auf einem Samba-Domänencontroller als root:

```bash
samba-tool user create svc-telrise --random-password
samba-tool user setexpiry svc-telrise --noexpiry
samba-tool spn add HTTP/telrise.example.com svc-telrise
net ads enctypes set svc-telrise 24 -U administrator
samba-tool domain exportkeytab telrise.keytab --principal=HTTP/telrise.example.com
```

- Die Datei `telrise.keytab` liegt danach in dem Ordner, in dem Sie gerade sind.
- `net ads enctypes` schaltet AES ein. Ohne diese Zeile exportiert Samba nur RC4, das nimmt Telrise nicht an.
- Vor einem neuen Export die alte Datei löschen, Samba hängt sonst an sie an.
- `--principal` nie weglassen, sonst stehen die Schlüssel der ganzen Domäne in der Datei.

### Zwei Telrise-Server

Bei Samba genügt ein Konto. Den zweiten Namen eintragen und in dieselbe Datei exportieren:

```bash
samba-tool spn add HTTP/telrise2.example.com svc-telrise
samba-tool domain exportkeytab telrise.keytab --principal=HTTP/telrise2.example.com
```

## 3. Keytab in Telrise hochladen

1. Die Datei auf den PC kopieren, an dem Sie Telrise im Browser öffnen.
2. Tab „Anmeldung“, Karte „Windows-Anmeldung (Kerberos)“: **Datei auswählen**, **Windows-Anmeldung einschalten** ankreuzen, **Speichern**.
3. Unter „Gespeichert“ stehen jetzt die Namen aus der Keytab.
4. Die Datei überall sonst löschen, auch auf dem Domänencontroller und im Papierkorb. Sie gilt wie ein Kennwort.

Sind zwei Telrise-Server gekoppelt, genügt das Hochladen am aktiven.

## 4. Browser einstellen

Der Browser schickt die Windows-Anmeldung nur an Namen, die ihm erlaubt sind. Für einen einzelnen PC oder zum Ausprobieren geht das auch
[mit gpedit.msc](windows-anmeldung-gpedit.md).

### 4A. Gruppenrichtlinie mit Windows Server

In der **Gruppenrichtlinienverwaltung** (`gpmc.msc`):

1. Rechtsklick auf die Domäne oder die OU mit den PCs → **Gruppenrichtlinienobjekt hier erstellen und verknüpfen**, Name „Telrise SSO“.
2. Rechtsklick darauf → **Bearbeiten**.
3. **Computerkonfiguration → Einstellungen → Windows-Einstellungen → Registrierung** öffnen, Rechtsklick → **Neu → Registrierungselement**.
4. Je Browser ein Element anlegen: Aktion „Aktualisieren“, Struktur `HKEY_LOCAL_MACHINE`, Werttyp `REG_SZ`.

   | Browser | Schlüsselpfad | Name | Wertdaten |
   |---|---|---|---|
   | Edge | `SOFTWARE\Policies\Microsoft\Edge` | `AuthServerAllowlist` | `telrise.example.com` |
   | Chrome | `SOFTWARE\Policies\Google\Chrome` | `AuthServerAllowlist` | `telrise.example.com` |
   | Firefox | `SOFTWARE\Policies\Mozilla\Firefox\Authentication\SPNEGO` | `1` | `telrise.example.com` |

   Zwei Server: bei Edge und Chrome mit Komma und ohne Leerzeichen (`telrise.example.com,telrise2.example.com`), bei Firefox ein weiteres
   Element mit dem Namen `2`.

Vorlagen (ADMX) braucht es dafür nicht. Nutzen Sie die Vorlagen der Browser schon, setzen Sie stattdessen dort die Richtlinie; wo sie steht,
beschreibt die [Anleitung für gpedit.msc](windows-anmeldung-gpedit.md). Die Vorlagen gehören in der Domäne nach
`\\example.com\SYSVOL\example.com\Policies\PolicyDefinitions`. Gibt es dort schon eine Liste erlaubter Server, ergänzen Sie diese, statt
eine zweite Richtlinie anzulegen: Es gilt nur eine.

Weiter mit [Schritt 5](#5-prüfen).

### 4B. Gruppenrichtlinie mit Samba

Am einfachsten geht es wie in 4A von einem Windows-PC der Domäne mit den Remoteserver-Verwaltungstools (RSAT, „Tools für die
Gruppenrichtlinienverwaltung“). Ohne Windows-PC auf dem Domänencontroller:

1. `telrise-sso.json` anlegen, bei zwei Servern beide Namen mit Komma:

   ```json
   [
     {"keyname": "Software\\Policies\\Microsoft\\Edge", "valuename": "AuthServerAllowlist", "class": "MACHINE", "type": "REG_SZ", "data": "telrise.example.com"},
     {"keyname": "Software\\Policies\\Google\\Chrome", "valuename": "AuthServerAllowlist", "class": "MACHINE", "type": "REG_SZ", "data": "telrise.example.com"}
   ]
   ```

2. Richtlinie anlegen, füllen und mit der Domäne verknüpfen. Die Kennung in geschweiften Klammern gibt der erste Befehl aus:

   ```bash
   samba-tool gpo create "Telrise SSO" -U administrator
   samba-tool gpo load "{KENNUNG}" --content=telrise-sso.json -U administrator
   samba-tool gpo setlink "DC=example,DC=com" "{KENNUNG}" -U administrator
   ```

Samba gleicht den Ordner `sysvol` nicht zwischen mehreren Domänencontrollern ab. Fehlen die Dateien auf einem davon, meldet `gpupdate`
am PC, dass `gpt.ini` nicht gelesen werden kann. Dann den Ordner vom Server mit der PDC-Rolle auf die übrigen kopieren und dort
`samba-tool ntacl sysvolreset` ausführen.

## 5. Prüfen

1. An einem PC der Domäne, angemeldet mit einem Domänenkonto:

   ```bat
   gpupdate /force
   ```
2. Den Browser ganz schließen und neu öffnen. `edge://policy` bzw. `chrome://policy` zeigt `AuthServerAllowlist` mit Ihrem Namen.
3. Kommt der PC an ein Ticket?

   ```bat
   klist get HTTP/telrise.example.com
   ```
4. `https://telrise.example.com` öffnen und auf **Mit Windows-Konto anmelden** klicken. Beim nächsten Mal geht es an diesem PC von selbst.

Haben alle PCs die Richtlinie, können Sie in der Karte „An Windows-PCs auch beim ersten Mal ohne Klick anmelden“ einschalten.

## Wenn es nicht klappt

Der Grund steht in Telrise im Tab „Anmeldung“ unter „Zuletzt gescheitert“.

| Was passiert | Ursache |
|---|---|
| `ktpass: command not found` | Das ist ein Linux-Server. Für Samba gilt [Schritt 2B](#2b-dienstkonto-und-keytab-mit-samba). |
| „Zum Einschalten braucht es eine Keytab.“ | Im Feld „Keytab des Dienstkontos“ ist noch keine Datei ausgewählt. |
| „Es fehlt ein AES-Schlüssel“ | AES war am Dienstkonto beim Erzeugen nicht eingeschaltet. Einschalten (Samba: `net ads enctypes set …`), die alte Datei löschen und die Keytab neu erzeugen. |
| „In der Keytab fehlt der Name dieser Weboberfläche“ | Die Keytab wurde für einen anderen Namen erzeugt. |
| Der Browser fragt nach Benutzername und Kennwort | Die Richtlinie ist am PC nicht angekommen, oder der Name darin ist ein anderer als in der Adresszeile. |
| „NTLM statt Kerberos“ | Der PC bekommt kein Ticket: `klist get` wie oben prüfen. Oft fehlt der Name am Dienstkonto oder steht an zwei Konten (Windows Server: `setspn -X`). |
| „Ticket nicht angenommen“ | Meist passt die Keytab nicht mehr zum Kennwort des Dienstkontos. Neu erzeugen, hochladen und am PC ab- und wieder anmelden. |

## Kennwort des Dienstkontos geändert

Danach gilt die alte Keytab nicht mehr. Schritt 2 und 3 ohne das Anlegen des Kontos wiederholen, bei Windows Server mit zwei Servern
für beide Namen. PCs mit einem alten Ticket kommen erst nach dem Ab- und Anmelden wieder hinein.
