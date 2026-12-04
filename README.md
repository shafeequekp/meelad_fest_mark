# Meelad Fest Mark — Offline Festival Management & Constraint-Based Scheduling System

A fully **offline**, desktop-ready cultural festival management platform built with **Django 4.2**, **SQLite**, locally bundled frontend assets, and a standalone Python **Constraint-Based Scheduling Engine** (`fest_scheduler`).

No internet connection, external AI API, cloud database, payment gateway, or frontend CDN is required at runtime.

---

## 1. Project Overview

**Meelad Fest Mark** manages end-to-end cultural and academic festivals for institutions/madrasas—covering student rosters, teams, individual/group/general programs, registration links, venues, digital judging, prizes, scoreboards, PDF reports, result posters, and automated conflict-free scheduling.

The scheduling subsystem pairs a pure-Python constraint-satisfaction solver (`fest_scheduler/`) with an independent validator (`ScheduleValidator`) and a visual timetable dashboard (`applications/schedule/`).

---

## 2. Main Features

### Festival Management (Preserved & Local-First)
- **Institution & Section Management**: Multi-madrasa scoping supporting Boys, Girls, or Both sections, custom logos, signatures, and local Fest Rules PDF storage.
- **Student & Team Management**: Student bulk Excel upload, code numbers, categories, teams, team colour themes, and undoable trash recovery (`TrashItem`).
- **Programs & Registration**: Individual, group (multi-team + student participants), and general (team-wise) programs; expiring registration links and consent lock before scheduling.
- **Digital Judging & Scoring**: Configurable evaluation criteria, judge accounts/portals, rankings, prize assignment, live scoreboards, and statistics charts (locally bundled Chart.js).
- **Reports & Posters**: Locally generated PDFs (`reportlab`) for participant slips, venue schedules, certificates, all-results packets, and winner result posters (`Pillow`).

### Constraint-Based Scheduling & Timetable Dashboard
- **Automatic Schedule Generation**: Allocates programs to venues and time slots using Backtracking + Constraint Propagation + MRV + Degree + LCV + Forward Checking + Branch Pruning.
- **Independent Schedule Validation**: Verifies every assignment independently against all hard constraints without trusting solver internals.
- **Interactive Timetable & List Views**: Vertical time slots × horizontal venues matrix with multi-slot duration spans, participant/team badges, and conflict highlights.
- **Configurable Constraints**: Venue capacities, venue operating hours (default & per-day `VenueAvailability`), Fest Day time-slot granularity, and program earliest/latest time windows.
- **Filters & Manual Editing**: Filter by venue, time slot, program, participant, or search query; manually add/edit/remove slots with live AJAX conflict feedback and automatic revalidation.
- **Safe Replacement**: Refuses to overwrite existing schedules unless explicitly confirmed (`confirm_replace`), and wraps updates in `transaction.atomic()`.

---

## 3. Technology Stack

- **Language**: Python 3.10+
- **Web Framework**: Django 4.2
- **Database**: SQLite (`db.sqlite3`)
- **Frontend**: HTML, CSS (locally compiled Tailwind CSS `app.min.css`), Vanilla JavaScript, locally bundled Alpine.js, Chart.js, QRCode.js, and Noto Sans Malayalam font
- **Document & Image Generation**: `reportlab`, `pypdf`, `openpyxl`, `Pillow`
- **Scheduling Engine**: Pure-Python CSP solver (`fest_scheduler/`) using integer bitmask domain representation
- **Testing**: Django Test Framework (`manage.py test`) & `pytest`

---

## 4. Architecture Overview

```mermaid
flowchart TB
    UI["Browser UI (Offline Local Assets: app.min.css, Alpine.js, Chart.js)"]
    subgraph Django["Django Application (meelad_fest_mark)"]
        Views["Schedule Views & Live Conflict API"]
        Bridge["Schedule Bridge (applications/schedule/services.py)"]
        ORM["Django ORM Models (Program, Venue, Student, Team, FestDay, VenueAvailability, ScheduleEntry)"]
        FestApps["Festival Apps (accounts, scoreboard, program, subscription)"]
    end
    subgraph Engine["Standalone Scheduling Package (fest_scheduler/)"]
        Constraints["constraints.py (Bitmask Domains & Conflict Graph)"]
        Heuristics["heuristics.py (MRV, Degree, LCV, Soft Cost)"]
        Solver["engine.py (Backtracking + Forward Checking + Pruning)"]
        Validator["validator.py (Independent ScheduleValidator)"]
    end
    DB[("Local SQLite (db.sqlite3) & Local Media")]

    UI -->|HTTP / CSRF / JSON| Views
    Views --> Bridge
    Views --> ORM
    FestApps --> ORM
    Bridge -->|Builds ScheduleProblem| Constraints
    Bridge -->|Calls| Solver
    Solver --> Constraints
    Solver --> Heuristics
    Solver -->|Mandatory Check| Validator
    Bridge -->|Independent Revalidation| Validator
    ORM --> DB
```

