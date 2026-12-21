# Cisco-Tischtelefone ohne CME – erste Prüfung (16.12.2026)

Frage: Was braucht ein Cisco 8845 mit Enterprise-Firmware, um ohne CME an Kamailio/Asterisk zu laufen?
Geprüft mit dem Prüfstand `tools/cisco_pruef.py` (HTTP 6970, SIP 5070, schreibt alles mit, baut keine Gespräche auf).
Das 8845 (Firmware `sip8845_65.14-4-1-0401-1`, CP-8845/14.4.1) wurde dafür per „Alternativer TFTP“ auf den Mac umgestellt.
Grundlage der Konfiguration: die Datei der CME (`more flash:/its/SEP00AABB445566.cnf.xml`), geändert nur Server, Port, Transport TCP, zwei statt vier Leitungen, Testkennwort.

## Ergebnisse

**Bereitstellung**
- Das Telefon holt alles per **HTTP auf Port 6970**, TFTP nur als Rückfall. Reihenfolge beim Start:
  `CTLSEP<MAC>.tlv`, `ITLSEP<MAC>.tlv`, `ITLFile.tlv`, `CTU24.raw`, `SEP<MAC>.cnf.xml`, `<Netzwerk-Locale>/g3-tones.xml`,
  `AppDialRules.xml`, `<softKeyFile>`, `defaultheadsetconfig.json`. Fehlende Dateien außer `SEP<MAC>.cnf.xml` sind kein Hindernis.
- **Stolperstein:** Auf eine Antwort mit **HTTP/1.0** (Pythons `SimpleHTTPRequestHandler` als Standard) lädt das Telefon die Datei,
  verwirft sie aber, fragt `XMLDefault.cnf.xml` an, fällt auf TFTP zurück und meldet „Datei nicht gefunden“.
  Es behält dann die zwischengespeicherte Konfiguration (hier: die der CME, dort weiter angemeldet).
  Mit **HTTP/1.1** und `text/xml` nimmt es die Datei an. Das Telefon schickt nur `Host`, kein `User-Agent`.
- Ohne passende Datei fragt es `XMLDefault.cnf.xml` an. Ein neues Telefon erkennt man also an der Anfrage nach
  `SEP<MAC>.cnf.xml` (404) – bevor es sich irgendwo anmeldet.
- Ohne ITL/CTL (`Not Installed`) nimmt es unsignierte Dateien an. Die CME verteilt keine ITL.

**Anmeldung**
- TCP (`transportLayerProtocol` 1), Port aus `<sipPort>` in `callManagerGroup` (5070 wurde beachtet).
- Erstes REGISTER (Leitung 1) mit `multipart/mixed`: `bulkregisterreq` (alle Leitungen auf einmal) und `optionsind`
  (fragt, ob die Anlage für „hook status“, „shared line“ und „blf speed dial“ von sich aus NOTIFYs schickt).
  Der Prüfstand hat beides nicht bestätigt (einfaches 200 OK). Dann **meldet das Telefon jede weitere Leitung selbst an**
  (eigenes REGISTER, eigene Call-ID, Contact-Benutzer = `<contact>` der Leitung, z. B. `28228-218D`).
  Ein Nachbau der Sammelanmeldung ist also nicht nötig.
- Contact trägt `+sip.instance="<urn:uuid:00000000-0000-0000-0000-<mac>>"`, `+u.sip!devicename.ccm.cisco.com="SEP<MAC>"`,
  `+u.sip!model.ccm.cisco.com="36224"` (8845) und `video`. Die Instanz-UUID enthält die MAC → Kamailio kann Geräte eindeutig zuordnen.
- `Reason`-Kopf mit Firmware: `ActiveLoad=… InactiveLoad=…`.
- Ohne bestätigte „unot“ **abonniert das Telefon je Leitung `Event: dialog`** (`application/dialog-info+xml`, Expires 7200).
  Das ist das Standard-Paket; über dieses Abo müssten Belegt/Gehalten der Shared Line kommen (noch nicht geprüft).
- Zusätzlich je Start zwei REFER mit `application/x-cisco-alarm+xml` (`DeviceTLInfo`, `LastOutOfServiceInformation`) –
  nur Information, 202 genügt.
