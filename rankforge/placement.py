"""Ranking placement rules.

- Exactly one #1, one #2, one #3.
- A duplicate placement rejects ONLY the offending clip (never reorders silently).
- An invalid placement value is rejected immediately.
"""
from __future__ import annotations

VALID_PLACEMENTS = (1, 2, 3)


def is_valid_placement(value) -> bool:
    try:
        return int(value) in VALID_PLACEMENTS
    except (TypeError, ValueError):
        return False


def check_placement(used: list[int], new_placement) -> str | None:
    """Return an error string, or None if the placement is acceptable.

    ``used`` is the list of placements already assigned to other clips.
    """
    if not is_valid_placement(new_placement):
        return f"Invalid placement {new_placement!r}. Must be 1, 2 or 3."

    if int(new_placement) in used:
        return f"Placement #{int(new_placement)} is already taken. Choose another."

    return None


def validate_full_set(placements: list[int]) -> list[str]:
    """Validate a completed set of placements. Returns a list of errors."""
    errors: list[str] = []
    if len(placements) != 3:
        errors.append(f"Expected exactly 3 placements, got {len(placements)}")
    counts: dict[int, int] = {}
    for value in placements:
        if not is_valid_placement(value):
            errors.append(f"Invalid placement value: {value!r}")
            continue
        counts[int(value)] = counts.get(int(value), 0) + 1
    for value in VALID_PLACEMENTS:
        if counts.get(value, 0) != 1:
            errors.append(
                f"Placement #{value} must appear exactly once (found {counts.get(value, 0)})"
            )
    return errors
