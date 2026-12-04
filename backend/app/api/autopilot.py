"""全自动托管（Autopilot）与写前冲突预检路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from ..domain import autopilot
from .deps import book_dir
from .errors import bad_request

router = APIRouter(prefix="/projects", tags=["projects"])


class AutopilotStartBody(BaseModel):
    fromChapter: int
    toChapter: int
    maxRepairs: int = 2
    pauseOnGate: bool = True
    autoArchiveNormal: bool = True
    overwrite: bool = False
    skillsOverride: dict[str, bool] | None = None


@router.get("/autopilot/status")
def autopilot_status(dir: str) -> dict[str, Any]:
    """查看当前托管任务状态与「待你拍板」分级审核队列。"""
    return autopilot.get_status(book_dir(dir))


@router.post("/autopilot/start")
def autopilot_start(body: AutopilotStartBody, dir: str) -> dict[str, Any]:
    """启动后台全自动托管任务（关网页不中断）。"""
    try:
        job = autopilot.start_job(
            book_dir(dir),
            from_chapter=body.fromChapter,
            to_chapter=body.toChapter,
            max_repairs=body.maxRepairs,
            pause_on_gate=body.pauseOnGate,
            auto_archive_normal=body.autoArchiveNormal,
            overwrite=body.overwrite,
            skills_override=body.skillsOverride,
        )
    except ValueError as e:
        raise bad_request(str(e)) from e
    return {"ok": True, "job": job}


@router.post("/autopilot/pause")
def autopilot_pause(dir: str) -> dict[str, Any]:
    return {"ok": True, **autopilot.pause_job(book_dir(dir))}


@router.post("/autopilot/resume")
def autopilot_resume(dir: str) -> dict[str, Any]:
    try:
        job = autopilot.resume_job(book_dir(dir))
    except ValueError as e:
        raise bad_request(str(e)) from e
    return {"ok": True, "job": job}


@router.post("/autopilot/stop")
def autopilot_stop(dir: str) -> dict[str, Any]:
    return {"ok": True, **autopilot.stop_job(book_dir(dir))}


@router.get("/chapters/{number}/precheck")
def chapter_precheck(number: int, dir: str) -> dict[str, Any]:
    """写前细纲冲突检查 + 分级审核预判。"""
    return autopilot.precheck_chapter(book_dir(dir), number)
