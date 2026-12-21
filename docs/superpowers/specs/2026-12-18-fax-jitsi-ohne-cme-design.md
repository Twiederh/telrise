# Fax und Jitsi in der Anlage ohne CME – Entwurf

Stand 18.12. Teil des Umstiegs von der CME (`docs/superpowers/plans/2026-12-17-umstieg-ohne-cme.md`, Abschnitt 6, Punkte 2 und 4).

## Absicht

Die CME soll ganz wegfallen. Zwei Dienste, die heute an der CME hängen, gibt es in der Anlage ohne CME (`ANLAGE=asterisk`) noch nicht: Fax (Empfang als PDF per Mail, Senden aus der Weboberfläche) und Konferenzen in Jitsi über Jigasi. Beide sollen in der Anlage so weiterlaufen wie heute. Webex bleibt draußen.

## Ziele

- **Fax:** Faxnummern in der Anlage anlegen (Nummer, Name, Mailadresse). Ein Fax an eine Rufnummer, deren Ziel eine Faxnummer ist, kommt als PDF per Mail und steht in der Weboberfläche (Administrator und Benutzerseite, wie heute). Faxe senden aus der Weboberfläche (PDF hochladen, Ziel, Absender = eine Faxnummer), Ergebnis in der Liste „Gesendet“.
- **Jitsi:** Tab „Jitsi“ in der Anlage mit denselben Fähigkeiten wie heute: Jigasi per SSH einrichten, Räume (Nummer → Raum), Wartemusik und Warteraum, Benachrichtigung bei Gästen in der Lobby (Apps und Mail), G.722 für Jigasi, Prosody-Hilfen. Anrufe an einen Raum laufen Asterisk → Kamailio → Jigasi.
- Faxnummern und Jitsi-Räume sind **Ziele einer Rufnummer** (von draußen) und intern per Nummer erreichbar. Jitsi-Räume sind außerdem **Aktion im Ansagemenü** (wie Konferenzräume).
- **Jigasi wählt nur intern:** „Telefon einladen“ in Jitsi erreicht nur Anschlüsse und Gruppen der Anlage, nie eine Nummer draußen, nie 110/112, `*98`, `*8`, `*43`, Menüs oder Räume.

## Keine Ziele

- Webex Calling.
- Übernahme von Faxen, Räumen oder Einstellungen aus dem CME-Stack (neu anlegen).
- Warteschlange (+…892821): eigenes Thema.
- Jigasi wählt nach draußen.

## Darf nicht passieren

- Ein Weg nach draußen über Jigasi oder über den Fax-Versand an den Rechten der Leitungen vorbei (Grenzen, Ausland nur mit Freigabe, keine Sondernummern).
- Ein Fax wird aufgezeichnet oder hört vor dem Empfang die Aufzeichnungs-Ansage (die Ansage stört das Fax-Handshake, die Aufnahme ist wertlos und enthält Inhalt, der nicht in die Aufzeichnung gehört).
- Im CME-Betrieb ändert sich etwas: `kamailio.cfg` mit `ANLAGE=cme` bleibt Zeichen für Zeichen gleich (`tests/test_kamailio_cfg.py`, `tests/daten/kamailio-vorher.cfg`), ebenso `extensions_cme.conf`, Dial-Peers und Tab Jitsi mit CME.

## Wie es heute ist

