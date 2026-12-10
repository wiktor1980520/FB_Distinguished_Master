#!/usr/bin/env python3
"""王牌智媒后台素材半自动导出（C 方案）

用法：
  python3 yd_export.py login                  # 打开浏览器，人工登录一次，保存登录态
  python3 yd_export.py export 462421          # 用已保存登录态打开剧集页，抓取视频/封面并下载
  python3 yd_export.py export 462421 --headed # 登录态过期时打开可见浏览器重登
  python3 yd_export.py export 462421 --cookie "sid=xxx; token=yyy"
  python3 yd_export.py status                 # 查看已下载素材

文件保存到 assets/<剧ID>/，并在同目录写 manifest.json。
导出后回到 MVP 的「选剧与素材」页点「扫描素材目录并自动登记」即可。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
STATE_PATH = os.path.join(BASE_DIR, ".yd_state.json")
LOGIN_URL = "https://haiwai.yd126.com/"
DETAIL_URL = "https://haiwai.yd126.com/h5/next/abroad/taskDetail?id={id}&taskType=1"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
MEDIA_EXT = (".mp4", ".mov", ".m4v", ".webm", ".m3u8", ".jpg", ".jpeg", ".png", ".webp")
BAD_HOSTS = ("arms-retcode", "alicdn.com", "google-analytics", "googletagmanager", "doubleclick",
             "baidu.com", "sentry", "hotjar", "facebook.com")
BAD_WORDS = ("logo", "icon", "avatar", "sprite", "qrcode", "qr_", "favicon", "loading",
             "placeholder", "r.png", "pixel")
MIN_IMAGE_BYTES = 15000
CT_EXT = {"video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov",
          "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
          "application/vnd.apple.mpegurl": ".m3u8"}


def is_candidate(url: str) -> bool:
    low = url.lower().split("?")[0]
    if any(h in low for h in BAD_HOSTS) or any(w in low for w in BAD_WORDS):
        return False
    if low.endswith(MEDIA_EXT):
        return True
    # CDN 常见无扩展名，用路径关键词兜底（下载时再按 content-type 定扩展名）
    return any(k in low for k in ("/video/", "/videos/", "/cover/", "/poster/", "/material/"))


def log(msg: str) -> None:
    print(msg, flush=True)


def safe_name(url: str, fallback: str) -> str:
    path = urllib.parse.urlparse(url).path
    name = urllib.parse.unquote(os.path.basename(path))
    name = re.sub(r"[^\w.\-]+", "_", name).strip("._")
    if not name:
        name = fallback
    if "." not in name:
        name += ".bin"
    return name


def unique_path(folder: str, name: str) -> str:
    target = os.path.join(folder, name)
    if not os.path.exists(target):
        return target
    stem, ext = os.path.splitext(name)
    i = 2
    while os.path.exists(os.path.join(folder, f"{stem}_{i}{ext}")):
        i += 1
    return os.path.join(folder, f"{stem}_{i}{ext}")


def media_urls_from_text(text: str) -> list:
    text = text.replace("\\/", "/").replace("\\u002F", "/")
    found = re.findall(r"https?://[^\s\"'<>\\]+", text)
    out = []
    for url in found:
        if is_candidate(url):
            out.append(url)
    return out


def save_manifest(folder: str, drama_id: str, page_url: str, files: list, failed: list) -> None:
    data = {
        "drama_id": drama_id,
        "page_url": page_url,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "files": files,
        "failed": failed,
    }
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- Playwright 模式
def require_playwright():
    try:
        from playwright.sync_api import sync_playwright
        return sync_playwright
    except ImportError:
        log("未安装 Playwright。执行：")
        log("  python3 -m pip install playwright")
        log("  python3 -m playwright install chromium")
        log("或改用 --cookie 模式（不需要 Playwright）。")
        sys.exit(1)


def cmd_login(args) -> int:
    sync_playwright = require_playwright()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(user_agent=UA)
        page = context.new_page()
        page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
        log("浏览器已打开。请完成登录，并停留在任意已登录页面，然后回到终端按回车。")
        try:
            input()
        except EOFError:
            log("非交互环境无法等待登录，取消。")
            browser.close()
            return 1
        context.storage_state(path=STATE_PATH)
        page.screenshot(path=os.path.join(BASE_DIR, "login_check.png"))
        browser.close()
    log(f"登录态已保存：{STATE_PATH}")
    return 0


def download_with_context(context, url: str, folder: str, referer: str) -> tuple:
    resp = context.request.get(url, timeout=90000, headers={"Referer": referer, "User-Agent": UA})
    if not resp.ok:
        return None, f"HTTP {resp.status}"
    body = resp.body()
    if not body:
        return None, "空响应"
    ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    name = safe_name(url, f"media_{int(time.time())}")
    if name.lower().endswith(".bin") and ctype in CT_EXT:
        name = name[:-4] + CT_EXT[ctype]
    if (ctype.startswith("image/") or name.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))) \
            and len(body) < MIN_IMAGE_BYTES:
        return None, "疑似图标/埋点，已跳过"
    target = unique_path(folder, name)
    with open(target, "wb") as fh:
        fh.write(body)
    return (os.path.basename(target), len(body)), None


def hls_download(url: str, folder: str, referer: str, cookie_header: str) -> tuple:
    if not shutil.which("ffmpeg"):
        return None, "发现 m3u8，但未安装 ffmpeg"
    stem = os.path.splitext(safe_name(url, "video"))[0]
    name = stem + ".mp4"
    target = unique_path(folder, name)
    headers = f"Referer: {referer}\r\nUser-Agent: {UA}\r\n"
    if cookie_header:
        headers += f"Cookie: {cookie_header}\r\n"
    cmd = ["ffmpeg", "-y", "-headers", headers, "-i", url, "-c", "copy", target]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        return None, f"ffmpeg 失败：{proc.stderr.strip().splitlines()[-1] if proc.stderr else 'unknown'}"
    return (os.path.basename(target), os.path.getsize(target)), None


def cmd_export_playwright(args, url: str) -> int:
    sync_playwright = require_playwright()
    if not os.path.exists(STATE_PATH):
        log("没有找到登录态，请先运行：python3 yd_export.py login")
        return 1
    folder = os.path.join(ASSETS_DIR, str(args.drama_id))
    os.makedirs(folder, exist_ok=True)
    collected = []
    seen = set()

    def add(u: str) -> None:
        if not u or u.startswith(("data:", "blob:")):
            return
        key = u.split("?")[0]
        if key in seen:
            return
        seen.add(key)
        if is_candidate(u):
            collected.append(u)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        context = browser.new_context(storage_state=STATE_PATH, user_agent=UA)
        page = context.new_page()
        page.on("response", lambda r: add(r.url))
        log(f"打开剧集页：{url}")
        page.goto(url, wait_until="networkidle", timeout=90000)
        page.wait_for_timeout(2500)
        for _ in range(6):
            page.mouse.wheel(0, 1400)
            page.wait_for_timeout(500)
        dom = page.eval_on_selector_all(
            "video, video source, img",
            "els => els.map(e => e.currentSrc || e.src || e.getAttribute('src') || '').filter(Boolean)",
        )
        for u in dom:
            if u.startswith("//"):
                u = "https:" + u
            elif u.startswith("/"):
                u = "https://haiwai.yd126.com" + u
            add(u)
        for u in media_urls_from_text(page.content()):
            add(u)
        if "login" in page.url or "passport" in page.url:
            page.screenshot(path=os.path.join(BASE_DIR, "export_debug.png"))
            log("登录态已失效，页面被重定向到登录页。请重新运行 login，或加 --cookie 模式。")
            browser.close()
            return 1
        page.screenshot(path=os.path.join(folder, "page_preview.png"))
        cookie_header = "; ".join(f"{c['name']}={c['value']}" for c in context.cookies())
        files, failed = [], []
        for i, u in enumerate(collected[: args.max_files], 1):
            log(f"[{i}/{min(len(collected), args.max_files)}] {u[:110]}")
            if u.lower().split("?")[0].endswith(".m3u8"):
                got, err = hls_download(u, folder, url, cookie_header)
            else:
                got, err = download_with_context(context, u, folder, url)
            if got:
                files.append({"name": got[0], "bytes": got[1], "url": u})
            else:
                failed.append({"url": u, "error": err})
        browser.close()

    save_manifest(folder, args.drama_id, url, files, failed)
    log("")
    log(f"完成：{len(files)} 个文件，{len(failed)} 个失败 → {folder}")
    if not files:
        log("没有抓到媒体。可能是页面需要手动点开「素材」弹层，用 --headed 观察后再试。")
    log("下一步：在 MVP 的「选剧与素材」页点「扫描素材目录并自动登记」。")
    return 0 if files else 2


# ---------------------------------------------------------------- Cookie 模式
def http_get(url: str, cookie: str, referer: str) -> tuple:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Referer": referer,
        "Cookie": cookie,
        "Accept": "*/*",
    })
    with urllib.request.urlopen(req, timeout=60) as resp:
        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        return resp.read(), ctype


def cmd_export_cookie(args, url: str, cookie: str) -> int:
    folder = os.path.join(ASSETS_DIR, str(args.drama_id))
    os.makedirs(folder, exist_ok=True)
    log(f"Cookie 模式抓取：{url}")
    try:
        raw, _ = http_get(url, cookie, LOGIN_URL)
        html = raw.decode("utf-8", "replace")
    except Exception as exc:
        log(f"页面请求失败：{exc}")
        log("检查 Cookie 是否有效，或改用 Playwright 模式（login + export）。")
        return 1
    urls = media_urls_from_text(html)
    files, failed = [], []
    for i, u in enumerate(urls[: args.max_files], 1):
        log(f"[{i}/{min(len(urls), args.max_files)}] {u[:110]}")
        if u.lower().split("?")[0].endswith(".m3u8"):
            got, err = hls_download(u, folder, url, cookie)
        else:
            try:
                body, ctype = http_get(u, cookie, url)
                name = safe_name(u, f"media_{i}")
                if name.endswith(".bin") and ctype in CT_EXT:
                    name = name[:-4] + CT_EXT[ctype]
                if (ctype.startswith("image/") or name.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))) \
                        and len(body) < MIN_IMAGE_BYTES:
                    got, err = None, "疑似图标/埋点，已跳过"
                else:
                    target = unique_path(folder, name)
                    with open(target, "wb") as fh:
                        fh.write(body)
                    got, err = (os.path.basename(target), len(body)), None
            except Exception as exc:
                got, err = None, str(exc)
        if got:
            files.append({"name": got[0], "bytes": got[1], "url": u})
        else:
            failed.append({"url": u, "error": err})
    save_manifest(folder, args.drama_id, url, files, failed)
    log("")
    log(f"完成：{len(files)} 个文件，{len(failed)} 个失败 → {folder}")
    if not files:
        log("页面 HTML 中没有媒体直链（可能是前端动态加载）。建议用 Playwright 模式。")
    return 0 if files else 2


def cmd_status(args) -> int:
    if not os.path.isdir(ASSETS_DIR):
        log("assets/ 还不存在，尚未导出任何素材。")
        return 0
    for drama in sorted(os.listdir(ASSETS_DIR)):
        folder = os.path.join(ASSETS_DIR, drama)
        if not os.path.isdir(folder):
            continue
        manifest = os.path.join(folder, "manifest.json")
        count = len([f for f in os.listdir(folder) if os.path.isfile(f)])
        extra = ""
        if os.path.exists(manifest):
            with open(manifest, encoding="utf-8") as fh:
                data = json.load(fh)
            extra = f" · {data.get('exported_at', '')} · {len(data.get('files', []))} 条记录"
        log(f"{drama}: {count} 个文件{extra}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="王牌智媒后台素材半自动导出")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_login = sub.add_parser("login", help="人工登录并保存登录态")
    p_login.set_defaults(func=cmd_login)

    p_export = sub.add_parser("export", help="导出某部剧的素材")
    p_export.add_argument("drama_id")
    p_export.add_argument("--url", default="", help="剧集页 URL，默认按剧 ID 拼 taskDetail")
    p_export.add_argument("--cookie", default="", help="直接给 Cookie 字符串（跳过 Playwright）")
    p_export.add_argument("--cookie-file", default="", help="从文件读取 Cookie 字符串")
    p_export.add_argument("--headed", action="store_true", help="显示浏览器窗口，便于观察")
    p_export.add_argument("--max-files", type=int, default=60, help="最多下载文件数")
    p_export.set_defaults(func=None)

    p_status = sub.add_parser("status", help="查看已下载素材")
    p_status.set_defaults(func=cmd_status)

    args = parser.parse_args()
    if args.cmd == "export":
        cookie = args.cookie
        if args.cookie_file:
            with open(args.cookie_file, encoding="utf-8") as fh:
                cookie = fh.read().strip()
        url = args.url or DETAIL_URL.format(id=args.drama_id)
        if cookie:
            return cmd_export_cookie(args, url, cookie)
        return cmd_export_playwright(args, url)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
