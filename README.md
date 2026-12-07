# cdcl-sat-solver

A conflict-driven clause learning (CDCL) SAT solver in pure Python, with DRUP
proof logging, an independent proof checker, a DPLL baseline and a verified
benchmark harness on SATLIB.

## Key results

266 SATLIB instances (up to 20 per family, seed 0), 30 s timeout per run,
5 parallel workers, Apple M5, Python 3.12.14. Source: `reports/summary.md`,
`reports/benchmark.json`.

| solver | solved | PAR-2 (s) |
|---|---|---|
| cdcl (default) | 265/266 | 0.534 |
| cdcl-luby | 264/266 | 0.693 |
| cdcl-norestart | 265/266 | 0.494 |
| cdcl-nominimize | 264/266 | 0.663 |
| cdcl-static (no VSIDS) | 232/266 | 8.301 |
| dpll (baseline) | 184/266 | 19.778 |

- On the 163 instances both solved, DPLL needed a median 20.7x more conflicts than CDCL.
- uuf200 (200-variable UNSAT random 3-SAT): cdcl 20/20, dpll 0/20.
- Verification: 0 answers disagree with MiniSat 2.2; 760/760 SAT models valid;
  132/132 cdcl UNSAT proofs accepted by the built-in DRUP checker and 132/132
  verified by drat-trim.
- MiniSat 2.2 (C++, via PySAT) solved 265/266; on the 265 instances both
  solved it took 4.619 s in total versus 81.973 s for cdcl (17.7x slower).

Honest notes:
- The report lists 6 "answers disagreeing with family label". All 6 are
  `dubois100.cnf` (one per solver): the harness assumed every dubois file is
  UNSAT, but all solvers and MiniSat report SAT for this file and the models
  check, so the label assumption is wrong for that file, not the solvers.
- Pigeonhole is exponentially hard for resolution; hole10 timed out for every
  configuration except `cdcl-static`, whose fixed order happens to suit that
  formula. The same configuration solves only 0/20 uuf200.
- Ablations of restarts and minimisation are within noise on this instance
  size; VSIDS is the feature that matters most here.

![cactus plot](reports/cactus.png)

## Architecture

```
DIMACS ─> cnf.parse_dimacs ─> CNF
                                ├─> solver.Solver (CDCL) ─> model | DRUP proof
                                └─> dpll.DPLLSolver (baseline, same propagation)
model ─> cnf.check_model        proof ─> drup.check_proof + drat-trim
```

## How it works

- Two-watched-literal unit propagation over integer-coded literals
- First-UIP conflict analysis with recursive clause minimisation
- Non-chronological backjumping
- VSIDS activities in a lazy binary heap, phase saving
- Glucose-style LBD restarts (or Luby), LBD-ranked learned-clause deletion
- DRUP proof logging; forward DRUP checker sharing no code with the solver

See [WALKTHROUGH.md](WALKTHROUGH.md) for a detailed explanation.

## Setup, run, test

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt && pip install -e .
cdclsat formula.cnf --proof proof.drup --check --stats   # exit 10 SAT / 20 UNSAT
pytest -q
python scripts/fetch_benchmarks.py                        # SATLIB into data/
python scripts/benchmark.py --per-family 20 --timeout 30 --workers 5
```

The benchmark took 992 s of wall time. Use a larger `--per-family` for the
full families (up to 1000 instances each). drat-trim is downloaded at a pinned
commit and compiled with `cc`; pass `--no-drat-trim` to skip it.

Benchmark data: SATLIB (Hoos and Stuetzle), https://www.cs.ubc.ca/~hoos/SATLIB/benchm.html,
downloaded at runtime and not redistributed.

## Project structure

```
cdclsat/   cnf.py solver.py dpll.py drup.py generators.py cli.py
scripts/   fetch_benchmarks.py drat_trim.py benchmark.py
tests/     76 pytest tests
reports/   benchmark.json summary.md cactus.png
```

## Limitations

- Pure Python: about 17.7x slower than MiniSat on this set, and the gap grows
  on harder instances. No preprocessing or inprocessing.
- Forward proof checking is slow on long proofs (up to about 59 s here).
- Small benchmark subset; timings are from one machine with parallel workers.

## License

MIT