- **Fax (CME):** `vmapps.py` verwaltet Faxnummern im DB-Dokument `telrise-apps` (`fax`: Nummer, Name, Mail) und schreibt `[telrise-numbers]` mit `Goto(telrise-fax,s,1)`. Asterisk (`asterisk/etc/extensions.conf`, Kontexte `telrise-fax`, `telrise-faxout`) empfängt mit `ReceiveFax` und ruft `fax-mail.py` (PDF, JSON für die Weboberfläche, Mail). Senden: telrise rechnet das PDF mit Ghostscript in ein TIFF und ruft per AMI `Originate` über `PJSIP/<ziel>@cme` an; das Ergebnis schreibt der Wählplan nach `<id>.result`. Die Benutzerseite (`portal.py`) prüft je Fax, ob die Nummer dem Benutzer gehört (`chk_fax_in`, `chk_fax_out`, `chk_fax_send`). Die CME stellt nur die Rufnummer +…296 an Asterisk durch (Dial-Peer 8100).
- **Jitsi (CME):** `jitsi.py` (Tab Jitsi) richtet Jigasi per SSH ein, schreibt die Datei `conferences` (htable `conf` in Kamailio: Nummer → Raum, `@ip` Jigasi) und Dial-Peers an der CME. Kamailio `route CONF` (UDP `CONF_PORT` 5068): von der CME-IP → `TO_CONFWAIT` (Asterisk, Kontext `telrise-confwait` aus `jitsi.confwait_dialplan`), von Asterisk mit `X-Telrise-Room` → `TO_JIGASI`, von Jigasi → hinaus an die CME.
- **Anlage:** `telrise.py` lädt mit `ANLAGE=asterisk` nur `anlage_asterisk.register`, weder `vmapps` noch `jitsi`. Das Asterisk-Image enthält `fax-mail.py` und `res_fax_spandsp`, die `modules.conf` der Anlage lädt die Fax-Module aber nicht. Rufnummern zeigen über `ziel` auf eine interne Nummer (Anschluss, Gruppe, Menü, Raum, `waehlplan.py` Kontext `herein`). Port 5068 ist im Anlagen-Stack und in der Installation schon veröffentlicht.

## Ansätze

1. **Fax über Kamailio** (Kamailio nimmt Fax-Anrufe an und reicht sie an einen Fax-Dienst): verworfen. Leitungen enden in der Anlage bei Asterisk, Kamailio liegt nicht auf dem Weg; Asterisk kann Fax schon.
2. **Fax und Jitsi in Asterisk der Anlage, Jitsi über den vorhandenen Kamailio-Weg** (gewählt): Fax ist ein weiteres Ziel im Wählplan der Anlage; Jitsi nutzt `route CONF` (Asterisk → Kamailio → Jigasi) wie heute, nur der Rückweg von Jigasi geht an Asterisk statt an die CME. Wiederverwendung von `fax-mail.py`, `telrise-fax`/`telrise-faxout`, `jitsi.py`.
3. **Asterisk wählt Jigasi direkt an** (ohne Kamailio): verworfen. Kamailio setzt `Jitsi-Conference-Room`, macht die Medien über rtpengine und kennt Jigasi über die htable `conf`; das alles nachzubauen bringt nichts. Der Nutzer will den Weg über Kamailio.

## Entwurf

### Fax

