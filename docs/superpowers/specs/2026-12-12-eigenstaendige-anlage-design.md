# Entwurf: telrise als eigenständige Telefonanlage

Stand 12.12.2026. Status: freigegeben am 12.12.2026. Baut auf dem Konzept „Einrichtung und Anlagen-Unabhängigkeit“ (29.11.) auf und ersetzt dessen Fahrplan ab Phase 2.

Mit **[Festlegung]** markierte Punkte sind Vorschläge aus diesem Entwurf, keine Vorgaben von Max.

## 1. Ziel und Zweck

telrise wird eine vollständige Kommunikationslösung für kleine Installationen, die Max selbst betreut. Sie läuft eigenständig oder an einer vorhandenen Anlage (Fritz!Box, SIP-TK-Anlage, Cisco CME). Installation und Betrieb sollen einfach sein.

**Ziele**
- Betrieb nur mit Softphones, mit DECT (Gigaset N610 IP PRO o. ä.), mit SIP-Telefonen und/oder mit Anbindung an eine Anlage
- Module in der Verwaltung anhaken: Voicemail, IVR, Konferenzen, Telefonbuch, Aufzeichnung, Jitsi
- alles in Docker, Installation per Skript von GitHub
- verteilt möglich: Zentrale in der Cloud, vor Ort nur ein Proxy
- redundant möglich: zwei Zentralen
- verschlüsselte Verbindungen zwischen den Komponenten und zu den Clients
- Max' heutige Installation mit CME läuft während des ganzen Umbaus weiter

**Nicht-Ziele**
- öffentliches Produkt mit App Store und Support für Fremde (der Weg dahin soll offen bleiben)
- mehrere Kunden in einer Installation: jede Installation ist getrennt
- Cisco-Telefone ohne CME
- Gespräche, die einen Serverausfall überleben

**Woran es scheitern würde**
- Für den Alltag ist die Kommandozeile nötig.
- Eine Installation ohne Redundanz wird durch die Redundanz komplizierter.
- Die CME-Installation verliert Funktionen, die heute gehen.

## 2. Verglichene Ansätze

**Telefonie-Kern**

| Ansatz | Dafür | Dagegen |
|---|---|---|
| **Kamailio vorn, Asterisk als Anlage (gewählt)** | Beides ist im Einsatz, Apps und Push bleiben | Asterisk-Wählplan muss telrise erzeugen |
| Fertige Anlage, z. B. FreePBX | Bringt Gruppen, IVR, Trunks mit | Zweite Verwaltung neben telrise |
| Nur Kamailio | Schlank | Keine Codec-Umrechnung, kein IVR, keine Voicemail |

**Betrieb der Container**

| Ansatz | Dafür | Dagegen |
|---|---|---|
| **Docker Compose je Server mit eigenem Agent (gewählt)** | Auf einem Server so einfach wie heute | Umschaltung müssen wir selbst bauen |
| Docker Swarm | Startet Dienste auf anderen Knoten neu | Braucht drei Manager, repliziert keine Daten, Ingress-Netz verfälscht die Absender bei SIP/RTP, `cpu_shares` fehlt |
| Kubernetes (k3s) | Verbreitet | Zu viel Betrieb für kleine Installationen |

Max hatte Swarm vorgeschlagen und mit der Freigabe dieses Dokuments Docker Compose zugestimmt.

## 3. Aufbau

```
 Provider (SIP)    Apps (TLS, SRTP, Push)    Browser
        \                 |                  /
 ┌────────────────── ZENTRALE ───────────────────────┐
 │ Kamailio + rtpengine   Anmeldung, Medien, Schutz  │
 │ Asterisk               Anlage: Wählplan, Leitungen│
 │ telrise                Verwaltung, Rufnummern     │
 │ Traefik, Zertifikate, Dienste-Agent               │
 │ Module                                            │
 └──────────────┬────────────────────┬───────────────┘
           WireGuard             WireGuard
       ┌────────┴────────┐    ┌──────┴──────────┐
       │ STANDORT-PROXY  │    │ 2. ZENTRALE     │
       │ Kamailio +      │    │ (Reserve)       │
       │ rtpengine       │    └─────────────────┘
       └──┬─────┬─────┬──┘
     Gigaset  SIP-   Fritz!Box / TK-Anlage / CME
              Telefone

 Bei Max: zentraler Push-Dienst  ←HTTPS─ jede Zentrale
```

