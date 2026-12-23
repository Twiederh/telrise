**Deutsch** · [English](README.en.md)

# Lasttest der Anlage ohne CME

`tests/last/los.sh` startet Kamailio, rtpengine, Asterisk und telrise wie die Testanlage und belastet sie mit simulierten
Tischtelefonen (UDP, Digest, BLF-Abos, echtes RTP mit G.711). Aufruf und Variablen stehen am Anfang von `los.sh`.

    tests/last/los.sh                                                    # Portbereiche wie ausgeliefert
    VIDEO=1 STUFEN="10 12 13" tests/last/los.sh
    EXTERN=100 STUFEN="40 44 46" tests/last/los.sh                       # nur Anrufe zum simulierten Amt
    GROSS=1 TELEFONE=500 BLF=10 STUFEN="50 150 250" tests/last/los.sh

„stumm“: rtpengine hatte keine Ports mehr. Kamailio stellt den Anruf dann trotzdem durch und nennt dem Telefon die
Adresse von Asterisk im Docker-Netz; im LAN ist sie nicht erreichbar.

## Auf einem echten Server (23.12.2026)

`server.sh` ersetzt auf dem Server in Bereitschaft die Anlage vorübergehend durch eine leere mit denselben Images, `fern.sh`
erzeugt die Last von einem anderen Rechner. Server: Intel Core i7-8700, WD-Red-SSDs, 96 GB, LXC-Container mit 2 Kernen und
4 GB; Generator: LXC-Container mit 1 Kern auf einem anderen Host. Zwischen zwei Läufen `server.sh neu`. Stand f90442a.

| Lauf (Standardinstallation) | Ergebnis |
|---|---|
| 100 Tischtelefone, intern oder nach draußen | 45 Gespräche, der 46. wird abgelehnt (488); Asterisk 25 %, rtpengine 40 % eines Kerns |
| 60 Tischtelefone mit angebotenem Video | 22 Gespräche, der 23. wird abgelehnt (603) |
| 100 Softphones (TCP, SRTP, Ereignisverbindung) | 45 Gespräche, Weboberfläche 95 % bis 0,6 s |
| 300 Tischtelefone, je 5 BLF | 1500 Abos und 45 Gespräche ohne Fehler |
| 200 Tischtelefone, je 10 BLF | 56 von 2000 Abos ohne Antwort |
| 300 Tischtelefone, je 10 BLF | 781 von 3000 Abos ohne Antwort, 45 Gespräche fehlerfrei |
| 150 Tischtelefone (5 BLF), 100 Softphones | 45 Gespräche fehlerfrei, BLF bis 3,2 s, „klingelt“ kam bei 33 von 75 nicht mehr an |
| 150 Tischtelefone (5 BLF), 150 Softphones | 45 Gespräche fehlerfrei, `/healthz` braucht 22–24 s: alle 128 Fäden von waitress warten |
| Asterisk mit RTP 40400–41199, 300 Tischtelefone | 150 Gespräche fehlerfrei, Grenze nicht erreicht |

- BLF: telrise lastet beim Eintragen einen Kern aus, der Aufwand je Abo wächst mit der Zahl der Abos (50 neue Abos je s).
- Verschwanden beide Telefone mitten im Gespräch, blieb es in Asterisk stehen und belegte seine Ports; nach 45 solchen
  Gesprächen lehnte die Anlage jeden Anruf mit 488 ab. Seitdem beendet telrise Gespräche, in denen niemand mehr Ton
  schickt, nach 5 min (`halten.Stumm`, Ablauf S32).

## Stand nach der Änderung vom 23.12.2026 (Mac mit Docker Desktop)

rtpengine im LAN 42000–43999 (von außen weiter 40000–40199), Kamailio mit 512 MB gemeinsamem Speicher:

| Lauf | Ergebnis |
|---|---|
| Ports wie ausgeliefert, intern, Audio | 45 Gespräche, der 46. Anruf wird abgelehnt (488, RTP-Ports von Asterisk) |
| wie oben, mit angebotenem Video | 22 Gespräche, der 23. wird abgelehnt (603) |
| 300 Telefone, je 10 BLF | 3000 Abos ohne Fehler, 40 Gespräche fehlerfrei, kein Absturz (vorher Absturz) |

## Ergebnisse vor der Änderung (23.12.2026)

„Große Ports“: rtpengine 20000–29999, Asterisk 30000–39999 (`GROSS=1`), `SHM_MB` wie angegeben.

Mac mit Docker Desktop (8 Kerne, 8 GB), Generator auf demselben Rechner, Stand 80418e3/03d09e2.

| Lauf | Ergebnis |
|---|---|
| Ports wie ausgeliefert, intern, Audio | 25 Gespräche, ab dem 26. stumm |
| wie oben, mit angebotenem Video | 12 Gespräche, ab dem 13. stumm |
| wie oben, nur nach draußen | 45 Gespräche, danach 488 (RTP-Ports von Asterisk) |
| 200 Telefone, je 5 oder 10 BLF, große Ports, 64 MB | 95 Gespräche fehlerfrei, Kamailio bis 45 MB |
| 300 Telefone, je 10 BLF, große Ports, 64 MB | Kamailio stürzt ab (gemeinsamer Speicher voll) |
| 500 Telefone, je 10 BLF, große Ports, 512 MB | 250 Gespräche fehlerfrei, 6 % der BLF-Abos ohne Antwort |
| 1000 Telefone, je 5 BLF, große Ports, 512 MB | 400 Gespräche mit sauberem Ton, 13 % der BLF-Abos ohne Antwort, Klingeln bis 1 s, BLF bis 3,6 s verzögert |

- Kamailio braucht rund 10 KB gemeinsamen Speicher je BLF-Abo, die Vorgabe sind 64 MB (`-m` ist nicht gesetzt).
- Einen Anschluss anlegen dauert mit der Zahl der Anschlüsse länger: 7 ms bei 50, 174 ms bei 500; 1000 Stück gut 4 min.
- CPU-Werte gelten nur für diesen Rechner. Bei 400 Gesprächen brauchten Asterisk und rtpengine je etwa einen Kern.

## Nicht geprüft

Echte Telefone und Leitungen, Dauerbetrieb über Stunden (Erneuern der Abos), Halten/Übernehmen unter Last, G.722 mit
Umrechnung, Aufzeichnung, Cisco-Telefone über TCP oder TLS, Neustart unter Last, Video mit Bild.
