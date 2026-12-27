# Videokonferenz-Brücke (MCU) der Anlage ohne CME: SIP über UDP, Ton G.722/G.711, Bild H.264, Bild aller Teilnehmer
# in einem Fenster, Abschrift über whisper. Kodieren mit VA-API (Intel Quick Sync), wenn /dev/dri da ist, sonst x264.
FROM debian:trixie-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-gi python3-numpy python3-websockets gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 \
        gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
        gstreamer1.0-plugins-ugly gstreamer1.0-libav gstreamer1.0-x \
        mesa-va-drivers vainfo fonts-dejavu-core ca-certificates \
    && if [ "$(dpkg --print-architecture)" = amd64 ]; then apt-get install -y --no-install-recommends intel-media-va-driver; fi \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -u 10001 -m -s /usr/sbin/nologin konferenz \
    && mkdir -p /data && chown 10001:10001 /data

COPY mcu.py webinar.py /app/
WORKDIR /app
USER 10001
ENV PYTHONUNBUFFERED=1
EXPOSE 5060/udp 8097/tcp 8098/tcp
HEALTHCHECK --interval=30s --timeout=5s CMD python3 -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8097/gesund',timeout=3)"
CMD ["python3", "/app/mcu.py"]
