"""Kamailio-Vorlage: Betrieb mit der CME unverändert, Betrieb ohne CME mit den nötigen Sperren."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NEU = (ROOT / "kamailio/kamailio.cfg.template").read_text()
VORHER = (ROOT / "tests/daten/kamailio-vorher.cfg").read_text()


def auswerten(text: str, gesetzt: set) -> list:
    """#!ifdef/#!ifndef/#!else/#!endif wie Kamailio auswerten; Ergebnis ohne Kommentare und Leerzeilen"""
    out, stapel = [], []
    for zeile in text.splitlines():
        z = zeile.strip()
        if m := re.match(r"#!(ifdef|ifndef)\s+(\w+)", z):
            stapel.append((m.group(2) in gesetzt) == (m.group(1) == "ifdef"))
        elif z.startswith("#!else"):
            stapel[-1] = not stapel[-1]
        elif z.startswith("#!endif"):
            stapel.pop()
        elif all(stapel) and z and not z.startswith("#"):
            out.append(re.sub(r"\s+# .*", "", z))
    assert not stapel, "#!endif fehlt"
    return out


def routen(zeilen: list) -> dict:
    out, name = {}, ""
    for z in zeilen:
        if m := re.match(r"(\w*route(?:\[[\w:]+\])?) \{", z):
            name = m.group(1)
            out[name] = []
        elif name:
            out[name].append(z)
    return out


# --- Betrieb mit der CME: genau die Vorlage wie vorher ---
for gesetzt in (set(), {"WITH_EXT"}):
    assert auswerten(NEU, gesetzt) == auswerten(VORHER, gesetzt), f"CME-Betrieb geändert: {gesetzt}"

for gesetzt in (set(), {"WITH_EXT"}):
    assert "siptrace" not in "\n".join(auswerten(NEU, gesetzt)), "SIP-Trace nur ohne CME"

# --- Betrieb ohne CME ---
for gesetzt in ({"WITH_ASTERISK"}, {"WITH_ASTERISK", "WITH_EXT"}):
    zeilen = auswerten(NEU, gesetzt)
    text, r = "\n".join(zeilen), routen(zeilen)
    app, dlg, cme = (r[f"route[{n}]"] for n in ("FROM_APP", "WITHINDLG", "FROM_CME"))

    assert '"own=>' in text and '"adr=>' in text
    # SIP-Trace: Kamailio spiegelt per HEPv3 an telrise, beim Start aus
    for z in ('loadmodule "siptrace.so"', 'modparam("siptrace", "trace_mode", 1)', 'modparam("siptrace", "trace_on", 0)',
              'modparam("siptrace", "hep_mode_on", 1)', 'modparam("siptrace", "hep_version", 3)',
              'modparam("siptrace", "trace_to_database", 0)', 'modparam("siptrace", "duplicate_uri", "sip:${TRACE_ZIEL}")'):
        assert z in text, z
    assert 'change_reply_status("100"' not in text, "180 wird unterdrückt (S14)"
    assert "Remote-Party-ID: <sip:$fU@" not in text and "Remote-Party-ID: <sip:$tU@" not in text

    # Token von Cisco Jabber: geprüft vor Digest, nie weitergegeben, Vorprüfung lässt es durch
    jt = r["route[JABBER_TOKEN]"]
    assert "jabber-token." in str(jt) and "s.md5" in str(jt) and "route(JABBER_TOKEN)" in str(app) and "earer" in str(dlg)
    assert "route(JABBER_TOKEN)" in str(r["route[REGISTER]"]) and 'sanity_check("999")' in text

    # Identität der Geräte: nie übernehmen, auch nicht in Folgeanfragen (S13)
    weg = r["route[GERAET_HDR]"]
    for h in ("P-Asserted-Identity", "P-Preferred-Identity", "Remote-Party-ID", "Diversion", "X-Telrise-Geraet"):
        assert f'remove_hf("{h}");' in weg, h
    assert "route(GERAET_HDR);" in app and "route(GERAET_HDR);" in dlg
    for name, inhalt in r.items():
        for i, z in enumerate(inhalt):
            if z.startswith('append_hf("X-Telrise-Geraet'):
                davor = inhalt[:i]
                assert 'remove_hf("X-Telrise-Geraet");' in davor or "route(GERAET_HDR);" in davor, name

    # Übernehmen nur bei eigener Nummer (S6): vor dem Weiterleiten geprüft
    assert app.index("route(NUR_EIGENE);") < app.index("route(RELAY);")
    assert "route(REFER_PRUEFEN);" in dlg
    assert "$sht(own=>$ci) = $fU;" in app and "$sht(own=>$ci) = $rU;" in cme

    # Knopf „Voicemail“ (302): für alle Geräte, auch geweckte, die noch nicht angemeldet sind
    antwort = "\n".join(r["onreply_route[TO_APP]"])
    assert 'change_reply_status("603", "Decline");' in antwort
    assert antwort.count("route(PUSH_CANCEL);") == 2

    # Push (B4): telrise-enc der App geht an den Relay, nur im Weckruf, nicht im Abbruch-Push
    assert 'if ($(var(addr){uri.param,telrise-enc}) == "1") { $var(url) = $var(url) + "&enc=1"; }' in r["route[PUSH]"]
    assert not any('"&enc=" +' in z for z in r["route[PUSH]"])     # nie der rohe Wert der App
    assert not any("&enc=" in z for z in r["route[PUSH_CANCEL]"])

    # Konferenzen von draußen und Rückruf über das *9-Kürzel gibt es ohne CME nicht: zuerst die Ablehnung
    for n in ("FROM_EXT_CONF", "CME_TO_EXT") if "WITH_EXT" in gesetzt else ():
        assert r[f"route[{n}]"][0].startswith('sl_send_reply("403"'), n
        assert r[f"route[{n}]"][1] == "exit;", n

    # GERAET_HDR entfernt auch die Kopfzeilen für Adressen (nur Kamailio setzt sie, Review-Fokus 1)
    for h in ("X-Telrise-Ziel", "X-Telrise-Adresse"):
        assert f'remove_hf("{h}");' in weg, h
    # Asterisk -> Gerät: Adresse des Anrufers draußen als From für die Apps, Kopfzeile nicht weitergeben
    assert 'remove_hf("X-Telrise-Adresse");' in cme
    i = cme.index('remove_hf("X-Telrise-Adresse");')
    assert any(z.startswith("uac_replace_from(") for z in cme[i:]), "From aus X-Telrise-Adresse"
    # das Gerät setzt X-Telrise-Geraet erst nach der Entscheidung „nach draußen“: geht nie hinaus
    assert app.index('append_hf("X-Telrise-Geraet: $var(geraet)\\r\\n");') > max(
        j for j, z in enumerate(app) if "route(TO_EXT_OUT);" in z) if "WITH_EXT" in gesetzt else True

    # SIP-Adressen von draußen und nach draußen (WITH_EXT): über Asterisk bzw. direkt hinaus
    if "WITH_EXT" in gesetzt:
        aus = r["route[FROM_OUTSIDE]"]
        ext = r["route[FROM_EXT]"]
        out = r["route[TO_EXT_OUT]"]
        for inhalt, n in ((ext, "FROM_EXT"), (out, "TO_EXT_OUT")):
            assert not inhalt[0].startswith('sl_send_reply("403"'), n
            assert not any("Adressen von draussen sind abgeschaltet" in z for z in inhalt), n
        # FROM_OUTSIDE: Kopfzeilen des Anrufers weg, bevor es zu Asterisk geht
        g = aus.index("route(GERAET_HDR);")
        assert g < aus.index("route(FROM_EXT);")
        assert g > max(j for j, z in enumerate(aus) if z == "route(DOMAIN_PRUEFEN);"), "erst die Domain"
        # FROM_EXT: feste Extension adresse bei Asterisk, Ziel und Adresse in Kopfzeilen
        text_ext = "\n".join(ext)
        assert '$ru = "sip:adresse@${CME_IP}:${CME_PORT}";' in ext
        assert any(z.startswith('append_hf("X-Telrise-Ziel: ') for z in ext)
        assert any(z.startswith('append_hf("X-Telrise-Adresse: ') for z in ext)
        assert '$du = "sip:${CME_IP}:${CME_PORT};transport=udp";' in ext
        assert 't_on_failure("FROM_APP");' in ext and "route(RELAY);" in ext
        assert "direction=ext direction=int" in text_ext
        assert "remove_hf(\"Replaces\");" in ext and "record_route();" in ext
        # Ziel nur Ziffern, Adresse nur aus harmlosen Zeichen (wird zum From für die Apps)
        assert '$var(num) =~ "^[0-9]+$"' in text_ext
        # kein *9-Kürzel und kein XN: ohne CME
        for n in ("FROM_EXT", "FROM_CME", "FROM_APP"):
            assert not any("XN:" in z or '"*9"' in z or "\\*9" in z or "*9" in z for z in r[f"route[{n}]"]), n
        # nach draußen: interne Kopfzeilen weg, sonst wie mit CME (Domain-Prüfung, Absender, TLS)
        for h in ("X-Telrise-Geraet", "X-Telrise-Ziel", "X-Telrise-Adresse", "Diversion"):
            assert f'remove_hf("{h}");' in out, h
        assert out.index("route(DOMAIN_PRUEFEN);") < out.index("route(EXT_OUT_ID);") < out.index("route(RELAY);")
        # Anrufer draußen (Adresse) darf nicht verbinden (REFER): Asterisk wählte sonst für das Gerät neu
        assert any("is_method(\"REFER\") && $var(extsock)" in z for z in dlg)
        # … auch nicht die Gegenstelle eines Anrufs NACH draußen (ext 3, Absender nicht die App in xo): sonst wählte
        # ein Tischtelefon, das Blind Transfer befolgt, mit eigenen Rechten (Leitungen, 110). Vor REFER_PRUEFEN.
        sperre = [z + " " + dlg[i + 1] for i, z in enumerate(dlg) if z.startswith('if (is_method("REFER") && $var(extsock)')]
        assert len(sperre) == 1, sperre
        assert "$sht(ext=>$ci) != 3)" not in sperre[0], sperre[0]
        assert "$var(gip) != $sht(xo=>$ci)" in sperre[0], sperre[0]
        assert min(i for i, z in enumerate(dlg) if z.startswith('if (is_method("REFER") && $var(extsock)')) < dlg.index(
            "route(REFER_PRUEFEN);")
        # Adressanruf von draußen klingelt so lange wie intern (Asterisk bestimmt die Klingeldauer), nicht 30 s
        assert "t_set_fr(125000, 5000);" in ext and ext.index("t_set_fr(125000, 5000);") < ext.index("route(RELAY);")
        # eigene Domain mit Punkt am Ende (anna@anlage.test.) geht nicht hinaus: 404 vor der Domain-Regel
        assert 'sl_send_reply("404", "Nicht gefunden");' in out
        assert out.index('sl_send_reply("404", "Nicht gefunden");') < out.index("route(DOMAIN_PRUEFEN);")

