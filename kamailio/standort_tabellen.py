"""Standort-Proxy: Werte für die htable notruf aus notruf.json, Abschnitt "notbetrieb" (Anrufe hinaus und herein über die
Leitungen vor Ort, solange die Zentrale nicht erreichbar ist). entrypoint.sh schreibt sie mit dem Notrufweg nach /run.

Schlüssel (lid = ID der Leitung, nr = Anschluss):
  ll               IDs der Leitungen, mit Komma getrennt
  lz:<lid>         host|port|transport|format|absender (from, pai, ppi, konto)|fern (1 oder leer)|Outbound Proxy
                   fern: Leitung mit Mehrfachanmeldung direkt beim Anbieter im Internet, der Proxy meldet sie selbst an
  fk:<Kürzel> fi:<lid>  Kürzel im Contact dieser Anmeldung -> Leitung und umgekehrt
  lb:<lid> lk:<lid>  Benutzer und Kennwort des Kontos
  in:<nr>          interne Nummer der Anlage (geht nie nach draußen)
  gz:<nr>          Gruppe -> Mitglieder, mit Komma getrennt
  al:<nr> as:<nr>  Leitung und Absender (Schreibweise der Leitung); fehlt: nicht nach draußen
  av:<nr> au:<nr> ar:<nr>  Ortsvorwahl, Ausland/0900/118xx frei, Wahlberechtigung (intern, national, mobil, intl)
  rf:<lid>         Ziele jedes Anrufs dieser Leitung (nur eine Rufnummer oder „nur der Kontoname“)
  rz:<lid>:<gerufen>  Ziele der gerufenen Nummer, in jeder üblichen Schreibweise
  ez:<+49…>        eigene Rufnummer -> Ziele (bleibt im Haus, wenn dort ein Gerät angemeldet ist)
  amt              1 = Amtsholung
Fehlt der Abschnitt (ältere Zentrale), bleibt es bei internen Anrufen und Notruf. Kennwörter nie ins Protokoll."""
import re

from rand_tabellen import ANSCHLUSS_RE, E164_RE, FORMATE, HOST_RE, VORWAHL_RE, format_nummer, schreibweisen

RECHTE = ("intern", "national", "mobil", "intl")
ABSENDER = ("from", "pai", "ppi", "konto")


def _leitungen(liste) -> list[dict]:
    out = []
    for l in liste if isinstance(liste, list) else []:
        try:
            lid, port = int(l["id"]), int(l["port"])
            host, tp, ben, kw = str(l["host"]), str(l["transport"]), str(l["benutzer"] or ""), str(l.get("kennwort") or "")
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if (HOST_RE.fullmatch(host) and tp in ("udp", "tcp") and 0 < port < 65536 and 0 < lid < 10 ** 9 and ben
                and not any(c in ben + kw for c in "\r\n\0")):
            fern, ziel, kuerzel = l.get("fern") is True, str(l.get("ziel") or ""), str(l.get("kuerzel") or "")
            if fern and (not re.fullmatch(r"[0-9a-f]{16}", kuerzel) or (ziel and not HOST_RE.fullmatch(ziel))):
                continue
            out.append({"fern": fern, "ziel": ziel, "kuerzel": kuerzel, "id": lid, "host": host, "port": port, "transport": tp, "benutzer": ben, "kennwort": kw,
                        "format": l.get("format") if l.get("format") in FORMATE else "e164",
                        "absender": l.get("absender") if l.get("absender") in ABSENDER else "from",
                        "gerufen": str(l.get("gerufen") or ""),
                        "nummern": [n for n in l.get("nummern") or [] if isinstance(n, str) and E164_RE.fullmatch(n)]})
    return out


def _ziele(liste) -> str:
    return ",".join(dict.fromkeys(z for z in (liste if isinstance(liste, list) else [])
                                  if isinstance(z, str) and ANSCHLUSS_RE.fullmatch(z)))


def werte(nb) -> dict[str, str]:
    if not isinstance(nb, dict):
        return {}
    out: dict[str, str] = {}
    for n in nb.get("intern") or []:
        if isinstance(n, str) and re.fullmatch(r"[0-9]{1,8}", n):
            out[f"in:{n}"] = "1"
    for g in nb.get("gruppen") or []:
        if isinstance(g, dict) and ANSCHLUSS_RE.fullmatch(str(g.get("nummer") or "")) and (z := _ziele(g.get("ziele"))):
            out[f"gz:{g['nummer']}"] = z
    if nb.get("amt") is True:
        out["amt"] = "1"
    ls = _leitungen(nb.get("leitungen"))
    if not ls:
        return out
    nach_id = {l["id"]: l for l in ls}
    out["ll"] = ",".join(str(i) for i in nach_id)
    for l in ls:
        out[f"lz:{l['id']}"] = f"{l['host']}|{l['port']}|{l['transport']}|{l['format']}|{l['absender']}" + (f"|1|{l['ziel']}" if l["fern"] else "")
        if l["fern"]:
            out[f"fk:{l['kuerzel']}"], out[f"fi:{l['id']}"] = str(l["id"]), l["kuerzel"]
        out[f"lb:{l['id']}"], out[f"lk:{l['id']}"] = l["benutzer"], l["kennwort"]
    for a in nb.get("anschluesse") or []:
        if not isinstance(a, dict) or not ANSCHLUSS_RE.fullmatch(str(a.get("nummer") or "")):
            continue
        nr, l = a["nummer"], nach_id.get(a.get("leitung"))
        if VORWAHL_RE.fullmatch(str(a.get("vorwahl") or "")):
            out[f"av:{nr}"] = str(a["vorwahl"])
        if l is None or not E164_RE.fullmatch(str(a.get("absender") or "")):
            continue
        out[f"al:{nr}"], out[f"as:{nr}"] = str(l["id"]), format_nummer(l["format"], a["absender"])
        if a.get("ausland") in (1, True):
            out[f"au:{nr}"] = "1"
        if a.get("recht"):          # unbekannte Stufe (neuere Zentrale): lieber sperren
            out[f"ar:{nr}"] = a["recht"] if a["recht"] in RECHTE else "intern"
    ziele = {r["nummer"]: z for r in nb.get("rufnummern") or []
             if isinstance(r, dict) and E164_RE.fullmatch(str(r.get("nummer") or "")) and (z := _ziele(r.get("ziele")))}
    for nr, z in ziele.items():
        out[f"ez:{nr}"] = z
    for l in ls:
        for nr in l["nummern"]:
            for w in schreibweisen(nr) if nr in ziele else ():
                out.setdefault(f"rz:{l['id']}:{w}", ziele[nr])
        if l["nummern"] and (l["gerufen"] == "fest" or len(l["nummern"]) == 1) and l["nummern"][0] in ziele:
            out[f"rf:{l['id']}"] = ziele[l["nummern"][0]]
    return out
