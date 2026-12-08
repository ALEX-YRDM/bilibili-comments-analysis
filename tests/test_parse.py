from __future__ import annotations

import json
from pathlib import Path

import pytest

from bca.bili.models import ReplyPage, RootPage

FIXTURES = Path(__file__).resolve().parents[1] / "real_request_response_example"


def _load(name: str) -> dict:
    path = FIXTURES / name
    if not path.exists():
        pytest.skip(f"missing fixture: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def test_root_page_response1() -> None:
    payload = _load("response1.json")
    page = RootPage.model_validate(payload["data"])

    assert page.cursor is not None
    assert page.cursor.all_count == 4114
    assert page.cursor.is_end is False
    # The endpoint normally returns 20, but can include an extra pinned entry.
    assert page.replies is not None and len(page.replies) in {20, 21}

    first = page.replies[0]
    assert first.rpid == 326368420416
    assert first.member is not None
    assert first.member.uname == "OA-LEAVE7"
    assert first.member.level_info.current_level == 5
    assert first.member.fans_detail is not None
    assert first.member.fans_detail.medal_name == "shy"
    assert first.reply_control is not None
    assert first.reply_control.location == "IP属地：浙江"
    assert first.content is not None
    assert first.content.message.startswith("每个人都得经历的")
    assert first.replies is not None and len(first.replies) == 2


def test_root_page_response2() -> None:
    payload = _load("response2.json")
    page = RootPage.model_validate(payload["data"])
    assert page.replies is not None and len(page.replies) == 20
    assert page.replies[0].rpid == 326383680032


def test_reply_page_response3() -> None:
    payload = _load("response3.json")
    page = ReplyPage.model_validate(payload["data"])

    assert page.page is not None
    assert page.page.count == 452
    assert page.root is not None
    assert page.root.rpid == 326368420416
    assert page.replies is not None and len(page.replies) == 10

    first = page.replies[0]
    assert first.root == 326368420416
    assert first.parent == 326368420416
    assert first.reply_control is not None
    assert first.reply_control.location == "IP属地：江苏"
