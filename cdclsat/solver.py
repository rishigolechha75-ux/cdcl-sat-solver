"""A conflict-driven clause learning (CDCL) SAT solver.

The design follows MiniSat and Glucose:

* two-watched-literal unit propagation,
* first-UIP conflict analysis with recursive learned-clause minimisation,
* VSIDS variable activities kept in a lazy binary heap, with phase saving,
* Luby or Glucose-style (LBD moving-average) restarts,
* periodic learned-clause database reduction ranked by LBD ("glue"),
* optional DRUP proof logging so UNSAT answers can be checked independently.

Internal literal encoding
-------------------------
Variable ``v`` (1-based) maps to two literal codes: ``2*v`` for the positive
literal and ``2*v + 1`` for the negative one. Negation is ``lit ^ 1`` and the
variable is ``lit >> 1``. ``value`` is indexed by literal code and holds
``1`` (true), ``-1`` (false) or ``0`` (unassigned); both polarities are kept in
sync so that checking a literal is a single list lookup.

Clauses are plain Python lists of literal codes. The two watched literals are
always ``c[0]`` and ``c[1]``; when a clause becomes the reason for an
assignment, the implied literal is ``c[0]``.
"""

from __future__ import annotations

import heapq
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Sequence, TextIO

from .cnf import CNF


class Result(Enum):
    SAT = "SATISFIABLE"
    UNSAT = "UNSATISFIABLE"
    UNKNOWN = "UNKNOWN"


@dataclass
class SolverConfig:
    """Tunable behaviour; the non-default values exist for ablation studies.

    Attributes:
        heuristic: ``"vsids"`` (activity-based) or ``"static"`` (lowest index
            first, activities never bumped).
        restarts: ``"glucose"`` (LBD moving averages), ``"luby"`` or ``"none"``.
        luby_unit: conflicts per Luby unit.
        minimize: recursive learned-clause minimisation on/off.
        reduce_db: learned-clause deletion on/off.
        phase_saving: reuse each variable's last polarity on decisions.
        var_decay, clause_decay: activity decay factors.
        first_reduce, reduce_inc: reduction schedule in conflicts.
    """

    heuristic: str = "vsids"
    restarts: str = "glucose"
    luby_unit: int = 100
    minimize: bool = True
    reduce_db: bool = True
    phase_saving: bool = True
    var_decay: float = 0.95
    clause_decay: float = 0.999
    first_reduce: int = 2000
    reduce_inc: int = 300

    def __post_init__(self) -> None:
        if self.heuristic not in ("vsids", "static"):
            raise ValueError(f"unknown heuristic {self.heuristic!r}")
        if self.restarts not in ("glucose", "luby", "none"):
            raise ValueError(f"unknown restart policy {self.restarts!r}")


@dataclass
class Stats:
    decisions: int = 0
    propagations: int = 0
    conflicts: int = 0
    restarts: int = 0
    learned: int = 0
    learned_literals: int = 0
    minimized_literals: int = 0
    deleted: int = 0
    reductions: int = 0
    seconds: float = 0.0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class SolveResult:
    status: Result
    model: Optional[list[int]] = None  # DIMACS literals for vars 1..n
    stats: Stats = field(default_factory=Stats)


def luby(i: int) -> int:
    """The i-th element (0-based) of the Luby sequence 1,1,2,1,1,2,4,1,..."""
    size, seq = 1, 0
    while size < i + 1:
        seq += 1
        size = 2 * size + 1
    while size - 1 != i:
        size = (size - 1) >> 1
        seq -= 1
        i = i % size
    return 1 << seq


def to_dimacs(lit: int) -> int:
    """Internal literal code -> DIMACS literal."""
    return -(lit >> 1) if lit & 1 else lit >> 1


def from_dimacs(lit: int) -> int:
    """DIMACS literal -> internal literal code."""
    return (-lit << 1) | 1 if lit < 0 else lit << 1