- **Daten:** Faxnummern in der Anlage (Tabelle oder DB-Dokument, Wahl des Bauenden; nach dem Muster der Konferenzräume eine Tabelle mit DB-Version). Felder wie heute: Nummer, Name, Mail. **Nummer Pflicht, 2–5 Ziffern, frei unter Anschlüssen, Gruppen, Menüs, Räumen, Jitsi-Räumen** (wie bei Konferenzräumen). Löschen oder Nummer ändern, solange eine Rufnummer darauf zeigt: „Wird noch benutzt: …“.
- **Empfang:** `waehlplan.py` erzeugt je Faxnummer eine Zeile in `[von-geraet]` (intern) und lässt Rufnummern mit diesem Ziel darauf springen. Der Kontext setzt `FAXMAIL`, `FAXNAME`, `FAXNUM` und springt in einen festen Empfangskontext (aus `telrise-fax` übernommen, in `asterisk/etc-anlage/extensions.conf`). Mail über `fax-mail.py` mit dem SMTP-Zugang der Anlage.
- **Keine Ansage, keine Aufzeichnung:** Rufnummern mit Ziel Fax überspringen Aufzeichnungs-Ansage und MixMonitor (`[aufzeichnen]`), auch auf aufgezeichneten Leitungen. Fax-Versand wird nie aufgezeichnet.
- **Senden:** aus der Weboberfläche wie heute (PDF → TIFF mit Ghostscript, AMI `Originate`). Der Anruf geht **mit den Rechten der Faxnummer** über `[raus]`: Absender = eine im Tab festgelegte Rufnummer (Feld „abgehend“ wie bei Anschlüssen), dieselben Grenzen und Freigaben wie ein Anschluss (Minuten, gleichzeitige Gespräche, Ausland nur mit Freigabe, Sondernummern gesperrt), nie 110/112. Ohne „abgehend“ kein Versand (400 mit klarer Meldung).
- **T.38:** (*überholt 19.12., Max: Standard an, Rückfall auf G.711*) je Leitung einschaltbar (Standard aus); ohne T.38 Fax über G.711 (alaw). *Eigene Entscheidung:* Standard aus, weil nur Deutsche Giganetz T.38 bekannt ist und eine falsche Aushandlung Faxe scheitern lässt.
- **Module:** `res_fax`, `res_fax_spandsp` in `asterisk/etc-anlage/modules.conf`; `los.sh` findet fehlende Module im Protokoll.
- **Absender beim Senden wie heute** (`portal.py`, `senders`): eine Faxnummer **oder** eine eigene Anschlussnummer des Benutzers. Mit einer Anschlussnummer gelten die Rechte dieses Anschlusses (`[abgehend]`: Standort, Leitung, Grenzen), mit einer Faxnummer deren Rechte wie oben. `chk_fax_send` prüft beide Fälle; F2/F3 decken beide ab. *Eigene Entscheidung nach „wie heute“.*
- **Benutzerseite:** Faxe der eigenen Faxnummern lesen, löschen, senden, wie heute. Zuordnung Benutzer ↔ Faxnummer *(Wahl des Bauenden, Vorschlag: Faxnummer hat eine Liste von Anschlüssen, deren Benutzer sie sehen; heute ist es die Nummer selbst, die in der Anlage kein Anschluss ist).*
- **Oberfläche:** eigener **Tab „Fax“** (Vorgabe des Nutzers: inhaltlich abgegrenzte Tabs statt Karten): Faxnummern, Empfangen, Gesendet, Senden.
- **Modul „fax“** in `modul.py` (ohne Container, Standard an; aus: Wählplan ohne Faxziele, Daten bleiben, benutzt eine Rufnummer es: „Wird noch benutzt“).

### Jitsi

- **Tab „Jitsi“** in der Anlage mit dem vorhandenen `jitsi.py`; was nur die CME betrifft (Dial-Peers, `cme_lines`, `voice class uri JITSI`) fällt mit `ANLAGE=asterisk` weg.
- **Räume:** Nummer (Pflicht, 2–5 Ziffern, gemeinsamer Nummernraum wie oben), Raum, Name, Benachrichtigen. Ziel einer Rufnummer, intern per Nummer, Aktion „Jitsi-Raum“ im Ansagemenü (wie „Konferenzraum“, Spracherkennung wie bei den anderen Zielen). Benutzt eine Rufnummer oder ein Menü den Raum: „Wird noch benutzt“.
- **Weg hin:** Wählplan der Anlage → Warteraum (`confwait_dialplan`, in die Anlage eingebunden) → `Dial(PJSIP/kamailio/sip:conf@HOST_IP:CONF_PORT)` mit `X-Telrise-Room` → Kamailio `route CONF` (Zweig „Asterisk mit X-Telrise-Room“, gibt es schon) → `TO_JIGASI`. Der Zweig „von der CME-IP“ kommt mit `WITH_ASTERISK` nicht vor.
- **Weg zurück (Jigasi wählt hinaus), nur `WITH_ASTERISK`:** Kamailio schickt den Anruf an Asterisk an eine feste Adresse (Muster wie `sip:adresse@…` bei Adressen, Ziel in einer eigenen Kopfzeile, nur Ziffern, Kopfzeilen von Jigasi vorher entfernt). Asterisk springt in einen eigenen Kontext, der **nur Zeilen für Anschlüsse und Gruppen** enthält, dahinter `Hangup` (Muster wie `[von-adresse]`). Kein Weg nach draußen, keine Rechte eines Anschlusses (`[anrufer]` ordnet kein Gerät zu), kein REFER aus diesem Gespräch heraus.
- **Aufzeichnung:** wie bei Konferenzräumen (Ablauf R9). Kommt ein Anruf über eine aufgezeichnete Leitung in einen Jitsi-Raum, läuft die Aufzeichnungs-Ansage wie bei jedem Anruf auf dieser Leitung, die Aufnahme der Leitung endet aber vor dem Raum (`StopMixMonitor`, `UserEvent AufnahmeRaum`, `aufnahme.py` schließt die Datei ab). Die Jitsi-Konferenz wird nie aufgezeichnet. *Eigene Entscheidung nach dem Vorbild der Konferenzräume.*
- **Adressen:** Jitsi-Räume sind wie Konferenzräume über Adressen von draußen erreichbar (`[von-adresse]`, `von_adresse()` um Jitsi-Räume ergänzen, D-Ablauf mit gefälschten Kopfzeilen). Faxnummern nicht (Fax über eine SIP-Adresse ergibt keinen Sinn); ein Alias auf eine Faxnummer wird abgelehnt. *Eigene Entscheidung.*
- **Lobby und Warteraum-Hook:** `/hooks/jitsi/lobby` und `/hooks/jitsi/confwait` wie heute; in der Installation läuft der Hook über Traefik nur aus den Verwaltungsnetzen, der Jitsi-Server muss darin liegen (Hinweis im Tab, wenn nicht prüfbar: im Bericht).
- **Modul „jitsi“** in `modul.py` (ohne Container, Standard an).
- **Mit CME:** `kamailio.cfg` ändert sich nur innerhalb `#!ifdef WITH_ASTERISK`; Tab Jitsi mit CME unverändert.