# --- Domain-Regeln (alle Betriebsarten mit Zugang von außen) ---
for gesetzt in ({"WITH_EXT"}, {"WITH_ASTERISK", "WITH_EXT"}, set(), {"WITH_ASTERISK"}):
    zeilen = auswerten(NEU, gesetzt | {"WITH_EXT"})
    r = routen(zeilen)
    pr = r["route[DOMAIN_PRUEFEN]"]
    assert "route(F2B);" not in pr
    text = "\n".join(pr)
    assert '$var(dok) = 1;' in text and '$sht(alias=>@m) == $null' in text
    assert "{s.tolower}" in text and "{re.subst,/\\.$//}" in text, "Eingabe normalisieren"
    assert '"${PUBLIC_DOMAIN}"' in text and '"${EXT_NAME}"' in text and '"@d="' in text, "eigene Domains"
    assert '"@x="' in text and '"@x=*."' in text and text.count("while (") == 1

    def pruefe(route, vor, domain):
        inhalt = r[f"route[{route}]"]
        aufrufe = [i for i, z in enumerate(inhalt) if z == "route(DOMAIN_PRUEFEN);"]
        assert aufrufe, route
        for i in aufrufe:
            assert inhalt[i - 1] == f"$var(pdom) = {domain};", (route, inhalt[i - 1])
            assert inhalt[i + 1] == "if ($var(dok) == 0) {", route
            block = inhalt[i + 1:inhalt.index("}", i + 1)]
            assert 'sl_send_reply("403", "Domain nicht erlaubt");' in block and "exit;" in block, route
            assert "route(F2B);" not in block, route
            assert not any("$fU" in z or "$rU" in z or "$fu" in z or "$ru" in z for z in block), "nur die Domain"
        for v in vor:
            for j, z in enumerate(inhalt):
                if z == v:
                    assert any(i < j for i in aufrufe), (route, v)
        return aufrufe

    pruefe("FROM_OUTSIDE", ("route(FROM_EXT);", "route(FROM_EXT_CONF);"), "$fd")
    pruefe("TO_EXT_OUT", ("route(EXT_OUT_ID);",), "$rd")
    if "WITH_ASTERISK" not in gesetzt:
        cte = r["route[CME_TO_EXT]"]
        a = pruefe("CME_TO_EXT", ("route(EXT_OUT_ID);", "route(RELAY);", "record_route();"),
                   "$(var(to){s.select,1,@})")
        assert cte.index("$var(to) = $sht(xn=>$var(tk));") < a[0]

# --- Besetztanzeige: Gespräche der Apps an Adressen melden (nur mit WITH_EXT, alle Betriebsarten) ---
for gesetzt in ({"WITH_EXT"}, {"WITH_ASTERISK", "WITH_EXT"}):
    zeilen = auswerten(NEU, gesetzt)
    r = routen(zeilen)
    gm = r["route[GESPRAECH_MELDEN]"]
    text = "\n".join(gm)
    assert '$uac_req(method) = "NOTIFY";' in gm and "uac_req_send();" in gm
    assert '$uac_req(ruri) = "sip:telrise@${HOST_IP}:${SHARED_LINE_PORT}";' in gm
    hdrs = " ".join(gm[[i for i, z in enumerate(gm) if z.startswith("$uac_req(hdrs)")][0]:])
    for h in ("Event: x-telrise-gespraech", "X-Telrise-Number: ", "X-Telrise-Call: ", "X-Telrise-Zustand: "):
        assert h in hdrs, h
    assert hdrs.count("\\r\\n") == 4, "genau vier Kopfzeilen"
    # Beginn: nur beim 200 OK auf das INVITE, einmal je Call-ID
    rep = r["onreply_route[MANAGE]"]
    i = rep.index('if ($rs == 200 && $rm == "INVITE" && $sht(xnr=>$ci) != $null && $sht(xnr=>b$ci) == $null) {')
    assert rep[i + 1:i + 5] == ['$sht(xnr=>b$ci) = 1;', '$var(gnr) = $sht(xnr=>$ci);', '$var(gzu) = "beginn";',
                                "route(GESPRAECH_MELDEN);"]
    # Ende: beim BYE, nur nach gemeldetem Beginn, danach beide Einträge weg
    dlg = r["route[WITHINDLG]"]
    j = dlg.index('if ($sht(xnr=>b$ci) != $null) {')
    assert dlg[j + 1:j + 4] == ['$var(gnr) = $sht(xnr=>$ci);', '$var(gzu) = "ende";', "route(GESPRAECH_MELDEN);"]
    assert dlg.index('sht_rm("xnr", "$ci");') > j and dlg.index('sht_rm("xnr", "b$ci");') > j
    assert dlg.index('if (is_method("BYE")) {') < j
    # Nummer der App wird nur bei Anrufen nach draußen gemerkt (nicht beim Rückruf eines Tischtelefons)
    assert "$sht(xnr=>$ci) = $fU;" in r["route[TO_EXT_OUT]"] and "$sht(xnr=>$ci) = $fU;" not in "\n".join(
        r.get("route[CME_TO_EXT]", []))
    assert text.count("route(") == 0
# ohne WITH_EXT nichts davon
for gesetzt in (set(), {"WITH_ASTERISK"}):
    zeilen = auswerten(NEU, gesetzt)
    assert "route[GESPRAECH_MELDEN]" not in routen(zeilen)
    assert not any("GESPRAECH_MELDEN" in z or "xnr" in z for z in zeilen)

# entrypoint.sh schaltet um
sh = (ROOT / "kamailio/entrypoint.sh").read_text()
assert "#!define WITH_ASTERISK" in sh
# Domains als Makros klein (M3), SIP_DOMAIN (Realm) wie gesetzt; Kleinbuchstaben ergeben dieselbe Datei wie vorher
assert '${PUBLIC_DOMAIN_K:-invalid}' in sh and '${EXT_NAME_K:-invalid}' in sh and '"s|\\${SIP_DOMAIN}|${SIP_DOMAIN}|g"' in sh
import subprocess
klein = subprocess.run(["sh", "-c", 'printf %s "$1" | tr "A-Z" "a-z"', "-", "Sip-GW.Example.DE"], capture_output=True, text=True)
assert klein.stdout == "sip-gw.example.de", klein.stdout

# --- Standorte (STANDORTE=1, nur ohne CME): entrypoint.sh erzeugt die Datei, ohne Kamailio zu starten ---
import os
import sys
import tempfile

TMP = Path(tempfile.mkdtemp())
(TMP / "bin").mkdir()
# Attrappe für "ip": meldet ADRESSE (Standard 10.99.0.1) an telrise-wg nur, wenn ADRESSE_DA=1
(TMP / "bin/ip").write_text('#!/bin/sh\n[ "$ADRESSE_DA" = 1 ] && echo "9: telrise-wg    inet ${ADRESSE:-10.99.0.1}/24 scope global telrise-wg"\nexit 0\n')
(TMP / "bin/ip").chmod(0o755)


