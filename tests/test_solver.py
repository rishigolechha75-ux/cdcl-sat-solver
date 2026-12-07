import io
import random

import pytest

from cdclsat import CNF, Result, Solver, SolverConfig, check_model, solve
from cdclsat.dpll import DPLLSolver
from cdclsat.generators import pigeonhole, queens, random_ksat
from cdclsat.solver import from_dimacs, luby, to_dimacs

CONFIGS = [
    SolverConfig(),
    SolverConfig(restarts="luby", luby_unit=4),
    SolverConfig(restarts="none", minimize=False),
    SolverConfig(heuristic="static", phase_saving=False),
    SolverConfig(first_reduce=20, reduce_inc=5),  # exercise clause deletion
]


def _cnf(clauses, n=None):
    cnf = CNF(num_vars=n or 0)
    for c in clauses:
        cnf.add_clause(c)
    return cnf


def test_literal_encoding_roundtrip():
    for d in (1, -1, 7, -42):
        assert to_dimacs(from_dimacs(d)) == d
    assert from_dimacs(3) ^ 1 == from_dimacs(-3)


def test_luby_sequence():
    assert [luby(i) for i in range(15)] == [1, 1, 2, 1, 1, 2, 4, 1, 1, 2, 1, 1, 2, 4, 8]


def test_config_validation():
    with pytest.raises(ValueError):
        SolverConfig(heuristic="random")
    with pytest.raises(ValueError):
        SolverConfig(restarts="sometimes")


@pytest.mark.parametrize("clauses,expected", [
    ([], Result.SAT),
    ([[]], Result.UNSAT),
    ([[1]], Result.SAT),
    ([[1], [-1]], Result.UNSAT),
    ([[1, -1]], Result.SAT),           # tautology
    ([[1, 1, 2], [-1], [-2, -2]], Result.UNSAT),  # duplicate literals
    ([[1, 2], [-1, 2], [1, -2], [-1, -2]], Result.UNSAT),
])
def test_edge_cases(clauses, expected):
    cnf = _cnf(clauses, n=2)
    for S in (Solver, DPLLSolver):
        r = S(cnf).solve()
        assert r.status is expected
        if expected is Result.SAT:
            assert check_model(cnf.clauses, r.model)


def test_model_covers_unconstrained_vars():
    r = solve(_cnf([[1]], n=5))
    assert r.status is Result.SAT and len(r.model) == 5


@pytest.mark.parametrize("cfg", CONFIGS, ids=lambda c: f"{c.heuristic}-{c.restarts}")
def test_random_against_brute_force(cfg, oracle):
    rng = random.Random(7)
    for _ in range(120):
        n = rng.randint(1, 12)
        m = rng.randint(1, 7 * n)
        cnf = CNF(num_vars=n)
        for _ in range(m):
            k = rng.choice([1, 2, 2, 3, 3, 3, 4])
            cnf.add_clause([rng.choice([-1, 1]) * rng.randint(1, n) for _ in range(k)])
        expected = oracle(cnf)
        r = Solver(cnf, cfg).solve()
        assert (r.status is Result.SAT) == expected
        if expected:
            assert check_model(cnf.clauses, r.model)


def test_dpll_random_against_brute_force(oracle):
    rng = random.Random(11)
    for _ in range(150):
        cnf = random_ksat(10, rng.randint(20, 60), seed=rng.randint(0, 10**9))
        r = DPLLSolver(cnf).solve()
        assert (r.status is Result.SAT) == oracle(cnf)


@pytest.mark.parametrize("holes", [2, 3, 4, 5, 6])
def test_pigeonhole_unsat(holes):
    assert solve(pigeonhole(holes)).status is Result.UNSAT


@pytest.mark.parametrize("n", [4, 5, 8, 10])
def test_queens_sat(n):
    cnf = queens(n)
    r = solve(cnf)
    assert r.status is Result.SAT and check_model(cnf.clauses, r.model)


def test_queens_3_unsat():
    assert solve(queens(3)).status is Result.UNSAT
    assert DPLLSolver(queens(3)).solve().status is Result.UNSAT


def test_conflict_limit_returns_unknown():
    r = Solver(pigeonhole(8)).solve(max_conflicts=50)
    assert r.status is Result.UNKNOWN and r.model is None
    assert r.stats.conflicts == 50


def test_time_limit_returns_unknown():
    r = Solver(pigeonhole(10)).solve(time_limit=0.05)
    assert r.status is Result.UNKNOWN
    d = DPLLSolver(pigeonhole(10)).solve(time_limit=0.05)
    assert d.status is Result.UNKNOWN


def test_stats_are_populated():
    r = solve(pigeonhole(6))
    s = r.stats
    assert s.conflicts > 0 and s.decisions > 0 and s.learned > 0
    assert s.propagations > s.decisions
    assert s.seconds > 0


def test_clause_deletion_happens():
    r = Solver(pigeonhole(7), SolverConfig(first_reduce=50, reduce_inc=10)).solve()
    assert r.status is Result.UNSAT
    assert r.stats.reductions > 0 and r.stats.deleted > 0


def test_restarts_happen():
    r = Solver(pigeonhole(7), SolverConfig(restarts="luby", luby_unit=10)).solve()
    assert r.status is Result.UNSAT and r.stats.restarts > 0


def test_cdcl_needs_fewer_conflicts_than_dpll():
    cnf = pigeonhole(6)
    assert solve(cnf).stats.conflicts < DPLLSolver(cnf).solve().stats.conflicts


def test_proof_written_only_when_requested():
    buf = io.StringIO()
    solve(pigeonhole(4), proof=buf)
    assert buf.getvalue().rstrip().endswith("0")
    assert "\n0\n" in "\n" + buf.getvalue()
