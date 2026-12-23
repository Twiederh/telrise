---
name: telrise-phone
description: Arbeitsablauf für telrise und das Softphone Telrise Softphone (Cisco CME, Kamailio, rtpengine, baresip-Apps iOS/Mac). Verwenden beim Bauen, Installieren und Testen der Apps, bei Änderungen an Kamailio oder telrise, bei Fehlersuche in SIP-Abläufen (Übernehmen, Halten, Video, Webex/URIs, Rückruf) und bei Änderungen an der CME-Konfiguration.
---

# Telrise Softphone – Arbeitsablauf und Fehlersuche

Ergänzt `CLAUDE.md` (dort: Aufbau, Eigenheiten der CME, Kamailio, offene Punkte). Hier steht, **wie** gearbeitet wird.
Arbeitsverzeichnis immer `~/Projekte/telrise`. Sprache: Deutsch (UI, Logs, Commits).

## Regeln

- Selbst committen und pushen; Commit-Text deutsch, Trailer `Co-Authored-By` wie vom System vorgegeben.
- **Keine E-Mail-Adressen und Passwörter** in Befehle, Code, Commits oder CLAUDE.md. Der Auto-Modus lehnt Commits ab, deren Text Adressen enthält. Statt einer Adresse beschreiben („Hauptdomain“, „weitere Domain“, `name@<Domain>`).
- `.github/workflows` nur nach Rückfrage ändern.
- **Push = Neustart des Stacks** (Portainer GitOps), sobald Kamailio, telrise, Compose-Dateien oder CLAUDE.md betroffen sind. Laufende Gespräche brechen ab, und die Container-Protokolle sind danach weg. Also: nicht während eines Tests pushen und benötigte Protokolle **vorher** sichern. Reine App-Änderungen (`softphone/`) starten nichts neu.
- Änderungen an der CME-Konfiguration nur nach ausdrücklicher Freigabe. Downloads vorher ansagen. Testcontainer nur als `telrise-kamailio-test`, nie unter den Namen des Stacks.
- Geheimnisse vom Jitsi-Server in Ausgaben maskieren.

## Build-Nummern

- Build-Nummer = Anzahl der Commits im Repo, **nicht** nur App-Commits. Vor dem Bauen committen, sonst `+` am Hash.
- Bei jedem Test die konkrete Build-Nummer nennen und sagen, ob der Fix drin ist.
- Bevor du behauptest, ein neuerer Build enthalte eine bestimmte Korrektur, mit `git log --oneline <alt>..HEAD -- softphone/` prüfen, welche Commits die Apps überhaupt betreffen.

## Bauen und Installieren

```bash
cd ~/Projekte/telrise/softphone && SIGN=1 zsh build.command 2>&1 | grep -E "error:|Build [0-9]+ ·|installiert"
```
- Baut iOS und Mac; `ONLY=ios` / `ONLY=mac` für eine Plattform. Der Mac-Build wird immer installiert (kein `INSTALL=0`); danach prüfen, dass die App läuft (`pgrep -x Telrise || open /Applications/Telrise.app`).
- iPhone installieren (UDID des Test-iPhones: `<UDID>`):
  ```bash
  DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer xcrun devicectl device install app --device <UDID> softphone/build/DerivedData/Build/Products/Debug-iphoneos/Telrise.app
  ```
- Protokoll live (im Hintergrund, Ausgabe in eine Datei im Scratchpad; das iPhone muss **entsperrt** sein, sonst „Locked“):
  ```bash
  DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer xcrun devicectl device process launch --device <UDID> --terminate-existing --console org.telrise.softphone > <scratchpad>/iphone-console.log 2>&1
  ```
- iPad und Vision Pro werden vom Nutzer selbst aktualisiert; nachfragen, welchen Build sie haben.

## Kamailio ändern

1. Vorlage `kamailio/kamailio.cfg.template` bearbeiten (Platzhalter `${…}` füllt `entrypoint.sh`).
2. Vor dem Push prüfen, ohne den Container neu zu starten:
   ```bash
   zsh .claude/skills/telrise-phone/scripts/kamailio-check.sh
   ```
   Erwartet: `config file ok` und `rc=0`. Das Skript rendert mit einer abgewandelten Kopie von `entrypoint.sh` nach `/tmp/k.cfg` im laufenden `telrise-kamailio` und räumt danach auf.
