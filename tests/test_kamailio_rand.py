"""Kamailio des Rand-Proxys (KAMAILIO_ROLLE=rand): Tabellen aus den Dateien des Abrufs und rand.cfg.template, auf
demselben Weg wie entrypoint.sh (kamailio/rand_tabellen.py). kamailio -c mit dem Image läuft in tests/anlage/los.sh
(kamailio_pruefen), dieses Image hat kein Kamailio."""
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "kamailio"))
import rand_tabellen as rt  # noqa: E402

sys.path.insert(0, str(ROOT / "tests"))
from test_kamailio_cfg import auswerten, routen  # noqa: E402

fehler = 0


def check(bed, text):
    global fehler
    if not bed:
        fehler += 1
        print("FEHLER:", text)


GERAET_KW = "Geraete-Klartext-4711"        # Kennwort eines Geräts: kommt am Rand nie an, nur als HA1
PROVIDER_KW = "Anbieter-Kennwort-0815"
REALM = "anlage.test"
HA1 = hashlib.md5(f"MOBanna:{REALM}:{GERAET_KW}".encode()).hexdigest()
K1, K2, K3 = "0123456789abcdef", "fedcba9876543210", "00112233445566ff"

tmp = Path(tempfile.mkdtemp())
rd, ziel, uac = tmp / "rand", tmp / "run", tmp / "run" / "uacdb"
rd.mkdir()
(rd / "ha1").write_text(f"MOBanna {HA1} 21\nMOBbob {'b' * 32} 22\nkaputt\n")
(rd / "leitungen.json").write_text(json.dumps([
    {"id": 1, "kuerzel": K1, "server": "sip.anbieter.test", "port": 5060, "transport": "udp", "benutzer": "konto1",
     "kennwort": PROVIDER_KW, "format": "e164", "gerufen": "to", "mehrfach": 1, "ersatz": 0, "nummern": ["+493027990"]},
    {"id": 2, "kuerzel": K2, "server": "198.51.100.9", "port": 5070, "transport": "tcp", "benutzer": "konto2",
     "kennwort": "", "format": "e164", "gerufen": "to", "mehrfach": 0, "ersatz": 0, "nummern": []},
    # TLS erzeugt telrise am Rand nicht; fällt heraus
    {"id": 3, "kuerzel": K3, "server": "tls.anbieter.test", "port": 5061, "transport": "tls", "benutzer": "konto3",
     "kennwort": "x", "format": "e164", "gerufen": "to", "mehrfach": 0, "ersatz": 0, "nummern": []},
]))
(rd / "domains.json").write_text(json.dumps({"modus": "nur", "liste": ["partner.test", "*.firma.test", "kaputt"]}))
(rd / "name.json").write_text(json.dumps({"sip_gw_name": "Sip.Example.Test", "sip_domain": REALM,
                                          "eigene_domains": ["example.test", "zweite.test"]}))
OEFF = "203.0.113.5"
aufgeloest = []


def aufloesen(host):
    aufgeloest.append(host)
    return ["198.51.100.7"] if host == "sip.anbieter.test" else []


geaendert = rt.schreiben(rd, ziel, uac, OEFF, aufloesen)
check(set(geaendert) == {"ha1", "num", "ln", "lauth", "dom", "nb", "uacreg"}, f"erstes Schreiben: alles neu ({geaendert})")
check(rt.schreiben(rd, ziel, uac, OEFF, aufloesen) == [], "unverändert: nichts neu geschrieben")
for o in (ziel, uac):
    check(stat.S_IMODE(o.stat().st_mode) == 0o700, f"{o.name}: 0700")
for f in [*ziel.glob("*_r"), uac / "uacreg"]:
    check(stat.S_IMODE(f.stat().st_mode) == 0o600, f"{f.name}: 0600")


def tabelle(name):
    zeilen = (ziel / f"{name}_r").read_text().splitlines()
    check(zeilen[0] == rt.KOPF, f"{name}: Kopf von db_text")
    out = {}
    for z in zeilen[1:]:
        teile = re.split(r"(?<!\\):", z)
        out[teile[0].replace("\\:", ":")] = teile[3].replace("\\:", ":")
    return out


check(tabelle("ha1") == {"mobanna": HA1, "mobbob": "b" * 32}, "ha1: Gerät klein -> HA1, kaputte Zeilen fallen heraus")
check(tabelle("num") == {"mobanna": "21", "mobbob": "22"}, "num: Gerät klein -> Nummer")
ln = tabelle("ln")
check(ln.get(K1) == "1" and ln.get(K2) == "2" and ln.get("i:1") == K1 and K3 not in ln, f"ln: Kürzel <-> Leitung, ohne TLS ({ln})")
check(ln.get("q:198.51.100.7") == "1" and ln.get("q:198.51.100.7:1") == "1" and ln.get("q:198.51.100.9:2") == "1",
      "ln: Adressen der Anbieter (aufgelöst bzw. IP)")
check("198.51.100.9" not in aufgeloest, "IP-Adressen werden nicht aufgelöst")
la = tabelle("lauth")
check(la == {"u:1": "konto1", "r:1": "konto1", "p:1": PROVIDER_KW, "z:1": "sip.anbieter.test:5060",
             "u:2": "konto2", "r:2": "konto2", "z:2": "198.51.100.9:5070;transport=tcp"}, f"lauth: Zugang und Ziel je Leitung, leeres Kennwort ohne Eintrag ({la})")
# Benutzer der R-URI zur Zentrale wie contact_user auf dem direkten Weg (waehlplan.py: quote(…, safe=""))
from urllib.parse import quote as _quote
for konto, erwartet in (("kunde@anbieter.de", "kunde%40anbieter.de"), ("+4930271234", "%2B4930271234"),
                        ("konto1", "konto1"), ("a b:c;d", "a%20b%3Ac%3Bd")):
    check(rt.ruri_benutzer(konto) == erwartet == _quote(konto, safe=""), f"R-URI-Benutzer {konto!r} -> {erwartet}")
check(rt.ruri_benutzer("") == "" and rt.ruri_benutzer(None) == "" and rt.ruri_benutzer("x" * 200) == "",
      "R-URI-Benutzer: leer, kein Text, zu lang -> Kürzel")
for name in ("ha1", "num", "ln", "lauth", "dom"):
    check(not any(re.split(r"(?<!\\):", z)[3] == "" for z in (ziel / f"{name}_r").read_text().splitlines()[1:]),
          f"{name}: kein leerer Wert (db_text lehnt die Tabelle sonst ab)")
dom = tabelle("dom")
check(dom == {"@m": "nur", "@x=partner.test": "1", "@x=*.firma.test": "1", "@d=sip.example.test": "1",
              "@d=anlage.test": "1", "@d=example.test": "1", "@d=zweite.test": "1"}, f"dom: Regel und eigene Domains ({dom})")
uz = (uac / "uacreg").read_text().splitlines()
check(uz[0] == rt.UACREG_KOPF and len(uz) == 3, "uacreg: Kopf und zwei Leitungen")
u1 = re.split(r"(?<!\\):", uz[1])
check(u1[1] == K1 and u1[2] == K1 and u1[4] == "konto1" and u1[5] == "sip.anbieter.test" and u1[8] == PROVIDER_KW,
      f"uacreg: l_uuid = Kürzel, Konto beim Anbieter ({u1})")
check(u1[10] == "sip\\:sip.anbieter.test\\:5060" and u1[14] == f"{OEFF}\\:5060" and u1[15] == f"udp\\:{OEFF}\\:5060",
      f"uacreg: Proxy, Contact und Socket ({u1[10:]})")
