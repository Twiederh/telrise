# Versuch ohne CME – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Nachweisen, dass zwei Apps und das Gigaset ohne CME gemeinsam klingeln, halten und übernehmen können, und die Ergebnisse in einem Bericht festhalten.

**Architecture:** Eine eigene Linux-VM betreibt Kamailio, rtpengine und push-relay unverändert aus dem Repo und dazu einen neuen Asterisk. Kamailio bekommt als `CME_IP` die feste Adresse des Asterisk-Containers und behandelt ihn damit wie die CME. Ein kleiner Dienst liest gehaltene Gespräche aus Asterisk (AMI) und ersetzt für die Apps telrise.

**Tech Stack:** Docker Compose, Kamailio, rtpengine, Asterisk 20 (Ubuntu 24.04), Python 3 nur mit Standardbibliothek, Telrise Softphone (baresip).

**Spec:** [docs/superpowers/specs/2026-12-12-eigenstaendige-anlage-design.md](../specs/2026-12-12-eigenstaendige-anlage-design.md), Abschnitte 4.1, 4.2 und 11 (Teilprojekt 1)

## Global Constraints

- Wegwerf-Aufbau: alles in `versuch/` auf dem Branch `versuch-ohne-cme`. Nach `main` kommt nur der Bericht.
- cme-server, die CME und der laufende Stack werden nicht verändert. `.github/workflows` bleibt unangetastet.
- `kamailio/`, `rtpengine/` und `push-relay/` werden unverändert benutzt. Muss dort etwas geändert werden, ist das ein Befund für den Bericht.
- Container heißen `versuch-*`, nie `cme-*`.
- Keine Passwörter, Schlüssel oder E-Mail-Adressen im Repo. Zufällige Testpasswörter liegen nur auf der VM in `versuch/data/` (in `.gitignore`).
- SIP-Domain `lab.test`. Nummern: `21` (Shared Line), `22` und `23` (Gegenstellen), `*8` (gehaltenes Gespräch holen).
- Ports: Apps 5062 TCP/UDP, Kamailio → Asterisk 5064 UDP, labweb 8090 TCP, rtpengine 40000–40199 UDP.
- Texte, Protokolle und Commits auf Deutsch. Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Was von Max gebraucht wird

| Wann | Was |
|---|---|
| Vor Aufgabe 1 | VM mit Debian 12 oder Ubuntu 24.04 (x86-64, 2 Kerne, 2 GB RAM, 15 GB Platte) im LAN, SSH-Zugang, Freigabe für die Docker-Installation |
| Aufgabe 5 | iPad für den Versuch, am Mac angeschlossen. Der APNs-Schlüssel wird von Max selbst auf die VM kopiert |
| Aufgabe 6 | Zweites SIP-Konto am Gigaset N610, von Max eingetragen |

Das iPhone bleibt an der echten Anlage. iPad und Mac-App hängen während ihrer Tests am Versuch und werden danach per QR-Code aus telrise zurückgestellt.

## Review Focus

1. Eine fremde Nummer schickt `Replaces` für ein Gespräch der 21: Sie darf es nicht bekommen. (Test in Aufgabe 3)
2. Der Anrufer legt auf, während er gehalten wird, und jemand übernimmt danach: Der Versuch endet sauber mit einem Fehler, nicht mit einem toten Gespräch. (Aufgabe 3)
3. Ein übernommenes Gespräch wird erneut gehalten und zurückgeholt: Das geht beliebig oft. (Aufgabe 4)
4. Zwei gehaltene Gespräche auf derselben Nummer: Keines geht verloren, `*8` holt das zuletzt gehaltene. (Aufgabe 4)
5. Ein Gerät ruft die eigene Nummer an (an der CME ein bekannter Stolperstein): Die anderen Geräte klingeln, Halten wird gemeldet. (Aufgabe 4)

## Dateien

