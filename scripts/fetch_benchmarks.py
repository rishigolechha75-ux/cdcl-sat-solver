"""Download SATLIB benchmark families into data/ (not committed).

Source: SATLIB, Holger H. Hoos and Thomas Stuetzle,
https://www.cs.ubc.ca/~hoos/SATLIB/benchm.html . The instances are distributed
freely for research use; the DIMACS families (aim, dubois, pret, hole) come
from the 2nd DIMACS Implementation Challenge.

Usage: python scripts/fetch_benchmarks.py [--families uf50 uuf50 ...]
"""

from __future__ import annotations

import argparse
import io
import sys
import tarfile
import urllib.request
from pathlib import Path

BASE = "https://www.cs.ubc.ca/~hoos/SATLIB/Benchmarks/SAT"
FAMILIES = {
    # name: (url path, expected answer or None if mixed)
    "uf50": ("RND3SAT/uf50-218.tar.gz", "SAT"),
    "uuf50": ("RND3SAT/uuf50-218.tar.gz", "UNSAT"),
    "uf75": ("RND3SAT/uf75-325.tar.gz", "SAT"),
    "uuf75": ("RND3SAT/uuf75-325.tar.gz", "UNSAT"),
    "uf100": ("RND3SAT/uf100-430.tar.gz", "SAT"),
    "uuf100": ("RND3SAT/uuf100-430.tar.gz", "UNSAT"),
    "uf150": ("RND3SAT/uf150-645.tar.gz", "SAT"),
    "uuf150": ("RND3SAT/uuf150-645.tar.gz", "UNSAT"),
    "uf200": ("RND3SAT/uf200-860.tar.gz", "SAT"),
    "uuf200": ("RND3SAT/uuf200-860.tar.gz", "UNSAT"),
    "flat50": ("GCP/flat50-115.tar.gz", "SAT"),
    "aim": ("DIMACS/AIM/aim.tar.gz", None),  # file names say yes/no
    "dubois": ("DIMACS/DUBOIS/dubois.tar.gz", "UNSAT"),
    "pret": ("DIMACS/PRET/pret.tar.gz", "UNSAT"),
    "hole": ("DIMACS/PHOLE/pigeon-hole.tar.gz", "UNSAT"),
}
DATA = Path(__file__).resolve().parent.parent / "data"


def fetch(name: str) -> Path:
    """Download and extract one family; returns its directory."""
    path, _ = FAMILIES[name]
    dest = DATA / name
    if dest.exists() and any(dest.rglob("*.cnf")):
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    print(f"downloading {name} ...", file=sys.stderr)
    with urllib.request.urlopen(f"{BASE}/{path}", timeout=120) as resp:
        blob = resp.read()
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for member in tar.getmembers():
            # Only plain .cnf files, flattened, so no path tricks are possible.
            if member.isfile() and member.name.endswith(".cnf"):
                fh = tar.extractfile(member)
                if fh is not None:
                    (dest / Path(member.name).name).write_bytes(fh.read())
    return dest


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--families", nargs="*", default=list(FAMILIES))
    args = ap.parse_args()
    for name in args.families:
        d = fetch(name)
        print(f"{name}: {len(list(d.glob('*.cnf')))} files in {d}")


if __name__ == "__main__":
    main()