u2 = re.split(r"(?<!\\):", uz[2])
check(u2[14] == f"{OEFF}\\:5060;transport=tcp" and u2[15] == f"tcp\\:{OEFF}\\:5060", f"uacreg: TCP-Leitung ({u2[14:]})")
# NAT: Contact mit der öffentlichen, Socket mit der lokalen Adresse
nat = re.split(r"(?<!\\):", rt.tabellen(rd, OEFF, aufloesen, "10.0.0.5")["uacreg"][0])
check(nat[15] == "udp\\:10.0.0.5\\:5060" and nat[14] == f"{OEFF}\\:5060" and nat[3] == OEFF,
      f"uacreg hinter NAT: Socket lokal, Contact öffentlich ({nat[14:]})")
check((uac / "version").read_text().splitlines()[1] == "0:uacreg:5", "uac: Version der Tabelle")
# „alle“: keine Regel
(rd / "domains.json").write_text(json.dumps({"modus": "alle", "liste": ["partner.test"]}))
check(rt.schreiben(rd, ziel, uac, OEFF, aufloesen) == ["dom"] and "@m" not in tabelle("dom")
      and "@x=partner.test" not in tabelle("dom"), "Modus alle: keine Regel, nur eigene Domains")
check(rt.namen(rd) == {"gw": "sip.example.test", "realm": REALM, "eigene": ["example.test", "zweite.test"]}, "namen")
check(rt.namen(tmp / "fehlt") == {"gw": "", "realm": "telrise", "eigene": []}, "namen ohne name.json")

# ---------------- Vorlage ----------------
VORLAGE = (ROOT / "kamailio/rand.cfg.template").read_text()
WERTE = {"LOKAL": "10.0.0.5", "OEFF": OEFF, "TLS_NAME": "sip.example.test", "WG_IP": "10.99.0.9",
         "ZENTRALE": "10.99.0.1", "DBDIR": "/data/kamailio/db", "LOG_LEVEL": "2", "SERVER_ID": "12345",
         "RTPENGINE_NG_PORT": "2223", "REALM": REALM, "MERKMAL": ""}
cfg_tls = rt.vorlage_fuellen(VORLAGE, WERTE, True)
cfg = rt.vorlage_fuellen(VORLAGE, WERTE, False)
check(cfg_tls.splitlines()[1] == "#!define WITH_TLS" and not re.search(r"^#!define WITH_TLS", cfg, re.M),
      "TLS nur mit Zertifikat")
try:
    rt.vorlage_fuellen(VORLAGE, {k: v for k, v in WERTE.items() if k != "REALM"}, False)
    check(False, "fehlender Platzhalter muss scheitern")
except ValueError as e:
    check("REALM" in str(e), f"fehlender Platzhalter genannt ({e})")
try:
    rt.vorlage_fuellen(VORLAGE, dict(WERTE, REALM='x"; exit;'), False)
    check(False, "Wert mit Sonderzeichen muss scheitern")
except ValueError:
    pass
check(set(re.findall(r"\$\{([A-Z_]+)\}", VORLAGE)) == set(WERTE), "Vorlage nutzt genau die Platzhalter von entrypoint.sh")
ep = (ROOT / "kamailio/entrypoint.sh").read_text()
for k in WERTE:
    check(f"{k}=" in ep, f"entrypoint.sh setzt {k}")

# Keine Klartext-Kennwörter der Geräte; Zugänge der Anbieter nur in lauth/uacreg (0600), nie in der Konfiguration
alles = cfg_tls + "".join(f.read_text() for f in ziel.rglob("*") if f.is_file())
check(GERAET_KW not in alles, "Kennwort eines Geräts nirgends (nur HA1)")
check(PROVIDER_KW not in cfg_tls, "Kennwort des Anbieters nicht in der Konfiguration")
check(PROVIDER_KW not in "".join(f.read_text() for f in ziel.glob("*_r") if f.name != "lauth_r"),
      "Kennwort des Anbieters nur in lauth und uacreg")
check(not re.search(r"xlog\([^)]*(lauth=>p|nb_p|auth_password)", VORLAGE), "Kennwort nie im Protokoll")

