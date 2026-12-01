"""Sasha 434 · RE-VENDOR THE SITE'S SENTENCES for Julia — mechanically, from a luxuryoffseason checkout at one commit. Nothing is typed by
hand: the file is the site's bytes (git show <commit>:lib/said.json), the sum is computed. The site's lib/words.ts reads the same file,
so Julia says what the site says (the count line, "Nothing measured here yet.", the unread sentence).

    python3 scripts/vendor_luxury_said.py <path to luxuryoffseason checkout> <commit>"""
from __future__ import annotations

import hashlib
import json
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parents[1] / "products" / "luxury" / "site_said"
SOURCE = "lib/said.json"


def main(site: str, ref: str) -> None:
    git = lambda *a: subprocess.run(["git", "-C", site, *a], check=True, capture_output=True).stdout   # noqa: E731
    commit = git("rev-parse", f"{ref}^{{commit}}").decode().strip()
    data = git("show", f"{commit}:{SOURCE}")
    json.loads(data)   # the site's own file, as JSON — refused here if it isn't
    HERE.mkdir(parents=True, exist_ok=True)
    (HERE / "said.json").write_bytes(data)
    (HERE / "VENDORED.json").write_text(json.dumps({"source": f"luxuryoffseason {SOURCE}", "site_commit": commit,
                                                    "sha256": hashlib.sha256(data).hexdigest()}, indent=1) + "\n")
    print(f"vendored the site's sentences from luxuryoffseason {commit[:7]}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
