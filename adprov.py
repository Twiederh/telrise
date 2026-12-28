"""
adprov.py - Benutzer aus dem AD automatisch einrichten (nur ohne CME): Anschluss, Telrise Softphone, Mail mit QR-Code

Läuft am Ende des Abgleichs (adsync.Abgleich) für die Mitglieder einer AD-Gruppe (prov_gruppe im Dokument „anmeldung-ad“).
Wer dran war, trägt users[…]["prov"] = {"ts", "nummer", "mail", "versuche"} und kommt nicht noch einmal an die Reihe, auch wenn
der Administrator Anschluss oder App später löscht. Eine neu gewählte Gruppe wirkt erst nach einer übernommenen Vorschau.
"""

from __future__ import annotations

import re
import time

import kurznummer
import portal
import waehlplan
from nachrichten import list_messages

MASSE = 20                              # mehr auf einmal nur über die Vorschau
VERSUCHE = 5                            # so oft verschickt der Abgleich eine gescheiterte Mail neu


def _ist_app(g: dict) -> bool:
    return g.get("art", "app") == "app"


class Provisionierung:
    def __init__(self, app, an, einstellungen):
        self.app, self.an, self.e = app, an, einstellungen

    def standort(self, wunsch: str, d) -> dict | None:
        orte = [s for s in d.standorte if s["art"] != "rand"]
        return next((s for s in orte if str(s["id"]) == str(wunsch)), orte[0] if orte else None)

    def planen(self, users: dict, g, w: dict) -> tuple[list[dict], list[str]]:
        """Was einzurichten ist, ohne etwas zu ändern: ({"key", "name", "art", "nummer", "rufnummer", "leitung"}, Hinweise).
        art: neu = Anschluss und App, app = nur die App, mail = nur die Mail noch einmal, da = hat schon alles"""
        if not (w.get("prov_an") and w.get("prov_gruppe")):
            return [], []
        if g.prov is None:
            return [], ["Automatisch einrichten: Die ausgewählte Gruppe gibt es im AD nicht mehr. Bitte neu auswählen."]
        d = self.an.daten()
        intern = {a["nummer"] for a in d.anschluesse}
        geraete = self.app.config["PHONEAPP_MOBILE"]["mobiles"]().values()
        mit_app = {v.get("number") for v in geraete if _ist_app(v)}
        # Nummern, die noch an einem Benutzer oder Gerät hängen, bekommt niemand anderes
        belegt = {n for u in users.values() for n in u.get("numbers", []) + u.get("numbers_gesperrt", [])}
        belegt |= {v.get("number") for v in geraete}
        zeilen, hinweise = [], []
        for key, u in sorted(users.items()):
            if u.get("gesperrt") or (u.get("ad") or {}).get("guid") not in g.prov:
                continue
            z = {"key": key, "name": u.get("name") or key, "nummer": "", "rufnummer": "", "leitung": None}
            if p := u.get("prov"):
                if not p.get("mail") and p.get("versuche", 0) < VERSUCHE and p.get("nummer") in u.get("numbers", []) and p["nummer"] in intern:
                    zeilen.append({**z, "art": "mail", "nummer": p["nummer"]})
                continue
            if nr := next((n for n in u.get("numbers", []) if n in intern), ""):
                zeilen.append({**z, "art": "da" if nr in mit_app else "app", "nummer": nr})
                continue
            try:
                z["nummer"], z["rufnummer"], z["leitung"], hinweis = self._nummer(d, u["ad"].get("nummer", ""), w, belegt)
            except ValueError as f:
                hinweise.append(f"{z['name']}: nicht eingerichtet. {f}")
                continue
            if hinweis:
                hinweise.append(f"{z['name']}: {hinweis}")
            belegt |= {z["nummer"], z["rufnummer"]}
            zeilen.append({**z, "art": "neu"})
        return zeilen, hinweise

    def _frei(self, d, nr: str, belegt: set) -> bool:
        if nr in belegt:
            return False
        try:
            self.an._frei(d, nr)
        except ValueError:
            return False
        return not list_messages(self.an.spool, nr)      # alte Voicemails sind nicht für den neuen Benutzer

    def _leitung(self, d, e164: str) -> int | None:
        """Leitung der Rufnummer: wo sie eingetragen ist, sonst die einzige mit einer Nummer aus demselben Block (nur die
        letzten drei Ziffern verschieden). Eine beliebige Nummer aus dem AD gilt nicht: Dort darf oft jeder die eigene ändern."""
        nummern = {l["id"]: self.an.leitung_nummern(d, l["id"]) for l in d.leitungen}
        if (da := next((i for i, n in nummern.items() if e164 in n), None)) is not None:
            return da
        block = [l["id"] for l in d.leitungen if l["gerufen"] != "fest"      # fest: kann nur eine Rufnummer haben
                 and any(len(n) == len(e164) and n[:-3] == e164[:-3] for n in nummern[l["id"]])]
        return block[0] if len(block) == 1 else None

    def _nummer(self, d, roh: str, w: dict, belegt: set) -> tuple[str, str, int | None, str]:
        """(interne Nummer, Rufnummer oder "", Leitung, Hinweis oder "") zur Telefonnummer aus dem AD, sonst aus dem Nummernbereich"""
        von, bis = w.get("prov_von") or "", w.get("prov_bis") or ""

        def aus_bereich() -> str:
            return next((str(n) for n in range(int(von), int(bis) + 1) if self._frei(d, str(n), belegt)), "") if von else ""

        nr = re.sub(r"[\s\-/.()\u00a0\u2010-\u2015]", "", re.sub(r"\(0\)", "", roh or ""))
        e164 = waehlplan.e164(nr, "")
        if e164:
            if r := next((r for r in d.rufnummern if r["e164"] == e164), None):
                raise ValueError(f"Die Rufnummer {e164} gehört schon zu {r['ziel']}.")
            if e164 in belegt:
                raise ValueError(f"Die Rufnummer {e164} steht im AD bei mehreren Benutzern.")
            leitung = self._leitung(d, e164)
            muster = kurznummer.aus_muster(kurznummer.standard(self.an.db) or "XXX", e164)
            n = muster if self._frei(d, muster, belegt) else aus_bereich()
            if not n:
                raise ValueError(f"Die interne Nummer {muster} zur Rufnummer {e164} ist schon vergeben.")
            if leitung is not None:
                return n, e164, leitung, ""
            # die Rufnummer trägt der Administrator nach, sobald es die Leitung gibt
            return n, "", None, f"Anschluss {n} ohne Rufnummer, zu {e164} passt keine Leitung."
        elif re.fullmatch(r"[1-9][0-9]{1,4}", nr):       # im AD steht eine interne Nummer
            if self._frei(d, nr, belegt):
                return nr, "", None, ""
            raise ValueError(f"Die interne Nummer {nr} ist schon vergeben.")
        if n := aus_bereich():
            return n, "", None, ""
        if von:
            raise ValueError("Im Nummernbereich ist keine interne Nummer mehr frei.")
        raise ValueError("Im AD steht keine passende Telefonnummer, und es ist kein Nummernbereich eingestellt.")

    def _merken(self, key: str, guid: str, **werte) -> None:
        """users[key]["prov"] ergänzen; nummer kommt zu den Nummern des Benutzers"""
        with portal.LOCK:
            d = portal.laden(self.e.db)
            u = d["users"].get(key)
            if not u or (u.get("ad") or {}).get("guid") != guid:
                return
            u["prov"] = {"mail": False, "versuche": 0, **u.get("prov", {}), "ts": int(time.time()), **werte}
            if (nr := werte.get("nummer")) and nr not in u.setdefault("numbers", []):
                u["numbers"].append(nr)
            portal.speichern(self.app, self.e.db, d)

    def ausfuehren(self, zeilen: list[dict], users: dict, w: dict) -> tuple[dict, list[str]]:
        """Plan umsetzen. Ein Fehler betrifft nur den einen Benutzer. (Zahlen, Hinweise)"""
        zahlen, hinweise, bereit = {"eingerichtet": 0, "mails": 0}, [], []
        ort = self.standort(w.get("prov_standort", ""), self.an.daten())
        neu = False
        for z in zeilen:
            guid = users[z["key"]]["ad"]["guid"]
            try:
                if z["art"] == "neu":
                    if ort is None:
                        raise ValueError("Es gibt keinen Standort.")
                    b = {"neu": True, "name": z["name"][:60], "standort": ort["id"]}
                    if z["rufnummer"]:
                        b |= {"rufnummer": z["rufnummer"], "leitung": z["leitung"]}
                    self.an.speichern("anschluss", z["nummer"], b)
                    neu = True
                if z["art"] != "mail":
                    self._merken(z["key"], guid, nummer=z["nummer"], mail=z["art"] == "da")
                if z["art"] != "da":
                    bereit.append((z, guid))
            except Exception as f:  # noqa: BLE001 – die übrigen Benutzer kommen trotzdem an die Reihe
                hinweise.append(f"{z['name']}: nicht eingerichtet. {self._text(f)}")
        if neu:
            self.app.config["ANLAGE_GEAENDERT"]()
        for z, guid in bereit:
            try:
                m = self.app.config["PHONEAPP_MOBILE"]["app_einrichten"](z["nummer"], z["key"], w.get("prov_url", ""))
                gesendet, fehler = m["sent"], m["error"]
            except Exception as f:  # noqa: BLE001
                gesendet, fehler = False, self._text(f)
            zahlen["eingerichtet"] += z["art"] != "mail"
            zahlen["mails"] += bool(gesendet)
            v = (users[z["key"]].get("prov") or {}).get("versuche", 0) + 1
            self._merken(z["key"], guid, mail=bool(gesendet), versuche=v)
            if not gesendet:
                hinweise.append(f"{z['name']}: Die Mail mit dem QR-Code ging nicht hinaus. {fehler}")
        if zeilen:
            print(f"AD-Abgleich: {zahlen['eingerichtet']} Benutzer eingerichtet, {zahlen['mails']} Mails mit QR-Code", flush=True)
        return zahlen, hinweise

    @staticmethod
    def _text(f: Exception) -> str:
        return str(f) if isinstance(f, (ValueError, RuntimeError)) else f"Unerwarteter Fehler ({type(f).__name__})."