for gesetzt in ({"WITH_TLS"}, set()):
    r = routen(auswerten(VORLAGE, gesetzt))
    rr = r["request_route"]
    # X-Telrise-* von draußen: QUELLE entfernt sie vor allem anderen; nur von der Zentrale bleiben sie bis VON_ZENTRALE
    erste = [z for z in rr if z.startswith("route(")]
    check(erste and erste[0] == "route(QUELLE);", f"request_route: zuerst QUELLE ({erste[:2]}, {gesetzt})")
    q = r["route[QUELLE]"]
    i_tunnel = next(i for i, z in enumerate(q) if "return;" in z)
    check(any("route(X_TELRISE_WEG);" in z for z in q[i_tunnel:]), "QUELLE: von draußen X-Telrise-* weg")
    weg = r["route[X_TELRISE_WEG]"]
    m = re.search(r'remove_hf_re\("([^"]+)"\)', " ".join(weg))
    check(m is not None, "X_TELRISE_WEG: remove_hf_re")
    if m:
        muster = re.compile(m.group(1))
        for h in ("X-Telrise-Quelle", "x-telrise-rand", "X-Telrise-Amt-Leitung", "X-Telrise-Ziel-Uri", "X-Telrise-Rand-Geraet"):
            check(muster.search(h), f"X_TELRISE_WEG trifft {h}")
        check(not muster.search("X-Telrisex") and not muster.search("Via"), "X_TELRISE_WEG trifft sonst nichts")
    for name in ("onreply_route[ANTWORT]", "onreply_route[REGISTER]"):
        check(r[name] and r[name][0] == "route(X_TELRISE_WEG);", f"{name}: X-Telrise-* zuerst weg (Antworten von draußen)")
    # Was an die Zentrale geht, trägt X-Telrise-Rand; App-Anfragen ohne fremde Identität
    for name, art in (("route[REGISTER_APP]", "app"), ("route[VON_APP]", "app"), ("route[VON_LEITUNG]", "leitung"),
                      ("route[VON_ADRESSE]", "adresse")):
        text = "\n".join(r[name])
        check(f"X-Telrise-Rand: {art}" in text and "X-Telrise-Quelle: $si:$sp" in text, f"{name}: X-Telrise-Rand {art} und Quelle")
        check("route(ZUR_ZENTRALE);" in text, f"{name}: zur Zentrale")
    for name in ("route[VON_APP]", "route[VON_ADRESSE]"):
        text = "\n".join(r[name])
        for h in ("P-Asserted-Identity", "P-Preferred-Identity", "Remote-Party-ID"):
            check(f'remove_hf("{h}")' in text, f"{name}: {h} weg")
    # REGISTER ohne TLS: 403 und F2B, vor dem Digest
    ra = r["route[REGISTER_APP]"]
    i = next(i for i, z in enumerate(ra) if z.startswith('if ($pr != "tls")'))
    block = ra[i:i + 4]
    check(any("route(F2B);" in z for z in block) and any('sl_send_reply("403"' in z for z in block),
          f"REGISTER ohne TLS: 403 und F2B ({block})")
    check(i < next(j for j, z in enumerate(ra) if "www_authenticate" in z), "TLS-Prüfung vor dem Digest")
    check(any('pv_www_authenticate("${REALM}", "$sht(ha1=>$(au{s.tolower}))"' in z for z in ra), "Digest gegen ha1")
    check(any("$sht(num=>$(au{s.tolower})) != $tU" in z for z in ra), "Nummer im To = Nummer des Geräts")
    check(any("add_path_received()" in z for z in ra), "Path mit received")
    vd = r["route[VON_DRAUSSEN]"]
    check(vd.index(next(z for z in vd if 'is_method("REGISTER")' in z)) < vd.index(next(z for z in vd if "VON_LEITUNG" in z)),
          "REGISTER vor allem anderen")
    # F2B: nie Tunnel, private Netze, Anbieter; Adresse am Zeilenende (fail2ban-Filter)
    f2b = "\n".join(r["route[F2B]"])
    check("$var(vonz) == 1" in f2b and "192\\.168\\." in f2b and "$sht(ln=>q:$si)" in f2b, "F2B: Tunnel, privat, Anbieter ausgenommen")
    check(re.search(r'xlog\("L_WARN", "(?:\$\{MERKMAL\})?F2B: .* von \$si\\n"\)', f2b), "F2B: Zeile endet mit der Adresse")
    # Leitung von fremder Adresse: 403 ohne F2B
    vl = r["route[VON_LEITUNG]"]
    i = next(i for i, z in enumerate(vl) if "$sht(ln=>q:$si:$var(id))" in z)
    check(any('sl_send_reply("403"' in z for z in vl[i:i + 4]) and not any("F2B" in z for z in vl[i:i + 4]),
          "Leitung: fremde Adresse 403 ohne F2B")
    # Tunnel nur von der Zentrale
    check(any('$si != "${ZENTRALE}"' in z or '$si != "10.99.0.1"' in z for z in q), "Tunnel nur von der Zentrale")
    # Notbetrieb (Aufgabe 5): Zentrale tot laut dispatcher -> Routen NB_*; Hooks an den Eingängen
    check(not r.get("route[NOTBETRIEB]"), "Platzhalter NOTBETRIEB (503) weg")
    check(any('if (!ds_is_active("1")) $var(nb) = 1;' in z for z in rr), "request_route: $var(nb) aus dem dispatcher")
    for name, ziel in (("route[REGISTER_APP]", "route(NB_REGISTER);"), ("route[VON_APP]", "route(NB_APP);"),
                       ("route[VON_LEITUNG]", "route(NB_REIN);")):
        t = "\n".join(r[name])
        check(f"if ($var(nb) == 1) {{\n{ziel}" in t, f"{name}: im Notbetrieb {ziel}")
    t = "\n".join(r["route[REGISTER_APP]"])
    check(t.index("www_authenticate") < t.index("route(NB_REGISTER);") < t.index("route(ZUR_ZENTRALE);"),
          "REGISTER_APP: Notbetrieb erst nach dem Digest, vor der Zentrale")
    t = "\n".join(r["route[VON_APP]"])
    check(t.index("proxy_authenticate") < t.index("route(NB_APP);") < t.index("route(ZUR_ZENTRALE);"),
          "VON_APP: Notbetrieb erst nach dem Digest")
    t = "\n".join(r["route[VON_LEITUNG]"])
    check(t.index("$sht(ln=>q:$si:$var(id))") < t.index("route(NB_REIN);"), "VON_LEITUNG: Notbetrieb erst nach der Adressprüfung")
    t = "\n".join(r["route[VON_ADRESSE]"])
    check('"480", "Zentrale nicht erreichbar"' in t, "VON_ADRESSE: im Notbetrieb 480")
    nr = "\n".join(r["route[NB_REGISTER]"])
    check("if ($var(ex) > 60) $var(ex) = 60;" in nr and 'save("location")' in nr and "$shtex(nbr=>$avp(lk)) = $var(ex);" in nr,
          "NB_REGISTER: höchstens 60 s, Registrar am Rand")
    check('ts_append("location"' in nr, "NB_REGISTER: wartender Anruf bekommt das Gerät")
    na = "\n".join(r["route[NB_APP]"])
    check(na.index("nz:$rU") < na.index("route(NB_NOTRUF);") < na.index("a:$rU") < na.index("route(NB_INTERN);")
          < na.index("route(NB_RAUS);"), "NB_APP: Notruf vor intern vor hinaus")
    check(na.index("route(NB_NOTRUF);") < na.index('has_body("application/sdp")'), "NB_APP: Notruf auch ohne SDP (vor der 488)")
    va_ = "\n".join(r["route[VON_APP]"])
    check(va_.index("route(NB_APP);") < va_.index("set_contact_alias();"), "VON_APP: Notbetrieb vor set_contact_alias")
    check("set_contact_alias();" in "\n".join(r["route[NB_INTERN]"]), "NB_INTERN: alias selbst")
    nr_ = "\n".join(r["route[NB_REGISTER]"])
    check(nr_.index('save("location", "0x02");') < nr_.index('"Retry-After: 30\\r\\n"') < nr_.index('sl_send_reply("503"')
          < nr_.index('if (!save("location"))'), "NB_REGISTER: Abmelden im Notbetrieb 503 mit Retry-After")
    for name in ("route[ZUR_ZENTRALE]", "route[NACH_DRAUSSEN]"):
        check("t_set_fr(0, 10000);" in "\n".join(r[name]), f"{name}: weitergeleitet 10 s (global 3 s)")
    t = "\n".join(r["route[NACH_DRAUSSEN]"])
    check(t.index("t_set_fr(0, 10000);") < t.index("$var(draussen) = 1;"), "NACH_DRAUSSEN: Zeitlimit nur für erlaubte Ziele")
    check('"503", "Zentrale nicht erreichbar"' in na and 'is_present_hf("Replaces")' in na, "NB_APP: nur neue Anrufe")
    ra = "\n".join(r["route[NB_RAUS]"])
    check('$var(w) =~ "^11(5|6[0-9]{3}|8[0-9]{2,3})$"' in ra and 'if ($var(w) =~ "^118") $var(teuer) = 1;' in ra,
          "NB_RAUS: Sondernummern unverändert, 118xx kostet")
    check('if (!($var(e) =~ "^\\+49") || $var(e) =~ "^\\+49900") $var(teuer) = 1;' in ra,
          "NB_RAUS: Ausland (^00 / ^+ ohne 49) und 0900 kosten")
    check('$var(e) = "+" + $(var(w){s.substr,2,0});' in ra and '$var(e) = "+49" + $(var(w){s.substr,1,0});' in ra
          and "av:$var(nr)" in ra, "NB_RAUS: 00 -> +, 0 -> +49, sonst Vorwahl")
    check('$var(teuer) == 1 && $sht(nb=>au:$var(nr)) == $null' in ra and '"403", "Ausland nicht freigegeben"' in ra,
          "NB_RAUS: teuer nur mit Freigabe")
    check('"^\\+[1-9][0-9]{4,16}$"' in ra and '"^\\+490"' in ra, "NB_RAUS: E.164 geprüft wie [e164]")
    check("al:$var(nr)" in ra and "as:$var(nr)" in ra and "lf:$var(lid)" in ra, "NB_RAUS: Leitung und Absender des Anschlusses")
    nn = "\n".join(r["route[NB_NOTRUF]"])
    check("$sht(nb=>nl)" in nn and "$var(abs) = $sht(nb=>ns);" in nn and "$var(wahl) = $rU;" in nn,
          "NB_NOTRUF: Notrufleitung, Absender standard, Ziel unverändert")
    nh = "\n".join(r["route[NB_HINAUS]"])
    check("route(NACH_DRAUSSEN);" in nh and 't_on_failure("LEITUNG_AUTH");' in nh and "uac_replace_from(" in nh
          and 'add_rr_param(";telrise-nb=$var(nbw)");' in nh, "NB_HINAUS: Digest der Leitung, Absender, Prüfwert")
    check("direction=ext direction=ext" in nh and "X-Telrise" not in nh, "NB_HINAUS: Medien draußen, keine X-Telrise-*")
    check('append_hf("P-Asserted-Identity: <sip:$var(abs)@$var(lh)>\\r\\n");' in nh
          and nh.index('remove_hf("P-Asserted-Identity");') < nh.index('append_hf("P-Asserted-Identity'), "NB_HINAUS: PAI im Format der Leitung")
    nc = "\n".join(r["route[NB_CONTACT_ZUR_LEITUNG]"])
    check("route(NB_CONTACT_ZUR_LEITUNG);" in nh, "NB_HINAUS: Contact über NB_CONTACT_ZUR_LEITUNG")
    check("re.subst,/;(pn-[a-z-]+|cme-[a-z-]+|telrise-[a-z-]+|alias)=[^;>]*//gi" in nc and 'remove_hf("Contact");' in nc
          and 'append_hf("Contact: <$var(cu)>\\r\\n");' in nc and 'nat_uac_test("18")' in nc
          and ';alias=" + $si + "~" + $sp + "~" + $prid' in nc, "NB_CONTACT_ZUR_LEITUNG: ohne pn-*, telrise-*, cme-*, +sip.instance, mit alias")
    m_ = re.search(r"re\.subst,(/[^/]+/)/gi", nc)
    if m_:
        rx_ = re.compile(m_.group(1)[1:-1], re.I)
        ct_ = "sip:21@198.51.100.50:5555;transport=tls;pn-provider=apns;pn-prid=abc;pn-param=T.x.voip;telrise-srtp=1;telrise-enc=1;alias=1.2.3.4~5~3;ob"
        check(rx_.sub("", ct_) == "sip:21@198.51.100.50:5555;transport=tls;ob", f"Contact-Filter ({rx_.sub('', ct_)})")
    check(nh.index('if (has_body("application/sdp")) {') < nh.index("rtpengine_offer("), "NB_HINAUS: rtpengine nur mit SDP")
    # Gespräche des Notbetriebs: Dialog bekannt, eigene Route, Quelle der Leitung, Ziel geprüft vor dem Digest
    nd_ = "\n".join(r["route[NB_DIALOG]"])
    i_lr = nd_.index("loose_route()")
    check(nd_.index("$sht(nbd=>t:$ci) == $null") < nd_.index('"fremde Route"') < nd_.index("$sht(ln=>q:$si:$var(lid)) == $null") < i_lr,
          "NB_DIALOG: Dialog, Route, Quelle der Leitung vor loose_route")
    i_ziel = nd_.index("$sht(ln=>q:$var(nd):$var(lid)) == $null && $var(nd) != $var(zh) && $var(nd) != $var(nk)")
    check(nd_.index('$avp(ln) = $var(lid);') < nd_.index("route(NB_CONTACT_ZUR_LEITUNG);") < nd_.index("} else {", nd_.index('$avp(ln) = $var(lid);')),
          "NB_DIALOG: Contact der App zur Leitung bereinigt")
    i_nc = nd_.index("set_forward_no_connect();")
    check(nd_.index('$sht(nbd=>ls:$ci) == $var(quelle)) && nat_uac_test("18")', i_nc) < nd_.index("set_contact_alias();", i_nc),
          "NB_DIALOG: alias für Anfragen einer App an eine App")
    na = "\n".join(r["onreply_route[NB_ANTWORT]"])
    check(na.index("$sht(ln=>q:$si:$var(al)) != $null") < na.index("$sht(nbd=>k:$ci) = $(ct{nameaddr.uri}{uri.host}{s.tolower});")
          < na.index("route(NB_CONTACT_ZUR_LEITUNG);") < na.index("set_contact_alias();"),
          "NB_ANTWORT: Contact-Host nur vom Anbieter, Antwort der App bereinigt")
    check(i_lr < i_ziel < nd_.index("$avp(ln) = $var(lid);") < nd_.index('t_on_failure("LEITUNG_AUTH");'),
          "NB_DIALOG: Digest der Leitung nur an den Anbieter")
    check('$var(fremd) > 0 || $var(np) == "udp"' in nd_ and nd_.index('$var(fremd) > 0') < nd_.index("set_forward_no_connect();"),
          "NB_DIALOG: Ziel App nur ohne fremde Routen über die bestehende Verbindung")
    ni = "\n".join(r["route[NB_REIN]"])
    check(ni.index("rf:$var(id)") < ni.index("rz:$rU") < ni.index("rz:$tU") and '"480"' in ni,
          "NB_REIN: Kontoname, R-URI, To; sonst 480")
    nru = "\n".join(r["route[NB_RUF]"])
    check('sht_iterator_start("nbi", "lokal")' in nru and "route(NB_PUSH);" in nru and 'lookup_to_dset("location"' in nru
          and 'ts_store("$var(ruri)");' in nru and nru.index("t_newtran()") < nru.index("ts_store("),
          "NB_RUF: gemerkte Geräte, Push, Registrar, tsilo")
    check(nru.count("$du = $null;") >= 2, "NB_RUF: Warte-Zweig ohne $du")
    np = "\n".join(r["route[NB_PUSH]"])
    check("&enc=1" in np and "127.0.0.1:8092" in np and "pushed=>$var(pk)" in np, "NB_PUSH: immer enc=1, einmal je Anruf")
    pa = "\n".join(r["route[NB_PUSH_ABBRUCH]"])
    check("cancel=1" in pa and "telrise-srtp" in pa and "$var(pc_keep)" in pa, "NB_PUSH_ABBRUCH: nur telrise-srtp=1, ohne annehmendes Gerät")
    nz = "\n".join(r["branch_route[NB_ZWEIG]"])
    check("set_forward_no_connect();" in nz and "drop;" in nz and "RTP/SAVP" in nz, "NB_ZWEIG: bestehende Verbindung, nie zum Anrufer")
    nd = "\n".join(r["route[NB_DIALOG]"])
    check('"403", "Verbinden nicht erlaubt"' in nd and "route(NACH_DRAUSSEN);" in nd and 'rtpengine_delete();' in nd,
          "NB_DIALOG: kein REFER, nur nach draußen, BYE gibt frei")
    npw = "\n".join(r["route[NB_PRUEFWERT]"])
    def _ableitung(text, var):
        m = re.search(r'\$var\(' + var + r'\) = "([^"]*)" \+ \$sht\(geheim=>ra\) \+ "([^"]*)" \+ \$ci;', text)
        return (lambda g, ci: m.group(1) + g + m.group(2) + ci) if m else None
    fa, fn = _ableitung(ap_ := "\n".join(r["route[A_PRUEFWERT]"]), "ax"), _ableitung("\n".join(r["route[NB_PRUEFWERT]"]), "nbx")
    check(fa and fn, "telrise-a und telrise-nb: Ableitungen gefunden")
    if fa and fn:
        g = "0123456789abcdef" * 2
        for x in ("X", "abc@host", "", "nb|x"):
            for pre in ("nb:", ":nb:", "nb|", "|nb|", "a|", ""):
                check(fa(g, pre + x) != fn(g, x) and fn(g, pre + x) != fa(g, x), f"keine Kollision telrise-a/telrise-nb ({pre!r}+{x!r})")
        check(not fa(g, "").startswith(fn(g, "")[:2]) and fa(g, "")[0] != fn(g, "")[0], "Präfixe verschieden ab dem ersten Zeichen")
    check(npw.index('$var(nbw) = "";') < npw.index("{s.md5}") and '$var(nbx) = "nb|" + $sht(geheim=>ra) + "|" + $ci;' in npw,
          "NB_PRUEFWERT: fail-closed, eigener Prüfwert")
    wdn = "\n".join(r["route[WITHINDLG]"])
    i_nb = wdn.index(";telrise-nb=[0-9a-f]+")
    check('$var(vonz) != 1 && $route_uri != $null && $(route_uri{s.tolower}) =~ ' in wdn[max(0, i_nb - 120):i_nb]
          and wdn.index("route(NB_PRUEFWERT);", i_nb) < wdn.index('$var(nbw) != "" && $var(nbr) == $var(nbw)', i_nb)
          < wdn.index("route(NB_DIALOG);", i_nb) < wdn.index("loose_route()"),
          "WITHINDLG: Notbetrieb-Dialog nur mit passendem Prüfwert, vor loose_route")
    nt = "\n".join(r["route[NB_TAKT]"])
    check('uac_reg_disable("l_uuid", "$var(lk)");' in nt and 'uac_reg_enable("l_uuid", "$var(lk)");' in nt
          and "uac.reg_unregister" in nt and "$sht(nb=>en)" in nt and "$sht(nb=>ea:$var(lid))" in nt
          and "$(sht(nb=>abruf){s.int}) > $sht(nbz=>zurueck)" in nt and "$sht(nbz=>zurueck)" in nt, "NB_TAKT: Ersatz-Leitung ab/an")
    check(not re.search(r'xlog\([^)]*\$var\(lk\)', nt), "NB_TAKT: Kürzel nie im Protokoll")
    # Folgeanfragen von draußen (Prüfbericht Task 3): nur bekannte Dialoge (art) und nur mit der eigenen Route, vor
    # loose_route(); sonst 404 und F2B, ACK still verworfen. Fremde Identität auch im Dialog weg.
    wd = r["route[WITHINDLG]"]
    i_lr = next(i for i, z in enumerate(wd) if "loose_route()" in z)
    vor = "\n".join(wd[:i_lr])
    check("$var(vonz) != 1" in vor and "$sht(art=>$var(k)) == $null" in vor, "WITHINDLG: von draußen art vor loose_route")
    check(vor.count("route(DIALOG_FREMD);") >= 6, "WITHINDLG: alle Ablehnungen über DIALOG_FREMD")
    for h in ("${OEFF}", "${LOKAL}", "${TLS_NAME}"):
        check(f'$var(rh) != "{h}"' in vor, f"WITHINDLG: erste Route = eigene Außenadresse {h}")
    check("$route_uri == $null" in vor, "WITHINDLG: ohne Route abgelehnt")
    check('$sht(artq=>$var(k)) != $si' in vor and "$sht(ln=>q:$si:$var(lid)) == $null" in vor,
          "WITHINDLG: Dialoge ohne Digest nur von ihrer Quelle (Adresse, Adressen des Anbieters)")
    check('$var(rh) != "${ZENTRALE}"' in vor and "$var(rn) - $var(eigen) > 2" in vor,
          "WITHINDLG: nach der eigenen Route höchstens zwei der Zentrale")
    check("t_check_trans" not in vor, "WITHINDLG: ACK zur Transaktion nur in DIALOG_FREMD (sonst 2xx-ACK am Tunnel vorbei)")
    df = r["route[DIALOG_FREMD]"]
    dft = "\n".join(df)
    i_ack = next(i for i, z in enumerate(df) if 'is_method("ACK")' in z)
    check("t_check_trans();" in df[i_ack + 1] and "exit;" in df[i_ack + 2] and "t_relay" not in dft,
          "DIALOG_FREMD: ACK nur aufnehmen (t_check_trans), nie weiterleiten")
    check('if (!is_method("BYE|CANCEL"))' in dft and "route(F2B);" in dft and 'sl_send_reply("404"' in dft,
          "DIALOG_FREMD: 404, F2B nicht für BYE/CANCEL")
    i_draussen = next(i for i, z in enumerate(wd) if z.startswith("} else {"))
    rest = "\n".join(wd[i_draussen:])
    for h in ("P-Asserted-Identity", "P-Preferred-Identity", "Remote-Party-ID", "Diversion"):
        check(f'remove_hf("{h}")' in rest, f"WITHINDLG: {h} von draußen weg")
    check('append_hf("X-Telrise-Rand: $sht(art=>$var(k))\\r\\n");' in rest, "WITHINDLG: X-Telrise-Rand immer")
    wdt = "\n".join(wd)
    check("$shtex(art=>$ci) = 32;" not in wdt, "WITHINDLG: BYE allein verkürzt art nicht")
    check("$sht(art=>$ci) = $sht(art=>$ci)" not in wdt, "WITHINDLG: Anfragen allein frischen art nicht auf")
    # Lebensdauer: ohne Digest kurz und an die Quelle gebunden, 2xx bestätigt, Ablehnung löscht
    for name, q in (("route[VON_ADRESSE]", "$sht(artq=>$ci) = $si;"), ("route[VON_LEITUNG]", '$sht(artq=>$ci) = "L" + $var(id);')):
        t = "\n".join(r[name])
        check("$shtex(art=>$ci) = 180;" in t and q in t, f"{name}: art kurz und an die Quelle gebunden")
        check('"400", "Call-ID belegt"' in t, f"{name}: fremde Call-ID nicht übernommen")
    an = "\n".join(r["onreply_route[ANTWORT]"])
    check('$rm =~ "^(INVITE|UPDATE|SUBSCRIBE|NOTIFY)$"' in an and "$sht(art=>$var(k)) = $sht(art=>$var(k))" in an,
          "ANTWORT: nur 2xx auf INVITE/UPDATE/SUBSCRIBE/NOTIFY bestätigt art")
    check('$rm == "BYE"' in an and "$shtex(art=>$var(k)) = 32;" in an, "ANTWORT: 2xx auf BYE verkürzt art")
    check('$sht(art=>$var(k)) == "ziel"' in an and "$sht(artq=>$var(k)) = $si;" in an, "ANTWORT: ziel an die annehmende Gegenstelle gebunden")
    za = "\n".join(r["route[ZU_ADRESSE]"])
    check("$shtex(art=>$var(k)) = 180;" in za, "ZU_ADRESSE: art kurz bis zur 2xx")
    ze = "\n".join(r["route[ZWEIG_ENDE]"])
    check("$sht(art=>$var(k)) = $null;" in ze and "$sht(artq=>$var(k)) = $null;" in ze, "ZWEIG_ENDE: abgelehnt → art weg")
    # art für alle Dialoge, die der Rand aufbaut (auch SUBSCRIBE/REFER), sonst scheitern deren Folgeanfragen
    for name in ("route[VON_APP]", "route[VON_LEITUNG]", "route[ZUR_APP]", "route[ZU_LEITUNG]"):
        z = r[name]
        i = next(i for i, x in enumerate(z) if 'is_method("INVITE|SUBSCRIBE|REFER")' in x)
        blk = "\n".join(z[i + 1:i + 12]); blk = blk[:blk.index("$sht(art=>$ci) = ") + 30]
        check("record_route();" in blk and "$sht(art=>$ci) = " in blk, f"{name}: art auch für SUBSCRIBE/REFER")
    check(any("$sht(art=>$ci) = " in x for x in r["route[VON_ADRESSE]"]), "route[VON_ADRESSE]: art gesetzt")
    check(any("$sht(art=>$var(k)) = " in x for x in r["route[ZU_ADRESSE]"]), "route[ZU_ADRESSE]: art gesetzt")
    # Haarnadel (App über den Rand an eine Adresse, gleiche Call-ID kommt von der Zentrale zurück): Teil nach draußen
    # mit eigenen Schlüsseln z:<ci> und eigener Call-ID bei rtpengine, erkannt an telrise-z=1 in der eigenen Record-Route
    be = "\n".join(r["route[BEIN]"])
    check('$var(k) = $ci;' in be and '$var(k) = "z:" + $ci;' in be and '" call-id=z-" + $ci' in be
          and "isflagset(4)" in be, "BEIN: Teil nach draußen mit z:<ci> und eigener Call-ID")
    check(not re.search(r"flag\(4\)", "\n".join(l for k, v in r.items() for l in v
                                                 if k not in ("route[BEIN]", "route[WITHINDLG]", "route[ZU_ADRESSE]"))),
          "Flag 4 nur in BEIN, WITHINDLG, ZU_ADRESSE")
    i_app = next(i for i, x in enumerate(r["route[ZU_ADRESSE]"]) if '$sht(art=>$ci) == "app"' in x)
    blk = "\n".join(r["route[ZU_ADRESSE]"][i_app:i_app + 6])
    check("setflag(4);" in blk and "artq=>a:" not in "\n".join(r["route[ZU_ADRESSE]"]),
          "ZU_ADRESSE: Haarnadel markiert, Teil der App nicht an eine Adresse gebunden")
    check('record_route(";telrise-z=1");' in za, "ZU_ADRESSE: Record-Route mit telrise-z=1")
    i_bein = za.index("route(BEIN);")
    check(i_bein < za.index('$sht(art=>$var(k)) = "ziel";') and za.index("setflag(4);") < i_bein,
          "ZU_ADRESSE: BEIN nach dem Flag, vor art")
    va = "\n".join(r["route[VON_APP]"])
    check("artq=>a:" not in VORLAGE, "Teil der App nie an ihre Adresse gebunden (Apps wechseln sie)")
    check(va.index("route(A_PRUEFWERT);") < va.index('add_rr_param(";telrise-a=$var(aw)");') < va.index("record_route();"),
          "VON_APP: Record-Route mit Prüfwert telrise-a")
    ap = "\n".join(r["route[A_PRUEFWERT]"])
    check('$var(ax) = "a|" + $sht(geheim=>ra) + "|" + $ci;' in ap and "{s.md5}" in ap, "A_PRUEFWERT: md5 aus Geheimnis und Call-ID")
    # fail-closed: ohne gültiges Geheimnis $var(aw) = "", kein leeres telrise-a, Teil der App abgelehnt
    check(ap.index('$var(aw) = "";') < ap.index('$sht(geheim=>ra) == $null') < ap.index('"^[0-9a-f]{32}$"') < ap.index("{s.md5}"),
          "A_PRUEFWERT: leer, wenn das Geheimnis fehlt oder kaputt ist")
    i_rr = va.index('add_rr_param(";telrise-a=$var(aw)");')
    check('if ($var(aw) != "") {' in va[i_rr - 40:i_rr], "VON_APP: nie ein leeres telrise-a in der Record-Route")
    i_l = vor.index('if ($var(aw) == "") {')
    i_a = vor.index("if (!isflagset(4) && $sht(art=>z:$ci) != $null) {")
    i_c = vor.index("if ($(route_uri{uri.param,telrise-a}) != $var(aw)) {")
    check(i_a < i_l < vor.index("route(DIALOG_FREMD);", i_l) < i_c and "xlog(" in vor[i_l:i_c],
          "WITHINDLG: leerer Prüfwert -> DIALOG_FREMD mit Protokoll")
    i_h = za.index('if ($sht(art=>$ci) == "app") {')
    i_rrh = za.index('if (is_present_hf("Record-Route")) {', i_h)
    check(i_rrh < za.index("route(BEIN);") and 'sl_send_reply("400", "Record-Route nicht erlaubt");' in za[i_rrh:za.index("route(BEIN);")],
          "ZU_ADRESSE: Haarnadel mit Record-Route -> 400 (telrise-a nie nach draußen)")
    check('"geheim=>size=1;dbtable=geheim_r;"' in VORLAGE and "ra_geheim" not in VORLAGE,
          "Geheimnis nur über die Tabelle geheim_r, nie in der Konfiguration")
    i_fr = vor.index("$sht(art=>$var(k)) == $null")
    i_a = vor.index("if (!isflagset(4) && $sht(art=>z:$ci) != $null) {")
    i_c = vor.index("if ($(route_uri{uri.param,telrise-a}) != $var(aw)) {")
    check(i_fr < i_a < vor.index("route(A_PRUEFWERT);", i_a) < i_c < vor.index("route(DIALOG_FREMD);", i_c),
          "WITHINDLG: Teil der App bei Haarnadel nur mit telrise-a")
    check(vor.index("setflag(4)") < vor.index("route(BEIN);") < vor.index("$sht(art=>$var(k)) == $null")
          and "$(route_uri{uri.param,telrise-z})" in vor, "WITHINDLG: Teil von draußen an telrise-z vor der Prüfung")
    nach = "\n".join(wd[i_lr:])
    check('check_route_param("telrise-z=1")' in nach and 'rtpengine_delete("$var(rz)")' in nach,
          "WITHINDLG: Teil aus dem Tunnel an telrise-z, BYE gibt die richtige Call-ID frei")
    for name in ("route[MEDIEN]", "onreply_route[ANTWORT]", "route[ZWEIG_ENDE]", "route[WITHINDLG]"):
        t = "\n".join(r[name])
        for m in re.finditer(r'rtpengine_(manage|answer|offer|delete)\(("[^"]*")?\)', t):
            check("$var(rz)" in (m.group(2) or ""), f"{name}: rtpengine mit $var(rz) ({m.group(0)[:60]})")
        check(not re.search(r"(art|artq|srtp|ruf)=>(o:|a:|m:)?\$ci\)", t), f"{name}: Schlüssel nur über $var(k)")
    for name in ("route[RUF_OFFEN]", "route[RUF_WEG]", "route[FEHLER_ENDE]"):
        t = "\n".join(r[name])
        check("route(BEIN);" in t and not re.search(r"(art|ruf)=>(o:|a:|m:)?\$ci\)", t), f"{name}: Schlüssel über BEIN")
    check([z for z in r["failure_route[FEHLER]"] if z != "}"] == ["route(FEHLER_ENDE);"], "failure_route[FEHLER] nur über FEHLER_ENDE")
    # Notruf einer App bei eben totem Tunnel (Gesamtprüfung, Important 1): erst die Zentrale mit 3 s, dann die
    # Notrufleitung am Rand; alles nur für die Zentrale im Zweig (sonst trüge es auch der Zweig zum Anbieter)
    va = "\n".join(r["route[VON_APP]"])
    check(va.index("route(NB_APP);") < va.index("route(NOTRUF_ZENTRALE);") < va.index('append_hf("X-Telrise-Rand: app'),
          "VON_APP: Notruf nach dem Notbetrieb, vor den Kopfzeilen für die Zentrale")
    nz = "\n".join(r["route[NOTRUF_ZENTRALE]"])
    check('t_on_branch("NOTRUF_ZENTRALE");' in nz and "t_set_fr(0, 3000);" in nz
          and nz.index("route(ZUR_ZENTRALE);") < nz.index("t_set_fr(0, 3000);")
          and "append_hf" not in nz and "record_route" not in nz and "rtpengine_offer" not in nz,
          "NOTRUF_ZENTRALE: 3 s, Kopfzeilen, Route und Medien nur im Zweig")
    bz = "\n".join(r["branch_route[NOTRUF_ZENTRALE]"])
    check('X-Telrise-Rand: app' in bz and "record_route();" in bz and "direction=ext direction=tunnel" in bz,
          "Zweig zur Zentrale: Kopfzeilen, Record-Route mit telrise-a, Medien zum Tunnel")
    fz = "\n".join(r["failure_route[NOTRUF_ZENTRALE]"])
    check('t_check_status("408|503")' in fz and "t_is_canceled()" in fz and 't_on_branch("NOTRUF_LEITUNG");' in fz
          and "route(NACH_DRAUSSEN);" in fz and "$sht(nbd=>n:$ci) = 1;" in fz and "rtpengine_delete();" in fz,
          "failure_route[NOTRUF_ZENTRALE]: nur ohne Antwort/408/503, nicht nach CANCEL, über die Notrufleitung")
    bl = "\n".join(r["branch_route[NOTRUF_LEITUNG]"])
    check(";telrise-nb=$avp(nbw)" in bl and "uac_replace_from" in bl and "direction=ext direction=ext" in bl
          and "X-Telrise" not in bl, "Zweig zur Notrufleitung wie NB_HINAUS, ohne Kopfzeilen der Zentrale")
    la = "\n".join(r["failure_route[LEITUNG_AUTH]"])
    check(la.index('$ru = $avp(nru);') < la.index('route(NACH_DRAUSSEN);') < la.index('uac_auth()') < la.index('t_on_branch("NOTRUF_LEITUNG");') < la.index('t_relay()'),
          "Digest der Notrufleitung: Ziel und Socket der Leitung, Zweig bleibt")
    # Notruf im Notbetrieb auch ohne Geheimnis
    nba = "\n".join(r["route[NB_APP]"])
    check(nba.index("$sht(nbd=>n:$ci) = 1;") < nba.index("route(NB_PRUEFWERT);"), "NB_APP: Notruf vor der Prüfung markiert")
    pw = "\n".join(r["route[NB_PRUEFWERT]"])
    check("$sht(nbd=>n:$ci) == $null" in pw and '"nb-notruf|"' in pw, "NB_PRUEFWERT: Notruf ohne Geheimnis")
    # gerufen=ruri (EXTEN): wie auf dem direkten Weg der Kontoname statt des Kürzels, eigener Benutzer des Anbieters bleibt
    vlt = "\n".join(vl)
    check('$(rU{s.tolower}) != $var(lk)' in vlt and '$ru = "sip:" + $rU + "@${ZENTRALE}";' in vlt
          and '$ru = "sip:" + $sht(lauth=>r:$var(id)) + "@${ZENTRALE}";' in vlt and "lauth=>u:" not in vlt,
          "VON_LEITUNG: Kürzel in der R-URI wird zum escapten Kontonamen (fehlt: Kürzel)")
    # Digest der Leitung: realm nur bei Treffer
    la = r["failure_route[LEITUNG_AUTH]"]
    i_re = next(i for i, x in enumerate(la) if "$avp(la_r) =" in x)
    check(any('realm=' in x and "=~" in x for x in la[:i_re]), "LEITUNG_AUTH: realm nur bei Treffer")
    if gesetzt:
        check(any("tls:" in z for z in auswerten(VORLAGE, gesetzt) if z.startswith("listen=")), "TLS-Socket mit Zertifikat")
    else:
        check(not any("tls:" in z for z in auswerten(VORLAGE, gesetzt) if z.startswith("listen=")), "ohne Zertifikat kein TLS")
