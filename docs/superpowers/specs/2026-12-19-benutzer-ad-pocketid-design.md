# Benutzer aus dem AD, Anmeldung über Pocket ID (Entwurf, 19.12.2026)

## Ziel

In der Anlage ohne CME lassen sich Benutzer eintragen, sie können sich aber nicht anmelden: Es gibt nur `admin`.
Benutzer sollen aus dem Active Directory kommen (Name, E-Mail, Telefonnummer) und sich mit Pocket ID anmelden. Niemand
bekommt ein eigenes telrise-Passwort.

**Nicht-Ziele:** Schreiben ins AD, Anmeldung mit dem AD-Kennwort, Anschlüsse oder Geräte aus dem AD anlegen, Pocket ID
von außen, Änderungen im CME-Betrieb.

**Darf nicht passieren:** Ein Ausfall des AD sperrt Benutzer aus. Jemand sieht die Voicemail eines anderen. Eine von
Hand gesetzte Zuordnung verschwindet. `admin` kommt nicht mehr hinein.

## Stand heute

- `auth.py` kann OIDC, liest die Anbieter aber nur beim Start aus `OIDC_*`. `installation/docker-compose.yml` reicht
  diese Variablen nicht durch, die Oberfläche kennt sie nicht.
- Benutzer stehen im DB-Dokument `telrise-users`: `users[<e-mail>]` mit `numbers` und `sip_domain`, `seen[<e-mail>]` mit der
  letzten Anmeldung. `numbers` lesen `portal.py`, `phoneapp.py`, `praesenz.py` und `praesenz_web.py`.
- Ohne CME stehen in `numbers` die internen Nummern der Anschlüsse (`AsteriskAnlage.numbers()`).

## Wege

1. **telrise liest das AD selbst, Pocket ID nur zur Anmeldung (gewählt).** Benutzer stehen vor der ersten Anmeldung da,
   die Nummer kommt mit, Ausgeschiedene werden gesperrt. Kosten: LDAP-Code und ein Lesekonto.
2. Pocket ID liest das AD, telrise kennt nur, wer sich angemeldet hat. Kaum Code, aber Nummern von Hand und keine Sperre.
3. telrise fragt die Benutzerliste über die Schnittstelle von Pocket ID ab. Bindet telrise an einen Anbieter.

Max hat am 19.12. Weg 1 gewählt: Die Telefonnummern stehen im AD und sollen von dort kommen.

## Geltung

Nur `ANLAGE=asterisk` mit der Anmeldung der Installation (`einmal_dir`). Mit CME gibt es weder Tab noch Routen, `OIDC_*`
wirkt dort wie bisher.

## Oberfläche

Eigener Tab **„Anmeldung“** (`static/anmeldung.js`, lädt erst beim Öffnen) mit zwei Karten:

- **Pocket ID:** an/aus, Adresse (Issuer), Client-ID, Client-Secret (leer erlaubt: nur PKCE), Beschriftung des Knopfs,
  Administrator-Gruppe (Standard `telrise-admins`), erlaubte Gruppe (optional). Callback-Adresse zum Kopieren. „Testen“ ruft
  die Discovery ab und vergleicht den Issuer; ob Client-ID und Secret stimmen, zeigt erst eine echte Anmeldung.
- **Active Directory:** an/aus, Server (einer oder mehrere), LDAPS (636) oder StartTLS (389), CA-Zertifikat (PEM,
  optional), Lesekonto und Kennwort, Suchbasis, Gruppe (optional, auch verschachtelt), Feld der Telefonnummer (Standard
  `telephoneNumber`, sonst `ipPhone`). Knöpfe „Testen“, „Vorschau“, „Jetzt abgleichen“. Darunter letzter Abgleich,
  Ergebnis und Fehler.

Im Tab **Benutzer** kommen dazu: Herkunft (AD / von Hand), Telefonnummer aus dem AD, Zustand „gesperrt“, der Hinweis „kein
passender Anschluss“, „Zuordnung wieder aus dem AD“ und „Bindung an Pocket ID lösen“.

## Daten

- Dokument `anmeldung-oidc` und Dokument `anmeldung-ad`: Einstellungen. Secret und Kennwort verschlüsselt mit
  `geheim.Geheim` und demselben Schlüssel wie die Leitungen; die API liefert nur „gesetzt“. Ein leeres Feld lässt den
  Wert unverändert.
