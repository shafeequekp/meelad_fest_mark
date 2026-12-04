"""Variable and value ordering heuristics (MRV, degree tie-breaking, LCV)."""
from __future__ import annotations

from .models import SolverConfig
from .propagation import _forbid_mask_from_single_assignment
from .state import SearchState


def select_unassigned_variable(state: SearchState, config: SolverConfig) -> int:
    """Choose the next unassigned variable using MRV + degree tie-breaker."""
    best_idx = -1
    best_key: tuple[int, int, int] | None = None

    for i in range(state.n_vars):
        if state.assigned[i] >= 0:
            continue
        mrv = state.domain_counts[i] if config.use_mrv else 0
        if config.use_degree_tiebreaker:
            unassigned_deg = sum(
                1 for rel in state.neighbors[i] if state.assigned[rel.other_idx] < 0
            )
            deg_key = -unassigned_deg
        else:
            deg_key = 0
        key = (mrv, deg_key, i)
        if best_key is None or key < best_key:
            best_key = key
            best_idx = i

    return best_idx


def _iter_set_bits(mask: int) -> list[int]:
    """Return all set bit indices in ascending order."""
    bits: list[int] = []
    while mask:
        lsb = mask & -mask
        bits.append(lsb.bit_length() - 1)
        mask ^= lsb
    return bits


def order_candidates(
    state: SearchState, prog_idx: int, config: SolverConfig
) -> list[int]:
    """Order remaining candidates for ``prog_idx`` using LCV and deterministic tie-breaks."""
    mask = state.domain_masks[prog_idx]
    if mask == 0:
        return []

    cands = state.candidates[prog_idx]
    bit_indices = _iter_set_bits(mask)
    # Canonical chronological order: (start_time, venue_id)
    bit_indices.sort(key=lambda b: (cands[b].start_time, cands[b].venue_id))

    if not config.use_lcv or len(bit_indices) <= 1:
        return bit_indices

    cap = max(1, int(config.lcv_sample_cap))
    # Ensure venue diversity in LCV sample if there are many candidates
    if len(bit_indices) > cap:
        sampled: list[int] = []
        seen_bits: set[int] = set()
        # First take earliest candidate per venue for diversity, then chronological remainder
        seen_venues: set[str] = set()
        for b in bit_indices:
            vid = cands[b].venue_id
            if vid not in seen_venues:
                seen_venues.add(vid)
                sampled.append(b)
                seen_bits.add(b)
                if len(sampled) >= cap:
                    break
        if len(sampled) < cap:
            for b in bit_indices:
                if b not in seen_bits:
                    sampled.append(b)
                    seen_bits.add(b)
                    if len(sampled) >= cap:
                        break
        rest = [b for b in bit_indices if b not in seen_bits]
    else:
        sampled = bit_indices
        rest = []

    unassigned_rels = [
        rel for rel in state.neighbors[prog_idx] if state.assigned[rel.other_idx] < 0
    ]
    if not unassigned_rels:
        return bit_indices

    scored: list[tuple[int, int, int, str, int]] = []
    for b in sampled:
        eliminated = 0
        causes_wipeout = 0
        for rel in unassigned_rels:
            other_idx = rel.other_idx
            other_mask = state.domain_masks[other_idx]
            forb = _forbid_mask_from_single_assignment(state, prog_idx, b, rel)
            pruned_bits = (other_mask & forb).bit_count()
            eliminated += pruned_bits
            if pruned_bits >= state.domain_counts[other_idx]:
                causes_wipeout = 1
        c = cands[b]
        scored.append((causes_wipeout, eliminated, c.start_time, c.venue_id, b))

    scored.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return [item[4] for item in scored] + rest