check(not re.search(r"^listen=udp:.*:5061", VORLAGE, re.M), "kein UDP für Apps")
# Notbetrieb: dispatcher wie am Standort, Registrar höchstens 60 s, rtimer
for z in ('modparam("dispatcher", "ds_ping_interval", 5)', 'modparam("dispatcher", "ds_probing_threshold", 2)',
          'modparam("dispatcher", "ds_probing_mode", 1)', 'modparam("registrar", "max_expires", 60)',
          'modparam("rtimer", "exec", "timer=nb;route=NB_TAKT")', 'modparam("tm", "fr_timer", 3000)'):
    check(z in VORLAGE, f"Vorlage: {z}")
check("printf '1 sip:%s:5060;transport=tcp 0 0 socket=tcp:%s:5060\\n' \"$ZENTRALE\" \"$WG_IP\"" in ep,
      "entrypoint: dispatcher-Liste mit der Zentrale im Tunnel")
check("for t in ha1 num ln lauth dom nb;" in ep, "entrypoint: Tabelle nb verlinkt")

# Tabelle nb (rand_tabellen.notbetrieb)
nbd = tmp / "nb"
nbd.mkdir()
(nbd / "leitungen.json").write_text(json.dumps([
    {"id": 4, "kuerzel": K1, "server": "198.51.100.7", "port": 5060, "transport": "udp", "benutzer": "k4", "kennwort": PROVIDER_KW,
     "format": "national", "gerufen": "to", "mehrfach": 0, "ersatz": 1, "ersatz_aktiv": True, "nummern": ["+493027990", "+493027991"],
     "unbekannt": "egal"},
    {"id": 5, "kuerzel": K2, "server": "198.51.100.8", "port": 5060, "transport": "udp", "benutzer": "k5", "kennwort": "x",
     "format": "ohneplus", "gerufen": "fest", "mehrfach": 1, "ersatz": 1, "nummern": ["+4930555"]},
]))
(nbd / "anschluesse.json").write_text(json.dumps([
    {"nummer": "21", "abgehend": "+4930555", "ausland": 1, "vorwahl": "3027"},
    {"nummer": "22", "abgehend": "+4989111", "ausland": 0},
    {"nummer": "23", "abgehend": None},
    {"nummer": "x; drop", "abgehend": "+4930555"},
]))
(nbd / "rufnummern.json").write_text(json.dumps([
    {"nummer": "+493027990", "anschluss": "21"}, {"nummer": "+493027991", "anschluss": None, "notbetrieb_an": "22"},
    {"nummer": "+4930555", "anschluss": "23"}, {"nummer": "+4940999", "anschluss": "21"},
]))
(nbd / "notbetrieb.json").write_text(json.dumps({"notruf_leitung": 5, "ersatz_nach": 1, "notrufe": ["110", "112", "abc"],
                                                 "neu": 1}))
