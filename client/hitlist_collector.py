"""爆款短剧参考采集器：定时读取企业微信智能表并上传服务端。

首次运行会打开浏览器窗口，人工登录企业微信后自动采集；之后每 30 分钟自动同步。
需要与选剧程序放在同一目录，复用 config.json 里的机器 Token。
"""
from __future__ import annotations

import argparse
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
    lines = [ln for ln in str(text or "").replace("\r", "").split("\n") if ln.strip()]
    if len(lines) < 1:
        return None
    parsed = [ln.split("\t") for ln in lines]
    width = max(len(r) for r in parsed)
    if width < 2:
        return None
    parsed = [r + [""] * (width - len(r)) for r in parsed]
    first = [(c or "").strip() for c in parsed[0]]
    if not _looks_like_header_row(first):
        # 智能表全选复制只有数据行；仅当列数与官方模板完全一致时补回列头，避免把其它表误认成榜单
        if width != len(SHEET_CLIPBOARD_HEADERS):
            return None
        parsed.insert(0, list(SHEET_CLIPBOARD_HEADERS))
    else:
        parsed[0] = first
    raw_headers = [(parsed[0][i] if i < len(parsed[0]) else "").strip() for i in range(width)]
    if not any(raw_headers):
        return None
    headers: list[str] = []
    used: dict[str, int] = {}
    for i, h in enumerate(raw_headers):
        name = h or f"列{i + 1}"
        if name in used:
            used[name] += 1
            name = f"{name}_{used[name]}"
        else:
            used[name] = 1
        headers.append(name)
    rows: list[dict] = []
    for cells in parsed[1:]:
        row = {headers[i]: (cells[i] if i < len(cells) else "").strip() for i in range(width)}
        if any(str(v).strip() for v in row.values()):
            rows.append(row)
    if not rows:
        return None
    table = {"headers": headers, "rows": rows, "strategy": "clipboard"}
    return table if _is_ranking_table(table) else None


def _extract_from_clipboard(page, context) -> dict | None:
    try:
        try:
            context.grant_permissions(
                ["clipboard-read", "clipboard-write"], origin="https://doc.weixin.qq.com"
            )
        except Exception:
            pass
        # 先点一个单元格，再全选复制；不同版本 UI 选择器都尝试一下
        clicked = False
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
                    loc.click(timeout=3000)
                    clicked = True
                    break
            except Exception:
                continue
        if not clicked:
            for x, y in ((720, 420), (620, 380)):
                try:
                    page.mouse.click(x, y)
                    page.wait_for_timeout(250)
                    clicked = True
                    break
                except Exception:
                    continue
        try:
            page.evaluate("() => navigator.clipboard.writeText('')")
        except Exception:
            pass
        page.keyboard.press("Control+A")
        page.wait_for_timeout(300)
        page.keyboard.press("Control+C")
        page.wait_for_timeout(1500)
        text = page.evaluate("() => navigator.clipboard.readText()")
        got = _parse_tsv(text)
        return got if got and _is_ranking_table(got) else None
    except Exception:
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


def _is_login_wall(page) -> bool:
    try:
        if any(k in (page.url or "").lower() for k in ("wwlogin", "/login", "open.work.weixin")):
            return True
        text = (page.locator("body").inner_text(timeout=4000) or "").strip()
        if "企业身份登录" in text or "切换个人身份登录" in text:
            return True
        if ("登录" in text or "扫码" in text) and len(text) < 180:
            return True
    except Exception:
        pass
    return False


def _save_debug(raw_items: list, tables: list) -> None:
    try:
        DEBUG_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "saved_at": now_text(),
            "urls": [x.get("url") for x in raw_items],
            "raw": raw_items[:6],
            "tables": [{"headers": t.get("headers"), "rows": (t.get("rows") or [])[:3]} for t in tables[:5]],
        }
        DEBUG_PATH.write_text(json.dumps(payload, ensure_ascii=False)[:400000], encoding="utf-8")
    except Exception:
        pass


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

        if _is_login_wall(page):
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
            else:
                raise RuntimeError("登录态无效，需要人工登录企业微信文档")

        # 企业微信智能表的真实行只渲染在画布里，接口返回的成员/权限 JSON 不能当榜单；
        # 智能表页面优先通过全选复制拿到当前视图的完整 TSV。
        is_smartsheet = "smartsheet" in url.lower() or "doc.weixin.qq.com" in (page.url or "").lower()
        best = None
        if is_smartsheet:
            deadline = time.time() + 20
            while time.time() < deadline:
                try:
                    info = page.evaluate(
                        "() => ({canvas: document.querySelectorAll('canvas').length,"
                        " body: (document.body && document.body.innerText || '').length})"
                    )
                    if info and info.get("canvas", 0) >= 1 and info.get("body", 0) > 80:
                        break
                except Exception:
                    pass
                page.wait_for_timeout(1000)
            page.wait_for_timeout(5000)
            for _attempt in range(3):
                got = _extract_from_clipboard(page, context)
                if got and _is_ranking_table(got):
                    best = got
                    break
                page.wait_for_timeout(1500)
        if best is None:
            deadline = time.time() + 15
            while time.time() < deadline:
                cand = _pick_best_table(captured_tables)
                if cand:
                    best = cand
                    break
                page.wait_for_timeout(1200)
        if best is None:
            got = _extract_from_dom(page)
            if got and _is_ranking_table(got):
                best = got
        if best is None:
            got = _extract_from_clipboard(page, context)
            if got and _is_ranking_table(got):
                best = got
        if best is None:
            _save_debug(raw_items, captured_tables)
            raise RuntimeError(
                "未识别到爆款短剧榜单表格（已忽略企业成员/联系人等非榜单数据）；"
                "可加 --debug 重新运行，并把 .state/hitlist_debug.json 发给技术支持"
            )
        if debug:
            _save_debug(raw_items, captured_tables)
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
