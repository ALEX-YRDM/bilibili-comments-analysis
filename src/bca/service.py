"""Reusable operations for the web UI and future commands."""

from __future__ import annotations

import importlib.util
import os
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from bca.analyze.stance import (
    MockProvider,
    OpenAICompatProvider,
    TargetContext,
    estimate_classification,
    run_classification,
)
from bca.analyze.stats import build_report
from bca.bili.client import BiliClient
from bca.bili.resolve import resolve_target
from bca.config import ClientConfig, env_cookie
from bca.crawl.crawler import CrawlConfig, Crawler
from bca.report.builder import render_report
from bca.store.db import Store

ProgressCb = Callable[[float | None, str], None]
REPORT_DIR = Path("out/ui")


def _progress(cb: ProgressCb | None, value: float | None, message: str) -> None:
    if cb:
        cb(value, message)


async def fetch_target(
    db_path: str | Path,
    url: str,
    *,
    limit: int = 2000,
    mode: str = "hot",
    with_replies: bool = False,
    reply_cap: int = 100,
    reply_limit: int = 2000,
    rate: float = 1.0,
    on_progress: ProgressCb | None = None,
) -> dict[str, Any]:
    """Resolve, crawl and upsert one target. Used by the UI."""
    store = Store(db_path)
    try:
        async with BiliClient(
            ClientConfig(cookie=env_cookie(), rate=max(0.1, rate))
        ) as client:
            _progress(on_progress, 0.02, "解析目标")
            target = await resolve_target(client, url)
            store.upsert_target(target.to_row(int(time.time())))

            def progress(phase: str, done: int, total: int | None) -> None:
                if phase == "roots":
                    fraction = (done / total) if total else 0.0
                    _progress(
                        on_progress,
                        0.05 + 0.63 * min(fraction, 1.0),
                        f"根评论 {done}/{total or '?'}",
                    )
                else:
                    fraction = (done / total) if total else 0.0
                    _progress(
                        on_progress,
                        0.70 + 0.25 * min(fraction, 1.0),
                        f"子评论 {done}/{total or '?'}",
                    )

            crawler = Crawler(
                client,
                store,
                target,
                CrawlConfig(
                    mode=mode,
                    limit=None if limit == 0 else limit,
                    with_replies=with_replies,
                    reply_cap=reply_cap,
                    reply_limit=reply_limit if with_replies else 0,
                ),
                on_progress=progress,
            )
            stats = await crawler.run()
            counts = store.counts(target.oid, target.type)
            _progress(on_progress, 1.0, "抓取完成")
            return {
                "oid": target.oid,
                "type": target.type,
                "title": target.title,
                "author_name": target.author_name,
                "url": target.url,
                "stats": stats.to_dict(),
                "stored": counts,
            }
    finally:
        store.close()


async def classify_target(
    db_path: str | Path,
    oid: int,
    type: int,
    *,
    provider: str = "deepseek",
    limit: int = 0,
    order: str = "likes",
    force: bool = False,
    dry_run: bool = False,
    on_progress: ProgressCb | None = None,
) -> dict[str, Any]:
    """Classify a target; dry_run only estimates tokens/cost."""
    store = Store(db_path)
    try:
        target = store.get_target(oid, type)
        if target is None:
            raise ValueError(f"数据库里没有目标 {type}:{oid}，请先抓取")

        if dry_run:
            rows = store.pending_classification_items(
                oid, type, limit=limit, order=order, force=force
            )
            estimate = estimate_classification(rows, batch_size=25)
            _progress(on_progress, 1.0, "估算完成")
            return {
                "oid": oid,
                "type": type,
                "dry_run": True,
                "estimate": estimate,
            }

        if provider == "mock":
            impl: Any = MockProvider()
        elif provider == "deepseek":
            key = os.getenv("DEEPSEEK_API_KEY")
            if not key:
                raise ValueError("未配置 DEEPSEEK_API_KEY；可改用 mock 或 ollama")
            impl = OpenAICompatProvider(
                api_key=key,
                base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
                model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
            )
        elif provider == "ollama":
            impl = OpenAICompatProvider(
                api_key="ollama",
                base_url="http://localhost:11434/v1",
                model=os.getenv("OLLAMA_MODEL", "qwen3:8b"),
                json_mode=False,
            )
        else:
            raise ValueError("provider 只能是 deepseek / mock / ollama")

        context = TargetContext.from_row(target)

        def progress(done: int, total: int) -> None:
            fraction = (done / total) if total else 0.0
            _progress(
                on_progress,
                0.05 + 0.90 * min(fraction, 1.0),
                f"已分类 {done}/{total}",
            )

        stats = await run_classification(
            store,
            oid,
            type,
            context,
            impl,
            batch_size=25,
            concurrency=4,
            limit=limit,
            order=order,
            force=force,
            on_progress=progress,
        )
        _progress(on_progress, 1.0, "分类完成")
        return {"oid": oid, "type": type, "stats": stats.to_dict()}
    finally:
        store.close()