(tmp / "abruf.ok").write_text("")
nbt = dict(rt.notbetrieb(nbd))
check(nbt.get("a:21") == "1" and nbt.get("av:21") == "3027" and nbt.get("au:21") == "1" and "au:22" not in nbt,
      f"nb: Anschlüsse, Vorwahl, Ausland ({nbt})")
check(nbt.get("al:21") == "5" and nbt.get("as:21") == "4930555", "nb: abgehend über ihre Leitung im Format (ohneplus)")
check(nbt.get("al:22") == "4" and nbt.get("as:22") == "03027990", "nb: Nummer nicht am Rand -> erste Leitung, deren Nummer")
check("al:23" not in nbt and "a:23" in nbt, "nb: ohne abgehend nur Notruf")
check(not any("drop" in k for k in nbt), "nb: kaputte Anschlussnummer fällt heraus")
check(nbt.get("ers:4") == K1 and nbt.get("ea:4") == "1" and "ers:5" not in nbt, "nb: Ersatz nur ohne mehrfach")
check(nbt.get("nl") == "5" and nbt.get("ns") == "4930555", "nb: Notrufleitung und standard im Format")
check(nbt.get("nz:110") == "1" and nbt.get("nz:112") == "1" and "nz:abc" not in nbt, "nb: Notrufziele")
check(nbt.get("rz:+493027990") == "21" and nbt.get("rz:03027990") == "21" and nbt.get("rz:00493027990") == "21"
      and nbt.get("rz:493027990") == "21", "nb: gerufene Nummer in allen Schreibweisen")
