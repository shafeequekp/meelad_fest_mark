"""Constraint propagation: forward checking and trail-backed AC-3 bounds propagation."""
from __future__ import annotations

from collections import deque

from .state import NeighborRelation, SearchState


def _forbid_mask_from_single_assignment(
    state: SearchState,
    src_idx: int,
    src_cand_idx: int,
    rel: NeighborRelation,
) -> int:
    """Compute bitmask of values in ``rel.other_idx`` conflicting with ``(src_idx, src_cand_idx)``."""
    cand = state.candidates[src_idx][src_cand_idx]
    v1 = cand.venue_id
    s1 = cand.start_time
    dur1 = state.programs[src_idx].duration
    dst_idx = rel.other_idx
    dur2 = state.programs[dst_idx].duration
    dst_slices = state.venue_slices[dst_idx]
    dst_mask = state.domain_masks[dst_idx]

    forbid_mask = 0
    if not rel.shares_participant_or_team:
        vslice2 = dst_slices.get(v1)
        if vslice2 is not None and (dst_mask & vslice2.venue_mask):
            g12, g21 = rel.pair_gaps[(v1, v1)]
            forb_lo = s1 - dur2 - g21 + 1
            forb_hi = s1 + dur1 + g12 - 1
            forbid_mask |= state.forbid_interval_in_slice(vslice2, forb_lo, forb_hi)
        return forbid_mask

    for v2, vslice2 in dst_slices.items():
        if not (dst_mask & vslice2.venue_mask):
            continue
        gap_pair = rel.pair_gaps.get((v1, v2))
        if gap_pair is None:
            continue
        g12, g21 = gap_pair
        forb_lo = s1 - dur2 - g21 + 1
        forb_hi = s1 + dur1 + g12 - 1
        forbid_mask |= state.forbid_interval_in_slice(vslice2, forb_lo, forb_hi)
    return forbid_mask


def forward_check(
    state: SearchState,
    assigned_idx: int,
    cand_idx: int,
) -> tuple[bool, int, int, list[int]]:
    """Propagate assignment ``(assigned_idx, cand_idx)`` onto unassigned neighbors.

    Returns ``(ok, pruned_count, propagation_ops, changed_program_indices)``.
    """
    pruned_total = 0
    ops = 0
    changed: list[int] = []

    for rel in state.neighbors[assigned_idx]:
        other_idx = rel.other_idx
        if state.assigned[other_idx] >= 0:
            continue
        ops += 1
        old_mask = state.domain_masks[other_idx]
        forbid_mask = _forbid_mask_from_single_assignment(state, assigned_idx, cand_idx, rel)
        new_mask = old_mask & ~forbid_mask
        if new_mask != old_mask:
            pruned = state.narrow_domain(other_idx, new_mask)
            pruned_total += pruned
            if new_mask == 0:
                return False, pruned_total, ops, changed
            changed.append(other_idx)

    return True, pruned_total, ops, changed


def _extract_active_src_info(
    state: SearchState,
    src_idx: int,
) -> tuple[list[tuple[str, int, int]], int]:
    """Compute active (venue_id, min_s, max_s) bounds and max venue span for ``src_idx``."""
    src_mask = state.domain_masks[src_idx]
    active: list[tuple[str, int, int]] = []
    max_span = -1
    for v1, vslice1 in state.venue_slices[src_idx].items():
        sub_mask = src_mask & vslice1.venue_mask
        if sub_mask == 0:
            continue
        lsb = sub_mask & -sub_mask
        base = vslice1.base_bit
        starts = vslice1.starts
        min_s = starts[lsb.bit_length() - 1 - base]
        max_s = starts[sub_mask.bit_length() - 1 - base]
        span = max_s - min_s
        if span > max_span:
            max_span = span
        active.append((v1, min_s, max_s))
    return active, max_span


