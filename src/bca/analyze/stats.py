from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from bca.analyze.location import classify_location
from bca.analyze.words import AT_RE, URL_RE, word_stats
from bca.store.db import Store

try:
    TZ = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:  # pragma: no cover - platform without tzdata
    TZ = timezone(timedelta(hours=8))

_PUNCT_RE = re.compile(r"[\s，。！？、,.!?~…:：;；\"'“”‘’()（）\[\]【】<>《》]+")


def _mid(row: sqlite3.Row) -> int:
    try:
        return int(row["mid"] or 0)
    except (TypeError, ValueError):
        return 0


def _message(row: sqlite3.Row) -> str:
    return str(row["message"] or "")


def _truncate(text: str, limit: int = 220) -> str:
    text = " ".join((text or "").split())
    return text[:limit] + ("…" if len(text) > limit else "")


def _mask_name(row: sqlite3.Row, anonymize: bool) -> str:
    name = str(row["uname"] or "匿名用户")
    if not anonymize:
        return name
    digest = hashlib.sha1(
        f"{row['mid']}:{row['uname']}".encode()
    ).hexdigest()[:6]
    return f"用户{digest}"


def _fmt_ts(ts: int | None) -> str:
    if not ts:
        return "未知"
    return datetime.fromtimestamp(int(ts), TZ).strftime("%Y-%m-%d %H:%M")


def _brief(
    row: sqlite3.Row, anonymize: bool, cls: dict[str, Any] | None = None
) -> dict[str, Any]:
    data = {
        "rpid": int(row["rpid"]),
        "uname": _mask_name(row, anonymize),
        "message": _truncate(_message(row), 220),
        "like": int(row["like_count"] or 0),
        "replies": int(max(row["reply_count"] or 0, row["reply_count_total"] or 0)),
        "ctime": int(row["ctime"] or 0),
        "ctime_label": _fmt_ts(row["ctime"]),
        "location": str(row["location_norm"] or "未知"),
        "level": row["level"],
        "depth": int(row["depth"] or 1),
    }
    if cls:
        data.update(
            {
                "stance": str(cls.get("stance") or "unclear"),
                "sentiment": int(cls.get("sentiment") or 0),
                "confidence": float(cls.get("confidence") or 0.0),
                "reason": str(cls.get("reason") or ""),
                "corrected": bool(cls.get("corrected")),
            }
        )
    return data


def _location_stats(comments: list[sqlite3.Row]) -> dict[str, Any]:
    province_comments: Counter[str] = Counter()
    province_users: dict[str, set[int]] = defaultdict(set)
    province_map_names: dict[str, str] = {}
    country_comments: Counter[str] = Counter()
    country_users: dict[str, set[int]] = defaultdict(set)
    country_map_names: dict[str, str] = {}
    unknown = 0
    china_unmapped = 0

    for row in comments:
        info = classify_location(row["location_norm"])
        if info is None:
            unknown += 1
            continue
        kind, zh_name, map_name = info
        mid = _mid(row)
        if kind == "province":
            province_comments[zh_name] += 1
            province_map_names[zh_name] = map_name or zh_name
            if mid:
                province_users[zh_name].add(mid)
        elif kind == "china_unknown":
            china_unmapped += 1
        else:
            country_comments[zh_name] += 1
            country_map_names[zh_name] = map_name or zh_name
            if mid:
                country_users[zh_name].add(mid)

    total = len(comments)
    located = total - unknown
    overseas = sum(country_comments.values())

    china_map = [
        {
            "name": province_map_names.get(name, name),
            "value": count,
            "label": name,
            "users": len(province_users[name]),
        }
        for name, count in province_comments.items()
    ]
    world_map = [
        {
            "name": country_map_names.get(name, name),
            "value": count,
            "label": name,
            "users": len(country_users[name]),
        }
        for name, count in country_comments.items()
    ]

    top_provinces = [
        {
            "name": name,
            "comments": count,
            "users": len(province_users[name]),
            "share": round(count / located, 4) if located else 0,
        }
        for name, count in province_comments.most_common(20)
    ]
    top_countries = [
        {
            "name": name,
            "comments": count,
            "users": len(country_users[name]),
            "share": round(count / located, 4) if located else 0,
        }
        for name, count in country_comments.most_common(20)
    ]

    return {
        "total": total,
        "located": located,
        "unknown": unknown,
        "china_unmapped": china_unmapped,
        "overseas": overseas,
        "coverage": round(located / total, 4) if total else 0,
        "overseas_ratio": round(overseas / located, 4) if located else 0,
        "china_map": china_map,
        "world_map": world_map,
        "top_provinces": top_provinces,
        "top_countries": top_countries,
        "has_location": located > 0,
    }


