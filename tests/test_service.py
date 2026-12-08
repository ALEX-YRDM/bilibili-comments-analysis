from __future__ import annotations

import asyncio

from bca import service
from bca.bili.models import Comment, Content, LevelInfo, Member, ReplyControl
from bca.bili.resolve import Target
from bca.store.db import Store


def _comment(
    rpid: int,
    message: str,
    *,
    root: int = 0,
    parent: int = 0,
    like: int = 0,
) -> Comment:
    return Comment(
        rpid=rpid,
        root=root,
        parent=parent,
        mid=1,
        ctime=1_700_000_000 + rpid,
        like=like,
        member=Member(
            mid="1", uname="u", level_info=LevelInfo(current_level=6)
        ),
        content=Content(message=message),
        reply_control=ReplyControl(location="IP属地：浙江"),
    )


def _seed(db) -> None:
    store = Store(db)
    try:
        store.upsert_target(
            Target(oid=1, type=11, title="服务测试", author_name="UP").to_row(1000)
        )
        store.upsert_comments(
            [
                _comment(1, "支持作者，加油", like=10),
                _comment(2, "你是真的菜", root=1, parent=1),
            ],
            oid=1,
            type=11,
        )
        store.recompute_depths(1, 11)
    finally:
        store.close()


def test_targets_detail_and_report(tmp_path, monkeypatch) -> None:
    db = tmp_path / "test.db"
    _seed(db)

    targets = service.list_targets(db)
    assert len(targets) == 1
    assert targets[0]["title"] == "服务测试"

    detail = service.target_detail(db, 1, 11)
    assert detail["root_count"] == 1
    assert detail["reply_count"] == 1
    assert detail["classified"] == 0

    status = service.config_status(db)
    assert set(status) == {
        "db_path",
        "has_cookie",
        "has_llm_key",
        "has_playwright",
    }

    monkeypatch.setattr(service, "REPORT_DIR", tmp_path / "ui")
    result = service.make_report(
        db, 1, 11, title="服务报告", png=False, pdf=False
    )
    assert result["html"].startswith("/reports/")
    assert not result["warnings"]
    html_path = tmp_path / "ui" / result["html"].split("/")[-1]
    assert html_path.exists()
    assert "服务报告" in html_path.read_text(encoding="utf-8")


def test_classify_target_mock_and_dry_run(tmp_path) -> None:
    db = tmp_path / "test.db"
    _seed(db)

    estimate = asyncio.run(
        service.classify_target(db, 1, 11, provider="mock", dry_run=True, force=True)
    )
    assert estimate["dry_run"] is True
    assert estimate["estimate"]["total"] == 2

    stats = asyncio.run(
        service.classify_target(
            db, 1, 11, provider="mock", limit=2, force=True
        )
    )
    assert stats["stats"]["classified"] == 2
    assert service.target_detail(db, 1, 11)["classified"] == 2
