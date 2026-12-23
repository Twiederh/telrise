"""Voicemail per E-Mail (asterisk/vm-mail.py): Abschrift nur mit Whisper, Versand auch ohne sie"""
import importlib.util, io, os, sys, types
from email import policy
from email.parser import BytesParser
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("vm_mail", ROOT / "asterisk" / "vm-mail.py")
vm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vm)
TON = b"RIFF" + bytes(range(256)) * 4


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def vorlage(ordner: str) -> str:
    """Mailtext aus der voicemail.conf, wie app_voicemail ihn einsetzt"""
    zeile = next(z for z in (ROOT / "asterisk" / ordner / "voicemail.conf").read_text().splitlines() if z.startswith("emailbody="))
    return zeile.split("=", 1)[1].replace("\\n", "\n").replace("${VM_NAME}", "Empfang").replace("${VM_CALLERID}", "22") \
        .replace("${VM_MAILBOX}", "22").replace("${VM_MSGNUM}", "1")


gesendet, verbindungen = [], []


class Smtp:
    def __init__(self, host, port, **k):  # noqa: ARG002
        verbindungen.append((host, port))
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def starttls(self, **k): pass
    def login(self, *a): pass
    def send_message(self, msg, from_addr, to_addrs):
        gesendet.append((BytesParser(policy=policy.default).parsebytes(msg.as_bytes()), from_addr, to_addrs))


vm.smtplib.SMTP = Smtp
vm.LOG = "/dev/null"


def lauf(ordner="etc-anlage", whisper=None, **env):
    """whisper: Antworttext, Ausnahme oder None (Dienst nicht eingetragen)"""
    gesendet.clear(), verbindungen.clear()
    for k in ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "WHISPER_URL"):
        os.environ.pop(k, None)
    os.environ.update({"SMTP_HOST": "mail.test", "SMTP_PORT": "587", "SMTP_USER": "konto", "SMTP_FROM": "anlage@mail.test",
                       "SMTP_PASSWORD": "probe", "WHISPER_URL": "", **env})

    def dienst(*a, **k):  # noqa: ARG001
        if isinstance(whisper, Exception):
            raise whisper
        assert whisper is not None, "Whisper gefragt, obwohl nicht eingetragen"
        return io.BytesIO(whisper.encode())
    vm.urllib.request.urlopen = dienst
    if whisper is not None:
        os.environ["WHISPER_URL"] = "http://whisper.test"
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "Voicemail <x@cme.local>", "empfang@mail.test", "Neue Sprachnachricht"
    m.set_content(vorlage(ordner))
    m.add_attachment(TON, maintype="audio", subtype="x-wav", filename="msg0000.wav")
    sys.stdin = types.SimpleNamespace(buffer=io.BytesIO(m.as_bytes()))
    rc = vm.main()
    if not gesendet:
        return rc, "", b""
    post = gesendet[0][0]
    return rc, post.get_body(("plain",)).get_content(), next(post.iter_attachments()).get_payload(decode=True)


rc, text, ton = lauf()
check(rc == 0 and gesendet[0][1:] == ("anlage@mail.test", ["empfang@mail.test"]), "verschickt")
check("Abschrift" not in text and "@@" not in text, f"ohne Whisper kein Abschnitt Abschrift: {text!r}")
check("Sprachnachricht hinterlassen" in text and "Die Aufnahme ist angehängt." in text and "\n\n\n" not in text, "Rest des Textes")
check(ton == TON, "Aufnahme unverändert")
rc, text, ton = lauf(whisper="Bitte um\n Rückruf.")
check(rc == 0 and "Abschrift:\nBitte um Rückruf.\n" in text and ton == TON, "Abschrift im Text")
for ordner in ("etc", "etc-anlage"):
    rc, text, ton = lauf(ordner, whisper=OSError("weg"))
    check(rc == 0 and "Abschrift:\n(keine Abschrift verfuegbar)" in text and ton == TON, f"{ordner}: Whisper scheitert, Mail geht trotzdem")
for fehlt in ("SMTP_USER", "SMTP_HOST"):
    check(lauf(**{fehlt: ""})[0] == 1 and not verbindungen, f"ohne {fehlt}: kein Verbindungsversuch")
check(lauf(SMTP_PORT="")[0] == 0 and verbindungen == [("mail.test", 587)], "leerer Port: 587")
print("ok")