def erzeugen(**env) -> str:
    umg = {"PATH": f"{TMP}/bin:" + os.environ["PATH"], "HOST_IP": "172.30.78.20", "CME_IP": "172.30.78.10",
           "KAMAILIO_VORLAGE": str(ROOT / "kamailio/kamailio.cfg.template"), "KAMAILIO_DATA": str(TMP / "data"),
           "WG_WARTEN": "1", **env}
    r = subprocess.run(["sh", str(ROOT / "kamailio/entrypoint.sh"), "erzeugen"], env=umg, capture_output=True, text=True)
    assert r.returncode == 0, (env, r.stdout, r.stderr)
    cfg = Path("/run/kamailio/kamailio.cfg").read_text()
    m = re.search(r'"(M[0-9a-f]{32}M)F2B: ', cfg)           # Merkmal je Start, sonst ließen sich Meldungen fälschen
    assert m, "Merkmal vor F2B fehlt"
    return cfg.replace(m[1], "#MERKMAL#")


mit = erzeugen(ANLAGE="asterisk", STANDORTE="1", WG_NETZ="10.99.0", ADRESSE_DA="1")
assert "listen=tcp:10.99.0.1:5060" in mit and "#!define WITH_STANDORTE" in mit
assert "${" not in mit
assert "10\\.99\\.0\\." in mit, "Tunnelnetz als regulärer Ausdruck"
ohne = erzeugen(ANLAGE="asterisk", ADRESSE_DA="1")
assert "listen=tcp:10.99.0.1:5060" not in ohne and "#!define WITH_STANDORTE" not in ohne
assert "#!define WITH_ASTERISK" in ohne
# mit CME nie, auch mit STANDORTE=1
cme = erzeugen(ANLAGE="cme", STANDORTE="1", ADRESSE_DA="1")
assert "#!define WITH_STANDORTE" not in cme and "listen=tcp:10.99.0.1" not in cme
assert "#!define WITH_ASTERISK" not in cme
# server_id je Start zufällig (rtpengine-Cookie), nur ohne CME
ids = [re.search(r"^server_id=([0-9]+)$", erzeugen(ANLAGE="asterisk", ADRESSE_DA="1"), re.M) for _ in range(2)]
assert all(ids) and ids[0].group(1) != ids[1].group(1), ids
assert "server_id" not in cme
# Adresse kommt nicht (wg läuft nicht): ohne Standorte starten, nicht hängen bleiben
spaet = erzeugen(ANLAGE="asterisk", STANDORTE="1", ADRESSE_DA="0")
assert "#!define WITH_STANDORTE" not in spaet and "listen=tcp:10.99.0.1:5060" not in spaet
# anderes Netz
andere = erzeugen(ANLAGE="asterisk", STANDORTE="1", WG_NETZ="10.98.7", ADRESSE_DA="1", ADRESSE="10.98.7.1")
assert "listen=tcp:10.98.7.1:5060" in andere and "#!define WITH_STANDORTE" in andere
assert "10\\.98\\.7\\." in andere and "10.99.0" not in andere
falsch = erzeugen(ANLAGE="asterisk", STANDORTE="1", WG_NETZ="10.98.7", ADRESSE_DA="1")   # nur 10.99.0.1 da
assert "listen=tcp:10.98.7.1:5060" not in falsch and "#!define WITH_STANDORTE" not in falsch
# ungültiges Netz: Abbruch
r = subprocess.run(["sh", str(ROOT / "kamailio/entrypoint.sh"), "erzeugen"], capture_output=True, text=True,
                   env={"PATH": os.environ["PATH"], "HOST_IP": "1.2.3.4", "CME_IP": "1.2.3.5", "ANLAGE": "asterisk",
                        "STANDORTE": "1", "WG_NETZ": "10.99|0", "KAMAILIO_DATA": str(TMP / "data"),
                        "KAMAILIO_VORLAGE": str(ROOT / "kamailio/kamailio.cfg.template")})
assert r.returncode != 0 and "WG_NETZ" in r.stdout + r.stderr

# Datei standorte (telrise) -> htable standort (Schlüssel <id> -> wg_ip, ip=<wg_ip> -> id, ln=<leitung> -> id)
(TMP / "standorte").write_text("2 10.99.0.2\n3 10.99.0.3\nkaputt\n4 10.99.0.4; x\nL7 2\nL8\nLx 2\nL9 2; x\n")
r = subprocess.run([sys.executable, "-I", str(ROOT / "kamailio/passwd2htable.py"), "--standorte", str(TMP / "standorte"),
                    str(TMP / "db")], capture_output=True, text=True)
assert r.returncode == 0 and r.stdout.strip() == "changed", r
tab = (TMP / "db/standort_wg").read_text().splitlines()
assert tab[1:] == ["2:0:0:10.99.0.2:0", "3:0:0:10.99.0.3:0", "ip=10.99.0.2:0:0:2:0", "ip=10.99.0.3:0:0:3:0",
                  "ln=7:0:0:2:0"], tab
r = subprocess.run([sys.executable, "-I", str(ROOT / "kamailio/passwd2htable.py"), "--standorte", str(TMP / "fehlt"),
                    str(TMP / "db")], capture_output=True, text=True)
assert r.returncode == 0 and r.stdout.strip() == "changed" and (TMP / "db/standort_wg").read_text().count("\n") == 1

# Vorlage mit Standorten: Geräteadresse, Path, Leitungen am Standort, Tunnel nie für fail2ban
for gesetzt in ({"WITH_ASTERISK", "WITH_STANDORTE"}, {"WITH_ASTERISK", "WITH_STANDORTE", "WITH_EXT"}):
    zeilen = auswerten(NEU, gesetzt)
    text, r = "\n".join(zeilen), routen(zeilen)
    haupt = r["request_route"]
    # Geräteadresse ganz am Anfang, vor allem, was ein Gerät an der Adresse erkennt
    i = haupt.index("route(GERAET_ADR);")
    for z in ("route(AST_CONTACT);", "route(WITHINDLG);", "route(REGISTER);", "route(FROM_APP);"):
        assert i < haupt.index(z), z
    if "WITH_EXT" in gesetzt:
        assert i < haupt.index("route(EXT_CHECK);")
    ga = "\n".join(r["route[GERAET_ADR]"])
    assert '$var(gadr) = $si + ":" + $sp;' in ga and "$var(gip) = $si;" in ga
    assert '$Ri == "${WG_IP}"' in ga and "${WG_NETZ_RE}" in ga
    assert 'remove_hf("X-Telrise-Quelle");' in ga and 'remove_hf("X-Telrise-Leitung");' in ga
    assert 'sl_send_reply("403", "Standort unbekannt");' in ga
    # Tunnel-Socket nur aus dem Tunnelnetz; Anfragen aus dem Tunnel ohne Quelle (außer Leitung, Dialog, ACK/CANCEL,
    # OPTIONS an Kamailio) abgelehnt
    assert '$Ri == "${WG_IP}" && !($si =~ "^${WG_NETZ_RE}[0-9]+$")' in ga and 'sl_send_reply("403", "Nur aus dem Tunnel");' in ga
    assert '$var(quelle) != 1 && $var(leitung) == "" && !has_totag()' in ga and 'sl_send_reply("403", "Quelle fehlt");' in ga
    # Leitung nur von ihrem Standort (htable standort, ln=<leitung>), geprüft bevor sie als Leitung gilt
    assert '$var(lk) = "ln=" + $var(ln);' in ga
    assert 'sl_send_reply("403", "Leitung gehört nicht zu diesem Standort");' in ga
    assert ga.index('sl_send_reply("403", "Leitung gehört nicht zu diesem Standort");') < ga.index("$var(leitung) = $var(ln);")
    # gleiche LAN-Adressen an zwei Standorten: Standort vor der Geräteadresse, Rohadresse getrennt
    assert '$var(gadr) = "st" + $var(standort) + "/" + $var(qadr);' in ga
    assert '$var(gip) = "st" + $var(standort) + "/" + $var(qip);' in ga
    sel = "\n".join(r["route[SELBST]"])
    assert "$var(za) = $var(zpre) + $var(za);" in sel
    tz = r["route[TUNNEL_ZIEL]"]
    assert tz.index('$var(zpre) = "";') < tz.index("if (!($(var(ziel){uri.host}) =~ \"^${WG_NETZ_RE}[0-9]+$\")) return;")
    assert "route(ST_PRAEFIX);" in tz
    sp = "\n".join(r["route[ST_PRAEFIX]"])
    assert '$var(zpre) = "st" + $sht(standort=>$var(tk)) + "/";' in sp
    assert "route(PATH_PRAEFIX);" in r["route[ANDERE]"] and "route(PATH_PRAEFIX);" in r["route[PUSH_CANCEL]"]
    assert "route(PATH_PRAEFIX);" in r["route[PUSH]"]
    assert any("$var(zpre) + $(var(addr){uri.host}) == $var(pc_keep)" in z for z in r["route[PUSH_CANCEL]"])
    otp = "\n".join(r["onreply_route[TO_APP]"])
    assert "$var(gip) = $var(zpre) + $(var(q){s.select,0,:});" in otp and "$var(gip) = $var(zpre) + $(ct{nameaddr.uri}{uri.host});" in otp
    assert any("$var(za) = $var(zpre) + $(var(ziel){uri.host})" in z for z in r["branch_route[TO_TELEFON]"])
    assert "$var(za) = $var(zpre) + $var(za);" in r["branch_route[TO_APP]"]
    assert '$avp(RECEIVED) = "sip:" + $var(qadr);' in r["route[REGISTER]"]
    # abgelehnte/abgebrochene Anrufe an Geräte: rtpengine-Sitzung freigeben (sonst laufen die Ports voll)
    fa = r["failure_route[TO_APP]"]
    assert fa.index("rtpengine_delete();") < fa.index("if (t_is_canceled()) {")
    # alle Stellen aus Spec 5.1 mit der Geräteadresse
    reg = r["route[REGISTER]"]
    assert "$sht(adr=>$(au{s.tolower})) = $var(gadr);" in reg
    assert "$sht(adr=>$(var(geraet){s.tolower})) = $var(gadr);" in r["route[FROM_APP]"]
    assert any("X-Telrise-Source: \" + $var(qsrc)" in z for z in reg)
    # telrise zeigt Geräte am Standort mit Port (Adresse ohne Standort), alle anderen wie bisher nur mit IP
    assert "$var(qsrc) = $var(qip);" in reg and "if ($var(quelle) == 1) $var(qsrc) = $var(qadr);" in reg
    assert "$sht(halt=>$ci) = $var(gadr);" in r["route[WITHINDLG]"]
    assert r["onreply_route[TO_APP]"].count("$var(pc_keep) = $var(gip);") == 2
    assert not any("$si" in z and ("adr=>" in z or "halt=>" in z or "pc_keep" in z or "xo=>" in z)
                   for n, inhalt in r.items() for z in inhalt if n != "route[CME_TO_EXT]"), "noch $si"
    # Bereinigung: Tunneladressen nie als Gerät, gleiche private Adresse nur über denselben Weg
    treg = "\n".join(reg)
    assert '$var(qip) =~ "^(10\\.|192\\.168\\.' in treg and "ulc(r=>path)" in treg
    # REGISTER: Path nur aus dem Tunnel, Quelle aus dem Tunnel Pflicht
    assert 'modparam("registrar", "use_path", 1)' in text and 'modparam("registrar", "path_mode", 2)' in text
    assert any('is_present_hf("Path")' in z for z in haupt + reg)
    # Asterisk -> Leitung am Standort (Route-Parameter telrise-st), Tunnel -> Leitung (line, X-Telrise-Leitung)
    zst = "\n".join(r["route[ZU_STANDORT]"])
    assert '$si != "${CME_IP}"' in zst and "telrise-st" in zst and 'sl_send_reply("404", "Standort unbekannt");' in zst
    assert 'force_send_socket(tcp:${WG_IP}:5060);' in zst and "direction=int direction=tunnel" in zst
    assert ':5060;transport=tcp"' in zst
    vsl = "\n".join(r["route[VON_STANDORT_LEITUNG]"])
    assert '$du = "sip:${CME_IP}:${CME_PORT};transport=udp";' in vsl and "direction=tunnel direction=int" in vsl
    assert haupt.index("route(ZU_STANDORT);") < haupt.index("route(REGISTER);")
    assert haupt.index("route(VON_STANDORT_LEITUNG);") < haupt.index("route(REGISTER);")
    # Geräte hinter einem Proxy: Medien über "tunnel", Socket des Tunnels, echte Adresse für SELBST/Hinweis
    assert "direction=tunnel direction=int" in "\n".join(r["route[FROM_APP]"])
    assert "direction=int direction=tunnel" in "\n".join(r["branch_route[TO_APP]"])
    assert "route(TUNNEL_ZIEL);" in r["branch_route[TO_APP]"] and "route(TUNNEL_ZIEL);" in r["branch_route[TO_TELEFON]"]
    assert any("force_send_socket(tcp:${WG_IP}:5060);" in z for z in r["route[WITHINDLG]"])
    # fail2ban nie für den Tunnel
    f2b = r["route[F2B]"]
    assert f2b[0] == 'if ($si =~ "^${WG_NETZ_RE}[0-9]+$") return;', f2b[0]
    if "WITH_EXT" in gesetzt:
        ec = r["route[EXT_CHECK]"]
        assert ec.index('if ($Ri == "${WG_IP}") return;') < ec.index("$var(extsock) = 1;")
        assert "direction=tunnel direction=ext" in "\n".join(r["route[TO_EXT_OUT]"])
    assert 'modparam("htable", "htable", "standort=>size=4;dbtable=standort_wg;")' in text

