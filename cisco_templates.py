"""Telefonvorlagen (Templates) für Cisco-Telefone (nur ANLAGE=asterisk): gemeinsame Einstellungen mehrerer Telefone.

Eine Telefonvorlage hält alles, was mehrere Telefone eines Modells gemeinsam haben: Werte der Telefondatei (als
phonecfg-Regeln gegenüber der mitgelieferten Vorlage), Sprache und Firmware. Am Gerät bleiben MAC, Nummern, Name,
Kennwort und einzelne Abweichungen. Reihenfolge: Vorlage -> Telefonvorlage -> Abweichungen des Geräts
(cisco_geraete.telefondatei).

Dokument `cisco`: templates = [{id, name, modell, sprache, firmware, tasten, softkeys, standard, regeln}]; sprache/firmware
leer = wie für alle Telefone eingestellt. tasten/softkeys (nur 88xx) = id der Leitungs- bzw. Bedienungsvorlage, leer =
dessen Standard; eine Zuordnung am einzelnen Telefon (cisco_tasten.py, cisco_softkeys.py) geht vor. Zuordnung am Gerät: cisco["template"] = id.
"""
from __future__ import annotations

import copy
import re
import threading
import uuid

from flask import jsonify, request

import cisco_geraete
import cisco_web
import phonecfg
from cisco_web import AppError

MODELL_NAME = {"8845": "Cisco 88xx", "6901": "Cisco 69xx", "7965": "Cisco 79x2/79x5", "8945": "Cisco 8945", "9971": "Cisco 9951/9971", "ata": "ATA 19x", "webexboard": "WebexBoard"}
SETS = {"tasten": "Leitungsvorlage", "softkeys": "Bedienungsvorlage"}
_KENN = "cmeid"                   # Merkmal der Elemente in uebertragen(), nie in einer Datei

# Was zum einzelnen Gerät gehört oder die Anlage selbst einsetzt
_LEITUNG = "device/sipProfile/sipLines/line"
_FEST_LEITUNG = {"featureID", "featureLabel", "speedDialNumber", "proxy", "port", "name", "displayName", "authName",
                 "authPassword", "sharedLine"}
_FEST = {"device/fullConfig", "device/deviceProtocol", "device/devicePool/callManagerGroup",
         "device/sipProfile/sipProxies", "device/sipProfile/phoneLabel", "device/loadInformation",
         "device/versionStamp", "device/userLocale", "device/transportLayerProtocol"} \
    | {f"{_LEITUNG}/{x}" for x in _FEST_LEITUNG}


def gesperrt(regel: dict) -> bool:
    """Gehört der Ort der Regel zum einzelnen Gerät (oder zur Anlage)?"""
    pfad = regel["path"]
    ort = re.sub(r"\[\d+\]", "", pfad)
    if ort in ("device", "device/sipProfile/sipLines", _LEITUNG):
        return True
    m = re.search(r"/sipLines\[\d+\]/line\[(\d+)\]", pfad)
    if m and m.group(1) != "1":
        return True
    if any(ort == f or ort.startswith(f + "/") for f in _FEST):
        return True
    return regel["op"] != "attr" and any(f.startswith(ort + "/") for f in _FEST)     # ganzer Zweig darüber


def ohne_feste(text: str) -> str:
    """Telefondatei ohne die Teile des einzelnen Geräts (für den Editor)"""
    root = phonecfg.parse(text)

    def gehen(el, ort):
        n = 0
        for ch in list(el):
            o = f"{ort}/{ch.tag}"
            n += o == _LEITUNG
            if o in _FEST or (o == _LEITUNG and n > 1):
                el.remove(ch)
            else:
                gehen(ch, o)
    gehen(root, root.tag)
    return phonecfg.serialize(root, True)


def typen(modell: str) -> tuple[str, ...]:
    return cisco_geraete.REIHEN.get(modell, (modell,))