check(nbt.get("rz:+493027991") == "22", "nb: „Im Notbetrieb an“")
check("rz:+4940999" not in nbt, "nb: nur Nummern der Leitungen am Rand")
check(nbt.get("rf:5") == "23", "nb: Nur der Kontoname -> einzige Nummer der Leitung")
check(nbt.get("en") == "5", "nb: Ersatz-Frist mindestens 5 s")
check(nbt.get("abruf", "").isdigit(), "nb: Zeit des letzten Abrufs")
check(PROVIDER_KW not in json.dumps(nbt), "nb: kein Kennwort")
(nbd / "leitungen.json").write_text("[]")
check(rt.notbetrieb(nbd) == [], "nb: ohne Leitung am Rand leer (alles 480/503)")
ep = (ROOT / "kamailio" / "entrypoint.sh").read_text()
check("ra_ok ||" in ep and "exit 1" in ep[ep.index("ra_ok ||"):ep.index("ra_ok ||") + 200]
      and "grep -c ''" in ep and "grep -qxE '[0-9a-f]{32}'" in ep, "entrypoint: ohne gültiges Geheimnis für telrise-a kein Start")
check("ra_geheim" in ep and "/run/kamailio/geheim_r" in ep and "umask 077" in ep[ep.index("ra_geheim") - 200:ep.index("geheim_r\"")],
      "entrypoint: Geheimnis für telrise-a einmal erzeugt, nur unter /run (0600)")