3. Neue Tabellen/Dateien: `passwd2htable.py` + Test in `tests/` (z. B. `tests/test_callbacks.py`).
4. Fehlersuche: vorübergehend `xlog("L_NOTICE", …)` einbauen, nach dem Test im nächsten Commit wieder entfernen.
5. Protokoll: `ssh admin@192.168.10.110 'docker logs --since 10m telrise-kamailio 2>&1 | grep …'`.

Kamailio-Stolpersteine aus der Praxis:
- `uac_replace_from(display, uri)` setzt den Anzeigenamen **nicht** in Anführungszeichen: `"\"" + name + "\""` übergeben; leerer String entfernt ihn.
- db_text-Schlüssel ohne `:`.
- libre/baresip startet den CRLF-Keepalive (RFC 5626) nur, wenn das 200 OK auf REGISTER `Require: outbound` trägt.

## telrise ändern und testen

- Lokal fehlt flask; Tests deshalb im Container `telrise` auf telrise-server:
  ```bash
  zsh .claude/skills/telrise-phone/scripts/telrise-tests.sh tests/test_phoneapp.py tests/test_sharedline.py
  ```
  (überträgt die Arbeitskopie per tar, entfernt bei `test_phoneapp.py` die Relay-Zeilen 54–65, räumt auf). `tests/test_callbacks.py` und `tests/test_relay.py` laufen auch lokal.
- JS-Syntax schnell prüfen: `node -e "new Function(require('fs').readFileSync('static/x.js','utf8'))"`.
- Weboberfläche ohne installationsspezifische Angaben (keine IPs, Hostnamen wie telrise-server, Namen, Flexisip); Platzhalter wie `jitsi.example.de`.

## SIP mitschneiden

```bash
ssh admin@192.168.10.110 'sudo -n timeout 300 tcpdump -i any -s 0 -A -nn "host 192.168.20.4 and udp port 5060" > /tmp/telrise-sip.txt'
```
Im Hintergrund starten, Nutzer anrufen lassen, dann Datei holen und nach Call-ID/Methoden filtern. Verkehr zu den Apps läuft über TLS – dafür das iPhone-/Mac-Protokoll nehmen (baresip schreibt SIP mit).

## CME (Cisco IOS)

- `show`-Befehle: `ssh admin@192.168.10.4 'show run | section dial-peer voice 5067'`.
- Konfigurieren (nur nach Freigabe), Befehle per printf in eine interaktive Sitzung und am Ende speichern:
  ```bash
  printf 'conf t\n dial-peer voice NNNN voip\n  ...\n end\nwrite memory\nexit\n' | (cat; sleep 5) | ssh -tt admin@192.168.10.4
  ```
- In `destination-pattern` ist `*` ein normales Zeichen (kein Backslash); `.` = eine Ziffer.

## Fehlersuche: bewährte Reihenfolge

1. Build-Nummern aller beteiligten Geräte feststellen.
2. App-Protokoll (iPhone-Konsole bzw. Mac) nach Call-ID durchsuchen: Angebot, Antwort, SDP (`m=video 0` = abgelehnt).
3. Kamailio-Protokoll zur Call-ID (vor jedem Push sichern!).
4. Bei Verdacht auf die CME: tcpdump an UDP 5060 und `show`-Befehle.
5. Erst dann ändern. Ursache dem Nutzer mit Zitat aus dem Protokoll nennen.

Erkannte Muster:
- **Übernehmen** von Gesprächen mit Adressen (Webex): Die CME kennt nur das Kürzel `*9…`; Kamailio schreibt das INVITE mit Replaces auf das Kürzel um. Die CME antwortet aus dem gehaltenen Gespräch (`m=video 0`) ohne neu auszuhandeln; die App fordert Video danach selbst per re-INVITE nach (`videoAfterTakeover` in `SIPManager.swift`).
- App beendet ein Gespräch sofort nach Annahme → zuerst prüfen, ob das Gerät einen alten Build hat.
- Name in der Webex-Anrufliste falsch → Webex-Verhalten (Kontakt anlegen), nicht Kamailio.

## Am Ende einer Sitzung

- Offene Punkte in `CLAUDE.md` nachtragen (Datum, Build, getestet/ungetestet). Dabei beachten: Der Push startet den Stack neu.
- Für einen neuen Chat kann eine Übergabe-Datei `OFFENE-PUNKTE.md` erstellt werden (Stand, Arbeitsweise, offene Punkte, Links).
- Dokumente (Testliste, Konzepte) liegen als Claude-Docs-Artefakte; Links stehen in `OFFENE-PUNKTE.md`.
