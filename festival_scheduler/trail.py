"""Reversible trail-based state undo log for zero-copy backtracking search."""
from __future__ import annotations

from dataclasses import dataclass

OP_DOMAIN = 1
OP_ASSIGN = 2


@dataclass(slots=True)
class TrailEntry:
    """Single atomic reversible mutation."""

    op: int
    prog_idx: int
    prev_mask: int
    prev_count: int


class Trail:
    """Append-only undo stack supporting nested checkpoints and O(k) rollback."""

    __slots__ = ("_entries", "record_count", "rollback_count")

    def __init__(self) -> None:
        self._entries: list[tuple[int, int, int, int]] = []
        self.record_count: int = 0
        self.rollback_count: int = 0

    def __len__(self) -> int:
        return len(self._entries)

    def checkpoint(self) -> int:
        """Capture a checkpoint marker at the current trail depth."""
        return len(self._entries)

    def push_domain(self, prog_idx: int, prev_mask: int, prev_count: int) -> None:
        """Record a domain bitmask/count mutation prior to overwriting."""
        self._entries.append((OP_DOMAIN, prog_idx, prev_mask, prev_count))
        self.record_count += 1

    def push_assign(self, prog_idx: int, prev_assigned: int) -> None:
        """Record a variable assignment mutation prior to overwriting."""
        self._entries.append((OP_ASSIGN, prog_idx, prev_assigned, 0))
        self.record_count += 1

    def rollback(
        self,
        checkpoint: int,
        domain_masks: list[int],
        domain_counts: list[int],
        assigned: list[int],
    ) -> None:
        """Restore exact domain and assignment arrays back to ``checkpoint``."""
        entries = self._entries
        while len(entries) > checkpoint:
            op, prog_idx, prev_val, prev_count = entries.pop()
            if op == OP_DOMAIN:
                domain_masks[prog_idx] = prev_val
                domain_counts[prog_idx] = prev_count
            else:
                assigned[prog_idx] = prev_val
            self.rollback_count += 1
