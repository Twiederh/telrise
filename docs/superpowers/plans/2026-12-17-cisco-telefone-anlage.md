# Cisco-Telefone in der Anlage ohne CME – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** telrise legt Cisco-Telefone (8845, 6901, ATA192) an, ein Dienst `cisco` stellt ihnen die Dateien per TFTP/HTTP bereit, und das 8845 zeigt Gespräche und gehaltene Gespräche der anderen Geräte seiner Nummer („Forts.“ übernimmt).

**Architecture:** Erzeuger `cisco_geraete.py` (ohne Flask) schreibt Telefondateien in das Volume `cisco`; `cisco_dienst.py` (telrise-Image, Host-Netz, Modul `cisco`) liefert aus und legt Meldungen über unbekannte MACs als Datei ab. Kamailio gibt `SUBSCRIBE Event: dialog` der Tischtelefone an den SIP-Teil von telrise (Port 5074); `cisco_dialog.py` baut aus den AMI-Ereignissen NOTIFYs im Format der CME.

**Tech Stack:** Python 3 (telrise, stdlib für Dienst und Erzeuger), Kamailio-Template (`#!ifdef WITH_ASTERISK`), Asterisk AMI, Vanilla-JS (`static/anlage.js`), Docker Compose.

**Spec:** `docs/superpowers/specs/2026-12-17-cisco-telefone-anlage-design.md` (vorher lesen), Hintergrund `docs/superpowers/specs/2026-12-16-cisco-telefone-pruefung.md`, Prüfstand `tools/cisco_pruef.py`.

## Global Constraints

- Nur `ANLAGE=asterisk`. Mit `ANLAGE=cme` ändert sich nichts: `kamailio.cfg` Zeichen für Zeichen gleich (`tests/test_kamailio_cfg.py`, `tests/daten/kamailio-vorher.cfg` bleibt unverändert), keine neuen Routen, kein Feld `cisco`.
- Keine Cisco-Dateien (Firmware, Sprachpakete, Klingeltöne, Hintergründe) im Repo oder Image. Erlaubt: eigene Vorlagen ohne Kennwort/MAC/Adresse und `tools/cisco/SIP_Germany/g3-tones.xml`.
- Keine Kennwörter in Protokoll, Antworten der Liste, Fehlermeldungen oder Commits. Dateien mit Kennwort 0640.
- Dienst `cisco` lauscht nur auf `HOST_IP`, antwortet nur Absendern aus 10/8, 172.16/12, 192.168/16, 127/8; sonst keine Antwort.
- `loadInformation` leer, solange keine Firmware des Modells hochgeladen ist.
- TFTP-Antwort von neuem Port; HTTP 6970 als HTTP/1.1 mit `Content-Type: text/xml` für `.xml`.
- Transport in der Telefondatei: TCP (`transportLayerProtocol` 1) für 8845/6901, UDP (2) für ATA; Server `HOST_IP`, Port 5062.
- Cisco-Namensraum exakt `urn:x-cisco:parmams:xml:ns:dialog-info:dialog:callinfo-dialog` (mit Ciscos Tippfehler).
- „Forts.“ (INVITE mit Replaces) geht nie nach draußen; `early` wird nie gemeldet.
- UI-Texte und Protokoll deutsch; keine IPs/Hostnamen der Installation in der Oberfläche.
- Selbst committen je Task (`git add <Pfade>`; Trailer laut System). Nicht pushen, solange die Testanlage auf cme-server läuft und jemand testet (Push = Neustart).

## Abweichung vom Entwurf (meine Wahl, bitte beim Lesen prüfen)

- **Meldung unbekannter Geräte als Datei statt `POST /api/intern/cisco/gesehen`:** Der Dienst schreibt `gesehen/<MAC>.json` in einen eigenen Ordner des Volumes (nur dieser Ordner ist für ihn beschreibbar), telrise liest ihn alle 10 s. Kein Token, keine neue offene Route; die Testanlage hat kein `AGENT_TOKEN`.

## Review Focus

1. ZIP-Upload mit `../`, absoluten Pfaden, Symlinks oder 2 GB Inhalt → abgelehnt bzw. nur zulässige Namen unter dem Zielordner, Grenze 300 MB entpackt (Task 6).
2. Ein Telefon abonniert `dialog` für eine fremde Nummer (eigener Anmeldename, To = 22, Gerät gehört zu 21) → 403 von Kamailio, telrise sieht nichts (Task 4, Ablauf Z4).
3. telrise startet neu, während ein Gespräch gehalten ist → nach dem Neu-Abo zeigt das 8845 das gehaltene Gespräch wieder (Bestand per `CoreShowChannels`, gehalten nur nach erneutem Hold-Ereignis bekannt: dann `confirmed` ohne `pval="no"`, nie „frei“) (Task 5).
4. MAC in Kleinbuchstaben, mit `:`/`.`/`-` oder 11 Ziffern beim Anlegen → normalisiert bzw. 400 „MAC: 12 Hex-Ziffern“ (Task 2).
5. Nummer eines Cisco-Geräts geändert, Telefon gerade im Gespräch → Datei neu, Neustart-NOTIFY trotzdem gesendet (das Telefon verschiebt den Neustart selbst bis zum Auflegen); Abo der alten Nummer endet mit `terminated` (Task 2, Task 5).