| Datei | Aufgabe |
|---|---|
| `versuch/docker-compose.yml` | Stack mit festem Netz `172.30.77.0/24`, Asterisk auf `172.30.77.10` |
| `versuch/asterisk/Dockerfile`, `versuch/asterisk/etc/*.conf` | schlanker Asterisk: PJSIP, Dial, Bridge, Wartemusik, AMI |
| `versuch/setup.py` | erzeugt Testpasswörter, `flexisip-passwd`, AMI-Passwort, `.env` |
| `versuch/sipclient.py` | Test-Telefon in Python (UDP, Digest, G.711 A-law, Halten, `Replaces`) |
| `versuch/szenarien.py` | automatische Abläufe S1–S11, Ausgabe als Tabelle |
| `versuch/holdwatch.py` | liest Halten/Fortsetzen/Ende aus dem AMI, pflegt `held/<nummer>` in der AstDB |
| `versuch/labweb.py` | Ersatz für `/client/v1/...` aus telrise |
| `versuch/tests/test_*.py` | Tests ohne Netz |
| `docs/superpowers/specs/2026-12-12-versuch-ohne-cme-bericht.md` | Bericht (kommt nach `main`) |

---

### Task 1: Stack auf der VM

**Files:**
- Create: `versuch/docker-compose.yml`, `versuch/asterisk/Dockerfile`, `versuch/asterisk/etc/{pjsip,extensions,modules,manager,rtp,musiconhold,logger}.conf`, `versuch/setup.py`, `versuch/.gitignore`
- Test: `versuch/tests/test_setup.py`

**Interfaces:**
- Produces: `setup.passwd_lines(devices: dict[str, tuple[str, str]], realm: str) -> str` (Gerät → (Nummer, Passwort)); `versuch/data/devices.json` in derselben Form; `.env` mit `HOST_IP`, `AMI_SECRET`, `APP_TOKEN`
- Geräte: `LABa`, `LABb`, `LABipad`, `LABmac`, `LABgig` → `21`; `LABc` → `22`; `LABd` → `23`

- [ ] **Step 1: Branch anlegen** – `git switch -c versuch-ohne-cme`

- [ ] **Step 2: Test schreiben**

```python
def test_passwd_lines():
    ha1 = hashlib.md5(b"LABa:lab.test:geheim").hexdigest()
    text = setup.passwd_lines({"LABa": ("21", "geheim")}, "lab.test")
    assert text == f"version:1\n21@lab.test md5:{ha1} ; LABa\n"

def test_kamailio_liest_die_datei(tmp_path):
    # kamailio/passwd2htable.py aus dem Repo muss die Datei annehmen
    (tmp_path / "p").write_text(setup.passwd_lines({"LABa": ("21", "geheim")}, "lab.test"))
    r = subprocess.run([sys.executable, "kamailio/passwd2htable.py", tmp_path / "p", tmp_path / "db"])
    assert r.returncode == 0
    assert "laba:0:0:21:0" in (tmp_path / "db" / "subs_num").read_text()
```

Das Repo nutzt kein pytest. Die Tests laufen wie die vorhandenen als Skript mit `python3 versuch/tests/test_setup.py`.

- [ ] **Step 3: Test laufen lassen**, erwartet: Fehler, `setup` fehlt

- [ ] **Step 4: `setup.py` schreiben.** Aufruf `python3 setup.py <HOST_IP>`. Ein zweiter Lauf behält vorhandene Passwörter. Dateien in `data/` mit Modus 0600, außer `flexisip-passwd` (muss im Container lesbar sein).

- [ ] **Step 5: Asterisk-Konfiguration.** Grundlage ist `asterisk/etc/`, ohne Voicemail, Fax und Warteschlangen. Abweichungen:
  - `modules.conf` zusätzlich `res_pjsip_refer.so` (verarbeitet `Replaces`), `app_db.so`, `func_db.so`
  - `pjsip.conf`: ein Transport UDP 5060 **ohne** `external_*`-Adressen; ein Endpunkt `kamailio` mit `identify` auf `HOST_IP` und `172.30.77.1`, `aor`-Contact `sip:HOST_IP:5064`, `direct_media=no`, `allow=g722,alaw,ulaw`, `context=lab`
  - `manager.conf`: Benutzer `lab`, Rechte lesen `call,reporting`, schreiben `system,call,reporting`, nur aus `172.30.77.0/24`
  - `extensions.conf`:

```
[lab]
exten => _2X,1,Set(LAB_NUM=${CALLERID(num)})
 same => n,Dial(PJSIP/${EXTEN}@kamailio,60,b(leg^s^1(${EXTEN})))
 same => n,Hangup()
exten => *8,1,Set(LAB_NUM=${CALLERID(num)})
 same => n,Set(P=${DB(held/${CALLERID(num)})})
 same => n,GotoIf($["${P}" = ""]?leer)
 same => n,Answer()
 same => n,Bridge(${P})
 same => n,Hangup()
 same => n(leer),Hangup(1)

[leg]
exten => s,1,Set(LAB_NUM=${ARG1})
 same => n,Return()
```