def _revise_arc(
    state: SearchState,
    dst_idx: int,
    src_idx: int,
    rel_src_to_dst: NeighborRelation,
    active_src: list[tuple[str, int, int]],
    src_max_span: int,
) -> tuple[bool, bool, int]:
    """Revise ``dst_idx`` domain against current active bounds of ``src_idx``."""
    if not active_src:
        return False, False, 0

    shares_pt = rel_src_to_dst.shares_participant_or_team
    if not shares_pt and len(active_src) > 1:
        return True, False, 0

    dur_src = state.programs[src_idx].duration
    dur_dst = state.programs[dst_idx].duration

    # Exact O(1) span certificate: if any active venue has span > dur_src + dur_dst + max_gap_sum - 2,
    # its [min_s1, max_s1] supports every possible candidate start of dst_idx.
    if src_max_span > dur_src + dur_dst + rel_src_to_dst.max_gap_sum - 2:
        return True, False, 0

    dst_slices = state.venue_slices[dst_idx]
    dst_mask = state.domain_masks[dst_idx]
    forbid_mask = 0

    for v2, vslice2 in dst_slices.items():
        if not (dst_mask & vslice2.venue_mask):
            continue

        int_lo = -10**12
        int_hi = 10**12
        fully_supported = False
        for v1, min_s1, max_s1 in active_src:
            gap_pair = rel_src_to_dst.pair_gaps.get((v1, v2))
            if gap_pair is None:
                fully_supported = True
                break
            g12, g21 = gap_pair
            lo_v1 = max_s1 - dur_dst - g21 + 1
            hi_v1 = min_s1 + dur_src + g12 - 1
            if lo_v1 > hi_v1:
                fully_supported = True
                break
            if lo_v1 > int_lo:
                int_lo = lo_v1
            if hi_v1 < int_hi:
                int_hi = hi_v1
            if int_lo > int_hi:
                fully_supported = True
                break

        if not fully_supported and int_lo <= int_hi:
            forbid_mask |= state.forbid_interval_in_slice(vslice2, int_lo, int_hi)

    new_mask = dst_mask & ~forbid_mask
    if new_mask == dst_mask:
        return True, False, 0
    pruned = state.narrow_domain(dst_idx, new_mask)
    return new_mask != 0, True, pruned


def propagate_ac3(
    state: SearchState,
    seed_changed: list[int] | None = None,
) -> tuple[bool, int, int]:
    """Run trail-backed AC-3 bounds propagation until fixed point or wipeout.

    Returns ``(ok, pruned_total, propagation_ops)``.
    """
    pruned_total = 0
    ops = 0

    src_cache: dict[int, tuple[list[tuple[str, int, int]], int]] = {}
    queue: deque[tuple[int, int]] = deque()
    in_queue: set[tuple[int, int]] = set()

    def get_src_info(s_idx: int) -> tuple[list[tuple[str, int, int]], int]:
        cached = src_cache.get(s_idx)
        if cached is None:
            cached = _extract_active_src_info(state, s_idx)
            src_cache[s_idx] = cached
        return cached

    def enqueue_from_source(s_idx: int) -> bool:
        active_src, max_span = get_src_info(s_idx)
        if not active_src:
            return False
        dur_src = state.programs[s_idx].duration
        n_active = len(active_src)
        for rel in state.neighbors[s_idx]:
            dst_idx = rel.other_idx
            if state.assigned[dst_idx] >= 0:
                continue
            if not rel.shares_participant_or_team and n_active > 1:
                continue
            dur_dst = state.programs[dst_idx].duration
            if max_span > dur_src + dur_dst + rel.max_gap_sum - 2:
                continue
            arc = (dst_idx, s_idx)
            if arc not in in_queue:
                in_queue.add(arc)
                queue.append(arc)
        return True

    if seed_changed is None:
        for src_idx in range(state.n_vars):
            if state.domain_counts[src_idx] == 0:
                return False, 0, 0
        for src_idx in range(state.n_vars):
            if not enqueue_from_source(src_idx):
                return False, pruned_total, ops
    else:
        for src_idx in seed_changed:
            if not enqueue_from_source(src_idx):
                return False, pruned_total, ops

    if not queue:
        return True, 0, 0

    rel_lookup: dict[tuple[int, int], NeighborRelation] = {}
    for s_idx in range(state.n_vars):
        for rel in state.neighbors[s_idx]:
            rel_lookup[(s_idx, rel.other_idx)] = rel

    while queue:
        dst_idx, src_idx = queue.popleft()
        in_queue.discard((dst_idx, src_idx))
        if state.assigned[dst_idx] >= 0:
            continue

        rel_src_to_dst = rel_lookup[(src_idx, dst_idx)]
        active_src, max_span = get_src_info(src_idx)
        ops += 1
        ok, changed, pruned = _revise_arc(
            state, dst_idx, src_idx, rel_src_to_dst, active_src, max_span
        )
        pruned_total += pruned
        if not ok:
            return False, pruned_total, ops
        if changed:
            src_cache.pop(dst_idx, None)
            if not enqueue_from_source(dst_idx):
                return False, pruned_total, ops

    return True, pruned_total, ops
