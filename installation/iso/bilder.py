"""Fasst die einzeln geladenen Images zu einem OCI-Layout zusammen (gemeinsame Schichten nur einmal).

python3 bilder.py <lager> <ziel> "<alle Referenzen>" "<Referenzen des Proxys>"
Je Rolle (server, proxy) entstehen index-<rolle>.json und blobs-<rolle>.txt; der Installer kopiert nur diese Dateien.
"""
import json
import os
import shutil
import sys

lager, ziel, alle, proxy = sys.argv[1], sys.argv[2], sys.argv[3].split(), sys.argv[4].split()
os.makedirs(f"{ziel}/blobs/sha256")
eintrag, blobs = {}, {}
for ref in alle:
    d = f"{lager}/" + ref.replace("/", "_").replace(":", "_")
    m = json.load(open(f"{d}/index.json"))["manifests"][0]
    m["annotations"] = {"io.containerd.image.name": ref, "org.opencontainers.image.ref.name": ref.rsplit(":", 1)[1]}
    eintrag[ref] = m
    manifest = json.load(open(f"{d}/blobs/" + m["digest"].replace(":", "/")))
    blobs[ref] = [m["digest"], manifest["config"]["digest"]] + [s["digest"] for s in manifest["layers"]]
    for b in blobs[ref]:
        q = "blobs/" + b.replace(":", "/")
        if not os.path.exists(f"{ziel}/{q}"):
            shutil.copyfile(f"{d}/{q}", f"{ziel}/{q}")
with open(f"{ziel}/oci-layout", "w") as f:
    f.write('{"imageLayoutVersion":"1.0.0"}')
for rolle, refs in (("server", alle), ("proxy", proxy)):
    with open(f"{ziel}/index-{rolle}.json", "w") as f:
        json.dump({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json",
                   "manifests": [eintrag[r] for r in refs]}, f)
    with open(f"{ziel}/blobs-{rolle}.txt", "w") as f:
        f.write("\n".join(sorted({"blobs/" + b.replace(":", "/") for r in refs for b in blobs[r]})) + "\n")
