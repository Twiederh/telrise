#!/usr/bin/env python3
"""Baut die englischen Seiten (en/…) aus den deutschen und der Übersetzung englisch.json.

  python3 werkzeug/englisch.py           baut alle Seiten; fehlt eine Übersetzung, wird sie genannt und nichts geschrieben
  python3 werkzeug/englisch.py --liste   nennt nur die Texte ohne Übersetzung

Nach jeder Änderung an einer deutschen Seite: fehlende Texte in englisch.json ergänzen, neu bauen.
Schlüssel ist der deutsche Text; Links und Auszeichnungen darin stehen als <1>…</>, <2>…</> (Reihenfolge im deutschen Text).
"""
import json, posixpath, re, sys
from pathlib import Path

import versionen

WEB = Path(__file__).resolve().parent.parent
TEXTE = Path(__file__).with_name("englisch.json")
SEITEN = {"": "en", "leistungsmerkmale": "en/features", "anforderungen": "en/requirements", "support": "en/support",
          "datenschutz": "en/privacy", "impressum": "en/legal-notice", "kontakt": "en/contact",
          "versionen": "en/release-notes"}
BLOG = "https://thowiecon.de/projekt.php?slug=freeware-open-source-telefonanlage"
BLOG_EN = "https://thowiecon.de/projekt.php?slug=free-open-source-phone-system"
ANGEBOT, ANGEBOT_EN = "https://thowiecon.de/telrise-support.html", "https://thowiecon.de/en/telrise-support.html"
STORE, STORE_EN = "https://apps.apple.com/de/", "https://apps.apple.com/us/"

# Diese Tags gehören zum Text, alle übrigen trennen ihn
INNEN = r'<a [^>]*>|</a>|<span class="mono">|</span>|<b>|</b>|<br>'
TRENNER = re.compile(r'<li><b>|</b><span>|</span></li>|</b></li>|<style>.*?</style>|<script\b.*?</script>|<!--.*?-->'
                     r'|<(?!(?:a |/a>|span class="mono">|/span>|b>|/b>|br>))[^>]*>', re.S)
fehlt = []


def uebersetzen(text, texte):
    """texte: deutsch -> englisch; "<Seite>|<deutsch>" geht vor (gleiches Wort, andere Bedeutung)"""
    kern = text.strip()
    if not re.search(r"[A-Za-zÄÖÜäöü]", re.sub(r"<[^>]*>", "", kern)):
        return text
    tags = []
    def merken(m):
        tags.append(m[0])
        return f"<{len(tags)}>"
    k = re.sub(r"</(?:a|span)>", "</>", re.sub(r'<a href="mailto:[^>]*>[^<]*</a>|<a [^>]*>|<span class="mono">', merken, kern))
    k = re.sub(r"\s+", " ", k)
    en = texte.get(f"{texte['']}|{k}", texte.get(k))
    if en is None:
        if k not in fehlt:
            fehlt.append(k)
        return text
    if sorted(re.findall(r"<\d+>|</>", k)) != sorted(re.findall(r"<\d+>|</>", en)):
        sys.exit(f"Tags passen nicht: {k!r} -> {en!r}")
    offen = []
    def zurueck(m):
        if m[0] == "</>":
            return f"</{offen.pop() if offen else 'span'}>"
        t = tags[int(m[1]) - 1]
        if t.endswith("</a>"):       # E-Mail-Adresse, bleibt ganz
            return t
        offen.append("a" if t.startswith("<a") else "span")
        return t
    vorn = text[:len(text) - len(text.lstrip())]
    hinten = text[len(text.rstrip()):]
    return vorn + re.sub(r"<(\d+)>|</>", zurueck, en) + hinten