# ohne Standorte (nur WITH_ASTERISK): kein Tunnel, aber line aus Anfragen an Asterisk immer entfernt (Leitungen
# werden seit Task 2 am line-Parameter erkannt, sonst käme ein Gerät mit dem Token in den Kontext einer Leitung)
for gesetzt in ({"WITH_ASTERISK"}, {"WITH_ASTERISK", "WITH_EXT"}):
    zeilen = auswerten(NEU, gesetzt)
    text, r = "\n".join(zeilen), routen(zeilen)
    assert "WG_" not in text and "tunnel" not in text and "X-Telrise-Quelle" not in text
    ga = "\n".join(r["route[GERAET_ADR]"])
    assert "{re.subst,/;line" in ga and 'sl_send_reply("403", "Parameter line nicht erlaubt");' in ga
    assert r["request_route"].index("route(GERAET_ADR);") < r["request_route"].index("route(WITHINDLG);")

# Leitungen nach draußen über Kamailio (Task 6b, nur WITH_ASTERISK): Asterisk nur im Docker-Netz, Kamailio auf 5080
for gesetzt in ({"WITH_ASTERISK"}, {"WITH_ASTERISK", "WITH_EXT"}, {"WITH_ASTERISK", "WITH_STANDORTE"},
                {"WITH_ASTERISK", "WITH_STANDORTE", "WITH_EXT"}):
    zeilen = auswerten(NEU, gesetzt)
    text, r = "\n".join(zeilen), routen(zeilen)
    assert "listen=udp:${HOST_IP}:${LEITUNG_PORT}" in zeilen and "listen=tcp:${HOST_IP}:${LEITUNG_PORT}" in zeilen
    # Kürzel und Adressen der Anmeldungen überstehen Neustarts (wie leitung_st am Proxy, C1)
    assert 'modparam("htable", "htable", "lr=>size=6;autoexpire=604800;dbtable=leitung_lr;dbmode=1;")' in text
    assert 'modparam("htable", "htable", "lrr=>size=4;autoexpire=120;")' in text
    assert 'modparam("htable", "htable", "lip=>size=6;dbtable=leitung_ip;")' in text
    haupt = r["request_route"]
    # Kopfzeile der Leitungen ohne Anmeldung: aus jeder Anfrage entfernt, bevor irgendetwas sie weiterleitet
    assert haupt.index('remove_hf("X-Telrise-Amt-Leitung");') < haupt.index("route(ZU_LEITUNG);")
    assert haupt.index("route(ZU_LEITUNG);") < haupt.index("route(GERAET_ADR);")
    assert haupt.index("route(VON_LEITUNG);") < haupt.index("route(GERAET_ADR);")
    zl = "\n".join(r["route[ZU_LEITUNG]"])
    assert '$si != "${CME_IP}" || $sp != 5082' in zl and "telrise-ln" in zl and "telrise-st" in zl
    assert "force_send_socket(udp:${HOST_IP}:${LEITUNG_PORT});" in zl and "force_send_socket(tcp:${HOST_IP}:${LEITUNG_PORT});" in zl
    assert "rtpengine" not in zl
    vl = "\n".join(r["route[VON_LEITUNG]"])
    la = "\n".join(r["route[LEITUNG_ABLEHNEN]"])
    assert '$Rp != ${LEITUNG_PORT}' in vl and "route(LEITUNG_ABLEHNEN);" in vl and 'sl_send_reply("403", "Leitung unbekannt");' in la
    # keine Sperre gegen bekannte Adressen der Anbieter (I1), Prüfung der Adresse an einer Stelle (LEITUNG_QUELLE)
    assert "$sht(lr=>a=$si) != $null || $sht(lip=>ip=$si) != $null" in la and "route(F2B);" in la
    assert "route(F2B)" not in vl and "if (!route(LEITUNG_QUELLE))" in vl and "route[LEITUNG_QUELLE]" in r
    # ohne line von der Adresse einer Anmeldung (I2), mehrdeutig (m=) abgelehnt; To-Kürzel = R-URI-Kürzel (M1)
    assert 'append_hf("X-Telrise-Amt-Leitung: $var(ln)\\r\\n");' in vl and '$sht(lr=>m=$si) != $null' in vl
    assert '$var(tk) != "" && $var(tk) != $var(lk)' in vl
    lg = "\n".join(r["onreply_route[LEITUNG_REG]"])
    assert "$shtex(lr=>k=$var(lk)) = $var(ttl);" in lg and "$shtex(lr=>a=$si) = $var(ttl);" in lg
    assert 'hdr(Expires)' in lg and "expires=" in lg and "$shtex(lr=>m=$si) = $var(ttl);" in lg
    assert "$var(ln) = $sht(lip=>ip=$si);" in vl
    assert '$du = "sip:${CME_IP}:5082;transport=udp";' in vl and "force_send_socket(udp:${HOST_IP}:${CME_SIDE_PORT});" in vl
    assert "rtpengine" not in vl and 'remove_hf("X-Telrise-Geraet");' in vl and 'remove_hf("X-Telrise-Ziel");' in vl
    # Kürzel nie ins Protokoll: in keiner xlog-Zeile der beiden Routen
    assert not any("xlog" in z and ("lk" in z or "line" in z) for z in r["route[VON_LEITUNG]"] + r["route[ZU_LEITUNG]"]
                   + r["route[LEITUNG_ABLEHNEN]"] + r["onreply_route[LEITUNG_REG]"])
    assert any("$sht(lr=>q=" in z for z in r["onreply_route[LEITUNG_REG]"])

