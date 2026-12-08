from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from bca.bili.client import (
    BiliAPIError,
    BiliClient,
    BiliRiskControlError,
    BiliWbiError,
)
from bca.bili.models import PagedRootPage, ReplyPage, RootPage
from bca.bili.resolve import Target
from bca.store.db import Store

ProgressCb = Callable[[str, int, int | None], None]


@dataclass(slots=True)
class CrawlConfig:
    mode: str = "hot"  # hot | time
    limit: int | None = 2000  # root comments; None = unlimited
    depth: int = 1
    reply_cap: int = 100  # per root
    reply_limit: int | None = 2000  # all replies; 0 = skip
    resume: bool = False
    keep_raw: bool = False

    def __post_init__(self) -> None:
        self.mode = self.mode.lower()
        if self.mode not in {"hot", "time"}:
            raise ValueError("mode must be 'hot' or 'time'")
        if self.depth < 1:
            raise ValueError("depth must be >= 1")
        if self.reply_cap < 0:
            raise ValueError("reply_cap must be >= 0")
        if self.reply_limit is not None and self.reply_limit < 0:
            raise ValueError("reply_limit must be >= 0")


@dataclass(slots=True)
class CrawlStats:
    oid: int
    type: int
    mode: str
    all_count: int = 0
    roots_seen: int = 0
    roots_new: int = 0
    replies_seen: int = 0
    replies_new: int = 0
    pages: int = 0
    reply_pages: int = 0
    complete: bool = False
    replies_complete: bool = False
    deleted_marked: int = 0
    stopped_reason: str = ""
    cursor: str | None = None
    status: str = "running"
    error: str | None = None
    started_at: int = 0
    finished_at: int = 0
    extra: dict[str, int | str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["duration_sec"] = max(0, self.finished_at - self.started_at)
        return data


class Crawler:
    def __init__(
        self,
        client: BiliClient,
        store: Store,
        target: Target,
        config: CrawlConfig,
        *,
        on_progress: ProgressCb | None = None,
    ) -> None:
        self.client = client
        self.store = store
        self.target = target
        self.config = config
        self.on_progress = on_progress
        self.origin = (
            "https://t.bilibili.com"
            if target.url.startswith("https://t.bilibili.com")
            else "https://www.bilibili.com"
        )

    def _progress(self, phase: str, done: int, total: int | None) -> None:
        if self.on_progress:
            self.on_progress(phase, done, total)

    def _root_progress_total(self, stats: CrawlStats) -> int | None:
        total = stats.all_count or None
        if self.config.limit is not None:
            if total is None:
                return self.config.limit
            return min(total, self.config.limit)
        return total

    async def run(self) -> CrawlStats:
        stats = CrawlStats(
            oid=self.target.oid,
            type=self.target.type,
            mode=self.config.mode,
            started_at=int(time.time()),
        )
        run_id = self.store.start_run(
            self.target.oid, self.target.type, self.config.mode, self.config.limit
        )
        status = "failed"

        try:
            await self._fetch_roots(stats)
            if self.config.depth >= 2 and self.config.reply_limit != 0:
                await self._fetch_replies(stats)

            self.store.recompute_depths(self.target.oid, self.target.type)
            # A resumed run only covers the tail of the cursor; it cannot prove
            # that earlier roots disappeared.
            if (
                stats.complete
                and self.config.mode == "time"
                and not self.config.resume
            ):
                stats.deleted_marked = self.store.mark_deleted_stale(
                    self.target.oid, self.target.type, stats.started_at
                )
            status = "done"
        except BiliRiskControlError as exc:
            status = "paused"
            stats.error = str(exc)
            stats.stopped_reason = "risk_control"
            raise
        except Exception as exc:
            status = "failed"
            stats.error = str(exc)
            raise
        finally:
            stats.status = status
            stats.finished_at = int(time.time())
            self.store.finish_run(
                run_id,
                status=status,
                complete=stats.complete,
                stats=stats.to_dict(),
                cursor=stats.cursor,
                error=stats.error,
            )
        return stats

    # ------------------------------------------------------------------
    # roots
    # ------------------------------------------------------------------
    def _root_params(self, offset: str) -> dict[str, object]:
        params: dict[str, object] = {
            "oid": self.target.oid,
            "type": self.target.type,
            "mode": 3 if self.config.mode == "hot" else 2,
            "pagination_str": json.dumps(
                {"offset": offset}, separators=(",", ":"), ensure_ascii=False
            ),
            "plat": 1,
            "web_location": "1315875",
            "extra": json.dumps(
                {"spmid": "333.1368.0.0", "from_spmid": "333.1387.0.0"},
                separators=(",", ":"),
            ),
        }
        if not offset:
            params["seek_rpid"] = ""
        return params

    async def _fetch_roots(self, stats: CrawlStats) -> None:
        limit = self.config.limit
        offset = (
            self.store.load_state(
                self.target.oid, self.target.type, self.config.mode, "offset"
            )
            if self.config.resume
            else ""
        ) or ""
        stats.cursor = offset

        seen = (
            self.store.existing_root_rpids(self.target.oid, self.target.type)
            if self.config.resume
            else set()
        )
        stagnant_pages = 0
        same_offset_pages = 0

        while limit is None or stats.roots_seen < limit:
            try:
                payload = await self.client.get_wbi(
                    "/x/v2/reply/wbi/main",
                    self._root_params(offset),
                    referer=self.target.url,
                    origin=self.origin,
                )
            except (BiliWbiError, BiliAPIError) as exc:
                # The cursor endpoint is primary; the legacy paged endpoint is
                # a useful fallback when WBI/endpoint behaviour changes.
                if isinstance(exc, BiliWbiError) or exc.code in (-400, -404):
                    await self._fetch_roots_legacy(stats)
                    return
                raise

            page = RootPage.model_validate(payload.get("data") or {})
            items = page.replies or []
            if page.cursor:
                stats.all_count = page.cursor.all_count or stats.all_count
                stats.extra["cursor_name"] = page.cursor.name

            if not items:
                stats.stopped_reason = "empty_page"
                stats.complete = bool(page.cursor and page.cursor.is_end)
                return

            fresh = [c for c in items if int(c.rpid) not in seen]
            remaining = None if limit is None else max(0, limit - stats.roots_seen)
            if remaining is not None:
                fresh = fresh[:remaining]

            if fresh:
                new, _updated = self.store.upsert_comments(
                    fresh,
                    oid=self.target.oid,
                    type=self.target.type,
                    keep_raw=self.config.keep_raw,
                )
                stats.roots_new += new
                stats.roots_seen += len(fresh)
                seen.update(int(c.rpid) for c in fresh)
                stagnant_pages = 0
            else:
                stagnant_pages += 1
                if stagnant_pages >= 2:
                    stats.stopped_reason = "duplicate_page"
                    return

            stats.pages += 1
            self._progress("roots", stats.roots_seen, self._root_progress_total(stats))

            cursor = page.cursor
            if cursor and cursor.is_end:
                stats.complete = True
                stats.stopped_reason = "end"
                return

            if limit is not None and stats.roots_seen >= limit:
                stats.complete = False
                stats.stopped_reason = "limit"
                return

            next_offset = None
            if cursor and cursor.pagination_reply:
                next_offset = cursor.pagination_reply.next_offset
            if not next_offset:
                stats.stopped_reason = "no_cursor"
                return

            if next_offset == offset:
                # Observed in hot mode: the offset can stay the same while the
                # page still advances. Only give up after a bounded number.
                same_offset_pages += 1
                if same_offset_pages >= 5:
                    stats.stopped_reason = "cursor_stuck"
                    return
            else:
                same_offset_pages = 0

            offset = next_offset
            stats.cursor = offset
            self.store.save_state(
                self.target.oid, self.target.type, self.config.mode, "offset", offset
            )

    async def _fetch_roots_legacy(self, stats: CrawlStats) -> None:
        """Fallback for /x/v2/reply (pn-based)."""
        limit = self.config.limit
        pn = 1
        if self.config.resume:
            pn = int(
                self.store.load_state(
                    self.target.oid, self.target.type, self.config.mode, "legacy_pn"
                )
                or 1
            )
        sort = 1 if self.config.mode == "hot" else 0

        while limit is None or stats.roots_seen < limit:
            payload = await self.client.get_json(
                "/x/v2/reply",
                {
                    "oid": self.target.oid,
                    "type": self.target.type,
                    "sort": sort,
                    "nohot": 1,
                    "ps": 20,
                    "pn": pn,
                },
                referer=self.target.url,
                origin=self.origin,
            )
            page = PagedRootPage.model_validate(payload.get("data") or {})
            items = page.replies or []
            if not items:
                stats.complete = True
                stats.stopped_reason = "legacy_end"
                return

            info = page.page
            if info:
                stats.all_count = info.count or stats.all_count
            remaining = None if limit is None else max(0, limit - stats.roots_seen)
            fresh = items if remaining is None else items[:remaining]
            if fresh:
                new, _ = self.store.upsert_comments(
                    fresh,
                    oid=self.target.oid,
                    type=self.target.type,
                    keep_raw=self.config.keep_raw,
                )
                stats.roots_new += new
                stats.roots_seen += len(fresh)
            stats.pages += 1
            stats.extra["legacy"] = 1
            self._progress("roots", stats.roots_seen, self._root_progress_total(stats))

            size = info.size if info and info.size else 20
            total = info.count if info else 0
            if (total and pn * size >= total) or len(items) < size:
                stats.complete = True
                stats.stopped_reason = "legacy_end"
                return
            if limit is not None and stats.roots_seen >= limit:
                stats.stopped_reason = "limit"
                return
            pn += 1
            self.store.save_state(
                self.target.oid,
                self.target.type,
                self.config.mode,
                "legacy_pn",
                str(pn),
            )

    # ------------------------------------------------------------------
    # replies
    # ------------------------------------------------------------------
    async def _fetch_replies(self, stats: CrawlStats) -> None:
        budget = self.config.reply_limit
        if budget == 0 or self.config.reply_cap == 0:
            stats.replies_complete = True
            return

        candidates = self.store.comments_with_replies(self.target.oid, self.target.type)
        self.store.enqueue_reply_roots(self.target.oid, self.target.type, candidates)
        pending = self.store.pending_reply_roots(self.target.oid, self.target.type)

        used = 0
        capped_roots = 0

        for row in pending:
            if budget is not None and used >= budget:
                break
            root_rpid = int(row["root_rpid"])
            fetched = int(row["fetched_count"])
            pages_done = int(row["fetched_pages"])
            pn = pages_done + 1
            exhausted = False
            hit_cap = False

            while True:
                if fetched >= self.config.reply_cap:
                    hit_cap = True
                    break
                if budget is not None and used >= budget:
                    break

                payload = await self.client.get_json(
                    "/x/v2/reply/reply",
                    {
                        "oid": self.target.oid,
                        "type": self.target.type,
                        "root": root_rpid,
                        "ps": 20,
                        "pn": pn,
                        "web_location": "333.1368",
                    },
                    referer=self.target.url,
                    origin=self.origin,
                )
                page = ReplyPage.model_validate(payload.get("data") or {})
                raw_replies = page.replies or []
                if not raw_replies:
                    exhausted = True
                    break

                info = page.page
                size = info.size if info and info.size else 20
                total = info.count if info else 0

                # Never truncate a page: otherwise a resumed run would skip
                # the remainder of it. Overshoot the cap/budget by at most one
                # page, then stop cleanly.
                cap_overshoot = fetched + len(raw_replies) > self.config.reply_cap
                budget_overshoot = (
                    budget is not None and used + len(raw_replies) > budget
                )

                new, _ = self.store.upsert_comments(
                    raw_replies,
                    oid=self.target.oid,
                    type=self.target.type,
                    keep_raw=self.config.keep_raw,
                )
                stats.replies_new += new
                stats.replies_seen += len(raw_replies)
                fetched += len(raw_replies)
                used += len(raw_replies)

                pn += 1
                pages_done = pn - 1
                stats.reply_pages += 1
                self.store.update_reply_progress(
                    self.target.oid,
                    self.target.type,
                    root_rpid,
                    pages_done,
                    fetched,
                )
                self._progress(
                    "replies",
                    stats.replies_seen,
                    budget if budget is not None else None,
                )

                if cap_overshoot:
                    hit_cap = True
                    break
                if budget_overshoot:
                    break
                if total and pages_done * size >= total:
                    exhausted = True
                    break
                if len(raw_replies) < size:
                    exhausted = True
                    break

            if exhausted or hit_cap:
                self.store.mark_reply_root_done(
                    self.target.oid, self.target.type, root_rpid
                )
                if hit_cap:
                    capped_roots += 1
            # If we stopped because of the total budget, leave it pending so
            # the next run can continue from fetched_pages.

        remaining = self.store.pending_reply_roots(self.target.oid, self.target.type)
        stats.replies_complete = len(remaining) == 0
        stats.extra["capped_roots"] = capped_roots