def _user_stats(comments: list[sqlite3.Row]) -> dict[str, Any]:
    level_counts: Counter[int] = Counter()
    sex_counts: Counter[str] = Counter()
    vip_comments = 0
    vip_users: set[int] = set()
    official_comments = 0
    official_top: Counter[str] = Counter()
    medal_comments: Counter[str] = Counter()
    medal_users: dict[str, set[int]] = defaultdict(set)
    following_up = 0
    up_liked = 0
    up_replied = 0

    for row in comments:
        level = row["level"]
        level_counts[int(level) if level is not None else -1] += 1
        sex_counts[str(row["sex"] or "未知")] += 1

        mid = _mid(row)
        is_vip = int(row["vip_status"] or 0) == 1 or int(row["vip_type"] or 0) > 0
        if is_vip:
            vip_comments += 1
            if mid:
                vip_users.add(mid)

        official_type = row["official_type"]
        if official_type is not None and int(official_type) in (0, 1):
            official_comments += 1
            official_top[str(row["official_desc"] or "认证用户")] += 1

        medal = str(row["medal_name"] or "")
        if medal:
            medal_comments[medal] += 1
            if mid:
                medal_users[medal].add(mid)

        following_up += 1 if row["following_up"] else 0
        up_liked += 1 if row["up_liked"] else 0
        up_replied += 1 if row["up_replied"] else 0

    total = len(comments)
    levels = []
    for level in range(6, -1, -1):
        levels.append(
            {
                "level": f"L{level}",
                "count": level_counts.get(level, 0),
                "share": round(level_counts.get(level, 0) / total, 4) if total else 0,
            }
        )
    if level_counts.get(-1):
        levels.append(
            {
                "level": "未知",
                "count": level_counts[-1],
                "share": round(level_counts[-1] / total, 4) if total else 0,
            }
        )

    medal_top = [
        {"name": name, "users": len(medal_users[name]), "comments": count}
        for name, count in medal_comments.most_common(50)
    ]
    medal_top.sort(key=lambda x: (x["users"], x["comments"]), reverse=True)
    medal_top = medal_top[:15]

    return {
        "levels": levels,
        "sex": [
            {"name": name, "count": count, "share": round(count / total, 4)}
            for name, count in sex_counts.most_common()
        ],
        "vip_comments": vip_comments,
        "vip_users": len(vip_users),
        "vip_ratio": round(vip_comments / total, 4) if total else 0,
        "official_comments": official_comments,
        "official_ratio": round(official_comments / total, 4) if total else 0,
        "official_top": [
            {"name": name, "count": count}
            for name, count in official_top.most_common(10)
        ],
        "medal_top": medal_top,
        "medal_comments": sum(
            1 for row in comments if str(row["medal_name"] or "")
        ),
        "medal_ratio": round(
            sum(1 for row in comments if str(row["medal_name"] or "")) / total, 4
        )
        if total
        else 0,
        "following_up": following_up,
        "following_up_ratio": round(following_up / total, 4) if total else 0,
        "up_liked": up_liked,
        "up_replied": up_replied,
    }