leit = erzeugen(ANLAGE="asterisk", ADRESSE_DA="1")
assert "listen=udp:172.30.78.20:5080" in leit and "listen=tcp:172.30.78.20:5080" in leit
assert "listen=udp:172.30.78.20:5070" in erzeugen(ANLAGE="asterisk", ADRESSE_DA="1", LEITUNG_PORT="5070")

# Datei leitungen (telrise) -> htable lip (ip=<adresse> -> Leitung), nur IPv4 und Ziffern
(TMP / "leitungen").write_text("10.0.0.5 3\n10.0.0.7 6\nkaputt\n1.2.3 4\n10.0.0.8 x\n300.0.0.1 5\n10.0.0.9 7; x\n")
r = subprocess.run([sys.executable, "-I", str(ROOT / "kamailio/passwd2htable.py"), "--leitungen", str(TMP / "leitungen"),
                    str(TMP / "db")], capture_output=True, text=True)
assert r.returncode == 0 and r.stdout.strip() == "changed", r
tab = (TMP / "db/leitung_ip").read_text().splitlines()
assert tab[1:] == ["ip=10.0.0.5:0:0:3:0", "ip=10.0.0.7:0:0:6:0"], tab
r = subprocess.run([sys.executable, "-I", str(ROOT / "kamailio/passwd2htable.py"), "--leitungen", str(TMP / "fehlt"),
                    str(TMP / "db")], capture_output=True, text=True)
assert r.returncode == 0 and r.stdout.strip() == "changed" and (TMP / "db/leitung_ip").read_text().count("\n") == 1
# --- Cisco-Tischtelefone (nur ohne CME): dialog-Abo an telrise, Alarm-REFER 202, Neustart per service-control ---
for gesetzt in ({"WITH_ASTERISK"}, {"WITH_ASTERISK", "WITH_EXT"}, {"WITH_ASTERISK", "WITH_STANDORTE"}):
    zeilen = auswerten(NEU, gesetzt)
    text, r = "\n".join(zeilen), routen(zeilen)
    app, haupt = r["route[FROM_APP]"], r["request_route"]
    # Alarm-REFER: nach Digest und Nummernprüfung, vor NUR_EIGENE (das jedes REFER ohne Dialog ablehnt), kein F2B
    i = [j for j, z in enumerate(app) if "x-cisco-alarm" in z]
    assert len(i) == 1, i
    assert 'is_method("REFER") && !has_totag()' in app[i[0]]
    assert app.index("consume_credentials();") < i[0] < app.index("route(NUR_EIGENE);")
    block = app[i[0]:app.index("}", i[0])]
    assert 'sl_send_reply("202", "Accepted");' in block and "exit;" in block and "route(F2B);" not in block
    assert 'sl_send_reply("403", "Nur im Gespraech");' in r["route[NUR_EIGENE]"]   # andere REFER unverändert
    # Rückwechsel der Cisco-Telefone zum Hauptserver: nach dem Digest, vor NUR_EIGENE, in Bereitschaft 503
    i = [j for j, z in enumerate(app) if "token-registration" in z]
    assert len(i) == 1 and app.index("consume_credentials();") < i[0] < app.index("route(NUR_EIGENE);"), i
    # dialog-Abo: Weiche nach NUR_EIGENE, vor dem Weg zu Asterisk
    w = [j for j, z in enumerate(app) if z.startswith('if (is_method("SUBSCRIBE")') and "dialog" in z]
    assert len(w) == 1 and app[w[0] + 1] == "route(DIALOG_ABO);", w
    assert app.index("route(NUR_EIGENE);") < w[0] < app.index("route(RELAY);")
    da = r["route[DIALOG_ABO]"]
    dtext = "\n".join(da)
    assert da[0] == 'if ($ct =~ "pn-provider=|telrise-srtp=1") return;', da[0]   # Apps: weiter zu Asterisk (489)
    k = [j for j, z in enumerate(da) if "$tU" in z and "!=" in z]
    assert k and 'sl_send_reply("403", "Nur die eigene Nummer");' in da[k[0]:da.index("}", k[0])]
    assert "$rU" in da[k[0]]
    assert da.index("record_route();") > k[0]
    assert da.index("route(GERAET_HDR);") < da.index('append_hf("X-Telrise-Geraet: $var(geraet)\\r\\n");')
    assert '$du = "sip:${HOST_IP}:${SHARED_LINE_PORT};transport=udp";' in da
    assert "force_send_socket(udp:${HOST_IP}:${APP_PORT});" in da
    assert da[-2:] == ["route(RELAY);", "}"], da[-2:]   # RELAY endet mit exit
    # Neustart: NOTIFY service-control ohne Dialog nur von telrise, vor FROM_CME/FROM_APP
    n = haupt.index("route(NEUSTART);")
    assert n < haupt.index("route(FROM_APP);") and n < haupt.index("route(FROM_CME);")
    assert haupt.index("route(WITHINDLG);") < n
    ns = r["route[NEUSTART]"]
    ntext = "\n".join(ns)
    assert ns[0].startswith('if (!is_method("NOTIFY|REFER") || has_totag()'), ns[0]
    assert "$sp != ${SHARED_LINE_PORT}" in ntext and "$Rp != ${APP_PORT}" in ntext and '$pr != "udp"' in ntext
    assert '$si == "${HOST_IP}" || $si =~ "^172\\.(1[6-9]|2[0-9]|3[01])\\."' in ntext
    assert "service-control" in ntext and 'is_present_hf("X-Telrise-Geraet")' in ntext
    assert 'remove_hf("X-Telrise-Geraet");' in ns
    assert ns.index('remove_hf("X-Telrise-Geraet");') < ns.index('if (!lookup("location")) {')
    assert "$var(nur) = $sht(adr=>$var(ng));" in ns
    assert ns.index("record_route();") < ns.index('t_on_branch("NEUSTART");')
    assert 't_on_branch("NEUSTART");' in ns and ntext.count('t_reply("480", "Temporarily Unavailable");') >= 2
    assert "t_newtran()" in ntext
    bn = r["branch_route[NEUSTART]"]
    assert any(z.startswith("if ($var(za) != $var(nur)") for z in bn), bn
    assert "drop;" in bn
    if "WITH_STANDORTE" in gesetzt:
        assert "route(TUNNEL_ZIEL);" in bn
# Leitungsanzeige: wer hat angenommen (Call-ID + Anmeldename an telrise), einmal je Call-ID
for gesetzt in ({"WITH_ASTERISK"}, {"WITH_ASTERISK", "WITH_EXT"}, {"WITH_ASTERISK", "WITH_STANDORTE"}):
    r = routen(auswerten(NEU, gesetzt))
    reg = r["route[REGISTER]"]
    assert reg.index("$sht(adr=>@$var(gadr)) = $(au{s.tolower});") > reg.index("$sht(adr=>$(au{s.tolower})) = $var(gadr);")
    ta = r["onreply_route[TO_APP]"]
    i = ta.index("$sht(fertig=>$ci) = 1;")
    assert ta[i + 1] == "route(ANGENOMMEN_MELDEN);" and ta[i - 1] == 'if ($rs =~ "^2") {'
    assert ta.index('$var(gant) = $si + ":" + $sp;') < i
    if "WITH_STANDORTE" in gesetzt:
        assert "$var(gant) = $var(zpre) + $var(q);" in ta
    am = r["route[ANGENOMMEN_MELDEN]"]
    amt = "\n".join(am)
    assert am[0] == "if ($sht(fertig=>g$ci) != $null) return;" and am[1] == "$sht(fertig=>g$ci) = 1;"
    assert "if ($sht(adr=>$var(gk)) == $null) return;" in am
    assert "Event: x-telrise-angenommen" in amt and "X-Telrise-Call: \" + $ci" in amt
    assert '$uac_req(ruri) = "sip:telrise@${HOST_IP}:${SHARED_LINE_PORT}";' in am
# Hinweis-Anruf: Cisco-Telefone mit dialog-Abo (X-Telrise-Ohne, Gerätenamen von halten.py) bekommen keinen Zweig
for gesetzt in ({"WITH_ASTERISK"}, {"WITH_ASTERISK", "WITH_EXT"}, {"WITH_ASTERISK", "WITH_STANDORTE"}):
    r = routen(auswerten(NEU, gesetzt))
    hr = r["route[HINWEIS_RUF]"]
    assert 'remove_hf("X-Telrise-Ohne");' in hr and hr.index('remove_hf("X-Telrise-Ohne");') < hr.index('if (!lookup("location")) {')
    assert '$sht(hinweis=>$var(ok)) = 1;' in hr
    assert 'if ($var(on) =~ "^[a-z0-9]+$") {' in hr
    assert 'remove_hf("X-Telrise-Ohne");' in r["route[GERAET_HDR]"]
    ba = r["branch_route[TO_APP]"]
    i = ba.index('$var(ok) = "o:" + $ci + ":" + $sht(adr=>$var(gk));')
    assert ba[i + 1] == "if ($sht(hinweis=>$var(ok)) != $null) {" and "drop;" in ba[i + 2:i + 4], ba[i:i + 4]
    assert ba.index('if ($sht(hinweis=>$ci) != $null) {') < i