def sprachen(doc: dict) -> dict[str, str]:
    """{code: Name} der Sprachen, die ein Telefon laden kann"""
    return {cisco_geraete.SPRACHE_STANDARD: "German_Germany", **cisco_geraete.SPRACHE_EINGEBAUT,
            **{s["code"]: s["name"] for s in doc.get("sprachen", [])}}


def umgebung(doc: dict, ordner) -> dict[str, dict]:
    """Telefonvorlagen für cisco_geraete.dateien(); Firmware und Sprache nur, wenn sie noch da sind"""
    da = sprachen(doc)
    aus = {}
    for t in doc.get("templates", []):
        load, code = t.get("firmware") or "", t.get("sprache") or ""
        ok = bool(load) and (ordner / f"{load}.loads").is_file()
        aus[t["id"]] = {"name": t["name"], "modell": t["modell"], "regeln": t.get("regeln") or [],
                        "firmware": load if ok else None,
                        "typen": cisco_web.firmware_typen(load + ".loads") if ok else (),
                        "sprache": cisco_geraete.sprache(code, da) if code in da else None}
    return aus


def waehlen(doc: dict, cisco: dict, modell: str, alt: dict | None) -> str:
    """Telefonvorlage eines Geräts: die angegebene ("" = keine), sonst die bisherige, sonst der Standard des Modells"""
    passend = {t["id"]: t for t in doc.get("templates", []) if t["modell"] == modell}
    if cisco.get("template") is not None:
        tid = str(cisco["template"])
        if tid and tid not in passend:
            raise AppError("Diese Telefonvorlage gibt es für das Modell nicht.")
        return tid
    if alt and alt.get("modell") == modell:
        return alt.get("template") if alt.get("template") in passend else ""
    return next((i for i, t in passend.items() if t.get("standard")), "")


def _relativ(el, schritte, anlegen: bool):
    pfad = "/".join(["x"] + [f"{t}[{n}]" for t, n in schritte])
    return phonecfg._find(el, pfad, create=anlegen)


def uebertragen(rein: str, alt: list, neu: list, eigene: list) -> list:
    """Abweichungen eines Geräts auf eine andere (oder geänderte) Telefonvorlage übertragen.

    Die Pfade zählen Geschwister. Entfernt die Telefonvorlage selbst ein Element, rücken die folgenden nach; deshalb werden
    die Elemente der Vorlage `rein` gekennzeichnet und über die Kennung wiedergefunden. Was die Telefonvorlage jetzt schon
    ergibt, fällt weg."""
    a = phonecfg.parse(rein)
    for i, el in enumerate(a.iter()):
        el.set(_KENN, str(i))
    b = copy.deepcopy(a)
    phonecfg.apply_rules(a, alt)
    phonecfg.apply_rules(b, neu)

    def in_b(kennung):
        return next((e for e in b.iter() if e.get(_KENN) == kennung), None)

    for r in eigene:
        # nächster Vorfahr (oder das Element selbst), den es schon in der Vorlage gibt
        schritte, anker, rest = phonecfg._steps(r["path"]), a, phonecfg._steps(r["path"])
        for i in range(len(schritte), 0, -1):
            el = _relativ(a, schritte[:i], False)
            if el is not None and el.get(_KENN):
                anker, rest = el, schritte[i:]
                break
        phonecfg.apply_rules(a, [r])
        ziel = in_b(anker.get(_KENN))
        if r["op"] == "del":
            el = ziel if not rest else (_relativ(ziel, rest, False) if ziel is not None else None)
            eltern = next((e for e in b.iter() if el is not None and any(k is el for k in e)), None)
            if eltern is not None:
                eltern.remove(el)
            continue
        if ziel is None and not rest and r["op"] == "set":     # nur das Blatt hat die Telefonvorlage entfernt
            el = _relativ(a, schritte[:-1], False)
            ziel = in_b(el.get(_KENN)) if el is not None and el.get(_KENN) else None
            rest = [(schritte[-1][0], 1)]
        if ziel is None:
            continue
        el = _relativ(ziel, rest, True) if rest else ziel
        if r["op"] == "set":
            el.text = r["text"]
        else:
            name = r["name"].replace(":", phonecfg.NS_MARK)
            if r["value"] is None:
                el.attrib.pop(name, None)
            else:
                el.set(name, r["value"])
    for el in b.iter():
        el.attrib.pop(_KENN, None)
    basis = phonecfg.parse(rein)
    phonecfg.apply_rules(basis, neu)
    return [r for r in phonecfg.diff(basis, b) if not cisco_geraete.ohne_stand(r)]


