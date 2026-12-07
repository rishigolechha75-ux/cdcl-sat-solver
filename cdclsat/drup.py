"""Forward DRUP proof checker.

A DRUP proof (Delete Reverse Unit Propagation) is a list of lines:

* ``l1 l2 ... 0`` -- a lemma: adding this clause must be justified by RUP,
  i.e. assigning every literal of the lemma to false and running unit
  propagation over the current clause set must yield a conflict;
* ``d l1 l2 ... 0`` -- delete a clause from the current set;
* ``0`` -- the empty clause; once it is derived, the formula is refuted.

The checker replays the proof from the start ("forward checking"), so every
lemma is verified, not just the ones needed for the final refutation. That is
simpler than the backward checking done by drat-trim but slower on long
proofs. As in drat-trim's default mode, deletions of clauses that are unit
under the current top-level assignment are ignored (those assignments stay).

The checker is deliberately independent of :mod:`cdclsat.solver`: it shares
no code with the solver apart from the DIMACS data types, so a bug in the
solver's propagation cannot hide itself by also being in the checker.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional, Sequence

from .cnf import CNF


@dataclass
class ProofCheckResult:
    """Outcome of checking a proof.

    Attributes:
        valid: True if every lemma is RUP and the empty clause was derived.
        lemmas: number of lemmas checked.
        deletions: number of deletion lines applied.
        error: human-readable reason when ``valid`` is False.
    """

    valid: bool
    lemmas: int = 0
    deletions: int = 0
    error: Optional[str] = None


def parse_proof(text: str) -> list[tuple[bool, list[int]]]:
    """Parse DRUP text into ``(is_deletion, literals)`` steps."""
    steps: list[tuple[bool, list[int]]] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("c"):
            continue
        is_del = line.startswith("d")
        if is_del:
            line = line[1:]
        try:
            nums = [int(t) for t in line.split()]
        except ValueError as exc:
            raise ValueError(f"proof line {lineno}: bad token in {raw!r}") from exc
        if not nums or nums[-1] != 0:
            raise ValueError(f"proof line {lineno}: missing terminating 0")
        lits = nums[:-1]
        if 0 in lits:
            raise ValueError(f"proof line {lineno}: 0 inside clause")
        steps.append((is_del, lits))
    return steps


class _Checker:
    """Clause database with watched-literal propagation over DIMACS literals."""

    def __init__(self, num_vars: int) -> None:
        self.num_vars = num_vars
        self.assign: dict[int, bool] = {}  # var -> value at top level
        self.watches: dict[int, list[list[int]]] = {}
        self.units: list[int] = []  # top-level trail
        self.conflict = False  # top level already inconsistent
        # Multiset of live clauses by sorted-literal key, for deletions.
        self.live: dict[tuple[int, ...], list[list[int]]] = {}

    def _val(self, lit: int, assign: dict[int, bool]) -> Optional[bool]:
        v = assign.get(abs(lit))
        if v is None:
            return None
        return v if lit > 0 else not v

    def _grow(self, lits: Iterable[int]) -> None:
        for lit in lits:
            self.num_vars = max(self.num_vars, abs(lit))

    def add(self, lits: Sequence[int]) -> None:
        """Add a clause to the database and propagate at top level."""
        clause = list(dict.fromkeys(lits))  # dedupe, keep order
        self._grow(clause)
        if any(-l in clause for l in clause):
            return  # tautology
        self.live.setdefault(tuple(sorted(clause)), []).append(clause)
        if self.conflict:
            return
        if not clause:
            self.conflict = True
            return
        if len(clause) == 1:
            self._assert_top(clause[0])
            return
        # Choose watches: prefer non-false literals.
        clause.sort(key=lambda l: self._val(l, self.assign) is False)
        for l in clause[:2]:
            self.watches.setdefault(-l, []).append(clause)
        vals = [self._val(l, self.assign) for l in clause]
        if True in vals:
            return
        free = [l for l, v in zip(clause, vals) if v is None]
        if not free:
            self.conflict = True
        elif len(free) == 1:
            self._assert_top(free[0])

    def _assert_top(self, lit: int) -> None:
        val = self._val(lit, self.assign)
        if val is True:
            return
        if val is False:
            self.conflict = True
            return
        start = len(self.units)
        self.assign[abs(lit)] = lit > 0
        self.units.append(lit)
        if self._propagate(self.assign, self.units, start) is not None:
            self.conflict = True

    def delete(self, lits: Sequence[int]) -> bool:
        """Remove one copy of a clause. Returns False if it was not present."""
        key = tuple(sorted(dict.fromkeys(lits)))
        bucket = self.live.get(key)
        if not bucket:
            return False
        clause = bucket.pop()
        if not bucket:
            del self.live[key]
        if len(clause) >= 2:
            for l in clause[:2]:
                ws = self.watches.get(-l)
                if ws is not None:
                    for i, c in enumerate(ws):
                        if c is clause:
                            ws.pop(i)
                            break
        return True

    def _propagate(self, assign: dict[int, bool], trail: list[int],
                   head: int) -> Optional[list[int]]:
        """Propagate ``trail[head:]``; return a conflicting clause or None."""
        watches = self.watches
        while head < len(trail):
            false_lit = -trail[head]  # this literal just became false
            head += 1
            ws = watches.get(-false_lit)  # clauses watching false_lit
            if not ws:
                continue
            i = 0
            while i < len(ws):
                c = ws[i]
                if c[0] == false_lit:
                    c[0], c[1] = c[1], c[0]
                other = c[0]
                if self._val(other, assign) is True:
                    i += 1
                    continue
                moved = False
                for k in range(2, len(c)):
                    if self._val(c[k], assign) is not False:
                        c[1], c[k] = c[k], c[1]
                        watches.setdefault(-c[1], []).append(c)
                        ws[i] = ws[-1]
                        ws.pop()
                        moved = True
                        break
                if moved:
                    continue
                ov = self._val(other, assign)
                if ov is False:
                    return c
                assign[abs(other)] = other > 0
                trail.append(other)
                i += 1
        return None

    def is_rup(self, lemma: Sequence[int]) -> bool:
        """True if ``lemma`` follows from the database by unit propagation."""
        if self.conflict:
            return True
        self._grow(lemma)
        assign = dict(self.assign)
        trail = list(self.units)
        head = len(trail)
        for lit in lemma:
            val = self._val(lit, assign)
            if val is True:
                return True  # lemma already satisfied at top level
            if val is None:
                assign[abs(lit)] = lit < 0
                trail.append(-lit)
        return self._propagate(assign, trail, head) is not None


def check_proof(cnf: CNF, proof_text: str) -> ProofCheckResult:
    """Check a DRUP refutation of ``cnf``.

    Returns a :class:`ProofCheckResult`; ``valid`` is True only if every lemma
    is a RUP consequence of the clauses present at that point and the empty
    clause is eventually derived.
    """
    try:
        steps = parse_proof(proof_text)
    except ValueError as exc:
        return ProofCheckResult(False, error=str(exc))
    chk = _Checker(cnf.num_vars)
    for clause in cnf.clauses:
        chk.add(clause)
    lemmas = deletions = 0
    for is_del, lits in steps:
        if is_del:
            deletions += 1
            if len(lits) == 1:
                continue  # unit deletions ignored, as in drat-trim
            chk.delete(lits)
            continue
        lemmas += 1
        if not chk.is_rup(lits):
            return ProofCheckResult(False, lemmas, deletions,
                                    f"lemma {lemmas} is not RUP: {lits}")
        if not lits:
            return ProofCheckResult(True, lemmas, deletions)
        chk.add(lits)
        if chk.conflict:
            # The database is now refuted by propagation alone; the empty
            # clause is RUP, so the proof is complete even without "0".
            return ProofCheckResult(True, lemmas, deletions)
    if chk.conflict:
        return ProofCheckResult(True, lemmas, deletions)
    return ProofCheckResult(False, lemmas, deletions, "empty clause never derived")


def check_proof_file(cnf: CNF, path: str | Path) -> ProofCheckResult:
    """Convenience wrapper reading the proof from ``path``."""
    return check_proof(cnf, Path(path).read_text())