- Das Telefon hat `authName` aus der Datei, im Prüfstand ohne Digest. Für Kamailio muss Anmeldename je Leitung zur Nummer passen
  (CME schreibt überall `cisco`).

**Neustart aus der Ferne**
- `NOTIFY` an den Contact mit `Event: service-control`, `Content-Type: text/plain`, Inhalt `action=restart`,
  `RegisterCallId={<Call-ID eines REGISTER>}` und Versionsangaben (Nullen genügen; Format aus dem usecallmanager-Patch).
- Wirkt: 200 OK, Abmeldung beider Leitungen (Expires 0), neue Konfiguration geladen, nach 6 s wieder angemeldet.

## Quellen
- usecallmanager.nz (Gareth Palmer, Doku CC BY 4.0, Patch GPL-2.0): Asterisk-Patch für Cisco-Enterprise-Telefone,
  nur chan_sip (Asterisk 20; für 22 ein eigener überarbeiteter chan_sip), nicht pjsip.
  Konferenz, Parken, iDivert, Aufnahme, DND laufen über REFER mit `application/x-cisco-remotecc-request+xml`;
  unbehandelt antwortet Asterisk mit 503 (Forum: community.asterisk.org, Thema 107751).
- Sprachpakete und Firmware: `.cop.sgn` von Cisco, mit `stripsgn` entpacken; Sprachdatei 8845: `sl-bev-sip.jar`,
  Töne: `g3-tones.xml`.

## Gespräche über die Testanlage ohne CME (16.12. abends)

Das 8845 (Konfiguration vom Prüfstand, nur HTTP) an der Testanlage 192.168.20.111: Kamailio TCP 5062, Asterisk dahinter,
Gerät `LAB8845a` (Art „telefon“) auf Anschluss 21, zusammen mit Gigaset N610 und zwei Apps. Mitschnitt auf der Testanlage.

| Ablauf | Ergebnis |
|---|---|
| Anmeldung mit Digest (`authName` = Gerät, `<name>` = Nummer 21) | ok, Kamailio: „angemeldet: LAB8845a (21) … tcp“ |
| Nachrichtenanzeige (`message-summary` nach der Anmeldung) | ok, das 8845 zeigt die Voicemail an |
| Ausgehend `*43` (Echotest) | ok, Ton in beide Richtungen |
| Eingehend von draußen auf 21, klingelt parallel mit Gigaset und Apps, am 8845 angenommen | ok, G.722 (das 8845 nimmt PT 9 aus dem Angebot) |
| Halten am 8845 | ok: re-INVITE `a=sendonly` mit `Call-Info: <urn:x-cisco-remotecc:hold>`, Asterisk antwortet `recvonly` |
| Übernehmen des gehaltenen Gesprächs an einem anderen Gerät | ok, das 8845 bekommt BYE mit Ursache 16 |
| Hinweis-Anruf „Gehalten: …“ (`*8`) klingelt am 8845, dort angenommen | ok, Gespräch zurück am 8845 |

Gefunden:
- **Der Digest gilt für das Gerät, nicht für die Leitung.** Mit zwei Leitungen (eigene `authName`/`authPassword` je Leitung)
  schickt das 8845 für alle Anfragen (REGISTER beider Leitungen, REFER) den Anmeldenamen der **letzten** Leitung.
  Kamailio lehnte Leitung 1 ab („LAB8845b gehört nicht zu 21“). Für Telefone mit mehreren Leitungen muss ein
  Anmeldename zu mehreren Nummern passen (heute htable `num` = genau eine Nummer je Anmeldename).
- **`SUBSCRIBE Event: dialog` lehnt Asterisk ab** („No registered subscribe handler for event dialog“). Das 8845 sieht also
  nicht, wenn ein anderes Gerät auf 21 spricht oder hält; Übernehmen geht über den Hinweis-Anruf und `*8` wie beim Gigaset.
  Für die Anzeige der Shared Line müsste jemand dialog-NOTIFYs liefern (Asterisk-Hints mit `res_pjsip_exten_state` oder
  Kamailio `presence_dialoginfo`), noch nicht geprüft, wie das 8845 sie darstellt.
- Die Alarm-REFER beim Start (`application/x-cisco-alarm+xml`, außerhalb eines Dialogs) beantwortet Kamailio mit 407 und
  dann 403 „Nur im Gespraech“. Stört nicht, sollte aber direkt mit 202 beantwortet werden (wie im Prüfstand).
