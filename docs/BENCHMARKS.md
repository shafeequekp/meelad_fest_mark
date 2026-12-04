# Scheduler Benchmarks (`festival_scheduler`)

All measurements below were recorded on the local machine using the exact command:

```bash
.venv/bin/python -m festival_scheduler.benchmarks --size <size> --scenario all --seed 42 --time-limit 60
```

Precision: **1-minute integer intervals** (`time_step_minutes = 1`, `max_candidates_per_program = None`, `track_memory = True` with `tracemalloc`).

## Small & Medium Tiers (`seed = 42`, `--time-limit 60`)

| Size | Scenario | Programs | Venues | Participants | Verdict | Elapsed (s) | Nodes | Backtracks | Pruned Candidates | Peak Mem (KB) | Validated |
|---|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---|
| Small | `planted` | 10 | 3 | 30 | `FEASIBLE` | 0.0153 | 10 | 0 | 987 | 234.8 | `True` |
| Small | `dense` | 10 | 3 | 30 | `FEASIBLE` | 0.0132 | 10 | 0 | 948 | 172.6 | `True` |
| Small | `tight` | 10 | 3 | 30 | `FEASIBLE` | 0.0063 | 10 | 0 | 167 | 48.7 | `True` |
| Small | `heavy_travel` | 10 | 3 | 30 | `FEASIBLE` | 0.0138 | 10 | 0 | 1,134 | 179.2 | `True` |
| Small | `infeasible` | 10 | 3 | 30 | `PROVEN_INFEASIBLE` | 0.0075 | 14 | 14 | 6,238 | 88.8 | `N/A` (`False`) |
| Medium | `planted` | 50 | 8 | 250 | `FEASIBLE` | 0.5981 | 50 | 0 | 26,167 | 9,419.6 | `True` |
| Medium | `dense` | 50 | 8 | 250 | `FEASIBLE` | 0.5773 | 50 | 0 | 27,844 | 9,335.5 | `True` |
| Medium | `tight` | 50 | 8 | 250 | `FEASIBLE` | 0.2169 | 50 | 0 | 3,577 | 3,144.7 | `True` |
| Medium | `heavy_travel` | 50 | 8 | 250 | `FEASIBLE` | 0.5877 | 50 | 0 | 26,825 | 9,313.0 | `True` |
| Medium | `infeasible` | 50 | 8 | 250 | `PROVEN_INFEASIBLE` | 0.2442 | 44 | 44 | 109,290 | 5,080.7 | `N/A` (`False`) |

## Large Tier — 200 Programs, 20 Venues, 2,000 Participants (`seed = 42`, `--time-limit 60`, JSON output)

| Size | Scenario | Programs | Venues | Participants | Verdict | Elapsed (s) | Nodes | Backtracks | Pruned Candidates | Prop Ops | Total Candidates | Peak Mem (KB) | Validated | MUS Verified |
|---|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| Large | `planted` | 200 | 20 | 2,000 | `FEASIBLE` | 17.9217 | 200 | 0 | 423,958 | 39,800 | 1,740,210 | 189,944.77 | `True` | — |
| Large | `dense` | 200 | 20 | 2,000 | `FEASIBLE` | 16.8659 | 200 | 0 | 405,486 | 39,800 | 1,740,195 | 192,445.44 | `True` | — |
| Large | `tight` | 200 | 20 | 2,000 | `FEASIBLE` | 9.4845 | 200 | 0 | 36,164 | 40,928 | 117,240 | 102,012.79 | `True` | — |
| Large | `heavy_travel` | 200 | 20 | 2,000 | `FEASIBLE` | 17.1311 | 200 | 0 | 443,405 | 39,800 | 1,738,305 | 189,419.62 | `True` | — |
| Large | `infeasible` | 200 | 20 | 2,000 | `PROVEN_INFEASIBLE` | 9.3220 | 140 | 140 | 1,160,995 | 56,796 | 1,715,370 | 125,174.84 | `False` | `False`* |

\*Note on `large / infeasible`: The main search proved `PROVEN_INFEASIBLE` in `9.32s` (`140` backtracks, `1,160,995` candidates pruned). With the default `explanation_time_seconds = 5.0` budget, extracting a full deletion-based MUS across 1.71M generated candidates exhausted the 5.0s explanation budget cleanly and reported `minimality_verified = False` instead of making an unverified minimality claim or timing out the UI.

## Running Benchmarks Yourself

```bash
# Single scenario with JSON output
.venv/bin/python -m festival_scheduler.benchmarks --size large --scenario planted --seed 42 --time-limit 60 --format json

# Full suite across sizes and scenarios in CSV format
.venv/bin/python -m festival_scheduler.benchmarks --size all --scenario all --seeds 1,7,42 --format csv
```