---

### Task 1: Erzeuger der Telefondateien

**Files:**
- Create: `cisco_geraete.py`, `cisco/vorlagen/8845.xml`, `cisco/vorlagen/6901.xml`, `cisco/vorlagen/ata.xml`
- Test: `tests/test_cisco_geraete.py`, Fixtures `tests/daten/cisco/{8845,6901,ata1,ata2}.cnf.xml`
- Modify: `Dockerfile` (Ordner `cisco/` und `tools/cisco/` ins Image, falls nicht schon über `COPY . `)

**Interfaces:**
- Produces:
  - `normal_mac(text: str) -> str` – entfernt `:.-` und Leerzeichen, groß; `ValueError("MAC: 12 Hex-Ziffern")` sonst.
  - `dateiname(modell: str, mac: str, port: int = 1) -> str` – `SEP<MAC>.cnf.xml`; ATA Port 1 `ATA<MAC>.cnf.xml`, Port 2 `ATA<MAC[2:]>01.cnf.xml`.
  - `telefondatei(modell: str, geraet: dict, leitungen: list[dict], umgebung: dict) -> str`; `geraet` = `{"name","password","mac","port"}`, `leitungen` = `[{"nummer","anzeige"}]`, `umgebung` = `{"host","tz","firmware": str|None}`.
  - `dialplan(nummern: list[str]) -> str`, `softkeys() -> str`, `zeitzone(tz: str) -> str`.
  - `schreiben(ordner: Path, geraete: dict, anzeige: Callable[[str], str], umgebung: dict) -> set[str]` – schreibt alle Telefondateien plus `dialplan.xml`, `softkey_cme.xml`, `SIP_Germany/g3-tones.xml` atomar; löscht `SEP*/ATA*.cnf.xml`, die zu keinem Gerät mehr gehören; gibt die geschriebenen Namen zurück. `geraete` = Dokument `telrise-phoneapp-mobile` (nur Einträge mit `cisco`).
  - `MODELLE = ("8845", "6901", "ata")`

- [ ] **Step 1: Vorlagen aus den Dateien der CME ableiten.** Quellen: `/private/tmp/claude-501/s/612828075101/scratchpad/cisco/SEP00AABB445566.cnf.xml` (8845), `…/scratchpad/geraete/SEPE840400D4BEE.cme.xml` (6901), `…/scratchpad/geraete/ATA34DBFD18A806.cme.xml` (ATA); fehlen sie, vom Prüfstand `ssh 192.168.20.111 ~/cisco/tftpboot` holen. Ersetzen durch Platzhalter `{{HOST}}`, `{{TRANSPORT}}`, `{{CODEC}}`, `{{ZEITZONE}}`, `{{LOAD}}`, `{{LEITUNGEN}}` (ganzer `<sipLines>`-Inhalt, je Leitung ein `<line>`-Block mit `{{NAME}} {{ANZEIGE}} {{AUTHNAME}} {{KENNWORT}} {{LABEL}}`). Leeren: `directoryURL`, `servicesURL`, `messagesURL`, `phoneLabel`, NTP-Einträge, `sshUserId`/`sshPassword`, `loadInformation`; `dialTemplate` = `dialplan.xml`, `softKeyFile` = `softkey_cme.xml`, Netz-Gebietsschema `Germany`. Prüfen: `grep -iE "[0-9a-f]{12}|192\.168|authPassword>[^<{]" cisco/vorlagen/*` findet nichts.