for v in ("OEFF", "LOKAL", "TLS_NAME"):
    check(f'{v}=$(printf %s "${v}" | tr A-Z a-z)' in ep, f"entrypoint: {v} klein (Vergleich der Route)")

# --- Zustand für den Abruf (rand_tabellen.py zustand): Anmeldungen beim Anbieter, Notbetrieb, nie Kennwörter
def rpc_attrappe(antworten):
    def rpc(methode, params):
        return antworten.get(methode)
    return rpc
dump = [{"l_uuid": K1, "l_username": "konto1", "auth_password": PROVIDER_KW, "flags": 4 | 16},
        {"l_uuid": K2, "flags": 4 | 1},           # online, aber abgeschaltet (Ersatz): nicht angemeldet
        {"l_uuid": "fremd", "flags": 4}]
zz = rt.zustand(rd, rpc_attrappe({"uac.reg_dump": dump, "htable.get": {"item": {"name": "tot", "value": 1800000000}}}))
check(zz["leitungen"] == {"1": 1, "2": 0} and zz["notbetrieb"] == 1, f"zustand: je Leitung, Notbetrieb {zz}")
check(PROVIDER_KW not in json.dumps(zz) and K1 not in json.dumps(zz), "zustand: kein Kennwort, kein Kürzel")
zz = rt.zustand(rd, rpc_attrappe({"uac.reg_dump": {"l_uuid": K1, "flags": 0}}))
check(zz["leitungen"] == {"1": 0} and zz["notbetrieb"] == 0, "zustand: ein Eintrag als Objekt, kein Notbetrieb (htable.get Fehler)")
check(rt.zustand(rd, rpc_attrappe({}))["leitungen"] is None, "zustand: Kamailio antwortet nicht -> None")