| Betriebsart | Zentrale | Standort-Proxy |
|---|---|---|
| Lokal | im LAN | keiner, Telefone melden sich direkt an der Zentrale an |
| Cloud | virtueller Server | einer je Standort |
| Redundant | zwei, aktiv und Reserve | dient als dritte Stimme |

Zentrale und Standort-Proxy nutzen dieselben Images für Kamailio und rtpengine, nur mit anderer Konfiguration.

## 4. Telefonie

### 4.1 Aufgabenteilung
- **Kamailio:** Anmeldung aller Geräte, Klingeln aller Geräte einer Nummer, Push, TLS, Sperren von Angreifern, direkte SIP-Adressen nach draußen.
- **rtpengine:** Medien, SRTP zu den Clients.
- **Asterisk:** Verbindet je zwei Gesprächsseiten. Zuständig für Leitungen zum Provider, Wählplan, Gruppen, IVR, Voicemail, Konferenzen, Codec-Umrechnung.

Jeder Anruf läuft über Asterisk, auch intern. So funktionieren Halten, Übernehmen und Aufzeichnung immer gleich.

### 4.2 Shared Line ohne CME
Am 12.12.2026 mit iPad, Mac und Gigaset erprobt, siehe `2026-12-12-versuch-ohne-cme-bericht.md`.

1. Asterisk schickt den Anruf an die Nummer in Kamailio. Kamailio klingelt alle Geräte und weckt die Apps.
2. Hält ein Gerät, erfährt telrise es von Asterisk (AMI: Hold, Unhold, Hangup), für alle Geräte auf demselben Weg. Die Meldung der App über `/client/v1/held` sagt nur noch, welches Gerät hält.
3. Die übrigen Apps bekommen die Mitteilung „Übernehmen“ wie heute, aber erst, wenn das Gespräch einige Sekunden gehalten ist. Sonst löst Makeln eine Flut aus.
4. Die übernehmende App schickt ein INVITE mit `Replaces`, Asterisk tauscht die Gesprächsseite aus.
5. Das Gigaset klingelt mit. Gehaltene Gespräche holt es mit `*8`. Der Wählplan nimmt das zuletzt gehaltene Gespräch der Nummer.

Dabei gilt:
- **Reihenfolge der Tags:** Asterisk erwartet sein eigenes Tag als `to-tag`, die CME umgekehrt. Der Treiber liefert die Tags in der Mitteilung passend, die Apps bleiben unverändert.
- **Nur die eigene Nummer darf übernehmen.** Asterisk prüft das nicht. Kamailio prüft deshalb jedes `Replaces`, im INVITE und im `Refer-To` eines REFER, gegen die Nummer des angemeldeten Geräts. Noch nicht erprobt.
- **Identität der Geräte:** nur aus dem geprüften From. `P-Asserted-Identity` und `Remote-Party-ID` der Geräte entfernt Kamailio, Asterisk läuft mit `trust_id_inbound=no`. Sonst holt sich eine fremde Nummer mit `*8` das Gespräch.
- **Freizeichen:** Kamailio unterdrückt das 180 bei mehreren Geräten nur beim Treiber CME. Sonst hört der Anrufer nichts.
- **Asterisk-Konfiguration:** `res_pjsip_refer` laden, Wartemusik installieren, das ab Werk belegte `*8` in `features.conf` verlegen.
- **Verbinden durch Auflegen** (Gigaset) nur, wenn mindestens eine Seite intern ist.

### 4.3 Treiber für Leitungen und Anlagen

| Treiber | Verhalten |
|---|---|
| Provider | Asterisk meldet sich beim Anbieter an |
| Fritz!Box | Asterisk meldet sich als IP-Telefon an, eines je Rufnummer |
| SIP-TK-Anlage | Anmeldung als Endgerät oder Trunk mit fester IP |
| Cisco CME | Wie heute: Die CME bleibt die Anlage, telrise verwaltet sie per SSH |

Bei den ersten drei Treibern ist Asterisk die Anlage. Mehrere davon können gleichzeitig aktiv sein, die Amtswahl richtet sich nach Regeln je Rufnummer. Der CME-Treiber schließt sie aus. **[Festlegung]**

Die Schnittstelle eines Treibers: Nummern und Geräte auflisten, Gerätekonto anlegen und löschen, Nummer anrufen, gehaltene Gespräche melden, Übernahmeziel nennen, Ziele für Module setzen. telrise blendet Tabs aus, die der aktive Treiber nicht unterstützt (z. B. Firmware, Dial-Peers).

