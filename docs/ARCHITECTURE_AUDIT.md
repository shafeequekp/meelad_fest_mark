# Architecture Audit — Meelad Fest Mark

**Date:** 2026-12-04  
**Repository:** `/home/user/myprojects/meelad_fest_mark`

---

## 1. Existing Architecture

`meelad_fest_mark` is a Django 4.2 web application backed by local SQLite (`db.sqlite3`) and local file/static storage (`FileSystemStorage` and `StaticFilesStorage`). All external AI assistant (`aiassistant`), FastAPI, Render, Neon Postgres, Cloudinary, Cashfree, and frontend CDN dependencies were previously stripped so the application runs offline.

### Django Applications
- **`applications.accounts`**: `Madrasa` (institution profile, `fest_type` = `both`/`boys`/`girls`, `schedule_consent_confirmed`, local `fest_rules` PDF) and custom email-authenticated `User`.
- **`applications.scoreboard`**: `Team` (colours, leaders, mentors) and `ScreeningLink` (public slide presentation links).
- **`applications.program`**: `Category`, `Student`, `Program` (individual, group, general, `participants`, `general_teams`, `duration_minutes`, `earliest_start_time`, `latest_end_time`), `Venue` (`capacity`, `available_from`, `available_until`, `supports_stage`, `supports_non_stage`), `ProgramRule`, `Position`, `Grade`, `GeneralPosition`, `GroupPosition`, `Prize`, `Judge`, `EvaluationCriterion`, `Evaluation`, `TrashItem`.
- **`applications.schedule`**: `FestDay` (`start_time`, `end_time`, `slot_minutes`, `is_active`), `VenueAvailability` (per-day venue windows), `ScheduleEntry` (`program`, `fest_day`, `start_time`, `duration_minutes`, `venue`, `notes`), `services.py` (bridge + conflict checking), and timetable/list dashboard views.
- **`applications.subscription`**: Local `SubscriptionSettings`, `Subscription`, `Transaction` (gated off via `SUBSCRIPTION_ENABLED = False`).

### Current Frontend & Assets
- Local pre-compiled Tailwind CSS (`staticfiles/program/css/app.min.css`), local Alpine.js (`alpine.min.js`), local Chart.js (`chart.umd.min.js`), local QRCode.js (`qrcode.min.js`), local Noto Sans Malayalam font (`noto-sans-malayalam-400.woff2`), and Service Worker (`staticfiles/sw.js`).

---

## 2. Existing Reusable Components

- All domain models in `accounts`, `scoreboard`, and `program` (`Madrasa`, `Team`, `Student`, `Category`, `Program`, `Venue`, `Prize`, `Judge`, `Evaluation`, `TrashItem`).
- All non-scheduling features: student bulk Excel upload, category/program management, public registration & parents portal, judge digital evaluation portal, team leaderboard, PDF reports (`reportlab`), and winner poster generation (`Pillow`).
- Existing `FestDay`, `VenueAvailability`, and `ScheduleEntry` models and `ScheduleEntry` -> `Program` sync signals (`applications/schedule/signals.py`).
- Offline static asset stack and Django test runner setup (`meelad.test_sqlite`).

---

## 3. Current Scheduling Capabilities

Currently, `fest_scheduler/` and `applications/schedule/` provide:
- Fixed uniform grid-slot scheduling (`slot_minutes = 30`).
- Bitmask forward checking, MRV + Degree + LCV heuristics, and copy-on-write dictionary domains.
- Basic hard constraints (venue overlap, student/team overlap, venue capacity, single-day contiguous slot duration, venue availability, program start/end window).
- An independent validator for slot-grid schedules and a timetable/list UI.

---

## 4. Missing Solver-First Capabilities (To Implement)

To evolve into a **Solver-First Festival Scheduling System**, the current `fest_scheduler/` lacks:
1. **Minute-Precision Interval Model**: Support for `[start_time, end_time)` half-open intervals at 1-minute precision from a festival origin, with deterministic boundary-driven candidate generation rather than only uniform 30-minute grid indices.
2. **Venue Changeover & Inter-Venue Travel Gaps**:
   - Changeover buffer between consecutive programs at the same venue (including venue/type-specific changeover).
   - Walking/travel time gaps between different venues (`VenueTransition`, supporting asymmetric origin -> destination travel times) for participants/teams switching venues.
