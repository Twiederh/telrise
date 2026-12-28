"""
waehlplan.py - Wählplan für Asterisk als eigene Anlage (ANLAGE=asterisk)

Reine Funktionen: Daten aus der Datenbank -> Text der Dateien telrise/extensions_anlage.conf, telrise/pjsip_anlage.conf und telrise/mailboxes.conf.
Die festen Kontexte (anrufer, zum-geraet, holen, raus, notruf, herein, aufsprechen, abfragen) stehen in asterisk/etc-anlage/extensions.conf.
"""

from __future__ import annotations

import ipaddress
import hashlib
import re
from dataclasses import dataclass, field
from urllib.parse import quote

import konferenz
import menue

WIEDERHOLEN = 30    # Sekunden bis zum nächsten Anmeldeversuch, wenn die Gegenstelle nicht antwortet


def pausen(l: dict) -> tuple[int, int]:
    """(Sekunden ohne Antwort, Sekunden nach Ablehnung) bis zum nächsten Anmeldeversuch. Fritz!Box und TK-Anlage stehen im
    eigenen Netz und sperren nicht wegen vieler Versuche: Dort heilt eine Ablehnung nach 30 s, bei Providern erst nach 300 s."""
    return (10, 30) if l.get("art") in ("fritzbox", "trunk") else (WIEDERHOLEN, 300)
KLINGELN = 60       # Sekunden, einzelner Anschluss ohne Postfach
UM_CODES = (("21", "immer"), ("61", "keine"), ("67", "besetzt"))     # wie im Festnetz
CFWD = "service-uri-cfwdall"             # callForwardURI in cisco/vorlagen/*.xml
KOPF = "; von telrise erzeugt, Änderungen gehen verloren\n"


@dataclass(frozen=True)
class Daten:
    """Zeilen der Tabellen als dicts; mitglieder einer Gruppe ist schon eine Liste"""
    standorte: list
    anschluesse: list
    gruppen: list
    rufnummern: list
    leitungen: list
    postfaecher: list | tuple = ()
    menues: list | tuple = ()       # Ansagemenüs wie mit CME (menue.py), dazu "ansage": WAV vorhanden,
                                    # "satz_dateien": vorhandene Sätze der Spracherkennung (Dateinamen ohne Endung)
    konferenzen: list | tuple = ()  # Konferenzräume im Format der CME (konferenz.py): id, name, number, pin, mpin, max, music, announce,
                                    # dazu ohne CME aufzeichnen (bool)
    aufnahme: dict = field(default_factory=dict)    # Aufzeichnung: enabled, mode, notice, leitungen (IDs), ansage (WAV vorhanden)
    voicemail: bool = True          # Modul Voicemail (modul.py); aus: keine Abfrage *98
    ersatz: frozenset = frozenset() # Leitungen am Rand, die die Zentrale gerade selbst anmeldet (Ersatz Zentrale,
                                    # anlage_asterisk.ErsatzZentrale): Weg wie ueber_kamailio, mit Anmeldung
    faxe: list | tuple = ()         # Faxnummern (Tabelle fax): nummer, name, mail, abgehend
    jitsi: list | tuple = ()        # Jitsi-Räume (Dokument telrise-jitsi): number, jid (Raum@MUC), name, room
    video_ziel: str = ""            # Adresse der Brücke (KONFERENZ_SIP, ip:port), leer = nur Ton geht nicht
    video: list | tuple = ()        # Videokonferenz-Räume (Dokument videokonferenz, Dienst konferenz): number, name
    ki: bool = False                # KI-Empfang an (Dokument ki-empfang „an“ und Modul ki); aus: Ziel ki → Rückfall
    warteschlangen: list | tuple = ()   # warteschlange.py (Dokument warteschlangen)
    musik: list | tuple = ()        # Wartemusik: id, name, shuffle, files
    musik_halten: str = ""          # Wartemusik beim Halten (id), leer = mitgelieferte
    umleitungen: dict = field(default_factory=dict)     # Rufumleitung je Anschluss (umleitung.py)
    wahlrechte: dict = field(default_factory=dict)      # Wahlberechtigung je Anschluss, fehlt = unbeschränkt
    telefonbuch: list | tuple = ()  # (Rufnummer, Name) aus dem Telefonbuch für „Namen beim Klingeln“
    bekannte: list | tuple = ()     # (Rufnummer, Name): zentrales Telefonbuch ohne nachgeschlagene Namen, für assistenz.durch „buch“
    buecher: dict = field(default_factory=dict)         # persönliche Telefonbücher (eigenbuch.py): Anschluss -> [(Rufnummer, Name)]
    assistenz: dict = field(default_factory=dict)       # Assistenz je Anschluss (assistenz.py): personen, aus, ki, sekunden, durch, darf
    ki_nummer: str = ""             # interne Nummer des KI-Empfangs (z. B. für eine Türklingel), leer = keine
    ki_rueckfall: str = ""          # Anschluss der Rückfall-Person (Postfach, auch wenn telrise nicht antwortet)
    fuer_nummer: str = "durchwahl"  # Anruf auf fremde Rufnummer: durchwahl (700) | ganz (+496109508700) | aus
    amt: bool = False               # Amtsholung: 0 vor Nummern nach draußen (Einstellung in telrise-anlage)
    adhoc: bool = True              # Modul Konferenzräume: *3 (Konferenz aus gehaltenen Gesprächen)
    sperre: dict = field(default_factory=dict)          # Anrufsperre (anrufsperre.py): liste, frei, zeit {wert: bis}; leer = nichts gesperrt
    ki_vorher: dict = field(default_factory=dict)       # anrufsperre.py: anonym, fern, nah (Muster, die direkt klingeln); leer = aus
    tueren: list = field(default_factory=list)          # Anschlüsse der Türklingeln, bei denen *5 die Tür freigibt (plugins/tuer)
    vm_stimme: str = ""             # Sprache des Kanals für die Stimme der Voicemail (vm_ansagen.py, z. B. de_sulafat), leer = Ansagen wie bisher
    passiv: bool = False            # Redundanz (redundanz.py): Der andere Server meldet die Leitungen an


def ki_ziel(ziel: str) -> tuple[bool, str]:
    """Rufnummer-Ziel „ki“ (Person wird gefragt) oder „ki:<anschluss>“ (Vorauswahl) -> (ist KI, Anschluss oder '')"""
    if ziel == "ki":
        return True, ""
    if ziel.startswith("ki:"):
        return True, ziel[3:]
    return False, ""


def namen(d: Daten) -> dict[str, str]:
    """Nummer -> Name der Anschlüsse und Gruppen: was ein Menü per Durchwahl erreicht, für die Spracherkennung"""
    return {x["nummer"]: x["name"] for x in [*d.anschluesse, *d.gruppen]}


AUFLEGEN = ["Playback(vm-goodbye)", "Hangup()"]
HINWEIS = "/etc/asterisk/telrise/sounds/rec-notice"    # Ansage "Das Gespräch wird aufgezeichnet" (telrise schreibt rec-notice.wav)
AUFNAHME_DATEI = "/var/spool/asterisk/aufnahme"    # Eingang des Recorders, so sieht Asterisk ihn (aufnahme.EINGANG_ASTERISK)
FERTIG = "/usr/local/bin/aufnahme-fertig"          # asterisk/aufnahme-fertig
ECHOTEST = "*43"    # Testanruf: eigener Ton kommt zurück (fester Kontext echotest, Assistent und Statusseite hören mit)
KONFERENZ = "*3"    # gehaltene Gespräche der eigenen Nummer zur Konferenz zusammenschalten (konferenz-adhoc)
RAUM_EVENT = "UserEvent(AufnahmeRaum,Kanal: ${CHANNEL(name)})"     # aufnahme.py schließt die Datei der Leitung ab


def _mail(mail: str) -> str:
    """E-Mail-Adresse für den Wählplan: nur Zeichen, die in einer Adresse vorkommen und dort nichts bedeuten"""
    return re.sub(r"[^A-Za-z0-9._%+@-]", "", str(mail or ""))[:254]


def text(name: str) -> str:
    """Anzeigename für den Wählplan: alles, was dort eine Bedeutung hat, wird ein Leerzeichen"""
    return re.sub(r"\s+", " ", re.sub(r"[^\w .'&+/@-]", " ", str(name or ""))).strip()[:60]


def e164(gewaehlt: str, vorwahl: str) -> str:
    """Rufnummer mit Landesvorwahl oder "". Dieselben Regeln wie der Kontext e164 im Wählplan."""
    if gewaehlt.startswith("+"):
        nr = gewaehlt
    elif gewaehlt.startswith("00"):
        nr = "+" + gewaehlt[2:]
    elif gewaehlt.startswith("0"):
        nr = "+49" + gewaehlt[1:]
    else:
        nr = f"+49{vorwahl}{gewaehlt}" if vorwahl and gewaehlt else ""
    return nr if re.fullmatch(r"\+(?!490|4911)[1-9][0-9]{4,16}", nr) else ""


def ohne_amt(gewaehlt: str, vorwahl: str) -> str:
    """Amtsholung: gewählte Nummer ohne die erste 0. Dieselben Regeln wie der Kontext amt im Wählplan."""
    if not gewaehlt.startswith("0"):
        return gewaehlt
    r = gewaehlt[1:]
    if r.startswith("0"):
        return gewaehlt if r.startswith("049") and len(r) > 12 else r
    if r.startswith("11"):
        return r
    return gewaehlt if not vorwahl or r.startswith("1") or len(r) + len(vorwahl) > 11 else r


def format_nummer(format: str, nr: str) -> str:
    """Schreibweise der Leitung für eine Nummer +49…: dasselbe wie der Kontext format im Wählplan (extensions.conf)"""
    if format == "ohneplus":
        return nr[1:]
    if format == "national":
        return "0" + nr[3:] if nr.startswith("+49") else "00" + nr[1:]
    return nr


