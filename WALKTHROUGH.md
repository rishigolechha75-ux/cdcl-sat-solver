# Walkthrough: cdcl-sat-solver

This document explains the project from the ground up so you can study it,
defend it in an interview and extend it.

## 1. The problem and why it matters

**Boolean satisfiability (SAT)** asks: given a formula over true/false
variables, is there an assignment that makes it true? Formulas are written in
**conjunctive normal form (CNF)**: an AND of clauses, each clause an OR of
literals (a variable or its negation). Example: `(x1 OR NOT x2) AND (x2 OR x3)`.

SAT was the first problem proved NP-complete (Cook, 1971), so no known
algorithm is fast on every input. In practice, though, modern solvers handle
industrial formulas with millions of clauses. They sit underneath hardware
verification (Intel, ARM), software model checking, package dependency
resolution (e.g. some Linux package managers and conda's solver), scheduling,
cryptanalysis, and SMT solvers such as Z3, which in turn power program
analysers. The algorithm behind that success is **CDCL**: conflict-driven
clause learning. Implementing it is a compact way to learn search, data-
structure engineering and formal verification in one project.

Two answers are possible, and both should be checkable:

* **SAT**: the solver prints a model; anyone can check it clause by clause.
* **UNSAT**: there is nothing to print... unless the solver logs a **proof**.
  This project writes **DRUP** proofs and checks them with an independent
  checker, which is how the SAT Competition validates UNSAT answers.

## 2. Architecture and data flow

```
 DIMACS file ──> cnf.parse_dimacs ──> CNF(num_vars, clauses)
                                          │
                       ┌──────────────────┴─────────────────┐
                       ▼                                    ▼
             solver.Solver (CDCL)                  dpll.DPLLSolver
   propagate ─> conflict? ─> analyze (1-UIP)        (same propagation,
      ▲              │          │ learned clause     no learning,
      │              │          ▼                    chronological
      │              │     backjump + assert         backtracking)
      │              ▼
      │       decide (VSIDS heap, saved phase)
      │       restart? (Glucose LBD averages / Luby)
      │       reduce learned DB? (by LBD)
      │
      └── proof stream (DRUP lines: lemma / d lemma / 0)
                       │
       SAT: model ──> cnf.check_model
       UNSAT: proof ──> drup.check_proof (built-in)  and  drat-trim (external)
```

## 3. File-by-file tour

| File | What it does |
|---|---|
| `cdclsat/cnf.py` | `CNF` dataclass, DIMACS parser/writer (handles multi-line clauses, SATLIB's `%` terminator, a stray trailing `0`, gzip), `check_model`. |
| `cdclsat/solver.py` | The CDCL solver. Read it in this order: literal encoding (module docstring), `_enqueue`, `_propagate`, `_analyze`, `_lit_redundant`, `_pick_branch_lit`, `_search`, then `_reduce_db` and the restart policies. |
| `cdclsat/dpll.py` | The baseline. Subclasses `Solver` and overrides only `_search`, so both solvers share the exact same propagation code. The difference in results is therefore due to the algorithm, not to implementation quality. |
| `cdclsat/drup.py` | Forward DRUP checker. Re-implements watched-literal propagation over plain DIMACS integers, sharing no logic with the solver. |
| `cdclsat/generators.py` | Pigeonhole (always UNSAT, exponentially hard for resolution), n-queens (SAT for n >= 4), uniform random k-SAT. Used as tests with known answers. |
| `cdclsat/cli.py` | `python -m cdclsat file.cnf [--proof p.drup --check]`. SAT-competition output format and exit codes (10 SAT, 20 UNSAT). |
| `scripts/fetch_benchmarks.py` | Downloads SATLIB families at runtime into `data/` (not committed). Only `.cnf` members are extracted, flattened, so archive paths cannot escape the folder. |
| `scripts/drat_trim.py` | Downloads drat-trim at a pinned commit and compiles it with `cc`. |
| `scripts/benchmark.py` | Runs every solver on every selected instance in a process pool, verifies every answer, writes `reports/`. |
| `tests/` | 76 pytest tests: parser edge cases, brute-force cross-checks of every solver configuration, proof checking of real and corrupted proofs, CLI. |

## 4. How the solver works, step by step

### 4.1 Literal encoding
Variable `v` becomes literal codes `2v` (positive) and `2v+1` (negative).
Negation is `lit ^ 1`, the variable is `lit >> 1`. Arrays indexed by literal
code make "is this literal true?" a single list lookup, which matters a lot
in Python where every attribute access costs.

### 4.2 Unit propagation with two watched literals
If all literals of a clause but one are false, the last one must be true
(unit rule). Checking every clause after every assignment is too slow, so
each clause **watches two of its literals** (`c[0]` and `c[1]`). A clause can
only become unit or conflicting when a watched literal becomes false, so when
literal `l` is assigned false we only visit clauses that watch `l`. For each:
if the other watch is true, skip; otherwise look for a replacement non-false
literal and move the watch; if none exists the clause is unit (assign `c[0]`)
or conflicting (both watches false). The key property: **nothing needs to be
undone on backtracking**, because watches on unassigned literals stay valid.

### 4.3 Conflict analysis (first UIP)
When propagation finds a conflicting clause, the solver walks the **implication
graph** backwards along the trail, resolving the conflict clause with the
reason clauses of current-level literals until exactly one current-level
literal is left. That literal is the **first unique implication point**.
The result is a learned clause that is (a) implied by the formula, (b) false
under the current assignment and (c) becomes unit after backjumping, which
directly forces the UIP's negation. Then **recursive minimisation** removes
literals implied by other literals in the clause (MiniSat's `litRedundant`,
with an abstract-level bitmask to fail fast).

### 4.4 Non-chronological backjumping
The solver jumps back to the **second-highest decision level** in the learned
clause, not merely one level. Decisions in between were irrelevant to the
conflict, so undoing them loses nothing and avoids re-exploring the same
dead end. DPLL, by contrast, flips only the most recent decision.

### 4.5 VSIDS and phase saving
Every variable seen during conflict analysis gets its activity bumped by
`var_inc`, and `var_inc` is divided by 0.95 after each conflict, which is the
same as exponentially decaying all other activities without touching them.
The next decision picks the unassigned variable with the highest activity from
a binary heap (Python's `heapq` with lazy deletion: stale entries are skipped
on pop). **Phase saving** assigns it the polarity it last had, so the solver
"returns" to partial solutions it had found before a restart.

### 4.6 Restarts
A restart backtracks to level 0 but keeps learned clauses and activities.
Two policies: **Luby** (restart after 100 x 1,1,2,1,1,2,4,... conflicts) and
**Glucose-style**: keep a fast (window ~32) and slow (window ~4096)
exponential moving average of learned-clause LBD and restart when recent
clauses are notably worse (fast > 1.25 x slow).

### 4.7 LBD and clause-database reduction
**LBD** (literal block distance, Audemard and Simon 2009) is the number of
distinct decision levels in a learned clause. Low-LBD clauses ("glue
clauses", LBD <= 2) link few decisions and tend to stay useful. Every
`2000 + 300k` conflicts the solver deletes half of the learned clauses with
LBD > 2, worst LBD first, never deleting a clause that is currently the reason
for an assignment ("locked").

### 4.8 Proof logging
Every learned clause is written as a DRUP lemma, every deletion as `d ...`,
and the empty clause as `0`. Each lemma is **RUP**: asserting its negation and
unit-propagating yields a conflict. This holds for first-UIP clauses (and
for minimised ones) by construction, which is why a checker can verify them
one by one.

## 5. Key design decisions and trade-offs

* **Pure Python.** Readable and easy to instrument, but roughly two orders of
  magnitude slower than C++ on hard instances. The alternative was C++ or Rust
  with Python bindings; the goal here is an explainable, verifiable
  implementation, and the benchmark reports the gap to MiniSat honestly.
* **Clauses as Python lists, metadata in a dict keyed by `id(clause)`.**
  Avoids a class per clause (attribute access is slow). The cost is that
  clause identity matters (`is` checks for locked clauses).
* **Lazy heap instead of an indexed heap.** MiniSat uses a heap supporting
  decrease-key. `heapq` has none, so bumped variables are pushed again and
  stale entries skipped; the heap is rebuilt if it grows past `8n + 1024`.
* **Forward DRUP checking instead of backward (drat-trim).** Forward checking
  is simpler to get right; backward checking with core-first propagation is
  much faster on large proofs because it only verifies lemmas used in the
  refutation. Using both gives independent confirmation.
* **DPLL baseline shares propagation code.** Makes the comparison about the
  algorithm. A weaker alternative would be a naive DPLL without watched
  literals, which would exaggerate CDCL's advantage.
* **Reference answers through an independent reader.** The first benchmark
  run exposed a parser bug: a stray `0` at the end of the `pret` files was read
  as an empty clause, making those instances "trivially UNSAT". The MiniSat
  reference had used the same parser and so agreed. drat-trim, which reads the
  file itself, rejected the proof and exposed the bug. The harness now feeds
  MiniSat through a separate minimal reader. This is a good story for
  interviews about why independent verification matters.

## 6. How the evaluation works and how to read it

`scripts/benchmark.py` picks up to 20 instances per SATLIB family (fixed seed),
then runs 6 solvers on each with a per-instance timeout:

* `cdcl`: default (VSIDS, Glucose restarts, minimisation, DB reduction),
* `cdcl-luby`, `cdcl-norestart`, `cdcl-nominimize`, `cdcl-static`:
  ablations, each turning one feature off or swapping it,
* `dpll`: the baseline.

Metrics:

* **Solved** within the timeout; the main number in SAT competitions.
* **PAR-2**: mean runtime where each timeout counts as twice the timeout.
  Lower is better; it combines speed and coverage.
* **Conflicts**: machine-independent measure of search effort.
* **Cactus plot** (`reports/cactus.png`): for each solver, instances sorted by
  runtime; a curve further right and lower is better.

Verification: every SAT model checked, every UNSAT answer of `cdcl` proof-
checked twice, all answers compared with MiniSat and with the family label.

Families: `uf`/`uuf` are uniform random 3-SAT at the phase transition
(clause/variable ratio about 4.26; `uf` = satisfiable, `uuf` = not); `flat` is
graph colouring; `aim` are artificially generated instances; `dubois` and
`pret` are parity-like problems that are hard for DPLL but easy with
learning; `hole` is pigeonhole, which is exponentially hard for any
resolution-based solver, CDCL included.

## 7. Likely interview questions

1. **Why is SAT NP-complete yet solved fast in practice?** NP-completeness is
   a worst-case statement. Industrial formulas have structure (locality,
   small backdoors, modularity) that learning and VSIDS exploit.
2. **What is the difference between DPLL and CDCL?** CDCL adds conflict
   analysis that learns a new clause, non-chronological backjumping, activity-
   based branching and restarts. DPLL just flips the last decision.
3. **Explain two-watched literals and why backtracking is free.** See 4.2:
   a clause only matters when one of two non-false watched literals becomes
   false; unassigning literals cannot invalidate a watch.
4. **What is a UIP and why the first one?** A node in the current level's
   implication graph through which every path from the decision to the
   conflict passes. The first UIP (closest to the conflict) gives the
   shortest-backjumping, empirically best clause and is always asserting.
5. **Why does the learned clause become unit after backjumping?** All its
   other literals are false at levels <= the backjump level; the UIP literal
   was the only current-level one and is now unassigned.
6. **What does VSIDS approximate?** Variables involved in recent conflicts;
   exponential decay focuses the search on the currently hard sub-problem.
7. **Why restart if learned clauses are kept?** Restarts escape bad early
   decisions (heavy-tailed runtimes) while keeping knowledge; phase saving
   makes the restart cheap.
8. **What is LBD and why use it for clause deletion?** Number of distinct
   decision levels; low LBD clauses connect few "blocks" of propagations and
   are much more likely to propagate again.
9. **How do you trust an UNSAT answer?** Proof logging (DRUP/DRAT) and an
   independent checker. SAT answers are checked by evaluating the model.
10. **What is RUP?** Reverse unit propagation: clause C is RUP w.r.t. F if
    unit propagation on F plus the negation of C gives a conflict.
11. **Why is pigeonhole hard?** Haken (1985) showed resolution refutations of
    PHP need exponential size, and CDCL's learning is a form of resolution.
    `cdcl-static` doing better on small holes is luck in the order, not a
    way around the lower bound.
12. **Why is random 3-SAT hardest near ratio 4.26?** Below it formulas are
    almost always satisfiable with many solutions; above, contradictions
    appear quickly. At the threshold, both are hard to establish.
13. **How would you make this 100x faster?** Port the hot loops (propagate,
    analyze) to C/Rust; use flat clause arenas with blocker literals in watch
    lists; special-case binary clauses; inprocessing (vivification,
    subsumption, bounded variable elimination).
14. **How does your benchmark avoid fooling itself?** Fixed seed, timeouts
    recorded as timeouts, every answer verified, reference solver fed through a
    separate parser, numbers in the README copied from `reports/`.

## 8. Concepts to study further

* Marques-Silva and Sakallah, *GRASP: A Search Algorithm for Propositional
  Satisfiability* (1999), the origin of clause learning.
  https://doi.org/10.1109/12.769433
* Moskewicz et al., *Chaff: Engineering an Efficient SAT Solver* (DAC 2001):
  two watched literals and VSIDS. https://doi.org/10.1145/378239.379017
* Eén and Sörensson, *An Extensible SAT-solver* (MiniSat, SAT 2003).
  http://minisat.se/Papers.html
* Audemard and Simon, *Predicting Learnt Clauses Quality in Modern SAT
  Solvers* (IJCAI 2009): LBD and Glucose.
  https://www.ijcai.org/Proceedings/09/Papers/074.pdf
* Wetzler, Heule and Hunt, *DRAT-trim* (SAT 2014).
  https://github.com/marijnheule/drat-trim
* Biere, Heule, van Maaren, Walsh (eds.), *Handbook of Satisfiability*,
  2nd ed., IOS Press 2021, chapters 3-4 on CDCL.
* SATLIB benchmark library: https://www.cs.ubc.ca/~hoos/SATLIB/benchm.html
