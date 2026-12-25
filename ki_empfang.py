"""KI-Empfang und KI-Assistent (eine Person): Ablauf je Anruf (nur ohne CME). Läuft wie halten.py in telrise, hört über ARI (App ki-empfang) mit.

Die Regeln stehen im Code, nicht im Modell: Liste und Nacht entscheidet telrise vor dem Agenten (ki_regeln), die
Werkzeuge des Agenten (verfuegbar, zu_hause, handy, nachricht) prüft telrise und führt sie über den Wählplan aus
(Kontext ki-empfang in extensions.conf). Protokoll nur Ablaufschritte, nie Ton, Anliegen, Ansagetext, Name oder
Nummer des Anrufers."""
import re, threading, time
from datetime import datetime
from pathlib import Path
from typing import Callable

import ki_regeln
import waehlplan
from ari import AriFehler
from ki_regeln import NICHT_VERFUEGBAR

APP = "ki-empfang"
KONTEXT = "ki-empfang"
SOUNDS = "/etc/asterisk/telrise/sounds"
ANSAGE_MAX = 200
ANSAGE_TEXT = "Anruf von {ansage}. Annehmen mit der Taste 1."
GRUENDE = {"BUSY": "abgelehnt"}             # sonst nicht_angenommen (NOANSWER, CHANUNAVAIL, CONGESTION, …)
RE_STEUER = re.compile(r"[\x00-\x1f\x7f]+")


def log(text: str) -> None:
    print(f"KI-Empfang {text}", flush=True)


class Sitzung:
    def __init__(self, kanal: str, modus: str):
        self.kanal, self.modus = kanal, modus
        self.umgeleitet = ""                    # Anschluss, der hierher umgeleitet hat (KI_UMGELEITET)
        self.assistent = ""                     # Anschluss der Person, deren KI-Assistent spricht; leer = KI-Empfang
        self.chef = ""                          # dessen Name
        self.regel: dict | None = None          # eigene Regel dieses Anrufers (ki_regeln.anrufer_regel)
        self.lock = threading.RLock()
        self.bruecke = None
        self.bridge: str | None = None
        self.em: str | None = None
        self.wav: Path | None = None
        self.nicht_verfuegbar: set[str] = set()
        self.letzte: dict | None = None         # zuletzt genannte gültige Person
        self.offen: dict | None = None          # {"id", "name", "person"}: wartet auf die Rückkehr aus dem Wählplan
        self.draussen = False                   # per continue im Wählplan (Klingeln)
        self.abgelaufen = False                 # Höchstdauer oder Agent weg, während draußen
        self.zu = False
        self.zaehlt = True
        self.timer: threading.Timer | None = None
        self.beginn = time.monotonic()