### Tests

- `tests/run.sh`: Wählplan (Faxziele, Rufnummer → Fax ohne Ansage/Aufzeichnung, Jitsi-Räume, Kontext für Jigasi nur intern), Kamailio-Ausgabe mit CME gleich, Prüfung der Eingaben, Rechte der Benutzerseite.
- Testanlage, neue Abläufe:
  - **F1** Fax vom simulierten Amt an eine Rufnummer mit Ziel Fax: PDF und JSON da, Mail versucht, keine Ansage, keine Aufnahme (auch auf aufgezeichneter Leitung).
  - **F2** Fax senden an das Amt: Ergebnis SUCCESS, Absendernummer richtig.
  - **F3** Fax senden an eine Auslands- oder Sondernummer ohne Freigabe: abgelehnt, nichts beim Amt.
  - **J1** Anruf vom Amt an einen Jitsi-Raum: Jigasi-Attrappe bekommt INVITE mit `Jitsi-Conference-Room`, Ton beidseitig.
  - **J2** Warteraum: Attrappe lehnt ab, Anrufer hört Ansage, Hook kommt bei telrise an, zweiter Versuch klappt.
  - **J3** Attrappe wählt einen Anschluss: Gerät klingelt.
  - **J4** Attrappe wählt eine Nummer draußen, 110, `*98`, einen Menü- oder Raum-Nummer: nichts beim Amt, kein Gerät klingelt.
  - **J6** Anruf über eine aufgezeichnete Leitung in einen Jitsi-Raum: Ansage, Aufnahme endet vor dem Raum (wie R9).
  - **J7** Adresse von draußen (Gegenstelle) an einen Jitsi-Raum: Attrappe bekommt den Anruf; Alias auf eine Faxnummer abgelehnt.
  - **J5** gefälschte Kopfzeilen (`X-Telrise-Room` von einem Gerät oder von draußen) wirkungslos.
- Voller Lauf plus `OHNE_EXT=1` und `OHNE_STANDORTE=1` grün.

## Dem Bauenden überlassen

Tabelle oder Dokument und DB-Version; Namen der Kontexte, Kopfzeilen und Routen; wie die Jigasi-Attrappe gebaut ist; wie T.38 je Leitung in `pjsip` landet; Aufteilung von `jitsi.py`/`vmapps.py` in gemeinsamen Kern und Teile je Betriebsart (Muster `menue.py`, `konferenz.py`); Prüfung, ob der Jitsi-Server in den Verwaltungsnetzen liegt.

## Offen nach der Umsetzung (nicht Teil dieses Entwurfs)

Echter Jitsi-Server gegen die Anlage, echtes Fax über eine echte Leitung (Deutsche Giganetz mit T.38, sipgate mit G.711).
