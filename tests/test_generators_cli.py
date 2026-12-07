import pytest

from cdclsat import write_dimacs
from cdclsat.cli import format_model, main
from cdclsat.generators import pigeonhole, queens, random_ksat


def test_pigeonhole_shape():
    cnf = pigeonhole(3)
    assert cnf.num_vars == 12
    assert cnf.num_clauses == 4 + 3 * 6


def test_queens_shape():
    assert queens(4).num_vars == 16


def test_random_ksat_deterministic_and_distinct():
    a, b = random_ksat(20, 50, seed=5), random_ksat(20, 50, seed=5)
    assert a.clauses == b.clauses
    assert all(len({abs(l) for l in c}) == 3 for c in a.clauses)
    with pytest.raises(ValueError):
        random_ksat(2, 1, k=3)


def test_format_model():
    assert format_model([1, -2, 3], width=2) == ["v 1 -2", "v 3 0"]


def test_cli_sat(tmp_path, capsys):
    p = tmp_path / "q.cnf"
    write_dimacs(queens(5), p)
    assert main([str(p), "--check", "--stats"]) == 10
    out = capsys.readouterr().out
    assert "s SATISFIABLE" in out and "model check: OK" in out and "c stats" in out


def test_cli_unsat_with_proof(tmp_path, capsys):
    p = tmp_path / "php.cnf"
    write_dimacs(pigeonhole(5), p)
    proof = tmp_path / "php.drup"
    assert main([str(p), "--proof", str(proof), "--check"]) == 20
    out = capsys.readouterr().out
    assert "s UNSATISFIABLE" in out and "proof check: OK" in out
    assert proof.stat().st_size > 0


def test_cli_dpll_and_limits(tmp_path, capsys):
    p = tmp_path / "php.cnf"
    write_dimacs(pigeonhole(9), p)
    assert main([str(p), "--dpll", "--max-conflicts", "10"]) == 0
    assert "s UNKNOWN" in capsys.readouterr().out


def test_cli_errors(tmp_path, capsys):
    assert main([str(tmp_path / "missing.cnf")]) == 1
    bad = tmp_path / "bad.cnf"
    bad.write_text("1 2 0\n")
    assert main([str(bad)]) == 1
    good = tmp_path / "g.cnf"
    write_dimacs(pigeonhole(2), good)
    assert main([str(good), "--dpll", "--proof", str(tmp_path / "x")]) == 1
