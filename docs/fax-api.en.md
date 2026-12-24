[Deutsch](fax-api.md) · **English**

# Fax API

Your own programs can send a PDF as a fax through Telrise (only systems without CME, with the Fax module switched on). The scanner
app [DR-Scan](../beispiele/dr-scan/README.en.md) is a complete example.

The printer “Telrise Fax” is available for [Mac](../beispiele/dr-scan/README.en.md) and [Windows](../softphone/windows/README.en.md).

## Key

Every user creates their own keys: user page (`/me`), card “Fax API”, five at most. It is shown once as `https://<system>#tfax_…`:
the address before the `#`, the key after it. Send it with every request:

```
Authorization: Bearer tfax_…
```

A key can only fax from its user's numbers and only see their jobs. It stops working as soon as it is disconnected or the user is
blocked. Use HTTPS only. Several different wrong keys from one public address get that address banned (fail2ban).

## Requests

| Request | Purpose |
|---|---|
| `GET /client/v1/fax/senders` | Allowed senders, fax numbers first: `number`, `name`, `kind` (`fax` or `phone`), `caller_id` |
| `POST /client/v1/fax/send` | Send a fax, `multipart/form-data` |
| `GET /client/v1/fax/jobs/<id>` | Status of one job |
| `GET /client/v1/fax/jobs` | The latest 100 jobs |

Fields for sending:

| Field | |
|---|---|
| `to` | Destination, e.g. `+49301234567` or `0301234567`; spaces, `/`, `-` and brackets are allowed |
| `from` | `number` of a sender |
| `header` | Header line on the fax, optional, 50 characters at most |
| `file` | PDF, 50 MB at most |

The sender's permissions and limits apply (international calls, minutes per day). 110 and 112 are not possible.

```
curl -H "Authorization: Bearer $TELRISE_FAX_KEY" \
     -F to=+49301234567 -F from=8100 -F "file=@letter.pdf;type=application/pdf" \
     https://telrise.example.com/client/v1/fax/send
```

```json
{"ok": true, "job": {"id": "20261224101500a1b2c3", "status": "sending", "to": "+49301234567", "from": "8100",
  "file": "letter.pdf", "pages": 2, "pages_sent": 0, "error": "", "created": 1798103700, "finished": 0}}
```

The response arrives as soon as the system dials. Then poll the job every few seconds: `sending`, then `sent` or `failed` with the
reason in `error`. Times are Unix seconds, `finished` is 0 while the fax is in progress.

## Errors

Always `{"ok": false, "error": "…"}`, the text is in German.

| Code | |
|---|---|
| 400 | Invalid destination or PDF, or the system cannot dial |
| 401 | Key missing, wrong or disconnected |
| 403 | Sender does not belong to the user or has no outgoing number |
| 404 | Unknown job, or fax is switched off |
| 409 | This server is on standby (redundancy), use the other one |
| 413 | PDF too large |