- [ ] **Step 2: Tests schreiben** (`tests/test_cisco_geraete.py`, Stil wie `tests/test_halten.py` mit `check()` und `if __name__ == "__main__"`):
  - `normal_mac("e8:40:40:0d:4b:ee") == "E840400D4BEE"`; `normal_mac("E840400D4BE")` → ValueError.
  - `dateiname("ata", "34DBFD18A806", 2) == "ATADBFD18A80601.cnf.xml"`, Port 1 `ATA34DBFD18A806.cnf.xml`, `dateiname("8845","00AABB445566") == "SEP00AABB445566.cnf.xml"`.
  - Je Modell `telefondatei(...)` mit festen Werten (host `192.0.2.10`, Kennwort `geheim123`, Anzeige `Küche`, tz `Europe/Berlin`) == Fixture.
  - 6901/8845: `<transportLayerProtocol>1</transportLayerProtocol>`, `<preferredCodec>g722</preferredCodec>`; ATA: `…>2<…`, `g711ulaw`, `<kpml>0</kpml>`.
  - `<name>` außerhalb `<sipLines>` unverändert (Anzahl und Inhalt der übrigen `<name>`-Tags wie in der Vorlage).
  - ohne Firmware `<loadInformation></loadInformation>`; mit `firmware="sip8845_65.14-4-1-0401-1"` genau dieser Wert.
  - XML-Sonderzeichen in Anzeige (`A&B <x>`) escaped, Datei bleibt per `xml.dom.minidom.parseString` lesbar.
  - `zeitzone("Europe/Berlin") == "W. Europe Standard/Daylight Time"`, `zeitzone("Europe/London") == "GMT Standard/Daylight Time"`, unbekannt → `"Greenwich Standard Time"`.
  - `dialplan(["21","22","230"])` enthält `MATCH="2." Timeout="0"`, `MATCH="2.." Timeout="0"`, `MATCH="110" Timeout="0"`, `MATCH="112" Timeout="0"` und als letzte Regel `MATCH="*" Timeout="3"`.
  - `softkeys()` enthält keinen der Softkeys Aufschalten/Barge, iDivert, Konferenz, Parken (Cisco-Kennungen laut `…/scratchpad/cisco/softkey1_kpml.xml`).
  - `schreiben()` in einem temporären Ordner: Dateimodus der Telefondatei 0640, `SIP_Germany/g3-tones.xml` byte-gleich mit `tools/cisco/SIP_Germany/g3-tones.xml`, verwaiste `SEPAAAAAAAAAAAA.cnf.xml` gelöscht, fremde Datei `RingList.xml` bleibt.

- [ ] **Step 3: Lauf, muss scheitern:** `tests/run.sh test_cisco_geraete` → FEHLER (Modul fehlt).
- [ ] **Step 4: `cisco_geraete.py` umsetzen.** Ersetzen per Platzhalter (kein Regex über das ganze Dokument); `xml.sax.saxutils.escape` für alle eingesetzten Werte; atomar über `tmp` + `os.replace`. Zeitzonentabelle: `Europe/Berlin, Vienna, Zurich, Amsterdam, Brussels, Paris, Rome, Madrid, Stockholm, Oslo, Copenhagen, Prague, Warsaw` → W. Europe; `Europe/London, Dublin, Lisbon` → GMT; Rest UTC.
- [ ] **Step 5: Lauf, muss bestehen:** `tests/run.sh test_cisco_geraete` → `ok`.
- [ ] **Step 6: Commit** `Cisco-Telefone: Erzeuger der Telefondateien und Vorlagen`.

### Task 2: Gerätedaten, Neustart, gesehene Geräte (telrise)

**Files:**
- Create: `cisco_web.py` (Flask-Routen, `register(app, an)`), Test `tests/test_cisco_web.py`
- Modify: `phoneapp.py` (`admin_mobile_add`, `admin_mobile_delete`, `admin_mobile_number`, `admin_mobile_password`, `admin_mobiles`, `mobile_save`), `anlage_asterisk.py` (Aufruf `cisco_web.register` nur mit `ANLAGE=asterisk`), `sharedline.py` (`Agent.neustart(geraet: str) -> bool`)

**Interfaces:**
- Consumes: Task 1 (`normal_mac`, `dateiname`, `schreiben`).
- Produces:
  - Feld `cisco` im Gerät: `{"modell","mac","port"?, "leitungen":[{"nummer"}]}`; `leitungen[0].nummer` folgt immer `number`.
  - `POST /api/phoneapp/mobiles` nimmt zusätzlich `{"cisco": {"modell","mac","port"}}` (nur mit `art: "telefon"`); `POST /api/cisco/uebernehmen` `{"name","modell","mac","port"}` hängt `cisco` an ein vorhandenes Tischtelefon (Name, Kennwort bleiben).
  - `GET /api/phoneapp/mobiles` liefert je Gerät zusätzlich `cisco` (ohne Kennwort).
  - `POST /api/cisco/neustart/<name>` → `{"ok": true, "gesendet": bool}`; `gesendet=false` → UI-Hinweis „startet beim nächsten Einschalten mit der neuen Datei“.
  - `GET /api/cisco/gesehen` → `[{"mac","datei","adresse","weg","zeit"}]` ohne ausgeblendete und ohne bereits angelegte; `POST /api/cisco/gesehen/<mac>/ausblenden`. Ausgeblendete im DB-Dokument `cisco` (`{"ausgeblendet": [...]}`).
  - `cisco_web.dateien_neu(app)` – beim Start, nach jeder Geräteänderung und alle 60 s (deckt Umbenennen eines Anschlusses, neue Nummernlängen im Wählplan und `HOST_IP` ab; `schreiben()` fasst nur geänderte Dateien an, Neustart der Telefone nur bei Geräteänderungen) – ruft `schreiben()` mit `CISCO_DIR` (Standard `/cisco`), Anzeige = Name des Anschlusses aus der Anlage, `host` = `HOST_IP`, `tz` = `TZ`, Firmware aus Task 6 (bis dahin `None`).

