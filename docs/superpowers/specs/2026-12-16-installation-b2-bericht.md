# Bericht: Installation B2 (Traefik, Zertifikat, Zugriff, zweiter Faktor)

Stand 16.12.2026. Zum Plan `docs/superpowers/plans/2026-12-16-installation-b2.md`, Entwurf `docs/superpowers/specs/2026-12-16-installation-design.md` §5.

## Ergebnis
Die Installation hat Traefik vor telrise, ein Zertifikat für Web und SIP, Zugriffsregeln und einen zweiten Faktor für die Verwaltung von außen. In `main`, nicht ausgerollt. Mit `ANLAGE=cme` ändert sich nichts: `docker-compose.yml`, `docker-compose.traefik.yml`, `docker-compose.anlage.yml`, `kamailio.cfg`-Template, `.github/workflows` und die Fixtures sind unberührt; `acme.py` mit Methode `dns` (auch ohne Feld `methode`) hat dieselben lego-Argumente wie vorher.

## Was gebaut ist
- **Traefik (`installation/traefik/traefik.yml`, `installation/docker-compose.yml`):** `traefik:v3.3.5`, Container `telrise-traefik`, feste IP `.14`, Ports 80/443 nur auf `0.0.0.0` (IPv4). Läuft als uid 10001, `cap_drop ALL`, `sysctl net.ipv4.ip_unprivileged_port_start=0`. File-Provider, kein ACME-Resolver, Dashboard aus, `ping` an. `http://HOST_IP:8080` bleibt als Rückfallweg.
- **Dynamische Datei (`traefik_dyn.py`):** `dyn/telrise.yml` im Volume `traefik`, atomar geschrieben, 0600. Router `telrise-app` (`/client/v1/`, von überall, Ratenbegrenzung 10/40), `telrise-acme` (`/.well-known/acme-challenge/` auf :80 zu telrise:8089), `telrise` (Rest, `ipAllowList` aus `VERWALTUNG_NETZE`, Ratenbegrenzung 50/200). Umleitung auf HTTPS und HSTS erst mit Zertifikat. Das Zertifikat steht als PEM-Inhalt in der Datei. `forwardedHeaders.insecure` aus, keine `trustedIPs`.
- **Herkunft und zweiter Faktor (`auth.py`, `zugriff.py`, `totp.py`, `static/zugriff.js`, `static/login.html`):** telrise nimmt `X-Forwarded-*` nur von `TRAEFIK_IP`. „Öffentlich“ = nicht in `VERWALTUNG_NETZE`. „Verwaltung von außen“ nur mit TOTP (RFC 6238, SHA-1, 6 Ziffern, 30 s, Fenster ±1, Zeitschritt nicht wiederverwendbar) und Passwort; aus: 403 für öffentliche Anmeldungen. Globale Sperre 15 min nach 5 falschen Codes oder 10 falschen Passwörtern von außen, das LAN zählt nie. Karte „Anmeldung und Zugriff“ im Tab Anlage (QR, Geheimnis, Entfernen, Schalter).
- **Zertifikat (`acme.py`, `static/acme.js`, `anlage_asterisk.py`):** Methode `http` (lego `--http --http.port :8089`) oder `dns`, Anbieter neu `ipv64`. Warnung, wenn der A-Eintrag nicht auf den Server zeigt. Nach der Ausstellung: Traefik-Datei neu, dann `SIP_GW_NAME`/`SIP_PUBLIC_DOMAIN` über den Agent; Kamailio (`WITH_EXT`, TLS 5061) und web werden einmal neu erzeugt. Die Haken laufen auch beim Start und alle 6 h (heilen). Schlägt die Ausstellung fehl, bleiben altes Zertifikat, Datei und Kamailio unberührt.
- **Agent und Skript:** `UMGEBUNG_ERLAUBT` um `SIP_GW_NAME`, `SIP_PUBLIC_DOMAIN`, `VERWALTUNG_NETZE`; `DIENSTE` um `traefik`. `install.sh` prüft 80/443, schreibt `TRAEFIK_IMAGE` (Testhilfe) in `.env`.

## Geprüft
| Prüfung | Ergebnis |
|---|---|
| `tests/run.sh` | 41 Dateien, alle ok |
| neue Tests | `test_traefik_dyn`, `test_auth_totp` (RFC-Vektoren, echter waitress-Server, gefälschtes XFF auch direkt an :8080), `test_acme_http`; Gegenproben der Fix-Runden rot belegt |
| Ende-zu-Ende `tests/installation/los.sh` | I1–I11 grün, 487 s |

| Ablauf | Beleg |
|---|---|
| I9 | Verwaltung von außen über HTTP und HTTPS 403, auch mit gefälschtem `X-Forwarded-For`/`X-Real-Ip`; `/client/v1/` erreichbar (401) |
| I10 | Zertifikat per HTTP-01 gegen Pebble: 443 und 5061 liefern es; zweite Ausstellung: neue Seriennummer ohne Neustart von Traefik und Kamailio |
| I11 | Von außen ohne Code 401, direkt an :8080 403 (auch mit Sitzung), mit Code 200 und Cookie `Secure`, derselbe Code noch einmal 401 |