def _stance_stats(
    comments: list[sqlite3.Row], cls_map: dict[int, dict[str, Any]]
) -> dict[str, Any]:
    canonical = {"support", "oppose", "neutral", "off_topic", "unclear"}
    counts: Counter[str] = Counter()
    flags: Counter[str] = Counter()
    model_counts: Counter[str] = Counter()
    prompt_counts: Counter[str] = Counter()
    sentiments: list[int] = []
    intensities: list[int] = []
    confidences: list[float] = []
    corrected = 0
    provinces: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "support": 0,
            "oppose": 0,
            "neutral": 0,
            "grey": 0,
            "total": 0,
        }
    )
    province_names: dict[str, str] = {}

    for row in comments:
        cls = cls_map.get(int(row["rpid"]))
        if not cls:
            continue
        stance = str(cls.get("stance") or "unclear")
        if stance not in canonical:
            stance = "unclear"
        counts[stance] += 1
        for flag in cls.get("flags") or []:
            flags[str(flag)] += 1
        model_counts[str(cls.get("model") or "")] += 1
        prompt_counts[str(cls.get("prompt_ver") or "")] += 1
        sentiments.append(int(cls.get("sentiment") or 0))
        intensities.append(int(cls.get("intensity") or 0))
        confidences.append(float(cls.get("confidence") or 0.0))
        if cls.get("corrected"):
            corrected += 1

        info = classify_location(row["location_norm"])
        if info and info[0] == "province":
            short, map_name = info[1], info[2] or info[1]
            province_names[short] = map_name
            bucket = provinces[short]
            bucket["total"] += 1
            if stance == "support":
                bucket["support"] += 1
            elif stance == "oppose":
                bucket["oppose"] += 1
            elif stance == "neutral":
                bucket["neutral"] += 1
            else:
                bucket["grey"] += 1

    classified = sum(counts.values())
    white = counts.get("support", 0)
    black = counts.get("oppose", 0)
    grey = (
        counts.get("neutral", 0)
        + counts.get("off_topic", 0)
        + counts.get("unclear", 0)
    )
    polar_denom = white + black

    by_province: list[dict[str, Any]] = []
    for name, bucket in provinces.items():
        total = int(bucket["total"])
        if total <= 0:
            continue
        support = int(bucket["support"])
        oppose = int(bucket["oppose"])
        by_province.append(
            {
                "name": province_names.get(name, name),
                "label": name,
                "support": support,
                "oppose": oppose,
                "neutral": int(bucket["neutral"]),
                "grey": int(bucket["grey"]),
                "total": total,
                "net": round((support - oppose) / total, 4),
                "white_share": round(support / total, 4),
                "black_share": round(oppose / total, 4),
            }
        )
    by_province.sort(key=lambda item: item["total"], reverse=True)

    return {
        "has_data": classified > 0,
        "classified": classified,
        "coverage": round(classified / len(comments), 4) if comments else 0,
        "counts": {key: counts.get(key, 0) for key in canonical},
        "white": white,
        "black": black,
        "grey": grey,
        "white_ratio": round(white / classified, 4) if classified else 0,
        "black_ratio": round(black / classified, 4) if classified else 0,
        "grey_ratio": round(grey / classified, 4) if classified else 0,
        "polarization": round(abs(white - black) / polar_denom, 4)
        if polar_denom
        else 0,
        "controversy": round(min(white, black) / polar_denom, 4)
        if polar_denom
        else 0,
        "mean_sentiment": round(sum(sentiments) / len(sentiments), 2)
        if sentiments
        else 0,
        "mean_intensity": round(sum(intensities) / len(intensities), 2)
        if intensities
        else 0,
        "mean_confidence": round(sum(confidences) / len(confidences), 2)
        if confidences
        else 0,
        "corrected": corrected,
        "flags_top": [
            {"name": name, "count": count} for name, count in flags.most_common(12)
        ],
        "by_province": by_province,
        "models": dict(model_counts),
        "prompt_vers": dict(prompt_counts),
    }