# mit CME nichts davon
for gesetzt in (set(), {"WITH_EXT"}):
    text = "\n".join(auswerten(NEU, gesetzt))
    for s in ("x-cisco-alarm", "token-registration", "service-control", "DIALOG_ABO", "NEUSTART", "ANGENOMMEN_MELDEN", "x-telrise-angenommen", "adr=>@", "SHARED_LINE_PORT};transport", "X-Telrise-Ohne"):
        assert s not in text, s
# --- Rand-Proxy (R1): Zweig WITH_RAND, nur mit Standorten und einer R-Zeile in der Datei standorte ---
VOR_RAND = (ROOT / "tests/daten/kamailio-vor-rand.cfg").read_text()
# ohne WITH_RAND genau wie vor dem Zweig (alle Betriebsarten, auch mit CME)
for gesetzt in (set(), {"WITH_EXT"}, {"WITH_ASTERISK"}, {"WITH_ASTERISK", "WITH_EXT"}, {"WITH_ASTERISK", "WITH_STANDORTE"},
                {"WITH_ASTERISK", "WITH_STANDORTE", "WITH_EXT"}):
    assert auswerten(NEU, gesetzt) == auswerten(VOR_RAND, gesetzt), f"ohne Rand geändert: {gesetzt}"

# entrypoint: WITH_RAND nur mit Standorten (Tunneladresse da) und R-Zeile, nie mit CME
(TMP / "st-rand").write_text("2 10.99.0.2\n3 10.99.0.3\nL7 2\nR 2\n")
(TMP / "st-ohne").write_text("2 10.99.0.2\nL7 2\n")
(TMP / "st-kaputt").write_text("2 10.99.0.2\nR x\nR 2 3\n")
(TMP / "st-ip").write_text("2 10.99.0.300\nR 2\n")   # Oktett > 255: passwd2htable legt rand nicht an
rd = erzeugen(ANLAGE="asterisk", STANDORTE="1", ADRESSE_DA="1", STANDORTE_FILE=str(TMP / "st-rand"))
assert "#!define WITH_RAND" in rd and "#!define WITH_STANDORTE" in rd and "${" not in rd
for env in ({"ANLAGE": "asterisk", "STANDORTE": "1", "ADRESSE_DA": "1", "STANDORTE_FILE": str(TMP / "st-ohne")},
            {"ANLAGE": "asterisk", "STANDORTE": "1", "ADRESSE_DA": "1", "STANDORTE_FILE": str(TMP / "st-kaputt")},
            {"ANLAGE": "asterisk", "STANDORTE": "1", "ADRESSE_DA": "1", "STANDORTE_FILE": str(TMP / "st-ip")},
            {"ANLAGE": "asterisk", "STANDORTE": "1", "ADRESSE_DA": "0", "STANDORTE_FILE": str(TMP / "st-rand")},
            {"ANLAGE": "asterisk", "ADRESSE_DA": "1", "STANDORTE_FILE": str(TMP / "st-rand")},
            {"ANLAGE": "cme", "STANDORTE": "1", "ADRESSE_DA": "1", "STANDORTE_FILE": str(TMP / "st-rand")}):
    assert "#!define WITH_RAND" not in erzeugen(**env), env

# Zwei Rands (rand_paar): die längere R-Zeile ist auch ein Rand; jede Adresse braucht ihre eigene Zeile
for inhalt, da in (("3 10.99.0.3\n4 10.99.0.4\nR 3 10.99.0.4 10.99.0.3 0\n", True),
                   ("3 10.99.0.3\n4 10.99.0.4\nR 3 10.99.0.3 10.99.0.4 1\n", True),
                   ("4 10.99.0.4\nR 3 10.99.0.4\n", True),            # der erste ist entkoppelt
                   ("4 10.99.0.4\nR 3 10.99.0.4 10.99.0.3 1\n", False)):
    (TMP / "st-paar").write_text(inhalt)
    text = erzeugen(ANLAGE="asterisk", STANDORTE="1", ADRESSE_DA="1", STANDORTE_FILE=str(TMP / "st-paar"))
    assert ("#!define WITH_RAND" in text) == da, inhalt

# passwd2htable: R <id> -> rand = Tunneladresse, rid = id (nur mit Zeile "<id> <wg_ip>", nur die erste)
for inhalt, erwartet in (("2 10.99.0.2\nR 2\nR 3\n3 10.99.0.3\n", ["rand:0:0:10.99.0.2:0", "rid:0:0:2:0"]),
                         ("2 10.99.0.2\nR 5\nR x\nR 2 3\n", [])):
    (TMP / "st-r").write_text(inhalt)
    r = subprocess.run([sys.executable, "-I", str(ROOT / "kamailio/passwd2htable.py"), "--standorte", str(TMP / "st-r"),
                        str(TMP / "db-r")], capture_output=True, text=True)
    assert r.returncode == 0, r
    tab = (TMP / "db-r/standort_wg").read_text().splitlines()[1:]
    assert [z for z in tab if z.startswith(("rand:", "rid:"))] == erwartet, tab

# ohne Rand: ZU_STANDORT wie bisher (nur FROM_APP), keine failure_route ZU_RAND
for gesetzt in ({"WITH_ASTERISK", "WITH_STANDORTE"}, {"WITH_ASTERISK", "WITH_STANDORTE", "WITH_EXT"}, {"WITH_ASTERISK"}):
    zeilen = auswerten(NEU, gesetzt)
    r = routen(zeilen)
    assert "failure_route[ZU_RAND]" not in r and "t_set_fr(125000, 5000);" not in r["route[ZU_LEITUNG]"]
    if "route[ZU_STANDORT]" in r:
        assert 't_on_failure("ZU_RAND");' not in r["route[ZU_STANDORT]"] and 't_on_failure("FROM_APP");' in r["route[ZU_STANDORT]"]
