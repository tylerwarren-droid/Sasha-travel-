"""Sasha 427 · RE-VENDOR kanoe_contract — mechanically, from an agapi checkout at one commit. Nothing is typed by hand: the files are
AgAPI's bytes (git show), the version is the package's own (kanoe_contract.CONTRACT_VERSION / AGAPI_MANIFEST.json), the sums are
computed. CR 238: the package carries the ONE request builder (build_request), so Sasha vendors only the package, its MANIFEST and the
vectors its tests sign against — never the spec it was generated from.

    python3 scripts/vendor_kanoe_contract.py <path to agapi checkout> <commit>"""
from __future__ import annotations

import hashlib
import json
import pathlib
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parents[1] / "kanoe_contract"
PACKAGE = {"__init__.py": "packages/kanoe-contract/python/kanoe_contract/__init__.py",
           "ratchet.py": "packages/kanoe-contract/python/kanoe_contract/ratchet.py",
           "AGAPI_MANIFEST.json": "packages/kanoe-contract/MANIFEST.json"}
VECTORS = {"vectors/whatsapp_card.json": "spec/ext/vectors/whatsapp_card.json"}   # what Sasha's tests sign against (test_s378)


def main(agapi: str, ref: str) -> None:
    git = lambda *a: subprocess.run(["git", "-C", agapi, *a], check=True, capture_output=True).stdout   # noqa: E731
    commit = git("rev-parse", f"{ref}^{{commit}}").decode().strip()
    shutil.rmtree(HERE, ignore_errors=True)
    sums = {"files": {}, "vectors": {}}
    for group, table in (("files", PACKAGE), ("vectors", VECTORS)):
        for dest, src in table.items():
            data = git("show", f"{commit}:{src}")
            (HERE / dest).parent.mkdir(parents=True, exist_ok=True)
            (HERE / dest).write_bytes(data)
            sums[group][dest] = hashlib.sha256(data).hexdigest()
    (HERE / "VENDORED.json").write_text(json.dumps({"source": "agapi packages/kanoe-contract/ (+ spec/ext/vectors for the vectors)",
                                                    "agapi_commit": commit, **sums}, indent=1) + "\n")
    print(f"vendored kanoe_contract {json.loads((HERE / 'AGAPI_MANIFEST.json').read_text())['version']} from agapi {commit[:7]}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
