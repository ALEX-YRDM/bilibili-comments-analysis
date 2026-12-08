from __future__ import annotations

import asyncio
import json
import os
import re
import time
import webbrowser
from datetime import datetime
from pathlib import Path

import typer
from rich.console import Console
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table

from bca.bili.client import BiliClient, BiliError, BiliRiskControlError
from bca.bili.resolve import ResolveError, Target, resolve_target
from bca.config import ClientConfig, default_db_path, env_cookie
from bca.crawl.crawler import CrawlConfig, Crawler, CrawlStats
from bca.store.db import Store

app = typer.Typer(
    add_completion=False,
    help="b站评论区成分分析器：视频/动态评论区成分分析。",
    no_args_is_help=True,
)
console = Console()
err_console = Console(stderr=True)


def _fmt_ts(ts: int | None) -> str:
    if not ts:
        return "-"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _parse_duration(value: str) -> float:
    text = (value or "").strip().lower()
    if not text:
        return 0.0
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([smhd]?)", text)
    if not match:
        raise ValueError(f"无法解析时长：{value}（示例：30s、10m、1h）")
    number = float(match.group(1))
    unit = match.group(2) or "s"
    return number * {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]


def _target_banner(target: Target) -> None:
    console.print()
    console.print(f"[bold cyan]{target.title or target.key}[/]")
    meta = []
    if target.author_name:
        meta.append(f"作者: {target.author_name}")
    meta.append(f"评论 type/oid: {target.type}/{target.oid}")
    if target.url:
        meta.append(target.url)
    console.print("  " + "  ·  ".join(meta))
    if target.content:
        snippet = " ".join(target.content.split())
        console.print(f"  [dim]{snippet[:160]}{'…' if len(snippet) > 160 else ''}[/]")
    console.print()


async def _run_fetch(
    *,
    ref: str,
    type_: int | None,
    oid: int | None,
    limit: int,
    mode: str,
    with_replies: bool,
    reply_cap: int,
    reply_limit: int,
    resume: bool,
    rate: float,
    db_path: Path,
    cookie: str,
    keep_raw: bool,
    verbose: bool,
    json_out: bool,
    title: str | None,
) -> CrawlStats:
    config = ClientConfig(cookie=cookie, rate=max(0.1, rate), verbose=verbose)

    store: Store | None = None
    progress: Progress | None = None
    tasks: dict[str, int] = {}

    try:
        async with BiliClient(config) as client:
            if not cookie:
                err_console.print(
                    "[yellow]未设置 Cookie：IP 属地会缺失，且更容易触发风控。"
                    "建议在 .env 里配置 BILI_COOKIE。[/]"
                )
                if verbose:
                    err_console.print(
                        "[dim]提示：cookie 只会用于 api.bilibili.com，不会写日志。[/]"
                    )

            target = await resolve_target(client, ref, type=type_, oid=oid)
            if title:
                target.title = title
            store = Store(db_path)
            store.upsert_target(target.to_row(int(time.time())))

            if not json_out:
                _target_banner(target)

            crawl_config = CrawlConfig(
                mode=mode,
                limit=None if limit == 0 else limit,
                with_replies=with_replies,
                reply_cap=max(0, reply_cap),
                reply_limit=reply_limit if with_replies else 0,
                resume=resume,
                keep_raw=keep_raw,
            )

            if json_out:
                progress = None
                on_progress = None
            else:
                progress = Progress(
                    SpinnerColumn(),
                    TextColumn("{task.description}"),
                    BarColumn(),
                    TextColumn("{task.completed} 条"),
                    TimeElapsedColumn(),
                    console=console,
                )
                progress.start()
                tasks["roots"] = progress.add_task("根评论", total=None)
                if crawl_config.with_replies and crawl_config.reply_limit != 0:
                    tasks["replies"] = progress.add_task(
                        "子评论",
                        total=crawl_config.reply_limit,
                    )

                def on_progress(phase: str, done: int, total: int | None) -> None:
                    task_id = tasks.get(phase)
                    if task_id is not None:
                        progress.update(task_id, completed=done, total=total)

            crawler = Crawler(
                client,
                store,
                target,
                crawl_config,
                on_progress=on_progress,
            )
            stats = await crawler.run()
    finally:
        if progress is not None:
            progress.stop()
        if store is not None:
            store.close()

    return stats


