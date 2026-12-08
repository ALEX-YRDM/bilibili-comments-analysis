"""Local FastAPI UI for bilibili-comments-analysis."""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from bca import service

JobFactory = Callable[["Job"], Any]
REPORT_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


@dataclass
class Job:
    id: str
    kind: str
    status: str = "queued"
    progress: float | None = None
    message: str = ""
    result: dict[str, Any] | None = None
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "result": self.result,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


JOBS: dict[str, Job] = {}
TASKS: dict[str, asyncio.Task[Any]] = {}
WORK_LOCK = asyncio.Lock()


def _progress_cb(job: Job) -> service.ProgressCb:
    def update(progress: float | None, message: str) -> None:
        job.progress = progress
        job.message = message
        job.updated_at = time.time()

    return update


def _cleanup_jobs() -> None:
    now = time.time()
    for job_id, job in list(JOBS.items()):
        if job.status in {"done", "error"} and now - job.updated_at > 3600:
            JOBS.pop(job_id, None)
            TASKS.pop(job_id, None)
    if len(JOBS) > 120:
        for job_id, _ in sorted(JOBS.items(), key=lambda item: item[1].created_at)[
            : len(JOBS) - 120
        ]:
            JOBS.pop(job_id, None)
            TASKS.pop(job_id, None)


@asynccontextmanager
async def _job_lock(kind: str) -> AsyncIterator[None]:
    if kind in {"fetch", "classify"}:
        async with WORK_LOCK:
            yield
    else:
        yield


def _start_job(kind: str, factory: JobFactory) -> Job:
    _cleanup_jobs()
    job = Job(id=uuid.uuid4().hex[:12], kind=kind)
    JOBS[job.id] = job

    async def runner() -> None:
        job.status = "running"
        job.updated_at = time.time()
        try:
            async with _job_lock(kind):
                result = await factory(job)
            job.result = result
            job.status = "done"
            job.progress = 1.0
            job.message = "完成"
        except Exception as exc:  # noqa: BLE001 - surface job errors to the UI
            job.status = "error"
            job.error = str(exc)
            job.message = str(exc)
        finally:
            job.updated_at = time.time()

    TASKS[job.id] = asyncio.create_task(runner())
    return job


class FetchRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=2000, ge=0)
    mode: Literal["hot", "time"] = "hot"
    depth: int = Field(default=1, ge=1, le=20)
    reply_cap: int = Field(default=100, ge=0)
    reply_limit: int = Field(default=2000, ge=0)
    rate: float = Field(default=1.0, gt=0, le=10)


class ClassifyRequest(BaseModel):
    type: int = Field(ge=0)
    oid: int = Field(gt=0)
    provider: Literal["deepseek", "mock", "ollama"] = "deepseek"
    limit: int = Field(default=0, ge=0)
    order: Literal["likes", "time", "random"] = "likes"
    force: bool = False
    dry_run: bool = False


class ReportRequest(BaseModel):
    type: int = Field(ge=0)
    oid: int = Field(gt=0)
    title: str | None = Field(default=None, max_length=200)
    anonymize: bool = False
    png: bool = False
    pdf: bool = False


def create_app(db_path: str | Path) -> FastAPI:
    db = str(db_path)
    index_path = Path(__file__).with_name("index.html")

    app = FastAPI(title="b站评论区成分分析器", docs_url=None, redoc_url=None)

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(index_path, media_type="text/html")

    @app.get("/favicon.ico")
    def favicon() -> Response:
        return Response(status_code=204)

    @app.get("/api/config")
    def config() -> dict[str, Any]:
        return service.config_status(db)

    @app.get("/api/targets")
    def targets() -> list[dict[str, Any]]:
        return service.list_targets(db)

    @app.get("/api/targets/{type}/{oid}")
    def target_detail(type: int, oid: int) -> dict[str, Any]:
        try:
            return service.target_detail(db, oid, type)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/fetch")
    async def fetch(req: FetchRequest) -> dict[str, str]:
        url = req.url.strip()
        if not url:
            raise HTTPException(status_code=400, detail="URL 不能为空")

        async def factory(job: Job) -> dict[str, Any]:
            return await service.fetch_target(
                db,
                url,
                limit=req.limit,
                mode=req.mode,
                depth=req.depth,
                reply_cap=req.reply_cap,
                reply_limit=req.reply_limit,
                rate=req.rate,
                on_progress=_progress_cb(job),
            )

        job = _start_job("fetch", factory)
        return {"job_id": job.id}

    @app.post("/api/classify")
    async def classify(req: ClassifyRequest) -> dict[str, str]:
        async def factory(job: Job) -> dict[str, Any]:
            return await service.classify_target(
                db,
                req.oid,
                req.type,
                provider=req.provider,
                limit=req.limit,
                order=req.order,
                force=req.force,
                dry_run=req.dry_run,
                on_progress=_progress_cb(job),
            )

        job = _start_job("classify", factory)
        return {"job_id": job.id}

    @app.post("/api/report")
    async def report(req: ReportRequest) -> dict[str, str]:
        async def factory(job: Job) -> dict[str, Any]:
            return await asyncio.to_thread(
                service.make_report,
                db,
                req.oid,
                req.type,
                title=req.title,
                anonymize=req.anonymize,
                png=req.png,
                pdf=req.pdf,
                on_progress=_progress_cb(job),
            )

        job = _start_job("report", factory)
        return {"job_id": job.id}

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> dict[str, Any]:
        item = JOBS.get(job_id)
        if item is None:
            raise HTTPException(status_code=404, detail="任务不存在或已过期")
        return item.to_dict()

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str) -> dict[str, str]:
        item = JOBS.get(job_id)
        if item is None:
            raise HTTPException(status_code=404, detail="任务不存在或已过期")
        task = TASKS.get(job_id)
        if task is not None and not task.done():
            task.cancel()
        item.status = "cancelled"
        item.message = "已取消"
        item.updated_at = time.time()
        return {"status": "cancelled"}

    @app.get("/reports/{name}")
    def report_file(name: str) -> FileResponse:
        if not REPORT_NAME_RE.match(name):
            raise HTTPException(status_code=404, detail="not found")
        root = service.REPORT_DIR.resolve()
        path = (root / name).resolve()
        if root not in path.parents or not path.is_file():
            raise HTTPException(status_code=404, detail="not found")
        return FileResponse(path)

    return app
