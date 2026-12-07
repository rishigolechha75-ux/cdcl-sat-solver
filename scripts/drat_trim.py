"""Fetch and compile drat-trim, the reference DRAT proof checker.

drat-trim (Wetzler, Heule, Hunt, SAT 2014) is the checker used by the SAT
Competition. Using it next to the built-in checker gives a verification of
UNSAT answers that shares no code with this project. The source is pinned to
a fixed commit and built with the system C compiler into .cache/.
"""

from __future__ import annotations

import shutil
import subprocess
import urllib.request
from pathlib import Path
from typing import Optional

COMMIT = "2e3b2dc0ecf938addbd779d42877b6ed69d9a985"
URL = f"https://raw.githubusercontent.com/marijnheule/drat-trim/{COMMIT}/drat-trim.c"
CACHE = Path(__file__).resolve().parent.parent / ".cache"


def build() -> Optional[Path]:
    """Return the path to a drat-trim binary, or None if it cannot be built."""
    exe = CACHE / "drat-trim"
    if exe.exists():
        return exe
    cc = shutil.which("cc") or shutil.which("gcc")
    if cc is None:
        return None
    CACHE.mkdir(exist_ok=True)
    src = CACHE / "drat-trim.c"
    try:
        with urllib.request.urlopen(URL, timeout=60) as resp:
            src.write_bytes(resp.read())
        subprocess.run([cc, "-O2", "-o", str(exe), str(src)], check=True,
                       capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return exe


def check(exe: Path, cnf_path: Path, proof_path: Path, timeout: float = 120) -> str:
    """Run drat-trim; returns 'VERIFIED', 'NOT VERIFIED' or 'TIMEOUT'."""
    try:
        out = subprocess.run([str(exe), str(cnf_path), str(proof_path), "-t",
                              str(int(timeout))], capture_output=True, text=True,
                             timeout=timeout + 10).stdout
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    if "s VERIFIED" in out:
        return "VERIFIED"
    if "TIMEOUT" in out:
        return "TIMEOUT"
    return "NOT VERIFIED"


if __name__ == "__main__":
    print(build())
