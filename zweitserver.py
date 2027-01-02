"""Zweitserver der Redundanz: übernimmt vom Hauptserver, was sich nicht über die Datenbank spiegeln lässt, damit es nur dort
eingestellt werden muss (nur Installation mit Dienste-Agent).

  * Umgebung (UMGEBUNG, .env des Agenten): SIP-Domain (Realm, danach rechnet telrise die Kennwörter neu), Mailserver, Push-Dienst, Verwaltungsnetze, Modell der Abschrift, Branch der Updates
  * Module mit eigenem Dienst. Schaltet jemand eines am Zweitserver selbst, bleibt es dort so („module_eigen“ in redundanz.json)
  * Zertifikat: Anbieter, Zugangsdaten und E-Mail. Den Namen des Zweitservers trägt man am Hauptserver ein (Feld „zweit“ in
    telrise-acme), dann stellt sich der Zweitserver sein eigenes Zertifikat von selbst aus, oder am Zweitserver.

  * Tunnel zu den Proxys: Schlüssel, Name und Zertifikat des Hauptservers (standort_proxy.haupt_geben). Der aktive Server baut
    die Tunnel auf, für die Proxys sind beide dieselbe Zentrale

Je Server verschieden bleiben Adresse, Port, öffentliche Adresse und Name des Gateways.
Maßgeblich ist immer der Hauptserver, übernommen wird nur in Bereitschaft: Eine neue Umgebung startet Dienste neu."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

import gemeinsame_adresse
import modul
import standort_proxy
import traefik_dyn

MAIL = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM")
UMGEBUNG = (*MAIL, "SIP_DOMAIN", "PUSH_ZENTRALE_URL", "APNS_BUNDLE_ID", "VERWALTUNG_NETZE", "VM_WHISPER_MODEL", "UPDATE_BRANCH", "STANDORTE", "WG_NETZ")
DATEN = Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push"))
ZERTIFIKAT = ("provider", "env", "email", "resolver", "staging", "auto", "wait", "methode")
ANLAUF, TAKT, GLEICH = 20, 30, 3      # GLEICH: nach einer Änderung sofort mit der nächsten weiter
NOCHMAL = 6 * 3600       # s, bevor dieselbe gescheiterte Änderung oder Ausstellung noch einmal versucht wird
VERSIONEN_ALT = 600      # s, so lange gilt die Versionsliste des Agenten
GESPERRT = "Das wird am Hauptserver eingestellt und gilt für beide Server."


def gemeinsame_domains(namen: list[str]) -> list[str]:
    """Domains im Zertifikat des Hauptservers, zu denen ein Servername darin gehört (oriola.de neben telefon1.oriola.de): Sie
    gelten für beide Server"""
    return [d for d in namen if not d.startswith("*.") and any(n != d and n.endswith("." + d) for n in namen)]


class Zweitserver:
    def __init__(self, app, an, agent):
        self.app, self.an, self.agent, self.red = app, an, agent, an.redundanz
        self.haupt: dict = {}                 # letzte Antwort des Hauptservers
        self.module_offen: list[str] = []      # Kennungen, für die Anzeige
        self.fehler: dict[str, str] = {}      # für die Oberfläche beider Server
        self._versionen: tuple[float, list[dict]] = (0.0, [])      # (geholt, Liste des Agenten, neueste zuerst)
        self._holt = threading.Lock()
        self._gefragt: set[str] = set()       # Versionen, für die die Liste schon frisch geholt ist
        self.red.aktionen["gemeinsam"] = self.liefern
        self.red.gemeinsam = self
        self.red.beschaeftigt = lambda: bool(self.acme and self.acme["state"].get("running"))

    @property
    def acme(self) -> dict | None:
        return self.app.config.get("ACME")

    def folgt(self) -> bool:
        """Gelten hier die Einstellungen des Hauptservers? Ist er weg, lässt sich hier alles selbst einstellen"""
        r = self.red
        return r.rolle == "zweit" and r.gekoppelt and bool(r.partner) and bool(self.haupt)

    # ---------- am Hauptserver ----------

    def liefern(self, _d: dict) -> dict:
        import redundanz
        if self.red.rolle != "haupt":
            raise redundanz.RedundanzFehler("Nur der Hauptserver gibt Einstellungen weiter.")
        try:
            werte = self.agent.aufruf("GET", "/umgebung", zeitlimit=3).get("werte", {})
            an = self.agent.aufruf("GET", "/status", zeitlimit=3).get("module") or []
        except Exception:  # noqa: BLE001
            raise redundanz.RedundanzFehler("Der Dienste-Agent antwortet nicht.")
        umg = {k: str(werte.get(k) or "") for k in UMGEBUNG if k != "SMTP_PASSWORD"}
        if umg["SMTP_HOST"] == os.environ.get("VM_SMTP_HOST", "").strip():      # sonst startet telrise gerade mit neuen Werten
            umg["SMTP_PASSWORD"] = os.environ.get("VM_SMTP_PASSWORD", "")
        s = self.acme["settings"]() if self.acme else {}
        return {"umgebung": umg, "proxys": standort_proxy.haupt_geben(DATEN, werte.get("STANDORTE") == "1"), "module": [m for m in modul.CONTAINER if m in an],
                "zertifikat": {"domains": s.get("zweit") or [], "gemeinsam": gemeinsame_domains(s.get("domains") or []) + self._adresse_name(s), **{k: s[k] for k in ZERTIFIKAT if k in s}}}

    def _adresse_name(self, s: dict) -> list[str]:
        """Name der gemeinsamen Adresse: steht im Zertifikat beider Server"""
        n = gemeinsame_adresse.name(self.an.db)
        return [n] if n and n in (s.get("domains") or []) else []

    # ---------- am Zweitserver ----------

    def takt(self) -> bool:
        """True: etwas geändert, es kann noch mehr anstehen"""
        r = self.red
        if r.rolle != "zweit" or not r.gekoppelt:
            self.haupt, self.fehler, self.module_offen = {}, {}, []
            return False
        if not r.partner:
            return False
        try:
            self.haupt = r.rufen("gemeinsam", zeitlimit=9)[0]
        except Exception:  # noqa: BLE001 – ältere Version oder gerade nicht da
            return False
        # auch ohne aktiven Hauptserver: Ein erneuertes Zertifikat muss vor dem Ausfall hier sein
        if standort_proxy.haupt_nehmen(DATEN, self.haupt.pop("proxys", None) or {}):
            print("Redundanz: Tunnel der Proxys vorbereitet (Schlüssel und Zertifikat des Hauptservers)", flush=True)
            traefik_dyn.aktualisieren(self.an.dir)
        self.module_offen = self._module_offen()
        if not r.anderer_dient or r.laeuft or not r._agent_frei():
            return False
        # Eines nach dem anderen: Eine neue Umgebung startet telrise neu, danach geht es hier weiter
        return self.umgebung(self.haupt.get("umgebung") or {}) or self.module(self.haupt.get("module") or []) \
            or self.zertifikat(self.haupt.get("zertifikat") or {})

    def _versuch(self, was: str, inhalt) -> bool:
        """Darf es versucht werden? Dasselbe nach einem Fehlschlag erst nach NOCHMAL wieder, auch über einen Neustart hinweg"""
        key = hashlib.sha256(self.red.z.get("schluessel", "").encode() + json.dumps(inhalt, sort_keys=True).encode()).hexdigest()
        alt = (self.red.z.get("versuche") or {}).get(was) or ["", 0]
        if alt[0] == key and time.time() - alt[1] < NOCHMAL:
            return False
        self.red.merken(versuche={**(self.red.z.get("versuche") or {}), was: [key, time.time()]})
        return True

    def _geklappt(self, was: str) -> None:
        alt = self.red.z.get("versuche") or {}
        if was in alt:
            self.red.merken(versuche={k: v for k, v in alt.items() if k != was})

    def umgebung(self, soll: dict) -> bool:
        jetzt = self.agent.aufruf("GET", "/umgebung")
        werte, da = jetzt.get("werte", {}), self.red.z.get("umgebung_da") or []
        # Leeres am Hauptserver löscht hier nur, was vorher von dort kam. Der Mailserver gilt als Ganzes
        soll = {k: v for k, v in soll.items() if k in UMGEBUNG and (v or k in da or k in MAIL and soll.get("SMTP_HOST"))}
        neu = {k: v for k, v in soll.items() if k != "SMTP_PASSWORD" and str(werte.get(k) or "") != v}
        if "SMTP_PASSWORD" in soll and soll["SMTP_PASSWORD"] != os.environ.get("VM_SMTP_PASSWORD", ""):
            neu["SMTP_PASSWORD"] = soll["SMTP_PASSWORD"]
        if "SMTP_HOST" in neu and "SMTP_PASSWORD" not in soll:
            return False                      # der Hauptserver startet gerade neu, gleich noch einmal
        if not neu:
            self.fehler.pop("umgebung", None)
            self._geklappt("umgebung")
            gesetzt = sorted(k for k, v in soll.items() if v)
            if gesetzt != da:
                self.red.merken(umgebung_da=gesetzt)
            return False
        if not self._versuch("umgebung", neu):
            self.fehler["umgebung"] = "Einstellungen des Hauptservers ließen sich nicht übernehmen, Grund unter Dienste und Updates."
            return False
        print(f"Redundanz: {', '.join(neu)} vom Hauptserver übernommen, Dienste starten neu", flush=True)
        self.agent.aufruf("PUT", "/umgebung", neu)
        return True

    def _module_offen(self) -> list[str]:
        """Module, die hier noch nicht so stehen wie am Hauptserver"""
        eigen, soll = self.red.z.get("module_eigen") or {}, self.haupt.get("module") or []
        try:
            an = self.agent.aufruf("GET", "/status").get("module") or []
        except Exception:  # noqa: BLE001 – nur Anzeige
            return self.module_offen
        return [k for k in modul.CONTAINER if eigen.get(k, k in soll) != (k in an)]

    def module(self, soll: list) -> bool:
        schalten = self.app.config.get("MODUL_SCHALTEN")
        if not schalten:
            return False
        stand = self.agent.aufruf("GET", "/status")
        an, eigen = stand.get("module") or [], self.red.z.get("module_eigen") or {}
        fehlt = []
        for k in modul.CONTAINER:
            ein = eigen.get(k, k in soll)
            if ein == (k in an):
                self._geklappt(f"modul-{k}")
                self.module_offen = [m for m in self.module_offen if m != k]
                continue
            name, bedarf = modul.MODULE[k]["name"], modul.MODULE[k]["bedarf"]
            platz, speicher = stand.get("frei"), modul._speicher_frei()
            if ein and (isinstance(platz, int) and bedarf["platz_mb"] > platz // modul.MB or speicher is not None and bedarf["speicher_mb"] > speicher):
                fehlt.append(name)
                continue
            if not self._versuch(f"modul-{k}", [k, ein]):
                fehlt.append(name)
                continue
            print(f"Redundanz: Modul {k} wird wie am Hauptserver {'eingeschaltet' if ein else 'ausgeschaltet'}", flush=True)
            try:
                schalten(k, ein)
            except Exception as e:  # noqa: BLE001 – die übrigen kommen beim nächsten Takt dran
                print(f"Redundanz: Modul {k}: {e}", flush=True)
            return True
        self.fehler.pop("module", None)
        if fehlt:
            self.fehler["module"] = f"Module nicht übernommen (zu wenig Platz oder Arbeitsspeicher, oder der Start ist gescheitert): {', '.join(fehlt)}."
        return False

    def eigenes_modul(self, kennung: str, ein: bool) -> None:
        """Hier von Hand geschaltet: gilt, bis es wieder dem Hauptserver entspricht"""
        if self.folgt():
            eigen = {k: v for k, v in (self.red.z.get("module_eigen") or {}).items() if k != kennung}
            if ein != (kennung in (self.haupt.get("module") or [])):
                eigen[kennung] = ein
            self.red.merken(module_eigen=eigen)

    def zertifikat(self, soll: dict) -> bool:
        a = self.acme
        if not a or a["state"].get("running"):
            return False
        s = a["settings"]()
        if soll.get("domains"):
            neu = {**s, **{k: soll[k] for k in ("domains", *ZERTIFIKAT) if k in soll}, "vom_haupt": True}
        elif s.get("vom_haupt") and s.get("domains") and (zugang := self.zugang()):      # Name von hier, Zugangsdaten vom Hauptserver
            neu = {**s, **zugang}
        elif s.get("vom_haupt") and self._offen(s):
            self.fehler["zertifikat"] = "Zertifikat des Zweitservers: Am Hauptserver fehlen noch die Angaben dafür (Tab Einstellungen, Karte Zertifikat)."
            return False
        else:
            self.fehler.pop("zertifikat", None)
            return False
        # Die Domain der Adressen gehört auch in dieses Zertifikat. Nicht mit der Prüfung über HTTP: Sie zeigt nicht hierher
        if neu.get("methode", "dns") == "dns":
            neu["domains"] = [*neu["domains"], *(d for d in soll.get("gemeinsam") or [] if d not in neu["domains"])]
        if neu != s:
            a["save"](neu)
        if not self._offen(neu):
            self.fehler.pop("zertifikat", None)
            return False
        if not neu.get("email"):
            self.fehler["zertifikat"] = "Zertifikat des Zweitservers: Am Hauptserver fehlt die E-Mail-Adresse für Let's Encrypt."
            return False
        if self._versuch("zertifikat", {k: neu.get(k) for k in ("domains", *ZERTIFIKAT)}):
            self.fehler.pop("zertifikat", None)
            print(f"Redundanz: Zertifikat für {', '.join(neu['domains'])} wird ausgestellt", flush=True)
            a["start"](False, "ausstellen")
        elif a["state"].get("ok") is False:
            self.fehler["zertifikat"] = "Das Zertifikat des Zweitservers ließ sich nicht ausstellen, Grund dort im Tab Einstellungen."
        return False

    def _offen(self, s: dict) -> list[str]:
        """Eingetragene Namen, für die das Zertifikat hier noch nicht gilt"""
        da = {n.lower() for n in (self.acme["current"]() or {}).get("names", [])}
        return [d for d in s.get("domains") or [] if d not in da and "*." + d.partition(".")[2] not in da]

    def zugang(self) -> dict:
        """Angaben des Hauptservers für das Zertifikat ohne Namen; leer, wenn dort etwas fehlt"""
        z = self.haupt.get("zertifikat") or {} if self.folgt() else {}
        if not z.get("email") or z.get("methode") != "http" and not any((z.get("env") or {}).values()):
            return {}
        return {**{k: z[k] for k in ZERTIFIKAT if k in z}, "vom_haupt": True}

    def zertifikat_fest(self) -> str:
        """Was hier vom Hauptserver kommt: „alles“ (auch der Name), „zugang“ (nur den Namen trägt man hier ein) oder nichts.
        Ein Zertifikat, das der Zweitserver schon mit eigenen Zugangsdaten hat, bleibt, wie es ist."""
        if not self.folgt():
            return ""
        if (self.haupt.get("zertifikat") or {}).get("domains"):
            return "alles"
        a = self.acme
        return "zugang" if a and self.zugang() and (a["settings"]().get("vom_haupt") or not a["current"]()) else ""

    def anzeige(self) -> dict:
        """Teil von status(), der Hauptserver zeigt es ebenfalls"""
        return {"fehler": list(self.fehler.values()), "proxys": standort_proxy.haupt_bereit(DATEN), "module_offen": [modul.MODULE[k]["name"] for k in self.module_offen], "zertifikat_laeuft": bool(self.acme and self.acme["state"].get("running")),
                "namen": (self.acme and self.acme["current"]() or {}).get("names", [])[:20],
                "zertifikat_offen": self._offen(self.acme["settings"]())[:20] if self.acme else []}

    # ---------- Versionen beider Server ----------

    def _versionen_holen(self, neu: set[str]) -> None:
        try:
            liste = self.agent.aufruf("GET", "/versionen" + ("?frisch=1" if neu else ""), zeitlimit=60).get("versionen") or []
            self._versionen, self._gefragt = (time.monotonic(), liste), self._gefragt | neu
        except Exception:  # noqa: BLE001 – GitHub oder Agent antwortet nicht: in einer Minute wieder
            self._versionen = (time.monotonic() - VERSIONEN_ALT + 60, self._versionen[1])
        finally:
            self._holt.release()

    def versionen(self, hier: str, dort: str) -> dict:
        """Welcher Server die neuere Version hat: {"neuer": "hier" | "dort" | "", "aktuell": ist sie die neueste überhaupt,
        "hier", "dort": Bezeichnung}. Die Liste kommt im Hintergrund, bis dahin (und ohne GitHub) bleibt „neuer“ leer."""
        zeit, liste = self._versionen
        # Nicht in der Liste: sehr alt oder neuer als sie, das klärt eine frische Liste
        neu = {hier, dort} - {v.get("sha") for v in liste} - self._gefragt
        if (not zeit or time.monotonic() - zeit > (60 if neu else VERSIONEN_ALT)) and self._holt.acquire(blocking=False):
            threading.Thread(target=self._versionen_holen, args=(neu,), name="versionen", daemon=True).start()
        platz = {v.get("sha"): i for i, v in enumerate(liste)}
        nummer = {v.get("sha"): v.get("nr") for v in liste}
        h, d = platz.get(hier, len(liste)), platz.get(dort, len(liste))      # nicht in der Liste: älter als alle darin
        return {"neuer": "" if h == d or neu else "hier" if h < d else "dort", "aktuell": min(h, d) == 0 and h != d and not neu,
                **{k: f"Build {nummer[x]}" if nummer.get(x) else x[:7] for k, x in (("hier", hier), ("dort", dort))}}

    def schleife(self) -> None:
        time.sleep(ANLAUF)
        while True:
            weiter = False
            try:
                weiter = self.takt()
            except Exception as e:  # noqa: BLE001 – ohne Inhalt: Darin könnten Kennwörter stehen
                print(f"Redundanz: gemeinsame Einstellungen: {type(e).__name__}", flush=True)
            time.sleep(GLEICH if weiter else TAKT)

    def starten(self) -> None:
        threading.Thread(target=self.schleife, name="zweitserver", daemon=True).start()
