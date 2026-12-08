"""PNG/PDF export via Playwright Chromium.

Playwright is an optional dependency:
    uv sync --extra export
    uv run playwright install chromium
"""

from __future__ import annotations

from pathlib import Path


def _require_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise RuntimeError(
            "导出 PNG/PDF 需要 Playwright：\n"
            "  uv sync --extra export\n"
            "  uv run playwright install chromium"
        ) from exc
    return sync_playwright


def _wait_ready(page, html_path: str | Path, *, timeout: int = 45_000) -> None:
    page.goto(Path(html_path).resolve().as_uri(), wait_until="load")
    page.wait_for_function("window.__REPORT_READY__ === true", timeout=timeout)
    # Let ECharts finish its short entrance animation.
    page.wait_for_timeout(800)


def export_png(
    html_path: str | Path,
    png_path: str | Path,
    *,
    width: int = 1440,
    scale: float = 1.5,
) -> Path:
    sync_playwright = _require_playwright()
    out = Path(png_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(
                viewport={"width": width, "height": 1000},
                device_scale_factor=scale,
            )
            _wait_ready(page, html_path)
            page.evaluate("document.body.classList.add('export-mode')")
            page.wait_for_timeout(250)

            height = int(page.evaluate("document.documentElement.scrollHeight"))
            if height * scale > 15_000:
                # Keep the full-page bitmap under Chromium's safe texture size.
                page.close()
                page = browser.new_page(
                    viewport={"width": width, "height": 1000},
                    device_scale_factor=1,
                )
                _wait_ready(page, html_path)
                page.evaluate("document.body.classList.add('export-mode')")
                page.wait_for_timeout(250)

            page.screenshot(path=str(out), full_page=True)
        finally:
            browser.close()
    return out


def export_pdf(
    html_path: str | Path,
    pdf_path: str | Path,
    *,
    width: int = 1240,
) -> Path:
    sync_playwright = _require_playwright()
    out = Path(pdf_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": width, "height": 1000})
            _wait_ready(page, html_path)
            page.pdf(
                path=str(out),
                format="A3",
                print_background=True,
                margin={"top": "10mm", "bottom": "10mm", "left": "10mm", "right": "10mm"},
            )
        finally:
            browser.close()
    return out
