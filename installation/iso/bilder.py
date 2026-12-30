"""Fasst die einzeln geladenen Images zu einem OCI-Layout zusammen (gemeinsame Schichten nur einmal).

Die Schichten werden von gzip auf zstd umkomprimiert, sonst passt das ISO nicht unter die 2 GiB, die GitHub je Datei
annimmt. Der Inhalt bleibt gleich (diffIDs in der Konfiguration), nur die Prüfsummen der Dateien sind andere als in der
Registry. Fertige Schichten bleiben in <lager>/../zstd.

python3 bilder.py <lager> <ziel> "<alle Referenzen>" "<Referenzen des Proxys>"
Je Rolle (server, proxy) entstehen index-<rolle>.json und blobs-<rolle>.txt; der Installer kopiert nur diese Dateien.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

lager, ziel, alle, proxy = sys.argv[1], sys.argv[2], sys.argv[3].split(), sys.argv[4].split()
os.makedirs(f"{ziel}/blobs/sha256")
eintrag, blobs = {}, {}
zstd = os.path.join(os.path.dirname(lager), "zstd")
os.makedirs(zstd, exist_ok=True)
OCI = "application/vnd.oci.image."


def pfad(ref, digest):
    return f"{lager}/" + ref.replace("/", "_").replace(":", "_") + "/blobs/" + digest.replace(":", "/")


def summe(datei):
    with open(datei, "rb") as f:
        return "sha256:" + hashlib.file_digest(f, "sha256").hexdigest()


def umkomprimieren(quelle, digest):
    """gzip-Schicht -> zstd, einmal je Schicht"""
    ziel_z = f"{zstd}/{digest.split(':')[1]}"
    if not os.path.exists(ziel_z):
        gz = subprocess.Popen(["gzip", "-dc", quelle], stdout=subprocess.PIPE)
        subprocess.run(["zstd", "-q", "-f", "-19", "-T1", "-o", ziel_z + ".neu"], stdin=gz.stdout, check=True)
        if gz.wait():
            raise SystemExit(f"Schicht {digest} nicht lesbar")
        os.replace(ziel_z + ".neu", ziel_z)
    return ziel_z


def ablegen(quelle, digest):
    q = f"{ziel}/blobs/" + digest.replace(":", "/")
    if not os.path.exists(q):
        shutil.copyfile(quelle, q)


schichten = {}                       # Digest in der Registry -> Datei
for ref in alle:
    m = json.load(open(f"{lager}/" + ref.replace("/", "_").replace(":", "_") + "/index.json"))["manifests"][0]
    for s in json.load(open(pfad(ref, m["digest"])))["layers"]:
        if not s["mediaType"].endswith("gzip"):
            raise SystemExit(f"{ref}: Schicht mit unerwartetem Format {s['mediaType']}")
        schichten[s["digest"]] = pfad(ref, s["digest"])
with ThreadPoolExecutor(max(1, (os.cpu_count() or 2) - 1)) as p:
    neu = dict(zip(schichten, p.map(lambda d: umkomprimieren(schichten[d], d), schichten)))
summen = {d: (summe(f), os.path.getsize(f), f) for d, f in neu.items()}

for ref in alle:
    m = json.load(open(f"{lager}/" + ref.replace("/", "_").replace(":", "_") + "/index.json"))["manifests"][0]
    manifest = json.load(open(pfad(ref, m["digest"])))
    for s in manifest["layers"]:
        digest, groesse, datei = summen[s["digest"]]
        ablegen(datei, digest)
        s.update(mediaType=OCI + "layer.v1.tar+zstd", digest=digest, size=groesse)
    manifest["mediaType"] = OCI + "manifest.v1+json"
    config = manifest["config"]["digest"]
    ablegen(pfad(ref, config), config)
    text = json.dumps(manifest).encode()
    digest = "sha256:" + hashlib.sha256(text).hexdigest()
    with open(f"{ziel}/blobs/" + digest.replace(":", "/"), "wb") as f:
        f.write(text)
    eintrag[ref] = {"mediaType": manifest["mediaType"], "digest": digest, "size": len(text),
                    "platform": {"architecture": "amd64", "os": "linux"},
                    "annotations": {"io.containerd.image.name": ref,
                                    "org.opencontainers.image.ref.name": ref.rsplit(":", 1)[1]}}
    blobs[ref] = [digest, config] + [s["digest"] for s in manifest["layers"]]
with open(f"{ziel}/oci-layout", "w") as f:
    f.write('{"imageLayoutVersion":"1.0.0"}')
for rolle, refs in (("server", alle), ("proxy", proxy)):
    with open(f"{ziel}/index-{rolle}.json", "w") as f:
        json.dump({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json",
                   "manifests": [eintrag[r] for r in refs]}, f)
    with open(f"{ziel}/blobs-{rolle}.txt", "w") as f:
        f.write("\n".join(sorted({"blobs/" + b.replace(":", "/") for r in refs for b in blobs[r]})) + "\n")
