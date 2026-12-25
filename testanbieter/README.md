# Testanbieter für Telrise

Ein kleiner SIP-Anbieter zum Testen: Konten mit Rufnummern, Anmeldung, Echo mit Ton und Bild, Anrufe über Adressen.
**Nichts geht ins echte Telefonnetz.** Die Nummern `+49 69 90009-000` bis `-999` hat die Bundesnetzagentur für Film und Fernsehen
reserviert, sie gehören niemandem.

## Installieren und löschen

Linux mit Docker (fehlt es, fragt das Script). Belegt: UDP/TCP 5060, TCP 5061, UDP 30000–30199, intern 5070, 2233 und 30200–30399.

```bash
curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/testanbieter/install.sh | sudo bash
```

Mit Namen (für Anrufe an `echo@<Name>` nötig, der Name muss im DNS auf den Server zeigen):

```bash
curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/testanbieter/install.sh | sudo DOMAIN=test.example.com bash
```

Am Ende stehen Benutzer, Kennwörter und Nummern da. Wieder anzeigen mit `| sudo bash -s -- --zeigen`. Restlos löschen, samt
Containern, Images, Konten und `/opt/telrise-testanbieter`:

```bash
curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/testanbieter/install.sh | sudo bash -s -- --entfernen
```

Docker selbst bleibt stehen, ebenso Images, die schon vorher da waren.

## Leitung in Telrise anlegen

Art „Provider“, Server = Name oder Adresse des Testanbieters, Benutzer `konto1`, Kennwort aus der Ausgabe, UDP, TCP oder TLS, Rufnummern
`+496990009100` bis `…109`, „Mehrfachanmeldung erlaubt“ an. Jedes Konto hat zehn Nummern, konto2 `…200` bis `…209` usw.

| Nummer | Adresse | |
|---|---|---|
| `+496990009000` | `echo@<Name>` | Echo mit Ton und Bild |
| `+496990009001` | `nummer@<Name>` | sagt die Nummer an, die der Anbieter vom Anrufer sieht |
| `+496990009002` | `rueckruf@<Name>` | legt auf und ruft nach 5 s zurück, dann Echo (nur mit Konto) |
| `+496990009003` | `besetzt@<Name>` | besetzt |
| `+496990009004` | `klingelt@<Name>` | klingelt nur |

- Die Nummern der Konten erreichen sich gegenseitig, auch als `069 90009…` und als `90009…`. Alles andere: 404.
- **Mehrfachanmeldung:** Jede Anmeldung eines Kontos klingelt, mit derselben Call-ID wie bei echten Anbietern. `konto4` nimmt nur eine an,
  die letzte gilt (für „Ersatz Zentrale“).
- **Absender:** nur Nummern des eigenen Kontos, aus P-Asserted-Identity, P-Preferred-Identity oder From. Sonst gilt die Hauptnummer.
- **Adressen ohne Konto:** `echo@…` und die anderen Dienste immer. Über TLS klingeln auch `konto1@…` und die Nummern der Konten.
- Hinter NAT geht es ohne Portweiterleitung, der Anbieter antwortet dorthin, woher die Pakete kommen.

> **Notruf:** 110 und 112 landen hier bei einer Ansage der eigenen Nummer mit Echo. Das gilt nur, wenn der Anruf wirklich über den
> Testanbieter geht. Ist er nicht erreichbar, weicht Telrise auf die anderen Leitungen aus und **ruft die echte Leitstelle**. Deshalb nur
> an einer Anlage probieren, die keine einzige echte Leitung hat.
>
> An einer Anlage mit echten Leitungen stattdessen die Behördennummer **115** wählen. Sie landet hier bei derselben Ansage und ist auch
> über eine echte Leitung harmlos. Sie prüft den Weg einer Sondernummer ohne Vorwahl, aber nicht die Notrufleitung und das Ausweichen:
> 115 geht über die Leitung des Anschlusses.

## Einstellungen

Als Variable vor `bash`, sie bleiben in `/opt/telrise-testanbieter/.env`; leer setzen = wieder Standard.

| Variable | Standard | |
|---|---|---|
| `DOMAIN` | – | Name für Adressen |
| `HOST_IP` | Adresse der Standardroute | |
| `OEFFENTLICHE_IP` | – | hinter einem Router mit Portweiterleitung |
| `KONTEN` | 4 | 1 bis 9 |
| `EINFACH` | 4 | Konten ohne Mehrfachanmeldung, z. B. `3,4` |
| `FORMAT` | `plus` | Nummern an die Anlage: `plus`, `00` oder `ohneplus` |
| `KREIS`, `VORWAHL` | `+496990009`, `69` | anderer Nummernbereich |
| `SIP_PORT`, `TLS_PORT` | 5060, 5061 | auf einem Server mit Telrise andere nehmen |

Eigenes Zertifikat: `fullchain.pem` und `privkey.pem` nach `/opt/telrise-testanbieter/daten/zert/` legen und das Script noch einmal starten.

Im Internet nur für die Dauer eines Tests betreiben: Der Echo-Dienst nimmt jeden Anruf an (höchstens 10 min, 20 gleichzeitig).

Prüfen ohne Installation: `./test.sh` (Docker).