def _klingeln(nummern: list[str], sekunden: int, marke: str = "klingeln") -> str:
    # r: Asterisk meldet dem Anrufer das Klingeln selbst. b: Nummer und Anrufer am Kanal zum Gerät (zum-geraet)
    # WAHLOPTION: setzt der Kontext herein
    ziele = "&".join(f"PJSIP/{n}@kamailio" for n in nummern)
    return f" same => n({marke}),Dial({ziele},{int(sekunden)},${{WAHLOPTION}}rb(zum-geraet^s^1(${{GERAET}})))"


def umleiten(d: Daten, nr: str, ziel: str) -> list[str] | None:
    """Schritte zu einem Umleitungsziel, None: gibt es nicht (mehr). Nach draußen mit Leitung, Rechten und Absender des
    umleitenden Anschlusses (Kontext raus, Marke recht), nie an 110/112."""
    if ziel == "voicemail":
        return ["Set(DIALSTATUS=)", f"Set(POSTFACH={nr})", "Goto(aufsprechen,s,1)"] if nr in _postfaecher(d) else None
    if ziel == "ki":        # Der Assistent stellt direkt an die Geräte durch, an der Umleitung vorbei (KI_UMGELEITET: ki_empfang.py)
        return ki_schritte(d, nr, umgeleitet=True) if d.ki else None
    if ziel == "assistenz":
        return assistenz_schritte(d, nr)
    if ziel in {x["nummer"] for x in [*d.anschluesse, *d.gruppen]} - {nr}:
        return [f"Goto(von-geraet,{ziel},klingeln)"]
    if ziel in {x["number"] for x in [*d.menues, *d.konferenzen, *d.jitsi, *d.video, *d.warteschlangen]}:
        return [f"Goto(von-geraet,{ziel},1)"]
    if re.fullmatch(r"\+[1-9][0-9]{4,16}", ziel) and any(a["nummer"] == nr and a["abgehend"] for a in d.anschluesse):
        return ["UserEvent(UmleitungExtern)", f"Set(ANLAGE_NR={nr})", f"Set(GEWAEHLT={ziel})", "Set(FREMD=0)", "Goto(raus,s,recht)"]
    return None


def assistenz_personen(d: Daten, nr: str, alle: bool = False) -> list[str]:
    """Eingeschaltete Personen der Assistenz; alle: auch die ausgeschalteten"""
    da, a = {x["nummer"] for x in d.anschluesse} - {nr}, d.assistenz.get(nr) or {}
    aus = () if alle else a.get("aus") or ()
    return [n for n in a.get("personen") or [] if n in da and n not in aus]


def assistenz_schritte(d: Daten, nr: str) -> list[str] | None:
    """KI-Assistent an: Er geht dran und bietet die Personen mit an (ki_regeln.mit_person). Sonst klingeln die Personen reihum
    (assistenz-reihum, an ihren Umleitungen vorbei), danach das Postfach (Marke um-aus). ASSISTENZ am Kanal des Anrufers: Gibt
    eine von ihnen den Anruf weiter, klingelt der Anschluss selbst."""
    if (d.assistenz.get(nr) or {}).get("ki") and d.ki:
        return [f"Set(ASSISTENZ={nr})", *ki_schritte(d, nr, umgeleitet=True)]
    if assistenz_personen(d, nr):
        return [f"Set(ASSISTENZ={nr})", f"Gosub(assistenz-reihum,{nr},1)", "Goto(um-aus)"]
    return None


def assistenz_durch(d: Daten, nr: str) -> list[str]:
    """Anrufer, die trotz Umleitung „immer“ auf die Assistenz oder den KI-Assistenten direkt klingeln"""
    ziel = str((d.umleitungen.get(nr) or {}).get("immer") or "")
    if ziel not in ("assistenz", "ki"):
        return []
    a = d.assistenz.get(nr) or {}
    durch = [re.sub(r"[^0-9+]", "", str(x.get("nummer") or "")) for x in a.get("durch") or []]
    if a.get("buch"):       # alle aus dem zentralen und dem persönlichen Telefonbuch
        durch += [buch_nummer(d, n) for n, _ in [*d.bekannte, *d.buecher.get(nr, [])]]
    return [n for n in dict.fromkeys([*durch, *(assistenz_personen(d, nr, alle=True) if ziel == "assistenz" else [])]) if n]


def assistenz_kontexte(d: Daten) -> list[str]:
    out = []
    for a in d.anschluesse:
        if durch := assistenz_durch(d, a["nummer"]):
            out += ["", "; kommt an der Assistenz vorbei direkt durch, x: leere Nummer ist kein Eintrag", f"[assistenz-{a['nummer']}]",
                    *(f"exten => x{n},1,Return()" for n in durch)]
    chefs = [a for a in d.anschluesse if "assistenz" in (d.umleitungen.get(a["nummer"]) or {}).values()
             and (assistenz_schritte(d, a["nummer"]) or [""])[1:2] == [f"Gosub(assistenz-reihum,{a['nummer']},1)"]]
    if not chefs:
        return out
    out += ["", "; Kanal zum Gerät einer Assistenz: Vor dem Anrufer steht, für wen der Anruf ist. GROUP: hat gerade einen Anruf der Assistenz",
            "[assistenz-geraet]"]
    for a in chefs:
        out += [f"exten => {a['nummer']},1,Set(GROUP(assistenz)=${{ARG2}})", " same => n,Gosub(zum-geraet,s,1(${ARG1}))",
                f" same => n,Set(CONNECTEDLINE(name,i)={text(a['name']) or a['nummer']}: "
                '${IF($["${CONNECTEDLINE(name)}" = ""]?${CONNECTEDLINE(num)}:${CONNECTEDLINE(name)})})', " same => n,Return()"]
    out += ["", "; Assistenz ohne KI: Die Personen klingeln reihum einzeln, der nächste Anruf beginnt bei der nächsten. Wer mit einer Person",
            f"; gesprochen hat und binnen {ASSISTENZ_MERKEN} s wieder anruft, kommt zuerst zu ihr. Wer gerade einen Anruf der Assistenz hat, wird",
            "; übersprungen, außer alle haben einen (zweite Runde).", "[assistenz-reihum]"]
    for a in chefs:
        out += [f"exten => {a['nummer']},1,Set(AS_PERSONEN={'&'.join(assistenz_personen(d, a['nummer']))})",
                f" same => n,Set(AS_SEK={int((d.assistenz.get(a['nummer']) or {}).get('sekunden') or 20)})",
                f" same => n,Set(AS_POSTFACH={int(a['nummer'] in _postfaecher(d))})", " same => n,Goto(s,1)"]
    return out + REIHUM.replace("MERKEN_S", str(ASSISTENZ_MERKEN)).splitlines()


ASSISTENZ_MERKEN = 3600
REIHUM = r"""exten => s,1,Set(AS_WER=${FILTER(0-9+,${CALLERID(num)})})
 same => n,Set(AS_N=${FIELDQTY(AS_PERSONEN,&)})
 same => n,Set(AS_FEST=0)
 same => n,Set(AS_RUNDE=1)
 same => n,Set(AS_RIEF=0)
 same => n,Set(AS_START=$[0${DB(assistenz/${ASSISTENZ}/zuletzt)} % ${AS_N} + 1])
 same => n,GotoIf($["${AS_WER}" = ""]?runde)
 same => n,Set(AS_M=${DB(assistenz/${ASSISTENZ}/anrufer/${AS_WER})})
 same => n,GotoIf($["${AS_M}" = ""]?runde)
 same => n,GotoIf($[${EPOCH} - ${CUT(AS_M,-,2)} > MERKEN_S]?runde)
 same => n,Set(AS_FEST=0${FIELDNUM(AS_PERSONEN,&,${CUT(AS_M,-,1)})})
 same => n,ExecIf($[${AS_FEST} > 0]?Set(AS_START=$[${AS_FEST} + 0]))
 same => n(runde),Set(AS_I=0)
 same => n(naechste),GotoIf($[${AS_I} >= ${AS_N}]?rum)
 same => n,Set(AS_POS=$[(${AS_START} - 1 + ${AS_I}) % ${AS_N} + 1])
 same => n,Set(AS_I=$[${AS_I} + 1])
 same => n,Set(AS_P=${CUT(AS_PERSONEN,&,${AS_POS})})
 same => n,GotoIf($[${AS_RUNDE} = 1 & 0${GROUP_COUNT(${AS_P}@assistenz)} > 0]?naechste)
 same => n,Set(AS_RIEF=1)
 same => n,ExecIf($[${AS_FEST} = 0]?Set(DB(assistenz/${ASSISTENZ}/zuletzt)=${AS_POS}))
 same => n,Dial(PJSIP/${AS_P}@kamailio,${AS_SEK},${WAHLOPTION}rb(assistenz-geraet^${ASSISTENZ}^1(${GERAET}^${AS_P}))U(assistenz-merken^${AS_P}^${ASSISTENZ}^${AS_WER}))
 same => n,GotoIf($["${DIALSTATUS}" = "ANSWER"]?fertig)
 same => n,GotoIf($[${AS_POSTFACH} = 1 & "${HANGUPCAUSE}" = "21"]?fertig)
 same => n,Goto(naechste)
 same => n(rum),GotoIf($[${AS_RIEF} = 1 | ${AS_RUNDE} = 2]?fertig)
 same => n,Set(AS_RUNDE=2)
 same => n,Goto(runde)
 same => n(fertig),Return()

[assistenz-merken]
exten => s,1,ExecIf($["${ARG3}" != ""]?Set(DB(assistenz/${ARG2}/anrufer/${ARG3})=${ARG1}-${EPOCH}))
 same => n,Return()"""


