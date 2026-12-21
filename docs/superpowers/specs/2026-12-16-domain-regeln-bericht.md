# Domain-Regeln und Adressen ohne CME – Bericht (16.12.)

Zweig `domain-regeln` (ab `main` 5c5a8a8). Entwurf: `2026-12-16-blf-chat-domains-design.md`, Schritt 1.

## Was gebaut ist

- **Regel** (`domains.py`): DB-Dokument `domains` = Modus `alle` (Standard), `nur`, `ausser` plus Liste. Einträge `example.com` oder `*.example.com` (nur Unterdomains), klein, Punycode, ohne Endpunkt; IPs, `*`, `*.com` abgelehnt, höchstens 200. Modus „nur“ mit leerer Liste sperrt alle fremden Domains.
- **API und Karte:** `GET/PUT /api/domains`, `POST /api/domains/pruefen`, `static/domains.js` (Karte „Adressen nach draußen“, Tab Anlage ohne CME, Tab Softphone mit CME, Warnung bei leerer „nur“-Liste).
- **Weg zu Kamailio:** `sip-aliases` bekommt `@m` und `@x`-Zeilen, `passwd2htable.py` legt sie in die htable `alias`.
- **Prüfung in Kamailio:** `route[DOMAIN_PRUEFEN]` an `FROM_OUTSIDE`, `TO_EXT_OUT` und `CME_TO_EXT` (nur mit CME). Ablehnung `403 Domain nicht erlaubt`, Protokoll nur mit Domain, kein F2B. Eigene Domains immer erlaubt: `SIP_PUBLIC_DOMAIN`, `SIP_GW_NAME`, weitere SIP-Domains und **`SIP_DOMAIN` (Realm)** (Zusatz gegenüber dem Plan, damit „nur“ die eigenen Apps über TLS nicht sperrt). Mit CME ändert sich `kamailio.cfg` nur um die Route und ihre Aufrufe (`tests/daten/kamailio-vorher.cfg`).
- **Ohne CME:** Adressen von draußen gehen an Asterisk auf die Extension `adresse` (`X-Telrise-Ziel` nur Ziffern, `X-Telrise-Adresse` = Absender); `[von-adresse]` (`waehlplan.py`) kennt nur Anschlüsse, Gruppen, Menüs und Räume. Ausgehend schickt Kamailio direkt nach draußen. Kein `*9`, `CME_TO_EXT` und `FROM_EXT_CONF` bleiben 403.

## Sicherheitsentscheidungen

- **Strenge Absenderprüfung:** `X-Telrise-Adresse` nur bei `^[a-z0-9+][a-z0-9._+-]*@[a-z0-9][a-z0-9.-]*$`. Exotische Benutzerteile (`%`, `!`, `~`) bekommen 403 „Absender nicht unterstuetzt“. Der Alias-Wert muss nur aus Ziffern bestehen (sonst 404 mit F2B).
- **FILTER-Zeichensatz `-a-z0-9._+@`:** Der Bindestrich muss vorn stehen. Am Ende gilt er in Asterisk als Bereich ab `@` und fällt weg (aus `my-firm.de` würde `myfirm.de`); in Asterisk geprüft.
- **Gefälschte Kopfzeilen:** `GERAET_HDR` entfernt `X-Telrise-Ziel` und `X-Telrise-Adresse` von Geräten und Anrufern draußen, `TO_EXT_OUT` vor dem Weg hinaus. `[anrufer]` überspringt bei gesetzter `ADRESSE` die Gerätezuordnung (keine Rechte für Adress-Anrufer, auch nicht per Menü-Taste oder REFER).
- **REFER von draußen** in einem Gespräch über eine Adresse: 403 „Verbinden nicht erlaubt“, ohne CME in beide Richtungen: Anrufer draußen (`ext` 1/2) und seit dem Schluss-Fix auch die Gegenstelle eines Anrufs nach draußen (`ext` 3, Absender nicht die App in `xo`). Vorher reichte Kamailio deren REFER an das Gerät weiter; ein Tischtelefon, das Blind Transfer befolgt (Gigaset, Cisco), hätte dann mit eigenen Rechten gewählt, auch Leitungen und 110 (D8).
- **Mit CME bleibt die alte Lücke:** Dort reicht Kamailio ein REFER der Gegenstelle (Adressanruf, auch `ext` 1/2) wie vor diesem Zweig an Gerät bzw. CME weiter (`kamailio.cfg` mit CME Zeichen für Zeichen gleich). Nicht neu, nicht behoben.
- **Eigene Domain mit Punkt am Ende** (`anna@anlage.test.`): `TO_EXT_OUT` normalisiert ohne CME (klein, ein Punkt weg) und antwortet bei eigener Domain (`SIP_DOMAIN`, `SIP_PUBLIC_DOMAIN`, `SIP_GW_NAME`, `@d`) mit 404 „Nicht gefunden“, statt hinauszuwählen (D3).
- Ohne `X-Telrise-Adresse` legt `[von-adresse]` auf; die Extension `adresse` selbst endet mit Hangup.

## Grenzen