- [ ] **Step 1: Tests schreiben** (`tests/test_cisco_web.py`, mit `TELRISE_ANMELDUNG=offen` und Flask-Testclient wie `tests/test_chat_api.py`):
  - Anlegen `art=telefon` + `cisco {"modell":"6901","mac":"e8:40:40:0d:4b:ee"}` → 200, Datei `SEPE840400D4BEE.cnf.xml` im `CISCO_DIR`, Liste zeigt `cisco.mac == "E840400D4BEE"` und kein `password`.
  - zweites Gerät mit derselben MAC → 400 „Diese MAC gibt es schon.“; ATA gleiche MAC, anderer Port → 200.
  - `cisco` mit `art=app` → 400; mit `ANLAGE=cme` → 400 „Unbekannte Art des Geräts.“ (wie heute).
  - Nummer ändern → Datei enthält neue Nummer, `Agent.neustart` (Attrappe) einmal aufgerufen; neues Kennwort → ebenso.
  - Löschen → Datei weg.
  - `uebernehmen` auf vorhandenes `LAB6901b` → Kennwort im Dokument unverändert, Datei erzeugt.
  - `gesehen/E840400D4BEE.json` im Ordner `CISCO_DIR/gesehen` → erscheint in `GET /api/cisco/gesehen`; nach Ausblenden nicht mehr; nach Anlegen der MAC nicht mehr.
  - Protokoll (stdout abfangen) enthält das Kennwort nie.
- [ ] **Step 2: Lauf, muss scheitern:** `tests/run.sh test_cisco_web`.
- [ ] **Step 3: Umsetzen.** Prüfung und Schreiben in `cisco_web.py`, `phoneapp.py` ruft nach `mobile_save` einen Haken `app.config.get("CISCO_NEU")` (gesetzt von `cisco_web.register`), damit `phoneapp.py` ohne Cisco-Wissen bleibt. `Agent.neustart(geraet)`: schickt über den Socket von Port 5074 an Kamailio (`HOST_IP:5062` UDP) `NOTIFY sip:<nummer>@<SIP_DOMAIN>` mit `Event: service-control`, `Subscription-State: active`, `Content-Type: text/plain`, `X-Telrise-Geraet: <name>`, Inhalt `action=restart\r\nRegisterCallId={}\r\nConfigVersionStamp={00000000-0000-0000-0000-000000000000}\r\nDialplanVersionStamp={…}\r\nSoftkeyVersionStamp={…}\r\nFeatureControlVersionStamp={…}\r\nHeadsetVersionStamp={…}\r\n`; `True` bei 200, `False` bei 480/Zeitablauf (2 s). Kamailio-Seite in Task 4.
- [ ] **Step 4: Lauf, muss bestehen:** `tests/run.sh test_cisco_web test_phoneapp` → beide `ok`.
- [ ] **Step 5: Commit** `Cisco-Telefone: Geräte anlegen, übernehmen, neu starten, gesehene Geräte`.

### Task 3: Dienst `cisco` (TFTP und HTTP) und Modul

**Files:**
- Create: `cisco_dienst.py`, Test `tests/test_cisco_dienst.py`
- Modify: `agent.py` (`DIENSTE` + `"cisco"`, `MODULE["cisco"] = "cisco"`), `modul.py` (Modul `cisco`, Container, Hinweis „TFTP/HTTP für Cisco-Telefone im LAN (Ports 69, 6970)“), `installation/docker-compose.yml` (Dienst `cisco`, Profil `cisco`), `docker-compose.anlage.yml`, `tests/anlage/docker-compose.test.yml`, `tests/test_agent.py`/`tests/test_install_compose.py` falls sie Dienstlisten pinnen.