### Package Layout
- `fest_scheduler/`: Pure-Python, ORM-free scheduling engine (`models.py`, `constraints.py`, `heuristics.py`, `engine.py`, `validator.py`, `exceptions.py`, `benchmarks.py`, `tests/`).
- `applications/schedule/`: Django models (`FestDay`, `VenueAvailability`, `ScheduleEntry`), bridge (`services.py`), views, URLs, and tests.
- `applications/program/`, `applications/accounts/`, `applications/scoreboard/`, `applications/subscription/`: Core festival management apps configured for offline local storage.
- `staticfiles/` & `applications/program/static/`: All CSS, JavaScript, fonts, and icons bundled locally.

---

## 5. Scheduling Engine & Algorithm Explanation

The solver models festival scheduling as a finite-domain Constraint Satisfaction Problem (CSP):

1. **Unary Preprocessing & Bitmask Domains (`constraints.py`)**:
   - Each discrete `TimeSlot` on a `FestDay` gets an integer index `0..S-1`.
   - For each program, `compile_problem()` builds `{venue_id: start_slot_bitmask}` containing only contiguous slot spans respecting venue capacity, venue operating hours, and program time-window restrictions.
   - If any program starts with an empty domain, the solver fails fast with a specific diagnostic explanation.
2. **Conflict Graph**:
   - Programs sharing at least one `student_id` or `team_id` (including group programs involving multiple teams and students) are linked by undirected edges.
3. **Variable Selection — MRV + Degree (`heuristics.py`)**:
   - **Minimum Remaining Values (MRV)** selects the unassigned program with the fewest remaining `(venue, start_slot)` candidates via fast integer `.bit_count()`.
   - **Degree Heuristic** breaks MRV ties by prioritizing the program with the highest number of conflicts with remaining unassigned programs, then longest duration and largest participant count.
4. **Value Ordering — Soft Cost + LCV (`heuristics.py`)**:
   - Candidates are ranked by incremental soft penalty (venue load balance, venue suitability, minimizing gaps/venue switches) and **Least Constraining Value (LCV)**, which counts how many future domain values of conflicting/same-venue unassigned programs would be eliminated.
5. **Backtracking + Forward Checking + Branch Pruning (`engine.py`)**:
   - Every tentative assignment `(program, venue, start_slot)` immediately prunes overlapping start slots across the same venue and across all venues of conflicting neighbors via bitwise AND against precomputed `forbid_start_mask` bitsets.
   - If any unassigned program's domain becomes empty, the branch is pruned immediately and the solver backtracks.
   - A pigeonhole capacity check prunes branches where remaining required slots exceed remaining free venue slots.
6. **Search Limits & Bounded Fallback**:
   - Configurable `max_nodes` and `time_limit_seconds` distinguish `search_limit_reached` from proven `unsatisfiable`.
   - When `enable_bounded_fallback=True` and the node budget is reached, randomized MRV + forward-checking restarts attempt to find a **strictly hard-constraint-valid** schedule. Hard constraints are never relaxed.
7. **Soft-Constraint Local Polish**:
   - After finding a valid schedule, a bounded hill-climbing pass attempts single-program moves that preserve all hard constraints while reducing soft penalties.

---

## 6. Hard and Soft Constraints

### Hard Constraints (Zero Violations Permitted)
- **A. Venue Conflict Prevention**: No venue hosts two overlapping programs.
- **B. Participant Conflict Prevention**: No student participates in overlapping programs.
- **C. Team Conflict Prevention**: No team participates in overlapping programs.
- **D. Venue Capacity**: `effective_participant_count <= venue.capacity`.
- **E. Program Duration**: Multi-slot programs occupy contiguous slots on a single day matching their full duration.
- **F. Venue Availability**: Assignments respect venue opening/closing times, per-day `VenueAvailability`, and stage/non-stage compatibility.
- **G. Program Availability**: Assignments respect `allowed_day_ids`, `earliest_start_time`, `latest_end_time`, and `allowed_slot_indices`.
- **H. Group Program Support**: Group programs enforce conflicts across all participating teams and their associated students, and validate student-team membership consistency.
- **I. Data Consistency**: Every scheduled program references valid venues, days, and contiguous time slots.

### Soft Constraints (Optimization Criteria)
- Minimize idle gaps between consecutive same-day programs for students and teams.
- Reduce venue changes for teams across consecutive same-day programs.
- Prefer suitable venues and matching categories.
- Balance utilization evenly across active venues.
- Penalize excessively long waiting periods (> 120 minutes) for participants.

---

## 7. Independent Schedule Validation

