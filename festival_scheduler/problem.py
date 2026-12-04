"""SchedulingProblem container, data-integrity validation, and window helpers."""
from __future__ import annotations

from dataclasses import dataclass, field

from .exceptions import InvalidProblemError
from .models import (
    AvailabilityWindow,
    Festival,
    Participant,
    Program,
    Team,
    Venue,
    VenueTransition,
)


def intersect_window_lists(
    lists: list[tuple[AvailabilityWindow, ...] | list[AvailabilityWindow]],
    base_window: AvailabilityWindow,
) -> list[AvailabilityWindow]:
    """Intersect multiple availability-window sequences within ``base_window``."""
    current: list[AvailabilityWindow] = [base_window]
    for seq in lists:
        if not seq:
            continue
        next_windows: list[AvailabilityWindow] = []
        for a in current:
            for b in seq:
                inter = a.intersect(b)
                if inter is not None:
                    next_windows.append(inter)
        current = _merge_overlapping_windows(next_windows)
        if not current:
            return []
    return current


def _merge_overlapping_windows(windows: list[AvailabilityWindow]) -> list[AvailabilityWindow]:
    if not windows:
        return []
    ordered = sorted(windows, key=lambda w: (w.start, w.end))
    merged: list[AvailabilityWindow] = [ordered[0]]
    for w in ordered[1:]:
        last = merged[-1]
        if w.start <= last.end:
            merged[-1] = AvailabilityWindow(last.start, max(last.end, w.end))
        else:
            merged.append(w)
    return merged