def register(app, ctx) -> None:
    db, sperre, dateien_neu = ctx["db"], ctx["sperre"], ctx["dateien_neu"]
    vorgang = threading.Lock()              # eine Änderung der Telefonvorlagen zur Zeit (nie innerhalb von `sperre`)

    def doc() -> dict:
        return db.get("cisco", {})

    def alle() -> list[dict]:
        return doc().get("templates", [])

    def eins(tid: str) -> dict:
        t = next((t for t in alle() if t["id"] == tid), None)
        if t is None:
            raise AppError("Diese Telefonvorlage gibt es nicht mehr.")
        return t

    def geraete() -> dict:
        return {n: g for n, g in ctx["mobil"]()["mobiles"]().items() if g.get("cisco")}

    def telefone(tid: str) -> list[str]:
        return sorted(n for n, g in geraete().items() if g["cisco"].get("template") == tid)

    def neustart(namen) -> None:
        namen = sorted(set(namen))
        if namen and cisco_web.ASYNC:
            threading.Thread(target=ctx["neustarten"], args=(namen,), daemon=True, name="cisco-neustart").start()
        elif namen:
            ctx["neustarten"](namen)

    def fassungen(m: dict, template=True, regeln=False) -> dict[str, dict]:
        """{gerätename: Telefondatei}; template=False: ohne die Werte der Telefonvorlage (Sprache und Firmware bleiben)"""
        u = ctx["umgebung"](regeln=regeln)
        if not template:
            u["templates"] = {i: {**t, "regeln": []} for i, t in u["templates"].items()}
        return {d["geraet"]: d for d in cisco_geraete.dateien(m, ctx["anzeige_fn"](), u)}

    def stand(m: dict) -> dict[str, list]:
        """{gerätename: Regeln der Telefonvorlage für dieses Gerät}"""
        t = {x["id"]: x for x in alle()}
        aus = {}
        for n, g in m.items():
            x = t.get(g["cisco"].get("template")) or {}
            passt = x.get("modell") == g["cisco"]["modell"]
            aus[n] = cisco_geraete.auf_leitungen(x.get("regeln") or [] if passt else [],
                                                 len(g["cisco"].get("leitungen") or [1]))
        return aus

    def anpassungen_setzen(neu: dict[str, list]) -> None:
        with sperre:
            x = doc()
            anp = x.get("anpassungen", {})
            for datei, regeln in neu.items():
                if regeln:
                    anp[datei] = regeln
                else:
                    anp.pop(datei, None)
            x["anpassungen"] = anp
            db.put("cisco", x)

    def angleichen(vorher: dict[str, list]) -> None:
        """Abweichungen der Geräte, deren Telefonvorlage sich geändert hat, auf die jetzige Telefonvorlage beziehen"""
        m = geraete()
        jetzt, anp, rein, neu = stand(m), doc().get("anpassungen", {}), None, {}
        for n in m:
            if n not in vorher or vorher[n] == jetzt[n]:
                continue
            rein = rein or fassungen(m, template=False)
            datei = rein[n]["datei"]
            if anp.get(datei):
                neu[datei] = uebertragen(rein[n]["text"], vorher[n], jetzt[n], anp[datei])
        if neu:
            anpassungen_setzen(neu)

    def zuordnen(namen, tid: str) -> None:
        for n in namen:
            def aendern(e: dict, alle_g: dict) -> None:
                c = e.get("cisco")
                if not c:
                    raise AppError(f"{n} ist kein Cisco-Telefon.")
                if tid and eins(tid)["modell"] != c["modell"]:
                    raise AppError(f"{n}: Die Telefonvorlage passt nicht zum Modell.")
                if tid:
                    c["template"] = tid
                else:
                    c.pop("template", None)
            ctx["mobil"]()["aendern"](n, aendern)

    def eigene_sets_weg(namen, felder) -> None:
        """Zuordnungen an den Telefonen selbst entfernen, damit die aus der Telefonvorlage gelten"""
        m = geraete()
        with sperre:
            x = doc()
            weg = [x.get(f"{f}_geraete", {}).pop(m[n]["cisco"]["mac"], None) for f in felder for n in namen]
            if any(weg):
                db.put("cisco", x)

    def attrappe(modell: str, tid: str = "") -> dict:
        return {"Template": {"number": "100", "password": "-", "cisco": {
            "modell": modell, "mac": "000000000000", "port": 1, "template": tid, "leitungen": [{"nummer": "100"}]}}}

    def name_pruefen(wert, modell: str, tid: str = "") -> str:
        name = " ".join(str(wert or "").split())
        if not 1 <= len(name) <= 40:
            raise AppError("Name: 1 bis 40 Zeichen.")
        if any(t["name"].lower() == name.lower() and t["id"] != tid for t in alle()):
            raise AppError("Eine Telefonvorlage mit diesem Namen gibt es schon.")
        return name

    def speichern(t: dict) -> None:
        with sperre:
            x = doc()
            liste = [y for y in x.get("templates", []) if y["id"] != t["id"]] + [t]
            if t.get("standard"):                           # höchstens einer je Modell
                for y in liste:
                    if y["id"] != t["id"] and y["modell"] == t["modell"]:
                        y["standard"] = False
            x["templates"] = sorted(liste, key=lambda y: (y["modell"], y["name"].lower()))
            db.put("cisco", x)

    def firmwaren(modell: str) -> list[str]:
        aus = []
        try:
            for p in cisco_web.cisco_dir().glob("*.loads"):
                if p.is_file() and set(cisco_web.firmware_typen(p.name)) & set(typen(modell)):
                    aus.append(p.name[:-len(".loads")])
        except OSError:
            pass
        return sorted(aus)

    def kurz(t: dict, m: dict) -> dict:
        return {"id": t["id"], "name": t["name"], "modell": t["modell"], "modell_name": MODELL_NAME[t["modell"]],
                "sprache": t.get("sprache", ""), "firmware": t.get("firmware", ""), "standard": bool(t.get("standard")),
                **{f: t.get(f, "") for f in SETS},
                "telefone": sorted(n for n, g in m.items() if g["cisco"].get("template") == t["id"]),
                "regeln": [phonecfg.describe(r) for r in t.get("regeln") or []]}

    def uebersicht() -> dict:
        m, x = geraete(), doc()
        return {"templates": [kurz(t, m) for t in x.get("templates", [])],
                "modelle": MODELL_NAME,
                **{f: [{"id": y["id"], "name": y["name"], "standard": bool(y.get("standard"))} for y in x.get(f, [])] for f in SETS},
                "geraete": [{"name": n, "nummer": str(g["number"]), "modell": g["cisco"]["modell"],
                             "template": g["cisco"].get("template", "")} for n, g in sorted(m.items())],
                "firmwaren": {k: firmwaren(k) for k in MODELL_NAME},
                "sprachen": [{"code": c, "name": n.replace("_", " ")} for c, n in sprachen(x).items()]}

    @app.get("/api/cisco/templates")
    def cisco_templates():
        return jsonify(ok=True, **uebersicht())

    @app.post("/api/cisco/templates")
    def cisco_template_neu():
        """{name, modell | aus: Gerätename, standard}: leere Telefonvorlage oder eine aus der Konfiguration eines Telefons"""
        d = request.get_json(force=True) or {}
        with vorgang:
            m, aus = geraete(), str(d.get("aus") or "")
            t = {"id": uuid.uuid4().hex[:8], "sprache": "", "firmware": "", "standard": bool(d.get("standard")),
                 "regeln": []}
            if aus:
                if aus not in m:
                    raise AppError("Dieses Cisco-Telefon gibt es nicht.")
                t["modell"] = m[aus]["cisco"]["modell"]
                eines = {aus: m[aus]}
                fertig = fassungen(eines, regeln=True)[aus]
                rein = fassungen(eines, template=False)[aus]["text"]
                regeln = phonecfg.diff(phonecfg.parse(rein), phonecfg.parse(fertig["text"]))
                t["regeln"] = [r for r in regeln if not gesperrt(r)]
                bisher = next((y for y in alle() if y["id"] == m[aus]["cisco"].get("template")), None)
                if bisher:
                    t["sprache"], t["firmware"] = bisher.get("sprache", ""), bisher.get("firmware", "")
                    t.update({f: bisher[f] for f in SETS if bisher.get(f)})
                t.update(eigen := {f: i for f in SETS if t["modell"] == "8845"
                                   and (i := doc().get(f"{f}_geraete", {}).get(m[aus]["cisco"]["mac"]))
                                   and any(y["id"] == i for y in doc().get(f, []))})
            else:
                t["modell"] = str(d.get("modell") or "")
                if t["modell"] not in MODELL_NAME:
                    raise AppError("Modell: " + ", ".join(MODELL_NAME) + ".")
            t["name"] = name_pruefen(d.get("name"), t["modell"])
            speichern(t)
            if aus:
                zuordnen([aus], t["id"])
                eigene_sets_weg([aus], eigen)               # stehen jetzt in der Telefonvorlage
                basis = fassungen({aus: geraete()[aus]})[aus]["text"]       # das Telefon behält genau seine Datei
                rest = phonecfg.diff(phonecfg.parse(basis), phonecfg.parse(fertig["text"]))
                anpassungen_setzen({fertig["datei"]: [r for r in rest if not cisco_geraete.ohne_stand(r)]})
                dateien_neu()
        print(f"Cisco: Telefonvorlage „{t['name']}“ angelegt ({len(t['regeln'])} Werte)", flush=True)
        return jsonify(ok=True, id=t["id"], **uebersicht())

    @app.get("/api/cisco/templates/<tid>")
    def cisco_template_lesen(tid):
        t, a = eins(tid), attrappe(eins(tid)["modell"], tid)
        return jsonify(ok=True, **kurz(t, geraete()), gesperrt=sorted(_FEST),
                       text=ohne_feste(fassungen(a)["Template"]["text"]),
                       original=ohne_feste(fassungen(a, template=False)["Template"]["text"]))

    @app.put("/api/cisco/templates/<tid>")
    def cisco_template_speichern(tid):
        """Nur mitgegebene Felder ändern sich: name, sprache, firmware, standard, tasten, softkeys, telefone, text;
        neustart: ja/nein"""
        d = request.get_json(force=True) or {}
        with vorgang:
            t = dict(eins(tid))
            m = geraete()
            vorher, betroffen = stand(m), set(telefone(tid))
            if "name" in d:
                t["name"] = name_pruefen(d["name"], t["modell"], tid)
            if "standard" in d:
                t["standard"] = bool(d["standard"])
            if "sprache" in d:
                t["sprache"] = str(d["sprache"] or "")
                if t["sprache"] and t["sprache"] not in sprachen(doc()):
                    raise AppError("Diese Sprache ist nicht installiert.")
            if "firmware" in d:
                t["firmware"] = str(d["firmware"] or "")
                if t["firmware"] and t["firmware"] not in firmwaren(t["modell"]):
                    raise AppError("Diese Firmware gibt es für das Modell nicht.")
            anders = []
            for f, was in SETS.items():
                if f not in d:
                    continue
                wahl = str(d[f] or "")
                if wahl and t["modell"] != "8845":
                    raise AppError(f"{was}: nur für Cisco 88xx.")
                if wahl and not any(y["id"] == wahl for y in doc().get(f, [])):
                    raise AppError(f"{was}: gibt es nicht mehr.")
                if wahl and wahl != t.get(f, ""):
                    anders.append(f)
                t[f] = wahl
            if d.get("text") is not None:
                orig = ohne_feste(fassungen(attrappe(t["modell"], tid), template=False)["Template"]["text"])
                try:
                    regeln = [r for r in phonecfg.diff(phonecfg.parse(orig), phonecfg.parse(str(d["text"])))
                              if not cisco_geraete.ohne_stand(r)]
                    fest = next((r for r in regeln if gesperrt(r)), None)
                    if fest:
                        raise AppError("Gehört zum einzelnen Gerät, nicht in die Telefonvorlage: "
                                       + re.sub(r"\[\d+\]", "", fest["path"]).removeprefix("device/"))
                    phonecfg.patch(orig, regeln)
                except phonecfg.CfgError as e:
                    raise AppError(str(e)) from None
                t["regeln"] = regeln
            soll = None
            if "telefone" in d:
                if not isinstance(d["telefone"], list):
                    raise AppError("Telefone fehlen.")
                soll = {str(n) for n in d["telefone"]}
                for n in soll:
                    if n not in m or m[n]["cisco"]["modell"] != t["modell"]:
                        raise AppError(f"{n}: Die Telefonvorlage passt nicht zu diesem Gerät.")
            speichern(t)
            if soll is not None:
                zuordnen(sorted(soll - betroffen), tid)
                zuordnen(sorted(betroffen - soll), "")
                eigene_sets_weg(soll - betroffen, [f for f in SETS if t.get(f)])
                betroffen |= soll
            if anders:                                      # neu gewählt: gilt an allen Telefonen der Telefonvorlage
                eigene_sets_weg(telefone(tid), anders)
            angleichen(vorher)
            dateien_neu()
        if d.get("neustart"):
            neustart(betroffen)
        print(f"Cisco: Telefonvorlage „{t['name']}“ gespeichert ({len(t['regeln'])} Werte, "
              f"{len(telefone(tid))} Telefone)", flush=True)
        return jsonify(ok=True, **uebersicht())

    @app.delete("/api/cisco/templates/<tid>")
    def cisco_template_weg(tid):
        with vorgang:
            t, benutzt = eins(tid), telefone(tid)
            if benutzt:
                raise AppError("Wird noch benutzt: " + ", ".join(benutzt) + ".")
            with sperre:
                x = doc()
                x["templates"] = [y for y in x.get("templates", []) if y["id"] != tid]
                db.put("cisco", x)
        print(f"Cisco: Telefonvorlage „{t['name']}“ gelöscht", flush=True)
        return jsonify(ok=True, **uebersicht())

    @app.put("/api/cisco/template/<name>")
    def cisco_template_zuordnen(name):
        """{template: id oder "", neustart}: Telefonvorlage eines Telefons"""
        d = request.get_json(force=True) or {}
        tid = str(d.get("template") or "")
        with vorgang:
            if tid:
                eins(tid)
            m = geraete()
            if name not in m:
                raise AppError("Dieses Cisco-Telefon gibt es nicht.")
            vorher = stand(m)
            zuordnen([name], tid)
            if tid:
                eigene_sets_weg([name], [f for f in SETS if eins(tid).get(f)])
            angleichen(vorher)
            dateien_neu()
        if d.get("neustart"):
            neustart([name])
        return jsonify(ok=True)
