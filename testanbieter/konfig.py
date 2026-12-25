#!/usr/bin/env python3
"""Testanbieter: Konfiguration für Kamailio, rtpengine und Asterisk aus der Umgebung (.env) und daten/konten.json.

  konfig.py            schreibt alles nach /daten (Dienst konfig, vor jedem Start)
  konfig.py --zeigen   Zugangsdaten und Nummern"""
import json
import os
import re
import secrets
import socket
import subprocess
import sys
from pathlib import Path

D = Path(os.environ.get("DATEN", "/daten"))
E = lambda name, sonst="": os.environ.get(name, "").strip() or sonst
DIENSTE = {"echo": "000", "nummer": "001", "rueckruf": "002", "besetzt": "003", "klingelt": "004"}
WAS = {"echo": ("Echo mit Ton und Bild", "echo with audio and video"),
       "nummer": ("sagt die Nummer des Anrufers an", "reads out the caller's number"),
       "rueckruf": ("ruft nach 5 s zurück, dann Echo", "calls back after 5 s, then echo"),
       "besetzt": ("besetzt", "busy"), "klingelt": ("klingelt nur, niemand geht dran", "only rings, nobody answers")}


def fehler(text: str):
    sys.exit(f"konfig: {text}")


def zahl(name: str, sonst: int, von: int, bis: int) -> int:
    w = E(name, str(sonst))
    if not w.isdigit() or not von <= int(w) <= bis:
        fehler(f"{name}: {von} bis {bis}")
    return int(w)


def eigene_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        fehler("HOST_IP fehlt und es gibt keine Standardroute")
    finally:
        s.close()


KREIS = E("KREIS", "+496990009").removeprefix("+")
if not re.fullmatch(r"49[1-9][0-9]{4,9}", KREIS):
    fehler("KREIS: +49…, die letzten drei Ziffern vergibt der Testanbieter")
VORWAHL = E("VORWAHL", "69")                # Ortsnetz ohne 0, für Ortsnummern ohne Vorwahl
KONTEN = zahl("KONTEN", 4, 1, 9)
EINFACH = {int(x) for x in re.findall(r"[1-9]", E("EINFACH", "4"))}
SIP, TLS, INTERN = zahl("SIP_PORT", 5060, 1, 65535), zahl("TLS_PORT", 5061, 1, 65535), zahl("INTERN_PORT", 5070, 1, 65535)
RTP = E("RTP_PORTS", "30000-30199")
if not re.fullmatch(r"[0-9]{4,5}-[0-9]{4,5}", RTP):
    fehler("RTP_PORTS: von-bis")
AST = E("INTERN_RTP", "30200-30399").split("-")        # nur zwischen rtpengine und Asterisk auf diesem Server


def konten() -> dict:
    f = D / "konten.json"
    da = json.loads(f.read_text()) if f.exists() else {}
    for i in range(1, KONTEN + 1):
        da.setdefault(f"konto{i}", secrets.token_urlsafe(18).replace("-", "x").replace("_", "y"))
    neu = {f"konto{i}": da[f"konto{i}"] for i in range(1, KONTEN + 1)}
    f.touch(0o600)
    f.chmod(0o600)
    f.write_text(json.dumps(neu, indent=1))
    return neu


def nummern(i: int) -> list[str]:
    return [f"{KREIS}{i}{n:02d}" for n in range(10)]


def zeigen() -> None:
    ip, name = E("HOST_IP") or eigene_ip(), E("DOMAIN")
    k = json.loads((D / "konten.json").read_text())
    print(f"\nTestanbieter / test provider: {name or ip}, UDP/TCP {SIP}, TLS {TLS}\n")
    print(f"{'Benutzer/user':<15}{'Kennwort/password':<28}Rufnummern/numbers")
    for i, (n, pw) in enumerate(k.items(), 1):
        z = nummern(i)
        print(f"{n:<15}{pw:<28}+{z[0]} – +{z[-1]}" + ("   (nur eine Anmeldung / single registration)" if i in EINFACH else ""))
    print()
    for d, nr in DIENSTE.items():
        print(f"+{KREIS}{nr}  sip:{d + '@' + (name or ip):<34}{WAS[d][0]} / {WAS[d][1]}")
    print("110, 112       " + ("wie 115 / like 115" if E("NOTRUF") == "1" else "abgelehnt, Telrise nimmt die nächste Leitung / rejected, Telrise tries the next line"))
    print("115            nur mit Konto: sagt die Nummer des Anrufers an, dann Echo / account only: reads out the number, then echo\n")