### 4.4 Rufnummern
- Eine Rufnummer ist E.164 oder intern und zeigt auf einen Benutzer, eine Gruppe oder ein Modul.
- Ein Benutzer hat eine interne Nummer, beliebig viele externe und beliebig viele Geräte.
- Je Benutzer ist festgelegt, welche externe Nummer abgehend erscheint.
- Notrufe (110, 112) gehen immer über eine Leitung am Standort des Geräts, wenn es dort eine gibt. Je Standort ist eine Notrufleitung Pflicht, die Statusseite warnt, wenn sie fehlt. **[Festlegung]**

### 4.5 Standort-Proxy
- Telefone vor Ort melden sich bei ihm an, er reicht die Anmeldung durch den Tunnel weiter.
- Eine Fritz!Box oder TK-Anlage vor Ort erreicht Asterisk über ihn.
- Fällt die Internetverbindung aus, können sich die Geräte am Standort weiter untereinander anrufen. Externe Anrufe ohne Zentrale sind nicht vorgesehen, mit einer Ausnahme: 110 und 112 gibt der Standort-Proxy direkt an die Fritz!Box oder TK-Anlage vor Ort, wenn es eine gibt. Gibt es keine, weist der Assistent darauf hin, dass bei Internetausfall kein Notruf möglich ist. **[Festlegung]** (Empfehlung, bei der Freigabe nicht ausdrücklich bestätigt.)

## 5. Daten

- **Konfiguration:** eine SQLite-Datenbank in telrise ersetzt die heutigen rund 15 JSON-Dateien. Nur telrise schreibt. Daraus erzeugt telrise die Dateien für Kamailio und Asterisk, wie heute schon `sip-aliases` und den Wählplan. **[Festlegung]**
- **CME-Treiber:** Nummern und Geräte kommen weiter aus der Router-Konfiguration, nicht aus der Datenbank.
- **Große Dateien:** Voicemails, Aufzeichnungen und Ansagen bleiben als Dateien in Volumes.
- **Umstieg:** Beim ersten Start übernimmt telrise die JSON-Dateien und lässt sie als Sicherung liegen.
- **Zugangsdaten** von Providern liegen verschlüsselt in der Datenbank, der Schlüssel als Datei außerhalb des Backups.

## 6. Dienste und Module

Ein **Dienste-Agent** läuft auf jedem Server. Nur er hat Zugriff auf Docker. telrise kann ihm ausschließlich sagen: Modul an, Modul aus, Dienst neu starten, Status, Protokoll, Update auf Version X, zurück zur vorigen Version. Beliebige Docker-Befehle nimmt er nicht an.

| Modul | Container | Bemerkung |
|---|---|---|
| Voicemail | keiner, in Asterisk | Haken schaltet Wählplan und Tab |
| IVR | keiner, in Asterisk | |
| Konferenzen | keiner, in Asterisk | ConfBridge, ohne Video |
| Telefonbuch | keiner, in telrise | |
| Aufzeichnung | `recorder` nur mit CME, sonst Asterisk | |
| Transkription | `whisper` | eigener Haken, braucht viel Rechenleistung |
| Jitsi | `web`, `prosody`, `jicofo`, `jvb`, `jigasi` | offizielle Images; Jigasi mit eigener `libjng722` |

Jedes Modul zeigt vor dem Einschalten, was es braucht (Speicher, Ports, DNS). Images werden über feste Versionen bezogen, nicht über `latest`. Vor jedem Update legt der Agent eine Sicherung an.

Portainer wird für neue Installationen nicht gebraucht. Max' Anlage bleibt bis zum Umstieg im Portainer-Stack.

**Ports** (eigenständiger Betrieb) **[Festlegung]**

| Port | Dienst | von außen |
|---|---|---|
| TCP 80, 443 | Traefik | ja |
| TLS 5061 | Kamailio, Apps und SIP-Adressen | ja |
| UDP/TCP 5060 | Kamailio, Telefone | nur LAN bzw. Tunnel |
| UDP 5080 | Asterisk | nein |
| UDP 40000–40199 | rtpengine | ja |
| UDP 40200–40399 | Asterisk-Medien | nur für den Provider |
| UDP 10000 | Jitsi-Videobridge | ja, nur mit Jitsi |
| UDP 51820 | WireGuard | ja, nur verteilt oder redundant |

