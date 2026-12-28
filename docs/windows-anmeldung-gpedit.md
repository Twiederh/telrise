**Deutsch** · [English](windows-anmeldung-gpedit.en.md)

# Windows-Anmeldung: Browser mit gpedit.msc einstellen

Damit Edge, Chrome oder Firefox die Windows-Anmeldung an Telrise schickt, muss der Name der Weboberfläche im Browser erlaubt sein.
Diese Anleitung stellt das an **einem PC** mit dem Editor für lokale Gruppenrichtlinien (`gpedit.msc`) ein.

Für alle PCs der Domäne und für Dienstkonto und Keytab: [Windows-Anmeldung einrichten](windows-anmeldung.md).

Voraussetzungen:

- Windows Pro, Enterprise oder Education. In Windows Home gibt es `gpedit.msc` nicht.
- Der PC ist in der Domäne, und Sie sind mit einem Domänenkonto angemeldet.
- Sie haben Administratorrechte auf dem PC.
- In Telrise ist die Windows-Anmeldung eingeschaltet (Tab „Anmeldung“, Karte „Windows-Anmeldung (Kerberos)“).

In den Beispielen heißt die Weboberfläche `telrise.example.com`. Setzen Sie dort Ihren Namen ein, bei zwei Servern beide.

Weg A gilt für einen bestimmten Browser und braucht dessen Vorlagen. Weg B kommt ohne Download aus und gilt für Edge und Chrome
gemeinsam. **Einer von beiden genügt.** Ist Weg A eingestellt, zählt nur die Liste dort.

## Weg A: Edge

### 1. Vorlagen einspielen (einmal je PC)

1. Unter <https://aka.ms/EdgeEnterprise> die Richtliniendateien für Edge herunterladen (`MicrosoftEdgePolicyTemplates`) und entpacken.
2. Aus dem Ordner `windows\admx` kopieren:

   | Datei | Ziel |
   |---|---|
   | `msedge.admx` | `C:\Windows\PolicyDefinitions` |
   | `de-DE\msedge.adml` | `C:\Windows\PolicyDefinitions\de-DE` |

   Bei englischem Windows ist es der Ordner `en-US`.
3. War `gpedit.msc` offen, schließen und neu öffnen.

### 2. Richtlinie setzen

1. Windows-Taste + R, `gpedit.msc` eingeben, Enter.
2. Öffnen: **Computerkonfiguration → Administrative Vorlagen → Microsoft Edge → HTTP-Authentifizierung** (HTTP authentication).
3. Doppelklick auf **Konfigurieren der Liste der zulässigen Authentifizierungsserver** (Configure list of allowed authentication servers).
4. **Aktiviert** wählen und im Feld darunter den Namen eintragen, ohne `https://`, mehrere mit Komma und ohne Leerzeichen:

   ```
   telrise.example.com,telrise2.example.com
   ```
5. **OK**.

## Weg A: Chrome

Wie bei Edge, mit den Vorlagen von Google (<https://chromeenterprise.google/download/>): `google.admx` und `chrome.admx` nach
`C:\Windows\PolicyDefinitions`, die gleichnamigen `.adml` in den Sprachordner. Die Richtlinie steht unter
**Computerkonfiguration → Administrative Vorlagen → Google → Google Chrome → HTTP-Authentifizierung** (HTTP authentication) und heißt
**Zulassungsliste für Authentifizierungsserver** (Authentication server allowlist). Der Wert ist derselbe wie bei Edge.

## Weg A: Firefox

Mit den Vorlagen von Mozilla (<https://github.com/mozilla/policy-templates/releases>) unter **Computerkonfiguration → Administrative
Vorlagen → Mozilla → Firefox → Authentication** die Richtlinie **SPNEGO** aktivieren und den Namen eintragen, je Zeile einen.

## Weg B: Edge und Chrome ohne Vorlagen

Ohne eigene Liste melden sich Edge und Chrome an Adressen an, die Windows zum lokalen Intranet zählt. Die Richtlinie dafür ist in Windows
schon dabei.

1. Windows-Taste + R, `gpedit.msc` eingeben, Enter.
2. Öffnen: **Computerkonfiguration → Administrative Vorlagen → Windows-Komponenten → Internet Explorer → Internetsystemsteuerung →
   Sicherheitsseite** (Windows Components → Internet Explorer → Internet Control Panel → Security Page). Sie heißt so, gilt aber auch
   ohne Internet Explorer.
3. Doppelklick auf **Liste der Site zu Zonenzuweisungen** (Site to Zone Assignment List).
4. **Aktiviert** wählen, auf **Anzeigen…** klicken und je Server eine Zeile eintragen:

   | Wertname | Wert |
   |---|---|
   | `https://telrise.example.com` | `1` |
   | `https://telrise2.example.com` | `1` |

   `1` steht für das lokale Intranet.
5. Zweimal **OK**.

Danach können Benutzer die Zonen an diesem PC nicht mehr selbst ändern. Adressen, die sie bisher selbst eingetragen hatten, gehören
ebenfalls in diese Liste.

## Übernehmen und prüfen

1. In einer Eingabeaufforderung:

   ```bat
   gpupdate /force
   ```
2. Den Browser ganz schließen und neu öffnen.
3. Nur Weg A: `edge://policy`, `chrome://policy` oder `about:policies` aufrufen. Dort steht `AuthServerAllowlist` bzw. `Authentication`
   mit Ihren Namen.
4. `https://telrise.example.com` öffnen und auf **Mit Windows-Konto anmelden** klicken. Beim nächsten Mal geht es von selbst.

## Wenn es nicht klappt

| Was passiert | Ursache |
|---|---|
| Der Browser fragt in einem Fenster nach Benutzername und Kennwort | Der Name fehlt in der Liste oder ist anders geschrieben als in der Adresszeile. |
| Die Richtlinie fehlt in `gpedit.msc` | Die `.admx` liegt nicht in `PolicyDefinitions` oder die `.adml` nicht im passenden Sprachordner. |
| Die Richtlinie ist gesetzt, `edge://policy` zeigt andere Werte | Eine Gruppenrichtlinie der Domäne geht vor. Dann dort ändern. |
| Der Knopf „Mit Windows-Konto anmelden“ fehlt | Telrise ist mit der IP-Adresse oder ohne HTTPS geöffnet, oder die Windows-Anmeldung ist ausgeschaltet. |
| Telrise meldet, die Windows-Anmeldung habe nicht geklappt | Der Grund steht in Telrise im Tab „Anmeldung“ unter „Zuletzt gescheitert“. |

## Rückgängig machen

In `gpedit.msc` dieselbe Richtlinie auf **Nicht konfiguriert** stellen, danach `gpupdate /force` und den Browser neu starten.
