"""Phase 5 tests for synthetic generators and benchmark CLI."""
import json
import subprocess
import sys

from festival_scheduler import FestivalSolver, ScheduleValidator, SolverConfig, SolverStatus
from festival_scheduler.benchmarks import main as bench_main
from festival_scheduler.benchmarks import run_benchmark
from festival_scheduler.generators import generate_festival_problem


def test_small_and_medium_scenarios_solve_and_validate():
    for scenario in ("planted", "dense", "tight", "heavy_travel"):
        gen_s = generate_festival_problem(size="small", scenario=scenario, seed=7)
        res_s = FestivalSolver.solve(gen_s.problem, SolverConfig(max_time_seconds=10.0))
        assert res_s.status == SolverStatus.FEASIBLE
        assert ScheduleValidator.validate(gen_s.problem, res_s.schedule).is_valid

    gen_m = generate_festival_problem(size="medium", scenario="planted", seed=11)
    res_m = FestivalSolver.solve(gen_m.problem, SolverConfig(max_time_seconds=15.0))
    assert res_m.status == SolverStatus.FEASIBLE
    assert ScheduleValidator.validate(gen_m.problem, res_m.schedule).is_valid


def test_small_infeasible_scenario_produces_verified_mus():
    gen = generate_festival_problem(size="small", scenario="infeasible", seed=19)
    res = FestivalSolver.solve(gen.problem, SolverConfig(max_time_seconds=10.0))
    assert res.status == SolverStatus.PROVEN_INFEASIBLE
    assert res.explanation is not None
    assert res.explanation.minimality_verified is True
    assert set(res.explanation.conflicting_program_ids) == {"infeas_1", "infeas_2", "infeas_3"}


def test_benchmark_runner_and_cli_json_output(capsys):
    rec = run_benchmark(size="small", scenario="planted", seed=5, time_limit=10.0, track_memory=True)
    assert rec.programs == 10
    assert rec.venues == 3
    assert rec.participants == 30
    assert rec.status == "FEASIBLE"
    assert rec.validated is True
    assert rec.peak_memory_kb >= 0

    code = bench_main(["--size", "small", "--scenario", "planted", "--seed", "5", "--format", "json"])
    assert code == 0
    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert isinstance(parsed, list) and len(parsed) == 1
    assert parsed[0]["status"] == "FEASIBLE"


def test_benchmark_module_cli_invocation():
    proc = subprocess.run(
        [sys.executable, "-m", "festival_scheduler.benchmarks", "--size", "small", "--seed", "3", "--format", "csv"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "small,planted,3,10,3,30" in proc.stdout
