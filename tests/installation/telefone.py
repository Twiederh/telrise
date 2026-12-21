"""Ablauf I15 mit Test-Telefonen (Container telriseinst-telefon, siehe los.sh; tests/anlage/sipclient.py unter /anlage).
Zugänge auf stdin (JSON von ablaeufe.py i15: domain, zentrale = HOST_IP, proxy = LAN-Adresse des Standort-Proxys,
geraete = {Name: [Nummer, Kennwort]}). Befehle an los.sh auf stdout: TUNNELAUS, TUNNELAN (UDP 51820 im
Standort-Server verwerfen bzw. wieder durchlassen).

ZT31 (31) meldet sich an der Zentrale an (Kamailio, UDP 5062, Quelle im äußeren Netz), ST41 (41) und ST42 (42) am
Proxy (UDP 5060, Quelle im LAN des Standorts, eigene Ports). ST41 ruft 31 über den Tunnel; ohne Tunnel ruft ST41 die
42 am Standort, 31 bekommt 503; mit Tunnel ruft ZT31 wieder ST41 an.
I16 (Standort „Zentrale verbindet“) nimmt dieselben Schritte mit anderen Telefonen: im JSON zusätzlich "ablauf"
("I16"), "namen" ([Zentrale, Standort 1, Standort 2], z. B. ZT33, ST51, ST52) und "lan_ip" (Adresse des Telefons im
LAN dieses Standorts). Der Ton eines Telefons ist seine Nummer, hexadezimal gelesen (31 → 0x31).
"""
import json
import sys
import time

sys.path.insert(0, "/anlage")
from sipclient import Phone  # noqa: E402

TELEFON_ZENTRALE = "172.28.250.11"
TELEFON_LAN = "172.28.251.20"
ABLAUF = ["I15"]


class Gescheitert(Exception):
    pass


def pruefe(bedingung, text):
    if not bedingung:
        raise Gescheitert(f"{ABLAUF[0]}: {text}")


def schritt(text):
    print(f"✓ {ABLAUF[0]} {text}", flush=True)


def anmelden(p):
    """Kamailio liest neue Kennwörter nur alle 20 s ein: bis dahin 401 (wie I12)"""
    status = []
    ende = time.monotonic() + 45
    while time.monotonic() < ende:
        status.append(p.register())
        if status[-1] == 200:
            return
        time.sleep(3)
    raise Gescheitert(f"{ABLAUF[0]}: {p.device} nicht angemeldet ({status})")


def hoeren_sich(a, b, text):
    """a und b hören jeweils den Ton der Gegenseite"""
    ha, hb = a.hears(), b.hears()
    pruefe(ha == {b.phone.tone} and hb == {a.phone.tone},
           f"{text}: {a.phone.device} hört {sorted(ha)}, {b.phone.device} hört {sorted(hb)}")


def auflegen(d, gegen=None):
    d.hangup()
    if gegen is not None:
        pruefe(gegen.wait_state("ended", 10), f"{gegen.phone.device} spricht nach dem Auflegen weiter")


def gespraech(anrufer, angerufen, nummer, frist, text):
    """anrufer ruft nummer bis zu frist Sekunden lang immer wieder an, bis angerufen klingelt; dann annehmen, Ton
    prüfen, auflegen. Fehlversuche (Tunnel noch weg, Zentrale nimmt selbst an) werden beendet."""
    ende = time.monotonic() + frist
    versuche = []
    while True:
        d = anrufer.call(nummer)
        r = angerufen.wait_incoming(6)
        if r is not None:
            r.answer()
            if d.wait_state("up", 10):
                break
            r.hangup()
        versuche.append(d.status or d.state)
        auflegen(d)
        d.wait_state("ended", 10)
        pruefe(time.monotonic() < ende, f"{text}: {angerufen.device} klingelt nicht binnen {frist} s ({versuche})")
        time.sleep(2)
    hoeren_sich(d, r, text)
    auflegen(d, r)
    return len(versuche)