def ki_schritte(d: Daten, nr: str, umgeleitet: bool = False) -> list[str]:
    """Ein Anruf an diesen Anschluss geht an den KI-Empfang (Rufumleitung, unterdrückte oder entfernte Nummer). Gespräche mit
    dem Assistenten werden nie aufgezeichnet, eine schon laufende Aufnahme der Leitung endet hier."""
    rueckfall = nr if nr in _postfaecher(d) else d.ki_rueckfall
    return [*([RAUM_EVENT, "StopMixMonitor()"] if umgeleitet and aufnahme_modus(d) else []), "Set(__KEINE_AUFNAHME=1)",
            *([f"Set(KI_RUECKFALL={rueckfall})"] if rueckfall else []), f"Set(__KI_PERSON={nr})",
            *([f"Set(KI_UMGELEITET={nr})"] if umgeleitet else []), "Goto(ki-empfang,s,1)"]


def ki_vorher(d: Daten) -> list[str]:
    """[ki-vorher] entscheidet in [herein], ob ein Anruf an einen Anschluss oder eine Gruppe erst zum KI-Empfang geht, und setzt
    VOR_KI. [ki-nah]: Nummern, die direkt klingeln. [ki-statt]: der Weg zum Assistenten je gerufener Rufnummer."""
    v = d.ki_vorher
    nummern = {x["nummer"] for x in [*d.anschluesse, *d.gruppen]}
    ziele = [r for r in d.rufnummern if r["ziel"] in nummern]
    if not d.ki or not v or not ziele:
        return []
    out = ["", "; KI-Empfang vor dem Klingeln: unterdrückte und entfernte Rufnummern", "[ki-vorher]",
           "exten => s,1,GotoIf(${DIALPLAN_EXISTS(ki-statt,${NUMMER},1)}?:nein)",
           f' same => n,GotoIf($["${{CALLERID(num)}}" = "anonymous"]?{"ja" if v["anonym"] else "nein"})']
    if v["fern"]:
        out += [" same => n,GotoIf(${DIALPLAN_EXISTS(ki-nah,${CALLERID(num)},1)}?nein:ja)"]
    out += [" same => n(nein),Return()", " same => n(ja),Set(VOR_KI=1)", " same => n,Set(__KEINE_AUFNAHME=1)", " same => n,Return()"]
    if v["fern"]:
        out += ["[ki-nah]", *(f"exten => {_sperre_exten(w)},1,Return()" for w in dict.fromkeys(v["nah"]))]
    out += ["[ki-statt]"]
    for r in ziele:
        schritte = ki_schritte(d, r["ziel"])
        out += [f"exten => {r['e164']},1,{schritte[0]}", *(f" same => n,{z}" for z in schritte[1:])]
    return out


def anschluss_klingeln(d: Daten, nr: str, sekunden: int, danach: list[str]) -> list[str]:
    """Ein Anschluss klingelt (Marke klingeln), davor und danach seine Rufumleitungen. Nach der dritten Umleitung eines
    Anrufs klingelt es ohne weitere (Schleifen). 603 (HANGUPCAUSE 21) ist der Knopf „Voicemail“ der Apps: immer ins Postfach."""
    u = d.umleitungen.get(nr) or {}
    wege = {art: s for art in ("immer", "besetzt", "keine") if (s := umleiten(d, nr, str(u.get(art) or "")))}
    if not wege:
        return [_klingeln([nr], sekunden), *danach]
    if "immer" in wege:
        wege = {"immer": wege["immer"]}
    out = [" same => n(klingeln),Set(__UMZAHL=$[0${UMZAHL} + 1])"]
    if "immer" in wege:
        if assistenz_durch(d, nr):
            out += [f" same => n,GotoIf(${{DIALPLAN_EXISTS(assistenz-{nr},x${{FILTER(0-9+,${{CALLERID(num)}})}},1)}}?ruf)"]
        if u.get("immer") == "assistenz":
            out += [f' same => n,GotoIf($["${{ASSISTENZ}}" = "{nr}"]?ruf)']
        out += [" same => n,GotoIf($[${UMZAHL} <= 3]?um-immer)", _klingeln([nr], sekunden, "ruf")]
    else:
        out += [_klingeln([nr], int(u.get("sekunden") or sekunden) if "keine" in wege else sekunden, "ruf"),
                ' same => n,GotoIf($["${DIALSTATUS}" = "ANSWER" | ${UMZAHL} > 3]?um-aus)']
        if nr in _postfaecher(d):
            out += [' same => n,GotoIf($["${HANGUPCAUSE}" = "21"]?um-aus)']
        if "besetzt" in wege:
            out += [' same => n,GotoIf($["${DIALSTATUS}" = "BUSY"]?um-besetzt)']
        if "keine" in wege:
            out += [' same => n,GotoIf($["${DIALSTATUS}" != "BUSY"]?um-keine)']
    out += [" same => n(um-aus),NoOp()", *danach]
    for art, schritte in wege.items():
        out += [f" same => n(um-{art}),{schritte[0]}", *(f" same => n,{z}" for z in schritte[1:])]
    return out


def _postfaecher(d: Daten) -> dict[str, dict]:
    return {p["nummer"]: p for p in d.postfaecher if p["eingeschaltet"]}


def mailboxes(d: Daten) -> str:
    """Postfächer für app_voicemail: Nummer => PIN,Name,E-Mail,Pager,Optionen"""
    namen = {x["nummer"]: text(x["name"]) for x in [*d.anschluesse, *d.gruppen]}
    out = KOPF
    for n, p in _postfaecher(d).items():
        # englische Ansagen: Uhrzeit mit a.m./p.m. (Zone „english“ in voicemail.conf)
        optionen = ["attach=yes", "delete=no"] * bool(p["email"]) + ["tz=english"] * d.vm_stimme.startswith("en_")
        out += f"{n} => {p['pin']},{namen.get(n) or n},{p['email']}" + (",," + "|".join(optionen) if optionen else "") + "\n"
    return out


def aktion_anlage(a: dict, d: Daten) -> list[str]:
    """Wählplan einer Aktion im Ansagemenü. Nur ausdrücklich vorhandene Ziele, alles andere legt auf:
    ein Anrufer von draußen kommt so nie nach draußen, an *98, *8, 110/112 oder auf ein Muster."""
    kind, ziel = a.get("action"), str(a.get("target") or "")
    if kind == "dial" and ziel in {x["nummer"] for x in [*d.anschluesse, *d.gruppen]}:
        return ["Playback(transfer)", f"Goto(von-geraet,{ziel},1)"]
    if kind == "voicemail" and ziel in _postfaecher(d):
        # DIALSTATUS leeren: Ein Anrufer, der nach einem angenommenen Gespräch zurück ins Menü kam, trägt noch ANSWER,
        # und [aufsprechen] legte dann auf
        return ["Set(DIALSTATUS=)", f"Set(POSTFACH={ziel})", "Goto(aufsprechen,s,1)"]
    if kind == "ivr" and ziel in {str(m["id"]) for m in d.menues}:
        return [f"Goto(ivr-{ziel},s,1)"]
    if kind == "conf" and ziel in {str(r["id"]) for r in d.konferenzen}:
        return [f"Goto(conf-{ziel},s,1)"]
    if kind == "jitsi" and ziel in {j["number"] for j in d.jitsi}:
        return [f"Goto(von-geraet,{ziel},1)"]
    if kind == "queue" and ziel in {q["id"] for q in d.warteschlangen}:
        return [f"Goto(warteschlange,q{ziel},1)"]
    if kind == "repeat":
        return ["Goto(s,menu)"]
    return list(AUFLEGEN)


def musiconhold(d: Daten) -> str:
    """telrise/musiconhold.conf: Klasse default (Halten, Konferenzräume) und je Wartemusik telrise-<id>. Die Dateien stehen als
    Kommentar dabei, damit Asterisk nach einem Hochladen neu liest."""
    def klasse(name: str, m: dict) -> str:
        return (f"\n; {text(m['name'])}: {' '.join(f['id'] for f in m['files'])}\n[{name}]\nmode=files\n"
                f"directory=/etc/asterisk/telrise/moh/{m['id']}\nsort={'random' if m.get('shuffle') else 'alpha'}\n")
    voll = [m for m in d.musik if m["files"]]
    halten = next((m for m in voll if m["id"] == d.musik_halten), None)
    return (KOPF + (klasse("default", halten) if halten else "\n[default]\nmode=files\ndirectory=/usr/share/asterisk/moh\n")
            + "".join(klasse(f"telrise-{m['id']}", m) for m in voll))


def queues(d: Daten) -> str:
    """telrise/queues.conf: Mitglieder über Local, damit alle Geräte eines Anschlusses klingeln wie sonst auch"""
    da, musik = {a["nummer"] for a in d.anschluesse}, {m["id"] for m in d.musik if m["files"]}
    out = KOPF
    for q in d.warteschlangen:
        out += (f"\n; {text(q['name'])}\n[q-{q['id']}]\nstrategy={q['strategy']}\ntimeout={q['ring']}\nretry={q['retry']}\n"
                "wrapuptime=0\njoinempty=yes\nleavewhenempty=no\nringinuse=yes\nautofill=yes\nreportholdtime=no\n"
                f"announce-position={'yes' if q.get('announce') else 'no'}\nannounce-frequency={60 if q.get('announce') else 0}\n"
                "announce-holdtime=no\n" + (f"musicclass=telrise-{q['music']}\n" if q["music"] in musik else ""))
        out += "".join(f"member => Local/{m}@warteschlange-mitglied,0,{m}\n" for m in q["members"] if m in da)
    return out