class KiEmpfang:
    def __init__(self, ari, einstellung, praesenz, postfach: Callable[[str], str | None], bruecke: Callable[[], object],
                 uhr: Callable[[], datetime], *, name: Callable[[str], str] | None = None,
                 ha: Callable[[str], bool | None] | None = None, ansage: Callable[[str, str], str] | None = None,
                 sounds: Path | None = None, bereit_s: float = 3.0, hoechstdauer: float = 300.0,
                 liste_frist: float = 30.0):
        self.ari, self.einstellung, self.praesenz, self.postfach = ari, einstellung, praesenz, postfach
        self.bruecke, self.uhr = bruecke, uhr
        self.name = name or (lambda nr: "")
        self.ha = ha or (lambda ent: None)
        self.ansage = ansage
        self.sounds = Path(sounds) if sounds else None
        self.bereit_s, self.hoechstdauer, self.liste_frist = bereit_s, hoechstdauer, liste_frist
        self._lock = threading.Lock()
        self._sitzungen: dict[str, Sitzung] = {}
        self._wiedergaben: dict[str, tuple[str, dict]] = {}     # Playback-ID → (Kanal, Variablen) der Liste
        self._em: set[str] = set()

    # --- Öffentlich

    def start(self) -> None:
        """Ereignisse von ARI abonnieren; neue Anrufe laufen je in einem eigenen Faden (Warten auf den Agent)"""
        def rueckruf(e: dict):
            if e.get("type") == "StasisStart" and not e.get("args"):
                threading.Thread(target=self.ereignis, args=(e,), daemon=True, name="ki-anruf").start()
            else:
                self.ereignis(e)
        self.ari.ereignisse(rueckruf)

    def aktiv(self) -> int:
        with self._lock:
            return sum(1 for s in self._sitzungen.values() if s.zaehlt)

    def sitzung(self, kanal: str) -> Sitzung | None:
        with self._lock:
            return self._sitzungen.get(kanal)

    def ereignis(self, e: dict) -> None:
        art, kanal = e.get("type"), (e.get("channel") or {})
        kid = kanal.get("id", "")
        try:
            if art == "StasisStart":
                if kid in self._em or str(kanal.get("name", "")).startswith("UnicastRTP/"):
                    return
                args = e.get("args") or []
                if args and args[0] == "zurueck":
                    self._zurueck(kid, args[1] if len(args) > 1 else "")
                elif not args:
                    self._neu(kid, str((kanal.get("caller") or {}).get("number") or ""))
            elif art == "PlaybackFinished":
                self._liste_weiter((e.get("playback") or {}).get("id", ""))
            elif art == "StasisEnd":
                s = self.sitzung(kid)
                if s and not s.draussen:
                    self._aufraeumen(s, "aufgelegt")
            elif art in ("ChannelDestroyed", "ChannelHangupRequest"):
                if s := self.sitzung(kid):
                    self._aufraeumen(s, "aufgelegt")
            elif art == "ChannelVarset" and e.get("variable") == "BRIDGEPEER":
                # Verbunden: Für den Kanal außerhalb von Stasis meldet ARI die Bridge von Dial nicht
                # (kein ChannelEnteredBridge), wohl aber BRIDGEPEER; die eigene Bridge hat UnicastRTP als Gegenüber
                s, peer = self.sitzung(kid), str(e.get("value") or "")
                if s and s.draussen and peer and not peer.startswith("UnicastRTP/"):
                    self._verbunden(s)
            elif art == "TelriseVerbindungVerloren":
                with self._lock:
                    alle = list(self._sitzungen.values())
                for s in alle:
                    if s.draussen:              # klingelt: kommt über zurueck bzw. legt auf
                        self._aufraeumen(s, "ARI weg")
                    else:
                        try:
                            with s.lock:
                                self._ende(s, "ARI weg")
                        except Exception:  # noqa: BLE001 – REST auch weg: wenigstens aufräumen
                            self._aufraeumen(s, "ARI weg")
        except Exception as x:  # noqa: BLE001 – ein Fehler darf den Ereignisfaden nicht beenden
            log(f"{kid}: Fehler bei {art} ({type(x).__name__})")

    # --- Neuer Anruf

    def _neu(self, kid: str, von: str) -> None:
        e = self.einstellung.einstellung()
        if not e.get("an"):
            log(f"{kid}: rueckfall aus")
            self.ari.continue_(kid, KONTEXT, "rueckfall")
            return
        regel, nr, um = ki_regeln.anrufer_regel(e, von), self._variable(kid, "KI_PERSON"), self._variable(kid, "KI_UMGELEITET")
        eigen = None if regel else ki_regeln.mit_person(e, nr)       # KI-Assistent dieser Person, sonst KI-Empfang
        e = eigen or e
        d = ki_regeln.entscheiden(e, von, self.uhr())
        if regel and d.art == "nacht" and regel["nachts"]:
            d = ki_regeln.Entscheidung("normal", None, None)
        e = ki_regeln.mit_regel(e, regel)
        if d.art == "liste" and not regel:
            self._liste(kid, e, d, um)
            return
        with self._lock:
            voll = sum(1 for s in self._sitzungen.values() if s.zaehlt) >= int(e.get("gleichzeitig", 2))
            if not voll:
                s = self._sitzungen[kid] = Sitzung(kid, "normal" if d.art == "liste" else d.art)
                s.regel, s.umgeleitet, s.assistent = regel, um, nr if eigen else ""
                if eigen:
                    s.chef = e["personen"][0]["name"]
                if eigen and um == nr:          # umgeleitet: gleich Nachricht oder Handy, ohne zu_hause zu versuchen
                    s.nicht_verfuegbar.add(e["personen"][0]["name"])
        if voll:
            log(f"{kid}: rueckfall voll")
            self.ari.continue_(kid, KONTEXT, "rueckfall")
            return
        log(f"{kid}: {d.art}{' mit eigener Regel' if regel else ' als KI-Assistent' if eigen else ''}")
        try:
            self._agent(s, e, von, nr)
        except Exception as x:  # noqa: BLE001
            log(f"{kid}: rueckfall agent ({x if isinstance(x, AriFehler) else type(x).__name__})")
            self._aufraeumen(s, None)
            self.ari.continue_(kid, KONTEXT, "rueckfall")

    def _variable(self, kid: str, name: str) -> str:
        """Aus dem Wählplan: KI_PERSON = Anschluss, dessen KI-Assistent gemeint ist; KI_UMGELEITET = Anschluss, der seine Anrufe
        hierher umgeleitet hat (dort ist niemand am Tischtelefon, es geht gleich ans Handy)"""
        try:
            return self.ari.lesen(kid, name) or ""
        except Exception:  # noqa: BLE001 – ARI: 404, wenn nicht gesetzt
            return ""

    def _liste(self, kid: str, e: dict, d, umgeleitet: str = "") -> None:
        p = ki_regeln.person(e, d.person)
        if not p:
            self.ari.continue_(kid, KONTEXT, "rueckfall")
            return
        if d.ziel == "alle":                    # am Assistenten vorbei: wie ein gewöhnlicher Anruf, ohne Annehmen und Ansage
            log(f"{kid}: liste {p['name']} alle")
            self.ari.continue_(kid, KONTEXT, "weiter", {"KI_NR": p["anschluss"], "KI_NUR": "", "KI_OPT": "", "_KI_ANSAGE": "",
                                                       "POSTFACH": self.postfach(p["anschluss"]) or ""})
            return
        log(f"{kid}: liste {p['name']} {'handy' if p['anschluss'] == umgeleitet else d.ziel}")
        handy = d.ziel == "handy" or p["anschluss"] == umgeleitet
        v = {"KI_NR": p["anschluss"], "KI_NUR": "apps" if handy else "telefone", "KI_OPT": "m" if handy else "",
             "_KI_ANSAGE": "", "POSTFACH": self.postfach(p["anschluss"]) or ""}
        self.ari.answer(kid)
        if self.sounds and not (self.sounds / f"ki-verbinde-{p['anschluss']}.wav").exists():
            log(f"{kid}: Ansage ki-verbinde-{p['anschluss']} fehlt")
            self.ari.continue_(kid, KONTEXT, "weiter", v)
            return
        pb = f"ki-{kid}"
        with self._lock:                        # vor play: PlaybackFinished kann sofort kommen
            self._wiedergaben[pb] = (kid, v)
        t = threading.Timer(self.liste_frist, self._liste_weiter, args=(pb,))   # kein PlaybackFinished (ARI weg)
        t.daemon = True
        t.start()
        try:
            self.ari.play(kid, f"sound:{SOUNDS}/ki-verbinde-{p['anschluss']}", pb)
        except Exception:  # noqa: BLE001 – ohne Ansage weiter
            self._liste_weiter(pb)

    def _liste_weiter(self, pb: str) -> None:
        with self._lock:
            w = self._wiedergaben.pop(pb, None)
        if w:
            self.ari.continue_(w[0], KONTEXT, "weiter", w[1])

    def _agent(self, s: Sitzung, e: dict, von: str, nr: str) -> None:
        b = self.bruecke()
        s.bruecke = b
        b.werkzeug = lambda d: self._werkzeug_faden(s, d)
        b.beendet = lambda grund: self._agent_weg(s, grund)
        personen = [p["name"] for p in e.get("personen", ())]
        vorwahl = next((p["name"] for p in e.get("personen", ()) if nr and p.get("anschluss") == nr), "")
        try:
            from_name = self.name(von) or ""
        except Exception:  # noqa: BLE001
            from_name = ""
        b.starten({"modus": s.modus, "from": von, "fromName": from_name, "person": vorwahl, "personen": ",".join(personen),
                   "art": "assistent" if s.assistent else "empfang", "umgeleitet": "1" if s.assistent and s.assistent == s.umgeleitet else ""},
                  {"modell": e.get("modell", "openai"), "modell_id": e.get("modell_id", ""), "stimme": e.get("stimme", ""),
                   "schluessel": self.einstellung.schluessel(e.get("modell", "openai")) or "",
                   "anweisung": e.get("anweisung", ""), "begruessung": e.get("begruessung", "")})
        if not b.bereit.wait(self.bereit_s):
            raise TimeoutError("Agent nicht bereit")
        self.ari.answer(s.kanal)
        self.ari.abonnieren(s.kanal)
        with s.lock:                            # aufgelegt, während der Agent startete: nichts mehr anlegen
            if s.zu:
                return
            s.bridge = self.ari.bridge()
            self.ari.bridge_add(s.bridge, s.kanal)
            self._ton_an(s)
            s.timer = threading.Timer(self.hoechstdauer, self._zeit_um, args=(s,))
            s.timer.daemon = True
            s.timer.start()

    def _ton_an(self, s: Sitzung) -> None:
        em = self.ari.external_media(s.bruecke.adresse)
        s.em = em["id"]
        self._em.add(s.em)
        cv = em.get("channelvars") or {}
        s.bruecke.ton_an(f"{cv.get('UNICASTRTP_LOCAL_ADDRESS', '')}:{cv.get('UNICASTRTP_LOCAL_PORT', '')}")
        self.ari.bridge_add(s.bridge, s.em)

    def _ton_aus(self, s: Sitzung) -> None:
        s.bruecke.ton_aus()
        if s.em:
            em, s.em = s.em, None
            self.ari.hangup(em)
            self._em.discard(em)

    # --- Werkzeuge

    def _werkzeug_faden(self, s: Sitzung, d: dict) -> None:
        try:
            r = self.werkzeug(s, d)
            if r is not None and not s.zu:
                s.bruecke.senden(r)
        except Exception as x:  # noqa: BLE001 – Faden endet nie still
            log(f"{s.kanal}: Fehler im Werkzeug ({type(x).__name__})")

    def werkzeug(self, s: Sitzung, nachricht: dict) -> dict | None:
        """Ergebnis sofort, oder None: kommt nach der Rückkehr aus dem Wählplan bzw. beim Verbinden"""
        wid, name = str(nachricht.get("id", "")), nachricht.get("name")
        args = nachricht.get("args") if isinstance(nachricht.get("args"), dict) else {}

        def antwort(ok: bool, **x) -> dict:
            return {"event": "telrise.ergebnis", "id": wid, "ok": ok, **x}

        if not s.lock.acquire(blocking=False):
            return antwort(False, grund="beschaeftigt")
        try:
            if s.zu:
                return antwort(False, grund="beendet")
            if name not in ("verfuegbar", "zu_hause", "handy", "nachricht"):
                return antwort(False, grund="unbekannt")
            if s.offen or s.draussen:
                return antwort(False, grund="beschaeftigt")
            e = ki_regeln.mit_regel(self.einstellung.einstellung(), s.regel)
            e = ki_regeln.mit_person(e, s.assistent) or e
            p = ki_regeln.person(e, args.get("person"))
            if not p:
                return antwort(False, grund="unbekannte_person")
            s.letzte = p
            if name == "nachricht":
                return self._nachricht(s, p, antwort)
            if s.modus == "nacht":
                return antwort(False, grund="nacht")
            if name == "verfuegbar":
                ja = self._alle(s) or p["anschluss"] != s.umgeleitet and self._verfuegbar(p)
                (s.nicht_verfuegbar.discard if ja else s.nicht_verfuegbar.add)(p["name"])
                log(f"{s.kanal}: verfuegbar {p['name']} {'ja' if ja else 'nein'}")
                return antwort(True, verfuegbar=ja)
            if name == "zu_hause":
                if not self._alle(s) and (p["anschluss"] == s.umgeleitet or not self._verfuegbar(p)):
                    s.nicht_verfuegbar.add(p["name"])
                    log(f"{s.kanal}: zu_hause {p['name']} nicht_verfuegbar")
                    return antwort(False, grund="nicht_verfuegbar")
                return self._waehlen(s, wid, "zu_hause", p, {"KI_NR": p["anschluss"], "KI_NUR": "" if self._alle(s) or p.get("alle") else "telefone",
                                                      "KI_OPT": "", "_KI_ANSAGE": ""})
            if p["name"] not in s.nicht_verfuegbar:
                return antwort(False, grund="erst_verfuegbar")
            datei = ""
            if p.get("ankuendigen") and self.ansage:
                text = RE_STEUER.sub(" ", str(args.get("ansage") or "")).strip()[:ANSAGE_MAX] or "unbekannt"
                try:
                    datei = self.ansage(f"ki-{s.kanal}", ANSAGE_TEXT.format(ansage=text))
                    if self.sounds:
                        s.wav = self.sounds / f"ki-{s.kanal}.wav"
                except Exception as x:  # noqa: BLE001 – dann ohne Ankündigung
                    log(f"{s.kanal}: Ankündigung nicht erzeugt ({type(x).__name__})")
            return self._waehlen(s, wid, "handy", p, {"KI_NR": p["anschluss"], "KI_NUR": "apps",
                                               "KI_OPT": "mU(ki-ansage^s^1)" if datei else "m", "_KI_ANSAGE": datei})
        finally:
            s.lock.release()

    @staticmethod
    def _alle(s: Sitzung) -> bool:
        """Regel „an allen Geräten klingeln“ (Türklingel): Tischtelefone und Apps zugleich, ohne Frage, ob jemand zu Hause ist"""
        return bool(s.regel and s.regel["alle"])

    def _verfuegbar(self, p: dict) -> bool:
        try:
            zustand = self.praesenz.zustand(p["anschluss"])[0] if self.praesenz else "unbekannt"
        except Exception:  # noqa: BLE001
            zustand = "unbekannt"
        if zustand in NICHT_VERFUEGBAR:
            return False
        try:
            zu = self.ha(p["entitaet"]) if p.get("entitaet") else None
        except Exception:  # noqa: BLE001 – Home Assistant nicht erreichbar gilt als zu Hause
            zu = None
        return ki_regeln.verfuegbar(zustand, zu)

    def _waehlen(self, s: Sitzung, wid: str, name: str, p: dict, v: dict) -> dict | None:
        v["POSTFACH"] = self.postfach(p["anschluss"]) or ""
        # klingelt es bei der Assistenz, steht vor dem Anrufer, für wen der Anruf ist ([ki-geraet])
        v["_KI_FUER"] = waehlplan.text(s.chef) if s.assistent and p["anschluss"] != s.assistent else ""
        s.offen = {"id": wid, "name": name, "person": p}
        s.draussen = True
        log(f"{s.kanal}: {name} {p['name']} klingelt")
        try:
            self._ton_aus(s)
            self.ari.continue_(s.kanal, KONTEXT, "weiter", v)
        except Exception as x:  # noqa: BLE001 – sonst säße der Anrufer still in der Bridge
            log(f"{s.kanal}: {name} gescheitert ({type(x).__name__})")
            s.offen, s.draussen = None, False
            self._ende(s, "fehler")
            return {"event": "telrise.ergebnis", "id": wid, "ok": False, "grund": "fehler"}
        return None

    def _nachricht(self, s: Sitzung, p: dict, antwort) -> dict:
        box = self.postfach(p["anschluss"])
        if not box:
            return antwort(False, grund="kein_postfach")
        r = antwort(True)
        s.bruecke.senden(r)
        log(f"{s.kanal}: nachricht {p['name']}")
        self._aufraeumen(s, None, auflegen=False)
        self.ari.continue_(s.kanal, KONTEXT, "postfach", {"POSTFACH": box})
        return r

    # --- Rückkehr, Verbinden, Ende

    def _zurueck(self, kid: str, status: str) -> None:
        s = self.sitzung(kid)
        if s is None or s.zu:
            self.ari.continue_(kid, KONTEXT, "postfach")       # Liste oder Sitzung schon zu: Postfach bzw. Rückfall
            return
        with s.lock:
            s.draussen = False
            offen, s.offen = s.offen, None
            grund = GRUENDE.get(status, "nicht_angenommen")
            if offen:
                log(f"{kid}: {offen['name']} {offen['person']['name']} {grund}")
                if offen["name"] == "zu_hause":
                    s.nicht_verfuegbar.add(offen["person"]["name"])
            if s.abgelaufen:
                self._ende(s, "zeit")
                return
            try:
                self.ari.bridge_add(s.bridge, s.kanal)     # continue hat den Anrufer aus der Bridge genommen
                self._ton_an(s)
            except Exception as x:  # noqa: BLE001 – Postfach statt Stille
                log(f"{kid}: zurück gescheitert ({type(x).__name__})")
                self._ende(s, "fehler")
                return
            if offen:
                s.bruecke.senden({"event": "telrise.ergebnis", "id": offen["id"], "ok": False, "grund": grund})

    def _verbunden(self, s: Sitzung) -> None:
        with s.lock:
            offen, s.offen = s.offen, None
            if offen:
                log(f"{s.kanal}: {offen['name']} {offen['person']['name']} angenommen")
                s.bruecke.senden({"event": "telrise.ergebnis", "id": offen["id"], "ok": True, "verbunden": True})
            self._agent_zu(s)

    def _agent_zu(self, s: Sitzung) -> None:
        """Agent fertig, Anrufer spricht mit dem Gerät: Brücke zu, zählt nicht mehr; Rest beim Auflegen"""
        if s.timer:
            s.timer.cancel()
        if s.bruecke and s.zaehlt:
            s.bruecke.stoppen()
        s.zaehlt = False

    def _zeit_um(self, s: Sitzung) -> None:
        self._abbruch(s, "zeit")

    def _agent_weg(self, s: Sitzung, grund: str) -> None:
        self._abbruch(s, grund)

    def _abbruch(self, s: Sitzung, grund: str) -> None:
        with s.lock:
            if s.zu or not s.zaehlt:
                return
            if s.draussen:
                s.abgelaufen = True
                return
            self._ende(s, grund)

    def _ende(self, s: Sitzung, grund: str) -> None:
        """Postfach der zuletzt genannten Person, sonst Rückfall"""
        box = self.postfach(s.letzte["anschluss"]) if s.letzte else None
        self._aufraeumen(s, None, auflegen=False)
        if box:
            log(f"{s.kanal}: nachricht {s.letzte['name']} ({grund})")
            self.ari.continue_(s.kanal, KONTEXT, "postfach", {"POSTFACH": box})
        else:
            log(f"{s.kanal}: rueckfall {grund}")
            self.ari.continue_(s.kanal, KONTEXT, "rueckfall")

    def _aufraeumen(self, s: Sitzung, grund: str | None, auflegen: bool = True) -> None:
        """Bridge, External Media, Ansage-WAV und Brücke weg; der Anrufer selbst wird nie aufgelegt"""
        with s.lock:
            if s.zu:
                return
            s.zu = True
        if s.timer:
            s.timer.cancel()
        if s.bruecke and s.zaehlt:
            try:
                s.bruecke.stoppen()
            except Exception:  # noqa: BLE001
                pass
        s.zaehlt = False
        for f in (lambda: s.em and self.ari.hangup(s.em), lambda: s.bridge and self.ari.bridge_loeschen(s.bridge)):
            try:
                f()
            except Exception:  # noqa: BLE001 – schon weg
                pass
        self._em.discard(s.em)
        if s.wav:
            s.wav.unlink(missing_ok=True)
        with self._lock:
            self._sitzungen.pop(s.kanal, None)
        log(f"{s.kanal}: ende {int(time.monotonic() - s.beginn)} s" + (f" ({grund})" if grund else ""))


