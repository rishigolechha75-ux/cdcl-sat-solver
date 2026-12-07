"""Small formula generators used by tests and benchmarks.

These produce well-known families with a known answer, so they double as
correctness checks: pigeonhole formulas are always UNSAT, n-queens is SAT for
n >= 4, and random 3-SAT near the 4.26 clause/variable ratio is the classic
"hard region".
"""

from __future__ import annotations

import itertools
import random
from typing import Optional

from .cnf import CNF


def pigeonhole(holes: int) -> CNF:
    """PHP(holes+1, holes): put holes+1 pigeons into ``holes`` holes. UNSAT.

    Resolution proofs of this family are exponential (Haken, 1985), so it is a
    standard stress test for clause-learning solvers.
    """
    pigeons = holes + 1
    cnf = CNF(num_vars=pigeons * holes)
    cnf.comments.append(f"pigeonhole {pigeons} pigeons {holes} holes")

    def var(p: int, h: int) -> int:
        return p * holes + h + 1

    for p in range(pigeons):
        cnf.add_clause([var(p, h) for h in range(holes)])
    for h in range(holes):
        for p1, p2 in itertools.combinations(range(pigeons), 2):
            cnf.add_clause([-var(p1, h), -var(p2, h)])
    return cnf


def queens(n: int) -> CNF:
    """n-queens: one queen per row, none attacking. SAT for n=1 and n>=4."""
    cnf = CNF(num_vars=n * n)
    cnf.comments.append(f"{n}-queens")

    def var(r: int, c: int) -> int:
        return r * n + c + 1

    for r in range(n):
        cnf.add_clause([var(r, c) for c in range(n)])
    cells = [(r, c) for r in range(n) for c in range(n)]
    for (r1, c1), (r2, c2) in itertools.combinations(cells, 2):
        if r1 == r2 or c1 == c2 or abs(r1 - r2) == abs(c1 - c2):
            cnf.add_clause([-var(r1, c1), -var(r2, c2)])
    return cnf


def random_ksat(num_vars: int, num_clauses: int, k: int = 3,
                seed: Optional[int] = None) -> CNF:
    """Uniform random k-SAT: each clause has k distinct variables, random signs."""
    if k > num_vars:
        raise ValueError("k cannot exceed the number of variables")
    rng = random.Random(seed)
    cnf = CNF(num_vars=num_vars)
    cnf.comments.append(f"random {k}-SAT n={num_vars} m={num_clauses} seed={seed}")
    for _ in range(num_clauses):
        vs = rng.sample(range(1, num_vars + 1), k)
        cnf.add_clause([v if rng.random() < 0.5 else -v for v in vs])
    return cnf