def zertifikat(ip: str, name: str) -> tuple[Path, Path]:
    """zert/ (eigenes Zertifikat, vom Betreiber hineingelegt), sonst ein selbst ausgestelltes"""
    eigen = D / "zert"
    if (eigen / "fullchain.pem").exists() and (eigen / "privkey.pem").exists():
        return eigen / "fullchain.pem", eigen / "privkey.pem"
    c, k, w = D / "selbst.pem", D / "selbst.key", D / "selbst.name"
    if not c.exists() or not w.exists() or w.read_text() != f"{ip} {name}":
        san = f"subjectAltName=IP:{ip}" + (f",DNS:{name}" if name else "")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650", "-subj", f"/CN={name or ip}",
                        "-addext", san, "-keyout", str(k), "-out", str(c)], check=True, stderr=subprocess.DEVNULL)
        k.chmod(0o600)
        w.write_text(f"{ip} {name}")
    return c, k


KAMAILIO = r'''#!KAMAILIO
# erzeugt von konfig.py, Änderungen hier gehen verloren
debug=2
log_stderror=yes
log_prefix="{$ci} "
children=4
tcp_children=4
enable_tls=yes
auto_aliases=no
@ALIAS@
listen=udp:@IP@:@SIP@@NACHAUSSEN@
listen=tcp:@IP@:@SIP@@NACHAUSSEN@
listen=tls:@IP@:@TLS@@NACHAUSSENTLS@
server_header="Server: Telrise-Testanbieter"
user_agent_header="User-Agent: Telrise-Testanbieter"

loadmodule "tm.so"
loadmodule "sl.so"
loadmodule "rr.so"
loadmodule "pv.so"
loadmodule "maxfwd.so"
loadmodule "usrloc.so"
loadmodule "registrar.so"
loadmodule "textops.so"
loadmodule "textopsx.so"
loadmodule "siputils.so"
loadmodule "xlog.so"
loadmodule "sanity.so"
loadmodule "ctl.so"
loadmodule "auth.so"
loadmodule "htable.so"
loadmodule "nathelper.so"
loadmodule "rtpengine.so"
loadmodule "uac.so"
loadmodule "cfgutils.so"
loadmodule "tls.so"

modparam("ctl", "binrpc", "unix:/run/kamailio_ctl")
modparam("usrloc", "db_mode", 0)
modparam("registrar", "received_avp", "$avp(rcv)")
modparam("nathelper", "received_avp", "$avp(rcv)")
modparam("registrar", "max_contacts", 5)
modparam("registrar", "min_expires", 60)
modparam("registrar", "max_expires", 120)       # kurz wie bei echten Anbietern: hält auch den Weg durch NAT offen
modparam("registrar", "default_expires", 120)
modparam("tm", "fr_timer", 5000)
modparam("tm", "fr_inv_timer", 120000)
modparam("rr", "append_fromtag", 1)
modparam("rtpengine", "rtpengine_sock", "udp:127.0.0.1:@NG@")
modparam("rtpengine", "rtpengine_disable_tout", 3)       # startet rtpengine später, sonst 60 s ohne Ton
modparam("tls", "tls_method", "TLSv1.2+")
modparam("tls", "certificate", "@ZERT@")
modparam("tls", "private_key", "@KEY@")
modparam("tls", "verify_certificate", 0)
modparam("tls", "require_certificate", 0)
modparam("htable", "htable", "pw=>size=6;")             # Konto -> Kennwort
modparam("htable", "htable", "haupt=>size=6;")          # Konto -> Hauptnummer
modparam("htable", "htable", "einfach=>size=4;")        # Konten ohne Mehrfachanmeldung
modparam("htable", "htable", "nr=>size=8;")             # 49… -> Konto oder @Dienst
modparam("htable", "htable", "dienst=>size=4;")         # echo … -> 1
modparam("htable", "htable", "fertig=>size=8;autoexpire=60;")
modparam("htable", "htable", "weg=>size=10;autoexpire=43200;")      # Call-ID/Tag -> Adresse, von der die Pakete kommen
modparam("htable", "htable", "srtp=>size=10;autoexpire=43200;")     # Call-ID/Tag -> 1: diese Seite spricht SRTP

event_route[htable:mod-init] {
@TABELLEN@
}

request_route {
	if (!mf_process_maxfwd_header("10")) {
		sl_send_reply("483", "Too Many Hops");
		exit;
	}
	if ($ua =~ "friendly-scanner|sipvicious|sipcli|VaxSIP") exit;
	if (!sanity_check("1511", "7")) exit;
	force_rport();
	$var(ast) = 0;
	if ($si == "@IP@" && $sp == @INTERN@) $var(ast) = 1;

	if (is_method("CANCEL")) {
		if (t_check_trans()) t_relay();
		exit;
	}
	if (has_totag()) route(DIALOG);
	if (is_method("ACK")) {
		if (t_check_trans()) t_relay();
		exit;
	}
	t_check_trans();
	if (is_method("REGISTER")) route(ANMELDEN);
	if (is_method("OPTIONS")) {
		sl_send_reply("200", "OK");
		exit;
	}
	if (is_method("INVITE")) route(ANRUF);
	sl_send_reply("405", "Method Not Allowed");
	exit;
}

route[PRUEFEN] {
	if ($au == $null || $sht(pw=>$au) == $null || !pv_auth_check("@REALM@", "$sht(pw=>$au)", "0", "0")) {
		if ($au != $null && $rm == "REGISTER") xlog("L_NOTICE", "Anmeldung $au von $si:$sp ohne gueltiges Kennwort (beim ersten Mal ueblich)\n");
		auth_challenge("@REALM@", "0");
		exit;
	}
	$var(konto) = $au;
	consume_credentials();
}

route[ANMELDEN] {
	route(PRUEFEN);
	if ($tU != $var(konto)) {
		xlog("L_NOTICE", "Anmeldung $var(konto) fuer $tU: 403\n");
		sl_send_reply("403", "Forbidden");
		exit;
	}
	fix_nated_register();
	if ($sht(einfach=>$tU) != $null) unregister("location", "$tu");
	if (!save("location")) {
		sl_reply_error();
		exit;
	}
	xlog("L_NOTICE", "Anmeldung $tU von $si:$sp ($proto), Expires $hdr(Expires), Contact $ct\n");
	exit;
}

# $var(n) -> $var(z): 49… ohne +
route[NORMAL] {
	$var(z) = $(var(n){s.tolower});
	if ($var(z) =~ "^\+") $var(z) = $(var(z){s.substr,1,0});
	else if ($var(z) =~ "^00") $var(z) = $(var(z){s.substr,2,0});
	else if ($var(z) =~ "^0") $var(z) = "49" + $(var(z){s.substr,1,0});
	else if ($var(z) =~ "^[1-9][0-9]+$" && $sht(nr=>$var(z)) == $null) $var(z) = "49@VORWAHL@" + $var(z);
}

# Gehoert die Nummer $var(n) zum Konto? Dann ist sie der Absender
route[ABSENDER] {
	if ($var(abs) != "" || $var(n) == "") return;
	route(NORMAL);
	if ($sht(nr=>$var(z)) == $var(konto)) $var(abs) = $var(z);
}

route[ANRUF] {
	$var(d) = $(rU{s.tolower});
	$var(n) = $rU;
	route(NORMAL);
	$var(ziel) = $var(z);
	$var(wohin) = "";
	if ($sht(nr=>$var(ziel)) != $null) $var(wohin) = $sht(nr=>$var(ziel));
	if ($sht(dienst=>$var(d)) != $null) $var(wohin) = "@" + $var(d);
	else if ($sht(haupt=>$var(d)) != $null) {           # konto1@… = Hauptnummer des Kontos
		$var(ziel) = $sht(haupt=>$var(d));
		$var(wohin) = $var(d);
	}

	if ($var(ast) == 0) {
		# Gast (ohne Konto, Anruf ueber eine Adresse): Dienste immer, Rufnummern der Konten nur ueber TLS wie aus einer Telrise
		$var(gast) = 0;
		$var(n) = $fU;
		route(NORMAL);
		if ($sht(pw=>$fU) == $null && $sht(nr=>$var(z)) == $null && !($fU =~ "^[aA]nonymous$") && $var(wohin) != "") {
			if ($var(wohin) =~ "^@" && !($rU =~ "^[+0-9]")) $var(gast) = 1;
			if ($proto == "tls") $var(gast) = 1;
		}
		if ($var(gast) == 0) {
			route(PRUEFEN);
			$var(abs) = "";
			$var(n) = "";
			if (is_present_hf("P-Asserted-Identity")) $var(n) = $(ai{uri.user});
			route(ABSENDER);
			$var(n) = "";
			if (is_present_hf("P-Preferred-Identity")) $var(n) = $(pu{uri.user});
			route(ABSENDER);
			$var(n) = $fU;
			route(ABSENDER);
			$var(wie) = "Absender +" + $var(abs);
			if ($var(abs) == "") {
				$var(abs) = $sht(haupt=>$var(konto));
				$var(wie) = "Absender +" + $var(abs) + " (Hauptnummer, From war " + $fU + ")";
			}
			if ($hdr(Privacy) =~ "id|user" || $fU =~ "^[aA]nonymous$") {
				$var(wie) = $var(wie) + ", unterdrueckt";
				uac_replace_from("Anonymous", "sip:anonymous@anonymous.invalid");
			} else {
				uac_replace_from("", "sip:@PLUS@" + $var(abs) + "@@NAME@");
			}
			# 110/112 ablehnen: Telrise nimmt dann die naechste Leitung, ein echter Notruf landet nie beim Echo
			if ($rU =~ "^11[02]$" && "@NOTRUF@" != "1") {
				xlog("L_NOTICE", "Notruf $rU von $var(konto) abgelehnt (NOTRUF=1 nimmt ihn an)\n");
				sl_send_reply("503", "Kein Notruf am Testanbieter");
				exit;
			}
			if ($rU =~ "^11[025]$") $var(wohin) = "@notruf";
			remove_hf("P-Asserted-Identity");
			remove_hf("P-Preferred-Identity");
			remove_hf("Remote-Party-ID");
			append_hf("P-Asserted-Identity: <sip:@PLUS@$var(abs)@@NAME@>\r\n");
			xlog("L_NOTICE", "Anruf $var(konto) ($si:$sp $proto) an $rU: $var(wie)\n");
		} else {
			xlog("L_NOTICE", "Anruf $fu ($si:$sp $proto) ohne Konto an $ru\n");
		}
	}

	if ($var(wohin) == "") {
		xlog("L_NOTICE", "$rU ist keine Testnummer: 404, nichts geht nach draussen\n");
		sl_send_reply("404", "Nur Testnummern");
		exit;
	}
	$sht(weg=>$ci/$ft) = "sip:" + $si + ":" + $sp + ";transport=" + $proto;
	$sht(srtp=>$ci/$ft) = 0;
	if (has_body("application/sdp") && $rb =~ "RTP/SAVP") $sht(srtp=>$ci/$ft) = 1;
	record_route();
	if ($var(wohin) =~ "^@") {
		$ru = "sip:" + $(var(wohin){s.substr,1,0}) + "@@IP@:@INTERN@";
		$var(p) = "RTP/AVP";
	} else {
		remove_hf("Route");
		$ru = "sip:" + $var(wohin) + "@@NAME@";
		if (!lookup("location")) {
			xlog("L_NOTICE", "+$var(ziel): $var(wohin) ist nicht angemeldet\n");
			sl_send_reply("480", "Konto nicht angemeldet");
			exit;
		}
		uac_replace_to("", "sip:@PLUS@" + $var(ziel) + "@@NAME@");
		append_hf("P-Called-Party-ID: <sip:@PLUS@$var(ziel)@@NAME@>\r\n");
		$var(p) = "RTP/AVP";
		if ($du =~ "transport=tls" || $ru =~ "transport=tls") $var(p) = "RTP/SAVP";
	}
	if (has_body("application/sdp")) rtpengine_manage("replace-origin replace-session-connection ICE=remove $var(p)");
	t_on_reply("ANTWORT");
	t_on_failure("AUS");
	if (!t_relay()) sl_reply_error();
	exit;
}

# Folgeanfragen gehen immer an die Adresse, von der die Pakete der anderen Seite kommen, auch hinter NAT
route[DIALOG] {
	loose_route();
	if ($sht(weg=>$ci/$tt) == $null) {
		if (is_method("ACK")) {
			if (t_check_trans()) t_relay();
			exit;
		}
		sl_send_reply("481", "Call Does Not Exist");
		exit;
	}
	$du = $sht(weg=>$ci/$tt);
	$sht(weg=>$ci/$ft) = "sip:" + $si + ":" + $sp + ";transport=" + $proto;
	if (is_method("BYE")) rtpengine_delete();
	if (has_body("application/sdp")) {
		if (is_method("ACK")) rtpengine_manage("replace-origin replace-session-connection ICE=remove");
		else if ($sht(srtp=>$ci/$tt) == 1) rtpengine_manage("replace-origin replace-session-connection ICE=remove RTP/SAVP");
		else rtpengine_manage("replace-origin replace-session-connection ICE=remove RTP/AVP");
	}
	t_on_reply("ANTWORT");
	if (!t_relay()) sl_reply_error();
	exit;
}

onreply_route[ANTWORT] {
	# tm schickt einem Geraet kein CANCEL, wenn dessen 180 im selben Augenblick wie das 200 eines anderen eintrifft
	if (is_method("INVITE")) {
		if ($rs =~ "^2") $sht(fertig=>$ci) = 1;
		else if ($rs =~ "^1" && $sht(fertig=>$ci) != $null) usleep("20000");
	}
	if (is_method("INVITE") && $tt != $null && !($rs =~ "^[3-6]")) {
		$sht(weg=>$ci/$tt) = "sip:" + $si + ":" + $sp + ";transport=" + $proto;
		if (has_body("application/sdp")) {
			$sht(srtp=>$ci/$tt) = 0;
			if ($rb =~ "RTP/SAVP") $sht(srtp=>$ci/$tt) = 1;
		}
	}
	if (has_body("application/sdp")) rtpengine_manage("replace-origin replace-session-connection ICE=remove");
}

failure_route[AUS] {
	if (t_is_canceled()) {
		rtpengine_delete();
		exit;
	}
	rtpengine_delete();
}
'''