- [ ] **Step 6: `docker-compose.yml`.** Dienste `versuch-asterisk`, `versuch-kamailio`, `versuch-rtpengine`, `versuch-relay`. Kamailio, rtpengine und Relay mit `network_mode: host` und `build: ../<ordner>`. Kamailio: `CME_IP=172.30.77.10`, `SIP_DOMAIN=lab.test`, `SIP_PORT=5062`, `B2BUA_PORT=5064`, `F2B=0`, `SHARED_LINE_PORT=5074`, ohne `SIP_PUBLIC_DOMAIN`. `./data` liegt als `/data/push` in Kamailio und als `/data` im Relay. Kein Dienst mit `restart: always`.

- [ ] **Step 7: Auf der VM starten**

```bash
rsync -a --exclude data versuch kamailio rtpengine push-relay "$LAB_HOST":telrise-versuch/
ssh "$LAB_HOST" 'cd telrise-versuch/versuch && python3 setup.py "$(hostname -I | cut -d" " -f1)" && docker compose up -d --build'
```

- [ ] **Step 8: Prüfen**

```bash
ssh "$LAB_HOST" 'cd telrise-versuch/versuch; docker compose ps; docker exec versuch-asterisk asterisk -rx "module show like refer"; docker exec versuch-asterisk asterisk -rx "pjsip show endpoint kamailio"'
```

Erwartet: vier Container laufen, `res_pjsip_refer.so` ist `Running`, der Endpunkt ist vorhanden.

- [ ] **Step 9: Commit** – „Versuch: Stack mit Asterisk statt CME“

---

### Task 2: Test-Telefon, interner Anruf, gemeinsames Klingeln

**Files:**
- Create: `versuch/sipclient.py`, `versuch/szenarien.py`
- Test: `versuch/tests/test_sipclient.py`

**Interfaces:**
- Consumes: `data/devices.json`
- Produces:

```python
def digest_response(user, realm, password, method, uri, nonce, qop=None, nc="00000001", cnonce="") -> str
def parse_message(raw: bytes) -> Message          # .start, .header(name) -> str, .body, .status -> int | None

class Phone:
    def __init__(self, device: str, number: str, password: str, server: tuple[str, int],
                 domain: str, local_ip: str, port: int, tone: int)   # tone: Byte, das als RTP gesendet wird
    def register(self) -> int                     # Statuscode
    def call(self, number: str, replaces: str | None = None) -> Dialog
    def wait_incoming(self, timeout: float = 5) -> Dialog | None
    def close(self) -> None

class Dialog:
    call_id: str; local_tag: str; remote_tag: str
    state: str                                    # "ringing" | "up" | "held" | "ended"
    status: int                                   # letzter Statuscode
    def answer(self) -> None
    def hold(self) -> int; def resume(self) -> int
    def hangup(self) -> None
    def wait_state(self, state: str, timeout: float = 5) -> bool
    def hears(self, timeout: float = 3) -> set[int]   # empfangene Ton-Bytes der letzten Sekunde
```

Die Anmeldung läuft **ohne** `+sip.instance`. Kamailio entfernt sonst Anmeldungen mit derselben IP, und alle Test-Telefone laufen auf der VM.

- [ ] **Step 1: Tests schreiben**

```python
def test_digest_rfc2617():
    assert digest_response("Mufasa", "testrealm@host.com", "Circle Of Life", "GET", "/dir/index.html",
        "dcd98b7102dd2f0e8b11d0f600bfb0c093", "auth", "00000001", "0a4f113b") == "6629fae49393a05397450978507c4ef1"

def test_parse_antwort():
    m = parse_message(b"SIP/2.0 180 Ringing\r\nTo: <sip:21@lab.test>;tag=abc\r\nv: x\r\n\r\n")
    assert m.status == 180 and m.header("to").endswith("tag=abc")

def test_hold_sdp_ist_sendonly():
    assert "a=sendonly" in build_sdp("192.0.2.1", 20000, hold=True)
    assert "a=sendrecv" in build_sdp("192.0.2.1", 20000, hold=False)
```

- [ ] **Step 2: Laufen lassen**, erwartet: Fehler, Modul fehlt

