"""爆款短剧参考采集器：定时读取企业微信智能表并上传服务端。

首次运行会打开浏览器窗口，人工登录企业微信后自动采集；之后每 30 分钟自动同步。
需要与选剧程序放在同一目录，复用 config.json 里的机器 Token。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import wangpai_client as wc

DEFAULT_HITLIST_URL = (
    "https://doc.weixin.qq.com/smartsheet/s3_AIwAIxRYAP0CNi5yjDoTCQgihOkGm_a"
    "?scode=AGEAtQdGAEYsqlTUaDAaAAEgYLACE&tab=t7rjG1&viewId=v3JwTS"
)
PROFILE_DIR = wc.BASE_DIR / ".state" / "wecom_hitlist_profile"
LOG_FILE = wc.BASE_DIR / ".state" / "logs" / "hitlist_collector.log"
DEBUG_PATH = wc.BASE_DIR / ".state" / "hitlist_debug.json"

TITLE_HINT = re.compile(r"(剧名|短剧|剧集|剧目|任务名称|名称|标题|drama|title)", re.I)
OTHER_HINT = re.compile(
    r"(平台|剧场|排名|热度|指数|播放|集数|上线|日期|题材|类型|标签|语言|rank|heat|hot|score|views|episode)",
    re.I,
)
# 企业微信智能表当前「海外短剧爆款排行榜 / 实时榜单」视图的列头；全选复制时不会带列头，需要补回。
SHEET_CLIPBOARD_HEADERS = [
    "任务名称",
    "剧场",
    "剧上线时间",
    "充值指数",
    "广告指数",
    "综合指数",
    "数据日期",
    "电脑端推广页面",
    "语言",
]
CONTACT_COL_RE = re.compile(
    r"^(vid|s_vid|openid|unionid|corp_id|corp_name|userid|user_id|external_userid|uid|xid|drive_uin|"
    r"user_type|avatar|extern_avatar|mobile|phone|email)$",
    re.I,
)
CONTACT_URL_RE = re.compile(
    r"(member_info|member_mgr|contact|userinfo|user_info|getuser|webdisk|department|permission|collaborator|acl|share)",
    re.I,
)
HEADER_STRONG_RE = re.compile(
    r"(任务名称|剧名|短剧|剧集名|剧目|剧场|平台|综合指数|充值指数|广告指数|热度|排名|title|drama|platform|score)",
    re.I,
)


def _is_ranking_table(table: dict | None) -> bool:
    """只接受真正的短剧榜单表格，拒绝企业成员/联系人列表等非榜单数据。"""
    if not isinstance(table, dict):
        return False
    headers = [str(h).strip() for h in (table.get("headers") or []) if str(h).strip()]
    rows = table.get("rows") or []
    if len(headers) < 2 or not rows:
        return False
    if sum(1 for h in headers if CONTACT_COL_RE.fullmatch(h)) >= 2:
        return False
    if not any(HEADER_STRONG_RE.search(h) for h in headers):
        return False
    title_hit = any(TITLE_HINT.search(h) for h in headers)
    other_hit = any(OTHER_HINT.search(h) for h in headers)
    return bool(title_hit and other_hit)


def _looks_like_header_row(cells: list[str]) -> bool:
    return any(HEADER_STRONG_RE.search(c) for c in cells) and any(
        TITLE_HINT.search(c) or OTHER_HINT.search(c) for c in cells
    )


DATE_CELL_RE = re.compile(r"^\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?$")
NUM_CELL_RE = re.compile(
    r"^[¥￥$€£]?\s*-?\d[\d,]*(?:\.\d+)?\s*(?:万|亿|千|w|k|m|%|次|元)?$", re.I
)


def _looks_like_language(value: str) -> bool:
    v = str(value or "").strip()
    if not v or len(v) > 8:
        return False
    if v in ("中文", "繁体中文", "简体中文", "汉语", "普通话", "粤语"):
        return True
    return v.endswith("语") and all("\u4e00" <= ch <= "\u9fff" for ch in v)


def _loose_number(value) -> float | None:
    s = str(value or "").strip().replace(",", "")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        n = float(m.group(0))
    except Exception:
        return None
    tail = s[m.end():].lower()
    if "亿" in tail:
        n *= 1e8
    elif "万" in tail or "w" in tail:
        n *= 1e4
    elif "千" in tail or "k" in tail:
        n *= 1e3
    elif "m" in tail:
        n *= 1e6
    return n


def _column_profiles(rows: list[list[str]], width: int) -> list[dict]:
    total = max(1, len(rows))
    profiles: list[dict] = []
    for i in range(width):
        vals = [str(r[i] if i < len(r) and r[i] is not None else "").strip() for r in rows]
        vals = [v for v in vals if v]
        cnt = len(vals)
        if not cnt:
            profiles.append({
                "count": 0, "nonempty_ratio": 0.0, "date_ratio": 0.0, "num_ratio": 0.0,
                "lang_ratio": 0.0, "url_ratio": 0.0, "text_ratio": 0.0,
                "distinct": 0, "distinct_ratio": 0.0, "avg_len": 0.0,
            })
            continue
        date_n = sum(1 for v in vals if DATE_CELL_RE.match(v))
        num_n = sum(1 for v in vals if NUM_CELL_RE.match(v))
        lang_n = sum(1 for v in vals if _looks_like_language(v))
        url_n = sum(1 for v in vals if "http://" in v.lower() or "https://" in v.lower() or "www." in v.lower())
        typed_n = min(cnt, date_n + num_n + lang_n + url_n)
        distinct = len(set(vals))
        profiles.append({
            "count": cnt,
            "nonempty_ratio": cnt / total,
            "date_ratio": date_n / cnt,
            "num_ratio": num_n / cnt,
            "lang_ratio": lang_n / cnt,
            "url_ratio": url_n / cnt,
            "text_ratio": max(0.0, (cnt - typed_n) / cnt),
            "distinct": distinct,
            "distinct_ratio": distinct / cnt,
            "avg_len": sum(len(v) for v in vals) / cnt,
        })
    return profiles


def _row_mismatches_profiles(row: list[str], profiles: list[dict]) -> bool:
    mismatch = checked = 0
    for i, p in enumerate(profiles):
        v = str(row[i] if i < len(row) and row[i] is not None else "").strip()
        if not v:
            continue
        checked += 1
        if p["num_ratio"] >= 0.6 and not NUM_CELL_RE.match(v):
            mismatch += 1
        elif p["date_ratio"] >= 0.6 and not DATE_CELL_RE.match(v):
            mismatch += 1
        elif p["lang_ratio"] >= 0.6 and not _looks_like_language(v):
            mismatch += 1
        elif p["text_ratio"] >= 0.8 and p["distinct_ratio"] >= 0.5 and len(v) > 40:
            mismatch += 1
    return checked >= 2 and mismatch >= max(2, checked // 2)


def _table_from_grid(rows: list[list[str]], headers: list[str], strategy: str) -> dict | None:
    width = len(headers)
    out_rows: list[dict] = []
    for cells in rows:
        row = {
            headers[i]: str(cells[i] if i < len(cells) and cells[i] is not None else "").strip()
            for i in range(width)
        }
        if any(str(v).strip() for v in row.values()):
            out_rows.append(row)
    if not out_rows:
        return None
    return {"headers": list(headers), "rows": out_rows, "strategy": strategy}


def _find_sum_triple(rows: list[list[str]], cols: list[int]) -> tuple[int, int, int] | None:
    """在数值列中识别「综合指数 = 充值指数 + 广告指数」这类三列关系。"""
    if len(cols) < 3:
        return None
    values: dict[int, list[float | None]] = {}
    for i in cols:
        values[i] = [_loose_number(r[i] if i < len(r) else "") for r in rows]
    candidates: list[tuple[int, int, int, int]] = []
    for c in cols:
        for ai in range(len(cols)):
            a = cols[ai]
            if a == c:
                continue
            for bi in range(ai + 1, len(cols)):
                b = cols[bi]
                if b == c:
                    continue
                checked = ok = 0
                for k in range(len(rows)):
                    x, y, z = values[a][k], values[b][k], values[c][k]
                    if x is None or y is None or z is None:
                        continue
                    checked += 1
                    if abs((x + y) - z) <= max(0.01, abs(z) * 1e-6) and z >= max(x, y) - 0.01:
                        ok += 1
                if checked >= max(1, int(len(rows) * 0.5)) and ok >= max(1, int(checked * 0.6)):
                    candidates.append((1 if c == max(a, b, c) else 0, c, min(a, b), max(a, b)))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    _is_last, c, a, b = candidates[0]
    return a, b, c


def _infer_table_from_grid(parsed: list[list[str]]) -> dict | None:
    """剪贴板无表头或列结构变化时，按单元格内容推断榜单各列。"""
    rows = [r for r in parsed if any(str(c or "").strip() for c in r)]
    if not rows:
        return None
    width = max(len(r) for r in rows)
    if width < 2 or width > 40:
        return None
    rows = [[str(c or "").strip() for c in r] + [""] * (width - len(r)) for r in rows]
    # 若首行像未识别的表头（与后续列类型明显不符），先丢弃再推断
    if len(rows) >= 3:
        rest_profiles = _column_profiles(rows[1:], width)
        if _row_mismatches_profiles(rows[0], rest_profiles):
            rows = rows[1:]
    if not rows:
        return None
    profiles = _column_profiles(rows, width)
    nonempty = [i for i, p in enumerate(profiles) if p["count"] > 0]
    if len(nonempty) < 2:
        return None

    # 原 9 列模板快速通道，保持既有行为
    if width == len(SHEET_CLIPBOARD_HEADERS) and len(rows) >= 2:
        p = profiles
        if (
            p[0]["text_ratio"] >= 0.6
            and p[3]["num_ratio"] >= 0.5
            and p[4]["num_ratio"] >= 0.5
            and p[5]["num_ratio"] >= 0.5
            and p[2]["date_ratio"] >= 0.4
            and p[6]["date_ratio"] >= 0.4
            and p[8]["lang_ratio"] >= 0.4
        ):
            table = _table_from_grid(rows, list(SHEET_CLIPBOARD_HEADERS), "clipboard")
            if table and _is_ranking_table(table):
                return table

    headers = [f"扩展列{i + 1}" for i in range(width)]
    used: set[int] = set()

    # 语言列
    lang_cols = [i for i in nonempty if profiles[i]["lang_ratio"] >= 0.5]
    if lang_cols:
        idx = max(lang_cols, key=lambda i: profiles[i]["lang_ratio"])
        headers[idx] = "语言"
        used.add(idx)

    # 日期列：上线时间通常变化，数据日期基本固定
    date_cols = [i for i in nonempty if i not in used and profiles[i]["date_ratio"] >= 0.5]
    if len(date_cols) == 1:
        idx = date_cols[0]
        if profiles[idx]["distinct"] <= max(1, int(len(rows) * 0.05)):
            headers[idx] = "数据日期"
        else:
            headers[idx] = "剧上线时间"
        used.add(idx)
    elif len(date_cols) >= 2:
        data_idx = min(date_cols, key=lambda i: (profiles[i]["distinct"], -i))
        release_idx = max(
            (i for i in date_cols if i != data_idx),
            key=lambda i: profiles[i]["distinct"],
        )
        headers[data_idx] = "数据日期"
        headers[release_idx] = "剧上线时间"
        used.update((data_idx, release_idx))

    # 数值列
    num_cols = [i for i in nonempty if i not in used and profiles[i]["num_ratio"] >= 0.6]
    rank_idx = None
    for i in num_cols:
        nums = [_loose_number(r[i]) for r in rows if str(r[i]).strip()]
        if not nums or any(n is None for n in nums):
            continue
        if all(float(n).is_integer() and n >= 0 for n in nums) and len(set(nums)) == len(nums):
            if min(nums) <= max(2, len(nums) * 0.05):
                rank_idx = i
                break
    if rank_idx is not None:
        headers[rank_idx] = "排名"
        used.add(rank_idx)
    numeric_idx = [i for i in num_cols if i != rank_idx]
    assigned_num: dict[int, str] = {}
    triple = _find_sum_triple(rows, numeric_idx)
    if triple:
        a, b, c = triple
        assigned_num[a] = "充值指数"
        assigned_num[b] = "广告指数"
        assigned_num[c] = "综合指数"
    else:
        names = ["充值指数", "广告指数", "综合指数"]
        for k, i in enumerate(numeric_idx):
            if k < len(names):
                assigned_num[i] = names[k]
    for i, name in assigned_num.items():
        headers[i] = name
        used.add(i)

    # 文本列：剧名优先取最靠前的高基数列，避免把简介/推广页当剧名
    text_cols = [
        i for i in nonempty
        if i not in used and i not in assigned_num and profiles[i]["text_ratio"] >= 0.5
    ]
    if not text_cols:
        return None
    qualified = [
        i for i in text_cols
        if profiles[i]["distinct_ratio"] >= 0.3 and profiles[i]["avg_len"] >= 3
    ]
    strong = [i for i in qualified if profiles[i]["avg_len"] >= 5]
    title_idx = (strong or qualified or text_cols)[0]
    headers[title_idx] = "任务名称"
    used.add(title_idx)

    # 剧场/平台：优先取剧名后方的低基数短文本列
    platform_candidates = []
    for i in text_cols:
        if i == title_idx or i in used:
            continue
        p = profiles[i]
        if p["avg_len"] <= 40 and p["distinct_ratio"] <= 0.45:
            platform_candidates.append(i)
    after_title = [i for i in platform_candidates if i > title_idx]
    if after_title:
        platform_idx = after_title[0]
    elif platform_candidates:
        platform_idx = platform_candidates[0]
    else:
        short_cols = [
            i for i in text_cols
            if i != title_idx and i not in used
            and profiles[i]["avg_len"] <= 24 and profiles[i]["distinct_ratio"] <= 0.75
        ]
        platform_idx = short_cols[0] if short_cols else None
    if platform_idx is not None:
        headers[platform_idx] = "剧场"
        used.add(platform_idx)

    # 推广页面：剩余的高基数长文本列
    for i in text_cols:
        if i == title_idx or i in used:
            continue
        p = profiles[i]
        if p["avg_len"] >= 5 and p["distinct_ratio"] >= 0.4:
            headers[i] = "电脑端推广页面"
            used.add(i)
            break

    table = _table_from_grid(rows, headers, "clipboard-infer")
    return table if table and _is_ranking_table(table) else None


def _dedup_headers(raw_headers: list[str], width: int) -> list[str]:
    headers: list[str] = []
    used: dict[str, int] = {}
    for i in range(width):
        h = str(raw_headers[i] if i < len(raw_headers) and raw_headers[i] is not None else "").strip()
        name = h or f"列{i + 1}"
        if name in used:
            used[name] += 1
            name = f"{name}_{used[name]}"
        else:
            used[name] = 1
        headers.append(name)
    return headers


def now_text() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    line = f"{now_text()} {msg}"
    print(line, flush=True)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 2 * 1024 * 1024:
            old = LOG_FILE.with_suffix(".log.1")
            try:
                if old.exists():
                    old.unlink()
                LOG_FILE.rename(old)
            except Exception:
                pass
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- 表格数据解析
def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return str(value).strip()
    if isinstance(value, list):
        return " ".join(x for x in (_cell_text(v) for v in value) if x).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "value", "title", "label", "display_name", "en_name"):
            if key in value and value[key] is not None:
                text = _cell_text(value[key])
                if text:
                    return text
        # 链接/富文本单元格
        for key in ("link", "url", "href"):
            if key in value and value[key]:
                return _cell_text(value[key])
    return ""


def _walk_json(obj, limit: int = 60000):
    """广度优先遍历 JSON，限制节点数避免超大响应拖慢采集。"""
    stack = [obj]
    seen = 0
    while stack and seen < limit:
        cur = stack.pop()
        seen += 1
        yield cur
        if isinstance(cur, dict):
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)


def _collect_field_map(data) -> dict:
    field_map: dict[str, str] = {}
    for node in _walk_json(data):
        if not isinstance(node, dict):
            continue
        for key, value in node.items():
            low = str(key).lower()
            if not isinstance(value, list):
                continue
            if not any(k in low for k in ("field", "column")):
                continue
            for item in value[:500]:
                if not isinstance(item, dict):
                    continue
                fid = ""
                fname = ""
                for k in ("field_id", "fieldId", "column_id", "columnId", "id", "key"):
                    if item.get(k):
                        fid = str(item.get(k))
                        break
                for k in ("field_name", "fieldName", "field_title", "fieldTitle", "column_name", "name", "title", "text"):
                    if item.get(k):
                        fname = _cell_text(item.get(k))
                        break
                if fid and fname:
                    field_map[fid] = fname
        # 直接包含 field_id + field_name 的字段定义
        fid = str(node.get("field_id") or node.get("fieldId") or "")
        fname = _cell_text(node.get("field_name") or node.get("fieldName") or node.get("field_title") or "")
        if fid and fname and fid not in field_map:
            field_map[fid] = fname
    return field_map


def _rows_from_records(records: list, field_map: dict) -> tuple[list[str], list[dict]] | None:
    rows: list[dict] = []
    headers: list[str] = []
    seen_headers: set[str] = set()
    for rec in records[:5000]:
        if not isinstance(rec, dict):
            continue
        vals = None
        for key in ("values", "fields", "cells", "data"):
            if isinstance(rec.get(key), dict):
                vals = rec[key]
                break
        if vals is None:
            # 记录本身就是 {字段名: 值}，排除字段定义/元数据对象
            if any(k in rec for k in ("field_id", "field_name", "record_id", "recordId")):
                continue
            scalar_keys = [k for k, v in rec.items() if not isinstance(v, (dict, list)) or _cell_text(v)]
            if len(scalar_keys) < 2:
                continue
            vals = rec
        row: dict[str, str] = {}
        for k, v in vals.items():
            header = field_map.get(str(k), str(k))
            text = _cell_text(v)
            if header not in seen_headers and len(headers) < 80:
                seen_headers.add(header)
                headers.append(header)
            if text:
                row[header] = text
        if any(str(v).strip() for v in row.values()):
            rows.append(row)
    if not rows or not headers:
        return None
    # 保证每行都有全部列键，便于服务端读取
    full_rows = [{h: r.get(h, "") for h in headers} for r in rows]
    return headers, full_rows


def extract_tables_from_json(data) -> list[dict]:
    """从接口 JSON 中尽量通用地找出表格记录数组。"""
    field_map = _collect_field_map(data)
    out: list[dict] = []
    for node in _walk_json(data):
        if isinstance(node, dict):
            for key, value in node.items():
                if not isinstance(value, list) or len(value) < 1:
                    continue
                low = str(key).lower()
                if any(k in low for k in ("field", "column", "schema", "view", "user", "member", "comment")):
                    continue
                if not all(isinstance(x, dict) for x in value[:3]):
                    continue
                parsed = _rows_from_records(value, field_map)
                if parsed:
                    headers, rows = parsed
                    out.append({"headers": headers, "rows": rows, "strategy": "api"})
        elif isinstance(node, list) and len(node) >= 1 and all(isinstance(x, dict) for x in node[:3]):
            parsed = _rows_from_records(node, field_map)
            if parsed:
                headers, rows = parsed
                out.append({"headers": headers, "rows": rows, "strategy": "api"})
    return out


def _table_score(table: dict) -> int:
    headers = table.get("headers") or []
    rows = table.get("rows") or []
    if not rows or not headers:
        return 0
    hint_cols = sum(1 for h in headers if TITLE_HINT.search(str(h)) or OTHER_HINT.search(str(h)))
    title_cols = sum(1 for h in headers if TITLE_HINT.search(str(h)))
    return len(rows) * max(1, len(headers)) + hint_cols * 1000 + title_cols * 3000


def _pick_best_table(tables: list[dict]) -> dict | None:
    good = [t for t in tables if _is_ranking_table(t)]
    if not good:
        return None
    return max(good, key=_table_score)


def _parse_tsv(text: str) -> dict | None:
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():
        return None
    try:
        reader = csv.reader(io.StringIO(raw), delimiter="\t")
        parsed = [[(c or "").strip() for c in row] for row in reader]
    except Exception:
        parsed = [[(c or "").strip() for c in ln.split("\t")] for ln in raw.split("\n")]
    parsed = [r for r in parsed if any(c for c in r)]
    if not parsed:
        return None
    width = max(len(r) for r in parsed)
    if width < 2:
        return None
    parsed = [r + [""] * (width - len(r)) for r in parsed]
    first = parsed[0]
    if _looks_like_header_row(first):
        headers = _dedup_headers(first, width)
        rows: list[dict] = []
        for cells in parsed[1:]:
            row = {headers[i]: (cells[i] if i < len(cells) else "").strip() for i in range(width)}
            if any(str(v).strip() for v in row.values()):
                rows.append(row)
        if rows:
            table = {"headers": headers, "rows": rows, "strategy": "clipboard"}
            if _is_ranking_table(table):
                return table
    # 剪贴板无表头、列数变化或列头改名时，按列内容推断，兼容榜单视图调整列
    inferred = _infer_table_from_grid(parsed)
    return inferred if inferred and _is_ranking_table(inferred) else None


def _click_grid_cell(page) -> str:
    for sel in (
        '[role="gridcell"]',
        '[role="cell"]',
        ".grid-cell",
        ".smartsheet-cell",
        "td",
        "table tr td",
    ):
        try:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.click(timeout=2000)
                return sel
        except Exception:
            continue
    try:
        loc = page.locator("canvas").first
        if loc.count() > 0:
            box = loc.bounding_box()
            if box and box.get("width", 0) > 10 and box.get("height", 0) > 10:
                page.mouse.click(
                    box["x"] + box["width"] * 0.5,
                    box["y"] + box["height"] * 0.45,
                )
                return "canvas"
    except Exception:
        pass
    for x, y in ((720, 420), (620, 380)):
        try:
            page.mouse.click(x, y)
            return f"xy:{x},{y}"
        except Exception:
            continue
    return ""


def _extract_from_clipboard(page, context, diag: dict | None = None) -> dict | None:
    d = diag if isinstance(diag, dict) else {}
    try:
        try:
            context.grant_permissions(
                ["clipboard-read", "clipboard-write"], origin="https://doc.weixin.qq.com"
            )
        except Exception:
            pass
        try:
            page.evaluate("() => navigator.clipboard.writeText('')")
        except Exception as exc:
            d["clip_clear_err"] = str(exc)[:60]
        clicked = _click_grid_cell(page)
        d["clip_click"] = clicked or "none"
        if clicked:
            page.wait_for_timeout(200)
        # 先点一个单元格，再全选复制；失败时按 Esc 退出编辑态后重试一次
        for attempt in range(2):
            try:
                if attempt == 1:
                    try:
                        page.keyboard.press("Escape")
                    except Exception:
                        pass
                    page.wait_for_timeout(200)
                    clicked = _click_grid_cell(page)
                    if clicked:
                        d["clip_click"] = clicked
                        page.wait_for_timeout(200)
                page.keyboard.press("Control+A")
                page.wait_for_timeout(250 + attempt * 100)
                page.keyboard.press("Control+C")
                text = ""
                deadline = time.time() + 3.0
                while time.time() < deadline:
                    page.wait_for_timeout(300)
                    try:
                        text = page.evaluate("() => navigator.clipboard.readText()") or ""
                    except Exception as exc:
                        d["clip_read_err"] = str(exc)[:60]
                        continue
                    if text.strip():
                        break
                if not text.strip():
                    d["clip_empty_tries"] = int(d.get("clip_empty_tries", 0)) + 1
                    continue
                lines = [ln for ln in text.replace("\r", "").split("\n") if ln.strip()]
                d["clip_len"] = len(text)
                d["clip_rows"] = len(lines)
                d["clip_width"] = max((ln.count("\t") + 1 for ln in lines), default=0)
                d["clip_head"] = re.sub(r"\s+", " ", text.strip())[:80]
                got = _parse_tsv(text)
                if got and _is_ranking_table(got):
                    return got
            except Exception as exc:
                d["clip_err"] = str(exc)[:80]
        return None
    except Exception as exc:
        d["clip_fail"] = str(exc)[:80]
        return None


def _extract_from_dom(page) -> dict | None:
    try:
        raw = page.evaluate(
            """() => {
              const out = [];
              const rows = document.querySelectorAll('table tr, [role="row"]');
              for (const r of rows) {
                const cells = Array.from(r.querySelectorAll('td,th,[role="gridcell"],[role="columnheader"]'))
                  .map(c => (c.innerText || c.textContent || '').trim());
                if (cells.length >= 2 && cells.some(Boolean)) out.push(cells);
                if (out.length > 3000) break;
              }
              return out;
            }"""
        )
        if not raw or len(raw) < 2:
            return None
        width = max(len(r) for r in raw)
        if width < 2:
            return None
        headers = [(raw[0][i] if i < len(raw[0]) else "").strip() or f"列{i + 1}" for i in range(width)]
        rows = []
        for cells in raw[1:]:
            row = {headers[i]: (cells[i] if i < len(cells) else "").strip() for i in range(width)}
            if any(str(v).strip() for v in row.values()):
                rows.append(row)
        if not rows:
            return None
        return {"headers": headers, "rows": rows, "strategy": "dom"}
    except Exception:
        return None


LOGIN_URL_HINTS = ("wwlogin", "/login", "loginpage", "open.work.weixin", "passport", "/auth/")
LOGIN_TEXT_HINTS = (
    "企业身份登录", "切换个人身份登录", "扫码登录", "微信扫码登录", "登录后查看",
    "请先登录", "请登录", "登录已过期", "登录已失效", "登录状态已失效", "登录态失效",
    "重新登录", "登录失效", "会话已过期",
)
ACCESS_HINTS = (
    ("无权限访问", "企业微信文档无权限访问"),
    ("没有访问权限", "企业微信文档无权限访问"),
    ("没有权限", "企业微信文档无权限访问"),
    ("无权限", "企业微信文档无权限访问"),
    ("权限不足", "企业微信文档权限不足"),
    ("申请权限", "企业微信文档需要申请权限"),
    ("访问受限", "企业微信文档访问受限"),
    ("已被删除", "企业微信文档已被删除"),
    ("文档不存在", "企业微信文档不存在"),
    ("分享已失效", "企业微信文档分享链接已失效"),
    ("链接已失效", "企业微信文档分享链接已失效"),
    ("文档已失效", "企业微信文档已失效"),
)


def _clean_snippet(text, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _page_text(page, limit: int = 2000) -> str:
    try:
        text = page.evaluate(
            "(limit) => ((document.body && document.body.innerText) || '').slice(0, limit)",
            limit,
        )
        return _clean_snippet(text, limit)
    except Exception:
        try:
            return _clean_snippet(page.locator("body").inner_text(timeout=3000), limit)
        except Exception:
            return ""


def _page_access_problem(page) -> str:
    try:
        url = (page.url or "").lower()
    except Exception:
        url = ""
    if any(k in url for k in LOGIN_URL_HINTS):
        return "企业微信文档登录态已失效，需要重新登录"
    text = _page_text(page)
    for k in LOGIN_TEXT_HINTS:
        if k in text:
            return "企业微信文档登录态已失效，需要重新登录"
    if len(text) < 200 and ("登录" in text or "扫码" in text):
        return "企业微信文档登录态已失效，需要重新登录"
    for k, label in ACCESS_HINTS:
        if k in text:
            return f"{label}，请检查分享链接权限（页面提示：{text[:50]}）"
    return ""


def _is_login_wall(page) -> bool:
    return "登录" in _page_access_problem(page)


def _page_info(page) -> dict:
    info = {"url": "", "title": "", "body": "", "canvas": 0}
    try:
        info["url"] = page.url or ""
    except Exception:
        pass
    try:
        info["title"] = page.title() or ""
    except Exception:
        pass
    try:
        got = page.evaluate(
            """() => ({
                canvas: document.querySelectorAll('canvas').length,
                body: ((document.body && document.body.innerText) || '').slice(0, 1000)
            })"""
        ) or {}
        info["canvas"] = int(got.get("canvas") or 0)
        info["body"] = _clean_snippet(got.get("body") or "", 1000)
    except Exception:
        pass
    return info


def _save_debug(raw_items: list, tables: list, extra: dict | None = None) -> None:
    try:
        DEBUG_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "saved_at": now_text(),
            "urls": [x.get("url") for x in raw_items],
            "raw": raw_items[:6],
            "tables": [
                {"headers": t.get("headers"), "rows": (t.get("rows") or [])[:3]}
                for t in tables[:5]
            ],
        }
        if extra:
            payload.update(extra)
        DEBUG_PATH.write_text(json.dumps(payload, ensure_ascii=False)[:400000], encoding="utf-8")
    except Exception:
        pass


def _failure_message(page, diag: dict, captured_tables: list[dict], dom_rows: int) -> str:
    info = _page_info(page)
    title = _clean_snippet(info.get("title"), 20) or "-"
    body = _clean_snippet(info.get("body"), 70) or "(空)"
    clip = (
        f"{int(diag.get('clip_len') or 0)}字符/"
        f"{int(diag.get('clip_rows') or 0)}行/"
        f"{int(diag.get('clip_width') or 0)}列"
    )
    head = _clean_snippet(diag.get("clip_head"), 30)
    if head:
        clip += f"「{head}」"
    api_desc = str(len(captured_tables))
    if captured_tables:
        th = captured_tables[-1].get("headers") or []
        if th:
            api_desc += "(" + "/".join(str(x)[:8] for x in th[:3]) + ")"
    msg = (
        "未识别到爆款短剧榜单表格（已忽略企业成员/联系人等非榜单数据）；"
        f"诊断：页面={title}；正文={body}；canvas={info.get('canvas', 0)}；"
        f"剪贴板={clip}；接口表={api_desc}；DOM={dom_rows}行；"
        "已保存 .state/hitlist_debug.json"
    )
    return msg if len(msg) <= 345 else msg[:342] + "…"


def _launch_collect(p, url: str, headless: bool, interactive: bool, debug: bool) -> dict | None:
    from playwright.sync_api import Error as PWError

    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    context = p.chromium.launch_persistent_context(
        user_data_dir=str(PROFILE_DIR),
        headless=headless,
        viewport={"width": 1440, "height": 900},
        user_agent=wc.UA,
        locale="zh-CN",
        args=["--disable-blink-features=AutomationControlled"],
    )
    captured_tables: list[dict] = []
    raw_items: list[dict] = []
    diag: dict = {}
    try:
        def on_response(resp):
            try:
                if resp.status != 200:
                    return
                u = resp.url.lower()
                if any(k in u for k in ("rumt", "aegis", "report", "collect", "beacon", "analytics", "sentry", "monitor")):
                    return
                if CONTACT_URL_RE.search(resp.url):
                    return
                ct = (resp.headers.get("content-type") or "").lower()
                if "json" not in ct and not u.endswith(".json"):
                    return
                data = resp.json()
                tables = extract_tables_from_json(data)
                if tables:
                    captured_tables.extend(tables)
                if debug and len(raw_items) < 6:
                    raw_items.append({"url": resp.url, "data": data})
            except Exception:
                pass

        context.on("response", on_response)
        page = context.pages[0] if context.pages else context.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=90000)
        except Exception as exc:
            if not headless:
                raise
            raise RuntimeError(f"打开文档失败：{str(exc).splitlines()[0][:120]}")
        page.wait_for_timeout(4000)

        problem = _page_access_problem(page)
        if problem and "登录" in problem:
            if not headless and interactive:
                log("检测到需要登录企业微信文档，请在打开的浏览器窗口完成登录（最长等待 10 分钟）…")
                deadline = time.time() + 600
                while time.time() < deadline:
                    try:
                        page.wait_for_timeout(3000)
                        if not _is_login_wall(page):
                            break
                    except PWError:
                        raise RuntimeError("登录窗口已关闭，未完成登录")
                else:
                    raise RuntimeError("等待登录超时（10 分钟）")
                page.wait_for_timeout(3000)
                problem = _page_access_problem(page)
            else:
                raise RuntimeError("登录态无效，需要人工登录企业微信文档")
        if problem:
            raise RuntimeError(problem)

        # 企业微信智能表的真实行只渲染在画布里，接口返回的成员/权限 JSON 不能当榜单；
        # 智能表页面优先通过全选复制拿到当前视图的完整 TSV。
        is_smartsheet = "smartsheet" in url.lower() or "doc.weixin.qq.com" in (page.url or "").lower()
        best = None
        if is_smartsheet:
            deadline = time.time() + 25
            while time.time() < deadline:
                try:
                    info = page.evaluate(
                        "() => ({canvas: document.querySelectorAll('canvas').length,"
                        " body: (document.body && document.body.innerText || '').length})"
                    )
                    diag["canvas"] = int((info or {}).get("canvas") or 0)
                    if info and info.get("canvas", 0) >= 1 and info.get("body", 0) > 80:
                        break
                except Exception:
                    pass
                page.wait_for_timeout(1000)
            page.wait_for_timeout(4500)
            for attempt in range(4):
                if attempt >= 2:
                    problem = _page_access_problem(page)
                    if problem:
                        raise RuntimeError(problem)
                got = _extract_from_clipboard(page, context, diag)
                if got and _is_ranking_table(got):
                    best = got
                    break
                cand = _pick_best_table(captured_tables)
                if cand:
                    best = cand
                    break
                page.wait_for_timeout(1200)
        if best is None:
            deadline = time.time() + 15
            while time.time() < deadline:
                cand = _pick_best_table(captured_tables)
                if cand:
                    best = cand
                    break
                page.wait_for_timeout(1200)
        dom_rows = 0
        if best is None:
            got = _extract_from_dom(page)
            if got:
                dom_rows = len(got.get("rows") or [])
                if _is_ranking_table(got):
                    best = got
        if best is None:
            problem = _page_access_problem(page)
            if problem:
                raise RuntimeError(problem)
            got = _extract_from_clipboard(page, context, diag)
            if got and _is_ranking_table(got):
                best = got
        if best is None:
            try:
                closed = page.is_closed()
            except Exception:
                closed = False
            if closed:
                raise RuntimeError("浏览器页面已被关闭")
            page_info = _page_info(page)
            extra = {
                "diag": diag,
                "page": {
                    "url": page_info.get("url", ""),
                    "title": page_info.get("title", ""),
                    "body": page_info.get("body", "")[:800],
                    "canvas": page_info.get("canvas", 0),
                },
            }
            _save_debug(raw_items, captured_tables, extra)
            try:
                page.screenshot(path=str(DEBUG_PATH.with_suffix(".png")), full_page=False)
            except Exception:
                pass
            raise RuntimeError(_failure_message(page, diag, captured_tables, dom_rows))
        if debug:
            _save_debug(raw_items, captured_tables, {"diag": diag})
        return best
    finally:
        try:
            context.close()
        except Exception:
            pass


def collect_once(interactive: bool = True, debug: bool = False, url: str = DEFAULT_HITLIST_URL) -> dict:
    from playwright.sync_api import sync_playwright

    if not wc.ensure_chromium(log):
        raise RuntimeError("Playwright Chromium 未就绪，请联网后重试")
    with sync_playwright() as p:
        first_error = None
        try:
            got = _launch_collect(p, url, headless=True, interactive=False, debug=debug)
            if got:
                log(f"后台读取成功：{len(got.get('rows') or [])} 行，策略={got.get('strategy')}")
                return got
        except Exception as exc:
            first_error = exc
            log(f"后台读取未完成：{exc}")
        if not interactive:
            raise RuntimeError(str(first_error or "后台读取失败"))
        log("切换到可视浏览器模式（首次使用需要登录企业微信）…")
        got = _launch_collect(p, url, headless=False, interactive=True, debug=debug)
        if not got:
            raise RuntimeError("读取失败，未提取到表格数据")
        log(f"读取成功：{len(got.get('rows') or [])} 行，策略={got.get('strategy')}")
        return got


# ---------------------------------------------------------------- 上传
def _post_ingest(base_url: str, token: str, payload: dict, timeout: int = 60) -> dict:
    req = urllib.request.Request(
        base_url.rstrip("/") + "/api/hitlist/ingest",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "User-Agent": wc.UA,
            "Content-Type": "application/json",
            "X-Api-Token": token,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "ignore")[:200]
        except Exception:
            pass
        raise RuntimeError(f"服务端返回 HTTP {exc.code}：{detail}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="王牌智媒爆款短剧参考采集器")
    parser.add_argument("--once", action="store_true", help="只采集一次后退出")
    parser.add_argument("--debug", action="store_true", help="保存接口调试数据")
    parser.add_argument("--no-login-window", action="store_true", help="只后台读取，不自动弹登录窗口")
    parser.add_argument("--interval", type=int, default=0, help="采集间隔（分钟，默认 30）")
    parser.add_argument("--url", default="", help="智能表链接")
    parser.add_argument("--base-url", default="", help="服务端地址")
    parser.add_argument("--token", default="", help="机器 Token（默认读取同目录 config.json）")
    args = parser.parse_args(argv)

    cfg = wc.load_config()
    base_url = (args.base_url or str(cfg.get("base_url") or wc.DEFAULT_BASE)).rstrip("/")
    token = (
        args.token
        or str(cfg.get("hitlist_api_token") or "")
        or str(cfg.get("client_token") or "")
        or os.environ.get("WANGPAI_CLIENT_TOKEN", "")
    ).strip()
    url = (args.url or str(cfg.get("hitlist_url") or "") or DEFAULT_HITLIST_URL).strip()
    interval_min = args.interval or int(cfg.get("hitlist_interval_min") or 30)
    interval_min = max(1, interval_min)
    log(f"爆款参考采集器启动：间隔 {interval_min} 分钟，服务端 {base_url}")
    if not token:
        log(
            "缺少机器 Token：请把本程序与选剧程序放在同一目录（共用 config.json），"
            "或先用客户端完成机器注册，也可通过 --token 指定。"
        )
        return 2

    while True:
        started = time.time()
        try:
            result = collect_once(
                interactive=not args.no_login_window,
                debug=args.debug,
                url=url,
            )
            rows = result.get("rows") or []
            headers = result.get("headers") or []
            if not _is_ranking_table(result):
                raise RuntimeError("采集结果不是爆款短剧榜单表格，已停止上传")
            payload = {
                "source": "wecom_smartsheet",
                "doc_url": url,
                "fetched_at": now_text(),
                "columns": headers,
                "rows": rows,
            }
            resp = _post_ingest(base_url, token, payload)
            log(
                f"上传成功：{len(rows)} 行 × {len(headers)} 列，策略={result.get('strategy')}；"
                f"{'内容无变化，已刷新采集时间' if resp.get('unchanged') else '已生成新快照 #' + str(resp.get('snapshot_id') or '-')}"
                + (f"（忽略无效行 {resp.get('skipped')}）" if resp.get("skipped") else "")
            )
            if args.once:
                return 0
        except Exception as exc:
            log(f"采集失败：{exc}")
            try:
                _post_ingest(
                    base_url,
                    token,
                    {
                        "source": "wecom_smartsheet",
                        "doc_url": url,
                        "fetched_at": now_text(),
                        "status": "error",
                        "error": str(exc)[:350],
                    },
                    timeout=20,
                )
            except Exception as post_exc:
                log(f"上报采集错误状态失败：{post_exc}")
            if args.once:
                return 1
        elapsed = time.time() - started
        wait_sec = max(30, int(interval_min * 60 - elapsed))
        log(f"下次采集约在 {wait_sec // 60} 分钟后")
        try:
            time.sleep(wait_sec)
        except KeyboardInterrupt:
            log("收到退出信号，采集器已停止")
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