# echte FIFO wie jsonrpcs: Anfrage lesen, Antwort in reply_name im Antwortordner
import threading
fdir = Path(tempfile.mkdtemp())
fifo = str(fdir / "kamailio_rpc.fifo")
os.mkfifo(fifo, 0o600)
def kamailio_attrappe(n):
    with open(fifo, encoding="utf-8") as f:
        for _ in range(n):
            q = json.loads(f.readline())
            res = {"uac.reg_dump": [{"l_uuid": K1, "flags": 4, "auth_password": PROVIDER_KW}]}.get(q["method"])
            body = {"jsonrpc": "2.0", "id": q["id"], **({"result": res} if res is not None else {"error": {"code": 500}})}
            with open(fdir / q["reply_name"], "w", encoding="utf-8") as a:
                a.write(json.dumps(body))
t = threading.Thread(target=kamailio_attrappe, args=(1,), daemon=True)
t.start()
r = rt.rpc("uac.reg_dump", [], fifo=fifo, antwort_dir=str(fdir), warten=5)
check(r == [{"l_uuid": K1, "flags": 4, "auth_password": PROVIDER_KW}], "FIFO: Antwort gelesen")
check(sorted(x.name for x in fdir.iterdir()) == ["kamailio_rpc.fifo"], "FIFO: Antwort-FIFO wieder weg")
try:
    rt.rpc("core.uptime", [], fifo=str(fdir / "fehlt"), antwort_dir=str(fdir), warten=1)
    check(False, "FIFO fehlt: OSError")
except OSError:
    check(sorted(x.name for x in fdir.iterdir()) == ["kamailio_rpc.fifo"], "FIFO fehlt: Fehler, Antwort-FIFO weg")
zdatei = tmp / "zustand.json"
alt_rpc = rt.rpc
rt.rpc = rpc_attrappe({"uac.reg_dump": dump})
try:
    rc = rt.main(["x", "zustand", str(rd), str(zdatei)])
finally:
    rt.rpc = alt_rpc
check(rc == 0 and json.loads(zdatei.read_text())["leitungen"] == {"1": 1, "2": 0} and stat.S_IMODE(zdatei.stat().st_mode) == 0o600,
      "zustand: Datei 0600")
cfg_r = (ROOT / "kamailio" / "rand.cfg.template").read_text()
check('modparam("jsonrpcs", "fifo_reply_dir", "/run/kamailio/")' in cfg_r, "rand.cfg: Antworten nicht in /tmp")
check('zustand "$RD"' in ep, "entrypoint: Zustand alle 20 s")
# Testanlage: RAND_TEST_DRAUSSEN macht genau ein /24 „draußen“, nur geprüft und nur über das define
check("grep -Eq '^([0-9]{1,3}\\.){3}0/24$'" in ep and "#!define WITH_TEST_DRAUSSEN" in ep, "entrypoint: RAND_TEST_DRAUSSEN geprüft")
nd = cfg_r[cfg_r.index("route[NACH_DRAUSSEN]"):]
nd = nd[:nd.index("\n}\n")]
check(nd.index("#!ifdef WITH_TEST_DRAUSSEN") < nd.index('is_in_subnet("$nh(d)", TEST_DRAUSSEN)') < nd.index("#!endif"),
      "rand.cfg: Ausnahme für die Testanlage nur mit WITH_TEST_DRAUSSEN")
# Tunnel stirbt im Gespräch einer Leitung: Rand fragt die Seite der Zentrale im Dialog ab (dialog keepalive)
check('loadmodule "dialog.so"' in cfg_r and 'modparam("dialog", "ka_interval", 30)' in cfg_r
      and 'modparam("dialog", "ka_failed_limit", 2)' in cfg_r, "rand.cfg: dialog mit Keepalive")
# ohne send_bye läuft der Dialog nach den Fehlschlägen nur ab, der Anbieter bekommt kein BYE
check('modparam("dialog", "send_bye", 1)' in cfg_r, "rand.cfg: BYE nach Ablauf des Dialogs")
for teil, art in (("($si) an die Zentrale", "ka-dst"), ("der Zentrale über Leitung", "ka-src")):
    route = cfg_r[:cfg_r.index(teil)]
    route = route[route.rindex("\nroute["):]
    check(route.index("dlg_manage();") < route.index(f'dlg_set_property("{art}");') < route.index("record_route();"),
          f"rand.cfg: {art} vor record_route ({teil.strip()})")
check(cfg_r.count("dlg_manage();") == 2, "rand.cfg: Dialoge nur für Leitungen über die Zentrale")

# Ersatz Zentrale: abgemeldete Leitung nicht in jedem Takt erneut abmelden (uac_reg_status -3 = ausgeschaltet)
i = cfg_r.index('uac_reg_status("$var(lk)");')
check('if ($rc != -3 && $rc != -1) {' in cfg_r[i:i + 120] and "$rc != -2" not in cfg_r,
      "rand.cfg: Abmelden nur, wenn die Anmeldung wieder eingeschaltet ist")

if fehler:
    sys.exit(f"{fehler} Prüfung(en) gescheitert")
print("alle Prüfungen ok")
