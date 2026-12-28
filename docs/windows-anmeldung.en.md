[Deutsch](windows-anmeldung.md) · **English**

# Set up Windows sign-in (Kerberos)

Anyone signed in on a domain PC gets into the Telrise web interface without a password. Only for systems without CME, only from your
own network.

| Your domain | Service account and keytab | Browser setup |
|---|---|---|
| **Windows Server** (Active Directory) | [Step 2A](#2a-service-account-and-keytab-with-windows-server) | [Step 4A](#4a-group-policy-with-windows-server) |
| **Samba AD** (Linux) | [Step 2B](#2b-service-account-and-keytab-with-samba) | [Step 4B](#4b-group-policy-with-samba) |

Only one row applies to you: `ktpass`, `setspn` and PowerShell run on the Windows domain controller, `samba-tool` and `net ads` on the
Samba domain controller.

In the examples, the web interface is called `telrise.example.com` and the domain `example.com`. Use your own names throughout.

## 1. Requirements

- Telrise can be reached over HTTPS by name, not only by IP address. In DNS, the name is an A record, not a CNAME.
- Active Directory is set up on the “Sign-in” tab and **sign-in with the AD password** is enabled. Anyone who can sign in that way can
  also use Windows sign-in.
- The clocks of the domain controller, the PCs and the Telrise server differ by no more than 5 minutes.

## 2A. Service account and keytab with Windows Server

On a domain controller, in PowerShell as administrator. The keytab is a small file holding the key of the service account; `ktpass`
creates it in the folder you are currently in.

1. Create the service account. The password is only temporary, `ktpass` replaces it with a random one:

   ```powershell
   New-ADUser -Name svc-telrise -SamAccountName svc-telrise -AccountPassword (Read-Host -AsSecureString "Temporary password") -PasswordNeverExpires $true -KerberosEncryptionType AES256 -Enabled $true
   ```

   Without PowerShell: in “Active Directory Users and Computers”, create a user `svc-telrise`, select “Password never expires”, clear
   “User must change password at next logon”, and in the properties under Account → Account options select “This account supports
   Kerberos AES 256 bit encryption”.

2. Check that no other account already has the name:

   ```powershell
   setspn -Q HTTP/telrise.example.com
   ```

3. Create the keytab. The domain after the `@` is in capital letters:

   ```powershell
   ktpass -out telrise.keytab -princ HTTP/telrise.example.com@EXAMPLE.COM -mapuser svc-telrise -crypto AES256-SHA1 -ptype KRB5_NT_PRINCIPAL +rndPass
   ```

   `ktpass` also registers the name on the account and sets a new password. Running it again for the same account makes the previous
   keytab invalid.

### Two Telrise servers

`ktpass` can give an account only one name. Create a separate account for the second server, for example `svc-telrise2`, and include the
first file with `-in`:

```powershell
ktpass -in telrise.keytab -out telrise-both.keytab -princ HTTP/telrise2.example.com@EXAMPLE.COM -mapuser svc-telrise2 -crypto AES256-SHA1 -ptype KRB5_NT_PRINCIPAL +rndPass
```

`telrise-both.keytab` then contains both names. Upload only this file.

Continue with [step 3](#3-upload-the-keytab-to-telrise).

## 2B. Service account and keytab with Samba

On a Samba domain controller as root:

```bash
samba-tool user create svc-telrise --random-password
samba-tool user setexpiry svc-telrise --noexpiry
samba-tool spn add HTTP/telrise.example.com svc-telrise
net ads enctypes set svc-telrise 24 -U administrator
samba-tool domain exportkeytab telrise.keytab --principal=HTTP/telrise.example.com
```

- The file `telrise.keytab` is then in the folder you are currently in.
- `net ads enctypes` enables AES. Without this line Samba exports only RC4, which Telrise does not accept.
- Delete the old file before exporting again, otherwise Samba appends to it.
- Never leave out `--principal`, otherwise the file contains the keys of the whole domain.

### Two Telrise servers

With Samba, one account is enough. Add the second name and export it into the same file:

```bash
samba-tool spn add HTTP/telrise2.example.com svc-telrise
samba-tool domain exportkeytab telrise.keytab --principal=HTTP/telrise2.example.com
```

## 3. Upload the keytab to Telrise

1. Copy the file to the PC on which you open Telrise in the browser.
2. “Sign-in” tab, card “Windows sign-in (Kerberos)”: choose the file, select **Enable Windows sign-in**, save.
3. The names from the keytab are now listed on the card.
4. Delete the file everywhere else, including the domain controller and the recycle bin. Treat it like a password.

If two Telrise servers are paired, uploading it to the active one is enough.

## 4. Set up the browsers

The browser sends the Windows sign-in only to names it is allowed to. For a single PC, or to try it out, you can also use
[gpedit.msc](windows-anmeldung-gpedit.en.md).

### 4A. Group policy with Windows Server

In **Group Policy Management** (`gpmc.msc`):

1. Right-click the domain or the OU containing the PCs → **Create a GPO in this domain, and Link it here**, name “Telrise SSO”.
2. Right-click it → **Edit**.
3. Open **Computer Configuration → Preferences → Windows Settings → Registry**, right-click → **New → Registry Item**.
4. Create one item per browser: action “Update”, hive `HKEY_LOCAL_MACHINE`, value type `REG_SZ`.

   | Browser | Key path | Value name | Value data |
   |---|---|---|---|
   | Edge | `SOFTWARE\Policies\Microsoft\Edge` | `AuthServerAllowlist` | `telrise.example.com` |
   | Chrome | `SOFTWARE\Policies\Google\Chrome` | `AuthServerAllowlist` | `telrise.example.com` |
   | Firefox | `SOFTWARE\Policies\Mozilla\Firefox\Authentication\SPNEGO` | `1` | `telrise.example.com` |

   Two servers: for Edge and Chrome, separate them with a comma and no space (`telrise.example.com,telrise2.example.com`); for Firefox, add
   another item with the value name `2`.

This needs no templates (ADMX). If you already use the browsers' templates, set the policy there instead; the
[guide for gpedit.msc](windows-anmeldung-gpedit.en.md) describes where to find it. In a domain, the templates belong in
`\\example.com\SYSVOL\example.com\Policies\PolicyDefinitions`. If a list of allowed servers already exists there, extend it rather than
creating a second policy: only one applies.

Continue with [step 5](#5-check).

### 4B. Group policy with Samba

The easiest way is step 4A from a Windows PC in the domain with the Remote Server Administration Tools (RSAT, “Group Policy Management
Tools”). Without a Windows PC, on the domain controller:

1. Create `telrise-sso.json`; for two servers, enter both names separated by a comma:

   ```json
   [
     {"keyname": "Software\\Policies\\Microsoft\\Edge", "valuename": "AuthServerAllowlist", "class": "MACHINE", "type": "REG_SZ", "data": "telrise.example.com"},
     {"keyname": "Software\\Policies\\Google\\Chrome", "valuename": "AuthServerAllowlist", "class": "MACHINE", "type": "REG_SZ", "data": "telrise.example.com"}
   ]
   ```

2. Create the policy, fill it and link it to the domain. The first command prints the ID in curly brackets:

   ```bash
   samba-tool gpo create "Telrise SSO" -U administrator
   samba-tool gpo load "{ID}" --content=telrise-sso.json -U administrator
   samba-tool gpo setlink "DC=example,DC=com" "{ID}" -U administrator
   ```

Samba does not replicate the `sysvol` folder between domain controllers. If the files are missing on one of them, `gpupdate` on the PC
reports that `gpt.ini` cannot be read. In that case, copy the folder from the server holding the PDC role to the others and run
`samba-tool ntacl sysvolreset` there.

## 5. Check

1. On a PC in the domain, signed in with a domain account:

   ```bat
   gpupdate /force
   ```
2. Close the browser completely and open it again. `edge://policy` or `chrome://policy` shows `AuthServerAllowlist` with your name.
3. Does the PC get a ticket?

   ```bat
   klist get HTTP/telrise.example.com
   ```
4. Open `https://telrise.example.com` and click **Sign in with Windows account**. Next time it happens automatically on this PC.

Once all PCs have the policy, you can enable signing in without a click even the first time on the card.

## If it does not work

The reason is shown in Telrise on the “Sign-in” tab under “Last failure”.

| What happens | Cause |
|---|---|
| `ktpass: command not found` | This is a Linux server. For Samba, use [step 2B](#2b-service-account-and-keytab-with-samba). |
| Telrise asks for a keytab when you enable it | No file has been chosen in the keytab field yet. |
| An AES key is missing | AES was not enabled on the service account when the keytab was created. Enable it (Samba: `net ads enctypes set …`), delete the old file and create the keytab again. |
| The keytab lacks the name of this web interface | The keytab was created for another name. |
| The browser asks for user name and password | The policy has not reached the PC, or the name in it differs from the address bar. |
| NTLM instead of Kerberos | The PC gets no ticket: check with `klist get` as above. Often the name is missing on the service account or registered on two accounts (Windows Server: `setspn -X`). |
| Ticket not accepted | Usually the keytab no longer matches the password of the service account. Create it again, upload it, then sign out and back in on the PC. |

## Password of the service account changed

The old keytab is then no longer valid. Repeat steps 2 and 3 without creating the account; on Windows Server with two Telrise servers, do
so for both names. PCs holding an old ticket get in again only after signing out and back in.
