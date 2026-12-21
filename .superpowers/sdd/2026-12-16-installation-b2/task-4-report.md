# Task 4 – Zertifikat per HTTP-01, Übernahme in Traefik und Kamailio

## Umgesetzt
- `acme.py`: `lego_args(..., wait, methode="dns")`; `http` = `--http --http.port :8089`, kein `--dns`, Platzhalter abgelehnt; ohne `methode` (auch alte Einstellungen) Argumentliste identisch (fester Erwartungswert im Test). Anbieter `ipv64`. Feld `methode` in Einstellungen/Status/Speichern; bei HTTP sind Anbieter/Zugangsdaten nicht nötig und bleiben gespeichert. `nach_ausstellung`-Haken (nur nach Erfolg, jeder in try/except). `aufloesen()` (Thread mit Zeitlimit, mockbar) und `a_warnung()` gegen `HOST_IP`/`VM_HOST_IP`; Antwort `{"ok":true,"warnung":...}` nur wenn Warnung.
- `anlage_asterisk.py`: Haken 1 `traefik_dyn.aktualisieren`, Haken 2 `gateway_namen_setzen` (PUT `/umgebung` SIP_GW_NAME + SIP_PUBLIC_DOMAIN = erster Name, nur wenn neu; Marke `gw_gesetzt` im Dokument `telrise-acme`; Platzhalter nie). Der Agent legt per `up -d` Kamailio neu an (nur es hat die Variablen in der Compose-Datei), daher kein Agent-Umbau nötig.
- `static/acme.js`: Auswahl „Prüfung: HTTP (Port 80) / DNS-Anbieter“, bei HTTP DNS-Felder ausgeblendet, Warnung angezeigt.
- `tests/test_acme_http.py` neu.

## Tests
Siehe Hauptlauf unten.
Voller Lauf tests/run.sh: keine Zeile FEHLER (alle ok).

## Fix-Runde 1
- traefik_dyn: Zertifikat und Schlüssel als PEM-Inhalt in `tls.certificates`, telrise.yml mit 0600 (vor dem Umbenennen gesetzt); nicht lesbare PEM-Dateien = kein Zertifikat plus Meldung. Erneuerung ändert den Text (Test).
- acme: Hakenfehler in `state["haken"]`, UI zeigt Warnung; Haken laufen zusätzlich beim Start (verzögert, `ACME_START_VERZOEGERUNG`, Standard 20 s) und in jedem Durchlauf der auto_renew-Schleife, wenn ein Zertifikat da ist (`heilen`).
- Gateway-Haken vergleicht mit os.environ (Marker `gw_gesetzt` entfernt); compose: web bekommt SIP_GW_NAME/SIP_PUBLIC_DOMAIN; Reihenfolge Traefik zuerst, Gateway zuletzt (`acme_haken_setzen`, getestet).
- Minor: A-Prüfung (`a_pruefung`: nicht auflösbar, privat ≠ HOST_IP, AAAA = Warnung; öffentlich = Hinweis) außerhalb des Locks; lego-Limit bei http 300 s; UI-Beschriftung zum Gateway-Namen.
- Test: `tests/run.sh` ganz, kein FEHLER.
