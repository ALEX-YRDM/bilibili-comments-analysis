from __future__ import annotations

import asyncio

from bca.analyze.stance import (
    ClassifyItem,
    MockProvider,
    TargetContext,
    build_messages,
    estimate_classification,
    parse_response,
    run_classification,
)
from bca.analyze.stats import build_report
from bca.bili.models import Comment, Content, LevelInfo, Member, ReplyControl
from bca.bili.resolve import Target
from bca.store.db import Store


def test_parse_response_normalizes_and_clamps() -> None:
    items = [ClassifyItem(rpid=1, message="支持", content_hash="h1")]
    text = (
        '{"results":[{"id":1,"stance":"支持","sentiment":9,"intensity":9,'
        '"flags":"玩梗,反串","confidence":2,"reason":"很长的理由"}]}'
    )
    results = parse_response(text, items, model="test")
    assert results[0].stance == "support"
    assert results[0].sentiment == 2
    assert results[0].intensity == 3
    assert results[0].flags == ["玩梗", "反串"]
    assert results[0].confidence == 1.0
    assert results[0].content_hash == "h1"


def test_parse_response_missing_id_falls_back() -> None:
    items = [ClassifyItem(rpid=1, message="a", content_hash="h1")]
    results = parse_response('{"results":[{"id":2,"stance":"oppose"}]}', items, model="t")
    assert results[0].stance == "unclear"
    assert results[0].confidence == 0.0


def test_build_messages_contains_context_and_ids() -> None:
    context = TargetContext(title="测试", author="UP", content="正文")
    items = [ClassifyItem(rpid=1, message="hello", content_hash="h1")]
    messages = build_messages(items, context)
    assert "测试" in messages[0]["content"]
    assert "1 | hello" in messages[1]["content"]
    assert "只输出 JSON" in messages[0]["content"]


def _comment(rpid: int, message: str, like: int = 0) -> Comment:
    return Comment(
        rpid=rpid,
        mid=1,
        like=like,
        ctime=1_700_000_000 + rpid,
        member=Member(mid="1", uname="u", level_info=LevelInfo(current_level=6)),
        content=Content(message=message),
        reply_control=ReplyControl(location="IP属地：浙江"),
    )


def test_run_classification_and_report_integration(tmp_path) -> None:
    store = Store(":memory:")
    try:
        store.upsert_target(
            Target(oid=1, type=11, title="测试", author_name="UP").to_row(1000)
        )
        store.upsert_comments(
            [
                _comment(1, "支持shy，加油", like=10),
                _comment(2, "你是真的菜，退役吧", like=9),
                _comment(3, "笑死我了"),
                _comment(4, "妈妈粉真的恶心"),
            ],
            oid=1,
            type=11,
        )
        context = TargetContext(title="测试", author="UP", content="正文")
        stats = asyncio.run(
            run_classification(
                store,
                1,
                11,
                context,
                MockProvider(),
                batch_size=2,
                concurrency=2,
            )
        )
        assert stats.total == 4
        assert stats.classified == 4
        assert stats.failed_batches == 0

        cmap = store.classification_map(1, 11)
        assert len(cmap) == 4
        assert cmap[1]["stance"] == "support"
        assert cmap[2]["stance"] == "oppose"

        report = build_report(store, 1, 11)
        assert report["stance"]["has_data"] is True
        assert report["stance"]["classified"] == 4
        assert report["stance"]["white"] >= 1
        assert report["stance"]["black"] >= 1
        assert report["stance"]["top_support"]
        assert report["stance"]["top_oppose"]
        assert report["top_liked"][0]["stance"] in {
            "support",
            "oppose",
            "neutral",
            "off_topic",
            "unclear",
        }

        # Human correction overrides the model result.
        store.set_correction(1, "oppose", sentiment=-2, note="人工")
        cmap = store.classification_map(1, 11)
        assert cmap[1]["stance"] == "oppose"
        assert cmap[1]["corrected"] is True
        store.clear_correction(1)
        assert store.classification_map(1, 11)[1]["stance"] == "support"
    finally:
        store.close()


def test_estimate() -> None:
    rows = [{"message": "a" * 100} for _ in range(50)]
    estimate = estimate_classification(rows, batch_size=25)
    assert estimate["total"] == 50
    assert estimate["batches"] == 2
    assert estimate["input_tokens"] > 0
    assert estimate["cost_usd"] > 0