for gesetzt in ({"WITH_ASTERISK", "WITH_STANDORTE", "WITH_RAND"}, {"WITH_ASTERISK", "WITH_STANDORTE", "WITH_RAND", "WITH_EXT"}):
    zeilen = auswerten(NEU, gesetzt)
    text, r = "\n".join(zeilen), routen(zeilen)
    haupt, ga = r["request_route"], r["route[GERAET_ADR]"]
    assert 'modparam("htable", "htable", "mehr=>size=8;autoexpire=32;")' in text
    # Kopfzeilen des Rands gelten nur von seiner Tunneladresse; von allen anderen (Geräte, Anbieter, andere Standorte,
    # draußen) entfernt, bevor irgendetwas sie liest
    for h in ("X-Telrise-Rand", "X-Telrise-Rand-Geraet", "X-Telrise-Ziel-Uri"):
        assert f'remove_hf("{h}");' in ga, h
    gat = "\n".join(ga)
    # Anbieter direkt an der Zentrale (VON_LEITUNG): Hinweise des Rands weg, bevor Asterisk sie sieht
    vl = "\n".join(r["route[VON_LEITUNG]"])
    assert 'remove_hf_re("^[Xx]-([Cc][Mm][Ee]|[Tt][Ee][Ll][Rr][Ii][Ss][Ee])-([Rr][Aa][Nn][Dd]|[Zz][Ii][Ee][Ll]-[Uu][Rr][Ii]|[Qq][Uu][Ee][Ll][Ll][Ee])");' in vl
    assert '$var(rand) = 1;' in gat and '$sht(standort=>rid) != $null && $var(standort) == $sht(standort=>rid)' in gat
    assert '$var(standort) == $sht(standort=>rid)' in gat
    # X-Telrise-Amt-Leitung (wird am Anfang für alle entfernt) vorher nur gemerkt, gelesen nur vom Rand
    i = haupt.index('remove_hf("X-Telrise-Amt-Leitung");')
    assert any("$var(amtln)" in z for z in haupt[:i])
    # unbekannte Art: 403 ohne F2B (R10)
    assert 'sl_send_reply("403", "Art unbekannt");' in gat
    assert "route(F2B);" not in gat
    # Leitung des Rands nur, wenn sie zum Rand gehört (wie P17)
    vrl = r["route[VON_RAND_LEITUNG]"]
    assert 'sl_send_reply("403", "Leitung gehört nicht zu diesem Standort");' in gat
    assert 'append_hf("X-Telrise-Amt-Leitung: $var(randln)\\r\\n");' in vrl
    assert '$du = "sip:${CME_IP}:${CME_PORT};transport=udp";' in vrl
    assert 'sl_send_reply("403", "Anmeldung macht der Rand");' in vrl
    assert vrl.index("route(MEHRFACH);") < vrl.index("route(RELAY);")
    # Mehrfachanmeldung: zweite Kopie derselben Call-ID über den anderen Weg -> 482, kein F2B
    mf = r["route[MEHRFACH]"]
    assert 'sl_send_reply("482", "Merged");' in mf and "route(F2B);" not in mf
    assert "$sht(mehr=>$ci)" in "\n".join(mf)
    # Prüfen und Setzen unter der Sperre (beide Kopien in verschiedenen Prozessen)
    i_l, i_u = mf.index('sht_lock("mehr=>$ci");'), mf.index('sht_unlock("mehr=>$ci");')
    assert i_l < mf.index("if ($sht(mehr=>$ci) == $null) {") < mf.index("$var(mv) = $sht(mehr=>$ci);") < i_u
    assert not any("return;" in z or "exit;" in z for z in mf[i_l:i_u])
    # App hinter dem Rand: in den Tunnel immer RTP/AVP, nie SRTP der Apps (auch re-INVITE beim Halten)
    mo = r["route[MEDIA_OFFER]"]
    if "WITH_EXT" not in gesetzt:   # Anrufe an Adressen (ext 3) nur mit Zugang von außen
        assert not any("standort=>r" in z for z in mo)
    else:
      i_r = mo.index("if ($sht(standort=>rid) != $null && $sht(standort=>$var(rk)) == $sht(standort=>rid)) {")
      assert mo[i_r - 1] == '$var(rk) = "ip=" + $nh(d);'
      assert mo[i_r + 1].startswith('rtpengine_manage("RTP/AVP ') and mo[i_r + 2] == "return;"
      assert i_r < next(i for i, z in enumerate(mo) if "${APP_MEDIA}" in z)
    vl = r["route[VON_LEITUNG]"]
    assert vl.index("route(MEHRFACH);") < len(vl) - 1 - vl[::-1].index("route(RELAY);")
    assert vl.index("route(MEHRFACH);") > vl.index('$var(lgrund) = "ohne Leitung";')
    # Apps über den Rand: kein zweiter Digest, aber Nummer wie bei Apps; Anmeldung ohne www_challenge
    reg = r["route[REGISTER]"]
    assert reg[0] == "if ($var(randapp) == 1) {" and reg[1] == "route(REGISTER_RAND);"
    rr = "\n".join(r["route[REGISTER_RAND]"])
    assert "www_challenge" not in rr and "$sht(num=>$var(randgeraet)) != $tU" in rr
    assert '$avp(RECEIVED) = "sip:" + $var(qadr);' in rr and 'save("location")' in rr and "ts_append(" in rr
    app = r["route[FROM_APP]"]
    assert app[0] == "if ($var(randapp) == 1) {"
    assert "$sht(num=>$var(randgeraet)) != $fU" in "\n".join(app)
    assert "$var(geraet) = $var(randgeraet);" in app
    # Leitung am Rand: Klingeldauer von Asterisk, eigene 503 nur ohne jede Antwort des Rands; andere Standorte wie bisher
    zs = r["route[ZU_STANDORT]"]
    i_r = zs.index('if (is_method("INVITE") && $sht(standort=>rid) != $null && $var(st) == $sht(standort=>rid)) {')
    assert zs[i_r + 1:i_r + 3] == ["t_set_fr(125000, 5000);", 't_on_failure("ZU_RAND");'] and zs[i_r + 4] == 't_on_failure("FROM_APP");'
    assert zs.index("route(RELAY);") > i_r + 4
    fr = r["failure_route[ZU_RAND]"]
    # zweiter Rand (rand2, nur wenn er antwortet): ein Versuch über ihn, erst danach 503
    assert fr[0] == "if (!t_is_canceled() && !t_branch_replied() && $sht(standort=>rand2) != $null) {"
    i_z = fr.index("rtpengine_delete();")
    assert fr.index('t_on_failure("ZU_RAND2");') < fr.index("route(RELAY);") < i_z
    f2 = r["failure_route[ZU_RAND2]"]
    assert f2[:2] == ["rtpengine_delete();", "if (t_is_canceled()) exit;"]
    assert 't_reply("503", "Rand nicht erreichbar");' in f2 and not any("RELAY" in z for z in f2)
    assert fr[i_z + 1] == "if (t_is_canceled()) exit;" and "if (!t_branch_replied()) {" in fr
    assert 't_reply("503", "Rand nicht erreichbar");' in fr and not any("route(F2B)" in z for z in fr)
    zl = r["route[ZU_LEITUNG]"]
    i_l = zl.index('if ($sht(standort=>$var(lk)) == $sht(standort=>rid)) {')
    assert zl[i_l + 1] == "t_set_fr(125000, 5000);" and i_l < len(zl) - 1 - zl[::-1].index("route(RELAY);")
    # Folgeanfragen zum Rand (Leitung, Gegenstelle am Rand): alias im Contact löst der Rand auf, die Zentrale nicht
    # (sonst ginge das BYE von Asterisk direkt an den Anbieter statt durch den Tunnel)
    if "WITH_EXT" in gesetzt:
        wd = r["route[WITHINDLG]"]
        hq = "\n".join(wd)
        i_a = wd.index("if ($sht(standort=>rid) == $null || $sht(standort=>$var(rk)) != $sht(standort=>rid)) {")
        assert wd[i_a + 1] == "handle_ruri_alias();" and wd[i_a + 2] == "}" and hq.count("handle_ruri_alias();") == 1
    # Zweig an eine App über den Rand: RTP/AVP, SRTP macht der Rand
    ba = "\n".join(r["branch_route[TO_APP]"])
    assert '$var(rk) = "ip=" + $var(tph);' in ba and "$sht(standort=>$var(rk)) == $sht(standort=>rid)" in ba
    # Folgeanfragen vom Rand: Route nur mit eigenen Einträgen
    assert r["route[WITHINDLG]"][1:4] == ["if ($var(rand) == 1) {", "route(RAND_ROUTE);", "}"]
    rr2 = "\n".join(r["route[RAND_ROUTE]"])
    assert 'sl_send_reply("403", "Route nicht erlaubt");' in rr2 and '$var(i) == 0 && $var(rh) != "${WG_IP}"' in rr2
    if "WITH_EXT" in gesetzt:
        # Adressen von draußen über den Rand wie von draußen (FROM_OUTSIDE), nach draußen über den Rand
        assert '$var(randart) == "adresse"' in "\n".join(r["route[EXT_CHECK]"])
        out = r["route[TO_EXT_OUT]"]
        outt = "\n".join(out)
        assert 'append_hf("X-Telrise-Ziel-Uri: $var(zu)\\r\\n");' in out
        assert '$du = "sip:" + $sht(standort=>rand) + ":5060;transport=tcp";' in out
        assert "force_send_socket(tcp:${WG_IP}:5060);" in out
        for h in ("X-Telrise-Leitung", "X-Telrise-Ziel-Uri"):
            assert out.index(f'remove_hf("{h}");') < out.index('append_hf("X-Telrise-Ziel-Uri: $var(zu)\\r\\n");'), h
        assert out.index("route(DOMAIN_PRUEFEN);") < out.index('append_hf("X-Telrise-Ziel-Uri: $var(zu)\\r\\n");')
        assert "direction=tunnel" in "\n".join(r["route[FROM_EXT]"])
    else:
        assert "X-Telrise-Ziel-Uri: $var(zu)" not in text

# Jigasi ruft in die Anlage (Fax und Jitsi ohne CME): nur Anschlüsse/Gruppen per X-Telrise-Ziel, kein REFER
def test_asterisk_von_jigasi():
    for gesetzt in ({"WITH_ASTERISK"}, {"WITH_ASTERISK", "WITH_EXT"}):
        r = routen(auswerten(NEU, gesetzt))
        vj = r["route[VON_JIGASI]"]
        conf = r["route[CONF]"]
        i = conf.index("if ($si == $sht(conf=>@ip)) {")
        assert conf[i + 1:i + 3] == ["route(VON_JIGASI);", "exit;"], conf[i:i + 3]
        assert not any("${CME_IP}:${CME_PORT};transport" in z for z in conf[i:]), "Jigasi nie zur CME-Seite"
        assert 'if (!($rU =~ "^[1-9][0-9]{1,4}$")) {' in vj and 'sl_send_reply("404", "Not Found");' in vj
        for h in ("Jitsi-Conference-Room", "X-Telrise-Ziel", "X-Telrise-Adresse", "X-Telrise-Geraet", "X-Telrise-Room",
                  "P-Asserted-Identity", "Remote-Party-ID"):
            assert f'remove_hf("{h}");' in vj, h
        assert vj.index('remove_hf("X-Telrise-Ziel");') < vj.index('append_hf("X-Telrise-Ziel: $rU\\r\\n");')
        assert '$ru = "sip:jitsi@${CME_IP}:${CME_PORT}";' in vj
        assert "force_send_socket(udp:${HOST_IP}:${CONF_PORT});" in vj and "route(RELAY);" in vj
        assert 'remove_hf("X-Telrise-Room");' in r["route[GERAET_HDR]"]
        dlg = r["route[WITHINDLG]"]
        j = dlg.index('if (is_method("REFER") && $si == $sht(conf=>@ip)) {')
        assert 'sl_send_reply("403", "Verbinden nicht erlaubt");' in dlg[j:j + 4] and j < dlg.index("route(GERAET_HDR);")
        # Asterisk ohne X-Telrise-Room an den Konferenzport: nicht in den Warteraum (der wäre Kamailio selbst)
        assert "route(TO_CONFWAIT);" not in conf
        # Warteraum -> Jigasi: nur Asterisk selbst (feste Adresse), nicht jeder Container oder Rechner in 172.16/12
        assert 'if ($si == "${CME_IP}" && is_present_hf("X-Telrise-Room")) {' in conf, conf[:20]
        assert not any("172\\.(1[6-9]" in z for z in conf), "Docker-Netz darf in der Anlage nicht Jigasi anwählen"
        k = conf.index('if ($sht(conf=>~$var(room)) == $null) {')
        assert conf[k + 1] == 'sl_send_reply("403", "Unbekannter Raum");' and k < conf.index("route(TO_JIGASI);")
    for gesetzt in (set(), {"WITH_EXT"}):
        text = "\n".join(auswerten(NEU, gesetzt))
        assert "VON_JIGASI" not in text and "sip:jitsi@" not in text
        assert "conf=>~" not in text
