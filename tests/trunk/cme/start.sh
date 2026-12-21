#!/bin/sh
# Ersatz für die CME: nimmt Anrufe von Kamailio (HOST_IP:5065) an, merkt Nummer, Absender und Codec
cp /opt/telrise/modules.conf /etc/asterisk/modules.conf
printf 'load => app_echo.so\n' >> /etc/asterisk/modules.conf
for f in pjsip extensions manager; do
  sed -e "s|@KENNWORT@|$AMI_SECRET|g" -e "s|@KAMAILIO@|$KAMAILIO|g" "/cme/$f.conf" > "/etc/asterisk/$f.conf"
done
python3 -c 'open("/tmp/ton.alaw", "wb").write(bytes([0x77]) * 32000)'
exec asterisk -f -vv
