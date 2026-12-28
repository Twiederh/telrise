"""Zertifikat des Mailservers (mail_tls.py) gegen einen echten kleinen SMTP-Server mit STARTTLS: selbst ausgestellt, eigene
Zertifizierungsstelle, falscher Name. Dazu Asterisk (vm-mail.py). Start: tests/run.sh test_mail_tls"""
import datetime, importlib.util, io, os, socket, ssl, sys, tempfile, threading
from email.message import EmailMessage
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from flask import Flask
import mail_tls
import umgebung

d = Path(tempfile.mkdtemp())


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def ausstellen(name, von=None, ca=False):
    k = ec.generate_private_key(ec.SECP256R1())
    n = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    jetzt = datetime.datetime.now(datetime.timezone.utc)
    ak = von[1] if von else k
    b = (x509.CertificateBuilder().subject_name(n).issuer_name(von[0].subject if von else n).public_key(k.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(jetzt - datetime.timedelta(days=1))
         .not_valid_after(jetzt + datetime.timedelta(days=30)).add_extension(x509.BasicConstraints(ca, None), True)
         .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), False)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(k.public_key()), False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ak.public_key()), False))
    return b.sign(ak, hashes.SHA256()), k


def pem(c):
    return c.public_bytes(serialization.Encoding.PEM).decode()


class Smtp:
    """So viel SMTP, wie smtplib braucht"""
    def __init__(self, cert, key):
        f = d / "server.pem"
        f.write_text(pem(cert) + key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()).decode())
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(f)
        self.s = socket.create_server(("127.0.0.1", 0))
        self.port, self.mails = self.s.getsockname()[1], []
        threading.Thread(target=self.lauf, daemon=True).start()

    def lauf(self):
        while True:
            c, _ = self.s.accept()
            try:
                self.gespraech(c)
            except (OSError, ssl.SSLError):
                pass

    def gespraech(self, c):
        c.sendall(b"220 test\r\n")
        r = c.makefile("rb")
        while z := r.readline():
            b = z[:4].upper()
            if b == b"EHLO":
                c.sendall(b"250-test\r\n250-AUTH PLAIN\r\n250 STARTTLS\r\n")
            elif b == b"STAR":
                c.sendall(b"220 los\r\n")
                c = self.ctx.wrap_socket(c, server_side=True)
                r = c.makefile("rb")
            elif b == b"AUTH":
                c.sendall(b"235 ok\r\n")
            elif b == b"DATA":
                c.sendall(b"354 los\r\n")
                t = b""
                while (z := r.readline()) not in (b".\r\n", b""):
                    t += z
                self.mails.append(t)
                c.sendall(b"250 ok\r\n")
            elif b == b"QUIT":
                c.sendall(b"221 ok\r\n")
                return c.close()
            else:
                c.sendall(b"250 ok\r\n")


class Db(dict):
    def put(self, k, v):
        self[k] = v


class Client:
    def aufruf(self, *a):
        return {}


app, db = Flask("t"), Db()
mail_tls.einhaengen(app, db, d)
umgebung.register(app, Client(), d)
c = app.test_client()
os.environ.update(VM_SMTP_HOST="localhost", VM_SMTP_USER="anlage", VM_SMTP_PASSWORD="geheim-x", VM_SMTP_FROM="a@example.com")


def testmail(s):
    os.environ["VM_SMTP_PORT"] = str(s.port)
    r = c.post("/api/umgebung/testmail", json={"an": "b@example.com"})
    return r.status_code, r.get_json()


def vertrauen(ca):
    return c.put("/api/umgebung/mail-zertifikat", json={"ca": ca})


for ca in (True, False):                 # Postfix stellt sich oft eins mit CA:TRUE aus, andere eins ohne
    cert, key = ausstellen("localhost", ca=ca)
    s = Smtp(cert, key)
    vertrauen("")
    code, j = testmail(s)
    z = j.get("mail_zertifikat")
    check(code == 502 and z and z["pem"] == pem(cert) and "Aussteller" in j["error"] and not s.mails, f"selbst ausgestellt (CA {ca}): abgelehnt, Zertifikat gezeigt")
    check(z["fingerabdruck"].replace(":", "").lower() == cert.fingerprint(hashes.SHA256()).hex(), "Fingerabdruck")
    r = vertrauen(z["pem"])
    check(r.status_code == 200 and r.get_json()["zertifikat"]["name"] == "CN=localhost" and testmail(s)[0] == 200 and len(s.mails) == 1, "nach Vertrauen verschickt")

anders = Smtp(*ausstellen("localhost"))
check(testmail(anders)[0] == 502 and not anders.mails, "ein anderes Zertifikat gilt weiter nicht")

stelle = ausstellen("Test CA", ca=True)
s = Smtp(*ausstellen("localhost", von=stelle))
vertrauen(pem(stelle[0]))
check(testmail(s)[0] == 200, "eigene Zertifizierungsstelle")

falsch = Smtp(*ausstellen("mail.example.com", von=stelle))
code, j = testmail(falsch)
check(code == 502 and j["mail_zertifikat"] is None and "localhost" in j["error"], "falscher Name: Vertrauen wird nicht angeboten")

check(vertrauen("kein Zertifikat").status_code == 400 and testmail(s)[0] == 200, "Unsinn abgelehnt, Bisheriges bleibt")

# Asterisk: dieselbe Datei
spec = importlib.util.spec_from_file_location("vm_mail", ROOT / "asterisk" / "vm-mail.py")
vm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vm)
os.environ.update(SMTP_HOST="localhost", SMTP_PORT=str(s.port), SMTP_USER="anlage", SMTP_PASSWORD="x", SMTP_FROM="a@example.com", WHISPER_URL="")
m = EmailMessage()
m["To"], m["Subject"] = "b@example.com", "Test"
m.set_content("Text")


def voicemail(ca):
    os.environ["MAIL_CA"] = str(ca)
    sys.stdin = io.TextIOWrapper(io.BytesIO(m.as_bytes()))
    return vm.main()


n = len(s.mails)
check(voicemail(d / "mail-ca.pem") == 0 and len(s.mails) == n + 1, "Sprachnachricht mit derselben Datei")
check(voicemail(d / "fehlt.pem") == 1 and len(s.mails) == n + 1, "ohne Datei wie bisher abgelehnt")
vertrauen("")
check(not (d / "mail-ca.pem").exists() and testmail(s)[0] == 502, "nicht mehr vertrauen")
print("alle Prüfungen bestanden")