def warteschlangen(d: Daten) -> list[str]:
    """[warteschlange] und [warteschlange-mitglied]. Nach einem Übernehmen läuft der Wählplan des Anrufers hier weiter: das
    Ausweichziel gilt deshalb nur, wenn die Warteschlange selbst aufgegeben hat (QUEUESTATUS)."""
    out = ["", "; Warteschlangen", "[warteschlange]"]
    for q in d.warteschlangen:
        ring = q["music"] == "ring"
        out += [f"exten => q{q['id']},1,Set(CHANNEL(language)=de)", f" same => n,{'Ringing()' if ring else 'Answer()'}",
                " same => n,Set(__Q_GERAET=${GERAET})", " same => n,Set(__Q_WAHL=${WAHLOPTION})",
                f" same => n,Set(__Q_FREI={int(bool(q.get('frei', True)))})", " same => n,Set(QUEUESTATUS=)",
                f" same => n,Queue(q-{q['id']},${{WAHLOPTION}}{'r' if ring else ''},,,{q['maxwait'] or ''})",
                ' same => n,GotoIf($["${QUEUESTATUS}" = "" | "${QUEUESTATUS}" = "CONTINUE"]?ende)']
        out += [f" same => n,{z}" for z in aktion_anlage(q.get("fallback") or {}, d)] + [" same => n(ende),Hangup()"]
    return out + [
        "", "; Mitglied einer Warteschlange: wer schon telefoniert oder klingelt, wird auf Wunsch übersprungen",
        "[warteschlange-mitglied]",
        "exten => _X.,1,GotoIf($[${Q_FREI} = 1 & ${GROUP_COUNT(${EXTEN}@anschluss)} > 0]?besetzt)",
        " same => n,Dial(PJSIP/${EXTEN}@kamailio,120,${Q_WAHL}b(zum-geraet^s^1(${Q_GERAET})))",
        " same => n,Hangup()", " same => n(besetzt),Hangup(17)"]


def aufnahme_modus(d: Daten) -> str:
    """"" (aus), "always" oder "demand" """
    a = d.aufnahme
    if not a.get("enabled"):
        return ""
    return "demand" if a.get("mode") == "demand" else "always"


def hinweis_an(d: Daten) -> bool:
    """Ansage "wird aufgezeichnet" vor dem Gespräch: eingeschaltet und die WAV ist da"""
    return bool(aufnahme_modus(d) and d.aufnahme.get("notice") and d.aufnahme.get("ansage"))


def raum_aufzeichnen(d: Daten, r: dict) -> bool:
    """Wird dieser Raum aufgezeichnet? Nur im Modus always: im Modus demand schaltet telrise Gespräche zu, Räume gehören nicht dazu."""
    return bool(r.get("aufzeichnen") and aufnahme_modus(d) == "always")


def confbridge(d: Daten) -> str:
    """confbridge_anlage.conf: Profile aller Räume. Wartemusik ohne CME nur die Klasse default."""
    return KOPF + "".join(
        "\n" + konferenz.profile({**r, "name": text(r["name"])}, lambda m: m,
                                 aufnahme=(AUFNAHME_DATEI, FERTIG) if raum_aufzeichnen(d, r) else None)
        # wer wann spricht (ConfbridgeTalking), für die Namen im KI-Protokoll (protokoll.py)
        .replace("dsp_drop_silence=yes", "dsp_drop_silence=yes\ntalk_detection_events=yes")
        for r in d.konferenzen)


def aufnahme_kontext(d: Daten) -> list[str]:
    """[aufnahme]: je aufgezeichneter Leitung eine Zeile mit dem Modus, dazu hinweis, wenn die Ansage gespielt wird.
    Der feste Kontext aufzeichnen (extensions.conf) liest das. Ohne Aufzeichnung steht hier nur ein Kommentar."""
    out = ["", "; Aufzeichnung: Leitungen, die aufgezeichnet werden (Modus), und ob die Ansage gespielt wird", "[aufnahme]"]
    modus = aufnahme_modus(d)
    if not modus:
        return out + ["; Aufzeichnung aus"]
    vorhanden = {l["id"] for l in d.leitungen}
    ids = [i for i in dict.fromkeys(int(x) for x in d.aufnahme.get("leitungen") or []) if i in vorhanden]
    out += [f"exten => {i},1,Return({modus})" for i in sorted(ids)]
    if hinweis_an(d):
        out.append("exten => hinweis,1,Return(1)")
    return out


# Bindestrich zuerst: am Ende gilt er in FILTER als Bereich ab @ und fällt weg (in Asterisk 20 geprüft)
ADRESSE_MERKEN = ["Set(__ADRESSE=${FILTER(-a-z0-9._+@,${PJSIP_HEADER(read,X-Telrise-Adresse)})})",
                  'ExecIf($["${ADRESSE}" = ""]?Hangup(1))',
                  "Set(CALLERID(num)=${ADRESSE})"]


# Direkt ins Postfach, ohne Klingeln: voicemail.<name>@<eigene Domain> (phoneapp.write_sip_aliases) auf 0000<Nummer>. Aliase
# dürfen in Kamailio nur Ziffern sein; mit 0000 beginnt weder eine interne noch eine echte Rufnummer.
DIREKT_PREFIX = "0000"


def direkt_ins_postfach(d: Daten, von_draussen: bool) -> list[str]:
    """Zeilen 0000<Nummer> für alle Anschlüsse und Gruppen; ohne Postfach auflegen, sonst griffe ein Muster nach draußen"""
    out, faecher = [], _postfaecher(d)
    for x in [*d.anschluesse, *d.gruppen]:
        nr = x["nummer"]
        schritte = [*([*ADRESSE_MERKEN, "Gosub(sperre-adresse,s,1)"] if von_draussen else ["Gosub(anrufer,s,1)"]),
                    "Set(DIALSTATUS=)", f"Set(POSTFACH={nr})", "Goto(aufsprechen,s,1)"] if nr in faecher else ["Hangup(1)"]
        out += [f"exten => {DIREKT_PREFIX}{nr},1,{schritte[0]}", *(f" same => n,{s}" for s in schritte[1:])]
    return out


def von_adresse(d: Daten) -> list[str]:
    """[von-adresse]: Anrufe von draußen über eine Adresse (name@<eigene Domain>, Ziel aus X-Telrise-Ziel). Nur ausdrücklich
    erzeugte interne Ziele, kein Muster: Nichts führt nach draußen, an 110/112, *98, *8 oder *43. Anschlüsse und Gruppen
    klingeln über die Marke klingeln, also ohne Gosub(anrufer): Der Anrufer wird nie als Gerät erkannt. Die Adresse
    (vererbt) wird Anrufernummer, so passt auch keine Nummer eines Anschlusses (ein Anrufer sip:21@… ist nicht Anschluss 21);
    [anrufer] lässt Kanäle mit ADRESSE ohne Rechte, [zum-geraet] gibt sie Kamailio als X-Telrise-Adresse mit."""
    ziele = [*((x["nummer"], f"Goto(von-geraet,{x['nummer']},klingeln)") for x in [*d.anschluesse, *d.gruppen]),
             *((m["number"], f"Goto(ivr-{m['id']},s,1)") for m in d.menues),
             *((r["number"], f"Goto(conf-{r['id']},s,1)") for r in d.konferenzen),
             *((j["number"], f"Goto(von-geraet,{j['number']},1)") for j in d.jitsi),
             *((v["number"], f"Goto(von-geraet,{v['number']},1)") for v in d.video),
             *((q["number"], f"Goto(warteschlange,q{q['id']},1)") for q in d.warteschlangen)]
    out = ["", "; Anrufe von draußen über eine Adresse: nur interne Ziele, alles andere legt auf", "[von-adresse]"]
    for nummer, sprung in ziele:
        out += [f"exten => {nummer},1,{ADRESSE_MERKEN[0]}",
                *(f" same => n,{z}" for z in [*ADRESSE_MERKEN[1:], "Gosub(sperre-adresse,s,1)", sprung])]
    out += direkt_ins_postfach(d, True)
    return out + ["exten => adresse,1,Hangup(1)", "exten => _X!,1,Hangup(1)", "exten => s,1,Hangup(1)"]


def _sperre_exten(wert: str) -> str:
    """Eintrag der Anrufsperre als Extension: Bereich +49900* als Muster, Adresse als a<sha1> (- zählt in Extensions nicht)"""
    if "@" in wert:
        return "a" + hashlib.sha1(wert.encode()).hexdigest()
    return f"_{wert[:-1]}." if wert.endswith("*") else wert


def anrufsperre(s: dict) -> list[str]:
    """[gesperrt], [gesperrt-frei], [gesperrt-zeit]: geprüft in [sperre]. Eine Sperre auf Zeit endet von selbst (Epoch)."""
    if not s:
        return []
    out = ["", "; Anrufsperre, geprüft in [sperre]"]
    for kontext, werte in (("gesperrt", s["liste"]), ("gesperrt-frei", s["frei"])):
        out += [f"[{kontext}]", *(f"exten => {_sperre_exten(w)},1,Return()" for w in dict.fromkeys(werte))]
    return [*out, "[gesperrt-zeit]", *(f"exten => {_sperre_exten(w)},1,Return({int(bis)})" for w, bis in s["zeit"].items())]


def von_jitsi(d: Daten) -> list[str]:
    """[von-jitsi]: Jigasi ruft aus einer Konferenz an (Kamailio route VON_JIGASI, Ziel aus X-Telrise-Ziel). Nur Anschlüsse und
    Gruppen, über die Marke klingeln: nie nach draußen, an 110/112, *98, Menüs oder Räume. JITSI (vererbt) lässt [anrufer]
    den Kanal ohne Rechte eines Anschlusses."""
    out = ["", "; Anrufe von Jigasi (Jitsi-Konferenz): nur Anschlüsse und Gruppen", "[von-jitsi]"]
    for x in [*d.anschluesse, *d.gruppen]:
        out += [f"exten => {x['nummer']},1,Set(__JITSI=1)", ' same => n,Set(CALLERID(all)="Jitsi" <jitsi>)',
                f" same => n,Goto(von-geraet,{x['nummer']},klingeln)"]
    return out + ["exten => _X!,1,Hangup(1)", "exten => s,1,Hangup(1)", "exten => jitsi,1,Hangup(1)"]


