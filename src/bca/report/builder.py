from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
TEMPLATES = HERE / "templates"


def _safe_script_json(data: Any) -> str:
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return (
        text.replace("</", "<\\/")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


def _asset_text(name: str) -> str:
    text = (ASSETS / name).read_text(encoding="utf-8")
    return (
        text.replace("</", "<\\/")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


def render_report(
    report: dict[str, Any],
    out_path: str | Path,
    *,
    template_name: str = "report.html.j2",
) -> Path:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    env.filters["num"] = lambda value: f"{int(value or 0):,}"
    env.filters["pct"] = lambda value: f"{float(value or 0) * 100:.1f}%"
    env.filters["stance_label"] = lambda value: {
        "support": "白",
        "oppose": "黑",
        "neutral": "灰",
        "off_topic": "无关",
        "unclear": "无法判断",
    }.get(str(value), str(value))
    template = env.get_template(template_name)

    html = template.render(
        report=report,
        report_json=_safe_script_json(report),
        echarts_js=_asset_text("echarts.min.js"),
        wordcloud_js=_asset_text("echarts-wordcloud.min.js"),
        china_geo=_asset_text("china.json"),
        world_geo=_asset_text("world.json"),
    )

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out
