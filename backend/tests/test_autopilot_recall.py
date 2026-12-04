"""1000 章防吃书核心能力测试：L3 远端记忆召回、L4 伏笔埋设原文、细纲写前冲突、分级门禁与托管接口。"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.domain import autopilot, continuity, recall
from app.main import app

client = TestClient(app)


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def _make_long_book(tmp_path: Path, total: int = 200) -> Path:
    root = tmp_path / "长篇测试"
    (root / "chapters").mkdir(parents=True)
    (root / "ledger").mkdir(parents=True)
    (root / "project.json").write_text(json.dumps({
        "title": "长篇测试",
        "genre": "修仙",
        "targetChapters": total + 50,
        "currentChapter": total,
        "outlineText": f"### 第1卷 凡尘（第1-100章）\n### 第2卷 灵界（第101-{total}章）\n",
    }, ensure_ascii=False), encoding="utf-8")

    # 造 55 个角色，验证不再受 [:40] 截断
    chars = [
        {"name": f"路人{i:02d}", "role": "配角", "status": "active"}
        for i in range(1, 52)
    ] + [
        {"name": "阿雾", "role": "核心配角", "importance": "核心", "status": "active"},
        {"name": "韩长老", "role": "长老", "importance": "核心", "status": "dead", "statusAt": 15,
         "statusLog": [{"chapter": 15, "status": "dead", "note": "闭关陨落"}]},
    ]
    (root / "bible.json").write_text(json.dumps({
        "characters": chars,
        "items": [
            {"name": "青铜残片", "holder": "阿雾", "state": "完好"},
            {"name": "玄冰剑", "holder": "阿雾", "state": "已毁坏"},
        ],
        "locations": [{"name": "旧码头", "text": "山城废弃渡口"}],
        "infoGaps": [{"topic": "灵脉枯竭", "knows": "韩长老", "unknows": "阿雾"}],
    }, ensure_ascii=False), encoding="utf-8")

    idx_rows = []
    mem_rows = []
    for n in range(1, total + 1):
        rel = f"chapters/{n:03d}-第{n}章.md"
        if n == 20:
            body = "阿雾在旧码头捡到一块刻着古篆的青铜残片，上面写着灵界坐标。"
            summary = "阿雾在旧码头捡到青铜残片，上面刻着古篆。"
            events = ["阿雾在旧码头拾获青铜残片"]
        else:
            body = f"第{n}章日常修炼与赶路。"
            summary = f"第{n}章主角日常修炼。"
            events = [f"第{n}章常规推进"]
        (root / rel).write_text(body, encoding="utf-8")
        idx_rows.append({"number": n, "title": f"第{n}章", "file": rel, "chars": len(body), "approved": True})
        mem_rows.append({
            "kind": "chapter", "chapter": n, "title": f"第{n}章",
            "summary": summary, "events": events, "characters": ["阿雾"] if n == 20 else [],
        })
    (root / "chapters/index.json").write_text(json.dumps(idx_rows, ensure_ascii=False), encoding="utf-8")
    _write_jsonl(root / "ledger/memory.jsonl", mem_rows)
    _write_jsonl(root / "ledger/volumes.json", [{
        "volumes": [
            {"title": "第1卷 凡尘", "from": 1, "to": 100},
            {"title": "第2卷 灵界", "from": 101, "to": total},
        ],
    }])
    _write_jsonl(root / "ledger/foreshadow.jsonl", [{
        "id": "fs-core-1", "name": "青铜残片", "kind": "core",
        "plantedChapter": 20, "dueChapter": total + 1, "status": "open",
        "plantBeat": "旧码头拾获青铜残片",
    }])
    _write_jsonl(root / "ledger/outline.jsonl", [{
        "chapter": total + 1, "title": "残片共鸣",
        "beats": ["拍1：阿雾取出青铜残片，想起旧码头往事 → 触发古篆共鸣 → 打开秘境入口"],
        "mustInclude": ["青铜残片", "旧码头"],
    }])
    return root


def test_l3_recall_finds_far_chapter_and_supports_pin_exclude(tmp_path):
    root = _make_long_book(tmp_path, total=200)
    built = recall.rebuild_index(root)
    assert built["ok"] is True and built["docs"] >= 200

    res = recall.recall_for_chapter(root, 201)
    chs = [it["chapter"] for it in res["items"]]
    assert 20 in chs
    hit20 = next(it for it in res["items"] if it["chapter"] == 20)
    assert any("青铜残片" in w or "阿雾" in w or "旧码头" in w for w in hit20["why"])
    # 近章窗口（113..200）不得重复进入远端召回
    assert all(ch <= 201 - recall.RECALL_WINDOW - 1 for ch in chs)
    assert res["chars"] <= recall.RECALL_BUDGET

    # 排除第 20 章后不再出现；重新固定则置顶
    recall.pin_recall(root, 201, 20, False)
    res_ex = recall.recall_for_chapter(root, 201)
    assert 20 not in [it["chapter"] for it in res_ex["items"]]

    recall.pin_recall(root, 201, 20, True)
    res_pin = recall.recall_for_chapter(root, 201)
    assert res_pin["items"][0]["chapter"] == 20 and res_pin["items"][0]["pinned"] is True


def test_l4_foreshadow_origin_excerpts_quotes_planting_prose(tmp_path):
    root = _make_long_book(tmp_path, total=200)
    text, count = recall.foreshadow_origin_excerpts(root, 201)
    assert count == 1
    assert "第20章埋设原文" in text
    assert "刻着古篆的青铜残片" in text


def test_outline_precheck_and_tiered_human_gate(tmp_path):
    root = _make_long_book(tmp_path, total=200)
    bible = json.loads((root / "bible.json").read_text(encoding="utf-8"))

    # 写前冲突检查：已死长老 + 已毁坏法宝 + 信息差提醒
    conflicts = continuity.check_outline_conflicts(bible, 201, {
        "title": "大殿议事",
        "beats": ["拍1：韩长老挥动玄冰剑指责阿雾隐瞒灵脉枯竭"],
    })
    codes = {c["code"] for c in conflicts}
    assert "outline-gone-character" in codes
    assert "outline-broken-item" in codes
    assert "outline-info-gap" in codes

    # 细纲明确写了复活，不报离场冲突
    revive = continuity.check_outline_conflicts(bible, 201, {
        "title": "长老复活",
        "beats": ["拍1：韩长老以还魂丹重塑肉身复活"],
    })
    assert not any(c["code"] == "outline-gone-character" for c in revive)

    # 分级审核：第 201 章有核心伏笔到期 → human_gate；第 200 章是卷末 → human_gate；第 150 章普通章 → auto
    gate_201 = autopilot.classify_chapter_gate(root, 201)
    assert gate_201["mode"] == "human_gate"
    assert any(r["code"] == "core-foreshadow" for r in gate_201["reasons"])

    gate_200 = autopilot.classify_chapter_gate(root, 200)
    assert gate_200["mode"] == "human_gate"
    assert any(r["code"] == "volume-end" for r in gate_200["reasons"])

    gate_150 = autopilot.classify_chapter_gate(root, 150)
    assert gate_150["mode"] == "auto"


def test_recall_and_autopilot_api_routes(tmp_path):
    root = _make_long_book(tmp_path, total=100)
    r_cov = client.get("/api/projects/memory/coverage", params={"dir": str(root)})
    assert r_cov.status_code == 200 and r_cov.json()["counts"]["detail"] == 8

    r_reb = client.post("/api/projects/memory/index/rebuild", params={"dir": str(root)})
    assert r_reb.status_code == 200 and r_reb.json()["ok"] is True

    r_pre = client.get("/api/projects/chapters/101/precheck", params={"dir": str(root)})
    assert r_pre.status_code == 200 and r_pre.json()["gate"]["mode"] == "human_gate"

    r_ap = client.get("/api/projects/autopilot/status", params={"dir": str(root)})
    assert r_ap.status_code == 200 and r_ap.json()["running"] is False


def test_timeline_monotonicity_and_plot_loop(tmp_path):
    root = _make_long_book(tmp_path, total=6)
    # 造第 5 章第 10 天、第 6 章第 3 天（时间倒退）+ 连续 4 章同地点
    mem = [
        {"kind": "chapter", "chapter": n, "summary": "推进", "places": ["青云宗"], "storyTime": f"第 {n * 2} 天"}
        for n in range(1, 6)
    ] + [
        {"kind": "chapter", "chapter": 6, "summary": "推进", "places": ["青云宗"], "storyTime": "第 3 天"},
    ]
    _write_jsonl(root / "ledger/memory.jsonl", mem)
    issues = continuity.check_timeline_and_plot_loop(root, 6)
    codes = {i["code"] for i in issues}
    assert "timeline-time-regression" in codes
    assert "plot-loop-warning" in codes
