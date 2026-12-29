#!/usr/bin/env python3
"""Zentraler Push-Dienst: hält sich selbst auf der neuesten Version aus main (Dienst update, Container telrise-push-update).

Der Ablauf ist der des Rand-Proxys (rand_update.py): Stack-Datei der Version von GitHub, Images holen, starten, prüfen,
bei einem Fehler zurück, zuletzt sich selbst über einen Nachfolger ersetzen. Anders ist nur, woher die Version kommt:
alle ABFRAGE s fragt der Dienst GitHub nach den letzten Commits auf main und nimmt den neuesten, für den es beide Images
gibt. Nie eine ältere als die laufende. Von selbst nur im Zeitfenster UPDATE_ZEIT (Standard 02:00-05:00, Zeitzone TZ), weil
iPhones während des Neustarts einige Sekunden lang nicht geweckt werden; „Jetzt aktualisieren“ wirkt sofort.

Zwei Volumes verbinden ihn mit der Oberfläche: /wunsch/update.json schreibt die Zentrale ({"auto", "jetzt"}), /stand/update.json
schreibt dieser Dienst ({"version", "ziel", "stand", "zeit"}). Darin steht nie etwas Geheimes. Die .env mit dem OIDC-Secret
liegt nur in /data/update. Der Dienst hat docker.sock, aber keinen offenen Port. Nur Standardbibliothek.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

os.environ["UPDATE_ART"] = "portainer"
import rand_update as ru  # noqa: E402
from rand_update import Fehler, log  # noqa: E402

ru.STACK = "push-zentrale/docker-compose.yml"
ru.SKRIPT = "/usr/local/bin/push_update.py"
ru.ICH = "telrise-push-update"
ru.HAUPT = "telrise-push-zentrale"
ru.IMAGES = ("telrise-push-relay", "telrise-kamailio")
ru.VARIABLEN = ("IMAGE_PREFIX", "PUSH_HOST", "OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "OIDC_GRUPPE",
                "RELAY_LIMIT_MINUTE", "RELAY_TOKEN_TAGE", "RELAY_PROXY_NETZE", "F2B", "F2B_IGNOREIP", "F2B_WEB_MAXRETRY",
                "F2B_WEB_FINDTIME", "F2B_WEB_BANTIME", "UPDATE_ZEIT", "TELRISE_REPO", "UPDATE_QUELLE", "UPDATE_SIGNATUR")

WUNSCH = Path(os.environ.get("UPDATE_WUNSCH", "/wunsch/update.json"))
STAND = Path(os.environ.get("UPDATE_STAND", "/stand/update.json"))
REPO = os.environ.get("TELRISE_REPO", "").strip() or "Twiederh/telrise"
ABFRAGE = ru._zahl("UPDATE_ABFRAGE", 1800)
REGISTRY_ARTEN = ", ".join(("application/vnd.oci.image.index.v1+json", "application/vnd.oci.image.manifest.v1+json",
                            "application/vnd.docker.distribution.manifest.list.v2+json",
                            "application/vnd.docker.distribution.manifest.v2+json"))


def fenster(text: str) -> tuple[int, int]:
    """„02:00-05:00“ → Minuten des Tages; ungültig: Standard"""
    m = re.fullmatch(r"\s*([01]?\d|2[0-3]):([0-5]\d)\s*-\s*([01]?\d|2[0-3]):([0-5]\d)\s*", text or "")
    return (int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])) if m else (120, 300)


def im_fenster(f: tuple[int, int], jetzt: float | None = None) -> bool:
    """Auch über Mitternacht; gleicher Anfang und Ende = immer"""
    t = time.localtime(jetzt)
    m, (von, bis) = t.tm_hour * 60 + t.tm_min, f
    return von <= m < bis if von < bis else m >= von or m < bis


def _abruf(url: str, kopf: dict | None = None, methode: str = "GET") -> bytes:
    a = urllib.request.Request(url, headers={"User-Agent": "telrise-push-update", **(kopf or {})}, method=methode)
    with urllib.request.urlopen(a, timeout=30) as r:
        return r.read(4 * 1024 * 1024)


def commits() -> list[str]:
    """Letzte Commits auf main, der neueste zuerst"""
    if ru.QUELLE:                      # nur Tests: Datei commits.json neben den Versionen
        roh = _abruf(ru.QUELLE.rstrip("/") + "/commits.json")
    else:
        roh = _abruf(f"https://api.github.com/repos/{REPO}/commits?sha=main&per_page=50", {"Accept": "application/vnd.github+json"})
    return [c["sha"] for c in json.loads(roh) if ru.RE_SHA.fullmatch(str(c.get("sha")))]


def image_da(name: str, sha: str) -> bool:
    """Nur 404 heißt „fehlt“ (kein Build für diesen Commit oder noch nicht fertig), alles andere ist ein Netzfehler"""
    host, _, ns = ru.PREFIX.partition("/")
    schema = "http" if host.startswith("127.0.0.1") else "https"
    kopf = {"Accept": REGISTRY_ARTEN}
    if host == "ghcr.io":
        t = json.loads(_abruf(f"https://ghcr.io/token?scope=repository:{ns}/{name}:pull"))["token"]
        kopf["Authorization"] = f"Bearer {t}"
    try:
        _abruf(f"{schema}://{host}/v2/{ns}/{name}/manifests/{sha}", kopf, "HEAD")
        return True
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise


def neueste(laufend: str | None) -> str | None:
    """Neueste Version mit beiden Images; die laufende, wenn es keine neuere gibt"""
    try:
        for sha in commits():
            if sha == laufend or all(image_da(i, sha) for i in ru.IMAGES):
                return sha
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise Fehler("netz", f"Neueste Version nicht abrufbar ({type(e).__name__})") from None
    return laufend


def gesund(namen: list[str], seit: float) -> bool:
    """Alle Dienste laufen seit STABIL s ohne Neustart, die Zentrale beantwortet /health (Healthcheck des Stacks)"""
    for dienst in namen:
        try:
            cid = ru.compose("ps", "-q", dienst).strip()
        except Fehler:
            return False
        c = ru.behaelter(cid) if cid else None
        z = (c or {}).get("State") or {}
        if z.get("Status") != "running" or (z.get("Health") or {}).get("Status", "healthy") != "healthy":
            return False
        if time.time() - ru.calendar.timegm(time.strptime(z["StartedAt"][:19], "%Y-%m-%dT%H:%M:%S")) < ru.STABIL:
            return False
    return True


ru.gesund = gesund


class Updater(ru.Updater):
    def __init__(self):
        super().__init__()
        self.gefragt = 0.0
        self.ziel = None
        self.zuvor = None              # laufende Version bei der letzten Abfrage

    def melden(self, stand: str, text: str = "") -> None:
        try:
            ru.schreiben(STAND, json.dumps({"version": self.version, "ziel": self.ziel, "stand": stand,
                                            "zeit": int(time.time())}), 0o644)
        except OSError as e:
            log(f"Stand nicht schreibbar ({type(e).__name__})")
        if (stand, text) != self.zuletzt:
            self.zuletzt = (stand, text)
            log(text or stand)

    def runde(self) -> None:
        self.version = ru.tag(ru.behaelter(ru.HAUPT))
        if self.s.get("laeuft"):       # beim letzten Mal unterbrochen oder der Rückweg scheiterte
            neu = self.s["laeuft"].get("neu")
            self.zurueck()
            self.gescheitert(neu)
        self.version = laufend = ru.tag(ru.behaelter(ru.HAUPT))
        if laufend is None:
            return self.melden("unbekannt", "laufende Version unbekannt")
        w = ru.json_lesen(WUNSCH)
        jetzt = w["jetzt"] if isinstance(w.get("jetzt"), int) else 0
        if "jetzt" not in self.s:
            self.s["jetzt"] = 0
        sofort = jetzt > self.s["jetzt"]
        # auch nach einem Wechsel von Hand (Portainer) neu fragen: die gemerkte Version könnte älter sein
        if sofort or laufend != self.zuvor or time.time() - self.gefragt > ABFRAGE:
            if sofort:                 # der Knopf gilt einmal, auch wenn GitHub nicht antwortet
                self.s["jetzt"] = jetzt
                self.s.pop("fehler", None)
                self.merken()
            self.gefragt, self.zuvor, self.ziel = time.time(), laufend, None
            self.ziel = neueste(laufend)
        ziel = self.ziel
        if ziel is None:               # GitHub oder die Registry antwortete nicht, nächste Abfrage nach ABFRAGE s
            return
        if self.s.get("ziel") != ziel:
            self.s["ziel"] = ziel
            self.s.pop("fehler", None)
            self.merken()
        if ziel == laufend:
            self.melden("aktuell", f"Version {laufend[:7]} ist aktuell")
            if ru.tag(ru.behaelter(ru.ICH)) not in (None, laufend) and (ru.ORDNER / "docker-compose.yml").is_file():
                self.selbst_ersetzen(laufend)
            return
        if not sofort:
            if w.get("auto") is False:
                return self.melden("aus", f"Version {ziel[:7]} steht bereit, automatische Updates sind aus")
            f = self.s.get("fehler") or {}
            if f and (f.get("zahl", 0) >= ru.VERSUCHE or time.time() - f.get("zeit", 0) < ru.PAUSE):
                return self.melden(f.get("code", "zurueck"))
            if not im_fenster(fenster(os.environ.get("UPDATE_ZEIT", ""))):
                return self.melden("wartet_zeit", f"Version {ziel[:7]} kommt im nächsten Zeitfenster")
        try:
            self.aktualisieren(laufend, ziel)
        except Fehler as e:
            self.gescheitert(ziel, e.code)
            self.version = ru.tag(ru.behaelter(ru.HAUPT))
            self.melden(e.code, str(e))
            self.zuletzt = (e.code, "")
            return
        self.version = ziel
        self.melden("aktuell", f"Version {ziel[:7]} ist aktuell")


ru.Updater = Updater

if __name__ == "__main__":
    sys.exit(ru.main())
