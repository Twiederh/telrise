#!/usr/bin/env python3
"""Open-Source-Lizenzen der Apps: erzeugt die Hinweise, die iPhone, Mac, Android und Windows anzeigen.

  lizenzen.py            schreibt Telrise/Core/lizenzen.json, android/…/assets/lizenzen.json und windows/res/lizenzen.txt
  lizenzen.py --pruefen  ändert nichts, Exit 1, wenn eine der Dateien nicht mehr passt

Aufrufen nach jeder Änderung an third_party/fetch.sh, den Abhängigkeiten in android/app/build.gradle.kts oder cacert.pem.
Die Texte kommen aus den Quellen in third_party/src und den Bibliotheken im Gradle-Cache (beides vorher einmal bauen).
"""
import glob
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

WURZEL = Path(__file__).resolve().parents[1]
APP = WURZEL / "softphone"
TP = APP / "third_party"
SRC = TP / "src"
CACHE = Path.home() / ".gradle/caches/modules-2/files-2.1"
JBR = "/Applications/Android Studio.app/Contents/jbr/Contents/Home"

BSD3 = """Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are
met:

    * Redistributions of source code must retain the above copyright
notice, this list of conditions and the following disclaimer.
    * Redistributions in binary form must reproduce the above
copyright notice, this list of conditions and the following disclaimer
in the documentation and/or other materials provided with the
distribution.
    * Neither the name of Google Inc. nor the names of its
contributors may be used to endorse or promote products derived from
this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE."""


def lesen(p):
    return "\n".join(z.rstrip() for z in Path(p).read_text(encoding="utf-8").splitlines()).strip("\n")


def teil(name, version, lizenz, url, text, angepasst=False):
    return {"name": name, "version": version, "lizenz": lizenz, "url": url, "angepasst": angepasst, "text": text}


def versionen():
    return {m[1]: re.sub(r"^(v_?|openssl-)", "", m[2]).replace("_", ".")
            for m in re.finditer(r"^get\s+(\S+)\s+\S+\s+(\S+)", lesen(TP / "fetch.sh"), re.M)}


def urheber(*ordner):
    """Weitere Urheber aus den Köpfen der Quelldateien, die in der Datei LICENSE nicht stehen (ohne E-Mail-Adressen)"""
    namen = set()
    for o in ordner:
        for p in sorted((SRC / o).rglob("*.[ch]")):
            kopf = p.read_text(encoding="utf-8", errors="replace")[:1500]
            for m in re.finditer(r"Copyright \([Cc]\) ([\d, -]*by:(?:\n \*     [^\n]+)+|[^\n\"]*)", kopf):
                z = re.sub(r"\s*(?:<[^>]*>|- \S+@\S+)", "", re.sub(r"\s*\n \*\s*", " ", m[1])).strip()
                z = re.sub(r"^(?:[\d, -]+|by:|\s)+", "", z).strip()
                if z and not re.search(r"Heggestad$|Creytiv|^Richard Aas", z):
                    namen.add(re.sub(r"(?i)^commend\.com$", "Commend.com", z))
    return sorted(namen, key=str.lower)


def sip_schicht(windows=False):
    v = versionen()
    re_text = lesen(SRC / "re/LICENSE") + "\n\nFurther copyright holders named in the source files:\n" + \
        "\n".join(urheber("re/src", "re/include", "re/rem")) + \
        "\n\nCRC32: COPYRIGHT (C) 1986 Gary S. Brown. You may use this program, or\ncode or tables extracted from it, as desired without restriction."
    bs_text = lesen(SRC / "baresip/LICENSE") + "\n\nFurther copyright holders named in the source files:\n" + \
        "\n".join(urheber("baresip/src", "baresip/include", *[f"baresip/modules/{m}" for m in
                          ("g711", "libg722", "opus", "srtp", "wasapi", "coreaudio", "audiounit", "opensles")]))
    ca = re.search(r"certifi (\S+)", (APP / "Telrise/Core/cacert.pem").read_text()[:300])[1]
    return [
        teil("baresip", v["baresip"], "BSD-3-Clause", "https://github.com/baresip/baresip", bs_text, True),
        teil("libre (re)", v["re"], "BSD-3-Clause", "https://github.com/baresip/re", re_text, True),
        teil("Opus", v["opus"], "BSD-3-Clause", "https://opus-codec.org", lesen(SRC / "opus/COPYING")),
        teil("libg722", v["libg722"], "Public Domain / CMU / BSD-2-Clause", "https://github.com/sippy/libg722", lesen(SRC / "libg722/LICENSE")),
        # Windows nimmt OpenSSL aus vcpkg, die Version legt dort nicht fetch.sh fest
        teil("OpenSSL", "3" if windows else v["openssl"], "Apache-2.0", "https://www.openssl.org",
             "Copyright (c) 1998-2026 The OpenSSL Project Authors\nCopyright (c) 1995-1998 Eric A. Young, Tim J. Hudson\nAll rights reserved.\n\n"
             + lesen(SRC / "openssl/LICENSE.txt")),
        teil("Mozilla CA certificates (certifi)", ca, "MPL-2.0", "https://github.com/certifi/python-certifi",
             "The file cacert.pem contains the list of root certificates from Mozilla, as published by the certifi project.\n\n"
             "This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of the MPL was not\n"
             "distributed with this file, You can obtain one at https://mozilla.org/MPL/2.0/.\n\n"
             "Source: https://github.com/certifi/python-certifi and https://hg.mozilla.org/mozilla-central"),
    ]