def main():
    z = json.loads(sys.stdin.read())
    ABLAUF[0] = z.get("ablauf", "I15")
    g = z["geraete"]
    n_zt, n_s1, n_s2 = z.get("namen", ["ZT31", "ST41", "ST42"])
    nr_zt, nr_s1, nr_s2 = g[n_zt][0], g[n_s1][0], g[n_s2][0]
    lan_ip = z.get("lan_ip", TELEFON_LAN)
    proxy = (z["proxy"], 5060)
    zt = Phone(n_zt, nr_zt, g[n_zt][1], (z["zentrale"], 5062), z["domain"], TELEFON_ZENTRALE, 0, int(nr_zt, 16))
    st = {n: Phone(n, g[n][0], g[n][1], proxy, z["domain"], lan_ip, 0, int(g[n][0], 16), nur_von=proxy[0])
          for n in (n_s1, n_s2)}
    s1, s2 = st[n_s1], st[n_s2]
    try:
        for p in (zt, *st.values()):
            anmelden(p)
        pruefe(s1.letzte.header("server") != "Telrise-Standort", f"Anmeldung von {n_s1} vom Proxy statt der Zentrale")
        schritt(f"{n_zt} an der Zentrale ({z['zentrale']}:5062), {n_s1} und {n_s2} über den Proxy ({proxy[0]}:5060, "
                f"Ports {s1.port} und {s2.port}) angemeldet")

        gespraech(s1, zt, nr_zt, 10, f"{n_s1} → {nr_zt} über den Tunnel")
        schritt(f"{n_s1} ruft {nr_zt}: {n_zt} klingelt, nimmt an, beide hören die Gegenseite (Tunnel, rtpengine "
                "beidseitig)")

        print("TUNNELAUS", flush=True)
        beginn = time.monotonic()
        try:
            # Erst wenn der Proxy selbst die Anmeldung beantwortet, ist er im Notbetrieb; ein Anruf davor ginge noch
            # über die Zentrale (los.sh setzt die Sperre erst nach der Zeile TUNNELAUS) und verlöre den Ton
            versuche = []
            while not (versuche and versuche[-1] == 200 and s1.letzte.header("server") == "Telrise-Standort"):
                pruefe(time.monotonic() - beginn < 30, f"Notbetrieb: Proxy nimmt Anmeldungen nicht binnen 30 s "
                                                       f"selbst an ({versuche})")
                time.sleep(1)
                versuche.append(s1.register())
            nb = time.monotonic() - beginn
            fehl = gespraech(s1, s2, nr_s2, 10, f"Notbetrieb: {n_s1} → {nr_s2}")
            dauer = time.monotonic() - beginn
            pruefe(dauer < 30, f"Notbetrieb: Gespräch {n_s1} → {nr_s2} erst nach {dauer:.0f} s")
            d = s1.call(nr_zt)
            pruefe(d.wait_state("ended", 10) and d.status == 503,
                   f"Notbetrieb: {n_s1} → {nr_zt} endet mit {d.status or d.state} statt 503")
        finally:
            print("TUNNELAN", flush=True)
        schritt(f"ohne Tunnel: Notbetrieb nach {nb:.0f} s (Proxy beantwortet die Anmeldung), {n_s1} ruft {nr_s2} am "
                f"Standort ({fehl} Fehlversuche), Ton beidseitig, nach {dauer:.0f} s; {n_s1} → {nr_zt} bekommt 503")

        beginn = time.monotonic()
        fehl = gespraech(zt, s1, nr_s1, 70, f"Tunnel wieder da: {n_zt} → {nr_s1}")
        schritt(f"Tunnel wieder da: {n_zt} ruft {n_s1} nach {time.monotonic() - beginn:.0f} s ({fehl} Fehlversuche), "
                "Ton beidseitig")
    except Gescheitert as e:
        print(f"✗ {e}", flush=True)
        return 1
    # Ohne Abmeldung (kein Phone.close): ablaeufe.py i15_nach/i16_nach zählt danach die Anmeldungen über den Proxy
    return 0


if __name__ == "__main__":
    sys.exit(main())