@app.command()
def fetch(
    ref: str = typer.Argument(
        "",
        help="视频/动态 URL；或配合 --type/--oid 使用。",
    ),
    limit: int = typer.Option(2000, "--limit", "-l", help="根评论上限；0=不限。"),
    mode: str = typer.Option("hot", "--mode", "-m", help="hot=最热，time=最新。"),
    with_replies: bool = typer.Option(
        False, "--with-replies", help="抓取子评论；用 --reply-cap/--reply-limit 控制成本。"
    ),
    reply_cap: int = typer.Option(
        100, "--reply-cap", help="每个根评论最多抓多少条子评论；仅 --with-replies 时生效；0=不抓。"
    ),
    reply_limit: int = typer.Option(
        2000, "--reply-limit", help="子评论总上限；仅 --with-replies 时生效；0=不抓。"
    ),
    resume: bool = typer.Option(False, "--resume", help="从上次游标继续。"),
    rate: float = typer.Option(1.0, "--rate", help="每秒请求数，建议 <=1.5。"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 路径。"),
    cookie: str | None = typer.Option(
        None, "--cookie", help="直接传 Cookie（不推荐，优先 .env）。"
    ),
    keep_raw: bool = typer.Option(False, "--keep-raw", help="保存每条评论的原始 JSON。"),
    type_: int | None = typer.Option(None, "--type", help="手动指定评论 type。"),
    oid: int | None = typer.Option(None, "--oid", help="手动指定评论 oid。"),
    title: str | None = typer.Option(None, "--title", help="覆盖报告/数据库里的标题。"),
    json_out: bool = typer.Option(False, "--json", help="只输出统计 JSON。"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """抓取视频/动态的评论并写入 SQLite。"""
    if mode.lower() not in {"hot", "time"}:
        raise typer.BadParameter("--mode 只能是 hot 或 time")
    if (type_ is None) != (oid is None):
        raise typer.BadParameter("--type 和 --oid 需要同时提供")
    if not ref.strip() and type_ is None:
        raise typer.BadParameter("请提供 URL，或同时提供 --type/--oid")
    if limit < 0 or reply_cap < 0 or reply_limit < 0:
        raise typer.BadParameter("--limit/--reply-cap/--reply-limit 不能为负")

    db_path = db or default_db_path()
    cookie_value = (cookie or env_cookie()).strip()

    try:
        stats = asyncio.run(
            _run_fetch(
                ref=ref,
                type_=type_,
                oid=oid,
                limit=limit,
                mode=mode.lower(),
                with_replies=with_replies,
                reply_cap=reply_cap,
                reply_limit=reply_limit,
                resume=resume,
                rate=rate,
                db_path=db_path,
                cookie=cookie_value,
                keep_raw=keep_raw,
                verbose=verbose,
                json_out=json_out,
                title=title,
            )
        )
    except BiliRiskControlError as exc:
        err_console.print(
            f"[red]触发风控：{exc}[/]\n"
            "建议：降低 --rate（如 0.5）、暂停一段时间，再用 --resume 继续。"
        )
        raise typer.Exit(2) from exc
    except (ResolveError, BiliError, ValueError) as exc:
        err_console.print(f"[red]错误：{exc}[/]")
        raise typer.Exit(1) from exc
    except KeyboardInterrupt as exc:
        err_console.print("\n[yellow]已中断；已抓数据已保存，可用 --resume 继续。[/]")
        raise typer.Exit(130) from exc

    store = Store(db_path)
    try:
        counts = store.counts(stats.oid, stats.type)
    finally:
        store.close()

    if json_out:
        payload = stats.to_dict()
        payload["db"] = str(db_path)
        payload["stored"] = counts
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    table = Table(title="抓取结果", show_header=False, box=None)
    table.add_column("项", style="cyan")
    table.add_column("值")
    table.add_row("目标", f"{stats.type}:{stats.oid}")
    table.add_row("评论总数(all_count)", str(stats.all_count or "-"))
    table.add_row(
        "本次抓取",
        f"根 {stats.roots_seen} 条（新增 {stats.roots_new}） · "
        f"子 {stats.replies_seen} 条（新增 {stats.replies_new}）",
    )
    table.add_row("数据库累计", f"根 {counts['roots']} 条 · 子 {counts['replies']} 条")
    table.add_row("根评论完整", "是" if stats.complete else f"否（{stats.stopped_reason}）")
    if stats.reply_pages or stats.replies_seen:
        table.add_row(
            "子评论队列处理完", "是" if stats.replies_complete else "否（预算/断点未完成）"
        )
        capped = int(stats.extra.get("capped_roots", 0) or 0)
        if capped:
            table.add_row("达到 --reply-cap 的 root", str(capped))
    table.add_row("疑似删除标记", str(stats.deleted_marked))
    table.add_row("耗时", f"{max(0, stats.finished_at - stats.started_at)} 秒")
    table.add_row("数据库", str(db_path))
    console.print()
    console.print(table)


@app.command()
def targets(
    db: Path | None = typer.Option(None, "--db", help="SQLite 路径。"),
) -> None:
    """列出数据库里已抓取的目标。"""
    db_path = db or default_db_path()
    if not Path(db_path).exists():
        console.print(f"[yellow]数据库不存在：{db_path}[/]")
        raise typer.Exit(1)

    store = Store(db_path)
    try:
        rows = store.list_targets()
    finally:
        store.close()

    if not rows:
        console.print("还没有数据。先运行 `bca fetch <url>`。")
        return

    table = Table(title=f"已抓取目标 ({db_path})")
    table.add_column("type:oid", style="cyan", no_wrap=True)
    table.add_column("标题", overflow="fold")
    table.add_column("作者")
    table.add_column("根", justify="right")
    table.add_column("子", justify="right")
    table.add_column("更新时间", no_wrap=True)
    for row in rows:
        table.add_row(
            f"{row['type']}:{row['oid']}",
            str(row["title"] or "-"),
            str(row["author_name"] or "-"),
            str(row["root_count"]),
            str(row["reply_count"]),
            _fmt_ts(row["last_updated_at"]),
        )
    console.print(table)


@app.command()
def whoami(
    cookie: str | None = typer.Option(None, "--cookie", help="直接传 Cookie。"),
    rate: float = typer.Option(1.0, "--rate"),
) -> None:
    """检查 Cookie 是否登录、WBI key 是否可用。"""
    cookie_value = (cookie or env_cookie()).strip()
    if not cookie_value:
        console.print("[yellow]未设置 BILI_COOKIE。[/]")
        raise typer.Exit(1)

    async def _check() -> tuple[bool, str]:
        async with BiliClient(ClientConfig(cookie=cookie_value, rate=rate)) as client:
            logged_in, uname = await client.check_login()
            await client.get_mixin_key()
            return logged_in, uname

    try:
        logged_in, uname = asyncio.run(_check())
    except BiliError as exc:
        console.print(f"[red]检查失败：{exc}[/]")
        raise typer.Exit(1) from exc

    if logged_in:
        console.print(f"[green]已登录[/]：{uname or '(未取到昵称)'}；WBI key 正常。")
    else:
        console.print(
            "[yellow]未登录[/]：Cookie 可能过期。IP 属地会缺失，风控概率会变高。"
        )
        raise typer.Exit(2)


def _resolve_target_key(
    *,
    ref: str,
    type_: int | None,
    oid: int | None,
    latest: bool,
    db_path: Path,
    rate: float = 1.0,
) -> tuple[int, int]:
    """Return (oid, type) without duplicating URL/type:oid/latest logic."""
    if latest:
        store = Store(db_path)
        try:
            rows = store.list_targets()
        finally:
            store.close()
        if not rows:
            raise ValueError("数据库里还没有目标，请先 bca fetch")
        return int(rows[0]["oid"]), int(rows[0]["type"])

    if type_ is not None or oid is not None:
        if type_ is None or oid is None:
            raise ValueError("--type 和 --oid 需要同时提供")
        return oid, type_

    ref = ref.strip()
    if not ref:
        raise ValueError("请提供 URL、type:oid，或用 --latest")

    match = re.match(r"^(\d+):(\d+)$", ref)
    if match:
        return int(match.group(2)), int(match.group(1))
    if ref.isdigit():
        raise ValueError("裸数字无法判断 aid/oid，请用 --type/--oid")

    from bca.bili.client import BiliClient
    from bca.bili.resolve import resolve_target
    from bca.config import ClientConfig, env_cookie

    async def _resolve() -> tuple[int, int]:
        config = ClientConfig(cookie=env_cookie(), rate=max(0.1, rate))
        async with BiliClient(config) as client:
            target = await resolve_target(client, ref)
            return target.oid, target.type

    return asyncio.run(_resolve())


@app.command()
def report(
    ref: str = typer.Argument(
        "",
        help="视频/动态 URL，或 type:oid（如 11:418083023），或配合 --type/--oid。",
    ),
    type_: int | None = typer.Option(None, "--type", help="评论 type。"),
    oid: int | None = typer.Option(None, "--oid", help="评论 oid。"),
    latest: bool = typer.Option(False, "--latest", help="使用数据库里最近更新的目标。"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 路径。"),
    out: Path | None = typer.Option(None, "--out", help="HTML 输出路径。"),
    title: str | None = typer.Option(None, "--title", help="报告标题。"),
    anonymize: bool = typer.Option(False, "--anonymize", help="哈希评论者昵称。"),
    png: bool = typer.Option(False, "--png", help="同时导出 PNG 长图。"),
    pdf: bool = typer.Option(False, "--pdf", help="同时导出 PDF。"),
    open_: bool = typer.Option(False, "--open", help="生成后用浏览器打开。"),
    rate: float = typer.Option(1.0, "--rate", help="解析 URL 时的请求速率。"),
) -> None:
    """从已抓取的 SQLite 数据生成 HTML/PNG/PDF 报告。"""
    from bca.analyze.stats import build_report
    from bca.report.builder import render_report

    db_path = db or default_db_path()
    if not Path(db_path).exists():
        err_console.print(f"[red]数据库不存在：{db_path}[/]")
        raise typer.Exit(1)

    store = Store(db_path)
    try:
        target_oid, target_type = _resolve_target_key(
            ref=ref,
            type_=type_,
            oid=oid,
            latest=latest,
            db_path=db_path,
            rate=rate,
        )
        report_data = build_report(
            store,
            target_oid,
            target_type,
            anonymize=anonymize,
            title=title,
        )
    except (ValueError, ResolveError, BiliError) as exc:
        err_console.print(f"[red]生成报告失败：{exc}[/]")
        raise typer.Exit(1) from exc
    finally:
        store.close()

    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    if out is None:
        html_path = Path("out") / f"{target_type}-{target_oid}-{stamp}.html"
    elif out.is_dir() or not out.suffix:
        html_path = out / f"{target_type}-{target_oid}-{stamp}.html"
    else:
        html_path = out

    html_path = render_report(report_data, html_path)
    console.print(f"[green]报告已生成[/]：{html_path}")

    if png:
        png_path = html_path.with_suffix(".png")
        try:
            from bca.export import export_png

            export_png(html_path, png_path)
            console.print(f"[green]PNG 已导出[/]：{png_path}")
        except Exception as exc:
            err_console.print(f"[red]PNG 导出失败：{exc}[/]")
            raise typer.Exit(1) from exc

    if pdf:
        pdf_path = html_path.with_suffix(".pdf")
        try:
            from bca.export import export_pdf

            export_pdf(html_path, pdf_path)
            console.print(f"[green]PDF 已导出[/]：{pdf_path}")
        except Exception as exc:
            err_console.print(f"[red]PDF 导出失败：{exc}[/]")
            raise typer.Exit(1) from exc

    if open_:
        webbrowser.open(html_path.resolve().as_uri())


@app.command()
def classify(
    ref: str = typer.Argument(
        "",
        help="视频/动态 URL，或 type:oid（如 11:418083023），或配合 --type/--oid。",
    ),
    type_: int | None = typer.Option(None, "--type"),
    oid: int | None = typer.Option(None, "--oid"),
    latest: bool = typer.Option(False, "--latest", help="使用数据库里最近更新的目标。"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 路径。"),
    provider: str = typer.Option(
        "deepseek", "--provider", help="deepseek / openai-compatible / mock。"
    ),
    model: str | None = typer.Option(None, "--model"),
    base_url: str | None = typer.Option(None, "--base-url"),
    api_key: str | None = typer.Option(
        None, "--api-key", help="不建议写进 shell 历史；优先用 .env。"
    ),
    batch: int = typer.Option(25, "--batch", help="每批评论数。"),
    concurrency: int = typer.Option(4, "--concurrency", help="并发批次数。"),
    limit: int = typer.Option(0, "--limit", help="最多分类多少条；0=全部。"),
    order: str = typer.Option("likes", "--order", help="likes / time / random。"),
    force: bool = typer.Option(False, "--force", help="忽略缓存，重新分类。"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只估算，不调用 API。"),
    max_chars: int = typer.Option(300, "--max-chars", help="每条评论截断长度。"),
    json_mode: bool = typer.Option(
        True, "--json-mode/--no-json-mode", help="使用 JSON Output。"
    ),
    rate: float = typer.Option(1.0, "--rate", help="解析 URL 时的请求速率。"),
) -> None:
    """用 DeepSeek（或兼容接口）给评论打立场标签。"""
    from bca.analyze.stance import (
        MockProvider,
        OpenAICompatProvider,
        TargetContext,
        estimate_classification,
        run_classification,
    )

    provider = provider.lower()
    order = order.lower()
    if order not in {"likes", "time", "random"}:
        raise typer.BadParameter("--order 只能是 likes/time/random")
    if batch < 1 or concurrency < 1 or max_chars < 20:
        raise typer.BadParameter("--batch/--concurrency 至少为 1，--max-chars 至少为 20")
    if limit < 0:
        raise typer.BadParameter("--limit 不能为负")

    db_path = db or default_db_path()
    if not Path(db_path).exists():
        err_console.print(f"[red]数据库不存在：{db_path}[/]")
        raise typer.Exit(1)

    store = Store(db_path)
    try:
        target_oid, target_type = _resolve_target_key(
            ref=ref,
            type_=type_,
            oid=oid,
            latest=latest,
            db_path=db_path,
            rate=rate,
        )
        target = store.get_target(target_oid, target_type)
        if target is None:
            err_console.print(
                f"[red]数据库里没有目标 {target_type}:{target_oid}，请先 bca fetch。[/]"
            )
            raise typer.Exit(1)
        context = TargetContext.from_row(target)

        pending = store.pending_classification_items(
            target_oid, target_type, limit=limit, order=order, force=force
        )
        if dry_run:
            estimate = estimate_classification(pending, batch_size=batch)
            console.print()
            table = Table(title="分类估算（未调用 API）", show_header=False, box=None)
            table.add_column("项", style="cyan")
            table.add_column("值")
            table.add_row("目标", f"{target_type}:{target_oid}")
            table.add_row("待分类", f"{estimate['total']} 条")
            table.add_row("批次数", f"{estimate['batches']}（{batch} 条/批）")
            table.add_row("输入 tokens", f"约 {estimate['input_tokens']:,}")
            table.add_row("输出 tokens", f"约 {estimate['output_tokens']:,}")
            table.add_row("估算成本", f"约 ${estimate['cost_usd']:.3f}（DeepSeek 公开价，实际以账单为准）")
            console.print(table)
            return

        if not pending:
            console.print("没有待分类评论（可能已缓存；加 --force 可重跑）。")
            return

        if provider == "mock":
            provider_name = "mock"
        else:
            if provider == "deepseek":
                api_key = api_key or os.getenv("DEEPSEEK_API_KEY")
                base_url = base_url or os.getenv(
                    "DEEPSEEK_BASE_URL", "https://api.deepseek.com"
                )
                model = model or os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
            elif provider == "ollama":
                api_key = api_key or "ollama"
                base_url = base_url or "http://localhost:11434/v1"
                model = model or "qwen3:8b"
            else:
                api_key = (
                    api_key
                    or os.getenv("OPENAI_API_KEY")
                    or os.getenv("DEEPSEEK_API_KEY")
                )
                base_url = base_url or os.getenv("OPENAI_BASE_URL") or "https://api.deepseek.com"
                model = model or "deepseek-flash"
            if not api_key:
                err_console.print(
                    "[red]没有 API key：在 .env 里设置 DEEPSEEK_API_KEY，"
                    "或用 --provider mock 先跑通流程。[/]"
                )
                raise typer.Exit(1)
            provider_name = model or provider

        progress = Progress(
            SpinnerColumn(),
            TextColumn(f"分类 ({provider_name})"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total}"),
            TimeElapsedColumn(),
            console=console,
        )
        task_id = progress.add_task("classify", total=len(pending))

        async def _run():
            if provider == "mock":
                impl = MockProvider()
            else:
                impl = OpenAICompatProvider(
                    api_key=api_key or "",
                    base_url=base_url or "https://api.deepseek.com",
                    model=model or "deepseek-flash",
                    json_mode=json_mode,
                )
            return await run_classification(
                store,
                target_oid,
                target_type,
                context,
                impl,
                batch_size=batch,
                concurrency=concurrency,
                limit=limit,
                order=order,
                force=force,
                max_chars=max_chars,
                on_progress=lambda done, total: progress.update(
                    task_id, completed=done, total=total
                ),
            )

        progress.start()
        try:
            stats = asyncio.run(_run())
        except KeyboardInterrupt as exc:
            err_console.print("\n[yellow]已中断；已完成的批次已缓存，可重跑继续。[/]")
            raise typer.Exit(130) from exc
        except Exception as exc:
            err_console.print(f"[red]分类失败：{exc}[/]")
            raise typer.Exit(1) from exc
        finally:
            progress.stop()
    finally:
        store.close()

    console.print()
    table = Table(title="分类结果", show_header=False, box=None)
    table.add_column("项", style="cyan")
    table.add_column("值")
    table.add_row("目标", f"{target_type}:{target_oid}")
    table.add_row("模型", stats.model or provider)
    table.add_row("已分类", f"{stats.classified} / {stats.total} 条")
    table.add_row("成功批次", str(stats.batches))
    table.add_row("失败批次", str(stats.failed_batches))
    table.add_row("耗时", f"{max(0, stats.finished_at - stats.started_at)} 秒")
    if stats.errors:
        table.add_row("错误", stats.errors[0][:120])
    console.print(table)
    if stats.failed_batches:
        err_console.print(
            "[yellow]有失败批次；已成功的批次已缓存，直接重跑会只补失败的。[/]"
        )
    console.print("下一步：uv run bca report --latest --db <db> --out out/report.html")


@app.command()
def correct(
    rpid: int = typer.Argument(..., help="要修正的评论 rpid。"),
    stance: str | None = typer.Option(
        None, "--stance", help="support / oppose / neutral / off_topic / unclear"
    ),
    sentiment: int | None = typer.Option(None, "--sentiment", help="-2..2"),
    note: str | None = typer.Option(None, "--note", help="修正备注。"),
    clear: bool = typer.Option(False, "--clear", help="删除修正，恢复模型结果。"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 路径。"),
) -> None:
    """人工修正某条评论的立场；报告会优先使用修正。"""
    from bca.analyze.stance import STANCE_ALIASES, normalize_stance

    if not clear:
        if not stance:
            raise typer.BadParameter("需要 --stance，或使用 --clear")
        if stance.strip().lower() not in STANCE_ALIASES:
            raise typer.BadParameter(
                "stance 只能是 support/oppose/neutral/off_topic/unclear"
            )
    if sentiment is not None and not (-2 <= sentiment <= 2):
        raise typer.BadParameter("--sentiment 必须在 -2..2")

    db_path = db or default_db_path()
    store = Store(db_path)
    try:
        row = store.conn.execute(
            "SELECT rpid, message FROM comments WHERE rpid=?", (rpid,)
        ).fetchone()
        if row is None:
            err_console.print(f"[red]没有 rpid={rpid} 的评论。[/]")
            raise typer.Exit(1)
        if clear:
            store.clear_correction(rpid)
            console.print(f"已删除 rpid={rpid} 的人工修正。")
        else:
            store.set_correction(
                rpid,
                normalize_stance(stance),
                sentiment=sentiment,
                note=note,
            )
            console.print(f"已修正 rpid={rpid} -> {stance}（报告会优先使用修正）。")
    finally:
        store.close()


@app.command()
def watch(
    ref: str = typer.Argument(
        "",
        help="视频/动态 URL，或 type:oid；也可以配合 --latest。",
    ),
    type_: int | None = typer.Option(None, "--type"),
    oid: int | None = typer.Option(None, "--oid"),
    latest: bool = typer.Option(False, "--latest", help="使用数据库里最近更新的目标。"),
    interval: str = typer.Option("10m", "--interval", help="轮询间隔：30s/10m/1h。"),
    duration: str = typer.Option("0", "--duration", help="总时长，0=直到 Ctrl+C。"),
    rounds: int = typer.Option(0, "--rounds", help="轮数，0=不限；测试可用 2。"),
    limit: int = typer.Option(30, "--limit", help="每轮抓多少根评论（最新在前）。"),
    with_replies: bool = typer.Option(
        False, "--with-replies", help="同时抓子评论；watch 默认只看根评论。"
    ),
    reply_cap: int = typer.Option(
        100, "--reply-cap", help="每个 root 的子评论上限；仅 --with-replies 时生效；0=不抓。"
    ),
    reply_limit: int = typer.Option(
        0, "--reply-limit", help="每轮子评论上限；仅 --with-replies 时生效；0=不抓。"
    ),
    rate: float = typer.Option(1.0, "--rate", help="每秒请求数。"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 路径。"),
    cookie: str | None = typer.Option(None, "--cookie", help="直接传 Cookie。"),
) -> None:
    """按时间序增量轮询新评论；点赞数也会随轮询更新。"""
    from bca.config import env_cookie

    interval_sec = _parse_duration(interval)
    duration_sec = _parse_duration(duration)
    if interval_sec <= 0:
        raise typer.BadParameter("--interval 必须大于 0")
    if rounds < 0 or limit < 1 or reply_cap < 0 or reply_limit < 0:
        raise typer.BadParameter("--rounds/--limit/--reply-cap/--reply-limit 参数不合法")

    db_path = db or default_db_path()
    cookie_value = (cookie or env_cookie()).strip()
    config = ClientConfig(cookie=cookie_value, rate=max(0.1, rate))
    store = Store(db_path)

    async def _load_target(client: BiliClient) -> Target:
        text = ref.strip()
        if text and not text.isdigit() and not re.match(r"^\d+:\d+$", text):
            from bca.bili.resolve import resolve_target

            target = await resolve_target(client, text)
        else:
            target_oid, target_type = _resolve_target_key(
                ref=text,
                type_=type_,
                oid=oid,
                latest=latest,
                db_path=db_path,
                rate=rate,
            )
            row = store.get_target(target_oid, target_type)
            if row is None:
                raise ValueError(
                    f"数据库里没有目标 {target_type}:{target_oid}，请先 bca fetch。"
                )
            default_url = (
                "https://t.bilibili.com/"
                if target_type in (11, 17)
                else "https://www.bilibili.com/"
            )
            target = Target(
                oid=target_oid,
                type=target_type,
                url=str(row["url"] or default_url),
                title=str(row["title"] or ""),
                author_mid=int(row["author_mid"] or 0),
                author_name=str(row["author_name"] or ""),
                content=str(row["content"] or ""),
            )
        store.upsert_target(target.to_row(int(time.time())))
        return target

    async def _loop() -> None:
        async with BiliClient(config) as client:
            target = await _load_target(client)
            console.print(
                f"[green]开始增量轮询[/]：{target.title or target.key} · "
                f"每 {interval} 抓最新 {limit} 条根评论 · "
                f"{'直到 Ctrl+C' if not duration_sec else duration}"
            )
            started = time.time()
            round_no = 0
            failures = 0
            while True:
                round_no += 1
                t0 = time.time()
                crawler = Crawler(
                    client,
                    store,
                    target,
                    CrawlConfig(
                        mode="time",
                        limit=limit,
                        with_replies=with_replies,
                        reply_cap=reply_cap,
                        reply_limit=reply_limit if with_replies else 0,
                    ),
                )
                try:
                    stats = await crawler.run()
                    failures = 0
                except BiliRiskControlError as exc:
                    failures += 1
                    err_console.print(
                        f"[yellow]第 {round_no} 轮触发风控：{exc}；"
                        f"等待 60 秒后继续（连续失败 {failures} 次）[/]"
                    )
                    await asyncio.sleep(60)
                    continue
                counts = store.counts(target.oid, target.type)
                console.print(
                    f"[{datetime.now().strftime('%H:%M:%S')}] 第 {round_no} 轮："
                    f"新增 根 {stats.roots_new} / 子 {stats.replies_new}；"
                    f"累计 根 {counts['roots']} / 子 {counts['replies']}；"
                    f"总评论 {stats.all_count or '-'}"
                )
                if rounds and round_no >= rounds:
                    break
                if duration_sec and time.time() - started >= duration_sec:
                    break
                sleep_for = interval_sec - (time.time() - t0)
                if sleep_for > 0:
                    await asyncio.sleep(sleep_for)

    try:
        asyncio.run(_loop())
    except KeyboardInterrupt:
        console.print("\n[yellow]watch 已停止；数据已保存。[/]")
    except (ValueError, ResolveError, BiliError) as exc:
        err_console.print(f"[red]watch 失败：{exc}[/]")
        raise typer.Exit(1) from exc
    finally:
        store.close()


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="监听地址；默认仅本机。"),
    port: int = typer.Option(8765, "--port", help="监听端口。"),
    db: Path | None = typer.Option(None, "--db", help="SQLite 路径。"),
    open_: bool = typer.Option(False, "--open", help="启动后自动打开浏览器。"),
) -> None:
    """启动本地 Web UI。"""
    try:
        import uvicorn

        from bca.ui.app import create_app
    except ImportError as exc:
        err_console.print("[red]需要安装 UI 依赖：uv sync --extra ui[/]")
        raise typer.Exit(1) from exc

    db_path = db or default_db_path()
    app = create_app(db_path)
    display_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    url = f"http://{display_host}:{port}"
    if host not in {"127.0.0.1", "localhost", "::1"}:
        err_console.print(
            "[yellow]警告：UI 没有登录鉴权，建议只监听 127.0.0.1，"
            "不要直接暴露到公网。[/]"
        )
    console.print(f"[green]Web UI[/]：{url}")
    console.print(f"数据库：{db_path}（Ctrl+C 停止）")
    if open_:
        import threading

        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="info")


@app.command()
def version() -> None:
    from bca import __version__

    typer.echo(__version__)


if __name__ == "__main__":
    app()
