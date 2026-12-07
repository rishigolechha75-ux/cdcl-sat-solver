import io
import random

import pytest

from cdclsat import CNF, Result, Solver, SolverConfig
from cdclsat.drup import check_proof, check_proof_file, parse_proof
from cdclsat.generators import pigeonhole, random_ksat


def _proof(cnf, cfg=None):
    buf = io.StringIO()
    r = Solver(cnf, cfg, buf).solve()
    return r, buf.getvalue()


def test_parse_proof():
    steps = parse_proof("c comment\n1 -2 0\nd 1 -2 0\n0\n")
    assert steps == [(False, [1, -2]), (True, [1, -2]), (False, [])]


@pytest.mark.parametrize("text", ["1 2\n", "1 x 0\n", "1 0 2 0\n"])
def test_parse_proof_rejects_malformed(text):
    with pytest.raises(ValueError):
        parse_proof(text)


@pytest.mark.parametrize("holes", [3, 4, 5, 6])
def test_pigeonhole_proofs_check(holes):
    cnf = pigeonhole(holes)
    r, text = _proof(cnf)
    assert r.status is Result.UNSAT
    res = check_proof(cnf, text)
    assert res.valid, res.error
    assert res.lemmas > 0


def test_proofs_with_deletions_check():
    cnf = pigeonhole(6)
    r, text = _proof(cnf, SolverConfig(first_reduce=30, reduce_inc=5))
    assert r.status is Result.UNSAT and "\nd " in text
    res = check_proof(cnf, text)
    assert res.valid and res.deletions > 0


def test_random_unsat_proofs_check():
    checked = 0
    for seed in range(40):
        cnf = random_ksat(40, 200, seed=seed)
        r, text = _proof(cnf)
        if r.status is Result.UNSAT:
            res = check_proof(cnf, text)
            assert res.valid, (seed, res.error)
            checked += 1
    assert checked >= 20


def test_trivial_unsat_at_parse_time():
    cnf = CNF(num_vars=1, clauses=[[1], [-1]])
    r, text = _proof(cnf)
    assert r.status is Result.UNSAT
    assert check_proof(cnf, text).valid


def test_bogus_lemma_rejected():
    cnf = pigeonhole(4)
    _, text = _proof(cnf)
    # Prepend a lemma that is not implied by unit propagation.
    res = check_proof(cnf, "1 0\n" + text)
    assert not res.valid and "not RUP" in res.error


def test_truncated_proof_rejected():
    cnf = pigeonhole(5)
    _, text = _proof(cnf)
    lines = text.splitlines()
    res = check_proof(cnf, "\n".join(lines[: len(lines) // 4]) + "\n")
    assert not res.valid


def test_proof_for_satisfiable_formula_rejected():
    cnf = CNF(num_vars=2, clauses=[[1, 2]])
    assert not check_proof(cnf, "0\n").valid


def test_check_proof_file(tmp_path):
    cnf = pigeonhole(3)
    _, text = _proof(cnf)
    p = tmp_path / "p.drup"
    p.write_text(text)
    assert check_proof_file(cnf, p).valid


def test_mutated_proofs_never_accept_sat_formula():
    # Any "proof" of a satisfiable formula must be rejected.
    rng = random.Random(3)
    cnf = random_ksat(20, 60, seed=1)
    for _ in range(30):
        lines = [" ".join(str(rng.choice([-1, 1]) * rng.randint(1, 20))
                          for _ in range(rng.randint(1, 3))) + " 0"
                 for _ in range(rng.randint(1, 20))]
        assert not check_proof(cnf, "\n".join(lines + ["0"]) + "\n").valid
