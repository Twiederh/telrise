"""Chat intern, Schnittstellen: App-Seite (/client/v1/chat…), Verwaltung (/api/chat), Ereignis, Push, Aufbewahrung.

Der Kern steht in chat.py. Der Text einer Nachricht kommt nie in ein Protokoll, nie in den Ereignispuffer des
Long-Polls und nie in eine Fehlermeldung. Protokoll nur: `Chat: <von> -> <an> (<n> Zeichen)`.

Nummern gelten überall normalisiert (`praesenz.normal`, letzte 8 Ziffern): in den Nachrichten, in `namen`, in
`ziele[].nummer` und im Feld `ich` (eigene Nummer); die Apps vergleichen nur diese Form. Teilnehmer draußen
(XMPP über den Rand-Proxy, xmpp.py) heißen `name@domain`; nur Apps, die `adressen=1` mitschicken, sehen sie.
Gruppen (chat.py) sehen für solche Apps aus wie eine Adresse. Kennt die App Gruppen (`gruppen=1`), nennt `autor`, wer
geschrieben hat, sonst steht der Name vor dem Text."""
import hashlib
import threading
import time
from collections import deque
from pathlib import Path

from flask import jsonify, request

import chat
import einrichtung
import modul
import praesenz
import sprachen

LIMIT_MINUTE = 30
PUSH_KUERZEL = 100
BESETZT = ("klingelt", "spricht", "gehalten")
STANDARD_TAGE = 90
AUFRAEUMEN_PAUSE = 3600
AUS_TEXT = "Das Modul Chat ist ausgeschaltet."
SQL_MAX = 2 ** 63 - 1   # größere Werte für seit/bis lehnt SQLite mit OverflowError ab


class ZuViele(chat.ChatFehler):
    """Ratenbegrenzung; `warten` = Sekunden bis zum nächsten Versuch"""

    def __init__(self, warten: int):
        super().__init__("Zu viele Nachrichten, bitte kurz warten.")
        self.warten = warten


def _fehler(text: str, status: int = 400):
    return jsonify(ok=False, error=text), status


