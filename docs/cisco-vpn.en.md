[Deutsch](cisco-vpn.md) · **English**

# Cisco phones in the home office over VPN

Cisco 8800 series phones have a built-in VPN client. With it they work from home as if they were in the office, and all they need there
is internet access. Telrise includes the gateway (ocserv, AnyConnect protocol).

Other phones cannot do this. Use the site proxy for them and for sites with several phones.

> This has not been tried with a real phone yet. Test first with a phone you can bring back.

## Setup

1. In the **Modules** tab, switch on “VPN for Cisco phones”.
2. Make **TCP 4433** and **UDP 443** reachable. Voice runs over UDP. The TCP port can be changed, UDP 443 cannot.
   - **With a proxy:** open both ports in the proxy's firewall, on every proxy if there are several. If a proxy sits behind a router,
     forward them there to the proxy. It passes the VPN through the tunnel to the active Telrise server, which itself does not have
     to be reachable from the internet. Decryption only happens there.
   - **Without a proxy:** forward both ports in the router to the Telrise server.
3. In the **Cisco phones** tab, card “VPN for phones”, enter the name that points to the proxy or the router from the internet.

## Taking a phone home

1. Connect the phone to your own network and switch on the VPN in the card. It restarts and loads its settings.
2. On the phone, open the admin settings, switch on the alternate TFTP server under IPv4 and enter the IP address of the Telrise server.
   Otherwise it looks for its settings in vain at home.
3. Connect it at home, open the VPN on the phone and enter the user name and password (button “Show credentials”, digits only). The phone
   remembers both.

If the phone reaches the Telrise server directly, the VPN stays off. Nothing needs to be changed in the office.

## Good to know

- Through the VPN a phone only reaches telephony, not the web interface and not your network.
- If the address or port changes, the phones have to return to your own network once.
- The home network must not use the same address range as the office network.
- Lost phone: switch off the VPN in the card, it is disconnected immediately. It is best to change the device password as well.
- With two servers and no shared address, the phone only knows the main server. If that fails, the phone cannot be reached.
- If the proxy already runs a Traefik with HTTP/3, it occupies UDP 443. Switch off HTTP/3 there, otherwise voice runs over TCP.

## Two servers

With a shared address (Redundancy tab) the VPN carries on at the second server after a failure: with a proxy nothing else has to be set up; without one, forward UDP 443 and the TCP port in the router to the shared address. The TFTP server on the phone is then the shared address. The phones then have to reload their configuration file once.