def _timeline(
    comments: list[sqlite3.Row], cls_map: dict[int, dict[str, Any]] | None = None
) -> dict[str, Any]:
    ctimes = [int(row["ctime"]) for row in comments if row["ctime"]]
    if not ctimes:
        return {"bucket": "none", "points": [], "first": 0, "last": 0, "peaks": []}

    first, last = min(ctimes), max(ctimes)
    span = last - first
    bucket = "hour" if span <= 3 * 86400 else "day"
    step = 3600 if bucket == "hour" else 86400

    def bucket_start(ts: int) -> datetime:
        dt = datetime.fromtimestamp(ts, TZ)
        if bucket == "hour":
            return dt.replace(minute=0, second=0, microsecond=0)
        return dt.replace(hour=0, minute=0, second=0, microsecond=0)

    counts: Counter[int] = Counter()
    root_counts: Counter[int] = Counter()
    reply_counts: Counter[int] = Counter()
    stance_counts: dict[int, Counter[str]] = defaultdict(Counter)
    for row in comments:
        ts = int(row["ctime"] or 0)
        if not ts:
            continue
        key = int(bucket_start(ts).timestamp())
        counts[key] += 1
        if int(row["root"] or 0) == 0:
            root_counts[key] += 1
        else:
            reply_counts[key] += 1

        if cls_map:
            cls = cls_map.get(int(row["rpid"]))
            if cls:
                stance = str(cls.get("stance") or "unclear")
                if stance == "support":
                    stance_counts[key]["support"] += 1
                elif stance == "oppose":
                    stance_counts[key]["oppose"] += 1
                elif stance == "neutral":
                    stance_counts[key]["neutral"] += 1
                else:
                    stance_counts[key]["grey"] += 1

    start = int(bucket_start(first).timestamp())
    end = int(bucket_start(last).timestamp())
    points: list[dict[str, Any]] = []
    cursor = start
    guard = 0
    while cursor <= end and guard < 3000:
        dt = datetime.fromtimestamp(cursor, TZ)
        label = dt.strftime("%m-%d %H:%M" if bucket == "hour" else "%m-%d")
        points.append(
            {
                "t": cursor,
                "label": label,
                "full": dt.strftime("%Y-%m-%d %H:%M"),
                "roots": root_counts.get(cursor, 0),
                "replies": reply_counts.get(cursor, 0),
                "total": counts.get(cursor, 0),
                "support": stance_counts[cursor].get("support", 0),
                "oppose": stance_counts[cursor].get("oppose", 0),
                "neutral": stance_counts[cursor].get("neutral", 0),
                "grey": stance_counts[cursor].get("grey", 0),
                "classified": sum(stance_counts[cursor].values()),
            }
        )
        cursor += step
        guard += 1

    peaks = sorted(points, key=lambda p: p["total"], reverse=True)[:3]
    return {
        "bucket": bucket,
        "points": points,
        "first": first,
        "last": last,
        "peaks": peaks,
    }


def _depth_stats(comments: list[sqlite3.Row]) -> dict[str, Any]:
    counts: Counter[int] = Counter()
    for row in comments:
        depth = max(1, min(5, int(row["depth"] or 1)))
        counts[depth] += 1
    labels = {1: "1 层（根）", 2: "2 层", 3: "3 层", 4: "4 层", 5: "5+ 层"}
    total = len(comments)
    items = [
        {
            "depth": depth,
            "label": labels[depth],
            "count": counts.get(depth, 0),
            "share": round(counts.get(depth, 0) / total, 4) if total else 0,
        }
        for depth in range(1, 6)
    ]
    return {"items": items, "max_depth": max(counts) if counts else 0}


