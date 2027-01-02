**Deutsch** · [English](cisco-vpn.en.md)

# Cisco-Telefone im Homeoffice per VPN

Cisco-Telefone der Reihe 8800 haben einen VPN-Client eingebaut. Damit telefonieren sie von zu Hause, als stünden sie im Büro, und
brauchen dort nur Internet. Telrise bringt die Gegenstelle mit (ocserv, AnyConnect-Protokoll).

Andere Telefone können das nicht. Für sie und für Standorte mit mehreren Telefonen gibt es den Standort-Proxy.

> Mit einem echten Telefon ist das noch nicht erprobt. Testen Sie erst mit einem Gerät, das Sie zurückholen können.

## Einrichten

1. Im Tab **Module** „VPN für Cisco-Telefone“ einschalten.
2. **TCP 4433** und **UDP 443** erreichbar machen. Über UDP läuft die Sprache. Der TCP-Port ist einstellbar, UDP 443 nicht.
   - **Mit Proxy:** Beide Ports in der Firewall des Proxys öffnen, bei mehreren Proxys an jedem. Steht ein Proxy hinter einem Router,
     dort auf den Proxy weiterleiten. Er reicht das VPN durch den Tunnel an den aktiven Telrise-Server weiter, der selbst aus dem
     Internet nicht erreichbar sein muss. Entschlüsselt wird erst dort.
   - **Ohne Proxy:** Beide Ports am Router auf den Telrise-Server weiterleiten.
3. Im Tab **Cisco-Telefone**, Karte „VPN für Telefone“, den Namen eintragen, der aus dem Internet auf den Proxy bzw. den Router zeigt.

## Ein Telefon mit nach Hause nehmen

1. Telefon im eigenen Netz anschließen und in der Karte das VPN einschalten. Es startet neu und lädt die Einstellungen.
2. Am Telefon in den Administratoreinstellungen unter IPv4 den alternativen TFTP-Server einschalten und die IP-Adresse des
   Telrise-Servers eintragen. Sonst sucht es zu Hause vergeblich nach seinen Einstellungen.
3. Zu Hause anschließen, am Telefon das VPN öffnen, Benutzername und Kennwort eingeben (Knopf „Zugang anzeigen“, nur Ziffern). Das
   Telefon merkt sich beides.

Erreicht das Telefon den Telrise-Server direkt, bleibt das VPN aus. Im Büro ist also nichts umzustellen.

## Gut zu wissen

- Über das VPN erreicht ein Telefon nur die Telefonie, nicht die Weboberfläche und nicht Ihr Netz.
- Ändern sich Adresse oder Port, müssen die Telefone einmal ins eigene Netz zurück.
- Das Netz zu Hause darf nicht denselben Adressbereich haben wie das im Büro.
- Ein verlorenes Telefon: VPN in der Karte ausschalten, es wird sofort getrennt. Das Kennwort des Geräts ändern Sie am besten auch.
- Bei zwei Servern kennt das Telefon ohne gemeinsame Adresse nur den Hauptserver. Fällt er aus, ist es nicht erreichbar.
- Läuft auf dem Proxy schon ein Traefik mit HTTP/3, belegt er UDP 443. Dann HTTP/3 dort ausschalten, sonst läuft die Sprache über TCP.

## Zwei Server

Mit einer gemeinsamen Adresse (Tab Redundanz) läuft das VPN nach einem Ausfall am zweiten Server weiter: Über einen Proxy ist dafür nichts weiter einzustellen, ohne Proxy leiten Sie UDP 443 und den TCP-Port im Router auf die gemeinsame Adresse. Als TFTP-Server am Telefon gilt dann die gemeinsame Adresse. Die Telefone müssen ihre Telefondatei danach einmal neu laden.