Asterisk belegt heute UDP 10000–10049 und 5060. Beides muss für Jitsi und Kamailio frei werden.

## 7. Web, Zertifikate, Verschlüsselung

- **Traefik** ist der Web-Proxy. Nach außen ist nur `/client/v1/` offen. Die Verwaltung ist aus LAN und Tunnel erreichbar, in der Cloud zusätzlich von außen, dann nur mit OIDC oder zweitem Faktor. **[Festlegung]**
- **Zertifikate** holt nur `acme.py` mit lego: per HTTP bei erreichbarem Port 80, sonst per DNS (All-Inkl, DuckDNS, IPv64 u. a.). Es verteilt sie an Traefik, Kamailio und Jitsi. Traefik holt selbst keine.
- **Name:** eigene Domain empfohlen. DuckDNS und IPv64 reichen für Apps und Verwaltung.

| Strecke | Verschlüsselung |
|---|---|
| Apps ↔ Zentrale | TLS und verpflichtendes SRTP, HTTPS |
| Zentrale ↔ Standort-Proxy, Zentrale ↔ Reserve | WireGuard |
| Telefone ↔ Standort-Proxy | TLS/SRTP, wenn das Gerät es kann, sonst nur im LAN erlaubt |
| Provider | TLS/SRTP, wenn der Anbieter es kann; die Statusseite zeigt den Zustand |
| Zentrale ↔ Push-Dienst | HTTPS mit Schlüssel je Installation |

## 8. Push-Dienst bei Max

Alle Installationen nutzen dieselbe App, deshalb bleibt der Apple-Schlüssel allein bei Max.

- Der vorhandene `push-relay` bekommt eine öffentliche HTTPS-Schnittstelle. Jede Installation hat einen eigenen, widerrufbaren Schlüssel und ein Mengenlimit. Ein Geräte-Token gehört der Installation, die es zuerst anmeldet, bis es abgemeldet wird.
- Name und Nummer des Anrufers werden für die App verschlüsselt. Der Push-Dienst sieht nur Token und Anrufkennung. Das braucht eine Änderung in der iOS-App.
- Er läuft getrennt von Max' eigener Anlage. **[Festlegung]** Auf dem Cloud-Server, nicht auf cme-server.
- Fällt er aus, klingeln iPhones im Hintergrund in **keiner** Installation. Mac, Windows, Gigaset und Telefone klingeln weiter. Deshalb wird er überwacht und meldet Ausfälle per E-Mail.
- Android nutzt denselben Weg über Firebase.

Verteilt wird die iOS-App über TestFlight. Ein Build läuft dort nach 90 Tagen ab, Max muss also mindestens vierteljährlich einen neuen hochladen.

## 9. Redundanz

- Beide Zentralen laufen, aber nur eine ist aktiv. Die aktive hält die Provider-Anmeldung und schreibt Daten.
- Datenbank und App-Anmeldungen mit Push-Token werden laufend zur Reserve kopiert, Voicemails und Aufzeichnungen alle 10 Sekunden. Bei einem Ausfall können die letzten Sekunden fehlen.
- **Entscheidung:** Aktiv ist nur, wer zwei von drei Stimmen hat: Zentrale A, Zentrale B, Zeuge. Der Zeuge ist genau ein Standort-Proxy oder, wenn es keinen gibt, ein kleiner Container auf einem dritten Gerät.
- Verliert die aktive Zentrale die Mehrheit, schaltet sie sich nach 15 Sekunden selbst ab. Die Reserve übernimmt frühestens nach 30 Sekunden. So sind nie beide aktiv. **[Festlegung]**
- Ohne Zeugen gibt es nur das Umschalten per Knopf.
- Zurückgeschaltet wird nur von Hand, sonst pendelt der Betrieb.
- Apps und Standort-Proxys kennen beide Adressen und wechseln selbst. Schlafende iPhones weckt die neue Zentrale mit dem kopierten Token. Eine Floating-IP ist nicht nötig.
- Updates laufen erst auf der Reserve, dann wird umgeschaltet.
- Jitsi und Transkription werden nicht kopiert, sie starten auf der Reserve leer.

## 10. Installation