**Interfaces:**
- Produces: `cisco_dienst.py` mit `Dienst(ordner: Path, host: str, tftp_port: int = 69, http_port: int = 6970, uhr=time.monotonic)`, `start()`, `stop()`; Umgebung `HOST_IP`, `CISCO_DIR` (Standard `/cisco`). Meldung je unbekannter `SEP*/ATA*.cnf.xml`: `gesehen/<MAC>.json` = `{"mac","datei","adresse","weg":"tftp|http","zeit"}`, höchstens einmal je MAC und 60 s. Compose: Image telrise, `command: ["python3", "cisco_dienst.py"]`, `network_mode: host`, Volume `cisco` (Hauptordner `:ro`, Unterordner `gesehen` rw über zweiten Mount desselben Volumes mit `volume.subpath: gesehen` oder Bind auf `${TELRISE_ZIEL}/cisco/gesehen`, Wahl des Bauenden), `healthcheck: disable`, `cpu_shares: 512`, `TZ`.

- [ ] **Step 1: Tests schreiben** (Dienst auf `127.0.0.1` mit freien Ports):
  - TFTP RRQ `SEPE840400D4BEE.cnf.xml` mit `blksize 1024` und `tsize 0` → OACK mit beiden Optionen, Daten aus neuem Quellport, Inhalt gleich der Datei.
  - Datei 1300 Byte mit Standard-Blockgröße → zwei Blöcke, letzter < 512.
  - HTTP `GET /SEPE840400D4BEE.cnf.xml` → `HTTP/1.1 200`, `Content-Type: text/xml`, `Content-Length` stimmt; `GET /CTU24.raw` → `application/octet-stream`.
  - `GET /../etc/passwd`, `GET /%2e%2e/x`, TFTP `../x`, `/etc/passwd` → 404 bzw. TFTP-Fehler 1, keine Datei außerhalb gelesen.
  - fehlende `SEP108CCF75E087.cnf.xml` → 404 und `gesehen/108CCF75E087.json`; zweite Anfrage binnen 60 s schreibt nicht neu (mtime gleich).
  - Absenderprüfung als Funktion `erlaubt(adresse: str) -> bool`: `192.168.20.40` True, `8.8.8.8` False, `100.64.0.1` False.
  - Protokollzeile `cisco: tftp 127.0.0.1 SEPE840400D4BEE.cnf.xml 200` ohne Inhalt.
- [ ] **Step 2: Lauf, muss scheitern:** `tests/run.sh test_cisco_dienst`.
- [ ] **Step 3: Umsetzen** auf Basis von `tools/cisco_pruef.py` (TFTP-Teil und HTTP-Handler übernehmen, Prüfstand-Extras wie `/dialog/` weglassen); Pfadprüfung über `Path.resolve()` relativ zum Ordner; HTTP mit `http.server.ThreadingHTTPServer`, `protocol_version = "HTTP/1.1"`.
- [ ] **Step 4: Compose und Agent.** Danach `tests/run.sh test_cisco_dienst test_agent test_install_compose test_module` → alle `ok`; `docker compose -f installation/docker-compose.yml config -q` und dasselbe für `docker-compose.anlage.yml` ohne Fehler.
- [ ] **Step 5: Commit** `Cisco-Telefone: Dienst cisco (TFTP/HTTP) als Modul`.

### Task 4: Kamailio – dialog-Abo, Alarm-REFER, Neustart, Forts.

**Files:**
- Modify: `kamailio/kamailio.cfg.template` (nur in `#!ifdef WITH_ASTERISK`)
- Test: `tests/test_kamailio_cfg.py` (CME-Ausgabe unverändert, neue Teile nur mit Asterisk vorhanden)

**Interfaces:**
- Produces (für Task 5/7 und die Testanlage):
  - `SUBSCRIBE` mit `Event: dialog` (ohne Dialog) von einem Gerät nach `FROM_APP`-Prüfung (To-Nummer = Nummer des Anmeldenamens, sonst 403) → `record_route()`, `$du = sip:${HOST_IP}:${SHARED_LINE_PORT}`, Kopfzeile `X-Telrise-Geraet: <Anmeldename>` (vorher von Geräten entfernt, `GERAET_HDR`), `t_relay()`. Apps (Contact mit `pn-provider`/`telrise-srtp=1`) bekommen 489 wie bisher von Asterisk – Wahl: nur Tischtelefone weiter, sonst unverändert zu Asterisk.
  - NOTIFY von telrise im Abo-Dialog: läuft über `WITHINDLG`/`loose_route` zum Gerät; Quelle telrise gilt dort als vertrauenswürdig wie Asterisk.
  - `REFER` ohne To-Tag mit `Content-Type: application/x-cisco-alarm+xml` von einem angemeldeten Gerät (nach Digest) → `sl_send_reply("202","Accepted")`, kein F2B, kein Weiterleiten. Andere REFER ohne Dialog: unverändert 403 „Nur im Gespraech“.
  - `NOTIFY` ohne Dialog von `HOST_IP` mit `Event: service-control` und `X-Telrise-Geraet` → `lookup("location")` der R-URI-Nummer, nur der Zweig, dessen Adresse `$sht(adr=>geraet)` ist (wie `$var(halt)` in `branch_route[TO_TELEFON]`), `X-Telrise-Geraet` entfernt; kein Zweig → 480.
  - `unot`/`optionsind` im REGISTER: keine Änderung (Kamailio bestätigt sie nicht; am 16.12. abonnierte das 8845 an der Testanlage `dialog`). Z3 prüft es mit.
  - „Forts.“: INVITE mit Replaces läuft wie heute durch `NUR_EIGENE` auf `sip:uebernehmen@…` (Ziel-URI wird ersetzt, kann also keine Leitung wählen). Nur Test, keine Änderung, wenn Z5 grün ist.
