"""Variable and value ordering heuristics (MRV, Degree, LCV, Soft Preference)."""
from __future__ import annotations

from .constraints import CompiledProblem
from .models import Assignment, SolverConfig


def iter_domain_pairs(venue_masks: dict[int, int]) -> list[tuple[int, int]]:
    """Expand {venue_id: start_slot_bitmask} into sorted (venue_id, start_slot) pairs."""
    pairs: list[tuple[int, int]] = []
    for venue_id, mask in venue_masks.items():
        m = mask
        while m:
            lsb = m & -m
            slot_idx = lsb.bit_length() - 1
            pairs.append((venue_id, slot_idx))
            m ^= lsb
    return pairs


def domain_size(venue_masks: dict[int, int]) -> int:
    """Count remaining valid (venue, start_slot) pairs using fast bit population count."""
    return sum(m.bit_count() for m in venue_masks.values())


def select_unassigned_program(
    unassigned: set[int],
    domains: dict[int, dict[int, int]],
    compiled: CompiledProblem,
    config: SolverConfig,
) -> int:
    """Select the next unassigned program using MRV + Degree tie-breaking."""
    if not config.use_mrv:
        return min(unassigned)

    neighbors = compiled.conflict_neighbors
    prog_by_id = compiled.program_by_id

    best_pid = -1
    best_key: tuple[int, int, int, int, int] | None = None

    for pid in unassigned:
        d_size = domain_size(domains[pid])
        # Fast fail: return immediately if a domain is already wiped out.
        if d_size == 0:
            return pid

        if config.use_degree:
            unassigned_deg = len(neighbors[pid] & unassigned)
        else:
            unassigned_deg = 0

        prog = prog_by_id[pid]
        # Tuple is minimized: smallest domain, then highest degree, longest duration, largest group.
        key = (
            d_size,
            -unassigned_deg,
            -prog.duration_slots,
            -prog.effective_participant_count,
            pid,
        )
        if best_key is None or key < best_key:
            best_key = key
            best_pid = pid

    return best_pid


def incremental_soft_cost(
    pid: int,
    venue_id: int,
    start_slot: int,
    compiled: CompiledProblem,
    current_assignments: dict[int, Assignment],
    venue_load: dict[int, int],
) -> float:
    """Estimate local soft-constraint cost for placing (pid, venue_id, start_slot)."""
    prog = compiled.program_by_id[pid]
    venue = compiled.venue_by_id[venue_id]
    slot = compiled.slot_by_index[start_slot]

    score = 0.0
    if prog.preferred_venue_ids and venue_id not in prog.preferred_venue_ids:
        score += 5.0
    if venue.preferred_categories and prog.category and prog.category not in venue.preferred_categories:
        score += 2.0

    # Balance venue load
    score += venue_load.get(venue_id, 0) * 0.6

    # Encourage compact day schedules & fewer venue switches for conflict neighbors
    start_min = slot.start_minute
    for n_pid in compiled.conflict_neighbors[pid]:
        other = current_assignments.get(n_pid)
        if other is None:
            continue
        if other.day_id == slot.day_id:
            if start_min >= other.end_minute:
                gap = start_min - other.end_minute
            elif other.start_minute >= start_min + prog.duration_minutes:
                gap = other.start_minute - (start_min + prog.duration_minutes)
            else:
                gap = 0
            score += gap * 0.03
            if other.venue_id != venue_id:
                score += 1.5
    return score


def order_candidate_values(
    pid: int,
    domains: dict[int, dict[int, int]],
    unassigned: set[int],
    compiled: CompiledProblem,
    current_assignments: dict[int, Assignment],
    venue_load: dict[int, int],
    config: SolverConfig,
) -> list[tuple[int, int]]:
    """Order candidate (venue_id, start_slot) values using soft score and LCV."""
    pairs = iter_domain_pairs(domains[pid])
    if len(pairs) <= 1:
        return pairs

    # Sort first by local soft preference + earliest time so large domains cap sensibly.
    scored_pairs = [
        (
            incremental_soft_cost(pid, v_id, s_idx, compiled, current_assignments, venue_load),
            s_idx,
            v_id,
        )
        for v_id, s_idx in pairs
    ]
    scored_pairs.sort()

    if not config.use_lcv:
        return [(v_id, s_idx) for _, s_idx, v_id in scored_pairs]

    # Evaluate LCV over the top candidates (full set when domain is small).
    cap = config.lcv_candidate_cap
    head = scored_pairs[:cap]
    tail = scored_pairs[cap:]

    prog_p = compiled.program_by_id[pid]
    dur_p = prog_p.duration_slots
    conflict_unassigned = compiled.conflict_neighbors[pid] & unassigned
    other_unassigned = unassigned - conflict_unassigned - {pid}
    forbid_masks = compiled.forbid_masks
    prog_by_id = compiled.program_by_id

    lcv_ranked: list[tuple[int, float, int, int]] = []
    for soft, s_idx, v_id in head:
        eliminated = 0
        # Impact on conflict neighbors (across all venues)
        for q_id in conflict_unassigned:
            dur_q = prog_by_id[q_id].duration_slots
            f_mask = forbid_masks[(s_idx, dur_p, dur_q)]
            for q_mask in domains[q_id].values():
                eliminated += (q_mask & f_mask).bit_count()

        # Impact on non-conflicting unassigned programs sharing the same venue
        for q_id in other_unassigned:
            q_mask = domains[q_id].get(v_id, 0)
            if q_mask:
                dur_q = prog_by_id[q_id].duration_slots
                eliminated += (q_mask & forbid_masks[(s_idx, dur_p, dur_q)]).bit_count()

        lcv_ranked.append((eliminated, soft, s_idx, v_id))

    lcv_ranked.sort()
    ordered = [(v_id, s_idx) for _, _, s_idx, v_id in lcv_ranked]
    if tail:
        ordered.extend((v_id, s_idx) for _, s_idx, v_id in tail)
    return ordered
