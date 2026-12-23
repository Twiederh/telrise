# Lasttest der Anlage ohne CME

`tests/last/los.sh` startet Kamailio, rtpengine, Asterisk und telrise wie die Testanlage und belastet sie mit simulierten
Tischtelefonen (UDP, Digest, BLF-Abos, echtes RTP mit G.711). Aufruf und Variablen stehen am Anfang von `los.sh`.

    tests/last/los.sh                                                    # Portbereiche wie ausgeliefert
    VIDEO=1 STUFEN="10 12 13" tests/last/los.sh
    EXTERN=100 STUFEN="40 44 46" tests/last/los.sh                       # nur Anrufe zum simulierten Amt
    GROSS=1 TELEFONE=500 BLF=10 STUFEN="50 150 250" tests/last/los.sh

„stumm“: rtpengine hatte keine Ports mehr. Kamailio stellt den Anruf dann trotzdem durch und nennt dem Telefon die
Adresse von Asterisk im Docker-Netz; im LAN ist sie nicht erreichbar.

## Stand nach der Änderung vom 23.12.2026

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