- [ ] **Step 1: Test ergänzen** in `tests/test_kamailio_cfg.py`: Asterisk-Ausgabe enthält `x-cisco-alarm`, `service-control`, `Event: dialog`-Weiche; CME-Ausgabe == `tests/daten/kamailio-vorher.cfg`.
- [ ] **Step 2: Lauf, muss scheitern:** `tests/run.sh test_kamailio_cfg`.
- [ ] **Step 3: Template ändern.**
- [ ] **Step 4: Prüfen:** `tests/run.sh test_kamailio_cfg` → `ok`; `tests/anlage/los.sh S1 S4 S12` → grün (startet `kamailio -c` mit und ohne `WITH_EXT`).
- [ ] **Step 5: Commit** `Kamailio: dialog-Abos der Tischtelefone an telrise, Alarm-REFER 202, Neustart`.

### Task 5: Leitungsanzeige `cisco_dialog.py`

**Files:**
- Create: `cisco_dialog.py`, Test `tests/test_cisco_dialog.py`, Fixtures `tests/daten/cisco-dialog/{gespraech,gehalten,ende}.xml`
- Modify: `sharedline.py` (`_recv_loop`: `SUBSCRIBE` mit `Event: dialog` und `X-Telrise-Geraet` an `cisco_dialog`; Quelle wie bei `x-telrise-app` prüfen), `anlage_asterisk.py` (`Mithoerer` bekommt `cisco_dialog.Quelle` als weiteren Empfänger; Bestand nach Verbindung über `CoreShowChannels` wie `praesenz_ami.py`)

**Interfaces:**
- Consumes: Task 4 (SUBSCRIBE mit `X-Telrise-Geraet`, Record-Route), AMI-Variablen wie `halten.py` (`ANLAGE_NR`, `CHANNEL(pjsip,call-id|local_tag|remote_tag)`, `BRIDGEPEER`).
- Produces:
  - `Gespraech(nummer, geraet, call_id, local_tag, remote_tag, gegen_nr, gegen_name, gehalten: bool)`.
  - `notify_body(nummer: str, domain: str, version: int, gespraeche: list[Gespraech], ende: list[Gespraech], voll: bool) -> str` – Format laut Spec (`dialog id` = call-id, `direction="recipient"`, `call:instance` 1, `call:orientation` `From`, `call:lock` `unlocked`, gehalten: `<param pname="+sip.rendering" pval="no"/>`; `local-tag` = Tag von Asterisk, `remote-tag` = Tag des Geräts, damit „Forts.“ `Replaces: <call-id>;to-tag=<local-tag>;from-tag=<remote-tag>` ergibt).
  - `class Abos` mit `subscribe(msg: str, addr) -> tuple[str, list[str]]` (Antwort, zu sendende NOTIFYs), `aendern(g: Gespraech | None, ende: Gespraech | None) -> list[(addr, str)]`, `abgelaufen(jetzt) -> list[...]`, `hat_abo(geraet: str) -> bool`. Expires höchstens 7200, `expires=0` → NOTIFY `Subscription-State: terminated`.
  - `class Quelle` mit `handle(event: dict)` und `alle()` (für `Mithoerer`), meldet an `Abos.aendern`.
- [ ] **Step 1: Tests schreiben:**
  - `notify_body` gegen die drei Fixtures (Fixtures nach dem CME-Mitschnitt in `/private/tmp/claude-501/s/612828075101/scratchpad/dialog/cme.txt`, Werte anonymisiert); XML per `minidom` lesbar; Namensraum-String exakt.
  - Gerät A (21) und B (21) abonniert; Gespräch von A → NOTIFY nur an B, `confirmed`; Hold → `pval="no"`; Hangup → `terminated`; `version` je Abo +1.
  - Gespräch ohne Abo-Geräte anderer Nummer (22) → kein NOTIFY an 21-Abos.
  - neues Abo, während auf 21 gehalten wird → erstes NOTIFY `notify-state="full"` mit dem gehaltenen Gespräch.
  - `Newchannel` mit ChannelState 4 (klingelt) → kein NOTIFY (`early` nie).
  - `TelriseVerbindungVerloren` → alle Gespräche `terminated`, danach Bestand aus `CoreShowChannels` → `confirmed` (Review Focus 3).
  - Abo für Nummer 22, `X-Telrise-Geraet` gehört zu 21 → 403 (zweite Sperre hinter Kamailio).
