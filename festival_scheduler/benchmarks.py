"""Benchmark suite and CLI runner for festival_scheduler."""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from dataclasses import asdict, dataclass

from .generators import SIZE_PRESETS, generate_festival_problem
from .models import SolverConfig
from .solver import FestivalSolver


@dataclass(frozen=True)
class BenchmarkRecord:
    """Measured telemetry for one synthetic benchmark run."""

    size: str
    scenario: str
    seed: int
    programs: int
    venues: int
    participants: int
    time_step_minutes: int
    status: str
    elapsed_seconds: float
    nodes_explored: int
    backtracks: int
    pruned_candidates: int
    propagation_operations: int
    max_depth: int
    total_candidates: int
    peak_memory_kb: float
    validated: bool
    mus_size: int | None
    minimality_verified: bool | None


def run_benchmark(
    *,
    size: str = "small",
    scenario: str = "planted",
    seed: int = 42,
    time_limit: float = 60.0,
    time_step_minutes: int = 1,
    track_memory: bool = True,
) -> BenchmarkRecord:
    """Execute one deterministic benchmark case and return measured metrics."""
    gen = generate_festival_problem(size=size, scenario=scenario, seed=seed)
    prob = gen.problem
    cfg = SolverConfig(
        max_time_seconds=time_limit,
        time_step_minutes=time_step_minutes,
        track_memory=track_memory,
    )
    res = FestivalSolver.solve(prob, cfg)
    stats = res.statistics
    validated = bool(res.validation and res.validation.is_valid)
    mus_size = len(res.explanation.conflicting_program_ids) if res.explanation else None
    min_ver = res.explanation.minimality_verified if res.explanation else None
    return BenchmarkRecord(
        size=size,
        scenario=scenario,
        seed=seed,
        programs=len(prob.programs),
        venues=len(prob.venues),
        participants=len(prob.participants),
        time_step_minutes=time_step_minutes,
        status=res.status.value,
        elapsed_seconds=round(stats.elapsed_seconds, 6),
        nodes_explored=stats.nodes_explored,
        backtracks=stats.backtracks,
        pruned_candidates=stats.pruned_candidates,
        propagation_operations=stats.propagation_operations,
        max_depth=stats.max_depth,
        total_candidates=stats.total_candidates,
        peak_memory_kb=round(stats.peak_memory_kb, 2),
        validated=validated,
        mus_size=mus_size,
        minimality_verified=min_ver,
    )


def format_records(records: list[BenchmarkRecord], fmt: str) -> str:
    """Render benchmark records as JSON, CSV, or plain table."""
    if fmt == "json":
        return json.dumps([asdict(r) for r in records], indent=2)
    if fmt == "csv":
        buf = io.StringIO()
        fieldnames = list(BenchmarkRecord.__dataclass_fields__.keys())
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for r in records:
            writer.writerow(asdict(r))
        return buf.getvalue()

    header = (
        f"{'Size':<7} {'Scenario':<13} {'Seed':>4} {'Progs':>5} {'Ven':>4} {'Part':>5} "
        f"{'Status':<20} {'Time(s)':>9} {'Nodes':>8} {'BT':>6} {'Pruned':>10} {'Mem(KB)':>10} {'Valid':<5}"
    )
    lines = [header, "-" * len(header)]
    for r in records:
        lines.append(
            f"{r.size:<7} {r.scenario:<13} {r.seed:>4} {r.programs:>5} {r.venues:>4} {r.participants:>5} "
            f"{r.status:<20} {r.elapsed_seconds:>9.4f} {r.nodes_explored:>8} {r.backtracks:>6} "
            f"{r.pruned_candidates:>10} {r.peak_memory_kb:>10.1f} {str(r.validated):<5}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Festival Scheduler Benchmark Runner")
    parser.add_argument(
        "--size",
        default="small",
        choices=[*SIZE_PRESETS.keys(), "all"],
        help="Problem size tier or 'all'.",
    )
    parser.add_argument(
        "--scenario",
        default="planted",
        choices=["planted", "infeasible", "dense", "tight", "heavy_travel", "all"],
        help="Synthetic constraint scenario or 'all'.",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed.")
    parser.add_argument("--seeds", default=None, help="Comma-separated seeds (overrides --seed).")
    parser.add_argument("--time-limit", type=float, default=60.0, help="Solver timeout in seconds.")
    parser.add_argument("--step", type=int, default=1, help="Candidate granularity in minutes.")
    parser.add_argument("--format", default="table", choices=["table", "json", "csv"], help="Output format.")
    parser.add_argument("--no-memory", action="store_true", help="Disable tracemalloc overhead measurement.")

    args = parser.parse_args(argv)
    sizes = list(SIZE_PRESETS.keys()) if args.size == "all" else [args.size]
    scenarios = (
        ["planted", "dense", "tight", "heavy_travel", "infeasible"]
        if args.scenario == "all"
        else [args.scenario]
    )
    seeds = (
        [int(s.strip()) for s in args.seeds.split(",") if s.strip()]
        if args.seeds
        else [args.seed]
    )

    records: list[BenchmarkRecord] = []
    for sz in sizes:
        for scen in scenarios:
            for sd in seeds:
                records.append(
                    run_benchmark(
                        size=sz,
                        scenario=scen,
                        seed=sd,
                        time_limit=args.time_limit,
                        time_step_minutes=args.step,
                        track_memory=not args.no_memory,
                    )
                )

    print(format_records(records, args.format))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