def make_report(
    db_path: str | Path,
    oid: int,
    type: int,
    *,
    title: str | None = None,
    anonymize: bool = False,
    png: bool = False,
    pdf: bool = False,
    on_progress: ProgressCb | None = None,
) -> dict[str, Any]:
    """Build HTML and optionally export PNG/PDF. Runs in a worker thread."""
    _progress(on_progress, 0.10, "读取评论并统计")
    store = Store(db_path)
    try:
        report = build_report(store, oid, type, anonymize=anonymize, title=title)
    finally:
        store.close()

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stem = f"{type}-{oid}-{uuid.uuid4().hex[:8]}"
    html_path = REPORT_DIR / f"{stem}.html"
    _progress(on_progress, 0.45, "生成 HTML")
    render_report(report, html_path)

    warnings: list[str] = []
    png_path: Path | None = None
    pdf_path: Path | None = None

    if png:
        _progress(on_progress, 0.70, "导出 PNG")
        try:
            from bca.export import export_png

            png_path = html_path.with_suffix(".png")
            export_png(html_path, png_path)
        except Exception as exc:  # noqa: BLE001 - optional browser dependency
            warnings.append(f"PNG 导出失败：{exc}")

    if pdf:
        _progress(on_progress, 0.85, "导出 PDF")
        try:
            from bca.export import export_pdf

            pdf_path = html_path.with_suffix(".pdf")
            export_pdf(html_path, pdf_path)
        except Exception as exc:  # noqa: BLE001 - optional browser dependency
            warnings.append(f"PDF 导出失败：{exc}")

    _progress(on_progress, 1.0, "报告完成")
    return {
        "oid": oid,
        "type": type,
        "title": report["title"],
        "html": f"/reports/{html_path.name}",
        "png": f"/reports/{png_path.name}" if png_path else None,
        "pdf": f"/reports/{pdf_path.name}" if pdf_path else None,
        "warnings": warnings,
    }


def list_targets(db_path: str | Path) -> list[dict[str, Any]]:
    store = Store(db_path)
    try:
        rows = store.list_targets()
        return [
            {
                "oid": int(row["oid"]),
                "type": int(row["type"]),
                "title": str(row["title"] or ""),
                "author_name": str(row["author_name"] or ""),
                "url": str(row["url"] or ""),
                "root_count": int(row["root_count"] or 0),
                "reply_count": int(row["reply_count"] or 0),
                "last_updated_at": int(row["last_updated_at"] or 0),
            }
            for row in rows
        ]
    finally:
        store.close()


def target_detail(db_path: str | Path, oid: int, type: int) -> dict[str, Any]:
    store = Store(db_path)
    try:
        row = store.get_target(oid, type)
        if row is None:
            raise ValueError(f"数据库里没有目标 {type}:{oid}")
        counts = store.counts(oid, type)
        classifications = store.classification_map(oid, type)
        run = store.latest_run(oid, type)
        latest_run = None
        if run is not None:
            latest_run = {
                "mode": run["mode"],
                "complete": bool(run["complete"]),
                "status": run["status"],
                "started_at": int(run["started_at"] or 0),
                "finished_at": int(run["finished_at"] or 0),
            }
        return {
            "oid": oid,
            "type": type,
            "title": str(row["title"] or ""),
            "author_name": str(row["author_name"] or ""),
            "url": str(row["url"] or ""),
            "content": str(row["content"] or ""),
            "root_count": counts["roots"],
            "reply_count": counts["replies"],
            "total_count": counts["total"],
            "classified": len(classifications),
            "latest_run": latest_run,
        }
    finally:
        store.close()


def config_status(db_path: str | Path) -> dict[str, Any]:
    return {
        "db_path": str(db_path),
        "has_cookie": bool(env_cookie()),
        "has_llm_key": bool(
            os.getenv("DEEPSEEK_API_KEY") or os.getenv("OPENAI_API_KEY")
        ),
        "has_playwright": bool(importlib.util.find_spec("playwright")),
    }
