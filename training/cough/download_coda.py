"""Download the CODA TB DREAM solicited-cough training set from Synapse (project syn31472953).

Access: a certified AND validated Synapse account that submitted an intended-data-use statement and accepted the
dataset terms (no sharing, no attempt to identify participants). Token: a Synapse personal access token in
SYNAPSE_AUTH_TOKEN (the radai-train Cloud Run job reads Secret Manager secret `synapse-token`).
Fetches the metadata tables and the solicited coughs (~0.43 GB); skips the 31.6 GB longitudinal recordings.

    python training/cough/download_coda.py --list   # print the project tree (ids, sizes)
    python training/cough/download_coda.py          # download into $RADAI_DATA_DIR/cough/coda
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import DATA_DIR  # noqa: E402

PROJECT = "syn31472953"
OUT = DATA_DIR / "cough" / "coda"
TABLE_EXT = (".csv", ".tsv", ".txt", ".xlsx", ".json", ".md", ".pdf")


def login():
    import synapseclient

    tok = os.getenv("SYNAPSE_AUTH_TOKEN")
    if not tok:
        sys.exit("SYNAPSE_AUTH_TOKEN is not set (Synapse personal access token, view + download scopes)")
    syn = synapseclient.Synapse(skip_checks=True)
    syn.login(authToken=tok, silent=True)
    return syn


def walk(syn, parent: str, path: Path = Path(), depth: int = 0, max_depth: int = 6):
    for c in syn.getChildren(parent, includeTypes=["folder", "file"]):
        p = path / c["name"]
        yield p, c, depth
        if c["type"].endswith("Folder") and depth < max_depth:
            yield from walk(syn, c["id"], p, depth + 1, max_depth)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--project", default=PROJECT)
    a = ap.parse_args()
    syn = login()
    if a.list:
        for p, c, d in walk(syn, a.project, max_depth=3):
            print(f"{'  ' * d}{c['id']:14s} {c['type'].split('.')[-1]:12s} {p.name}")
        return
    import synapseutils

    OUT.mkdir(parents=True, exist_ok=True)
    got = []
    for p, c, _ in walk(syn, a.project):
        name = p.name.lower()
        if "longitud" in str(p).lower():
            continue
        if c["type"].endswith("Folder") and "solicit" in name:
            print(f"sync {p} ({c['id']})", flush=True)
            files = synapseutils.syncFromSynapse(syn, c["id"], path=str(OUT / p), ifcollision="keep.local")
            got.append({"path": str(p), "id": c["id"], "files": len(files)})
        elif c["type"].endswith("FileEntity") and name.endswith(TABLE_EXT):
            f = syn.get(c["id"], downloadLocation=str(OUT / p.parent), ifcollision="keep.local")
            got.append({"path": str(p), "id": c["id"], "file": Path(f.path).name})
    (OUT / "download_manifest.json").write_text(json.dumps(got, indent=1))
    print(f"downloaded {len(got)} items into {OUT}")


if __name__ == "__main__":
    main()
