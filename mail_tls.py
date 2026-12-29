"""Zertifikat des Mailservers: Hat er keins, das öffentlich gültig ist, lässt sich seinem Zertifikat oder dem einer eigenen
Zertifizierungsstelle vertrauen. Geprüft wird immer, auch der Name; ausschalten geht nicht.

Dokument `mail-tls` = {"ca": PEM}, daraus die Datei mail-ca.pem im Konfigurationsordner. Alle, die Mails verschicken, lesen
sie dort zusätzlich zu den öffentlichen Stellen: telrise (kontext), Asterisk (vm-mail.py, fax-mail.py), Recorder."""
from __future__ import annotations

import nebenlauf
import os
import smtplib
import ssl
import threading
import time
from pathlib import Path

from flask import jsonify, request

DOKUMENT = "mail-tls"
_datei: dict = {}
# Fehler von OpenSSL, gegen die Vertrauen hilft: selbst ausgestellt oder unbekannte Stelle. Bei falschem Namen oder Ablauf nicht
UNBEKANNT = (18, 19, 20, 21)


def kontext() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    d = _datei.get("pfad")
    if d and d.is_file():
        ctx.load_verify_locations(cafile=str(d))
        ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN      # auch ein einzelnes Serverzertifikat darf der Anker sein
    return ctx


def _holen(host: str, port: int) -> str:
    """Zertifikat, das der Mailserver jetzt vorlegt (PEM), ungeprüft und ohne Anmeldung"""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    with (smtplib.SMTP_SSL(host, port, timeout=10, context=ctx) if port == 465 else smtplib.SMTP(host, port, timeout=10)) as s:
        if port != 465:
            s.starttls(context=ctx)
        return ssl.DER_cert_to_PEM_cert(s.sock.getpeercert(True))


def beschreiben(pem: str) -> dict:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    c = x509.load_pem_x509_certificates(pem.encode())[0]
    return {"name": c.subject.rfc4514_string(), "aussteller": c.issuer.rfc4514_string(),
            "bis": c.not_valid_after_utc.strftime("%d.%m.%Y"), "fingerabdruck": c.fingerprint(hashes.SHA256()).hex(":").upper()}


def fehler(e: ssl.SSLCertVerificationError) -> tuple[str, dict | None]:
    """Meldung für die Oberfläche und, wenn Vertrauen hilft, das Zertifikat"""
    host = os.environ.get("VM_SMTP_HOST", "").strip()
    if e.verify_code == 62 or "ostname mismatch" in str(e):
        return f"Das Zertifikat des Mailservers gilt nicht für den Namen {host}. Bitte den Namen eintragen, der im Zertifikat steht.", None
    if e.verify_code == 10:
        return "Das Zertifikat des Mailservers ist abgelaufen.", None
    if e.verify_code not in UNBEKANNT:
        return f"Das Zertifikat des Mailservers ist ungültig: {e.verify_message}", None
    try:
        pem = _holen(host, int(os.environ.get("VM_SMTP_PORT", "587") or 587))
        z = {**beschreiben(pem), "pem": pem}
    except Exception:  # noqa: BLE001 – dann bleibt das Hochladen
        z = None
    return ("Telrise kennt den Aussteller des Zertifikats nicht, das der Mailserver vorlegt. Es ist selbst ausgestellt oder von "
            "einer eigenen Zertifizierungsstelle."), z


def einhaengen(app, db, cfgdir: Path) -> None:
    datei = _datei["pfad"] = Path(cfgdir) / "mail-ca.pem"

    def schreiben() -> None:
        ca = str((db.get(DOKUMENT, {}) or {}).get("ca") or "")
        try:
            if not ca:
                datei.unlink(missing_ok=True)
            elif not datei.exists() or datei.read_text() != ca:
                neu = datei.with_name(".mail-ca.neu")
                neu.write_text(ca)
                neu.chmod(0o644)
                neu.replace(datei)
        except OSError as e:
            print(f"Mailserver: {datei} nicht geschrieben ({type(e).__name__})", flush=True)

    @app.get("/api/umgebung/mail-zertifikat")
    def mail_zertifikat():
        ca = str((db.get(DOKUMENT, {}) or {}).get("ca") or "")
        return jsonify(ok=True, zertifikat=beschreiben(ca) if ca else None)

    @app.put("/api/umgebung/mail-zertifikat")
    def mail_zertifikat_setzen():
        """ca: PEM des Mailservers oder der eigenen Zertifizierungsstelle, leer = nur öffentliche Stellen"""
        from anmeldung import AnmeldungFehler, _ca
        try:
            ca = _ca((request.get_json(silent=True) or {}).get("ca"))
            if ca:
                beschreiben(ca)
        except (AnmeldungFehler, ValueError) as e:
            return jsonify(ok=False, error=str(e) if isinstance(e, AnmeldungFehler) else "Diese Datei ist kein Zertifikat."), 400
        db.put(DOKUMENT, {"ca": ca})
        schreiben()
        return mail_zertifikat()

    schreiben()

    def takt():                      # Zweitserver: bekommt nur das Dokument
        while True:
            time.sleep(60)
            try:
                schreiben()
            except Exception as e:  # noqa: BLE001 – der Faden läuft weiter
                nebenlauf.melden("Mail-Zertifikat nicht geschrieben", e)
    threading.Thread(target=takt, daemon=True, name="mail-tls").start()
