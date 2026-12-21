#!/bin/sh
# Simulierter Anbieter (AMT=giganetz oder easybell) aus dem Asterisk-Image der Anlage, eigene Konfiguration
cp /opt/telrise/modules.conf /etc/asterisk/modules.conf
printf 'load => res_pjsip_registrar.so\nload => app_echo.so\n' >> /etc/asterisk/modules.conf
# Originate setzt Variablen und schreibt in die AstDB: nur im Test erlaubt
sed -i 's/^\[options\]$/[options]\nlive_dangerously = yes/' /etc/asterisk/asterisk.conf
sed -e "s|@KENNWORT@|$AMI_SECRET|g" -e "s|@ANLAGE_IP@|$ANLAGE_IP|g" -e "s|@KONTO_KENNWORT@|$KONTO_KENNWORT|g" \
  "/amt/pjsip-$AMT.conf" > /etc/asterisk/pjsip.conf
for f in extensions manager; do
  sed -e "s|@KENNWORT@|$AMI_SECRET|g" "/amt/$f.conf" > "/etc/asterisk/$f.conf"
done
# 4 s festes A-law-Byte als Ton
python3 -c 'open("/tmp/ton.alaw", "wb").write(bytes([0x77]) * 32000)'
exec asterisk -f -vv