- `telrise-users`, je Benutzer zusätzlich: `name`, `ad` (objectGUID, Nummer wie im AD), `zuordnung` (`ad` oder `hand`),
  `gesperrt`, `sub` (Pocket ID) und `numbers_gesperrt` (siehe unten). `numbers` bleibt die gültige Liste, alle
  bisherigen Leser bleiben unverändert.
- `portal.users_put` löscht Einträge ohne Nummer heute ganz. Einträge mit `ad` oder `sub` bleiben künftig stehen.
- „Entfernen“ gibt es bei Benutzern aus dem AD nur, wenn sie gesperrt sind; sonst brächte der nächste Abgleich sie zurück.

## Abgleich (`adsync.py`)

Bibliothek `ldap3` (reines Python). Seitenweise lesen, Frist 15 s. Nur verschlüsselt und immer mit geprüftem Zertifikat;
einen Schalter zum Abschalten der Prüfung gibt es nicht. Läuft stündlich und per Knopf, nie zwei gleichzeitig, und startet
erst von selbst, nachdem eine Vorschau einmal übernommen wurde.

1. **Lesen:** Personen unter der Suchbasis, bei gesetzter Gruppe nur deren Mitglieder
   (der Name der Gruppe wird in der ganzen Domäne gesucht). Eingaben werden im LDAP-Filter
   maskiert. Konten ohne `mail` oder mit doppelter `mail` werden übersprungen und genannt.
2. **Zuordnen zum Benutzer:** erst über objectGUID, sonst über die E-Mail-Adresse. Ändert sich die E-Mail im AD, zieht
   der Eintrag samt Zuordnung, Absender-Domain und `sub` auf den neuen Schlüssel um. Ist der neue Schlüssel schon durch
   ein anderes Konto belegt, bleibt alles, wie es ist, und die Karte nennt den Konflikt.
3. **Nummer zum Anschluss:** Trennzeichen und „(0)“ entfernen, nach E.164 wandeln (`waehlplan.e164`). Gesucht wird erst
   die eigene Rufnummer eines Anschlusses, dann eine Rufnummer mit diesem Anschluss als Ziel, dann die interne Nummer.
   Eine Nummer ohne `+` und ohne führende 0
   gilt nur als interne Nummer: Die Vorwahl hängt am Standort und wäre geraten. Rufnummern, die auf Gruppen, Menüs oder
   Fax zeigen, ergeben keine Zuordnung. Hat den Anschluss schon ein anderer Benutzer oder wollen ihn zwei zugleich, wird
   er nicht zugeordnet, sondern als Hinweis gemeldet (im AD darf jeder seine Telefonnummer selbst ändern); wer ihn schon
   hatte, behält ihn. Gewollte Doppelbelegung von Hand.
4. **Von Hand geht vor:** Speichert der Administrator Rufnummern, gilt `zuordnung=hand`, und der Abgleich ändert
   `numbers` nicht mehr. Vorhandene Einträge mit Nummern zählen als von Hand gesetzt, solche ohne übernehmen das AD.
5. **Sperren:** Wer im AD fehlt, deaktiviert ist oder nicht mehr zur Gruppe gehört, bekommt `gesperrt`. Seine Nummern
   wandern nach `numbers_gesperrt`, damit auch SIP-Adresse und Kalenderzuordnung enden. Kommt er zurück, wird beides
   wiederhergestellt. Nur Benutzer mit `ad` werden gesperrt, nie von Hand eingetragene.
6. **Schutz:** Bei Fehler, abgebrochenem Lesen oder leerer Liste ändert sich nichts. Würden mehr als die Hälfte und
   mindestens fünf Benutzer gesperrt, hält der Abgleich an und verlangt eine Bestätigung über die Vorschau.

Geschrieben wird unter derselben Sperre wie in `portal.py`, einmal je Abgleich und nur bei Änderungen, danach
`SIP_ALIASES` wie beim Speichern von Hand. Geräte und Anschlüsse eines gesperrten Benutzers laufen weiter; der Entzug des
Telefons ist Sache des Administrators. Das Protokoll nennt nur Zahlen, keine Namen, Nummern oder Adressen.

