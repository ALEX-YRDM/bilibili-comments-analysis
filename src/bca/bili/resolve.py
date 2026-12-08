from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from bca.bili.client import BiliAPIError, BiliClient, BiliError
from bca.utils import first_line, safe_int

BV_RE = re.compile(r"(BV[0-9A-Za-z]{10})")
AV_RE = re.compile(r"(?:^|[/?&])av(\d+)(?:$|[/?&#])", re.IGNORECASE)
DYNAMIC_RE = re.compile(
    r"(?:t\.bilibili\.com|bilibili\.com/opus)/(\d+)", re.IGNORECASE
)
TYPE_OID_RE = re.compile(r"^(\d+):(\d+)$")


class ResolveError(Exception):
    pass


@dataclass(slots=True)
class Target:
    oid: int
    type: int
    url: str = ""
    title: str = ""
    author_mid: int = 0
    author_name: str = ""
    content: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.type}:{self.oid}"

    def to_row(self, now: int) -> dict[str, Any]:
        import json

        return {
            "oid": self.oid,
            "type": self.type,
            "url": self.url,
            "title": self.title,
            "author_mid": self.author_mid,
            "author_name": self.author_name,
            "content": self.content,
            "meta_json": json.dumps(self.meta, ensure_ascii=False),
            "first_seen_at": now,
            "last_updated_at": now,
        }


async def _resolve_video(
    client: BiliClient,
    *,
    bvid: str | None = None,
    aid: int | None = None,
) -> Target:
    params: dict[str, Any] = {"bvid": bvid} if bvid else {"aid": aid}
    try:
        payload = await client.get_json(
            "/x/web-interface/view",
            params,
            referer="https://www.bilibili.com/",
        )
    except BiliAPIError as exc:
        raise ResolveError(f"视频信息获取失败：{exc}") from exc

    data = payload.get("data") or {}
    if not data:
        raise ResolveError("视频信息为空，可能是 av/BV 号有误或稿件不可见")

    owner = data.get("owner") or {}
    return Target(
        oid=safe_int(data.get("aid")),
        type=1,
        url=f"https://www.bilibili.com/video/{data.get('bvid') or bvid or aid}",
        title=str(data.get("title") or ""),
        author_mid=safe_int(owner.get("mid")),
        author_name=str(owner.get("name") or ""),
        content=str(data.get("desc") or ""),
        meta=data,
    )


def _dynamic_text(item: dict[str, Any]) -> tuple[str, str]:
    """Return (title, body) from a dynamic/opus item, best effort."""
    modules = item.get("modules") or {}
    dynamic = modules.get("module_dynamic") or {}
    desc = dynamic.get("desc") or {}
    body = str(desc.get("text") or "")

    major = dynamic.get("major") or {}
    archive = major.get("archive") or {}
    opus = major.get("opus") or {}
    opus_summary = opus.get("summary") or {}

    title = str(archive.get("title") or "")
    if not body:
        body = str(opus_summary.get("text") or "")
    if not body:
        body = str(archive.get("desc") or "")

    # Some opus payloads keep text under item.summary.
    if not body:
        summary = item.get("summary") or {}
        body = str(summary.get("text") or "")

    if not title:
        title = first_line(body, 80)
    return title, body


async def _resolve_dynamic(client: BiliClient, dyn_id: str) -> Target:
    referer = f"https://t.bilibili.com/{dyn_id}"
    params = {
        "id": dyn_id,
        "timezone_offset": -480,
        "features": "itemOpusStyle",
        "web_location": "333.1387",
    }

    item: dict[str, Any] | None = None
    last_error: Exception | None = None
    try:
        payload = await client.get_wbi(
            "/x/polymer/web-dynamic/v1/detail",
            params,
            referer=referer,
            origin="https://t.bilibili.com",
        )
        item = (payload.get("data") or {}).get("item")
    except (BiliAPIError, BiliError) as exc:
        last_error = exc

    if not item:
        try:
            payload = await client.get_wbi(
                "/x/polymer/web-dynamic/v1/opus/detail",
                {"id": dyn_id, "timezone_offset": -480},
                referer=referer,
                origin="https://t.bilibili.com",
            )
            data = payload.get("data") or {}
            item = data.get("item") or data
        except (BiliAPIError, BiliError) as exc:
            last_error = exc

    if not item:
        raise ResolveError(
            "动态信息获取失败，无法得到评论 oid。"
            f"可改用 --type/--oid 手动指定。原始错误：{last_error}"
        )

    basic = item.get("basic") or {}
    comment_type = safe_int(basic.get("comment_type"), -1)
    comment_id_raw = basic.get("comment_id_str") or basic.get("comment_id")
    comment_id = safe_int(comment_id_raw, 0)
    if comment_type < 0 or comment_id <= 0:
        raise ResolveError(
            "动态详情里没有有效的 comment_type/comment_id_str；"
            "请用浏览器抓包确认 --type 和 --oid。"
        )

    modules = item.get("modules") or {}
    author = modules.get("module_author") or {}
    title, body = _dynamic_text(item)
    if not title:
        title = f"动态 {dyn_id}"

    return Target(
        oid=comment_id,
        type=comment_type,
        url=f"https://t.bilibili.com/{dyn_id}",
        title=title,
        author_mid=safe_int(author.get("mid") or basic.get("uid")),
        author_name=str(author.get("name") or ""),
        content=body,
        meta=item,
    )


def _manual_target(ref: str, type: int, oid: int) -> Target:
    return Target(
        oid=oid,
        type=type,
        url=ref,
        title=f"{type}:{oid}",
        content="",
        meta={},
    )


async def resolve_target(
    client: BiliClient,
    ref: str,
    *,
    type: int | None = None,
    oid: int | None = None,
) -> Target:
    """Resolve a video/dynamic URL (or explicit type+oid) to a comment target."""
    ref = (ref or "").strip()

    if type is not None and oid is not None:
        if type == 1:
            try:
                return await _resolve_video(client, aid=oid)
            except ResolveError:
                pass
        return _manual_target(ref, type, oid)

    if not ref:
        raise ResolveError("请提供视频/动态 URL，或 --type 与 --oid")

    if "b23.tv" in ref:
        ref = await client.expand_url(ref)

    dynamic_match = DYNAMIC_RE.search(ref)
    if dynamic_match:
        return await _resolve_dynamic(client, dynamic_match.group(1))

    bv_match = BV_RE.search(ref)
    if bv_match:
        return await _resolve_video(client, bvid=bv_match.group(1))

    av_match = AV_RE.search(ref)
    if av_match:
        return await _resolve_video(client, aid=int(av_match.group(1)))

    type_oid_match = TYPE_OID_RE.match(ref)
    if type_oid_match:
        return await resolve_target(
            client,
            ref,
            type=int(type_oid_match.group(1)),
            oid=int(type_oid_match.group(2)),
        )

    if ref.isdigit():
        if type is None:
            raise ResolveError(
                "只给数字时无法判断是 aid 还是评论 oid；"
                "请提供完整 URL，或加 --type（如 1/11/17）。"
            )
        return await resolve_target(client, ref, type=type, oid=int(ref))

    raise ResolveError(
        "无法识别的目标。支持：bilibili.com/video/BV...、av...、"
        "t.bilibili.com/<动态id>、bilibili.com/opus/<id>，或 --type/--oid。"
    )