@dataclass
class SchedulingProblem:
    """Complete input specification for the standalone festival scheduler."""

    festival: Festival
    programs: list[Program]
    venues: list[Venue]
    participants: dict[str, Participant] = field(default_factory=dict)
    teams: dict[str, Team] = field(default_factory=dict)
    transitions: list[VenueTransition] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._program_map: dict[str, Program] = {p.id: p for p in self.programs}
        self._venue_map: dict[str, Venue] = {v.id: v for v in self.venues}
        self._transition_map: dict[tuple[str, str], VenueTransition] = {
            (t.from_venue_id, t.to_venue_id): t for t in self.transitions
        }

    def program_map(self) -> dict[str, Program]:
        return dict(self._program_map)

    def venue_map(self) -> dict[str, Venue]:
        return dict(self._venue_map)

    def validate_integrity(self) -> None:
        """Reject invalid durations, unknown references, and inconsistent windows."""
        if self.festival.horizon_end <= self.festival.horizon_start:
            raise InvalidProblemError(
                f"Festival horizon_end ({self.festival.horizon_end}) must exceed "
                f"horizon_start ({self.festival.horizon_start})."
            )
        if self.festival.default_changeover_minutes < 0:
            raise InvalidProblemError("default_changeover_minutes cannot be negative.")
        if self.festival.default_travel_minutes < 0:
            raise InvalidProblemError("default_travel_minutes cannot be negative.")

        seen_venues: set[str] = set()
        for v in self.venues:
            if v.id in seen_venues:
                raise InvalidProblemError(f"Duplicate venue ID '{v.id}'.")
            seen_venues.add(v.id)
            if v.capacity < 0:
                raise InvalidProblemError(f"Venue '{v.id}' has negative capacity {v.capacity}.")
            if v.changeover_minutes < 0:
                raise InvalidProblemError(
                    f"Venue '{v.id}' has negative changeover_minutes {v.changeover_minutes}."
                )
            for w in v.availability:
                if w.end <= w.start:
                    raise InvalidProblemError(
                        f"Venue '{v.id}' has invalid availability window [{w.start}, {w.end})."
                    )

        for pid, part in self.participants.items():
            if part.id != pid:
                raise InvalidProblemError(f"Participant key '{pid}' != Participant.id '{part.id}'.")
            if part.team_id is not None and self.teams and part.team_id not in self.teams:
                raise InvalidProblemError(
                    f"Participant '{pid}' references unknown team_id '{part.team_id}'."
                )
            for w in part.availability:
                if w.end <= w.start:
                    raise InvalidProblemError(
                        f"Participant '{pid}' has invalid availability window [{w.start}, {w.end})."
                    )

        for tid, team in self.teams.items():
            if team.id != tid:
                raise InvalidProblemError(f"Team key '{tid}' != Team.id '{team.id}'.")
            for w in team.availability:
                if w.end <= w.start:
                    raise InvalidProblemError(
                        f"Team '{tid}' has invalid availability window [{w.start}, {w.end})."
                    )

        for tr in self.transitions:
            if tr.from_venue_id not in seen_venues:
                raise InvalidProblemError(
                    f"VenueTransition references unknown from_venue_id '{tr.from_venue_id}'."
                )
            if tr.to_venue_id not in seen_venues:
                raise InvalidProblemError(
                    f"VenueTransition references unknown to_venue_id '{tr.to_venue_id}'."
                )
            if tr.travel_minutes < 0:
                raise InvalidProblemError("VenueTransition.travel_minutes cannot be negative.")
            if tr.changeover_minutes is not None and tr.changeover_minutes < 0:
                raise InvalidProblemError("VenueTransition.changeover_minutes cannot be negative.")

        seen_programs: set[str] = set()
        for prog in self.programs:
            if prog.id in seen_programs:
                raise InvalidProblemError(f"Duplicate program ID '{prog.id}'.")
            seen_programs.add(prog.id)
            if prog.duration <= 0:
                raise InvalidProblemError(
                    f"Program '{prog.id}' must have positive duration (got {prog.duration})."
                )
            if prog.setup_minutes < 0:
                raise InvalidProblemError(
                    f"Program '{prog.id}' setup_minutes cannot be negative."
                )
            if prog.required_capacity is not None and prog.required_capacity < 0:
                raise InvalidProblemError(
                    f"Program '{prog.id}' required_capacity cannot be negative."
                )
            if prog.eligible_venue_ids is not None:
                unknown_v = prog.eligible_venue_ids - seen_venues
                if unknown_v:
                    raise InvalidProblemError(
                        f"Program '{prog.id}' references unknown eligible_venue_ids {sorted(unknown_v)}."
                    )
            if self.participants:
                unknown_p = prog.participant_ids - set(self.participants.keys())
                if unknown_p:
                    raise InvalidProblemError(
                        f"Program '{prog.id}' references unknown participant_ids {sorted(unknown_p)}."
                    )
            if self.teams:
                unknown_t = prog.all_team_ids - set(self.teams.keys())
                if unknown_t:
                    raise InvalidProblemError(
                        f"Program '{prog.id}' references unknown team_ids {sorted(unknown_t)}."
                    )
            if (
                prog.earliest_start is not None
                and prog.latest_finish is not None
                and prog.latest_finish <= prog.earliest_start
            ):
                raise InvalidProblemError(
                    f"Program '{prog.id}' has latest_finish ({prog.latest_finish}) <= "
                    f"earliest_start ({prog.earliest_start})."
                )
            for w in prog.availability:
                if w.end <= w.start:
                    raise InvalidProblemError(
                        f"Program '{prog.id}' has invalid availability window [{w.start}, {w.end})."
                    )

    def get_venue_changeover(self, venue_id: str) -> int:
        """Required changeover minutes between consecutive programs at ``venue_id``."""
        tr = self._transition_map.get((venue_id, venue_id))
        if tr is not None and tr.changeover_minutes is not None:
            return tr.changeover_minutes
        venue = self._venue_map.get(venue_id)
        if venue is not None and venue.changeover_minutes > 0:
            return venue.changeover_minutes
        return self.festival.default_changeover_minutes

    def get_travel_time(self, from_venue_id: str, to_venue_id: str) -> int:
        """Required walking/travel minutes for a participant moving from -> to venue."""
        tr = self._transition_map.get((from_venue_id, to_venue_id))
        if tr is not None:
            return tr.travel_minutes
        if from_venue_id == to_venue_id:
            return 0
        return self.festival.default_travel_minutes

    def effective_program_windows(self, program: Program) -> list[AvailabilityWindow]:
        """Intersection of festival horizon, earliest/latest bounds, program, participant, and team windows."""
        h_start = self.festival.horizon_start
        h_end = self.festival.horizon_end
        if program.earliest_start is not None:
            h_start = max(h_start, program.earliest_start)
        if program.latest_finish is not None:
            h_end = min(h_end, program.latest_finish)
        if h_end <= h_start:
            return []

        base = AvailabilityWindow(h_start, h_end)
        window_lists: list[tuple[AvailabilityWindow, ...] | list[AvailabilityWindow]] = []
        if program.availability:
            window_lists.append(program.availability)
        for pid in sorted(program.participant_ids):
            part = self.participants.get(pid)
            if part and part.availability:
                window_lists.append(part.availability)
        for tid in sorted(program.all_team_ids):
            team = self.teams.get(tid)
            if team and team.availability:
                window_lists.append(team.availability)

        return intersect_window_lists(window_lists, base)

    def effective_venue_windows(self, program: Program, venue: Venue) -> list[AvailabilityWindow]:
        """Valid [start, end) windows where ``program`` can run inside ``venue``."""
        prog_windows = self.effective_program_windows(program)
        if not prog_windows:
            return []
        if not venue.availability:
            return prog_windows
        merged: list[AvailabilityWindow] = []
        for pw in prog_windows:
            for vw in venue.availability:
                inter = pw.intersect(vw)
                if inter is not None:
                    merged.append(inter)
        return _merge_overlapping_windows(merged)

    def subproblem(self, program_ids: list[str] | set[str]) -> "SchedulingProblem":
        """Build a reduced SchedulingProblem containing only ``program_ids``."""
        keep = set(program_ids)
        sub_progs = [p for p in self.programs if p.id in keep]
        return SchedulingProblem(
            festival=self.festival,
            programs=sub_progs,
            venues=self.venues,
            participants=self.participants,
            teams=self.teams,
            transitions=self.transitions,
        )