## Anmeldung

- `auth.py` liest die Pocket-ID-Einstellungen aus der Datenbank und baut den Client bei einer Änderung neu auf, ohne
  Neustart. Ausschalten beendet alle Sitzungen über Pocket ID.
- Die Callback-Adresse folgt der Adresse, unter der der Browser telrise geöffnet hat, sonst fehlt nach der Rückkehr das
  Sitzungs-Cookie. Pocket ID lässt nur dort eingetragene Adressen zu. Die Karte zeigt die aktuelle und, falls
  abweichend, die zu `TELRISE_PUBLIC_URL`.
- **Mit aktivem AD** kommt nur hinein, wer abgeglichen und nicht gesperrt ist, auch Administratoren. Ohne AD gilt die
  erlaubte Gruppe; ist keine gesetzt, kommt jeder hinein, den Pocket ID anmeldet.
- **Bindung:** Die erste Anmeldung merkt sich die Kennung (`sub`) des Pocket-ID-Kontos. Ein anderes Konto mit derselben
  E-Mail-Adresse wird abgelehnt. Sonst könnte jemand seine Adresse in Pocket ID ändern und fremde Voicemail hören. Die
  erste Anmeldung schützt das nicht; in Pocket ID sollten Benutzer ihre E-Mail-Adresse deshalb nicht selbst ändern dürfen.
  Meldet Pocket ID `email_verified: false`, nennt das Protokoll es, die Anmeldung geht weiter.
- **Rolle:** Administrator über die Gruppe in Pocket ID, festgestellt bei der Anmeldung.
- **Sperre wirkt sofort:** Jede Anfrage einer Pocket-ID-Sitzung prüft, ob der Benutzer noch zugelassen ist.
- **Von außen** bleiben Sitzungen über Pocket ID ungültig (`current_user` verlangt dort den zweiten Faktor). Von außen
  zeigt die Anmeldeseite den Knopf nicht.
- `admin` bleibt unabhängig von Pocket ID und AD nutzbar.

## Schnittstellen (nur Administrator)

`GET/PUT /api/anmeldung/oidc`, `POST …/oidc/pruefen`, `GET/PUT /api/anmeldung/ad`, `POST …/ad/pruefen`,
`POST …/ad/vorschau`, `POST …/ad/abgleich` (mit der Kennung der Vorschau; ist sie veraltet: 409),
`DELETE /api/users/<e-mail>/bindung`, `DELETE /api/users/<e-mail>/zuordnung`.

## Folge für SIP-Adressen

Wie heute bei Einträgen von Hand ist jeder Benutzer mit Anschluss unter seiner E-Mail-Adresse von außen anrufbar, wenn
deren Domain eine SIP-Domain der Anlage ist. Mit dem Abgleich gilt das auf einen Schlag für alle. Die Vorschau nennt die
Zahl. Wer das nicht will, begrenzt den Abgleich auf eine Gruppe oder die Anrufer über die Domain-Regel.

## Tests

- Unit-Tests für `adsync.py` mit `ldap3` im Mock-Betrieb: Nummern in üblichen Schreibweisen, Vorrang von Hand, geänderte
  E-Mail, Sperren und Rückkehr, leere Liste, Abbruch, Massensperre, Filtermaskierung.
- Unit-Tests für `auth.py` mit nachgebautem Anbieter: Zulassung mit und ohne AD, Gruppen, `sub`, Sperre in laufender
  Sitzung, Adresse von außen, `admin` bei totem Pocket ID. Kein Geheimnis in Antworten und Protokoll.
- CME-Betrieb: Routen fehlen, vorhandene Tests unverändert grün.
- Im Browser: beide Karten und der Tab Benutzer. Danach auf „telefon“ gegen das echte AD und das echte Pocket ID; die
  Zugangsdaten trägt Max selbst in der Oberfläche ein.

## Entscheidungen von mir

Stündlicher Takt, Grenze für die Massensperre, Namen der Dokumente und Routen, `ldap3`, Bindung an `sub`, Nummern gesperrter
Benutzer ausblenden. Der Aufbau der Karten im Einzelnen bleibt der Umsetzung überlassen.