class Solver:
    """CDCL solver for a single formula.

    Typical use::

        result = Solver(cnf).solve()

    A solver instance is meant to be solved once; create a new one per call.

    Args:
        cnf: the formula.
        config: tuning/ablation switches.
        proof: optional text stream; receives a DRUP proof (learned clauses as
            lemmas, ``d`` lines for deletions, ``0`` for the empty clause).
    """

    def __init__(self, cnf: CNF, config: Optional[SolverConfig] = None,
                 proof: Optional[TextIO] = None) -> None:
        self.config = config or SolverConfig()
        self.proof = proof
        self.stats = Stats()
        n = cnf.num_vars
        self.num_vars = n
        self.value = [0] * (2 * n + 2)
        self.level = [0] * (n + 1)
        self.reason: list[Optional[list[int]]] = [None] * (n + 1)
        self.polarity = [1] * (n + 1)  # 1 = negative phase first (MiniSat default)
        self.activity = [0.0] * (n + 1)
        self.var_inc = 1.0
        self.cla_inc = 1.0
        self.seen = [False] * (n + 1)
        self.trail: list[int] = []
        self.trail_lim: list[int] = []
        self.qhead = 0
        self.watches: list[list[list[int]]] = [[] for _ in range(2 * n + 2)]
        self.learnts: list[list[int]] = []
        # Metadata for learned clauses, keyed by id(clause): [lbd, activity].
        self.meta: dict[int, list] = {}
        self.heap: list[tuple[float, int]] = [(0.0, v) for v in range(1, n + 1)]
        heapq.heapify(self.heap)
        self.unsat = False
        # Glucose restart state: exponential moving averages of LBD.
        self.ema_fast = 0.0
        self.ema_slow = 0.0
        self.conflicts_since_restart = 0
        self.luby_index = 0
        self.next_reduce = self.config.first_reduce
        self.num_original = 0
        for clause in cnf.clauses:
            self._add_original(clause)
            if self.unsat:
                break

    # ------------------------------------------------------------------ setup
    def _add_original(self, dimacs_clause: Sequence[int]) -> None:
        lits: list[int] = []
        present: set[int] = set()
        for d in dimacs_clause:
            lit = from_dimacs(d)
            if lit ^ 1 in present:
                return  # tautology: always satisfied
            if lit not in present:
                present.add(lit)
                lits.append(lit)
        self.num_original += 1
        # Drop literals already false at level 0, skip clauses already true.
        if any(self.value[l] == 1 for l in lits):
            return
        lits = [l for l in lits if self.value[l] == 0]
        if not lits:
            self._log_empty()
            self.unsat = True
        elif len(lits) == 1:
            self._enqueue(lits[0], None)
            if self._propagate() is not None:
                self._log_empty()
                self.unsat = True
        else:
            self.watches[lits[0]].append(lits)
            self.watches[lits[1]].append(lits)

    # ------------------------------------------------------------- proof I/O
    def _log_add(self, lits: Sequence[int]) -> None:
        if self.proof is not None:
            self.proof.write(" ".join(str(to_dimacs(l)) for l in lits) + " 0\n")

    def _log_delete(self, lits: Sequence[int]) -> None:
        if self.proof is not None:
            self.proof.write("d " + " ".join(str(to_dimacs(l)) for l in lits) + " 0\n")

    def _log_empty(self) -> None:
        if self.proof is not None:
            self.proof.write("0\n")

    # ------------------------------------------------------------ assignment
    def _enqueue(self, lit: int, reason: Optional[list[int]]) -> None:
        self.value[lit] = 1
        self.value[lit ^ 1] = -1
        v = lit >> 1
        self.level[v] = len(self.trail_lim)
        self.reason[v] = reason
        self.trail.append(lit)

    def _propagate(self) -> Optional[list[int]]:
        """Unit propagation over two watched literals.

        Returns the conflicting clause, or None if a fixpoint is reached.
        """
        value = self.value
        watches = self.watches
        trail = self.trail
        level = self.level
        reason = self.reason
        dl = len(self.trail_lim)
        props = 0
        confl = None
        while self.qhead < len(trail):
            false_lit = trail[self.qhead] ^ 1
            self.qhead += 1
            props += 1
            ws = watches[false_lit]
            i = j = 0
            n = len(ws)
            while i < n:
                c = ws[i]
                i += 1
                if c[0] == false_lit:
                    c[0] = c[1]
                    c[1] = false_lit
                first = c[0]
                if value[first] == 1:
                    ws[j] = c
                    j += 1
                    continue
                for k in range(2, len(c)):
                    lk = c[k]
                    if value[lk] != -1:
                        c[1] = lk
                        c[k] = false_lit
                        watches[lk].append(c)
                        break
                else:
                    ws[j] = c
                    j += 1
                    if value[first] == -1:
                        confl = c
                        while i < n:  # keep the remaining watchers
                            ws[j] = ws[i]
                            j += 1
                            i += 1
                    else:
                        value[first] = 1
                        value[first ^ 1] = -1
                        v = first >> 1
                        level[v] = dl
                        reason[v] = c
                        trail.append(first)
            del ws[j:]
            if confl is not None:
                self.qhead = len(trail)
                break
        self.stats.propagations += props
        return confl

    def _backtrack(self, target: int) -> None:
        if len(self.trail_lim) <= target:
            return
        value, reason, polarity = self.value, self.reason, self.polarity
        activity, heap = self.activity, self.heap
        save = self.config.phase_saving
        start = self.trail_lim[target]
        for idx in range(len(self.trail) - 1, start - 1, -1):
            lit = self.trail[idx]
            v = lit >> 1
            value[lit] = 0
            value[lit ^ 1] = 0
            reason[v] = None
            if save:
                polarity[v] = lit & 1
            heapq.heappush(heap, (-activity[v], v))
        del self.trail[start:]
        del self.trail_lim[target:]
        self.qhead = len(self.trail)

    # -------------------------------------------------------------- VSIDS
    def _bump_var(self, v: int) -> None:
        if self.config.heuristic != "vsids":
            return
        act = self.activity[v] + self.var_inc
        self.activity[v] = act
        if act > 1e100:
            self._rescale_activity()
        elif self.value[v << 1] == 0:
            heapq.heappush(self.heap, (-act, v))

    def _rescale_activity(self) -> None:
        self.activity = [a * 1e-100 for a in self.activity]
        self.var_inc *= 1e-100
        self._rebuild_heap()

    def _rebuild_heap(self) -> None:
        self.heap = [(-self.activity[v], v) for v in range(1, self.num_vars + 1)
                     if self.value[v << 1] == 0]
        heapq.heapify(self.heap)

    def _pick_branch_lit(self) -> Optional[int]:
        heap, value, activity = self.heap, self.value, self.activity
        if len(heap) > 8 * self.num_vars + 1024:
            self._rebuild_heap()
            heap = self.heap
        while heap:
            neg_act, v = heapq.heappop(heap)
            if value[v << 1] == 0 and -neg_act == activity[v]:
                return (v << 1) | self.polarity[v]
        return None

    def _bump_clause(self, c: list[int]) -> None:
        meta = self.meta.get(id(c))
        if meta is None:
            return
        meta[1] += self.cla_inc
        if meta[1] > 1e20:
            for m in self.meta.values():
                m[1] *= 1e-20
            self.cla_inc *= 1e-20

    # ---------------------------------------------------- conflict analysis
    def _analyze(self, confl: list[int]) -> tuple[list[int], int, int]:
        """First-UIP analysis. Returns (learned clause, backjump level, LBD).

        The asserting literal is placed at index 0 and a literal from the
        backjump level at index 1, so the clause can be attached directly.
        """
        seen, level, reason, trail = self.seen, self.level, self.reason, self.trail
        dl = len(self.trail_lim)
        learnt: list[int] = [0]
        path = 0
        p = -1
        idx = len(trail) - 1
        c = confl
        while True:
            self._bump_clause(c)
            for q in (c if p == -1 else c[1:]):
                v = q >> 1
                if not seen[v] and level[v] > 0:
                    seen[v] = True
                    self._bump_var(v)
                    if level[v] >= dl:
                        path += 1
                    else:
                        learnt.append(q)
            while not seen[trail[idx] >> 1]:
                idx -= 1
            p = trail[idx]
            idx -= 1
            c = reason[p >> 1]
            seen[p >> 1] = False
            path -= 1
            if path == 0:
                break
            assert c is not None, "non-UIP literal without a reason"
        learnt[0] = p ^ 1

        to_clear = list(learnt)
        before = len(learnt)
        if self.config.minimize and len(learnt) > 1:
            abstract = 0
            for q in learnt[1:]:
                abstract |= 1 << (level[q >> 1] & 63)
            kept = [learnt[0]]
            for q in learnt[1:]:
                if reason[q >> 1] is None or not self._lit_redundant(q, abstract, to_clear):
                    kept.append(q)
            learnt = kept
        self.stats.minimized_literals += before - len(learnt)
        for q in to_clear:
            seen[q >> 1] = False

        if len(learnt) == 1:
            bt = 0
        else:
            max_i = 1
            for i in range(2, len(learnt)):
                if level[learnt[i] >> 1] > level[learnt[max_i] >> 1]:
                    max_i = i
            learnt[1], learnt[max_i] = learnt[max_i], learnt[1]
            bt = level[learnt[1] >> 1]
        lbd = len({level[q >> 1] for q in learnt})
        return learnt, bt, lbd

    def _lit_redundant(self, p: int, abstract: int, to_clear: list[int]) -> bool:
        """True if ``p`` is implied by the other learned literals (MiniSat)."""
        seen, level, reason = self.seen, self.level, self.reason
        stack = [p]
        top = len(to_clear)
        while stack:
            q = stack.pop()
            c = reason[q >> 1]
            for l in c[1:]:
                v = l >> 1
                if not seen[v] and level[v] > 0:
                    if reason[v] is not None and (1 << (level[v] & 63)) & abstract:
                        seen[v] = True
                        stack.append(l)
                        to_clear.append(l)
                    else:
                        for l2 in to_clear[top:]:
                            seen[l2 >> 1] = False
                        del to_clear[top:]
                        return False
        return True

    # ------------------------------------------------------ clause database
    def _locked(self, c: list[int]) -> bool:
        return self.reason[c[0] >> 1] is c and self.value[c[0]] == 1

    def _reduce_db(self) -> None:
        """Delete about half of the learned clauses with LBD > 2."""
        self.stats.reductions += 1
        meta = self.meta
        candidates = [c for c in self.learnts
                      if meta[id(c)][0] > 2 and not self._locked(c)]
        candidates.sort(key=lambda c: (-meta[id(c)][0], meta[id(c)][1]))
        doomed = candidates[: len(candidates) // 2]
        if not doomed:
            return
        dead = {id(c) for c in doomed}
        for c in doomed:
            self._log_delete(c)
        for lit in range(2, 2 * self.num_vars + 2):
            ws = self.watches[lit]
            if ws:
                ws[:] = [c for c in ws if id(c) not in dead]
        self.learnts = [c for c in self.learnts if id(c) not in dead]
        for key in dead:
            del meta[key]
        self.stats.deleted += len(doomed)

    # ------------------------------------------------------------ restarts
    def _should_restart(self) -> bool:
        cfg = self.config
        if cfg.restarts == "none":
            return False
        if cfg.restarts == "luby":
            return self.conflicts_since_restart >= luby(self.luby_index) * cfg.luby_unit
        return (self.conflicts_since_restart >= 50
                and self.ema_fast > 1.25 * self.ema_slow)

    def _restart(self) -> None:
        self._backtrack(0)
        self.stats.restarts += 1
        self.conflicts_since_restart = 0
        self.luby_index += 1

    # ---------------------------------------------------------------- main
    def solve(self, max_conflicts: Optional[int] = None,
              time_limit: Optional[float] = None) -> SolveResult:
        """Run CDCL search.

        Args:
            max_conflicts: give up (UNKNOWN) after this many conflicts.
            time_limit: give up (UNKNOWN) after this many seconds.
        """
        t0 = time.perf_counter()
        status = self._search(max_conflicts, time_limit, t0)
        self.stats.seconds = time.perf_counter() - t0
        model = None
        if status is Result.SAT:
            model = [v if self.value[v << 1] == 1 else -v
                     for v in range(1, self.num_vars + 1)]
        return SolveResult(status, model, self.stats)

    def _search(self, max_conflicts, time_limit, t0) -> Result:
        if self.unsat:
            return Result.UNSAT
        cfg = self.config
        stats = self.stats
        while True:
            confl = self._propagate()
            if confl is not None:
                stats.conflicts += 1
                self.conflicts_since_restart += 1
                if not self.trail_lim:
                    self._log_empty()
                    self.unsat = True
                    return Result.UNSAT
                learnt, bt, lbd = self._analyze(confl)
                self._backtrack(bt)
                self._log_add(learnt)
                stats.learned += 1
                stats.learned_literals += len(learnt)
                if len(learnt) == 1:
                    self._enqueue(learnt[0], None)
                else:
                    self.watches[learnt[0]].append(learnt)
                    self.watches[learnt[1]].append(learnt)
                    self.learnts.append(learnt)
                    self.meta[id(learnt)] = [lbd, self.cla_inc]
                    self._enqueue(learnt[0], learnt)
                self.var_inc /= cfg.var_decay
                self.cla_inc /= cfg.clause_decay
                if stats.conflicts == 1:
                    self.ema_fast = self.ema_slow = float(lbd)
                else:
                    self.ema_fast += (lbd - self.ema_fast) / 32.0
                    self.ema_slow += (lbd - self.ema_slow) / 4096.0
                continue

            if self._should_restart():
                self._restart()
            if cfg.reduce_db and stats.conflicts >= self.next_reduce:
                self.next_reduce = stats.conflicts + cfg.first_reduce + \
                    cfg.reduce_inc * stats.reductions
                self._reduce_db()
            if max_conflicts is not None and stats.conflicts >= max_conflicts:
                self._backtrack(0)
                return Result.UNKNOWN
            if time_limit is not None and (stats.decisions & 255) == 0 and \
                    time.perf_counter() - t0 > time_limit:
                self._backtrack(0)
                return Result.UNKNOWN
            lit = self._pick_branch_lit()
            if lit is None:
                return Result.SAT
            stats.decisions += 1
            self.trail_lim.append(len(self.trail))
            self._enqueue(lit, None)


def solve(cnf: CNF, config: Optional[SolverConfig] = None,
          proof: Optional[TextIO] = None, **limits) -> SolveResult:
    """Convenience wrapper: build a :class:`Solver` and run it."""
    return Solver(cnf, config, proof).solve(**limits)