`ScheduleValidator.validate(problem, assignments)` (`fest_scheduler/validator.py`) and `validate_madrasa_schedule(madrasa)` (`applications/schedule/services.py`) verify completed schedules **independently** of the solver's internal bitmasks.

The validator checks all hard constraints (A–I), including missing/unscheduled programs, off-grid manual times, capacity overflows, unavailable venues, and group consistency, and returns a structured `ValidationReport`:
- `total_programs`
- `scheduled_programs`
- `unscheduled_programs`
- `hard_violation_count`
- `violations` (constraint name, affected program IDs, human-readable description)
- `is_valid` (`True` only when `hard_violation_count == 0` and all programs are scheduled)

---

## 8. Database Structure

SQLite (`db.sqlite3`) stores all local application data:
- **accounts**: `Madrasa` (institution profile, fest type, consent gate, local `fest_rules` PDF), `User` (custom email-auth user).
- **scoreboard**: `Team`, `ScreeningLink`.
- **program**: `Category`, `Student`, `Program` (`duration_minutes`, `earliest_start_time`, `latest_end_time`, `participants` M2M, `general_teams` M2M), `Venue` (`capacity`, `available_from`, `available_until`, `supports_stage`, `supports_non_stage`), `ProgramRule`, `Position`, `Grade`, `GeneralPosition`, `GroupPosition`, `Prize`, `Judge`, `EvaluationCriterion`, `Evaluation`, `TrashItem`.
- **schedule**: `FestDay` (`start_time`, `end_time`, `slot_minutes`, `is_active`), `VenueAvailability` (per-venue, per-day operating windows), `ScheduleEntry` (program, fest_day, start_time, duration_minutes, venue, notes).
- **subscription**: Local `SubscriptionSettings` (`subscription_enabled = False` by default in offline mode).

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

## 10. Testing Instructions

### Standalone Scheduling Engine Tests (Tests 1–12 via `pytest`)
```bash
.venv/bin/pytest fest_scheduler/tests/test_scheduler.py -v
```

### Full Django Test Suite (SQLite)
```bash
.venv/bin/python manage.py test --settings=meelad.test_sqlite
```

### Scheduling App & Integration Tests Only
```bash
.venv/bin/python manage.py test applications.schedule --settings=meelad.test_sqlite
```

---

## 11. Benchmark Instructions & Actual Recorded Results

Run the synthetic 200-program / 20-venue / 2,000-participant benchmark directly:
```bash
.venv/bin/python -m fest_scheduler.benchmarks
```

### Recorded Benchmark Execution (Measured on Local Machine)
The following metrics were recorded from actual execution of `fest_scheduler.benchmarks.run_benchmark()` (`seed=2026`, `track_memory=True` with `tracemalloc`, 2 fest days × 16 slots/day of 30 minutes each, mix of individual, group, and general programs with 30/60/90-minute durations, varying venue capacities, and partial availability windows):

| Metric | Measured Result |
|---|---|
| Programs | 200 |
| Venues | 20 |
| Participants | 2,000 (across 10 teams) |
| Solver Status | `feasible` |
| Scheduled Programs | 200 / 200 |
| Unscheduled Programs | 0 |
| Hard-Constraint Violations (Independent Validator) | 0 |
| Execution Time (with `tracemalloc` active) | 5.60 seconds (`5.596968s`) |
| Search Nodes Explored | 200 |
| Backtracks | 0 |
| Pruned Branches | 0 |
| Peak Traced Memory | 17,272.2 KB (~16.9 MB) |
| Soft Penalty Score | 1033.37 |
| Fallback Used | `False` |

---

## 12. Known Limitations

1. **Grid Alignment for Automatic Scheduling**: `ConstraintScheduler` discretizes each `FestDay` into uniform intervals (`slot_minutes`, default 30 min). Programs whose `duration_minutes` are not multiples of `slot_minutes` are rounded up (`ceil`) to whole contiguous slots during auto-generation, whereas manual entries and `validate_madrasa_schedule` support arbitrary minute-level timestamps.
2. **Worst-Case NP-Hardness**: Festival timetabling is NP-complete. Highly congested adversarial instances with tight cliques and limited slots may hit `max_nodes` or `time_limit_seconds`; in such cases the solver explicitly reports `search_limit_reached` instead of claiming proven unsatisfiability or relaxing hard constraints.
3. **Offline Payment Placeholder**: Online payment gateway checkout (`applications/subscription/`) is disabled in offline mode (`SUBSCRIPTION_ENABLED = False`).
4. **Pre-existing Test Note**: Two pre-existing template-class assertions in `ScheduleBoardViewTests` (`test_category_list_has_edit_option` and `test_category_detail_link_modals_scope_correctly`) assert `class="bg-gray-100 font-sans"` on pages rendered with `?team=`, which dynamically applies `class="has-team-theme font-sans"` in `templates/program/base.html`.