- [ ] **Step 2: Lauf, muss scheitern:** `tests/run.sh test_cisco_dialog`.
- [ ] **Step 3: Umsetzen.** NOTIFYs schickt `sharedline.Agent` vom Socket 5074 an die Adresse aus der obersten Record-Route bzw. Via des SUBSCRIBE (Kamailio), Route-Satz aus Record-Route, CSeq je Abo.
- [ ] **Step 4: Lauf, muss bestehen:** `tests/run.sh test_cisco_dialog test_sharedline test_halten test_praesenz_ami` → alle `ok`.
- [ ] **Step 5: Commit** `Cisco-Telefone: Leitungsanzeige über dialog-NOTIFY im Format der CME`.

### Task 6: Oberfläche und Hochladen (Tab Anlage)

**Files:**
- Modify: `static/anlage.js` (Geräteliste, Dialog „Telefon hinzufügen“), `cisco_web.py` (Hochladen, Liste), `static/anlage.html` falls nötig
- Test: `tests/test_cisco_web.py` (Hochladen)

**Interfaces:**
- Consumes: Task 2 Routen, Task 1 `schreiben(..., umgebung["firmware"])`.
- Produces: `GET /api/cisco` → `{"modul_an": bool, "firmware": {"8845": "sip8845_…"|null, "6901": …, "ata": …}, "klingeltoene": int, "hintergruende": int}`; `POST /api/cisco/dateien` (multipart, Feld `datei`, `.zip` oder Einzeldatei); `DELETE /api/cisco/firmware/<modell>`.
- [ ] **Step 1: Tests schreiben:**
  - ZIP mit `sip8845_65.14-4-1-0401-1.loads` + `.zz.sgn` → `firmware["8845"] == "sip8845_65.14-4-1-0401-1"`, Telefondatei des 8845 nennt sie, die des 6901 nicht.
  - ZIP mit `../x.raw`, `/etc/x`, Symlink-Eintrag, Datei `x.sh` → 400 „Unzulässige Datei im ZIP: …“, nichts geschrieben.
  - ZIP über 300 MB entpackt (gemeldete `file_size`-Summe) → 400 ohne Entpacken.
  - `CTU24.raw`, `RingList.xml`, `Desktops/800x480x24/List.xml` landen unter denselben Pfaden; Zähler stimmen.
  - Firmware entfernen → `loadInformation` wieder leer.
  - Zulässige Endungen: `.loads .sgn .zz .raw .xml .png .jpg .tar`; Modell aus dem Namen: `sip88xx`/`sip8845` → 8845, `sip6901` → 6901, `ata192` → ata.
- [ ] **Step 2: Lauf, muss scheitern**, dann **Step 3: umsetzen** (Server und `anlage.js`: Liste mit Modell, MAC, Nummer, Zustand; Knopf „Neu starten“; Block „Neues Gerät gesehen“ mit „Anlegen“ (Auswahl neu/vorhandenes Tischtelefon) und „Ausblenden“; Karte „Cisco-Dateien“ mit Hinweis „DHCP-Option 150 = Adresse dieses Servers setzen.“ und, wenn Modul aus, „Modul Cisco-Telefone ist aus – Tab Module“).
- [ ] **Step 4: Prüfen:** `tests/run.sh test_cisco_web` → `ok`; `node -e "new Function(require('fs').readFileSync('static/anlage.js','utf8'))"`; Tab Anlage der Testanlage im Browser ansehen (Liste, Anlegen, Hochladen, gesehenes Gerät).
- [ ] **Step 5: Commit** `Cisco-Telefone: Oberfläche im Tab Anlage, Hochladen von Firmware und Tönen`.

### Task 7: Hinweis-Anruf lässt Cisco-Telefone mit Abo aus

**Files:**
- Modify: `halten.py` (`_anrufen`), `anlage_asterisk.py` (übergibt `ohne=lambda nummer: [Adressen]`), `kamailio/kamailio.cfg.template` (`route[HINWEIS_RUF]`, `branch_route[TO_APP]`)
- Test: `tests/test_halten.py`, `tests/test_kamailio_cfg.py`

