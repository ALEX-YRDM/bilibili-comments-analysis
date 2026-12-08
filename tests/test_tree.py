from __future__ import annotations

from bca.crawl.tree import compute_depth


def test_compute_depth() -> None:
    parent_map = {
        2: (1, 1),
        3: (1, 2),
        4: (1, 3),
    }
    assert compute_depth(1, 0, 0, parent_map) == 1
    assert compute_depth(2, 1, 1, parent_map) == 2
    assert compute_depth(3, 1, 2, parent_map) == 3
    assert compute_depth(4, 1, 3, parent_map) == 4


def test_unknown_parent_is_depth_two() -> None:
    assert compute_depth(7, 1, 999, {}) == 2


def test_cycle_does_not_loop() -> None:
    parent_map = {5: (1, 6), 6: (1, 5)}
    depth = compute_depth(5, 1, 6, parent_map)
    assert depth == 3
