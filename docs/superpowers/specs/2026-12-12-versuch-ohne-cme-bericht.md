# Bericht: Versuch ohne CME

Stand 12.12.2026. Zum Entwurf `2026-12-12-eigenstaendige-anlage-design.md`, Teilprojekt 1. Code auf dem Branch `versuch-ohne-cme`, Ordner `versuch/`.

## Ergebnis
**Asterisk hinter Kamailio ersetzt die CME für die Shared Line.** Gemeinsames Klingeln, Push, Halten und Übernehmen laufen mit iPad, Mac und Gigaset. Am Übernehmen der Apps war nichts zu ändern.

Vor dem echten Betrieb muss eine Lücke geschlossen werden: Eine fremde Nummer kann ein gehaltenes Gespräch übernehmen, wenn sie dessen Kennungen kennt (S6). Zwei weitere Lücken (S13, S14) hat die Abschlussprüfung gefunden, sie sind im Versuch behoben.

## Aufbau
- LXC-Container 192.168.20.111, Debian 13, Docker aus den Debian-Paketen
- Kamailio, rtpengine und push-relay aus diesem Repo, Asterisk (PJSIP) an der Stelle der CME
- `labweb` als kleiner Ersatz für `/client/v1/…` aus telrise
- iPad mit Build 471 (Branch), Mac mit Build 462 (unverändert), Gigaset N610 IP PRO 83.V2.71.1
- Transport TCP bzw. UDP im LAN, kein TLS, kein Zugang von außen

## Abläufe
### Automatisch, mit Test-Telefonen
| Nr. | Ablauf | Ergebnis |
|---|---|---|
| S1 | Interner Anruf, Ton, Auflegen | ok |
| S2 | Gemeinsames Klingeln | ok |
| S3 | Halten und Fortsetzen | ok |
| S4 | Übernehmen mit `Replaces`, ein- und ausgehend | ok |
| S5 | Dasselbe mit der Tag-Reihenfolge der CME | 481, wie erwartet |
| S6 | Fremde Nummer übernimmt | **Lücke:** sie bekommt das Gespräch |
| S7 | Anrufer legt beim Halten auf, danach Übernehmen | ok, abgelehnt mit 603 |
| S8 | Holen mit `*8`, ein- und ausgehend | ok |
| S9 | Mehrfach halten und übernehmen | ok |
| S10 | Zwei gehaltene Gespräche | ok, `*8` holt das zuletzt gehaltene |
| S11 | Anruf an die eigene Nummer | Halten und Holen ok, **Lücke:** der Anrufer klingelt selbst mit |
| S12 | Übernehmen mit den Angaben aus `labweb`, zusammengesetzt wie in der App | ok |
| S13 | Fremde Nummer wählt `*8` und gibt sich per `P-Asserted-Identity` oder `Remote-Party-ID` als 21 aus | zuerst **Lücke**, sie bekam das Gespräch; mit `trust_id_inbound=no` in Asterisk ok |
| S14 | Freizeichen beim Anrufer | zuerst **Lücke**, bei zwei klingelnden Geräten keins; mit `r` in `Dial` ok |

S1 bis S12 liefen lokal in Docker und auf dem Container im LAN, S13 und S14 nur lokal. Die Gerätetests fanden vor den beiden Korrekturen statt. S3 prüft das Signal und das Fortsetzen, nicht die Wartemusik.

### Mit echten Geräten
| Nr. | Ablauf | Ergebnis |
|---|---|---|
| G1 | iPad gesperrt, Anruf an die 21 | ok, Klingeln etwa 1,2 s nach dem Anruf |
| G2 | iPad nimmt an, Mac hört auf | ok |
| G3 | Mac nimmt an, iPad hört auf | ok |
| G4 | iPad hält, Mac übernimmt | ok |
| G5 | Mac hält, iPad übernimmt über die Mitteilung | ok |
| G6 | Anrufer legt beim Halten auf | ok, Mitteilung verschwindet |
| G7 | Mac ruft iPad über die 21 | ok, Mac klingelt selbst mit (wie S11) |
| D1 | Gigaset nimmt an, Apps hören auf | ok |
| D2 | Gigaset hält, App übernimmt | ok, am Mac statt am Test-Telefon geprüft |
| D3 | App hält, Gigaset holt mit `*8` | ok |
| D4 | Gigaset ruft an | ok, G.722 zum Gigaset, von Asterisk nach A-law umgerechnet. In zwei kurzen Anrufen davor schickte das Gigaset nach 2 bis 4 s keinen Ton mehr. In den zwei längeren danach trat das nicht auf, die Ursache ist offen |
| D5 | Gigaset makelt zwischen 22 und 23 | ok, jedes Halten wurde dem richtigen Gespräch zugeordnet. Beim Auflegen verbindet das Gigaset 22 und 23 miteinander |

