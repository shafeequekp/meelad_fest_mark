"""Bitmask + trail-backed search state with precomputed interval conflict indices."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from .candidate_generator import CandidateSet
from .models import Program, Schedule, ScheduledProgram
from .problem import SchedulingProblem
from .trail import Trail


@dataclass(slots=True)
class VenueSlice:
    """Contiguous candidate slice for a single (program, venue) pair."""

    venue_id: str
    base_bit: int
    starts: list[int]
    venue_mask: int


@dataclass(slots=True)
class NeighborRelation:
    """Conflict relationship and precomputed (v1, v2) transition gaps to a neighbor."""

    other_idx: int
    shares_participant_or_team: bool
    # Maps (self_venue_id, other_venue_id) -> (gap_self_to_other, gap_other_to_self)
    pair_gaps: dict[tuple[str, str], tuple[int, int]]
    max_gap_sum: int = 0


class SearchState:
    """Mutable search state backed by integer domain bitmasks and a reversible Trail."""

    def __init__(self, problem: SchedulingProblem, candidate_set: CandidateSet) -> None:
        self.problem = problem
        self.programs: list[Program] = list(problem.programs)
        self.n_vars: int = len(self.programs)
        self.id_to_idx: dict[str, int] = {p.id: i for i, p in enumerate(self.programs)}
        self.trail = Trail()

        # Reorder candidates by (venue_id, start_time) so each venue forms one contiguous bit range
        self.candidates: list[list[ScheduledProgram]] = []
        self.venue_slices: list[dict[str, VenueSlice]] = []
        self.domain_masks: list[int] = []
        self.domain_counts: list[int] = []
        self.assigned: list[int] = [-1] * self.n_vars

        for i, prog in enumerate(self.programs):
            raw_cands = candidate_set.candidates_by_program.get(prog.id, [])
            by_venue: dict[str, list[ScheduledProgram]] = {}
            for cand in raw_cands:
                by_venue.setdefault(cand.venue_id, []).append(cand)

            ordered_cands: list[ScheduledProgram] = []
            slices: dict[str, VenueSlice] = {}
            bit_cursor = 0
            for venue_id in sorted(by_venue.keys()):
                vcands = sorted(by_venue[venue_id], key=lambda c: c.start_time)
                starts = [c.start_time for c in vcands]
                count = len(vcands)
                v_mask = ((1 << count) - 1) << bit_cursor
                slices[venue_id] = VenueSlice(
                    venue_id=venue_id,
                    base_bit=bit_cursor,
                    starts=starts,
                    venue_mask=v_mask,
                )
                ordered_cands.extend(vcands)
                bit_cursor += count

            self.candidates.append(ordered_cands)
            self.venue_slices.append(slices)
            full_mask = (1 << bit_cursor) - 1
            self.domain_masks.append(full_mask)
            self.domain_counts.append(bit_cursor)

        # Build symmetric constraint graph between programs
        self.neighbors: list[list[NeighborRelation]] = [[] for _ in range(self.n_vars)]
        self._build_constraint_graph()

    def _build_constraint_graph(self) -> None:
        """Build conflict edges and (v1, v2) transition gap lookup tables."""
        problem = self.problem
        progs = self.programs
        n = self.n_vars

        # Precompute changeover & setup helpers
        changeovers = {v.id: problem.get_venue_changeover(v.id) for v in problem.venues}

        for i in range(n):
            pi = progs[i]
            slices_i = self.venue_slices[i]
            if not slices_i:
                continue
            teams_i = pi.all_team_ids
            parts_i = pi.participant_ids

            for j in range(i + 1, n):
                pj = progs[j]
                slices_j = self.venue_slices[j]
                if not slices_j:
                    continue

                shares_parts = bool(parts_i & pj.participant_ids)
                shares_teams = bool(teams_i & pj.all_team_ids)
                shares_pt = shares_parts or shares_teams

                common_venues = set(slices_i.keys()) & set(slices_j.keys())
                if not shares_pt and not common_venues:
                    continue

                gaps_ij: dict[tuple[str, str], tuple[int, int]] = {}
                gaps_ji: dict[tuple[str, str], tuple[int, int]] = {}

                if shares_pt:
                    for vi in slices_i:
                        for vj in slices_j:
                            g_ij = 0
                            g_ji = 0
                            if vi == vj:
                                co = changeovers.get(vi, problem.festival.default_changeover_minutes)
                                g_ij = max(g_ij, co + pj.setup_minutes)
                                g_ji = max(g_ji, co + pi.setup_minutes)
                            if shares_parts:
                                g_ij = max(g_ij, problem.get_travel_time(vi, vj))
                                g_ji = max(g_ji, problem.get_travel_time(vj, vi))
                            gaps_ij[(vi, vj)] = (g_ij, g_ji)
                            gaps_ji[(vj, vi)] = (g_ji, g_ij)
                else:
                    # Only venue overlap on shared venues
                    for v in common_venues:
                        co = changeovers.get(v, problem.festival.default_changeover_minutes)
                        g_ij = co + pj.setup_minutes
                        g_ji = co + pi.setup_minutes
                        gaps_ij[(v, v)] = (g_ij, g_ji)
                        gaps_ji[(v, v)] = (g_ji, g_ij)

                max_sum_ij = max((g[0] + g[1] for g in gaps_ij.values()), default=0)
                max_sum_ji = max((g[0] + g[1] for g in gaps_ji.values()), default=0)
                self.neighbors[i].append(NeighborRelation(j, shares_pt, gaps_ij, max_sum_ij))
                self.neighbors[j].append(NeighborRelation(i, shares_pt, gaps_ji, max_sum_ji))

    def checkpoint(self) -> int:
        return self.trail.checkpoint()

    def rollback(self, cp: int) -> None:
        self.trail.rollback(cp, self.domain_masks, self.domain_counts, self.assigned)

    def assign(self, prog_idx: int, cand_idx: int) -> None:
        """Assign ``prog_idx`` to candidate bit ``cand_idx`` and narrow its domain via trail."""
        prev_assigned = self.assigned[prog_idx]
        if prev_assigned != cand_idx:
            self.trail.push_assign(prog_idx, prev_assigned)
            self.assigned[prog_idx] = cand_idx

        singleton_mask = 1 << cand_idx
        prev_mask = self.domain_masks[prog_idx]
        if prev_mask != singleton_mask:
            self.trail.push_domain(prog_idx, prev_mask, self.domain_counts[prog_idx])
            self.domain_masks[prog_idx] = singleton_mask
            self.domain_counts[prog_idx] = 1

    def narrow_domain(self, prog_idx: int, new_mask: int) -> int:
        """Apply ``new_mask`` (subset of current domain) via trail; returns pruned count."""
        old_mask = self.domain_masks[prog_idx]
        if new_mask == old_mask:
            return 0
        old_count = self.domain_counts[prog_idx]
        new_count = new_mask.bit_count()
        self.trail.push_domain(prog_idx, old_mask, old_count)
        self.domain_masks[prog_idx] = new_mask
        self.domain_counts[prog_idx] = new_count
        return old_count - new_count

    def forbid_interval_in_slice(
        self, vslice: VenueSlice, forb_lo: int, forb_hi: int
    ) -> int:
        """Return a bitmask covering all bits of ``vslice`` whose start is in [forb_lo, forb_hi]."""
        if forb_lo > forb_hi:
            return 0
        starts = vslice.starts
        i_lo = bisect_left(starts, forb_lo)
        i_hi = bisect_right(starts, forb_hi)
        if i_lo >= i_hi:
            return 0
        return ((1 << (i_hi - i_lo)) - 1) << (vslice.base_bit + i_lo)

    def active_venue_minmax(
        self, prog_idx: int, vslice: VenueSlice
    ) -> tuple[int, int] | None:
        """Return (min_start, max_start) still active in ``vslice``, or None if empty."""
        sub_mask = self.domain_masks[prog_idx] & vslice.venue_mask
        if sub_mask == 0:
            return None
        lsb = sub_mask & -sub_mask
        min_idx = lsb.bit_length() - 1 - vslice.base_bit
        max_idx = sub_mask.bit_length() - 1 - vslice.base_bit
        return vslice.starts[min_idx], vslice.starts[max_idx]

    def build_schedule(self) -> Schedule:
        """Extract concrete Schedule from assigned indices (falls back to singleton domains)."""
        assignments: dict[str, ScheduledProgram] = {}
        for i, prog in enumerate(self.programs):
            idx = self.assigned[i]
            if idx < 0:
                mask = self.domain_masks[i]
                if self.domain_counts[i] != 1:
                    raise RuntimeError(f"Program '{prog.id}' is unassigned in build_schedule().")
                idx = mask.bit_length() - 1
            assignments[prog.id] = self.candidates[i][idx]
        return Schedule(assignments=assignments)

    def snapshot_domains(self) -> tuple[list[int], list[int], list[int]]:
        """Diagnostic snapshot used by unit tests to verify zero state leak across rollbacks."""
        return list(self.domain_masks), list(self.domain_counts), list(self.assigned)
