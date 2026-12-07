"""Benchmark the CDCL solver, its ablations and the DPLL baseline on SATLIB.

For every (instance, solver) pair the answer is verified:

* SAT    -> the model is checked against every clause;
* UNSAT  -> for the default CDCL configuration a DRUP proof is written and
            checked by the built-in forward checker and by drat-trim;
* every answer is compared with MiniSat 2.2 (through PySAT) and with the
  family's known label (uf = SAT, uuf = UNSAT, ...).

Results go to reports/benchmark.json, reports/summary.md and reports/*.png.

Usage:
    python scripts/fetch_benchmarks.py
    python scripts/benchmark.py --per-family 20 --timeout 20 --workers 4
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import statistics
import sys
import tempfile
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from cdclsat import Result, Solver, SolverConfig, check_model, read_dimacs  # noqa: E402
from cdclsat.dpll import DPLLSolver  # noqa: E402
from cdclsat.drup import check_proof_file  # noqa: E402
import drat_trim  # noqa: E402
from fetch_benchmarks import DATA, FAMILIES  # noqa: E402

SOLVERS = {
    "cdcl": SolverConfig(),
    "cdcl-luby": SolverConfig(restarts="luby"),
    "cdcl-norestart": SolverConfig(restarts="none"),
    "cdcl-nominimize": SolverConfig(minimize=False),
    "cdcl-static": SolverConfig(heuristic="static", phase_saving=False),
    "dpll": None,
}
PROOF_SOLVER = "cdcl"


def expected_label(family: str, path: Path) -> str | None:
    label = FAMILIES[family][1]
    if label is None and family == "aim":
        return "SAT" if "yes" in path.name else "UNSAT"
    return label


def pick_instances(per_family: int, seed: int) -> list[tuple[str, Path]]:
    rng = random.Random(seed)
    out = []
    for fam in FAMILIES:
        files = sorted((DATA / fam).glob("*.cnf"))
        if not files:
            raise SystemExit(f"no instances for {fam}; run scripts/fetch_benchmarks.py")
        chosen = files if len(files) <= per_family else sorted(rng.sample(files, per_family))
        out.extend((fam, f) for f in chosen)
    return out


def reference_clauses(path: str) -> list[list[int]]:
    """Independent minimal DIMACS reader for the reference solver.

    Deliberately shares no code with :mod:`cdclsat.cnf`: it reads exactly the
    number of clauses the header declares (the drat-trim convention), so a
    parser bug in the project cannot leak into the reference answer.
    """
    tokens: list[str] = []
    declared = None
    for line in Path(path).read_text().splitlines():
        if line.startswith("c"):
            continue
        if line.startswith("p"):
            declared = int(line.split()[3])
            continue
        if line.startswith("%"):
            break
        tokens.extend(line.split())
    clauses, cur = [], []
    for tok in tokens:
        if len(clauses) == declared:
            break
        lit = int(tok)
        if lit == 0:
            clauses.append(cur)
            cur = []
        else:
            cur.append(lit)
    return clauses


def minisat_answer(task: tuple[str, float]) -> tuple[str, float]:
    """Reference answer from MiniSat 2.2 (C++, via PySAT), with a timeout."""
    import threading
    from pysat.solvers import Minisat22
    path, timeout = task
    clauses = reference_clauses(path)
    t0 = time.perf_counter()
    with Minisat22(bootstrap_with=clauses) as s:
        timer = threading.Timer(timeout, s.interrupt)
        timer.start()
        ok = s.solve_limited(expect_interrupt=True)
        timer.cancel()
    status = {True: "SAT", False: "UNSAT", None: "TIMEOUT"}[ok]
    return status, time.perf_counter() - t0


def run_one(task: tuple) -> dict:
    family, path, solver_name, timeout, drat_exe = task
    cnf = read_dimacs(path)
    rec = {"family": family, "instance": Path(path).name, "solver": solver_name,
           "vars": cnf.num_vars, "clauses": cnf.num_clauses}
    proof_path = None
    if solver_name == "dpll":
        solver = DPLLSolver(cnf)
    else:
        proof_fh = None
        if solver_name == PROOF_SOLVER:
            fd, proof_path = tempfile.mkstemp(suffix=".drup", dir=ROOT / ".cache")
            proof_fh = os.fdopen(fd, "w")
        solver = Solver(cnf, SOLVERS[solver_name], proof_fh)
    res = solver.solve(time_limit=timeout)
    if proof_path is not None:
        solver.proof.close()
    rec["status"] = {Result.SAT: "SAT", Result.UNSAT: "UNSAT",
                     Result.UNKNOWN: "TIMEOUT"}[res.status]
    rec.update({k: res.stats.as_dict()[k] for k in
                ("seconds", "conflicts", "decisions", "propagations", "restarts",
                 "learned", "deleted")})
    if res.status is Result.SAT:
        rec["model_ok"] = check_model(cnf.clauses, res.model)
    if proof_path is not None:
        if res.status is Result.UNSAT:
            rec["proof_bytes"] = os.path.getsize(proof_path)
            t0 = time.perf_counter()
            chk = check_proof_file(cnf, proof_path)
            rec["proof_ok"] = chk.valid
            rec["proof_check_seconds"] = time.perf_counter() - t0
            if drat_exe:
                rec["drat_trim"] = drat_trim.check(Path(drat_exe), Path(path),
                                                   Path(proof_path))
        os.unlink(proof_path)
    return rec


def par2(times: list[float], timeouts: int, timeout: float) -> float:
    n = len(times) + timeouts
    return (sum(times) + 2 * timeout * timeouts) / n if n else 0.0


def summarise(records: list[dict], timeout: float) -> dict:
    out: dict = {}
    families = list(dict.fromkeys(r["family"] for r in records))
    for solver in SOLVERS:
        rows = [r for r in records if r["solver"] == solver]
        per_fam = {}
        for fam in families + ["ALL"]:
            rs = [r for r in rows if fam == "ALL" or r["family"] == fam]
            solved = [r for r in rs if r["status"] != "TIMEOUT"]
            times = [r["seconds"] for r in solved]
            per_fam[fam] = {
                "instances": len(rs),
                "solved": len(solved),
                "par2": round(par2(times, len(rs) - len(solved), timeout), 3),
                "median_seconds_solved": round(statistics.median(times), 4) if times else None,
                "total_conflicts": sum(r["conflicts"] for r in rs),
            }
        out[solver] = per_fam
    return out


def write_markdown(report: dict, path: Path) -> None:
    s = report["summary"]
    fams = [f for f in s["cdcl"] if f != "ALL"] + ["ALL"]
    lines = ["# Benchmark summary", "",
             f"Instances: {report['config']['instances']} "
             f"({report['config']['per_family']} per family max, seed "
             f"{report['config']['seed']}), timeout {report['config']['timeout']} s, "
             f"{report['config']['workers']} parallel workers, "
             f"{report['config']['machine']}.", "",
             "## Solved instances (PAR-2 seconds in brackets)", "",
             "| family | " + " | ".join(SOLVERS) + " |",
             "|---" * (len(SOLVERS) + 1) + "|"]
    for f in fams:
        cells = [f"{s[sv][f]['solved']}/{s[sv][f]['instances']} ({s[sv][f]['par2']})"
                 for sv in SOLVERS]
        lines.append(f"| {f} | " + " | ".join(cells) + " |")
    v = report["verification"]
    lines += ["", "## Verification", ""]
    lines += [f"- {k}: {val}" for k, val in v.items()]
    m = report["minisat"]
    lines += ["", "## Reference: MiniSat 2.2 (C++, via PySAT)", "",
              f"- solved: {m['solved']}/{m['instances']}",
              f"- on the {m['both_solved_with_cdcl']} instances both solved: "
              f"MiniSat {m['total_seconds_same_instances']} s total, "
              f"cdcl (pure Python) "
              f"{m['cdcl_total_seconds_same_instances']} s "
              f"({m['slowdown_vs_minisat']}x slower)"]
    lines += ["", "## Conflicts: cdcl vs dpll (instances both solved)", "",
              f"- median conflict ratio dpll/cdcl: {report['cdcl_vs_dpll']['median_conflict_ratio']}",
              f"- instances both solved: {report['cdcl_vs_dpll']['both_solved']}"]
    path.write_text("\n".join(lines) + "\n")


def plot(records: list[dict], timeout: float, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(7, 4.5))
    for solver in SOLVERS:
        times = sorted(r["seconds"] for r in records
                       if r["solver"] == solver and r["status"] != "TIMEOUT")
        ax.step(range(1, len(times) + 1), times, where="post", label=solver)
    ax.set_yscale("log")
    ax.set_xlabel("instances solved")
    ax.set_ylabel("time per instance (s, log)")
    ax.set_title(f"Cactus plot, SATLIB subset, timeout {timeout:g} s")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=130)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-family", type=int, default=20)
    ap.add_argument("--timeout", type=float, default=20.0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--no-drat-trim", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "reports"))
    args = ap.parse_args()

    (ROOT / ".cache").mkdir(exist_ok=True)
    out = Path(args.out)
    out.mkdir(exist_ok=True)
    drat_exe = None if args.no_drat_trim else drat_trim.build()
    instances = pick_instances(args.per_family, args.seed)
    tasks = [(fam, str(p), s, args.timeout, str(drat_exe) if drat_exe else None)
             for fam, p in instances for s in SOLVERS]
    print(f"{len(instances)} instances x {len(SOLVERS)} solvers = {len(tasks)} runs",
          file=sys.stderr)
    t0 = time.time()
    with Pool(args.workers) as pool:
        records = []
        for i, rec in enumerate(pool.imap_unordered(run_one, tasks), 1):
            records.append(rec)
            if i % 50 == 0:
                print(f"  {i}/{len(tasks)} ({time.time() - t0:.0f}s)", file=sys.stderr)
        ref = dict(zip([str(p) for _, p in instances],
                       pool.map(minisat_answer,
                                [(str(p), args.timeout) for _, p in instances])))
    records.sort(key=lambda r: (r["family"], r["instance"], r["solver"]))

    # Verification against MiniSat and the family labels.
    by_name = {p.name: (fam, p) for fam, p in instances}
    wrong_vs_minisat = wrong_vs_label = 0
    for r in records:
        fam, p = by_name[r["instance"]]
        r["minisat"] = ref[str(p)][0]
        if r["status"] != "TIMEOUT":
            wrong_vs_minisat += r["minisat"] != "TIMEOUT" and r["status"] != r["minisat"]
            lab = expected_label(fam, p)
            wrong_vs_label += lab is not None and r["status"] != lab
    sat = [r for r in records if r["status"] == "SAT"]
    proofs = [r for r in records if "proof_ok" in r]
    verification = {
        "answers disagreeing with MiniSat": wrong_vs_minisat,
        "answers disagreeing with family label": wrong_vs_label,
        "SAT answers with a valid model": f"{sum(r['model_ok'] for r in sat)}/{len(sat)}",
        "cdcl UNSAT proofs accepted by built-in DRUP checker":
            f"{sum(r['proof_ok'] for r in proofs)}/{len(proofs)}",
        "cdcl UNSAT proofs verified by drat-trim":
            f"{sum(r.get('drat_trim') == 'VERIFIED' for r in proofs)}/{len(proofs)}"
            if drat_exe else "drat-trim not available",
    }

    # Speed relative to MiniSat and conflict reduction vs DPLL.
    cdcl_rows = {r["instance"]: r for r in records if r["solver"] == "cdcl"}
    dpll_rows = {r["instance"]: r for r in records if r["solver"] == "dpll"}
    solved_cdcl = [n for n, r in cdcl_rows.items() if r["status"] != "TIMEOUT"]
    ms_solved = sum(st != "TIMEOUT" for st, _ in ref.values())
    both_ms = [n for n in solved_cdcl if ref[str(by_name[n][1])][0] != "TIMEOUT"]
    ms_same = sum(ref[str(by_name[n][1])][1] for n in both_ms)
    cd_same = sum(cdcl_rows[n]["seconds"] for n in both_ms)
    both = [n for n in solved_cdcl if dpll_rows[n]["status"] != "TIMEOUT"
            and cdcl_rows[n]["conflicts"] > 0]
    ratios = [dpll_rows[n]["conflicts"] / cdcl_rows[n]["conflicts"] for n in both]

    report = {
        "config": {"per_family": args.per_family, "timeout": args.timeout,
                   "workers": args.workers, "seed": args.seed,
                   "instances": len(instances),
                   "machine": f"{platform.machine()} {platform.system()}, "
                              f"Python {platform.python_version()}",
                   "wall_seconds": round(time.time() - t0, 1)},
        "summary": summarise(records, args.timeout),
        "verification": verification,
        "minisat": {"solved": ms_solved, "instances": len(ref),
                    "both_solved_with_cdcl": len(both_ms),
                    "total_seconds_same_instances": round(ms_same, 3),
                    "cdcl_total_seconds_same_instances": round(cd_same, 3),
                    "slowdown_vs_minisat": round(cd_same / ms_same, 1) if ms_same else None},
        "cdcl_vs_dpll": {"both_solved": len(both),
                         "median_conflict_ratio": round(statistics.median(ratios), 1)
                         if ratios else None},
        "records": records,
    }
    (out / "benchmark.json").write_text(json.dumps(report, indent=1))
    write_markdown(report, out / "summary.md")
    plot(records, args.timeout, out / "cactus.png")
    print((out / "summary.md").read_text())


if __name__ == "__main__":
    main()
