**Deutsch** · [English](fax-api.en.md)

# Fax-API

Eigene Programme verschicken über Telrise ein PDF als Fax (nur Anlage ohne CME, Modul Fax eingeschaltet). Ein vollständiges
Beispiel ist die Scanner-App [DR-Scan](../beispiele/dr-scan/README.md); den Drucker „Telrise Fax“ gibt es für
[Mac](../beispiele/dr-scan/README.md) und [Windows](../softphone/windows/README.md).

## Schlüssel

Jeder Benutzer erzeugt seine Schlüssel selbst: Benutzerseite (`/me`), Karte „Fax-API“, höchstens fünf. Angezeigt wird einmalig
`https://<Anlage>#tfax_…`: vor dem `#` die Adresse, dahinter der Schlüssel. Er kommt in jede Anfrage:

```
Authorization: Bearer tfax_…
```

Ein Schlüssel darf nur von den Nummern seines Benutzers faxen und nur deren Aufträge sehen. Er gilt nicht mehr, sobald er
getrennt oder der Benutzer gesperrt wird. Nur über HTTPS benutzen. Mehrere verschiedene falsche Schlüssel von einer
öffentlichen Adresse sperren diese (fail2ban).

## Aufrufe

| Aufruf | Zweck |
|---|---|
| `GET /client/v1/fax/senders` | Erlaubte Absender, Faxnummern zuerst: `number`, `name`, `kind` (`fax` oder `phone`), `caller_id` |
| `POST /client/v1/fax/send` | Fax senden, `multipart/form-data` |
| `GET /client/v1/fax/jobs/<id>` | Stand eines Auftrags |
| `GET /client/v1/fax/jobs` | Die letzten 100 Aufträge |

Felder beim Senden:

| Feld | |
|---|---|
| `to` | Zielnummer, z. B. `+49301234567` oder `0301234567`; Leerzeichen, `/`, `-` und Klammern sind erlaubt |
| `from` | `number` eines Absenders |
| `header` | Kopfzeile auf dem Fax, freiwillig, höchstens 50 Zeichen |
| `file` | PDF, höchstens 50 MB |

Es gelten die Rechte und Grenzen des Absenders (Ausland, Minuten je Tag). 110 und 112 gehen nicht.

```
curl -H "Authorization: Bearer $TELRISE_FAX_KEY" \
     -F to=+49301234567 -F from=8100 -F "file=@brief.pdf;type=application/pdf" \
     https://telrise.example.com/client/v1/fax/send
```

```json
{"ok": true, "job": {"id": "20261224101500a1b2c3", "status": "sending", "to": "+49301234567", "from": "8100",
  "file": "brief.pdf", "pages": 2, "pages_sent": 0, "error": "", "created": 1798103700, "finished": 0}}
```

Die Antwort kommt, sobald die Anlage wählt. Danach den Auftrag alle paar Sekunden abfragen: `sending`, dann `sent` oder
`failed` mit dem Grund in `error`. Zeiten sind Unix-Sekunden, `finished` ist 0, solange das Fax läuft.

## Fehler

Immer `{"ok": false, "error": "…"}`, der Text ist deutsch.

| Code | |
|---|---|
| 400 | Zielnummer oder PDF ungültig, Anlage kann nicht wählen |
| 401 | Schlüssel fehlt, ist falsch oder getrennt |
| 403 | Absender gehört nicht zum Benutzer oder hat keine Rufnummer nach draußen |
| 404 | Auftrag unbekannt oder Fax ausgeschaltet |
| 409 | Dieser Server ist in Bereitschaft (Redundanz), den anderen benutzen |
| 413 | PDF zu groß |