def buch_nummer(d: Daten, nummer: str) -> str:
    """Nummer eines persönlichen Telefonbuchs, wie sie beim Klingeln ankommt: intern unverändert, sonst +49…, "" = unlesbar"""
    nr = re.sub(r"[^0-9+]", "", str(nummer))
    if any(nr == x["nummer"] for x in [*d.anschluesse, *d.gruppen]):
        return nr
    return e164(nr, next((s["vorwahl"] for s in d.standorte if s["vorwahl"]), ""))


def buch_eintraege(d: Daten, buch: list) -> dict[str, str]:
    out: dict[str, str] = {}
    for nummer, name in buch:
        nr, name = buch_nummer(d, nummer), text(name)
        if nr and name:
            out.setdefault(nr, name)
    return out


def telefonbuch(d: Daten) -> dict[str, str]:
    """Rufnummer +49… -> Name; nicht lesbare Nummern fallen weg, bei doppelten gilt der erste Eintrag"""
    vorwahl = next((s["vorwahl"] for s in d.standorte if s["vorwahl"]), "")
    out: dict[str, str] = {}
    for nummer, name in d.telefonbuch:
        nr, name = e164(re.sub(r"[^0-9+]", "", str(nummer)), vorwahl), text(name)
        if nr and name:
            out.setdefault(nr, name)
    return out