## Fix-Welle nach dem Abschluss-Review
- **Kein Aussperren auf einem VPS:** `HOST_IP` gilt immer als Verwaltungsnetz (`traefik_dyn.host_netz`/`verwaltung_netze`, in `zugriff.oeffentlich` und in Traefiks `telrise-lan`), auch bei ungültigem `VERWALTUNG_NETZE`. web bekommt `HOST_IP`. Weg auf einem VPS: `ssh -L 8080:<HOST_IP>:8080`, dann `http://localhost:8080`; `install.sh` nennt den Befehl. Der E2E-Test setzt `HOST_IP/32` nicht mehr selbst.
- **Von außen nur mit TLS:** „Verwaltung von außen“ nur mit Zertifikat (400 „Erst ein Zertifikat ausstellen.“, Karte zeigt den Hinweis). Öffentliche Anfragen außer `OPEN_PATHS` nur über Traefik mit `X-Forwarded-Proto: https`, sonst 403 „Von außen nur über HTTPS“ (auch direkt an `WEB_PORT` und auch `/auth/local`, strenger als die Vorgabe). Router `telrise` auf :80 behält `telrise-lan` immer.
- **rtpengine** bekommt `SIP_GW_NAME`, `SIP_PUBLIC_DOMAIN` und `SIP_PUBLIC_IP` (wie `docker-compose.traefik.yml`). `SIP_PUBLIC_IP` nur von Hand in `.env`, nicht über den Agent: Der Entrypoint löst sonst den Gateway-Namen über 1.1.1.1 auf.
- **Update B1 → B2 durch den Agent von B1:** Der Agent von B2 legt beim Start `traefik/traefik.yml` aus seinem Image an (auch statt eines Ordners) und erzeugt traefik neu; `install.sh` ebenso.
- **Zurück auf einen Stand ohne Traefik:** danach `docker rm -f telrise-traefik`. `compose rm -sf traefik` (Vorgabe) geht nicht, weil die eingespielte Compose-Datei den Dienst nicht mehr kennt.
- **waitress-Threads:** während der Sperre 429 ohne Pause; die Pause nach Fehlversuchen nur für höchstens 4 Anfragen gleichzeitig. Eigener Router `telrise-anmeldung` (`/auth/`) mit Ratenbegrenzung 10/40.
- **Cookie `Secure`** über HTTPS (Einmal-Modus), LAN über :8080 ohne. Umgesetzt über das SessionInterface, weil Flask das Cookie erst nach `after_request` setzt.
- **Karte Zertifikat:** Texte je nach Methode, HTTP nur mit eigenem Traefik (`http_moeglich`); im CME-Stack weder Auswahl noch Speichern.
- **install.sh:** UDP 5067 in Portprüfung und Abschlussmeldung; scheitert `ss`, Abbruch statt „Ports frei“.
- **Agent:** Scheitert „Traefik neu erzeugen“, steht der Fehler im Auftrag; die neue Version bleibt.
- **Passwort ändern** erhöht `totp_gen`: andere Sitzungen von außen enden, die eigene bleibt.

## Entscheidungen
- Datei `telrise.yml` mit JSON-Inhalt: Der File-Provider ignoriert `.json` still (live belegt).
- Zertifikat als Inhalt in `telrise.yml`: Traefik beobachtet PEM-Dateien nicht, so wirkt eine Erneuerung ohne Neustart. Der Schlüssel liegt dadurch zweimal (0600, uid 10001).
- Nur IPv4-Ports; das Docker-Gateway `<netz>.1` gilt als öffentlich, ebenso ein Aufruf vom Host über 80/443. Der Host nimmt `WEB_PORT`.
- Sperre global statt je IP (verteilte Angriffe), das LAN bleibt frei.
- OIDC-Sitzungen sind von außen nie gültig.
- waitress verwarf `X-Forwarded-*`, 2FA und Sperre wirkten hinter Traefik zuerst nicht (im E2E gefunden): `clear_untrusted_proxy_headers=False` nur im Einmal-Modus. Im CME-Stack läuft ProxyFix aus demselben Grund leer; bewusst unverändert wegen `ANLAGE=cme`.
- Leeres `VERWALTUNG_NETZE` = Standardnetze; ein ungültiger Wert wird vom Agent abgelehnt.

## Zurückgestellt
- Ein Schreibfehler der Traefik-Datei steht nur im Protokoll, nicht in der Oberfläche.
- IPv6 von außen (braucht `enable_ipv6` und eine Prüfung der Herkunft).
- Die globale Sperre lässt sich nutzen, um die Anmeldung von außen zu blockieren (LAN bleibt frei).
- `TELRISE_ACME_SERVER` und `LEGO_CA_CERTIFICATES` (Testhilfen) gibt es nur in `.env`, nicht in der Oberfläche.
- Neues Geheimnis ersetzt ein vorhandenes nach der Bestätigung mit Passwort, aber ohne alten Code.

## Offen
- Echter leerer Server: Port 80/443 aus dem Internet, Let's Encrypt, Firewall für 5060/5061/5067.
- Karten „Anmeldung und Zugriff“ und Zertifikat im Browser (bisher nur `node --check` und API-Abläufe).
- B3 (Assistent, Modul-Seite), B4 (zentraler Push).
