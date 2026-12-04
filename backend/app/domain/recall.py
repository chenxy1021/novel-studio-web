"""L3 长篇远端记忆检索 + L4 伏笔埋设原文摘录。

设计规格见 ``design/memory-retrieval.md``：
- 确定性、可解释、0 token 调用：实体精确匹配 + SQLite FTS5 trigram（≥3 字）+ LIKE（2 字）三路并联；
- 只召回近章窗口（默认近 88 章）之外的远章，不与近章重复；
- 硬预算封顶（默认 2400 字、最多 8 条），支持作者固定（pin）/ 排除（exclude）；
- 附带 L4 伏笔埋设原文摘录：伏笔到期回收时直接摘出埋设章的原文片段，跨 500 章不走样。
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path
from typing import Any

from .. import db
from ..store import load_bible, load_project, project_path, read_chapter, read_index, read_jsonl
from ..store.jsonl import fold_foreshadow, fold_outline
from .memory import FAR_LINES, STRONG_RECENT, aliases_of, load_memory_rows, load_volumes, volume_of

SCHEMA_VERSION = 1
RECALL_WINDOW = STRONG_RECENT + FAR_LINES  # 默认 88 章（近 8 章详细 + 80 章一句）
RECALL_BUDGET = 2400
RECALL_MAX_ITEMS = 8
RECALL_ITEM_CHARS = 360

FORESHADOW_FILE = "ledger/foreshadow.jsonl"
OUTLINE_FILE = "ledger/outline.jsonl"
TIMELINE_FILE = "ledger/timeline.jsonl"

_STOPWORDS = frozenset({
    "的", "了", "在", "是", "和", "与", "他", "她", "它", "这", "那", "一个", "没有",
    "自己", "可以", "因为", "所以", "但是", "如果", "虽然", "已经", "开始", "之后",
    "之前", "必须", "不能", "不要", "本章", "上一章", "下一章", "人物", "地点", "时候",
})
_CN_WORD = re.compile(r"[\u4e00-\u9fff]{2,8}")


def _num(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _text(value: Any) -> str:
    return str(value or "").strip()


def _book_id(root: str | os.PathLike) -> str:
    """以规范路径的 sha1 作为索引键（兼容未进 books 表的测试临时目录）。"""
    canon = str(Path(root).expanduser().resolve())
    with db.read_conn() as conn:
        row = conn.execute("SELECT id FROM books WHERE dir = ?", (canon,)).fetchone()
        if row:
            return str(row["id"])
    return "path:" + hashlib.sha1(canon.encode("utf-8")).hexdigest()[:20]


def _source_hash(root: str | os.PathLike) -> str:
    """对账本与设定做轻量指纹，判断索引是否需要增量重建。"""
    h = hashlib.sha1()
    for rel in ("chapters/index.json", "ledger/memory.jsonl", "ledger/timeline.jsonl",
                "ledger/foreshadow.jsonl", "ledger/outline.jsonl", "bible.json"):
        p = project_path(root, rel)
        try:
            st = p.stat()
            h.update(f"{rel}:{st.st_size}:{st.st_mtime_ns}\n".encode("utf-8"))
        except OSError:
            h.update(f"{rel}:missing\n".encode("utf-8"))
    return h.hexdigest()[:20]


def _entity_catalog(bible: dict[str, Any], foreshadows: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """返回 (kind, canonical, alias) 列表，按别名长度降序用于最长匹配。"""
    entries: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()

    def add(kind: str, canonical: str, names: list[str]) -> None:
        canonical = _text(canonical)
        if not canonical:
            return
        for raw in names:
            name = _text(raw)
            if len(name) < 2:
                continue
            key = (kind, canonical, name)
            if key not in seen:
                seen.add(key)
                entries.append(key)

    for c in bible.get("characters") or []:
        if isinstance(c, dict):
            add("character", _text(c.get("name")), aliases_of(c))
    for it in bible.get("items") or []:
        if isinstance(it, dict):
            add("item", _text(it.get("name")), [_text(it.get("name")), *[_text(a) for a in (it.get("aliases") or [])]])
    for loc in bible.get("locations") or []:
        if isinstance(loc, dict):
            add("location", _text(loc.get("name")), [_text(loc.get("name")), *[_text(a) for a in (loc.get("aliases") or [])]])
    for fac in bible.get("factions") or []:
        if isinstance(fac, dict):
            add("faction", _text(fac.get("name")), [_text(fac.get("name")), *[_text(a) for a in (fac.get("aliases") or [])]])
    for rule in bible.get("rules") or []:
        if isinstance(rule, dict):
            add("rule", _text(rule.get("name")), [_text(rule.get("name"))])
    for fs in foreshadows:
        if isinstance(fs, dict):
            add("foreshadow", _text(fs.get("name")), [_text(fs.get("name"))])

    entries.sort(key=lambda x: len(x[2]), reverse=True)
    return entries


def _chapter_doc_text(row: dict[str, Any]) -> str:
    bits = [
        _text(row.get("title")),
        _text(row.get("summary")),
        "；".join(_text(e) for e in (row.get("events") or []) if _text(e)),
        _text(row.get("state")),
        "；".join(f"{_text(k.get('who'))}知道{_text(k.get('learned'))}"
                 for k in (row.get("knows") or []) if isinstance(k, dict)),
        "；".join(f"{_text(r.get('a'))}与{_text(r.get('b'))}:{_text(r.get('change'))}"
                 for r in (row.get("relations") or []) if isinstance(r, dict)),
        "、".join(_text(p) for p in (row.get("places") or []) if _text(p)),
    ]
    return "\n".join(b for b in bits if b)


def rebuild_index(root: str | os.PathLike) -> dict[str, Any]:
    """全量重建本书的 L3 记忆检索索引（不调模型，通常 < 100ms）。"""
    t0 = time.perf_counter()
    bid = _book_id(root)
    bible = load_bible(root)
    mem_rows = load_memory_rows(root)
    by_chapter = mem_rows["byChapter"]
    fs_rows = fold_foreshadow(read_jsonl(project_path(root, FORESHADOW_FILE)))
    outlines = fold_outline(read_jsonl(project_path(root, OUTLINE_FILE)))
    timeline_rows = [
        r for r in read_jsonl(project_path(root, TIMELINE_FILE))
        if isinstance(r, dict) and not r.get("__corrupt")
    ]
    catalog = _entity_catalog(bible, fs_rows)
    now = db.now_iso()
    src_hash = _source_hash(root)

    docs: list[tuple[str, int, str, str, int, str, str]] = []
    ent_rows: list[tuple[str, int, str, str, str]] = []
    seen_ent: set[tuple[int, str, str]] = set()

    def scan_entities(ch: int, blob: str, extra_chars: list[str] | None = None) -> None:
        for ch_name in extra_chars or []:
            cn = _text(ch_name)
            if len(cn) >= 2 and (ch, "character", cn) not in seen_ent:
                seen_ent.add((ch, "character", cn))
                ent_rows.append((bid, ch, "character", cn, cn))
        for kind, canonical, alias in catalog:
            if alias in blob:
                key = (ch, kind, alias)
                if key not in seen_ent:
                    seen_ent.add(key)
                    ent_rows.append((bid, ch, kind, alias, canonical))

    # 1. 章记忆文档
    for ch, row in sorted(by_chapter.items()):
        text = _chapter_doc_text(row)
        if not text:
            continue
        title = _text(row.get("title")) or f"第{ch}章"
        docs.append((bid, ch, "chapter", title, len(text), text, now))
        scan_entities(ch, text, [str(x) for x in (row.get("characters") or [])])

    # 2. 时间线按章合并
    tl_by_ch: dict[int, list[str]] = {}
    for r in timeline_rows:
        ch = _num(r.get("chapter"))
        if ch <= 0:
            continue
        line = "｜".join(x for x in [_text(r.get("storyTime")), _text(r.get("place")), _text(r.get("event"))] if x)
        if line:
            tl_by_ch.setdefault(ch, []).append(line)
    for ch, lines in tl_by_ch.items():
        text = "\n".join(lines)
        title = _text((by_chapter.get(ch) or {}).get("title")) or f"第{ch}章"
        docs.append((bid, ch, "timeline", title, len(text), text, now))
        scan_entities(ch, text)

    # 3. 伏笔按埋设章索引
    fs_by_ch: dict[int, list[str]] = {}
    for f in fs_rows:
        ch = _num(f.get("plantedChapter"))
        if ch <= 0:
            continue
        line = "；".join(x for x in [
            _text(f.get("name")), _text(f.get("plantBeat")),
            _text(f.get("hint")), _text(f.get("revealChange")),
        ] if x)
        if line:
            fs_by_ch.setdefault(ch, []).append(line)
    for ch, lines in fs_by_ch.items():
        text = "\n".join(lines)
        title = _text((by_chapter.get(ch) or {}).get("title")) or f"第{ch}章"
        docs.append((bid, ch, "foreshadow", title, len(text), text, now))
        scan_entities(ch, text)

    # 4. 细纲按章索引
    for o in outlines:
        ch = _num(o.get("chapter"))
        if ch <= 0:
            continue
        text = "\n".join(x for x in [
            _text(o.get("title")),
            "；".join(_text(b) for b in (o.get("beats") or [])),
            "；".join(_text(m) for m in (o.get("mustInclude") or [])),
            _text(o.get("openingState")),
            _text(o.get("endingState")),
        ] if x)
        if text:
            docs.append((bid, ch, "outline", _text(o.get("title")) or f"第{ch}章", len(text), text, now))
            scan_entities(ch, text)

    with db.write_tx() as conn:
        use_fts = db.fts_available(conn)
        conn.execute("DELETE FROM memory_docs WHERE book_id = ?", (bid,))
        conn.execute("DELETE FROM memory_entities WHERE book_id = ?", (bid,))
        if use_fts:
            conn.execute("DELETE FROM memory_fts WHERE book_id = ?", (bid,))
        if docs:
            conn.executemany(
                "INSERT OR REPLACE INTO memory_docs(book_id, chapter, kind, title, chars, text, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                docs,
            )
            if use_fts:
                conn.executemany(
                    "INSERT INTO memory_fts(text, book_id, chapter, kind) VALUES (?, ?, ?, ?)",
                    [(d[5], d[0], d[1], d[2]) for d in docs],
                )
        if ent_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO memory_entities(book_id, chapter, kind, name, canonical) "
                "VALUES (?, ?, ?, ?, ?)",
                ent_rows,
            )
        conn.execute(
            "INSERT OR REPLACE INTO memory_index_meta(book_id, built_at, source_hash, schema_version) "
            "VALUES (?, ?, ?, ?)",
            (bid, now, src_hash, SCHEMA_VERSION),
        )

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    return {
        "ok": True,
        "docs": len(docs),
        "entities": len(ent_rows),
        "elapsedMs": elapsed_ms,
        "builtAt": now,
        "fts": use_fts,
    }


def ensure_index(root: str | os.PathLike) -> dict[str, Any]:
    """校验 source_hash，缺失或过期时自动重建。"""
    bid = _book_id(root)
    want = _source_hash(root)
    with db.read_conn() as conn:
        row = conn.execute(
            "SELECT built_at, source_hash, schema_version FROM memory_index_meta WHERE book_id = ?",
            (bid,),
        ).fetchone()
    if row and row["source_hash"] == want and int(row["schema_version"] or 0) == SCHEMA_VERSION:
        return {"ok": True, "rebuilt": False, "builtAt": str(row["built_at"])}
    res = rebuild_index(root)
    return {**res, "rebuilt": True}


def pin_recall(root: str | os.PathLike, chapter: int, ref_chapter: int, pin: bool | None) -> dict[str, Any]:
    """作者干预：固定（pin=True）、排除（pin=False）或清除（pin=None）某远章。"""
    bid = _book_id(root)
    ch, ref = _num(chapter), _num(ref_chapter)
    if ch <= 0 or ref <= 0:
        raise ValueError("章号必须是正整数")
    with db.write_tx() as conn:
        if pin is None:
            conn.execute(
                "DELETE FROM memory_recall_pins WHERE book_id = ? AND chapter = ? AND ref_chapter = ?",
                (bid, ch, ref),
            )
            mode = "cleared"
        else:
            mode = "pin" if pin else "exclude"
            conn.execute(
                "INSERT OR REPLACE INTO memory_recall_pins(book_id, chapter, ref_chapter, mode, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (bid, ch, ref, mode, db.now_iso()),
            )
    return {"ok": True, "chapter": ch, "refChapter": ref, "mode": mode}


def _extract_query(
    root: str | os.PathLike,
    chapter: int,
    bible: dict[str, Any],
    fs_rows: list[dict[str, Any]],
    focus: Any = None,
) -> tuple[list[tuple[str, str]], list[str], set[str]]:
    """构造本章查询：(命中实体 [(kind, canonical)], 关键词 terms, 本章到期伏笔名集合)。"""
    parts: list[str] = []
    for o in fold_outline(read_jsonl(project_path(root, OUTLINE_FILE))):
        if _num(o.get("chapter")) == chapter:
            parts.extend([_text(o.get("title")), _text(o.get("openingState")), _text(o.get("endingState"))])
            parts.extend(_text(b) for b in (o.get("beats") or []))
            parts.extend(_text(m) for m in (o.get("mustInclude") or []))
            break
    if isinstance(focus, list):
        for item in focus[:8]:
            if isinstance(item, dict):
                if item.get("exclude"):
                    continue
                parts.append(_text(item.get("label") or item.get("key")))
            else:
                parts.append(_text(item))
    due_fs: set[str] = set()
    for f in fs_rows:
        if f.get("status") == "open" and _num(f.get("dueChapter")) == chapter:
            name = _text(f.get("name"))
            if name:
                due_fs.add(name)
                parts.append(name)
                parts.append(_text(f.get("plantBeat")))
    if chapter > 1:
        try:
            prev_text = read_chapter(root, chapter - 1) or ""
            parts.append(prev_text[-300:])
        except FileNotFoundError:
            pass

    blob = " ".join(p for p in parts if p)
    catalog = _entity_catalog(bible, fs_rows)
    entities: list[tuple[str, str]] = []
    seen_ent: set[tuple[str, str]] = set()
    for kind, canonical, alias in catalog:
        if alias in blob and (kind, canonical) not in seen_ent:
            seen_ent.add((kind, canonical))
            entities.append((kind, canonical))

    terms: list[str] = []
    seen_t: set[str] = set()
    for _k, canonical in entities:
        if canonical not in seen_t:
            seen_t.add(canonical)
            terms.append(canonical)
    for word in _CN_WORD.findall(blob):
        if word in _STOPWORDS or word in seen_t:
            continue
        seen_t.add(word)
        terms.append(word)
        if len(terms) >= 16:
            break
    return entities, terms, due_fs


def recall_for_chapter(
    root: str | os.PathLike,
    chapter: int,
    *,
    focus: Any = None,
    window: int = RECALL_WINDOW,
    budget: int = RECALL_BUDGET,
    max_items: int = RECALL_MAX_ITEMS,
) -> dict[str, Any]:
    """写第 N 章时自动召回近章窗口之外的相关远章片段（确定性、可解释、带预算硬上限）。"""
    n = _num(chapter)
    if n <= 1:
        return {
            "chapter": n, "window": window, "queries": [], "items": [],
            "chars": 0, "budget": budget, "dropped": 0, "builtAt": "", "text": "",
        }
    meta = ensure_index(root)
    max_ref = n - window - 1
    bid = _book_id(root)

    with db.read_conn() as conn:
        pin_rows = conn.execute(
            "SELECT ref_chapter, mode FROM memory_recall_pins WHERE book_id = ? AND chapter = ?",
            (bid, n),
        ).fetchall()
    pinned_set = {int(r["ref_chapter"]) for r in pin_rows if r["mode"] == "pin"}
    excluded_set = {int(r["ref_chapter"]) for r in pin_rows if r["mode"] == "exclude"}

    if max_ref < 1 and not pinned_set:
        return {
            "chapter": n, "window": window, "queries": [], "items": [],
            "chars": 0, "budget": budget, "dropped": 0, "builtAt": str(meta.get("builtAt") or ""), "text": "",
        }

    bible = load_bible(root)
    fs_rows = fold_foreshadow(read_jsonl(project_path(root, FORESHADOW_FILE)))
    volumes = load_volumes(root)
    cur_vol = volume_of(volumes, n)
    entities, terms, due_fs = _extract_query(root, n, bible, fs_rows, focus=focus)

    # 汇总每个远章的命中原因与计数
    cand: dict[int, dict[str, Any]] = {}

    def touch(ch: int) -> dict[str, Any]:
        return cand.setdefault(ch, {
            "chapter": ch, "entity_hits": 0, "fts_hits": 0, "fs_hits": 0,
            "why": [], "pinned": ch in pinned_set,
        })

    for ch in pinned_set:
        if ch < n and ch not in excluded_set:
            c = touch(ch)
            c["why"].append("作者固定")

    with db.read_conn() as conn:
        use_fts = db.fts_available(conn)

        # 通道 1：实体表精确匹配
        if max_ref >= 1 and entities:
            canonicals = sorted({canon for _k, canon in entities})
            placeholders = ",".join("?" for _ in canonicals)
            rows = conn.execute(
                f"SELECT chapter, kind, canonical FROM memory_entities "
                f"WHERE book_id = ? AND chapter >= 1 AND chapter <= ? AND canonical IN ({placeholders})",
                [bid, max_ref, *canonicals],
            ).fetchall()
            for r in rows:
                ch = int(r["chapter"])
                if ch in excluded_set:
                    continue
                c = touch(ch)
                c["entity_hits"] += 1
                canon = str(r["canonical"])
                if canon in due_fs:
                    c["fs_hits"] += 1
                    tag = f"伏笔到期：{canon}"
                else:
                    tag = f"实体命中：{canon}"
                if tag not in c["why"]:
                    c["why"].append(tag)

        # 通道 2（≥3 字 FTS5 trigram）与 通道 3（2 字 LIKE）
        if max_ref >= 1 and terms:
            for term in terms[:12]:
                if len(term) >= 3 and use_fts:
                    safe = term.replace('"', '""')
                    try:
                        rows = conn.execute(
                            "SELECT DISTINCT chapter FROM memory_fts "
                            "WHERE book_id = ? AND chapter >= 1 AND chapter <= ? AND text MATCH ? LIMIT 20",
                            (bid, max_ref, f'"{safe}"'),
                        ).fetchall()
                    except Exception:  # noqa: BLE001
                        rows = []
                else:
                    rows = conn.execute(
                        "SELECT DISTINCT chapter FROM memory_docs "
                        "WHERE book_id = ? AND chapter >= 1 AND chapter <= ? AND text LIKE ? LIMIT 20",
                        (bid, max_ref, f"%{term}%"),
                    ).fetchall()
                for r in rows:
                    ch = int(r["chapter"])
                    if ch in excluded_set:
                        continue
                    c = touch(ch)
                    c["fts_hits"] += 1
                    tag = f"关键词：{term}"
                    if tag not in c["why"] and len(c["why"]) < 5:
                        c["why"].append(tag)

        # 读取命中章的文本（优先 chapter，再补 timeline/foreshadow）
        doc_map: dict[int, tuple[str, str]] = {}
        if cand:
            chs = sorted(cand)
            placeholders = ",".join("?" for _ in chs)
            drows = conn.execute(
                f"SELECT chapter, kind, title, text FROM memory_docs "
                f"WHERE book_id = ? AND chapter IN ({placeholders})",
                [bid, *chs],
            ).fetchall()
            grouped: dict[int, dict[str, tuple[str, str]]] = {}
            for r in drows:
                grouped.setdefault(int(r["chapter"]), {})[str(r["kind"])] = (str(r["title"] or ""), str(r["text"] or ""))
            for ch, kinds in grouped.items():
                title = ""
                snippets: list[str] = []
                for k in ("chapter", "foreshadow", "timeline", "outline"):
                    if k in kinds:
                        t, txt = kinds[k]
                        title = title or t
                        if txt and txt not in snippets:
                            snippets.append(txt)
                doc_map[ch] = (title or f"第{ch}章", "\n".join(snippets))

    # 排序与多样性控制
    scored: list[dict[str, Any]] = []
    for ch, info in cand.items():
        if ch not in doc_map:
            continue
        title, raw_text = doc_map[ch]
        recency = max(0.0, 1.0 - (n - ch) / 200.0)
        ref_vol = volume_of(volumes, ch)
        same_vol = 1.0 if (cur_vol and ref_vol and cur_vol.get("from") == ref_vol.get("from")) else 0.0
        score = (
            3.0 * info["entity_hits"]
            + 2.0 * info["fts_hits"]
            + 1.5 * info["fs_hits"]
            + 1.0 * recency
            + 0.5 * same_vol
        )
        scored.append({
            "chapter": ch,
            "title": title,
            "excerpt": raw_text[:RECALL_ITEM_CHARS],
            "fullText": raw_text,
            "why": info["why"][:4],
            "score": round(score, 2),
            "pinned": bool(info["pinned"]),
            "entityHits": info["entity_hits"],
            "volumeFrom": _num((ref_vol or {}).get("from")),
        })

    scored.sort(key=lambda x: (0 if x["pinned"] else 1, -x["score"], -x["chapter"]))

    # 同卷最多 2 条（除非有实体命中或作者固定）
    picked: list[dict[str, Any]] = []
    vol_count: dict[int, int] = {}
    for item in scored:
        vf = item["volumeFrom"]
        if not item["pinned"] and item["entityHits"] == 0 and vf and vol_count.get(vf, 0) >= 2:
            continue
        picked.append(item)
        if vf:
            vol_count[vf] = vol_count.get(vf, 0) + 1
        if len(picked) >= max_items:
            break

    # 按预算裁剪
    dropped = max(0, len(scored) - len(picked))

    def render(items: list[dict[str, Any]], cap: int) -> str:
        lines: list[str] = []
        for it in items:
            why_s = "；".join(it["why"]) or "相关记忆"
            pin_mark = "📌 " if it["pinned"] else ""
            excerpt = it["excerpt"][:cap]
            lines.append(f"- {pin_mark}第{it['chapter']}章《{it['title']}》｜{why_s}\n  {excerpt}")
        return "\n".join(lines)

    rendered = render(picked, RECALL_ITEM_CHARS)
    while len(rendered) > budget and len(picked) > 1:
        # 先丢无实体命中的最低分条
        idx = next((i for i in range(len(picked) - 1, -1, -1) if not picked[i]["pinned"] and picked[i]["entityHits"] == 0), -1)
        if idx < 0:
            idx = next((i for i in range(len(picked) - 1, -1, -1) if not picked[i]["pinned"]), -1)
        if idx < 0:
            break
        picked.pop(idx)
        dropped += 1
        rendered = render(picked, RECALL_ITEM_CHARS)
    if len(rendered) > budget and picked:
        rendered = render(picked, 240)
    if len(rendered) > budget:
        rendered = rendered[:budget]

    if dropped and rendered:
        rendered += f"\n（另 {dropped} 条远章未展开：预算已满）"

    queries = [{"kind": k, "label": c} for k, c in entities[:8]] + [
        {"kind": "term", "label": t} for t in terms if all(t != c for _, c in entities)
    ][:6]
    return {
        "chapter": n,
        "window": window,
        "queries": queries,
        "items": [
            {
                "chapter": it["chapter"],
                "title": it["title"],
                "excerpt": it["excerpt"],
                "why": it["why"],
                "score": it["score"],
                "pinned": it["pinned"],
            }
            for it in picked
        ],
        "chars": len(rendered),
        "budget": budget,
        "dropped": dropped,
        "builtAt": str(meta.get("builtAt") or ""),
        "text": rendered,
    }


def memory_coverage(root: str | os.PathLike, *, current_chapter: int | None = None) -> dict[str, Any]:
    """每章记忆层级（detail / one-line / volume / missing / unwritten），供记忆带 UI 使用。"""
    project = load_project(root) or {}
    index = read_index(root)
    written = {_num(c.get("number")) for c in index if _num(c.get("chars")) > 0}
    by_chapter = load_memory_rows(root)["byChapter"]
    volumes = load_volumes(root)
    target = max(_num(project.get("targetChapters")), max(written) if written else 0)
    cur = _num(current_chapter) or ((max(written) + 1) if written else 1)

    strong_from = max(1, cur - STRONG_RECENT)
    far_from = max(1, strong_from - FAR_LINES)

    chapters: list[dict[str, Any]] = []
    counts = {"detail": 0, "oneLine": 0, "volume": 0, "missing": 0, "unwritten": 0}
    for n in range(1, target + 1):
        if n not in written:
            tier = "unwritten"
            counts["unwritten"] += 1
        elif not _text((by_chapter.get(n) or {}).get("summary")):
            tier = "missing"
            counts["missing"] += 1
        elif n >= strong_from:
            tier = "detail"
            counts["detail"] += 1
        elif n >= far_from:
            tier = "one-line"
            counts["oneLine"] += 1
        else:
            tier = "volume"
            counts["volume"] += 1
        chapters.append({"chapter": n, "tier": tier})

    bid = _book_id(root)
    with db.read_conn() as conn:
        meta = conn.execute(
            "SELECT built_at FROM memory_index_meta WHERE book_id = ?", (bid,),
        ).fetchone()
    return {
        "currentChapter": cur,
        "targetChapters": target,
        "counts": counts,
        "volumes": volumes,
        "chapters": chapters,
        "indexBuiltAt": str(meta["built_at"]) if meta else "",
    }


def foreshadow_origin_excerpts(
    root: str | os.PathLike,
    chapter: int,
    *,
    max_items: int = 4,
    excerpt_chars: int = 260,
) -> tuple[str, int]:
    """L4 伏笔埋设原文摘录：本章到期回收的伏笔，直接把当年埋设章的原文片段摘出来。"""
    n = _num(chapter)
    if n <= 1:
        return "", 0
    rows = fold_foreshadow(read_jsonl(project_path(root, FORESHADOW_FILE)))
    due = [
        r for r in rows
        if r.get("status") == "open"
        and _num(r.get("dueChapter")) == n
        and 0 < _num(r.get("plantedChapter")) < n
    ]
    if not due:
        return "", 0

    blocks: list[str] = []
    for f in due[:max_items]:
        planted = _num(f.get("plantedChapter"))
        name = _text(f.get("name"))
        beat = _text(f.get("plantBeat"))
        try:
            prose = read_chapter(root, planted) or ""
        except FileNotFoundError:
            continue
        if not prose.strip():
            continue
        paras = [p.strip() for p in re.split(r"\n+", prose) if p.strip()]
        keys = [k for k in [name, *_CN_WORD.findall(beat)[:4]] if len(k) >= 2]
        hit = ""
        for p in paras:
            if any(k in p for k in keys):
                hit = p
                break
        if not hit:
            hit = paras[0]
        quote = hit[:excerpt_chars] + ("…" if len(hit) > excerpt_chars else "")
        blocks.append(f"- 伏笔「{name}」第{planted}章埋设原文：\n  「{quote}」")
    return "\n".join(blocks), len(blocks)