- [ ] **Step 3: `sipclient.py` schreiben.** Ein Empfangs-Thread je Telefon. Antwortet auf `OPTIONS`/`NOTIFY` mit 200, auf `CANCEL` mit 200 und 487, auf re-INVITEs mit passendem SDP. Anfragen werden nach RFC 3261 über UDP wiederholt. RTP mit Payload 8, 20 ms, 160-mal das Ton-Byte.

- [ ] **Step 4: Tests laufen lassen**, erwartet: alle bestanden

- [ ] **Step 5: Szenarien S1 und S2 schreiben.** `szenarien.py` startet je Szenario frische Telefone und gibt `S1 ok` bzw. `S1 FEHLER <Grund>` aus. Exit 1 bei Fehlern.
  - **S1 interner Anruf:** `LABc` ruft `21`, `LABa` nimmt an. `a.hears() == {c.tone}`, `c.hears() == {a.tone}`. `LABc` legt auf, beide `ended`.
  - **S2 gemeinsames Klingeln:** `LABa` und `LABb` klingeln beide. `LABb` nimmt an, `LABa` ist nach spätestens 2 s `ended`.

- [ ] **Step 6: Auf der VM laufen lassen**

```bash
ssh "$LAB_HOST" 'cd telrise-versuch/versuch && python3 szenarien.py S1 S2'
```

Erwartet: `S1 ok`, `S2 ok`. Antwortet Kamailio Asterisk mit 407, kommt Asterisk nicht mit `172.30.77.10` an. Dann mit `docker exec versuch-kamailio` und `tcpdump` die Absenderadresse prüfen und `CME_IP` anpassen.

- [ ] **Step 7: Commit** – „Versuch: Test-Telefon, interner Anruf und gemeinsames Klingeln“

---

### Task 3: Halten und Übernehmen mit Replaces

**Files:**
- Modify: `versuch/szenarien.py`
- Modify: `versuch/sipclient.py`
- Test: `versuch/tests/test_sipclient.py`

**Interfaces:**
- Produces: `replaces(d: Dialog, order: str) -> str`. `order="rfc"`: `to-tag` ist das Tag von Asterisk. `order="cme"`: `to-tag` ist das Tag des haltenden Geräts, wie es die Apps heute schicken.

- [ ] **Step 1: Test schreiben**

```python
def test_replaces_reihenfolge():
    d = Dialog.__new__(Dialog); d.call_id, d.local_tag, d.remote_tag = "c1", "geraet", "asterisk"
    assert replaces(d, "rfc") == "c1;to-tag=asterisk;from-tag=geraet"
    assert replaces(d, "cme") == "c1;to-tag=geraet;from-tag=asterisk"
```

- [ ] **Step 2: Laufen lassen** (Fehler), **Funktion schreiben**, **erneut laufen lassen** (bestanden)

- [ ] **Step 3: Szenarien schreiben**
  - **S3 Halten:** `LABc` ↔ `LABa`. `a.hold() == 200`, `LABc` hört den Ton von `LABa` nicht mehr. `a.resume() == 200`, beide hören sich wieder.
  - **S4 Übernehmen:** `LABa` hält, `LABb` ruft `22` mit `replaces(a, "rfc")`. `LABb` ist `up`, `LABa` ist `ended`, `LABb` und `LABc` hören sich, `LABc` hat kein neues Gespräch bekommen. Zweimal ausführen: `LABc` ruft an, und `LABa` ruft an.
  - **S5 Reihenfolge der CME:** wie S4 mit `order="cme"`. Das Szenario ist ein Messwert: Es gibt nur den Statuscode aus. Erwartet wird 481.
  - **S6 fremde Nummer:** `LABd` (23) schickt `Replaces` für das Gespräch der 21. Gewünscht ist eine Ablehnung, `LABa` behält das Gespräch. Gibt `S6 LÜCKE` aus, wenn die Übernahme klappt, und zählt dann nicht als Fehler des Laufs.
  - **S7 Anrufer weg:** `LABa` hält, `LABc` legt auf, `LABb` übernimmt. Statuscode ab 400, `LABb` ist `ended`.

- [ ] **Step 4: Auf der VM laufen lassen** – `python3 szenarien.py S3 S4 S5 S6 S7`. Erwartet: S3, S4 und S7 `ok`, S5 ein Statuscode, S6 `ok` oder `LÜCKE`.

