"""Pydantic models for the parts of Bilibili's comment payloads we use.

The API is noisy and fields come and go; `extra="ignore"` keeps us tolerant.
Only fields with real analytical value are modelled.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class LevelInfo(_Model):
    current_level: int = 0


class Vip(_Model):
    vipType: int = 0
    vipStatus: int = 0


class OfficialVerify(_Model):
    type: int = -1
    desc: str = ""


class FansDetail(_Model):
    medal_name: str = ""
    level: int = 0
    intimacy: int = 0


class UserSailing(_Model):
    pendant: Any = None
    cardbg: Any = None


class Member(_Model):
    mid: str = "0"
    uname: str = ""
    sex: str = ""
    sign: str = ""
    avatar: str = ""
    level_info: LevelInfo = Field(default_factory=LevelInfo)
    vip: Vip = Field(default_factory=Vip)
    official_verify: OfficialVerify = Field(default_factory=OfficialVerify)
    fans_detail: FansDetail | None = None
    following: int = 0
    is_followed: int = 0
    user_sailing: UserSailing | None = None


class Content(_Model):
    message: str = ""
    plat: int = 0
    device: str = ""
    members: list[dict[str, Any]] | None = None
    emote: dict[str, Any] | None = None
    jump_url: dict[str, Any] | None = None
    pictures: list[dict[str, Any]] | None = None
    max_line: int = 0


class ReplyControl(_Model):
    location: str | None = None
    time_desc: str | None = None
    sub_reply_entry_text: str | None = None
    sub_reply_title_text: str | None = None
    following: bool | int | None = None
    support_share: bool | None = None


class UpAction(_Model):
    like: bool = False
    reply: bool = False


class Folder(_Model):
    has_folded: bool = False
    is_folded: bool = False
    rule: str = ""


class Comment(_Model):
    rpid: int
    oid: int = 0
    type: int = 0
    mid: int = 0
    root: int = 0
    parent: int = 0
    dialog: int = 0
    count: int = 0
    rcount: int = 0
    ctime: int = 0
    like: int = 0
    state: int = 0
    fansgrade: int = 0
    member: Member | None = None
    content: Content | None = None
    replies: list[Comment] | None = None
    up_action: UpAction | None = None
    folder: Folder | None = None
    card_label: list[dict[str, Any]] | dict[str, Any] | None = None
    reply_control: ReplyControl | None = None
    invisible: bool | None = None


class PaginationReply(_Model):
    next_offset: str | None = None
    prev_offset: str | None = None


class Cursor(_Model):
    all_count: int = 0
    is_begin: bool = False
    is_end: bool = False
    prev: int = 0
    next: int = 0
    mode: int = 0
    mode_text: str = ""
    name: str = ""
    session_id: str = ""
    pagination_reply: PaginationReply | None = None


class RootPage(_Model):
    cursor: Cursor | None = None
    replies: list[Comment] | None = None
    hots: list[Comment] | None = None
    top_replies: Any = None
    top: dict[str, Any] | None = None
    upper: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    control: dict[str, Any] | None = None
    notice: dict[str, Any] | None = None
    folder: dict[str, Any] | None = None


class PageInfo(_Model):
    count: int = 0
    num: int = 1
    size: int = 20


class ReplyPage(_Model):
    page: PageInfo | None = None
    replies: list[Comment] | None = None
    root: Comment | None = None
    upper: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    control: dict[str, Any] | None = None


class PagedRootPage(_Model):
    """Response of the legacy /x/v2/reply paged endpoint."""

    page: PageInfo | None = None
    replies: list[Comment] | None = None
    hots: list[Comment] | None = None
    upper: dict[str, Any] | None = None


Comment.model_rebuild()
