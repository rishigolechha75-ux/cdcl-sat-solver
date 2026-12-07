"""Command-line interface in SAT-competition output style.

Usage::

    python -m cdclsat formula.cnf [--proof proof.drup] [--dpll]
                                  [--timeout S] [--max-conflicts N] [--stats]

Prints ``s SATISFIABLE`` with ``v`` model lines, ``s UNSATISFIABLE`` or
``s UNKNOWN``, and exits with the competition codes 10 / 20 / 0.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from typing import Optional, Sequence

from .cnf import DimacsError, check_model, read_dimacs
from .dpll import DPLLSolver
from .drup import check_proof_file
from .solver import Result, Solver, SolverConfig

EXIT_CODES = {Result.SAT: 10, Result.UNSAT: 20, Result.UNKNOWN: 0}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cdclsat", description="CDCL SAT solver")
    p.add_argument("cnf", help="DIMACS CNF file (.cnf or .cnf.gz)")
    p.add_argument("--proof", help="write a DRUP proof to this file")
    p.add_argument("--check", action="store_true",
                   help="verify the answer: model check for SAT, DRUP check for UNSAT")
    p.add_argument("--dpll", action="store_true", help="use the DPLL baseline")
    p.add_argument("--restarts", choices=["glucose", "luby", "none"], default="glucose")
    p.add_argument("--heuristic", choices=["vsids", "static"], default="vsids")
    p.add_argument("--no-minimize", action="store_true")
    p.add_argument("--timeout", type=float, default=None, help="seconds")
    p.add_argument("--max-conflicts", type=int, default=None)
    p.add_argument("--stats", action="store_true", help="print statistics as JSON")
    return p


def format_model(model: Sequence[int], width: int = 20) -> list[str]:
    """Split a model into ``v`` lines terminated by ``0``."""
    lits = list(model) + [0]
    return ["v " + " ".join(map(str, lits[i:i + width]))
            for i in range(0, len(lits), width)]


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cnf = read_dimacs(args.cnf)
    except (OSError, DimacsError) as exc:
        print(f"c error: {exc}", file=sys.stderr)
        return 1
    if args.proof and args.dpll:
        print("c error: --proof is only supported by the CDCL solver", file=sys.stderr)
        return 1
    print(f"c {cnf.num_vars} variables, {cnf.num_clauses} clauses")
    with contextlib.ExitStack() as stack:
        proof = stack.enter_context(open(args.proof, "w")) if args.proof else None
        if args.dpll:
            solver: Solver = DPLLSolver(cnf)
        else:
            cfg = SolverConfig(heuristic=args.heuristic, restarts=args.restarts,
                               minimize=not args.no_minimize)
            solver = Solver(cnf, cfg, proof)
        res = solver.solve(max_conflicts=args.max_conflicts, time_limit=args.timeout)
    if args.stats:
        print("c stats " + json.dumps(res.stats.as_dict()))
    if args.check:
        if res.status is Result.SAT:
            ok = check_model(cnf.clauses, res.model)
            print(f"c model check: {'OK' if ok else 'FAILED'}")
            if not ok:
                return 1
        elif res.status is Result.UNSAT and args.proof:
            chk = check_proof_file(cnf, args.proof)
            print(f"c proof check: {'OK' if chk.valid else 'FAILED ' + str(chk.error)}"
                  f" ({chk.lemmas} lemmas)")
            if not chk.valid:
                return 1
    print(f"s {res.status.value}")
    if res.status is Result.SAT:
        print("\n".join(format_model(res.model)))
    return EXIT_CODES[res.status]


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
