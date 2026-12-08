"""Reply tree helpers.

The API returns all replies under a root as a flat, time-ordered list. Depth
must be reconstructed from `parent` links.
"""

from __future__ import annotations


def compute_depth(
    rpid: int,
    root: int,
    parent: int,
    parent_map: dict[int, tuple[int, int]],
) -> int:
    """Return 1 for a root comment, 2 for a direct reply, 3+ for nested.

    Unknown parents (e.g. not fetched due to a cap) yield 2: we do not invent
    a deeper level. Cycles are guarded against.
    """
    if root == 0:
        return 1
    if parent == 0 or parent == root:
        return 2

    depth = 2
    current = parent
    seen = {rpid}
    while current and current != root and current not in seen:
        seen.add(current)
        entry = parent_map.get(current)
        if entry is None:
            break
        current = entry[1]
        if current == 0:
            break
        depth += 1
        if depth > 100:  # hard safety valve against bad data
            break
    return depth
