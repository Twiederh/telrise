[Deutsch](windows-anmeldung-gpedit.md) · **English**

# Windows sign-in: set up the browser with gpedit.msc

Edge, Chrome and Firefox only send the Windows sign-in to Telrise if the name of the web interface is allowed in the browser.
This guide sets that up on **one PC** with the Local Group Policy Editor (`gpedit.msc`).

For all PCs in the domain, and for the service account and keytab: [Set up Windows sign-in](windows-anmeldung.en.md).

Requirements:

- Windows Pro, Enterprise or Education. Windows Home does not include `gpedit.msc`.
- The PC is joined to the domain and you are signed in with a domain account.
- You have administrator rights on the PC.
- Windows sign-in is enabled in Telrise (tab “Sign-in”, card “Windows sign-in (Kerberos)”).

In the examples, the web interface is called `telrise.example.com`. Use your own name instead, or both names if you have two servers.

Option A applies to one particular browser and needs its templates. Option B needs no download and covers Edge and Chrome together.
**Either one is enough.** If option A is set, only the list there counts.

## Option A: Edge

### 1. Install the templates (once per PC)

1. Download the policy files for Edge from <https://aka.ms/EdgeEnterprise> (`MicrosoftEdgePolicyTemplates`) and extract them.
2. Copy from the folder `windows\admx`:

   | File | Destination |
   |---|---|
   | `msedge.admx` | `C:\Windows\PolicyDefinitions` |
   | `en-US\msedge.adml` | `C:\Windows\PolicyDefinitions\en-US` |

   For Windows in another language, use the folder of that language, for example `de-DE`.
3. If `gpedit.msc` was open, close it and open it again.

### 2. Set the policy

1. Press Windows key + R, enter `gpedit.msc`, press Enter.
2. Open **Computer Configuration → Administrative Templates → Microsoft Edge → HTTP authentication**.
3. Double-click **Configure list of allowed authentication servers**.
4. Select **Enabled** and enter the name in the field below, without `https://`; separate several names with a comma and no space:

   ```
   telrise.example.com,telrise2.example.com
   ```
5. Click **OK**.

## Option A: Chrome

As for Edge, using Google's templates (<https://chromeenterprise.google/download/>): copy `google.admx` and `chrome.admx` to
`C:\Windows\PolicyDefinitions` and the `.adml` files of the same name to the language folder. The policy is under
**Computer Configuration → Administrative Templates → Google → Google Chrome → HTTP authentication** and is called
**Authentication server allowlist**. The value is the same as for Edge.

## Option A: Firefox

With Mozilla's templates (<https://github.com/mozilla/policy-templates/releases>), open **Computer Configuration → Administrative
Templates → Mozilla → Firefox → Authentication**, enable the policy **SPNEGO** and enter the names, one per line.

## Option B: Edge and Chrome without templates

Without a list of their own, Edge and Chrome sign in to addresses that Windows counts as local intranet. The policy for this is already
part of Windows.

1. Press Windows key + R, enter `gpedit.msc`, press Enter.
2. Open **Computer Configuration → Administrative Templates → Windows Components → Internet Explorer → Internet Control Panel →
   Security Page**. Despite the name, it also applies without Internet Explorer.
3. Double-click **Site to Zone Assignment List**.
4. Select **Enabled**, click **Show…** and enter one line per server:

   | Value name | Value |
   |---|---|
   | `https://telrise.example.com` | `1` |
   | `https://telrise2.example.com` | `1` |

   `1` stands for the local intranet.
5. Click **OK** twice.

After this, users can no longer change the zones on this PC themselves. Add any addresses they had entered on their own to this list too.

## Apply and check

1. In a command prompt:

   ```bat
   gpupdate /force
   ```
2. Close the browser completely and open it again.
3. Option A only: open `edge://policy`, `chrome://policy` or `about:policies`. It lists `AuthServerAllowlist` or `Authentication` with
   your names.
4. Open `https://telrise.example.com` and click **Sign in with Windows account**. Next time it happens automatically.

## If it does not work

| What happens | Cause |
|---|---|
| The browser opens a window asking for user name and password | The name is missing from the list or spelled differently from the address bar. |
| The policy is missing in `gpedit.msc` | The `.admx` file is not in `PolicyDefinitions`, or the `.adml` file is not in the matching language folder. |
| The policy is set, but `edge://policy` shows other values | A group policy of the domain takes precedence. Change it there. |
| The button “Sign in with Windows account” is missing | Telrise was opened with the IP address or without HTTPS, or Windows sign-in is disabled. |
| Telrise reports that Windows sign-in did not work | The reason is shown in Telrise on the “Sign-in” tab under “Last failure”. |

## Undo

Set the same policy to **Not Configured** in `gpedit.msc`, then run `gpupdate /force` and restart the browser.
