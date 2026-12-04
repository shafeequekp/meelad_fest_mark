"""Deterministic synthetic festival scenario generators for testing and benchmarking."""
from __future__ import annotations

import random
from dataclasses import dataclass

from .models import (
    AvailabilityWindow,
    Festival,
    Participant,
    Program,
    Team,
    Venue,
    VenueTransition,
)
from .problem import SchedulingProblem

SIZE_PRESETS: dict[str, tuple[int, int, int, int]] = {
    # size_name -> (num_programs, num_venues, num_participants, horizon_end_minutes)
    "small": (10, 3, 30, 240),
    "medium": (50, 8, 250, 480),
    "large": (200, 20, 2000, 600),
}


@dataclass(frozen=True)
class GeneratedScenario:
    """Bundle holding generated problem and expected metadata."""

    problem: SchedulingProblem
    size: str
    scenario: str
    seed: int
    planted_feasible: bool | None


def generate_festival_problem(
    size: str = "small",
    scenario: str = "planted",
    seed: int = 42,
) -> GeneratedScenario:
    """Build deterministic Small / Medium / Large synthetic festival problems."""
    if size not in SIZE_PRESETS:
        raise ValueError(f"Unknown size '{size}'; expected one of {tuple(SIZE_PRESETS.keys())}.")

    n_progs, n_venues, n_parts, horizon_end = SIZE_PRESETS[size]
    rng = random.Random(seed)

    default_changeover = 8 if scenario == "heavy_travel" else 3
    default_travel = 10 if scenario == "heavy_travel" else 3
    festival = Festival(
        name=f"Synthetic-{size}-{scenario}-{seed}",
        horizon_start=0,
        horizon_end=horizon_end,
        default_changeover_minutes=default_changeover,
        default_travel_minutes=default_travel,
    )

    # Create venues (mix of stage and non-stage, varied capacities and changeover)
    venues: list[Venue] = []
    for vi in range(n_venues):
        if vi % 4 == 0:
            sup_stage, sup_non = False, True
            cap = rng.choice([25, 35, 50])
        elif vi % 4 == 1:
            sup_stage, sup_non = True, False
            cap = rng.choice([40, 60, 100])
        else:
            sup_stage, sup_non = True, True
            cap = rng.choice([30, 50, 80, 120])
        co = rng.randint(2, 10) if scenario == "heavy_travel" else rng.choice([0, 2, 5])
        venues.append(
            Venue(
                id=f"v{vi + 1}",
                name=f"Venue {vi + 1}",
                capacity=cap,
                changeover_minutes=co,
                supports_stage=sup_stage,
                supports_non_stage=sup_non,
            )
        )

    # Asymmetric directional transitions between venues
    transitions: list[VenueTransition] = []
    for i in range(n_venues):
        for j in range(n_venues):
            if i == j:
                continue
            if scenario == "heavy_travel":
                dist = rng.randint(5, 20)
            else:
                dist = rng.randint(1, 7)
            transitions.append(VenueTransition(venues[i].id, venues[j].id, travel_minutes=dist))

    travel_map = {(t.from_venue_id, t.to_venue_id): t.travel_minutes for t in transitions}

    n_teams = max(4, min(16, n_parts // 10))
    teams = {f"t{ti + 1}": Team(id=f"t{ti + 1}", name=f"Team {ti + 1}") for ti in range(n_teams)}
    participants = {f"s{si + 1}": Participant(id=f"s{si + 1}", name=f"Student {si + 1}") for si in range(n_parts)}

    if scenario == "infeasible":
        # Construct an overall feasible base, then plant a guaranteed 3-program tight MUS conflict
        base = _build_planted(
            rng=rng,
            festival=festival,
            venues=venues,
            transitions=transitions,
            travel_map=travel_map,
            participants=participants,
            teams=teams,
            n_progs=max(3, n_progs - 3),
            scenario="planted",
        )
        progs = list(base.programs)
        hot_student = "s1"
        for k in range(3):
            progs.append(
                Program(
                    id=f"infeas_{k + 1}",
                    name=f"Infeasible Conflict {k + 1}",
                    duration=25,
                    participant_ids=frozenset({hot_student}),
                    earliest_start=0,
                    latest_finish=55,
                    non_stage=False,
                )
            )
        prob = SchedulingProblem(
            festival=festival,
            programs=progs,
            venues=venues,
            participants=participants,
            teams=teams,
            transitions=transitions,
        )
        return GeneratedScenario(prob, size, scenario, seed, planted_feasible=False)

    prob = _build_planted(
        rng=rng,
        festival=festival,
        venues=venues,
        transitions=transitions,
        travel_map=travel_map,
        participants=participants,
        teams=teams,
        n_progs=n_progs,
        scenario=scenario,
    )
    return GeneratedScenario(prob, size, scenario, seed, planted_feasible=True)


def _build_planted(
    rng: random.Random,
    festival: Festival,
    venues: list[Venue],
    transitions: list[VenueTransition],
    travel_map: dict[tuple[str, str], int],
    participants: dict[str, Participant],
    teams: dict[str, Team],
    n_progs: int,
    scenario: str,
) -> SchedulingProblem:
    """Generate a guaranteed-feasible problem by placing non-conflicting slots first."""
    part_ids_pool = list(participants.keys())
    team_ids_pool = list(teams.keys())
    horizon_end = festival.horizon_end

    # Track occupied intervals per venue: list of (start, end, venue_changeover)
    venue_busy: dict[str, list[tuple[int, int]]] = {v.id: [] for v in venues}
    # Track intervals + venue per participant: list of (start, end, venue_id)
    part_busy: dict[str, list[tuple[int, int, str]]] = {pid: [] for pid in part_ids_pool}
    team_busy: dict[str, list[tuple[int, int]]] = {tid: [] for tid in team_ids_pool}

    programs: list[Program] = []
    # Partition time slots greedily from planted slots across venues
    for idx in range(n_progs):
        dur = rng.randint(12, 30)
        non_stage = (idx % 5 == 0)
        eligible_venues = [
            v for v in venues
            if (non_stage and v.supports_non_stage) or (not non_stage and v.supports_stage)
        ]
        if not eligible_venues:
            eligible_venues = venues
            non_stage = not non_stage

        is_group = (idx % 6 == 0)
        group_size = rng.randint(2, min(5, max(2, venues[0].capacity))) if is_group else 1
        req_cap = rng.randint(group_size, max(group_size, 20))
        cap_venues = [v for v in eligible_venues if v.capacity >= req_cap] or eligible_venues
        req_cap = min(req_cap, max(v.capacity for v in cap_venues))
        cap_venues = [v for v in cap_venues if v.capacity >= req_cap]

        # Select team (rarely tie whole team simultaneously so 200 programs across 16 teams can overlap in parallel)
        # Assign individual/team exclusivity for ~35% of programs so teams stay meaningfully constrained without blocking parallelism
        assign_team = (rng.random() < 0.35)
        tid = rng.choice(team_ids_pool) if assign_team else None

        placed = None
        for _attempt in range(80):
            v = rng.choice(cap_venues)
            co = v.changeover_minutes if v.changeover_minutes is not None else festival.default_changeover_minutes
            # Pick candidate participants whose busy intervals avoid a candidate time
            k_parts = min(len(part_ids_pool), 3 if is_group else (2 if scenario == "dense" else 1))
            cand_parts = rng.sample(part_ids_pool, k_parts)

            # Find earliest start or random feasible start on venue v
            start_try = rng.randint(festival.horizon_start, max(0, horizon_end - dur))
            # Check small grid offsets from 0 if random misses
            for off in (start_try, *((x * 5) % max(1, horizon_end - dur) for x in range(10))):
                s, e = off, off + dur
                if e > horizon_end:
                    continue
                if any(not (be + co <= s or e + co <= bs) for bs, be in venue_busy[v.id]):
                    continue
                if tid and any(not (be <= s or e <= bs) for bs, be in team_busy[tid]):
                    continue
                p_ok = True
                for pid in cand_parts:
                    for ps, pe, pv in part_busy[pid]:
                        t_ps = travel_map.get((pv, v.id), festival.default_travel_minutes) if pv != v.id else 0
                        t_sp = travel_map.get((v.id, pv), festival.default_travel_minutes) if pv != v.id else 0
                        if not (pe + t_ps <= s or e + t_sp <= ps):
                            p_ok = False
                            break
                    if not p_ok:
                        break
                if p_ok:
                    placed = (v, s, e, cand_parts, co)
                    break
            if placed is not None:
                break

        if placed is None:
            # Deterministic fallback scan in 1-min steps across venues with disjoint fresh participant if needed
            for v in sorted(cap_venues, key=lambda vx: len(venue_busy[vx.id])):
                co = v.changeover_minutes if v.changeover_minutes is not None else festival.default_changeover_minutes
                busy_sorted = sorted(venue_busy[v.id])
                cursor = 0
                for bs, be in busy_sorted:
                    if cursor + dur + co <= bs:
                        break
                    cursor = max(cursor, be + co)
                if cursor + dur <= horizon_end:
                    # Pick free participants at [cursor, cursor + dur)
                    free_parts = []
                    for pid in part_ids_pool:
                        ok_p = True
                        for ps, pe, pv in part_busy[pid]:
                            t1 = travel_map.get((pv, v.id), festival.default_travel_minutes) if pv != v.id else 0
                            t2 = travel_map.get((v.id, pv), festival.default_travel_minutes) if pv != v.id else 0
                            if not (pe + t1 <= cursor or cursor + dur + t2 <= ps):
                                ok_p = False
                                break
                        if ok_p:
                            free_parts.append(pid)
                            if len(free_parts) >= 1:
                                break
                    if free_parts:
                        placed = (v, cursor, cursor + dur, free_parts, co)
                        tid = None  # don't over-constrain fallback
                        break

        if placed is None:
            continue

        v, s, e, chosen_parts, _ = placed
        venue_busy[v.id].append((s, e))
        for pid in chosen_parts:
            part_busy[pid].append((s, e, v.id))
        if tid:
            team_busy[tid].append((s, e))

        # Tight scenario narrows earliest_start / latest_finish around planted slot
        if scenario == "tight":
            e_start = max(festival.horizon_start, s - rng.randint(5, 35))
            l_finish = min(horizon_end, e + rng.randint(5, 35))
        else:
            e_start = None
            l_finish = None

        programs.append(
            Program(
                id=f"p{idx + 1}",
                name=f"Program {idx + 1}",
                duration=dur,
                participant_ids=frozenset(chosen_parts),
                team_id=tid,
                required_capacity=req_cap,
                non_stage=non_stage,
                program_type="group" if is_group else "individual",
                earliest_start=e_start,
                latest_finish=l_finish,
            )
        )

    return SchedulingProblem(
        festival=festival,
        programs=programs,
        venues=venues,
        participants=participants,
        teams=teams,
        transitions=transitions,
    )


def generate_small_random_problem(
    seed: int,
    num_programs: int = 4,
    num_venues: int = 2,
    horizon_end: int = 24,
) -> SchedulingProblem:
    """Tiny random instance (1-minute grid) for BruteForceReferenceSolver vs FestivalSolver comparisons."""
    rng = random.Random(seed)
    festival = Festival(
        name=f"Tiny-{seed}",
        horizon_start=0,
        horizon_end=horizon_end,
        default_changeover_minutes=rng.choice([0, 1, 2]),
        default_travel_minutes=rng.choice([0, 1, 2]),
    )
    venues = [
        Venue(
            id=f"v{vi + 1}",
            capacity=rng.choice([1, 2, 5]),
            changeover_minutes=rng.choice([0, 1, 2]),
            supports_stage=True,
            supports_non_stage=True,
        )
        for vi in range(num_venues)
    ]
    part_ids = [f"s{i + 1}" for i in range(max(2, num_programs))]
    participants = {pid: Participant(id=pid) for pid in part_ids}
    team_ids = ["t1", "t2"]
    teams = {tid: Team(id=tid) for tid in team_ids}

    transitions = [
        VenueTransition(v1.id, v2.id, travel_minutes=rng.randint(0, 3))
        for v1 in venues
        for v2 in venues
        if v1.id != v2.id
    ]

    programs: list[Program] = []
    for pi in range(num_programs):
        dur = rng.randint(4, max(5, horizon_end // 2))
        chosen_parts = frozenset(rng.sample(part_ids, rng.randint(1, min(2, len(part_ids)))))
        tid = rng.choice([None, *team_ids])
        es = rng.choice([None, 0, rng.randint(0, 4)])
        lf = rng.choice([None, horizon_end, max(dur + 4, horizon_end - rng.randint(0, 4))])
        if es is not None and lf is not None and lf - es < dur:
            lf = es + dur + rng.randint(0, 3)
            lf = min(lf, horizon_end)
            if lf - es < dur:
                es = max(0, lf - dur)
        programs.append(
            Program(
                id=f"p{pi + 1}",
                name=f"P{pi + 1}",
                duration=dur,
                participant_ids=chosen_parts,
                team_id=tid,
                earliest_start=es,
                latest_finish=lf,
                non_stage=rng.choice([False, True]),
            )
        )

    return SchedulingProblem(
        festival=festival,
        programs=programs,
        venues=venues,
        participants=participants,
        teams=teams,
        transitions=transitions,
    )