def extensions(d: Daten) -> str:
    faecher = _postfaecher(d)

    def danach(nummer: str) -> list[str]:
        """Niemand hat abgenommen"""
        return [f" same => n,Set(POSTFACH={nummer})", " same => n,Goto(aufsprechen,s,1)"] if nummer in faecher else [" same => n,Hangup()"]

    out = [KOPF + "[von-geraet]",
           "; Übernehmen (INVITE mit Replaces) braucht ein vorhandenes Ziel, der Wählplan läuft dabei nicht",
           "exten => uebernehmen,1,Hangup(21)",
           "exten => *8,1,Goto(holen,s,1)",
           *([f"exten => {KONFERENZ},1,Goto(konferenz-adhoc,s,1)"] if d.adhoc else []),
           *(["exten => *98,1,Goto(abfragen,s,1)", "exten => _*98X!,1,Goto(abfragen,${EXTEN:3},1)"] if d.voicemail else []),
           f"exten => {ECHOTEST},1,Goto(echotest,s,1)",
           *direkt_ins_postfach(d, False),
           # Anruf von draußen an name@<eigene Domain>: Kamailio nennt das Ziel (nur Ziffern) und die Adresse des Anrufers.
           # Ein Gerät, das selbst adresse wählt, kommt ohne X-Telrise-Ziel an und landet in [von-adresse] beim Auflegen.
           "exten => adresse,1,Goto(von-adresse,${FILTER(0-9,${PJSIP_HEADER(read,X-Telrise-Ziel)})},1)",
           # Jigasi ruft aus einer Konferenz an (nur mit Jitsi-Räumen): Ziel nur Anschlüsse und Gruppen
           *(["exten => jitsi,1,Goto(von-jitsi,${FILTER(0-9,${PJSIP_HEADER(read,X-Telrise-Ziel)})},1)"] if d.jitsi else []),
           # Rufumleitung am Telefon: *21*<Ziel> immer, *61* keine Antwort, *67* besetzt; ohne Ziel aus
           *(f"exten => {code},1,Goto(umleitung-setzen,{art},1)" for c, art in UM_CODES for code in (f"*{c}", f"#{c}#")),
           *(f"exten => _*{c}*!,1,Set(UMZIEL=${{FILTER(0-9+,${{EXTEN:4}})}})\n same => n,Goto(umleitung-setzen,{art},1)" for c, art in UM_CODES),
           # Softkey „Rufumleitung“ am 8845/88xx (callForwardURI der Telefondatei): INVITE an <URI>-<Ziel>, ohne Ziel aus.
           # *98 ist die Voicemail. Ohne Ansage, den Stand zeigt das Display (cisco_web.umleitung_zeigen).
           f"exten => {CFWD},1,Goto(umleitung-taste,immer,1)",
           *([f"exten => {CFWD}-*98,1,Set(UMZIEL=voicemail)\n same => n,Goto(umleitung-taste,immer,1)"] if d.voicemail else []),
           f"exten => _{CFWD}-.,1,Set(UMZIEL=${{FILTER(0-9+*#,${{EXTEN:{len(CFWD) + 1}}})}})\n same => n,Goto(umleitung-taste,immer,1)",
           "exten => 110,1,Goto(notruf,110,1)",
           "exten => 112,1,Goto(notruf,112,1)",
           # Amtsholung: auch mit der gewohnten 0 davor
           *(["exten => 0110,1,Goto(notruf,110,1)", "exten => 0112,1,Goto(notruf,112,1)"] if d.amt else [])]
    # Interne Nummern haben höchstens 5 Stellen und gehen vor. Alles andere prüft der Kontext raus.
    for muster in ("_+X.", "_0X.", "_[1-9]XXXX!", "_11X"):
        out += [f"exten => {muster},1,Set(GEWAEHLT=${{FILTER(0-9+,${{EXTEN}})}})",
                " same => n,Set(FREMD=$[${LEN(${EXTEN})} - ${LEN(${GEWAEHLT})}])",
                *([" same => n,Set(AMT=1)"] if d.amt and muster == "_0X." else []),
                " same => n,Goto(raus,s,1)"]
    for a in d.anschluesse:
        out += [f"exten => {a['nummer']},1,Gosub(anrufer,s,1)", *([" same => n,Set(DYNAMIC_FEATURES=tuer)"] if a["nummer"] in d.tueren else []),
                *anschluss_klingeln(d, a["nummer"], faecher[a["nummer"]]["sekunden"] if a["nummer"] in faecher else KLINGELN, danach(a["nummer"]))]
    for g in d.gruppen:
        out += [f"exten => {g['nummer']},1,Gosub(anrufer,s,1)", _klingeln(g["mitglieder"], g["sekunden"]), *danach(g["nummer"])]
    out += [f"exten => {m['number']},1,Goto(ivr-{m['id']},s,1)" for m in d.menues]
    out += [f"exten => {r['number']},1,Goto(conf-{r['id']},s,1)" for r in d.konferenzen]
    if d.ki_nummer:             # KI-Empfang von innen (Türklingel, eigene Geräte): wie über eine Rufnummer, nie aufgezeichnet
        schritte_ = ["Set(__KEINE_AUFNAHME=1)", *([f"Set(KI_RUECKFALL={d.ki_rueckfall})"] if d.ki_rueckfall else []),
                     "Goto(ki-empfang,s,1)" if d.ki else "Goto(ki-empfang,s,rueckfall)"]
        out += [f"exten => {d.ki_nummer},1,{schritte_[0]}", *(f" same => n,{z}" for z in schritte_[1:])]
    for q in d.warteschlangen:
        out += [f"exten => {q['number']},1,Gosub(anrufer,s,1)", f" same => n,Goto(warteschlange,q{q['id']},1)"]
    # Jitsi-Räume: Warteraum [telrise-confwait] (jitsi.confwait_dialplan) wählt Jigasi über Kamailio, Raum in JITSI_RAUM (vererbt,
    # nie aus einer Kopfzeile). Die Aufnahme einer Leitung endet vorher wie vor einem Konferenzraum.
    for j in d.jitsi:
        raum = re.sub(r"[^-a-z0-9._@]", "", str(j["jid"]).lower())
        schritte_ = [*([RAUM_EVENT, "StopMixMonitor()"] if aufnahme_modus(d) else []), f"Set(__JITSI_RAUM={raum})",
                     "Goto(telrise-confwait,confwait,1)"]
        out += [f"exten => {j['number']},1,{schritte_[0]}", *(f" same => n,{z}" for z in schritte_[1:])]
    # Videokonferenz-Räume: Geräte schickt Kamailio mit Bild direkt an die Brücke (htable vk). Hier landen Anrufer von
    # draußen, aus Menüs und Geräte, wenn Kamailio den Raum noch nicht kennt: nur Ton (Endpunkt videokonferenz).
    for v in d.video:
        schritte_ = [*([RAUM_EVENT, "StopMixMonitor()"] if aufnahme_modus(d) else []),
                     f'Set(CALLERID(name)=${{IF($["${{CALLERID(name)}}" = ""]?${{CALLERID(num)}}:${{CALLERID(name)}})}})',
                     # Geräte aus dem Haus kommen gleich hinein, alle anderen in den Warteraum der Brücke
                     'Set(VKINTERN=${IF($["${CHANNEL(name):0:15}" = "PJSIP/kamailio-" & "${ADRESSE}${JITSI}" = ""]?1:0)})',
                     f"Dial(PJSIP/{v['number']}@videokonferenz,,gb(vk-kopf^s^1(${{VKINTERN}})))", "Hangup()"]
        out += [f"exten => {v['number']},1,{schritte_[0]}", *(f" same => n,{z}" for z in schritte_[1:])]
    for f in d.faxe:            # Fax empfangen (fester Kontext fax-empfang): nie aufgezeichnet, PDF per Mail
        out += [f"exten => {f['nummer']},1,Set(FAXNUM={f['nummer']})", f" same => n,Set(FAXMAIL={_mail(f['mail'])})",
                f" same => n,Set(FAXNAME={text(f['name']).replace('(', ' ').replace(')', ' ').strip() or f['nummer']})",
                " same => n,Goto(fax-empfang,s,1)"]
    # **<Nummer>: klingelndes Gespräch eines Anschlusses heranholen (Besetztanzeige). Nur für Anschlüsse und nur für Geräte:
    # Anrufer von draußen (Leitung, Adresse, REFER) haben nach Gosub(anrufer) keine ANLAGE_NR und legen auf.
    for a in d.anschluesse:
        out += [f"exten => **{a['nummer']},1,Gosub(anrufer,s,1)", ' same => n,GotoIf($["${ANLAGE_NR}" = ""]?weg)',
                f" same => n,Pickup({a['nummer']}@PICKUPMARK)", " same => n(weg),Hangup()"]
    out += von_adresse(d)
    if d.jitsi:
        out += von_jitsi(d)
    out += anrufsperre(d.sperre)
    out += ki_vorher(d)
    out += assistenz_kontexte(d)
    buch = telefonbuch(d)
    if buch:
        out += ["", "; Namen beim Klingeln (Telefonbuch), angesprungen aus [herein]", "[telefonbuch]",
                *(f"exten => {nr},1,Set(CALLERID(name)={name})\n same => n,Return()" for nr, name in buch.items())]
    # Name am Kanal zum Gerät: gilt nur an diesem Anschluss, auch wenn eine Gruppe klingelt. x: leere Nummer ist kein Eintrag
    for a in d.anschluesse:
        if eigen := buch_eintraege(d, d.buecher.get(a["nummer"], [])):
            out += ["", "; persönliches Telefonbuch, angesprungen aus [zum-geraet]", f"[buch-{a['nummer']}]",
                    *(f"exten => x{nr},1,Set(CONNECTEDLINE(name,i)=${{FUERNR}}{name})\n same => n,Return()" for nr, name in eigen.items())]
    if d.tueren:
        out += ["", "; Türklingeln: im Gespräch mit ihnen gibt *5 die Tür frei, geprüft in [zum-geraet]", "[tuer]",
                *(f"exten => x{n},1,Return()" for n in d.tueren)]
    if d.vm_stimme:
        out += ["", "; Stimme der Voicemail, angesprungen aus [aufsprechen], [abfragen] und [ki-empfang]", "[vm-stimme]",
                f"exten => s,1,Set(CHANNEL(language)={d.vm_stimme})", " same => n,Return()"]
    out += ["", "; eingeschaltete Postfächer", "[postfach]", *(f"exten => {n},1,Return()" for n in faecher)]
    out += ["", "; Nummer und Name am Kanal eines Anschlusses, für den Anrufer und den Angerufenen", "[anschluss]"]
    for a in d.anschluesse:
        n = a["nummer"]
        out += [f"exten => {n},1,Set(ANLAGE_NR={n})", f" same => n,UserEvent(AnlageNr,Nummer: {n})", f" same => n,Set(CALLERID(num)={n})",
                f" same => n,Set(CALLERID(name)={text(a['name']) or n})",
                # zählt Gespräche je Anschluss, damit Warteschlangen ihn überspringen können
                *([f" same => n,Set(GROUP(anschluss)={n})"] if d.warteschlangen else []), " same => n,Return()"]
    out += ["exten => _X!,1,Hangup(21)"]

    orte, nummern = {s["id"]: s for s in d.standorte}, {r["e164"]: r for r in d.rufnummern}
    da = {l["id"] for l in d.leitungen if erzeugt(d, l)}
    out += ["", "; Rechte eines Anschlusses nach draußen", "[abgehend]"]
    for a in d.anschluesse:
        ort = orte[a["standort"]]
        eigene = nummern[a["abgehend"]]["leitung"] if a["abgehend"] else None
        # Leitung ohne PJSIP-Abschnitte (Standort mit Proxy): nicht wählbar
        if eigene is not None and eigene not in da and any(l["id"] == eigene for l in d.leitungen):
            eigene = None
        # Notruf: Notrufleitung des Standorts, eigene Leitung, Leitungen am Standort, alle übrigen
        reihe = [ort["notruf_leitung"], eigene, *(l["id"] for l in d.leitungen if l["standort"] == ort["id"]),
                 *(l["id"] for l in d.leitungen)]
        reihe = [i for i in reihe if i is None or i in da]
        out += [f"exten => {a['nummer']},1,Set(VORWAHL={ort['vorwahl']})",
                f" same => n,Set(NOTRUF={''.join(f'{i}-' for i in dict.fromkeys(reihe) if i is not None)})"]
        if eigene is not None:
            out += [f" same => n,Set(ABGEHEND={a['abgehend']})", f" same => n,Set(_LEITUNG={eigene})"]
        if d.wahlrechte:            # immer setzen: Nach einer Umleitung gilt das Recht des umleitenden Anschlusses
            out += [f" same => n,Set(RECHT={text(str(d.wahlrechte.get(a['nummer'], '')))})"]
        out += [" same => n,Return()"]
    # Faxnummern senden über die Leitung ihrer Rufnummer, mit der Vorwahl von deren Standort; ohne Rufnummer gar nicht.
    # Notruf gibt es für Fax nicht (fax-raus springt hinter die Prüfung auf 110/112, sonder lehnt sie ab).
    for f in d.faxe:
        r = nummern.get(f["abgehend"]) if f["abgehend"] else None
        l = next((l for l in d.leitungen if r and l["id"] == r["leitung"] and l["id"] in da), None)
        out += [f"exten => {f['nummer']},1,Set(VORWAHL={orte[l['standort']]['vorwahl'] if l and l['standort'] in orte else ''})"]
        if l:
            out += [f" same => n,Set(ABGEHEND={f['abgehend']})", f" same => n,Set(_LEITUNG={l['id']})"]
        out += [" same => n,Return()"]
    out += ["exten => _X!,1,Return()", "", "[leitung]"]
    for l in d.leitungen:
        erste = next((r["e164"] for r in d.rufnummern if r["leitung"] == l["id"]), "")
        out += [f"exten => {l['id']},1,Set(L_FORMAT={l['format']})", f" same => n,Set(L_AUSLAND={l['ausland']})",
                f" same => n,Set(L_MINUTEN={l['minuten']})", f" same => n,Set(L_GLEICHZEITIG={l['gleichzeitig']})",
                f" same => n,Set(L_NR={erste})"]
        if any(x.get("absender") == "ppi" for x in d.leitungen):      # vererbt an den Kanal der Leitung ([amt-kopf]), sonst leer
            out += [f" same => n,Set(_L_PPI={l['host'] if l.get('absender') == 'ppi' else ''})"]
        if direkt_anmelden(d, l):        # Wert = Leitung: ein Rest aus einer anderen Leitung (Notruf-Schleife) gilt nicht
            out += [f" same => n,Set(L_DIREKT={l['id']})"]
        out += [" same => n,Return()"]
    if d.gruppen:
        out += ["", "; Gruppe in eine Konferenz einladen ([konferenz-wahl]): alle Mitglieder klingeln", "[konferenz-gruppe]"]
        for g in d.gruppen:
            out += [f"exten => {g['nummer']},1,Dial({'&'.join(f'PJSIP/{n}@kamailio' for n in g['mitglieder'])},40,b(zum-geraet^s^1()))",
                    " same => n,Hangup(${HANGUPCAUSE})"]
    out += ["", "; eigene Rufnummern, von innen und von außen gewählt", "[eigene]"]
    menue_id = {m["number"]: m["id"] for m in d.menues}
    raum_id = {r["number"]: r["id"] for r in d.konferenzen}
    fax = {f["nummer"] for f in d.faxe}
    direkt = fax | {j["number"] for j in d.jitsi} | {v["number"] for v in d.video} | {q["number"] for q in d.warteschlangen}     # Ziele mit eigener Zeile in [von-geraet] ohne Marke klingeln
    for r in d.rufnummern:
        ki, person = ki_ziel(r["ziel"])
        if ki:
            # KI-Empfang oder Modul aus: Rückfall (Ansage, Postfach der Rückfall-Person)
            zeilen = ([f"Set(KI_RUECKFALL={d.ki_rueckfall})"] if d.ki_rueckfall else []) + (
                ["Goto(ki-empfang,s,rueckfall)"] if not d.ki
                else ([f"Set(__KI_PERSON={person})"] if person else []) + ["Goto(ki-empfang,s,1)"])
            out += [f"exten => {r['e164']},1,{zeilen[0]}", *(f" same => n,{z}" for z in zeilen[1:])]
        else:
            out.append(f"exten => {r['e164']},1," + (f"Goto(ivr-{menue_id[r['ziel']]},s,1)" if r["ziel"] in menue_id
                                                     else f"Goto(conf-{raum_id[r['ziel']]},s,1)" if r["ziel"] in raum_id
                                                     else f"Goto(von-geraet,{r['ziel']},1)" if r["ziel"] in direkt
                                                     else f"Goto(von-geraet,{r['ziel']},klingeln)"))
    if fax:     # herein: an diese Nummern weder Ansage noch Aufzeichnung, das zerstörte den Faxton
        out += ["", "; Rufnummern mit einer Faxnummer als Ziel", "[faxziel]",
                *(f"exten => {r['e164']},1,Return()" for r in d.rufnummern if r["ziel"] in fax)]
    # herein: Anrufe auf eine fremde Rufnummer zeigen vor dem Namen, für welche Nummer sie waren (z. B. „700: Name“).
    # Nicht bei der eigenen Rufnummer des Anschlusses, der einzigen Nummer eines Ziels, Fax und KI-Empfang.
    eigen = {a["abgehend"] for a in d.anschluesse if a["abgehend"]} | {
        r["e164"] for r in d.rufnummern if sum(x["ziel"] == r["ziel"] for x in d.rufnummern) == 1}
    fuer = [r["e164"] for r in d.rufnummern if r["e164"] not in eigen and r["ziel"] not in fax and not ki_ziel(r["ziel"])[0]]
    if fuer and d.fuer_nummer in ("durchwahl", "ganz"):
        out += ["", "; Anrufe von draußen auf diese Rufnummern: Name mit der Durchwahl davor", "[fuer-nummer]"]
        for e in fuer:
            davor = e[-3:] if d.fuer_nummer == "durchwahl" else e
            out += [f"exten => {e},1,ExecIf($[${{LEN(${{CALLERID(name)}})}} = 0]?Set(CALLERID(name)=${{CALLERID(num)}}))",
                    f" same => n,Set(CALLERID(name)={davor}: ${{CALLERID(name)}})",
                    *([f" same => n,Set(__FUERNR={davor}: )"] if d.buecher else []), " same => n,Return()"]
    if kinr := [r["e164"] for r in d.rufnummern if ki_ziel(r["ziel"])[0]]:
        # herein: Gespräche mit dem Assistenten werden nie aufgezeichnet, auch nicht das Durchstellen danach
        out += ["", "; Rufnummern mit dem KI-Empfang als Ziel", "[kiziel]", *(f"exten => {e},1,Return()" for e in kinr)]
    if d.warteschlangen:
        out += warteschlangen(d)
    def satz(m: dict, art: str, ext: str) -> str | None:
        datei = menue.satz_datei("menue", m["id"], art, ext)
        return f"/etc/asterisk/telrise/sounds/{datei}" if datei in m.get("satz_dateien", ()) else None
    out += menue.kontexte(
        list(d.menues), [x["nummer"] for x in [*d.anschluesse, *d.gruppen]], lambda a: aktion_anlage(a, d),
        lambda m: f"/etc/asterisk/telrise/sounds/menue-{m['id']}" if m.get("ansage") else "beep",
        vorspann=["Set(CHANNEL(language)=de)"], namen=namen(d), satz=satz)
    # Aufzeichnung an: Die Aufnahme einer Leitung (MixMonitor an ihrem Kanal) endet vor jedem Raum. Sonst zeichnete sie die
    # ganze Konferenz auf, ohne Häkchen und ohne Ansage für die anderen. Räume mit „Aufzeichnen“ zeichnet die Brücke auf.
    raum_stopp = [RAUM_EVENT, "StopMixMonitor()"] if aufnahme_modus(d) else None
    for r in d.konferenzen:
        out += konferenz.kontext({**r, "name": text(r["name"])}, hinweis=HINWEIS if raum_aufzeichnen(d, r) and hinweis_an(d) else None,
                                 vorher=raum_stopp)
    for l in d.leitungen:
        out += ["", f"[von-leitung-{l['id']}]"]
        if l["gerufen"] == "to":            # "Name" <sip:+49…@host>
            gerufen = ["TO=${PJSIP_HEADER(read,To)}", "TO=${CUT(TO,<,2)}", "TO=${CUT(TO,@,1)}", "GERUFEN=${CUT(TO,:,2)}"]
        elif l["gerufen"] == "fest":
            gerufen = ["GERUFEN=" + next((r["e164"] for r in d.rufnummern if r["leitung"] == l["id"]), "")]
        else:
            gerufen = ["GERUFEN=${EXTEN}"]
        out += [f"exten => _[+*0-9a-zA-Z]!,1,Set(LEITUNG={l['id']})", f" same => n,Set(VORWAHL={orte[l['standort']]['vorwahl']})",
                *(f" same => n,Set({g})" for g in gerufen), *([" same => n,Set(RESERVE=1)"] if l.get("reserve") else []),
                " same => n,Goto(herein,s,1)"]
    out += reserve_kontext(d)
    out += aufnahme_kontext(d)
    return "\n".join(out) + "\n"


