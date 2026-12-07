"""DPLL baseline: the same propagation engine without clause learning.

This is the pre-CDCL algorithm (Davis-Putnam-Logemann-Loveland, 1962) on top of
two-watched-literal propagation. On a conflict it backtracks chronologically to
the most recent decision that has not been flipped yet and tries the opposite
value. No clauses are learned, there are no restarts and the variable order is
static (lowest index first), so the comparison with CDCL isolates what
learning + non-chronological backjumping + VSIDS buy.
"""

from __future__ import annotations

import time
from typing import Optional

from .cnf import CNF
from .solver import Result, SolveResult, Solver, SolverConfig


class DPLLSolver(Solver):
    """Chronological-backtracking DPLL sharing :class:`Solver`'s propagation."""

    def __init__(self, cnf: CNF) -> None:
        super().__init__(cnf, SolverConfig(heuristic="static", restarts="none",
                                           reduce_db=False, phase_saving=False))
        self.flipped: list[bool] = []  # per decision level

    def _search(self, max_conflicts: Optional[int], time_limit: Optional[float],
                t0: float) -> Result:
        if self.unsat:
            return Result.UNSAT
        stats = self.stats
        while True:
            confl = self._propagate()
            if confl is not None:
                stats.conflicts += 1
                # Undo levels whose decision has already been tried both ways.
                while self.flipped and self.flipped[-1]:
                    self.flipped.pop()
                    self._backtrack(len(self.trail_lim) - 1)
                if not self.flipped:
                    return Result.UNSAT
                decision = self.trail[self.trail_lim[-1]]
                self._backtrack(len(self.trail_lim) - 1)
                self.flipped[-1] = True
                self.trail_lim.append(len(self.trail))
                self._enqueue(decision ^ 1, None)
                if max_conflicts is not None and stats.conflicts >= max_conflicts:
                    return Result.UNKNOWN
                if time_limit is not None and (stats.conflicts & 255) == 0 and \
                        time.perf_counter() - t0 > time_limit:
                    return Result.UNKNOWN
                continue
            lit = self._pick_branch_lit()
            if lit is None:
                return Result.SAT
            stats.decisions += 1
            self.trail_lim.append(len(self.trail))
            self.flipped.append(False)
            self._enqueue(lit, None)
