from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, Self

from bca.bili.models import Comment
from bca.crawl.tree import compute_depth
from bca.utils import normalize_location, safe_int, sha1_short


class Store:
    def __init__(self, path: str | Path = "data/bca.db") -> None:
        self.path = str(path)
        self.memory = self.path == ":memory:"
        if not self.memory:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        if not self.memory:
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    def _init_schema(self) -> None:
        schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        self.conn.executescript(schema)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # targets
    # ------------------------------------------------------------------
    def upsert_target(self, row: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO targets (
                oid, type, url, title, author_mid, author_name, content,
                meta_json, first_seen_at, last_updated_at
            ) VALUES (
                :oid, :type, :url, :title, :author_mid, :author_name, :content,
                :meta_json, :first_seen_at, :last_updated_at
            )
            ON CONFLICT(oid, type) DO UPDATE SET
                url = excluded.url,
                title = excluded.title,
                author_mid = excluded.author_mid,
                author_name = excluded.author_name,
                content = excluded.content,
                meta_json = excluded.meta_json,
                last_updated_at = excluded.last_updated_at
            """,
            row,
        )
        self.conn.commit()

    def get_target(self, oid: int, type: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM targets WHERE oid=? AND type=?", (oid, type)
        ).fetchone()

    def list_targets(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT t.*,
                (SELECT COUNT(*) FROM comments c
                 WHERE c.oid=t.oid AND c.type=t.type AND c.root=0) AS root_count,
                (SELECT COUNT(*) FROM comments c
                 WHERE c.oid=t.oid AND c.type=t.type AND c.root<>0) AS reply_count
            FROM targets t
            ORDER BY t.last_updated_at DESC
            """
        ).fetchall()

    # ------------------------------------------------------------------
    # runs / state
    # ------------------------------------------------------------------
    def start_run(self, oid: int, type: int, mode: str, limit_n: int | None) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO runs (oid, type, mode, limit_n, started_at, status)
            VALUES (?, ?, ?, ?, ?, 'running')
            """,
            (oid, type, mode, limit_n, int(time.time())),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_run(
        self,
        run_id: int,
        *,
        status: str,
        complete: bool,
        stats: dict[str, Any] | None = None,
        cursor: str | None = None,
        error: str | None = None,
    ) -> None:
        self.conn.execute(
            """
            UPDATE runs SET
                finished_at=?, complete=?, status=?, stats_json=?, cursor=?, error=?
            WHERE id=?
            """,
            (
                int(time.time()),
                1 if complete else 0,
                status,
                json.dumps(stats or {}, ensure_ascii=False),
                cursor,
                error,
                run_id,
            ),
        )
        self.conn.commit()

    def save_state(self, oid: int, type: int, mode: str, key: str, value: str) -> None:
        self.conn.execute(
            """
            INSERT INTO crawl_state (oid, type, mode, key, value, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(oid, type, mode, key) DO UPDATE SET
                value=excluded.value, updated_at=excluded.updated_at
            """,
            (oid, type, mode, key, value, int(time.time())),
        )
        self.conn.commit()

    def load_state(self, oid: int, type: int, mode: str, key: str) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM crawl_state WHERE oid=? AND type=? AND mode=? AND key=?",
            (oid, type, mode, key),
        ).fetchone()
        return str(row["value"]) if row and row["value"] is not None else None

    # ------------------------------------------------------------------
    # comments
    # ------------------------------------------------------------------
    def upsert_comments(
        self,
        comments: Iterable[Comment],
        *,
        oid: int,
        type: int,
        now: int | None = None,
        keep_raw: bool = False,
    ) -> tuple[int, int]:
        """Insert/update comments. Returns (new, updated)."""
        now = int(time.time()) if now is None else now
        new_count = 0
        updated_count = 0

        with self.conn:
            for comment in comments:
                row = self._comment_row(comment, oid=oid, type=type, now=now, keep_raw=keep_raw)
                cur = self.conn.execute(
                    """
                    INSERT OR IGNORE INTO comments (
                        rpid, oid, type, root, parent, dialog, depth, mid, uname,
                        message, ctime, like_count, reply_count, reply_count_total,
                        location_raw, location_norm, level, sex, vip_type, vip_status,
                        official_type, official_desc, medal_name, medal_level,
                        following_up, up_liked, up_replied, state, content_hash,
                        first_seen_at, last_seen_at, raw_json
                    ) VALUES (
                        :rpid, :oid, :type, :root, :parent, :dialog, :depth, :mid, :uname,
                        :message, :ctime, :like_count, :reply_count, :reply_count_total,
                        :location_raw, :location_norm, :level, :sex, :vip_type, :vip_status,
                        :official_type, :official_desc, :medal_name, :medal_level,
                        :following_up, :up_liked, :up_replied, :state, :content_hash,
                        :first_seen_at, :last_seen_at, :raw_json
                    )
                    """,
                    row,
                )
                if cur.rowcount == 1:
                    new_count += 1
                    continue

                self.conn.execute(
                    """
                    UPDATE comments SET
                        root=:root, parent=:parent, dialog=:dialog,
                        uname=:uname, message=:message,
                        like_count=:like_count,
                        reply_count=:reply_count,
                        reply_count_total=:reply_count_total,
                        location_raw=COALESCE(:location_raw, location_raw),
                        location_norm=COALESCE(:location_norm, location_norm),
                        level=COALESCE(:level, level),
                        sex=COALESCE(:sex, sex),
                        vip_type=COALESCE(:vip_type, vip_type),
                        vip_status=COALESCE(:vip_status, vip_status),
                        official_type=COALESCE(:official_type, official_type),
                        official_desc=COALESCE(:official_desc, official_desc),
                        medal_name=COALESCE(:medal_name, medal_name),
                        medal_level=COALESCE(:medal_level, medal_level),
                        following_up=:following_up,
                        up_liked=:up_liked, up_replied=:up_replied,
                        state=:state, content_hash=:content_hash,
                        last_seen_at=:last_seen_at,
                        deleted_at=NULL,
                        raw_json=COALESCE(:raw_json, raw_json)
                    WHERE rpid=:rpid
                    """,
                    row,
                )
                updated_count += 1

        return new_count, updated_count

    def _comment_row(
        self,
        comment: Comment,
        *,
        oid: int,
        type: int,
        now: int,
        keep_raw: bool,
    ) -> dict[str, Any]:
        member = comment.member
        content = comment.content
        control = comment.reply_control
        up_action = comment.up_action
        medal = member.fans_detail if member else None
        vip = member.vip if member else None
        official = member.official_verify if member else None
        level = member.level_info.current_level if member else None

        message = content.message if content else ""
        raw_location = control.location if control else None
        mid = safe_int(member.mid if member else comment.mid)
        if mid == 0:
            mid = safe_int(comment.mid)

        raw_json = None
        if keep_raw:
            raw_json = json.dumps(comment.model_dump(), ensure_ascii=False)

        return {
            "rpid": int(comment.rpid),
            "oid": int(oid),
            "type": int(type),
            "root": int(comment.root),
            "parent": int(comment.parent),
            "dialog": int(comment.dialog),
            "depth": 1 if comment.root == 0 else 2,
            "mid": mid,
            "uname": member.uname if member else "",
            "message": message,
            "ctime": int(comment.ctime),
            "like_count": int(comment.like),
            "reply_count": int(comment.rcount),
            "reply_count_total": int(comment.count),
            "location_raw": raw_location,
            "location_norm": normalize_location(raw_location),
            "level": level,
            "sex": member.sex if member else None,
            "vip_type": vip.vipType if vip else None,
            "vip_status": vip.vipStatus if vip else None,
            "official_type": official.type if official else None,
            "official_desc": official.desc if official else None,
            "medal_name": medal.medal_name if medal else None,
            "medal_level": medal.level if medal else None,
            "following_up": 1 if control and control.following else 0,
            "up_liked": 1 if up_action and up_action.like else 0,
            "up_replied": 1 if up_action and up_action.reply else 0,
            "state": int(comment.state),
            "content_hash": sha1_short(message),
            "first_seen_at": now,
            "last_seen_at": now,
            "raw_json": raw_json,
        }

    def mark_deleted_stale(self, oid: int, type: int, run_started_at: int) -> int:
        """Mark *root* comments missing from a complete time-mode crawl as deleted.

        Replies are intentionally excluded: a complete root crawl may still have
        a capped reply budget, so a missing reply is not evidence of deletion.
        """
        cur = self.conn.execute(
            """
            UPDATE comments SET deleted_at=?
            WHERE oid=? AND type=? AND deleted_at IS NULL AND last_seen_at < ?
              AND root=0
            """,
            (int(time.time()), oid, type, run_started_at),
        )
        self.conn.commit()
        return int(cur.rowcount)

    def recompute_depths(self, oid: int, type: int) -> None:
        rows = self.conn.execute(
            "SELECT rpid, root, parent FROM comments WHERE oid=? AND type=?",
            (oid, type),
        ).fetchall()
        parent_map = {
            int(row["rpid"]): (int(row["root"]), int(row["parent"]))
            for row in rows
            if int(row["root"]) != 0
        }
        updates: list[tuple[int, int]] = []
        for row in rows:
            rpid = int(row["rpid"])
            root = int(row["root"])
            parent = int(row["parent"])
            depth = compute_depth(rpid, root, parent, parent_map)
            updates.append((depth, rpid))
        with self.conn:
            self.conn.executemany(
                "UPDATE comments SET depth=? WHERE rpid=?", updates
            )

    def counts(self, oid: int, type: int) -> dict[str, int]:
        row = self.conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN root=0 THEN 1 ELSE 0 END) AS roots,
                SUM(CASE WHEN root<>0 THEN 1 ELSE 0 END) AS replies
            FROM comments WHERE oid=? AND type=?
            """,
            (oid, type),
        ).fetchone()
        return {
            "total": int(row["total"] or 0),
            "roots": int(row["roots"] or 0),
            "replies": int(row["replies"] or 0),
        }

    def all_comments(self, oid: int, type: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT * FROM comments
            WHERE oid=? AND type=?
            ORDER BY ctime ASC, rpid ASC
            """,
            (oid, type),
        ).fetchall()

    def latest_run(self, oid: int, type: int) -> sqlite3.Row | None:
        return self.conn.execute(
            """
            SELECT * FROM runs
            WHERE oid=? AND type=?
            ORDER BY started_at DESC, id DESC
            LIMIT 1
            """,
            (oid, type),
        ).fetchone()

    def existing_root_rpids(self, oid: int, type: int) -> set[int]:
        rows = self.conn.execute(
            "SELECT rpid FROM comments WHERE oid=? AND type=? AND root=0",
            (oid, type),
        ).fetchall()
        return {int(row["rpid"]) for row in rows}

    def comments_with_replies(self, oid: int, type: int) -> list[tuple[int, int, int]]:
        """(root_rpid, priority, reply_count) for roots that have replies."""
        rows = self.conn.execute(
            """
            SELECT rpid, like_count,
                   (CASE WHEN reply_count > reply_count_total
                         THEN reply_count ELSE reply_count_total END) AS n
            FROM comments
            WHERE oid=? AND type=? AND root=0
              AND (CASE WHEN reply_count > reply_count_total
                        THEN reply_count ELSE reply_count_total END) > 0
            ORDER BY like_count DESC, n DESC
            """,
            (oid, type),
        ).fetchall()
        return [(int(r["rpid"]), int(r["like_count"]), int(r["n"])) for r in rows]

    # ------------------------------------------------------------------
    # reply queue
    # ------------------------------------------------------------------
    def enqueue_reply_roots(
        self, oid: int, type: int, items: Sequence[tuple[int, int, int]]
    ) -> None:
        now = int(time.time())
        with self.conn:
            self.conn.executemany(
                """
                INSERT INTO reply_queue (
                    oid, type, root_rpid, priority, done, updated_at
                ) VALUES (?, ?, ?, ?, 0, ?)
                ON CONFLICT(oid, type, root_rpid) DO UPDATE SET
                    priority=excluded.priority
                """,
                [(oid, type, rpid, priority, now) for rpid, priority, _ in items],
            )

    def pending_reply_roots(self, oid: int, type: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT root_rpid, priority, fetched_pages, fetched_count
            FROM reply_queue
            WHERE oid=? AND type=? AND done=0
            ORDER BY priority DESC, root_rpid
            """,
            (oid, type),
        ).fetchall()

    def update_reply_progress(
        self, oid: int, type: int, root_rpid: int, pages: int, count: int
    ) -> None:
        self.conn.execute(
            """
            UPDATE reply_queue SET
                fetched_pages=?, fetched_count=?, updated_at=?
            WHERE oid=? AND type=? AND root_rpid=?
            """,
            (pages, count, int(time.time()), oid, type, root_rpid),
        )
        self.conn.commit()

    def mark_reply_root_done(self, oid: int, type: int, root_rpid: int) -> None:
        self.conn.execute(
            """
            UPDATE reply_queue SET done=1, updated_at=?
            WHERE oid=? AND type=? AND root_rpid=?
            """,
            (int(time.time()), oid, type, root_rpid),
        )
        self.conn.commit()

    # ------------------------------------------------------------------
    # classification
    # ------------------------------------------------------------------
    def pending_classification_items(
        self,
        oid: int,
        type: int,
        *,
        limit: int = 0,
        order: str = "likes",
        force: bool = False,
    ) -> list[sqlite3.Row]:
        order_sql = {
            "likes": "c.like_count DESC, c.rpid",
            "time": "c.ctime DESC, c.rpid",
            "random": "RANDOM()",
        }.get(order, "c.like_count DESC, c.rpid")

        where = [
            "c.oid=?",
            "c.type=?",
            "c.deleted_at IS NULL",
            "length(trim(coalesce(c.message,''))) > 0",
            "NOT EXISTS (SELECT 1 FROM corrections corr WHERE corr.rpid=c.rpid)",
        ]
        if not force:
            where.append(
                "NOT EXISTS (SELECT 1 FROM classifications cl "
                "WHERE cl.rpid=c.rpid AND cl.content_hash=c.content_hash)"
            )

        sql = f"""
            SELECT c.rpid, c.message, c.content_hash, c.like_count, c.ctime,
                   c.root, c.parent,
                   p.message AS parent_message,
                   r.message AS root_message
            FROM comments c
            LEFT JOIN comments p ON p.rpid=c.parent
            LEFT JOIN comments r ON r.rpid=c.root
            WHERE {' AND '.join(where)}
            ORDER BY {order_sql}
            LIMIT ?
            """
        limit_n = limit if limit and limit > 0 else -1
        return self.conn.execute(sql, (oid, type, limit_n)).fetchall()

    def save_classifications(self, results: Sequence[Any]) -> int:
        now = int(time.time())
        rows = []
        for result in results:
            rows.append(
                {
                    "rpid": int(result.rpid),
                    "content_hash": str(result.content_hash),
                    "model": str(result.model),
                    "prompt_ver": str(result.prompt_ver),
                    "stance": str(result.stance),
                    "sentiment": int(result.sentiment),
                    "intensity": int(result.intensity),
                    "flags_json": json.dumps(
                        result.flags or [], ensure_ascii=False
                    ),
                    "confidence": float(result.confidence),
                    "reason": str(result.reason),
                    "raw_json": json.dumps(result.raw, ensure_ascii=False)
                    if result.raw
                    else None,
                    "created_at": now,
                }
            )
        if not rows:
            return 0
        with self.conn:
            self.conn.executemany(
                """
                INSERT INTO classifications (
                    rpid, content_hash, model, prompt_ver, stance, sentiment,
                    intensity, flags_json, confidence, reason, raw_json, created_at
                ) VALUES (
                    :rpid, :content_hash, :model, :prompt_ver, :stance, :sentiment,
                    :intensity, :flags_json, :confidence, :reason, :raw_json, :created_at
                )
                ON CONFLICT(rpid, content_hash, model, prompt_ver) DO UPDATE SET
                    stance=excluded.stance,
                    sentiment=excluded.sentiment,
                    intensity=excluded.intensity,
                    flags_json=excluded.flags_json,
                    confidence=excluded.confidence,
                    reason=excluded.reason,
                    raw_json=excluded.raw_json,
                    created_at=excluded.created_at
                """,
                rows,
            )
        return len(rows)

    def classification_map(self, oid: int, type: int) -> dict[int, dict[str, Any]]:
        """Latest classification per comment; human corrections override."""
        result: dict[int, dict[str, Any]] = {}
        rows = self.conn.execute(
            """
            SELECT cl.*
            FROM classifications cl
            JOIN comments c ON c.rpid=cl.rpid AND c.content_hash=cl.content_hash
            WHERE c.oid=? AND c.type=?
            ORDER BY cl.created_at ASC, cl.rowid ASC
            """,
            (oid, type),
        ).fetchall()
        for row in rows:
            try:
                flags = json.loads(row["flags_json"] or "[]")
            except json.JSONDecodeError:
                flags = []
            result[int(row["rpid"])] = {
                "stance": str(row["stance"] or "unclear"),
                "sentiment": int(row["sentiment"] or 0),
                "intensity": int(row["intensity"] or 0),
                "flags": flags,
                "confidence": float(row["confidence"] or 0.0),
                "reason": str(row["reason"] or ""),
                "model": str(row["model"] or ""),
                "prompt_ver": str(row["prompt_ver"] or ""),
                "corrected": False,
                "created_at": int(row["created_at"] or 0),
            }

        corrections = self.conn.execute(
            """
            SELECT corr.*
            FROM corrections corr
            JOIN comments c ON c.rpid=corr.rpid
            WHERE c.oid=? AND c.type=?
            """,
            (oid, type),
        ).fetchall()
        for row in corrections:
            rpid = int(row["rpid"])
            base = result.get(
                rpid,
                {
                    "stance": "unclear",
                    "sentiment": 0,
                    "intensity": 0,
                    "flags": [],
                    "confidence": 1.0,
                    "reason": "",
                    "model": "human",
                    "prompt_ver": "manual",
                    "corrected": False,
                    "created_at": 0,
                },
            )
            if row["stance"]:
                base["stance"] = str(row["stance"])
            if row["sentiment"] is not None:
                base["sentiment"] = int(row["sentiment"])
            base["confidence"] = 1.0
            base["corrected"] = True
            base["reason"] = str(row["note"] or "人工修正")
            result[rpid] = base
        return result

    def set_correction(
        self,
        rpid: int,
        stance: str,
        *,
        sentiment: int | None = None,
        note: str | None = None,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO corrections (rpid, stance, sentiment, note, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(rpid) DO UPDATE SET
                stance=excluded.stance,
                sentiment=excluded.sentiment,
                note=excluded.note,
                created_at=excluded.created_at
            """,
            (rpid, stance, sentiment, note, int(time.time())),
        )
        self.conn.commit()

    def clear_correction(self, rpid: int) -> None:
        self.conn.execute("DELETE FROM corrections WHERE rpid=?", (rpid,))
        self.conn.commit()
