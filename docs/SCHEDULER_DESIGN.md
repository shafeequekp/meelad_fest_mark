# Solver-First Scheduling Engine Design (`festival_scheduler`)

## 1. Architecture Overview

`meelad_fest_mark` follows a **Solver-First** architecture where all scheduling logic resides inside the standalone pure-Python `festival_scheduler` package (`0` Django imports), and Django (`applications/schedule/`) acts solely as an offline SQLite storage, configuration, and timetable viewing layer.

```text
Django UI & Forms (applications/schedule/)
        │
        ▼
Thin ORM Adapter (applications/schedule/services.py)
        │  Builds SchedulingProblem & maps minute offsets <-> FestDay + TimeField
        ▼
Standalone Core Engine (festival_scheduler/)
  ├── models.py / problem.py    ── Half-open [start, end) 1-minute domain & integrity checks
  ├── constraints.py            ── Eligibility, windows, changeover, setup, asymmetric travel, team rules
  ├── candidate_generator.py    ── Deterministic candidate interval generation (minute precision)
  ├── trail.py / state.py       ── Zero-copy int-bitmask domains, venue slices, & reversible undo Trail
  ├── propagation.py            ── Forward checking + O(1)-span bounds-consistent AC-3 propagation
  ├── heuristics.py             ── MRV + unassigned-degree tie-breaker + sampled LCV value ordering
  ├── search.py                 ── Iterative DFS backtracking with time/node/cancellation budgets
  ├── validator.py              ── Zero-trust independent ScheduleValidator
  └── explanations.py           ── Budgeted Deletion MUS extractor + minimality verification audit
```

## 2. Time Representation & Precision

- **Half-open intervals `[start_time, end_time)`** measured at **1-minute integer precision** from festival origin (`horizon_start` to `horizon_end`).
- Back-to-back equality `p1.end_time == p2.start_time` is permitted unless a changeover, setup, or travel gap pushes the required start later:
  $$\neg(\text{end}_1 + g_{1 \to 2} \le \text{start}_2 \;\lor\; \text{end}_2 + g_{2 \to 1} \le \text{start}_1)$$
- Django multi-day schedules map each active `FestDay` into a disjoint `1440`-minute block (`day_idx * 1440 + local_minute`).

## 3. Bitmask Domains & Reversible Trail (`trail.py`, `state.py`)

Instead of deep-copying candidate lists or hash sets on every search branch:
- Candidates for each program are grouped by `venue_id` and sorted ascending by `start_time`, giving each venue a contiguous bit slice `[base_bit, base_bit + count)`.
- Each program's active domain is a single arbitrary-precision Python `int` bitmask `domain_masks[i]` plus `domain_counts[i]`.
- Assigning `(p_i, v_1, s_1)` conflicts with neighbor `p_j` at venue `v_2` over a single contiguous forbidden start interval:
  $$[\;s_1 - \text{dur}_j - g_{2 \to 1} + 1,\;\; s_1 + \text{dur}_i + g_{1 \to 2} - 1\;]$$
  found via binary search (`bisect_left` / `bisect_right`) in $O(\log K)$ and masked out with one bitwise `& ~mask`.
- `Trail` pushes atomic tuples `(OP_DOMAIN, idx, old_mask, old_count)` and `(OP_ASSIGN, idx, old_assigned)`. Nested `checkpoint()` / `rollback()` calls restore exact solver state in $O(\Delta)$ without leaks.

## 4. Exact Bounds Propagation (`propagation.py`)

- **Forward Checking**: After every variable assignment, filters unassigned neighbor domains across same-venue changeover/setup and inter-venue directional travel / team overlap.
- **AC-3 Bounds Propagation**: Uses the minimum and maximum active start times `[min_s1, max_s1]` in each active venue slice of `src` to compute exact unsupported intervals on `dst`. Whenever a source venue retains span $\text{max}_{s_1} - \text{min}_{s_1} > \text{dur}_{\text{src}} + \text{dur}_{\text{dst}} + \max(g_{12} + g_{21}) - 2$, it is mathematically guaranteed to support all candidates of `dst` and is skipped in $O(1)$.

## 5. Three-Way Verdict Guarantee (`results.py`, `solver.py`)

`FestivalSolver.solve()` strictly distinguishes:
1. `FEASIBLE`: Verified by calling the independent `ScheduleValidator.validate(problem, schedule)` directly on the original problem (never trusting solver state).
2. `PROVEN_INFEASIBLE`: Returned ONLY when candidate generation is complete (`time_step_minutes == 1` and no per-program candidate truncation) AND exhaustive trail-backed search terminates without hitting `max_nodes`, `max_time_seconds`, or `cancel_check`.
3. `SEARCH_LIMIT_REACHED`: Returned whenever a budget limit, cancellation callback, or coarse candidate discretization (`time_step_minutes > 1` or truncation) stops search prior to proving infeasibility.

## 6. Verified Minimal Infeasibility Explanations (`explanations.py`)

When `PROVEN_INFEASIBLE` occurs and `extract_minimal_explanation=True`:
1. Unary empty-domain programs are reported immediately as verified 1-program minimal conflicts.
2. Otherwise `InfeasibilityExplainer` runs coarse block reduction followed by a deletion-based MUS pass under an isolated budget (`explanation_time_seconds`, `explanation_max_nodes`).
3. Before marking `minimality_verified=True`, it independently verifies both:
   - The final subset subproblem is `PROVEN_INFEASIBLE`.
   - Removing **each** individual program yields a `FEASIBLE` subproblem.
4. If the explanation budget runs out during extraction or verification, `explanation_budget_exhausted=True` and `minimality_verified=False` are reported explicitly alongside: `"PROVEN_INFEASIBLE — minimal explanation not completed within the explanation budget."`
