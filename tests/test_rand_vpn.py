"""VPN der Cisco-Telefone über den Proxy (kamailio/rand_vpn.py): Einstellung, Bremse, TCP und UDP durchreichen"""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "kamailio"))
import rand_vpn as v


def check(ok, was):
    print(("ok      " if ok else "FEHLER  ") + was)
    if not ok:
        sys.exit(1)


d = v.DATEN = Path(tempfile.mkdtemp())
(d / "rand").mkdir()
check(v.einstellung() is None, "ohne Abruf aus")
(d / "rand/vpn.json").write_text('{"port": 4433}')
(d / "standort.json").write_text(json.dumps({"zentrale_wg_ip": "10.99.0.1"}))
check(v.einstellung() is None, "vor der Kopplung aus")
(d / "standort.json").write_text(json.dumps({"zentrale_wg_ip": "10.99.0.1", "token": "x"}))
check(v.einstellung() == (4433, "10.99.0.1"), "eingerichtet")
for t in ("{}", '{"port": 443}', '{"port": "4433"}', '{"port": true}', "[]", "x"):
    (d / "rand/vpn.json").write_text(t)
    check(v.einstellung() is None, f"aus bei {t}")

b = v.Bremse()
check([b.darf("a") for _ in range(31)] == [True] * 30 + [False] and b.darf("b"), "30 neue je Minute und Absender, andere nicht betroffen")
for _ in range(30):
    b.weg("a")
check("a" not in b.offen and not b.darf("a"), "geschlossen, die Minute zählt weiter")


async def lauf():
    class Echo(asyncio.DatagramProtocol):
        absender = set()

        def connection_made(self, t):
            self.t = t

        def datagram_received(self, x, a):
            self.absender.add(a)
            self.t.sendto(x[::-1], a)

    class Telefon(asyncio.DatagramProtocol):
        def __init__(self):
            self.da = asyncio.Queue()

        def datagram_received(self, x, _a):
            self.da.put_nowait(x)

    async def echo(r, w):
        w.write((await r.read(99))[::-1])
        await w.drain()
        w.close()

    loop = asyncio.get_running_loop()
    ziel = await asyncio.start_server(echo, "127.0.0.1", 0)
    tcp = v.Tcp("127.0.0.1", ziel.sockets[0].getsockname()[1])
    weg = await asyncio.start_server(tcp.bedienen, "127.0.0.1", 0)
    r, w = await asyncio.open_connection(*weg.sockets[0].getsockname())
    w.write(b"abc")
    check(await asyncio.wait_for(r.read(), 3) == b"cba", "TCP hin und zurück, Ende wird weitergegeben")
    await asyncio.sleep(0.1)
    check(not tcp.bremse.offen and not tcp.laufend, "TCP aufgeräumt")

    zt, _ = await loop.create_datagram_endpoint(Echo, local_addr=("127.0.0.1", 0))
    v.UDP_PORT = zt.get_extra_info("sockname")[1]
    ut, udp = await loop.create_datagram_endpoint(lambda: v.Udp("127.0.0.1"), local_addr=("127.0.0.1", 0))
    hier = ut.get_extra_info("sockname")
    for n in (1, 2):
        t, p = await loop.create_datagram_endpoint(Telefon, remote_addr=hier)
        t.sendto(b"kein DTLS")
        t.sendto(b"\x16\xfe%d" % n)
        t.sendto(b"\x17\xfe%d" % n)
        check({await asyncio.wait_for(p.da.get(), 3) for _ in range(2)} == {b"%d\xfe\x16" % n, b"%d\xfe\x17" % n} and p.da.empty(), f"UDP Telefon {n}, Fremdes verworfen")
    check(len(Echo.absender) == 2 and len(udp.wege) == 2, "je Telefon ein eigener Weg zum Gateway")
    udp.aufraeumen()
    check(len(udp.wege) == 2, "bleibt, solange Pakete kommen")
    for x in udp.wege.values():
        x.zuletzt -= v.UDP_STILL + 1
    udp.aufraeumen()
    check(not udp.wege and not udp.bremse.offen, "still: frei")

asyncio.run(lauf())
print("test_rand_vpn: ok")