## Antworten auf die Fragen des Plans
1. **Trägt die Architektur?** Ja. Kamailio behandelt Asterisk wie bisher die CME.
2. **`Replaces` oder `*8`?** Beides. Die Apps übernehmen mit `Replaces`, weil sie damit ein bestimmtes Gespräch holen. `*8` ist für Geräte, die das nicht können, und holt immer das zuletzt gehaltene.
3. **Reihenfolge der Tags?** Asterisk erwartet sein eigenes Tag als `to-tag`, die CME umgekehrt. Es reicht, wenn der Server die Tags in der Mitteilung passend liefert. Je Treiber ist das eine Zeile, die Apps bleiben gleich.
4. **Asterisk als alleinige Quelle für gehaltene Gespräche?** Ja. Die AMI-Ereignisse Hold, Unhold und Hangup genügten bei allen Geräten. Die Meldung der App (`/client/v1/held`) dient nur noch dazu, dem haltenden Gerät keine Mitteilung zu schicken. Die dialog-NOTIFYs entfallen.
5. **Wie wird S6 verhindert?** Vorschlag, nicht getestet: Kamailio prüft bei jedem `Replaces`, ob die Nummer des angemeldeten Geräts das Gespräch hält. Das muss für INVITE gelten und für REFER mit `Replaces` im `Refer-To`, sonst bleibt ein Umweg. REFER ganz zu sperren geht vermutlich nicht, das Gigaset verbindet damit wohl zwei Gespräche. Die Identität der Geräte darf nie aus `P-Asserted-Identity` oder `Remote-Party-ID` kommen (S13).
6. **Was ist zu ändern?** Siehe nächster Abschnitt.

## Änderungen für Teilprojekt 2
**Kamailio**
- `Replaces` in INVITE und REFER nur für die eigene Nummer (S6)
- `P-Asserted-Identity` und `Remote-Party-ID` von Geräten entfernen, zusätzlich zur Einstellung in Asterisk (S13)
- Das 180 wird bei mehreren Geräten unterdrückt, weil die CME sonst Gespräche aufspaltet. Das gehört in den Treiber für die CME (S14).
- Den Anrufer beim Anruf der eigenen Nummer auslassen (S11)
- **Weiterklingeln:** Kommt das 180 eines Geräts erst nach dem 200 eines anderen an, bekommt es kein CANCEL und klingelt weiter. Aufgefallen mit Test-Telefonen, die nach wenigen Millisekunden annehmen. Vermutete Ursache ist `cancel_b_method` des tm-Moduls, das wir nirgends setzen. Dieselbe Einstellung gilt in der heutigen Anlage, beobachtet wurde es dort nicht.
- `route[F2B]` war ohne `WITH_EXT` leer, Kamailio startete nicht. Behoben.
- Startet rtpengine nach Kamailio, kann Kamailio es bis zum nächsten Test (etwa 60 s) auslassen. Die Startreihenfolge gehört in den Stack.

**Asterisk**
- `res_pjsip_refer` laden, sonst gibt es kein `Replaces`
- `*8` ist ab Werk „klingelnden Anruf heranholen“ und wird vor dem Wählplan abgefangen. In `features.conf` verlegen (im Versuch auf `*7`).
- `trust_id_inbound=no` und `r` in `Dial` (S13, S14)
- Wartemusik installieren, sonst ist ein gehaltener Anrufer im Stillen

- **Verbinden durch Auflegen:** Beobachtet mit den internen Nummern 22 und 23. Bei zwei Anrufen nach draußen spräche danach wohl extern mit extern weiter, auf Kosten der Anlage. Vorschlag: nur erlauben, wenn mindestens eine Seite intern ist.

**telrise**
- Gehaltene Gespräche aus dem AMI, Vorlage `versuch/holdwatch.py`. Dort noch offen: Wechselt die Gegenseite während des Haltens das Gerät, zeigt der Eintrag auf einen beendeten Kanal. Nach einem Neustart bleiben alte Einträge stehen.
- **Zu viele Mitteilungen beim Makeln:** In etwa 10 s gingen acht Mitteilungen ans iPad. Erst senden, wenn ein Gespräch einige Sekunden am Stück gehalten ist.
- Der Ordner des Push-Dienstes muss für dessen Benutzer beschreibbar sein

**Apps**
- Für das Übernehmen nichts. Die iPad-App im Versuch erlaubt zusätzlich unverschlüsseltes HTTP im LAN. Mit HTTPS entfällt das, es soll nicht nach `main`.

**Installation**
- Debian 13 und ein LXC-Container mit Docker gehen.

## Nicht getestet
- Leitungen nach draußen (Provider, Fritz!Box), Notruf
- TLS, Zugang von außen, Mobilnetz
- iPhone, Video, Cisco 8845
- Voicemail, Aufnahme, Weiterleiten
- Verhalten nach Neustart einzelner Dienste während eines Gesprächs, viele gleichzeitige Gespräche