- Die Abmeldung einer Leitung könnte Kamailio als „verspätete Abmeldung“ übergehen: Alle Leitungen tragen dieselbe
  `+sip.instance`, htable `reg` merkt sich je Instanz nur die Call-ID der letzten Anmeldung.

## Shared Line: Anzeige und Tasten (16.12. abends, Prüfstand)

Das 8845 abonniert je Leitung `Event: dialog`. Der Prüfstand (`/dialog/<zustand>`) schickt dazu NOTIFYs, ohne echtes Gespräch.

- **Ohne die Cisco-Erweiterung zeigt das 8845 nichts** (nur bei `early` ein kleines Symbol oben). Nötig ist das Format der
  CME (mitgeschnitten am 16.12., Abo von telrise auf die -283):
  ```xml
  <dialog-info xmlns="urn:ietf:params:xml:ns:dialog-info"
      xmlns:call="urn:x-cisco:parmams:xml:ns:dialog-info:dialog:callinfo-dialog" ... version="6" notify-state="partial"
      entity="sip:<nummer>@<host>">
    <dialog id="…" call-id="…" local-tag="…" remote-tag="…" direction="recipient">
      <state>confirmed</state><call:instance>1</call:instance><call:orientation>From</call:orientation>
      <call:lock>unlocked</call:lock>
      <local><identity display="…">sip:<nummer>@…</identity>
        <target uri="sip:<nummer>@…"><param pname="+sip.rendering" pval="no"/></target></local>   <!-- nur gehalten -->
      <remote><identity display="Anrufer">sip:<nummer des anrufers>@…</identity></remote>
    </dialog></dialog-info>
  ```
  (`parmams` ist Ciscos Schreibweise, so übernehmen.)
- Damit zeigt das 8845:
  - `early`: rote LED an der Leitung, „<Name> Remote“;
  - `confirmed`: dazu den Softkey **„Aufschalten“**;
  - `confirmed` mit `pval="no"`: die LED blinkt (gehalten), grüner Softkey **„Forts.“**.
- **„Forts.“** schickt `INVITE sip:<anrufer>@…` mit `Replaces: <call-id>;to-tag=<local-tag>;from-tag=<remote-tag>`,
  wie die Apps beim Übernehmen.
- **„Aufschalten“** schickt `INVITE sip:<anrufer>@…` mit `Join: <call-id>;from-tag=<remote-tag>;to-tag=<local-tag>`
  (RFC 3911) und `Call-Info: <urn:x-cisco-remotecc:cbarge>`. Asterisk (pjsip) kennt `Join` nicht.
- **„Umleiten“** (bei gehaltenem Gespräch eines anderen Geräts) ist keine Rufumleitung, sondern iDivert: das Gespräch
  sofort zur Voicemail. Das 8845 schickt `REFER` außerhalb eines Dialogs mit `Refer-To: cid:…`,
  `Content-Type: application/x-cisco-remotecc-request+xml`, darin `<softkeyevent>IDivert</softkeyevent>` und die
  `dialogid` aus der Meldung (aus Sicht des Telefons: `localtag` = remote-tag, `remotetag` = local-tag). Danach wartet es
  auf die Anlage; die gewählten Ziffern danach (22) waren ein neuer Anruf. Die Anlage müsste den REFER annehmen und das
  Gespräch per AMI zum Postfach schicken, oder die Softkey-Datei lässt die Taste weg.
- Während eines Gesprächs sind die Einstellungen am 8845 ausgegraut (TFTP-Server usw. erst nach dem Auflegen änderbar).
- „Anruf“ ist der normale Softkey für einen neuen Anruf auf der Leitung.
- Neustart des Telefons aus der Anlage: `kamcmd tm.t_uac_start NOTIFY <Contact> . . "<From/To/Event: service-control …>" "<action=restart…>"`
  über die bestehende Verbindung von Kamailio geht (16.12.). Direkt geht es nicht, das 8845 öffnet keinen eigenen TCP-Port.

