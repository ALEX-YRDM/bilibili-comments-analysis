from __future__ import annotations

import json
from typing import Any

from bca.bili.models import Comment
from bca.bili.resolve import Target
from bca.crawl.crawler import CrawlConfig, Crawler
from bca.store.db import Store


def _comment(
    rpid: int,
    *,
    root: int = 0,
    parent: int = 0,
    message: str = "hello",
    like: int = 0,
    count: int = 0,
) -> dict[str, Any]:
    return {
        "rpid": rpid,
        "root": root,
        "parent": parent,
        "dialog": 0,
        "count": count,
        "rcount": count,
        "ctime": 1_700_000_000 + rpid,
        "like": like,
        "mid": 1,
        "member": {
            "mid": "1",
            "uname": "tester",
            "level_info": {"current_level": 6},
            "vip": {"vipType": 0, "vipStatus": 0},
            "official_verify": {"type": -1, "desc": ""},
        },
        "content": {"message": message},
        "reply_control": {"location": "IP属地：浙江"},
    }


class FakeClient:
    def __init__(
        self,
        root_pages: dict[str, dict[str, Any]],
        reply_pages: dict[tuple[int, int], dict[str, Any]],
    ) -> None:
        self.root_pages = root_pages
        self.reply_pages = reply_pages

    async def get_wbi(self, path: str, params: dict[str, Any], **_: Any) -> dict[str, Any]:
        offset = json.loads(str(params["pagination_str"]))["offset"]
        return {"code": 0, "data": self.root_pages[offset]}

    async def get_json(self, path: str, params: dict[str, Any], **_: Any) -> dict[str, Any]:
        key = (int(params["root"]), int(params["pn"]))
        return {"code": 0, "data": self.reply_pages[key]}


async def test_crawl_roots_and_replies() -> None:
    root_pages = {
        "": {
            "cursor": {
                "all_count": 2,
                "is_end": False,
                "pagination_reply": {"next_offset": "next"},
            },
            "replies": [_comment(1, like=10, count=25)],
        },
        "next": {
            "cursor": {
                "all_count": 2,
                "is_end": True,
                "pagination_reply": {"next_offset": ""},
            },
            "replies": [_comment(2, like=5)],
        },
    }
    reply_pages = {
        (1, 1): {
            "page": {"count": 25, "num": 1, "size": 20},
            "replies": [
                _comment(100 + i, root=1, parent=1 if i < 19 else 100)
                for i in range(20)
            ],
        },
        (1, 2): {
            "page": {"count": 25, "num": 2, "size": 20},
            "replies": [
                _comment(200 + i, root=1, parent=100) for i in range(5)
            ],
        },
    }

    store = Store(":memory:")
    try:
        target = Target(
            oid=10,
            type=17,
            url="https://t.bilibili.com/123",
            title="test",
        )
        crawler = Crawler(
            FakeClient(root_pages, reply_pages),  # type: ignore[arg-type]
            store,
            target,
            CrawlConfig(mode="time", limit=10, depth=2, reply_cap=100, reply_limit=100),
        )
        stats = await crawler.run()

        assert stats.roots_seen == 2
        assert stats.complete is True
        assert stats.replies_seen == 25
        assert stats.replies_complete is True

        counts = store.counts(10, 17)
        assert counts == {"total": 27, "roots": 2, "replies": 25}

        depths = {
            int(row["rpid"]): int(row["depth"])
            for row in store.conn.execute("SELECT rpid, depth FROM comments")
        }
        assert depths[1] == 1
        assert depths[2] == 1
        assert depths[100] == 2  # parent == root
        assert depths[119] == 3  # parent is a direct reply
        assert depths[200] == 3
    finally:
        store.close()


async def test_resumed_complete_run_does_not_mark_earlier_roots_deleted() -> None:
    store = Store(":memory:")
    try:
        target = Target(oid=10, type=17, url="https://t.bilibili.com/123")
        store.upsert_comments(
            [Comment.model_validate(_comment(1))], oid=10, type=17, now=1
        )
        store.save_state(10, 17, "time", "offset", "next")
        client = FakeClient(
            {
                "next": {
                    "cursor": {
                        "all_count": 2,
                        "is_end": True,
                        "pagination_reply": {"next_offset": ""},
                    },
                    "replies": [_comment(2)],
                }
            },
            {},
        )
        crawler = Crawler(
            client,  # type: ignore[arg-type]
            store,
            target,
            CrawlConfig(mode="time", limit=10, depth=1, resume=True),
        )
        stats = await crawler.run()
        assert stats.complete is True
        row = store.conn.execute(
            "SELECT deleted_at FROM comments WHERE rpid=1"
        ).fetchone()
        assert row["deleted_at"] is None
    finally:
        store.close()


async def test_fresh_complete_run_marks_missing_roots_deleted() -> None:
    store = Store(":memory:")
    try:
        target = Target(oid=10, type=17, url="https://t.bilibili.com/123")
        store.upsert_comments(
            [Comment.model_validate(_comment(1))], oid=10, type=17, now=1
        )
        client = FakeClient(
            {
                "": {
                    "cursor": {
                        "all_count": 2,
                        "is_end": True,
                        "pagination_reply": {"next_offset": ""},
                    },
                    "replies": [_comment(2)],
                }
            },
            {},
        )
        crawler = Crawler(
            client,  # type: ignore[arg-type]
            store,
            target,
            CrawlConfig(mode="time", limit=10, depth=1),
        )
        stats = await crawler.run()
        assert stats.complete is True
        assert stats.deleted_marked == 1
        row = store.conn.execute(
            "SELECT deleted_at FROM comments WHERE rpid=1"
        ).fetchone()
        assert row["deleted_at"] is not None
    finally:
        store.close()


async def test_resume_uses_saved_offset() -> None:
    store = Store(":memory:")
    try:
        target = Target(oid=10, type=17, url="https://t.bilibili.com/123")
        store.save_state(10, 17, "time", "offset", "next")
        client = FakeClient(
            {
                "next": {
                    "cursor": {
                        "all_count": 1,
                        "is_end": True,
                        "pagination_reply": {"next_offset": ""},
                    },
                    "replies": [_comment(2)],
                }
            },
            {},
        )
        crawler = Crawler(
            client,  # type: ignore[arg-type]
            store,
            target,
            CrawlConfig(mode="time", limit=10, depth=1, resume=True),
        )
        stats = await crawler.run()
        assert stats.roots_seen == 1
        assert stats.complete is True
    finally:
        store.close()
