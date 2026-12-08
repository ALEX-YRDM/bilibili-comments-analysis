from __future__ import annotations

from bca.bili.models import Comment, Content, LevelInfo, Member, ReplyControl
from bca.store.db import Store


def _comment(
    rpid: int,
    *,
    root: int = 0,
    parent: int = 0,
    message: str = "hello",
    like: int = 0,
    rcount: int = 0,
    location: str | None = "IP属地：浙江",
) -> Comment:
    return Comment(
        rpid=rpid,
        root=root,
        parent=parent,
        mid=100 + rpid,
        like=like,
        rcount=rcount,
        count=rcount,
        ctime=1_700_000_000 + rpid,
        member=Member(
            mid=str(100 + rpid),
            uname=f"user{rpid}",
            level_info=LevelInfo(current_level=5),
        ),
        content=Content(message=message),
        reply_control=ReplyControl(location=location),
    )


def test_upsert_counts_update_and_depths() -> None:
    store = Store(":memory:")
    try:
        store.upsert_comments(
            [_comment(1, rcount=2)], oid=10, type=11, now=1000
        )
        store.upsert_comments(
            [_comment(2, root=1, parent=1), _comment(3, root=1, parent=2)],
            oid=10,
            type=11,
            now=1001,
        )

        counts = store.counts(10, 11)
        assert counts == {"total": 3, "roots": 1, "replies": 2}

        store.recompute_depths(10, 11)
        depths = {
            int(row["rpid"]): int(row["depth"])
            for row in store.conn.execute("SELECT rpid, depth FROM comments")
        }
        assert depths == {1: 1, 2: 2, 3: 3}

        # Upsert updates metrics but keeps first_seen_at.
        store.upsert_comments(
            [_comment(1, like=99, message="edited")], oid=10, type=11, now=2000
        )
        row = store.conn.execute(
            "SELECT like_count, message, first_seen_at, last_seen_at "
            "FROM comments WHERE rpid=1"
        ).fetchone()
        assert row["like_count"] == 99
        assert row["message"] == "edited"
        assert row["first_seen_at"] == 1000
        assert row["last_seen_at"] == 2000
    finally:
        store.close()


def test_mark_deleted_stale_only_touches_old_rows() -> None:
    store = Store(":memory:")
    try:
        store.upsert_comments([_comment(1)], oid=10, type=11, now=1000)
        store.upsert_comments([_comment(2)], oid=10, type=11, now=2000)
        marked = store.mark_deleted_stale(10, 11, run_started_at=1500)
        assert marked == 1
        rows = {
            int(row["rpid"]): row["deleted_at"]
            for row in store.conn.execute("SELECT rpid, deleted_at FROM comments")
        }
        assert rows[1] is not None
        assert rows[2] is None
    finally:
        store.close()


def test_comments_with_replies() -> None:
    store = Store(":memory:")
    try:
        store.upsert_comments(
            [_comment(1, rcount=5), _comment(2, rcount=0)],
            oid=10,
            type=11,
        )
        rows = store.comments_with_replies(10, 11)
        assert rows == [(1, 0, 5)]
    finally:
        store.close()