def reserve_kontext(d: Daten) -> list[str]:
    """[reserve]: Anrufe über eine Reserveleitung (Leitung mit „Reserve“, z. B. zweiter Anbieter, auf den der
    Hauptanbieter bei Verbindungsverlust umleitet) klingeln an allen Geräten aller Anschlüsse, gleich welche Nummer
    gerufen wurde. Jeder Anschluss über Kamailio (alle Tischtelefone und Apps der Nummer); Apps mit „Nicht stören“ sind
    dort abgemeldet und bekommen weder Anruf noch Push. Der feste Kontext herein springt hierher (RESERVE=1, nach
    Anrufernummer, Aufzeichnung und WAHLOPTION). Ohne Reserveleitung gibt es den Kontext nicht (Wählplan unverändert)."""
    if not any(l.get("reserve") for l in d.leitungen) or not d.anschluesse:
        return []
    return ["", "; Reserveleitung: alle Geräte aller Anschlüsse", "[reserve]",
            "exten => s,1,NoOp(Reserveleitung ${LEITUNG})", _klingeln([a["nummer"] for a in d.anschluesse], KLINGELN),
            " same => n,Hangup()"]


def am_rand(d: Daten, l: dict) -> bool:
    """Leitung am Rand-Proxy (Standort der Art rand): Der Rand meldet sie beim Anbieter an, Asterisk schickt über
    Kamailio und den Tunnel dorthin (gekoppelt oder nicht, sonst wechselte der Weg mit dem Zustand des Tunnels)"""
    return any(s["id"] == l.get("standort") and s.get("art") == "rand" for s in d.standorte)


def am_proxy(d: Daten, l: dict) -> bool:
    """Leitung an einem Standort mit Proxy (standort.proxy=1): sie läuft über Kamailio und den Proxy am Standort.
    Nicht am Rand-Proxy, der hat eigene Regeln (am_rand)."""
    return any(s["id"] == l.get("standort") and s.get("proxy") and s.get("art", "standort") != "rand" for s in d.standorte)


def erzeugt(d: Daten, l: dict) -> bool:
    """Gibt es für die Leitung PJSIP-Abschnitte? Nicht am Standort mit Proxy, wenn sie TLS nutzt oder sich nicht anmeldet:
    Ohne Anmeldung gibt es keinen line-Parameter, an dem Asterisk eingehende Anrufe zuordnet. Nirgends über TLS ohne
    Anmeldung: Der Anbieter erreicht die Anlage dann nicht (Port 5081 ist nicht veröffentlicht)."""
    if l.get("transport") == "tls" and not l.get("anmelden", 1):
        return False
    return not (am_proxy(d, l) and (l["transport"] == "tls" or not l["anmelden"]))


RAND_RTP_TIMEOUT = 60           # s ohne RTP von einer Leitung über den Rand (gehalten zählt nicht, rtp_timeout_hold fehlt)


def ueber_rand(d: Daten, l: dict) -> bool:
    """Läuft die Leitung gerade über den Rand-Proxy? Am Rand und nicht im Ersatz (dann meldet die Zentrale sie selbst an
    und nimmt den direkten Weg über Kamailio, wie ueber_kamailio)"""
    return am_rand(d, l) and l["id"] not in d.ersatz


def ueber_kamailio(d: Daten, l: dict) -> bool:
    """Leitung nach draußen, deren Signalisierung über Kamailio (HOST_IP:5080) läuft: UDP und TCP, nicht am Standort
    mit Proxy und nicht über den Rand (beide haben ihren eigenen Weg). TLS baut Asterisk selbst auf (transport-tls)."""
    return not am_proxy(d, l) and not ueber_rand(d, l) and l["transport"] != "tls"


def direkt_anmelden(d: Daten, l: dict) -> bool:
    """Leitung am Rand mit „Mehrfachanmeldung erlaubt“: Die Zentrale meldet sie dauernd auch selbst an (direkt über
    Kamailio, HOST_IP:5080), der Anbieter ruft beide an, Kamailio nimmt die erste Kopie (route MEHRFACH). Abgehend
    weiter über den Rand."""
    return ueber_rand(d, l) and bool(l.get("mehrfach")) and bool(l["anmelden"])


def zentral_weg(host_ip: str, l: dict) -> str:
    """outbound_proxy einer Leitung über Kamailio (HOST_IP:5080 hinaus). telrise-tp: Asterisk lässt beim INVITE die
    Parameter des AOR-Contacts weg (auch transport=tcp), Kamailio erführe den Transport sonst nur bei der Anmeldung.
    telrise-px: Outbound Proxy des Anbieters (Port wie die Leitung), Kamailio schickt dorthin statt an den Server"""
    return f"sip:{host_ip}:5064;lr;telrise-ln={l['id']}" + (";telrise-tp=tcp" if l["transport"] == "tcp" else "") \
        + (f";telrise-px={l['proxy']}" if l.get("proxy") else "")


def leitungen_ohne_anmeldung(d: Daten, aufloesen) -> list[tuple[str, int]]:
    """(IPv4-Adresse, Leitung) der Leitungen über Kamailio ohne Anmeldung, für die Datei leitungen (htable lip):
    Kamailio nimmt neue Anfragen ohne line-Parameter nur von diesen Adressen an. IP-Literale direkt, sonst
    aufloesen(host) -> Liste von IPv4-Adressen (darf OSError werfen, der Aufrufer entscheidet)."""
    out = []
    for l in d.leitungen:
        # Mit Outbound Proxy auch angemeldete Leitungen: Hinter dessen Namen stehen oft mehrere Adressen, Anrufe kommen
        # dann nicht immer von der, die die Anmeldung bestätigt hat
        if (l["anmelden"] and not l.get("proxy")) or not erzeugt(d, l) or not ueber_kamailio(d, l):
            continue
        adressen = []
        for host in (l["host"], l.get("proxy")):
            try:
                adressen += [str(ipaddress.IPv4Address(host))] if host else []
            except ValueError:
                adressen += aufloesen(host)
        if l["anmelden"]:       # eine Adresse, mehrere Leitungen: ohne line-Parameter wäre sie mehrdeutig
            adressen = [a for a in adressen if not any(a == x for x, _ in out)]
        out += [(a, l["id"]) for a in sorted(set(adressen), key=lambda a: tuple(int(x) for x in a.split(".")))]
    return out


