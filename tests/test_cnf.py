import gzip

import pytest

from cdclsat import CNF, DimacsError, check_model, parse_dimacs, read_dimacs, write_dimacs


def test_parse_basic():
    cnf = parse_dimacs("c hello\np cnf 3 2\n1 -2 0\n2 3 0\n")
    assert cnf.num_vars == 3
    assert cnf.clauses == [[1, -2], [2, 3]]
    assert cnf.comments == ["hello"]


def test_clause_spanning_lines_and_shared_lines():
    cnf = parse_dimacs("p cnf 4 3\n1 2\n3 0 -1 0 4\n-4 0\n")
    assert cnf.clauses == [[1, 2, 3], [-1], [4, -4]]


def test_satlib_percent_terminator():
    cnf = parse_dimacs("p cnf 2 1\n1 2 0\n%\n0\n")
    assert cnf.clauses == [[1, 2]]


def test_missing_trailing_zero_accepted():
    assert parse_dimacs("p cnf 2 1\n1 -2").clauses == [[1, -2]]


def test_empty_clause_parsed():
    assert parse_dimacs("p cnf 1 1\n0\n").clauses == [[]]


@pytest.mark.parametrize("text", [
    "1 2 0\n",                      # no header
    "p cnf 2\n1 0\n",               # short header
    "p dnf 2 1\n1 0\n",             # wrong format
    "p cnf 2 1\n1 x 0\n",           # bad token
    "p cnf 2 1\n3 0\n",             # variable out of range
    "p cnf 2 1\np cnf 2 1\n1 0\n",  # duplicate header
    "p cnf -1 1\n",                 # negative count
])
def test_malformed(text):
    with pytest.raises(DimacsError):
        parse_dimacs(text)


def test_strict_clause_count():
    with pytest.raises(DimacsError):
        parse_dimacs("p cnf 2 2\n1 0\n", strict=True)
    assert parse_dimacs("p cnf 2 2\n1 0\n").clauses == [[1]]


def test_roundtrip_and_gzip(tmp_path):
    cnf = CNF()
    cnf.add_clause([1, -3])
    cnf.add_clause([2])
    p = tmp_path / "f.cnf"
    write_dimacs(cnf, p)
    assert read_dimacs(p).clauses == cnf.clauses
    gz = tmp_path / "f.cnf.gz"
    with gzip.open(gz, "wt") as fh:
        fh.write(cnf.to_dimacs())
    back = read_dimacs(gz)
    assert back.clauses == cnf.clauses and back.num_vars == 3


def test_add_clause_rejects_zero():
    with pytest.raises(ValueError):
        CNF().add_clause([1, 0])


def test_new_var():
    cnf = CNF(num_vars=2)
    assert cnf.new_var() == 3


def test_check_model():
    clauses = [[1, 2], [-1, 3]]
    assert check_model(clauses, [1, -2, 3])
    assert not check_model(clauses, [1, -2, -3])
    assert not check_model(clauses, [1, -1, 3])  # contradictory
    assert not check_model([[1]], [])            # unassigned is not true


def test_stray_zero_after_declared_clauses_ignored():
    # pret60_75.cnf from the DIMACS challenge ends like this.
    cnf = parse_dimacs("p cnf 2 1\n1 -2 0\n0\n")
    assert cnf.clauses == [[1, -2]]
    with_strict = parse_dimacs("p cnf 2 2\n1 -2 0\n0\n", strict=True)
    assert with_strict.clauses == [[1, -2], []]
