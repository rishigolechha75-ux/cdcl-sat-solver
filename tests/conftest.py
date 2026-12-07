import itertools

import pytest

from cdclsat import CNF


def brute_force_sat(cnf: CNF) -> bool:
    """Exhaustive satisfiability check for tiny formulas (independent oracle)."""
    n = cnf.num_vars
    for bits in itertools.product((False, True), repeat=n):
        if all(any((l > 0) == bits[abs(l) - 1] for l in c) for c in cnf.clauses):
            return True
    return False


@pytest.fixture
def oracle():
    return brute_force_sat