1. Auf dem Server: ein Befehl lädt das Skript für die **Zentrale**. Es prüft System, Ports und Speicher, installiert Docker, startet die Grunddienste und zeigt Adresse und Einmal-Passwort.
2. Der Assistent im Browser fragt ab: Name und Zertifikat, Anbindung, Nummern und Benutzer, Module, Schlüssel für den Push-Dienst. Am Ende steht ein Testanruf.
3. Apps verbinden sich per QR-Code, Telefone über Zugangsdaten oder Provisionierung.
4. **Standort-Proxy** oder **zweite Zentrale:** telrise erzeugt einen fertigen Befehl mit Kopplungscode. Er gilt einmal und 30 Minuten. Das Skript richtet WireGuard und Dienste ein, weitere Eingaben sind nicht nötig.

Unterstützt werden Debian und Ubuntu LTS auf x86-64. **[Festlegung]** Ein zweiter Lauf des Skripts repariert, statt neu zu installieren. Die Skripte und Images müssen ohne GitHub-Anmeldung ladbar sein; ob das Repo dafür öffentlich wird, entscheidet sich in Teilprojekt 3.

Die vorhandene Statusseite (`setupstatus.py`) ist die Grundlage für Assistent und Dauerüberwachung.

## 11. Teilprojekte

Jedes bekommt einen eigenen Plan und ist für sich nutzbar. Was zum Schluss offen bleibt, verschiebt sich nicht stillschweigend ins nächste.

1. **Versuch ohne CME** (Wegwerf-Aufbau, getrennt vom Stack auf cme-server)
   Fertig, wenn zwischen zwei Apps ohne CME gehen: interner Anruf, gemeinsames Klingeln, Halten, Übernehmen, Push. Dazu: Das Gigaset klingelt mit und holt ein gehaltenes Gespräch. Ergebnis ist ein Bericht. Scheitert `Replaces`, ist die Ausweichlösung, dass Asterisk das Gespräch auf Anforderung von telrise umhängt.
2. **Eigenständiger Betrieb:** Datenbank, Treiber-Schnittstelle, CME als erster Treiber, dann Provider, Fritz!Box und TK-Anlage.
   Fertig, wenn eine Testanlage ohne CME extern telefoniert und Max' Anlage unverändert läuft (alle Tests grün, Halten und Übernehmen iPhone ↔ Mac ↔ 8845).
3. **Installation und Module:** Skript, Assistent, Dienste-Agent, Traefik und Zertifikate, Push-Dienst für mehrere Installationen.
   Fertig, wenn ein leerer Server in unter 30 Minuten telefoniert, ohne Kommandozeile nach dem ersten Befehl.
4. **Standort-Proxy:** WireGuard, Kopplung, Telefone und Fritz!Box vor Ort an einer Zentrale in der Cloud.
   Fertig, wenn Gigaset und Fritz!Box über den Tunnel laufen und bei Internetausfall interne Anrufe sowie der Notrufweg zur Fritz!Box gehen (geprüft mit einer Testnummer, nicht mit 110/112).
5. **Redundanz:** Kopie, Abstimmung, Umschalten.
   Fertig, wenn nach dem Ausschalten der aktiven Zentrale innerhalb von 60 Sekunden ein Anruf auf einem schlafenden iPhone klingelt, und nie beide aktiv waren.
6. **Jitsi in Docker** als Modul.
   Fertig, wenn ein Anruf aus dem Telefonnetz mit G.722 in einem Raum zu hören ist.

Die Nummern sind die Reihenfolge. Jitsi hängt nur von 3 ab und kann vorgezogen werden.

## 12. Risiken

| Risiko | Umgang |
|---|---|
| Asterisk behandelt `Replaces` anders als die CME | Versuch zuerst |
| Umbau stört die laufende CME-Anlage | CME wird Treiber ohne Verhaltensänderung, Test an der echten Anlage vor jedem Merge |
| Push-Dienst ist ein gemeinsamer Ausfallpunkt | Getrennter Server, Überwachung |
| Offene SIP-Ports in der Cloud | fail2ban ist vorhanden, Asterisk nie direkt erreichbar, Auslandssperre und Tageslimit je Leitung als Voreinstellung |
| Aufzeichnung ohne Einwilligung | Modul ist aus, beim Einschalten Hinweis auf Ansage und Einwilligung |

## 13. Was der Umsetzung überlassen bleibt

Datenbankschema, Protokoll zwischen telrise und Agent, Aufteilung der Kamailio-Vorlage, Verfahren für die Datenbankkopie, Gestaltung des Assistenten.
