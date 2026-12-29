**Deutsch** · [English](README.en.md)

# telrise-asterisk – Asterisk der Anlage hinter Kamailio

Das Image ist die Vermittlung der Anlage: Wählplan, Leitungen nach draußen, Voicemail, Ansagemenüs,
Konferenzräume, Warteschlangen, Fax und Aufzeichnung. Geräte melden sich nicht hier an, sondern an
Kamailio; Asterisk kennt dafür nur den Endpunkt `kamailio` und erreicht die Geräte über
`HOST_IP:5064`. Eingerichtet und bedient wird alles in telrise, von Hand ändert man hier nichts.

Asterisk 20.6 aus Ubuntu 24.04. Nur `res_aeap.so` wird mit `aeap/res_aeap.patch` neu gebaut; liefert
Ubuntu eine andere Version, scheitert der Bau absichtlich.

## Umgebung

| Variable | Bedeutung |
|---|---|
| `HOST_IP` | Adresse des Servers, steht nach draußen in SIP und SDP. Pflicht, sonst wartet der Container |
| `AMI_SECRET` | Kennwort für die Verbindung telrise → Asterisk (AMI). Pflicht, sonst wartet der Container |
| `ARI_PASS` | Kennwort des ARI-Benutzers `telrise` (KI-Empfang); leer = kein Benutzer |
| `SPRACHE_URL` | Dienst der Spracherkennung für Ansagemenüs (Standard `ws://sprache:9091`) |
| `RTP_START`, `RTP_END` | Sprachports (Standard 40200–40379) |
| `LOCAL_NET` | eigenes Netz; Standard ist das Docker-Netz des Containers |
| `ASTERISK_NOFILE` | Grenze für offene Dateien (Standard 65536) |

Mit einem anderen Wert als `ANLAGE=asterisk` startet Asterisk nicht: Den Betrieb vor einer Cisco CME
gibt es nicht mehr.

## Ports

| Port | Wofür |
|---|---|
| UDP 5080 | SIP von und zu Kamailio, nur im Docker-Netz |
| UDP 40200–40379 | Sprache (RTP), auf `HOST_IP` veröffentlicht |
| UDP 40380–40399 | Fax über T.38 (UDPTL), auf `HOST_IP` veröffentlicht |
| TCP 5038 | AMI für telrise, nur im Docker-Netz |
| TCP 8088 | HTTP/ARI für telrise, nur im Docker-Netz |

## Dateien

- `etc-anlage/*.conf` – Vorlagen (im Image unter `/opt/telrise`). `entrypoint.sh` setzt bei jedem Start
  `HOST_IP`, `AMI_SECRET`, `LOCAL_NET` und die Sprachports ein und schreibt sie nach `/etc/asterisk`,
  dazu `aeap.conf` und `ari.conf`. Module lädt Asterisk einzeln (`modules.conf`, `autoload=no`).
- `/etc/asterisk/telrise` (Volume `config`) – was telrise schreibt: `extensions_anlage.conf`,
  `pjsip_anlage.conf`, `confbridge_anlage.conf`, `extensions_confwait.conf`, `mailboxes.conf`,
  `queues.conf`, `musiconhold.conf`, Ansagen in `sounds/`, Wartemusik in `moh/`. Fehlende Dateien legt
  das Startskript leer an.
- `/var/spool/asterisk/voicemail` (Volume `spool`) – Nachrichten, Faxe in `fax/`
- `/var/lib/asterisk` (Volume `asterisk`) – AstDB. Beim Start bleiben nur die heute verbrauchten
  Minuten der Leitungen.
- `/var/spool/asterisk/aufnahme` (Volume `aufnahmen`) – Aufzeichnungen für den Recorder;
  `aufnahme-fertig` meldet das Ende einer Aufnahme (siehe `recorder/README.md`)
- `vm-mail.py`, `fax-mail.py` – Mails zu Voicemail und Fax, Texte in `sprachen/`
- `ansagen/` – Voicemail-Ansagen je wählbarer Stimme

Asterisk läuft mit uid 10001 wie telrise und der Recorder. Beim Anhalten legt das Startskript erst alle
Gespräche auf.

Fehlersuche: `docker exec -it telrise-asterisk asterisk -rvvv`, dort z. B. `pjsip set logger on`,
`pjsip show registrations` oder `voicemail show users`.