test_asterisk_von_jigasi()
# --- Anbieter vor der CME (WITH_TRUNK, nur ANLAGE=cme mit mindestens einer Leitung) ---
def test_trunk_vorlage():
    for gesetzt in ({"WITH_TRUNK"}, {"WITH_TRUNK", "WITH_EXT"}):
        zeilen = auswerten(NEU, gesetzt)
        text, r = "\n".join(zeilen), routen(zeilen)
        for n in ("route[TRUNK_VON_ANBIETER]", "route[TRUNK_VON_CME]", "failure_route[TRUNK_AUTH]", "route[TRUNK_SOCKET]"):
            assert n in r, n
        va, vc, fa = r["route[TRUNK_VON_ANBIETER]"], r["route[TRUNK_VON_CME]"], r["failure_route[TRUNK_AUTH]"]
        for h in ("P-Asserted-Identity", "P-Preferred-Identity", "Remote-Party-ID"):
            assert f'remove_hf("{h}");' in va, h
        assert 'remove_hf_re("^X-Telrise-");' in va
        assert "route(F2B);" in va
        # nur bekannte Adressen (A-Zeilen), das Kürzel wählt nur die Leitung
        assert 'if ($sht(tk=>A$si) == $null) {' in va
        assert 'force_send_socket(udp:${HOST_IP}:${TRUNK_PORT});' in va and "record_route();" in va
        assert "route(FIX_PT);" in va and "route(FIX_PT);" in vc
        assert any("direction=ext direction=int" in z for z in va)
        assert any("direction=int direction=ext" in z for z in vc)
        # CME-Seite: nur von der CME, sonst still verwerfen
        assert vc[:3] == ['if ($Rp != ${TRUNK_PORT}) return;', 'if ($si != "${CME_IP}") {', 'exit;'], vc[:3]
        assert 't_on_failure("TRUNK_AUTH");' in vc
        assert '"110"' in "\n".join(vc) and '"112"' in "\n".join(vc)
        assert "uac_auth();" in fa and any("$sht(tka=>P" in z for z in fa)
        # Kennwort nie im Protokoll
        assert not any(z.startswith("xlog") and ("tka" in z or "avp(tpw)" in z) for z in zeilen)
        # keine Codec-Umrechnung
        for s in ("transcode", "codec-strip", "codec-mask"):
            assert s not in text, s
        assert 'modparam("uac", "reg_db_url"' in text and '"tk=>' in text and '"tka=>' in text
        # vor AST_CONTACT, Folgeanfragen mit Socket der Leitung
        rq = r["request_route"]
        assert rq.index("route(TRUNK_VON_ANBIETER);") < rq.index("route(AST_CONTACT);")
        assert rq.index("route(TRUNK_VON_CME);") < rq.index("route(AST_CONTACT);")
        assert "route(TRUNK_SOCKET);" in r["route[WITHINDLG]"]
    for gesetzt in (set(), {"WITH_EXT"}, {"WITH_ASTERISK"}):
        assert "TRUNK" not in "\n".join(auswerten(NEU, gesetzt)), gesetzt


def test_trunk_entrypoint():
    sh = (ROOT / "kamailio/entrypoint.sh").read_text()
    assert "gleich wie rtpengine" in sh
    leit = TMP / "trunk"
    leit.write_text("L1 sip.example.de 5060 udp plus 3027 ruri from,pai,ppi - +4930279990\nN+4930279990 1\n")
    mit = erzeugen(ANLAGE="cme", TRUNK_FILE=str(leit), SIP_PUBLIC_IP="203.0.113.5")
    assert "#!define WITH_TRUNK" in mit and "${" not in mit
    assert "listen=udp:172.30.78.20:5080 advertise 203.0.113.5:5080" in mit
    assert "listen=tcp:172.30.78.20:5080 advertise 203.0.113.5:5080" in mit
    assert "listen=udp:172.30.78.20:5065" in mit
    assert '"reg_contact_addr", "203.0.113.5:5080"' in mit
    # server_id je Start zufällig: Kamailio startet beim Ein-/Ausschalten der Leitungen neu, rtpengine hielt sonst
    # "answer" für eine Wiederholung eines alten Befehls (Ablauf TK4: Medien an rtpengine vorbei)
    ids = [re.search(r"^server_id=([0-9]+)$", erzeugen(ANLAGE="cme", TRUNK_FILE=str(leit), SIP_PUBLIC_IP="203.0.113.5"),
                     re.M) for _ in range(2)]
    assert all(ids) and ids[0].group(1) != ids[1].group(1), ids
    # ohne öffentliche Adresse, ohne Leitung, ohne CME: nie
    for env in ({"ANLAGE": "cme", "TRUNK_FILE": str(leit)},
                {"ANLAGE": "cme", "TRUNK_FILE": str(TMP / "fehlt"), "SIP_PUBLIC_IP": "203.0.113.5"},
                {"ANLAGE": "asterisk", "ADRESSE_DA": "1", "TRUNK_FILE": str(leit), "SIP_PUBLIC_IP": "203.0.113.5"}):
        aus = erzeugen(**env)
        assert "#!define WITH_TRUNK" not in aus and "listen=udp:172.30.78.20:5065" not in aus, env
        if env["ANLAGE"] == "cme":
            assert "server_id" not in aus, env
    # eine leere Datei (nur S/R/P) schaltet nicht ein
    leit.write_text("R 1\nP 203.0.113.5\n")
    assert "#!define WITH_TRUNK" not in erzeugen(ANLAGE="cme", TRUNK_FILE=str(leit), SIP_PUBLIC_IP="203.0.113.5")
    # CME-Betrieb ohne Leitung: Datei gleich wie ohne den Schalter
    assert erzeugen(ANLAGE="cme", TRUNK_FILE=str(leit), SIP_PUBLIC_IP="203.0.113.5") == erzeugen(ANLAGE="cme")


test_trunk_vorlage()
test_trunk_entrypoint()


def test_ki_nur():
    """KI-Empfang: X-Telrise-Nur von Asterisk wählt nur Tischtelefone oder nur Apps (htable kinur)"""
    for gesetzt in ({"WITH_ASTERISK"}, {"WITH_ASTERISK", "WITH_EXT"}, {"WITH_ASTERISK", "WITH_STANDORTE"}):
        z = auswerten(NEU, gesetzt)
        r = routen(z)
        assert any(x.startswith('modparam("htable", "htable", "kinur=>') and "autoexpire=300" in x for x in z)
        fc = r["route[FROM_CME]"]
        i = fc.index('if (is_present_hf("X-Telrise-Nur")) {')
        assert i < fc.index("route(PUSH);"), "vor dem Push"
        kn = r["route[KI_NUR]"]
        assert '$var(kn) = $(hdr(X-Telrise-Nur){s.trim}{s.tolower});' in kn
        assert 'if ($var(kn) == "telefone" || $var(kn) == "apps") {' in kn
        assert '$sht(kinur=>$ci) = $var(kn);' in kn and 'remove_hf("X-Telrise-Nur");' in kn
        # nur Tischtelefone: kein Push, kein Warte-Zweig (Apps würden geweckt und gleich verworfen)
        j = fc.index('if ($sht(kinur=>$ci) == "telefone") {')
        assert fc[j + 1] == "$var(pushed) = 0;" and fc[j + 2] == "} else {" and fc[j + 3] == "route(PUSH);"
        ba = r["branch_route[TO_APP]"]
        k = ba.index('if ($sht(kinur=>$ci) == "telefone" && $ru =~ "pn-provider=|telrise-srtp=1") {')
        assert ba[k + 1] == "drop;"
        k = ba.index('if ($sht(kinur=>$ci) == "apps" && !($ru =~ "pn-provider=|telrise-srtp=1")) {')
        assert ba[k + 1] == "drop;"
        assert 'remove_hf("X-Telrise-Nur");' in r["route[GERAET_HDR]"], "Geräte dürfen X-Telrise-Nur nicht setzen"
    for gesetzt in (set(), {"WITH_EXT"}):
        assert "X-Telrise-Nur" not in "\n".join(auswerten(NEU, gesetzt)) and "kinur" not in "\n".join(auswerten(NEU, gesetzt))


test_ki_nur()
print("ok")