def register(app, db, cfgdir: Path, data: Path, notify_event, queue_push, mobiles, signed_off, demo=False, queue_fcm=None):
    from phoneapp import RE_EXT, tail

    cfgdir = Path(cfgdir)
    cfgdir.mkdir(parents=True, exist_ok=True)
    c = chat.Chat(cfgdir / "telrise-chat.db")
    app.config["CHAT"] = c
    fenster: dict[str, deque] = {}
    fenster_lock = threading.Lock()

    def chat_an() -> bool:
        return "chat" not in modul.aus(db, False)

    app.config["CHAT_AN"] = chat_an
    app.config["CHAT_TAGE"] = lambda: tage()

    def tage() -> int:
        d = db.get("chat", {})
        t = d.get("tage") if isinstance(d, dict) else None
        return t if isinstance(t, int) and not isinstance(t, bool) and 1 <= t <= 3650 else STANDARD_TAGE

    def aufraeumen() -> int:
        n = c.aufraeumen(tage())
        if n:
            print(f"Chat: {n} Nachricht(en) nach {tage()} Tagen gelöscht", flush=True)
        return n

    app.config["CHAT_AUFRAEUMEN"] = aufraeumen

    def schleife() -> None:
        while True:
            time.sleep(AUFRAEUMEN_PAUSE)
            try:
                aufraeumen()
            except Exception as e:  # noqa: BLE001 - der nächste Lauf versucht es wieder
                print(f"Chat: Aufräumen fehlgeschlagen ({type(e).__name__})", flush=True)

    if not demo:
        try:
            aufraeumen()
        except Exception as e:  # noqa: BLE001
            print(f"Chat: Aufräumen fehlgeschlagen ({type(e).__name__})", flush=True)
        threading.Thread(target=schleife, daemon=True, name="chat-aufraeumen").start()

    # ---- Hilfen ----
    def anschluesse() -> dict[str, str]:
        """normalisierte Nummer -> Name aller internen Anschlüsse"""
        return {praesenz.normal(n.get("number")): str(n.get("name") or "")
                for n in app.config["ANLAGE"].numbers() if praesenz.normal(n.get("number"))}

    def app_geraete(nr: str) -> list[tuple[str, dict]]:
        n = praesenz.normal(nr)
        return [(k, v) for k, v in mobiles().items()
                if praesenz.normal(v.get("number", "")) == n and v.get("art") != "telefon"]

    def jabber(nr: str) -> list[str]:
        """Jabber-Geräte dieser Nummer, die am Chat teilnehmen (jabber_chat.py)"""
        j = app.config.get("JABBER_CHAT")
        return j.geraete(nr) if j else []

    def chat_geraete(nr: str) -> list:
        return app_geraete(nr) or jabber(nr)

    def ereignis(nummern) -> None:
        stand = c.stand
        for n in dict.fromkeys(nummern):
            notify_event(n, {"type": "chat", "stand": stand})
        if (j := app.config.get("JABBER_CHAT")):
            j.neue_nachricht(set(nummern))

    def ext_arg(d: dict | None = None) -> str:
        e = str((d or {}).get("ext") or request.args.get("ext") or "").strip()
        if not RE_EXT.match(e):
            raise chat.ChatFehler("Nebenstelle fehlt oder ist ungültig.")
        return praesenz.normal(e)

    def aus_antwort():
        return _fehler(AUS_TEXT, 404) if not chat_an() else None

    @app.errorhandler(chat.ChatFehler)
    def on_chat_fehler(e):
        return _fehler(str(e))

    # ---- Push ----
    def push(von: str, nachricht: dict, gruppe: str = "") -> None:
        """Alert-Push an die App-Geräte der Empfängernummer (nur neue Nachricht).
        Eine Adresse als Absender verlässt die Installation nur mit eigenem Schlüssel.
        gruppe: Name der Gruppe, `von` ist dann deren Kennung (eine Zufallszahl)"""
        faden = "chat-" + (hashlib.sha256(von.encode()).hexdigest()[:12] if chat.ist_adresse(von) else von)

        def absender(eigen: bool) -> str:
            return "" if chat.ist_adresse(von) and not eigen else von

        an = nachricht["an"]
        namen = anschluesse()
        inhalt = nachricht["text"]
        if gruppe:
            inhalt = f"{namen.get(nachricht['autor']) or nachricht['autor']}: {inhalt}"
            namen[von] = gruppe
        eigener_schluessel = einrichtung.apns_da(data)
        passiv_zustand = app.config["PRAESENZ"].zustand(an)[0] in BESETZT
        aus = signed_off()
        if eigener_schluessel:
            t = inhalt
            title = namen.get(von) or von
            body = t if len(t) <= PUSH_KUERZEL else t[:PUSH_KUERZEL] + "…"
        else:
            title, body = "Neue Nachricht", "Tippen zum Lesen"
        # Android: Datennachricht, die App baut die Mitteilung selbst. Inhalt nur mit eigenem FCM-Schlüssel,
        # sonst liefe er über die Push-Zentrale.
        fcm_eigen = (Path(data) / "fcm" / "firebase-sa.json").is_file()
        gesendet, ohne = 0, []
        for name, v in app_geraete(an):
            leise = passiv_zustand or name.lower() in aus
            fcm = (v.get("fcm") or {}).get("token")
            if fcm and queue_fcm:
                t = inhalt
                queue_fcm(fcm, {"type": "chat", "von": absender(fcm_eigen), "id": nachricht["id"],
                                "title": (namen.get(von) or von) if fcm_eigen else "Neue Nachricht",
                                "body": (t if len(t) <= PUSH_KUERZEL else t[:PUSH_KUERZEL] + "…")
                                if fcm_eigen else "Tippen zum Lesen",
                                "leise": "1" if leise else "0"})
                gesendet += 1
            token = (v.get("apns") or {}).get("token")
            if not token:
                if not fcm:
                    ohne.append(name)
                continue
            gesendet += 1
            s = v["apns"].get("sprache", "")
            alert = ({"title": title, "body": body} if eigener_schluessel
                     else {"title": sprachen.text(s, title), "body": sprachen.text(s, body)})
            aps = {"alert": alert, "category": "CHAT", "thread-id": faden}
            if leise:
                aps["interruption-level"] = "passive"
            else:
                aps["sound"] = "default"
            queue_push(token, v["apns"].get("env", "prod"),
                       {"aps": aps, "chat": {"von": absender(eigener_schluessel), "id": nachricht["id"]}})
        # Mac und Windows haben nie ein Push-Token: sie melden selbst über den Long-Poll
        print(f"Chat: {gesendet} Push(es) an {an}" + (f", ohne Push-Token: {', '.join(ohne)}" if ohne else ""), flush=True)

    app.config["CHAT_PUSH"] = push
    app.config["CHAT_EREIGNIS"] = ereignis
    app.config["CHAT_GERAETE"] = chat_geraete

    def xmpp_web_wecken() -> None:
        x = app.config.get("XMPP")
        if x:
            x.wecken()

    def xmpp_web():
        """Nachrichten nach draußen (xmpp.py); None ohne Rand-Proxy, ausgeschaltet oder mit CME"""
        x = app.config.get("XMPP")
        return x if x and x.an() else None

    def meine_gruppe(ext: str, id_) -> dict:
        g = c.gruppe(id_)
        if not g:
            raise chat.ChatFehler("Diese Gruppe gibt es nicht.")
        if ext not in g["mitglieder"]:
            raise chat.ChatFehler("Du bist nicht Mitglied dieser Gruppe.")
        return g

    def senden_gruppe(ext: str, an: str, text) -> dict:
        g = meine_gruppe(ext, an)
        if not isinstance(text, str):
            raise chat.ChatFehler("Text fehlt.")
        da = anschluesse()
        wer = [n for n in g["mitglieder"] if n != ext and n in da and chat_geraete(n)]
        if not wer:
            raise chat.ChatFehler("Kein anderes Mitglied dieser Gruppe hat eine App.")
        m, zeilen = c.senden_gruppe(ext, an, text, wer)
        print(f"Chat: {ext} -> Gruppe mit {len(wer)} Empfängern ({len(m['text'])} Zeichen)", flush=True)
        ereignis([*wer, ext])
        for z in zeilen:
            try:
                push(an, z, g["name"])
            except Exception as e:  # noqa: BLE001 - die Nachricht ist gespeichert
                print(f"Chat: Push an {z['an']} gescheitert: {type(e).__name__}", flush=True)
        return m

    def senden(ext: str, an, text, schluessel: str) -> dict:
        """Prüfen, speichern, melden: für die Apps und für Jabber. ext = normalisierte Nummer des Absenders,
        schluessel = Gerät für die Ratenbegrenzung. ChatFehler nennt den Grund."""
        jetzt = time.monotonic()
        with fenster_lock:
            q = fenster.setdefault(schluessel, deque())
            while q and jetzt - q[0] >= 60:
                q.popleft()
            if len(q) >= LIMIT_MINUTE:
                raise ZuViele(max(1, int(60 - (jetzt - q[0])) + 1))
            q.append(jetzt)
        an, absender = chat.kennung(an), ""
        if chat.ist_gruppe(an):
            return senden_gruppe(ext, an, text)
        if chat.ist_adresse(an):
            x = xmpp_web()
            if not x:
                raise chat.ChatFehler("Nur interne Empfänger.")
            an, absender = x.ausgehend(ext, an)
        elif an == ext:
            raise chat.ChatFehler("Nachricht an sich selbst geht nicht.")
        elif an not in anschluesse():
            raise chat.ChatFehler("Nur interne Empfänger.")
        elif not chat_geraete(an):
            raise chat.ChatFehler("Dieser Anschluss hat keine App.")
        if not isinstance(text, str):
            raise chat.ChatFehler("Text fehlt.")
        m = c.senden(ext, an, text, absender)
        if absender:
            print(f"Chat: {ext} -> Adresse ({len(m['text'])} Zeichen)", flush=True)
            ereignis([ext])
            xmpp_web_wecken()
            return m
        print(f"Chat: {ext} -> {an} ({len(m['text'])} Zeichen)", flush=True)
        ereignis([an, ext])
        try:
            push(ext, m)
        except Exception as e:  # noqa: BLE001 - die Nachricht ist gespeichert, ein erneutes Senden gäbe ein Duplikat
            print(f"Chat: Push an {an} gescheitert: {type(e).__name__}", flush=True)
        return m

    app.config["CHAT_SENDEN"] = senden
    app.config["CHAT_NAMEN"] = anschluesse

    # ---- App-Schnittstelle ----
    @app.get("/client/v1/chat")
    def chat_abholen():
        if (r := aus_antwort()):
            return r
        ext = ext_arg()
        try:
            seit = int(request.args.get("seit", "0"))
        except ValueError:
            raise chat.ChatFehler("seit ungültig.")
        if seit > SQL_MAX:
            raise chat.ChatFehler("seit ungültig.")
        if seit > c.stand:            # Stand vom anderen Server oder von vor einer Sicherung: alles noch einmal, die Apps ordnen nach id
            seit = 0
        a = c.abholen(ext, max(seit, 0), adressen=request.args.get("adressen") == "1")
        if a["zugestellt_an"]:
            ereignis([n for n in a["zugestellt_an"] if chat.ist_nummer(n)])
        namen = anschluesse()
        meine = c.gruppen(ext) if request.args.get("adressen") == "1" else []
        vor = {n for m in a["nachrichten"] for n in (m["von"], m["an"], m.get("autor"))} | {n for g in meine for n in g["mitglieder"]}
        if request.args.get("gruppen") != "1":
            for m in a["nachrichten"]:
                if "autor" in m:
                    m["text"] = f"{namen.get(m['autor']) or m['autor']}: {m['text']}"
        if any(chat.ist_gruppe(n) for n in vor) or meine:        # auch verlassene Gruppen, deren Verlauf noch da ist
            for g in c.gruppen():
                namen[g["id"]] = g["name"]
            vor |= {g["id"] for g in meine}
        korb, weg = c.loeschungen(ext)
        if request.args.get("adressen") != "1":      # ältere Apps kennen keine Adressen
            korb, weg = ({k: v for k, v in x.items() if chat.ist_nummer(k)} for x in (korb, weg))
        return jsonify(ok=True, ich=ext, stand=a["stand"], nachrichten=a["nachrichten"], mehr=a["mehr"],
                       papierkorb=korb, weg=weg, gruppen=meine,
                       namen={n: namen[n] for n in sorted(vor - {None}) if n in namen})

    @app.post("/client/v1/chat")
    def chat_senden():
        if (r := aus_antwort()):
            return r
        d = request.get_json(force=True, silent=True)
        if not isinstance(d, dict):
            raise chat.ChatFehler("Ungültige Anfrage.")
        ext = ext_arg(d)
        try:
            m = senden(ext, d.get("an"), d.get("text"), str(d.get("device") or "").strip()[:40].lower() or "nr:" + ext)
        except ZuViele as e:
            antwort = _fehler(str(e), 429)
            antwort[0].headers["Retry-After"] = str(e.warten)
            return antwort
        return jsonify(ok=True, ich=ext, nachricht=m)

    @app.post("/client/v1/chat/gelesen")
    def chat_gelesen():
        if (r := aus_antwort()):
            return r
        d = request.get_json(force=True, silent=True)
        if not isinstance(d, dict):
            raise chat.ChatFehler("Ungültige Anfrage.")
        ext = ext_arg(d)
        mit = chat.kennung(d.get("mit"))
        bis = d.get("bis")
        if not mit or isinstance(bis, bool) or not isinstance(bis, int):
            raise chat.ChatFehler("mit und bis fehlen.")
        if not -SQL_MAX <= bis <= SQL_MAX:
            raise chat.ChatFehler("bis ungültig.")
        geaendert = c.gelesen(ext, mit, bis)
        if geaendert:
            ereignis([n for n in geaendert if chat.ist_nummer(n)] + [ext])
        return jsonify(ok=True, stand=c.stand)

    @app.post("/client/v1/chat/loeschen")
    def chat_loeschen():
        """Unterhaltung in den Papierkorb, zurück oder endgültig löschen: nur für die eigene Nummer."""
        if (r := aus_antwort()):
            return r
        d = request.get_json(force=True, silent=True)
        if not isinstance(d, dict):
            raise chat.ChatFehler("Ungültige Anfrage.")
        ext = ext_arg(d)
        mit = chat.kennung(d.get("mit"))
        bis = d.get("bis", 0)
        if not mit or isinstance(bis, bool) or not isinstance(bis, int) or not 0 <= bis <= SQL_MAX:
            raise chat.ChatFehler("mit oder bis ungültig.")
        stand = c.loeschen(ext, mit, str(d.get("aktion") or ""), bis)
        ereignis([ext])
        return jsonify(ok=True, stand=stand)

    @app.post("/client/v1/chat/gruppe")
    def chat_gruppe():
        """Gruppe anlegen (ohne id), ändern oder verlassen. Jedes Mitglied darf ändern."""
        if (r := aus_antwort()):
            return r
        d = request.get_json(force=True, silent=True)
        if not isinstance(d, dict):
            raise chat.ChatFehler("Ungültige Anfrage.")
        ext = ext_arg(d)
        alt = meine_gruppe(ext, d["id"]) if d.get("id") else None
        if d.get("verlassen") is True:
            if not alt:
                raise chat.ChatFehler("Diese Gruppe gibt es nicht.")
            name, mitglieder = alt["name"], [n for n in alt["mitglieder"] if n != ext]
        else:
            name, roh = d.get("name", alt["name"] if alt else ""), d.get("mitglieder", alt["mitglieder"] if alt else [])
            if not isinstance(name, str) or not name.strip():
                raise chat.ChatFehler("Name der Gruppe fehlt.")
            if not isinstance(roh, list):
                raise chat.ChatFehler("Ungültige Anfrage.")
            mitglieder = list(dict.fromkeys([ext, *(praesenz.normal(str(n)) for n in roh)]))
            da = anschluesse()
            if any(n not in da or not chat_geraete(n) for n in mitglieder if n != ext and n not in (alt["mitglieder"] if alt else ())):
                raise chat.ChatFehler("Mitglieder können nur interne Anschlüsse mit App sein.")
            if len(mitglieder) < 2:
                raise chat.ChatFehler("Mindestens ein weiteres Mitglied auswählen.")
            if not alt and len(c.gruppen(ext)) >= chat.GRUPPEN_MAX:
                raise chat.ChatFehler("Höchstens 100 Gruppen je Anschluss.")
        g = c.gruppe_speichern(alt["id"] if alt else "", name, mitglieder)
        print(f"Chat: {ext} hat eine Gruppe {'geändert' if alt else 'angelegt'} ({len(g['mitglieder'])} Mitglieder)", flush=True)
        ereignis([*g["mitglieder"], *(alt["mitglieder"] if alt else ()), ext])
        return jsonify(ok=True, gruppe=g)

    @app.get("/client/v1/chat/ziele")
    def chat_ziele():
        if (r := aus_antwort()):
            return r
        ext = ext_arg()
        # nummer = Kennung wie in den Nachrichten (letzte 8 Ziffern), anzeige = Rufnummer der Anlage zum Anzeigen
        ziele = [{"nummer": praesenz.normal(n.get("number")), "anzeige": str(n.get("number")),
                  "name": str(n.get("name") or "")}
                 for n in app.config["ANLAGE"].numbers()
                 if praesenz.normal(n.get("number")) not in ("", ext) and chat_geraete(n.get("number"))]
        antwort = {"ok": True, "ziele": sorted(ziele, key=lambda z: z["nummer"])}
        if (x := xmpp_web()):
            antwort["adressen"] = x.eigene_adresse(ext)     # leer: für diese Nummer ist keine eingetragen
        return jsonify(antwort)

    # ---- Verwaltung (Administrator, wie /api/domains) ----
    @app.get("/static/chat.js")
    def chat_js():
        from flask import send_file
        return send_file(Path(__file__).parent / "static" / "chat.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/chat")
    def chat_verwaltung_lesen():
        return jsonify(ok=True, tage=tage(), modul_an=chat_an())

    @app.put("/api/chat")
    def chat_verwaltung_speichern():
        b = request.get_json(silent=True)
        t = b.get("tage") if isinstance(b, dict) else None
        if isinstance(t, bool) or not isinstance(t, int) or not 1 <= t <= 3650:
            return _fehler("Aufbewahrung: 1 bis 3650 Tage.")
        db.put("chat", {"tage": t})
        return jsonify(ok=True, tage=t, modul_an=chat_an())

    return c
