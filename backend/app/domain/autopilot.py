"""全自动托管写作引擎（Autopilot）与分级审核门禁（Tiered Human Gate）。

定位：选题与关键节点由人类拍板，普通推进章由后端持久化任务全自动完成：
  细纲 → 写前冲突检查 → 正文 → 确定性体检 → 自动自愈改写（最多 N 轮）→ 分级门禁：
  - 普通章且体检全绿 → 自动存档并回写连续性，继续下一章；
  - 关键节点章（卷末 / 核心伏笔回收 / 核心人物生死复活 / 自愈后仍有硬伤）→ 进「待你拍板」队列。

任务状态持久化在 SQLite ``autopilot_jobs``，关闭浏览器不影响后台推进。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any

from .. import db
from ..store import load_bible, load_project, project_path, read_index, read_index_entry, read_jsonl
from ..store.jsonl import fold_foreshadow, fold_outline
from . import continuity, review, rolling, writing
from .memory import load_memory_rows, load_volumes

FORESHADOW_FILE = "ledger/foreshadow.jsonl"
OUTLINE_FILE = "ledger/outline.jsonl"

_CONTROL_LOCK = threading.Lock()
_ACTIVE_SIGNALS: dict[str, dict[str, bool]] = {}


def _num(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _text(value: Any) -> str:
    return str(value or "").strip()


def _book_id(root: str | os.PathLike) -> str:
    canon = str(Path(root).expanduser().resolve())
    with db.read_conn() as conn:
        row = conn.execute("SELECT id FROM books WHERE dir = ?", (canon,)).fetchone()
        if row:
            return str(row["id"])
    return "path:" + hashlib.sha1(canon.encode("utf-8")).hexdigest()[:20]


def _outline_row(root: str | os.PathLike, chapter: int) -> dict[str, Any] | None:
    for row in fold_outline(read_jsonl(project_path(root, OUTLINE_FILE))):
        if _num(row.get("chapter")) == chapter:
            return row
    return None


def classify_chapter_gate(
    root: str | os.PathLike,
    chapter: int,
    *,
    check_result: dict[str, Any] | None = None,
    outline_conflicts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """分级审核判定：区分「普通章可自动存档」与「关键节点/异常章必须人审」。"""
    n = _num(chapter)
    reasons: list[dict[str, str]] = []

    # 1. 核心伏笔到期回收章
    fs_rows = fold_foreshadow(read_jsonl(project_path(root, FORESHADOW_FILE)))
    core_due = [
        _text(f.get("name"))
        for f in fs_rows
        if f.get("status") == "open"
        and _text(f.get("kind")) == "core"
        and _num(f.get("dueChapter")) == n
    ]
    if core_due:
        reasons.append({
            "code": "core-foreshadow",
            "label": "核心伏笔回收",
            "detail": f"核心伏笔到期：{'、'.join(core_due)}",
        })

    # 2. 卷末节点章（每卷收尾需要人审大方向）
    volumes = load_volumes(root)
    vol_end = next((v for v in volumes if _num(v.get("to")) == n), None)
    if vol_end:
        reasons.append({
            "code": "volume-end",
            "label": "卷末节点",
            "detail": f"「{_text(vol_end.get('title')) or '本卷'}」收尾章，建议审阅后衔接下一卷",
        })

    # 3. 核心人物生死 / 退场 / 复活变动
    bible = load_bible(root)
    core_names = {
        _text(c.get("name"))
        for c in (bible.get("characters") or [])
        if isinstance(c, dict) and _text(c.get("importance")) == "核心" and _text(c.get("name"))
    }
    mem_row = load_memory_rows(root)["byChapter"].get(n) or {}
    if core_names and not mem_row.get("isFlashback"):
        hit_core = [
            f"{_text(st.get('who'))}→{_text(st.get('status'))}"
            for st in (mem_row.get("characterStates") or [])
            if isinstance(st, dict)
            and not st.get("flashback")
            and _text(st.get("who")) in core_names
            and _text(st.get("status"))
        ]
        if hit_core:
            reasons.append({
                "code": "core-character-state",
                "label": "核心人物生死变动",
                "detail": "；".join(hit_core),
            })

    # 4. 写前细纲硬冲突
    pre_high = [c for c in (outline_conflicts or []) if c.get("severity") == "high"]
    if pre_high:
        reasons.append({
            "code": "outline-conflict",
            "label": "细纲硬冲突",
            "detail": pre_high[0].get("message") or f"存在 {len(pre_high)} 条细纲冲突",
        })

    # 5. 自动修复后仍有确定性硬伤
    if isinstance(check_result, dict):
        highs = [f for f in (check_result.get("findings") or []) if f.get("severity") == "high"]
        if highs:
            reasons.append({
                "code": "check-hard-fail",
                "label": "体检仍有硬伤",
                "detail": highs[0].get("message") or f"仍有 {len(highs)} 条硬伤未过",
            })

    return {
        "chapter": n,
        "mode": "human_gate" if reasons else "auto",
        "reasons": reasons,
    }


def precheck_chapter(root: str | os.PathLike, chapter: int) -> dict[str, Any]:
    """写前细纲冲突检查 + 分级审核预判。"""
    n = _num(chapter)
    bible = load_bible(root)
    outline = _outline_row(root, n)
    conflicts = continuity.check_outline_conflicts(bible, n, outline) if outline else []
    conflicts.extend(continuity.check_timeline_and_plot_loop(root, n))
    gate = classify_chapter_gate(root, n, outline_conflicts=conflicts)
    return {
        "chapter": n,
        "hasOutline": outline is not None,
        "conflicts": conflicts,
        "gate": gate,
    }


def _save_job(job: dict[str, Any]) -> None:
    job["updatedAt"] = db.now_iso()
    with db.write_tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO autopilot_jobs(id, book_id, status, data_json, started_at, updated_at, ended_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                job["id"],
                job["bookId"],
                job["status"],
                json.dumps(job, ensure_ascii=False),
                job["startedAt"],
                job["updatedAt"],
                job.get("endedAt"),
            ),
        )


def latest_job(root: str | os.PathLike) -> dict[str, Any] | None:
    bid = _book_id(root)
    with db.read_conn() as conn:
        row = conn.execute(
            "SELECT data_json FROM autopilot_jobs WHERE book_id = ? ORDER BY started_at DESC LIMIT 1",
            (bid,),
        ).fetchone()
    if not row:
        return None
    try:
        data = json.loads(row["data_json"])
    except json.JSONDecodeError:
        return None
    # 服务重启后，上次遗留的 running 任务修正为 paused，允许续跑
    with _CONTROL_LOCK:
        active = bid in _ACTIVE_SIGNALS
    if data.get("status") == "running" and not active:
        data["status"] = "paused"
        data["note"] = "后台进程已重启，可点击「继续托管」从断点恢复"
        _save_job(data)
    return data


def pending_human_queue(root: str | os.PathLike) -> list[dict[str, Any]]:
    """汇总当前所有「待确认」且命了分级人审（或卡住）的章节。"""
    items: list[dict[str, Any]] = []
    for entry in sorted(read_index(root), key=lambda c: _num(c.get("number"))):
        if entry.get("approved"):
            continue
        n = _num(entry.get("number"))
        if n <= 0:
            continue
        try:
            chk = review.check_chapter(root, n)
        except Exception:  # noqa: BLE001
            chk = None
        gate = classify_chapter_gate(root, n, check_result=chk)
        items.append({
            "chapter": n,
            "title": _text(entry.get("title")) or f"第{n}章",
            "chars": _num(entry.get("chars")),
            "mode": gate["mode"],
            "reasons": gate["reasons"],
        })
    return items


def get_status(root: str | os.PathLike) -> dict[str, Any]:
    bid = _book_id(root)
    with _CONTROL_LOCK:
        running = bid in _ACTIVE_SIGNALS
    job = latest_job(root)
    return {
        "running": running,
        "job": job,
        "humanQueue": pending_human_queue(root),
    }


def _run_job(root: Path, job: dict[str, Any], signal: dict[str, bool]) -> None:
    bid = job["bookId"]
    try:
        for ch_entry in job["chapters"]:
            if ch_entry["status"] in ("archived", "skipped"):
                continue
            if signal.get("stop"):
                job["status"] = "stopped"
                job["endedAt"] = db.now_iso()
                _save_job(job)
                return
            if signal.get("pause"):
                job["status"] = "paused"
                _save_job(job)
                return

            n = int(ch_entry["chapter"])
            job["currentChapter"] = n
            ch_entry["status"] = "running"
            ch_entry["error"] = ""

            # 1. 若超出已有卷范围，先尝试滚动规划（若开启 pauseOnGate 则停下来请人审新卷）
            volumes = load_volumes(root)
            last_to = max((_num(v.get("to")) for v in volumes), default=0)
            if last_to and n > last_to:
                ch_entry["stage"] = "滚动规划下一卷"
                _save_job(job)
                try:
                    rolling.plan_next_volume(root)
                except Exception as e:  # noqa: BLE001
                    ch_entry["status"] = "failed"
                    ch_entry["error"] = f"滚动规划失败：{e}"
                    job["status"] = "waiting_human"
                    _save_job(job)
                    return

            # 2. 已有正文且不覆盖 → 跳过
            existing = read_index_entry(root, n)
            if existing and not job.get("overwrite"):
                if existing.get("approved"):
                    ch_entry["status"] = "skipped"
                    ch_entry["stage"] = "已存档，跳过"
                    _save_job(job)
                    continue

            # 3. 细纲 + 写前冲突检查
            ch_entry["stage"] = "生成细纲"
            _save_job(job)
            try:
                out_res = writing.generate_outline(
                    root, number=n, reuse_outline=True,
                    skills_override=job.get("skillsOverride"),
                )
            except Exception as e:  # noqa: BLE001
                ch_entry["status"] = "failed"
                ch_entry["error"] = f"细纲失败：{e}"
                job["status"] = "waiting_human"
                _save_job(job)
                return

            outline_conflicts = continuity.check_outline_conflicts(load_bible(root), n, out_res.get("outline"))
            ch_entry["precheckCount"] = len(outline_conflicts)

            # 4. 生成正文
            if not existing or job.get("overwrite"):
                ch_entry["stage"] = "生成正文"
                _save_job(job)
                try:
                    prose_res = writing.generate_prose(
                        root, number=n, overwrite=bool(job.get("overwrite")),
                        outline=out_res.get("outline"),
                        skills_override=job.get("skillsOverride"),
                    )
                    ch_entry["chars"] = int(prose_res.get("chars") or 0)
                    ch_entry["title"] = _text((prose_res.get("chapter") or {}).get("title")) or f"第{n}章"
                except Exception as e:  # noqa: BLE001
                    ch_entry["status"] = "failed"
                    ch_entry["error"] = f"正文失败：{e}"
                    job["status"] = "waiting_human"
                    _save_job(job)
                    return

            # 5. 确定性体检 + 自动自愈改写（最多 maxRepairs 轮）
            ch_entry["stage"] = "确定性体检"
            _save_job(job)
            chk = review.check_chapter(root, n)
            max_repairs = int(job.get("maxRepairs") or 0)
            repairs = 0
            while repairs < max_repairs:
                highs = [f for f in (chk.get("findings") or []) if f.get("severity") == "high"]
                if not highs or signal.get("stop"):
                    break
                repairs += 1
                ch_entry["repairs"] = repairs
                ch_entry["stage"] = f"自动自愈改写（第 {repairs}/{max_repairs} 轮）"
                _save_job(job)
                try:
                    skills = chk.get("suggestedSkills") or ["deai", "continuity"]
                    review.rewrite_chapter(root, n, skills=skills)
                    chk = review.check_chapter(root, n)
                except Exception as e:  # noqa: BLE001
                    ch_entry["note"] = f"第 {repairs} 轮自愈未落盘：{e}"
                    break

            # 6. 分级审核门禁
            gate = classify_chapter_gate(root, n, check_result=chk, outline_conflicts=outline_conflicts)
            ch_entry["gate"] = gate["mode"]
            ch_entry["reasons"] = gate["reasons"]

            if gate["mode"] == "auto" and job.get("autoArchiveNormal", True):
                ch_entry["stage"] = "自动存档"
                _save_job(job)
                try:
                    review.approve_chapter(root, n, force=False)
                    ch_entry["status"] = "archived"
                    ch_entry["stage"] = "已自动存档"
                except Exception as e:  # noqa: BLE001
                    ch_entry["status"] = "waiting_human"
                    ch_entry["stage"] = "等待人工审核"
                    ch_entry["error"] = f"自动存档被拦：{e}"
                    if job.get("pauseOnGate", True):
                        job["status"] = "waiting_human"
                        _save_job(job)
                        return
            else:
                ch_entry["status"] = "waiting_human"
                ch_entry["stage"] = "等待人工审核"
                if job.get("pauseOnGate", True):
                    job["status"] = "waiting_human"
                    _save_job(job)
                    return
            _save_job(job)

        job["status"] = "completed"
        job["endedAt"] = db.now_iso()
        _save_job(job)
    except Exception as e:  # noqa: BLE001
        job["status"] = "failed"
        job["error"] = str(e)
        job["endedAt"] = db.now_iso()
        _save_job(job)
    finally:
        with _CONTROL_LOCK:
            _ACTIVE_SIGNALS.pop(bid, None)


def start_job(
    root: str | os.PathLike,
    *,
    from_chapter: int,
    to_chapter: int,
    max_repairs: int = 2,
    pause_on_gate: bool = True,
    auto_archive_normal: bool = True,
    overwrite: bool = False,
    skills_override: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """启动后台全自动托管任务。同一本书同一时刻只允许一个运行中的任务。"""
    book_root = Path(root).expanduser().resolve()
    project = load_project(book_root)
    if not project:
        raise ValueError("不是有效的小说项目")
    if not _text(project.get("outlineText")):
        raise ValueError("还没有大纲：请先完成开书选题与大纲生成")
    if not fold_foreshadow(read_jsonl(project_path(book_root, FORESHADOW_FILE))):
        raise ValueError("还没有伏笔：请先在「开书 → 伏笔」建立伏笔网后再启动托管")

    frm, to = _num(from_chapter), _num(to_chapter)
    if frm <= 0 or to < frm:
        raise ValueError("章节范围无效")
    target = _num(project.get("targetChapters"))
    if target and to > target:
        to = target
    if to - frm + 1 > 50:
        raise ValueError("单次托管上限 50 章，请分批托管")

    bid = _book_id(book_root)
    with _CONTROL_LOCK:
        if bid in _ACTIVE_SIGNALS:
            raise ValueError("这本书已有托管任务正在运行")
        signal = {"pause": False, "stop": False}
        _ACTIVE_SIGNALS[bid] = signal

    now = db.now_iso()
    job: dict[str, Any] = {
        "id": uuid.uuid4().hex[:12],
        "bookId": bid,
        "status": "running",
        "fromChapter": frm,
        "toChapter": to,
        "currentChapter": frm,
        "maxRepairs": max(0, min(3, _num(max_repairs))),
        "pauseOnGate": bool(pause_on_gate),
        "autoArchiveNormal": bool(auto_archive_normal),
        "overwrite": bool(overwrite),
        "skillsOverride": skills_override,
        "startedAt": now,
        "updatedAt": now,
        "endedAt": None,
        "chapters": [
            {
                "chapter": n,
                "title": "",
                "chars": 0,
                "status": "queued",
                "stage": "等待",
                "repairs": 0,
                "gate": "",
                "reasons": [],
                "error": "",
            }
            for n in range(frm, to + 1)
        ],
    }
    _save_job(job)
    t = threading.Thread(target=_run_job, args=(book_root, job, signal), daemon=True, name=f"autopilot-{job['id']}")
    t.start()
    return job


def pause_job(root: str | os.PathLike) -> dict[str, Any]:
    bid = _book_id(root)
    with _CONTROL_LOCK:
        sig = _ACTIVE_SIGNALS.get(bid)
        if sig:
            sig["pause"] = True
    return get_status(root)


def stop_job(root: str | os.PathLike) -> dict[str, Any]:
    bid = _book_id(root)
    with _CONTROL_LOCK:
        sig = _ACTIVE_SIGNALS.get(bid)
        if sig:
            sig["stop"] = True
    job = latest_job(root)
    if job and job.get("status") in ("paused", "waiting_human"):
        job["status"] = "stopped"
        job["endedAt"] = db.now_iso()
        _save_job(job)
    return get_status(root)


def resume_job(root: str | os.PathLike) -> dict[str, Any]:
    """从暂停或等待人工审核状态继续托管剩余章节。"""
    book_root = Path(root).expanduser().resolve()
    job = latest_job(book_root)
    if not job:
        raise ValueError("没有可恢复的托管任务")
    bid = _book_id(book_root)
    with _CONTROL_LOCK:
        if bid in _ACTIVE_SIGNALS:
            raise ValueError("托管任务正在运行中")
        signal = {"pause": False, "stop": False}
        _ACTIVE_SIGNALS[bid] = signal

    # 如果之前卡在 waiting_human 且作者已经把该章存档，标记为 archived 再继续下一章
    for ch_entry in job.get("chapters") or []:
        n = int(ch_entry["chapter"])
        entry = read_index_entry(book_root, n)
        if ch_entry["status"] in ("waiting_human", "failed") and entry and entry.get("approved"):
            ch_entry["status"] = "archived"
            ch_entry["stage"] = "人工已存档"
            ch_entry["error"] = ""

    job["status"] = "running"
    job["endedAt"] = None
    _save_job(job)
    t = threading.Thread(target=_run_job, args=(book_root, job, signal), daemon=True, name=f"autopilot-{job['id']}")
    t.start()
    return job