def _abschnitt(name: str, **werte) -> str:
    # Leerzeichen nach dem =, sonst läse Asterisk ein > am Anfang als Teil von =>. Ein ; begänne einen Kommentar.
    return f"[{name}]\n" + "".join(f"{k} = {str(v).replace(';', chr(92) + ';')}\n" for k, v in werte.items() if v is not None)


def pjsip(d: Daten, host_ip: str, medien_ip: str | None = None) -> str:
    """Leitungen nach draußen. kennwort ist hier Klartext oder None. UDP und TCP gehen über Kamailio (transport-leitung,
    Port 5082 nur im Docker-Netz; Kamailio nimmt sie auf HOST_IP:5080 an), TLS baut Asterisk selbst auf
    (transport-tls). Leitungen am Standort mit Proxy gehen über transport-udp aus etc-anlage/pjsip.conf zu Kamailio.
    medien_ip: Adresse im SDP der Leitungen über Kamailio (Standard host_ip; die Testanlage hat keine veröffentlichten
    Ports und nimmt die Adresse von Asterisk)."""
    out = [KOPF]
    erz = [l for l in d.leitungen if erzeugt(d, l)]
    if any(ueber_kamailio(d, l) or direkt_anmelden(d, l) for l in erz):
        # Ohne local_net gilt jedes Ziel als draußen: Via und Contact nennen HOST_IP:5080 (Kamailios Socket für die
        # Leitungen), das SDP die Adresse der veröffentlichten RTP-Ports
        out.append(_abschnitt(
            "transport-leitung", type="transport", protocol="udp", bind="0.0.0.0:5082",
            external_media_address=medien_ip or host_ip, external_signaling_address=host_ip, external_signaling_port=5080))
    # TLS immer, auch ohne Leitung dafür: Asterisk legt beim Start fest, für welche Transporte sein Resolver Namen
    # auflöst ("'TLS+IPv4' is not an available SIP transport"). Ein später per reload ergänzter Transport bekommt keine
    # Namensauflösung mehr, die Leitung schickte dann nichts hinaus ("No response received", telefon2 17.12.).
    # transport-tcp gibt es nicht mehr: TCP-Leitungen gehen über Kamailio (transport-leitung, UDP), Asterisk baut keine
    # TCP-Verbindung selbst auf. transport-leitung darf von den Leitungen abhängen: UDP kennt der Resolver vom Start
    # (transport-udp), und das Ziel ist immer Kamailio als IP-Adresse.
    # Nur für Verbindungen, die Asterisk selbst aufbaut, der Port ist nicht veröffentlicht.
    if d.video and d.video_ziel:
        # Videokonferenz-Brücke (Dienst konferenz): nur Ton, Geräte mit Bild schickt Kamailio direkt hin
        out.append(_abschnitt("videokonferenz", type="endpoint", transport="transport-udp", context="videokonferenz", disallow="all",
                              allow="g722,alaw,ulaw", aors="videokonferenz", direct_media="no", rtp_symmetric="yes",
                              dtmf_mode="rfc4733", language="de", send_pai="no", allow_transfer="no"))
        out.append(_abschnitt("videokonferenz", type="aor", contact=f"sip:{d.video_ziel}"))
    out.append(_abschnitt(
        "transport-tls", type="transport", protocol="tls", bind="0.0.0.0:5081",
        external_media_address=host_ip, external_signaling_address=host_ip,
        method="tlsv1_2", verify_server="yes", ca_list_path="/etc/ssl/certs"))
    for l in erz:
        n, transport = f"leitung-{l['id']}", f"transport-{l['transport']}"
        # Am Standort mit Proxy und am Rand geht alles über Kamailio (Port 5064, wie die Geräte); telrise-st/telrise-ln sagen
        # ihm, wohin
        # Im Ersatz (Tunnel zum Rand lange weg) ist eine Leitung am Rand eine gewöhnliche Leitung über Kamailio
        rand = ueber_rand(d, l)
        proxy = f"sip:{host_ip}:5064;lr;telrise-st={l['standort']};telrise-ln={l['id']}" if am_proxy(d, l) or rand else None
        if proxy:         # Asterisk -> Kamailio immer UDP (Port 5064); ins LAN geht der Proxy nach server_uri (transport=...)
            transport = "transport-udp"
        elif ueber_kamailio(d, l):
            # Kamailio schickt nach HOST_IP:5080 hinaus
            proxy = zentral_weg(host_ip, l)
            transport = "transport-leitung"
        auth = n if l["kennwort"] and l["benutzer"] else None
        konto = quote(l["benutzer"], safe="")
        param = "" if l["transport"] == "udp" else f";transport={l['transport']}"
        server = f"sip:{l['host']}:{l['port']}{param}"
        # TLS baut Asterisk selbst auf: Outbound Proxy des Anbieters direkt (über Kamailio steht er in zentral_weg)
        aussen = f"sip:{l['proxy']}:{l['port']}{param};lr" if l.get("proxy") and not proxy else None
        t38 = l.get("t38")
        def endpunkt(name, transport, proxy, rtp_timeout=None):
            return _abschnitt(
                name, type="endpoint", transport=transport, context=f"von-{n}", disallow="all", allow="g722,alaw,ulaw", aors=n,
                outbound_auth=auth, from_domain=l["host"], outbound_proxy=proxy or aussen,
                from_user=konto if konto and l["absender"] != "from" else None,
                send_pai="yes" if l["absender"] == "pai" else None,
                trust_id_inbound="yes", send_connected_line="no", allow_transfer="no", allow_overlap="no",
                media_encryption="sdes" if l["transport"] == "tls" else None,
                direct_media="no", rtp_symmetric="yes", force_rport="yes", rewrite_contact="yes", dtmf_mode="rfc4733", language="de",
                # Fax mit T.38 (je Leitung, ab Werk an); kann die Gegenseite es nicht: G.711 (Option f in fax-empfang/fax-senden)
                t38_udptl="yes" if t38 else None, t38_udptl_ec="redundancy" if t38 else None,
                t38_udptl_maxdatagram=400 if t38 else None,
                # über Kamailio darf nur Kamailio (sendet von HOST_IP, wie der Endpunkt kamailio) die Leitung ansprechen: Wer
                # das line-Kürzel kennt und Asterisk erreicht, kommt sonst als Leitung in deren Kontext
                deny="0.0.0.0/0.0.0.0" if proxy else None, permit=f"{host_ip}/255.255.255.255" if proxy else None,
                rtp_timeout=rtp_timeout)
        # Am Rand: Stirbt der Tunnel im Gespräch, schickt niemand der Zentrale ein BYE (der Rand beendet nur seine Seite).
        # Ohne Ton von der Leitung legt Asterisk nach RAND_RTP_TIMEOUT auf, das Gerät innen bekommt dann sein BYE.
        out.append(f"; {text(l['name'])}\n" + endpunkt(n, transport, proxy, RAND_RTP_TIMEOUT if rand else None))
        if direkt_anmelden(d, l):
            # Mehrfachanmeldung am Rand: zweiter Weg hinaus direkt über Kamailio (die Zentrale ist dort ohnehin angemeldet).
            # [raus] und [notruf] nehmen ihn, wenn der Weg über den Rand scheitert (L_DIREKT), bevor telrise den
            # Tunnelausfall bemerkt (bis TUNNEL_GESUND)
            out.append(endpunkt(f"{n}-direkt", "transport-leitung", zentral_weg(host_ip, l)))
        # Nachfragen (OPTIONS) nur ohne Anmeldung: Manche Provider antworten nicht, die Leitung gälte dann als tot
        # Am Rand fragt der Rand selbst nach (Asterisk erreicht den Anbieter nicht)
        out.append(_abschnitt(n, type="aor", contact=server, qualify_frequency=None if l["anmelden"] or rand else 60))
        if not proxy:     # TLS: an der Adresse erkannt
            out.append(_abschnitt(n, type="identify", endpoint=n, match=",".join(h for h in (l["host"], l.get("proxy")) if h)))
        elif not am_proxy(d, l):
            # Am Rand nennt Kamailio die Leitung immer in X-Telrise-Amt-Leitung (der Rand erkennt sie an seiner Anmeldung)
            # Anfragen ohne line-Parameter: Kamailio nennt die Leitung, ohne Anmeldung nur von ihren Adressen (Datei
            # leitungen), mit Anmeldung nur von der Adresse, die die Anmeldung bestätigt hat (wie früher match=host)
            out.append(_abschnitt(n, type="identify", endpoint=n, match_header=f"X-Telrise-Amt-Leitung: {l['id']}"))
        if auth:
            out.append(_abschnitt(n, type="auth", auth_type="userpass", username=l["benutzer"], password=l["kennwort"]))
        # Am Rand meldet der Rand an (uac_reg), nicht Asterisk; mit Mehrfachanmeldung zusätzlich die Zentrale direkt
        if l["anmelden"] and not d.passiv and (not rand or direkt_anmelden(d, l)):
            r_transport, r_proxy = ("transport-leitung", zentral_weg(host_ip, l)) if rand else (transport, proxy)
            # Asterisk gäbe sonst nach 10 Versuchen für immer auf, nach einer Ablehnung sofort. Mit fatal_retry_interval
            # versucht es auch nach 401 weiter, auth_rejection_permanent macht daraus die lange Pause (zustand()).
            out.append(_abschnitt(
                n, type="registration", transport=r_transport, outbound_auth=auth, server_uri=server, outbound_proxy=r_proxy or aussen,
                client_uri=f"sip:{konto}@{l['host']}", contact_user=konto, line="yes", endpoint=n, expiration=120,
                max_random_initial_delay=1,       # sonst wartet Asterisk nach Start und Änderung bis zu 10 s
                retry_interval=pausen(l)[0], forbidden_retry_interval=pausen(l)[1], fatal_retry_interval=pausen(l)[1], max_retries=1000000,
                auth_rejection_permanent="yes"))
    return "\n".join(out)
