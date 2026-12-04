# Meelad Fest Mark — Offline Festival Management & Solver-First Scheduling System

A fully **offline**, desktop-ready cultural festival management platform built with **Django 4.2**, **SQLite**, locally bundled frontend assets, and a standalone pure-Python **Constraint-Based Scheduling Engine** (`festival_scheduler/`).

No internet connection, external AI API, cloud database, payment gateway, or frontend CDN is required at runtime.

---

## 1. Project Overview

**Meelad Fest Mark** manages end-to-end cultural and academic festivals for institutions/madrasas—covering student rosters, teams, individual/group/general programs, registration links, venues, digital judging, prizes, scoreboards, PDF reports, winner posters, and constraint-based timetabling.

Following a **Solver-First Architecture**, `festival_scheduler/` operates as a completely independent Python library (zero Django imports) housing continuous 1-minute interval constraint modeling, trail-backed backtracking search, zero-trust independent schedule validation, subset-minimal infeasibility explanations, an exhaustive reference oracle, and synthetic benchmarks. Django (`applications/schedule/`) acts as a thin offline management interface and viewer around that engine.

Additional technical documentation:
- Architecture Audit: [docs/ARCHITECTURE_AUDIT.md](file:///home/user/myprojects/meelad_fest_mark/docs/ARCHITECTURE_AUDIT.md)
- Engine Design & Mathematical Model: [docs/SCHEDULER_DESIGN.md](file:///home/user/myprojects/meelad_fest_mark/docs/SCHEDULER_DESIGN.md)
- Benchmark Results & CLI Guide: [docs/BENCHMARKS.md](file:///home/user/myprojects/meelad_fest_mark/docs/BENCHMARKS.md)

---

## 2. Main Features

### Festival Management (Preserved & Local-First)
- **Institution & Section Management**: Multi-madrasa scoping supporting Boys, Girls, or Both sections, custom logos, signatures, and local Fest Rules PDF storage.
- **Student & Team Management**: Student bulk Excel upload, code numbers, categories, teams, team colour themes, and undoable trash recovery (`TrashItem`).
- **Programs & Registration**: Individual, group (multi-team + student participants), and general (team-wise) programs; expiring registration links and consent lock before scheduling.
- **Digital Judging & Scoring**: Configurable evaluation criteria, judge accounts/portals, rankings, prize assignment, live scoreboards, and statistics charts (locally bundled Chart.js).
- **Reports & Posters**: Locally generated PDFs (`reportlab`) for participant slips, venue schedules, certificates, all-results packets, and winner result posters (`Pillow`).

### Solver-First Scheduling & Timetable Dashboard
- **Minute-Precision Scheduling**: Schedules `[start_time, end_time)` half-open intervals at **1-minute integer precision** (`time_step_minutes=1` default) rather than coarse fixed grid slots.
- **Changeover & Asymmetric Inter-Venue Travel**: Enforces `Venue.changeover_minutes` (plus program `setup_minutes`) on consecutive venue bookings and directional `VenueTransition.travel_minutes` for shared participants moving between venues.
- **Three-Way Solver Verdicts**: Strictly distinguishes `FEASIBLE`, `PROVEN_INFEASIBLE`, and `SEARCH_LIMIT_REACHED`.
- **Verified Infeasibility Explanations (MUS)**: Extracts subset-minimal unsatisfiable program conflicts (`InfeasibilityExplainer`) under an isolated explanation budget, verifies both subset infeasibility and every 1-program removal before marking `minimality_verified=True`, and reports honestly if the explanation budget is exhausted.
- **Independent Schedule Validation**: Verifies every returned schedule—and every manual UI adjustment—through `ScheduleValidator.validate()` independently of solver search state.
- **Interactive Timetable & Configuration UI**: Multi-day timetable grid, filters (venue, time slot, program, participant, search query), live conflict preview API, `VenueTransition` travel configuration, persisted `ScheduleRunReport` telemetry/explanation panel, and confirmation-guarded schedule replacement.

---

## 3. Technology Stack

- **Language**: Python 3.10+
- **Scheduling Engine**: Standalone pure-Python package (`festival_scheduler/`) with bitmask domains & reversible undo trail
- **Web Framework**: Django 4.2
- **Database**: SQLite (`db.sqlite3`)
- **Frontend**: HTML, locally compiled Tailwind CSS (`app.min.css`), Vanilla JavaScript, locally bundled Alpine.js, Chart.js, QRCode.js, and Noto Sans Malayalam font
- **Document & Image Generation**: `reportlab`, `pypdf`, `openpyxl`, `Pillow`
- **Testing**: `pytest` (unit, differential, edge-case, benchmark tests) & Django Test Framework (`manage.py test`)

---

## 4. Architecture Overview

```mermaid
flowchart TB
    UI["Browser UI (Offline Local Assets: app.min.css, Alpine.js, Chart.js)"]
    subgraph Django["Django Offline Interface (meelad_fest_mark)"]
        Views["Schedule Views, Config & Live Conflict API"]
        Adapter["Thin Adapter (applications/schedule/services.py)"]
        ORM["ORM Models (Program, Venue, FestDay, VenueAvailability, VenueTransition, ScheduleEntry, ScheduleRunReport)"]
        FestApps["Festival Apps (accounts, scoreboard, program, subscription)"]
    end
    subgraph Core["Standalone Scheduling Library (festival_scheduler/, Zero Django Imports)"]
        Prob["models.py, problem.py, constraints.py, candidate_generator.py"]
        Search["trail.py, state.py, propagation.py, heuristics.py, search.py"]
        Explain["explanations.py (Budgeted Deletion MUS + Minimality Audit)"]
        Val["validator.py (Zero-Trust Independent ScheduleValidator)"]
        Ref["reference_solver.py, generators.py, benchmarks.py"]
    end
    DB[("Local SQLite (db.sqlite3) & Local Media")]

    UI -->|HTTP / CSRF / JSON| Views
    Views --> Adapter
    Views --> ORM
    FestApps --> ORM
    Adapter -->|Translates ORM <-> SchedulingProblem| Core
    Search -->|Validates FEASIBLE| Val
    Search -->|If PROVEN_INFEASIBLE| Explain
    Adapter -->|Revalidates manual edits| Val
    ORM --> DB
```

### Package Layout
- `festival_scheduler/`: Standalone pure-Python scheduling core (`models.py`, `exceptions.py`, `results.py`, `problem.py`, `constraints.py`, `candidate_generator.py`, `trail.py`, `state.py`, `propagation.py`, `heuristics.py`, `search.py`, `explanations.py`, `validator.py`, `solver.py`, `reference_solver.py`, `generators.py`, `benchmarks.py`).
- `tests/scheduler/`: Independent `pytest` suite covering models, constraints, candidate generation, trail rollback, propagation, backtracking search, verified MUS explanations, validator checks, edge cases, randomized differential tests against `BruteForceReferenceSolver`, and benchmarks.
- `applications/schedule/`: Thin Django adapter (`services.py`), models (`FestDay`, `VenueAvailability`, `ScheduleEntry`, `VenueTransition`, `ScheduleRunReport`), views, URLs, admin, and integration tests.
- `applications/program/`, `applications/accounts/`, `applications/scoreboard/`, `applications/subscription/`: Existing festival management apps configured for offline local SQLite and file storage.

---

## 5. Algorithm & Engineering Highlights

1. **Continuous 1-Minute Interval Model (`problem.py`, `constraints.py`, `candidate_generator.py`)**:
   - Models `[start_time, end_time)` in integer minutes with deterministic canonical candidate ordering and boundary offset preservation.
2. **Bitmask Domains & Reversible Trail (`trail.py`, `state.py`)**:
   - Candidates per program are grouped by venue and sorted ascending by start time so each `(program, venue)` occupies one contiguous bit range, pruned in $O(\log K)$ via `bisect` + bitwise operations.
   - `Trail` pushes atomic domain and assignment mutations prior to overwriting and restores exact state across nested `checkpoint()` / `rollback()` calls with zero deep-copying.
3. **Propagation, Heuristics & Iterative DFS (`propagation.py`, `heuristics.py`, `search.py`)**:
   - **Forward checking** filters neighbor domains immediately upon assignment across changeover/setup and asymmetric travel gaps.
   - **AC-3 bounds propagation** prunes unsupported intervals using active per-venue `[min_s, max_s]` bounds with an $O(1)$ span certificate.
   - **MRV + Degree tie-breaker** picks variables; sampled **LCV** orders values; iterative DFS enforces explicit `max_nodes`, `max_time_seconds`, and `cancel_check` budgets without Python recursion limits.
4. **Subset-Minimal Explanations & Independent Validation (`explanations.py`, `validator.py`)**:
   - `InfeasibilityExplainer` reduces `PROVEN_INFEASIBLE` instances under an isolated explanation budget and verifies both subset infeasibility and every 1-program removal before marking `minimality_verified=True`.
   - `ScheduleValidator.validate()` independently checks every hard constraint directly against the original `SchedulingProblem`.

---

## 6. Hard Constraints Enforced

- **Venue Eligibility, Capacity & Stage Rules**: `effective_capacity <= venue.capacity`, `supports_stage` / `supports_non_stage`, and `eligible_venue_ids`.
- **Availability Windows & Duration**: Exact `[start_time, start_time + duration)` containment within festival horizon, per-program earliest/latest/availability windows, venue windows (`VenueAvailability` or default opening/closing), participant windows, and team windows.
- **Same-Venue Overlap, Changeover & Setup**: Non-overlap plus `Venue.changeover_minutes` and `Program.setup_minutes`.
- **Participant Overlap & Asymmetric Inter-Venue Travel**: Shared participants never overlap and always receive directional `VenueTransition.travel_minutes` between venues.
- **Team Overlap**: Individual/team/group/general team units cannot overlap across programs.
- **Problem Integrity**: Finite horizon, positive durations, valid IDs, and non-negative changeover/travel/setup times enforced up front (`InvalidProblemError`).

---

## 7. Database Structure

SQLite (`db.sqlite3`) stores all local application data:
- **accounts**: `Madrasa` (institution profile, fest type, consent gate, local `fest_rules` PDF), `User`.
- **scoreboard**: `Team`, `ScreeningLink`.
- **program**: `Category`, `Student`, `Program` (`duration_minutes`, `earliest_start_time`, `latest_end_time`, `participants` M2M, `general_teams` M2M), `Venue` (`capacity`, `changeover_minutes`, `available_from`, `available_until`, `supports_stage`, `supports_non_stage`), `ProgramRule`, `Position`, `Grade`, `GeneralPosition`, `GroupPosition`, `Prize`, `Judge`, `EvaluationCriterion`, `Evaluation`, `TrashItem`.
- **schedule**: `FestDay` (`start_time`, `end_time`, `slot_minutes`, `is_active`), `VenueAvailability`, `VenueTransition` (directional `from_venue -> to_venue` `travel_minutes`), `ScheduleEntry`, `ScheduleRunReport` (persisted 3-way verdict, telemetry, verified explanation, warnings).
- **subscription**: Local `SubscriptionSettings` (`SUBSCRIPTION_ENABLED = False` by default in offline mode).

---

## 8. Standalone Python Usage (Without Django)

`festival_scheduler` imports zero Django modules and can run directly from any Python script:

```python
from festival_scheduler import (
    Festival,
    FestivalSolver,
    Program,
    SchedulingProblem,
    SolverConfig,
    Venue,
    VenueTransition,
)

problem = SchedulingProblem(
    festival=Festival(name="Annual Fest", horizon_start=0, horizon_end=180),
    venues=[Venue(id="v1", capacity=50, changeover_minutes=5), Venue(id="v2", capacity=30)],
    programs=[
        Program(id="p1", name="Qiraat", duration=23, participant_ids=frozenset({"s1"})),
        Program(id="p2", name="Speech", duration=19, participant_ids=frozenset({"s1"})),
    ],
    transitions=[VenueTransition("v1", "v2", travel_minutes=10)],
)

result = FestivalSolver.solve(problem, SolverConfig(time_step_minutes=1))
print(result.status.value, result.statistics.elapsed_seconds)
if result.schedule:
    for item in result.schedule.as_list():
        print(item.program_id, item.venue_id, item.start_time, item.end_time)
```

---

## 9. Installation & Offline Execution Instructions

Once dependencies are installed, the application runs completely offline with zero external services.

### Linux / macOS
```bash
cd /path/to/meelad_fest_mark
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver 127.0.0.1:8000
```

### Windows (PowerShell / Command Prompt)
```powershell
cd C:\path\to\meelad_fest_mark
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver 127.0.0.1:8000
```

Open `http://127.0.0.1:8000` in your browser. All CSS, JavaScript, fonts, and media load from local disk.

---

## 10. Testing Instructions & Latest Verified Results

### Standalone Scheduling Engine Suite (`pytest`)
```bash
.venv/bin/pytest -v
```
- **Observed Result**: `31 passed in 1.79s` covering domain integrity, half-open intervals, asymmetric travel & changeover, candidate generation, trail rollback, forward checking, AC-3 bounds propagation, MRV/LCV search limits & cancellation, 25 seeded differential comparisons against `BruteForceReferenceSolver`, verified MUS extraction + budget exhaustion honesty, validator checks, and synthetic benchmarks.

### Full Django Offline Suite (SQLite)
```bash
.venv/bin/python manage.py check
.venv/bin/python manage.py test --settings=meelad.test_sqlite
```
- **Observed Result**: `manage.py check` exited `0` (`System check identified no issues (0 silenced)`). `233 / 235` Django tests passed (all `accounts`, `program`, `scoreboard`, `subscription` tests pass; `71 / 73` `schedule` tests pass, with only 2 pre-existing `ScheduleBoardViewTests` body-class assertions at lines `524` & `604` on `?team=` pages that set `has-team-theme` in `templates/program/base.html`).

### Solver-First Django Integration Tests Only
```bash
.venv/bin/python manage.py test applications.schedule.tests.ConstraintSchedulerDjangoIntegrationTests --settings=meelad.test_sqlite
```
- **Observed Result**: `Ran 8 tests in 4.200s — OK`.

---

## 11. Benchmark CLI & Measured Scaling Results

Run benchmarks programmatically or via CLI:
```bash
.venv/bin/python -m festival_scheduler.benchmarks --size all --scenario all --seed 42 --time-limit 60
```

Summary of actual measured runs (`seed=42`, `time_step_minutes=1`, `track_memory=True` with `tracemalloc` — full per-scenario tables in [docs/BENCHMARKS.md](file:///home/user/myprojects/meelad_fest_mark/docs/BENCHMARKS.md)):

| Tier | Scale (Programs / Venues / Participants) | Planted Scenario Time | Status | Validated | Peak Traced Memory |
|---|---|---:|---|---|---:|
| Small | `10 / 3 / 30` | `0.0153s` | `FEASIBLE` | `True` | `234.8 KB` |
| Medium | `50 / 8 / 250` | `0.5981s` | `FEASIBLE` | `True` | `9,419.6 KB` |
| Large | `200 / 20 / 2,000` | `17.9217s` | `FEASIBLE` | `True` | `189,944.8 KB` |

- Across `small` (`0.0063s–0.0153s`), `medium` (`0.2169s–0.5981s`), and `large` (`9.3220s–17.9217s`), all 5 scenarios (`planted`, `dense`, `tight`, `heavy_travel`, `infeasible`) completed within the 60s budget at 1-minute precision.

---

## 12. Known Limitations & Honest Notes

1. **Explanation Budget on Large 200-Program Infeasible Instances**: When `large / infeasible` (1.71M candidates across 200 programs) is proven `PROVEN_INFEASIBLE` in `9.32s`, the default `explanation_time_seconds = 5.0` budget expires during MUS minimization, so `InfeasibilityExplainer` sets `minimality_verified = False` and reports `"PROVEN_INFEASIBLE — minimal explanation not completed within the explanation budget."` unless given a larger explanation budget.
2. **Candidate Memory at 1-Minute Grid Scale**: Generating every valid `(venue, minute)` candidate for 200 programs across 20 venues and a 600-minute horizon materializes ~1.74M `ScheduledProgram` objects (`~190 MB` traced memory). Explicitly setting `time_step_minutes > 1` reduces memory, with `FestivalSolver` automatically reporting `SEARCH_LIMIT_REACHED` instead of `PROVEN_INFEASIBLE` when discretized.
3. **Offline Subscription Gateway**: Online payment checkout in `applications/subscription/` is disabled offline (`SUBSCRIPTION_ENABLED = False`).
4. **Pre-existing `ScheduleBoardViewTests` Assertions**: Lines `524` and `604` of `applications/schedule/tests.py` still fail against `?team=` rendering `has-team-theme` in `templates/program/base.html` (pre-existing baseline behavior left untouched).