**Interfaces:**
- Consumes: Task 5 `Abos.hat_abo(geraet)`.
- Produces: `Halten(..., ohne: Callable[[str], list[str]] = lambda n: [])` – Gerätenamen mit dialog-Abo auf der Nummer. Originate-Variable `PJSIP_HEADER(add,X-Telrise-Ohne)=<name1>;<name2>` nur, wenn die Liste nicht leer ist; Namen nur `[A-Za-z0-9]` (sonst weggelassen). Kamailio: `HINWEIS_RUF` liest `X-Telrise-Ohne`, entfernt die Kopfzeile, `branch_route[TO_APP]` verwirft Zweige, deren Adresse `$sht(adr=>name)` eines genannten Geräts ist (Schlüssel klein geschrieben, wie in `FROM_APP`). Bleibt kein Zweig: 480, `halten.py` beendet den Ruf wie bei jedem nicht angenommenen.
- [ ] **Step 1: Tests:** `test_halten`: mit `ohne=lambda n: ["LAB8845a"]` enthält die Originate-`Variable` `X-Telrise-Ohne)=LAB8845a`; ohne Abo fehlt `X-Telrise-Ohne`; Name `a;b` wird weggelassen. `test_kamailio_cfg`: CME-Ausgabe unverändert.
- [ ] **Step 2: Lauf, muss scheitern**, **Step 3: umsetzen**, **Step 4:** `tests/run.sh test_halten test_kamailio_cfg` → `ok`.
- [ ] **Step 5: Commit** `Hinweis-Anruf: Cisco-Telefone mit Leitungsanzeige auslassen`.

### Task 8: Testanlage, Bericht, CLAUDE.md

**Files:**
- Modify: `tests/anlage/szenarien.py` (Abläufe `z1_…` bis `z7_…`, Buchstabe Z), `tests/anlage/sipclient.py` (`Phone.subscribe(event, expires) -> Message`, `Phone.wait_notify(timeout) -> Message | None`, Contact-Parameter `+sip.instance` mit MAC wählbar), `tests/anlage/los.sh` (Dienst `cisco` starten, Liste der Abläufe), `tests/anlage/einrichten.py` falls Geräte dort angelegt werden
- Create: `docs/superpowers/specs/2026-12-17-cisco-telefone-anlage-bericht.md`
- Modify: `CLAUDE.md` (Tabelle „Aufbau“ + Abschnitt unter „Betrieb ohne CME“, Testliste in „Bauen und Testen“)

- [ ] **Step 1: Abläufe schreiben:**
  - Z1: Cisco-Gerät per API anlegen → `SEP….cnf.xml` per TFTP (Port 69 an der Testanlage-IP) und HTTP 6970 abrufbar, enthält Nummer, kein fremdes Kennwort; unbekannte MAC → `GET /api/cisco/gesehen` nennt sie binnen 15 s.
  - Z2: Alarm-REFER (`application/x-cisco-alarm+xml`) eines Test-Telefons → 202, kein `F2B` im Kamailio-Protokoll.
  - Z3: Test-Telefon B (21) abonniert `dialog`; Telefon A (21) ruft 22 an → NOTIFY `confirmed` an B; A hält → `pval="no"`; A legt auf → `terminated`.
  - Z4: Abo auf fremde Nummer → 403; Abo ohne Anmeldung → 407.
  - Z5: „Forts.“: B schickt INVITE an die Nummer der Gegenstelle mit `Replaces` aus dem NOTIFY → B hat das Gespräch, A bekommt BYE, Amt sieht keinen neuen Anruf.
  - Z6: Hinweis-Anruf: B mit Abo klingelt nach 3 s Halten nicht, Gigaset-Attrappe C (21, ohne Abo) klingelt.
  - Z7: Neustart per `POST /api/cisco/neustart/<name>` → Test-Telefon bekommt NOTIFY `service-control` mit `action=restart`; anderes Gerät derselben Nummer nicht.
- [ ] **Step 2: Lauf:** `tests/anlage/los.sh Z1 Z2 Z3 Z4 Z5 Z6 Z7` → alle grün; dann voller Lauf `tests/anlage/los.sh` → alle grün (bisher 136 + 7), `OHNE_EXT=1` 5/5, `OHNE_STANDORTE=1` 11/11; `tests/run.sh` → alle `ok`.
- [ ] **Step 3: Bericht und CLAUDE.md** (getestet / nicht geprüft getrennt; echte Geräte am Prüfstand offen, bis der Nutzer sie prüft: Prüfstand `tools/cisco_pruef.py` vorher beenden, Geräte per „Anlegen → vorhandenes Tischtelefon“ übernehmen, 8845 LED und „Forts.“ bei Gespräch auf 21 über eine App).
- [ ] **Step 4: Commit** `Cisco-Telefone: Abläufe Z1–Z7, Bericht, CLAUDE.md`.