- [ ] **Step 5: Falls S4 scheitert**, superpowers:systematic-debugging anwenden. Belege: `pjsip set logger on` in Asterisk und das Kamailio-Protokoll. Zuerst prüfen, ob Call-ID und Tags bei Asterisk dieselben sind wie beim Gerät (topos). Lässt es sich nicht ohne Änderung an Kamailio lösen, das Ergebnis festhalten und mit Aufgabe 4 weitermachen. `*8` ist der zweite Weg.

- [ ] **Step 6: Commit** – „Versuch: Halten und Übernehmen mit Replaces“

---

### Task 4: Gehaltene Gespräche erkennen, `*8`

**Files:**
- Create: `versuch/holdwatch.py`
- Modify: `versuch/szenarien.py`, `versuch/docker-compose.yml` (Dienst `versuch-labweb` im Netz `172.30.77.0/24`, Port 8090; startet vorerst `holdwatch.py`)
- Test: `versuch/tests/test_holdwatch.py`

**Interfaces:**
- Produces:

```python
@dataclass
class Held:
    number: str; channel: str; peer: str
    call_id: str; local_tag: str; remote_tag: str    # aus Sicht von Asterisk
    remote_number: str; remote_name: str

class HoldWatch:
    def __init__(self, ami, on_held: Callable[[Held], None], on_end: Callable[[Held], None])
    def handle(self, event: dict[str, str]) -> None
    def held(self, number: str) -> list[Held]        # zuletzt gehaltenes am Ende
```

`ami` hat `getvar(channel, name) -> str`, `dbput(family, key, value)`, `dbdel(family, key)`.

Asterisk kennt alle Angaben selbst: `BRIDGEPEER` für die Gegenseite und `CHANNEL(pjsip,call-id)`, `CHANNEL(pjsip,local_tag)`, `CHANNEL(pjsip,remote_tag)`. Damit braucht es weder die Meldung der App noch eine Auswertung in Kamailio.

- [ ] **Step 1: Tests schreiben** (mit einem `FakeAMI`, das Variablen aus einem dict liefert und `db` als dict führt)

```python
def test_halten_setzt_gegenseite():
    hw.handle({"Event": "Hold", "Channel": "PJSIP/kamailio-1", "CallerIDNum": "21",
               "ConnectedLineNum": "22", "ConnectedLineName": "Carla"})
    assert ami.db["held/21"] == "PJSIP/kamailio-2"
    assert ended == [] and started[0].local_tag == "ast-tag"

def test_ohne_lab_num_gilt_calleridnum()      # übernommenes Gespräch: Wählplan lief nicht, LAB_NUM leer
def test_fortsetzen_loescht_eintrag()         # Event "Unhold": db leer, on_end einmal
def test_auflegen_der_gegenseite_loescht()    # Event "Hangup" mit Channel == peer
def test_zwei_gehaltene_letztes_gewinnt()     # zwei Hold für 21: db zeigt auf das zweite; nach dessen Unhold auf das erste
def test_unbekanntes_hangup_ist_egal()        # keine Ausnahme, kein Callback
```

- [ ] **Step 2: Laufen lassen** (Fehler), **`holdwatch.py` schreiben**, **erneut laufen lassen** (bestanden). Die Nummer ist `LAB_NUM`, sonst `CallerIDNum` aus dem Ereignis. Die AMI-Verbindung baut sich nach einem Abbruch selbst neu auf.

- [ ] **Step 3: Szenarien schreiben**
  - **S8 Holen mit `*8`:** `LABa` hält, `LABb` ruft `*8`. Dieselben Erwartungen wie S4, in beiden Anrufrichtungen.
  - **S9 mehrfach:** `LABa` hält, `LABb` übernimmt mit `Replaces` und hält, `LABa` holt es mit `*8`. `LABa` und `LABc` hören sich.
  - **S10 zwei gehaltene:** `LABa` hält `22`, dann `23`. `LABb` ruft `*8` und hört `LABd`. `LABb` legt auf, ruft wieder `*8` und hört `LABc`.
  - **S11 eigene Nummer:** `LABa` ruft `21`. `LABb` klingelt und nimmt an, `LABb` hält, der Dienst meldet das Halten für 21.

- [ ] **Step 4: Auf der VM laufen lassen** – `python3 szenarien.py` (alle). Erwartet: S1–S4 und S7–S11 `ok`.