Möglicher Weg für die Anlage: Kamailio leitet `SUBSCRIBE Event: dialog` der Tischtelefone an telrise weiter (wie heute die
Anmeldemeldungen an Port 5074). telrise kennt über AMI (`halten.py`) jedes Gespräch einer Nummer: klingelt, verbunden,
gehalten, mit Call-ID und Tags des Zweigs Asterisk ↔ Gerät, und schickt die NOTIFYs im Format oben über Kamailio
(Record-Route des Abos). „Forts.“ ergibt dann ein INVITE mit Replaces auf den Zweig des haltenden Geräts. Das nimmt
Asterisk schon heute an (Übernehmen App ↔ App). Zu prüfen: Kamailio lässt das INVITE an `<anrufer>` mit Replaces nicht
nach draußen laufen (heute: Replaces nur auf Gespräche derselben Nummer), Aufschalten weglassen oder per ConfBridge, iDivert per AMI oder weglassen.

## ATA192 und 6901 (16.12. abends, begonnen)

Beide laufen mit der Firmware für CUCM/CME (ATA190-1.2.2, SIP6901 9.3.1) und holen eine `cnf.xml` wie das 8845. Die
Dateien der CME (`flash:/its/…`) passen als Vorlage: Server, Port 5062, Leitung (Nummer, Anmeldename, Kennwort), Voicemail
`*98` ersetzt, Telefonbuch- und Dienste-URLs geleert. Ersetzen nur innerhalb `<sipLines>`, `<name>` steht auch bei NTP,
Diensten und Sprachen.

- ATA192: jeder Port ein eigenes Gerät, `ATA<MAC>` und für Port 2 `ATA<MAC ohne die ersten zwei Ziffern>01`, je eigene
  Anmeldung (kein gemeinsamer Anmeldename wie bei den Leitungen des 8845). Holt per TFTP (nicht HTTP 6970),
  `CTLSEP…tlv` fehlt ohne Folgen, `SIP_Germany/g3-tones.xml` hatte auch die CME nicht (Töne amerikanisch). Beide Ports angemeldet
  über UDP 5062 (`LABata1` 22, `LABata2` 23), Nachrichtenanzeige geschickt. Gespräche noch nicht geprüft.
- ATA192, Gespräche (17.12.), nach Umstecken an 192.168.10.81:
  - Ohne Wählplan schickt der ATA das INVITE nach der ersten Ziffer (`sip:2@…`) und will den Rest per KPML
    nachliefern (CME kann das, die Anlage nicht: 404, Besetztton). Abhilfe: `dialplan.xml` (`2.`, `3.`, `110`, `112`
    sofort, sonst 3 s) und `<kpml>0</kpml>`. Erst nach vollständigem Neustart (Leitungen wieder da) abheben.
  - ATA → 21: Ton in beide Richtungen.
  - 8845 → 22: Ton nur einseitig. Der ATA sagt PCMU zu (seine Liste `0 2 8 18`), sendet aber den ersten Codec aus
    dem Angebot, den er kann (Angebot der Anlage `9 8 0` → PCMA). `preferredCodec` in der Datei und „Preferred Codec“
    in seiner Weboberfläche ändern daran nichts. Abhilfe: Asterisk bietet den Geräten `g722,ulaw,alaw` an
    (`asterisk/etc-anlage/pjsip.conf`); danach Ton in beide Richtungen.
  - `*43` kommt als `INVITE sip:x-cisco-serviceuri-abbrdial-43@…` (Cisco-Kurzwahl) → 404. Kamailio (`FROM_APP`, nur
    `WITH_ASTERISK`) übersetzt das bei INVITEs angemeldeter Geräte zurück in `*<Ziffern>`; `*43` am ATA geht (17.12.).
- 6901: Datei liegt bereit (`LAB6901`, 23, Shared Line mit ATA-Port 2). Ohne Display nur per DHCP-Option 150 umzustellen,
  noch nicht gemacht.
- Testaufbau: Der Prüfstand läuft auf dem Rechner der Testanlage nur als TFTP/HTTP-Server (`~/cisco`, als root wegen
  Port 69), das 8845 hat dort seinen alternativen TFTP-Server.

