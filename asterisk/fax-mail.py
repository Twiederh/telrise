#!/usr/bin/env python3
"""
fax-mail.py - empfangenes Fax als PDF ablegen und per Mail verschicken

Aufruf aus dem Dialplan (Kontext telrise-fax, Extension h):
  fax-mail.py <datei ohne Endung> <email> <status> <seiten> <fehler> <absender-kennung>
              <anrufer> <faxnummer> <name>

Legt <datei>.pdf und <datei>.json (fuer die Weboberflaeche) ab und loescht das TIFF.
SMTP-Zugang wie bei vm-mail.py (SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM).
"""

from __future__ import annotations

import json
import os
import re
import smtplib
import ssl
import subprocess
import sys
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate
from pathlib import Path

LOG = "/var/log/asterisk/vm-mail.log"

SPRACHEN = Path("/usr/local/share/telrise-sprachen") if Path("/usr/local/share/telrise-sprachen").is_dir() \
    else Path(__file__).resolve().parent / "sprachen"
SPRACHDATEI = Path(os.environ.get("SPRACHDATEI", "/etc/asterisk/telrise/sprache"))


def sprache() -> dict:
    """Übersetzungen der Mail in der Sprache der Anlage (Datei im Ordner von telrise, schreibt telrise); leer = Deutsch"""
    try:
        s = SPRACHDATEI.read_text(encoding="utf-8").strip()
        if s == "de" or not re.fullmatch(r"[a-z]{2}", s):
            return {}
        p = SPRACHEN / f"{s}.json"          # sonst aus einem Sprachpaket (telrise, plugins.py)
        return json.loads((p if p.exists() else SPRACHDATEI.with_name("sprachen") / "asterisk" / p.name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def L(deutsch: str, *werte) -> str:
    t = sprache().get(deutsch) or deutsch
    return re.sub(r"\{(\d)\}", lambda m: str(werte[int(m[1])]) if int(m[1]) < len(werte) else m[0], t)


def log(text: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} fax-mail: {text}"
    print(line, file=sys.stderr, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def send(msg: EmailMessage, rcpt: str) -> None:
    user = os.environ.get("SMTP_USER", "")
    sender = os.environ.get("SMTP_FROM", "") or user
    if not user:
        raise RuntimeError("SMTP_USER fehlt")
    msg["From"] = formataddr(("Fax", sender))
    host = os.environ.get("SMTP_HOST", "smtp.mail.me.com")
    port = int(os.environ.get("SMTP_PORT", "587"))
    ctx = ssl.create_default_context()
    ca = os.environ.get("MAIL_CA", "/etc/asterisk/telrise/mail-ca.pem")      # Mailserver mit eigenem Zertifikat (mail_tls.py)
    if os.path.isfile(ca):
        ctx.load_verify_locations(cafile=ca)
        ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    if port == 465:
        s = smtplib.SMTP_SSL(host, port, timeout=60, context=ctx)
    else:
        s = smtplib.SMTP(host, port, timeout=60)
        s.starttls(context=ctx)
    with s:
        s.login(user, os.environ.get("SMTP_PASSWORD", ""))
        s.send_message(msg, from_addr=sender, to_addrs=[rcpt])


def main(argv: list[str]) -> int:
    args = (argv + [""] * 9)[:9]
    base, email, status, pages, error, station, caller, faxnum, name = args
    if not base:
        log("Aufruf ohne Dateiname")
        return 1
    tif, pdf, meta = Path(base + ".tif"), Path(base + ".pdf"), Path(base + ".json")
    ok = status == "SUCCESS" and tif.exists()
    if tif.exists():
        r = subprocess.run(["tiff2pdf", "-o", str(pdf), "-t", L("Fax von {0}", caller or station or L("unbekannt")), str(tif)],
                           capture_output=True)
        if r.returncode == 0 and pdf.exists():
            tif.unlink(missing_ok=True)
        else:
            log(f"tiff2pdf fehlgeschlagen: {r.stderr.decode(errors='replace')[-200:]}")
    info = {"time": int(time.time()), "number": faxnum, "name": name, "caller": caller, "station": station.strip(),
            "pages": int(pages) if pages.isdigit() else 0, "status": status or "FAILED", "error": error,
            "email": email, "mailed": False}
    if not ok and not pdf.exists():
        log(f"Fax fuer {faxnum} von {caller} nicht empfangen: {status} {error}")
    if email:
        msg = EmailMessage()
        msg["To"] = email
        msg["Date"] = formatdate(localtime=True)
        who = caller or station or L("unbekannt")
        if pdf.exists():
            msg["Subject"] = L("Fax von {0} ({1} Seiten)" if info["pages"] != 1 else "Fax von {0} ({1} Seite)", who, info["pages"])
            body = (L("Neues Fax an {0}.", name or faxnum) + "\n\n" + L("Absender: {0}", who) + "\n"
                    + (L("Kennung: {0}", station) + "\n" if station and station != caller else "")
                    + L("Seiten: {0}", info["pages"]) + "\n" + L("Empfangen: {0} um {1}", *time.strftime("%d.%m.%Y %H:%M").split()) + "\n"
                    + ("" if ok else "\n" + L("Der Empfang war unvollstaendig ({0} {1}).", status, error) + "\n")
                    + "\n" + L("Das Fax ist als PDF angehaengt.") + "\n")
            msg.set_content(body)
            msg.add_attachment(pdf.read_bytes(), maintype="application", subtype="pdf",
                               filename=f"Fax-{time.strftime('%Y-%m-%d-%H%M')}.pdf")
        else:
            msg["Subject"] = L("Fax von {0} nicht empfangen", who)
            msg.set_content(L("Ein Fax an {0} von {1} konnte nicht empfangen werden.", name or faxnum, who) + "\n\n"
                            + L("Status: {0} {1}", status or L("unbekannt"), error) + "\n")
        try:
            send(msg, email)
            info["mailed"] = True
            log(f"Fax-Mail an {email} verschickt ({status}, {info['pages']} Seiten)")
        except Exception as e:
            log(f"Fax-Mail an {email} fehlgeschlagen: {type(e).__name__}: {e}")
    meta.write_text(json.dumps(info, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