- [ ] **Step 5: Commit** – „Versuch: gehaltene Gespräche aus Asterisk, Holen mit *8“

---

### Task 5: Echte Apps und Push

**Files:**
- Create: `versuch/labweb.py`
- Modify: `versuch/docker-compose.yml` (`versuch-labweb` startet `labweb.py`, das `HoldWatch` enthält)
- Modify: `softphone/Telrise/Resources/Info.plist` (nur auf dem Branch: `NSAppTransportSecurity` mit `NSAllowsLocalNetworking`, wie in der Mac-App)
- Test: `versuch/tests/test_labweb.py`

**Interfaces:**
- Consumes: `HoldWatch`, `Held`, `data/devices.json`, `APP_TOKEN`
- Produces: HTTP auf 8090, Anmeldung mit `Authorization: Bearer <APP_TOKEN>`

| Aufruf | Antwort |
|---|---|
| `GET /client/v1/info` | Felder wie `phoneapp.client_info`: `gateway` = `HOST_IP`, 5062, `tcp`; `cme_host` = `lab.test`; `cme_ip` leer; `mobile_auth` aus `devices.json`; `localpush.host` leer; `recording.available` false |
| `GET /client/v1/events` | Long-Poll wie `phoneapp.client_events`, Ereignisse `held` und `heldEnd` |
| `POST /client/v1/push` | merkt Token und Umgebung je Gerät in `data/tokens.json` |
| `POST /client/v1/held` | merkt nur, welches Gerät die Call-ID hält |
| `GET /client/v1/calls`, `voicemail`, `recordings` | leere Listen |

- [ ] **Step 1: Tests schreiben**

```python
def test_info_hat_alle_felder_der_app()      # Schlüssel aus ClientAPI.Info, gateway.transport == "tcp", mobile_auth.username == "LABipad"
def test_ohne_schluessel_401()
def test_held_ereignis_passt_zu_takeover():
    # SIPManager.takeOver schickt to-tag=localTag;from-tag=remoteTag, Asterisk braucht sein eigenes Tag als to-tag
    ev = labweb.held_event(Held("21", "ch1", "ch2", "c1", "asterisk", "geraet", "22", "Carla"))
    assert ev["localTag"] == "asterisk" and ev["remoteTag"] == "geraet"
    assert ev["remoteURI"] == "sip:22@lab.test" and ev["type"] == "held"
def test_haltendes_geraet_bekommt_keinen_push()   # POST /held mit LABipad: kein Auftrag in data/outbox für LABipad
def test_outbox_format()                          # Felder wie phoneapp.queue_push, Kategorie HELD_CALL
```

- [ ] **Step 2: Laufen lassen** (Fehler), **`labweb.py` schreiben** (`ThreadingHTTPServer`), **erneut laufen lassen** (bestanden). Der Auftrag für die Mitteilung geht 1 s nach dem Halten raus, damit das haltende Gerät bekannt ist.

- [ ] **Step 3: Einrichtungs-Links erzeugen.** `setup.py --link LABmac` und `--link LABipad` geben `telrise://setup?url=http://<HOST_IP>:8090&key=…&ext=21&device=…` nur auf der VM aus. Max öffnet sie selbst.

- [ ] **Step 4: APNs-Schlüssel.** Max kopiert `apns/` (Schlüssel und `apns.json`) aus dem Volume `softphone-data` nach `versuch/data/apns/` auf der VM. Danach `docker logs versuch-relay`: keine Meldung „APNs nicht konfiguriert“ beim ersten Push.

- [ ] **Step 5: iPad-App bauen und installieren.** Vorher committen, dann `cd softphone; ONLY=ios SIGN=1 zsh build.command` und mit `xcrun devicectl device install app` aufs iPad. Die Build-Nummer in den Bericht schreiben. Die Mac-App bleibt unverändert, sie braucht nur den Link.

- [ ] **Step 6: Mit Max testen**, Ergebnis je Zeile notieren

| Nr. | Ablauf | Erwartet |
|---|---|---|
| G1 | 22 ruft 21, iPad gesperrt und App im Hintergrund | iPad und Mac klingeln, Ton in beide Richtungen |
| G2 | iPad nimmt an | Mac hört auf zu klingeln |
| G3 | Mac nimmt an, iPad war per Push geweckt | iPad hört auf zu klingeln |
| G4 | iPad hält | Mac zeigt „Übernehmen“, Übernehmen klappt, Ton da |
| G5 | Mac hält | iPad zeigt die Mitteilung, Übernehmen vom Sperrbildschirm klappt |
| G6 | Beim Halten legt der Anrufer auf | Die Mitteilung verschwindet auf dem anderen Gerät |
| G7 | Mac ruft iPad (21 → 21) | iPad klingelt |

