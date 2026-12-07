"""CNF formulas and the DIMACS file format.

Clauses are stored as lists of non-zero integers in DIMACS convention:
variable ``v`` appears as ``v`` (positive literal) or ``-v`` (negative literal).
The solver converts these to a compact internal encoding; everything that
faces users (files, models, proofs) stays in DIMACS form.
"""

from __future__ import annotations

import gzip
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence


class DimacsError(ValueError):
    """Raised when a DIMACS CNF file is malformed."""


@dataclass
class CNF:
    """A propositional formula in conjunctive normal form.

    Attributes:
        num_vars: number of variables declared (variables are 1..num_vars).
        clauses: list of clauses, each a list of DIMACS literals.
        comments: free-text comment lines (without the leading ``c``).
    """

    num_vars: int = 0
    clauses: list[list[int]] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)

    def add_clause(self, lits: Iterable[int]) -> None:
        """Append a clause, growing ``num_vars`` if it mentions a new variable."""
        clause = [int(l) for l in lits]
        for lit in clause:
            if lit == 0:
                raise ValueError("literal 0 is not allowed inside a clause")
            self.num_vars = max(self.num_vars, abs(lit))
        self.clauses.append(clause)

    def new_var(self) -> int:
        """Allocate and return a fresh variable index."""
        self.num_vars += 1
        return self.num_vars

    @property
    def num_clauses(self) -> int:
        return len(self.clauses)

    def to_dimacs(self) -> str:
        """Serialise to DIMACS text."""
        out = [f"c {c}" for c in self.comments]
        out.append(f"p cnf {self.num_vars} {len(self.clauses)}")
        out.extend(" ".join(map(str, c)) + " 0" for c in self.clauses)
        return "\n".join(out) + "\n"


def parse_dimacs(text: str, strict: bool = False) -> CNF:
    """Parse DIMACS CNF text.

    Clauses may span lines and several clauses may share a line; a clause ends
    at each ``0``. A trailing clause without a terminating ``0`` is accepted
    (several public benchmark files omit it). SATLIB files end with a ``%``
    line followed by ``0``; parsing stops at ``%``. Some DIMACS challenge files
    (e.g. the ``pret`` family) end with a stray lone ``0`` after the declared
    clauses; an empty clause beyond the declared count is therefore ignored
    unless ``strict`` is set, matching drat-trim and most solvers' readers.

    Args:
        text: file contents.
        strict: if True, the clause count must match the header exactly.

    Raises:
        DimacsError: on a missing/invalid header, a non-integer token, or a
            literal referring to a variable above the declared count.
    """
    cnf = CNF()
    header_seen = False
    declared_clauses = 0
    current: list[int] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("c"):
            cnf.comments.append(line[1:].strip())
            continue
        if line.startswith("%"):
            break
        if line.startswith("p"):
            parts = line.split()
            if header_seen:
                raise DimacsError(f"line {lineno}: duplicate header")
            if len(parts) != 4 or parts[1] != "cnf":
                raise DimacsError(f"line {lineno}: bad header {line!r}")
            try:
                cnf.num_vars = int(parts[2])
                declared_clauses = int(parts[3])
            except ValueError as exc:
                raise DimacsError(f"line {lineno}: bad header {line!r}") from exc
            if cnf.num_vars < 0 or declared_clauses < 0:
                raise DimacsError(f"line {lineno}: negative counts in header")
            header_seen = True
            continue
        if not header_seen:
            raise DimacsError(f"line {lineno}: clause before 'p cnf' header")
        for tok in line.split():
            try:
                lit = int(tok)
            except ValueError as exc:
                raise DimacsError(f"line {lineno}: bad token {tok!r}") from exc
            if lit == 0:
                if current or strict or len(cnf.clauses) < declared_clauses:
                    cnf.clauses.append(current)
                current = []
            else:
                if abs(lit) > cnf.num_vars:
                    raise DimacsError(
                        f"line {lineno}: literal {lit} exceeds declared "
                        f"{cnf.num_vars} variables"
                    )
                current.append(lit)
    if current:
        cnf.clauses.append(current)
    if not header_seen:
        raise DimacsError("missing 'p cnf' header")
    if strict and len(cnf.clauses) != declared_clauses:
        raise DimacsError(
            f"header declares {declared_clauses} clauses, found {len(cnf.clauses)}"
        )
    return cnf


def read_dimacs(path: str | Path, strict: bool = False) -> CNF:
    """Read a DIMACS file (optionally gzip-compressed, by ``.gz`` suffix)."""
    path = Path(path)
    if path.suffix == ".gz":
        with gzip.open(path, "rt") as fh:
            return parse_dimacs(fh.read(), strict=strict)
    return parse_dimacs(path.read_text(), strict=strict)


def write_dimacs(cnf: CNF, path: str | Path) -> None:
    """Write ``cnf`` to ``path`` in DIMACS format."""
    Path(path).write_text(cnf.to_dimacs())


def check_model(clauses: Sequence[Sequence[int]], model: Sequence[int]) -> bool:
    """Return True if the assignment ``model`` satisfies every clause.

    ``model`` is a list of DIMACS literals (``v`` for true, ``-v`` for false).
    Variables absent from the model count as unassigned, so a clause made only
    of unassigned literals is reported as unsatisfied.
    """
    true_lits = set(model)
    for lit in model:
        if -lit in true_lits:
            return False  # contradictory model
    return all(any(l in true_lits for l in clause) for clause in clauses)