# --- Android ---

def abhaengigkeiten():
    """(Gruppe, Name, Version) des Release-Builds, mit Android Auto"""
    env = dict(os.environ, ANDROID_HOME=os.environ.get("ANDROID_HOME", str(Path.home() / "Library/Android/sdk")))
    if os.path.isdir(JBR):
        env["JAVA_HOME"] = JBR
    aus = subprocess.run(["./gradlew", "-q", "-Pauto=1", ":app:dependencies", "--configuration", "releaseRuntimeClasspath"],
                         cwd=APP / "android", env=env, capture_output=True, text=True)
    if aus.returncode:
        sys.exit("gradlew: " + aus.stderr[-2000:])
    d = set()
    for z in aus.stdout.splitlines():
        m = re.search(r"--- ([\w.\-]+):([\w.\-]+)(?::(\{strictly )?([\w.\-]+)\}?)?(?: -> (?:([\w.\-]+):([\w.\-]+):)?([\w.\-]+))?", z)
        if m and not z.endswith("(c)"):
            d.add((m[5] or m[1], m[6] or m[2], m[7] or m[4]))
    return sorted(d)


def pom_lizenz(g, a, v, tiefe=0):
    for p in glob.glob(f"{CACHE}/{g}/{a}/{v}/*/*.pom"):
        r = ET.parse(p).getroot()
        ns = {"m": r.tag[1:].split("}")[0]} if r.tag.startswith("{") else {}
        q = "m:" if ns else ""
        namen = [x.findtext(q + "name", "", ns) for x in r.findall(f"{q}licenses/{q}license", ns)]
        if namen:
            return " / ".join(namen)
        e = r.find(q + "parent", ns)
        if e is not None and tiefe < 5:
            return pom_lizenz(*(e.findtext(q + k, "", ns) for k in ("groupId", "artifactId", "version")), tiefe + 1)
    return ""


def lizenz_im_archiv(g, a, v):
    for p in glob.glob(f"{CACHE}/{g}/{a}/{v}/*/*.[aj]ar"):
        z = zipfile.ZipFile(p)
        for n in z.namelist():
            if re.fullmatch(r"(META-INF/)?LICEN[SC]E(\.txt)?", n):
                return z.read(n).decode("utf-8", "replace").strip()
    return ""


GRUPPEN = [   # Anfang der Gruppe, Name, Adresse
    ("androidx.", "AndroidX, Jetpack Compose", "https://developer.android.com/jetpack"),
    ("com.google.firebase", "Firebase", "https://firebase.google.com"),
    ("com.google.android.datatransport", "Firebase", "https://firebase.google.com"),
    ("org.jetbrains.kotlinx", "Kotlin Coroutines", "https://github.com/Kotlin/kotlinx.coroutines"),
    ("org.jetbrains.kotlin", "Kotlin", "https://kotlinlang.org"),
    ("org.jetbrains", "JetBrains Annotations", "https://github.com/JetBrains/java-annotations"),
    ("com.squareup.okio", "Okio", "https://square.github.io/okio"),
    ("com.google.guava", "Guava ListenableFuture", "https://github.com/google/guava"),
    ("com.google.errorprone", "Error Prone Annotations", "https://errorprone.info"),
    ("com.google.auto.value", "AutoValue Annotations", "https://github.com/google/auto"),
    ("com.google.code.findbugs", "JSR 305 Annotations", "https://github.com/findbugsproject/findbugs"),
    ("com.google.j2objc", "J2ObjC Annotations", "https://github.com/google/j2objc"),
    ("javax.inject", "javax.inject (JSR 330)", "https://github.com/javax-inject/javax-inject"),
    ("org.jspecify", "JSpecify", "https://jspecify.dev"),
]


