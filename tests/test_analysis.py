from __future__ import annotations

from bca.analyze.location import classify_location
from bca.analyze.stats import build_report
from bca.analyze.words import tokenize
from bca.bili.models import Comment, Content, LevelInfo, Member, ReplyControl
from bca.bili.resolve import Target
from bca.report.builder import render_report
from bca.store.db import Store


def test_classify_location() -> None:
    assert classify_location("浙江") == ("province", "浙江", "浙江省")
    assert classify_location("浙江省") == ("province", "浙江", "浙江省")
    assert classify_location("中国香港") == ("province", "香港", "香港特别行政区")
    assert classify_location("美国") == ("country", "美国", "United States")
    assert classify_location("韩国") == ("country", "韩国", "Korea")
    assert classify_location("未知") is None
    assert classify_location("") is None


def test_tokenize_filters_noise() -> None:
    words = tokenize("@某人 看这个 https://example.com 妈妈粉真的恶心 [大哭]！！！")
    assert "妈妈粉" in words
    assert "某人" not in words
    assert "example" not in words
    assert "真的" not in words


def _comment(rpid: int, message: str, location: str, *, like: int = 0, root: int = 0, parent: int = 0) -> Comment:
    return Comment(
        rpid=rpid,
        root=root,
        parent=parent,
        mid=100 + rpid,
        like=like,
        ctime=1_700_000_000 + rpid,
        member=Member(
            mid=str(100 + rpid),
            uname=f"用户{rpid}",
            sex="男",
            level_info=LevelInfo(current_level=6),
        ),
        content=Content(message=message),
        reply_control=ReplyControl(location=f"IP属地：{location}"),
    )


def test_build_and_render_report(tmp_path) -> None:
    store = Store(":memory:")
    try:
        store.upsert_target(
            Target(oid=1, type=11, title="测试动态", author_name="UP").to_row(1000)
        )
        store.upsert_comments(
            [
                _comment(1, "妈妈粉真的恶心", "浙江", like=10),
                _comment(2, "支持shy，加油", "广东", like=5),
                _comment(3, "笑死", "美国"),
            ],
            oid=1,
            type=11,
        )
        report = build_report(store, 1, 11, anonymize=True)
    finally:
        store.close()

    assert report["overview"]["total"] == 3
    assert report["overview"]["unique_users"] == 3
    assert report["location"]["top_provinces"][0]["name"] in {"浙江", "广东"}
    assert report["location"]["top_countries"][0]["name"] == "美国"
    assert report["words"]["top_words"]
    assert report["top_liked"][0]["uname"].startswith("用户")

    out = render_report(report, tmp_path / "report.html")
    html = out.read_text(encoding="utf-8")
    assert "<!doctype html>" in html
    assert "echarts" in html
    assert "测试动态" in html
    assert "用户" in html
    assert len(html) > 100_000