PJSIP = '''; erzeugt von konfig.py
[global]
type=global
endpoint_identifier_order=ip
user_agent=Telrise-Testanbieter
[transport-udp]
type=transport
protocol=udp
bind=@IP@:@INTERN@
[kamailio]
type=endpoint
transport=transport-udp
context=dienste
disallow=all
allow=g722,alaw,ulaw,opus,h264,h265,vp8
direct_media=no
rtp_symmetric=yes
trust_id_inbound=yes
send_pai=yes
allow_overlap=no
[kamailio]
type=identify
endpoint=kamailio
match=@IP@
[kamailio]
type=acl
deny=0.0.0.0/0.0.0.0
permit=@IP@/255.255.255.255
'''

EXTEN = '''; erzeugt von konfig.py. Kamailio lässt nur die Dienste durch, Leitungen nach draußen gibt es nicht
[dienste]
exten => echo,1,Goto(echo,s,1)
exten => nummer,1,Answer()
 same => n,Set(CHANNEL(language)=de)
 same => n,Wait(1)
 same => n,Gosub(ansagen,s,1)
 same => n,Hangup()
exten => rueckruf,1,Set(NR=${FILTER(0-9,${CALLERID(num)})})
 same => n,Answer()
 same => n,Playback(beep)
 same => n,ExecIf($["${NR}" != ""]?Originate(Local/${NR}@rueckruf/n,exten,echo,s,1,60,a))
 same => n,Hangup()
exten => besetzt,1,Hangup(17)
exten => klingelt,1,Ringing()
 same => n,Wait(90)
 same => n,Hangup(19)
exten => notruf,1,Answer()
 same => n,Set(CHANNEL(language)=de)
 same => n,Wait(1)
 same => n,Gosub(ansagen,s,1)
 same => n,Goto(echo,s,1)
[echo]
exten => s,1,Answer()
 same => n,Set(TIMEOUT(absolute)=600)
 same => n,Echo()
 same => n,Hangup()
[ansagen]
exten => s,1,Set(I=0)
 same => n(noch),SayDigits(${FILTER(0-9,${CALLERID(num)})})
 same => n,Wait(1)
 same => n,Set(I=$[${I} + 1])
 same => n,GotoIf($[${I} < 2]?noch)
 same => n,Return()
[rueckruf]
exten => _X.,1,Wait(5)
 same => n,Set(CALLERID(all)=Testanbieter <+@KREIS@000>)
 same => n,Dial(PJSIP/kamailio/sip:+${EXTEN}@@IP@:@SIP@,45)
 same => n,Hangup()
'''