def android():
    apache = lesen(SRC / "openssl/LICENSE.txt")
    frei, google, innen, fehlt = {}, [], {}, []
    for g, a, v in abhaengigkeiten():
        liz = pom_lizenz(g, a, v)
        wer = f"{g}:{a}:{v}"
        if re.search(r"Android Software Development Kit|ML Kit", liz):
            google.append(f"{wer} ({liz})")
        elif "Apache" in liz:
            n, url = next(((n, u) for anf, n, u in GRUPPEN if g.startswith(anf)), (None, None))
            if not n:
                fehlt.append(f"{wer}: Gruppe in GRUPPEN eintragen")
                continue
            frei.setdefault((n, url), []).append(wer)
        elif "protobuf" in a and "BSD" in liz:
            innen["Protocol Buffers"] = "Copyright 2008 Google Inc.  All rights reserved.\n\n" + BSD3
        elif datei := lizenz_im_archiv(g, a, v):       # z. B. MIT: der Text liegt in der Bibliothek selbst
            innen[f"{a} {v}"] = datei
        elif not liz and not glob.glob(f"{CACHE}/{g}/{a}/{v}"):
            fehlt.append(f"{wer}: nicht im Gradle-Cache, erst bauen")
        else:
            fehlt.append(f"{wer}: unbekannte Lizenz {liz!r}")
        # Google legt die Lizenzen dessen, was in seinen Bibliotheken steckt, in die AAR-Datei
        for p in glob.glob(f"{CACHE}/{g}/{a}/{v}/*/*.aar"):
            z = zipfile.ZipFile(p)
            if "third_party_licenses.txt" in z.namelist():
                t = z.read("third_party_licenses.txt")
                for n, o in json.loads(z.read("third_party_licenses.json")).items():
                    innen.setdefault(n, t[o["start"]:o["start"] + o["length"]].decode("utf-8", "replace").strip())
    if fehlt:
        sys.exit("\n".join(fehlt))
    teile = [teil(n, "", "Apache-2.0", url, "Libraries:\n" + "\n".join(l) + "\n\n" + apache) for (n, url), l in sorted(frei.items(), key=lambda x: x[0][0].lower())]
    teile.append(teil("Google Play services, ML Kit", "", "Android SDK License, ML Kit Terms of Service", "https://developers.google.com/android/guides/overview",
                      "These libraries from Google are not open source. They are used under the following terms:\n"
                      "https://developer.android.com/studio/terms.html\nhttps://developers.google.com/ml-kit/terms\n\nLibraries:\n" + "\n".join(google)
                      + "\n\nThe open-source components inside them are listed below."))
    # gleiche Texte zusammenfassen: ein Eintrag je Text
    nach_text = {}
    for n, t in innen.items():
        nach_text.setdefault("\n".join(z.rstrip() for z in t.splitlines()), []).append(n)
    for t, namen in sorted(nach_text.items(), key=lambda x: min(x[1], key=str.lower).lower()):
        namen.sort(key=lambda n: (n.startswith("Apache"), n.lower()))       # ein Eintrag heißt nur „Apache-2.0“
        kurz = namen[0] if len(namen) == 1 else f"{namen[0]} (+{len(namen) - 1})"
        art = ("Apache-2.0" if "Apache License" in t else "MIT" if "Permission is hereby granted, free of charge" in t
               else "BSD" if "Redistribution and use in source and binary forms" in t else "")
        teile.append(teil(kurz, "", art, "", ("Components:\n" + "\n".join(namen) + "\n\n" if len(namen) > 1 else "") + t))
    return teile


def telrise():
    return teil("Telrise Softphone", "", "MIT", "https://telrise.de", lesen(WURZEL / "LICENSE"))


def als_json(teile):
    return json.dumps(teile, ensure_ascii=False, indent=1) + "\n"


def als_text(teile):
    strich = "=" * 78
    kopf = ["Telrise Softphone", "", "Open-Source-Lizenzen / Open-source licenses", ""]
    kopf += [f"  {t['name']} {t['version']}".rstrip() + f" – {t['lizenz']}" for t in teile]
    aus = ["\n".join(kopf)]
    for t in teile:
        aus.append("\n".join(x for x in (strich, f"{t['name']} {t['version']}".strip(), t["lizenz"], t["url"],
                                         "Für Telrise angepasst / modified for Telrise" if t["angepasst"] else "", strich) if x) + "\n\n" + t["text"])
    return "\n\n\n".join(aus) + "\n"


def main():
    ziele = {
        APP / "Telrise/Core/lizenzen.json": als_json([telrise()] + sip_schicht()),
        APP / "android/app/src/main/assets/lizenzen.json": als_json([telrise()] + sip_schicht() + android()),
        APP / "windows/res/lizenzen.txt": als_text([telrise()] + sip_schicht(windows=True)),
    }
    alt = [p for p, t in ziele.items() if not p.exists() or p.read_text(encoding="utf-8") != t]
    if "--pruefen" in sys.argv:
        for p in alt:
            print("veraltet:", p.relative_to(WURZEL))
        sys.exit(1 if alt else 0)
    for p in alt:
        p.write_text(ziele[p], encoding="utf-8")
        print("geschrieben:", p.relative_to(WURZEL))


if __name__ == "__main__":
    main()