def register(app, an) -> "KiEmpfang | None":
    """Nur mit ARI_URL und ARI_PASS (Anlage ohne CME). Ob das Modul ki an ist, entscheidet der Wählplan (aus: Rückfall
    ohne Stasis) und je Anruf die Einstellung; deshalb läuft der Ablauf immer, wenn ARI eingerichtet ist."""
    import os
    from ari import Ari
    from ki_bruecke import Bruecke, ports_aus_umgebung
    from ki_einstellung import wav_schreiben, zu_hause

    url, kennwort = os.environ.get("ARI_URL", "").strip(), os.environ.get("ARI_PASS", "").strip()
    if not url or not kennwort:
        return None
    einst = app.config["KI"]
    rtp_host, agent_url = os.environ.get("KI_RTP_HOST", "").strip(), os.environ.get("KI_AGENT_URL", "").strip()
    ports = ports_aus_umgebung()

    def postfach(nr: str) -> str | None:
        return next(iter(app.config["VOICEMAIL"]["boxes"](nr)), None)

    def ha(entitaet: str) -> bool | None:
        zugang = einst.ha()
        return zu_hause(*zugang, entitaet) if zugang else None

    def ansage(name: str, text: str) -> str:
        t, voice, speed = an.sprache.eingabe({"text": text})
        wav_schreiben(an.sounds, name, an.sprache.fuer_telefon(an.sprache.vorlesen(t, voice, speed)))
        return f"{SOUNDS}/{name}"

    def name(nr: str) -> str:
        buch = app.config.get("PHONEBOOK")
        return (buch["name"](nr) or "") if buch else ""

    k = KiEmpfang(Ari(url, "telrise", kennwort, APP), einst, app.config.get("PRAESENZ"), postfach,
                  lambda: Bruecke(rtp_host, ports, agent_url), lambda: datetime.now(ki_regeln.ZONE),
                  name=name, ha=ha, ansage=ansage, sounds=an.sounds)
    app.config["KI_EMPFANG"] = k
    k.start()
    return k