def seite(de, en, texte):
    texte[""] = de
    html = (WEB / de / "index.html").read_text()
    html, n = re.subn(r'<span class="sprache".*?</span>', "<!--sprache-->", html)
    if n != 1:
        sys.exit(f"{de or 'Startseite'}: Umschalter fehlt")
    # Leiste, Sprungmarken und Fußzeile: jeder Link für sich
    aus, pos = [], 0
    muster = re.compile(r'(<nav>.*?</nav>|<div class="sprung">.*?</div>|<footer>.*?</footer>)', re.S)
    def teile(t):
        r, p = [], 0
        for m in TRENNER.finditer(t):
            r += [uebersetzen(t[p:m.start()], texte), m[0]]
            p = m.end()
        return "".join(r + [uebersetzen(t[p:], texte)])
    for stueck in muster.split(html):
        if muster.fullmatch(stueck):
            stueck = re.sub(r"(<a [^>]*>)([^<]+)(</a>)", lambda m: m[1] + uebersetzen(m[2], texte) + m[3], stueck)
            aus.append(stueck)
        else:
            aus.append(teile(stueck))
    html = "".join(aus)
    html = re.sub(r'(<meta name="description" content="|aria-label=")([^"]+)(")',
                  lambda m: m[1] + uebersetzen(m[2], texte) + m[3], html)
    html = html.replace('<html lang="de">', '<html lang="en">')
    html = html.replace("<!--sprache-->", '<span class="sprache" role="group" aria-label="Language">'
                        '<a href="@DE@" hreflang="de" lang="de" title="Deutsch">DE</a><b aria-current="true" title="English">EN</b></span>')

    # Verweise auf den neuen Ort umrechnen
    def verweis(m):
        ziel = m[2]
        if ziel == "@DE@":
            return f'{m[1]}="{posixpath.relpath(de or ".", en)}/"'
        if ziel == BLOG:
            return f'{m[1]}="{BLOG_EN}"'
        if ziel == ANGEBOT:
            return f'{m[1]}="{ANGEBOT_EN}"'
        if ziel.startswith(STORE):
            return f'{m[1]}="{ziel.replace(STORE, STORE_EN)}"'
        if "/blob/main/docs/" in ziel and ziel.endswith(".md"):       # Anleitungen gibt es als x.md und x.en.md
            return f'{m[1]}="{ziel[:-3]}.en.md"'
        if re.match(r"https?:|mailto:|#", ziel):
            return m[0]
        pfad, rest = re.match(r"([^?#]*)(.*)", ziel).groups()
        absolut = posixpath.normpath(posixpath.join(de, pfad))
        absolut = "" if absolut == "." else absolut
        if absolut in SEITEN:
            neu = posixpath.relpath(SEITEN[absolut], en) + "/"
        else:
            neu = posixpath.relpath(absolut, en) + ("/" if pfad.endswith("/") else "")
            if absolut.startswith("video/"):
                neu = neu.replace("-de.", "-en.")
            if absolut.startswith("demo/"):
                rest = "?lang=en" + rest
        return f'{m[1]}="{neu}{rest}"'
    html = re.sub(r'\b(href|src|action|poster)="([^"]+)"', verweis, html)
    if de == "kontakt":
        html = html.replace('  <!-- Falle', '  <input type="hidden" name="sprache" value="en">\n  <!-- Falle')
    return html


if __name__ == "__main__":
    texte = json.loads(TEXTE.read_text()) if TEXTE.exists() else {}
    texte.update(versionen.bauen())     # Release Notes, Texte in versionen.json
    fertig = {en: seite(de, en, texte) for de, en in SEITEN.items()}
    if fehlt:
        print("\n".join(fehlt))
        sys.exit(0 if "--liste" in sys.argv else f"{len(fehlt)} Texte ohne Übersetzung, nichts geschrieben")
    if "--liste" not in sys.argv:
        for en, html in fertig.items():
            (WEB / en).mkdir(parents=True, exist_ok=True)
            (WEB / en / "index.html").write_text(html)
        print(f"{len(fertig)} Seiten gebaut")