def main() -> None:
    ip = E("HOST_IP") or eigene_ip()
    aussen, name = E("OEFFENTLICHE_IP"), E("DOMAIN").lower()
    if not re.fullmatch(r"[0-9.]{7,15}", ip) or aussen and not re.fullmatch(r"[0-9.]{7,15}", aussen):
        fehler("HOST_IP und OEFFENTLICHE_IP: IPv4-Adresse")
    if name and not re.fullmatch(r"[a-z0-9.-]{3,253}", name):
        fehler("DOMAIN: Name ohne Port")
    plus = {"plus": "+", "00": "00", "ohneplus": ""}.get(E("FORMAT", "plus"))
    if plus is None:
        fehler("FORMAT: plus, 00 oder ohneplus")
    D.mkdir(exist_ok=True)
    k = konten()
    tab = []
    for i, (n, pw) in enumerate(k.items(), 1):
        tab += [f'\t$sht(pw=>{n}) = "{pw}";', f'\t$sht(haupt=>{n}) = "{nummern(i)[0]}";', *[f'\t$sht(nr=>{z}) = "{n}";' for z in nummern(i)]]
        if i in EINFACH:
            tab.append(f"\t$sht(einfach=>{n}) = 1;")
    for d, nr in DIENSTE.items():
        tab += [f"\t$sht(dienst=>{d}) = 1;", f'\t$sht(nr=>{KREIS}{nr}) = "@{d}";']
    zert, key = zertifikat(ip, name)
    werte = {"IP": ip, "SIP": SIP, "TLS": TLS, "INTERN": INTERN, "NAME": name or aussen or ip, "REALM": name or "testanbieter", "PLUS": plus,
             "NOTRUF": E("NOTRUF", "0"), "VORWAHL": VORWAHL, "KREIS": KREIS, "ZERT": zert, "KEY": key, "NG": zahl("NG_PORT", 2233, 1, 65535), "TABELLEN": "\n".join(tab),
             "NACHAUSSEN": f" advertise {aussen}:{SIP}" if aussen else "", "NACHAUSSENTLS": f" advertise {aussen}:{TLS}" if aussen else "",
             "ALIAS": "\n".join(f"alias={x}" for x in dict.fromkeys(filter(None, (ip, aussen, name))))}

    def fuellen(t: str) -> str:
        return re.sub(r"@([A-Z]+)@", lambda m: str(werte[m[1]]), t)
    (D / "asterisk").mkdir(exist_ok=True)
    for ziel, text in (("kamailio.cfg", KAMAILIO), ("asterisk/pjsip.conf", PJSIP), ("asterisk/extensions.conf", EXTEN),
                       ("asterisk/rtp.conf", f"[general]\nrtpstart={AST[0]}\nrtpend={AST[1]}\nstrictrtp=no\n"),
                       ("asterisk/asterisk.conf", "[options]\nmaxcalls=20\ndefaultlanguage=de\n"),
                       ("asterisk/modules.conf", MODULE)):
        f = D / ziel
        f.touch(0o600)
        f.write_text(fuellen(text))
    adresse = f"{ip}!{aussen}" if aussen else ip
    (D / "rtpengine.sh").write_text(f"exec rtpengine --interface={adresse} --listen-ng=127.0.0.1:{werte['NG']} --port-min={RTP.split('-')[0]} "
                                    f"--port-max={RTP.split('-')[1]} --foreground --log-stderr --log-level=4 --table=-1 --timeout=60 --silent-timeout=3600 "
                                    "--delete-delay=0\n")
    print(f"Testanbieter: {werte['NAME']} UDP/TCP {SIP}, TLS {TLS}, {len(k)} Konten, Nummern +{KREIS}xxx", flush=True)


MODULE = "[modules]\nautoload=no\n" + "".join(f"load => {m}.so\n" for m in (
    "res_sorcery_config res_sorcery_memory res_sorcery_astdb res_timing_timerfd res_rtp_asterisk res_pjproject res_pjsip res_pjsip_session res_pjsip_pubsub "
    "res_pjsip_sdp_rtp res_pjsip_caller_id res_pjsip_endpoint_identifier_ip res_pjsip_acl res_pjsip_rfc3326 res_pjsip_dtmf_info res_pjsip_nat "
    "chan_pjsip pbx_config bridge_simple bridge_native_rtp bridge_softmix codec_alaw codec_ulaw codec_g722 codec_resample codec_gsm "
    "format_pcm format_gsm format_wav format_sln app_dial app_echo app_playback app_originate app_exec app_stack "
    "func_callerid func_channel func_logic func_strings func_timeout res_format_attr_h264 res_format_attr_opus "
    "res_format_attr_vp8 res_musiconhold").split())

if __name__ == "__main__":
    zeigen() if "--zeigen" in sys.argv else main()
