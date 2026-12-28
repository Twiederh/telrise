"""Vorlage für ein Plugin: zählt Anrufe der gewählten Anschlüsse, zeigt sie im eigenen Tab und am Cisco-Telefon.

Jeder Baustein kommt einmal vor. Was du nicht brauchst, weglassen. Beschreibung: docs/plugins.md
"""
from flask import jsonify, request


def start(p):
    zaehler: dict[str, int] = {}

    # 1. Einstellungen: ein JSON-Dokument, das nur diesem Plugin gehört
    def gewaehlt() -> list[str]:
        return p.lesen().get("anschluesse", [])

    # 2. Ereignisse von Asterisk (AMI). Hier: UserEvent AnlageNr, mit dem der Wählplan den Anschluss eines Kanals nennt.
    #    Schnell bleiben, Langsames mit p.faden(f, …) auslagern.
    def ereignis(e: dict) -> None:
        if e.get("Event") == "UserEvent" and e.get("UserEvent") == "AnlageNr" and e.get("Nummer") in gewaehlt():
            zaehler[e["Nummer"]] = zaehler.get(e["Nummer"], 0) + 1
    p.ereignis(ereignis)

    # 3. Schnittstelle für die eigene Oberfläche: /api/plugin/vorlage/…
    @p.route("/")
    def lesen():
        return jsonify(ok=True, gewaehlt=gewaehlt(), zaehler=zaehler, anschluesse=p.anschluesse())

    @p.route("/", ["PUT"])
    def schreiben():
        nummern = (request.get_json(silent=True) or {}).get("anschluesse")
        da = {a["nummer"] for a in p.anschluesse()}
        if not isinstance(nummern, list) or not all(isinstance(n, str) and n in da for n in nummern):
            raise ValueError("Bitte vorhandene Anschlüsse wählen.")        # wird zu {ok: false, error: …}
        p.schreiben({"anschluesse": nummern})
        return lesen()

    # 4. Seite am Cisco-Telefon: http://<Server>:6970/ipphone/vorlage/stand, dazu ein Eintrag unter „Dienste“
    @p.telefonseite("/stand")
    def stand():
        import vvm
        from sprachen import am_telefon as AT
        text = "\n".join(f"{n}: {zaehler.get(n, 0)}" for n in p.telefon_nummern())
        return vvm.xml_resp(vvm.xml_text(AT("Anrufe"), "", text, [(AT("Schließen"), vvm.EXIT)]))
    p.telefonmenue(lambda ip: ("Anrufe", request.host_url + "ipphone/vorlage/stand", False))

    # 5. Regelmäßiges und Aufräumen
    p.takt(3600, lambda: p.log(f"{sum(zaehler.values())} Anrufe gezählt"))
    p.ende(lambda: p.log("ausgeschaltet"))