def _duplicate_stats(comments: list[sqlite3.Row]) -> dict[str, Any]:
    counter: Counter[str] = Counter()
    samples: dict[str, str] = {}
    users: dict[str, set[int]] = defaultdict(set)

    for row in comments:
        message = _message(row)
        key = URL_RE.sub("", message)
        key = AT_RE.sub("", key)
        key = _PUNCT_RE.sub("", key).lower()
        if not key:
            continue
        counter[key] += 1
        samples.setdefault(key, message)
        mid = _mid(row)
        if mid:
            users[key].add(mid)

    repeated = [(key, count) for key, count in counter.items() if count >= 2]
    repeated.sort(key=lambda x: x[1], reverse=True)
    top = [
        {
            "text": _truncate(samples[key], 100),
            "count": count,
            "users": len(users[key]),
        }
        for key, count in repeated[:10]
    ]
    duplicate_comments = sum(count for _, count in repeated)
    return {
        "top": top,
        "duplicate_comments": duplicate_comments,
        "duplicate_ratio": round(duplicate_comments / len(comments), 4)
        if comments
        else 0,
        "unique_repeated": len(repeated),
    }


def build_report(
    store: Store,
    oid: int,
    type: int,
    *,
    anonymize: bool = False,
    title: str | None = None,
) -> dict[str, Any]:
    target = store.get_target(oid, type)
    if target is None:
        raise ValueError(f"数据库里没有目标 {type}:{oid}，请先运行 bca fetch")

    comments = store.all_comments(oid, type)
    if not comments:
        raise ValueError(f"目标 {type}:{oid} 没有评论数据")

    cls_map = store.classification_map(oid, type)
    run = store.latest_run(oid, type)
    run_info: dict[str, Any] = {}
    if run is not None:
        try:
            stats_json = json.loads(run["stats_json"] or "{}")
        except json.JSONDecodeError:
            stats_json = {}
        run_info = {
            "mode": run["mode"],
            "limit_n": run["limit_n"],
            "complete": bool(run["complete"]),
            "status": run["status"],
            "started_at": run["started_at"],
            "finished_at": run["finished_at"],
            "stats": stats_json,
        }

    total = len(comments)
    roots = sum(1 for row in comments if int(row["root"] or 0) == 0)
    replies = total - roots
    mids = {_mid(row) for row in comments if _mid(row)}
    ctimes = [int(row["ctime"]) for row in comments if row["ctime"]]
    first_ctime = min(ctimes) if ctimes else 0
    last_ctime = max(ctimes) if ctimes else 0
    lengths = [len(_message(row)) for row in comments]

    location = _location_stats(comments)
    users = _user_stats(comments)
    stance = _stance_stats(comments, cls_map)
    timeline = _timeline(comments, cls_map)
    depth = _depth_stats(comments)
    words = word_stats([_message(row) for row in comments], top_n=100)
    duplicates = _duplicate_stats(comments)

    overview = {
        "total": total,
        "roots": roots,
        "replies": replies,
        "reply_ratio": round(replies / total, 4) if total else 0,
        "unique_users": len(mids),
        "anonymous_comments": sum(1 for row in comments if not _mid(row)),
        "total_likes": sum(int(row["like_count"] or 0) for row in comments),
        "max_depth": depth["max_depth"],
        "avg_length": round(sum(lengths) / total, 1) if total else 0,
        "first_ctime": first_ctime,
        "last_ctime": last_ctime,
        "first_label": _fmt_ts(first_ctime),
        "last_label": _fmt_ts(last_ctime),
        "deleted": sum(1 for row in comments if row["deleted_at"]),
        "classified": stance["classified"],
        "classification_coverage": stance["coverage"],
        "location_coverage": location["coverage"],
    }

    top_liked_rows = sorted(
        comments, key=lambda row: int(row["like_count"] or 0), reverse=True
    )[:10]
    top_replied_rows = sorted(
        comments,
        key=lambda row: max(
            int(row["reply_count"] or 0), int(row["reply_count_total"] or 0)
        ),
        reverse=True,
    )[:10]

    def _top_by_stance(stance_value: str, limit: int = 5) -> list[dict[str, Any]]:
        rows = [
            row
            for row in comments
            if (cls_map.get(int(row["rpid"])) or {}).get("stance") == stance_value
        ]
        rows.sort(key=lambda row: int(row["like_count"] or 0), reverse=True)
        return [
            _brief(row, anonymize, cls_map.get(int(row["rpid"])))
            for row in rows[:limit]
        ]

    stance_payload = dict(stance)
    stance_payload["top_support"] = _top_by_stance("support")
    stance_payload["top_oppose"] = _top_by_stance("oppose")
    stance_payload["map_points"] = [
        item for item in stance["by_province"] if int(item["total"]) >= 5
    ]
    stance_payload["timeline_has_data"] = any(
        int(point.get("classified") or 0) for point in timeline["points"]
    )

    content = str(target["content"] or "")
    notes = [
        {
            "title": "样本范围",
            "body": (
                f"本次分析基于 {total} 条评论（根评论 {roots} 条、子评论 {replies} 条），"
                f"抓取模式为 {run_info.get('mode', '未知')}，"
                f"抓取时间 {_fmt_ts(run_info.get('finished_at'))}。"
            ),
        },
        {
            "title": "采样偏差",
            "body": (
                "热榜模式偏向高赞、可见和有争议的评论；最新模式偏向近期评论。"
                "评论者也不是全体观众，报告描述的是“愿意发言的人”，不是观众总体。"
            ),
        },
        {
            "title": "IP 属地",
            "body": (
                "B 站只对 2022-07-25 之后、且抓取时已登录的评论返回 IP 属地；"
                "属地是省级/国家级，不是精确 IP，也不能代表用户长期所在地。"
                f"当前有 {location['located']} / {total} 条评论带属地。"
            ),
        },
        {
            "title": "不可见评论",
            "body": (
                "已删除、被折叠或被阿瓦隆隐藏的评论不在接口返回中，"
                "因此“疑似删除”只能在完整时间序抓取后做概率判断。"
            ),
        },
        {
            "title": "地图数据",
            "body": (
                "中国/世界边界来自公开 GeoJSON，仅用于数据展示；"
                "颜色表示评论条数或去重人数，不代表政治立场。"
                "若要公开发布，请使用带审图号的标准地图。"
            ),
        },
    ]

    if stance["has_data"]:
        models = "、".join(sorted(stance["models"])) or "未知模型"
        if "mock" in stance["models"]:
            ai_body = (
                f"本报告中的黑白灰来自 mock 关键词规则（{stance['classified']} 条），"
                "仅用于演示流程，不代表真实 LLM 判断。"
            )
        else:
            ai_body = (
                f"黑白灰由 {models} 标注，覆盖 {stance['classified']} / {total} 条；"
                "LLM 存在误差，低置信度评论请结合原文判断。"
                "可用 `bca correct <rpid> --stance ...` 人工修正，报告会优先使用修正。"
            )
        notes.insert(
            2,
            {
                "title": "AI 立场标注",
                "body": ai_body,
            },
        )

    report = {
        "generated_at": int(datetime.now(tz=TZ).timestamp()),
        "generated_label": datetime.now(tz=TZ).strftime("%Y-%m-%d %H:%M"),
        "title": title or str(target["title"] or f"{type}:{oid}"),
        "target": {
            "oid": oid,
            "type": type,
            "title": str(target["title"] or ""),
            "author_name": str(target["author_name"] or ""),
            "author_mid": int(target["author_mid"] or 0),
            "url": str(target["url"] or ""),
            "content_excerpt": _truncate(content, 600),
            "first_seen_at": target["first_seen_at"],
            "last_updated_at": target["last_updated_at"],
        },
        "anonymize": anonymize,
        "run": run_info,
        "overview": overview,
        "location": location,
        "words": words,
        "users": users,
        "stance": stance_payload,
        "timeline": timeline,
        "depth": depth,
        "duplicates": duplicates,
        "top_liked": [
            _brief(row, anonymize, cls_map.get(int(row["rpid"])))
            for row in top_liked_rows
        ],
        "top_replied": [
            _brief(row, anonymize, cls_map.get(int(row["rpid"])))
            for row in top_replied_rows
        ],
        "notes": notes,
    }
    return report