3. **Reversible Trail-Based State**: Explicit `Trail` with nested checkpoints (`checkpoint()`, `record_*()`, `rollback()`) to undo domain removals and assignments in-place without copying domains at every branch.
4. **Exact Three-Way Verdict Contract**: Formal `SolverStatus` (`FEASIBLE`, `PROVEN_INFEASIBLE`, `SEARCH_LIMIT_REACHED`) with strict separation between timeout/node-budget/cancellation and mathematical proof of infeasibility, plus structured `SolverResult` and `SearchStatistics`.
5. **Verified Subset-Minimal Infeasibility Explanations**: Deletion-based MUS extraction with its own explanation budget, verifying both infeasibility of the subset and feasibility of every one-member removal before claiming subset-minimality.
6. **Brute-Force Reference Solver & Randomized Verification**: Exhaustive small-instance reference solver and deterministic seeded randomized comparison tests.
7. **Comprehensive Synthetic Generators & Benchmarks**: Small (10/3/30), Medium (50/8/250), and Large (200/20/2000) scenarios covering planted solutions, infeasible cases, dense conflicts, tight availability, and heavy travel/changeover, with JSON/CSV output.
8. **Thin Django Adapter**: Clean translation from Django ORM (`Program`, `Venue`, `Student`, `Team`, `FestDay`, `VenueAvailability`, plus venue changeover & inter-venue travel configs) to `festival_scheduler`, displaying the 3 verdicts, search statistics, minimal infeasibility explanations, timetable with exact start/end times and performers/teams, and mandatory revalidation on manual edits.

---

## 5. Components Requiring Modification vs. Remaining Unchanged

### To Create / Replace
- Replace `fest_scheduler/` with the clean, ORM-free **`festival_scheduler/`** package (`models.py`, `problem.py`, `candidate_generator.py`, `constraints.py`, `trail.py`, `state.py`, `heuristics.py`, `propagation.py`, `search.py`, `solver.py`, `validator.py`, `explanations.py`, `results.py`, `exceptions.py`, `generators.py`, `benchmarks.py`).
- Add focused unit, randomized, brute-force, validator, explanation, and benchmark test suites under `tests/scheduler/`.
- Add `docs/SCHEDULER_DESIGN.md` and `docs/BENCHMARKS.md`, and update `README.md`.

### To Modify
- `applications/program/models.py`: Add optional `changeover_minutes` (default `0`) on `Venue` via non-destructive migration.
- `applications/schedule/models.py`: Add optional `VenueTransition` model (inter-venue travel minutes & changeover overrides) + `ScheduleRunRecord` (or store verdict/stats/explanation cleanly) via non-destructive migration.
- `applications/schedule/services.py` (thin adapter): Translate Django models to `festival_scheduler.SchedulingProblem`, invoke `FestivalSolver`, independently validate, and save accepted schedules.
- `applications/schedule/views.py`, `urls.py`, `templates/schedule/schedule_dashboard.html`: Display exact 3-way verdicts, search stats, verified infeasibility explanations, changeover/travel configuration, and timetable with start/end times, venue, performers, team, and validation status.

### To Keep Unchanged
- `applications/accounts/` (models, views, forms, auth, fest rules PDF).
- `applications/scoreboard/` (teams, leaderboard, screening links).
- `applications/program/` core features (students, categories, registrations, judges, prizes, evaluations, PDFs, winner posters, trash/undo).
- `applications/subscription/` (offline-gated models/views).

---

## 6. Risks and Migration Considerations

- **Non-Destructive Schema Evolution**: New fields (`Venue.changeover_minutes`, `VenueTransition`) must have safe defaults (`0` minutes) so existing venues, programs, and existing tests continue to pass untouched.
- **Pre-Existing Baseline Test Failures**: Note that `ScheduleBoardViewTests.test_category_list_has_edit_option` and `test_category_detail_link_modals_scope_correctly` already fail on `class="bg-gray-100 font-sans"` because `templates/program/base.html` sets `has-team-theme` when `?team=` is present; these will be documented honestly rather than hidden.
- **No Duplication**: Remove `fest_scheduler/` cleanly once `festival_scheduler/` is integrated so only one authoritative scheduling engine exists in the repository.