## Offen
1. Mehrere Leitungen: ein Anmeldename für mehrere Nummern in Kamailio (und telrise: Gerät mit Leitungen).
2. Shared Line: dialog-NOTIFYs aus der Anlage liefern (Weg oben), „Forts.“ gegen Asterisk prüfen, Aufschalten entscheiden.
3. Softkeys mit remotecc (Konferenz, Parken): nachbauen, durch eigene Softkey-Datei ersetzen oder weglassen.
4. Sprache Deutsch ohne CME-Locale-Installer, Firmware-Ablage, HTTPS-Bereitstellung mit eigener ITL (Kennwort nicht im Klartext).
5. Gespräche intern zwischen 8845 und App, Weiterleiten/Verbinden am 8845, DTMF im Ansagemenü.

## Deutsche Töne (`g3-tones.xml`, 17.12.)

ATA und 8845 fragen bei jedem Start nach `SIP_Germany/g3-tones.xml` (ATA per TFTP, 8845 per HTTP). Die CME hat die Datei
nicht, das ATA lief deshalb mit amerikanischen Tönen. Neu: `tools/cisco/SIP_Germany/g3-tones.xml`, 425 Hz für
`idial`/`odial` (dauernd), `ringing` (1 s an, 4 s aus), `busy` (480/480 ms), `reorder` (240/240 ms).
- Koeffizienten je Frequenz: `c = 32768·cos(2π·f/8000)`, `i = −A·sin(2π·f/8000)`, `A = 2873` bei −19 dBm (trifft die
  US-Werte 350/440 Hz der Cisco-Datei genau), `t` in ms, `65535` = dauernd, `d` = Zahl der Frequenzen (`d="1"` geht).
- Am ATA geholt und gehört (17.12.): klingt richtig. Gilt am ATA nur das Gebietsschema von Port 1 (Cisco). Anklopfton
  fehlt (Name im Format unbekannt). Am 8845 noch nicht geprüft.

## 6901 und Uhrzeit (17.12.)

- Zweites 6901 (`SEPE840400D4BEE`, `LAB6901b`, 22, Shared Line mit ATA-Port 1). Fragte nach `SIP6901.9-3-1-SR3-1.loads`
  und meldete sich ohne die Firmware nicht an. Die drei Dateien (`.loads`, `APP6901SIP…zz.sgn`, `KNL6901SIP…zz.sgn`)
  liegen auf der CME (`tftp-server … /its/firmware/SIP6901.9-3-1-SR3-1/`), per TFTP geholt und auf den Prüfstand gelegt;
  danach Firmware-Update und Anmeldung. Die deutsche Sprachdatei `SIP_German_Germany/rtl-sccp.jar` fehlt (ohne Display egal).
- Das 6901 schickt UDP von Port 1024, hört aber auf 5060 (Via/Contact). Kamailio merkt sich bei der Anmeldung die
  Absenderadresse und schickte eingehende Anrufe an 1024: kein Klingeln, nur das ATA klingelte. Abhilfe:
  `<transportLayerProtocol>1</transportLayerProtocol>` (TCP wie das 8845, `2` = UDP). Danach klingeln 6901 und ATA,
  Ton in beide Richtungen; 6901 → 21 ging schon über UDP.
- Das 6901 schickt außerhalb eines Dialogs REFER mit der MAC als From (`e840400d4bee`); Kamailio lehnt das mit 403 ab
  („gehört nicht zu“). Zweck noch nicht untersucht.
  Ohne Folge: Halten und Übernehmen auf der Shared Line 22 (6901 ↔ analoges Telefon am ATA-Port 1) gingen in beide
  Richtungen (17.12., Test des Nutzers).
- Uhrzeit: In den cnf steht NTP `0.0.0.0`. Die Telefone stellen die Uhr nach dem `Date` der Antwort auf REGISTER, das
  die CME schickt, Kamailio bisher nicht (8845 zeigte 2:26). Kamailio setzt `Date` jetzt in `route[REGISTER]` (nur
  `WITH_ASTERISK`); danach stimmte die Uhr am 8845. NTP gäbe es auf der CME (192.168.20.4), nicht am Gateway.
- Das erste 6901 (`SEP108CCF75E087`, `LAB6901`, 23) ist aus dem Test genommen (Gerät und cnf gelöscht, 17.12.); die 23 hat nur noch ATA-Port 2. Klingeltöne und Hintergründe (`RingList.xml`, `CTU24.raw`, `Desktops/800x480x24/`) von der CME auf den Prüfstand gelegt, das 8845 zeigt sie an.