22 übernimmt `python3 szenarien.py --anrufen 21`: klingeln lassen, nach dem Annehmen einen Ton senden, melden, ob Ton ankommt.

- [ ] **Step 7: Apps zurückstellen.** Max scannt die QR-Codes aus telrise (Tab Softphone). Auf dem iPad danach wieder die TestFlight-Version. Prüfen: beide Geräte erscheinen in telrise als angemeldet, ein Testanruf klingelt.

- [ ] **Step 8: Commit** – „Versuch: echte Apps mit Push, Halten und Übernehmen“

---

### Task 6: Gigaset

**Files:** keine, nur Einstellungen am Gerät und Notizen für den Bericht

**Interfaces:**
- Consumes: Gerät `LABgig`, `*8` aus Aufgabe 4

- [ ] **Step 1: Konto anlegen.** Max trägt am N610 ein zusätzliches SIP-Konto ein: Anmeldename `LABgig`, Benutzername `21`, Domain `lab.test`, Proxy und Registrar `HOST_IP` Port 5062, UDP. Ein Mobilteil bekommt dieses Konto. Das vorhandene Konto zur CME bleibt.

- [ ] **Step 2: Anmeldung prüfen** – `docker logs versuch-kamailio | grep LABgig`. Erwartet: `angemeldet: LABgig (21)`. Bei 403 steht im Protokoll, ob Anmeldename und Nummer nicht passen.

- [ ] **Step 3: Mit Max testen**

| Nr. | Ablauf | Erwartet |
|---|---|---|
| D1 | 22 ruft 21 | Gigaset und `LABa` klingeln, Gigaset nimmt an, `LABa` hört auf, Ton in beide Richtungen |
| D2 | Gigaset hält | Dienst meldet das Halten, `LABb` übernimmt mit den gemeldeten Tags |
| D3 | `LABa` hält, Gigaset wählt `*8` | Gigaset hat das Gespräch, Ton da |
| D4 | Gigaset ruft 22 | Verbindung mit Ton, G.722 oder G.711 notieren |
| D5 | Gigaset makelt zwischen zwei Gesprächen | Zustand der gehaltenen Gespräche notieren |

Schickt das Gigaset beim Halten keinen re-INVITE, erkennt Asterisk es nicht. Das ist ein Befund, kein Abbruchgrund.

- [ ] **Step 4: Konto am Gigaset wieder entfernen** und prüfen, dass das Mobilteil über die CME klingelt

---

### Task 7: Bericht und Empfehlung

**Files:**
- Create: `docs/superpowers/specs/2026-12-12-versuch-ohne-cme-bericht.md`
- Modify: `docs/superpowers/specs/2026-12-12-eigenstaendige-anlage-design.md` (Abschnitt 4.2)

- [ ] **Step 1: Bericht schreiben** mit: Ergebnis in einem Satz; Tabelle S1–S11, G1–G7, D1–D5 mit Ist-Ergebnis; Antworten auf diese Fragen:
  1. Trägt die Architektur „Asterisk statt CME hinter Kamailio“?
  2. `Replaces` oder `*8`/`Bridge` als Standardweg für die Apps?
  3. Welche Reihenfolge der Tags, und reicht es, sie auf dem Server zu setzen?
  4. Kann Asterisk die alleinige Quelle für gehaltene Gespräche sein?
  5. Wie wird das Übernehmen durch fremde Nummern verhindert (S6)?
  6. Was muss in Kamailio, Asterisk und den Apps geändert werden?

  Nicht Getestetes steht ausdrücklich als nicht getestet da.

- [ ] **Step 2: Abschnitt 4.2 des Entwurfs** an die Ergebnisse anpassen

- [ ] **Step 3: Nur diese beiden Dateien nach `main` bringen** (`git switch main; git checkout versuch-ohne-cme -- <dateien>`), committen. Vor dem Pushen Max fragen, ob gerade telefoniert wird.

- [ ] **Step 4: VM anhalten** (`docker compose down`). Löschen von VM, Branch und kopiertem APNs-Schlüssel nur nach Rückfrage.