- Der Absender (From) ist fälschbar: Die Regel ist Richtlinie, kein Schutz gegen vorgetäuschte erlaubte Domains.
- Ohne CME laufen ausgehende Adressanrufe an Asterisk vorbei: keine Aufzeichnung, keine Minutengrenzen, kein Halten über `halten.py`. Übernehmen per Replaces eines solchen Gesprächs geht nicht. Ausgehende klingeln höchstens 30 s (`fr_inv_timer`), nicht 125 s. Eingehende (`FROM_EXT`) klingeln seit dem Schluss-Fix wie interne bis 125 s (`t_set_fr(125000, 5000)`), die Klingeldauer bestimmt Asterisk (D9). Rückruf vom Tischtelefon an Adressen ohne CME offen.
- Ausnahme `SIP_DOMAIN`: Eine fremde Gegenstelle, deren From-Domain gleich dem Realm ist (z. B. `cme.local`), kommt auch im Modus „nur“ durch.
- Domains in Kamailio: `SIP_PUBLIC_DOMAIN` und `SIP_GW_NAME` setzt `entrypoint.sh` klein ein (Schluss-Fix); `SIP_DOMAIN` bleibt wie gesetzt (Realm des Digest, telrise rechnet die HA1 damit), bei Großbuchstaben nur eine Warnung im Protokoll. IDN wandelt Kamailio nicht in Punycode: Eine Gegenstelle mit Umlaut-Domain im From trifft einen Eintrag `xn--…` nicht (telrise speichert Punycode).
- Punkte am Ende: telrise und Kamailio entfernen genau einen (`x.test..` ist ungültig).
- Die Karte zeigt „aktiv“, sobald `SIP_PUBLIC_DOMAIN` gesetzt ist, auch ohne Zertifikat (dann läuft Kamailio ohne `WITH_EXT`, die Regel wirkt nicht).
- D7 endet mit 404 von Asterisk statt 403 (verrät, dass die Adresse existiert und kein Ziel hat).
- `kamailio -c` findet Syntax- und Modulfehler, keine falschen Routennamen.

## Testanlage

- Gegenstelle `gegenstelle` (.32): Asterisk nur mit TLS 5061 (selbstsigniert), Endpunkte `anlage` und `gesperrt`, Anrufe per AMI-Originate mit gefälschten Kopfzeilen, eigener DNS `dns.py` (nur A-Einträge; `extra_hosts` genügt nicht, Kamailio und Asterisk lesen `/etc/hosts` nicht).
- Kamailio der Testanlage läuft jetzt immer `WITH_EXT` (`SIP_PUBLIC_DOMAIN=anlage.test`, `SIP_GW_NAME=sip.anlage.test`, Zertifikat per openssl im Container).
- Neuer Modus `OHNE_EXT=1` (`docker-compose.ohne-ext.yml`): D-Abläufe übersprungen, Lauf scheitert, wenn Kamailio „von außen“ meldet. Ein voller Lauf hängt `OHNE_EXT=1 los.sh S1 S4 S12 A1 E1` an; das Skript ruft sich dafür über seinen absoluten Pfad auf, Protokolle des angehängten Laufs in `/tmp/anlagetest-ohne-ext*.log` (überschreiben die des vollen Laufs nicht). Im Schluss-Fix erstmals im vollen Lauf gelaufen.
- `los.sh` prüft vor den Abläufen `kamailio -c` mit und ohne `WITH_EXT`.
- Abläufe D1–D9: Ton und Kopfzeilen, Modi, Groß-/Kleinschreibung, `*.x` trifft nur Unterdomains, eigene Domain mit Punkt am Ende → 404 (D3), kein Leck von Name und Nummer an die Gegenstelle (D4, mit 200 im Verlauf), 403 und gleicher Asterisk-Zähler, gefälschte Kopfzeilen wirkungslos, Alias auf 110 endet bei Asterisk, D8: REFER der Gegenstelle bei einem Anruf nach draußen → 403, kein REFER am Gerät, nichts beim Amt, D9: Adressanruf von draußen klingelt nach 36 s noch.
- Die Testanlage läuft mit `SIP_DOMAIN` = `SIP_PUBLIC_DOMAIN` (`anlage.test`); verschiedene Domains sind nicht getestet.

## Geprüft

- Voller `tests/anlage/los.sh` (Task 7): 103/103 ok, danach D7 neu (ok, 404 von Asterisk), `OHNE_EXT=1 los.sh S1 S4 S12 A1 E1` ok.
- Schluss-Fix: voller `tests/anlage/los.sh` ohne Argumente 106/106 ok (mit D8, D9), danach das angehängte `OHNE_EXT=1` S1 S4 S12 A1 E1 5/5 ok, `kamailio -c` in beiden Läufen ok, rc 0. Vor dem Fix (Vorlage aus HEAD) scheiterten D3 (`anna@anlage.test.` → 478), D8 und D9 (nach 36 s beendet).
- `tests/run.sh`: 48 von 48 Testdateien ok (Schluss-Fix). In Task 8 zeigte ein erster Lauf parallel zu einem anderen Hintergrundjob einmal eine FEHLER-Zeile, der saubere Wiederholungslauf nicht; Ursache nicht untersucht.
- Karte im Tab Softphone mit CME (Demo) am 16.12. im Browser gesehen.

## Nicht geprüft

- Keine echte Gegenstelle, keine echten Geräte.
- Die Karte im Tab Anlage ohne CME wurde nicht im Browser angesehen.
- Adressanrufe von draußen an Gruppen, Menüs und Räume: nur der Wählplan-Unit-Test (`[von-adresse]`), kein Ablauf Ende zu Ende (D-Abläufe rufen nur `anna` → 21 und `notruf` → 110).
- **CME-Betrieb mit Webex nicht getestet.** Nach Merge und Ausrollen: Webex-Anruf an die eigene Adresse mit Modus „alle“ und mit „ausser [webex.com]“. Das braucht die Freigabe des Nutzers und darf nicht während eines laufenden Tests geschehen. Ergebnis hier nachtragen.
