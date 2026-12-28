#!/usr/bin/env python3
"""海外短剧分发客户端（Windows 桌面 GUI，本地模式）

本地拉取素材 → 自动入库 → 生成本地文案队列 → 浏览器自动发布 Facebook Reel。

依赖：
  python -m pip install playwright
  python -m playwright install chromium
  （可选）ffmpeg，用于把 m3u8 合并成 mp4

运行：
  python wangpai_client.py
"""
import hashlib
import hmac
import base64
import ctypes
import json
import os
import platform
import queue
import random
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import tkinter as tk
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

# 精简运行环境模式由启动器通过环境变量传入程序所在目录（.state/downloads/local_dramas 仍放程序目录）；
# 直接运行源码或旧版独立 exe 时沿用原逻辑。
_ENV_APP_DIR = os.environ.get("WANGPAI_APP_DIR", "").strip()
BASE_DIR = (
    Path(_ENV_APP_DIR).expanduser().resolve()
    if _ENV_APP_DIR
    else (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent
    )
)
# 固定 Playwright 浏览器目录。部分机器设置了 PLAYWRIGHT_BROWSERS_PATH=0，
# Playwright 会去 exe 的临时解压目录（_MEI...）找浏览器，导致
# 「Executable doesn't exist at ...\_MEI...\chrome.exe」。
# 新机器默认把浏览器放在程序目录（安装到 D 盘即可不占系统盘）；
# 老机器若用户目录下已有 Chromium，继续沿用，避免升级后重新下载。
def _pick_pw_browsers_dir() -> Path:
    local_dir = BASE_DIR / ".state" / "ms-playwright"
    try:
        if local_dir.is_dir() and any(local_dir.iterdir()):
            return local_dir
    except Exception:
        pass
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        legacy = Path(local_appdata) / "ms-playwright"
        try:
            if legacy.is_dir() and any(legacy.iterdir()):
                return legacy
        except Exception:
            pass
    return local_dir


PW_BROWSERS_DIR = _pick_pw_browsers_dir()
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(PW_BROWSERS_DIR)
APP_ROLE = "publish"  # pull = 选剧程序；publish = 发布程序
ROLE_LABELS = {"pull": "选剧程序", "publish": "发布程序"}
CLIENT_VERSION = "2026-12-28.82"
PC_TYPE_LABELS = {"cloud_pc": "云电脑", "cloud_host": "云主机", "physical": "实体电脑"}
PC_TYPE_BY_LABEL = {v: k for k, v in PC_TYPE_LABELS.items()}
DEFAULT_PC_TYPE = "cloud_pc"
MAX_AGENT_SLOTS = 8  # 单机并发槽位上限（服务端 /api/agent/jobs 的 limit 上限同步为 8）
STATE_PATH = BASE_DIR / ".state" / "auth.json"
FB_STATE_DIR = BASE_DIR / ".state" / "fb_profile"  # 旧版单环境，保留兼容
FB_PROFILES_DIR = BASE_DIR / ".state" / "fb_profiles"  # 旧版本地环境目录，保留迁移兼容
BROWSER_ENVS_DIR = BASE_DIR / ".state" / "browser_envs"  # 全局环境编号目录 env_000123
ENV_LOCKS_DIR = BASE_DIR / ".state" / "env_locks"
ENV_META_FILE = "env_meta.json"
PAGE_CREATE_STATE = BASE_DIR / ".state" / "page_creation.json"
LOCAL_DRAMA_DIR = BASE_DIR / "local_dramas"  # 自制剧监控根目录
LOCAL_IMPORT_STATE = BASE_DIR / ".state" / "local_import.json"
# 服务端只识别 ep<数字>.<视频扩展名> 作为分集，本地目录必须遵循同样命名
LOCAL_DRAMA_VIDEO_RE = re.compile(r"^ep0*(\d+)\.(mp4|mov|webm|m4v)$", re.I)
# 本地剧 info.json 可选语言（与后台主页语言分类一致）
LOCAL_DRAMA_LANGUAGES = ("英语", "繁体中文", "中文", "阿拉伯语", "日语", "西班牙语", "韩语", "泰语")
FIRST_COMMENT_QUEUE = BASE_DIR / ".state" / "first_comments.json"
_FIRST_COMMENT_QUEUE_LOCK = threading.Lock()
PROFILE_CACHE = BASE_DIR / ".state" / "profile.json"
DOWNLOAD_DIR = BASE_DIR / "downloads"
CONFIG_PATH = BASE_DIR / "config.json"
LOCAL_DB = BASE_DIR / ".state" / "wangpai.db"
POLICY_PATH = BASE_DIR / ".state" / "policy.json"
AUTO_SELECT_STATE_PATH = BASE_DIR / ".state" / "auto_select.json"
HITLIST_CACHE_PATH = BASE_DIR / ".state" / "hitlist.json"
LOG_DIR = BASE_DIR / ".state" / "logs"
LOG_PENDING = LOG_DIR / "pending.jsonl"
LOG_RETENTION_DAYS = 15  # 本地日志保留天数，超期在启动时和运行中定期直接删除
LOG_UI_MAX_LINES = 2000
LOG_FILE_MAX_BYTES = 2 * 1024 * 1024

PLATFORM_LABELS = {
    "facebook_profile": "FB 个人主页",
    "facebook_page": "FB 主页（已建）",
}
ACCOUNT_STATUS_LABELS = {
    "active": "正常",
    "invalid": "不可用",
    "pending": "待校验",
    "provisioning": "下发中",
    "manual": "待人工处理",
    "disabled": "已停用",
    "inactive": "已停用",
    "login_required": "登录失效",
    "checkpoint": "需验证",
}
# 服务端账号状态：停用/待人工处理等由服务端优先下发，覆盖本机列表显示
_SERVER_ACCOUNT_STATUSES = {
    "active", "pending", "provisioning", "manual", "disabled", "inactive",
}
_SERVER_MANAGED_ACCOUNT_STATUSES = {
    "pending", "provisioning", "manual", "disabled", "inactive",
}
POST_STATUS_LABELS = {
    "draft": "待发布",
    "published": "已发布",
    "failed": "失败",
}

DEFAULT_BASE = "https://wp.1024byte.net"
# 精简模式：由小型启动器加载共享运行环境执行程序目录下 .state/app/<role>/wangpai_client.py；
# 程序更新只需下载几百 KB 的 app zip，不再重复下载 Python/Playwright 运行环境。
THIN_MODE = bool(
    os.environ.get("WANGPAI_LAUNCHER", "").strip()
    or os.environ.get("WANGPAI_RUNTIME_DIR", "").strip()
)
UPDATE_URL = (
    f"{DEFAULT_BASE}/download/thin/version.json"
    if THIN_MODE
    else f"{DEFAULT_BASE}/download/version.json"
)


def update_exe_url(role: str | None = None) -> str:
    """旧版独立 exe 的更新地址（保留兼容）。"""
    return f"{DEFAULT_BASE}/download/wangpai-{role or APP_ROLE}.exe"


def update_app_url(role: str | None = None) -> str:
    """精简模式的程序包更新地址（zip，仅包含程序脚本）。"""
    return f"{DEFAULT_BASE}/download/thin/fastdrama-{role or APP_ROLE}-app.zip"


def fetch_thin_app_files() -> tuple[bytes, dict[str, bytes]]:
    """下载精简模式 app zip，并取出白名单内的脚本（主程序 + 爆款采集器）。"""
    import io
    import zipfile

    req = urllib.request.Request(
        update_app_url(APP_ROLE) + f"?t={int(time.time())}", headers={"User-Agent": UA}
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    if len(data) < 50 * 1024:
        raise RuntimeError("更新包不完整，请稍后重试")
    allowed = {"wangpai_client.py", "hitlist_collector.py"}
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            base = os.path.basename(name.replace("\\", "/"))
            if base in allowed and base not in files:
                files[base] = zf.read(name)
    if "wangpai_client.py" not in files:
        raise RuntimeError("更新包缺少程序文件")
    for base, code in files.items():
        compile(code, base, "exec")
    return data, files


def _load_hitlist_collector():
    """优先加载程序目录下的新版采集器；精简模式缺失时自动从 app 包补齐。"""
    local = Path(__file__).resolve().parent / "hitlist_collector.py"
    if not local.is_file() and THIN_MODE:
        try:
            _data, files = fetch_thin_app_files()
            code = files.get("hitlist_collector.py")
            if code:
                local.parent.mkdir(parents=True, exist_ok=True)
                tmp = local.with_name(f"hitlist_collector.{int(time.time())}.tmp")
                tmp.write_bytes(code)
                os.replace(tmp, local)
        except Exception:
            pass
    if local.is_file():
        prev_collector = sys.modules.get("hitlist_collector")
        try:
            import importlib.util

            if "wangpai_client" not in sys.modules:
                sys.modules["wangpai_client"] = sys.modules[__name__]
            spec = importlib.util.spec_from_file_location("hitlist_collector", local)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                sys.modules["hitlist_collector"] = mod
                spec.loader.exec_module(mod)
                return mod
        except Exception:
            if prev_collector is not None:
                sys.modules["hitlist_collector"] = prev_collector
            else:
                sys.modules.pop("hitlist_collector", None)
    import hitlist_collector as hc

    return hc


MACHINE_NAME = (os.environ.get("COMPUTERNAME") or socket.gethostname()).strip() or "unknown"
LOGIN_URL = "https://haiwai.yd126.com/"
HOME_URL = "https://haiwai.yd126.com/h5/next/abroad/home"
DETAIL_URL = "https://haiwai.yd126.com/h5/next/abroad/taskDetail?id={id}&taskType=1"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
# 封面首帧合成：Playwright 自带 ffmpeg 不支持 MP4/H.264，首次使用时从服务端下载完整版
FULL_FFMPEG_TOOL_DIR = BASE_DIR / ".state" / "tools"
FULL_FFMPEG_PATH = FULL_FFMPEG_TOOL_DIR / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
FFMPEG_TOOL_URL = f"{DEFAULT_BASE}/download/tools/ffmpeg-win64.zip"
COVER_FIRST_FRAME_SECONDS = 0.5
MEDIA_EXT = (".mp4", ".mov", ".m4v", ".webm", ".m3u8", ".jpg", ".jpeg", ".png", ".webp")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm")
EPISODES = (1, 2, 3)  # 每部剧固定拉取前 3 集
BAD_HOSTS = (
    "arms-retcode",
    "alicdn.com",
    "google-analytics",
    "googletagmanager",
    "doubleclick",
    "baidu.com",
    "sentry",
    "hotjar",
    "facebook.com",
)
BAD_WORDS = (
    "logo",
    "icon",
    "avatar",
    "sprite",
    "qrcode",
    "qr_",
    "favicon",
    "loading",
    "placeholder",
    "r.png",
    "pixel",
    "/_next/static/",
)
MIN_IMAGE_BYTES = 15000
CT_EXT = {
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/vnd.apple.mpegurl": ".m3u8",
}

try:
    import tkinter as _tk  # noqa: F401
except ImportError:  # pragma: no cover
    raise SystemExit("当前 Python 未包含 tkinter，请安装带 Tk 的 Python。")

LOGIN_HINT = (
    "没有保存的登录态。请先点【登录王牌智媒】，在弹出的浏览器里登录，\n"
    "然后回到本窗口点【已登录，保存登录态】。"
)


# ---------------------------------------------------------------- 工具
def is_candidate(url: str) -> bool:
    low = url.lower().split("?")[0]
    if any(h in low for h in BAD_HOSTS) or any(w in low for w in BAD_WORDS):
        return False
    if low.endswith(MEDIA_EXT):
        return True
    return any(k in low for k in ("/video/", "/videos/", "/cover/", "/poster/", "/material/"))


def normalize_fb_url(raw: str) -> str:
    """FB 主页 URL 归一化，与服务端保持一致的幂等口径。"""
    text = (raw or "").strip()
    if not text:
        return ""
    try:
        u = urllib.parse.urlparse(text)
        if not u.scheme or not u.netloc:
            return text.rstrip("/")
        if u.path.rstrip("/") == "/profile.php":
            pid = urllib.parse.parse_qs(u.query).get("id", [""])[0]
            return f"{u.scheme}://{u.netloc}/profile.php" + (f"?id={pid}" if pid else "")
        return f"{u.scheme}://{u.netloc}{u.path.rstrip('/')}"
    except Exception:
        return text.rstrip("/")


def safe_name(url: str, fallback: str) -> str:
    path = urllib.parse.urlparse(url).path
    name = urllib.parse.unquote(os.path.basename(path))
    name = re.sub(r"[^\w.\-]+", "_", name).strip("._")
    if not name:
        name = fallback
    if "." not in name:
        name += ".bin"
    return name


def unique_path(folder: Path, name: str) -> Path:
    target = folder / name
    if not target.exists():
        return target
    stem, ext = os.path.splitext(name)
    i = 2
    while (folder / f"{stem}_{i}{ext}").exists():
        i += 1
    return folder / f"{stem}_{i}{ext}"


def media_urls_from_text(text: str) -> list:
    text = text.replace("\\/", "/").replace("\\u002F", "/")
    return [u for u in re.findall(r"https?://[^\s\"'<>\\]+", text) if is_candidate(u)]


def promo_urls_from_text(text: str) -> list:
    text = text.replace("\\/", "/")
    urls = re.findall(r"https?://abroad\.yd126\.com/ab_short/[A-Za-z0-9/_\-.?=&%]+", text)
    seen, out = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out[:6]


def human_size(n: int) -> str:
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n} B"


def _reel_cover_font(size: int):
    """优先使用系统粗体字体绘制 EP 标签；不可用时退回 PIL 默认字体。"""
    try:
        from PIL import ImageFont
    except Exception:
        return None
    windir = Path(os.environ.get("WINDIR") or r"C:\Windows")
    candidates = [
        windir / "Fonts" / "ariblk.ttf",
        windir / "Fonts" / "arialbd.ttf",
        windir / "Fonts" / "segoeuib.ttf",
        windir / "Fonts" / "msyhbd.ttc",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/Library/Fonts/Arial Bold.ttf"),
    ]
    for path in candidates:
        try:
            if path.is_file():
                return ImageFont.truetype(str(path), size=size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        try:
            return ImageFont.load_default()
        except Exception:
            return None


def make_reel_cover_with_ep_label(cover_path: Path, part: int,
                                  out_path: Path | None = None) -> Path | None:
    """在剧集封面上绘制 EPxx 标识，输出适合上传的 JPEG 文件；失败返回 None。"""
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return None
    src = Path(cover_path)
    if not src.is_file():
        return None
    label = f"EP{max(1, int(part)):02d}"
    target = Path(out_path) if out_path else src.parent / f"reel_cover_ep{max(1, int(part)):02d}.jpg"
    try:
        with Image.open(src) as im:
            base = im.convert("RGBA")
    except Exception:
        return None
    try:
        w, h = base.size
        if w < 8 or h < 8:
            return None
        min_side = min(w, h)
        font_size = max(20, int(min_side * 0.075))
        font = _reel_cover_font(font_size)
        if font is None:
            return None
        probe = ImageDraw.Draw(base)
        bbox = probe.textbbox((0, 0), label, font=font)
        tw, th = max(1, bbox[2] - bbox[0]), max(1, bbox[3] - bbox[1])
        pad_x = max(8, int(font_size * 0.28))
        pad_y = max(6, int(font_size * 0.16))
        badge_w = tw + pad_x * 2
        badge_h = th + pad_y * 2
        # 竖版封面在 Reels 主页宫格会被裁成中间正方形；标识放在正方形左下安全区，避免遮挡人物
        safe_top = max(0, (h - w) // 2) if h > w else 0
        square_bottom = safe_top + min(w, h)
        margin_x = max(10, int(w * 0.03))
        x = margin_x
        y = max(4, square_bottom - max(8, int(min_side * 0.015)) - badge_h)
        radius = max(8, int(font_size * 0.34))
        layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        border = max(2, int(font_size * 0.045))
        draw.rounded_rectangle(
            [x, y, x + badge_w, y + badge_h],
            radius=radius,
            fill=(8, 10, 16, 214),
            outline=(255, 255, 255, 235),
            width=border,
        )
        # 左侧强调色条，提升封面识别度
        accent_w = max(4, int(font_size * 0.11))
        draw.rounded_rectangle(
            [x + border, y + border, x + border + accent_w, y + badge_h - border],
            radius=max(2, accent_w // 2),
            fill=(255, 196, 46, 235),
        )
        draw.text(
            (x + pad_x - bbox[0] + accent_w // 2, y + pad_y - bbox[1]),
            label,
            font=font,
            fill=(255, 255, 255, 255),
        )
        alpha = layer.getchannel("A").point(lambda a: int(a * 0.5))
        layer.putalpha(alpha)
        out = Image.alpha_composite(base, layer).convert("RGB")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.suffix.lower() in (".jpg", ".jpeg"):
            out.save(target, "JPEG", quality=93, optimize=True)
        else:
            out.save(target)
        return target
    except Exception:
        return None


def make_reel_lead_image(cover_path: Path, part: int,
                         out_path: Path | None = None,
                         size: tuple[int, int] = (1080, 1920)) -> Path | None:
    """封面居中裁切铺满 9:16 全屏，重绘 EPxx 标识到安全区（无模糊、无黑边）。"""
    try:
        from PIL import Image, ImageDraw, ImageOps
    except Exception:
        return None
    src = Path(cover_path)
    if not src.is_file():
        return None
    num = max(1, int(part))
    target = Path(out_path) if out_path else src.parent / f"reel_lead_ep{num:02d}.jpg"
    try:
        if target.is_file() and target.stat().st_size >= 1024 and target.stat().st_mtime >= src.stat().st_mtime:
            return target
    except OSError:
        pass
    try:
        with Image.open(src) as raw:
            raw_img = raw.convert("RGB")
        W, H = int(size[0]), int(size[1])
        resample = getattr(Image, "Resampling", Image).LANCZOS
        # 3:4 封面居中裁切铺满 9:16 全屏，不留黑边、不做模糊
        canvas = ImageOps.fit(raw_img, (W, H), method=resample, centering=(0.5, 0.5)).convert("RGBA")
        label = f"EP{num:02d}"
        font_size = max(24, int(min(W, H) * 0.075))
        font = _reel_cover_font(font_size)
        if font is None:
            return None
        probe = ImageDraw.Draw(canvas)
        bbox = probe.textbbox((0, 0), label, font=font)
        tw, th = max(1, bbox[2] - bbox[0]), max(1, bbox[3] - bbox[1])
        pad_x = max(8, int(font_size * 0.28))
        pad_y = max(6, int(font_size * 0.16))
        badge_w = tw + pad_x * 2
        badge_h = th + pad_y * 2
        # 竖版 9:16 在 Reels 主页宫格会裁成中间正方形，标识放在正方形左下安全区，避开人物面部
        safe_top = max(0, (H - W) // 2) if H > W else 0
        square_bottom = safe_top + min(W, H)
        x = max(12, int(W * 0.03))
        y = max(12, square_bottom - max(8, int(min(W, H) * 0.015)) - badge_h)
        radius = max(8, int(font_size * 0.34))
        layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        border = max(2, int(font_size * 0.045))
        draw.rounded_rectangle(
            [x, y, x + badge_w, y + badge_h],
            radius=radius,
            fill=(8, 10, 16, 214),
            outline=(255, 255, 255, 235),
            width=border,
        )
        accent_w = max(4, int(font_size * 0.11))
        draw.rounded_rectangle(
            [x + border, y + border, x + border + accent_w, y + badge_h - border],
            radius=max(2, accent_w // 2),
            fill=(255, 196, 46, 235),
        )
        draw.text(
            (x + pad_x - bbox[0] + accent_w // 2, y + pad_y - bbox[1]),
            label,
            font=font,
            fill=(255, 255, 255, 255),
        )
        # 整个标识整体降到 50% 不透明度，避免遮挡人物/封面内容
        alpha = layer.getchannel("A").point(lambda a: int(a * 0.5))
        layer.putalpha(alpha)
        out = Image.alpha_composite(canvas, layer).convert("RGB")
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.stem}.part{target.suffix}")
        out.save(tmp, "JPEG", quality=93, optimize=True)
        tmp.replace(target)
        return target
    except Exception:
        return None


_FFMPEG_SUPPORT_CACHE: dict = {}
_FFMPEG_DOWNLOAD_LOCK = threading.Lock()


def _ffmpeg_supports_mp4(exe: str) -> bool:
    if not exe or not Path(exe).is_file():
        return False
    if exe in _FFMPEG_SUPPORT_CACHE:
        return bool(_FFMPEG_SUPPORT_CACHE[exe])
    ok = False
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        r1 = subprocess.run(
            [exe, "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=12, creationflags=flags,
        )
        r2 = subprocess.run(
            [exe, "-hide_banner", "-formats"],
            capture_output=True, text=True, timeout=12, creationflags=flags,
        )
        enc = (r1.stdout or "") + (r1.stderr or "")
        fmt = (r2.stdout or "") + (r2.stderr or "")
        ok = ("libx264" in enc) and ("mp4" in fmt)
    except Exception:
        ok = False
    _FFMPEG_SUPPORT_CACHE[exe] = ok
    return ok


def _find_full_ffmpeg_sync() -> str | None:
    candidates = []
    env_exe = os.environ.get("WANGPAI_FFMPEG", "").strip() or os.environ.get("FFMPEG_BINARY", "").strip()
    if env_exe:
        candidates.append(env_exe)
    candidates.append(str(FULL_FFMPEG_PATH))
    system = shutil.which("ffmpeg")
    if system:
        candidates.append(system)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for cand in sorted((Path(local) / "ms-playwright").glob("ffmpeg-*/ffmpeg-win64.exe"), reverse=True):
            candidates.append(str(cand))
    seen = set()
    for exe in candidates:
        if not exe or exe in seen:
            continue
        seen.add(exe)
        if _ffmpeg_supports_mp4(exe):
            return exe
    return None


def ensure_full_ffmpeg(log=None) -> str | None:
    """获取支持 MP4/H.264 的完整 ffmpeg；没有时从服务端下载一次到本机 .state/tools。"""
    exe = _find_full_ffmpeg_sync()
    if exe:
        return exe
    if os.name != "nt":
        return None
    with _FFMPEG_DOWNLOAD_LOCK:
        exe = _find_full_ffmpeg_sync()
        if exe:
            return exe
        zip_tmp = FULL_FFMPEG_TOOL_DIR / "ffmpeg-win64.zip.part"
        exe_tmp = FULL_FFMPEG_PATH.with_name(f"{FULL_FFMPEG_PATH.stem}.part{FULL_FFMPEG_PATH.suffix}")
        try:
            FULL_FFMPEG_TOOL_DIR.mkdir(parents=True, exist_ok=True)
            if log:
                log("[首帧] 首次使用，正在下载视频处理组件 ffmpeg（约 39MB，仅需一次）…")
            req = urllib.request.Request(FFMPEG_TOOL_URL, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=300) as resp, open(zip_tmp, "wb") as fh:
                shutil.copyfileobj(resp, fh)
            if zip_tmp.stat().st_size < 1024 * 1024:
                raise RuntimeError("下载的视频处理组件过小")
            with zipfile.ZipFile(zip_tmp) as zf:
                names = [n for n in zf.namelist() if n.lower().endswith(".exe")]
                if not names:
                    raise RuntimeError("压缩包内没有 ffmpeg.exe")
                with zf.open(names[0]) as src, open(exe_tmp, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            exe_tmp.replace(FULL_FFMPEG_PATH)
            try:
                zip_tmp.unlink()
            except OSError:
                pass
            if not _ffmpeg_supports_mp4(str(FULL_FFMPEG_PATH)):
                raise RuntimeError("视频处理组件不支持 MP4/H.264")
            if log:
                log("[首帧] 视频处理组件已就绪")
            return str(FULL_FFMPEG_PATH)
        except Exception as exc:
            if log:
                log(f"[首帧] 下载视频处理组件失败：{exc}")
            for p in (zip_tmp, exe_tmp):
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
            return None


def probe_video_size(ffmpeg: str, video: Path) -> tuple[int, int]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    r = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(video)],
        capture_output=True, text=True, timeout=30, creationflags=flags,
    )
    text = (r.stderr or "") + "\n" + (r.stdout or "")
    m = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b", text)
    if not m:
        raise RuntimeError("无法识别视频分辨率")
    w, h = int(m.group(1)), int(m.group(2))
    return max(2, w - (w % 2)), max(2, h - (h % 2))


def prepend_cover_first_frame(video_path: Path, lead_image: Path,
                              out_path: Path | None = None, log=None) -> Path:
    """在每集视频开头合成封面+剧集号图片作为首帧（约0.5秒），让 FB 展示统一封面。"""
    video = Path(video_path)
    cover = Path(lead_image)
    if not video.is_file():
        raise RuntimeError("视频文件不存在")
    if not cover.is_file():
        raise RuntimeError("首帧封面图不存在")
    out = Path(out_path) if out_path else video.with_name(f"{video.stem}_lead.mp4")
    try:
        if out.is_file() and out.stat().st_size >= 1024:
            if out.stat().st_mtime >= max(video.stat().st_mtime, cover.stat().st_mtime):
                return out
    except OSError:
        pass
    ffmpeg = ensure_full_ffmpeg(log)
    if not ffmpeg:
        raise RuntimeError("视频处理组件不可用，无法合成封面首帧")
    w, h = probe_video_size(ffmpeg, video)
    tmp = out.with_name(f"{out.stem}.part{out.suffix}")
    filter_complex = (
        f"[1:v]scale={w}:{h}:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p[main];"
        f"[0:v]scale={w}:{h},setsar=1,fps=30,format=yuv420p[lead];"
        "[lead][main]concat=n=2:v=1:a=0[v]"
    )
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-loop", "1", "-framerate", "30", "-t", str(COVER_FIRST_FRAME_SECONDS), "-i", str(cover),
        "-i", str(video),
        "-filter_complex", filter_complex,
        "-map", "[v]", "-map", "1:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
        "-c:a", "copy", "-movflags", "+faststart", str(tmp),
    ]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    if log:
        log(f"[首帧] 正在合成封面首帧：{video.name}（{human_size(video.stat().st_size)}）…")
    t0 = time.time()
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=600, creationflags=flags)
    except Exception as exc:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise RuntimeError(f"首帧合成失败：{exc}")
    if res.returncode != 0 or not tmp.is_file() or tmp.stat().st_size < 1024:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        err_lines = [x for x in (res.stderr or res.stdout or "").splitlines() if x.strip()]
        raise RuntimeError(f"首帧合成失败：{(err_lines[-1] if err_lines else '未知错误')[:160]}")
    tmp.replace(out)
    if log:
        log(
            f"[首帧] 已生成封面首帧视频：{out.name}"
            f"（{human_size(out.stat().st_size)}，耗时 {time.time() - t0:.1f}s）"
        )
    return out


def now_text() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def permalink_of(url: str) -> str:
    """判断地址是否是帖子/Reel 的永久链接，是则原样返回，否则返回空。"""
    text = (url or "").strip()
    if not text.startswith("http"):
        return ""
    bare = text.split("?")[0].rstrip("/")
    for mark in ("/reel/", "/posts/", "/videos/", "/permalink", "/story.php"):
        if mark in bare:
            return text
    if "story_fbid=" in text or "fbid=" in text:
        return text
    return ""


# 帖子页互动数据 v3：优先锁定 Reel 弹窗内的主操作栏，
# 修复外层 feed 卡片干扰导致评论数抓成 1、点赞/评论不同源的问题；
# 播放量同时从整页可见文本、aria-label、title、弹窗文本与页面内嵌 JSON 多路提取。
METRICS_JS = r"""() => {
  const clean = (s) => String(s || "").replace(/\u00a0/g, " ").replace(/\s+/g, " ").trim();
  const compact = (s) => clean(s).replace(/\s+/g, "");
  const units = {k: 1e3, m: 1e6, b: 1e9, "千": 1e3, "萬": 1e4, "万": 1e4, "億": 1e8, "亿": 1e8};
  const toNum = (raw) => {
    const s = compact(raw);
    if (!s) return 0;
    const m = /^([0-9][0-9.,]*)([KkMmBb千萬万億亿]?)$/.exec(s);
    if (!m) return 0;
    const base = parseFloat(m[1].replace(/,/g, ""));
    if (!isFinite(base)) return 0;
    const u = units[(m[2] || "").toLowerCase()] || units[m[2]] || 1;
    return Math.round(base * u);
  };
  const pureNum = (s) => /^[0-9][0-9.,]*\s*[KkMmBb千萬万億亿]?$/.test(clean(s));
  const NUM = "([0-9][0-9.,]*\\s*[KkMmBb千萬万億亿]?)";
  const WORDS = {
    views: "(?:views?|plays?|viewed|watched|streams?|次觀看|次观看|觀看次數|观看次数|觀看量|观看量|瀏覽次數|浏览次数|播放次數|播放次数|觀看人數|观看人数|人觀看|人观看|次播放|觀看|观看|播放量|播放)",
    likes: "(?:reactions?|likes?|個?讚|个?赞|讚好|赞好|人讚|人赞|讚|赞|個?心情|个?心情)",
    comments: "(?:comments?|則留言|则留言|則評論|则评论|個?回應|个?回应|個?留言|个?留言|條?評論|条?评论|留言|評論|评论|回應|回应)",
    shares: "(?:shares?|次分享|分享)",
  };
  const explicit = (kind, text) => {
    const t = clean(text);
    if (!t) return 0;
    const w = WORDS[kind];
    const pats = [
      new RegExp(NUM + "\\s*(?:" + w + ")", "i"),
      new RegExp("(?:" + w + ")\\s*[:：]?\\s*" + NUM, "i"),
    ];
    for (const re of pats) {
      const m = re.exec(t);
      if (m) {
        const v = toNum(m[1]);
        if (v) return v;
      }
    }
    return 0;
  };
  const visible = (el) => {
    if (!el || !el.getBoundingClientRect) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const st = getComputedStyle(el);
    return st.visibility !== "hidden" && st.display !== "none";
  };
  const vw = window.innerWidth || 1280;
  const vh = window.innerHeight || 720;
  const hitTop = (el) => {
    if (!visible(el)) return false;
    const r = el.getBoundingClientRect();
    const pts = [
      [r.left + r.width / 2, r.top + r.height / 2],
      [r.left + r.width * 0.25, r.top + r.height / 2],
      [r.left + r.width * 0.75, r.top + r.height / 2],
    ];
    for (const [x, y] of pts) {
      if (x < 0 || y < 0 || x >= vw || y >= vh) continue;
      let t = null;
      try { t = document.elementFromPoint(x, y); } catch (e) {}
      if (t && (t === el || el.contains(t) || t.contains(el))) return true;
    }
    return false;
  };
  const attrOf = (el, name) => clean(el && el.getAttribute ? (el.getAttribute(name) || "") : "");
  const labelOf = (el) => clean(attrOf(el, "aria-label") + " " + attrOf(el, "title"));
  const textOf = (el) => clean(el && el.innerText ? el.innerText : "");
  const rectOf = (el) => {
    if (!el || !el.getBoundingClientRect) return null;
    try { return el.getBoundingClientRect(); } catch (e) { return null; }
  };
  const visibleVideos = Array.from(document.querySelectorAll("video")).filter(visible);
  let video = null;
  let vRect = null;
  let bestVScore = -1e18;
  for (const v of visibleVideos) {
    const r = rectOf(v);
    if (!r) continue;
    const iw = Math.max(0, Math.min(r.right, vw) - Math.max(r.left, 0));
    const ih = Math.max(0, Math.min(r.bottom, vh) - Math.max(r.top, 0));
    const cover = iw * ih;
    const cx = r.left + r.width / 2;
    const cy = r.top + r.height / 2;
    const centerDist = Math.hypot(cx - vw / 2, cy - vh / 2);
    let onTop = 0;
    try {
      const topElAtVideo = document.elementFromPoint(
        Math.min(vw - 2, Math.max(2, cx)),
        Math.min(vh - 2, Math.max(2, cy))
      );
      if (topElAtVideo && (topElAtVideo === v || v.contains(topElAtVideo))) onTop = 1;
      else if (hitTop(v)) onTop = 1;
    } catch (e) {}
    const score = cover - centerDist * 2 + onTop * 1e8;
    if (score >= bestVScore) {
      bestVScore = score;
      video = v;
      vRect = r;
    }
  }
  if (!video) {
    video = document.querySelector("video");
    vRect = video && visible(video) ? rectOf(video) : null;
  }
  const main = document.querySelector('[role="main"]') || document.body;
  const center = (r) => [r.left + r.width / 2, r.top + r.height / 2];
  const distToVideo = (el) => {
    if (!vRect || !el || !el.getBoundingClientRect) return 0;
    const r = el.getBoundingClientRect();
    const [cx, cy] = center(r);
    const [vx, vy] = center(vRect);
    return Math.hypot(cx - vx, cy - vy);
  };
  const distBetween = (a, b) => {
    if (!a || !b || !a.getBoundingClientRect || !b.getBoundingClientRect) return 1e9;
    const ra = a.getBoundingClientRect();
    const rb = b.getBoundingClientRect();
    const [ax, ay] = center(ra);
    const [bx, by] = center(rb);
    return Math.hypot(ax - bx, ay - by);
  };
  const dialogs = Array.from(document.querySelectorAll('[role="dialog"]')).filter(visible);
  let dialog = null;
  for (const d of dialogs) {
    if (d.querySelector("video")) dialog = d;
  }
  let topEl = null;
  try { topEl = document.elementFromPoint(vw / 2, vh / 2); } catch (e) {}
  if (!dialog && topEl) {
    let el = topEl;
    let guard = 0;
    while (el && guard++ < 16) {
      if (el.getAttribute && el.getAttribute("role") === "dialog") {
        dialog = el;
        break;
      }
      el = el.parentElement;
    }
  }
  const BTN_SEL = '[role="button"],[role="link"],button,a[href]';
  const MATCH = {
    likes: (s) => /(^|[^a-z])(like|reaction|reactions)([^a-z]|$)|讚|赞/i.test(s) &&
      !/(comment|留言|評論|评论|回應|回应|share|分享|send|傳送|发送)/i.test(s),
    comments: (s) => /(comment|comments|留言|評論|评论|回應|回应)/i.test(s) &&
      !/(like|reaction|讚|赞|share|分享)/i.test(s),
    shares: (s) => /(^|[^a-z])share(s|d)?([^a-z]|$)|分享/i.test(s) &&
      !/(like|comment|留言|評論|评论|回應|回应|send|傳送|发送)/i.test(s),
  };
  const isKind = (el, kind) => {
    const lab = labelOf(el);
    const txt = textOf(el);
    return MATCH[kind](lab) || (txt.length <= 30 && MATCH[kind](txt));
  };
  const countOf = (el, kind) => {
    const lab = labelOf(el);
    const txt = textOf(el);
    let v = explicit(kind, lab) || explicit(kind, txt);
    if (v) return v;
    if (pureNum(txt)) return toNum(txt);
    let p = el.parentElement;
    for (let i = 0; i < 2 && p; i++, p = p.parentElement) {
      const pt = textOf(p);
      if (!pt || pt.length > 80) continue;
      const sameKind = Array.from(p.querySelectorAll(BTN_SEL)).filter(visible)
        .filter((b) => isKind(b, kind)).length;
      if (sameKind !== 1) continue;
      const toks = pt.match(/[0-9][0-9.,]*\s*[KkMmBb千萬万億亿]?/g) || [];
      if (toks.length === 1) return toNum(toks[0]);
    }
    return 0;
  };
  const KINDS = ["likes", "comments", "shares"];
  const allBtns = Array.from(document.querySelectorAll(BTN_SEL)).filter(visible);
  const barNodes = [];
  const seenBars = new Set();
  for (const el of allBtns) {
    if (!KINDS.some((k) => isKind(el, k))) continue;
    let node = el.parentElement;
    for (let d = 0; d < 10 && node && node !== document.body; d++, node = node.parentElement) {
      if (seenBars.has(node)) break;
      const kids = Array.from(node.querySelectorAll(BTN_SEL)).filter(visible);
      if (kids.length > 80) break;
      const has = {likes: false, comments: false, shares: false};
      for (const b of kids) {
        for (const k of KINDS) if (!has[k] && isKind(b, k)) has[k] = true;
        if (has.likes && has.comments && has.shares) break;
      }
      if (has.likes && has.comments && has.shares) {
        const tx = clean(node.innerText || "");
        if (tx.length <= 1500) {
          seenBars.add(node);
          barNodes.push(node);
        }
        break;
      }
    }
  }
  const minimalBars = barNodes.filter((n) => !barNodes.some((m) => m !== n && n.contains(m)));
  const barDatas = minimalBars.map((node, idx) => {
    const counts = {};
    const hitKinds = {};
    for (const kind of KINDS) {
      const allKind = Array.from(node.querySelectorAll(BTN_SEL)).filter(visible)
        .filter((el) => isKind(el, kind));
      hitKinds[kind] = allKind.some((el) => hitTop(el));
      const cands = allKind.map((el) => ({el, v: countOf(el, kind)})).filter((x) => x.v > 0);
      cands.sort((a, b) => (b.v - a.v) || (distToVideo(a.el) - distToVideo(b.el)));
      counts[kind] = cands.length ? cands[0].v : 0;
    }
    return {node, idx, counts, hitKinds};
  });
  const docOrder = (a, b) => {
    if (a.node === b.node) return 0;
    const pos = a.node.compareDocumentPosition(b.node);
    if (pos & Node.DOCUMENT_POSITION_FOLLOWING) return -1;
    if (pos & Node.DOCUMENT_POSITION_PRECEDING) return 1;
    return 0;
  };
  barDatas.sort(docOrder);
  const isClickableBar = (b) => KINDS.some((k) => b.hitKinds[k]);
  let activeScope = dialog;
  if (!activeScope && topEl) {
    let n = topEl;
    while (n && n !== document.body && n !== document.documentElement) {
      if (barDatas.some((b) => isClickableBar(b) && n.contains(b.node))) {
        activeScope = n;
        break;
      }
      n = n.parentElement;
    }
  }
  const pickPool = () => {
    let pool = barDatas.filter(isClickableBar);
    if (activeScope) {
      const inside = pool.filter((b) => activeScope.contains(b.node));
      if (inside.length) pool = inside;
    }
    if (!pool.length) pool = barDatas;
    return pool;
  };
  const pool = pickPool();
  const barScore = (b) => {
    const hit = KINDS.filter((k) => b.hitKinds[k]).length;
    const nz = KINDS.filter((k) => b.hitKinds[k] && b.counts[k] > 0).length;
    const r = rectOf(b.node);
    const d = r ? Math.hypot(r.left + r.width / 2 - vw / 2, r.top + r.height / 2 - vh / 2) : 0;
    return hit * 1e6 + nz * 1e5 - d;
  };
  const activeBar = pool.slice().sort((a, b) => barScore(b) - barScore(a))[0] || null;
  let likes = 0;
  let comments = 0;
  let shares = 0;
  if (activeBar) {
    likes = activeBar.counts.likes;
    comments = activeBar.counts.comments;
    shares = activeBar.counts.shares;
  } else {
    const pickGlobal = (kind) => {
      let cands = allBtns.filter((el) => isKind(el, kind));
      const clickable = cands.filter((el) => hitTop(el));
      if (clickable.length) cands = clickable;
      const vals = cands.map((el) => ({el, v: countOf(el, kind)})).filter((x) => x.v > 0);
      if (!vals.length) return 0;
      vals.sort((a, b) => {
        const pos = a.el.compareDocumentPosition(b.el);
        if (pos & Node.DOCUMENT_POSITION_FOLLOWING) return -1;
        if (pos & Node.DOCUMENT_POSITION_PRECEDING) return 1;
        return distBetween(a.el, b.el);
      });
      return vals[vals.length - 1].v;
    };
    likes = pickGlobal("likes");
    comments = pickGlobal("comments");
    shares = pickGlobal("shares");
  }
  const scope = dialog || activeScope || main;
  let views = 0;
  let viewFrom = "";
  let bestScore = -1e12;
  const viewHints = [];
  const seenHint = new Set();
  const addHint = (s) => {
    const t = clean(s);
    if (!t || t.length > 160 || seenHint.has(t) || viewHints.length >= 14) return;
    seenHint.add(t);
    viewHints.push(t);
  };
  const viewEls = Array.from(
    (scope || document).querySelectorAll("[aria-label],[title],span,div,p,strong,b,abbr,video")
  ).slice(0, 7000);
  for (const el of viewEls) {
    const lab = labelOf(el);
    const rawTxt = textOf(el);
    if (!lab && !rawTxt) continue;
    if (lab.length > 180 && rawTxt.length > 100) continue;
    const txt = rawTxt.length <= 100 ? rawTxt : "";
    const combined = clean(lab + " " + txt);
    if (!combined) continue;
    const hasWord = /view|play|watch|stream|觀看|观看|播放/i.test(combined);
    const wordOnly = /^(?:views?|plays?|view count|play count|觀看次數|观看次数|播放次數|播放次数|觀看|观看|播放|播放量)$/i.test(combined);
    let v = explicit("views", lab) || explicit("views", txt);
    if (!v && !wordOnly && !hasWord) continue;
    if (!visible(el)) continue;
    if (hasWord && combined.length <= 150) addHint((lab ? "a:" : "") + combined);
    if (!v && wordOnly) {
      const p = el.parentElement;
      const pt = p ? textOf(p) : "";
      if (pt && pt.length <= 80) {
        const toks = pt.match(/[0-9][0-9.,]*\s*[KkMmBb千萬万億亿]?/g) || [];
        if (toks.length === 1) v = toNum(toks[0]);
      }
    }
    if (!v) continue;
    const inDialog = dialog && dialog.contains(el) ? 1 : 0;
    const score = -distToVideo(el) + inDialog * 500 + (lab ? 60 : 0) +
      (txt && txt.length <= 40 ? 30 : 0) + (el.tagName === "SPAN" ? 15 : 0);
    if (score > bestScore) {
      bestScore = score;
      views = v;
      viewFrom = "dom";
    }
  }
  if (!views) {
    for (const el of [scope, document.body]) {
      if (!el) continue;
      const t = clean(el.innerText || "");
      for (const re of [
        new RegExp(NUM + "\\s*" + WORDS.views, "i"),
        new RegExp(WORDS.views + "\\s*[:：]?\\s*" + NUM, "i"),
      ]) {
        const m = re.exec(t);
        if (m) {
          const v = toNum(m[1]);
          if (v) {
            views = v;
            viewFrom = "text";
            break;
          }
        }
      }
      if (views) break;
    }
  }
  if (!views) {
    const html = document.documentElement ? document.documentElement.innerHTML : "";
    const strong = [];
    const reStrong = /"(?:video_view_count|video_views_count|post_video_view_count|video_play_count|play_count|video_views)"\s*:\s*(\d+)/g;
    let m;
    let n = 0;
    while ((m = reStrong.exec(html)) && n < 40) {
      const v = parseInt(m[1], 10);
      if (v > 0) strong.push(v);
      n++;
    }
    if (strong.length) {
      views = Math.max.apply(null, strong);
      viewFrom = "embedded";
    } else {
      const weak = [];
      const reWeak = /"(?:view_count|views_count)"\s*:\s*(\d+)/g;
      n = 0;
      while ((m = reWeak.exec(html)) && n < 20) {
        weak.push(parseInt(m[1], 10));
        n++;
      }
      if (weak.length) addHint("weak:" + weak.slice(0, 6).join(","));
    }
  }
  const debugLabels = clean(Array.from(scope.querySelectorAll("[aria-label]"))
    .map((el) => el.getAttribute("aria-label") || "").filter(Boolean).slice(0, 22).join(" | "));
  const scopeText = String(scope.innerText || "");
  const seenIds = [];
  const idRe = /wp\.1024byte\.net\/l\/[^\s?]*\?p=(\d+)/g;
  let idm;
  while ((idm = idRe.exec(scopeText)) && seenIds.length < 8) {
    if (!seenIds.includes(idm[1])) seenIds.push(idm[1]);
  }
  const hitCount = activeBar ? KINDS.filter((k) => activeBar.hitKinds[k]).length : 0;
  const raw = clean("v=5 src=" + (viewFrom || "none") + " bar=" +
    (activeBar ? (barDatas.indexOf(activeBar) + 1) : 0) + "/" + barDatas.length +
    " hit=" + hitCount + "/3 scope=" + (dialog ? "dialog" : (activeScope ? "active" : "main")) +
    " | labels:" + debugLabels +
    " | hints:" + viewHints.join(" ;; ") +
    " | text:" + scopeText).slice(0, 820);
  return {
    views,
    likes,
    comments,
    shares,
    labels: debugLabels.slice(0, 300),
    seen_ids: seenIds,
    raw,
  };
}"""

CLICK_INSIGHTS_JS = r"""() => {
  const clean = (s) => String(s || "").replace(/\u00a0/g, " ").replace(/\s+/g, " ").trim();
  const vw = window.innerWidth || 1280;
  const vh = window.innerHeight || 720;
  const visible = (el) => {
    if (!el || !el.getBoundingClientRect) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const st = getComputedStyle(el);
    return st.visibility !== "hidden" && st.display !== "none";
  };
  const hitTop = (el) => {
    if (!visible(el)) return false;
    const r = el.getBoundingClientRect();
    const pts = [
      [r.left + r.width / 2, r.top + r.height / 2],
      [r.left + r.width * 0.25, r.top + r.height / 2],
      [r.left + r.width * 0.75, r.top + r.height / 2],
    ];
    for (const [x, y] of pts) {
      if (x < 0 || y < 0 || x >= vw || y >= vh) continue;
      let t = null;
      try { t = document.elementFromPoint(x, y); } catch (e) {}
      if (t && (t === el || el.contains(t) || t.contains(el))) return true;
    }
    return false;
  };
  const attrOf = (el, name) => clean(el && el.getAttribute ? (el.getAttribute(name) || "") : "");
  const labelOf = (el) => clean(attrOf(el, "aria-label") + " " + attrOf(el, "title"));
  const textOf = (el) => clean(el && el.innerText ? el.innerText : "");
  const re = /(?:view|see|open|check)\s+insights?|insights?|查看.*(?:洞察|成效|數據|数据|分析|報告|报告)|檢視.*(?:洞察|成效|數據|数据|分析|報告|报告)|(?:洞察|成效)(?:報告|报告|分析)?|查看洞察|查看成效|查看數據|查看数据|查看分析|貼文成效|貼文洞察|帖子成效|帖子洞察|數據分析|数据分析|查看貼文成效|查看貼文洞察/i;
  const exclude = /boost|promote|推廣|推广|廣告|广告|建立|create|移除|remove|delete|關閉|关闭|close/i;
  const all = Array.from(document.querySelectorAll('[role="button"],[role="link"],button,a,[tabindex]')).filter(visible);
  const cands = [];
  for (const el of all) {
    if (!hitTop(el)) continue;
    const lab = labelOf(el);
    const txt = textOf(el);
    const s = clean(lab + " " + (txt.length <= 80 ? txt : ""));
    if (!s || s.length > 100) continue;
    if (!re.test(s) || exclude.test(s)) continue;
    cands.push({el, s});
  }
  let chosen = null;
  const dialogs = Array.from(document.querySelectorAll('[role="dialog"]')).filter(visible).filter((d) => d.querySelector("video"));
  if (dialogs.length) {
    const lastDlg = dialogs[dialogs.length - 1];
    const inDlg = cands.filter((c) => lastDlg.contains(c.el));
    if (inDlg.length) chosen = inDlg[inDlg.length - 1];
  }
  if (!chosen) {
    for (const c of cands) {
      if (!chosen || (chosen.el.compareDocumentPosition(c.el) & Node.DOCUMENT_POSITION_FOLLOWING)) {
        chosen = c;
      }
    }
  }
  if (!chosen) {
    const plain = Array.from(document.querySelectorAll("span,div")).filter(visible).filter((el) => {
      if (!hitTop(el)) return false;
      const t = textOf(el);
      if (!t || t.length > 40) return false;
      return re.test(t) && !exclude.test(t);
    });
    plain.sort((a, b) => {
      const pos = a.compareDocumentPosition(b);
      if (pos & Node.DOCUMENT_POSITION_FOLLOWING) return -1;
      if (pos & Node.DOCUMENT_POSITION_PRECEDING) return 1;
      return 0;
    });
    if (plain.length) {
      const el = plain[plain.length - 1];
      chosen = {el, s: textOf(el)};
    }
  }
  if (chosen) {
    const desc = chosen.s.slice(0, 70);
    try { chosen.el.scrollIntoView({block: "center"}); } catch (e) {}
    try {
      chosen.el.click();
      return {clicked: true, how: desc, total: cands.length};
    } catch (e) {
      return {clicked: false, err: String(e).slice(0, 80), how: desc, total: cands.length};
    }
  }
  const debugCands = [];
  for (const el of all) {
    if (!hitTop(el)) continue;
    const t = textOf(el);
    const s = clean(labelOf(el) + " " + (t.length <= 80 ? t : ""));
    if (!s || s.length > 90) continue;
    if (/insight|洞察|成效|查看|檢視|數據|数据|分析|boost|推廣|推广|更多|more options/i.test(s)) {
      if (!debugCands.includes(s)) debugCands.push(s);
      if (debugCands.length >= 8) break;
    }
  }
  return {clicked: false, cands: debugCands};
}"""

READ_INSIGHTS_JS = r"""() => {
  const clean = (s) => String(s || "").replace(/\u00a0/g, " ").replace(/\s+/g, " ").trim();
  const compact = (s) => clean(s).replace(/\s+/g, "");
  const visible = (el) => {
    if (!el || !el.getBoundingClientRect) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const st = getComputedStyle(el);
    return st.visibility !== "hidden" && st.display !== "none";
  };
  const units = {k: 1e3, m: 1e6, b: 1e9, "千": 1e3, "萬": 1e4, "万": 1e4, "億": 1e8, "亿": 1e8};
  const toNum = (raw) => {
    const s = compact(raw);
    if (!s) return 0;
    const m = /^([0-9][0-9.,]*)([KkMmBb千萬万億亿]?)$/.exec(s);
    if (!m) return 0;
    const base = parseFloat(m[1].replace(/,/g, ""));
    if (!isFinite(base)) return 0;
    const u = units[(m[2] || "").toLowerCase()] || units[m[2]] || 1;
    return Math.round(base * u);
  };
  const NUM = "([0-9][0-9.,]*\\s*[KkMmBb千萬万億亿]?)";
  const modals = Array.from(document.querySelectorAll('[role="dialog"],[aria-modal="true"]')).filter(visible);
  const texts = [];
  for (const d of modals) {
    const t = clean(d.innerText || "");
    if (t && !texts.includes(t)) texts.push(t);
  }
  let text = "";
  let source = "dialog";
  if (texts.length) {
    texts.sort((a, b) => {
      const sa = /insight|views?|plays?|洞察|成效|觀看|观看|播放/i.test(a) ? 10000 + a.length : a.length;
      const sb = /insight|views?|plays?|洞察|成效|觀看|观看|播放/i.test(b) ? 10000 + b.length : b.length;
      return sb - sa;
    });
    text = texts[0];
  } else {
    text = clean(document.body ? document.body.innerText : "");
    source = "body";
  }
  const BAD_TAIL = /^\s*(?:小時|小时|分鐘|分钟|天|日|週|周|月|年|h|hr|hrs|d|%|％)/i;
  const parse = (s, w) => {
    if (!s) return 0;
    const re1 = new RegExp("(?:^|[^A-Za-z])" + w + "\\s*[:：]?\\s*" + NUM, "gi");
    let m;
    let guard = 0;
    while ((m = re1.exec(s)) && guard++ < 60) {
      const v = toNum(m[1]);
      const tail = s.slice(re1.lastIndex, re1.lastIndex + 8);
      if (v && !BAD_TAIL.test(tail)) return v;
      if (re1.lastIndex === m.index) re1.lastIndex++;
    }
    const re2 = new RegExp(NUM + "\\s*" + w, "gi");
    guard = 0;
    while ((m = re2.exec(s)) && guard++ < 60) {
      const v = toNum(m[1]);
      const tail = s.slice(re2.lastIndex, re2.lastIndex + 8);
      if (v && !BAD_TAIL.test(tail)) return v;
      if (re2.lastIndex === m.index) re2.lastIndex++;
    }
    return 0;
  };
  const W_VIEW = "(?:views?|觀看次數|观看次数|觀看量|观看量|瀏覽次數|浏览次数|內容瀏覽|内容浏览)";
  const W_PLAY = "(?:plays?|播放次數|播放次数|播放量|次播放)";
  let views = parse(text, W_VIEW);
  let kind = views ? "views" : "";
  if (!views) {
    views = parse(text, W_PLAY);
    if (views) kind = "plays";
  }
  let sample = "";
  if (text) {
    const idx = text.search(/insights?|views?|plays?|洞察|成效|觀看|观看|播放/i);
    if (idx >= 0) sample = text.slice(Math.max(0, idx - 40), idx + 300);
    else sample = text.slice(0, 300);
  }
  return {
    views,
    kind,
    source,
    modals: modals.length,
    hasText: text.length,
    sample: clean(sample).slice(0, 300),
  };
}"""


def parse_publish_windows(text: str) -> list:
    """把 09:00-12:00,18:00-22:00 解析为分钟区间列表。"""
    windows = []
    for part in re.split(r"[,，;；\s]+", text or ""):
        m = re.match(r"^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$", part)
        if not m:
            continue
        sh, sm, eh, em = (int(x) for x in m.groups())
        if sh > 23 or eh > 24 or sm > 59 or em > 59:
            continue
        windows.append((sh * 60 + sm, (eh * 60 + em) % 1440))
    return windows


def in_publish_window(windows: list) -> bool:
    """当前时间是否落在任一发布时段内；时段为空表示不限。"""
    if not windows:
        return True
    now = time.localtime()
    minute = now.tm_hour * 60 + now.tm_min
    for start, end in windows:
        if start == end:
            continue
        if start < end:
            if start <= minute < end:
                return True
        elif minute >= start or minute < end:  # 跨零点
            return True
    return False


def count_account_published_today(account_id: int) -> int:
    conn = local_db()
    try:
        row = conn.execute(
            "SELECT COUNT(*) c FROM posts WHERE account_id=? AND status='published'"
            " AND date(published_at)=date('now','localtime')",
            (account_id,),
        ).fetchone()
        return int(row["c"] if row else 0)
    finally:
        conn.close()


def version_tuple(value: str) -> tuple:
    """把 2026-12-07.2 这类版本号转成可比较的数字元组。"""
    return tuple(int(x) for x in re.findall(r"\d+", value or ""))


# ---------------------------------------------------------------- FB 网络质量
FB_LATENCY_HOST = "www.facebook.com"
FB_DOWNLOAD_URL = "https://connect.facebook.net/en_US/sdk/debug.js"
SPEEDTEST_INTERVAL_MIN = 5  # 自动测速间隔（分钟）


def probe_facebook_network(rounds: int = 5, seconds: float = 8.0) -> dict:
    """评估到 Facebook 的网络质量：连接延迟、抖动、连通率、下载速度。"""
    import socket

    samples = []
    for _ in range(rounds):
        started = time.perf_counter()
        try:
            with socket.create_connection((FB_LATENCY_HOST, 443), timeout=5):
                samples.append((time.perf_counter() - started) * 1000)
        except OSError:
            continue

    metrics = {
        "latency": min(samples) if samples else None,
        "avg": sum(samples) / len(samples) if samples else None,
        "jitter": (max(samples) - min(samples)) if len(samples) >= 2 else None,
        "ok": len(samples),
        "rounds": rounds,
        "ttfb": None,
        "mbps": None,
        "bytes": 0,
        "http_ok": False,
        "error": "",
    }

    # 用 Facebook CDN 上的公开大文件测下载；同时验证 HTTPS 是否可用
    started = time.perf_counter()
    try:
        req = urllib.request.Request(
            FB_DOWNLOAD_URL,
            headers={"User-Agent": UA, "Accept": "*/*", "Cache-Control": "no-cache"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            metrics["http_ok"] = True
            metrics["ttfb"] = (time.perf_counter() - started) * 1000
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if time.perf_counter() - started >= seconds:
                    break
            elapsed = time.perf_counter() - started
            metrics["bytes"] = total
            if total >= 100_000 and elapsed > 0:
                metrics["mbps"] = total * 8 / elapsed / 1e6
    except Exception as exc:
        metrics["error"] = str(exc)[:120]
    return metrics


def fb_quality_grade(metrics: dict) -> tuple:
    """把 FB 探测结果换算成评级与颜色。"""
    latency = metrics.get("latency")
    jitter = metrics.get("jitter")
    http_ok = metrics.get("http_ok")
    mbps = metrics.get("mbps")
    ok = metrics.get("ok") or 0
    rounds = metrics.get("rounds") or 1
    loss = 1 - ok / rounds
    jitter = jitter or 0

    if latency is None and not http_ok:
        return "不可用", "#b23a3a"
    if latency is None or not http_ok:
        return "较差", "#b23a3a"
    if latency <= 150 and jitter <= 60 and loss == 0 and mbps is not None and mbps >= 10:
        return "优秀", "#2f6f4f"
    if latency <= 300 and jitter <= 120 and loss <= 0.2 and (mbps is None or mbps >= 5):
        return "良好", "#3a7d44"
    if latency <= 600 and jitter <= 250 and loss <= 0.4 and (mbps is None or mbps >= 1):
        return "一般", "#a86b00"
    return "较差", "#b23a3a"


_CHROMIUM_READY = False
_HEADLESS_FALLBACK_NOTE = False
# 界面日志出口：App 初始化时指向 self.log，供模块级函数复用
APP_LOG = print


def _missing_exe_error(exc: Exception) -> bool:
    """判断是否为「浏览器可执行文件不存在」（通常是无头专用内核没装上）。"""
    text = str(exc)
    return "Executable doesn't exist" in text or "headless_shell" in text or "headless-shell" in text


def _launch_with_full_chromium(p, persistent_dir, opts, log=print):
    """无头内核缺失时，改用完整 Chromium 跑无头模式。

    Playwright 1.49+ 默认无头启动需要独立的 chrome-headless-shell，
    客户端只保证完整 Chromium 存在；两者缺一就会报 Executable doesn't exist。
    这里依次尝试 channel="chromium" 与直接指定完整 Chromium 路径。
    """
    global _HEADLESS_FALLBACK_NOTE
    if not _HEADLESS_FALLBACK_NOTE:
        _HEADLESS_FALLBACK_NOTE = True
        log("[环境] 缺少无头专用内核（chrome-headless-shell），已自动改用完整 Chromium 的无头模式")
    trials = [{"channel": "chromium"}]
    exe = ""
    try:
        exe = p.chromium.executable_path
    except Exception:
        exe = ""
    if exe and Path(exe).is_file():
        trials.append({"executable_path": exe})
    last = ""
    for extra in trials:
        merged = dict(opts)
        merged.update(extra)
        try:
            if persistent_dir is not None:
                return p.chromium.launch_persistent_context(str(persistent_dir), **merged)
            return p.chromium.launch(**merged)
        except Exception as exc:
            last = str(exc).strip().splitlines()[0] if str(exc).strip() else repr(exc)
    raise RuntimeError(f"Chromium 无头内核不可用，请点「修复浏览器」：{last}")


def launch_chromium(p, headless: bool = True, log=print, **opts):
    """启动普通 Chromium，无头内核缺失时自动回退到完整 Chromium。"""
    try:
        return p.chromium.launch(headless=headless, **opts)
    except Exception as exc:
        if not headless or not _missing_exe_error(exc):
            raise
        return _launch_with_full_chromium(p, None, {**opts, "headless": True}, log=log)


def launch_persistent_chromium(p, user_data_dir, log=print, **opts):
    """启动持久化 Chromium 环境，无头内核缺失时自动回退到完整 Chromium。"""
    try:
        return p.chromium.launch_persistent_context(str(user_data_dir), **opts)
    except Exception as exc:
        if not opts.get("headless") or not _missing_exe_error(exc):
            raise
        return _launch_with_full_chromium(
            p, user_data_dir, {**opts, "headless": True}, log=log
        )


def _chromium_executable() -> tuple:
    """返回 (可执行文件是否存在, Playwright 期望的路径)。"""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            exe = p.chromium.executable_path
        return bool(exe) and Path(exe).is_file(), exe or ""
    except Exception:
        return False, ""


def _headless_shell_path(chromium_exe: str) -> str:
    """由完整 Chromium 路径推导同版本的无头内核路径。

    Playwright 1.49+ 无头启动默认使用独立的 chrome-headless-shell，
    它与完整 Chromium 是两套文件，必须分别校验。
    """
    try:
        exe = Path(chromium_exe)
        version_dir = exe.parents[1]  # chromium-1255
        rev = version_dir.name.rsplit("-", 1)[-1]
        root = version_dir.parent
        return str(
            root
            / f"chromium_headless_shell-{rev}"
            / "chrome-headless-shell-win64"
            / "chrome-headless-shell.exe"
        )
    except Exception:
        return ""


def _playwright_install(target: str, log=print) -> bool:
    """调用 Playwright 自带 CLI 安装指定浏览器内核，返回是否成功。"""
    try:
        from playwright._impl._driver import compute_driver_executable, get_driver_env

        node, cli = compute_driver_executable()
        proc = subprocess.run(
            [node, cli, "install", target],
            env=get_driver_env(),
            capture_output=True,
            text=True,
            timeout=2400,
        )
        output = (proc.stdout or proc.stderr or "").strip().splitlines()
        if proc.returncode != 0:
            log(f"[环境] {target} 下载失败（退出码 {proc.returncode}）：{output[-1] if output else '无输出'}")
            return False
        return True
    except Exception as exc:
        log(f"[环境] {target} 安装失败：{exc}")
        return False


def ensure_chromium(log=print, force: bool = False) -> bool:
    """确保完整 Chromium 与无头内核都已安装且文件完整，返回是否可发布。

    不能只看 ms-playwright 下有没有 chromium-* 目录：旧版本残留目录、
    下载中断或杀毒软件删除文件都会导致目录存在但可执行文件缺失。
    缺无头内核时先尝试补齐；补齐失败仍允许用完整 Chromium 跑无头模式。
    """
    global _CHROMIUM_READY
    if _CHROMIUM_READY and not force:
        return True
    ready, expected = _chromium_executable()
    shell = _headless_shell_path(expected) if expected else ""
    shell_ready = bool(shell) and Path(shell).is_file()

    if ready and shell_ready and not force:
        _CHROMIUM_READY = True
        return True

    if expected:
        log(f"[环境] 期望的 Chromium：{expected}")
    log(f"[环境] 浏览器目录：{os.environ.get('PLAYWRIGHT_BROWSERS_PATH')}")

    if not ready:
        log("[环境] 未找到可用的 Chromium，正在下载（约 150MB，请保持网络畅通）…")
        if _playwright_install("chromium", log):
            log("[环境] 下载完成，正在校验安装…")
    elif not shell_ready:
        log(f"[环境] 缺少无头内核：{shell}")
        log("[环境] 正在补齐无头内核（约 90MB，请保持网络畅通）…")
        if _playwright_install("chromium-headless-shell", log):
            log("[环境] 无头内核下载完成，正在校验安装…")

    ready, expected = _chromium_executable()
    shell = _headless_shell_path(expected) if expected else ""
    shell_ready = bool(shell) and Path(shell).is_file()

    if ready and shell_ready:
        _CHROMIUM_READY = True
        log("[环境] Chromium 与无头内核均已就绪")
        return True

    if ready:
        # 完整 Chromium 可用即可发布，无头内核缺失时启动会自动回退
        _CHROMIUM_READY = True
        log("[环境] 无头内核仍缺失，将改用完整 Chromium 的无头模式运行（不影响发布）")
        return True

    _CHROMIUM_READY = False
    log(f"[环境] Chromium 仍不可用，期望位置：{expected or '未知'}")
    try:
        if PW_BROWSERS_DIR.is_dir():
            names = sorted(p.name for p in PW_BROWSERS_DIR.iterdir() if p.name.startswith("chromium"))
            log(f"[环境] 已存在的 Chromium 目录：{'、'.join(names) or '无'}")
    except Exception:
        pass
    log("[环境] 请检查网络/代理能否访问 Playwright 下载源，或关闭杀毒软件后点「修复浏览器」重试。")
    return False


def page_reel_compose_url(page_url: str) -> str:
    """由主页地址推导 Reels 建立页地址；标签页找不到入口时直接进入该页面。"""
    text = (page_url or "").strip()
    if not text:
        return ""
    found = re.search(r"[?&]id=(\d+)", text)
    if found:
        return f"https://www.facebook.com/reels/create/?page_id={found.group(1)}"
    found = re.search(r"facebook\.com/(?!profile\.php)([A-Za-z0-9._-]+)", text)
    if found:
        return f"https://www.facebook.com/reels/create/?page_username={found.group(1)}"
    return ""


def find_ffmpeg() -> str | None:
    """优先系统 ffmpeg，其次使用 Playwright 自带的 ffmpeg（不依赖 PATH）。"""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates = sorted((Path(local) / "ms-playwright").glob("ffmpeg-*/ffmpeg-win64.exe"), reverse=True)
        if candidates:
            return str(candidates[0])
    return None


# ---------------------------------------------------------------- 推广列表
# 页面首屏数据在 RSC 里；搜索/翻页的数据由前端解密后 JSON.parse，这里 hook 住拿明文。
TASK_HOOK_JS = """
(() => {
  window.__taskLists = [];
  const orig = JSON.parse;
  JSON.parse = function (txt, rev) {
    const out = orig.call(this, txt, rev);
    try {
      if (typeof txt === 'string' && txt.indexOf('task_id') >= 0) {
        let obj = out;
        if (typeof obj === 'string' && obj.indexOf('task_id') >= 0) obj = orig.call(JSON, obj);
        const list = obj && (obj.list || (obj.data && obj.data.list));
        if (Array.isArray(list) && list.length && list[0] && 'task_id' in list[0]) {
          window.__taskLists.push(list);
        }
      }
    } catch (e) {}
    return out;
  };
})();
"""


def parse_rsc_tasks(html: str) -> list:
    """从 Next.js SSR/RSC 内嵌数据里取 taskList。"""
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', html)
    text = ""
    for chunk in chunks:
        try:
            text += json.loads('"' + chunk + '"')
        except Exception:
            continue
    idx = text.rfind('"taskList":')
    if idx < 0:
        return []
    start = text.find("[", idx)
    if start < 0:
        return []
    depth, end, in_str, esc = 0, -1, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end < 0:
        return []
    try:
        return json.loads(text[start:end])
    except Exception:
        return []


CHAPTER_HOOK_JS = """
(() => {
  window.__chapters = null;
  window.__detail = null;
  const orig = JSON.parse;
  JSON.parse = function (txt, rev) {
    const out = orig.call(this, txt, rev);
    try {
      if (typeof txt === 'string' && txt.indexOf('chapter_material') >= 0) {
        let obj = out;
        if (typeof obj === 'string' && obj.indexOf('chapter_material') >= 0) obj = orig.call(JSON, obj);
        if (obj && Array.isArray(obj.list) && obj.list.length &&
            obj.list[0] && 'chapter_sort' in obj.list[0]) {
          window.__chapters = obj.list;
        }
      }
      if (typeof txt === 'string' && txt.indexOf('"task_id"') >= 0 && txt.indexOf('"title"') >= 0) {
        let obj = out;
        if (typeof obj === 'string' && obj.indexOf('"task_id"') >= 0) {
          try { obj = orig.call(JSON, obj); } catch (e) {}
        }
        if (obj && !Array.isArray(obj) && obj.task_id && obj.title) {
          window.__detail = obj;
        }
      }
    } catch (e) {}
    return out;
  };
})();
"""


PROMO_COPY_JS = """
(() => {
  const heads = [...document.querySelectorAll('*')].filter(e =>
    e.children.length === 0 && (e.innerText || '').trim() === '推广文案');
  if (!heads.length) return '';
  let n = heads[0], best = '';
  while (n) {
    const t = (n.innerText || '').trim();
    if (t.length > 60 && t.includes('推广文案')) { best = t; break; }
    n = n.parentElement;
  }
  if (!best) return '';
  return best.split('推广口令')[0]
    .replace(/^推广文案\\s*\\n?/, '')
    .split('\\n')
    .filter(line => !['复制', '展开', '收起'].includes(line.trim()))
    .join('\\n')
    .trim();
})();
"""


def normalize_task(item: dict) -> dict:
    return {
        "id": str(item.get("task_id") or ""),
        "title": (item.get("title") or "").strip(),
        "alias": (item.get("alias") or "").strip(),
        "thread": (item.get("thread_name") or "").strip(),
        "language": (item.get("language") or "").strip(),
        "rate": item.get("cps_subsidy_radio"),
        "cover": (item.get("cover") or "").strip(),
        "icon": (item.get("icon") or "").strip(),
        "online_date": str(item.get("online_date") or "").strip(),
        "new": int(item.get("is_new") or 0),
        "popular": int(item.get("is_popular") or 0),
        "top_num": int(item.get("top_num") or 0),
        "promotion_type": (item.get("promotion_type") or "").strip(),
    }


def _norm_theater_key(value: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (value or "").lower())


def parse_excluded_theaters(text: str) -> set:
    out = set()
    for part in re.split(r"[,，;；\s]+", text or ""):
        key = _norm_theater_key(part)
        if key:
            out.add(key)
    return out


def _series_key(title: str) -> str:
    s = (title or "").strip().lower()
    s = re.sub(r"\bseason\s*\d+\b", "", s)
    s = re.sub(r"第\s*\d+\s*[季部]", "", s)
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", s)
    s = re.sub(r"\d+$", "", s)
    return s


def _normalize_drama_language(value: str, title: str = "") -> str:
    """把上游语言字段归一为后台主页语言分类（英语/繁体中文/阿拉伯语等）。"""
    raw = str(value or "").strip()
    low = raw.lower()
    if raw:
        if "阿拉伯" in raw or "arab" in low:
            return "阿拉伯语"
        if "繁体" in raw or "繁體" in raw or "traditional" in low or low in ("zh-tw", "zh-hk"):
            return "繁体中文"
        if "日语" in raw or "日語" in raw or "japanese" in low or low in ("ja", "jp") or low.startswith("ja-"):
            return "日语"
        if "西班牙" in raw or "spanish" in low or low in ("es",) or low.startswith("es-"):
            return "西班牙语"
        if "韩语" in raw or "韓語" in raw or "korean" in low or low in ("ko", "kr"):
            return "韩语"
        if "泰语" in raw or "泰語" in raw or "thai" in low or low in ("th",):
            return "泰语"
        if "中文" in raw or "chinese" in low or low in ("zh", "cn", "zh-cn"):
            return "中文"
        if "英语" in raw or "英文" in raw or "english" in low or low == "en" or low.startswith("en-"):
            return "英语"
        return raw
    # 上游未标注语言时按标题字符粗略兜底，避免把阿拉伯语等误归到英语配额
    if re.search(r"[\u0600-\u06ff]", title or ""):
        return "阿拉伯语"
    if re.search(r"[\u3040-\u30ff]", title or ""):
        return "日语"
    if re.search(r"[\uac00-\ud7af]", title or ""):
        return "韩语"
    if re.search(r"[\u0e00-\u0e7f]", title or ""):
        return "泰语"
    if re.search(r"[\u4e00-\u9fff]", title or ""):
        return "中文"
    if re.search(r"[A-Za-z]", title or ""):
        return "英语"
    return ""


# ---------------------------------------------------------------- 爆款参考匹配
def _norm_hit_title(text: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKC", str(text or "")).lower()
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", s)


def _hit_series_key(title: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKC", str(title or "")).lower()
    s = re.sub(r"\bseason\s*\d+\b", "", s)
    s = re.sub(r"第\s*\d+\s*[季部]", "", s)
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", s)
    s = re.sub(r"\d+$", "", s)
    return s


def _title_season(text: str) -> int:
    import unicodedata
    s = unicodedata.normalize("NFKC", str(text or "")).lower()
    m = re.search(r"\bseason\s*(\d+)\b", s) or re.search(r"第\s*(\d+)\s*[季部]", s)
    return int(m.group(1)) if m else 0


def _build_hit_index(rows: list) -> dict:
    exact: dict = {}
    series: dict = {}
    all_keys: list = []
    max_hot = 0.0
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        names = [title] + [str(x) for x in (row.get("alt_titles") or []) if str(x).strip()]
        normed = []
        for name in names:
            n = _norm_hit_title(name)
            if not n:
                continue
            normed.append((n, _title_season(name)))
            exact.setdefault(n, row)
        sk = str(row.get("series_key") or "").strip() or _hit_series_key(title)
        if sk:
            series.setdefault(sk, row)
        for n, season in normed:
            all_keys.append((n, season, row))
        try:
            max_hot = max(max_hot, float(row.get("hot") or 0))
        except Exception:
            pass
    return {"exact": exact, "series": series, "all": all_keys, "max_hot": max_hot}


def _match_hit_row(title: str, alias: str, index: dict) -> tuple[float, dict | None]:
    from difflib import SequenceMatcher

    best_conf, best_row = 0.0, None
    for raw in (title, alias):
        if not raw:
            continue
        norm = _norm_hit_title(raw)
        if not norm:
            continue
        row = index["exact"].get(norm)
        if row is not None:
            return 1.0, row
        season = _title_season(raw)
        sk = _hit_series_key(raw)
        if sk:
            row = index["series"].get(sk)
            if row is not None:
                hs = _title_season(str(row.get("title") or ""))
                if not (season and hs and season != hs):
                    conf = 0.94 if (season == hs) else 0.9
                    if conf > best_conf:
                        best_conf, best_row = conf, row
        for hnorm, hseason, hrow in index["all"]:
            if season and hseason and season != hseason:
                continue
            max_len = max(len(norm), len(hnorm))
            if abs(len(norm) - len(hnorm)) > max(4, int(max_len * 0.25)):
                continue
            if len(norm) >= 8 and len(hnorm) >= 8 and (norm in hnorm or hnorm in norm):
                sim = 0.9
            else:
                sim = SequenceMatcher(None, norm, hnorm).ratio()
            if sim >= 0.84:
                conf = min(0.88, sim * 0.95)
                if conf > best_conf:
                    best_conf, best_row = conf, hrow
    if best_row is None:
        return 0.0, None
    return best_conf, best_row


def _hit_priority(row: dict, confidence: float, max_hot: float, total_rows: int) -> float:
    rank = 0
    try:
        rank = int(row.get("rank_no") or 0)
    except Exception:
        rank = 0
    rank_part = 300.0 * max(0.0, 1.0 - (rank - 1) / max(1, total_rows)) if rank > 0 else 60.0
    hot = 0.0
    try:
        hot = float(row.get("hot") or 0)
    except Exception:
        hot = 0.0
    hot_part = 0.0
    if hot > 0 and max_hot > 0:
        import math
        hot_part = 250.0 * min(1.0, math.log10(1.0 + hot) / math.log10(1.0 + max_hot))
    eps_part = 0.0
    try:
        if int(row.get("episodes") or 0) >= 3:
            eps_part = 20.0
    except Exception:
        pass
    return confidence * 1000.0 + rank_part + hot_part + eps_part


def _load_auto_select_state() -> dict:
    today = time.strftime("%Y-%m-%d")
    state = {"date": today, "daily_ids": [], "daily_lang_ids": {}, "attempted": {}}
    try:
        if AUTO_SELECT_STATE_PATH.is_file():
            raw = json.loads(AUTO_SELECT_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                state["date"] = str(raw.get("date") or today)
                ids = raw.get("daily_ids")
                if isinstance(ids, list):
                    state["daily_ids"] = [str(x) for x in ids if str(x).strip()]
                lang_ids = raw.get("daily_lang_ids")
                if isinstance(lang_ids, dict):
                    for lang, vals in lang_ids.items():
                        if isinstance(vals, list):
                            state["daily_lang_ids"][str(lang)] = [
                                str(x) for x in vals if str(x).strip()
                            ]
                att = raw.get("attempted")
                if isinstance(att, dict):
                    state["attempted"] = {str(k): float(v) for k, v in att.items()}
    except Exception:
        pass
    if state["date"] != today:
        state["date"] = today
        state["daily_ids"] = []
        state["daily_lang_ids"] = {}
    cutoff = time.time() - 2 * 86400
    state["attempted"] = {k: v for k, v in state["attempted"].items() if v >= cutoff}
    return state


def _save_auto_select_state(state: dict) -> None:
    try:
        AUTO_SELECT_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        AUTO_SELECT_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _auth_key_expired(media_url: str, leeway: int = 30) -> bool:
    """上游视频链接里的 auth_key 自带过期时间戳，提前 30 秒内视为已过期。"""
    m = re.search(r"[?&]auth_key=(\d+)-", str(media_url or ""))
    if not m:
        return False
    try:
        return int(m.group(1)) <= int(time.time()) + leeway
    except Exception:
        return False


def fetch_task_list(keyword: str = "", page_no: int = 1, headed: bool = False, log=print) -> list:
    """拉取推广列表，返回 [{id,title,alias,thread,language,rate,cover}]。

    keyword 为空时取首页第 1 页；有 keyword 时按剧名搜索；page_no > 1 时翻页。
    首页无需登录，有登录态会自动带上。
    """
    from playwright.sync_api import sync_playwright

    keyword = keyword.strip()
    try:
        page_no = max(1, int(page_no))
    except (TypeError, ValueError):
        page_no = 1

    if not ensure_chromium(log):
        raise RuntimeError("Playwright Chromium 未就绪，请回客户端点「修复浏览器」后重试")
    with sync_playwright() as p:
        browser = launch_chromium(p, headless=not headed, log=log)
        options = {"user_agent": UA}
        if STATE_PATH.exists():
            options["storage_state"] = str(STATE_PATH)
        context = browser.new_context(**options)
        context.add_init_script(TASK_HOOK_JS)
        page = context.new_page()
        page.goto(HOME_URL, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(2000)

        if keyword:
            page.evaluate("() => { window.__taskLists = []; }")
            log(f"[列表] 搜索：{keyword}")
            box = page.locator('input[placeholder="请输入短剧名称"]').first
            box.click()
            box.fill(keyword)
            page.wait_for_timeout(200)
            page.keyboard.press("Enter")
            try:
                page.wait_for_function("() => window.__taskLists.length > 0", timeout=20000)
            except Exception:
                pass
            page.wait_for_timeout(800)

        if page_no > 1:
            sel = f".ant-pagination-item-{page_no} a"
            if page.locator(sel).count() == 0:
                browser.close()
                raise RuntimeError(f"列表没有第 {page_no} 页")
            log(f"[列表] 翻到第 {page_no} 页")
            page.evaluate("() => { window.__taskLists = []; }")
            page.locator(sel).first.click()
            try:
                page.wait_for_function("() => window.__taskLists.length > 0", timeout=20000)
            except Exception:
                pass
            page.wait_for_timeout(800)

        raw = []
        if keyword or page_no > 1:
            raw = page.evaluate(
                "() => { const L = window.__taskLists; return L.length ? L[L.length - 1] : []; }"
            )
            if not raw:
                browser.close()
                if keyword:
                    log(f"[列表] 没有匹配「{keyword}」的剧")
                    return []
                raise RuntimeError(f"第 {page_no} 页没有返回数据，请重试")
            active = page.locator(".ant-pagination-item-active")
            if active.count():
                log(f"[列表] 当前页：{active.first.inner_text().strip()}")
        else:
            raw = parse_rsc_tasks(page.content())
        browser.close()

    tasks, seen = [], set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        task = normalize_task(item)
        if not task["id"] or task["id"] in seen:
            continue
        seen.add(task["id"])
        tasks.append(task)
    return tasks


# ---------------------------------------------------------------- 配置
def load_config() -> dict:
    cfg = {
        "base_url": DEFAULT_BASE,
        "api_token": "",
        "dramas": "462421",
        "auto_speedtest": True,
        "workflow_enabled": False,
        "machine_name": MACHINE_NAME,
        "instance_id": "",
        "client_token": "",
        "client_token_machine": "",
        # 选剧程序默认只用于更新链接：不自动选剧、不自动拉取爆款，需要时在界面手动开启
        "auto_select_enabled": False,
        "auto_select_dynamic": True,
        "auto_select_daily": 10,
        "auto_select_cps_min": 50,
        "auto_select_exclude": "DramaBox,GoodShort",
        "auto_select_interval_min": 30,
        "auto_hitlist_enabled": False,
        "hitlist_interval_min": 30,
        "agent_slots": 3,
        "auto_slots": True,
        "agent_headless": True,
    }
    try:
        if CONFIG_PATH.exists():
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except Exception:
        pass
    # 兼容旧版配置里的 token 字段
    if not cfg.get("api_token") and cfg.get("token"):
        cfg["api_token"] = cfg["token"]
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


SLOTS_STATE_PATH = BASE_DIR / ".state" / "slots_auto.json"
# 槽位算法版本：口径调整时递增，旧版当天缓存即使日期/硬件指纹相同也会在升级后立即重算
SLOTS_ALGO_VERSION = 2


def detect_device_profile() -> dict:
    """读取本机 CPU 核数、物理内存与程序盘可用空间，供并发槽位估算使用。"""
    cores = os.cpu_count() or 4
    ram_gb = 0.0
    if os.name == "nt":
        try:
            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                ram_gb = float(stat.ullTotalPhys) / (1024 ** 3)
        except Exception:
            ram_gb = 0.0
    if ram_gb <= 0:
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        ram_gb = float(line.split()[1]) / (1024 ** 2)
                        break
        except Exception:
            ram_gb = 0.0
    if ram_gb <= 0:
        ram_gb = 8.0  # 读不到时按常见入门配置估算，保守取 8GB
    try:
        disk_free_gb = shutil.disk_usage(str(BASE_DIR)).free / (1024 ** 3)
    except Exception:
        disk_free_gb = 0.0
    return {
        "cores": int(cores),
        "ram_gb": round(ram_gb, 1),
        "disk_free_gb": round(disk_free_gb, 1),
    }


def recommend_agent_slots(profile: dict, pc_type: str = "") -> tuple[int, str]:
    """按设备配置推荐并发槽位（1~8）并返回判定依据。

    每个槽位是一个独立 Chromium，发布上传视频时内存占用约 1.5~2GB（不做转码）；
    系统与界面预留 1.5GB 内存；云电脑 vCPU 为共享资源，CPU 侧按 75% 折算。
    实测 4C/8G 云电脑可稳定跑 3 槽，即为该算法的基准点。
    """
    cores = max(1, int(profile.get("cores") or 1))
    ram_gb = float(profile.get("ram_gb") or 0)
    free_gb = float(profile.get("disk_free_gb") or 0)
    by_ram = int((ram_gb - 1.5) // 1.8) if ram_gb > 0 else 1
    core_factor = 0.75 if pc_type == "cloud_pc" else 1.0
    by_cpu = max(1, int(cores * core_factor))
    slots = max(1, min(MAX_AGENT_SLOTS, min(by_ram, by_cpu)))
    reasons = [f"{cores} 核", f"{ram_gb:.1f} GB 内存"]
    if pc_type == "cloud_pc":
        reasons.append("云电脑按 75% 折算 CPU")
    if free_gb:
        reasons.append(f"磁盘可用 {free_gb:.0f} GB")
    if free_gb and free_gb < 8:
        slots = 1
        reasons.append("磁盘不足仅 1 槽")
    elif free_gb and free_gb < 20:
        slots = min(slots, 2)
        reasons.append("磁盘偏小上限 2")
    return max(1, min(MAX_AGENT_SLOTS, slots)), "，".join(reasons)


# ---------------------------------------------------------------- 本地数据
LOCAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT NOT NULL,
  name TEXT NOT NULL,
  handle TEXT,
  page_url TEXT,
  external_id TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  last_checked TEXT,
  check_note TEXT,
  profile_dir TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_accounts_url ON accounts(platform, page_url);
CREATE TABLE IF NOT EXISTS episodes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  external_id TEXT UNIQUE,
  title TEXT NOT NULL,
  upstream TEXT,
  language TEXT,
  folder TEXT,
  cover_file TEXT,
  video_file TEXT,
  promo_url TEXT,
  app_url TEXT,
  promo_copy TEXT,
  share_rate REAL DEFAULT 57.6,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  episode_id INTEGER NOT NULL,
  account_id INTEGER NOT NULL,
  part INTEGER NOT NULL,
  total INTEGER NOT NULL DEFAULT 1,
  platform TEXT NOT NULL,
  caption TEXT NOT NULL,
  first_comment TEXT,
  link_url TEXT,
  video_file TEXT,
  status TEXT NOT NULL DEFAULT 'draft',
  error TEXT,
  post_url TEXT,
  published_at TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(episode_id, account_id, part)
);
CREATE INDEX IF NOT EXISTS idx_posts_status ON posts(status);
CREATE TABLE IF NOT EXISTS fb_credentials(
  account_id INTEGER PRIMARY KEY,
  uid TEXT UNIQUE,
  email TEXT,
  password_enc TEXT,
  twofa_enc TEXT,
  cookie_enc TEXT,
  cookie_updated_at TEXT,
  verify_state TEXT,
  verify_note TEXT
);
CREATE TABLE IF NOT EXISTS local_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT '',
  machine TEXT NOT NULL DEFAULT '',
  level TEXT NOT NULL DEFAULT 'info',
  msg TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_local_logs_role_ts ON local_logs(role, ts);
"""


# ---------------------------------------------------------------- 浏览器指纹隔离
# 每个账号（个人号 / 公共主页）使用独立且稳定的浏览器指纹：
# 同一台机器上的多个账号即使共用登录目录，UA、屏幕分辨率、时区、语言、
# CPU 核数、内存、WebGL 渲染器与 Canvas 噪声也互不相同。
_FP_UAS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
)
_FP_SCREENS = (
    (1920, 1080, 1920, 950),
    (1600, 900, 1600, 800),
    (1536, 864, 1536, 760),
    (1440, 900, 1440, 800),
    (1366, 768, 1366, 680),
    (1280, 800, 1280, 700),
)
_FP_TIMEZONES = (
    "America/New_York",
    "America/Chicago",
    "America/Los_Angeles",
    "America/Toronto",
    "America/Denver",
)
_FP_WEBGL = (
    ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 580 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
)
_FP_JS_TEMPLATE = r"""(function(){
  const FP = __FP__;
  const def = (obj, prop, val) => {
    try { Object.defineProperty(obj, prop, { get: () => val, configurable: true }); } catch (e) {}
  };
  def(navigator, 'webdriver', false);
  def(navigator, 'platform', 'Win32');
  def(navigator, 'hardwareConcurrency', FP.cores);
  def(navigator, 'deviceMemory', FP.memory);
  def(navigator, 'languages', FP.languages);
  def(navigator, 'language', FP.locale);
  if (!window.chrome) { window.chrome = { runtime: {} }; }
  let calls = 0;
  const bump = (data, s) => {
    calls++;
    if (!data || data.length < 8) return;
    data[0] = (data[0] + ((s + calls) % 3) - 1 + 256) % 256;
    data[1] = (data[1] + ((s * 3 + calls) % 3) - 1 + 256) % 256;
    data[2] = (data[2] + ((s * 5 + calls) % 3) - 1 + 256) % 256;
  };
  try {
    const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function () {
      try {
        const c = this;
        if (c.width > 0 && c.height > 0 && c.width * c.height <= 4000000) {
          const copy = document.createElement('canvas');
          copy.width = c.width; copy.height = c.height;
          const cx = copy.getContext('2d');
          cx.drawImage(c, 0, 0);
          const img = cx.getImageData(0, 0, 1, 1);
          bump(img.data, FP.canvas);
          cx.putImageData(img, 0, 0);
          return origToDataURL.apply(copy, arguments);
        }
      } catch (e) {}
      return origToDataURL.apply(this, arguments);
    };
  } catch (e) {}
  try {
    const origGet = CanvasRenderingContext2D.prototype.getImageData;
    CanvasRenderingContext2D.prototype.getImageData = function () {
      const res = origGet.apply(this, arguments);
      try { if (res && res.data) bump(res.data, FP.canvas); } catch (e) {}
      return res;
    };
  } catch (e) {}
  const patchGL = (proto) => {
    if (!proto || !proto.getParameter) return;
    const orig = proto.getParameter;
    proto.getParameter = function (p) {
      try {
        if (p === 0x1F00 || p === 0x9245) return FP.glVendor;
        if (p === 0x1F01 || p === 0x9246) return FP.glRenderer;
      } catch (e) {}
      return orig.apply(this, [p]);
    };
  };
  patchGL(window.WebGLRenderingContext && WebGLRenderingContext.prototype);
  patchGL(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype);
})();"""


def _legacy_fb_fingerprint(key) -> dict:
    """旧版本地指纹算法：仅用于旧环境首次迁移时冻结原指纹，不能随意修改。"""
    if isinstance(key, dict):
        raw = str(key.get("page_url") or "").strip().lower()
        if not raw:
            raw = f"id:{key.get('id') or key.get('name') or ''}"
    else:
        raw = str(key or "").strip().lower()
    seed = int(hashlib.sha256(("wangpai-fp-v1:" + raw).encode("utf-8")).hexdigest()[:12], 16)
    rng = random.Random(seed)
    sw, sh, vw, vh = rng.choice(_FP_SCREENS)
    vendor, renderer = rng.choice(_FP_WEBGL)
    tz = rng.choice(_FP_TIMEZONES)
    locale = "en-US"
    return {
        "ua": rng.choice(_FP_UAS),
        "sw": sw, "sh": sh, "vw": vw, "vh": vh,
        "tz": tz,
        "locale": locale,
        "languages": [locale, "en"],
        "cores": rng.choice((4, 8, 8, 12, 16)),
        "memory": rng.choice((8, 8, 16)),
        "glVendor": vendor,
        "glRenderer": renderer,
        "canvas": seed % 100000,
        "color_scheme": rng.choice(("light", "light", "dark")),
    }


def fb_fingerprint(key) -> dict:
    """优先使用服务端下发并冻结在账号/环境里的指纹；未分配环境时退回旧算法。"""
    if isinstance(key, dict):
        for field in ("env_fingerprint", "fingerprint_json"):
            raw = key.get(field)
            if not raw:
                continue
            try:
                fp = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(fp, dict) and fp.get("ua") and fp.get("tz"):
                    return fp
            except Exception:
                pass
    return _legacy_fb_fingerprint(key)


def fb_launch_options(key, headless: bool = False, fp: dict | None = None) -> tuple:
    """返回 Playwright launch_persistent_context 的指纹参数和 init script。"""
    if not isinstance(fp, dict) or not fp.get("ua"):
        fp = fb_fingerprint(key)
    fp = dict(fp)
    fp.setdefault("languages", [fp.get("locale") or "en-US", "en"])
    opts = {
        "headless": headless,
        "user_agent": fp["ua"],
        "viewport": {"width": fp["vw"], "height": fp["vh"]},
        "screen": {"width": fp["sw"], "height": fp["sh"]},
        "locale": fp["locale"],
        "timezone_id": fp["tz"],
        "device_scale_factor": 1,
        "color_scheme": fp.get("color_scheme") or "light",
        "extra_http_headers": {
            "Accept-Language": f"{fp['locale']},en;q=0.9",
        },
        "args": [
            "--disable-blink-features=AutomationControlled",
            # 自动拒绝通知/摄像头/麦克风权限气泡，避免遮挡页面元素
            "--deny-permission-prompts",
        ],
    }
    script = _FP_JS_TEMPLATE.replace("__FP__", json.dumps(fp, ensure_ascii=False))
    return opts, script


# 统一使用英文 Facebook 界面：识别文案和按钮只针对英文，减少多语言歧义导致的失败
FB_UI_LOCALE = "en_US"


def fb_english_url(url: str) -> str:
    """给 Facebook 链接统一附加英文界面参数 locale=en_US（非 FB 链接原样返回）。"""
    text = str(url or "").strip()
    if not text or "facebook.com" not in text:
        return text
    try:
        parts = urllib.parse.urlsplit(text)
        pairs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
            if k != "locale"
        ]
        pairs.append(("locale", FB_UI_LOCALE))
        return urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(pairs), parts.fragment)
        )
    except Exception:
        return text


def apply_fb_english(ctx) -> None:
    """给浏览器环境写入英文界面 Cookie，保证后续打开的 FB 页面都是英文。"""
    cookies = []
    for domain in (".facebook.com", "www.facebook.com"):
        cookies.append({
            "name": "locale",
            "value": FB_UI_LOCALE,
            "domain": domain,
            "path": "/",
            "secure": True,
            "httpOnly": False,
            "sameSite": "None",
        })
    try:
        ctx.add_cookies(cookies)
    except Exception:
        pass


def fb_guard_page(page) -> None:
    """给页面挂载原生弹窗自动确认，避免 JS alert/confirm 让 Playwright 调用一直挂起。"""
    try:
        if getattr(page, "_fb_dialog_hook", False):
            return
        setattr(page, "_fb_dialog_hook", True)

        def _accept(dialog):
            try:
                dialog.accept()
            except Exception:
                pass

        page.on("dialog", _accept)
    except Exception:
        pass


def fb_deny_permissions(ctx) -> int:
    """通过 CDP 预先拒绝通知/摄像头/麦克风权限，防止浏览器权限气泡遮挡页面操作。"""
    if ctx is None:
        return 0
    browser = getattr(ctx, "browser", None)
    session = None
    try:
        if browser is not None:
            try:
                session = browser.new_browser_cdp_session()
            except Exception:
                session = None
        if session is None:
            try:
                pages = list(getattr(ctx, "pages", []) or [])
                if pages:
                    session = ctx.new_cdp_session(pages[0])
            except Exception:
                session = None
        if session is None:
            return 0
        sent = 0
        for name in ("notifications", "camera", "microphone"):
            try:
                session.send(
                    "Browser.setPermission",
                    {"permission": {"name": name, "setting": "denied"}},
                )
                sent += 1
            except Exception:
                pass
        try:
            session.detach()
        except Exception:
            pass
        return sent
    except Exception:
        return 0


def fb_install_context_guards(ctx) -> None:
    """浏览器上下文启动后统一挂原生弹窗处理和权限预拒，覆盖后续新开的所有页面。"""
    try:
        if not getattr(ctx, "_fb_guard_installed", False):
            setattr(ctx, "_fb_guard_installed", True)
            for pg in list(getattr(ctx, "pages", []) or []):
                fb_guard_page(pg)
            try:
                ctx.on("page", fb_guard_page)
            except Exception:
                pass
    except Exception:
        pass
    fb_deny_permissions(ctx)


MBS_ASSET_CACHE_PATH = BASE_DIR / ".state" / "mbs_assets.json"
MBS_CACHE_LOCK = threading.Lock()
MBS_LINK_SELECTORS = [
    'a:has-text("Meta Business Suite")',
    '[role=link]:has-text("Meta Business Suite")',
    '[role=button]:has-text("Meta Business Suite")',
    'a:has-text("Meta 商务套件")',
    '[role=link]:has-text("Meta 商务套件")',
    '[role=button]:has-text("Meta 商务套件")',
    'a:has-text("商务套件")',
    'a:has-text("Business Suite")',
]

MBS_JS_ROWS = r"""(scr) => {
    const S = e => (e.textContent || '').replace(/\s+/g, ' ').trim();
    const vis = e => {
        if (!e || !e.getBoundingClientRect) return false;
        const r = e.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) return false;
        const st = getComputedStyle(e);
        return st.visibility !== 'hidden' && st.display !== 'none' &&
               parseFloat(st.opacity || '1') > 0.05;
    };
    const NOW = ['立即发布', 'Publish now', 'Publish Now', '马上发布'];
    const SCHED = ['发定时帖', '定时发布', '排期发布', 'Schedule', 'Schedule post', 'Schedule Post'];
    const DRAFT = ['存为草稿', '保存草稿', 'Save as draft', 'Save draft'];
    const isNow = t => NOW.indexOf(t) >= 0;
    const isSched = t => SCHED.some(x => t === x || t.indexOf(x) === 0);
    // 已设置定时的行，行头会变成时间/日期文本；必须同样认作行头，
    // 否则设置完一行后该行从结果里消失，后续行索引整体前移导致错行。
    const isClock = t =>
        /(?:\d{1,2}:\d{2}\s*(?:AM|PM)?)|(?:\d{1,2}\s*月\s*\d{1,2}\s*日)|(?:\d{1,2}\/\d{1,2}(?:\/\d{2,4})?)|(?:已排期|已排定|已定时|Scheduled|Rescheduled)|(?:\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s*\d{1,2})|(?:Today|Tomorrow|今天|明天|今日|明日)/i.test(t);
    const popups = [];
    for (const e of document.querySelectorAll('div')) {
        const r = e.getBoundingClientRect();
        if (r.width === 0 || r.height === 0 || r.width > 700 || r.height > 700) continue;
        const ins = [...e.querySelectorAll('div,span,button')]
            .filter(x => x.childElementCount === 0 && vis(x));
        const has = f => ins.some(x => f(S(x)));
        if (has(isNow) && has(isSched) && has(isDraft)) popups.push(e);
    }
    const inPopup = el => popups.some(p => p.contains(el));
    const boxes = [...document.querySelectorAll('div[contenteditable="true"]')]
        .filter(e => vis(e) && !inPopup(e));
    const out = [];
    const used = [];
    for (const box of boxes) {
        let p = box, row = null, head = null;
        for (let k = 0; k < 14 && p; k++) {
            p = p.parentElement;
            if (!p || p.tagName === 'BODY' || p.tagName === 'HTML') break;
            const inner = [...p.querySelectorAll('div[contenteditable="true"]')].filter(vis);
            if (inner.length > 1) break;  // 已跨到多行容器，停止向上
            const leaves = [...p.querySelectorAll('div,span,button')].filter(
                x => vis(x) && x.childElementCount === 0);
            const hit = leaves.find(x => {
                const t = S(x);
                if (!t || t.length > 40) return false;
                return isNow(t) || isSched(t) || isClock(t);
            });
            if (hit) { row = p; head = hit; break; }
        }
        if (!row || !head) continue;
        if (used.indexOf(row) >= 0) continue;
        used.push(row);
        const hasTime = s => /月\d{1,2}日|\d{1,2}:\d{2}|\d{4}\/\d{1,2}\/\d{1,2}|\d{1,2}\/\d{1,2}\/\d{4}/.test(s);
        let rt = S(row).slice(0, 1500);
        let up = head;
        for (let k = 0; k < 6 && up; k++) {
            up = up.parentElement;
            if (!up) break;
            const s2 = S(up);
            if (hasTime(s2)) { rt = s2.slice(0, 400); break; }
            if (up === row) break;
        }
        if (out.length === scr) {
            try { head.scrollIntoView({block: 'center'}); } catch (err) {}
        }
        const r = head.getBoundingClientRect();
        out.push({x: r.x + r.width / 2, y: r.y + r.height / 2, text: S(head), rowText: rt});
    }
    return out;
}"""

MBS_JS_TAG_ROWS = r"""() => {
    const S = e => (e.textContent || '').replace(/\s+/g, ' ').trim();
    const vis = e => {
        if (!e || !e.getBoundingClientRect) return false;
        const r = e.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) return false;
        const st = getComputedStyle(e);
        return st.visibility !== 'hidden' && st.display !== 'none' &&
               parseFloat(st.opacity || '1') > 0.05;
    };
    const NOW = ['立即发布', 'Publish now', 'Publish Now', '马上发布'];
    const SCHED = ['发定时帖', '定时发布', '排期发布', 'Schedule', 'Schedule post', 'Schedule Post'];
    const DRAFT = ['存为草稿', '保存草稿', 'Save as draft', 'Save draft'];
    const isNow = t => NOW.indexOf(t) >= 0;
    const isSched = t => SCHED.some(x => t === x || t.indexOf(x) === 0);
    const isClock = t =>
        /(?:\d{1,2}:\d{2}\s*(?:AM|PM)?)|(?:\d{1,2}\s*月\s*\d{1,2}\s*日)|(?:\d{1,2}\/\d{1,2}(?:\/\d{2,4})?)|(?:已排期|已排定|已定时|Scheduled|Rescheduled)|(?:\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s*\d{1,2})|(?:Today|Tomorrow|今天|明天|今日|明日)/i.test(t);
    const popups = [];
    for (const e of document.querySelectorAll('div')) {
        const r = e.getBoundingClientRect();
        if (r.width === 0 || r.height === 0 || r.width > 700 || r.height > 700) continue;
        const ins = [...e.querySelectorAll('div,span,button')]
            .filter(x => x.childElementCount === 0 && vis(x));
        const has = f => ins.some(x => f(S(x)));
        if (has(isNow) && has(isSched) && has(isDraft)) popups.push(e);
    }
    const inPopup = el => popups.some(p => p.contains(el));
    const boxes = [...document.querySelectorAll('div[contenteditable="true"]')]
        .filter(e => vis(e) && !inPopup(e));
    document.querySelectorAll('[data-wp-mbs-row]').forEach(
        e => e.removeAttribute('data-wp-mbs-row'));
    const rows = [];
    for (const box of boxes) {
        let p = box, row = null, head = null;
        for (let k = 0; k < 14 && p; k++) {
            p = p.parentElement;
            if (!p || p.tagName === 'BODY' || p.tagName === 'HTML') break;
            const inner = [...p.querySelectorAll('div[contenteditable="true"]')].filter(vis);
            if (inner.length > 1) break;
            const leaves = [...p.querySelectorAll('div,span,button')].filter(
                x => vis(x) && x.childElementCount === 0);
            const hit = leaves.find(x => {
                const t = S(x);
                if (!t || t.length > 40) return false;
                return isNow(t) || isSched(t) || isClock(t);
            });
            if (hit) { row = p; head = hit; break; }
        }
        if (!row || !head) continue;
        if (rows.indexOf(row) >= 0) continue;
        rows.push(row);
    }
    rows.forEach((row, i) => row.setAttribute('data-wp-mbs-row', String(i)));
    return rows.length;
}"""

COVER_JS_FIND = r"""(args) => {
    args = args || {};
    const clean = s => String(s || '')
        .replace(/[\u200b-\u200d\ufeff\u00a0]/g, ' ')
        .replace(/\s+/g, ' ').trim();
    const vis = e => {
        if (!e || !e.getBoundingClientRect) return false;
        const r = e.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) return false;
        if (r.bottom < 0 || r.top > window.innerHeight ||
            r.right < 0 || r.left > window.innerWidth) return false;
        const st = getComputedStyle(e);
        return st.visibility !== 'hidden' && st.display !== 'none' &&
               parseFloat(st.opacity || '1') > 0.05;
    };
    const pat = new RegExp(args.pattern || '', 'i');
    const excl = args.exclude ? new RegExp(args.exclude, 'i') : null;
    const roots = [];
    if (args.scope) {
        const sc = document.querySelector(args.scope);
        if (sc) roots.push(sc);
    }
    if (!roots.length) {
        const dlgs = [...document.querySelectorAll(
            '[role="menu"],[role="dialog"],[role="alertdialog"],[aria-modal="true"]')]
            .filter(d => {
                const r = d.getBoundingClientRect();
                return r.width > 60 && r.height > 30 && vis(d) &&
                       !d.hasAttribute('data-wp-mbs-row');
            });
        if (dlgs.length) roots.push(dlgs[dlgs.length - 1]);
        if (!args.popupOnly) roots.push(document);
    }
    window.__wpCoverCtl = null;
    for (const root of roots) {
        let best = null;
        for (const el of root.querySelectorAll(
            'button,[role="button"],[role="menuitem"],[role="link"],a,label,div,span')) {
            if (!vis(el)) continue;
            if (el.closest('[aria-hidden="true"]')) continue;
            if (el.isContentEditable || el.closest('[contenteditable="true"]')) continue;
            const r = el.getBoundingClientRect();
            if (r.width > 900 || r.height > 500) continue;
            const text = clean(el.innerText || el.textContent);
            const aria = clean(el.getAttribute('aria-label') || '');
            const title = clean(el.getAttribute('title') || '');
            const label = [aria, title, text].filter(Boolean).join(' ');
            if (!label || label.length > 80) continue;
            if (!pat.test(label)) continue;
            if (excl && excl.test(label)) continue;
            let childMatch = false;
            for (const c of el.children) {
                if (!vis(c)) continue;
                const cl = [
                    clean(c.innerText || c.textContent),
                    clean(c.getAttribute('aria-label') || ''),
                    clean(c.getAttribute('title') || ''),
                ].filter(Boolean).join(' ');
                if (cl && cl.length <= 60 && pat.test(cl) &&
                    !(excl && excl.test(cl))) {
                    childMatch = true;
                    break;
                }
            }
            if (childMatch) continue;
            let score = 0;
            const tag = el.tagName;
            const role = (el.getAttribute('role') || '').toLowerCase();
            if (tag === 'BUTTON' || role === 'button' || role === 'menuitem' || role === 'link') score += 5;
            if (el.childElementCount === 0) score += 2;
            if (text && text.length <= 24) score += 2;
            if (aria || title) score += 1;
            if (r.width * r.height <= 70000) score += 1;
            if (el.getAttribute('aria-disabled') === 'true' || el.disabled) score -= 8;
            if (!best || score > best.score) best = {el: el, score: score, r: r, label: label};
        }
        if (best) {
            window.__wpCoverCtl = best.el;
            return {
                x: best.r.x + best.r.width / 2,
                y: best.r.y + best.r.height / 2,
                label: best.label.slice(0, 60),
                score: best.score,
            };
        }
    }
    return null;
}"""

MBS_JS_POPUP_TAB = r"""() => {
    const vis = e => {
        if (!e || !e.getBoundingClientRect) return false;
        const r = e.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) return false;
        if (r.bottom < -20 || r.top > window.innerHeight + 20) return false;
        const st = getComputedStyle(e);
        return st.visibility !== 'hidden' && st.display !== 'none' &&
               parseFloat(st.opacity || '1') > 0.05;
    };
    const txt = e => (e.innerText || '').trim();
    const nows = ['立即发布', 'Publish now', 'Publish Now'];
    const scheds = ['发定时帖', '定时发布', 'Schedule', 'Schedule post'];
    const drafts = ['存为草稿', '保存草稿', 'Save as draft', 'Save draft'];
    const cands = [];
    for (const e of document.querySelectorAll('div')) {
        const r = e.getBoundingClientRect();
        if (r.width === 0 || r.height === 0 || r.width > 800 || r.height > 800) continue;
        const ins = [...e.querySelectorAll('div,span,button')]
            .filter(x => x.childElementCount === 0 && vis(x));
        const has = arr => ins.some(x => arr.indexOf(txt(x)) >= 0);
        if (has(nows) && has(scheds) && has(drafts)) cands.push([ins.length, e]);
    }
    if (!cands.length) return null;
    cands.sort((a, b) => a[0] - b[0]);
    const popup = cands[0][1];
    const opt = [...popup.querySelectorAll('div,span,button')].find(
        x => x.childElementCount === 0 && vis(x) && scheds.indexOf(txt(x)) >= 0);
    if (!opt) return null;
    const r = opt.getBoundingClientRect();
    return {x: r.x + r.width / 2, y: r.y + r.height / 2};
}"""

MBS_JS_UPDATE = r"""() => {
    const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const labels = ['更新', 'Update'];
    const findIn = root => [...root.querySelectorAll('div,span,button')].find(
        x => x.childElementCount === 0 && labels.indexOf((x.textContent || '').trim()) >= 0 && vis(x));
    const din = document.querySelector('input[placeholder*="年"]') ||
                document.querySelector('input[placeholder*="year" i]');
    let o = null;
    if (din) {
        let p = din;
        for (let i = 0; i < 10 && p; i++) {
            p = p.parentElement;
            if (!p) break;
            o = findIn(p);
            if (o) break;
        }
    }
    if (!o) o = findIn(document);
    if (!o) return null;
    const r = o.getBoundingClientRect();
    return {x: r.x + r.width / 2, y: r.y + r.height / 2};
}"""

MBS_JS_DIAG = r"""(i) => {
    const S = e => (e.textContent || '').replace(/\s+/g, ' ').trim();
    const heads = [...document.querySelectorAll('div,span,button')].filter(e => {
        if (e.childElementCount !== 0) return false;
        const r = e.getBoundingClientRect();
        if (!(r.width > 0 && r.height > 0)) return false;
        const t = S(e);
        return ['立即发布', 'Publish now', '发定时帖', '定时发布', 'Schedule', 'Schedule post']
            .some(x => t === x || t.indexOf(x) === 0);
    });
    const din = document.querySelector('input[placeholder*="年"]') ||
                document.querySelector('input[placeholder*="year" i]');
    const hin = document.querySelector('input[aria-label="小时"]') ||
                document.querySelector('input[aria-label*="Hour" i]') ||
                document.querySelector('input[aria-label*="时间" i]');
    const boxes = [...document.querySelectorAll('div[contenteditable="true"]')]
        .filter(e => e.getBoundingClientRect().width > 0);
    return {i: i, boxes: boxes.length, heads: heads.length,
            headTexts: heads.map(e => S(e)).slice(0, 12),
            dateVal: din ? din.value : null,
            hourVal: hin ? hin.value : null};
}"""

AI_LABEL_JS_FIND = r"""(args) => {
    args = args || {};
    const clean = s => String(s || '')
        .replace(/[\u200b-\u200d\ufeff\u00a0]/g, ' ')
        .replace(/\s+/g, ' ').trim();
    const vis = e => {
        if (!e || !e.getBoundingClientRect) return false;
        const r = e.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) return false;
        const st = getComputedStyle(e);
        return st.visibility !== 'hidden' && st.display !== 'none' &&
               parseFloat(st.opacity || '1') > 0.05;
    };
    let root = document;
    if (args.scope) {
        try { root = document.querySelector(args.scope) || document; } catch (err) { root = document; }
    }
    const isAi = (raw) => {
        if (!raw || raw.length > 140) return false;
        if (!/(\bAI\b|人工智能)/i.test(raw)) return false;
        if (!/(標籤|标签|label|標示|标示|標註|标注|生成|generated|聲明|声明|disclosure|內容|内容|content)/i.test(raw)) return false;
        if (/(助手|assistant|聊天|chat|翻譯|翻译|字幕|caption|音樂|音乐|歌曲|song|配音|voice|語音|语音|特效|effect|創作|创作|studio|頭像|头像|avatar|封面|cover|描述|description|文案|模板|template|違反|违反|守則|守则|未標示|未标注|受限|限制)/i.test(raw)) return false;
        return true;
    };
    const stateOf = (target, blob) => {
        const aria = clean(target.getAttribute && target.getAttribute('aria-checked')).toLowerCase();
        if (aria === 'true') return 'on';
        if (aria === 'false') return 'off';
        let inp = null;
        try {
            if (target.matches && target.matches('input[type="checkbox"],input[type="radio"]')) inp = target;
            else if (target.querySelector) inp = target.querySelector('input[type="checkbox"],input[type="radio"]');
        } catch (err) {}
        if (inp) return inp.checked ? 'on' : 'off';
        if (/(\boff\b|關閉|关闭|未開啟|未开启|未啟用|未启用|未加入|未添加|尚未)/i.test(blob)) return 'off';
        if (/(\bon\b|已開啟|已开启|已啟用|已启用|已加入|已添加|已標示|已标注|已勾選|已勾选)/i.test(blob)) return 'on';
        if (/^(?:加入|添加|加上|add\b|開啟|开启|enable\b)/i.test(blob)) return 'off';
        return 'unknown';
    };
    const hints = [];
    for (const e of root.querySelectorAll(
        'div,span,button,[role="button"],[role="menuitem"],label')) {
        if (!vis(e)) continue;
        if (e.isContentEditable || e.closest('[contenteditable="true"]')) continue;
        const t = clean(e.textContent);
        if (!/\bAI\b/i.test(t) || t.length > 90) continue;
        if (hints.indexOf(t) < 0) hints.push(t);
        if (hints.length >= 10) break;
    }
    let best = null;
    for (const el of root.querySelectorAll(
        'button,[role="button"],[role="switch"],[role="checkbox"],[role="menuitem"],' +
        'label,input[type="checkbox"],div,span')) {
        if (!vis(el)) continue;
        if (el.closest('[aria-hidden="true"]')) continue;
        if (el.isContentEditable || el.closest('[contenteditable="true"]')) continue;
        const text = clean(el.innerText || el.textContent);
        const aria = clean(el.getAttribute('aria-label') || '');
        const title = clean(el.getAttribute('title') || '');
        const blob = [aria, title, text].filter(Boolean).join(' ');
        if (!isAi(blob)) continue;
        const r0 = el.getBoundingClientRect();
        if (r0.width > 720 || r0.height > 220) continue;
        let target = el;
        try {
            const inter = el.closest(
                'button,[role="button"],[role="switch"],[role="checkbox"],[role="menuitem"],label');
            if (inter && vis(inter)) {
                const ir = inter.getBoundingClientRect();
                if (ir.width <= 720 && ir.height <= 220) target = inter;
            }
        } catch (err) {}
        const tText = clean(target.innerText || target.textContent);
        const tAria = clean(target.getAttribute('aria-label') || '');
        const tTitle = clean(target.getAttribute('title') || '');
        const tBlob = [tAria, tTitle, tText].filter(Boolean).join(' ');
        let finalBlob = isAi(tBlob) ? tBlob : blob;
        if (!isAi(tBlob)) target = el;
        // 文字标签旁边的独立开关：点击真正的 switch/checkbox
        const tRole = (target.getAttribute('role') || '').toLowerCase();
        const isCtl = target.tagName === 'INPUT' || target.tagName === 'BUTTON' ||
            tRole === 'switch' || tRole === 'checkbox' || tRole === 'menuitem';
        if (!isCtl) {
            let box = target.parentElement;
            for (let depth = 0; box && depth < 3; depth += 1, box = box.parentElement) {
                let ctrls = [];
                try {
                    ctrls = Array.from(box.querySelectorAll(
                        '[role="switch"],[role="checkbox"],input[type="checkbox"]'));
                } catch (err) { ctrls = []; }
                if (ctrls.length === 1 && vis(ctrls[0])) {
                    const cr = ctrls[0].getBoundingClientRect();
                    if (cr.width <= 260 && cr.height <= 120) {
                        target = ctrls[0];
                        finalBlob = blob;
                        break;
                    }
                }
                if (ctrls.length > 1) break;
            }
        }
        const state = stateOf(target, finalBlob);
        let score = 0;
        const tag = target.tagName;
        const role = (target.getAttribute('role') || '').toLowerCase();
        if (tag === 'BUTTON' || tag === 'INPUT' || tag === 'LABEL' ||
            role === 'button' || role === 'switch' || role === 'checkbox' || role === 'menuitem') score += 6;
        if (target.childElementCount === 0) score += 2;
        if (/標籤|标签|label/i.test(finalBlob)) score += 3;
        if (state === 'off') score += 2;
        if (state === 'on') score += 1;
        if (finalBlob.length <= 30) score += 1;
        if ((target.getAttribute('role') || '').toLowerCase() === 'switch' ||
            (target.getAttribute('role') || '').toLowerCase() === 'checkbox') score += 2;
        if (target.getAttribute('aria-disabled') === 'true' || target.disabled) score -= 8;
        if (!best || score > best.score) {
            best = {el: target, score: score, state: state, label: finalBlob.slice(0, 80)};
        }
    }
    if (!best) {
        return {found: false, hints: hints.slice(0, 8)};
    }
    try { best.el.scrollIntoView({block: 'center', inline: 'center'}); } catch (err) {}
    const r = best.el.getBoundingClientRect();
    return {
        found: true,
        x: r.x + r.width / 2,
        y: r.y + r.height / 2,
        state: best.state,
        label: best.label,
        tag: best.el.tagName,
        role: best.el.getAttribute('role') || '',
        checked: best.el.getAttribute('aria-checked') || '',
        score: best.score
    };
}"""

MBS_JS_FIND_PUBLISH = r"""(labels) => {
    const norm = t => (t || '')
        .replace(/[\u200b-\u200d\ufeff\u00a0]/g, '')
        .replace(/\s+/g, ' ').trim();
    const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const inRow = el => {
        let p = el;
        for (let i = 0; i < 10; i++) {
            p = p.parentElement;
            if (!p || p.tagName === 'BODY' || p.tagName === 'HTML') return false;
            if (!p.querySelector || !p.querySelector('div[contenteditable="true"]')) continue;
            const r = p.getBoundingClientRect();
            return r.height > 0 && r.height < window.innerHeight * 0.5;
        }
        return false;
    };
    const isDisabled = e => {
        if (!e) return true;
        if (e.getAttribute('aria-disabled') === 'true' || e.disabled === true ||
            e.hasAttribute('disabled')) return true;
        const cls = String(e.className || '');
        if (/\bdisabled\b/i.test(cls)) return true;
        return false;
    };
    const out = [];
    for (const e of document.querySelectorAll('div,span,button,[role=button]')) {
        if (!vis(e)) continue;
        if ([...e.children].some(c => norm(c.textContent).length > 0)) continue;
        const t = norm(e.innerText || e.textContent);
        if (labels.indexOf(t) < 0) continue;
        if (inRow(e)) continue;
        const r = e.getBoundingClientRect();
        let onTop = null, covered = '';
        const x = r.x + r.width / 2, y = r.y + r.height / 2;
        try {
            const e2 = document.elementFromPoint(x, y);
            if (e2) {
                onTop = e2 === e || e.contains(e2) || e2.contains(e);
                if (!onTop) covered = norm(e2.innerText || e2.tagName || '');
            }
        } catch (err) {}
        out.push({el: e, x: x, y: y, text: t, disabled: isDisabled(e),
                  onTop: onTop, covered: covered, top: r.top});
    }
    if (!out.length) return null;
    out.sort((a, b) => b.top - a.top);
    const best = out[0];
    window.__mbsPubEl = best.el;
    return {x: best.x, y: best.y, text: best.text, disabled: best.disabled,
            onTop: best.onTop, covered: best.covered, count: out.length};
}"""

MBS_JS_PUBLISH_STATE = r"""() => {
    const norm = t => (t || '')
        .replace(/[\u200b-\u200d\ufeff\u00a0]/g, '')
        .replace(/\s+/g, ' ').trim();
    const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
    const dialogs = [...document.querySelectorAll('[role=dialog],[role=alertdialog],[aria-modal="true"]')]
        .filter(d => { const r = d.getBoundingClientRect(); return r.width > 120 && r.height > 60; });
    const dialogTexts = dialogs.map(d => norm(d.innerText)).filter(Boolean);
    const body = norm(document.body.innerText);
    const failWords = ['无法处理你的 Reels', '以下 Reels 未处理', 'Unable to process your Reels',
                       "We couldn't process your Reels", '部分 Reels 未处理', 'Reels 未处理'];
    let fail = '';
    for (const t of dialogTexts) {
        if (failWords.some(w => t.indexOf(w) >= 0)) { fail = t; break; }
    }
    if (!fail && body.indexOf('无法处理你的 Reels') >= 0) {
        const i = body.indexOf('无法处理你的 Reels');
        fail = body.slice(Math.max(0, i - 40), i + 320);
    }
    const leafBtn = (d, names) => {
        for (const e of d.querySelectorAll('div,span,button,[role=button]')) {
            if (!vis(e)) continue;
            if ([...e.children].some(c => norm(c.textContent).length > 0)) continue;
            const t = norm(e.innerText || e.textContent);
            if (names.indexOf(t) >= 0) {
                const r = e.getBoundingClientRect();
                return {x: r.x + r.width / 2, y: r.y + r.height / 2, text: t};
            }
        }
        return null;
    };
    let done = null, close = null;
    for (const d of dialogs) {
        if (!done) done = leafBtn(d, ['完成', 'Done', '确定', 'OK']);
        if (!close) close = leafBtn(d, ['关闭', 'Close', '取消', 'Cancel']);
    }
    const successLike = dialogTexts.some(t =>
        /批量上传处理中|Bulk upload|已排期|Scheduled|发布成功|Reels?.*(处理|排期|发布)|已提交/i.test(t));
    const mbsPub = document.querySelector('[role=button]');
    return {fail: fail, done: done, close: close, dialogs: dialogTexts.slice(0, 3),
            successLike: successLike};
}"""


def load_mbs_asset_cache() -> dict:
    with MBS_CACHE_LOCK:
        try:
            if MBS_ASSET_CACHE_PATH.exists():
                data = json.loads(MBS_ASSET_CACHE_PATH.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {}


def save_mbs_asset_cache(data: dict) -> None:
    with MBS_CACHE_LOCK:
        try:
            MBS_ASSET_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            MBS_ASSET_CACHE_PATH.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass


def launch_fb_context(p, env_dir, key, headless: bool = False):
    """以环境唯一指纹启动 FB 持久化浏览器；受管环境启动前先申请全平台租约。"""
    env_dir = Path(env_dir)
    meta = read_env_meta(env_dir)
    fp = meta.get("fingerprint_json") if isinstance(meta, dict) else None
    lease = _acquire_env_lease(env_dir)
    try:
        opts, script = fb_launch_options(key, headless=headless, fp=fp)
        ctx = launch_persistent_chromium(p, env_dir, log=APP_LOG, **opts)
    except Exception:
        if lease:
            lease.release()
        raise
    try:
        ctx.add_init_script(script)
    except Exception:
        pass
    apply_fb_english(ctx)
    try:
        fb_install_context_guards(ctx)
    except Exception:
        pass
    if lease:
        state = {"released": False}

        def _release_ctx():
            if state["released"]:
                return
            state["released"] = True
            try:
                lease.release()
            except Exception as exc:
                APP_LOG(f"[环境] 释放租约失败 {lease.env_id}：{exc}")

        try:
            ctx.on("close", lambda *_: _release_ctx())
        except Exception:
            pass
        try:
            orig_close = ctx.close

            def _close_wrapped(*args, **kwargs):
                try:
                    return orig_close(*args, **kwargs)
                finally:
                    _release_ctx()

            ctx.close = _close_wrapped
        except Exception:
            pass
    return ctx


def local_db() -> sqlite3.Connection:
    conn = sqlite3.connect(LOCAL_DB, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


# ---------------------------------------------------------------- 浏览器环境
def _profile_dir_value(path: Path) -> str:
    """数据库里存相对 BASE_DIR 的路径，整个目录搬家后仍然有效。"""
    try:
        return path.resolve().relative_to(BASE_DIR.resolve()).as_posix()
    except Exception:
        return str(path)


def _acct_value(account, key: str, default=""):
    try:
        if account is None:
            return default
        if hasattr(account, "get"):
            v = account.get(key, default)
        else:
            v = account[key]
        return default if v is None else v
    except Exception:
        return default


def _env_platform(local_platform: str) -> str:
    p = str(local_platform or "").strip()
    if p == "facebook_profile":
        return "facebook_profile"
    if p in ("facebook", "facebook_page"):
        return "facebook_page"
    return p or "facebook_profile"


def _load_local_account(account_id: int) -> dict | None:
    if not account_id:
        return None
    conn = local_db()
    try:
        row = conn.execute("SELECT * FROM accounts WHERE id=?", (int(account_id),)).fetchone()
        return dict(row) if row else None
    except Exception:
        return None
    finally:
        conn.close()


def _hydrate_account(account) -> dict:
    """把 sqlite Row 或只带部分字段的 dict 补全为完整账号行（含全局环境字段）。"""
    if isinstance(account, dict):
        data = dict(account)
    elif hasattr(account, "keys"):
        data = {k: account[k] for k in account.keys()}
    else:
        data = dict(account or {})
    aid = int(data.get("id") or 0)
    if aid:
        row = _load_local_account(aid)
        if row:
            merged = row
            for k, v in data.items():
                if v not in (None, "") or k not in merged:
                    merged[k] = v
            # 环境归属字段以本地库为准，避免旧调用方传入的空字段覆盖
            for k in ("env_id", "env_fingerprint", "env_fingerprint_version", "server_account_id"):
                rv = row.get(k)
                if rv not in (None, ""):
                    merged[k] = rv
            data = merged
    return data


def _raw_profile_path(account) -> Path:
    """旧版目录逻辑：profile_dir 优先，否则 .state/fb_profiles/a<id>。"""
    raw = str(_acct_value(account, "profile_dir") or "").strip()
    if raw:
        path = Path(raw)
        return path if path.is_absolute() else BASE_DIR / path
    return FB_PROFILES_DIR / f"a{int(_acct_value(account, 'id') or 0)}"


def account_profile_path(account) -> Path:
    """账号的浏览器环境目录：优先 .state/browser_envs/<env_id>，兼容旧 profile_dir。"""
    env_id = str(_acct_value(account, "env_id") or "").strip()
    rawp = _raw_profile_path(account)
    if env_id:
        target = BROWSER_ENVS_DIR / env_id
        if target.exists():
            return target
        # 迁移尚未完成：旧目录还在时继续用旧目录，避免丢登录态
        if rawp.exists() and rawp.resolve() != target.resolve():
            return rawp
        return target
    return rawp


def account_profile_label(account) -> str:
    """界面上展示的环境名称。"""
    path = account_profile_path(account)
    try:
        if path.resolve() == FB_STATE_DIR.resolve():
            return "默认环境（旧版）"
    except Exception:
        pass
    return path.name


def read_env_meta(env_dir) -> dict | None:
    try:
        meta_path = Path(env_dir) / ENV_META_FILE
        if not meta_path.is_file():
            return None
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def write_env_meta(env_dir, env: dict) -> None:
    """把服务端下发的 env_id/指纹写入环境目录，迁移目录时自动随之移动。"""
    if not isinstance(env, dict) or not env.get("env_id"):
        return
    fp = env.get("fingerprint_json")
    if isinstance(fp, str):
        try:
            fp = json.loads(fp)
        except Exception:
            fp = {}
    try:
        path = Path(env_dir)
        path.mkdir(parents=True, exist_ok=True)
        meta = {
            "env_id": str(env.get("env_id") or ""),
            "fingerprint_version": int(env.get("fingerprint_version") or 1),
            "fingerprint_json": fp if isinstance(fp, dict) else {},
            "platform": str(env.get("platform") or ""),
            "timezone": str(env.get("timezone") or ""),
            "egress_region": str(env.get("egress_region") or ""),
            "refresh_from_source_at": str(env.get("refresh_from_source_at") or ""),
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        tmp = path / f"{ENV_META_FILE}.tmp"
        tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path / ENV_META_FILE)
    except Exception:
        pass


def _env_api(method: str, path: str, payload: dict | None = None, timeout: int = 15) -> dict:
    """模块级环境接口（给所有浏览器启动路径使用，不依赖 App 实例）。"""
    cfg = load_config()
    base_url = str(cfg.get("base_url") or DEFAULT_BASE).rstrip("/")
    token = str(cfg.get("client_token") or "").strip()
    if not token:
        raise RuntimeError("机器凭证未初始化")
    data = None
    if method.upper() != "GET":
        data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base_url + path,
        data=data,
        method=method.upper(),
        headers={
            "Content-Type": "application/json",
            "X-Api-Token": token,
            "User-Agent": f"WangpaiClient/{CLIENT_VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace")
            body = json.loads(text) if text else {}
            if resp.status >= 400 or (isinstance(body, dict) and body.get("error")):
                raise RuntimeError(str((body or {}).get("error") or f"HTTP {resp.status}"))
            return body if isinstance(body, dict) else {}
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            body = json.loads(raw) if raw else {}
        except Exception:
            body = {}
        msg = str((body or {}).get("error") or f"HTTP {exc.code}")
        holder = str((body or {}).get("lease_machine") or "").strip()
        if holder:
            msg += f"（占用机器：{holder}）"
        raise RuntimeError(msg) from exc


def _save_local_account_env(
    account_id: int,
    env: dict,
    server_account_id: int | None = None,
    profile_dir: str | None = None,
) -> None:
    if not account_id or not isinstance(env, dict) or not env.get("env_id"):
        return
    fp = env.get("fingerprint_json")
    if not isinstance(fp, str):
        fp = json.dumps(fp or {}, ensure_ascii=False)
    sid = int(server_account_id or 0) or None
    conn = local_db()
    try:
        conn.execute(
            "UPDATE accounts SET env_id=?, env_fingerprint=?, env_fingerprint_version=?," +
            " server_account_id=COALESCE(?, server_account_id)," +
            " profile_dir=COALESCE(?, profile_dir) WHERE id=?",
            (
                str(env.get("env_id") or ""),
                fp,
                int(env.get("fingerprint_version") or 1),
                sid,
                profile_dir,
                int(account_id),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _env_from_local_row(row: dict) -> dict | None:
    env_id = str(row.get("env_id") or "").strip()
    raw = str(row.get("env_fingerprint") or "").strip()
    if not env_id or not raw:
        return None
    try:
        fp = json.loads(raw)
    except Exception:
        return None
    if not isinstance(fp, dict) or not fp.get("ua"):
        return None
    return {
        "env_id": env_id,
        "fingerprint_version": int(row.get("env_fingerprint_version") or 1),
        "fingerprint_json": fp,
        "platform": _env_platform(str(row.get("platform") or "")),
        "account_id": int(row.get("server_account_id") or 0) or None,
        "timezone": str(fp.get("tz") or ""),
        "egress_region": "",
    }


def _copy_browser_profile(src: Path, dst: Path) -> None:
    """复制 Chromium 持久化环境（排除缓存、锁和旧环境元数据）。"""
    src = Path(src)
    dst = Path(dst)
    if dst.exists():
        return
    if not src.exists():
        raise RuntimeError(f"源浏览器环境不存在：{src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f"{dst.name}.tmp{int(time.time())}")
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    ignore = shutil.ignore_patterns(
        "Singleton*", "lockfile", "*.log", ENV_META_FILE,
        "Cache", "Code Cache", "GPUCache", "ShaderCache", "GrShaderCache", "Crashpad",
    )
    shutil.copytree(src, tmp, ignore=ignore)
    tmp.rename(dst)


def _shared_profile_count(path: Path) -> int:
    try:
        target = path.resolve()
    except Exception:
        target = path
    count = 0
    for acct in list_accounts_local():
        try:
            old = _raw_profile_path(acct)
            if old.resolve() == target:
                count += 1
        except Exception:
            continue
    return count


def _move_legacy_browser_dir(old: Path, target: Path, log=APP_LOG) -> None:
    """旧 .state/fb_profiles/aN → .state/browser_envs/env_xxx；共享目录复制不破坏其他账号。"""
    old = Path(old)
    target = Path(target)
    if old.resolve() == target.resolve() or not old.exists() or target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shared = _shared_profile_count(old) > 1
    if shared:
        _copy_browser_profile(old, target)
        log(f"[环境] 旧环境被多个账号共用，已复制独立副本：{old.name} → {target.name}")
        return
    try:
        old.rename(target)
        log(f"[环境] 旧环境目录已迁移：{old.name} → {target.name}")
    except Exception:
        _copy_browser_profile(old, target)
        shutil.rmtree(old, ignore_errors=True)
        log(f"[环境] 旧环境目录已复制迁移：{old.name} → {target.name}")


def ensure_account_env(account, log=APP_LOG) -> dict | None:
    """确保本地账号拿到服务端全局 env_id 与指纹；旧账号首次迁移冻结原指纹并改名目录。"""
    acct = _hydrate_account(account)
    aid = int(acct.get("id") or 0)
    if not aid:
        return None
    local_platform = str(acct.get("platform") or "")
    if local_platform not in ("facebook", "facebook_page", "facebook_profile"):
        return None
    env = _env_from_local_row(acct)
    if env:
        target = BROWSER_ENVS_DIR / env["env_id"]
        old = _raw_profile_path(acct)
        try:
            if old.exists() and old.resolve() != target.resolve() and not target.exists():
                _move_legacy_browser_dir(old, target, log=log)
            if target.exists():
                write_env_meta(target, env)
                _save_local_account_env(
                    aid, env, profile_dir=_profile_dir_value(target)
                )
        except Exception as exc:
            log(f"[环境] 补迁账号 #{aid} 环境失败：{exc}")
        return env
    old_path = _raw_profile_path(acct)
    old_exists = old_path.exists()
    raw_profile = str(acct.get("profile_dir") or "").strip()
    legacy_fp = None
    if old_exists or raw_profile:
        try:
            legacy_fp = _legacy_fb_fingerprint(acct)
        except Exception:
            legacy_fp = None
    cfg = load_config()
    payload: dict = {
        "platform": _env_platform(local_platform),
        "egress_region": str(cfg.get("egress_region") or "").strip(),
    }
    if legacy_fp:
        payload["legacy_fingerprint"] = legacy_fp
    if str(acct.get("page_url") or "").strip():
        payload["page_url"] = str(acct.get("page_url") or "").strip()
    if str(acct.get("external_id") or "").strip():
        payload["uid"] = str(acct.get("external_id") or "").strip()
    if str(acct.get("name") or "").strip():
        payload["name"] = str(acct.get("name") or "").strip()
    sid = int(acct.get("server_account_id") or 0)
    if sid > 0:
        payload["account_id"] = sid
    try:
        resp = _env_api("POST", "/api/agent/envs/ensure", payload)
        env = resp.get("env") or {}
        env_id = str(env.get("env_id") or "").strip()
        fp = env.get("fingerprint_json")
        if isinstance(fp, str):
            fp = json.loads(fp)
        if not env_id or not isinstance(fp, dict) or not fp.get("ua"):
            raise RuntimeError("服务端未返回有效的环境编号或指纹")
        env["fingerprint_json"] = fp
        target = BROWSER_ENVS_DIR / env_id
        if old_exists and old_path.resolve() != target.resolve():
            _move_legacy_browser_dir(old_path, target, log=log)
        dir_value = None
        if target.exists():
            write_env_meta(target, env)
            dir_value = _profile_dir_value(target)
        _save_local_account_env(aid, env, profile_dir=dir_value)
        return env
    except Exception as exc:
        log(f"[环境] 账号 #{aid} 获取全局环境失败，暂用旧环境：{exc}")
        return None


def ensure_account_profile(account: dict, create: bool = True) -> Path:
    """确保账号有独立浏览器环境（全局 env_id 目录）并把目录写回数据库。"""
    acct = _hydrate_account(account)
    env = None
    if int(acct.get("id") or 0) and str(acct.get("platform") or "") in (
        "facebook", "facebook_page", "facebook_profile"
    ):
        env = ensure_account_env(acct)
        if env:
            acct["env_id"] = env["env_id"]
            acct["env_fingerprint"] = json.dumps(env.get("fingerprint_json") or {}, ensure_ascii=False)
            acct["env_fingerprint_version"] = int(env.get("fingerprint_version") or 1)
            if env.get("account_id"):
                acct["server_account_id"] = env.get("account_id")
    path = account_profile_path(acct)
    if create:
        path.mkdir(parents=True, exist_ok=True)
        if env and path.resolve() == (BROWSER_ENVS_DIR / env["env_id"]).resolve():
            write_env_meta(path, env)
    value = _profile_dir_value(path)
    if str(acct.get("profile_dir") or "").strip() != value:
        conn = local_db()
        try:
            conn.execute("UPDATE accounts SET profile_dir=? WHERE id=?", (value, acct["id"]))
            conn.commit()
        finally:
            conn.close()
        acct["profile_dir"] = value
    if isinstance(account, dict):
        for key in (
            "profile_dir", "env_id", "env_fingerprint",
            "env_fingerprint_version", "server_account_id",
        ):
            if key in acct:
                account[key] = acct[key]
    return path


def create_new_browser_env(platform: str = "facebook_profile", log=APP_LOG) -> dict | None:
    """给尚未登记的新账号申请全新全局环境（服务端生成指纹并返回 env_id）。"""
    try:
        cfg = load_config()
        resp = _env_api(
            "POST",
            "/api/agent/envs/ensure",
            {
                "platform": _env_platform(platform),
                "egress_region": str(cfg.get("egress_region") or "").strip(),
            },
        )
        env = resp.get("env") or {}
        env_id = str(env.get("env_id") or "").strip()
        fp = env.get("fingerprint_json")
        if isinstance(fp, str):
            fp = json.loads(fp)
        if not env_id or not isinstance(fp, dict) or not fp.get("ua"):
            raise RuntimeError("服务端未返回有效的环境编号或指纹")
        env["fingerprint_json"] = fp
        target = BROWSER_ENVS_DIR / env_id
        target.mkdir(parents=True, exist_ok=True)
        write_env_meta(target, env)
        return env
    except Exception as exc:
        log(f"[环境] 申请新浏览器环境失败，暂用旧环境：{exc}")
        return None


def adopt_server_env(
    account_id: int,
    env: dict | None,
    server_account_id: int | None = None,
    source_dir: Path | None = None,
    source_server_account_id: int | None = None,
    log=APP_LOG,
) -> Path | None:
    """把服务端返回的环境绑定到本地账号，必要时复制现有/来源 profile 并写 meta。"""
    aid = int(account_id or 0)
    if not aid or not isinstance(env, dict) or not env.get("env_id"):
        return None
    env_id = str(env.get("env_id") or "").strip()
    fp = env.get("fingerprint_json")
    if isinstance(fp, str):
        try:
            fp = json.loads(fp)
        except Exception:
            fp = None
    if not isinstance(fp, dict):
        row = _load_local_account(aid)
        if row:
            env = dict(env)
            env["fingerprint_json"] = json.loads(row.get("env_fingerprint") or "{}")
    if not isinstance(env.get("fingerprint_json"), dict):
        log(f"[环境] 账号 #{aid} 服务端环境 {env_id} 指纹无效，已忽略")
        return None
    target = BROWSER_ENVS_DIR / env_id
    row = _load_local_account(aid)
    prev = account_profile_path(row) if row else None
    try:
        refresh_marker = str(env.get("refresh_from_source_at") or "").strip()
        current_meta = read_env_meta(target) if target.exists() else None
        need_refresh = bool(
            refresh_marker
            and int(source_server_account_id or 0) > 0
            and str((current_meta or {}).get("refresh_from_source_at") or "") != refresh_marker
        )
        if need_refresh:
            source_row = next(
                (
                    a for a in list_accounts_local()
                    if str(a.get("platform") or "") == "facebook_profile"
                    and int(a.get("server_account_id") or 0) == int(source_server_account_id or 0)
                ),
                None,
            )
            src = account_profile_path(_hydrate_account(source_row)) if source_row else None
            if not (src and src.exists()) and source_dir:
                src = Path(source_dir)
            if src and src.exists():
                tmp = target.with_name(f"{target.name}.refresh{int(time.time())}")
                if tmp.exists():
                    shutil.rmtree(tmp, ignore_errors=True)
                _copy_browser_profile(src, tmp)
                old = target.with_name(f"{target.name}.old{int(time.time())}")
                try:
                    if target.exists():
                        target.rename(old)
                    tmp.rename(target)
                except Exception:
                    if old.exists() and not target.exists():
                        old.rename(target)
                    raise
                shutil.rmtree(old, ignore_errors=True)
                log(
                    f"[环境] 已从个人号 #{source_server_account_id} 刷新登录态到 {env_id}"
                    f"（{env.get('egress_region') or ''}/{env.get('timezone') or ''}）"
                )
                if refresh_marker:
                    try:
                        _env_api("POST", f"/api/agent/envs/{env_id}/refresh-ack", {}, timeout=10)
                    except Exception:
                        pass
        if not target.exists():
            src = Path(source_dir) if source_dir else None
            if src and src.exists() and src.resolve() != target.resolve():
                _copy_browser_profile(src, target)
            elif (
                prev and prev.exists() and prev.resolve() != target.resolve()
                and prev.name != f"a{aid}"
            ):
                _copy_browser_profile(prev, target)
        dir_value = None
        if target.exists():
            write_env_meta(target, env)
            dir_value = _profile_dir_value(target)
        _save_local_account_env(aid, env, server_account_id=server_account_id, profile_dir=dir_value)
        return target if target.exists() else None
    except Exception as exc:
        log(f"[环境] 绑定账号 #{aid} 环境 {env_id} 失败：{exc}")
        return None


def setup_page_browser_env(
    page_account_id: int,
    source_env_dir: Path,
    env_data: dict | None = None,
    log=APP_LOG,
) -> Path | None:
    """为公共主页准备独立环境：优先用服务端新建的 env_id，并从个人号环境复制登录态。"""
    aid = int(page_account_id or 0)
    if not aid:
        return None
    source = Path(source_env_dir) if source_env_dir else None
    if isinstance(env_data, dict) and env_data.get("env_id"):
        return adopt_server_env(aid, env_data, source_dir=source, log=log)
    row = _load_local_account(aid)
    if not row:
        return None
    env = ensure_account_env(row, log=log)
    if not env:
        target = FB_PROFILES_DIR / f"a{aid}"
        try:
            if not target.exists() and source and source.exists():
                _copy_browser_profile(source, target)
            set_account_profile_dir(aid, _profile_dir_value(target))
        except Exception as exc:
            log(f"[环境] 复制主页旧环境失败：{exc}")
        return target
    target = BROWSER_ENVS_DIR / str(env["env_id"])
    try:
        if not target.exists() and source and source.exists():
            _copy_browser_profile(source, target)
        if target.exists():
            write_env_meta(target, env)
            _save_local_account_env(aid, env, profile_dir=_profile_dir_value(target))
        return target
    except Exception as exc:
        log(f"[环境] 准备主页环境 {target.name} 失败：{exc}")
        return target


# ---------------------------------------------------------------- 环境租约（同一 env 同时仅一台机器）
def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    try:
        if os.name == "nt":
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, int(pid))
            if not handle:
                return False
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        os.kill(pid, 0)
        return True
    except Exception:
        return False


class EnvLease:
    def __init__(self, env_id: str, machine: str, lease_token: str, lock_path: Path):
        self.env_id = env_id
        self.machine = machine
        self.lease_token = lease_token
        self.lock_path = lock_path
        self.refcount = 1
        self.released = False
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        def loop():
            while not self.stop.wait(60):
                try:
                    _env_api(
                        "POST",
                        f"/api/agent/envs/{urllib.parse.quote(self.env_id)}/heartbeat",
                        {"lease_token": self.lease_token},
                        timeout=10,
                    )
                    try:
                        os.utime(self.lock_path, None)
                        info = json.loads(self.lock_path.read_text(encoding="utf-8"))
                        info["ts"] = time.time()
                        info["lease_token"] = self.lease_token
                        self.lock_path.write_text(json.dumps(info), encoding="utf-8")
                    except Exception:
                        pass
                except Exception as exc:
                    APP_LOG(f"[环境] 租约续期失败 {self.env_id}：{exc}")

        self.thread = threading.Thread(target=loop, daemon=True)
        self.thread.start()

    def release(self) -> None:
        with _ENV_LEASE_LOCK:
            if self.released:
                return
            self.refcount -= 1
            if self.refcount > 0:
                return
            self.released = True
            _ACTIVE_ENV_LEASES.pop(self.env_id, None)
            self.stop.set()
        try:
            _env_api(
                "POST",
                f"/api/agent/envs/{urllib.parse.quote(self.env_id)}/release",
                {"lease_token": self.lease_token},
                timeout=10,
            )
        except Exception as exc:
            APP_LOG(f"[环境] 释放租约失败 {self.env_id}：{exc}")
        try:
            if self.lock_path.exists():
                info = json.loads(self.lock_path.read_text(encoding="utf-8"))
                if int(info.get("pid") or 0) == os.getpid():
                    self.lock_path.unlink()
        except Exception:
            try:
                self.lock_path.unlink()
            except Exception:
                pass


_ACTIVE_ENV_LEASES: dict[str, EnvLease] = {}
_ENV_LEASE_LOCK = threading.Lock()
_ENV_ID_RE = re.compile(r"^env_\d{6,}$")


def _acquire_env_lease(env_dir, log=APP_LOG) -> EnvLease | None:
    """受管 env 目录启动浏览器前申请租约：本机文件锁 + 服务端跨机器租约。"""
    env_dir = Path(env_dir)
    env_id = env_dir.name
    if not _ENV_ID_RE.match(env_id):
        return None
    cfg = load_config()
    token = str(cfg.get("client_token") or "").strip()
    if not token:
        return None
    meta = read_env_meta(env_dir)
    if not meta or str(meta.get("env_id") or "") != env_id:
        return None
    machine = str(cfg.get("machine_name") or cfg.get("machine") or MACHINE_NAME).strip() or MACHINE_NAME
    with _ENV_LEASE_LOCK:
        existing = _ACTIVE_ENV_LEASES.get(env_id)
        if existing and not existing.released:
            existing.refcount += 1
            return existing
        ENV_LOCKS_DIR.mkdir(parents=True, exist_ok=True)
        lock_path = ENV_LOCKS_DIR / f"{env_id}.lock"
        if lock_path.exists():
            try:
                info = json.loads(lock_path.read_text(encoding="utf-8"))
            except Exception:
                info = {}
            pid = int(info.get("pid") or 0)
            try:
                fresh = time.time() - lock_path.stat().st_mtime < 180
            except Exception:
                fresh = False
            if pid and pid != os.getpid() and fresh and _pid_alive(pid):
                raise RuntimeError(f"浏览器环境 {env_id} 正在本机被其他进程使用")
            try:
                lock_path.unlink()
            except Exception:
                pass
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, json.dumps({"pid": os.getpid(), "ts": time.time()}).encode("utf-8"))
            os.close(fd)
        except FileExistsError as exc:
            raise RuntimeError(f"浏览器环境 {env_id} 正在本机被其他进程使用") from exc
        try:
            resp = _env_api(
                "POST",
                f"/api/agent/envs/{urllib.parse.quote(env_id)}/lease",
                {},
                timeout=12,
            )
            lease_token = str(resp.get("lease_token") or "")
            if not lease_token:
                raise RuntimeError("服务端未返回环境租约")
        except Exception:
            try:
                lock_path.unlink()
            except Exception:
                pass
            raise
        try:
            lock_path.write_text(
                json.dumps({
                    "pid": os.getpid(),
                    "ts": time.time(),
                    "lease_token": lease_token,
                }),
                encoding="utf-8",
            )
        except Exception:
            pass
        lease = EnvLease(env_id, machine, lease_token, lock_path)
        _ACTIVE_ENV_LEASES[env_id] = lease
        lease.start()
        log(f"[环境] 已获取租约 {env_id}（机器 {machine}）")
        return lease


def set_account_profile_dir(account_id: int, path: Path) -> None:
    conn = local_db()
    try:
        conn.execute(
            "UPDATE accounts SET profile_dir=? WHERE id=?", (_profile_dir_value(path), account_id)
        )
        conn.commit()
    finally:
        conn.close()


def update_account_login(account_id: int, name: str, page_url: str, handle: str) -> None:
    """登录后刷新账号的个人主页信息。"""
    conn = local_db()
    try:
        conn.execute(
            "UPDATE accounts SET name=?, handle=?, page_url=?, status='active',"
            " last_checked=?, check_note='' WHERE id=?",
            (name, handle, page_url, now_text(), account_id),
        )
        conn.commit()
    finally:
        conn.close()


def update_account_name_local(account_id: int, name: str) -> None:
    """同步服务端返回的正确名称到本地账号（如客户端误记成「管理專頁」时自动修正）。"""
    name = (name or "").strip()
    if not account_id or not name:
        return
    conn = local_db()
    try:
        conn.execute("UPDATE accounts SET name=? WHERE id=?", (name, account_id))
        conn.commit()
    finally:
        conn.close()


def account_display_name(name: str, page_url: str = "") -> str:
    """账号名称为空时给出可读的兜底名称。"""
    name = (name or "").strip()
    if name:
        return name
    match = re.search(r"[?&]id=(\d+)", page_url or "")
    if match:
        return f"个人主页 {match.group(1)[-6:]}"
    return "我的个人主页"


def _migrate_local_db(conn: sqlite3.Connection) -> None:
    post_cols = {r[1] for r in conn.execute("PRAGMA table_info(posts)")}
    if "post_url" not in post_cols:
        conn.execute("ALTER TABLE posts ADD COLUMN post_url TEXT")
    acc_cols = {r[1] for r in conn.execute("PRAGMA table_info(accounts)")}
    if "last_checked" not in acc_cols:
        conn.execute("ALTER TABLE accounts ADD COLUMN last_checked TEXT")
    if "check_note" not in acc_cols:
        conn.execute("ALTER TABLE accounts ADD COLUMN check_note TEXT")
    if "profile_dir" not in acc_cols:
        conn.execute("ALTER TABLE accounts ADD COLUMN profile_dir TEXT")
    for col, typ in (
        ("env_id", "TEXT"),
        ("server_account_id", "INTEGER"),
        ("env_fingerprint", "TEXT"),
        ("env_fingerprint_version", "INTEGER"),
    ):
        if col not in acc_cols:
            conn.execute(f"ALTER TABLE accounts ADD COLUMN {col} {typ}")
    # 旧版只有一个登录环境，归给最早的 FB 个人主页账号，老用户无需重新登录
    legacy_rel = _profile_dir_value(FB_STATE_DIR)
    used = conn.execute(
        "SELECT id FROM accounts WHERE profile_dir=? OR profile_dir=? LIMIT 1",
        (legacy_rel, str(FB_STATE_DIR)),
    ).fetchone()
    if FB_STATE_DIR.exists() and not used:
        first = conn.execute(
            "SELECT id FROM accounts WHERE platform='facebook_profile'"
            " AND (profile_dir IS NULL OR TRIM(profile_dir)='') ORDER BY id LIMIT 1"
        ).fetchone()
        if first:
            conn.execute(
                "UPDATE accounts SET profile_dir=? WHERE id=?", (legacy_rel, first["id"])
            )
    # 旧数据里名称为空的账号补一个可读名称
    for row in conn.execute(
        "SELECT id, page_url FROM accounts WHERE name IS NULL OR TRIM(name)=''"
    ).fetchall():
        conn.execute(
            "UPDATE accounts SET name=? WHERE id=?",
            (account_display_name("", row[1] or ""), row[0]),
        )


def prune_local_logs(days: int = LOG_RETENTION_DAYS) -> None:
    """清理超过保留天数的本地日志：SQLite 日志表 + 日志目录里的历史文件，过期直接删除。"""
    cutoff = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - days * 86400))
    try:
        conn = local_db()
        try:
            conn.execute("DELETE FROM local_logs WHERE ts < ?", (cutoff,))
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass
    try:
        if LOG_DIR.exists():
            before = time.time() - days * 86400
            for path in LOG_DIR.iterdir():
                if not path.is_file():
                    continue
                name = path.name.lower()
                if not (name.endswith(".log") or name.endswith(".log.1")
                        or name.endswith(".jsonl") or name.endswith(".tmp")):
                    continue
                try:
                    if path.stat().st_mtime < before:
                        path.unlink()
                except OSError:
                    pass
    except Exception:
        pass


def init_local_db() -> None:
    LOCAL_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = local_db()
    conn.executescript(LOCAL_SCHEMA)
    _migrate_local_db(conn)
    conn.commit()
    conn.close()
    prune_local_logs()


def upsert_account_local(platform: str, name: str, page_url: str = "",
                         handle: str = "", external_id: str = "") -> dict:
    """按 URL / 名称幂等登记账号到本地库。"""
    conn = local_db()
    try:
        row = None
        if page_url:
            row = conn.execute(
                "SELECT * FROM accounts WHERE platform=? AND page_url=?", (platform, page_url)
            ).fetchone()
        if row is None and name:
            row = conn.execute(
                "SELECT * FROM accounts WHERE platform=? AND name=?", (platform, name)
            ).fetchone()
        if row:
            old_name = str(row["name"] or "").strip()
            new_name = (name or "").strip()
            # 真实名称保护：占位名/空名称不能把已有真实主页名覆盖掉
            if _is_usable_account_name(old_name) and not _is_usable_account_name(new_name):
                new_name = old_name
            if not new_name:
                new_name = old_name
            # 服务端下发的停用/待人工处理状态不能在本地重新登记时被改回正常
            existing_status = str(row["status"] or "").strip()
            next_status = (
                existing_status
                if existing_status in _SERVER_MANAGED_ACCOUNT_STATUSES
                else "active"
            )
            conn.execute(
                "UPDATE accounts SET name=?, handle=?, page_url=?, external_id=?, status=?"
                " WHERE id=?",
                (new_name, handle or row["handle"], page_url or row["page_url"],
                 external_id or row["external_id"], next_status, row["id"]),
            )
            action, acct_id = "updated", row["id"]
        else:
            cur = conn.execute(
                "INSERT INTO accounts(platform,name,handle,page_url,external_id,status,created_at)"
                " VALUES(?,?,?,?,?,'active',?)",
                (platform, name, handle, page_url, external_id, now_text()),
            )
            action, acct_id = "created", cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    return {"id": acct_id, "action": action}


def _dpapi_protect(text: str) -> str:
    """用 Windows DPAPI 加密本地敏感字段；非 Windows 环境退化为 Base64 便于开发调试。"""
    raw = (text or "").encode("utf-8")
    if os.name != "nt":
        return "b64:" + base64.b64encode(raw).decode("ascii")
    try:
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [
                ("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char)),
            ]

        buf = ctypes.create_string_buffer(raw, len(raw))
        in_blob = DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        out_blob = DATA_BLOB()
        ok = ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(in_blob), "wangpai-fb", None, None, None, 0, ctypes.byref(out_blob)
        )
        if not ok:
            raise RuntimeError("DPAPI 加密失败")
        try:
            data = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out_blob.pbData)
        return "dpapi:" + base64.b64encode(data).decode("ascii")
    except Exception:
        return "b64:" + base64.b64encode(raw).decode("ascii")


def _dpapi_unprotect(text: str) -> str:
    """解密 DPAPI 字段（仅本机本用户可用）。"""
    value = (text or "").strip()
    if not value:
        return ""
    if value.startswith("b64:"):
        return base64.b64decode(value[4:]).decode("utf-8", errors="replace")
    if not value.startswith("dpapi:"):
        return value
    if os.name != "nt":
        return ""
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    raw = base64.b64decode(value[6:])
    buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
    )
    if not ok:
        return ""
    try:
        data = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)
    return data.decode("utf-8", errors="replace")


def save_fb_credentials(account_id: int, uid: str, email: str, password: str,
                        twofa: str, cookie: str, state: str = "pending",
                        note: str = "") -> None:
    """把导入的账号凭证加密保存到本地库，绝不上传服务端。"""
    conn = local_db()
    try:
        conn.execute(
            "INSERT INTO fb_credentials(account_id,uid,email,password_enc,twofa_enc,cookie_enc,"
            "cookie_updated_at,verify_state,verify_note) VALUES(?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(account_id) DO UPDATE SET uid=excluded.uid,email=excluded.email,"
            "password_enc=excluded.password_enc,twofa_enc=excluded.twofa_enc,"
            "cookie_enc=excluded.cookie_enc,cookie_updated_at=excluded.cookie_updated_at,"
            "verify_state=excluded.verify_state,verify_note=excluded.verify_note",
            (
                int(account_id), uid, email or "",
                _dpapi_protect(password), _dpapi_protect(twofa), _dpapi_protect(cookie),
                now_text(), state, (note or "")[:300],
            ),
        )
        conn.commit()
    finally:
        conn.close()


def update_fb_credential_state(account_id: int, state: str, note: str = "") -> None:
    conn = local_db()
    try:
        conn.execute(
            "UPDATE fb_credentials SET verify_state=?, verify_note=? WHERE account_id=?",
            (state, (note or "")[:300], int(account_id)),
        )
        conn.commit()
    finally:
        conn.close()


def update_fb_cookie(account_id: int, cookie: str) -> None:
    """重新登录成功后，把最新 Cookie 加密写回本地凭证表。"""
    conn = local_db()
    try:
        conn.execute(
            "INSERT INTO fb_credentials(account_id,uid,email,password_enc,twofa_enc,cookie_enc,"
            "cookie_updated_at,verify_state,verify_note) VALUES(?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(account_id) DO UPDATE SET cookie_enc=excluded.cookie_enc,"
            "cookie_updated_at=excluded.cookie_updated_at,verify_state=excluded.verify_state,"
            "verify_note=excluded.verify_note",
            (
                int(account_id), "", "", _dpapi_protect(""), _dpapi_protect(""),
                _dpapi_protect(cookie), now_text(), "ok", "",
            ),
        )
        conn.commit()
    finally:
        conn.close()


def find_account_by_fb_uid(uid: str) -> dict | None:
    """按 Facebook uid 找已导入的本地个人号，保证重复导入幂等。"""
    uid = (uid or "").strip()
    if not uid:
        return None
    conn = local_db()
    try:
        row = conn.execute(
            "SELECT * FROM accounts WHERE platform='facebook_profile'"
            " AND (external_id=? OR page_url LIKE ?) ORDER BY id LIMIT 1",
            (uid, f"%id={uid}%"),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def upsert_imported_account_local(uid: str, email: str) -> dict:
    """导入个人号：已存在则复用，未存在先以待校验状态登记。"""
    existing = find_account_by_fb_uid(uid)
    page_url = f"https://www.facebook.com/profile.php?id={uid}"
    fallback_name = (email or "").split("@")[0].strip() or f"FB账号{uid[-6:]}"
    if existing:
        conn = local_db()
        try:
            if email:
                conn.execute(
                    "UPDATE accounts SET handle=? WHERE id=? AND (handle IS NULL OR handle='')",
                    (email, existing["id"]),
                )
                conn.commit()
            existing["handle"] = existing.get("handle") or email or ""
        finally:
            conn.close()
        return existing
    conn = local_db()
    try:
        cur = conn.execute(
            "INSERT INTO accounts(platform,name,handle,page_url,external_id,status,created_at)"
            " VALUES('facebook_profile',?,?,?,?,'pending',?)",
            (fallback_name, email or "", page_url, uid, now_text()),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM accounts WHERE id=?", (cur.lastrowid,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def _split_account_row(text: str) -> list[str]:
    """拆分一行账号数据：优先按 |，其次按 Tab。"""
    line = str(text or "").strip()
    if "|" in line:
        return [p.strip() for p in line.split("|")]
    if "\t" in line:
        return [p.strip() for p in line.split("\t")]
    return [line]


def _read_account_export_rows(path: Path) -> list[tuple[int, str]]:
    """读取导出的账号表格（支持 .xls/.xlsx/.csv/.txt），返回 [(行号, 文本)]。"""
    suffix = path.suffix.lower()
    rows: list[tuple[int, str]] = []
    if suffix == ".xls":
        try:
            import xlrd  # type: ignore
        except Exception as exc:
            raise RuntimeError(f"缺少 xls 解析组件 xlrd：{exc}")
        book = xlrd.open_workbook(str(path))
        for sheet in book.sheets():
            for r in range(sheet.nrows):
                for c in range(sheet.ncols):
                    val = sheet.cell_value(r, c)
                    if isinstance(val, str) and val.strip():
                        rows.append((r + 1, val.strip()))
    elif suffix == ".xlsx":
        try:
            import openpyxl  # type: ignore
        except Exception as exc:
            raise RuntimeError(f"缺少 xlsx 解析组件 openpyxl：{exc}")
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        for ws in wb.worksheets:
            for idx, row in enumerate(ws.iter_rows(values_only=True), 1):
                for val in row:
                    if isinstance(val, str) and val.strip():
                        rows.append((idx, val.strip()))
        try:
            wb.close()
        except Exception:
            pass
    else:
        raw = path.read_bytes()
        text = ""
        for enc in ("utf-8-sig", "utf-8", "gbk", "utf-16"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if not text:
            text = raw.decode("utf-8", errors="ignore")
        for idx, line in enumerate(text.splitlines(), 1):
            if "|" in line or "\t" in line:
                rows.append((idx, line.strip()))
            elif line.strip():
                rows.append((idx, line.strip()))
    return rows


def parse_account_export(path: Path, log=print) -> tuple[list, list]:
    """解析并校验账号表格；返回 (有效记录列表, 错误列表)。日志只输出 uid 尾号。"""
    records: list = []
    errors: list = []
    seen: set = set()
    raw_rows = _read_account_export_rows(path)
    for line_no, raw in raw_rows:
        parts = _split_account_row(raw)
        if not parts or not parts[0]:
            continue
        if len(parts) < 6:
            # 表头或无效行
            if line_no == 1 or "uid" in raw.lower() or "账号" in raw:
                continue
            errors.append({"line": line_no, "reason": f"字段数不足（{len(parts)}/6）"})
            continue
        if len(parts) > 6:
            parts = parts[:6]
        uid, password, twofa, cookie, token, email = parts
        tail = uid[-4:] if uid else "----"
        if not re.fullmatch(r"\d{5,20}", uid):
            errors.append({"line": line_no, "reason": f"uid 格式不正确（尾号 {tail}）"})
            continue
        if not password:
            errors.append({"line": line_no, "reason": f"密码为空（尾号 {tail}）"})
            continue
        cookie = cookie.strip()
        if f"c_user={uid}" not in cookie or not re.search(r"(?:^|;\s*)xs=", cookie):
            errors.append({"line": line_no, "reason": f"Cookie 缺少 c_user/xs 或与 uid 不一致（尾号 {tail}）"})
            continue
        if uid in seen:
            errors.append({"line": line_no, "reason": f"uid 重复（尾号 {tail}）"})
            continue
        seen.add(uid)
        warnings: list[str] = []
        if not re.fullmatch(r"[A-Z2-7]{16,64}=*", twofa or "", re.I):
            warnings.append("2FA 密钥格式异常，已保留原文，登录失效时可能需要人工确认")
        elif len(twofa) != 32:
            warnings.append(f"2FA 密钥长度为 {len(twofa)}（常见为 32 位）")
        if "@" not in (email or ""):
            warnings.append("邮箱格式不完整")
        records.append({
            "line": line_no,
            "uid": uid,
            "password": password,
            "twofa": twofa,
            "cookie": cookie,
            "token": token,
            "email": email,
            "warnings": warnings,
        })
    return records, errors


def _cookies_from_header(cookie_str: str, uid: str) -> list[dict]:
    """把 Facebook Cookie 字符串转成 Playwright Cookie 数组。

    原始字符串没有过期时间，必须补一个未来的 expires，
    否则会被当会话 Cookie，持久化浏览器关闭后登录态就丢。
    """
    expires = time.time() + 30 * 86400
    cookies: list[dict] = []
    for part in (cookie_str or "").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if not name or name.startswith("$"):
            continue
        cookies.append({
            "name": name,
            "value": value.strip(),
            "domain": ".facebook.com",
            "path": "/",
            "secure": True,
            "httpOnly": name in ("xs", "fr", "datr"),
            "expires": expires,
        })
    return cookies


_FB_CHECKPOINT_WORDS = (
    "confirm your identity", "we need to confirm", "security check",
    "help us confirm", "enter your password", "checkpoint",
    "確認你的身分", "确认你的身份", "我們需要確認", "我们需要确认",
    "帳號已鎖定", "账号已锁定",
)
_FB_LOGIN_PAGE_WORDS = (
    "log into facebook", "登入 facebook", "登录 facebook", "登錄 facebook",
    "create new account", "建立新帳號", "创建新账户",
)


def _fb_page_login_issue(page, ctx, uid: str) -> tuple[bool, str]:
    """检查当前页面登录态；返回 (是否异常, 异常类型 checkpoint/login_required)。"""
    low_url = (page.url or "").strip().lower()
    if any(k in low_url for k in ("/checkpoint", "two_step", "/recover")):
        return True, "checkpoint"
    if any(k in low_url for k in ("/login", "login.php", "/reg/", "r.php")):
        return True, "login_required"
    try:
        jar = ctx.cookies("https://www.facebook.com")
        got = {c.get("name"): c.get("value") for c in jar}
    except Exception:
        got = {}
    if got.get("c_user") != str(uid):
        return True, "login_required"
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    if any(k in title for k in ("log into facebook", "登入 facebook", "登录 facebook", "登錄 facebook", "security check")):
        return True, "login_required"
    try:
        body = (page.locator("body").inner_text(timeout=3000) or "")[:4000].lower()
    except Exception:
        body = ""
    if any(k in body for k in _FB_CHECKPOINT_WORDS):
        return True, "checkpoint"
    if any(k in body for k in _FB_LOGIN_PAGE_WORDS):
        return True, "login_required"
    return False, ""


def verify_imported_cookie(env_dir: Path, fp_key, uid: str, cookie: str,
                           log=print) -> tuple[bool, str]:
    """把 Cookie 注入独立浏览器环境并校验登录态（直接访问该 uid 的个人主页，拦截登录/安全验证页）。"""
    from playwright.sync_api import sync_playwright

    if not ensure_chromium(log):
        return False, "Chromium 未就绪，请先点「修复浏览器」"
    cookies = _cookies_from_header(cookie, uid)
    if not cookies:
        return False, "Cookie 解析失败"
    try:
        with sync_playwright() as p:
            ctx = launch_fb_context(p, env_dir, fp_key, headless=True)
            try:
                ctx.add_cookies(cookies)
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(
                    fb_english_url(f"https://www.facebook.com/profile.php?id={uid}"),
                    wait_until="domcontentloaded",
                    timeout=60000,
                )
                page.wait_for_timeout(5000)
                issue, kind = _fb_page_login_issue(page, ctx, uid)
                if issue:
                    # 给懒加载/延迟跳转留一点时间复核
                    page.wait_for_timeout(2500)
                    issue, kind = _fb_page_login_issue(page, ctx, uid)
                if not issue:
                    page.wait_for_timeout(1500)
                    issue, kind = _fb_page_login_issue(page, ctx, uid)
                if issue:
                    if kind == "checkpoint":
                        return False, "账号触发 Facebook 安全验证（checkpoint），需人工处理"
                    return False, "Cookie 已过期或未生效，需要重新登录验证"
                return True, ""
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    except Exception as exc:
        return False, f"校验异常：{str(exc).splitlines()[0][:150]}"


# ---------------------------------------------------------------- FB 自动登录取 Cookie
_FB_AUTO_LOGIN_LAST = {"at": 0.0}
FB_AUTO_LOGIN_GAP = 35  # 同一机器两次自动登录的最小间隔（秒），避免连续登录被风控
_FB_LOGIN_ERR_RE = re.compile(
    r"(password you(?:'ve| have)? entered is incorrect|incorrect password|wrong password|"
    r"not connected to an account|isn't connected to an account|didn't match any account|"
    r"密碼不正確|密码不正确|密碼錯誤|密码错误|帳號或密碼錯誤|账号或密码错误|"
    r"找不到帳號|找不到账号|no account found)",
    re.I,
)
_FB_TWOFA_RE = re.compile(
    r"(two[-\s]?factor|authentication code|login code|security code|enter the code|"
    r"confirm your identity|6[-\s]?digit|驗證碼|验证码|雙重驗證|双重验证)",
    re.I,
)
_FB_CHECKPOINT_RE = re.compile(
    r"(checkpoint|we need to confirm|unusual activity|account has been locked|"
    r"we suspect|suspicious|帳號已鎖定|账号已锁定|我們需要確認|我们需要确认|協助我們確認|协助我们确认)",
    re.I,
)


def _totp_code(secret: str) -> str:
    """按 RFC 6238 用 2FA 密钥生成 6 位动态验证码（30 秒步长）。"""
    key = re.sub(r"[\s-]", "", str(secret or "")).upper()
    if not key:
        return ""
    key += "=" * ((8 - len(key) % 8) % 8)
    try:
        raw = base64.b32decode(key, casefold=True)
    except Exception:
        return ""
    digest = hmac.new(raw, int(time.time() // 30).to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF
    return f"{code % 1000000:06d}"


def auto_login_fb(env_dir: Path, fp_key, uid: str, login_id: str, password: str,
                  twofa: str, log=print, headless: bool = True) -> str:
    """用账号密码 + 2FA 自动登录 Facebook，返回最新 Cookie 字符串。

    失败抛 RuntimeError，消息以分类前缀开头：needs_human| / invalid| / network|。
    """
    from playwright.sync_api import sync_playwright

    uid = str(uid or "").strip()
    account_name = str(login_id or "").strip()
    pwd = str(password or "")
    tail = uid[-4:] if uid else "----"
    if not uid or not pwd:
        raise RuntimeError("invalid|缺少账号或密码，无法自动登录")
    if not account_name:
        raise RuntimeError("needs_human|缺少登录邮箱/手机号，无法自动登录")
    if not ensure_chromium(log):
        raise RuntimeError("network|Chromium 未就绪，请先点「修复浏览器」")
    gap = FB_AUTO_LOGIN_GAP - (time.time() - _FB_AUTO_LOGIN_LAST["at"])
    if gap > 0:
        log(f"[自动登录] 排队 {gap:.0f} 秒后再登录，避免同一机器连续登录触发风控")
        time.sleep(gap)
    _FB_AUTO_LOGIN_LAST["at"] = time.time()

    def _visible(page, selectors: list):
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    return loc
            except Exception:
                continue
        return None

    def _click(page, selectors: list) -> bool:
        loc = _visible(page, selectors)
        if not loc:
            return False
        try:
            loc.click(timeout=5000)
            return True
        except Exception:
            return False

    def _body(page) -> str:
        try:
            return page.locator("body").inner_text(timeout=3000) or ""
        except Exception:
            return ""

    def _cookie(ctx) -> str:
        try:
            jar = ctx.cookies("https://www.facebook.com")
        except Exception:
            return ""
        pairs: dict = {}
        for ck in jar:
            name = str(ck.get("name") or "")
            domain = str(ck.get("domain") or "")
            if name and domain.endswith("facebook.com"):
                pairs[name] = str(ck.get("value") or "")
        if pairs.get("c_user") != uid or not pairs.get("xs"):
            return ""
        return "; ".join(f"{k}={v}" for k, v in pairs.items())

    twofa_sent = False
    try:
        with sync_playwright() as p:
            ctx = launch_fb_context(p, env_dir, fp_key, headless=headless)
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                log(f"[自动登录] uid 尾号 {tail} 打开登录页…")
                page.goto(
                    fb_english_url("https://m.facebook.com/login"),
                    wait_until="domcontentloaded",
                    timeout=60000,
                )
                page.wait_for_timeout(1500)
                reused = _cookie(ctx)
                if reused:
                    log(f"[自动登录] uid 尾号 {tail} 环境里已有有效登录态，直接复用")
                    return reused
                email_box = _visible(page, [
                    'input[name="email"]', "#m_login_email", "#email",
                    'input[type="email"]', 'input[name="username"]',
                ])
                pass_box = _visible(page, [
                    'input[name="pass"]', "#m_login_password", "#pass",
                    'input[type="password"]',
                ])
                if not email_box or not pass_box:
                    raise RuntimeError("needs_human|未找到登录表单（页面可能要求安全验证），需人工处理")
                email_box.fill(account_name)
                pass_box.fill(pwd)
                if not _click(page, [
                    'button[name="login"]', 'input[name="login"]',
                    'button[type="submit"]', 'input[type="submit"]',
                    'button:has-text("Log in")', 'button:has-text("Log In")',
                ]):
                    try:
                        pass_box.press("Enter")
                    except Exception:
                        pass
                log(f"[自动登录] uid 尾号 {tail} 已提交账号密码，等待登录结果…")
                deadline = time.time() + 60
                while time.time() < deadline:
                    page.wait_for_timeout(1200)
                    cookie = _cookie(ctx)
                    if cookie:
                        log(f"[自动登录] uid 尾号 {tail} 登录成功，已取到 c_user/xs")
                        return cookie
                    low_url = (page.url or "").lower()
                    text = _body(page)
                    need_twofa = ("two_step" in low_url) or (
                        bool(_FB_TWOFA_RE.search(text))
                        and bool(_visible(page, [
                            'input[name="approvals_code"]', 'input[name="code"]',
                            'input[autocomplete="one-time-code"]', 'input[type="tel"]',
                        ]))
                    )
                    if need_twofa:
                        if twofa_sent:
                            # 2FA 后常见「信任此设备」页，点继续/以后再说即可放行
                            _click(page, [
                                'button:has-text("Continue")', 'button:has-text("Next")',
                                'button:has-text("Done")', 'button:has-text("Not Now")',
                                'a:has-text("Continue")',
                            ])
                            page.wait_for_timeout(1500)
                            continue
                        secret = (twofa or "").strip()
                        if not secret:
                            raise RuntimeError("needs_human|账号要求 2FA 验证码，但没有可用的 2FA 密钥")
                        code = _totp_code(secret)
                        if not code:
                            raise RuntimeError("needs_human|2FA 密钥无法解析，请人工确认")
                        code_box = _visible(page, [
                            'input[name="approvals_code"]', 'input[name="code"]',
                            'input[autocomplete="one-time-code"]', 'input[type="tel"]',
                            'input[type="text"]',
                        ])
                        if not code_box:
                            raise RuntimeError("needs_human|未找到 2FA 输入框，需人工处理")
                        code_box.fill(code)
                        _click(page, [
                            'button[type="submit"]', 'input[type="submit"]',
                            'button:has-text("Continue")', 'button:has-text("Next")',
                        ])
                        twofa_sent = True
                        log(f"[自动登录] uid 尾号 {tail} 已提交 2FA 验证码，等待校验…")
                        page.wait_for_timeout(5000)
                        continue
                    if ("/checkpoint" in low_url) or _FB_CHECKPOINT_RE.search(text):
                        raise RuntimeError("needs_human|账号触发 Facebook 安全验证（checkpoint），需人工处理")
                    hit = _FB_LOGIN_ERR_RE.search(text)
                    if hit:
                        raise RuntimeError(f"invalid|账号密码错误或账号不可用：{hit.group(0)[:60]}")
                raise RuntimeError("network|登录未完成（可能网络较慢），稍后自动重试")
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"network|自动登录异常：{str(exc).splitlines()[0][:150]}")


def _to_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def upsert_episode_local(drama: str, meta: dict) -> dict:
    """把拉取到的剧写入本地库，视频直接使用本地 downloads 目录。"""
    folder = DOWNLOAD_DIR / drama
    videos = sorted(p.name for p in folder.glob("ep*.mp4"))
    cover = folder / "cover.jpg"
    conn = local_db()
    try:
        existing = conn.execute(
            "SELECT * FROM episodes WHERE external_id=?", (drama,)
        ).fetchone()
        values = (
            (meta.get("title") or "").strip() or (existing["title"] if existing else drama),
            (meta.get("upstream") or "").strip(),
            (meta.get("language") or "").strip(),
            drama,
            cover.name if cover.is_file() else "",
            videos[0] if videos else "",
            (meta.get("promo") or "").strip(),
            (meta.get("app") or "").strip(),
            (meta.get("copy") or "").strip(),
            _to_float(meta.get("share"), 57.6),
        )
        if existing:
            conn.execute(
                "UPDATE episodes SET title=?,upstream=?,language=?,folder=?,cover_file=?,"
                "video_file=?,promo_url=?,app_url=?,promo_copy=?,share_rate=? WHERE id=?",
                values + (existing["id"],),
            )
            action, ep_id = "updated", existing["id"]
        else:
            cur = conn.execute(
                "INSERT INTO episodes(external_id,title,upstream,language,folder,cover_file,"
                "video_file,promo_url,app_url,promo_copy,share_rate,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (drama,) + values + (now_text(),),
            )
            action, ep_id = "created", cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    return {"id": ep_id, "action": action, "videos": videos}


def make_copy(platform: str, episode, account, promo: str, app_link: str,
              part: int = 1, total: int = 1) -> dict:
    """生成帖子文案；有官方文案时优先使用，没有时用英文短剧模板。"""
    title = episode["title"] or ""
    official = (episode["promo_copy"] or "").strip()
    multi = total > 1
    ep_label = f"EP{part:02d}"
    ep_text = f"Episode {part} of {total}" if multi else "Episode 1"

    if official:
        body = official
    elif platform in ("facebook", "facebook_profile"):
        body = (
            "She was never supposed to survive the night the Alpha King found her.\n\n"
            f'"{title}" - a werewolf romance about a fated bond that should not exist, '
            "and a family that will do anything to break it.\n\n"
            f"{ep_text} is out now. Watch free in the app.\n\n"
            "#AlphaKing #WerewolfRomance #FatedMates #ShortDrama #StardustTV"
        )
    else:
        body = (
            "One glance from the Alpha King and her whole life changed.\n\n"
            f'"{title}" - secrets, power, and a bond neither of them can escape. '
            "New episodes daily.\n\n"
            "#AlphaKing #WerewolfRomance #FatedMates #ShortDrama #StardustTV"
        )

    if promo and promo not in body:
        body += f"\n\n🔗 {promo}"
    if multi:
        body = f"📺 {ep_label}\n\n{body}"

    first_comment = ""
    if platform in ("facebook", "facebook_profile") and promo:
        first_comment = f'Watch "{title}"{f" {ep_label}" if multi else ""}: {promo}'
    return {
        "caption": body,
        "first_comment": first_comment,
        "link": promo or app_link,
    }


def generate_local_posts() -> dict:
    """为所有个人主页 × 所有本地剧生成待发布帖子（已存在的跳过）。"""
    conn = local_db()
    created = skipped = 0
    try:
        accounts = conn.execute(
            "SELECT * FROM accounts WHERE status='active' AND platform='facebook_profile' ORDER BY id"
        ).fetchall()
        episodes = conn.execute("SELECT * FROM episodes ORDER BY id DESC").fetchall()
        for ep in episodes:
            folder = DOWNLOAD_DIR / (ep["external_id"] or "")
            videos = sorted(p.name for p in folder.glob("ep*.mp4")) if folder.is_dir() else []
            if not videos and ep["video_file"]:
                videos = [ep["video_file"]]
            parts = videos or [None]
            total = len(parts)
            for acct in accounts:
                for idx, video in enumerate(parts, 1):
                    exists = conn.execute(
                        "SELECT id, status FROM posts WHERE episode_id=? AND account_id=? AND part=?",
                        (ep["id"], acct["id"], idx),
                    ).fetchone()
                    copy = make_copy("facebook_profile", ep, acct, ep["promo_url"] or "",
                                     ep["app_url"] or "", idx, total)
                    if exists:
                        # 已发布的保留历史；待发布/失败的用最新文案和链接刷新
                        if exists["status"] in ("draft", "failed"):
                            conn.execute(
                                "UPDATE posts SET total=?, caption=?, first_comment=?, link_url=?,"
                                " video_file=? WHERE id=?",
                                (total, copy["caption"], copy["first_comment"], copy["link"],
                                 video, exists["id"]),
                            )
                        skipped += 1
                        continue
                    conn.execute(
                        "INSERT INTO posts(episode_id,account_id,part,total,platform,caption,"
                        "first_comment,link_url,video_file,status,created_at)"
                        " VALUES(?,?,?,?,?,?,?,?,?,'draft',?)",
                        (ep["id"], acct["id"], idx, total, "facebook_profile",
                         copy["caption"], copy["first_comment"], copy["link"], video, now_text()),
                    )
                    created += 1
        conn.commit()
    finally:
        conn.close()
    return {"created": created, "skipped": skipped}


def pending_local_posts() -> list:
    conn = local_db()
    try:
        rows = conn.execute(
            "SELECT p.*, e.title AS ep_title, e.folder AS ep_folder, e.external_id AS ep_external_id,"
            " a.name AS account_name, a.page_url AS account_page_url,"
            " a.profile_dir AS account_profile_dir"
            " FROM posts p JOIN episodes e ON p.episode_id=e.id JOIN accounts a ON p.account_id=a.id"
            " WHERE p.status IN ('draft','failed')"
            " ORDER BY p.episode_id DESC, p.account_id, p.part"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def local_post_video(post: dict) -> Path | None:
    name = post.get("video_file")
    folder = post.get("ep_folder") or post.get("ep_external_id")
    if not name or not folder:
        return None
    path = DOWNLOAD_DIR / folder / name
    return path if path.is_file() else None


def mark_local_post(post_id: int, status: str = "published", error: str = "",
                    post_url: str = "") -> None:
    conn = local_db()
    try:
        if status == "published":
            conn.execute(
                "UPDATE posts SET status='published', error='', post_url=?, published_at=? WHERE id=?",
                (post_url, now_text(), post_id),
            )
        else:
            conn.execute(
                "UPDATE posts SET status='failed', error=? WHERE id=?", (error[:500], post_id)
            )
        conn.commit()
    finally:
        conn.close()


def local_summary() -> dict:
    conn = local_db()
    try:
        get = lambda sql: conn.execute(sql).fetchone()["c"]
        return {
            "accounts": get("SELECT COUNT(*) c FROM accounts WHERE status='active'"),
            "episodes": get("SELECT COUNT(*) c FROM episodes"),
            "pending": get("SELECT COUNT(*) c FROM posts WHERE status IN ('draft','failed')"),
            "published": get("SELECT COUNT(*) c FROM posts WHERE status='published'"),
        }
    finally:
        conn.close()


def collect_pc_info() -> dict:
    """采集本机基础电脑信息，随状态上报补充客户端机器详情。"""
    info = {
        "hostname": socket.gethostname(),
        "os": "",
        "cpu": "",
        "cores": int(os.cpu_count() or 0),
        "memory_gb": 0.0,
        "disk_gb": 0.0,
        "disk_free_gb": 0.0,
        "local_ip": "",
        "arch": platform.machine() or "",
    }
    try:
        info["os"] = (f"{platform.system()} {platform.release()}").strip()
    except Exception:
        pass
    try:
        proc = os.environ.get("PROCESSOR_IDENTIFIER") or platform.processor() or ""
        if os.name == "nt":
            try:
                import winreg
                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                ) as key:
                    proc = str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
            except Exception:
                pass
        info["cpu"] = re.sub(r"\s+", " ", proc).strip()[:120]
    except Exception:
        pass
    try:
        if os.name == "nt":
            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            mem = _MemoryStatusEx()
            mem.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                info["memory_gb"] = round(mem.ullTotalPhys / (1024 ** 3), 1)
        else:
            meminfo = Path("/proc/meminfo")
            if meminfo.is_file():
                for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        info["memory_gb"] = round(kb / (1024 ** 2), 1)
                        break
    except Exception:
        pass
    try:
        usage = shutil.disk_usage(str(BASE_DIR if BASE_DIR.exists() else Path.cwd()))
        info["disk_gb"] = round(usage.total / (1024 ** 3), 1)
        info["disk_free_gb"] = round(usage.free / (1024 ** 3), 1)
    except Exception:
        pass
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(0.3)
            sock.connect(("8.8.8.8", 80))
            info["local_ip"] = str(sock.getsockname()[0] or "")
        finally:
            sock.close()
    except Exception:
        pass
    return info


# ---------------------------------------------------------------- 视频库 / 账号 / 计划
def list_videos_local() -> list:
    """返回本地视频库（每集一行，另加封面），供表格展示。"""
    conn = local_db()
    try:
        episodes = conn.execute(
            "SELECT id, external_id, title FROM episodes ORDER BY id DESC"
        ).fetchall()
    finally:
        conn.close()
    rows = []
    for ep in episodes:
        folder = DOWNLOAD_DIR / (ep["external_id"] or "")
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("ep*.mp4")):
            rows.append({
                "episode_id": ep["id"],
                "drama_id": ep["external_id"],
                "title": ep["title"],
                "kind": "视频",
                "name": path.name,
                "size": path.stat().st_size,
                "path": str(path),
            })
        cover = folder / "cover.jpg"
        if cover.is_file():
            rows.append({
                "episode_id": ep["id"],
                "drama_id": ep["external_id"],
                "title": ep["title"],
                "kind": "封面",
                "name": cover.name,
                "size": cover.stat().st_size,
                "path": str(cover),
            })
    return rows


def delete_video_local(path_str: str) -> None:
    path = Path(path_str)
    if path.exists():
        try:
            path.unlink()
        except OSError as exc:
            raise RuntimeError(f"删除失败：{exc}") from exc
    folder = path.parent
    conn = local_db()
    try:
        ep = conn.execute(
            "SELECT id FROM episodes WHERE external_id=?", (folder.name,)
        ).fetchone()
        if ep:
            videos = sorted(p.name for p in folder.glob("ep*.mp4"))
            conn.execute(
                "UPDATE episodes SET video_file=? WHERE id=?",
                (videos[0] if videos else "", ep["id"]),
            )
        conn.commit()
    finally:
        conn.close()


def delete_episode_local(episode_id: int) -> str:
    conn = local_db()
    try:
        ep = conn.execute(
            "SELECT external_id, title FROM episodes WHERE id=?", (episode_id,)
        ).fetchone()
        if not ep:
            return ""
        conn.execute("DELETE FROM posts WHERE episode_id=?", (episode_id,))
        conn.execute("DELETE FROM episodes WHERE id=?", (episode_id,))
        conn.commit()
        drama = ep["external_id"] or ""
        title = ep["title"] or drama
    finally:
        conn.close()
    if drama:
        shutil.rmtree(DOWNLOAD_DIR / drama, ignore_errors=True)
    return title


def list_accounts_local() -> list:
    conn = local_db()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM accounts ORDER BY id")]
    finally:
        conn.close()


def delete_account_local(account_id: int) -> None:
    conn = local_db()
    try:
        conn.execute("DELETE FROM posts WHERE account_id=?", (account_id,))
        conn.execute("DELETE FROM fb_credentials WHERE account_id=?", (account_id,))
        conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))
        conn.commit()
    finally:
        conn.close()


def set_account_status(account_id: int, status: str, note: str = "") -> None:
    conn = local_db()
    try:
        conn.execute(
            "UPDATE accounts SET status=?, check_note=?, last_checked=? WHERE id=?",
            (status, note[:200], now_text(), account_id),
        )
        conn.commit()
    finally:
        conn.close()


def list_posts_local() -> list:
    conn = local_db()
    try:
        rows = conn.execute(
            "SELECT p.id, p.part, p.total, p.status, p.error, p.post_url, p.published_at,"
            " p.video_file, p.caption, p.first_comment, p.link_url, p.account_id,"
            " e.title AS ep_title, e.external_id AS ep_drama,"
            " a.name AS account_name, a.page_url AS account_page_url,"
            " a.profile_dir AS account_profile_dir"
            " FROM posts p JOIN episodes e ON p.episode_id=e.id"
            " JOIN accounts a ON p.account_id=a.id"
            " ORDER BY p.id DESC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _click_visible_text(page, label: str, limit: int = 8) -> bool:
    """点击页面上第一个可见的指定文字（跳过隐藏的同名元素）。"""
    try:
        cand = page.get_by_text(label, exact=True)
        for i in range(min(cand.count(), limit)):
            item = cand.nth(i)
            try:
                if item.is_visible():
                    item.click(timeout=4000)
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


_FB_AVATAR_SUFFIX_RE = re.compile(
    r"\s*(?:(?:的)|['’]s)?\s*(?:大頭貼照|大頭貼|頭像|头像|相片|個人大頭貼|profile picture|profile photo)\s*$",
    re.I,
)


def _clean_fb_name(name: str) -> str:
    """去掉头像链接误带的后缀：如「Hunt Kristina · Short Drama的大頭貼照」。"""
    text = (name or "").strip()
    for _ in range(2):
        stripped = _FB_AVATAR_SUFFIX_RE.sub("", text).strip()
        if stripped == text:
            break
        text = stripped
    return text


def _clean_fb_title_name(raw: str) -> str:
    """清理浏览器标题/og:title：去掉未读通知角标与站点后缀，避免把「(1) Facebook」当主页名。"""
    text = (raw or "").strip()
    text = re.sub(r"^\s*\(\d+\+?\)\s*", "", text).strip()
    text = re.sub(r"\s*[|｜]\s*Facebook\s*$", "", text, flags=re.I).strip()
    text = re.sub(r"\s+[-–—]\s*Facebook\s*$", "", text, flags=re.I).strip()
    text = re.sub(r"\s+[-–—]\s*(Home|主頁|主页|About|關於|关于)\s*$", "", text, flags=re.I).strip()
    return _clean_fb_name(text)


_FB_AVATAR_URL_RE = re.compile(
    r"(?:/photos?/|photo\.php|\bsk=photos?\b|/media/|/picture/)", re.I
)


def _is_avatar_url(url: str) -> bool:
    """头像/相册类链接不是公共主页，不能当账号发布。"""
    text = (url or "").strip()
    if not text:
        return False
    return bool(_FB_AVATAR_URL_RE.search(text))


def _detect_managed_pages(page, personal_url: str = "") -> dict:
    """检测账号名下的公共主页列表；个人号自身的入口会被过滤，不当作公共主页。"""
    try:
        return _detect_managed_pages_inner(page, personal_url)
    except Exception as exc:
        return {"pages": [], "has_pages": False, "no_pages": None, "error": str(exc)[:120]}


_MANAGED_PAGES_JS = r"""() => {
  const main = document.querySelector('[role="main"]');
  if (!main) return [];
  const out = new Map();
  const clean = (s) => String(s || '').replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();
  const avatarText = /^(?:.*(?:的|['’]s))?\s*(?:大頭貼照|大頭貼|頭像|头像|相片|profile picture|profile photo)$/i;
  const badName = /^(?:facebook|home|pages?|about|profile|profile picture|cover photo|more|see more|manage pages?|你管理的專頁|你管理的主页|新增|create|通知|notifications?|unread notifications.*|⋯|…)$/i;
  const stripAvatar = (s) => clean(s).replace(/\s*(?:(?:的)|['’]s)?\s*(?:大頭貼照|大頭貼|頭像|头像|相片|個人大頭貼|profile picture|profile photo)\s*$/i, '').trim();
  const metricText = /(?:\d[\d,.]*\s*(?:[KkMm萬万]|\+)?\s*(?:followers?|likes?|friends?|follow|位朋友|位追蹤者|人追蹤|追蹤者|粉丝|粉絲)|(?:followers?|likes?|friends?)\s*[:：]?\s*\d[\d,.]*)/i;
  const pickName = (a, img) => {
    const cands = [];
    const push = (raw) => {
      const text = clean(raw);
      if (!text) return;
      cands.push(text);
      for (const part of text.split(/[\n·|]/)) {
        const p = clean(part);
        if (p && p !== text) cands.push(p);
      }
    };
    push(a.innerText);
    push(a.getAttribute('aria-label'));
    push(a.getAttribute('title'));
    if (img) push(img.getAttribute('alt'));
    for (const el of a.querySelectorAll('span,strong,[dir="auto"]')) push(el.innerText);
    for (const raw of cands) {
      const t = stripAvatar(raw);
      if (!t || t.length < 2 || t.length > 80) continue;
      if (avatarText.test(t)) continue;
      if (badName.test(t)) continue;
      if (/^(?:unread\s+|new\s+)?notifications?\b/i.test(t)) continue;
      if (metricText.test(t)) continue;
      if (/^[\d,.\s]+$/.test(t)) continue;
      return t;
    }
    return '';
  };
  const accept = (a) => {
    let u;
    try { u = new URL(a.href); } catch (e) { return null; }
    if (u.hostname !== 'www.facebook.com' && u.hostname !== 'facebook.com') return null;
    const path = u.pathname.replace(/\/+$/, '');
    const isProfile = path === '/profile.php';
    const single = /^\/[^\/]+$/.test(path);
    const isPeople = /^\/people\/[^\/]+(?:\/[^\/]+)?$/i.test(path);
    const isClassicPage = /^\/pages\/[^\/]+(?:-[^\/]+)?$/i.test(path);
    if (!isProfile && !isPeople && !isClassicPage && !single) return null;
    if (single && /^\/(?:pages?|people|groups|watch|friends|about|settings|login|reels|videos|photos|notifications|messages|marketplace|gaming|bookmarks|events|memories|saved|fundraisers|feeds|stories|ads|business|creator|help|privacy|policies|terms|campaign|oauth|share|sharer|dialog)$/i.test(path)) return null;
    const img = a.querySelector('img');
    if (!isProfile && !isPeople && !img) return null;
    const text = pickName(a, img);
    if (!text) return null;
    const key = isProfile ? 'profile:' + (u.searchParams.get('id') || '') : path.toLowerCase();
    return { key, name: text, url: u.href };
  };
  for (const a of main.querySelectorAll('a[href]')) {
    const row = accept(a);
    if (!row) continue;
    if (!out.has(row.key)) out.set(row.key, { name: row.name, url: row.url });
  }
  return Array.from(out.values());
}"""


def _name_from_profile_url(url: str) -> str:
    """从 /people/Emma-Reed/pfbid... 这类新格式地址还原名称。"""
    try:
        path = urllib.parse.urlparse(url or "").path.strip("/")
        parts = path.split("/")
        if len(parts) >= 2 and parts[0].lower() == "people":
            slug = urllib.parse.unquote(parts[1]).strip()
            slug = re.sub(r"-\d{4,}$", "", slug)
            name = re.sub(r"[-_]+", " ", slug).strip()
            name = re.sub(r"\s+", " ", name)
            if name and len(name) <= 80 and not _is_bogus_fb_name(name):
                return name
    except Exception:
        pass
    return ""


def _normalize_managed_page_rows(rows: list) -> list:
    """统一主页链接格式、补全识别不到的名称，并附带数字 ID（没有则为空）。"""
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        url = normalize_fb_url(str(row.get("url") or ""))
        if not url:
            continue
        name = _clean_fb_name(str(row.get("name") or ""))
        synthesized = False
        if not name or _is_bogus_fb_name(name):
            name = _name_from_profile_url(url)
            synthesized = bool(name)
        out.append({"name": name or str(row.get("name") or "").strip(),
                    "url": url, "id": _page_id_from_url(url),
                    "weak": synthesized or not _is_usable_account_name(name)})
    return out


def _detect_managed_pages_inner(page, personal_url: str = "") -> dict:
    """在当前 FB 登录态下检测账号名下的公共主页列表。"""
    page.goto(
        fb_english_url("https://www.facebook.com/pages/?category=your_pages"),
        wait_until="domcontentloaded",
        timeout=60000,
    )
    try:
        page.wait_for_selector('[role="main"]', timeout=12000)
    except Exception:
        pass
    page.wait_for_timeout(3500)
    try:
        page.evaluate("window.scrollTo(0, 600)")
        page.wait_for_timeout(1200)
    except Exception:
        pass
    try:
        main_text = (page.inner_text('[role="main"]') or "").strip()
    except Exception:
        main_text = ""
    try:
        pages = page.evaluate(_MANAGED_PAGES_JS) or []
    except Exception:
        pages = []
    rows = _normalize_managed_page_rows(pages)
    # 过滤掉个人号自身（按 URL / 数字 id / 新格式路径与 /me 的最终地址比对）
    personal_norm = normalize_fb_url(personal_url).lower()
    personal_pid = _page_id_from_url(personal_url)
    personal_path = urllib.parse.urlparse(personal_norm).path.rstrip("/").lower()
    filtered = []
    for row in rows:
        url = row["url"]
        if not url:
            continue
        if personal_norm and url.lower() == personal_norm:
            continue
        if personal_pid and _page_id_from_url(url) == personal_pid:
            continue
        if (personal_path and not personal_path.endswith("profile.php")
                and urllib.parse.urlparse(url).path.rstrip("/").lower() == personal_path):
            continue
        entry_name = row.get("name") or account_display_name("", url)
        if _is_bogus_fb_name(entry_name):
            entry_name = account_display_name("", url)
        filtered.append({"name": entry_name, "url": url})
    # 名称缺失/占位/由 URL 猜测的条目：直接打开真实主页读取标题，避免用「个人主页 574500」这类兜底名入库
    try:
        ctx = page.context
        for item in filtered:
            if not _is_usable_account_name(item.get("name") or ""):
                actual = _fetch_fb_page_actual_name(ctx, item["url"])
                if actual:
                    item["name"] = actual
    except Exception:
        pass
    empty_hints = (
        "you don't have any pages",
        "you don't have any pages yet",
        "you have no pages",
        "no pages yet",
        "你还没有主页",
        "你还没有任何主页",
        "您还没有主页",
        "您还没有任何主页",
        "尚未创建主页",
        "还没有创建主页",
        "没有任何主页",
        "你還沒有任何專頁",
        "您還沒有任何專頁",
        "尚未建立專頁",
        "還沒有建立專頁",
        "沒有任何專頁",
    )
    headings = (
        "你管理的專頁",
        "你管理的主页",
        "你管理的粉絲專頁",
        "你管理的粉丝专页",
        "pages you manage",
    )
    lowered = main_text.lower()
    redirected_to_create = "/pages/creation" in page.url or "/pages/create" in page.url
    heading_only = len(main_text) <= 40 and any(h in lowered for h in headings)
    return {
        "pages": filtered,
        "has_pages": len(filtered) > 0,
        "no_pages": len(filtered) == 0
        and (redirected_to_create or heading_only or any(h in lowered for h in empty_hints)
             or len(pages) > 0),
    }


def _page_id_from_url(url: str) -> str:
    m = re.search(r"[?&]id=(\d+)", url or "")
    return m.group(1) if m else ""


def _fb_entity_token(url: str) -> str:
    """个人号/主页的稳定标识：数字 ID 优先，新 /people/、/pages/ 链接用路径标识。"""
    pid = _page_id_from_url(url)
    if pid:
        return pid
    try:
        path = urllib.parse.urlparse(url or "").path.strip("/")
        if re.match(r"^(?:people|pages)/", path, re.I):
            return path
    except Exception:
        pass
    return ""


# 这些是 Facebook 界面文案（菜单、页签标题），被当成账号名说明抓取到了错误的页面
BOGUS_FB_NAMES = (
    "管理專頁", "管理主页", "管理粉絲專頁", "管理粉丝专页",
    "manage pages", "manage page", "pages", "facebook", "home",
    "首頁", "首页", "通知", "notifications", "messenger", "log in", "login",
    # 个人主页/公共主页的页签、栏目名，容易被正文解析误当成主页名称
    "featured", "featured posts", "about", "about me", "intro", "details", "posts", "photos", "videos", "reels",
    "friends", "followers", "following", "groups", "mentions", "reviews", "more",
    "see more", "community", "about the page",
    "關於", "关于", "簡介", "简介", "相片", "影片", "帖子", "朋友", "追蹤者", "追踪者",
    "追蹤中", "追踪中", "粉絲", "粉丝", "更多", "社群", "評論", "评论",
)


_FB_UI_HEADING_RE = re.compile(
    r"^(?:finish setting up|set up your page|complete your page|your page is ready|"
    r"manage (?:this )?page|pages you manage|page setup|create a page|add a page|"
    r"edit page|page transparency|professional dashboard|page access|"
    r"完成主[页頁]设置|完成[专專][页頁]設定|設定你的[专專][页頁]|管理[主专專][页頁])",
    re.I,
)

# Facebook 顶部导航/无障碍朗读/通知角标文案，绝不能被当成账号或主页名称
_FB_UI_NOISE_NAME_RE = re.compile(
    r"^(?:unread\s+|new\s+|other\s+)?notifications?\b|"
    r"notifications?\s+on\s+other\s+profiles|"
    r"^(?:有)?(?:未讀|未读|新)通知|^(?:查看|顯示|显示)?(?:全部|所有)?通知|"
    r"通知設定|通知设置|searched notifications|notification settings",
    re.I,
)
# FB 临时限制/风控拦截页标题，不能当主页名称，也不能覆盖已有真实名称
_FB_BLOCKED_NAME_RE = re.compile(
    r"temporarily\s+blocked|going\s+too\s+fast|misusing\s+this\s+feature|"
    r"暂时.{0,4}(?:封锁|封禁|屏蔽|限制)|臨時限制|临时限制",
    re.I,
)


def _is_bogus_fb_name(name: str) -> bool:
    text = (name or "").strip().lower()
    # 浏览器标题可能带未读通知角标：如「(1) Facebook」「(20+) 首页」
    text = re.sub(r"^\s*\(\d+\+?\)\s*", "", text).strip()
    if not text:
        return True
    if text.startswith(("profile picture for", "cover photo for", "大頭貼", "大头贴", "封面相片")):
        return True
    if re.match(r"^facebook(\s*[-–—|｜].*)?$", text):
        return True
    if _FB_UI_HEADING_RE.match(text):
        return True
    if _FB_UI_NOISE_NAME_RE.search(text):
        return True
    if _FB_BLOCKED_NAME_RE.search(text):
        return True
    return text in BOGUS_FB_NAMES or text.startswith("管理") or text.endswith("專頁")


# 本地/服务端临时兜底名不是真实 FB 主页名：既不能显示为最终名称，也不能覆盖已有的真实名称
_PLACEHOLDER_ACCOUNT_NAME_RE = re.compile(
    r"^(?:个人主页|我的个人主页|FB\s*个人号|FB账号|我的\s*Facebook\s*(?:个人)?主页|"
    r"未识别主页(?:名)?|待识别主页名)\s*\d*$",
    re.I,
)


def _is_placeholder_account_name(name: str) -> bool:
    text = (name or "").strip()
    if not text:
        return True
    return bool(_PLACEHOLDER_ACCOUNT_NAME_RE.match(text))


def _is_usable_account_name(name: str) -> bool:
    """真实主页/账号名：非空、非界面文案、非兜底占位名且去掉头像后缀后仍有效。"""
    cleaned = _clean_fb_name((name or "").strip())
    if not cleaned or _is_placeholder_account_name(cleaned) or _is_bogus_fb_name(cleaned):
        return False
    return True


def _read_fb_actual_page_name(page, attempts: int = 1) -> str:
    """从已打开的主页页面读取真实名称：以 og:title/主区域标题一致性校验结果为准，可重试等待渲染。"""
    total = max(1, int(attempts or 1))
    for idx in range(total):
        try:
            ident = read_fb_page_identity(page) or {}
        except Exception:
            ident = {}
        # 主内容区还没渲染（只有顶部导航/通知栏）时不能拿元数据或 chrome 文案凑数，继续等
        if ident.get("main_missing"):
            if idx + 1 < total:
                try:
                    page.wait_for_timeout(2500)
                except Exception:
                    break
                continue
            return ""
        candidates = []
        if ident.get("consistent", True):
            candidates.append(str(ident.get("name") or ""))
        # 标题与元数据不一致时，og:title 仍是 FB 返回的当前页真实名称（且 og:url 已校验一致）
        candidates.append(str(ident.get("meta_name") or ""))
        candidates.append(str(ident.get("name") or ""))
        for raw in candidates:
            cleaned = _clean_fb_name(raw.strip())
            if _is_bogus_fb_name(cleaned):
                continue
            if _is_usable_account_name(cleaned):
                return cleaned
        if idx + 1 < total:
            try:
                page.wait_for_timeout(2500)
            except Exception:
                break
    return ""


def _fetch_fb_page_actual_name(context, url: str, log=None) -> str:
    """在独立标签页打开 FB 主页读取真实名称；不污染当前页，关闭标签页后返回。"""
    target = normalize_fb_url(str(url or "").strip())
    low = target.lower()
    if not target or any(k in low for k in ("/login", "checkpoint", "login.php", "/recover")):
        return ""
    tab = None
    try:
        tab = context.new_page()
        tab.goto(fb_english_url(target), wait_until="domcontentloaded", timeout=60000)
        try:
            tab.wait_for_selector('[role="main"]', timeout=12000)
        except Exception:
            pass
        tab.wait_for_timeout(2800)
        cur = (tab.url or "").lower()
        if any(k in cur for k in ("/login", "checkpoint", "login.php", "/recover")):
            return ""
        name = _read_fb_actual_page_name(tab, attempts=3)
        if name and log:
            log(f"[FB] 读取到真实主页名称：{name}（{target}）")
        return name
    except Exception as exc:
        if log:
            log(f"[FB] 读取真实主页名称失败（{target}）：{str(exc).splitlines()[0][:120]}")
        return ""
    finally:
        if tab is not None:
            try:
                tab.close()
            except Exception:
                pass


class PageCreateRateLimited(RuntimeError):
    """Facebook 提示近期创建公共主页过多：需要停止点击并冷却后再试。"""


_FB_PAGE_RATE_LIMIT_PATTERNS = (
    re.compile(r"attempted to create too many pages", re.I),
    re.compile(r"too many pages recently", re.I),
    re.compile(r"created too many (?:pages|profiles)", re.I),
    re.compile(r"limit (?:for|on) creating (?:pages|profiles)", re.I),
    re.compile(r"can(?:no|')t create (?:a )?page.*(?:too many|try again)", re.I),
    re.compile(r"创建了太多(?:公共)?(?:主页|专页)"),
    re.compile(r"創建了太多(?:公共)?(?:主頁|專頁)"),
    re.compile(r"创建(?:公共)?(?:主页|专页)(?:过于|太)频繁"),
    re.compile(r"創建(?:公共)?(?:主頁|專頁)(?:過於|太)頻繁"),
    re.compile(r"tạo quá nhiều trang", re.I),
    re.compile(r"demasiadas páginas", re.I),
    re.compile(r"trop de pages", re.I),
    re.compile(r"أنشأت عددًا كبيرًا جدًا من الصفحات"),
)


def _fb_page_rate_limit_message(page) -> str:
    """读取页面提示，识别 FB 建页频率限制（toast/alert 或正文）。命中返回提示片段。"""
    texts: list[str] = []
    try:
        alerts = page.evaluate(
            "() => [...document.querySelectorAll('[role=\"alert\"],[role=\"status\"]')]"
            ".map(el => (el.innerText || el.textContent || '').trim()).filter(Boolean)"
        )
        if isinstance(alerts, list):
            texts.extend(str(t) for t in alerts)
    except Exception:
        pass
    try:
        texts.append(page.inner_text("body") or "")
    except Exception:
        pass
    for raw in texts:
        compact = re.sub(r"\s+", " ", raw or "").strip()
        if not compact:
            continue
        for pat in _FB_PAGE_RATE_LIMIT_PATTERNS:
            m = pat.search(compact)
            if m:
                start = max(0, m.start() - 24)
                end = min(len(compact), m.end() + 120)
                return compact[start:end].strip()[:240]
    return ""


def _load_first_comment_queue() -> list:
    try:
        data = json.loads(FIRST_COMMENT_QUEUE.read_text(encoding="utf-8"))
        return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []
    except Exception:
        return []


def _save_first_comment_queue(tasks: list) -> None:
    try:
        FIRST_COMMENT_QUEUE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FIRST_COMMENT_QUEUE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(tasks[-200:], ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(FIRST_COMMENT_QUEUE)
    except Exception:
        pass


def _first_comment_queue_enqueue(task: dict) -> None:
    if not isinstance(task, dict) or not task.get("key"):
        return
    if not str(task.get("first_comment") or "").strip() and not int(task.get("post_id") or 0):
        return
    with _FIRST_COMMENT_QUEUE_LOCK:
        tasks = _load_first_comment_queue()
        task["attempts"] = int(task.get("attempts") or 0)
        tasks = [t for t in tasks if str(t.get("key") or "") != str(task["key"])]
        tasks.append(task)
        _save_first_comment_queue(tasks)


def _first_comment_queue_due(now: float) -> list:
    with _FIRST_COMMENT_QUEUE_LOCK:
        tasks = _load_first_comment_queue()
    due = [t for t in tasks if float(t.get("due_ts") or 0) <= now]
    due.sort(key=lambda t: float(t.get("due_ts") or 0))
    return due


def _first_comment_queue_due_count(now: float) -> int:
    with _FIRST_COMMENT_QUEUE_LOCK:
        tasks = _load_first_comment_queue()
    return sum(1 for t in tasks if float(t.get("due_ts") or 0) <= now)


def _first_comment_queue_update(key: str, changes: dict | None = None,
                                remove: bool = False) -> None:
    with _FIRST_COMMENT_QUEUE_LOCK:
        tasks = _load_first_comment_queue()
        out = []
        for t in tasks:
            if str(t.get("key") or "") != str(key):
                out.append(t)
                continue
            if remove:
                continue
            if changes:
                t.update(changes)
            out.append(t)
        _save_first_comment_queue(out)


def _fb_rate_limit_cooldown_minutes(message: str) -> int:
    """按 FB 提示估算冷却时间：提示明确分钟数则加缓冲，否则默认 20 分钟。"""
    text = message or ""
    m = re.search(r"(\d+)\s*(?:-|–|—|to)\s*(\d+)\s*(?:minutes?|分钟|分鐘)", text, re.I)
    if m:
        try:
            return max(10, min(int(m.group(2)) + 5, 180))
        except Exception:
            pass
    m = re.search(r"(\d+)\s*(?:minutes?|分钟|分鐘)", text, re.I)
    if m:
        try:
            return max(10, min(int(m.group(1)) + 5, 180))
        except Exception:
            pass
    return 20


def _managed_page_links(page, verify_all: bool = False) -> list:
    """返回当前账号管理的主页列表 [{name, url, id}]；verify_all 时逐页读取真实名称。"""
    page.goto(
        fb_english_url("https://www.facebook.com/pages/?category=your_pages"),
        wait_until="domcontentloaded",
        timeout=60000,
    )
    try:
        page.wait_for_selector('[role="main"]', timeout=12000)
    except Exception:
        pass
    page.wait_for_timeout(3000)
    try:
        page.evaluate("window.scrollTo(0, 800)")
        page.wait_for_timeout(1000)
    except Exception:
        pass
    try:
        rows = page.evaluate(_MANAGED_PAGES_JS) or []
    except Exception:
        rows = []
    out = _normalize_managed_page_rows(rows)
    # 主页名称以真实 FB 页面标题为准：弱名称必查，verify_all 时全量核对
    try:
        ctx = page.context
        for row in out:
            if verify_all or row.get("weak") or not _is_usable_account_name(row.get("name") or ""):
                actual = _fetch_fb_page_actual_name(ctx, row.get("url") or "")
                if actual and _is_usable_account_name(actual):
                    row["name"] = actual
                    row["weak"] = False
    except Exception:
        pass
    return out


def _load_profile_cache() -> dict:
    try:
        if PROFILE_CACHE.exists():
            return json.loads(PROFILE_CACHE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_profile_cache(info: dict) -> None:
    try:
        PROFILE_CACHE.parent.mkdir(parents=True, exist_ok=True)
        PROFILE_CACHE.write_text(
            json.dumps({
                "name": info.get("name") or "",
                "handle": info.get("handle") or "",
                "url": info.get("url") or "",
                "hint": info.get("hint") or "",
                "saved_at": time.time(),
            }, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception:
        pass


PAGE_BIO_EN = "Daily picks of trending overseas short dramas. New episodes every day."
PAGE_CATEGORY = "Reels creator"
# 建页城市按主页语言匹配（服务端任务会下发 city；这里作为旧服务端/缺失时的兜底）
PAGE_CITY_BY_LANGUAGE = {
    "英语": "New York",
    "繁体中文": "Hong Kong",
    "中文": "Singapore",
    "阿拉伯语": "Dubai",
    "日语": "Tokyo",
    "西班牙语": "Mexico City",
    "韩语": "Seoul",
    "泰语": "Bangkok",
}


def page_city_for_language(language: str) -> str:
    lang = _normalize_drama_language(language) or "英语"
    return PAGE_CITY_BY_LANGUAGE.get(lang, "New York")


def _generate_page_variants(profile: dict) -> dict:
    """固定短剧主题、全英文：生成 3 组主页名称、分类和简介。"""
    name = (profile.get("name") or "").strip().lstrip("@").strip()
    handle = (profile.get("handle") or "").strip().lstrip("@").strip()
    normalized = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    ascii_name = re.sub(r"[^A-Za-z0-9 ._'-]", "", normalized)
    ascii_name = re.sub(r"\s+", " ", ascii_name).strip()[:40]
    if len(ascii_name) < 2:
        handle_ascii = re.sub(r"[^A-Za-z0-9._-]", "", unicodedata.normalize(
            "NFKD", handle
        ).encode("ascii", "ignore").decode("ascii"))[:40]
        if handle_ascii:
            ascii_name = handle_ascii[:1].upper() + handle_ascii[1:]
    if len(ascii_name) >= 2:
        if "drama" in ascii_name.lower():
            names = [ascii_name, f"{ascii_name} Daily", f"{ascii_name} Official"]
        else:
            names = [
                f"{ascii_name} · Short Drama",
                f"{ascii_name} Short Drama Hub",
                f"{ascii_name} Daily Short Drama",
            ]
    else:
        names = ["Overseas Short Drama", "Short Drama Daily", "Drama Hub"]
    return {
        "theme": "drama",
        "topic": "Short Drama",
        "variants": [
            {"name": n, "category": PAGE_CATEGORY, "bio": PAGE_BIO_EN} for n in names
        ],
    }


def _profile_name_from_page(page) -> str:
    """从个人主页正文里解析用户名（FB 无 h1 时的兜底）。"""
    try:
        text = page.inner_text("body") or ""
    except Exception:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    stat_re = re.compile(
        r"^[\d.,萬万KkMm\+ ]*\s*(位朋友|friends?|位追蹤者|人追蹤|followers?)$", re.I
    )
    def good(line: str) -> bool:
        text = (line or "").strip()
        if not text or len(text) > 60:
            return False
        cleaned = _clean_fb_name(text)
        return bool(cleaned) and not _is_bogus_fb_name(cleaned)
    for i, line in enumerate(lines):
        if i > 0 and stat_re.match(line) and good(lines[i - 1]):
            return lines[i - 1]
    for i, line in enumerate(lines):
        if line in ("新增至限時動態", "Add to story") and i >= 2 and good(lines[i - 2]):
            return lines[i - 2]
    # 新版个人主页布局：名称不在固定结构里，取主内容区靠前的首个可信短文本
    ui_words = {
        "edit profile", "add to story", "new", "see all", "all", "follow", "message",
        "search", "menu", "settings", "edit", "log out", "add cover photo",
        "add profile picture", "your story", "create story", "shortcuts", "sponsored",
        "what's on your mind", "posts", "about", "photos", "friends", "videos",
        "編輯個人檔案", "编辑个人资料", "新增至限時動態", "限時動態", "追蹤", "發送訊息",
    }
    for line in lines[:20]:
        if line.lower() in ui_words:
            continue
        if not re.search(r"[A-Za-z\u00c0-\u024f\u4e00-\u9fff]", line):
            continue
        if good(line):
            return line
    return ""


# ================= Facebook 主页结构解析（名称 / 头像 / 封面统一入口） =================
# 设计原则：
# 1) 读取只用语义元数据（og:title / og:url / og:image）与主区域标题/真实图片结构，
#    绝不回退浏览器标签标题（document.title 会被未读角标、界面页签污染）。
# 2) 名称做多源一致性校验；头像/封面用主区域真实图片几何结构判定，文案只作为缺失槽位佐证。
# 3) 写操作按「定位语义控件/文件输入 → 提交 → 重新读取结构复核」状态机执行。

_FB_PAGE_STRUCTURE_JS = r"""() => {
  const clean = (s) => String(s || "").replace(/\u00a0/g, " ").replace(/\s+/g, " ").trim();
  const meta = (sel) => {
    const el = document.querySelector(sel);
    return el ? clean(el.getAttribute("content") || "") : "";
  };
  // 只从主内容区域提取，绝不回退 document.body：页面未渲染完成时 body 里只有顶部导航/通知栏，
  // 之前会把无障碍提示「Unread notifications on other profiles」当成主页名称。
  const main = document.querySelector('[role="main"]');
  const out = {
    href: location.href,
    main_missing: !main,
    og_title: meta('meta[property="og:title"]'),
    og_url: meta('meta[property="og:url"]'),
    og_image: meta('meta[property="og:image"]'),
    twitter_title: meta('meta[name="twitter:title"]'),
    heading: null,
    headings: [],
    images: [],
    controls: [],
  };
  if (!main) return out;
  const noiseName = /^(?:unread\s+|new\s+)?notifications?\b|notifications?\s+on\s+other\s+profiles|未讀通知|未读通知|新通知|通知設定|通知设置/i;
  document.querySelectorAll("[data-wp-photo-entry]").forEach((el) => {
    try { el.removeAttribute("data-wp-photo-entry"); } catch (e) {}
  });
  const inNoise = (el) => {
    try {
      return !!(el && el.closest && el.closest(
        '[role="dialog"],[role="navigation"],[role="banner"],[role="contentinfo"],' +
        'header,nav,[aria-hidden="true"]'));
    } catch (e) { return false; }
  };
  const rectOf = (el) => {
    try {
      const r = el.getBoundingClientRect();
      if (!r || r.width < 8 || r.height < 8) return null;
      const st = window.getComputedStyle(el);
      if (!st || st.visibility === "hidden" || st.display === "none") return null;
      if (parseFloat(st.opacity || "1") === 0) return null;
      // 过滤 sr-only / 视觉隐藏但仍有 1px 占位的无障碍文本
      if (st.clip && /rect\(\s*0(?:px)?[\s,]+0(?:px)?[\s,]+0(?:px)?[\s,]+0(?:px)?\s*\)/.test(st.clip)) return null;
      if (st.clipPath && /inset\(\s*(?:50%|100%)/.test(st.clipPath)) return null;
      return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
    } catch (e) { return null; }
  };

  // 1) 主区域标题候选：同时收集语义标题与主区域大字号文本，
  //    新版主页后台的真实主页名可能是 strong/[dir=auto]，不能只信卡片里的 h2 文案
  const seenHeading = new Set();
  const headingSeen = new Set();
  const addHeading = (el, semantic) => {
    if (!el || seenHeading.has(el)) return;
    seenHeading.add(el);
    if (inNoise(el)) return;
    const rect = rectOf(el);
    if (!rect) return;
    // 原始 innerText 保留块级换行：含多行内容的是容器（如名称+粉丝数），不作为单一名称候选；
    // 不使用 textContent，避免把节点内隐藏的 aria 文案/通知提示当成可见标题
    const raw = String(el.innerText || "").replace(/\u00a0/g, " ").trim();
    if (!raw || raw.length > 80 || raw.indexOf("\n") >= 0) return;
    const text = clean(raw);
    if (!text || noiseName.test(text)) return;
    let size = 0, weight = 0;
    try {
      const st = window.getComputedStyle(el);
      size = parseFloat(st.fontSize || "0") || 0;
      weight = parseInt(st.fontWeight || "0", 10) || 0;
    } catch (e) {}
    if (!semantic && size < 18) return;
    const key = text + "|" + Math.round(size) + "|" + Math.round(rect.left) + "|" + Math.round(rect.top);
    if (headingSeen.has(key)) return;
    headingSeen.add(key);
    out.headings.push({
      text: text, size: size, weight: weight, top: rect.top, left: rect.left, semantic: semantic,
      rect: { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom, width: rect.width, height: rect.height },
    });
  };
  for (const el of main.querySelectorAll('h1,h2,h3,[role="heading"]')) addHeading(el, true);
  for (const el of main.querySelectorAll('span,div,p,strong,b,[dir="auto"]')) addHeading(el, false);
  out.headings.sort((a, b) => (b.size - a.size) || ((b.weight || 0) - (a.weight || 0)) || (a.top - b.top));
  out.headings = out.headings.slice(0, 24);

  // 标题几何：优先可见 h1，其次主区域最大字号标题
  try {
    const h1 = Array.from(main.querySelectorAll("h1")).find((el) => rectOf(el) && !inNoise(el));
    if (h1) {
      const r = rectOf(h1);
      out.heading = { text: clean(h1.innerText || ""), left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
    } else if (out.headings.length) {
      const h = out.headings[0];
      out.heading = { text: h.text, left: h.left, top: h.top, right: h.left + 1, bottom: h.top + h.size * 1.4, width: 1, height: h.size * 1.4 };
    }
  } catch (e) {}

  // 2) 主区域真实图片（img/svg image/CSS 背景图），过滤占位 svg 与站点静态资源
  const pushImage = (el, src, isBg) => {
    if (inNoise(el)) return;
    const rect = rectOf(el);
    if (!rect) return;
    if (rect.width < 32 || rect.height < 32) return;
    if (!src || /^data:image\/svg/i.test(src)) return;
    if (!/^(https?:)?\/\//i.test(src) && !/^data:image\//i.test(src)) return;
    if (/(?:rsrc\.php|\/static\.xx\.fbcdn\.net\/)/i.test(src)) return;
    let naturalWidth = 0, naturalHeight = 0;
    try {
      if (el.tagName && el.tagName.toLowerCase() === "img") {
        naturalWidth = el.naturalWidth || 0;
        naturalHeight = el.naturalHeight || 0;
      }
    } catch (e) {}
    out.images.push({
      src: String(src).slice(0, 500),
      alt: clean(el.getAttribute && (el.getAttribute("alt") || "")),
      isBg: !!isBg,
      naturalWidth: naturalWidth,
      naturalHeight: naturalHeight,
      left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom,
      width: rect.width, height: rect.height,
      cx: rect.left + rect.width / 2, cy: rect.top + rect.height / 2,
    });
  };
  for (const el of main.querySelectorAll("img")) {
    let src = "";
    try { src = el.currentSrc || el.src || ""; } catch (e) {}
    pushImage(el, src, false);
  }
  for (const el of main.querySelectorAll("svg image")) {
    let src = "";
    try { src = el.getAttribute("href") || el.getAttribute("xlink:href") || ""; } catch (e) {}
    pushImage(el, src, true);
  }
  for (const el of main.querySelectorAll("div,span,a,section")) {
    try {
      if (inNoise(el)) continue;
      const r = el.getBoundingClientRect();
      if (!r || r.width < 48 || r.height < 48 || r.top > 1600) continue;
      const bg = window.getComputedStyle(el).backgroundImage || "";
      const m = /url\(["']?(.*?)["']?\)/.exec(bg);
      if (m) pushImage(el, m[1], true);
    } catch (e) {}
  }

  // 3) 语义控件（供结构化定位头像/封面入口，不依赖固定 xpath）
  const controlSelector = '[role="button"],button,a,[role="link"],[role="menuitem"],[tabindex="0"]';
  const seenCtrl = new Set();
  for (const el of document.querySelectorAll(controlSelector)) {
    if (seenCtrl.has(el) || el.closest('[role="dialog"]')) continue;
    seenCtrl.add(el);
    const rect = rectOf(el);
    if (!rect || rect.top > 1600) continue;
    let label = "";
    try {
      label = clean(el.getAttribute("aria-label") || el.getAttribute("title") || el.innerText || "");
    } catch (e) {}
    if (!label || label.length > 160) continue;
    out.controls.push({
      label: label,
      left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom,
      width: rect.width, height: rect.height,
      cx: rect.left + rect.width / 2, cy: rect.top + rect.height / 2,
    });
  }
  return out;
}"""


def _fb_url_identity(url: str) -> str:
    """提取 FB URL 的实体标识（数字 ID 或路径），用于 og:url 与当前页一致性校验。"""
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        u = urllib.parse.urlparse(raw)
        if not u.netloc or "facebook.com" not in u.netloc.lower():
            return ""
        pid = urllib.parse.parse_qs(u.query).get("id", [""])[0]
        if pid:
            return "id:" + pid
        path = u.path.strip("/").lower()
        if not path:
            return ""
        return "path:" + path
    except Exception:
        return ""


def _fb_name_key(text: str) -> str:
    """名称归一化（大小写/空白/标点不敏感），用于多源一致性比对。"""
    norm = unicodedata.normalize("NFKC", text or "").casefold()
    return re.sub(r"[\s\-_·•|｜,，.。:：!！?？'\"“”‘’()（）\[\]【】]+", "", norm)


def _fb_header_anchors(snap: dict) -> dict:
    """按主区域图片布局找页首头像/封面候选（不依赖标题锚点，兼容后台管理布局）。"""
    snap = snap or {}
    best_avatar = None
    best_cover = None
    for img in snap.get("images") or []:
        try:
            w = float(img.get("width") or 0)
            h = float(img.get("height") or 0)
            if w <= 0 or h <= 0:
                continue
            ratio = w / max(1.0, h)
            top = float(img.get("top") or 0)
            left = float(img.get("left") or 0)
            bottom = float(img.get("bottom") or 0)
            if top < -40 or top > 900:
                continue
            if 64 <= w <= 480 and 64 <= h <= 480 and 0.65 <= ratio <= 1.55 and top <= 650 and left <= 760:
                score = (-(w * h), top, left)
                if best_avatar is None or score < best_avatar[0]:
                    best_avatar = (score, img)
            if w >= 240 and h >= 50 and ratio >= 1.9 and top <= 460:
                score = (-(w * h), top)
                if best_cover is None or score < best_cover[0]:
                    best_cover = (score, img)
        except Exception:
            continue
    return {
        "avatar": best_avatar[1] if best_avatar else None,
        "cover": best_cover[1] if best_cover else None,
    }


def _resolve_fb_page_identity(snap: dict, current_url: str = "") -> dict:
    """根据结构化快照解析主页名称：只信任 og:title/twitter:title 与主区域标题，并做一致性校验。"""
    snap = snap or {}
    cur_url = (current_url or str(snap.get("href") or "")).strip()
    og_url = str(snap.get("og_url") or "").strip()
    warnings: list = []
    ignored: list = []

    meta_fresh = True
    cur_tok = _fb_url_identity(cur_url)
    og_tok = _fb_url_identity(og_url)
    if cur_tok and og_tok and cur_tok != og_tok:
        meta_fresh = False
        warnings.append(f"og:url（{og_tok}）与当前页面（{cur_tok}）不一致，忽略过期元数据")

    # 元数据名称：og:title 优先，其次 twitter:title（绝不使用 document.title）
    meta_name, meta_source = "", ""
    if meta_fresh:
        for key, src in (("og_title", "og:title"), ("twitter_title", "twitter:title")):
            raw = str(snap.get(key) or "").strip()
            if not raw:
                continue
            cleaned = _clean_fb_title_name(raw)
            if not cleaned:
                continue
            if _is_bogus_fb_name(cleaned):
                if cleaned not in ignored:
                    ignored.append(cleaned)
                continue
            if not meta_name:
                meta_name, meta_source = cleaned, src
                break

    # 主区域标题候选：过滤界面文案/离屏文本后，结合页首头像/封面位置选真实主页名
    head_candidates: list = []
    for row in snap.get("headings") or []:
        raw = str(row.get("text") or "").strip()
        if not raw:
            continue
        cleaned = _clean_fb_name(raw)
        if not cleaned:
            continue
        if _is_bogus_fb_name(cleaned):
            if cleaned not in ignored:
                ignored.append(cleaned)
            continue
        semantic = bool(row.get("semantic"))
        size = float(row.get("size") or 0)
        weight = float(row.get("weight") or 0)
        if not semantic and size < 18:
            continue
        rect_raw = row.get("rect") or {}
        rect = None
        if rect_raw and float(rect_raw.get("width") or 0) > 0:
            rect = {
                "text": cleaned,
                "left": float(rect_raw.get("left") or 0),
                "top": float(rect_raw.get("top") or 0),
                "right": float(rect_raw.get("right") or 0),
                "bottom": float(rect_raw.get("bottom") or 0),
                "width": float(rect_raw.get("width") or 0),
                "height": float(rect_raw.get("height") or 0),
            }
            if rect["bottom"] <= 0 or rect["top"] > 950:
                continue
        head_candidates.append({
            "text": cleaned, "size": size, "weight": weight, "rect": rect,
        })

    anchors = _fb_header_anchors(snap)
    av = anchors.get("avatar")
    cv = anchors.get("cover")

    def _header_rank(cand: dict) -> tuple:
        rect = cand.get("rect")
        near = False
        if rect:
            if av:
                ax = float(av.get("cx") or 0)
                atop = float(av.get("top") or 0)
                abot = float(av.get("bottom") or atop)
                if (rect["left"] >= ax - 40 and rect["top"] >= atop - 120
                        and rect["bottom"] <= abot + 150):
                    near = True
            elif cv:
                ctop = float(cv.get("top") or 0)
                cbot = float(cv.get("bottom") or ctop)
                if ctop <= rect["top"] <= cbot + 320:
                    near = True
        top = rect["top"] if rect else 9999.0
        left = rect["left"] if rect else 9999.0
        return (0 if near else 1, -cand["size"], -cand["weight"], -len(cand["text"]), top, left)

    head_candidates.sort(key=_header_rank)
    heading_text = ""
    heading_size = 0.0
    heading_rect = None
    if head_candidates:
        chosen = head_candidates[0]
        heading_text = str(chosen.get("text") or "")
        heading_size = float(chosen.get("size") or 0)
        heading_rect = chosen.get("rect")

    name, source, consistent = "", "", True
    if heading_text and meta_name:
        hk, mk = _fb_name_key(heading_text), _fb_name_key(meta_name)
        if hk == mk:
            name = heading_text
            source = "heading+og:title" if meta_source == "og:title" else f"heading+{meta_source}"
        elif hk and mk and (hk in mk or mk in hk):
            # 一方包含另一方（如标题带省略/后缀），采用信息更完整的一方
            if len(hk) >= len(mk):
                name, source = heading_text, "heading"
            else:
                name, source = meta_name, meta_source
            warnings.append(
                f"元数据名称「{meta_name}」与主区域标题「{heading_text}」不完全一致，已采用较长文本"
            )
        else:
            consistent = False
            name, source = heading_text, "heading"
            warnings.append(
                f"元数据名称「{meta_name}」与主区域标题「{heading_text}」不一致，暂停自动改名"
            )
    elif heading_text:
        name, source = heading_text, "heading"
    elif meta_name:
        name, source = meta_name, meta_source
    else:
        warnings.append("未找到可信名称（无有效 og:title / 主区域标题），不回退浏览器标签标题")

    return {
        "name": name,
        "source": source,
        "consistent": consistent,
        "warnings": warnings,
        "ignored": ignored,
        "main_missing": bool(snap.get("main_missing")),
        "current_url": cur_url,
        "og_url": og_url,
        "og_image": str(snap.get("og_image") or "").strip(),
        "heading": heading_text,
        "heading_size": heading_size,
        "heading_rect": heading_rect,
        "meta_name": meta_name,
    }


_FB_LOCATE_PHOTO_CONTROL_JS = r"""(kind) => {
  const clean = (s) => String(s || "").replace(/\u00a0/g, " ").replace(/\s+/g, " ").trim();
  const kindRe = kind === "avatar"
    ? /profile\s*(?:picture|photo|image)|avatar|大頭貼照|大頭貼|頭像|头像|個人頭像|个人头像/i
    : /cover\s*(?:photo|picture|image)|封面相片|封面照片|封面圖|封面图|封面/i;
  const actionRe = /(?:^|\s)(?:add|upload|edit|change|update|replace|new|create)(?:\s|$)|新增|添加|上傳|上传|編輯|编辑|變更|更换|更換|修改|更新/i;
  const addPhotoRe = /^\s*(?:add\s+(?:a\s+)?photo|新增相片|添加相片)\s*$/i;
  const main = document.querySelector('[role="main"]') || document.body;
  if (!main) return { found: false };
  document.querySelectorAll("[data-wp-photo-entry]").forEach((el) => {
    try { el.removeAttribute("data-wp-photo-entry"); } catch (e) {}
  });
  let target = { x: kind === "avatar" ? 220 : 520, y: kind === "avatar" ? 330 : 180 };
  try {
    let best = null;
    const uiText = /^(?:featured|manage page|finish setting up|set up your page|complete your page|your page is ready)/i;
    for (const h of main.querySelectorAll('h1,h2,h3,[role="heading"],span,div,p,strong,b,[dir="auto"]')) {
      try {
        if (h.closest('[role="dialog"],[role="navigation"]')) continue;
        const r = h.getBoundingClientRect();
        if (!r || r.width <= 0 || r.height <= 0 || r.top > 900) continue;
        const rawText = String(h.innerText || h.textContent || "").replace(/\u00a0/g, " ").trim();
        if (!rawText || rawText.length > 80 || rawText.indexOf("\n") >= 0) continue;
        const text = clean(rawText);
        if (uiText.test(text)) continue;
        const st = window.getComputedStyle(h);
        const size = parseFloat(st.fontSize || "0") || 0;
        const weight = parseInt(st.fontWeight || "0", 10) || 0;
        if (size < 18) continue;
        if (!best || size > best.size || (size === best.size && weight > best.weight) || (size === best.size && weight === best.weight && Math.abs(r.top - best.top) < 2 && text.length > best.len)) {
          best = { size: size, weight: weight, left: r.left, top: r.top, bottom: r.bottom, len: text.length };
        }
      } catch (e) {}
    }
    if (best) {
      if (kind === "avatar") target = { x: Math.max(24, best.left - 70), y: (best.top + best.bottom) / 2 };
      else target = { x: best.left + 200, y: Math.max(24, best.top - 110) };
    }
  } catch (e) {}
  const pick = [];
  const sel = '[role="button"],button,a,[role="link"],[role="menuitem"],[tabindex="0"]';
  const seen = new Set();
  for (const el of document.querySelectorAll(sel)) {
    if (seen.has(el)) continue;
    seen.add(el);
    try {
      if (el.closest('[role="dialog"]')) continue;
      const r = el.getBoundingClientRect();
      if (!r || r.width <= 0 || r.height <= 0) continue;
      const st = window.getComputedStyle(el);
      if (!st || st.visibility === "hidden" || st.display === "none" || parseFloat(st.opacity || "1") === 0) continue;
      const label = clean(el.getAttribute("aria-label") || el.getAttribute("title") || el.innerText || "");
      if (!label || label.length > 160) continue;
      const matched = kindRe.test(label) || (kind === "avatar" && addPhotoRe.test(label));
      if (!matched) continue;
      if (!actionRe.test(label) && !addPhotoRe.test(label)) continue;
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height / 2;
      const dist = Math.abs(cx - target.x) + Math.abs(cy - target.y);
      pick.push({ el: el, label: label, dist: dist, area: r.width * r.height });
    } catch (e) {}
  }
  if (!pick.length) return { found: false };
  pick.sort((a, b) => (a.dist - b.dist) || (b.area - a.area));
  const best = pick[0];
  best.el.setAttribute("data-wp-photo-entry", kind);
  return { found: true, label: best.label, dist: best.dist };
}"""


_FB_AVATAR_LABEL_RE = re.compile(
    r"(?:profile\s+(?:picture|photo|image)|avatar|大頭貼照|大頭貼|頭像|头像|個人頭像|个人头像)", re.I
)
_FB_COVER_LABEL_RE = re.compile(
    r"(?:cover\s+(?:photo|picture|image)|封面相片|封面照片|封面圖|封面图|封面)", re.I
)
_FB_AVATAR_ADD_PHOTO_RE = re.compile(r"^\s*(?:add\s+(?:a\s+)?photo|新增相片|添加相片)\s*$", re.I)
_FB_UPLOAD_ACTION_RE = re.compile(
    r"(?:^|\s)(?:add|upload|new|create)(?:\s|$)|新增|添加|上傳|上传|建立", re.I
)
_FB_EDIT_ACTION_RE = re.compile(
    r"(?:^|\s)(?:edit|change|update|replace)(?:\s|$)|編輯|编辑|變更|更换|更換|修改|更新", re.I
)


def _resolve_fb_photo_state(snap: dict, kind: str) -> dict:
    """按主区域真实图片结构判断头像/封面：present 有真实图片，missing 有上传控件但无图，unknown 无法判定。"""
    snap = snap or {}
    images = snap.get("images") or []
    heading = snap.get("heading") or None
    kind_re = _FB_AVATAR_LABEL_RE if kind == "avatar" else _FB_COVER_LABEL_RE
    cands: list = []

    if heading and float(heading.get("width") or 0) > 0:
        hl = float(heading.get("left") or 0)
        ht = float(heading.get("top") or 0)
        hb = float(heading.get("bottom") or ht)
        for img in images:
            w = float(img.get("width") or 0)
            h = float(img.get("height") or 0)
            ratio = w / max(1.0, h)
            cx = float(img.get("cx") or 0)
            cy = float(img.get("cy") or 0)
            top = float(img.get("top") or 0)
            bottom = float(img.get("bottom") or 0)
            right = float(img.get("right") or 0)
            if kind == "avatar":
                # 标题左侧近正方形大图 = 头像
                if w < 48 or h < 48 or w > 460 or h > 460:
                    continue
                if ratio < 0.65 or ratio > 1.55:
                    continue
                if cx > hl + 12:
                    continue
                if cy < ht - 160 or cy > hb + 140:
                    continue
                dist = abs(cx - (hl - 74)) + abs(cy - (ht + hb) / 2)
                cands.append((dist, w * h, img))
            else:
                # 标题上方/背后的宽幅图 = 封面
                if w < 240 or h < 50 or ratio < 1.9:
                    continue
                if top > ht + 40 or bottom > hb + 120:
                    continue
                if right < hl - 40:
                    continue
                dist = abs(ht - top) + max(0.0, ht - bottom) * 0.2
                cands.append((dist, -(w * h), img))
    else:
        # 没有标题几何时按页首布局兜底：头像在左上近方形，封面在上方宽幅
        for img in images:
            w = float(img.get("width") or 0)
            h = float(img.get("height") or 0)
            ratio = w / max(1.0, h)
            top = float(img.get("top") or 0)
            left = float(img.get("left") or 0)
            if kind == "avatar":
                if w < 64 or h < 64 or ratio < 0.65 or ratio > 1.55 or left > 540 or top > 720:
                    continue
                cands.append((top + left, w * h, img))
            else:
                if w < 260 or h < 50 or ratio < 1.9 or top > 420:
                    continue
                cands.append((top, -(w * h), img))

    # 标题几何未命中时，按页首图片布局兜底（后台管理布局标题偏差时仍能识别真实头像/封面）
    if not cands:
        anchor = _fb_header_anchors(snap).get(kind)
        if anchor:
            cands.append((0.0, 0.0, anchor))

    if cands:
        cands.sort(key=lambda row: (row[0], row[1]))
        chosen = cands[0][2]
        return {
            "state": "present",
            "evidence": "main-image",
            "image": chosen,
            "label": "",
        }

    # 无真实图片：语义上传控件存在，说明槽位缺失；仅有编辑控件说明可能图片未加载，保持 unknown
    upload_labels, edit_labels = [], []
    for ctrl in snap.get("controls") or []:
        label = str(ctrl.get("label") or "").strip()
        if not label:
            continue
        matched = bool(kind_re.search(label)) or (
            kind == "avatar" and bool(_FB_AVATAR_ADD_PHOTO_RE.match(label))
        )
        if not matched:
            continue
        if _FB_UPLOAD_ACTION_RE.search(label):
            upload_labels.append(label)
        elif _FB_EDIT_ACTION_RE.search(label):
            edit_labels.append(label)
    if upload_labels:
        return {"state": "missing", "evidence": "upload-control", "image": None, "label": upload_labels[0]}
    if edit_labels:
        return {"state": "unknown", "evidence": "edit-control-without-image", "image": None, "label": edit_labels[0]}
    return {"state": "unknown", "evidence": "no-image-no-control", "image": None, "label": ""}


def read_fb_page_structure(page) -> dict:
    """一次性读取主页结构化快照：名称身份（含一致性校验）+ 头像/封面结构状态。"""
    snap: dict = {}
    try:
        snap = page.evaluate(_FB_PAGE_STRUCTURE_JS) or {}
    except Exception:
        snap = {}
    cur_url = str(snap.get("href") or "")
    try:
        cur_url = page.url or cur_url
    except Exception:
        pass
    identity = _resolve_fb_page_identity(snap, cur_url)
    # 头像/封面几何以“已校验的主页名标题”为锚点，避免把后台卡片标题当成主页标题导致图片匹配偏移
    snap["heading"] = identity.get("heading_rect")
    photos = {
        "avatar": _resolve_fb_photo_state(snap, "avatar"),
        "cover": _resolve_fb_photo_state(snap, "cover"),
    }
    return {"identity": identity, "photos": photos, "snap": snap}


def read_fb_page_identity(page) -> dict:
    """读取主页名称身份信息（名称、来源、是否一致、校验告警）。"""
    try:
        return read_fb_page_structure(page).get("identity") or {}
    except Exception:
        return {"name": "", "source": "", "consistent": False, "warnings": [], "ignored": []}


def read_fb_page_photo_state(page, kind: str) -> dict:
    """读取头像/封面结构状态详情（state/evidence/image/label）。"""
    try:
        return (read_fb_page_structure(page).get("photos") or {}).get(kind) or {
            "state": "unknown", "evidence": "structure-error", "image": None, "label": ""
        }
    except Exception:
        return {"state": "unknown", "evidence": "structure-error", "image": None, "label": ""}


def read_fb_page_display_name(page) -> str:
    """读取公共主页名称：仅使用元数据与主区域标题，不使用浏览器标签标题。"""
    return str(read_fb_page_identity(page).get("name") or "")


def read_fb_profile(profile_dir: Path | None = None, log=print, fp_key=None) -> dict:
    """用指定账号的登录态读取当前个人主页的名称与 URL，并检测名下是否有主页。"""
    from playwright.sync_api import sync_playwright

    env_dir = profile_dir or FB_STATE_DIR
    if not ensure_chromium(log):
        raise RuntimeError("Playwright Chromium 未就绪，请回客户端点「修复浏览器」后重试")
    with sync_playwright() as p:
        ctx = launch_fb_context(p, env_dir, fp_key or Path(env_dir).name, headless=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(fb_english_url("https://www.facebook.com/me"), wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
            url = page.url
            title = page.title() or ""
            raw_title = re.sub(r"^\(\d+\+?\)\s*", "", title).split("|")[0].strip()
            try:
                og_title = (page.evaluate(
                    """() => {
                      const m = document.querySelector('meta[property="og:title"]');
                      return m && m.content ? m.content : '';
                    }"""
                ) or "").split("|")[0].strip()
            except Exception:
                og_title = ""
            try:
                h1_text = ""
                h1 = page.locator("h1").first
                if h1.count():
                    h1_text = (h1.inner_text() or "").strip()
            except Exception:
                h1_text = ""
            body_name = _profile_name_from_page(page)
            name = ""
            ignored = []
            for cand in (raw_title, og_title, h1_text, body_name):
                text = _clean_fb_name((cand or "").strip())
                if not text or text.lower() in ("facebook", "log in", "login"):
                    continue
                if _is_bogus_fb_name(text):
                    if text not in ignored:
                        ignored.append(text)
                    continue
                name = text
                break
            if ignored:
                log(f"[FB] 忽略疑似界面文案的名称：{'、'.join(ignored[:2])}")
            if not name:
                slug_name = _name_from_profile_url(url)
                if slug_name:
                    name = slug_name
            if not name:
                parsed_tmp = urllib.parse.urlparse(url)
                pid = urllib.parse.parse_qs(parsed_tmp.query).get("id", [""])[0]
                name = f"FB 个人号 {pid}" if pid else "FB 个人号"
                log(f"[FB] 未能读取个人主页名称，临时使用：{name}，可在服务端「主页账号」改名")
            handle = ""
            parsed = urllib.parse.urlparse(url)
            path = parsed.path.strip("/")
            if path and "profile.php" not in path and "login" not in path:
                handle = "@" + path.split("/")[0]
            try:
                hint = page.evaluate(
                    """() => {
                      const parts = [];
                      const og = document.querySelector('meta[property="og:description"]');
                      if (og && og.content) parts.push(og.content);
                      const tiles = document.querySelector('[data-pagelet^="ProfileTilesFeed"]');
                      if (tiles) parts.push(tiles.innerText.slice(0, 400));
                      return parts.join(' ').slice(0, 500);
                    }"""
                ) or ""
            except Exception:
                hint = ""
            info = {"url": url, "name": name, "handle": handle, "hint": hint}
            if "login" not in url.lower():
                info.update(_detect_managed_pages(page, url))
            return info
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def download_url(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=600) as resp, dest.open("wb") as fh:
        shutil.copyfileobj(resp, fh)
    return dest


def fetch_detail_meta(drama: str, headed: bool = False, log=print) -> dict:
    """只打开详情页读取剧名/上游/分成/官方链接，不下载任何素材。"""
    from playwright.sync_api import sync_playwright

    if not ensure_chromium(log):
        raise RuntimeError("Playwright Chromium 未就绪，请回客户端点「修复浏览器」后重试")
    with sync_playwright() as p:
        browser = launch_chromium(p, headless=not headed, log=log)
        context = browser.new_context(storage_state=str(STATE_PATH), user_agent=UA)
        context.add_init_script(CHAPTER_HOOK_JS)
        page = context.new_page()
        page.goto(DETAIL_URL.format(id=drama), wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(2000)
        info = page.evaluate(
            """() => {
              const d = window.__detail || {};
              return {title: d.title || '', thread: d.thread_name || '',
                      language: d.language || '', rate: d.cps_subsidy_radio};
            }"""
        ) or {}
        promos = promo_urls_from_text(page.content())
        try:
            copy = page.evaluate(PROMO_COPY_JS) or ""
        except Exception:
            copy = ""
        browser.close()
    return {
        "title": (info.get("title") or "").strip(),
        "upstream": info.get("thread") or "",
        "language": (info.get("language") or "").strip(),
        "share": "" if info.get("rate") in (None, "") else str(info.get("rate")),
        "promo": promos[0] if promos else "",
        "app": promos[1] if len(promos) > 1 else "",
        "copy": copy,
    }


# ---------------------------------------------------------------- GUI
class App:
    # 跨机器迁移遇到临时网络错误时的最大自动重试次数（每次轮询约 10 秒）
    MIGRATION_MAX_RETRY = 6

    def __init__(self, root: tk.Tk, role: str = "publish"):
        global APP_ROLE
        APP_ROLE = role if role in ROLE_LABELS else "publish"
        self.role = APP_ROLE
        self.root = root
        self.cfg = load_config()
        if self.role == "pull":
            self._apply_pull_quiet_defaults()
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self.login_event = threading.Event()
        self.tasks: list = []
        self._speedtest_running = False
        self._last_speed_text = ""
        self._speed_mbps = None  # 最近一次测速的下载带宽（Mbps），用于判断是否需要延长上传等待
        self._log_dedupe: dict[str, tuple[float, int]] = {}  # 重复日志抑制：消息 → (首次时间, 次数)
        self._agent_fail_streak = 0  # 领取任务连续失败次数（用于指数退避）
        self._provision_fail_streak = 0  # 下发账号连续失败次数
        self._agent_enabled = bool(self.cfg.get("workflow_enabled", False))
        self._agent_next_at = 0.0
        self._agent_slots_active = 0
        self._agent_slot_states: dict[int, str] = {}
        self._agent_slot_lock = threading.Lock()
        self._agent_account_next: dict[int, float] = {}
        self._agent_state_lock = threading.Lock()
        self._metrics_next_at = 0.0
        self._metrics_running = False
        self._comments_next_at = 0.0
        self._comments_running = False
        self._page_jobs_next_at = 0.0
        self._page_jobs_running = False
        self._profile_next_at = 0.0
        self._profile_running = False
        self._provision_next_at = 0.0
        self._provision_running = False
        self._deletions_next_at = 0.0
        self._deletions_running = False
        self._migration_running = False
        self._migration_attempts: dict[int, int] = {}
        self._status_sync_error_logged = False
        self._video_download_lock = threading.Lock()
        self._local_db_lock = threading.Lock()
        self._profile_clone_lock = threading.Lock()
        self.policy: dict | None = None
        self._log_lock = threading.Lock()
        self._log_request_lock = threading.Lock()
        self._log_request_ids: set[int] = set()
        self._client_lock = threading.Lock()
        self._client_conflict = ""
        self._pc_info_cache = collect_pc_info()
        self._ensure_instance_id()
        self._log_ui_lines = 0
        self._log_prune_next_at = time.time() + 6 * 3600
        self._auto_login_warned = False
        self._upload_rows: dict[str, dict] = {}
        self._hitlist_running = False
        self._hitlist_login_waiting = False
        self._hitlist_last_sync = 0.0
        self._hitlist_last_result = ""
        self._hitlist_login_prompt_at = 0.0
        LOG_DIR.mkdir(parents=True, exist_ok=True)

        root.title(f"海外短剧分发 · {ROLE_LABELS[self.role]} · v{CLIENT_VERSION}")
        root.geometry("960x680" if self.role == "publish" else "960x720")
        root.minsize(860, 540)
        # 启动后自动最大化（保留上面的 geometry 作为还原窗口大小）
        try:
            if os.name == "nt":
                root.state("zoomed")
            else:
                root.attributes("-zoomed", True)
        except Exception:
            pass

        init_local_db()
        self._build_ui()
        self.log(f"{ROLE_LABELS[self.role]}版本：{CLIENT_VERSION}")
        self.log(f"[环境] 运营目录：{BASE_DIR}")
        self.log(f"[环境] 浏览器目录：{PW_BROWSERS_DIR}")
        pc_label = PC_TYPE_LABELS.get(self._pc_type(), "未设置")
        self.log(f"[本机] 电脑类型：{pc_label} · {self._pc_info_text()}")
        self._drain_log()
        self.refresh_local_info()
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.after(1500, self._check_update)
        root.after(30 * 60 * 1000, self._update_loop)
        try:
            self._migrate_browser_envs_startup()
        except Exception as exc:
            self.log(f"[环境] 启动迁移异常：{exc}")
        if self.role == "publish":
            root.after(6000, self._auto_speedtest)
            self._load_policy_cache()
            self.root.after(1200, self._refresh_policy_async)
            threading.Thread(target=self._policy_loop, daemon=True).start()
            threading.Thread(target=self._report_loop, daemon=True).start()
            threading.Thread(target=self._agent_loop, daemon=True).start()
        if self.role == "pull":
            threading.Thread(target=self._auto_select_loop, daemon=True).start()
            threading.Thread(target=self._hitlist_loop, daemon=True).start()
            threading.Thread(target=self._local_import_loop, daemon=True).start()
            # 选剧程序也定期上报状态，后台「运行日志」按需拉取日志时才能收到请求
            threading.Thread(target=self._report_loop, daemon=True).start()
        # 两种角色都同步服务端账号状态（停用/待人工处理等），保证「FB 主页」列表显示准确
        threading.Thread(target=self._status_sync_loop, daemon=True).start()
        # 跨机器一键迁移：后台轮询源机导出 / 目标机导入 / 完成后清理
        threading.Thread(target=self._migrations_loop, daemon=True).start()

    def _apply_pull_quiet_defaults(self) -> None:
        """选剧程序默认只做更新链接：旧版本配置若未迁移到本默认，则关闭自动选剧与爆款自动拉取。"""
        try:
            rev = int(self.cfg.get("pull_quiet_defaults_rev") or 0)
        except Exception:
            rev = 0
        if rev >= 57:
            return
        self.cfg["auto_select_enabled"] = False
        self.cfg["auto_hitlist_enabled"] = False
        self.cfg["pull_quiet_defaults_rev"] = 57
        try:
            save_config(self.cfg)
        except Exception:
            pass

    def _migrations_loop(self) -> None:
        time.sleep(8)
        while True:
            try:
                self._migration_tick()
            except Exception as exc:
                try:
                    self.log(f"[迁移] 后台轮询异常：{exc}")
                except Exception:
                    pass
            time.sleep(10)

    def _migration_transient_error(self, exc: Exception) -> bool:
        """判断迁移异常是否属于可自动重试的临时网络故障。"""
        if isinstance(exc, urllib.error.HTTPError):
            return exc.code in (408, 425, 429, 500, 502, 503, 504)
        return isinstance(
            exc, (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError)
        )

    def _migration_tick(self) -> None:
        """轮询并执行跨机器迁移任务：源机导出 Cookie 包，目标机导入，完成后源机清理旧环境。"""
        cfg = load_config()
        if not str(cfg.get("client_token") or "").strip():
            return
        if getattr(self, "_migration_running", False) or self.busy:
            return
        if self.role == "publish" and self._agent_active_slots() > 0:
            return
        token = self._client_token()
        try:
            res = self._api_request("GET", "/api/agent/migrations", token=token, timeout=15)
        except Exception:
            return
        tasks = res.get("tasks") if isinstance(res, dict) else None
        if not isinstance(tasks, list) or not tasks:
            return
        task = None
        for role in ("source", "target", "cleanup"):
            task = next((t for t in tasks if isinstance(t, dict) and t.get("role") == role), None)
            if task:
                break
        if not task:
            return
        mid = int(task.get("id") or 0)
        role = str(task.get("role") or "")
        self._migration_running = True
        self.busy = True
        try:
            if role == "source":
                self._migration_export_task(task)
            elif role == "target":
                self._migration_import_task(task)
            else:
                self._migration_cleanup_task(task)
        except Exception as exc:
            msg = str(exc)[:400]
            # 网络抖动、边缘 5xx、超时不应直接判迁移失败：账号会一直被暂停
            if self._migration_transient_error(exc):
                attempts = int(self._migration_attempts.get(mid, 0)) + 1
                self._migration_attempts[mid] = attempts
                if attempts < self.MIGRATION_MAX_RETRY:
                    self.log(
                        f"[迁移] 任务 #{mid}（{role}）遇到临时网络错误：{msg}；"
                        f"第 {attempts}/{self.MIGRATION_MAX_RETRY} 次，稍后自动重试"
                    )
                    return
                msg = f"连续 {attempts} 次网络错误未恢复：{msg}"
            self._migration_attempts.pop(mid, None)
            self.log(f"[迁移] 任务 #{mid}（{role}）失败：{msg}")
            try:
                self._api_request(
                    "POST",
                    f"/api/agent/migrations/{mid}/fail",
                    {"error": msg},
                    token=self._client_token(),
                    timeout=15,
                )
            except Exception:
                pass
        else:
            self._migration_attempts.pop(mid, None)
        finally:
            self._migration_running = False
            self.busy = False

    def _migration_export_task(self, task: dict) -> None:
        from playwright.sync_api import sync_playwright

        mid = int(task.get("id") or 0)
        accounts = task.get("accounts") or []
        if not accounts:
            raise RuntimeError("迁移任务没有账号")
        local_rows = list_accounts_local()
        packed: list[dict] = []
        self.log(
            f"[迁移] 任务 #{mid}：开始从本机导出 {len(accounts)} 个账号环境 "
            f"→ {task.get('target_machine') or ''}"
        )
        with sync_playwright() as p:
            for item in accounts:
                if not isinstance(item, dict):
                    continue
                sid = int(item.get("server_account_id") or item.get("account_id") or 0)
                env_id = str(item.get("env_id") or "").strip()
                local = next(
                    (a for a in local_rows if int(a.get("server_account_id") or 0) == sid),
                    None,
                )
                if local is None:
                    raise RuntimeError(f"本机未找到服务端账号 #{sid} 的本地记录")
                env_dir = account_profile_path(_hydrate_account(local))
                if not env_dir.exists():
                    raise RuntimeError(f"账号 #{sid} 本地环境目录不存在：{env_dir.name}")
                ctx = launch_fb_context(p, env_dir, _hydrate_account(local), headless=True)
                try:
                    cookies = ctx.cookies()
                finally:
                    ctx.close()
                fb_cookies = [
                    c for c in cookies
                    if isinstance(c, dict)
                    and ("facebook.com" in str(c.get("domain") or "")
                         or "fb.com" in str(c.get("domain") or ""))
                ]
                if not fb_cookies:
                    raise RuntimeError(
                        f"账号 #{sid} 环境里没有检测到 Facebook 登录 Cookie，请先在本机重新登录"
                    )
                packed.append(
                    {
                        "server_account_id": sid,
                        "env_id": env_id or env_dir.name,
                        "cookies": cookies,
                    }
                )
        if not packed:
            raise RuntimeError("没有可导出的账号环境")
        res = self._api_request(
            "POST",
            f"/api/agent/migrations/{mid}/package",
            {"accounts": packed},
            token=self._client_token(),
            timeout=30,
        )
        if not res.get("ok"):
            raise RuntimeError(str(res.get("error") or "上传迁移包失败"))
        self.log(
            f"[迁移] 任务 #{mid}：源机导出完成，已上传 {len(packed)} 个账号登录态；"
            f"等待目标机器 {task.get('target_machine') or ''} 导入"
        )

    def _migration_import_task(self, task: dict) -> None:
        from playwright.sync_api import sync_playwright

        mid = int(task.get("id") or 0)
        res = self._api_request(
            "GET", f"/api/agent/migrations/{mid}/package", token=self._client_token(), timeout=30
        )
        accounts = res.get("accounts") or []
        if not isinstance(accounts, list) or not accounts:
            raise RuntimeError("迁移包为空")
        self.log(
            f"[迁移] 任务 #{mid}：开始从 {res.get('source_machine') or task.get('source_machine') or ''} "
            f"导入 {len(accounts)} 个账号环境"
        )
        created: list[dict] = []
        BROWSER_ENVS_DIR.mkdir(parents=True, exist_ok=True)
        backup_root = BASE_DIR / ".state" / "browser_envs_replaced"
        try:
            with sync_playwright() as p:
                for item in accounts:
                    if not isinstance(item, dict):
                        continue
                    sid = int(item.get("server_account_id") or 0)
                    env_id = str(item.get("env_id") or "").strip()
                    cookies = item.get("cookies") or []
                    acct_meta = item.get("account") if isinstance(item.get("account"), dict) else {}
                    env_meta = item.get("env") if isinstance(item.get("env"), dict) else {}
                    if not sid or not env_id or not env_meta.get("env_id"):
                        raise RuntimeError(f"迁移包账号信息不完整 #{sid}")
                    platform = str(acct_meta.get("platform") or item.get("platform") or "facebook")
                    name = str(acct_meta.get("name") or item.get("name") or f"迁移账号#{sid}")
                    handle = str(acct_meta.get("handle") or item.get("handle") or "")
                    page_url = str(acct_meta.get("page_url") or item.get("page_url") or "")
                    external_id = str(acct_meta.get("external_id") or item.get("external_id") or "")
                    local_row = next(
                        (a for a in list_accounts_local()
                         if int(a.get("server_account_id") or 0) == sid),
                        None,
                    )
                    if local_row is not None:
                        local_id = int(local_row.get("id") or 0)
                        conn = local_db()
                        try:
                            conn.execute(
                                "UPDATE accounts SET platform=?, name=?, handle=?, page_url=?," +
                                " external_id=?, status='active' WHERE id=?",
                                (platform, name, handle, page_url, external_id, local_id),
                            )
                            conn.commit()
                        finally:
                            conn.close()
                        created_local = False
                    else:
                        up = upsert_account_local(
                            platform, name, page_url, handle, external_id
                        )
                        local_id = int(up.get("id") or 0)
                        created_local = True
                    env_dir = BROWSER_ENVS_DIR / env_id
                    backup_path = ""
                    if env_dir.exists() and any(env_dir.iterdir()):
                        backup_root.mkdir(parents=True, exist_ok=True)
                        backup_path = str(backup_root / f"{env_id}_{int(time.time())}")
                        shutil.move(str(env_dir), backup_path)
                    env_dir.mkdir(parents=True, exist_ok=True)
                    write_env_meta(env_dir, env_meta)
                    _save_local_account_env(
                        local_id,
                        env_meta,
                        server_account_id=sid,
                        profile_dir=_profile_dir_value(env_dir),
                    )
                    created.append(
                        {
                            "local_id": local_id,
                            "created_local": created_local,
                            "env_dir": str(env_dir),
                            "backup_path": backup_path,
                        }
                    )
                    acct = _hydrate_account(_load_local_account(local_id))
                    ctx = launch_fb_context(p, env_dir, acct, headless=True)
                    try:
                        if cookies:
                            try:
                                ctx.add_cookies(cookies)
                            except Exception:
                                slim = []
                                for c in cookies:
                                    if not isinstance(c, dict):
                                        continue
                                    one = {
                                        k: c.get(k)
                                        for k in (
                                            "name", "value", "domain", "path",
                                            "expires", "httpOnly", "secure", "sameSite",
                                        )
                                        if c.get(k) is not None
                                    }
                                    if one.get("name") and "value" in one and one.get("domain"):
                                        slim.append(one)
                                if slim:
                                    ctx.add_cookies(slim)
                        jar = ctx.cookies("https://www.facebook.com")
                        if not jar:
                            raise RuntimeError(f"账号 #{sid} 登录 Cookie 写入后校验为空")
                        # 只校验 Cookie 非空不够：FB 会保留 Cookie 但让会话失效（换机器/换 IP 时最常见），
                        # 这里真实访问一次，确认个人首页可进且主页不是验证页/不可用页
                        vpage = ctx.pages[0] if ctx.pages else ctx.new_page()
                        self.log(f"[迁移] 校验账号 #{sid} {name} 迁移后的登录态…")
                        session_problem = self._fb_verify_migrated_session(
                            vpage, platform, page_url
                        )
                        if session_problem:
                            raise RuntimeError(
                                f"账号 #{sid} {name} 迁移后登录态校验失败：{session_problem}；"
                                "源机数据保留，请在目标机完成登录/验证后重试迁移"
                            )
                        self.log(f"[迁移] 账号 #{sid} {name} 登录态校验通过")
                    finally:
                        ctx.close()
            done = self._api_request(
                "POST",
                f"/api/agent/migrations/{mid}/target-done",
                {},
                token=self._client_token(),
                timeout=20,
            )
            if not done.get("ok"):
                raise RuntimeError(str(done.get("error") or "确认迁移完成失败"))
            self.log(
                f"[迁移] 任务 #{mid}：导入完成，{len(accounts)} 个账号已归属本机 "
                f"{self._machine_name()}"
            )
            try:
                self.ui(self.refresh_all)
            except Exception:
                pass
        except Exception:
            # 目标机导入失败：回滚本次新建的本地环境，源机本地数据仍完整
            for one in reversed(created):
                try:
                    env_dir = Path(one["env_dir"])
                    if env_dir.exists():
                        shutil.rmtree(env_dir, ignore_errors=True)
                    if one.get("backup_path") and Path(one["backup_path"]).exists():
                        shutil.move(one["backup_path"], str(env_dir))
                    if one.get("created_local"):
                        delete_account_local(int(one["local_id"]))
                except Exception:
                    pass
            raise

    def _migration_cleanup_task(self, task: dict) -> None:
        mid = int(task.get("id") or 0)
        accounts = task.get("accounts") or []
        sids = {
            int(item.get("server_account_id") or 0)
            for item in accounts
            if isinstance(item, dict) and int(item.get("server_account_id") or 0) > 0
        }
        if not sids:
            self._api_request(
                "POST", f"/api/agent/migrations/{mid}/source-cleaned", {}, token=self._client_token()
            )
            return
        backup_root = BASE_DIR / ".state" / "browser_envs_migrated"
        removed = 0
        for local in list_accounts_local():
            sid = int(local.get("server_account_id") or 0)
            if sid not in sids:
                continue
            env_dir = account_profile_path(_hydrate_account(local))
            env_id = str(local.get("env_id") or env_dir.name or f"a{local.get('id')}")
            try:
                if env_dir.exists() and env_dir.is_dir():
                    backup_root.mkdir(parents=True, exist_ok=True)
                    target = backup_root / f"{env_id}_{int(time.time())}"
                    shutil.move(str(env_dir), str(target))
            except Exception as exc:
                self.log(f"[迁移] 备份旧环境 {env_id} 失败：{exc}")
            try:
                lock_path = ENV_LOCKS_DIR / f"{env_id}.lock"
                if lock_path.exists():
                    lock_path.unlink()
            except Exception:
                pass
            delete_account_local(int(local.get("id") or 0))
            removed += 1
        res = self._api_request(
            "POST",
            f"/api/agent/migrations/{mid}/source-cleaned",
            {},
            token=self._client_token(),
            timeout=20,
        )
        if not res.get("ok"):
            raise RuntimeError(str(res.get("error") or "确认清理失败"))
        self.log(
            f"[迁移] 任务 #{mid}：旧机已完成清理（{removed} 个账号，环境已备份到 .state/browser_envs_migrated）"
        )
        try:
            self.ui(self.refresh_all)
        except Exception:
            pass

    def _migrate_browser_envs_startup(self) -> None:
        """升级后首次启动：给旧 FB 账号补全局 env_id，冻结旧指纹并把 aN 目录迁移到 browser_envs。"""
        cfg = load_config()
        if not str(cfg.get("client_token") or "").strip():
            return
        accounts = [
            a for a in list_accounts_local()
            if str(a.get("platform") or "") in ("facebook", "facebook_page", "facebook_profile")
            and str(a.get("status") or "") != "ignored"
            and not _is_avatar_url(str(a.get("page_url") or ""))
        ]
        migrated = 0
        failed = 0
        for acct in accounts:
            has_env = bool(str(acct.get("env_id") or "").strip())
            has_dir = account_profile_path(acct).exists() or bool(str(acct.get("profile_dir") or "").strip())
            if not has_env and not has_dir:
                continue
            try:
                env = ensure_account_env(acct, log=self.log)
                if env and (BROWSER_ENVS_DIR / str(env["env_id"])).exists():
                    migrated += 1
                elif not env:
                    failed += 1
            except Exception as exc:
                failed += 1
                self.log(f"[环境] 账号「{acct.get('name') or acct.get('id')}」迁移失败：{exc}")
        if migrated:
            self.log(f"[环境] 启动迁移完成：{migrated} 个账号已使用全局环境编号")
        if failed:
            self.log(f"[环境] 有 {failed} 个账号暂未完成迁移，将在下次启动或使用前重试")

    # ---------- UI
    def _build_ui(self) -> None:
        pad = {"padx": 8, "pady": 4}

        # 配置变量常驻，设置二级窗口只负责展示与绑定；窗口关闭后后台逻辑仍可正常读取
        self.base_url_var = tk.StringVar(value=str(self.cfg.get("base_url") or DEFAULT_BASE))
        self.api_token_var = tk.StringVar(value=str(self.cfg.get("api_token") or ""))
        self.machine_var = tk.StringVar(value=str(self.cfg.get("machine_name") or MACHINE_NAME))
        self.headed_var = tk.BooleanVar(value=False)
        self.auto_update_var = tk.BooleanVar(value=bool(self.cfg.get("auto_update", True)))
        self._settings_win = None
        self._speed_color = "#8b9bb0"
        self.speed_label = None
        self.btn_speedtest = None
        self.btn_fix_browser = None
        if self.role == "publish":
            self.pc_type_var = tk.StringVar(
                value=PC_TYPE_LABELS.get(self._pc_type(), PC_TYPE_LABELS[DEFAULT_PC_TYPE])
            )
            self.pc_info_var = tk.StringVar(value=self._pc_info_text())
            self.auto_ai_label_var = tk.BooleanVar(value=bool(self.cfg.get("auto_ai_label", True)))
            self.speed_var = tk.StringVar(value="FB 网络：未测速")
            self.auto_speed_var = tk.BooleanVar(value=bool(self.cfg.get("auto_speedtest", True)))

        # 主屏只保留一行工具栏；服务器地址、API Token、机器名与运行开关收进「设置」二级窗口
        toolbar = ttk.Frame(self.root)
        toolbar.pack(fill="x", padx=12, pady=(8, 2))
        self.local_info_var = tk.StringVar(value="正在读取本地数据…")
        ttk.Label(toolbar, textvariable=self.local_info_var, foreground="#2f6f4f").pack(side="left", **pad)
        ttk.Button(toolbar, text="刷新", command=self.refresh_all).pack(side="left", **pad)
        ttk.Button(toolbar, text="设置", command=self.open_settings_dialog).pack(
            side="right", padx=(4, 0)
        )
        ttk.Button(toolbar, text="检查更新", command=lambda: self._check_update(True)).pack(
            side="right", **pad
        )

        if self.role == "publish":
            # 测速保留在主屏：网络质量直接影响发布上传，不进设置二级窗口
            speed = ttk.Frame(self.root)
            speed.pack(fill="x", padx=12, pady=(0, 2))
            self.btn_speedtest = ttk.Button(speed, text="测 FB 网络", command=self.start_speedtest)
            self.btn_speedtest.pack(side="left")
            self.speed_label = ttk.Label(
                speed, textvariable=self.speed_var, foreground=self._speed_color
            )
            self.speed_label.pack(side="left", padx=10)
            ttk.Checkbutton(
                speed,
                text=f"自动测速（启动时 / 每 {SPEEDTEST_INTERVAL_MIN} 分钟）",
                variable=self.auto_speed_var,
                command=self._on_auto_speedtest_toggle,
            ).pack(side="left", padx=(6, 0))

        if self.role == "publish":
            # 主屏常驻：运行状态 + 并发槽位占用情况，不用切到「工作流」标签页
            self.agent_status_var = tk.StringVar(value="")
            slots_box = ttk.LabelFrame(self.root, text="运行状态与并发槽位")
            slots_box.pack(fill="x", padx=12, pady=(2, 2))
            ttk.Label(slots_box, textvariable=self.agent_status_var, foreground="#2f6f4f").grid(
                row=0, column=0, columnspan=4, sticky="w", padx=8, pady=(4, 2)
            )
            self.slot_vars: list[tk.StringVar] = []
            self.slot_labels: list[ttk.Label] = []
            for i in range(MAX_AGENT_SLOTS):
                var = tk.StringVar(value="")
                self.slot_vars.append(var)
                lbl = ttk.Label(slots_box, textvariable=var)
                lbl.grid(
                    row=1 + i // 4, column=i % 4, sticky="w", padx=8, pady=1
                )
                self.slot_labels.append(lbl)
            self._refresh_slot_vars()

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=(4, 2))
        self.notebook.bind("<<NotebookTabChanged>>", lambda _e: self._refresh_current_tab())

        # 运行日志放在第一个标签页，打开即可看到当前任务日志
        self._build_logs_tab(pad)
        if self.role == "pull":
            self._build_pull_tab(pad)
            self._build_upload_tab(pad)
            self._refresh_auto_select_label()
        else:
            self._build_video_tab(pad)
            self._build_account_tab(pad)
            self._build_post_tab(pad)
            self._build_agent_tab(pad)

        progress = ttk.Frame(self.root)
        progress.pack(fill="x", padx=12, pady=2)
        self.progress = ttk.Progressbar(progress, mode="indeterminate")
        self.progress.pack(fill="x", side="left", expand=True, padx=(0, 8))
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(progress, textvariable=self.status_var, width=26).pack(side="left")

        self.refresh_videos()
        self.refresh_accounts()
        self.refresh_posts()

    def open_settings_dialog(self) -> None:
        """打开「设置」二级窗口：集中管理服务器、API Token、机器名与运行开关。"""
        win = getattr(self, "_settings_win", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.deiconify()
                    win.lift()
                    win.focus_force()
                    return
            except tk.TclError:
                pass
        win = tk.Toplevel(self.root)
        self._settings_win = win
        win.title(f"设置 · {ROLE_LABELS[self.role]}")
        win.transient(self.root)
        win.protocol("WM_DELETE_WINDOW", self._close_settings_dialog)
        self._settings_save_tip_var = tk.StringVar(value="")

        body = ttk.Frame(win, padding=(14, 10))
        body.pack(fill="both", expand=True)

        server_box = ttk.LabelFrame(body, text="服务器配置")
        server_box.pack(fill="x", pady=(0, 8))
        server_grid = ttk.Frame(server_box, padding=(8, 6))
        server_grid.pack(fill="x")
        server_grid.columnconfigure(1, weight=1)
        ttk.Label(server_grid, text="服务器地址").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(server_grid, textvariable=self.base_url_var, width=46).grid(
            row=0, column=1, sticky="we", padx=(8, 0), pady=3
        )
        ttk.Label(server_grid, text="API Token").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(server_grid, textvariable=self.api_token_var, show="*", width=46).grid(
            row=1, column=1, sticky="we", padx=(8, 0), pady=3
        )
        ttk.Label(server_grid, text="机器名").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Entry(server_grid, textvariable=self.machine_var, width=46).grid(
            row=2, column=1, sticky="we", padx=(8, 0), pady=3
        )
        ttk.Label(
            server_grid,
            text="主 Token 或机器名变化后会自动重新注册本机凭证。",
            foreground="#8b9bb0",
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))

        if self.role == "publish":
            run_box = ttk.LabelFrame(body, text="本机与发布")
            run_box.pack(fill="x", pady=(0, 8))
            run_grid = ttk.Frame(run_box, padding=(8, 6))
            run_grid.pack(fill="x")
            run_grid.columnconfigure(1, weight=1)
            ttk.Label(run_grid, text="电脑类型").grid(row=0, column=0, sticky="w", pady=3)
            ttk.Combobox(
                run_grid, textvariable=self.pc_type_var,
                values=list(PC_TYPE_LABELS.values()), state="readonly", width=12,
            ).grid(row=0, column=1, sticky="w", padx=(8, 0), pady=3)
            ttk.Label(run_grid, text="本机信息").grid(row=1, column=0, sticky="nw", pady=3)
            ttk.Label(
                run_grid, textvariable=self.pc_info_var, foreground="#8b9bb0",
                wraplength=520, justify="left",
            ).grid(row=1, column=1, sticky="w", padx=(8, 0), pady=3)
            ttk.Checkbutton(
                run_grid, text="发布时自动添加 AI 标签", variable=self.auto_ai_label_var,
            ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
            ttk.Label(
                run_grid,
                text="用于 AI 生成短剧，避免未标注导致限流；发布前自动打开 Facebook 的 AI 标签开关",
                foreground="#8b9bb0",
            ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 0))

        browser_box = ttk.LabelFrame(body, text="浏览器与升级")
        browser_box.pack(fill="x", pady=(0, 8))
        browser_row = ttk.Frame(browser_box, padding=(8, 6))
        browser_row.pack(fill="x")
        ttk.Checkbutton(
            browser_row, text="显示浏览器窗口（排查用）", variable=self.headed_var,
        ).pack(side="left")
        ttk.Checkbutton(
            browser_row, text="自动升级", variable=self.auto_update_var,
            command=self._on_auto_update_toggle,
        ).pack(side="left", padx=(16, 0))

        bottom = ttk.Frame(body)
        bottom.pack(fill="x", pady=(4, 0))
        self.btn_fix_browser = ttk.Button(bottom, text="修复浏览器", command=self.start_repair_browser)
        self.btn_fix_browser.pack(side="left")
        ttk.Label(
            bottom, textvariable=self._settings_save_tip_var, foreground="#2f6f4f"
        ).pack(side="left", padx=10)
        ttk.Button(bottom, text="关闭", command=self._close_settings_dialog).pack(side="right")
        ttk.Button(bottom, text="保存设置", command=self.save_settings).pack(
            side="right", padx=(0, 8)
        )

        win.update_idletasks()
        w = max(720, win.winfo_reqwidth())
        h = win.winfo_reqheight()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - w) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - h) // 3)
        # 避免弹窗超出屏幕底部（任务栏/标题栏留白）
        x = max(0, min(x, self.root.winfo_screenwidth() - w - 20))
        y = max(0, min(y, self.root.winfo_screenheight() - h - 80))
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.minsize(680, h)
        win.resizable(False, False)

    def _close_settings_dialog(self) -> None:
        win = getattr(self, "_settings_win", None)
        self._settings_win = None
        self.btn_fix_browser = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass

    @staticmethod
    def _make_tree(parent, specs, height=10):
        wrap = ttk.Frame(parent)
        wrap.pack(fill="both", expand=True, padx=8, pady=6)
        tree = ttk.Treeview(
            wrap, columns=[s[0] for s in specs], show="headings", height=height
        )
        for key, label, width, stretch, anchor in specs:
            tree.heading(key, text=label)
            tree.column(key, width=width, stretch=stretch, anchor=anchor)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return tree

    def _build_pull_tab(self, pad):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="素材拉取")

        dramas = ttk.LabelFrame(tab, text="剧 ID（每行一个）")
        dramas.pack(fill="x", padx=8, pady=(8, 4))
        self.dramas_text = tk.Text(dramas, height=3, font=("Consolas", 10))
        self.dramas_text.pack(fill="x", padx=8, pady=6)
        self.dramas_text.insert("1.0", self.cfg.get("dramas", "462421"))

        auto = ttk.LabelFrame(tab, text="自动选剧（默认关闭，需要时勾选启用；常规只需更新王牌链接）")
        auto.pack(fill="x", padx=8, pady=4)
        auto_row = ttk.Frame(auto)
        auto_row.pack(fill="x", padx=8, pady=(6, 2))
        self.auto_enabled_var = tk.BooleanVar(value=bool(self.cfg.get("auto_select_enabled", False)))
        ttk.Checkbutton(auto_row, text="启用自动选剧", variable=self.auto_enabled_var).pack(
            side="left", padx=(0, 10)
        )
        self.auto_dynamic_var = tk.BooleanVar(
            value=bool(self.cfg.get("auto_select_dynamic", True))
        )
        ttk.Checkbutton(
            auto_row, text="按主页动态配额", variable=self.auto_dynamic_var
        ).pack(side="left", padx=(0, 10))
        ttk.Label(auto_row, text="备用部数").pack(side="left")
        self.auto_daily_var = tk.StringVar(value=str(self.cfg.get("auto_select_daily", 10)))
        ttk.Spinbox(auto_row, from_=1, to=100, width=5, textvariable=self.auto_daily_var).pack(
            side="left", padx=(4, 10)
        )
        ttk.Label(auto_row, text="CPS≥%").pack(side="left")
        self.auto_cps_var = tk.StringVar(value=str(self.cfg.get("auto_select_cps_min", 50)))
        ttk.Entry(auto_row, width=6, textvariable=self.auto_cps_var).pack(side="left", padx=(4, 10))
        ttk.Label(auto_row, text="排除剧场").pack(side="left")
        self.auto_exclude_var = tk.StringVar(
            value=str(self.cfg.get("auto_select_exclude", "DramaBox,GoodShort"))
        )
        ttk.Entry(auto_row, width=22, textvariable=self.auto_exclude_var).pack(side="left", padx=(4, 10))
        ttk.Label(auto_row, text="间隔(分)").pack(side="left")
        self.auto_interval_var = tk.StringVar(
            value=str(self.cfg.get("auto_select_interval_min", 30))
        )
        ttk.Spinbox(auto_row, from_=5, to=1440, width=6, textvariable=self.auto_interval_var).pack(
            side="left", padx=(4, 10)
        )
        ttk.Button(auto_row, text="保存自动设置", command=self.save_auto_select_settings).pack(
            side="left", padx=4
        )
        # 操作按钮单独放一行，避免窗口宽度较窄时被右侧裁掉看不到
        auto_actions = ttk.Frame(auto)
        auto_actions.pack(fill="x", padx=8, pady=(4, 2))
        self.btn_auto_run = ttk.Button(auto_actions, text="立即选剧", command=self.start_auto_select_manual)
        self.btn_auto_run.pack(side="left", padx=(0, 8))
        self.btn_sync_links = ttk.Button(
            auto_actions, text="同步我的王牌链接", command=self.start_sync_my_links
        )
        self.btn_sync_links.pack(side="left", padx=(0, 8))
        self.auto_progress_var = tk.StringVar(value="")
        ttk.Label(auto, textvariable=self.auto_progress_var, foreground="#2f6f4f").pack(
            anchor="w", padx=10, pady=(0, 6)
        )

        hitlist = ttk.LabelFrame(
            tab, text="爆款参考（默认不自动拉取；需要时手动同步即可）"
        )
        hitlist.pack(fill="x", padx=8, pady=4)
        hit_row = ttk.Frame(hitlist)
        hit_row.pack(fill="x", padx=8, pady=(6, 2))
        self.hitlist_enabled_var = tk.BooleanVar(
            value=bool(self.cfg.get("auto_hitlist_enabled", False))
        )
        ttk.Checkbutton(
            hit_row, text="每 30 分钟自动同步", variable=self.hitlist_enabled_var
        ).pack(side="left", padx=(0, 10))
        self.btn_hitlist_sync = ttk.Button(
            hit_row, text="立即同步爆款", command=lambda: self._start_hitlist_sync(True)
        )
        self.btn_hitlist_sync.pack(side="left", padx=4)
        self.btn_hitlist_login = ttk.Button(
            hit_row, text="登录并同步", command=lambda: self._start_hitlist_sync(True, True)
        )
        self.btn_hitlist_login.pack(side="left", padx=4)
        self.hitlist_status_var = tk.StringVar(value="爆款参考：尚未同步")
        ttk.Label(
            hitlist, textvariable=self.hitlist_status_var, foreground="#2f6f4f"
        ).pack(anchor="w", padx=10, pady=(0, 6))
        self._refresh_hitlist_label()

        promo = ttk.LabelFrame(tab, text="推广列表（双击行加入剧 ID；视频库在所有账号间共享）")
        promo.pack(fill="both", expand=True, padx=8, pady=4)

        promo_bar = ttk.Frame(promo)
        promo_bar.pack(fill="x", padx=8, pady=(6, 2))
        ttk.Label(promo_bar, text="剧名关键词").pack(side="left")
        self.keyword_var = tk.StringVar()
        keyword_entry = ttk.Entry(promo_bar, textvariable=self.keyword_var, width=26)
        keyword_entry.pack(side="left", padx=6)
        keyword_entry.bind("<Return>", lambda _e: self.start_list())
        self.btn_list = ttk.Button(promo_bar, text="拉取推广列表", command=self.start_list)
        self.btn_list.pack(side="left", padx=4)
        ttk.Label(promo_bar, text="页码").pack(side="left", padx=(10, 0))
        self.page_var = tk.StringVar(value="1")
        ttk.Spinbox(promo_bar, from_=1, to=999, width=5, textvariable=self.page_var).pack(
            side="left", padx=4
        )
        ttk.Button(promo_bar, text="加入剧 ID 队列", command=self.add_selected_tasks).pack(
            side="left", padx=10
        )
        ttk.Label(promo_bar, text="关键词留空 = 首页列表；翻页会重新拉取").pack(side="left", padx=4)

        self.tree = self._make_tree(promo, [
            ("id", "剧ID", 90, False, "center"),
            ("title", "剧名", 430, True, "w"),
            ("thread", "上游", 120, False, "center"),
            ("language", "语言", 90, False, "center"),
            ("rate", "分成%", 70, False, "center"),
        ], height=8)
        self.tree.bind("<Double-1>", self._on_tree_double)

        bar = ttk.Frame(tab)
        bar.pack(fill="x", padx=8, pady=(2, 8))
        self.btn_login = ttk.Button(bar, text="1. 登录王牌智媒", command=self.start_login)
        self.btn_login.pack(side="left", padx=4)
        self.btn_confirm = ttk.Button(
            bar, text="已登录，保存登录态", command=self.confirm_login, state="disabled"
        )
        self.btn_confirm.pack(side="left", padx=4)
        self.btn_pull = ttk.Button(
            bar, text="2. 拉取素材（1-3集，自动入库）", command=self.start_pull
        )
        self.btn_pull.pack(side="left", padx=4)
        ttk.Label(
            bar,
            text="拉取需先登录王牌智媒；推广链接只对登录账号可见，与 Facebook 账号无关",
            foreground="#8b9bb0",
        ).pack(side="left", padx=8)

    def _build_video_tab(self, pad):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="视频库")
        bar = ttk.Frame(tab)
        bar.pack(fill="x", padx=8, pady=(8, 2))
        self.btn_video_refresh = ttk.Button(bar, text="刷新", command=self.refresh_videos)
        self.btn_video_refresh.pack(side="left", padx=4)
        self.btn_video_del = ttk.Button(
            bar, text="删除选中视频", command=self.delete_selected_videos
        )
        self.btn_video_del.pack(side="left", padx=4)
        self.btn_video_del_ep = ttk.Button(
            bar, text="删除整部剧", command=self.delete_selected_episode
        )
        self.btn_video_del_ep.pack(side="left", padx=4)
        self.btn_video_open = ttk.Button(
            bar, text="打开所在目录", command=self.open_video_folder
        )
        self.btn_video_open.pack(side="left", padx=4)
        ttk.Label(bar, text="视频库共享给所有 Facebook 账号使用", foreground="#8b9bb0").pack(
            side="left", padx=8
        )
        self.video_tree = self._make_tree(tab, [
            ("drama_id", "剧ID", 80, False, "center"),
            ("title", "剧名", 250, True, "w"),
            ("kind", "类型", 60, False, "center"),
            ("name", "文件", 120, False, "w"),
            ("size", "大小", 90, False, "e"),
        ])
        self.video_tree.bind("<Double-1>", lambda _e: self.open_video_folder())

    def _build_account_tab(self, pad):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="FB 主页")
        bar = ttk.Frame(tab)
        bar.pack(fill="x", padx=8, pady=(8, 2))
        self.btn_fb_login = ttk.Button(
            bar, text="FB 登录 / 登记主页", command=self.start_fb_login
        )
        self.btn_fb_login.pack(side="left", padx=4)
        self.btn_fb_relogin = ttk.Button(
            bar, text="重新登录 FB", command=self.start_fb_relogin
        )
        self.btn_fb_relogin.pack(side="left", padx=4)
        self.btn_fb_import = ttk.Button(
            bar, text="批量导入账号", command=self.start_batch_import_accounts
        )
        self.btn_fb_import.pack(side="left", padx=4)
        self.btn_fb_page = ttk.Button(bar, text="创建 FB 主页", command=self.start_create_page)
        self.btn_fb_page.pack(side="left", padx=4)
        self.btn_account_add = ttk.Button(bar, text="新增主页", command=self.start_add_account)
        self.btn_account_add.pack(side="left", padx=(12, 4))
        self.btn_account_del = ttk.Button(
            bar, text="删除选中", command=self.delete_selected_accounts
        )
        self.btn_account_del.pack(side="left", padx=4)
        self.btn_account_check = ttk.Button(
            bar, text="检查状态", command=self.start_check_accounts
        )
        self.btn_account_check.pack(side="left", padx=4)
        self.btn_account_env = ttk.Button(
            bar, text="打开环境目录", command=self.open_account_env
        )
        self.btn_account_env.pack(side="left", padx=4)
        self.btn_account_refresh = ttk.Button(bar, text="刷新", command=self.refresh_accounts_with_server)
        self.btn_account_refresh.pack(side="left", padx=4)
        ttk.Label(
            bar,
            text="选中账号后登录=使用该账号的独立浏览器环境；未选中=新建环境并登记新账号",
            foreground="#8b9bb0",
        ).pack(side="left", padx=8)
        self.account_tree = self._make_tree(tab, [
            ("id", "ID", 44, False, "center"),
            ("name", "名称", 170, True, "w"),
            ("env", "浏览器环境", 110, False, "center"),
            ("platform", "类型", 100, False, "center"),
            ("url", "主页地址", 280, True, "w"),
            ("status", "状态", 96, False, "center"),
            ("checked", "最后检查", 130, False, "center"),
        ])
        self.account_tree.bind("<Double-1>", lambda _e: self.open_selected_account())

    def _build_post_tab(self, pad):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="发布计划")
        bar = ttk.Frame(tab)
        bar.pack(fill="x", padx=8, pady=(8, 2))
        self.btn_post_refresh = ttk.Button(bar, text="刷新", command=self.refresh_posts)
        self.btn_post_refresh.pack(side="left", padx=4)
        self.btn_gen = ttk.Button(bar, text="生成发布队列", command=self.start_generate)
        self.btn_gen.pack(side="left", padx=4)
        self.btn_fb_pub = ttk.Button(
            bar, text="自动发布 Reel（全部待发布）", command=self.start_fb_publish
        )
        self.btn_fb_pub.pack(side="left", padx=4)
        self.btn_post_open = ttk.Button(
            bar, text="打开 Facebook 链接", command=self.open_selected_post
        )
        self.btn_post_open.pack(side="left", padx=4)
        self.btn_post_detail = ttk.Button(
            bar, text="查看详情", command=self.show_post_detail
        )
        self.btn_post_detail.pack(side="left", padx=4)
        ttk.Label(bar, text="双击行查看详情", foreground="#8b9bb0").pack(side="left", padx=8)
        self.post_tree = self._make_tree(tab, [
            ("id", "ID", 44, False, "center"),
            ("drama", "剧ID", 70, False, "center"),
            ("title", "剧名", 170, True, "w"),
            ("ep", "集", 44, False, "center"),
            ("account", "账号", 120, False, "w"),
            ("env", "环境", 90, False, "center"),
            ("material", "素材", 110, False, "w"),
            ("status", "状态", 70, False, "center"),
            ("published", "发布时间", 120, False, "center"),
            ("link", "Facebook 链接", 220, True, "w"),
        ])
        self.post_tree.bind("<Double-1>", lambda _e: self.show_post_detail())

    def _build_agent_tab(self, pad):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="工作流")

        box = ttk.LabelFrame(tab, text="服务端下发任务（云端编排 → 本机自动发布）")
        box.pack(fill="x", padx=8, pady=(8, 4))
        ttk.Label(
            box,
            text="服务器地址、API Token、机器名请点窗口右上角「设置」填写并保存。",
            foreground="#8b9bb0",
        ).pack(anchor="w", padx=8, pady=6)

        bar = ttk.Frame(tab)
        bar.pack(fill="x", padx=8, pady=4)
        self.btn_agent_sync = ttk.Button(
            bar, text="同步账号并绑定本机", command=self.start_agent_sync
        )
        self.btn_agent_sync.pack(side="left", padx=4)
        self.btn_agent_once = ttk.Button(
            bar, text="立即执行一次", command=self.start_agent_once
        )
        self.btn_agent_once.pack(side="left", padx=4)
        self.agent_var = tk.BooleanVar(value=bool(self.cfg.get("workflow_enabled", False)))
        ttk.Checkbutton(
            bar, text="自动执行服务端任务", variable=self.agent_var,
            command=self._on_agent_toggle,
        ).pack(side="left", padx=12)
        ttk.Label(bar, text="并发槽位").pack(side="left", padx=(10, 0))
        self.agent_slots_var = tk.StringVar(value=str(self.cfg.get("agent_slots", 3)))
        self.agent_slots_spin = ttk.Spinbox(
            bar, from_=1, to=MAX_AGENT_SLOTS, width=4, textvariable=self.agent_slots_var
        )
        self.agent_slots_spin.pack(side="left", padx=4)
        self.auto_slots_var = tk.BooleanVar(value=bool(self.cfg.get("auto_slots", True)))
        ttk.Checkbutton(
            bar,
            text="按电脑配置自动（每天一次）",
            variable=self.auto_slots_var,
            command=self._on_auto_slots_toggle,
        ).pack(side="left", padx=4)
        try:
            self.agent_slots_spin.configure(
                state="disabled" if bool(self.auto_slots_var.get()) else "normal"
            )
        except Exception:
            pass
        self.agent_headless_var = tk.BooleanVar(value=bool(self.cfg.get("agent_headless", True)))
        ttk.Checkbutton(bar, text="无头浏览器", variable=self.agent_headless_var).pack(
            side="left", padx=8
        )

        ttk.Label(tab, textvariable=self.agent_status_var, foreground="#2f6f4f").pack(
            anchor="w", padx=12, pady=(2, 4)
        )
        ttk.Label(
            tab,
            text="说明：本机先同步并绑定自己负责的 FB 主页；开启自动执行后，"
                 "按并发槽位在发布时段内并行领取任务并自动发布（勾选「按电脑配置自动」时"
                 f"每天按 CPU/内存/磁盘重新评估，默认手动可 1~{MAX_AGENT_SLOTS}）；"
                 "公共主页各自使用独立浏览器环境，同一主页按策略间隔冷却。",
            foreground="#8b9bb0", wraplength=900, justify="left",
        ).pack(anchor="w", padx=12, pady=(0, 8))
        self._update_agent_status()

    # ---------- 基础
    def _build_logs_tab(self, pad) -> None:
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="运行日志")
        bar = ttk.Frame(tab)
        bar.pack(fill="x", padx=8, pady=6)
        self.log_auto_clear_var = tk.BooleanVar(value=True)
        ttk.Label(bar, text="只显示当前任务日志 · 新任务开始时自动清屏").pack(
            side="left", padx=(0, 12)
        )
        ttk.Button(bar, text="上传最近日志分析", command=self._upload_logs_clicked).pack(
            side="left", padx=4
        )
        ttk.Button(bar, text="立即清屏", command=self._clear_logs_clicked).pack(
            side="left", padx=4
        )
        ttk.Button(bar, text="打开日志目录", command=self._open_log_dir).pack(
            side="left", padx=4
        )
        self.log_status_var = tk.StringVar(value="界面只保留当前运行日志；全量日志已写入本地数据库")
        ttk.Label(bar, textvariable=self.log_status_var, foreground="#8b9bb0").pack(
            side="left", padx=12
        )
        self.log_text = scrolledtext.ScrolledText(
            tab, font=("Consolas", 9), state="disabled", wrap="word", height=12
        )
        self.log_text.pack(fill="both", expand=True, padx=8, pady=(0, 8))

    # ---------- 选剧程序：素材上传
    def _build_upload_tab(self, pad) -> None:
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="上传状态")
        bar = ttk.Frame(tab)
        bar.pack(fill="x", padx=8, pady=6)
        ttk.Button(bar, text="刷新", command=self.refresh_upload_tab).pack(side="left", padx=4)
        ttk.Button(bar, text="上传全部未完成", command=self._upload_all_clicked).pack(
            side="left", padx=4
        )
        ttk.Button(bar, text="重试失败", command=self._retry_failed_clicked).pack(
            side="left", padx=4
        )
        ttk.Button(bar, text="打开素材目录", command=self._open_download_dir).pack(
            side="left", padx=4
        )
        ttk.Button(bar, text="扫描本地自制剧", command=self._scan_local_dramas_clicked).pack(
            side="left", padx=4
        )
        ttk.Button(bar, text="编辑本地剧信息", command=self._edit_local_drama_info).pack(
            side="left", padx=4
        )
        ttk.Button(bar, text="打开自制剧目录", command=self._open_local_drama_dir).pack(
            side="left", padx=4
        )
        cols = ("drama", "file", "size", "status", "error")
        self.upload_tree = ttk.Treeview(tab, columns=cols, show="headings", height=14)
        for col, title, width in (
            ("drama", "剧 ID", 90), ("file", "文件", 180), ("size", "大小", 90),
            ("status", "状态", 80), ("error", "错误", 420),
        ):
            self.upload_tree.heading(col, text=title)
            self.upload_tree.column(col, width=width, anchor="w")
        self.upload_tree.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._scan_upload_files()
        self.refresh_upload_tab()

    def _episode_files_for_upload(self, drama: str) -> list[dict]:
        folder = DOWNLOAD_DIR / drama
        manifest = folder / "manifest.json"
        items: list[dict] = []
        data = {}
        if manifest.is_file():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        for f in data.get("files") or []:
            name = str(f.get("name") or "")
            path = folder / name
            if name and path.is_file():
                items.append({
                    "name": name, "path": path, "kind": f.get("kind") or "",
                    "sort": int(f.get("sort") or 0), "size": path.stat().st_size,
                })
        if not items and folder.is_dir():
            for path in sorted(folder.iterdir()):
                if path.suffix.lower() in IMAGE_EXT + VIDEO_EXT:
                    items.append({
                        "name": path.name, "path": path,
                        "kind": "image" if path.suffix.lower() in IMAGE_EXT else "episode",
                        "sort": 1 if path.suffix.lower() in IMAGE_EXT else 1,
                        "size": path.stat().st_size,
                    })
        return items

    def _episode_upload_meta(self, drama: str) -> dict:
        folder = DOWNLOAD_DIR / drama
        data = {}
        try:
            data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        except Exception:
            data = {}
        promos = data.get("promo_links") or []
        return {
            "title": str(data.get("title") or "").strip(),
            "upstream": str(data.get("upstream") or "").strip(),
            "language": str(data.get("language") or "").strip(),
            "share": data.get("rate"),
            "promo": promos[0] if promos else "",
            "app": promos[1] if len(promos) > 1 else "",
            "copy": str(data.get("promo_copy") or "").strip(),
        }

    def _scan_upload_files(self) -> None:
        if not DOWNLOAD_DIR.is_dir():
            return
        for folder in DOWNLOAD_DIR.iterdir():
            if not folder.is_dir() or not (folder / "manifest.json").is_file():
                continue
            drama = folder.name
            for item in self._episode_files_for_upload(drama):
                key = f"{drama}/{item['name']}"
                self._upload_rows.setdefault(
                    key, {"drama": drama, "file": item["name"], "size": item["size"],
                          "status": "待上传", "error": ""}
                )

    def refresh_upload_tab(self) -> None:
        tree = getattr(self, "upload_tree", None)
        if tree is None:
            return
        tree.delete(*tree.get_children())
        for key in sorted(self._upload_rows):
            r = self._upload_rows[key]
            tree.insert("", "end", iid=key, values=(
                r.get("drama", ""), r.get("file", ""), human_size(int(r.get("size") or 0)),
                r.get("status", ""), r.get("error", ""),
            ))

    def _open_download_dir(self) -> None:
        try:
            DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(DOWNLOAD_DIR))  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("打开素材目录", str(exc))

    def _open_local_drama_dir(self) -> None:
        try:
            root = self._local_drama_root()
            root.mkdir(parents=True, exist_ok=True)
            os.startfile(str(root))  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("打开自制剧目录", str(exc))

    def _asset_exists(self, drama: str, name: str, size: int) -> bool:
        """服务端已有同名且大小一致的对象时返回 True（老服务端无接口则返回 False）。"""
        try:
            res = self._api_request(
                "GET",
                "/api/assets/stat?" + urllib.parse.urlencode({"drama": drama, "name": name}),
                timeout=15,
            )
        except Exception:
            return False
        if not res.get("exists"):
            return False
        try:
            return int(res.get("size") or 0) == size
        except Exception:
            return False

    def _upload_file(self, drama: str, path: Path, kind: str, sort: int,
                     meta: dict, with_meta: bool,
                     upload_name: str | None = None,
                     extra_params: dict | None = None) -> tuple[bool, str]:
        server_name = upload_name or path.name
        size = path.stat().st_size
        if size > 95 * 1024 * 1024:
            return False, "文件超过 95MB，请手动压缩后上传"
        self._last_upload_reused = False
        primary = "1" if (kind == "image" or sort == 1) else "0"
        params = {"drama": drama, "name": server_name, "primary": primary}
        if kind == "episode" and sort > 0:
            params["part"] = str(sort)
        if extra_params:
            for key, val in extra_params.items():
                if val not in (None, ""):
                    params[str(key)] = str(val)
        if with_meta:
            for key in ("title", "upstream", "language", "share", "promo", "app", "copy"):
                if meta.get(key) not in (None, ""):
                    params[key] = str(meta[key])
        base = str(self.cfg.get("base_url") or DEFAULT_BASE).rstrip("/")
        url = base + "/api/assets/upload?" + urllib.parse.urlencode(params)
        content_type = {
            ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
            ".webp": "image/webp", ".mp4": "video/mp4", ".mov": "video/quicktime",
            ".webm": "video/webm",
        }.get(Path(server_name).suffix.lower(), "application/octet-stream")
        # 服务端已有同名同大小文件时只补元数据，不再重复传输（省上行带宽）
        reuse = self._asset_exists(drama, server_name, size)
        data = None if reuse else path.read_bytes()
        last = ""
        for attempt in range(3):
            try:
                token = self._client_token()
            except Exception as exc:
                return False, str(exc)[:160]
            try:
                req_url = url + ("&reuse=1&size=%d" % size if reuse else "")
                req = urllib.request.Request(
                    req_url, data=(b"" if reuse else data), method="POST",
                    headers={"User-Agent": UA, "X-Api-Token": token,
                             "Content-Type": content_type},
                )
                with urllib.request.urlopen(req, timeout=180) as resp:
                    raw = resp.read().decode("utf-8")
                    if not (200 <= resp.status < 300):
                        raise RuntimeError(f"HTTP {resp.status}")
                res = json.loads(raw) if raw.strip() else {}
                if res.get("error"):
                    raise RuntimeError(str(res["error"]))
                self._last_upload_reused = reuse
                return True, ""
            except urllib.error.HTTPError as exc:
                last = f"HTTP {exc.code}"
                if exc.code == 409 and reuse:
                    # 服务端对象缺失或大小不一致，回退为完整上传
                    reuse = False
                    data = path.read_bytes()
                    continue
                if exc.code in (401, 403):
                    self._reset_client_token()
                if attempt < 2:
                    time.sleep((2, 5, 15)[attempt])
            except Exception as exc:
                last = str(exc)[:160]
                if attempt < 2:
                    time.sleep((2, 5, 15)[attempt])
        return False, last

    def _drama_has_local_video(self, drama: str) -> bool:
        """判断本地剧集目录是否存在真实视频文件，防止只有封面的 0 集剧被入库或上传。"""
        folder = DOWNLOAD_DIR / drama
        manifest = folder / "manifest.json"
        if manifest.is_file():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
            except Exception:
                data = {}
            for f in data.get("files") or []:
                name = str(f.get("name") or "")
                if not name:
                    continue
                if f.get("kind") == "episode" or Path(name).suffix.lower() in VIDEO_EXT:
                    path = folder / name
                    try:
                        if path.is_file() and path.stat().st_size > 0:
                            return True
                    except Exception:
                        pass
        if folder.is_dir():
            try:
                for path in folder.iterdir():
                    if path.is_file() and path.suffix.lower() in VIDEO_EXT:
                        try:
                            if path.stat().st_size > 0:
                                return True
                        except Exception:
                            pass
            except Exception:
                pass
        return False

    def _upload_one_episode(self, drama: str, force: bool = False) -> bool:
        items = self._episode_files_for_upload(drama)
        if not items:
            return True
        if not self._drama_has_local_video(drama):
            self.log(f"[{drama}] 跳过上传：本地没有视频文件（只有封面/图片），请重新拉取素材")
            for item in items:
                key = f"{drama}/{item['name']}"
                rec = self._upload_rows.setdefault(
                    key, {"drama": drama, "file": item["name"], "size": item["size"],
                          "status": "失败", "error": ""}
                )
                rec["status"] = "失败"
                rec["error"] = "缺少视频文件，已跳过"
            self.ui(self.refresh_upload_tab)
            return False
        meta = self._episode_upload_meta(drama)
        items.sort(key=lambda x: (0 if x["kind"] == "image" else 1, int(x.get("sort") or 0)))
        cover_path = None
        for it in items:
            if it["kind"] == "image" or Path(it["name"]).suffix.lower() in IMAGE_EXT:
                if cover_path is None or "cover" in it["name"].lower():
                    cover_path = it["path"]
                    if "cover" in it["name"].lower():
                        break
        all_ok = True
        first_uploaded = False
        for item in items:
            key = f"{drama}/{item['name']}"
            rec = self._upload_rows.setdefault(
                key, {"drama": drama, "file": item["name"], "size": item["size"],
                      "status": "待上传", "error": ""}
            )
            if rec.get("status") == "成功" and not force:
                continue
            upload_path = item["path"]
            upload_name = item["name"]
            extra_params: dict = {}
            is_video = item["kind"] == "episode" or Path(item["name"]).suffix.lower() in VIDEO_EXT
            if is_video:
                part = int(item.get("sort") or 0) or 1
                if cover_path and Path(cover_path).is_file():
                    rec["status"] = "合并首帧"
                    rec["error"] = ""
                    self.ui(self.refresh_upload_tab)
                    try:
                        upload_path = self._merge_upload_lead_video(
                            drama, part, Path(item["path"]), Path(cover_path)
                        )
                        upload_name = item["name"]
                        extra_params["lead"] = "1"
                    except Exception as exc:
                        rec["status"] = "失败"
                        rec["error"] = f"首帧合并失败：{str(exc)[:120]}"
                        all_ok = False
                        self.log(f"[{drama}] {item['name']} 首帧合并失败：{exc}")
                        self.ui(self.refresh_upload_tab)
                        continue
                else:
                    self.log(f"[{drama}] {item['name']} 缺少封面，跳过首帧合并（该剧不会排期发布）")
            rec["status"] = "上传中"
            rec["error"] = ""
            self.ui(self.refresh_upload_tab)
            try:
                ok, err = self._upload_file(
                    drama, upload_path, item["kind"], int(item.get("sort") or 0),
                    meta, with_meta=not first_uploaded,
                    upload_name=upload_name, extra_params=extra_params,
                )
            except Exception as exc:
                ok, err = False, str(exc)[:160]
            rec["status"] = "成功" if ok else "失败"
            rec["error"] = "" if ok else err
            if ok:
                first_uploaded = True
                upload_size = upload_path.stat().st_size if upload_path.is_file() else item["size"]
                rec["size"] = upload_size
                if getattr(self, "_last_upload_reused", False):
                    self.log(f"[{drama}] 服务端已有 {item['name']}，跳过重复上传")
                else:
                    self.log(f"[{drama}] 已上传 {item['name']}（{human_size(upload_size)}）")
            else:
                all_ok = False
                self.log(f"[{drama}] 上传失败 {item['name']}：{err}")
            self.ui(self.refresh_upload_tab)
        return all_ok

    def _upload_all_clicked(self) -> None:
        if self.busy:
            return
        for item in self._upload_rows.values():
            if item.get("status") != "成功":
                item["status"] = "待上传"
                item["error"] = ""
        self._run("上传全部素材", self._upload_all_worker)

    def _upload_all_worker(self) -> None:
        dramas = sorted({r.get("drama") for r in self._upload_rows.values() if r.get("status") != "成功"})
        for drama in dramas:
            self.set_status(f"上传 {drama}")
            try:
                self._upload_one_episode(drama, force=True)
            except Exception as exc:
                self.log(f"[{drama}] 上传异常：{exc}")
        self.log("[上传] 全部任务处理完成")
        self.ui(self.refresh_upload_tab)

    def _retry_failed_clicked(self) -> None:
        if self.busy:
            return
        failed = sorted({r.get("drama") for r in self._upload_rows.values() if r.get("status") == "失败"})
        if not failed:
            messagebox.showinfo("重试失败", "当前没有失败的上传任务。")
            return

        def task():
            for drama in failed:
                self._upload_one_episode(drama, force=True)
            self.ui(self.refresh_upload_tab)

        self._run("重试上传", task)

    # ---------- 本地自制剧目录导入（监控 local_dramas，有内容就入库并上传）
    def _local_drama_root(self) -> Path:
        raw = str(load_config().get("local_drama_dir") or "").strip()
        return Path(raw) if raw else LOCAL_DRAMA_DIR

    @staticmethod
    def _load_local_import_state() -> dict:
        try:
            data = json.loads(LOCAL_IMPORT_STATE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _save_local_import_state(state: dict) -> None:
        try:
            LOCAL_IMPORT_STATE.parent.mkdir(parents=True, exist_ok=True)
            tmp = LOCAL_IMPORT_STATE.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(LOCAL_IMPORT_STATE)
        except Exception:
            pass

    @staticmethod
    def _local_drama_fingerprint(folder: Path, videos: list) -> str:
        parts = []
        for path in videos:
            try:
                st = path.stat()
                parts.append(f"{path.name}:{st.st_size}:{int(st.st_mtime)}")
            except Exception:
                parts.append(f"{path.name}:0:0")
        for extra in ("cover.jpg", "cover.png", "cover.webp", "info.json"):
            path = folder / extra
            if path.is_file():
                try:
                    st = path.stat()
                    parts.append(f"{extra}:{st.st_size}:{int(st.st_mtime)}")
                except Exception:
                    pass
        return "|".join(parts)

    @staticmethod
    def _link_or_copy(src: Path, dst: Path) -> None:
        """同盘优先硬链接避免复制大文件；跨盘或失败时回退为复制。"""
        try:
            if dst.exists() and dst.stat().st_size == src.stat().st_size:
                return
        except Exception:
            pass
        try:
            dst.unlink(missing_ok=True)
        except Exception:
            pass
        try:
            os.link(src, dst)
            return
        except Exception:
            pass
        shutil.copy2(src, dst)

    def _scan_local_dramas(self, manual: bool = False) -> int:
        """扫描本地自制剧目录：校验命名 → 同步到下载库并生成 manifest → 上传入库。"""
        root = self._local_drama_root()
        try:
            root.mkdir(parents=True, exist_ok=True)
        except Exception:
            return 0
        if not root.is_dir():
            return 0
        state = self._load_local_import_state()
        imported = 0
        try:
            folders = sorted([p for p in root.iterdir() if p.is_dir()])
        except Exception:
            return 0
        for folder in folders:
            drama = folder.name.strip()
            if not drama or drama.startswith("."):
                continue
            if "/" in drama or "\\" in drama or ".." in drama:
                self.log(f"[本地剧] 目录名非法，已跳过：{folder.name}")
                continue
            try:
                entries = [p for p in folder.iterdir() if p.is_file()]
            except Exception:
                continue
            videos = [p for p in entries if p.suffix.lower() in VIDEO_EXT]
            if not videos:
                continue
            bad = [p.name for p in videos if not LOCAL_DRAMA_VIDEO_RE.match(p.name)]
            if bad:
                self.log(
                    f"[本地剧] {drama} 有视频命名不合规，已跳过：{', '.join(sorted(bad)[:4])}"
                    f"（必须命名为 ep01.mp4 / ep02.mp4 …）"
                )
                continue
            numbered = []
            for path in videos:
                m = LOCAL_DRAMA_VIDEO_RE.match(path.name)
                if m:
                    numbered.append((int(m.group(1)), path))
            numbered.sort(key=lambda x: x[0])
            if not numbered:
                continue
            oversize = [p.name for _, p in numbered if p.stat().st_size > 95 * 1024 * 1024]
            if oversize:
                self.log(f"[本地剧] {drama} 有文件超过 95MB，已跳过：{', '.join(oversize[:3])}")
                continue
            sig = self._local_drama_fingerprint(folder, [p for _, p in numbered])
            rec = state.get(drama) if isinstance(state.get(drama), dict) else {}
            if rec.get("sig") == sig and rec.get("status") == "done" and not manual:
                continue

            info = {}
            info_path = folder / "info.json"
            if info_path.is_file():
                try:
                    loaded = json.loads(info_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        info = loaded
                except Exception as exc:
                    self.log(f"[本地剧] {drama} info.json 解析失败：{exc}")
            title = str(info.get("title") or "").strip() or drama
            if not info and rec.get("status") != "done":
                self.log(
                    f"[本地剧] {drama} 没有 info.json，将用目录名作为标题；"
                    "建议在上传页点「编辑本地剧信息」补全语言等信息"
                )
            upstream = str(info.get("upstream") or "").strip() or "自制"
            language = str(info.get("language") or "").strip()
            series = str(info.get("series") or "").strip()
            copy = str(info.get("copy") or "").strip()
            promo = str(info.get("promo") or "").strip()
            app = str(info.get("app") or "").strip()
            try:
                share = float(info.get("share")) if info.get("share") not in (None, "") else None
            except Exception:
                share = None

            target = DOWNLOAD_DIR / drama
            try:
                target.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                self.log(f"[本地剧] 无法创建下载库目录 {target}：{exc}")
                continue
            cover = None
            for name in ("cover.jpg", "cover.jpeg", "cover.png", "cover.webp"):
                cand = folder / name
                if cand.is_file():
                    cover = cand
                    break
            files = []
            try:
                if cover is not None:
                    dst = target / cover.name
                    self._link_or_copy(cover, dst)
                    files.append({
                        "name": cover.name, "kind": "image", "sort": 1,
                        "size": dst.stat().st_size,
                    })
                for idx, (_, path) in enumerate(numbered, start=1):
                    dst = target / path.name
                    self._link_or_copy(path, dst)
                    files.append({
                        "name": path.name, "kind": "episode", "sort": idx,
                        "size": dst.stat().st_size,
                    })
            except Exception as exc:
                self.log(f"[本地剧] {drama} 同步到下载库失败：{exc}")
                continue

            manifest = {
                "drama_id": drama,
                "title": title,
                "upstream": upstream,
                "language": language,
                "series": series,
                "rate": share,
                "promo_links": [x for x in (promo, app) if x],
                "promo_copy": copy,
                "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "source": "local_dir",
                "episodes": [f for f in files if f["kind"] == "episode"],
                "files": files,
                "failed": [],
            }
            try:
                (target / "manifest.json").write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except Exception as exc:
                self.log(f"[本地剧] {drama} 写入 manifest 失败：{exc}")
                continue

            self.log(
                f"[本地剧] 发现《{title}》{len(numbered)} 集"
                f"{'（含封面）' if cover is not None else ''}，开始上传入库…"
            )
            self._scan_upload_files()
            ok = False
            try:
                ok = self._upload_one_episode(drama, force=True)
            except Exception as exc:
                self.log(f"[本地剧] {drama} 上传异常：{exc}")
            state[drama] = {
                "sig": sig,
                "status": "done" if ok else "failed",
                "title": title,
                "episodes": len(numbered),
                "updated_at": now_text(),
            }
            self._save_local_import_state(state)
            if ok:
                imported += 1
                self.log(f"[本地剧] 《{title}》已上传入库，等待服务端排期")
            else:
                self.log(f"[本地剧] 《{title}》上传失败，下轮自动重试")
        if imported or manual:
            self.ui(self.refresh_upload_tab)
        return imported

    def _scan_local_dramas_clicked(self) -> None:
        if self.busy:
            return

        def task():
            self.set_status("扫描本地自制剧…")
            count = self._scan_local_dramas(manual=True)
            self.log(f"[本地剧] 扫描完成：本次入库 {count} 部")

        self._run("扫描本地自制剧", task)

    def _edit_local_drama_info(self) -> None:
        """可视化编辑某部本地自制剧的 info.json，避免运营手写 JSON。"""
        from tkinter import simpledialog

        root_dir = self._local_drama_root()
        try:
            root_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            messagebox.showerror("本地剧信息", f"无法创建目录：{exc}")
            return

        win = tk.Toplevel(self.root)
        win.title("本地剧信息 · 生成 info.json")
        win.transient(self.root)
        win.geometry("640x600")
        win.resizable(False, True)

        dir_var = tk.StringVar()
        title_var = tk.StringVar()
        lang_var = tk.StringVar()
        series_var = tk.StringVar()
        share_var = tk.StringVar()
        promo_var = tk.StringVar()
        app_var = tk.StringVar()

        def drama_dirs() -> list:
            try:
                names = [p.name for p in root_dir.iterdir() if p.is_dir()]
            except Exception:
                names = []
            return sorted(n for n in names if not n.startswith("."))

        def resolve_dir() -> Path | None:
            raw = dir_var.get().strip().strip('"')
            if not raw:
                messagebox.showwarning("本地剧信息", "请先选择或填写剧目录。", parent=win)
                return None
            path = Path(raw)
            if not path.is_absolute():
                path = root_dir / raw
            return path

        def apply_data(data: dict) -> None:
            title_var.set(str(data.get("title") or ""))
            lang_var.set(_normalize_drama_language(str(data.get("language") or "")) or
                         str(data.get("language") or ""))
            series_var.set(str(data.get("series") or ""))
            share_var.set("" if data.get("share") in (None, "") else str(data.get("share")))
            promo_var.set(str(data.get("promo") or ""))
            app_var.set(str(data.get("app") or ""))
            copy_text.delete("1.0", "end")
            if data.get("copy"):
                copy_text.insert("1.0", str(data.get("copy")))

        def load_info(quiet: bool = False) -> None:
            path = resolve_dir()
            if path is None:
                return
            if not path.is_dir():
                if not quiet:
                    messagebox.showwarning("本地剧信息", f"目录不存在：{path}", parent=win)
                return
            data = {}
            info_path = path / "info.json"
            if info_path.is_file():
                try:
                    loaded = json.loads(info_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        data = loaded
                except Exception as exc:
                    messagebox.showerror("本地剧信息", f"info.json 解析失败：{exc}", parent=win)
                    return
            apply_data(data)
            if not title_var.get().strip():
                title_var.set(path.name)
            if not quiet:
                self.log(f"[本地剧] 已读取 {info_path}")

        def new_drama_dir() -> None:
            name = simpledialog.askstring(
                "新建剧目录", "目录名（建议英文/数字，例如 velvet_hills）：", parent=win
            )
            if not name:
                return
            name = name.strip()
            if not name or "/" in name or "\\" in name or ".." in name:
                messagebox.showwarning("新建剧目录", "目录名不合法。", parent=win)
                return
            target = root_dir / name
            try:
                target.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                messagebox.showerror("新建剧目录", f"创建失败：{exc}", parent=win)
                return
            dir_box["values"] = drama_dirs()
            dir_var.set(name)
            title_var.set(name)
            lang_var.set("")
            self.log(f"[本地剧] 已创建目录 {target}，请放入 ep01.mp4 / ep02.mp4 …")

        def browse_dir() -> None:
            path = filedialog.askdirectory(initialdir=str(root_dir), title="选择剧目录")
            if not path:
                return
            dir_box["values"] = drama_dirs()
            dir_var.set(path)

        def save_info() -> None:
            path = resolve_dir()
            if path is None:
                return
            try:
                path.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                messagebox.showerror("本地剧信息", f"目录不可用：{exc}", parent=win)
                return
            info_path = path / "info.json"
            data: dict = {}
            if info_path.is_file():
                try:
                    loaded = json.loads(info_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        data = loaded
                except Exception:
                    data = {}
            fields = {
                "title": title_var.get().strip(),
                "language": _normalize_drama_language(lang_var.get().strip()) or lang_var.get().strip(),
                "series": series_var.get().strip(),
                "promo": promo_var.get().strip(),
                "app": app_var.get().strip(),
                "copy": copy_text.get("1.0", "end").strip(),
            }
            for key, value in fields.items():
                if value:
                    data[key] = value
                else:
                    data.pop(key, None)
            raw_share = share_var.get().strip()
            if raw_share:
                try:
                    data["share"] = float(raw_share)
                except Exception:
                    data["share"] = raw_share
            else:
                data.pop("share", None)
            try:
                info_path.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except Exception as exc:
                messagebox.showerror("本地剧信息", f"写入失败：{exc}", parent=win)
                return
            self.log(f"[本地剧] 已保存剧信息：{info_path}")
            messagebox.showinfo(
                "本地剧信息",
                f"已保存到：\n{info_path}\n\n程序会在 5 分钟内自动扫描入库，"
                "也可以回上传页点「扫描本地自制剧」立即执行。",
                parent=win,
            )

        box = ttk.Frame(win, padding=10)
        box.pack(fill="both", expand=True)

        row1 = ttk.Frame(box)
        row1.pack(fill="x", pady=4)
        ttk.Label(row1, text="剧目录", width=8).pack(side="left")
        dir_box = ttk.Combobox(row1, textvariable=dir_var, values=drama_dirs(), width=34)
        dir_box.pack(side="left", padx=4)
        dir_box.bind("<<ComboboxSelected>>", lambda _e: load_info(quiet=True))
        ttk.Button(row1, text="浏览…", command=browse_dir).pack(side="left", padx=2)
        ttk.Button(row1, text="新建…", command=new_drama_dir).pack(side="left", padx=2)

        form = ttk.Frame(box)
        form.pack(fill="x", pady=4)
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="标题", width=8).grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=title_var).grid(row=0, column=1, sticky="we", pady=3)
        ttk.Label(form, text="语言", width=8).grid(row=1, column=0, sticky="w", pady=3)
        ttk.Combobox(
            form, textvariable=lang_var, values=("",) + LOCAL_DRAMA_LANGUAGES, width=18
        ).grid(row=1, column=1, sticky="w", pady=3)
        ttk.Label(form, text="系列", width=8).grid(row=2, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=series_var).grid(row=2, column=1, sticky="we", pady=3)
        ttk.Label(form, text="分成%", width=8).grid(row=3, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=share_var, width=12).grid(row=3, column=1, sticky="w", pady=3)
        ttk.Label(form, text="推广链接", width=8).grid(row=4, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=promo_var).grid(row=4, column=1, sticky="we", pady=3)
        ttk.Label(form, text="APP 链接", width=8).grid(row=5, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=app_var).grid(row=5, column=1, sticky="we", pady=3)

        ttk.Label(box, text="简介 / 文案").pack(anchor="w", pady=(8, 2))
        copy_text = tk.Text(box, height=8, wrap="word")
        copy_text.pack(fill="both", expand=True)

        ttk.Label(
            box,
            text="提示：语言留空则由标题自动判断；视频必须命名为 ep01.mp4、ep02.mp4…，单文件 ≤95MB。",
            foreground="#666666",
        ).pack(anchor="w", pady=(6, 2))

        btns = ttk.Frame(box)
        btns.pack(fill="x", pady=(8, 0))
        ttk.Button(btns, text="读取已有 info.json", command=load_info).pack(side="left", padx=4)
        ttk.Button(btns, text="保存并生成 info.json", command=save_info).pack(side="left", padx=4)
        ttk.Button(btns, text="关闭", command=win.destroy).pack(side="right", padx=4)

        if drama_dirs():
            dir_var.set(drama_dirs()[0])
            load_info(quiet=True)

    def _local_import_loop(self) -> None:
        """选剧程序每 5 分钟扫描一次自制剧目录，有新内容自动上传入库。"""
        time.sleep(20)
        while True:
            try:
                if bool(self.cfg.get("local_drama_enabled", True)) and not self.busy:
                    self._scan_local_dramas()
            except Exception as exc:
                self.log(f"[本地剧] 扫描异常：{exc}")
            try:
                interval = int(float(self.cfg.get("local_drama_interval_min") or 5))
            except Exception:
                interval = 5
            time.sleep(max(1, interval) * 60)

    def log(self, msg: str) -> None:
        """写界面队列 + 本地日志文件 + 本地数据库（全量详细；平时不上传服务端）。"""
        global APP_LOG
        if getattr(APP_LOG, "__self__", None) is not self:
            APP_LOG = self.log
        ts = now_text()
        line = f"{ts} {msg}"
        self.q.put(line)
        machine = MACHINE_NAME
        try:
            var = getattr(self, "machine_var", None)
            if var is not None:
                machine = (str(var.get()) or MACHINE_NAME).strip() or MACHINE_NAME
        except Exception:
            machine = MACHINE_NAME
        level = self._log_level(msg)
        if time.time() >= getattr(self, "_log_prune_next_at", 0.0):
            self._log_prune_next_at = time.time() + 6 * 3600
            prune_local_logs()
        try:
            conn = local_db()
            try:
                conn.execute(
                    "INSERT INTO local_logs(ts,role,machine,level,msg,created_at) VALUES(?,?,?,?,?,?)",
                    (ts, self.role, machine, level, msg, ts),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            pass
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            day = time.strftime("%Y-%m-%d")
            path = LOG_DIR / f"{machine}-{self.role}-{day}.log"
            with self._log_lock:
                if path.exists() and path.stat().st_size > LOG_FILE_MAX_BYTES:
                    try:
                        path.replace(path.with_suffix(".log.1"))
                    except OSError:
                        pass
                with path.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
        except Exception:
            pass

    def _drain_log(self) -> None:
        try:
            while True:
                item = self.q.get_nowait()
                if isinstance(item, tuple) and item and item[0] == "__clear__":
                    # 新任务开始：清空界面只保留当前任务日志（本地数据库日志不受影响）
                    self.log_text.configure(state="normal")
                    self.log_text.delete("1.0", "end")
                    self.log_text.configure(state="disabled")
                    self._log_ui_lines = 0
                    continue
                self.log_text.configure(state="normal")
                self.log_text.insert("end", item + "\n")
                self.log_text.see("end")
                self.log_text.configure(state="disabled")
                self._log_ui_lines += 1
            if self._log_ui_lines > LOG_UI_MAX_LINES and self.log_auto_clear_var.get():
                self._auto_clear_logs()
        except queue.Empty:
            pass
        self.root.after(120, self._drain_log)

    def _begin_task_log(self, label: str = "") -> None:
        """新任务产生日志前清屏，界面只显示当前运行任务的日志。"""
        self.q.put(("__clear__", label))

    def _log_level(self, msg: str) -> str:
        if any(k in msg for k in ("[错误]", "[失败]", "失败：", "错误：")):
            return "error"
        if any(k in msg for k in ("[警告]", "[重试]")):
            return "warn"
        return "info"

    def _local_log_rows(self, role: str, hours: float, limit: int = 50000) -> list[dict]:
        """从本机 SQLite 读取指定程序最近 N 小时的全量详细日志。"""
        cutoff = time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(time.time() - max(1.0, float(hours)) * 3600)
        )
        conn = local_db()
        try:
            rows = conn.execute(
                "SELECT ts, level, msg FROM local_logs WHERE role=? AND ts>=? ORDER BY id LIMIT ?",
                (role, cutoff, int(limit)),
            ).fetchall()
        finally:
            conn.close()
        return [{"ts": r["ts"], "level": r["level"], "msg": r["msg"]} for r in rows]

    def _post_log_chunks(self, lines: list[dict], role: str, request_id: int = 0,
                         manual: bool = False) -> int:
        """把日志按 400 行一批上传到服务端做临时分析，返回服务端请求 ID。"""
        token = self._client_token()
        chunks = [lines[i:i + 400] for i in range(0, len(lines), 400)] or [[]]
        rid = int(request_id or 0)
        for idx, chunk in enumerate(chunks):
            payload = {
                "role": role,
                "version": CLIENT_VERSION,
                "seq": idx,
                "done": idx == len(chunks) - 1,
                "lines": chunk,
            }
            if rid:
                payload["request_id"] = rid
            elif manual:
                payload["manual"] = True
            res = self._api_request("POST", "/api/client/logs", payload, token=token, timeout=30)
            if not rid:
                rid = int((res or {}).get("request_id") or 0)
            if not rid:
                raise RuntimeError("服务端未返回日志请求编号")
        return rid

    def _upload_logs_for_request(self, req: dict) -> None:
        """响应服务端拉取请求：上传本地数据库里的日志片段，供服务端分析后立即清理。"""
        rid = int(req.get("id") or 0)
        if not rid:
            return
        role = str(req.get("role") or self.role)
        try:
            hours = float(req.get("hours") or 24)
        except Exception:
            hours = 24.0
        try:
            lines = self._local_log_rows(role, hours)
            self.log(
                f"[日志] 收到服务端拉取请求 #{rid}（{role}，近 {hours:g} 小时），"
                f"上传 {len(lines)} 行日志用于临时分析…"
            )
            self._post_log_chunks(lines, role, request_id=rid)
            self.log(f"[日志] 请求 #{rid} 已上传，服务端分析后会立即删除 R2 临时文件")
        except Exception as exc:
            with self._log_request_lock:
                self._log_request_ids.discard(rid)
            self.log(f"[日志] 请求 #{rid} 上传失败（下次上报会重试）：{str(exc).splitlines()[0][:150]}")

    def _start_log_request(self, req: dict) -> None:
        rid = int(req.get("id") or 0)
        if not rid:
            return
        with self._log_request_lock:
            if rid in self._log_request_ids:
                return
            self._log_request_ids.add(rid)
        threading.Thread(target=self._upload_logs_for_request, args=(req,), daemon=True).start()

    def _upload_logs_clicked(self) -> None:
        """手动上传最近 24 小时日志，服务端只在后台「运行日志」页分析并立即清理。"""

        def task() -> None:
            try:
                lines = self._local_log_rows(self.role, 24)
                rid = self._post_log_chunks(lines, self.role, manual=True)
                self.log(f"[日志] 已手动上传最近 24 小时 {len(lines)} 行日志（请求 #{rid}）")
                self.ui(lambda: messagebox.showinfo(
                    "日志上传",
                    "日志已上传服务端，可在后台「运行日志」查看分析；分析后临时文件会自动清理。",
                ))
            except Exception as exc:
                self.ui(lambda: messagebox.showwarning("日志上传失败", str(exc)[:200]))

        threading.Thread(target=task, daemon=True).start()

    def _clear_logs_clicked(self) -> None:
        self._clear_log_text()

    def _auto_clear_logs(self) -> None:
        self._clear_log_text()

    def _clear_log_text(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self._log_ui_lines = 0

    def _open_log_dir(self) -> None:
        try:
            os.startfile(str(LOG_DIR))  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("打开日志目录", str(exc))

    def ui(self, fn) -> None:
        self.root.after(0, fn)

    def set_status(self, text: str) -> None:
        self.ui(lambda: self.status_var.set(text))

    # ---------- 自动更新
    def _auto_update_enabled(self) -> bool:
        """本机「自动升级」或服务端强制开关任一开启即自动升级（服务端优先）。"""
        if bool(self.cfg.get("auto_update", True)):
            return True
        policy = self._current_policy() or {}
        try:
            return int(policy.get("auto_update") or 0) == 1
        except Exception:
            return False

    def _on_auto_update_toggle(self) -> None:
        cfg = load_config()
        cfg["auto_update"] = bool(self.auto_update_var.get())
        try:
            save_config(cfg)
            self.cfg = cfg
        except Exception as exc:
            self.log(f"[更新] 保存自动升级设置失败：{exc}")
        self.log(f"[更新] 自动升级已{'开启' if cfg['auto_update'] else '关闭'}")

    def _update_loop(self) -> None:
        """每 30 分钟静默检查一次新版本；开了自动升级就在空闲时直接更新。"""
        self.root.after(30 * 60 * 1000, self._update_loop)
        self._check_update()

    def _check_update(self, manual: bool = False) -> None:
        def work():
            try:
                req = urllib.request.Request(
                    UPDATE_URL + f"?t={int(time.time())}", headers={"User-Agent": UA}
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    info = json.loads(resp.read().decode("utf-8"))
                role_info = info.get(self.role) if isinstance(info.get(self.role), dict) else {}
                fallback = info.get("version") if self.role == "publish" else ""
                remote = str(role_info.get("version") or fallback or "").strip()
                if not remote:
                    raise RuntimeError("服务器未提供该程序的版本信息")
                merged = {**info, **role_info}
                if version_tuple(remote) <= version_tuple(CLIENT_VERSION):
                    self.log(f"[更新] 已是最新版本 {CLIENT_VERSION}")
                    if manual:
                        self.ui(lambda: messagebox.showinfo(
                            "检查更新", f"已是最新版本 {CLIENT_VERSION}"))
                    return
                self.log(f"[更新] 发现新版本 {remote}（当前 {CLIENT_VERSION}）")
                if manual:
                    self.ui(lambda: self._prompt_update(merged, remote))
                    return
                if self._auto_update_enabled():
                    # 正在发布时不重启，避免把上传中的任务打断，10 分钟后再试
                    if self.busy or self._agent_active_slots() > 0:
                        self.log("[更新] 当前有发布任务，自动升级推迟到空闲后再执行")
                        self.ui(lambda: self.root.after(600 * 1000, self._check_update))
                        return
                    self.log(f"[更新] 自动升级：开始后台下载 {remote}…")
                    self.set_status(f"自动升级到 {remote}")
                    threading.Thread(
                        target=self._download_update, args=(remote, True), daemon=True
                    ).start()
                    return
                self.ui(lambda: self._prompt_update(merged, remote))
            except Exception as exc:
                self.log(f"[更新] 检查失败：{exc}")
                if manual:
                    self.ui(lambda: messagebox.showerror("检查更新", f"检查失败：{exc}"))
        threading.Thread(target=work, daemon=True).start()

    def _prompt_update(self, info: dict, remote: str) -> None:
        notes = str(info.get("notes") or "").strip()
        text = f"当前版本：{CLIENT_VERSION}\n最新版本：{remote}"
        if notes:
            text += f"\n\n{notes}"
        text += "\n\n现在下载并更新吗？（更新后需重启客户端）"
        if not messagebox.askyesno("发现新版本", text):
            return
        self.log(f"[更新] 正在下载 {remote}…")
        threading.Thread(target=self._download_update, args=(remote,), daemon=True).start()

    def _download_update(self, remote: str, quiet: bool = False) -> None:
        try:
            if THIN_MODE:
                self._download_app_update(remote)
                return
            if not getattr(sys, "frozen", False):
                self.log("[更新] 源码模式不支持自动更新，请使用 exe 版本")
                if not quiet:
                    self.ui(lambda: messagebox.showinfo(
                        "检查更新", "当前为源码运行模式，请使用 exe 版本以启用自动更新。"))
                return
            self._download_exe_update(remote)
        except Exception as exc:
            self.log(f"[更新] 下载失败：{exc}")
            if not quiet:
                self.ui(lambda: messagebox.showerror("更新失败", str(exc)))

    def _download_app_update(self, remote: str) -> None:
        """精简运行环境模式：下载 app zip 并替换主程序脚本与采集器，再通过启动器重启。"""
        data, files = fetch_thin_app_files()
        app_dir = BASE_DIR / ".state" / "app" / self.role
        app_dir.mkdir(parents=True, exist_ok=True)
        backups: dict[Path, bytes | None] = {}
        written: list[str] = []
        try:
            for base in ("wangpai_client.py", "hitlist_collector.py"):
                code = files.get(base)
                if not code:
                    continue
                target = app_dir / base
                tmp = app_dir / f"{base}.{int(time.time())}.tmp"
                tmp.write_bytes(code)
                backups[target] = target.read_bytes() if target.is_file() else None
                os.replace(tmp, target)
                written.append(base)
            if "wangpai_client.py" not in written:
                raise RuntimeError("更新包缺少程序文件")
        except Exception:
            for target, old in backups.items():
                try:
                    if old is None:
                        target.unlink(missing_ok=True)
                    else:
                        target.write_bytes(old)
                except Exception:
                    pass
            raise
        self.log(
            f"[更新] 程序包已更新到 {remote}（{'、'.join(written)}，仅下载 {len(data) // 1024} KB），正在重启…"
        )
        launcher = os.environ.get("WANGPAI_LAUNCHER", "").strip()
        cmd = [launcher] if launcher and Path(launcher).is_file() else [sys.executable]
        env = os.environ.copy()
        env["WANGPAI_APP_DIR"] = str(BASE_DIR)
        env["WANGPAI_ROLE"] = self.role
        if launcher:
            env["WANGPAI_LAUNCHER"] = launcher
        subprocess.Popen(cmd, cwd=str(BASE_DIR), close_fds=True, env=env)
        self.ui(self.root.destroy)

    def _download_exe_update(self, remote: str) -> None:
        """下载新版 exe，由新版 exe 以 --apply-update 模式完成替换并重启，无需 cmd 窗口。"""
        req = urllib.request.Request(
            update_exe_url(self.role) + f"?t={int(time.time())}", headers={"User-Agent": UA}
        )
        with urllib.request.urlopen(req, timeout=300) as resp:
            data = resp.read()
        if len(data) < 5 * 1024 * 1024:
            raise RuntimeError("更新包不完整，请稍后重试")
        target = Path(sys.executable).resolve()
        new = target.with_name(f"{target.stem}.new.exe")
        new.write_bytes(data)
        self.log(f"[更新] 已下载 {remote}，正在重启…")
        subprocess.Popen(
            [str(new), "--apply-update", str(target), str(os.getpid())],
            cwd=str(target.parent),
            close_fds=True,
        )
        self.ui(self.root.destroy)

    # ---------- 网络测速
    def start_speedtest(self) -> None:
        if self.busy:
            return
        if self._speedtest_running:
            messagebox.showinfo("正在测速", "网络测速正在进行，请稍候。")
            return
        self._speedtest_running = True

        def task():
            try:
                self._speedtest_flow()
            finally:
                self._speedtest_running = False

        self._run("网络测速", task)

    def _auto_speedtest(self) -> None:
        """启动后自动测一次，之后按固定间隔复测；可随时在设置里关闭。"""
        self.root.after(SPEEDTEST_INTERVAL_MIN * 60 * 1000, self._auto_speedtest)
        self._auto_speedtest_once()

    def _on_auto_speedtest_toggle(self) -> None:
        self.save_settings()
        if self.auto_speed_var.get():
            self._auto_speedtest_once()

    def _auto_speedtest_once(self) -> None:
        if not self.auto_speed_var.get():
            return
        if self.busy or self._speedtest_running:
            return
        self._speedtest_running = True
        self.log("[自动测速] 开始后台测速…")

        def worker():
            try:
                self._speedtest_flow()
            except Exception as exc:
                self.log(f"[自动测速] 失败：{exc}")
            finally:
                self._speedtest_running = False
                self.ui(lambda: self.status_var.set("就绪") if not self.busy else None)

        threading.Thread(target=worker, daemon=True).start()

    def _speedtest_flow(self) -> None:
        self.log("[测速] 正在评估到 Facebook 的网络质量…")
        self.set_status("测速：连接 Facebook")
        metrics = probe_facebook_network()
        latency = metrics.get("latency")
        jitter = metrics.get("jitter")
        mbps = metrics.get("mbps")
        grade, color = fb_quality_grade(metrics)
        self._speed_mbps = float(mbps) if isinstance(mbps, (int, float)) else None

        def ms_text(value):
            return f"{value:.0f}ms" if value is not None else "-"

        def mb_text(value):
            return f"{value:.1f} Mbps" if value is not None else "-"

        text = "FB 网络：" + " · ".join([
            grade,
            f"延迟 {ms_text(latency)}",
            f"抖动 {ms_text(jitter)}",
            f"连通 {metrics['ok']}/{metrics['rounds']}",
            f"下载 {mb_text(mbps)}",
        ])
        self.ui(lambda: self._show_speed_result(text, color))

        if latency is not None:
            self.log(
                f"[测速] FB 延迟 {latency:.0f} ms（平均 {metrics['avg']:.0f} ms，"
                f"抖动 {ms_text(jitter)}），连通 {metrics['ok']}/{metrics['rounds']}"
            )
        else:
            self.log("[测速] 无法连接 Facebook（TCP 全部失败）。")
        if metrics.get("http_ok"):
            self.log(
                f"[测速] FB 下载 {mb_text(mbps)}，样本 {metrics['bytes'] / 1024:.0f} KB，"
                f"TTFB {ms_text(metrics.get('ttfb'))}"
            )
        else:
            self.log(f"[测速] Facebook HTTPS 不可用：{metrics.get('error') or '连接失败'}")

        advice = []
        if metrics["ok"] < metrics["rounds"]:
            advice.append("到 Facebook 存在连接失败，建议更换代理节点或线路。")
        if jitter is not None and jitter > 150:
            advice.append("网络抖动较大，视频上传可能中断。")
        if latency is not None and latency > 600:
            advice.append("到 Facebook 延迟较高，发布操作会明显变慢。")
        if mbps is not None and mbps < 2:
            advice.append("FB 下载带宽偏低，上传视频可能同样很慢。")
        for line in advice:
            self.log(f"[测速] 建议：{line}")
        if grade in ("优秀", "良好"):
            self.log(f"[测速] 当前网络质量{grade}，适合发布。")

    def _show_speed_result(self, text: str, color: str) -> None:
        self.speed_var.set(text)
        self._speed_color = color
        label = getattr(self, "speed_label", None)
        if label is not None:
            try:
                label.configure(foreground=color)
            except tk.TclError:
                pass
        self._last_speed_text = text
        self._report_async()

    @staticmethod
    def _int_var(var: tk.StringVar, default: int, low: int, high: int) -> int:
        try:
            value = int(str(var.get()).strip())
        except Exception:
            value = default
        return max(low, min(high, value))

    # ---------- 状态上报（集中看板）
    def _report_once(self) -> None:
        try:
            conn = local_db()
            try:
                get = lambda sql: conn.execute(sql).fetchone()["c"]
                accounts = int(get("SELECT COUNT(*) c FROM accounts WHERE status='active'"))
                pending = int(get("SELECT COUNT(*) c FROM posts WHERE status IN ('draft','failed')"))
                published_today = int(get(
                    "SELECT COUNT(*) c FROM posts WHERE status='published'"
                    " AND date(published_at)=date('now','localtime')"
                ))
                failed = int(get("SELECT COUNT(*) c FROM posts WHERE status='failed'"))
                last_pub = get("SELECT MAX(published_at) c FROM posts WHERE status='published'") or ""
                row = conn.execute(
                    "SELECT error c FROM posts WHERE status='failed' ORDER BY id DESC LIMIT 1"
                ).fetchone()
                last_error = (row["c"] if row else "") or ""
                page_rows = conn.execute(
                    "SELECT name,page_url,platform,status FROM accounts ORDER BY id LIMIT 200"
                ).fetchall()
                pages = [
                    {
                        "name": (r["name"] or "").strip(),
                        "url": (r["page_url"] or "").strip(),
                        "platform": r["platform"] or "",
                        "status": r["status"] or "",
                    }
                    for r in page_rows
                ]
            finally:
                conn.close()
            payload = {
                "role": self.role,
                "version": CLIENT_VERSION,
                "pc_type": self._pc_type(),
                "pc_info": self._pc_info(),
                "accounts": accounts,
                "pending": pending,
                "published_today": published_today,
                "failed": failed,
                "speed": self._last_speed_text,
                "last_error": str(last_error)[:300],
                "last_publish_at": last_pub,
                "pages": pages,
            }
            resp = self._api_request("POST", "/client/report", payload, timeout=8)
            self._report_error_logged = False
            # 服务端拉取日志请求随状态上报下发，只有这时才上传本地日志
            if isinstance(resp, dict) and isinstance(resp.get("log_request"), dict):
                self._start_log_request(resp["log_request"])
        except Exception as exc:
            if not getattr(self, "_report_error_logged", False):
                self._report_error_logged = True
                self.log(f"[上报] 状态上报失败（不影响发布）：{exc}")

    def _report_async(self) -> None:
        threading.Thread(target=self._report_once, daemon=True).start()

    def _report_loop(self) -> None:
        time.sleep(10)
        while True:
            self._report_once()
            policy = self._current_policy() or {}
            interval = int(policy.get("report_interval_sec") or 300)
            time.sleep(max(60, min(interval, 3600)))

    # ---------- 服务端发布策略
    def _load_policy_cache(self) -> None:
        try:
            data = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
            self.policy = data if isinstance(data, dict) else None
        except Exception:
            self.policy = None

    def _save_policy_cache(self, policy: dict) -> None:
        try:
            POLICY_PATH.parent.mkdir(parents=True, exist_ok=True)
            POLICY_PATH.write_text(json.dumps(policy, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _refresh_policy(self) -> bool:
        try:
            res = self._api_request("GET", "/api/client/policy")
            policy = res.get("policy")
            if isinstance(policy, dict):
                self.policy = policy
                self._save_policy_cache(policy)
                forced = int(policy.get("auto_update") or 0) == 1
                self.log(
                    f"[策略] 已同步：时段 {policy.get('windows')} · 每日 {policy.get('daily_limit')} 条 · "
                    f"间隔 {policy.get('interval_min')}-{policy.get('interval_max')} 分钟"
                    + (f" · 服务端自动升级{'开' if forced else '关'}" if "auto_update" in policy else "")
                )
                return True
        except Exception as exc:
            self.log(f"[策略] 同步失败：{exc}")
        return False

    def _refresh_policy_async(self) -> None:
        threading.Thread(target=self._refresh_policy, daemon=True).start()

    def _policy_loop(self) -> None:
        while True:
            time.sleep(600)
            self._refresh_policy()

    def _current_policy(self) -> dict | None:
        if not isinstance(getattr(self, "policy", None), dict):
            self._load_policy_cache()
        return self.policy if isinstance(self.policy, dict) else None

    # ---------- 机器凭证（每台机器独立 Token）
    def _pc_type(self) -> str:
        if self.role != "publish":
            return ""
        raw = str(self.cfg.get("pc_type") or "").strip()
        return raw if raw in PC_TYPE_LABELS else DEFAULT_PC_TYPE

    def _pc_info(self) -> dict:
        cached = getattr(self, "_pc_info_cache", None)
        if not isinstance(cached, dict) or not cached:
            cached = collect_pc_info()
            self._pc_info_cache = cached
        return dict(cached)

    def _pc_info_text(self) -> str:
        info = self._pc_info()
        parts = []
        if info.get("os"):
            parts.append(str(info["os"]))
        if info.get("cpu"):
            cpu = str(info["cpu"])
            if info.get("cores"):
                cpu += f"（{info['cores']}核）"
            parts.append(cpu)
        elif info.get("cores"):
            parts.append(f"{info['cores']}核")
        if info.get("memory_gb"):
            parts.append(f"{info['memory_gb']}GB内存")
        if info.get("disk_gb"):
            parts.append(f"{info['disk_gb']}GB磁盘")
        return " · ".join(parts) or str(info.get("hostname") or "")

    def _machine_name(self) -> str:
        return str(self.cfg.get("machine_name") or MACHINE_NAME).strip() or MACHINE_NAME

    def _ensure_instance_id(self) -> str:
        """安装实例 ID：首次运行生成并持久化，用于识别同名不同机器。"""
        text = str(self.cfg.get("instance_id") or "").strip()
        if text:
            return text
        text = uuid.uuid4().hex
        self.cfg["instance_id"] = text
        try:
            save_config(self.cfg)
        except Exception:
            pass
        return text

    def _register_client(self) -> tuple:
        """用主 Token 注册本机，换取机器专属 Token。"""
        master = str(self.cfg.get("api_token") or "").strip()
        if not master:
            return False, "未配置 API Token"
        base = str(self.cfg.get("base_url") or DEFAULT_BASE).rstrip("/")
        machine = self._machine_name()
        instance_id = self._ensure_instance_id()
        payload = {
            "machine": machine,
            "instance_id": instance_id,
            "role": self.role,
            "pc_type": self._pc_type(),
            "pc_info": self._pc_info(),
        }
        req = urllib.request.Request(
            base + "/api/client/register",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Api-Token": master,
                "User-Agent": UA,
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
            res = json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            message = ""
            try:
                body = json.loads(exc.read().decode("utf-8")) or {}
                message = str(body.get("message") or body.get("error") or "")
            except Exception:
                message = ""
            if exc.code == 409:
                tip = f"{machine}-{uuid.uuid4().hex[:4]}"
                msg = message or f"机器名「{machine}」已被另一台机器使用"
                self._client_conflict = msg
                return False, f"{msg}。建议改用：{tip}"
            return False, message or f"注册失败：HTTP {exc.code}"
        except Exception as exc:
            return False, f"注册失败：{exc}"
        token = str(res.get("token") or "").strip()
        if not token:
            return False, str(res.get("error") or "注册失败：服务端未返回机器 Token")
        with self._client_lock:
            self.cfg["instance_id"] = instance_id
            self.cfg["client_token"] = token
            self.cfg["client_token_machine"] = machine
            try:
                save_config(self.cfg)
            except Exception:
                pass
        self._client_conflict = ""
        return True, ""

    def _reset_client_token(self) -> None:
        with self._client_lock:
            self.cfg.pop("client_token", None)
            self.cfg.pop("client_token_machine", None)
            try:
                save_config(self.cfg)
            except Exception:
                pass

    def _client_token(self) -> str:
        """机器专属 Token；机器名变化或服务端重置后自动重新注册。"""
        with self._client_lock:
            token = str(self.cfg.get("client_token") or "").strip()
            if token and str(self.cfg.get("client_token_machine") or "") == self._machine_name():
                return token
        ok, err = self._register_client()
        if not ok:
            raise RuntimeError(err or "机器凭证注册失败")
        return str(self.cfg.get("client_token") or "").strip()

    def _register_after_save(self) -> None:
        def task() -> None:
            ok, err = self._register_client()
            if ok:
                self.log(f"[凭证] 机器「{self._machine_name()}」已注册独立 Token")
                if self.role == "publish":
                    self._report_async()
                    self._refresh_policy_async()
                self.ui(self._update_agent_status)
                return
            self.log(f"[凭证] {err}")
            self.ui(lambda: messagebox.showerror(
                "机器凭证注册失败", err + "\n\n请点「设置」修改机器名后重新保存。"
            ))

        threading.Thread(target=task, daemon=True).start()

    # ---------- 服务端下发任务（Phase 1）
    def _api_request(self, method: str, path: str, payload: dict | None = None,
                     token: str = "", timeout: int = 20, _retry: bool = True,
                     _attempts: int = 3) -> dict:
        base = str(self.cfg.get("base_url") or DEFAULT_BASE).rstrip("/")
        token = token or self._client_token()
        headers = {
            "User-Agent": UA,
            "Accept": "application/json",
            "X-Api-Token": token,
        }
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if _retry and exc.code in (401, 403):
                self._reset_client_token()
                return self._api_request(method, path, payload, token="", timeout=timeout,
                                         _retry=False, _attempts=_attempts)
            # 边缘节点 5xx / 限流属于瞬时故障：短暂退避后重试，避免一次抖动中断迁移等长流程
            if exc.code in (408, 425, 429, 500, 502, 503, 504) and _attempts > 1:
                time.sleep(min(6.0, 1.5 * (4 - _attempts)))
                return self._api_request(method, path, payload, token=token, timeout=timeout,
                                         _retry=_retry, _attempts=_attempts - 1)
            raise
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError):
            if _attempts > 1:
                time.sleep(min(6.0, 1.5 * (4 - _attempts)))
                return self._api_request(method, path, payload, token=token, timeout=timeout,
                                         _retry=_retry, _attempts=_attempts - 1)
            raise
        return json.loads(raw) if raw.strip() else {}

    def _on_auto_slots_toggle(self) -> None:
        """勾选/取消「按电脑配置自动」：勾选后立即重新评估并禁用输入框。"""
        auto = bool(self.auto_slots_var.get())
        try:
            self.agent_slots_spin.configure(state="disabled" if auto else "normal")
        except Exception:
            pass
        if auto:
            try:
                self._auto_slots_update(force=True)
            except Exception as exc:
                self.log(f"[槽位] 按电脑配置评估槽位失败：{exc}")

    def _update_agent_status(self) -> None:
        if not hasattr(self, "agent_status_var"):
            return
        cfg = self.cfg or {}
        machine = self._machine_name()
        enabled = bool(getattr(self, "_agent_enabled", False))
        parts = ["自动执行：运行中" if enabled else "自动执行：已关闭", f"机器 {machine}"]
        if self.role == "publish":
            try:
                cfg_slots = max(1, min(MAX_AGENT_SLOTS, int(float(str(cfg.get("agent_slots") or 3)))))
            except Exception:
                cfg_slots = 3
            parts.append(f"并发 {self._agent_active_slots()}/{cfg_slots} 槽")
        if not str(cfg.get("api_token") or "").strip():
            parts.append("未填写 API Token")
        elif self._client_conflict:
            parts.append(f"机器名冲突：{self._client_conflict}")
        elif str(cfg.get("client_token") or "").strip():
            parts.append("机器凭证已注册")
        else:
            parts.append("机器凭证未注册")
        self.agent_status_var.set(" · ".join(parts))
        self._refresh_slot_vars()

    def _refresh_slot_vars(self) -> None:
        """刷新主屏并发槽位：显示每个槽位当前在做什么，空闲/未启用一目了然。"""
        if not hasattr(self, "slot_vars"):
            return
        try:
            cfg_slots = max(1, min(MAX_AGENT_SLOTS, int(float(str((self.cfg or {}).get("agent_slots") or 3)))))
        except Exception:
            cfg_slots = 3
        with self._agent_slot_lock:
            states = dict(self._agent_slot_states)
        labels = getattr(self, "slot_labels", [])
        for idx, var in enumerate(self.slot_vars, start=1):
            enabled = idx <= cfg_slots
            if not enabled:
                var.set(f"槽位{idx}：未启用")
            elif idx in states:
                var.set(f"槽位{idx}：{states[idx]}")
            else:
                var.set(f"槽位{idx}：空闲")
            if idx - 1 < len(labels):
                try:
                    labels[idx - 1].configure(foreground="#222222" if enabled else "#9aa0a6")
                except Exception:
                    pass

    def _agent_plan_slots(self) -> int:
        try:
            return max(1, min(MAX_AGENT_SLOTS, int(float(str((self.cfg or {}).get("agent_slots") or 3)))))
        except Exception:
            return 3

    def _on_agent_toggle(self) -> None:
        self._agent_enabled = bool(self.agent_var.get())
        cfg = load_config()
        cfg["workflow_enabled"] = self._agent_enabled
        try:
            save_config(cfg)
            self.cfg = cfg
        except Exception as exc:
            self.log(f"[工作流] 保存开关失败：{exc}")
        self.log(f"[工作流] 自动执行已{'开启' if self._agent_enabled else '关闭'}")
        self._update_agent_status()

    @staticmethod
    def _merge_server_account_status(local_status: str, server_status: str) -> str:
        """服务端状态优先；服务端恢复 active 时保留本机检查出的登录失效/不可用等状态。"""
        local_status = str(local_status or "").strip()
        server_status = str(server_status or "").strip().lower()
        if server_status not in _SERVER_ACCOUNT_STATUSES:
            return local_status
        if server_status == "active":
            return "active" if local_status in _SERVER_MANAGED_ACCOUNT_STATUSES else local_status
        return server_status

    @staticmethod
    def _server_account_note(account: dict) -> str:
        parts = []
        for key in ("manual_note", "last_error"):
            text = str(account.get(key) or "").strip()
            if text and text not in parts:
                parts.append(text)
        return "；".join(parts)

    def _apply_server_account_status(
        self, local_id: int, local_status: str, server_account: dict,
        display_name: str = "", page_url: str = "",
    ) -> bool:
        """把单个服务端账号状态写回本地并记日志；返回是否发生变更。"""
        if not local_id or not isinstance(server_account, dict):
            return False
        server_status = str(server_account.get("status") or "").strip().lower()
        target = self._merge_server_account_status(local_status, server_status)
        if not target or target == local_status:
            return False
        note = "" if target == "active" else (
            self._server_account_note(server_account) or ACCOUNT_STATUS_LABELS.get(target, target)
        )
        set_account_status(local_id, target, note)
        label = ACCOUNT_STATUS_LABELS.get(target, target)
        name = account_display_name(
            display_name or str(server_account.get("name") or ""),
            page_url or str(server_account.get("page_url") or ""),
        )
        shown_note = note if len(note) <= 80 else note[:80] + "…"
        self.log(f"[账号] 状态同步：{name} → {label}" + (f"（{shown_note}）" if shown_note else ""))
        return True

    def _sync_account_statuses_from_server(self) -> int:
        """拉取服务端账号状态并同步到本地列表（停用/待人工处理等以服务端为准）。"""
        cfg = self.cfg or {}
        if (
            not str(cfg.get("api_token") or "").strip()
            and not str(cfg.get("client_token") or "").strip()
        ):
            return 0
        token = self._client_token()
        res = self._api_request("GET", "/api/agent/account-statuses", token=token, timeout=10)
        items = res.get("accounts") if isinstance(res, dict) else None
        if not isinstance(items, list):
            return 0
        by_id: dict[int, dict] = {}
        by_url: dict[tuple[bool, str], dict] = {}
        by_ext: dict[str, dict] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            sid = int(item.get("id") or 0)
            status = str(item.get("status") or "").strip().lower()
            if not sid or status not in _SERVER_ACCOUNT_STATUSES:
                continue
            by_id[sid] = item
            platform = str(item.get("platform") or "")
            is_profile = platform == "facebook_profile"
            url = normalize_fb_url(str(item.get("page_url") or "")).lower()
            if url:
                by_url[(is_profile, url)] = item
            ext = str(item.get("external_id") or "").strip()
            if ext and is_profile:
                by_ext[ext] = item
        changed = 0
        for row in list_accounts_local():
            platform = str(row.get("platform") or "")
            if platform not in ("facebook", "facebook_page", "facebook_profile"):
                continue
            local_status = str(row.get("status") or "").strip()
            if local_status == "ignored":
                continue
            item = None
            sid = int(row.get("server_account_id") or 0)
            if sid:
                item = by_id.get(sid)
            is_profile = platform == "facebook_profile"
            if item is None:
                url = normalize_fb_url(str(row.get("page_url") or "")).lower()
                if url:
                    item = by_url.get((is_profile, url))
            if item is None and is_profile:
                ext = str(row.get("external_id") or "").strip()
                if ext:
                    item = by_ext.get(ext)
            if item is None:
                continue
            if self._apply_server_account_status(
                int(row.get("id") or 0),
                local_status,
                item,
                str(row.get("name") or ""),
                str(row.get("page_url") or ""),
            ):
                changed += 1
        if changed:
            self.ui(self.refresh_accounts)
        return changed

    def _sync_statuses_async(self) -> None:
        def task() -> None:
            try:
                self._sync_account_statuses_from_server()
            except Exception as exc:
                self.log(f"[账号] 状态同步失败：{exc}")

        threading.Thread(target=task, daemon=True).start()

    def _status_sync_loop(self) -> None:
        time.sleep(3)
        while True:
            try:
                self._sync_account_statuses_from_server()
                self._status_sync_error_logged = False
            except Exception as exc:
                if not self._status_sync_error_logged:
                    self._status_sync_error_logged = True
                    self.log(f"[账号] 状态同步失败（不影响发布）：{exc}")
            time.sleep(900)

    def _sync_accounts_to_server(self, rows: list | None = None) -> tuple[int, int]:
        """把本地主页登记到服务端并绑定本机；返回（提交数, 服务端绑定数）。"""
        token = self._client_token()
        accounts = rows if rows is not None else [
            a for a in list_accounts_local()
            if str(a.get("platform") or "") in ("facebook", "facebook_page", "facebook_profile")
        ]
        all_local = list_accounts_local()
        owners_by_dir: dict = {}
        for row in all_local:
            if row.get("platform") == "facebook_profile" and row.get("page_url"):
                key = str(row.get("profile_dir") or "")
                if key:
                    owners_by_dir[key] = str(row.get("page_url") or "")
        urls, skipped = [], 0
        # 同一链接的公共主页与「个人号」记录只保留主页那条，避免一号两个环境
        page_urls = {
            str(a.get("page_url") or "").strip().rstrip("/").lower()
            for a in all_local
            if str(a.get("platform") or "") in ("facebook", "facebook_page")
            and str(a.get("page_url") or "").strip()
        }
        for acct in accounts:
            url = (acct.get("page_url") or "").strip()
            if not url:
                continue
            if (str(acct.get("platform") or "") == "facebook_profile"
                    and url.rstrip("/").lower() in page_urls):
                skipped += 1
                aid = int(acct.get("id") or 0)
                self.log(f"[工作流] 发现与主页重复的个人号记录：{url}，自动合并为主页那条")
                try:
                    conn = local_db()
                    try:
                        row = conn.execute(
                            "SELECT COUNT(*) c FROM posts WHERE account_id=?", (aid,)
                        ).fetchone()
                        total = int(row["c"] if row else 0)
                    finally:
                        conn.close()
                    if aid and total == 0:
                        self._delete_local_account_full(aid)
                        self.log(f"[工作流] 已清理重复个人号记录 #{aid}，环境将回到主页那条")
                except Exception as exc:
                    self.log(f"[工作流] 清理重复账号失败：{exc}")
                continue
            if str(acct.get("status") or "") == "ignored" or _is_avatar_url(url):
                skipped += 1
                continue
            acct_full = _hydrate_account(acct)
            try:
                env_prepared = ensure_account_env(acct_full, log=self.log)
                if env_prepared:
                    acct_full["env_id"] = env_prepared["env_id"]
                    acct_full["env_fingerprint"] = json.dumps(
                        env_prepared.get("fingerprint_json") or {}, ensure_ascii=False
                    )
                    acct_full["env_fingerprint_version"] = int(
                        env_prepared.get("fingerprint_version") or 1
                    )
            except Exception as exc:
                self.log(f"[环境] 同步前准备账号环境失败：{exc}")
            local_display_name = str(acct_full.get("name") or "").strip()
            payload = {
                "platform": acct_full.get("platform") or "facebook_profile",
                # 占位名/空名不要上报覆盖服务端可能已有的真实名称
                "name": local_display_name if _is_usable_account_name(local_display_name) else "",
                "handle": acct_full.get("handle") or "",
                "page_url": url,
                "external_id": acct_full.get("external_id") or "",
            }
            if str(acct_full.get("env_id") or "").strip():
                payload["env_id"] = str(acct_full.get("env_id") or "").strip()
            if (payload["platform"] in ("facebook", "facebook_page")
                    and owners_by_dir.get(str(acct_full.get("profile_dir") or ""))):
                payload["source_account_url"] = owners_by_dir[str(acct_full.get("profile_dir") or "")]
            try:
                resp = self._api_request("POST", "/api/accounts/upsert", payload, token=token)
                if isinstance(resp, dict) and resp.get("deleted"):
                    # 服务端已删除且删除指令尚未处理完：直接清理本地，避免旧账号被重新同步回来
                    self._delete_local_account_full(int(acct.get("id") or 0))
                    self.log(
                        f"[工作流] 账号已在服务端删除，本机已清理："
                        f"{acct.get('name') or url}"
                    )
                    continue
                server_account = (resp or {}).get("account") or {}
                server_name = str(server_account.get("name") or "").strip()
                local_name = str(acct.get("name") or "").strip()
                if _is_usable_account_name(server_name) and server_name != local_name:
                    # 仅在服务端返回真实名称时同步回本地；服务端占位名绝不覆盖本地真实名称
                    update_account_name_local(int(acct.get("id") or 0), server_name)
                    self.log(f"[工作流] 账号名称已修正：{local_name or '-'} → {server_name}")
                server_env = (resp or {}).get("env")
                server_id = int(server_account.get("id") or 0) or None
                acct_id = int(acct_full.get("id") or 0)
                if acct_id:
                    self._apply_server_account_status(
                        acct_id,
                        str(acct_full.get("status") or ""),
                        server_account,
                        str(acct.get("name") or ""),
                        url,
                    )
                if isinstance(server_env, dict) and server_env.get("env_id") and acct_id:
                    # 以服务端环境为准（若服务端已有同账号环境，本地会切换到该全局 env_id）
                    adopt_server_env(
                        acct_id,
                        server_env,
                        server_account_id=server_id,
                        source_server_account_id=int(server_account.get("source_account_id") or 0) or None,
                        log=self.log,
                    )
                elif acct_id and server_id:
                    conn = local_db()
                    try:
                        conn.execute(
                            "UPDATE accounts SET server_account_id=? WHERE id=?",
                            (server_id, acct_id),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                urls.append(url)
            except Exception as exc:
                self.log(f"[工作流] 主页同步失败 {acct.get('name') or url}：{exc}")
        if skipped:
            self.log(f"[工作流] {skipped} 个账号没有主页地址，已跳过")
        if not urls:
            return 0, 0
        # 账号激活/同步后立即触发一次建页任务检查，确保激活后 30 分钟内开始建页
        self._page_jobs_next_at = 0.0
        res = self._api_request("POST", "/api/agent/bind", {"page_urls": urls}, token=token)
        if rows is None:
            try:
                self._sync_page_owners(token)
            except Exception as exc:
                self.log(f"[关联] 回填个人号名下主页失败：{exc}")
        return len(urls), int(res.get("bound") or 0)

    def _sync_page_owners(self, token: str) -> None:
        """逐个打开个人号环境读取名下主页，回填服务端「主页 → 所属个人号」关联。"""
        from playwright.sync_api import sync_playwright

        profiles = [
            a for a in list_accounts_local()
            if str(a.get("platform") or "") == "facebook_profile"
            and str(a.get("page_url") or "").strip()
            and int(a.get("server_account_id") or 0)
        ]
        if not profiles:
            return
        if not self._ensure_chromium_ui():
            return
        self.log(f"[关联] 开始回填个人号名下主页（{len(profiles)} 个个人号）…")
        with sync_playwright() as p:
            for acct in profiles:
                name = str(acct.get("name") or "")
                srv_id = int(acct.get("server_account_id") or 0)
                try:
                    env_dir = ensure_account_profile(acct, create=True)
                    ctx = launch_fb_context(p, env_dir, acct, headless=True)
                    try:
                        page = ctx.pages[0] if ctx.pages else ctx.new_page()
                        # 同步关联时逐页读取真实主页名称，顺带校正名称错配/占位
                        links = _managed_page_links(page, verify_all=True)
                    finally:
                        try:
                            ctx.close()
                        except Exception:
                            pass
                except Exception as exc:
                    self.log(f"[关联] 读取个人号「{name}」名下主页失败：{exc}")
                    continue
                if not links:
                    self.log(f"[关联] 个人号「{name}」名下没有识别到主页")
                    continue
                for item in links:
                    try:
                        self._reconcile_local_page_name_by_url(
                            str(item.get("url") or ""), str(item.get("name") or ""), token
                        )
                    except Exception as exc:
                        self.log(f"[关联] 校正主页名称失败：{exc}")
                payload = {
                    "pages": [
                        {"name": x.get("name") or "", "url": x.get("url") or ""}
                        for x in links
                    ]
                }
                try:
                    resp = self._api_request(
                        "POST", f"/api/agent/accounts/{srv_id}/pages", payload, token=token
                    )
                    self.log(
                        f"[关联] 个人号「{name}」名下 {len(links)} 个主页，"
                        f"服务端已关联 {int((resp or {}).get('linked') or 0)} 条"
                    )
                except Exception as exc:
                    self.log(f"[关联] 上报个人号「{name}」名下主页失败：{exc}")

    def _reconcile_local_page_name_by_url(self, page_url: str, actual_name: str,
                                          token: str = "") -> bool:
        """用真实 FB 主页名称校正本地主页账号并回传服务端；名称为空/占位时拒绝写入。"""
        actual = _clean_fb_name(str(actual_name or "").strip())
        if not _is_usable_account_name(actual):
            return False
        target = normalize_fb_url(page_url).lower()
        if not target:
            return False
        matches = []
        for row in list_accounts_local():
            if str(row.get("platform") or "") not in ("facebook", "facebook_page"):
                continue
            if normalize_fb_url(str(row.get("page_url") or "")).lower() == target:
                matches.append(row)
        if not matches:
            return False
        changed = False
        for row in matches:
            old = str(row.get("name") or "").strip()
            if old != actual:
                update_account_name_local(int(row.get("id") or 0), actual)
                changed = True
                self.log(f"[FB] 主页名称已按真实主页校正：{old or '（空）'} → {actual}")
        if not changed:
            return False
        try:
            tk = token or self._client_token()
        except Exception as exc:
            self.log(f"[FB] 回传主页真实名称跳过（机器凭证不可用）：{exc}")
            try:
                self.ui(self.refresh_all)
            except Exception:
                pass
            return True
        has_server_id = False
        for row in matches:
            srv_id = int(row.get("server_account_id") or 0)
            if not srv_id:
                continue
            has_server_id = True
            try:
                self._api_request(
                    "POST", f"/api/agent/accounts/{srv_id}/profile",
                    {"name": actual, "note": "主页名称校正"}, token=tk,
                )
                self.log(f"[FB] 已回传服务端主页真实名称：{actual}")
            except Exception as exc:
                self.log(f"[FB] 回传主页真实名称失败（本地已校正）：{exc}")
        if not has_server_id:
            try:
                updated = next(
                    (a for a in list_accounts_local()
                     if int(a.get("id") or 0) == int(matches[0].get("id") or 0)),
                    None,
                )
                if updated is not None:
                    self._sync_accounts_to_server(rows=[updated])
            except Exception as exc:
                self.log(f"[FB] 回传主页真实名称失败（本地已校正）：{exc}")
        try:
            self.ui(self.refresh_all)
        except Exception:
            pass
        return True

    def _reconcile_page_names_on_startup(self) -> int:
        """启动时校正公共主页名称：打开真实主页读取标题，修复历史占位名/错配名（24 小时一轮）。"""
        from playwright.sync_api import sync_playwright

        state_path = BASE_DIR / ".state" / "page_names.json"
        try:
            state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
            if not isinstance(state, dict):
                state = {}
        except Exception:
            state = {}
        now = time.time()
        page_rows = [
            a for a in list_accounts_local()
            if str(a.get("platform") or "") in ("facebook", "facebook_page")
            and str(a.get("status") or "") != "ignored"
            and str(a.get("page_url") or "").strip()
            and not _is_avatar_url(str(a.get("page_url") or ""))
        ]
        targets = []
        for acct in page_rows:
            url = normalize_fb_url(str(acct.get("page_url") or ""))
            if not url:
                continue
            name = str(acct.get("name") or "").strip()
            weak = not _is_usable_account_name(name)
            meta = state.get(url.lower()) if isinstance(state.get(url.lower()), dict) else {}
            last = float(meta.get("checked_at_ts") or 0)
            verified_name = str(meta.get("name") or "").strip()
            if weak or now - last > 24 * 3600 or verified_name != name:
                targets.append(acct)
        if not targets:
            return 0
        if not ensure_chromium(self.log):
            return 0
        self.log(f"[FB] 开始核对 {len(targets)} 个公共主页的真实名称…")
        fixed = 0
        with sync_playwright() as p:
            for acct in targets:
                url = str(acct.get("page_url") or "").strip()
                norm = normalize_fb_url(url).lower()
                env_dir = ensure_account_profile(acct, create=False)
                if not Path(env_dir).exists():
                    continue
                actual = ""
                try:
                    ctx = launch_fb_context(p, env_dir, acct, headless=True)
                    try:
                        page = ctx.pages[0] if ctx.pages else ctx.new_page()
                        page.goto(fb_english_url(url), wait_until="domcontentloaded", timeout=60000)
                        try:
                            page.wait_for_selector('[role="main"]', timeout=12000)
                        except Exception:
                            pass
                        page.wait_for_timeout(3200)
                        cur = (page.url or "").lower()
                        if not any(k in cur for k in ("/login", "checkpoint", "login.php", "/recover")):
                            actual = _read_fb_actual_page_name(page, attempts=3)
                    finally:
                        try:
                            ctx.close()
                        except Exception:
                            pass
                except Exception as exc:
                    self.log(
                        f"[FB] 核对主页名称失败 {acct.get('name') or url}："
                        f"{str(exc).splitlines()[0][:110]}"
                    )
                if actual:
                    old_name = str(acct.get("name") or "").strip()
                    if actual != old_name:
                        try:
                            if self._reconcile_local_page_name_by_url(url, actual):
                                fixed += 1
                        except Exception as exc:
                            self.log(f"[FB] 保存真实主页名称失败：{exc}")
                    state[norm] = {"name": actual, "checked_at_ts": time.time(), "checked_at": now_text()}
        try:
            keep = {}
            for acct in page_rows:
                key = normalize_fb_url(str(acct.get("page_url") or "")).lower()
                meta = state.get(key)
                if isinstance(meta, dict):
                    keep[key] = meta
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        if fixed:
            self.log(f"[FB] 本轮已校正 {fixed} 个主页名称")
        else:
            self.log(f"[FB] 主页名称核对完成（本轮核对 {len(targets)} 个）")
        return fixed

    def start_agent_sync(self) -> None:
        if self.busy:
            return

        def task():
            cfg = load_config()
            self.cfg = cfg
            machine = self._machine_name()
            try:
                submitted, bound = self._sync_accounts_to_server()
            except Exception as exc:
                self.log(f"[工作流] 机器凭证不可用：{exc}")
                return
            if not submitted:
                self.log("[工作流] 没有可同步的主页地址，请先在「FB 主页」完成登录登记")
                return
            self.log(
                f"[工作流] 机器 {machine}：提交 {submitted} 个主页，"
                f"服务端绑定 {bound} 个"
            )
            if bound < submitted:
                self.log("[工作流] 未绑定成功的主页可能尚未在服务端登记，请检查 API Token 是否同一账号")
            self.ui(self._update_agent_status)

        self._run("同步账号并绑定本机", task)

    def start_agent_once(self) -> None:
        if self.busy:
            return

        def task():
            status = self._agent_run_once(load_config())
            if status == "none":
                self.log("[工作流] 当前没有可执行的任务")
            elif status == "fail":
                self.log("[工作流] 任务执行失败，已回传服务端，稍后自动重试")

        self._run("执行服务端任务", task)

    def _clone_profile_dir(self, src: Path, dst: Path) -> None:
        """复制一份独立浏览器环境（跳过缓存与锁文件），避免多主页并发共用同一 user-data-dir。"""
        with self._profile_clone_lock:
            if dst.exists():
                return
            if not src.exists():
                raise RuntimeError(f"源浏览器环境不存在：{src}")
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(f"{dst.name}.tmp{int(time.time())}")
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)
            ignore = shutil.ignore_patterns(
                "Singleton*", "lockfile", "*.log", ENV_META_FILE,
                "Cache", "Code Cache", "GPUCache", "ShaderCache", "GrShaderCache", "Crashpad",
            )
            shutil.copytree(src, tmp, ignore=ignore)
            tmp.rename(dst)

    def _prepare_agent_profiles(self) -> None:
        """确保每个账号使用全局 env_id 独立环境；旧环境先迁移，无法迁移时再按旧逻辑拆分。"""
        accounts = [
            a for a in list_accounts_local()
            if str(a.get("platform") or "") in ("facebook", "facebook_page", "facebook_profile")
            and str(a.get("status") or "") != "ignored"
            and not _is_avatar_url(str(a.get("page_url") or ""))
        ]
        for acct in accounts:
            try:
                env = ensure_account_env(acct, log=self.log)
                if not env:
                    continue
                target = BROWSER_ENVS_DIR / str(env["env_id"])
                if target.exists() and not (target / ENV_META_FILE).exists():
                    write_env_meta(target, env)
            except Exception as exc:
                self.log(f"[环境] 账号「{acct.get('name') or acct.get('id')}」环境准备失败：{exc}")
        accounts = [
            a for a in list_accounts_local()
            if str(a.get("platform") or "") in ("facebook", "facebook_page", "facebook_profile")
            and str(a.get("status") or "") != "ignored"
            and not _is_avatar_url(str(a.get("page_url") or ""))
        ]
        by_path: dict = {}
        for acct in accounts:
            try:
                p = str(account_profile_path(acct).resolve())
            except Exception:
                continue
            by_path.setdefault(p, []).append(acct)
        for path_str, group in by_path.items():
            if len(group) <= 1:
                continue
            source = Path(path_str)
            # 共享目录留给个人号（建主页用）；没有个人号时留给 id 最小的账号
            keeper = next(
                (a for a in group if str(a.get("platform") or "") == "facebook_profile"),
                min(group, key=lambda a: int(a.get("id") or 0)),
            )
            keeper_id = int(keeper.get("id") or 0)
            for acct in group:
                acct_id = int(acct.get("id") or 0)
                if acct_id == keeper_id:
                    continue
                target = FB_PROFILES_DIR / f"a{acct_id}"
                try:
                    if not target.exists():
                        self._clone_profile_dir(source, target)
                        self.log(
                            f"[工作流] 已为主页「{acct.get('name') or acct_id}」"
                            f"创建独立浏览器环境：{target.name}"
                        )
                    set_account_profile_dir(acct_id, _profile_dir_value(target))
                    self.log(
                        f"[工作流] 环境拆分：{acct.get('name') or acct_id} → {target.name}"
                        f"（原共用 {source.name}）"
                    )
                except Exception as exc:
                    self.log(f"[工作流] 复制主页环境失败 {acct.get('name') or acct_id}：{exc}")

    def _sanitize_local_accounts(self) -> None:
        """清理历史误登记：名字去掉头像后缀，头像/相册链接不当公共主页。"""
        for acct in list_accounts_local():
            if str(acct.get("platform") or "") not in ("facebook", "facebook_page"):
                continue
            acct_id = int(acct.get("id") or 0)
            name = str(acct.get("name") or "")
            url = str(acct.get("page_url") or "")
            clean = _clean_fb_name(name)
            if clean and clean != name:
                update_account_name_local(acct_id, clean)
                self.log(f"[FB] 账号名称已清洗：{name} → {clean}")
            if _is_avatar_url(url) and str(acct.get("status") or "") != "ignored":
                set_account_status(acct_id, "ignored", "头像/相册链接，不是公共主页")
                self.log(f"[FB] 已忽略非主页账号：{clean or name}（{url}）")

    def _maybe_fix_agent_profiles(self) -> None:
        """空闲时定期校正环境目录，修复历史版本留下的共用环境。"""
        if self._agent_active_slots() > 0:
            return
        now = time.time()
        if now < getattr(self, "_profile_fix_next_at", 0.0):
            return
        self._profile_fix_next_at = now + 600
        try:
            self._prepare_agent_profiles()
        except Exception as exc:
            self.log(f"[工作流] 校正浏览器环境失败：{exc}")

    def _agent_loop(self) -> None:
        if self.role == "publish":
            try:
                self._sanitize_local_accounts()
            except Exception as exc:
                self.log(f"[FB] 清理历史误登记账号失败：{exc}")
            try:
                self._prepare_agent_profiles()
            except Exception as exc:
                self.log(f"[工作流] 准备独立浏览器环境失败：{exc}")
            try:
                self._reconcile_page_names_on_startup()
            except Exception as exc:
                self.log(f"[FB] 自动核对公共主页名称失败：{exc}")
        time.sleep(5)
        while True:
            try:
                self._agent_tick()
            except Exception as exc:
                self.log(f"[工作流] 后台循环异常：{exc}")
            time.sleep(5)

    def _agent_active_slots(self) -> int:
        with self._agent_slot_lock:
            return self._agent_slots_active

    def _auto_slots_update(self, force: bool = False) -> None:
        """每天按本机配置评估并发槽位；有任务在跑时等空闲后再应用。"""
        now = time.time()
        if not force and now < getattr(self, "_slots_next_check", 0.0):
            return
        self._slots_next_check = now + 1800  # 半小时检查一次，实际每天只重算一次
        try:
            cfg = load_config()
        except Exception:
            return
        if not bool(cfg.get("auto_slots", True)):
            return
        profile = detect_device_profile()
        today = datetime.now().strftime("%Y-%m-%d")
        fingerprint = (
            f"{profile['cores']}c{profile['ram_gb']}g{int(profile['disk_free_gb'] // 10)}d"
        )
        state: dict = {}
        try:
            if SLOTS_STATE_PATH.exists():
                state = json.loads(SLOTS_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            state = {}
        if (
            not force
            and state.get("date") == today
            and state.get("fingerprint") == fingerprint
            and state.get("algo") == SLOTS_ALGO_VERSION
        ):
            return
        if self._agent_active_slots() > 0:
            self._slots_next_check = now + 120  # 正在发布，等空闲后再调整
            return
        try:
            old = max(1, min(MAX_AGENT_SLOTS, int(float(str(cfg.get("agent_slots") or 3)))))
        except Exception:
            old = 3
        slots, reason = recommend_agent_slots(profile, str(cfg.get("pc_type") or ""))
        cfg["agent_slots"] = slots
        try:
            save_config(cfg)
        except Exception:
            return
        self.cfg["agent_slots"] = slots
        try:
            SLOTS_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            SLOTS_STATE_PATH.write_text(
                json.dumps(
                    {
                        "date": today,
                        "fingerprint": fingerprint,
                        "algo": SLOTS_ALGO_VERSION,
                        "profile": profile,
                        "slots": slots,
                        "reason": reason,
                        "analyzed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass
        tail = f"（原 {old} 槽）" if old != slots else "（与当前一致）"
        self.log(f"[槽位] 设备分析：{reason} → 今日并发槽位 {slots} {tail}")
        try:
            if hasattr(self, "agent_slots_var"):
                self.ui(lambda: self.agent_slots_var.set(str(slots)))
            self.ui(self._update_agent_status)
        except Exception:
            pass

    def _spawn_agent_slot(self, kind: str, fn, label: str = "") -> None:
        """占用一个空闲槽位执行任务，并在主屏槽位条显示当前任务。"""
        with self._agent_slot_lock:
            used = set(self._agent_slot_states)
            slot = 1
            max_slots = MAX_AGENT_SLOTS
            while slot in used and slot <= max_slots:
                slot += 1
            self._agent_slot_states[slot] = (label or kind)[:36]
            self._agent_slots_active = len(self._agent_slot_states)
        self.ui(self._update_agent_status)

        def runner():
            try:
                fn()
            except Exception as exc:
                self.log(f"[工作流] {kind} 槽异常：{exc}")
            finally:
                with self._agent_slot_lock:
                    self._agent_slot_states.pop(slot, None)
                    self._agent_slots_active = len(self._agent_slot_states)
                self.ui(self._update_agent_status)

        threading.Thread(target=runner, daemon=True).start()

    def _set_account_cooldown(self, account_id: int, ok: bool) -> None:
        if not account_id:
            return
        if ok:
            policy = self._current_policy() or {}
            try:
                imin = max(1, int(policy.get("interval_min") or 10))
                imax = max(1, int(policy.get("interval_max") or 30))
                if imax < imin:
                    imin, imax = imax, imin
                wait = random.randint(imin, imax) * 60
            except Exception:
                wait = 20 * 60
        else:
            wait = 10 * 60
        with self._agent_state_lock:
            self._agent_account_next[account_id] = time.time() + wait

    def _note_outside_window(self) -> None:
        """当前不在发布时段时给出可见提示（半小时最多一次），避免被误认为卡住。"""
        now = time.time()
        if now < getattr(self, "_outside_notice_next_at", 0.0):
            self.set_status("工作流：当前不在发布时段，等待窗口开启")
            return
        self._outside_notice_next_at = now + 1800
        self.log(
            "[工作流] 当前不在发布时段（市场当地 08:00-24:00），"
            "客户端会每 5 分钟自动检查，窗口开启后继续发布"
        )
        self.set_status("工作流：当前不在发布时段，等待窗口开启")

    @staticmethod
    def _agent_wait_seconds(next_due_at, default: int = 300, cap: int = 600) -> int:
        """没有到期任务时，按服务端给出的下一条计划时间决定等待多久再领取。

        服务端时间统一为东八区字符串，这里换算成时间戳；到期前 5 秒就唤醒，
        没有任务或没有下一条计划时最多等 10 分钟，减少空转轮询消耗 D1 额度。
        """
        text = str(next_due_at or "").strip()
        if not text:
            return default
        try:
            due = datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=timezone(timedelta(hours=8))
            ).timestamp()
        except Exception:
            return default
        delta = due - time.time()
        if delta <= 0:
            return 15
        return int(max(15, min(cap, delta + 5)))

    def _agent_tick(self) -> None:
        if self.role != "publish":
            return
        cfg = load_config()
        try:
            self._auto_slots_update()
        except Exception:
            pass
        if not cfg.get("workflow_enabled") or self.busy:
            return
        if not str(cfg.get("api_token") or "").strip():
            return
        if getattr(self, "_migration_running", False):
            return
        try:
            slots = max(1, min(MAX_AGENT_SLOTS, int(float(str(cfg.get("agent_slots") or 3)))))
        except Exception:
            slots = 3
        now = time.time()
        active = self._agent_active_slots()
        if active >= slots:
            return
        # 空闲时定期检查是否有账号共用同一浏览器环境，自动拆分为独立环境
        self._maybe_fix_agent_profiles()
        # 服务端导入的账号自动下发：领取后注入 Cookie 校验并登记到本机
        if now >= self._provision_next_at and not self._provision_running and active < slots:
            # 空闲轮询降到 2 分钟一次；实际领到下发账号时会立即缩短到 10 秒继续领取
            self._provision_next_at = now + 120
            self._provision_running = True
            self._spawn_agent_slot("provision", self._agent_provision_slot_worker, "自动上号")
            active += 1
        # 服务端删除账号同步：定期拉取删除指令，自动清理本机账号、凭证和浏览器环境
        if now >= self._deletions_next_at and not self._deletions_running and active < slots:
            self._deletions_next_at = now + 600
            self._deletions_running = True
            self._spawn_agent_slot("deletions", self._agent_deletions_slot_worker, "删除同步")
            active += 1
        # 互动采集占用一个槽位，避免额外浏览器挤占 4C/8G 机器内存
        if now >= self._metrics_next_at and not self._metrics_running and active < slots:
            self._metrics_next_at = now + 3600
            self._metrics_running = True
            self._spawn_agent_slot("metrics", self._agent_metrics_slot_worker, "互动采集")
            active += 1
        if now >= self._page_jobs_next_at and not self._page_jobs_running and active < slots:
            self._page_jobs_next_at = now + 60 * 60
            self._page_jobs_running = True
            self._spawn_agent_slot("pages", self._agent_page_job_slot_worker, "创建主页")
            active += 1
        # 自动首评：到期的首评任务（含定时批量帖到点后的首评）统一由独立槽位处理
        if now >= getattr(self, "_comments_next_at", 0.0) and not getattr(self, "_comments_running", False):
            self._comments_next_at = now + 30
            if active < slots and _first_comment_queue_due_count(time.time()) > 0:
                self._comments_running = True
                self._spawn_agent_slot("comments", self._agent_comments_slot_worker, "自动首评")
                active += 1
        # 主页资料巡检已取消：头像在创建主页时处理，不再后台巡检/周期复检
        if active >= slots:
            self.ui(self._update_agent_status)
            return
        if now < getattr(self, "_agent_next_at", 0.0):
            self.ui(self._update_agent_status)
            return
        free = slots - active
        policy = self._current_policy()
        if not policy:
            self._refresh_policy()
            policy = self._current_policy()
        try:
            token = self._client_token()
        except Exception as exc:
            self.log(f"[工作流] 机器凭证不可用：{exc}")
            self._agent_next_at = now + 30
            return
        with self._agent_state_lock:
            skip_ids = [aid for aid, ts in self._agent_account_next.items() if ts > now]
        path = f"/api/agent/jobs?batch=1&limit={min(MAX_AGENT_SLOTS, free)}"
        if skip_ids:
            path += "&skip_accounts=" + ",".join(str(x) for x in sorted(skip_ids))
        try:
            res = self._api_request("GET", path, token=token)
        except Exception as exc:
            # 服务端 5xx / 断网时指数退避（10s→20s→…→最多 5 分钟），
            # 避免故障期间 10 秒一次空转，把服务端写入额度进一步打满
            self._agent_fail_streak += 1
            delay = min(300, 10 * (2 ** min(self._agent_fail_streak - 1, 5)))
            self._agent_next_at = now + delay
            self.log(f"[工作流] 领取任务失败：{exc}（{delay:.0f} 秒后重试）")
            return
        self._agent_fail_streak = 0
        env_refreshes = res.get("env_refreshes") or []
        if isinstance(env_refreshes, list) and env_refreshes and not self.busy and self._agent_active_slots() == 0:
            local_rows_cache = list_accounts_local()
            for item in env_refreshes:
                if not isinstance(item, dict):
                    continue
                env_data = item.get("env") if isinstance(item.get("env"), dict) else None
                if not env_data or not str(env_data.get("env_id") or "").strip():
                    continue
                env_id = str(env_data.get("env_id") or "").strip()
                target_server_id = int(env_data.get("account_id") or 0)
                if not target_server_id:
                    continue
                local_row = next(
                    (
                        a for a in local_rows_cache
                        if int(a.get("server_account_id") or 0) == target_server_id
                    ),
                    None,
                )
                if not local_row:
                    continue
                marker = str(env_data.get("refresh_from_source_at") or "")
                meta = read_env_meta(BROWSER_ENVS_DIR / env_id)
                if marker and str((meta or {}).get("refresh_from_source_at") or "") == marker:
                    continue
                adopt_server_env(
                    int(local_row.get("id") or 0),
                    env_data,
                    server_account_id=target_server_id,
                    source_server_account_id=int(item.get("source_account_id") or 0) or None,
                    log=self.log,
                )
        jobs = res.get("jobs") or []
        batches = res.get("batches") or []
        if not jobs and not batches:
            reason = res.get("reason")
            if reason == "outside_window":
                self._agent_next_at = now + 300
                self._note_outside_window()
            elif reason == "subscription_required":
                self._agent_next_at = now + 300
                if now >= getattr(self, "_subscription_notice_next_at", 0.0):
                    self._subscription_notice_next_at = now + 1800
                    self.log(
                        "[授权] "
                        + str(res.get("message") or "当前账号未授权或订阅已到期，请联系管理员/代理商确认授权")
                    )
                self.set_status("工作流：未授权或订阅已到期")
            else:
                # 按服务端给出的下一条计划时间精准唤醒，避免固定空转 5 分钟
                self._agent_next_at = now + self._agent_wait_seconds(res.get("next_due_at"))
            self.ui(self._update_agent_status)
            return
        self._agent_next_at = 0.0
        for batch in batches:
            if active >= slots:
                break
            active += 1
            posts = batch.get("posts") or []
            ep_title = batch.get("episode_title") or (
                posts[0].get("ep_title") if posts else ""
            ) or ""
            parts = sorted(int(p.get("part") or 1) for p in posts)
            span = f"EP{parts[0]:02d}-EP{parts[-1]:02d}" if len(parts) > 1 else (
                f"EP{parts[0]:02d}" if parts else ""
            )
            self._begin_task_log(f"批量任务 {batch.get('batch_id') or batch.get('account_id')}")
            self.log(
                f"[批量] 领取批量任务：{batch.get('account_name') or ''} · "
                f"{ep_title} {span}（{len(posts)} 集）"
            )
            self.set_status(f"批量发集 {span}")
            slot_label = f"批量 {batch.get('account_name') or ''} {span}".strip()
            self._spawn_agent_slot(
                "batch",
                lambda b=batch: self._agent_publish_batch_slot_worker(cfg, b, token),
                slot_label,
            )
        for job in jobs:
            if active >= slots:
                break
            active += 1
            job_id = job.get("id")
            ep_no = int(job.get("part") or 1)
            self._begin_task_log(f"发布任务 {job_id}")
            self.log(
                f"[工作流] 领取任务 {job_id}：{job.get('account_name') or ''} · "
                f"{job.get('ep_title') or ''} EP{ep_no:02d}"
            )
            self.set_status(f"工作流发布 EP{ep_no:02d}")
            slot_label = f"发布 {job.get('account_name') or ''} EP{ep_no:02d}".strip()
            self._spawn_agent_slot(
                "publish", lambda j=job: self._agent_publish_slot_worker(cfg, j, token), slot_label
            )
        self.ui(self._update_agent_status)

    def _agent_publish_slot_worker(self, cfg: dict, job: dict, token: str) -> None:
        account_id = int(job.get("account_id") or 0)
        ok = False
        try:
            ok = self._agent_execute(job, token, headless=bool(cfg.get("agent_headless", True)))
        finally:
            self._set_account_cooldown(account_id, ok)

    def _agent_publish_batch_slot_worker(self, cfg: dict, batch: dict, token: str) -> None:
        account_id = int(batch.get("account_id") or 0)
        ok = False
        try:
            ok = self._agent_execute_batch(
                batch, token, headless=bool(cfg.get("agent_headless", True))
            )
        finally:
            self._set_account_cooldown(account_id, ok)

    def _agent_metrics_slot_worker(self) -> None:
        try:
            self._agent_collect_metrics()
        except Exception as exc:
            self.log(f"[工作流] 互动数据采集异常：{exc}")
        try:
            self._agent_repair_post_urls()
        except Exception as exc:
            self.log(f"[工作流] 回补帖子链接异常：{exc}")
        finally:
            self._metrics_running = False

    def _agent_page_job_slot_worker(self) -> None:
        try:
            self._agent_process_page_jobs()
        except Exception as exc:
            self.log(f"[建页] 处理建页任务异常：{exc}")
        finally:
            self._page_jobs_running = False

    def _agent_profile_slot_worker(self) -> None:
        did = False
        try:
            did = self._agent_process_page_profiles()
        except Exception as exc:
            self.log(f"[巡检] 主页资料巡检异常：{exc}")
        finally:
            self._profile_running = False
            self._profile_next_at = time.time() + (300 if did else 900)

    def _report_page_profile(self, account_id: int, token: str, avatar_ok=None,
                             cover_ok=None, name: str = "", note: str = "",
                             health: str = "") -> dict:
        """回传主页资料巡检结果到服务端（头像/封面是否就绪、真实主页名、健康状态）。"""
        if not account_id:
            return {}
        payload: dict = {"note": (note or "")[:180]}
        if avatar_ok is not None:
            payload["avatar_ok"] = int(avatar_ok)
        if cover_ok is not None:
            payload["cover_ok"] = int(cover_ok)
        if name and not _is_bogus_fb_name(name):
            payload["name"] = name
        if health:
            payload["health"] = health
        try:
            res = self._api_request(
                "POST", f"/api/agent/accounts/{int(account_id)}/profile", payload, token=token
            )
            return res if isinstance(res, dict) else {}
        except Exception as exc:
            self.log(f"[巡检] 回传主页资料失败：{exc}")
            return {}

    def _download_profile_asset(self, account_id: int, kind: str, url: str) -> Path | None:
        """下载用于补全主页资料的封面素材图，失败返回 None。"""
        url = (url or "").strip()
        if not url:
            return None
        ext = os.path.splitext(urllib.parse.urlparse(url).path)[1].lower()
        if ext not in (".jpg", ".jpeg", ".png", ".webp"):
            ext = ".jpg"
        folder = BASE_DIR / ".state" / "page_assets"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"profile_{account_id}_{kind}{ext}"
        if target.exists() and target.stat().st_size >= 1024:
            return target
        tmp = target.with_suffix(target.suffix + ".part")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as fh:
                shutil.copyfileobj(resp, fh)
            if tmp.stat().st_size < 1024:
                try:
                    tmp.unlink()
                except Exception:
                    pass
                return None
            tmp.replace(target)
            return target
        except Exception as exc:
            self.log(f"[巡检] 下载{ '头像' if kind == 'avatar' else '封面' }素材失败：{exc}")
            try:
                tmp.unlink()
            except Exception:
                pass
            return None

    @staticmethod
    def _page_photo_presence(page, kind: str) -> str:
        """读取主页头像/封面结构状态（present/missing/unknown），与巡检读取共用同一套结构解析。"""
        try:
            return str(read_fb_page_photo_state(page, kind).get("state") or "unknown")
        except Exception:
            return "unknown"

    def _agent_process_page_profiles(self) -> bool:
        """主页资料巡检：补全缺失的头像/封面，并把页面真实名称回传服务端。"""
        from playwright.sync_api import sync_playwright
        try:
            token = self._client_token()
        except Exception as exc:
            self.log(f"[巡检] 机器凭证不可用：{exc}")
            return False
        try:
            res = self._api_request("GET", "/api/agent/page-profile/tasks?limit=1", token=token)
        except Exception as exc:
            self.log(f"[巡检] 获取主页巡检任务失败：{exc}")
            return False
        items = res.get("items") or []
        if not items:
            return False
        item = items[0]
        account_id = int(item.get("account_id") or 0)
        page_url = str(item.get("page_url") or "")
        account = self._agent_find_account(page_url)
        if not account and account_id:
            account = next(
                (a for a in list_accounts_local()
                 if int(a.get("server_account_id") or 0) == account_id),
                None,
            )
        if not account:
            self.log(f"[巡检] 本机找不到主页环境：{item.get('name') or page_url}")
            self._report_page_profile(account_id, token, note="本机缺少该主页环境")
            return True
        env_dir = ensure_account_profile(account, create=False)
        if not Path(env_dir).exists():
            self.log(f"[巡检] 主页环境不存在：{item.get('name') or account_id}")
            self._report_page_profile(account_id, token, note="本机缺少主页浏览器环境")
            return True
        name = str(item.get("name") or account.get("name") or "")
        self._begin_task_log("主页巡检")
        self.log(f"[巡检] 检查主页：{name}（{page_url}）")
        avatar = self._download_profile_asset(account_id, "avatar", str(item.get("avatar_url") or ""))
        cover = self._download_profile_asset(account_id, "cover", str(item.get("cover_url") or ""))
        avatar_ok = 0
        cover_ok = 0
        page_name = ""
        name_consistent = False
        health = "ok"
        notes: list = []
        cfg = load_config()
        headless = bool(cfg.get("agent_headless", True))
        with sync_playwright() as p:
            try:
                ctx = launch_fb_context(p, env_dir, account, headless=headless)
            except Exception as exc:
                self.log(f"[巡检] 打开主页环境失败：{exc}")
                self._report_page_profile(account_id, token, note=f"打开环境失败：{str(exc)[:80]}")
                return True
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                page.goto(fb_english_url(page_url), wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(4500)
                # 结构化读取：元数据 + 主区域标题（含一致性校验）+ 头像/封面图片结构
                try:
                    struct = read_fb_page_structure(page)
                except Exception:
                    struct = {}
                ident = struct.get("identity") or {}
                page_name = str(ident.get("name") or "")
                name_consistent = bool(page_name) and bool(ident.get("consistent", True))
                for warn in ident.get("warnings") or []:
                    self.log(f"[巡检] 名称校验：{warn}")
                photos = struct.get("photos") or {}
                avatar_info = photos.get("avatar") or {}
                cover_info = photos.get("cover") or {}
                state_avatar = str(avatar_info.get("state") or "unknown")
                state_cover = str(cover_info.get("state") or "unknown")
                self.log(
                    f"[巡检] 页面结构：名称={page_name or '未识别'}（来源 {ident.get('source') or '无'}）"
                    f" 头像={state_avatar}[{avatar_info.get('evidence') or '-'}]"
                    f" 封面={state_cover}[{cover_info.get('evidence') or '-'}]"
                )
                # 健康巡检：登录跳转/被限制发布/停用等异常
                try:
                    cur_url = (page.url or "").lower()
                    if any(k in cur_url for k in ("login", "checkpoint", "recover", "suspended")):
                        health = "login_required"
                    else:
                        try:
                            body_text = (page.inner_text("body") or "")[:8000].lower()
                        except Exception:
                            body_text = ""
                        restrict_words = (
                            "your account has been restricted", "your page has been restricted",
                            "we've restricted", "you can't post", "you can't publish",
                            "account restricted", "page restricted", "your account has been disabled",
                            "your account is suspended", "your page is unpublished",
                            "主頁已被限制", "主页已被限制", "已限制發佈", "已限制发布",
                            "無法發文", "无法发帖", "帳號已被停用", "账号已被停用",
                        )
                        if any(w in body_text for w in restrict_words):
                            health = "restricted"
                except Exception:
                    health = "ok"
                if health != "ok":
                    notes.append("主页受限" if health == "restricted" else "登录失效")
                need_avatar = state_avatar == "missing" or (
                    state_avatar == "unknown" and not int(item.get("avatar_ok") or 0))
                need_cover = state_cover == "missing" or (
                    state_cover == "unknown" and not int(item.get("cover_ok") or 0))
                avatar_ok = 1 if (state_avatar == "present" or (
                    state_avatar == "unknown" and int(item.get("avatar_ok") or 0))) else 0
                cover_ok = 1 if (state_cover == "present" or (
                    state_cover == "unknown" and int(item.get("cover_ok") or 0))) else 0
                if need_avatar:
                    if avatar and avatar.exists():
                        avatar_ok = 1 if self._set_page_photo(page, avatar, "avatar") else 0
                        notes.append("头像已补" if avatar_ok else "头像补全失败")
                    else:
                        notes.append("缺头像但无可下载素材")
                elif avatar_ok:
                    notes.append("头像已有")
                if need_cover:
                    page.wait_for_timeout(1200)
                    if cover and cover.exists():
                        cover_ok = 1 if self._set_page_photo(page, cover, "cover") else 0
                        notes.append("封面已补" if cover_ok else "封面补全失败")
                    else:
                        notes.append("缺封面但无可下载素材")
                elif cover_ok:
                    notes.append("封面已有")
                # 重新加载主页复检一次，避免提交失败却误报完成
                if avatar_ok or cover_ok:
                    page.wait_for_timeout(2500)
                    try:
                        page.goto(fb_english_url(page_url), wait_until="domcontentloaded", timeout=60000)
                        page.wait_for_timeout(3500)
                        after_struct = read_fb_page_structure(page)
                        after_photos = after_struct.get("photos") or {}
                        after_avatar = str((after_photos.get("avatar") or {}).get("state") or "unknown")
                        after_cover = str((after_photos.get("cover") or {}).get("state") or "unknown")
                        after_ident = after_struct.get("identity") or {}
                        if after_ident.get("name") and after_ident.get("consistent", True):
                            page_name = str(after_ident["name"])
                            name_consistent = True
                        if after_avatar == "missing":
                            avatar_ok = 0
                        elif after_avatar == "present":
                            avatar_ok = 1
                        if after_cover == "missing":
                            cover_ok = 0
                        elif after_cover == "present":
                            cover_ok = 1
                    except Exception:
                        pass
            except Exception as exc:
                notes.append(f"巡检异常：{str(exc)[:80]}")
                self.log(f"[巡检] 主页巡检异常：{exc}")
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
        note = "，".join(notes)[:180]
        self.log(
            f"[巡检] {name} 结果：头像={'✓' if avatar_ok else '×'} 封面={'✓' if cover_ok else '×'}（{note}）"
        )
        self._report_page_profile(
            account_id, token, avatar_ok, cover_ok,
            name=page_name if page_name and page_name != name and name_consistent else "",
            note=note,
            health=health,
        )
        return True

    def _agent_provision_slot_worker(self) -> None:
        try:
            self._agent_process_provision()
        except Exception as exc:
            self.log(f"[下发] 处理账号下发异常：{exc}")
        finally:
            self._provision_running = False

    def _report_provision(self, account_id: int, token: str, ok: bool,
                          name: str = "", page_url: str = "", handle: str = "",
                          error_kind: str = "", error: str = "") -> None:
        if not account_id:
            return
        try:
            self._api_request(
                "POST", f"/api/agent/provision/{int(account_id)}/result",
                {
                    "ok": bool(ok), "name": name, "page_url": page_url,
                    "handle": handle, "error_kind": error_kind, "error": error,
                },
                token=token,
            )
        except Exception as exc:
            self.log(f"[下发] 回报账号下发结果失败：{exc}")

    def _agent_process_provision(self) -> None:
        """领取服务端下发的 FB 账号，注入 Cookie 校验登录态并自动登记/绑定本机。"""
        try:
            token = self._client_token()
        except Exception as exc:
            self.log(f"[下发] 机器凭证不可用：{exc}")
            return
        try:
            res = self._api_request("GET", "/api/agent/provision?limit=1", token=token)
        except Exception as exc:
            self._provision_fail_streak += 1
            delay = min(300, 20 * (2 ** min(self._provision_fail_streak - 1, 4)))
            self._provision_next_at = time.time() + delay
            self.log(f"[下发] 获取下发账号失败：{exc}（{delay:.0f} 秒后重试）")
            return
        self._provision_fail_streak = 0
        items = res.get("items") or []
        if not items:
            return
        item = items[0]
        # 还有待下发队列时尽快领取下一个，避免批量导入账号久等
        self._provision_next_at = time.time() + 10
        account_id = int(item.get("id") or 0)
        uid = str(item.get("uid") or "")
        tail = uid[-4:] if uid else "----"
        self._begin_task_log("自动上号")
        self.log(f"[下发] 收到账号（uid 尾号 {tail}），开始注入 Cookie 校验登录态…")
        self.set_status("校验下发账号")
        rec = {
            "uid": uid,
            "password": str(item.get("password") or ""),
            "twofa": str(item.get("twofa") or ""),
            "cookie": str(item.get("cookie") or ""),
            "email": str(item.get("email") or ""),
        }
        err: dict = {}
        try:
            ids = self._import_one_account(rec, err, env_data=item.get("env"))
        except Exception as exc:
            ids = None
            err["kind"] = "other"
            err["reason"] = f"导入异常：{str(exc).splitlines()[0][:150]}"
        if not ids:
            reason = str(err.get("reason") or "登录态校验失败")
            kind = str(err.get("kind") or "login_required")
            self.log(f"[下发] uid 尾号 {tail} 校验未通过（{kind}）：{reason}")
            self._report_provision(
                account_id, token, False, error_kind=kind, error=reason
            )
            return
        all_rows = {int(a["id"]): a for a in list_accounts_local()}
        rows = [all_rows[int(aid)] for aid in ids if int(aid) in all_rows]
        try:
            submitted, bound = self._sync_accounts_to_server(rows)
            self.log(
                f"[下发] uid 尾号 {tail} 已同步服务端：提交 {submitted} 个，绑定本机 {bound} 个"
            )
        except Exception as exc:
            reason = f"同步服务端失败：{str(exc).splitlines()[0][:150]}"
            self.log(f"[下发] uid 尾号 {tail} {reason}")
            self._report_provision(
                account_id, token, False, error_kind="network", error=reason
            )
            return
        try:
            self._prepare_agent_profiles()
        except Exception as exc:
            self.log(f"[下发] 拆分主页独立环境失败：{exc}")
        fresh = next(
            (a for a in list_accounts_local() if int(a.get("id") or 0) == int(ids[0])),
            all_rows.get(int(ids[0])) or {},
        )
        self._report_provision(
            account_id, token, True,
            name=str(fresh.get("name") or ""),
            page_url=str(fresh.get("page_url") or ""),
            handle=str(fresh.get("handle") or ""),
        )
        self.log(
            f"[下发] uid 尾号 {tail} 校验通过并已在本机登记："
            f"{fresh.get('name') or ''}（本地 ID {ids[0]}）"
        )
        self.ui(self.refresh_all)

    def _agent_deletions_slot_worker(self) -> None:
        try:
            self._agent_process_deletions()
        except Exception as exc:
            self.log(f"[同步] 拉取服务端删除账号异常：{exc}")
        finally:
            self._deletions_running = False

    @staticmethod
    def _norm_fb_url(url: str) -> str:
        return str(url or "").strip().lower().rstrip("/")

    @staticmethod
    def _fb_uid_from_url(url: str) -> str:
        m = re.search(r"[?&]id=(\d+)", str(url or ""))
        return m.group(1) if m else ""

    def _match_local_deleted_accounts(self, item: dict) -> list[int]:
        """按服务端删除墓碑匹配本机账号：个人号按 uid/链接，公共主页按链接（无链接时按名称）。"""
        platform = str(item.get("platform") or "")
        is_profile = platform == "facebook_profile"
        uid = str(item.get("fb_uid") or item.get("external_id") or "").strip()
        url = self._norm_fb_url(item.get("page_url") or "")
        name = str(item.get("name") or "").strip().lower()
        matched: list[int] = []
        for row in list_accounts_local():
            row_is_profile = str(row.get("platform") or "") == "facebook_profile"
            if is_profile != row_is_profile:
                continue
            row_url = self._norm_fb_url(row.get("page_url") or "")
            row_ext = str(row.get("external_id") or "").strip()
            hit = False
            if is_profile and uid:
                if row_ext == uid or self._fb_uid_from_url(row_url) == uid:
                    hit = True
            if not hit and url and row_url and row_url == url:
                hit = True
            if not hit and not url and name and str(row.get("name") or "").strip().lower() == name:
                hit = True
            if hit:
                matched.append(int(row["id"]))
        return matched

    def _delete_local_account_full(self, account_id: int) -> None:
        """删除本机账号记录、凭证、帖子，以及不再被其他账号使用的独立浏览器环境。"""
        all_rows = list_accounts_local()
        row = next(
            (a for a in all_rows if int(a.get("id") or 0) == int(account_id)), None
        )
        if not row:
            return
        target_path = account_profile_path(row)
        used_by_other = False
        for other in all_rows:
            if int(other.get("id") or 0) == int(account_id):
                continue
            try:
                if account_profile_path(other).resolve() == target_path.resolve():
                    used_by_other = True
                    break
            except Exception:
                pass
        delete_account_local(int(account_id))
        if used_by_other:
            return
        try:
            resolved = target_path.resolve()
            # 只允许删除 fb_profiles 下的独立环境，避免误删旧版共享默认环境
            resolved.relative_to(FB_PROFILES_DIR.resolve())
            if resolved.exists():
                shutil.rmtree(resolved, ignore_errors=True)
        except Exception as exc:
            self.log(f"[同步] 清理本地浏览器环境失败（本地 ID {account_id}）：{exc}")

    def _agent_process_deletions(self) -> None:
        """拉取服务端删除指令并清理本机，处理完回报游标。"""
        token = self._client_token()
        res = self._api_request("GET", "/api/agent/deletions?limit=100", token=token)
        items = res.get("items") or []
        cursor = int(res.get("cursor") or 0)
        if not items:
            return
        removed_ids: set[int] = set()
        for item in items:
            ids = self._match_local_deleted_accounts(item)
            for aid in ids:
                if aid in removed_ids:
                    continue
                removed_ids.add(aid)
                try:
                    self._delete_local_account_full(aid)
                    label = (
                        item.get("name")
                        or item.get("page_url")
                        or (f"uid 尾号 {str(item.get('fb_uid') or '')[-4:]}" if item.get("fb_uid") else "")
                        or "-"
                    )
                    self.log(f"[同步] 服务端已删除账号，本机已清理：{label}（本地 ID {aid}）")
                except Exception as exc:
                    self.log(f"[同步] 清理本地账号失败（本地 ID {aid}）：{exc}")
        try:
            self._api_request(
                "POST", "/api/agent/deletions/ack", {"cursor": cursor}, token=token
            )
        except Exception as exc:
            self.log(f"[同步] 确认删除进度失败：{exc}")
        if removed_ids:
            self.ui(self.refresh_all)

    def _agent_run_once(self, cfg: dict) -> str:
        """手动领取并执行一条服务端任务；返回 none（无任务）/ ok（成功）/ fail（失败）。"""
        self.cfg = cfg
        try:
            token = self._client_token()
        except Exception as exc:
            self.log(f"[工作流] 机器凭证不可用：{exc}")
            return "none"
        res = self._api_request("GET", "/api/agent/jobs?limit=1", token=token)
        jobs = res.get("jobs") or []
        if not jobs:
            return "outside" if res.get("reason") == "outside_window" else "none"
        job = jobs[0]
        job_id = job.get("id")
        ep_no = int(job.get("part") or 1)
        self.log(
            f"[工作流] 领取任务 {job_id}：{job.get('account_name') or ''} · "
            f"{job.get('ep_title') or ''} EP{ep_no:02d}"
        )
        self.set_status(f"工作流发布 EP{ep_no:02d}")
        ok = self._agent_execute(job, token, headless=bool(cfg.get("agent_headless", True)))
        self._set_account_cooldown(int(job.get("account_id") or 0), ok)
        if ok:
            self.ui(self._update_agent_status)
        return "ok" if ok else "fail"

    def _agent_find_account(self, page_url: str) -> dict | None:
        target = normalize_fb_url(page_url).lower()
        if not target:
            return None
        for acct in list_accounts_local():
            url = normalize_fb_url(str(acct.get("page_url") or "")).lower()
            if url and url == target:
                return acct
        return None

    def _agent_report(self, job: dict, token: str, ok: bool,
                      post_url: str = "", error: str = "",
                      publish_at: str = "", batch: bool = False,
                      count_fail: bool = True) -> None:
        payload = {"ok": bool(ok), "post_url": post_url, "error": error}
        if publish_at:
            payload["publish_at"] = publish_at
        if batch:
            payload["batch"] = True
        if not count_fail:
            payload["count_fail"] = False
        try:
            self._api_request(
                "POST", f"/api/agent/jobs/{int(job.get('id'))}/result",
                payload, token=token,
            )
        except Exception as exc:
            self.log(f"[工作流] 回传任务结果失败：{exc}")

    def _agent_enqueue_first_comment(self, key: str, post: dict, *,
                                     account_page_url: str, account_name: str,
                                     due_ts: float, post_url: str = "") -> None:
        comment = str(post.get("first_comment") or "").strip()
        pid = int(post.get("id") or 0)
        if not comment and not pid:
            return
        task = {
            "key": key,
            "post_id": pid,
            "account_page_url": account_page_url,
            "account_name": account_name,
            "caption": str(post.get("caption") or ""),
            "link_url": str(post.get("link_url") or ""),
            "first_comment": comment,
            "post_url": str(post_url or ""),
            "due_ts": float(due_ts),
            "attempts": 0,
            "created_at": now_text(),
            "last_error": "",
        }
        _first_comment_queue_enqueue(task)
        if due_ts <= time.time() + 5:
            self.log(f"[首评] 已加入稍后重试队列（{key}）")

    def _agent_comments_slot_worker(self) -> None:
        try:
            self._process_first_comment_queue()
        except Exception as exc:
            self.log(f"[首评] 处理自动首评队列异常：{exc}")
        finally:
            self._comments_running = False
            self._comments_next_at = time.time() + 45

    def _process_first_comment_queue(self) -> None:
        """到期的链接/首评任务：先按 ?p=<post_id> 定位并回写链接，再自动发首评。"""
        from playwright.sync_api import sync_playwright

        due = _first_comment_queue_due(time.time())
        if not due:
            return
        cfg = load_config()
        headless = bool(cfg.get("agent_headless", True))
        batch = due[:6]
        self.log(f"[首评] 开始处理待发链接/首评任务 {len(batch)} 条…")
        groups: dict[str, list] = {}
        for task in batch:
            page_url = str(task.get("account_page_url") or "")
            key = str(task.get("key") or "")
            if not page_url or not key:
                _first_comment_queue_update(key, remove=True)
                continue
            groups.setdefault(page_url, []).append(task)
        if not groups:
            return
        with sync_playwright() as p:
            for page_url, tasks in groups.items():
                account = self._agent_find_account(page_url)
                if not account:
                    for task in tasks:
                        self.log(f"[首评] 放弃：本机找不到主页环境 {page_url}")
                        _first_comment_queue_update(str(task.get("key") or ""), remove=True)
                    continue
                env_dir = ensure_account_profile(account, create=False)
                if not Path(env_dir).exists():
                    for task in tasks:
                        key = str(task.get("key") or "")
                        attempts = int(task.get("attempts") or 0) + 1
                        if attempts >= 6:
                            _first_comment_queue_update(key, remove=True)
                        else:
                            _first_comment_queue_update(key, {
                                "attempts": attempts,
                                "due_ts": time.time() + 900,
                                "last_error": "本机主页浏览器环境不存在",
                            })
                    continue
                ctx = None
                try:
                    ctx = launch_fb_context(p, env_dir, account, headless=headless)
                    # 1) 尚未拿到链接的任务：按唯一短链 p=<post_id> 批量扫描主页最新 Reels
                    need_link = [
                        t for t in tasks
                        if int(t.get("post_id") or 0) > 0 and not str(t.get("post_url") or "").strip()
                    ]
                    if need_link:
                        cap_tab = None
                        captured: dict = {}
                        try:
                            cap_tab = ctx.new_page()
                            captured = self._capture_post_urls_by_pids(
                                cap_tab, page_url,
                                [{"id": int(t.get("post_id") or 0)} for t in need_link],
                                attempts=2, wait_ms=6000,
                                max_open=min(30, max(15, len(need_link) * 3 + 8)),
                            )
                        except Exception as exc:
                            self.log(f"[首评] 按唯一短链捕获帖子链接异常：{exc}")
                        finally:
                            if cap_tab is not None:
                                try:
                                    cap_tab.close()
                                except Exception:
                                    pass
                        report_items = []
                        for task in need_link:
                            pid = int(task.get("post_id") or 0)
                            url = str(captured.get(pid) or "")
                            if not url:
                                continue
                            task["post_url"] = url
                            _first_comment_queue_update(str(task.get("key") or ""), {"post_url": url})
                            report_items.append({"post_id": pid, "post_url": url, "force": True})
                            self.log(
                                f"[首评] 已按 p={pid} 捕获并回写帖子链接："
                                f"{task.get('account_name') or ''} {url[:100]}"
                            )
                        if report_items:
                            self._report_post_urls(report_items)
                    # 2) 逐条发首评；没有首评内容的任务在链接回写后直接完成
                    for task in tasks:
                        key = str(task.get("key") or "")
                        comment = str(task.get("first_comment") or "").strip()
                        attempts = int(task.get("attempts") or 0)
                        found_url = str(task.get("post_url") or "").strip()
                        if not found_url:
                            attempts += 1
                            err = "未能按唯一短链 ?p=<post_id> 定位帖子链接"
                            if attempts >= 6:
                                _first_comment_queue_update(key, remove=True)
                                self.log(
                                    f"[首评] 多次未定位到链接，标记 unresolved："
                                    f"{task.get('account_name') or ''} post_id={task.get('post_id')}"
                                )
                            else:
                                delay = 180 * min(attempts, 6)
                                _first_comment_queue_update(key, {
                                    "attempts": attempts,
                                    "due_ts": time.time() + delay,
                                    "last_error": err,
                                })
                                self.log(
                                    f"[首评] 第 {attempts} 次未定位到链接，"
                                    f"{delay // 60} 分钟后重试：post_id={task.get('post_id')}"
                                )
                            continue
                        if not comment:
                            _first_comment_queue_update(key, remove=True)
                            continue
                        tab = None
                        try:
                            tab = ctx.new_page()
                            ok = self._fb_post_first_comment(
                                tab, found_url, comment,
                                page_url=page_url,
                                page_name=str(task.get("account_name") or account.get("name") or ""),
                            )
                            if ok:
                                _first_comment_queue_update(key, remove=True)
                                self.log(
                                    f"[首评] 已发布首评：{task.get('account_name') or ''} "
                                    f"{found_url[:100]}"
                                )
                            else:
                                raise RuntimeError("评论输入或提交未成功")
                        except Exception as exc:
                            attempts += 1
                            err = str(exc).splitlines()[0][:180]
                            if attempts >= 6:
                                _first_comment_queue_update(key, remove=True)
                                self.log(
                                    f"[首评] 多次重试仍未成功，已放弃：{task.get('account_name') or ''}"
                                    f"（{err}）"
                                )
                            else:
                                delay = 180 * min(attempts, 6)
                                _first_comment_queue_update(key, {
                                    "attempts": attempts,
                                    "due_ts": time.time() + delay,
                                    "post_url": found_url,
                                    "last_error": err,
                                })
                                self.log(
                                    f"[首评] 第 {attempts} 次未成功，{delay // 60} 分钟后重试：{err}"
                                )
                        finally:
                            if tab is not None:
                                try:
                                    tab.close()
                                except Exception:
                                    pass
                except Exception as exc:
                    self.log(f"[首评] 打开主页环境处理首评失败：{exc}")
                    for task in tasks:
                        key = str(task.get("key") or "")
                        attempts = int(task.get("attempts") or 0) + 1
                        if attempts >= 6:
                            _first_comment_queue_update(key, remove=True)
                        else:
                            _first_comment_queue_update(key, {
                                "attempts": attempts,
                                "due_ts": time.time() + 600,
                                "last_error": str(exc)[:180],
                            })
                finally:
                    if ctx is not None:
                        try:
                            ctx.close()
                        except Exception:
                            pass

    def _collect_metrics_insights(self, page, ctx) -> tuple:
        """播放量兜底：点击「查看洞察」并读取弹窗中的观看/播放次数。"""
        try:
            before_pages = list(ctx.pages)
            click_res = page.evaluate(CLICK_INSIGHTS_JS)
            if not isinstance(click_res, dict) or not click_res.get("clicked"):
                cands = click_res.get("cands") if isinstance(click_res, dict) else []
                sample = " | ".join(str(x) for x in (cands or [])[:6])[:200]
                return (f"ins:nobtn {sample}", 0)
        except Exception as exc:
            return (f"ins:clickerr {str(exc)[:100]}", 0)
        clicked_desc = str(click_res.get("how") or "")[:50]
        new_pages = []
        try:
            page.wait_for_timeout(2600)
            read_page = page
            new_pages = [pg for pg in ctx.pages if pg not in before_pages]
            if new_pages:
                read_page = new_pages[-1]
                try:
                    read_page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:
                    pass
            ins = None
            for attempt in range(2):
                try:
                    ins = read_page.evaluate(READ_INSIGHTS_JS)
                except Exception:
                    page.wait_for_timeout(1200)
                    continue
                if isinstance(ins, dict) and int(ins.get("views") or 0):
                    break
                if attempt == 0:
                    page.wait_for_timeout(1600)
            if isinstance(ins, dict):
                views = int(ins.get("views") or 0)
                kind = str(ins.get("kind") or "")[:16]
                src = str(ins.get("source") or "")[:16]
                sample = str(ins.get("sample") or "")[:190]
                return (
                    f"ins:click={clicked_desc} v={views} kind={kind} src={src} sample={sample}",
                    views,
                )
            return (f"ins:click={clicked_desc} noread", 0)
        except Exception as exc:
            return (f"ins:readerr {str(exc)[:100]}", 0)
        finally:
            for pg in new_pages:
                try:
                    pg.close()
                except Exception:
                    pass

    def _agent_collect_metrics(self) -> None:
        """批量抓取已发布帖子互动数据：同一主页合并到同一个浏览器会话。"""
        from playwright.sync_api import sync_playwright

        cfg = load_config()
        headless = bool(cfg.get("agent_headless", True))
        try:
            token = self._client_token()
        except Exception as exc:
            self.log(f"[工作流] 机器凭证不可用：{exc}")
            return
        try:
            res = self._api_request(
                "GET", "/api/agent/metrics?limit=20&backfill=1&v=5", token=token
            )
        except Exception as exc:
            self.log(f"[工作流] 获取互动采集目标失败：{exc}")
            return
        items = res.get("items") or []
        if not items:
            return
        backfill_mode = str(res.get("mode") or "") == "backfill"
        groups: dict = {}
        for item in items:
            page_url = str(item.get("account_page_url") or "")
            if not page_url or not item.get("post_url"):
                continue
            groups.setdefault(page_url, []).append(item)
        if not groups:
            return
        saved = []
        with sync_playwright() as p:
            for page_url, group in groups.items():
                account = self._agent_find_account(page_url)
                if not account:
                    continue
                env_dir = ensure_account_profile(account, create=False)
                if not Path(env_dir).exists():
                    continue
                try:
                    ctx = launch_fb_context(p, env_dir, account, headless=headless)
                except Exception as exc:
                    self.log(f"[工作流] 打开主页环境采集互动失败：{exc}")
                    continue
                try:
                    for item in group:
                        url = str(item.get("post_url") or "")
                        if not url:
                            continue
                        data = None
                        page = None
                        insight_raw = ""
                        view_from = ""
                        mismatch_seen: list[str] = []
                        try:
                            page = ctx.new_page()
                            page.goto(fb_english_url(url), wait_until="domcontentloaded", timeout=60000)
                            try:
                                page.wait_for_selector(
                                    'video, div[role="main"]', timeout=15000
                                )
                            except Exception:
                                pass
                            page.wait_for_timeout(4500)
                            data = page.evaluate(METRICS_JS)
                            if isinstance(data, dict) and not any(
                                int(data.get(k) or 0)
                                for k in ("views", "likes", "comments", "shares")
                            ):
                                page.wait_for_timeout(2500)
                                retry = page.evaluate(METRICS_JS)
                                if isinstance(retry, dict):
                                    data = retry
                            if isinstance(data, dict):
                                seen = [str(x) for x in (data.get("seen_ids") or []) if str(x)]
                                target_id = str(int(item.get("post_id") or 0))
                                if seen and target_id not in seen:
                                    mismatch_seen = seen
                                elif not int(data.get("views") or 0):
                                    insight_raw, ins_views = self._collect_metrics_insights(page, ctx)
                                    if ins_views > 0:
                                        data["views"] = ins_views
                                        view_from = "insights"
                        except Exception as exc:
                            self.log(f"[工作流] 采集帖子 {item.get('post_id')} 互动失败：{exc}")
                            continue
                        finally:
                            if page is not None:
                                try:
                                    page.close()
                                except Exception:
                                    pass
                        if not isinstance(data, dict):
                            continue
                        post_id = int(item.get("post_id") or 0)
                        if mismatch_seen:
                            row = {"post_id": post_id, "views": 0, "likes": 0, "comments": 0, "shares": 0}
                            row["raw_text"] = (
                                f"v=5 skip=mismatch target={post_id} seen={','.join(mismatch_seen[:6])} | "
                                + str(data.get("raw") or "").strip()
                            )[:1200]
                            row["source"] = "fb-reel-v5-skip"
                            saved.append(row)
                            self.log(
                                f"[工作流] 帖子 {post_id} 的帖子链接指向其他内容"
                                f"（页面为 p={','.join(mismatch_seen[:3])}），跳过互动采集"
                            )
                            continue
                        row = {"post_id": post_id}
                        for key in ("views", "likes", "comments", "shares"):
                            row[key] = int(data.get(key) or 0)
                        raw_parts = [str(data.get("raw") or "").strip()]
                        if view_from:
                            raw_parts.append("vsrc=" + view_from)
                        if insight_raw:
                            raw_parts.append(insight_raw)
                        row["raw_text"] = " | ".join(raw_parts).strip()[:1200]
                        row["source"] = "fb-reel-v5"
                        if not any(row.get(k) for k in ("views", "likes", "comments", "shares")):
                            aria = str(data.get("labels") or "")[:140]
                            self.log(
                                f"[工作流] 帖子 {row['post_id']} 互动解析为空，页面文本样本："
                                f"{row['raw_text'][:160]}"
                                + (f" ｜aria: {aria}" if aria else "")
                            )
                        saved.append(row)
                        self.log(
                            f"[工作流] 互动：{item.get('title') or ''} "
                            f"EP{int(item.get('part') or 1):02d} → 赞 {row['likes']} · 评 {row['comments']}"
                            f" · 享 {row['shares']} · 看 {row['views']}"
                            + ("" if any(row.get(k) for k in ("views", "likes", "comments", "shares"))
                               else f" · 原始样本：{row['raw_text'][:120]}")
                        )
                finally:
                    try:
                        ctx.close()
                    except Exception:
                        pass
        if saved:
            try:
                self._api_request("POST", "/api/agent/metrics", {"items": saved}, token=token)
            except Exception as exc:
                self.log(f"[工作流] 上报互动数据失败：{exc}")
            else:
                # 历史补抓：本轮有实质进展且满批时，2 分钟后继续下一批，避免等满 1 小时
                if backfill_mode and len(saved) >= max(1, len(items) // 2):
                    self._metrics_next_at = time.time() + 120
                    self.log(
                        f"[工作流] 历史互动数据补抓中：本轮 {len(saved)} 条，2 分钟后继续下一批"
                    )

    def _report_post_urls(self, items: list | None = None, token: str = "",
                          unresolved: list | None = None) -> int:
        if not items and not unresolved:
            return 0
        try:
            token = token or self._client_token()
            payload: dict = {"items": items or []}
            if unresolved:
                payload["unresolved"] = unresolved
            res = self._api_request("POST", "/api/agent/post-urls", payload, token=token)
            return int(res.get("saved") or 0)
        except Exception as exc:
            self.log(f"[工作流] 上报帖子链接失败：{exc}")
            return 0

    def _agent_repair_post_urls(self) -> None:
        """按 ?p=<post_id> 唯一短链重扫主页：回补缺失/纠错并记录未解决。"""
        try:
            token = self._client_token()
        except Exception:
            return
        try:
            res = self._api_request("GET", "/api/agent/post-urls?limit=30", token=token)
        except Exception as exc:
            self.log(f"[工作流] 获取待补链接帖子失败：{exc}")
            return
        items = res.get("items") or []
        if not items:
            return
        groups: dict = {}
        for item in items:
            page_url = str(item.get("account_page_url") or "")
            if not page_url or not int(item.get("post_id") or 0):
                continue
            groups.setdefault(page_url, []).append(item)
        if not groups:
            return
        from playwright.sync_api import sync_playwright

        cfg = load_config()
        headless = bool(cfg.get("agent_headless", True))
        saved_total = 0
        unresolved_total = 0
        saved_any = False
        with sync_playwright() as p:
            for page_url, group in groups.items():
                account = self._agent_find_account(page_url)
                if not account:
                    continue
                env_dir = ensure_account_profile(account, create=False)
                if not Path(env_dir).exists():
                    continue
                try:
                    ctx = launch_fb_context(p, env_dir, account, headless=headless)
                except Exception as exc:
                    self.log(f"[工作流] 回补帖子链接打开环境失败：{exc}")
                    continue
                try:
                    page = ctx.pages[0] if ctx.pages else ctx.new_page()
                    diag: dict = {}
                    got = self._capture_post_urls_by_pids(
                        page, page_url,
                        [{"id": int(it.get("post_id") or 0)} for it in group],
                        attempts=1, wait_ms=3500,
                        max_open=min(40, max(15, len(group) + 10)),
                        debug=diag,
                    )
                    group_saved: list = []
                    group_unresolved: list = []
                    for item in group:
                        pid = int(item.get("post_id") or 0)
                        url = str(got.get(pid) or "")
                        if not url:
                            group_unresolved.append({"post_id": pid})
                            self.log(
                                f"[工作流] 帖子 {pid} 暂未按 p={pid} 定位到链接，标记 unresolved"
                                f"（{item.get('title') or ''} EP{int(item.get('part') or 1):02d}）"
                            )
                            continue
                        group_saved.append({"post_id": pid, "post_url": url, "force": True})
                        self.log(
                            f"[工作流] 链接校验回写：{item.get('title') or ''} "
                            f"EP{int(item.get('part') or 1):02d} → {url[:120]}"
                        )
                    self.log(
                        f"[工作流] 链接扫描摘要：{account.get('name') or page_url} "
                        f"目标 {len(group)}，命中 {len(group_saved)}，"
                        f"卡片 {diag.get('cards', 0)}，候选 {diag.get('links', 0)}，"
                        f"已见 p={','.join(diag.get('seen_pids') or [])[:80]}，"
                        f"样例 {(diag.get('samples') or [''])[0][:90]}"
                    )
                    if group_saved or group_unresolved:
                        saved_ok = self._report_post_urls(
                            group_saved, token=token, unresolved=group_unresolved
                        )
                        saved_total += saved_ok
                        unresolved_total += len(group_unresolved)
                        if saved_ok:
                            saved_any = True
                finally:
                    try:
                        ctx.close()
                    except Exception:
                        pass
        if saved_total or unresolved_total:
            self.log(
                f"[工作流] 帖子链接本轮处理完成：回写 {saved_total} 条，"
                f"暂未定位 {unresolved_total} 条"
            )
        if saved_any or len(items) >= 30:
            self._metrics_next_at = time.time() + 120

    def _agent_process_page_jobs(self) -> None:
        """按服务端下发的建页任务创建公共主页。"""
        if time.time() < float(getattr(self, "_page_job_cooldown_until", 0) or 0):
            return
        try:
            token = self._client_token()
        except Exception as exc:
            self.log(f"[建页] 机器凭证不可用：{exc}")
            return
        try:
            res = self._api_request("GET", "/api/agent/page-jobs?limit=1", token=token)
        except Exception as exc:
            self.log(f"[建页] 获取建页任务失败：{exc}")
            return
        items = res.get("items") or []
        if not items:
            return
        job = items[0]
        self._begin_task_log("创建主页")
        self.ui(lambda: self.status_var.set("创建公共主页"))
        try:
            self._agent_create_page(job, token)
        except Exception as exc:
            self.log(f"[建页] 执行异常：{exc}")
            self._report_page_job(int(job.get("id") or 0), "failed", token,
                                  note=f"客户端异常：{exc}")

    def _report_page_job(self, job_id: int, status: str, token: str,
                         page_url: str = "", note: str = "", page_name: str = "",
                         cooldown_min: int = 0) -> dict:
        if not job_id:
            return {}
        try:
            payload = {"status": status, "page_url": page_url, "note": note}
            if page_name:
                payload["name"] = page_name
            if cooldown_min > 0:
                payload["cooldown_min"] = int(cooldown_min)
            res = self._api_request(
                "POST", f"/api/agent/page-jobs/{job_id}/result",
                payload, token=token,
            )
            return res if isinstance(res, dict) else {}
        except Exception as exc:
            self.log(f"[建页] 回报任务 {job_id} 失败：{exc}")
            return {}

    def _agent_create_page(self, job: dict, token: str) -> None:
        """为指定个人号创建公共主页；触发验证时先上报，再留 15 分钟等人工完成。"""
        from playwright.sync_api import sync_playwright

        job_id = int(job.get("id") or 0)
        name = str(job.get("name") or "").strip()
        category = str(job.get("category") or PAGE_CATEGORY).strip()
        bio = str(job.get("bio") or "").strip()
        page_language = _normalize_drama_language(str(job.get("language") or "")) or "英语"
        city = str(job.get("city") or "").strip() or page_city_for_language(page_language)
        page_locale = str(job.get("locale") or "").strip()
        account = self._agent_find_account(str(job.get("account_page_url") or ""))
        if not name:
            self._report_page_job(job_id, "failed", token, note="任务缺少主页名称")
            return
        if not account:
            self._report_page_job(job_id, "failed", token, note="本机没有该账号的登录环境")
            return
        env_dir = ensure_account_profile(account, create=False)
        if not Path(env_dir).exists():
            self._report_page_job(job_id, "failed", token, note="本机缺少该账号的浏览器环境")
            return
        if not ensure_chromium(self.log):
            self._report_page_job(job_id, "failed", token, note="Chromium 未就绪")
            return

        # 头像和背景封面复用服务端下发的剧集封面图；下载失败不阻断建页
        avatar_path = None
        cover_path = None
        try:
            avatar_path = self._download_page_asset(job_id, "avatar", str(job.get("avatar_url") or ""))
            cover_path = self._download_page_asset(job_id, "cover", str(job.get("cover_url") or ""))
            if avatar_path or cover_path:
                self.log(
                    f"[建页] 已准备主页素材：头像={avatar_path.name if avatar_path else '无'}，"
                    f"封面={cover_path.name if cover_path else '无'}"
                )
        except Exception as exc:
            self.log(f"[建页] 下载剧集封面素材失败，跳过头像/封面设置：{exc}")

        label = account_display_name(account.get("name") or "", account.get("page_url") or "")
        self.log(
            f"[建页] 任务 #{job_id}：为「{label}」创建主页「{name}」"
            f"（语言 {page_language}，分类 {category}，城市 {city}"
            f"{f'，locale {page_locale}' if page_locale else ''}）"
        )
        result: dict | None = None
        error = ""
        verified = False
        brand_note = ""
        rate_limited_msg = ""
        with sync_playwright() as p:
            ctx = launch_fb_context(p, env_dir, account, headless=False)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                # 任务已绑定建好的主页（人工恢复/重试）：跳过新建，切到目标主页身份后直接补资料
                pre_page_url = str(job.get("page_url") or "").strip()
                if pre_page_url.startswith("http"):
                    self.log(f"[建页] 任务已绑定已建好的主页，跳过新建：{pre_page_url}")
                    try:
                        self._try_switch_to_personal(page, pre_page_url, name)
                        self.log("[建页] 已切换到目标主页身份")
                    except Exception as exc:
                        self.log(f"[建页] 切换目标主页身份异常（继续打开主页）：{exc}")
                    result = {"name": name, "url": pre_page_url,
                              "id": _fb_entity_token(pre_page_url) or ""}
                # 上一次建页后浏览器可能停留在新主页身份，先切回绑定个人账号，
                # 否则「你管理的主页」列表读不到已建好的同名主页，会误触发重复建页。
                if not result:
                    try:
                        personal_url = str(account.get("page_url") or "")
                        personal_name = str(account.get("name") or "")
                        self.log("[建页] 先确认浏览器的绑定个人账号身份…")
                        self._try_switch_to_personal(page, personal_url, personal_name)
                    except Exception as exc:
                        self.log(f"[建页] 切换个人账号身份异常（继续检查已有主页）：{exc}")
                    try:
                        before = _managed_page_links(page)
                    except Exception:
                        before = []
                    for row in before:
                        same = (row.get("name") or "").strip().lower() == name.lower()
                        if same and row.get("url"):
                            self.log(f"[建页] 已存在同名主页，直接登记：{row.get('url')}")
                            result = {"name": row.get("name") or name, "url": row.get("url"),
                                      "id": row.get("id") or ""}
                            break

                form_ok = True
                if not result:
                    # 建页表单按账号语言渲染，先统一成英文，类别与按钮文案才稳定可识别
                    try:
                        self._try_switch_fb_language_english(page)
                    except Exception as exc:
                        self.log(f"[建页] 切换英文界面失败（继续建页）：{exc}")
                if not result:
                    form_ok = self._open_create_form(
                        page, str(account.get("page_url") or ""), job_id, token)
                    if not form_ok:
                        error = "建页入口不可用：当前浏览器可能停在公共主页身份，需切回绑定个人账号"
                if not result and form_ok:
                    if "login" in (page.url or "").lower():
                        error = "FB 登录态已失效，请重新登录"
                    else:
                        self.set_status("填写主页信息")
                        self._fill_page_name(page, name)
                        if bio:
                            self._fill_page_bio(page, bio)
                        page.wait_for_timeout(800)
                        try:
                            self._click_create_page(
                                page, bio=bio, category=category, name=name,
                                avatar=avatar_path, cover=cover_path, city=city,
                            )
                        except PageCreateRateLimited:
                            raise
                        except Exception as exc:
                            # 自动推进失败时先核对主页是否其实已经建好（例如人工点了 Next/Skip），
                            # 避免明明创建成功却上报失败、改名重试导致重复建页
                            self.log(f"[建页] 提交步骤未正常完成：{exc}")
                            self.log("[建页] 正在核对主页是否已创建…")
                            recovered = self._detect_created_page(page, name, before)
                            if not recovered:
                                raise
                            result = recovered
                            self.log(f"[建页] 检测到主页实际上已创建：{recovered.get('url')}")
                        if not result:
                            self.log("[建页] 已提交创建，等待结果…")
                        deadline = time.time() + 15 * 60
                        old_urls = {str(r.get("url") or "").rstrip("/") for r in before}
                        while time.time() < deadline and not result:
                            if page.is_closed():
                                error = "浏览器已关闭，创建未完成"
                                break
                            url = page.url or ""
                            low_url = url.lower()
                            try:
                                body = (page.inner_text("body") or "")[:4000]
                            except Exception:
                                body = ""
                            low_body = body.lower()
                            rate_msg = _fb_page_rate_limit_message(page)
                            if rate_msg:
                                raise PageCreateRateLimited(rate_msg)
                            if ("checkpoint" in low_url or "/login" in low_url
                                    or "captcha" in low_body or "security check" in low_body
                                    or "确认身份" in body or "確認身分" in body):
                                if not verified:
                                    verified = True
                                    self._report_page_job(
                                        job_id, "verify_required", token,
                                        note="触发验证码/身份确认",
                                    )
                                    self.log("[建页] 触发人工验证，已上报；请在浏览器完成，最长等待 15 分钟")
                                page.wait_for_timeout(3000)
                                continue
                            page_id = _fb_entity_token(url)
                            if page_id and not self._on_create_form(page):
                                result = {"name": name, "url": url, "id": page_id}
                                break
                            if any(w in low_body for w in (
                                "your page is ready", "page created", "主頁已建立",
                                "主页已创建", "專頁已建立", "已建立專頁", "主页创建成功",
                            )):
                                page.wait_for_timeout(1500)
                                fresh = _fb_entity_token(page.url)
                                if fresh:
                                    result = {"name": name, "url": page.url, "id": fresh}
                                    break
                                try:
                                    after = _managed_page_links(page)
                                except Exception:
                                    after = []
                                for row in after:
                                    if str(row.get("url") or "").rstrip("/") not in old_urls:
                                        result = {"name": row.get("name") or name,
                                                  "url": row.get("url"),
                                                  "id": row.get("id") or ""}
                                        break
                                if not result:
                                    for row in after:
                                        if (row.get("name") or "").strip().lower() == name.lower():
                                            result = {"name": row.get("name"), "url": row.get("url"),
                                                      "id": row.get("id") or ""}
                                            break
                                if result:
                                    break
                            page.wait_for_timeout(2000)
                        if not result and not error:
                            error = "15 分钟内未完成创建"
                if result and result.get("url"):
                    # 以新建 FB 主页上读到的真实名称为准（FB 可能微调/截断名称），避免本地与服务端继续用任务名猜测
                    actual_page_name = ""
                    try:
                        page.goto(fb_english_url(str(result["url"])),
                                  wait_until="domcontentloaded", timeout=60000)
                        page.wait_for_timeout(3800)
                        actual_page_name = _read_fb_actual_page_name(page, attempts=2)
                    except Exception as exc:
                        self.log(f"[建页] 读取新主页真实名称失败（暂按任务名）：{exc}")
                    if actual_page_name:
                        old_result_name = str(result.get("name") or name)
                        if actual_page_name != old_result_name:
                            self.log(
                                f"[建页] 已读取新主页真实名称：{actual_page_name}"
                                f"（任务名：{name}）"
                            )
                        result["name"] = actual_page_name
                if result and result.get("url") and (avatar_path or cover_path):
                    try:
                        self.set_status("设置主页头像和封面")
                        brand_note = self._apply_page_branding(
                            page, str(result["url"]), avatar_path, cover_path
                        )
                        if brand_note:
                            self.log(f"[建页] 主页素材：{brand_note}")
                    except Exception as exc:
                        self.log(f"[建页] 设置头像/封面失败（不影响建页）：{exc}")
            except PageCreateRateLimited as exc:
                rate_limited_msg = str(exc) or "Facebook 限制近期创建公共主页数量"
                error = f"FB 限制建页频率：{rate_limited_msg}"
                self.log(f"[建页] {error}")
                try:
                    shot_dir = BASE_DIR / ".state" / "screenshots"
                    shot_dir.mkdir(parents=True, exist_ok=True)
                    shot = shot_dir / f"page_job_{job_id}_{int(time.time())}.png"
                    page.screenshot(path=str(shot))
                    self.log(f"[建页] 已保存截图：{shot}")
                except Exception:
                    pass
            except Exception as exc:
                error = str(exc)[:300]
                try:
                    shot_dir = BASE_DIR / ".state" / "screenshots"
                    shot_dir.mkdir(parents=True, exist_ok=True)
                    shot = shot_dir / f"page_job_{job_id}_{int(time.time())}.png"
                    page.screenshot(path=str(shot))
                    self.log(f"[建页] 已保存截图：{shot}")
                except Exception:
                    pass
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass

        if result and result.get("url"):
            page_url = str(result["url"])
            reported = False
            try:
                res = upsert_account_local(
                    "facebook_page", result.get("name") or name, page_url, "",
                    str(result.get("id") or ""),
                )
                if res.get("id"):
                    local_page_id = int(res["id"])
                    # 先回传建页结果让服务端创建全局环境，再按 env_id 复制个人号登录态
                    report_res = self._report_page_job(
                        job_id, "created", token, page_url=page_url,
                        page_name=str(result.get("name") or name),
                    )
                    reported = True
                    server_env = report_res.get("env") if isinstance(report_res, dict) else None
                    server_acc_id = int((report_res or {}).get("account_id") or 0) or None
                    if server_acc_id:
                        av_ok = 1 if "头像已设置" in brand_note else 0
                        cv_ok = 1 if "封面已设置" in brand_note else 0
                        self._report_page_profile(
                            server_acc_id, token, av_ok, cv_ok,
                            name=str(result.get("name") or ""),
                            note=f"建页后资料：{brand_note or '未设置头像/封面'}",
                        )
                    page_env = None
                    if isinstance(server_env, dict) and server_env.get("env_id"):
                        page_env = adopt_server_env(
                            local_page_id,
                            server_env,
                            server_account_id=server_acc_id,
                            source_dir=Path(env_dir),
                            log=self.log,
                        )
                    if not page_env:
                        page_env = setup_page_browser_env(
                            local_page_id, Path(env_dir), log=self.log
                        )
                    if page_env:
                        self.log(f"[建页] 主页全局环境：{local_page_id} → {page_env.name}")
                    else:
                        legacy_env = FB_PROFILES_DIR / f"a{local_page_id}"
                        try:
                            self._clone_profile_dir(Path(env_dir), legacy_env)
                            set_account_profile_dir(local_page_id, _profile_dir_value(legacy_env))
                        except Exception as exc:
                            self.log(f"[建页] 创建独立主页环境失败，沿用共享环境：{exc}")
                            set_account_profile_dir(local_page_id, env_dir)
                PAGE_CREATE_STATE.parent.mkdir(parents=True, exist_ok=True)
                PAGE_CREATE_STATE.write_text(
                    json.dumps({
                        "last_created": time.time(),
                        "account_id": int(account.get("id") or 0),
                        "name": result.get("name") or name,
                        "url": page_url,
                    }, ensure_ascii=False),
                    encoding="utf-8",
                )
                self.ui(self.refresh_all)
            except Exception as exc:
                self.log(f"[建页] 本地登记失败：{exc}")
            if not reported:
                self._report_page_job(
                    job_id, "created", token, page_url=page_url,
                    page_name=str(result.get("name") or name),
                )
            self.log(f"[建页] 完成：{result.get('name') or name} → {page_url}")
        else:
            if rate_limited_msg:
                cooldown = _fb_rate_limit_cooldown_minutes(rate_limited_msg)
                self._page_job_cooldown_until = time.time() + cooldown * 60
                self.log(
                    f"[建页] 触发 Facebook 建页频率限制，本机暂停建页任务 {cooldown} 分钟后再试"
                    f"（主页名称和任务保持不变）：{rate_limited_msg}"
                )
                self._report_page_job(
                    job_id, "rate_limited", token,
                    note=f"FB 限制建页频率，{cooldown} 分钟后自动重试：{rate_limited_msg}",
                    cooldown_min=cooldown,
                )
                self.ui(self.refresh_all)
            else:
                self._report_page_job(job_id, "failed", token, note=error or "建页未完成")
                self.log(f"[建页] 未完成：{error or '未知原因'}")

    def _download_page_asset(self, job_id: int, kind: str, url: str) -> Path | None:
        """下载服务端下发的剧集封面图（头像/背景），失败返回 None。"""
        url = (url or "").strip()
        if not url:
            return None
        ext = os.path.splitext(urllib.parse.urlparse(url).path)[1].lower()
        if ext not in (".jpg", ".jpeg", ".png", ".webp"):
            ext = ".jpg"
        folder = BASE_DIR / ".state" / "page_assets"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"job_{job_id}_{kind}{ext}"
        if target.exists() and target.stat().st_size >= 1024:
            return target
        tmp = target.with_suffix(target.suffix + ".part")
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as fh:
            shutil.copyfileobj(resp, fh)
        if tmp.stat().st_size < 1024:
            try:
                tmp.unlink()
            except Exception:
                pass
            self.log(f"[建页] 封面素材 {kind} 下载结果过小：{url}")
            return None
        tmp.replace(target)
        return target

    def _save_page_debug_shot(self, page, tag: str) -> None:
        try:
            shot_dir = BASE_DIR / ".state" / "screenshots"
            shot_dir.mkdir(parents=True, exist_ok=True)
            shot = shot_dir / f"page_brand_{tag}_{int(time.time())}.png"
            page.screenshot(path=str(shot))
            self.log(f"[建页] 已保存截图：{shot}")
        except Exception:
            pass

    def _fb_find_clickable(self, page, patterns: list, selectors: list | None = None):
        """按选择器或中英文文案查找第一个可见可点击元素。"""
        for sel in (selectors or []):
            try:
                loc = page.locator(sel)
                for i in range(min(loc.count(), 8)):
                    item = loc.nth(i)
                    if item.is_visible():
                        return item
            except Exception:
                continue
        for pat in patterns:
            for role in ("button", "menuitem", "link"):
                try:
                    loc = page.get_by_role(role, name=re.compile(pat, re.I))
                    for i in range(min(loc.count(), 8)):
                        item = loc.nth(i)
                        if item.is_visible():
                            return item
                except Exception:
                    continue
        for pat in patterns:
            try:
                loc = page.get_by_text(re.compile(pat, re.I))
                for i in range(min(loc.count(), 8)):
                    item = loc.nth(i)
                    if item.is_visible():
                        return item
            except Exception:
                continue
        return None

    def _fb_set_file_input(self, page, image: Path) -> bool:
        """直接给页面上的隐藏图片 input 赋值，避免系统文件选择框卡住。"""
        return self._fb_set_file_input_in(page, image)

    def _fb_trigger_file_chooser(self, page, trigger, image: Path) -> bool:
        """点击上传入口并把本地图片交给 Facebook；失败时兜底写隐藏 input。"""
        try:
            with page.expect_file_chooser(timeout=8000) as info:
                trigger.click(timeout=8000)
            info.value.set_files(str(image))
            return True
        except Exception:
            pass
        page.wait_for_timeout(1500)
        return self._fb_set_file_input(page, image)

    def _fb_feed_image(self, page, entry_patterns: list, image: Path) -> bool:
        """在当前弹窗/菜单中点击上传图片入口并选中本地文件。"""
        deadline = time.time() + 8
        trigger = None
        while time.time() < deadline:
            trigger = self._fb_find_clickable(page, entry_patterns)
            if trigger is not None:
                break
            page.wait_for_timeout(500)
        if trigger is None:
            return self._fb_set_file_input(page, image)
        if self._fb_trigger_file_chooser(page, trigger, image):
            return True
        # 点击后可能弹出带「选择文件/上传」按钮的二级弹窗
        page.wait_for_timeout(1500)
        second = self._fb_find_clickable(page, entry_patterns)
        if second is not None:
            try:
                with page.expect_file_chooser(timeout=8000) as info:
                    second.click(timeout=8000)
                info.value.set_files(str(image))
                return True
            except Exception:
                pass
        return self._fb_set_file_input(page, image)

    @staticmethod
    def _visible_dialogs(page) -> list:
        """返回当前可见的弹窗（最后打开的在最前面）。"""
        out = []
        try:
            dialogs = page.locator('[role="dialog"]')
            n = min(dialogs.count(), 8)
            for i in range(n - 1, -1, -1):
                dlg = dialogs.nth(i)
                try:
                    if dlg.is_visible():
                        out.append(dlg)
                except Exception:
                    continue
        except Exception:
            pass
        return out

    def _fb_set_file_input_in(self, root, image: Path) -> bool:
        """在指定容器（整页或弹窗）内给隐藏的图片 file input 赋值。"""
        try:
            inputs = root.locator('input[type="file"]')
            for i in range(inputs.count() - 1, -1, -1):
                item = inputs.nth(i)
                accept = (item.get_attribute("accept") or "").lower()
                if accept and "image" not in accept:
                    continue
                try:
                    item.set_input_files(str(image))
                    return True
                except Exception:
                    continue
        except Exception:
            pass
        return False

    def _robust_click(self, page, target, timeout: int = 5000) -> bool:
        """点击元素：普通点击失败时依次尝试强制点击和 JS 点击（兼容新版卡片行）。"""
        try:
            target.scroll_into_view_if_needed(timeout=3000)
        except Exception:
            pass
        try:
            target.click(timeout=timeout)
            return True
        except Exception:
            pass
        try:
            target.click(timeout=timeout, force=True)
            return True
        except Exception:
            pass
        try:
            target.evaluate(
                """(el) => {
                  const t = (el.closest && el.closest(
                    'button,a,[role="button"],[role="link"],[role="menuitem"]')) || el;
                  if (t && t.click) { t.click(); return true; }
                  return false;
                }"""
            )
            return True
        except Exception:
            return False

    # 弹窗/菜单里的「从电脑上传 / 选择文件」等上传入口文案
    PAGE_UPLOAD_PATTERNS = [
        r"^\s*upload\s+(from\s+)?(computer|device|phone|photo|picture|image|file)\b",
        r"^\s*upload\b",
        r"^\s*(choose|select)\s+(from\s+|a\s+|new\s+)?(computer|device|photo|picture|image|file)\b",
        r"^\s*browse\b",
        r"^\s*(从电脑|從電腦|从设备|從裝置|从手机|從手機)(上传|上傳)",
        r"^\s*(上传|上傳)(照片|相片|图片|圖片|头像|頭像|封面|檔案|文件)?",
        r"^\s*(选择|選擇|选取|選取)\s*(照片|相片|图片|圖片|头像|頭像|封面|檔案|文件)",
        r"^\s*add\s+(a\s+)?(photo|picture|image)\s*$",
    ]

    def _locate_photo_control(self, page, kind: str) -> dict | None:
        """按主区域语义控件 + 标题几何定位头像/封面编辑入口，返回 {locator,label,source}。"""
        try:
            info = page.evaluate(_FB_LOCATE_PHOTO_CONTROL_JS, kind) or {}
        except Exception:
            info = {}
        if not info.get("found"):
            return None
        try:
            loc = page.locator(f'[data-wp-photo-entry="{kind}"]').first
            if loc.count():
                return {
                    "locator": loc,
                    "label": str(info.get("label") or ""),
                    "source": "semantic-control",
                }
        except Exception:
            pass
        return None

    def _photo_hover_points(self, page, kind: str) -> list:
        """从头像/封面真实图片或标题几何计算悬停点，用于唤出悬停后才出现的编辑入口。"""
        points: list = []
        try:
            struct = read_fb_page_structure(page)
            snap = struct.get("snap") or {}
            heading = snap.get("heading") or None
            photo = (struct.get("photos") or {}).get(kind) or {}
            img = photo.get("image") or None
            if img:
                points.append((float(img.get("cx") or 0), float(img.get("cy") or 0)))
            if heading:
                hl = float(heading.get("left") or 0)
                ht = float(heading.get("top") or 0)
                hb = float(heading.get("bottom") or ht)
                if kind == "avatar":
                    points.append((max(24.0, hl - 70.0), max(24.0, (ht + hb) / 2)))
                    points.append((max(24.0, hl - 36.0), max(24.0, ht + 12.0)))
                else:
                    points.append((max(30.0, hl + 180.0), max(30.0, ht - 110.0)))
                    points.append((max(30.0, hl + 80.0), max(30.0, ht - 60.0)))
        except Exception:
            pass
        for pt in ((220.0, 330.0), (300.0, 370.0), (420.0, 300.0), (760.0, 220.0)):
            if pt not in points:
                points.append(pt)
        return points[:8]

    def _find_page_photo_entry(self, page, kind: str):
        """结构化定位头像/封面编辑入口：先找语义控件，再悬停对应槽位重试。"""
        found = self._locate_photo_control(page, kind)
        if found:
            return found["locator"]
        for pt in self._photo_hover_points(page, kind):
            try:
                page.mouse.move(*pt)
                page.wait_for_timeout(650)
            except Exception:
                break
            found = self._locate_photo_control(page, kind)
            if found:
                return found["locator"]
        return None

    def _find_upload_trigger(self, root, patterns: list):
        """在弹窗/页面里找上传图片入口（Upload from computer / Choose file 等）。"""
        for pat in patterns:
            rx = re.compile(pat, re.I)
            for role in ("button", "menuitem", "link"):
                try:
                    loc = root.get_by_role(role, name=rx)
                    for i in range(min(loc.count(), 6)):
                        item = loc.nth(i)
                        if item.is_visible():
                            return item
                except Exception:
                    continue
        for pat in patterns:
            try:
                loc = root.get_by_text(re.compile(pat, re.I))
                for i in range(min(loc.count(), 6)):
                    item = loc.nth(i)
                    if item.is_visible():
                        return item
            except Exception:
                continue
        return None

    def _click_and_choose(self, page, trigger, image: Path, timeout: int = 2500) -> bool:
        """点击上传入口并接收文件选择器；未弹出选择器返回 False。"""
        try:
            with page.expect_file_chooser(timeout=timeout * 2 + 1500) as info:
                if not self._robust_click(page, trigger, timeout=timeout):
                    raise RuntimeError("点击失败")
            info.value.set_files(str(image))
            return True
        except Exception:
            return False

    def _fb_choose_photo_in_dialog(self, page, image: Path) -> bool:
        """点击入口后，在弹窗/浮层里先点上传入口进入上传流程，再选中本地文件。"""
        deadline = time.time() + 10
        while time.time() < deadline:
            dialogs = self._visible_dialogs(page)
            # 1) 弹窗内优先：先点击「Upload from computer / 选择文件」等上传入口建立上传流程，
            #    没有入口时再退回到弹窗内的隐藏 file input（避免直接写 input 但未触发 FB 上传逻辑）
            for dlg in dialogs:
                trigger = self._find_upload_trigger(dlg, self.PAGE_UPLOAD_PATTERNS)
                if trigger is not None and self._click_and_choose(page, trigger, image):
                    return True
                if self._fb_set_file_input_in(dlg, image):
                    return True
            # 2) 浮层菜单可能不是 role=dialog，退回整页找上传入口
            trigger = self._find_upload_trigger(page, self.PAGE_UPLOAD_PATTERNS)
            if trigger is not None and self._click_and_choose(page, trigger, image):
                return True
            try:
                page.wait_for_timeout(700)
            except Exception:
                break
        return False

    def _fb_confirm_photo_dialog(self, page) -> bool:
        """图片选好后点击弹窗内的裁剪/保存/完成按钮，并等待弹窗关闭。"""
        patterns = [
            r"^(Save|Done|Apply|Confirm|OK)\b",
            r"^(Save changes|Save photo|Save picture)\b",
            r"^(儲存|存檔|保存|完成|確定|确定|套用|裁剪並儲存|裁剪并保存)",
        ]
        start = time.time()
        clicked = False
        clicks = 0
        deadline = start + 18
        while time.time() < deadline:
            dialogs = self._visible_dialogs(page)
            if not dialogs:
                if clicked or (time.time() - start) > 5:
                    break
                page.wait_for_timeout(800)
                continue
            btn = None
            for dlg in dialogs:
                for pat in patterns:
                    for role in ("button", "menuitem"):
                        try:
                            loc = dlg.get_by_role(role, name=re.compile(pat, re.I))
                            for j in range(min(loc.count(), 6)):
                                item = loc.nth(j)
                                if item.is_visible() and self._is_enabled(item):
                                    btn = item
                                    break
                        except Exception:
                            continue
                        if btn is not None:
                            break
                    if btn is not None:
                        break
                if btn is not None:
                    break
            if btn is not None and clicks < 2:
                text = self._button_text(btn)
                if self._robust_click(page, btn, timeout=5000):
                    clicked = True
                    clicks += 1
                    self.log(f"[建页] 点击「{text}」保存图片")
                    page.wait_for_timeout(1800)
                    continue
            page.wait_for_timeout(900)
        # 等待弹窗真正关闭（最多约 10 秒）
        wait_deadline = time.time() + 10
        while time.time() < wait_deadline:
            if not self._visible_dialogs(page):
                break
            try:
                page.wait_for_timeout(800)
            except Exception:
                break
        return clicked

    def _wait_photo_state(self, page, kind: str, timeout: float = 8.0) -> dict:
        """轮询结构化状态直到出现真实图片（present）或超时，返回最后一次结构结果。"""
        deadline = time.time() + timeout
        last: dict = {"state": "unknown", "evidence": "timeout", "image": None, "label": ""}
        while True:
            try:
                last = read_fb_page_photo_state(page, kind)
            except Exception:
                last = {"state": "unknown", "evidence": "structure-error", "image": None, "label": ""}
            if last.get("state") == "present":
                return last
            if time.time() >= deadline:
                return last
            try:
                page.wait_for_timeout(700)
            except Exception:
                return last

    def _set_page_photo(self, page, image: Path, kind: str) -> bool:
        """设置主页头像/封面：结构化检查 → 定位入口 → 上传/保存 → 重载复核，失败给出明确日志。"""
        label = "头像" if kind == "avatar" else "封面"
        origin_url = ""
        try:
            origin_url = page.url or ""
        except Exception:
            pass
        # 状态 1：结构化检查已有真实图片则直接跳过
        try:
            current = read_fb_page_photo_state(page, kind)
        except Exception:
            current = {"state": "unknown", "evidence": "structure-error"}
        if current.get("state") == "present":
            self.log(f"[主页结构] {label}已存在（主区域真实图片），跳过设置")
            return True
        # 状态 2：定位语义控件（找不到时悬停头像/封面槽位唤出）
        found = self._locate_photo_control(page, kind)
        if found is None:
            for pt in self._photo_hover_points(page, kind):
                try:
                    page.mouse.move(*pt)
                    page.wait_for_timeout(650)
                except Exception:
                    break
                found = self._locate_photo_control(page, kind)
                if found is not None:
                    break
        if found is None:
            self.log(
                f"[主页结构] 未找到{label}编辑入口（当前状态={current.get('state')}，"
                f"依据={current.get('evidence') or '-'}）"
            )
            self._save_page_debug_shot(page, f"{kind}_entry")
            return False
        entry = found["locator"]
        entry_label = found.get("label") or label
        self.log(f"[主页结构] 点击{label}编辑入口「{entry_label}」…")
        # 状态 3：点击入口并交付文件（文件选择器优先，其次弹窗内 file input / 上传按钮）
        picked = False
        try:
            with page.expect_file_chooser(timeout=7000) as info:
                if not self._robust_click(page, entry, timeout=2500):
                    raise RuntimeError("点击入口失败")
            info.value.set_files(str(image))
            picked = True
            self.log(f"[主页结构] 已通过{label}入口直接选择图片")
        except Exception:
            picked = False
        if not picked:
            if self._fb_choose_photo_in_dialog(page, image):
                picked = True
                self.log(f"[主页结构] 已在弹窗/浮层中提交{label}图片")
        if not picked:
            self.log(f"[主页结构] {label}图片上传入口不可用，未找到文件输入/上传按钮")
            self._save_page_debug_shot(page, f"{kind}_upload")
            return False
        # 状态 4：确认裁剪/保存弹窗
        saved = self._fb_confirm_photo_dialog(page)
        if not saved:
            self.log(f"[主页结构] {label}未检测到保存按钮，按页面结构继续复核是否已自动生效")
        # 状态 5：按结构重新读取确认生效（先等待页面刷新，再重载主页轮询）
        try:
            page.wait_for_timeout(2500)
        except Exception:
            pass
        after = self._wait_photo_state(page, kind, timeout=6)
        if after.get("state") != "present" and origin_url.startswith("http"):
            try:
                page.goto(fb_english_url(origin_url), wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(4000)
                after = self._wait_photo_state(page, kind, timeout=10)
            except Exception as exc:
                self.log(f"[主页结构] 重载复核{label}失败：{exc}")
        if after.get("state") == "present":
            self.log(f"[主页结构] {label}已确认生效（主区域真实图片）")
            return True
        self.log(
            f"[主页结构] {label}未确认生效：状态={after.get('state')}，"
            f"依据={after.get('evidence') or '-'}"
        )
        self._save_page_debug_shot(page, f"{kind}_verify")
        return False

    def _apply_page_branding(self, page, page_url: str, avatar: Path | None,
                             cover: Path | None) -> str:
        """在新主页上复用剧集封面图设置头像和背景封面；失败只记录，不影响建页结果。"""
        notes = []
        try:
            page.goto(fb_english_url(page_url), wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(5000)
        except Exception as exc:
            return f"打开主页失败：{exc}"
        if avatar and avatar.exists():
            try:
                self.set_status("设置主页头像")
                self.log("[建页] 开始设置主页头像…")
                if self._set_page_photo(page, avatar, "avatar"):
                    notes.append("头像已设置")
                else:
                    notes.append("头像未设置")
            except Exception as exc:
                notes.append(f"头像设置异常：{exc}")
                self.log(f"[建页] 设置头像异常：{exc}")
        page.wait_for_timeout(1500)
        if cover and cover.exists():
            try:
                # 头像上传后可能停留在弹窗/重定向，先回到主页再设置封面
                page.goto(fb_english_url(page_url), wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(4500)
                self.set_status("设置主页封面")
                self.log("[建页] 开始设置主页封面…")
                if self._set_page_photo(page, cover, "cover"):
                    notes.append("封面已设置")
                else:
                    notes.append("封面未设置")
            except Exception as exc:
                notes.append(f"封面设置异常：{exc}")
                self.log(f"[建页] 设置封面异常：{exc}")
        # 重新打开主页核对头像/封面是否真正生效，避免上传了却未保存仍上报成功
        if notes:
            page.wait_for_timeout(2500)
            try:
                page.goto(fb_english_url(page_url), wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(4500)
                if "头像已设置" in notes and self._page_photo_presence(page, "avatar") == "missing":
                    notes = ["头像未设置" if n == "头像已设置" else n for n in notes]
                if "封面已设置" in notes and self._page_photo_presence(page, "cover") == "missing":
                    notes = ["封面未设置" if n == "封面已设置" else n for n in notes]
            except Exception as exc:
                self.log(f"[建页] 核对主页资料失败（按上传结果记录）：{exc}")
        return "，".join(notes)

    def _agent_download_video(self, job: dict) -> Path | None:
        with self._video_download_lock:
            return self._agent_download_video_locked(job)

    def _agent_download_video_locked(self, job: dict) -> Path | None:
        url = str(job.get("video_url") or "").strip()
        if not url:
            return None
        drama = re.sub(r"[^\w.\-]+", "_", str(job.get("ep_folder") or "unknown")).strip("._") or "unknown"
        part = max(1, int(job.get("part") or 1))
        ext = os.path.splitext(urllib.parse.urlparse(url).path)[1].lower() or ".mp4"
        folder = DOWNLOAD_DIR / drama
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"ep{part:02d}{ext}"
        if target.exists() and target.stat().st_size >= 1024:
            self.log(f"[工作流] 使用本地缓存视频：{target.name}")
            return target
        tmp = target.with_suffix(target.suffix + ".part")
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=180) as resp, open(tmp, "wb") as fh:
            shutil.copyfileobj(resp, fh)
        if tmp.stat().st_size < 1024:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise RuntimeError("下载的视频文件异常（过小）")
        tmp.replace(target)
        self.log(f"[工作流] 视频已下载到本地库：{target}（{human_size(target.stat().st_size)}）")
        return target

    # ---------- Meta Business Suite 批量上传 Reels（账号每日可发 >=3 条时启用）
    @staticmethod
    def _mbs_is_immediate_text(text: str) -> bool:
        t = (text or "").strip()
        return t in ("立即发布", "Publish now", "Publish Now", "马上发布")

    @staticmethod
    def _mbs_scheduled_text(text: str) -> bool:
        t = (text or "").strip()
        return (
            t.startswith("发定时帖")
            or t in ("定时发布", "排期发布", "Schedule", "Schedule post", "Schedule Post")
            or t.startswith("Schedule")
        )

    def _mbs_rows(self, page, scroll_idx: int = -1) -> list:
        try:
            rows = page.evaluate(MBS_JS_ROWS, scroll_idx)
            return rows if isinstance(rows, list) else []
        except Exception:
            return []

    def _mbs_row_matches_dt(self, row_text: str, dt: datetime) -> bool:
        """回读校验：行内日期/小时是否等于目标时间；兼容 24 小时制、AM/PM、多种日期写法。"""
        t = (row_text or "").replace("\u00a0", " ").replace("\u202f", " ")
        if not t:
            return False
        y, mo, d, h = dt.year, dt.month, dt.day, dt.hour
        date_ok = False
        for m in re.finditer(r"(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})", t):
            if (int(m.group(1)), int(m.group(2)), int(m.group(3))) == (y, mo, d):
                date_ok = True
                break
        if not date_ok:
            for m in re.finditer(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4})", t):
                a, b, yy = int(m.group(1)), int(m.group(2)), int(m.group(3))
                if yy == y and ((a, b) == (mo, d) or (b, a) == (mo, d)):
                    date_ok = True
                    break
        if not date_ok:
            for m in re.finditer(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", t):
                if (int(m.group(1)), int(m.group(2))) == (mo, d):
                    date_ok = True
                    break
        if not date_ok:
            months = {
                "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
                "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
            }
            for m in re.finditer(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})\b", t):
                mon = months.get(m.group(1)[:3].lower())
                if mon == mo and int(m.group(2)) == d:
                    date_ok = True
                    break
        if not date_ok and re.search(r"\b(?:today|tomorrow)\b|今天|明天|今日|明日", t, re.I):
            # 相对日期文案无法反推具体日期，只按小时校验
            date_ok = True
        if not date_ok:
            for m in re.finditer(r"(?<![\d/:])(\d{1,2})/(\d{1,2})(?![\d/])", t):
                a, b = int(m.group(1)), int(m.group(2))
                if (a, b) == (mo, d) or (b, a) == (mo, d):
                    date_ok = True
                    break
        if not date_ok:
            return False
        h12 = h % 12 or 12
        mark = ""
        if re.search(r"PM|pm|下午", t):
            mark = "PM"
        elif re.search(r"AM|am|上午", t):
            mark = "AM"
        for m in re.finditer(r"(?<!\d)(\d{1,2}):(\d{2})", t):
            hh, mm = int(m.group(1)), int(m.group(2))
            if mm != 0:
                continue
            if mark == "PM" and hh < 12:
                hh += 12
            elif mark == "AM" and hh == 12:
                hh = 0
            if mark:
                if hh == h:
                    return True
            elif hh == h or (h >= 13 and hh == h12):
                return True
        return False

    @staticmethod
    def _mbs_accept_cookies(page) -> None:
        for label in (
            "允许所有 Cookie", "允许所有Cookie", "全部接受", "仅允许必要 Cookie",
            "Accept all", "Accept All", "Only allow essential cookies",
        ):
            try:
                btn = page.get_by_role(
                    "button", name=re.compile(rf"^\s*{re.escape(label)}\s*$", re.I)
                )
                for i in range(min(btn.count(), 2)):
                    it = btn.nth(i)
                    if it.is_visible():
                        it.click(timeout=3000)
                        page.wait_for_timeout(500)
                        return
            except Exception:
                continue

    def _mbs_find_mbs_link(self, page, timeout: float = 25.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            for sel in MBS_LINK_SELECTORS:
                try:
                    loc = page.locator(sel)
                    cnt = min(loc.count(), 8)
                    best = None
                    best_area = float("inf")
                    for i in range(cnt):
                        it = loc.nth(i)
                        try:
                            if not it.is_visible():
                                continue
                            box = it.bounding_box()
                            if not box or box.get("width", 0) <= 0 or box.get("height", 0) <= 0:
                                continue
                            area = box["width"] * box["height"]
                            if area < best_area:
                                best_area = area
                                best = it
                        except Exception:
                            continue
                    if best is not None:
                        return best
                except Exception:
                    continue
            try:
                page.mouse.wheel(0, 600)
            except Exception:
                pass
            page.wait_for_timeout(900)
        return None

    def _mbs_resolve_asset(self, ctx, page, page_url: str, log):
        log("[批量] 打开主页查找 Meta Business Suite 资产 ID…")
        try:
            page.goto(fb_english_url(page_url), wait_until="domcontentloaded", timeout=60000)
        except Exception as exc:
            raise RuntimeError(f"打开主页资料页失败：{exc}")
        page.wait_for_timeout(2200)
        # 发布前强制检查：临时限制/验证/登录失效直接中止，不进入上传
        self._fb_assert_publish_page(page)
        self._mbs_accept_cookies(page)
        link = self._mbs_find_mbs_link(page, timeout=25.0)
        if link is None:
            try:
                texts = page.evaluate(
                    """() => [...document.querySelectorAll('a,[role=link],[role=button]')]
                        .filter(e => e.getBoundingClientRect().width > 0)
                        .map(e => (e.innerText || '').trim().slice(0, 40))
                        .filter(Boolean).slice(0, 30)"""
                )
            except Exception:
                texts = []
            raise RuntimeError(
                f"未找到主页发布入口（主页侧栏没有 Meta Business Suite 入口）：{texts[:12]}"
            )
        pages_before = {id(pg) for pg in ctx.pages}
        try:
            link.click(timeout=8000)
        except Exception:
            try:
                link.evaluate("el => el.click()")
                log("[批量] Meta Business Suite 普通点击失败，已改用元素级点击")
            except Exception as exc:
                raise RuntimeError(f"点击 Meta Business Suite 入口失败：{exc}")
        mbs_page = None
        mbs_url = ""
        deadline = time.time() + 18
        while time.time() < deadline:
            for pg in list(ctx.pages):
                try:
                    u = pg.url or ""
                except Exception:
                    continue
                if "business.facebook.com" in u:
                    if id(pg) in pages_before or len(ctx.pages) == 1:
                        mbs_page = pg
                        mbs_url = u
                        break
                    mbs_page = pg
                    mbs_url = u
                    break
            if mbs_page:
                break
            page.wait_for_timeout(500)
        if mbs_page is None:
            raise RuntimeError("点击 Meta Business Suite 后未打开管理页")
        m = re.search(r"[?&]asset_id=(\d+)", mbs_url or "")
        deadline = time.time() + 15
        while not m and time.time() < deadline:
            mbs_page.wait_for_timeout(600)
            try:
                mbs_url = mbs_page.url or ""
            except Exception:
                mbs_url = ""
            m = re.search(r"[?&]asset_id=(\d+)", mbs_url or "")
        if not m:
            try:
                html = mbs_page.content()
                m = re.search(r"asset_id[=:%3D]+(\d{5,})", html)
            except Exception:
                m = None
        if not m:
            raise RuntimeError(f"Meta Business Suite 地址里未找到 asset_id：{(mbs_url or '')[:120]}")
        asset_id = m.group(1)
        log(f"[批量] 已获取 MBS 资产 ID：{asset_id}")
        return mbs_page, asset_id

    def _mbs_has_upload_ui(self, page) -> bool:
        try:
            if page.locator('input[type="file"]').count() > 0:
                return True
        except Exception:
            pass
        try:
            if page.locator('div[contenteditable="true"]').count() > 0:
                return True
        except Exception:
            pass
        for sel in (
            'button:has-text("添加视频")', 'div[role=button]:has-text("添加视频")',
            'button:has-text("Add videos")', 'div[role=button]:has-text("Add videos")',
            'button:has-text("Add video")', 'div[role=button]:has-text("Add video")',
        ):
            try:
                loc = page.locator(sel)
                for i in range(min(loc.count(), 3)):
                    if loc.nth(i).is_visible():
                        return True
            except Exception:
                continue
        return False

    def _mbs_dismiss_overlays(self, page) -> None:
        for label in (
            "知道了", "我知道了", "关闭", "稍后", "跳过",
            "Got it", "Close", "Not now", "Skip",
        ):
            try:
                btn = page.get_by_role(
                    "button", name=re.compile(rf"^\s*{re.escape(label)}\s*$", re.I)
                )
                for i in range(min(btn.count(), 3)):
                    it = btn.nth(i)
                    if it.is_visible():
                        it.click(timeout=2500)
                        page.wait_for_timeout(400)
                        break
            except Exception:
                continue

    def _mbs_open_composer(self, ctx, page, asset_id: str, log) -> bool:
        # Meta Business Suite 批量上传页按中文界面定位（参考实现已验证）；逐条写入避免一条失败影响全部
        for cookie in (
            {"name": "locale", "value": "zh_CN", "domain": ".facebook.com", "path": "/"},
            {"name": "locale", "value": "zh_CN", "domain": ".business.facebook.com", "path": "/"},
            {"name": "locale", "value": "zh_CN", "domain": "business.facebook.com", "path": "/"},
        ):
            try:
                ctx.add_cookies([cookie])
            except Exception:
                pass
        url = (
            f"https://business.facebook.com/latest/bulk_upload_composer"
            f"?asset_id={asset_id}&locale=zh_CN"
        )
        last_err = ""
        for attempt in range(2):
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
            except Exception as exc:
                last_err = str(exc)
                log(f"[批量] 打开批量上传页失败（第{attempt + 1}次）：{exc}")
                page.wait_for_timeout(1500)
                continue
            page.wait_for_timeout(2600)
            self._mbs_dismiss_overlays(page)
            self._fb_assert_publish_page(page)
            try:
                body = page.inner_text("body") or ""
            except Exception:
                body = ""
            if any(k in body for k in (
                "处理申请时遇到问题", "處理申請時遇到問題", "Something went wrong",
                "无法加载", "出错了",
            )):
                self._mbs_dismiss_overlays(page)
                try:
                    page.reload(wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_timeout(2500)
                except Exception:
                    pass
            deadline = time.time() + 35
            while time.time() < deadline:
                if self._fb_block_problem(page) or self._fb_auth_problem(page):
                    self._fb_assert_publish_page(page)
                if self._mbs_has_upload_ui(page):
                    log("[批量] 已进入批量上传 Reels 页面")
                    return True
                page.wait_for_timeout(1000)
            last_err = "批量上传页未渲染出上传控件"
            log(f"[批量] 批量上传页未加载出上传控件（第{attempt + 1}次），重试…")
        raise RuntimeError(f"未找到主页发布框（无法进入批量上传 Reels 页面：{last_err}）")

    @staticmethod
    def _mbs_input_has_files(page) -> bool:
        try:
            return bool(page.evaluate(
                r"""() => {
                    const walk = (r) => {
                        for (const el of r.querySelectorAll('*')) {
                            if (el.tagName === 'INPUT' && el.type === 'file' &&
                                el.files && el.files.length > 0) return true;
                            if (el.shadowRoot && walk(el.shadowRoot)) return true;
                        }
                        return false;
                    };
                    return walk(document);
                }"""
            ))
        except Exception:
            return False

    def _mbs_upload_evidence(self, page, video_paths, wait_sec: float = 12.0) -> bool:
        names = [Path(str(p)).name.lower() for p in video_paths]
        deadline = time.time() + wait_sec
        while time.time() < deadline:
            if self._mbs_input_has_files(page):
                return True
            try:
                body = page.inner_text("body") or ""
                low = body.lower()
                if "%" in body or any(n and n in low for n in names):
                    return True
            except Exception:
                pass
            if self._mbs_editor_count(page) > 0 or self._mbs_rows(page, -1):
                return True
            page.wait_for_timeout(700)
        return False

    def _mbs_attach_videos(self, page, video_paths: list, log) -> bool:
        if self._mbs_input_has_files(page):
            return True
        paths = [str(x) for x in video_paths]
        # 1) 页面已有 file input：直接塞入多个本地路径
        for frame in list(page.frames):
            try:
                loc = frame.locator('input[type="file"]')
                cnt = min(loc.count(), 5)
                for i in range(cnt - 1, -1, -1):
                    try:
                        loc.nth(i).set_input_files(paths, timeout=30000)
                        if self._mbs_upload_evidence(page, video_paths, wait_sec=12):
                            log(f"[批量] 已通过文件输入框提交 {len(paths)} 个视频")
                            return True
                    except Exception:
                        continue
            except Exception:
                continue
        # 2) 点击「添加视频」并拦截文件选择框
        for label in ("添加视频", "Add videos", "Add video"):
            try:
                btn = page.get_by_role(
                    "button", name=re.compile(rf"^\s*{re.escape(label)}\s*$", re.I)
                )
                for i in range(min(btn.count(), 3)):
                    it = btn.nth(i)
                    if not it.is_visible():
                        continue
                    try:
                        with page.expect_file_chooser(timeout=10000) as fc:
                            it.click(timeout=5000)
                        fc.value.set_files(paths)
                        if self._mbs_upload_evidence(page, video_paths, wait_sec=12):
                            log(f"[批量] 已通过「{label}」提交 {len(paths)} 个视频")
                            return True
                    except Exception:
                        if self._mbs_upload_evidence(page, video_paths, wait_sec=5):
                            return True
            except Exception:
                continue
        return False

    @staticmethod
    def _mbs_editor_count(page) -> int:
        try:
            return int(page.evaluate(
                """() => [...document.querySelectorAll('div[contenteditable="true"]')]
                    .filter(e => e.getBoundingClientRect().width > 0).length"""
            ) or 0)
        except Exception:
            return 0

    def _mbs_wait_upload(self, page, count: int, log) -> None:
        log(f"[批量] 等待 {count} 个视频上传到 100%…")
        start = time.time()
        deadline = start + 1200
        zero_since = None
        last_pcts = ""
        last_progress_at = start
        last_log = 0.0
        while time.time() < deadline:
            try:
                body = page.inner_text("body") or ""
            except Exception:
                body = ""
            for marker in (
                "处理申请时遇到问题", "處理申請時遇到問題", "无法处理你的 Reels",
                "无法处理你的 Reel", "上传失败", "上傳失敗", "Something went wrong",
                "Upload failed",
            ):
                if marker.lower() in body.lower():
                    snippet = re.sub(r"\s+", " ", body)
                    idx = snippet.lower().find(marker.lower())
                    raise RuntimeError(
                        f"批量上传页报错：{snippet[max(0, idx - 20): idx + 140]}"
                    )
            pcts = re.findall(r"\d+%", body)
            ed_count = self._mbs_editor_count(page)
            done_count = body.count("100%")
            if done_count >= count and ed_count >= count:
                log("[批量] 所有视频已上传到 100%")
                return
            if not pcts and ed_count >= count and time.time() - start > 10:
                log("[批量] 上传进度已消失且视频行已就绪")
                return
            if pcts and all(p == "0%" for p in pcts):
                if zero_since is None:
                    zero_since = time.time()
                elif time.time() - zero_since > 90:
                    raise RuntimeError("视频上传一直停在 0%，疑似网络或页面异常")
            else:
                zero_since = None
            sig = ",".join(pcts)
            if sig and sig != last_pcts:
                last_pcts = sig
                last_progress_at = time.time()
            elif sig and time.time() - last_progress_at > 300:
                raise RuntimeError(f"上传进度 5 分钟无变化（{sig[:80]}）")
            nowt = time.time()
            if nowt - last_log >= 30:
                last_log = nowt
                log(f"[批量] 上传进度：{sig[:80] or '等待进度显示'}，编辑器 {ed_count}/{count} 行")
            page.wait_for_timeout(2500)
        raise RuntimeError("批量上传超时（20 分钟内未完成）")

    def _mbs_wait_editors_settled(self, page, count: int, log) -> int:
        deadline = time.time() + 90
        last_sig = None
        stable = 0
        last_cnt = 0
        no_grow_since = time.time()
        cnt = 0
        while time.time() < deadline:
            try:
                cur = page.evaluate(
                    """() => {
                        const bs = [...document.querySelectorAll('div[contenteditable="true"]')]
                            .filter(e => e.getBoundingClientRect().width > 0);
                        let acc = 0;
                        for (const b of bs) {
                            const r = b.getBoundingClientRect();
                            acc += Math.round(r.top) + Math.round(r.left);
                        }
                        return [bs.length, acc];
                    }"""
                ) or [0, 0]
                cnt, sig = int(cur[0]), int(cur[1])
            except Exception:
                page.wait_for_timeout(600)
                continue
            if cnt >= count:
                if sig == last_sig:
                    stable += 1
                else:
                    stable = 0
                    last_sig = sig
                if stable >= 2:
                    log(f"[批量] 视频行编辑器已稳定（{cnt} 行）")
                    return cnt
            if cnt > last_cnt:
                last_cnt = cnt
                no_grow_since = time.time()
            if time.time() - no_grow_since > 25 and cnt < count:
                log(f"[批量] 视频行编辑器数量停在 {cnt}/{count}，按现有行继续")
                return cnt
            page.wait_for_timeout(600)
        return cnt

    def _mbs_focus_editor(self, page, idx: int) -> bool:
        try:
            return bool(page.evaluate(
                """(i) => {
                    const bs = [...document.querySelectorAll('div[contenteditable="true"]')]
                        .filter(e => e.getBoundingClientRect().width > 0);
                    const el = bs[i];
                    if (!el) return false;
                    try { el.scrollIntoView({block: 'center', inline: 'nearest'}); } catch (e) {}
                    el.focus();
                    try {
                        const r = document.createRange();
                        r.selectNodeContents(el);
                        r.collapse(false);
                        const s = window.getSelection();
                        s.removeAllRanges();
                        s.addRange(r);
                    } catch (e) {}
                    return document.activeElement === el || el.contains(document.activeElement);
                }""",
                idx,
            ))
        except Exception:
            return False

    def _mbs_editor_texts(self, page) -> list:
        try:
            out = page.evaluate(
                """() => [...document.querySelectorAll('div[contenteditable="true"]')]
                    .filter(e => e.getBoundingClientRect().width > 0)
                    .map(e => (e.innerText || e.textContent || '').replace(/\\s+/g, ' ').trim())"""
            )
            return [str(x or "") for x in (out or [])]
        except Exception:
            return []

    def _mbs_fill_descriptions(self, page, posts: list, log) -> None:
        count = len(posts)
        ed_count = self._mbs_wait_editors_settled(page, count, log)
        if ed_count < count:
            raise RuntimeError(f"批量上传页只出现 {ed_count}/{count} 个描述框，无法填写文案")
        wanted = [
            re.sub(r"\s+", " ", str(p.get("caption") or "")).strip() for p in posts
        ]
        cdp = None
        try:
            cdp = page.context.new_cdp_session(page)
        except Exception:
            cdp = None
        try:
            for idx, caption in enumerate(wanted):
                if not caption:
                    continue
                ok = False
                for attempt in range(2):
                    if not self._mbs_focus_editor(page, idx):
                        page.wait_for_timeout(500)
                        continue
                    page.keyboard.press("Control+a")
                    page.keyboard.press("Backspace")
                    page.wait_for_timeout(120)
                    if attempt == 0 or cdp is None:
                        try:
                            page.keyboard.insert_text(caption)
                        except Exception:
                            pass
                    else:
                        try:
                            cdp.send("Input.insertText", {"text": caption})
                        except Exception:
                            try:
                                page.keyboard.insert_text(caption)
                            except Exception:
                                pass
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(450)
                    texts = self._mbs_editor_texts(page)
                    probe = wanted[idx][:24]
                    if idx < len(texts) and probe and probe in texts[idx]:
                        ok = True
                        break
                if not ok:
                    raise RuntimeError(f"第 {idx + 1} 行描述文案未填入")
                log(f"[批量] 已填描述 {idx + 1}/{count}")
        finally:
            if cdp is not None:
                try:
                    cdp.detach()
                except Exception:
                    pass
        texts = self._mbs_editor_texts(page)
        for idx, caption in enumerate(wanted):
            if not caption:
                continue
            probe = caption[:24]
            if idx >= len(texts) or probe not in texts[idx]:
                raise RuntimeError(f"发布前检查：第 {idx + 1} 行描述文案缺失")

    def _mbs_browser_wall_times(self, page, beijing_values: list) -> list:
        ms_list = []
        for raw in beijing_values:
            try:
                dt = datetime.strptime(str(raw)[:19], "%Y-%m-%d %H:%M:%S").replace(
                    tzinfo=timezone(timedelta(hours=8))
                )
                ms_list.append(int(dt.timestamp() * 1000))
            except Exception:
                ms_list.append(0)
        try:
            parts = page.evaluate(
                """(list) => list.map((ms) => {
                    const d = new Date(ms);
                    return {y: d.getFullYear(), mo: d.getMonth() + 1, day: d.getDate(),
                            h: d.getHours(), mi: d.getMinutes(), s: d.getSeconds()};
                })""",
                ms_list,
            )
            return parts if isinstance(parts, list) else []
        except Exception:
            return []

    def _mbs_build_schedule_plan(self, page, posts: list, log) -> list:
        now_ms = int(time.time() * 1000)
        raw_sched = [str(p.get("scheduled_at") or "") for p in posts]
        wall = self._mbs_browser_wall_times(page, raw_sched)
        plan = []
        prev_local: datetime | None = None
        for idx, p in enumerate(posts):
            try:
                bj_dt = datetime.strptime(raw_sched[idx][:19], "%Y-%m-%d %H:%M:%S")
            except Exception:
                bj_dt = datetime.now() + timedelta(days=1)
            planned_ms = int(
                bj_dt.replace(tzinfo=timezone(timedelta(hours=8))).timestamp() * 1000
            )
            mode = "immediate"
            local_dt = None
            publish_at = ""
            if planned_ms > now_ms + 25 * 60 * 1000 and idx < len(wall):
                w = wall[idx]
                local_planned = datetime(
                    int(w.get("y") or bj_dt.year), int(w.get("mo") or bj_dt.month),
                    int(w.get("day") or bj_dt.day), int(w.get("h") or 0),
                    int(w.get("mi") or 0), int(w.get("s") or 0),
                )
                base = local_planned.replace(minute=0, second=0, microsecond=0)
                if local_planned.minute > 0 or local_planned.second > 0:
                    base += timedelta(hours=1)
                if prev_local is not None and base <= prev_local:
                    base = prev_local + timedelta(hours=1)
                local_dt = base
                prev_local = base
                mode = "schedule"
                # 把四舍五入后的本地墙钟时间换算回北京时间（用原始计划差换算，跨日/时区偏移一致）
                offset = local_planned - bj_dt
                eff_bj = base - offset
                publish_at = eff_bj.strftime("%Y-%m-%d %H:%M:00")
            plan.append({
                "mode": mode,
                "dt": local_dt,
                "publish_at": publish_at,
                "scheduled_at": raw_sched[idx],
            })
        try:
            tzname = page.evaluate(
                "() => Intl.DateTimeFormat().resolvedOptions().timeZone || ''"
            )
        except Exception:
            tzname = ""
        imm = sum(1 for x in plan if x["mode"] == "immediate")
        sch = len(plan) - imm
        log(f"[批量] 排期计划（浏览器时区 {tzname or '未知'}）：即时发布 {imm} 条，定时发布 {sch} 条")
        return plan

    def _mbs_mouse_click_locator(self, page, loc) -> bool:
        try:
            box = loc.bounding_box()
            if box and box.get("width", 0) > 0 and box.get("height", 0) > 0:
                page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                return True
        except Exception:
            pass
        try:
            loc.click(force=True, timeout=2500)
            return True
        except Exception:
            return False

    def _mbs_esc_panel(self, page) -> None:
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
        except Exception:
            pass

    def _mbs_find_schedule_inputs(self, page):
        """在当前打开的定时弹窗里找可见的日期/小时输入框。"""
        def pick(selectors):
            for sel in selectors:
                try:
                    loc = page.locator(sel)
                    total = min(loc.count(), 4)
                except Exception:
                    continue
                for i in range(total):
                    try:
                        it = loc.nth(i)
                        if it.is_visible():
                            return it
                    except Exception:
                        continue
            return None

        date_in = pick((
            'input[placeholder*="年"]', 'input[placeholder*="year" i]',
            'input[aria-label*="日期"]', 'input[aria-label*="date" i]',
            'input[type="date"]',
        ))
        hour_in = pick((
            'input[aria-label="小时"]', 'input[aria-label*="小时"]',
            'input[aria-label*="Hour" i]', 'input[aria-label*="时间" i]',
            'input[aria-label*="Time" i]', 'input[placeholder*="小时"]',
            'input[placeholder*="hour" i]',
        ))
        return date_in, hour_in

    def _mbs_set_row_schedule(self, page, row_idx: int, dt: datetime, log) -> bool:
        date_txt = f"{dt.year}/{dt.month:02d}/{dt.day:02d}"
        iso_txt = f"{dt.year:04d}-{dt.month:02d}-{dt.day:02d}"
        hour_txt = f"{dt.hour:02d}"
        minute_txt = f"{dt.minute:02d}"
        for attempt in range(3):
            if attempt:
                log(f"[批量] 第 {row_idx + 1} 行定时未生效，重试（{attempt + 1}/3）…")
                self._mbs_esc_panel(page)
                page.wait_for_timeout(600)
            rows = self._mbs_rows(page, row_idx)
            if row_idx >= len(rows):
                page.wait_for_timeout(700)
                rows = self._mbs_rows(page, row_idx)
            if row_idx >= len(rows):
                log(f"[批量] 第 {row_idx + 1} 行未找到（当前识别 {len(rows)} 行）")
                return False
            head = rows[row_idx]
            head_txt = str(head.get("text") or "")
            head_rt = str(head.get("rowText") or "")
            # 上一轮可能已设置成功但回读时机过早，这里先认已生效，避免重复设置导致错行
            if not self._mbs_is_immediate_text(head_txt) and self._mbs_row_matches_dt(head_rt, dt):
                log(f"[批量] 第 {row_idx + 1} 行定时已是 {dt.strftime('%m-%d %H:00')}")
                return True
            try:
                page.mouse.click(float(head["x"]), float(head["y"]))
            except Exception:
                continue
            tab = None
            deadline = time.time() + 6
            while time.time() < deadline:
                try:
                    tab = page.evaluate(MBS_JS_POPUP_TAB)
                except Exception:
                    tab = None
                if tab:
                    break
                page.wait_for_timeout(400)
            if not tab:
                # 可能上一次弹窗未关，先关掉再点一次行头
                self._mbs_esc_panel(page)
                page.wait_for_timeout(300)
                try:
                    page.mouse.click(float(head["x"]), float(head["y"]))
                except Exception:
                    continue
                deadline = time.time() + 4
                while time.time() < deadline:
                    try:
                        tab = page.evaluate(MBS_JS_POPUP_TAB)
                    except Exception:
                        tab = None
                    if tab:
                        break
                    page.wait_for_timeout(400)
            if not tab:
                log(f"[批量] 第 {row_idx + 1} 行未出现定时菜单")
                continue
            try:
                page.mouse.click(float(tab["x"]), float(tab["y"]))
            except Exception:
                continue
            date_in = None
            hour_in = None
            deadline = time.time() + 10
            while time.time() < deadline:
                date_in, hour_in = self._mbs_find_schedule_inputs(page)
                if date_in is not None and hour_in is not None:
                    break
                date_in = hour_in = None
                page.wait_for_timeout(400)
            if date_in is None or hour_in is None:
                log(f"[批量] 第 {row_idx + 1} 行定时弹窗未出现日期/小时输入框")
                self._mbs_esc_panel(page)
                continue
            try:
                date_type = ""
                try:
                    date_type = str(date_in.get_attribute("type") or "").lower()
                except Exception:
                    date_type = ""
                self._mbs_mouse_click_locator(page, date_in)
                page.keyboard.press("Control+a")
                page.keyboard.type(iso_txt if date_type == "date" else date_txt)
                page.keyboard.press("Tab")
                self._mbs_mouse_click_locator(page, hour_in)
                page.keyboard.press("Control+a")
                page.keyboard.type(hour_txt)
                page.keyboard.press("Tab")
                # 若界面存在分钟输入框也同步写入（通常已向上取整为 00）
                for msel in (
                    'input[aria-label*="分钟"]', 'input[aria-label*="Minute" i]',
                ):
                    try:
                        m_in = page.locator(msel).first
                        if m_in.count() > 0 and m_in.is_visible():
                            self._mbs_mouse_click_locator(page, m_in)
                            page.keyboard.press("Control+a")
                            page.keyboard.type(minute_txt)
                            page.keyboard.press("Tab")
                            break
                    except Exception:
                        continue
                entered_ok = False
                entered_diag = ""
                try:
                    dv = (date_in.input_value() or "").strip()
                    hv = (hour_in.input_value() or "").strip()
                    dv_digits = re.sub(r"\D", "", dv)
                    month_day = {f"{dt.month:02d}{dt.day:02d}", f"{dt.day:02d}{dt.month:02d}",
                                 f"{dt.month}{dt.day}", f"{dt.day}{dt.month}"}
                    date_ok_in = bool(dv_digits) and str(dt.year) in dv_digits and any(
                        x in dv_digits for x in month_day
                    )
                    hv_digits = re.sub(r"\D", "", hv)
                    h12 = dt.hour % 12 or 12
                    hour_ok_in = hv_digits in (str(dt.hour), f"{dt.hour:02d}", str(h12))
                    entered_ok = date_ok_in and hour_ok_in
                    entered_diag = f"date={dv!r} hour={hv!r}"
                except Exception as exc:
                    entered_diag = f"读取失败：{exc}"
                if not entered_ok:
                    log(
                        f"[批量] 第 {row_idx + 1} 行输入框回读不一致（{entered_diag}，"
                        f"目标 {dt.strftime('%Y/%m/%d %H:00')}），下面以行头为准"
                    )
                upd = None
                deadline = time.time() + 4
                while time.time() < deadline:
                    try:
                        upd = page.evaluate(MBS_JS_UPDATE)
                    except Exception:
                        upd = None
                    if upd:
                        break
                    page.wait_for_timeout(300)
                if upd:
                    page.mouse.click(float(upd["x"]), float(upd["y"]))
            except Exception as exc:
                log(f"[批量] 第 {row_idx + 1} 行填写定时异常：{exc}")
            # 回读校验行头和日期/小时
            ok = False
            deadline = time.time() + 10
            while time.time() < deadline:
                cur = self._mbs_rows(page, row_idx)
                if row_idx < len(cur):
                    txt = str(cur[row_idx].get("text") or "")
                    rt = str(cur[row_idx].get("rowText") or "")
                    if not self._mbs_is_immediate_text(txt):
                        if self._mbs_row_matches_dt(rt, dt):
                            ok = True
                            break
                        if entered_ok:
                            ok = True
                            log(
                                f"[批量] 第 {row_idx + 1} 行行头显示格式不同（{txt[:30]}），"
                                "已按输入框值确认定时"
                            )
                            break
                page.wait_for_timeout(600)
            if ok:
                self._mbs_esc_panel(page)
                log(f"[批量] 第 {row_idx + 1} 行定时已设置：{dt.strftime('%m-%d %H:00')}")
                return True
            try:
                diag = page.evaluate(MBS_JS_DIAG, row_idx)
            except Exception:
                diag = {}
            log(f"[批量] 第 {row_idx + 1} 行定时回读不符：{diag}")
            try:
                snap = [
                    {"t": str(r.get("text") or "")[:24], "rt": str(r.get("rowText") or "")[:70]}
                    for r in self._mbs_rows(page, -1)
                ]
            except Exception:
                snap = []
            log(f"[批量] 当前识别到的视频行：{snap}")
            self._mbs_esc_panel(page)
        return False

    def _mbs_verify_schedule(self, page, plan: list, log) -> None:
        rows = self._mbs_rows(page, -1)
        if len(rows) < len(plan):
            raise RuntimeError(f"发布前定时检查：视频行 {len(rows)}/{len(plan)}，无法核对")
        bad = []
        for idx, item in enumerate(plan):
            txt = str(rows[idx].get("text") or "")
            rt = str(rows[idx].get("rowText") or "")
            if item["mode"] == "immediate":
                if not self._mbs_is_immediate_text(txt):
                    bad.append(idx + 1)
            else:
                if self._mbs_is_immediate_text(txt):
                    bad.append(idx + 1)
                elif not self._mbs_row_matches_dt(rt, item["dt"]):
                    # 显示格式差异（如 Tomorrow / Dec 25）不阻断发布，仅记录
                    log(
                        f"[批量] 第 {idx + 1} 行定时显示与计划不同（{txt[:30]}），按已设置继续"
                    )
        if bad:
            raise RuntimeError(f"发布前定时检查未通过：第 {bad} 行仍未按计划设置定时，已阻止发布")
        log(f"[批量] 发布前定时检查通过（{len(plan)} 行）")

    def _mbs_click_publish_coords(self, page, pub: dict, log) -> None:
        if pub.get("onTop") is False:
            log(f"[批量] 发布按钮被遮挡（{pub.get('covered') or '未知元素'}），改用元素级点击")
            try:
                page.evaluate("() => { const el = window.__mbsPubEl; if (el) el.click(); }")
                return
            except Exception:
                pass
        try:
            page.mouse.click(float(pub["x"]), float(pub["y"]))
        except Exception:
            try:
                page.evaluate("() => { const el = window.__mbsPubEl; if (el) el.click(); }")
            except Exception as exc:
                raise RuntimeError(f"点击批量发布按钮失败：{exc}")

    def _mbs_publish(self, page, log) -> None:
        labels = ["发布", "发布帖子", "发布 Reels", "发布Reels", "Publish", "Publish Reels", "排期"]
        pub = None
        deadline = time.time() + 45
        while time.time() < deadline:
            try:
                pub = page.evaluate(MBS_JS_FIND_PUBLISH, labels)
            except Exception:
                pub = None
            if pub:
                break
            page.wait_for_timeout(1000)
        if not pub:
            raise RuntimeError("未找到批量发布的「发布」按钮")
        # 等待按钮变为可用
        deadline = time.time() + 60
        while pub and pub.get("disabled") and time.time() < deadline:
            log("[批量] 发布按钮暂不可用，等待校验完成…")
            page.wait_for_timeout(2500)
            try:
                pub = page.evaluate(MBS_JS_FIND_PUBLISH, labels) or pub
            except Exception:
                pass
        if pub.get("disabled"):
            raise RuntimeError("发布按钮持续禁用，本次未提交")
        log(f"[批量] 点击发布按钮：{pub.get('text') or ''}")
        self._mbs_click_publish_coords(page, pub, log)
        click_at = time.time()
        deadline = click_at + 180
        retried = False
        while time.time() < deadline:
            try:
                state = page.evaluate(MBS_JS_PUBLISH_STATE) or {}
            except Exception:
                state = {}
            fail_text = str(state.get("fail") or "")
            if fail_text:
                close = state.get("close")
                if close:
                    try:
                        page.mouse.click(float(close["x"]), float(close["y"]))
                        page.wait_for_timeout(600)
                    except Exception:
                        pass
                raise RuntimeError(f"Facebook 未能处理全部 Reels：{fail_text[:240]}")
            done = state.get("done")
            if done:
                try:
                    page.mouse.click(float(done["x"]), float(done["y"]))
                    log("[批量] 已出现批量发布成功提示并点击完成")
                except Exception as exc:
                    log(f"[批量] 点击完成失败：{exc}")
                page.wait_for_timeout(1200)
                return
            dialogs = state.get("dialogs") or []
            try:
                cur_pub = page.evaluate(MBS_JS_FIND_PUBLISH, labels)
            except Exception:
                cur_pub = None
            if not cur_pub and not dialogs:
                page.wait_for_timeout(1500)
                try:
                    state2 = page.evaluate(MBS_JS_PUBLISH_STATE) or {}
                except Exception:
                    state2 = {}
                if state2.get("done"):
                    d = state2["done"]
                    try:
                        page.mouse.click(float(d["x"]), float(d["y"]))
                    except Exception:
                        pass
                    return
                if not state2.get("fail"):
                    log("[批量] 发布按钮已消失，按已提交处理")
                    return
            if not retried and time.time() - click_at > 30 and cur_pub and not cur_pub.get("disabled") and not dialogs:
                retried = True
                click_at = time.time()
                log("[批量] 发布 30 秒无响应，补点一次…")
                self._mbs_click_publish_coords(page, cur_pub, log)
            if dialogs and not done and not fail_text:
                txt = " | ".join(dialogs)[:160]
                log(f"[批量] 等待发布确认提示框：{txt}")
            page.wait_for_timeout(2000)
        raise RuntimeError("批量发布点击后 180 秒未出现成功/失败提示，已按未提交处理")

    # ---------- AI 标签自动标注（Facebook Reels / Meta Business Suite）
    def _ai_label_auto_on(self) -> bool:
        try:
            cfg = load_config()
            return bool(cfg.get("auto_ai_label", True))
        except Exception:
            return bool(self.cfg.get("auto_ai_label", True))

    def _ai_label_scan(self, page, scope: str = "") -> dict:
        try:
            res = page.evaluate(AI_LABEL_JS_FIND, {"scope": scope or ""})
            return res if isinstance(res, dict) else {}
        except Exception as exc:
            self.log(f"[AI标签] 扫描界面失败：{exc}")
            return {}

    def _ai_label_enable(self, page, scope: str = "", log=None, tag: str = "[AI标签]",
                         quiet: bool = False) -> bool:
        """查找并开启页面上的 AI 标签开关；支持开关、菜单项或二级确认面板。"""
        log = log or self.log
        cur_scope = scope or ""
        tried_positions: set = set()
        clicked_any = False

        def not_found(info: dict) -> bool:
            nonlocal clicked_any
            if clicked_any:
                # 点击后控件/菜单收起，按已应用处理
                log(f"{tag} 已点击 AI 标签选项")
                return True
            if not quiet:
                hints = [str(x) for x in (info.get("hints") or [])][:6]
                if hints:
                    log(f"{tag} 未找到 AI 标签开关；页面 AI 文案：{hints}")
                else:
                    log(f"{tag} 未找到 AI 标签开关")
            return False

        for _ in range(4):
            info = self._ai_label_scan(page, cur_scope)
            if not info.get("found") and cur_scope:
                page_info = self._ai_label_scan(page, "")
                if page_info.get("found"):
                    cur_scope = ""
                    info = page_info
            if not info.get("found"):
                return not_found(info)
            state = str(info.get("state") or "")
            label = str(info.get("label") or "").strip()[:60]
            if state == "on":
                log(f"{tag} AI 标签已开启（{label}）")
                return True
            try:
                x = float(info.get("x") or 0)
                y = float(info.get("y") or 0)
            except Exception:
                return False
            pos_key = (int(x // 24), int(y // 24))
            if pos_key in tried_positions:
                if not quiet:
                    log(f"{tag} AI 标签点击后仍未确认开启（{label}）")
                return False
            tried_positions.add(pos_key)
            log(f"{tag} 尝试开启 AI 标签：{label or state or '未识别文案'}")
            try:
                page.mouse.click(x, y)
                clicked_any = True
            except Exception as exc:
                log(f"{tag} 点击 AI 标签失败：{exc}")
                return False
            page.wait_for_timeout(900)
            after_scope = self._ai_label_scan(page, cur_scope)
            if after_scope.get("found") and str(after_scope.get("state") or "") == "on":
                log(f"{tag} AI 标签已开启（{str(after_scope.get('label') or '')[:60]}）")
                return True
            after_all = self._ai_label_scan(page, "")
            if after_all.get("found") and str(after_all.get("state") or "") == "on":
                log(f"{tag} AI 标签已开启（{str(after_all.get('label') or '')[:60]}）")
                return True
            if not after_scope.get("found") and not after_all.get("found"):
                log(f"{tag} AI 标签选项已应用")
                return True
            if cur_scope and not after_scope.get("found") and after_all.get("found"):
                # 点开的是行菜单/二级面板，切到全页继续寻找真正的开关
                cur_scope = ""
                continue
        return False

    def _mbs_enable_row_ai_label(self, page, idx: int, log) -> bool:
        try:
            page.evaluate(MBS_JS_TAG_ROWS)
        except Exception:
            pass
        scope = f'[data-wp-mbs-row="{idx}"]'
        tag = f"[批量] 第 {idx + 1} 行"
        if self._ai_label_enable(page, scope, log, tag, quiet=True):
            return True
        menu = self._cover_find_control(
            page,
            r'\bmore\b|\boptions?\b|\bedit\b|更多|选项|選項|操作|编辑|編輯|⋯|…|\.\.\.',
            exclude=r'caption|描述|文案|查看|view|评论|comment|分享|share|删除|delete|移除|remove|隐藏|hide|举报|report|封面|cover',
            scope=scope,
        )
        if not menu:
            return False
        log(f"{tag} 打开行菜单寻找 AI 标签：{str(menu.get('label') or '')[:30]}")
        self._cover_click_ctl(page, menu)
        page.wait_for_timeout(800)
        ok = self._ai_label_enable(page, "", log, tag, quiet=True)
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        page.wait_for_timeout(300)
        return ok

    def _mbs_set_row_ai_labels(self, page, posts: list, log) -> int:
        done = 0
        for idx, _p in enumerate(posts):
            try:
                ok = self._mbs_enable_row_ai_label(page, idx, log)
            except Exception as exc:
                ok = False
                log(f"[批量] 第 {idx + 1} 行设置 AI 标签异常：{exc}")
                try:
                    page.keyboard.press("Escape")
                except Exception:
                    pass
                page.wait_for_timeout(300)
            if ok:
                done += 1
        if done == 0:
            if self._ai_label_enable(page, "", log, "[批量] 整批"):
                log("[批量] 已按整批开关开启 AI 标签")
                return len(posts)
        return done

    def _mbs_publish_batch(self, ctx, page, batch: dict, posts: list, videos: list) -> dict:
        log = self.log
        page_url = str(batch.get("account_page_url") or "")
        account_id = int(batch.get("account_id") or 0)
        cache = load_mbs_asset_cache()
        key = str(account_id)
        entry = cache.get(key) if isinstance(cache.get(key), dict) else None
        asset_id = ""
        mbs_page = page
        if entry and entry.get("asset_id") and entry.get("page_url") == page_url:
            asset_id = str(entry.get("asset_id"))
        opened = False
        if asset_id:
            try:
                opened = self._mbs_open_composer(ctx, mbs_page, asset_id, log)
            except Exception as exc:
                if "被临时限制" in str(exc):
                    raise
                log(f"[批量] 已缓存的 MBS 资产 ID 不可用，重新解析：{exc}")
                opened = False
        if not opened:
            mbs_page, asset_id = self._mbs_resolve_asset(ctx, page, page_url, log)
            cache = load_mbs_asset_cache()
            cache[key] = {
                "asset_id": asset_id,
                "page_url": page_url,
                "updated_at": now_text(),
            }
            save_mbs_asset_cache(cache)
            self._mbs_open_composer(ctx, mbs_page, asset_id, log)
        # 上传前最后一道强制检查：任何受限/验证页都绝不触发视频上传
        self._fb_assert_publish_page(mbs_page)
        if not self._mbs_attach_videos(mbs_page, [str(v) for v in videos], log):
            raise RuntimeError("批量上传页没有接收视频文件（页面可能未加载完成或界面语言不匹配）")
        self._mbs_wait_upload(mbs_page, len(videos), log)
        self._mbs_wait_editors_settled(mbs_page, len(posts), log)
        try:
            self._mbs_set_row_covers(mbs_page, posts, log)
        except Exception as exc:
            log(f"[批量] 设置封面异常（继续发布）：{exc}")
        self._mbs_fill_descriptions(mbs_page, posts, log)
        if self._ai_label_auto_on():
            try:
                labeled = self._mbs_set_row_ai_labels(mbs_page, posts, log)
                if labeled <= 0:
                    log("[批量] 注意：未找到 AI 标签开关，本批未自动标注，请检查 Facebook 页面版式")
                elif labeled < len(posts):
                    log(f"[批量] 注意：仅 {labeled}/{len(posts)} 条已开启 AI 标签，其余未识别到开关")
                else:
                    log(f"[批量] 已为 {len(posts)} 条视频开启 AI 标签")
            except Exception as exc:
                log(f"[批量] 设置 AI 标签异常（继续发布）：{exc}")
        plan = self._mbs_build_schedule_plan(mbs_page, posts, log)
        for idx, item in enumerate(plan):
            if item["mode"] != "schedule":
                continue
            ok = self._mbs_set_row_schedule(mbs_page, idx, item["dt"], log)
            if not ok:
                rows = self._mbs_rows(mbs_page, idx)
                txt = str(rows[idx].get("text") or "") if idx < len(rows) else ""
                rt = str(rows[idx].get("rowText") or "") if idx < len(rows) else ""
                if not (idx < len(rows) and not self._mbs_is_immediate_text(txt)
                        and self._mbs_row_matches_dt(rt, item["dt"])):
                    raise RuntimeError(f"第 {idx + 1} 行定时设置失败")
        self._mbs_verify_schedule(mbs_page, plan, log)
        self._mbs_publish(mbs_page, log)
        result = {}
        for p, item in zip(posts, plan):
            result[int(p.get("id") or 0)] = str(item.get("publish_at") or "")
        return result

    def _mbs_after_publish_first_comments(self, ctx, batch: dict, posts: list,
                                          result_sched: dict, token: str = "") -> dict:
        """批量提交后的链接捕获与首评：
        - 即时发布帖：按 ?p=<post_id> 唯一短链扫描主页最新 Reels 并回写链接，再发首评；
        - 定时帖：到发布时间后由到期队列统一捕获链接、回写服务端并发首评。
        """
        urls: dict = {}
        page_url = str(batch.get("account_page_url") or "")
        page_name = str(batch.get("account_name") or "")
        immediate: list = []
        for p in posts:
            pid = int(p.get("id") or 0)
            part = int(p.get("part") or 1)
            comment = str(p.get("first_comment") or "").strip()
            publish_at = str((result_sched or {}).get(pid, "") or "")
            if publish_at:
                try:
                    due = datetime.strptime(publish_at[:19], "%Y-%m-%d %H:%M:%S").replace(
                        tzinfo=timezone(timedelta(hours=8))
                    ).timestamp() + 120
                except Exception:
                    due = time.time() + 3600
                self._agent_enqueue_first_comment(
                    f"post:{pid}", p, account_page_url=page_url, account_name=page_name,
                    due_ts=due, post_url="",
                )
                self.log(
                    f"[批量] EP{part:02d} 为定时发布，到时自动按 p={pid} 捕获帖子链接"
                    + ("并发送首评" if comment else "")
                    + f"（{publish_at} 后）"
                )
                continue
            immediate.append(p)
        if not immediate:
            return urls
        tab = None
        try:
            tab = ctx.new_page()
            urls.update(
                self._capture_post_urls_by_pids(
                    tab, page_url, immediate,
                    attempts=2, wait_ms=6000,
                    max_open=min(20, max(8, len(immediate) * 4)),
                )
            )
        except Exception as exc:
            self.log(f"[批量] 批量捕获帖子链接异常：{exc}")
        finally:
            if tab is not None:
                try:
                    tab.close()
                except Exception:
                    pass
        if urls:
            self._report_post_urls(
                [
                    {"post_id": int(pid), "post_url": str(url), "force": True}
                    for pid, url in urls.items()
                ],
                token=token,
            )
        for p in immediate:
            pid = int(p.get("id") or 0)
            part = int(p.get("part") or 1)
            comment = str(p.get("first_comment") or "").strip()
            found_url = str(urls.get(pid) or "")
            if not found_url:
                self.log(
                    f"[批量] EP{part:02d} 暂未按唯一短链 p={pid} 定位到帖子链接，稍后自动重试"
                )
                self._agent_enqueue_first_comment(
                    f"post:{pid}", p, account_page_url=page_url, account_name=page_name,
                    due_ts=time.time() + 180, post_url="",
                )
                continue
            self.log(f"[批量] EP{part:02d} 已定位帖子链接：{found_url[:110]}")
            if not comment:
                continue
            self.log(f"[批量] EP{part:02d} 发布成功，开始自动发首评…")
            ok = False
            tab = None
            try:
                tab = ctx.new_page()
                ok = self._fb_post_first_comment(
                    tab, found_url, comment,
                    page_url=page_url, page_name=page_name,
                )
            except Exception as exc:
                self.log(f"[批量] EP{part:02d} 自动首评异常（不影响主帖）：{exc}")
            finally:
                if tab is not None:
                    try:
                        tab.close()
                    except Exception:
                        pass
            if ok:
                self.log(f"[批量] EP{part:02d} 首评已发布")
            else:
                self._agent_enqueue_first_comment(
                    f"post:{pid}", p, account_page_url=page_url, account_name=page_name,
                    due_ts=time.time() + 180, post_url=found_url,
                )
        return urls

    def _agent_execute_batch(self, batch: dict, token: str, headless: bool = False) -> bool:
        from playwright.sync_api import sync_playwright

        posts = [p for p in (batch.get("posts") or []) if isinstance(p, dict)]
        account_id = int(batch.get("account_id") or 0)
        page_url = str(batch.get("account_page_url") or "")
        if not posts:
            return False

        def fail_all(message: str) -> None:
            for idx, p in enumerate(posts):
                self._agent_report(
                    p, token, False, error=message, batch=True, count_fail=(idx == 0)
                )
            self.log(
                f"[批量] 主页 {batch.get('account_name') or account_id} 批量发集失败：{message}"
            )

        if not self._ensure_chromium_ui():
            fail_all("Chromium 未就绪")
            return False
        account = self._agent_find_account(page_url)
        if not account:
            fail_all(f"本机无此主页环境：{page_url or '（空）'}")
            return False
        env_dir = ensure_account_profile(account, create=False)
        if not Path(env_dir).exists():
            fail_all(f"本机主页环境未登录：{Path(env_dir).name}")
            return False
        videos: list = []
        video_map: dict = {}
        for p in posts:
            part = max(1, int(p.get("part") or 1))
            try:
                video = self._agent_download_video(p)
                if not video:
                    raise RuntimeError("未返回视频文件")
                try:
                    cp = self._agent_prepare_reel_cover(p, part)
                except Exception as exc:
                    cp = None
                    self.log(f"[批量] EP{part:02d} 封面准备失败：{exc}")
                if not cp:
                    fail_all(f"第 {part} 集缺少封面素材，已取消批量发布")
                    return False
                p["cover_path"] = str(cp)
                videos.append(video)
                video_map[int(p.get("id") or 0)] = video
            except Exception as exc:
                fail_all(f"第 {part} 集视频/首帧封面处理失败：{exc}")
                return False

        with sync_playwright() as pw:
            try:
                ctx = launch_fb_context(pw, env_dir, account, headless=headless)
            except Exception as exc:
                fail_all(f"浏览器启动失败：{exc}")
                return False
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            immediate_urls: dict = {}
            try:
                result_sched = self._mbs_publish_batch(ctx, page, batch, posts, videos)
                try:
                    immediate_urls = self._mbs_after_publish_first_comments(
                        ctx, batch, posts, result_sched, token=token
                    )
                except Exception as exc:
                    self.log(f"[批量] 自动首评处理异常（不影响主帖）：{exc}")
            except Exception as exc:
                try:
                    shot_dir = BASE_DIR / ".state" / "screenshots"
                    shot_dir.mkdir(parents=True, exist_ok=True)
                    shot = shot_dir / (
                        f"batch_{account_id}_{int(time.time())}.png"
                    )
                    try:
                        active = None
                        for pg in ctx.pages:
                            try:
                                if "business.facebook.com" in (pg.url or ""):
                                    active = pg
                                    break
                            except Exception:
                                continue
                        (active or page).screenshot(path=str(shot))
                        self.log(f"[批量] 已保存现场截图：{shot}")
                    except Exception:
                        pass
                except Exception:
                    pass
                self.log(
                    f"[批量] 主页 {batch.get('account_name') or account_id} "
                    f"{batch.get('episode_title') or ''} 失败：{exc}"
                )
                try:
                    ctx.close()
                except Exception:
                    pass
                fail_all(str(exc))
                return False
            try:
                ctx.close()
            except Exception:
                pass

        for p in posts:
            pid = int(p.get("id") or 0)
            publish_at = str((result_sched or {}).get(pid, "") or "")
            post_url = str((immediate_urls or {}).get(pid, "") or "")
            self._agent_report(p, token, True, post_url=post_url, publish_at=publish_at, batch=True)
            try:
                self._record_agent_post(p, account, video_map.get(pid), post_url)
            except Exception:
                pass
        self.log(
            f"[批量] 已提交 {batch.get('episode_title') or ''} "
            f"共 {len(posts)} 集（主页 {batch.get('account_name') or account_id}）"
        )
        self.ui(self.refresh_all)
        return True

    def _agent_execute(self, job: dict, token: str, headless: bool = False) -> bool:
        from playwright.sync_api import sync_playwright

        page_url = str(job.get("account_page_url") or "")
        if not self._ensure_chromium_ui():
            self._agent_report(job, token, False, error="Chromium 未就绪")
            return False
        account = self._agent_find_account(page_url)
        if not account:
            self._agent_report(
                job, token, False, error=f"本机无此主页环境：{page_url or '（空）'}"
            )
            self.log(f"[工作流] 跳过：本机没有主页 {page_url} 的登录环境")
            return False
        env_dir = ensure_account_profile(account, create=False)
        if not Path(env_dir).exists():
            self._agent_report(
                job, token, False, error=f"本机主页环境未登录：{Path(env_dir).name}"
            )
            self.log(f"[工作流] 跳过：本机环境 {Path(env_dir).name} 不存在或未登录")
            return False

        video = None
        try:
            video = self._agent_download_video(job)
        except Exception as exc:
            self._agent_report(job, token, False, error=f"视频下载失败：{exc}")
            self.log(f"[工作流] 视频下载失败：{exc}")
            return False

        post = {
            "id": job.get("id"),
            "caption": job.get("caption") or "",
            "first_comment": job.get("first_comment") or "",
            "link_url": job.get("link_url") or "",
            "part": job.get("part") or 1,
            "account_page_url": page_url,
            "account_name": job.get("account_name") or "",
        }
        ep_no = int(post["part"])
        if video is not None:
            try:
                cover_path = self._agent_prepare_reel_cover(job, ep_no)
            except Exception as exc:
                cover_path = None
                self.log(f"[封面] 准备 Reel 封面失败：{exc}")
            if not cover_path:
                self._agent_report(job, token, False, error="该剧缺少封面素材，已跳过发布")
                self.log(f"[工作流] 任务 {job.get('id')} 跳过：缺少封面素材")
                return False
            post["cover_path"] = str(cover_path)
        post_url = ""
        with sync_playwright() as p:
            try:
                ctx = launch_fb_context(p, env_dir, account, headless=headless)
            except Exception as exc:
                # 浏览器起不来时立即上报失败，避免任务卡在「发布中」等到租约过期
                self._agent_report(job, token, False, error=f"浏览器启动失败：{exc}")
                self.log(f"[工作流] 浏览器启动失败：{exc}")
                return False
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                marker = self._caption_marker(post["caption"])
                pid = int(post.get("id") or 0)
                if video is not None:
                    self._last_reel_url = ""
                    self._fb_post_reel(page, post, video)
                    if self._last_reel_url:
                        # 发布后已跳到 Reel 永久链接，直接算成功，避免误判为失败后重复发布
                        post_url = self._last_reel_url
                    if not post_url:
                        try:
                            got = self._capture_post_urls_by_pids(
                                page, page_url, [post], attempts=2, wait_ms=6000, max_open=12
                            )
                            post_url = str(got.get(pid) or "")
                        except Exception as exc:
                            self.log(f"[工作流] 按 p={pid} 定位帖子链接异常：{exc}")
                    if not post_url and not self._last_reel_url and marker and not self._verify_reel_post(
                        page, page_url, marker
                    ):
                        # 对话框已正常关闭说明提交成功；列表校验可能因 Reels 卡片延迟/懒加载漏检，
                        # 不再误判失败导致恢复后重复发布，链接留给到期任务按唯一短链重试
                        self.log(
                            "[工作流] Reel 已提交，但暂未在主页列表定位到（可能仍在处理），"
                            "按已提交记录并稍后自动重试链接"
                        )
                else:
                    self._fb_post_one(page, post, None)
                    if marker and not self._verify_post_visible(page, page_url, marker):
                        raise RuntimeError("已点发布，但主页上找不到这条帖子")
                    try:
                        got = self._capture_post_urls_by_pids(
                            page, page_url, [post], attempts=2, wait_ms=6000, max_open=12
                        )
                        post_url = str(got.get(pid) or "")
                    except Exception as exc:
                        self.log(f"[工作流] 按 p={pid} 定位帖子链接异常：{exc}")
                if post_url:
                    self._report_post_urls(
                        [{"post_id": pid, "post_url": post_url, "force": True}], token=token
                    )
                comment = str(post.get("first_comment") or "").strip()
                if comment and post_url:
                    # 发布成功后自动发一条首评（带推广短链/APP 下载链接）；首评失败不影响主帖结果
                    self.log("[工作流] 发布完成，自动发送首评…")
                    comment_ok = False
                    try:
                        comment_ok = self._fb_post_first_comment(
                            page, post_url, comment,
                            page_url=page_url,
                            page_name=str(post.get("account_name") or ""),
                        )
                    except Exception as exc:
                        self.log(f"[工作流] 自动首评异常（不影响主帖）：{exc}")
                    if comment_ok:
                        self.log("[工作流] 首评已发布")
                    else:
                        self.log("[工作流] 首评未发送成功，稍后自动重试（不影响主帖结果）")
                        self._agent_enqueue_first_comment(
                            f"job:{int(job.get('id') or 0)}", post,
                            account_page_url=page_url,
                            account_name=str(post.get("account_name") or ""),
                            due_ts=time.time() + 180,
                            post_url=post_url,
                        )
                elif not post_url:
                    self.log(f"[工作流] 暂未按 p={pid} 定位到帖子链接，稍后自动重试")
                    self._agent_enqueue_first_comment(
                        f"job:{int(job.get('id') or 0)}", post,
                        account_page_url=page_url,
                        account_name=str(post.get("account_name") or ""),
                        due_ts=time.time() + 180,
                        post_url="",
                    )
            except Exception as exc:
                try:
                    shot_dir = BASE_DIR / ".state" / "screenshots"
                    shot_dir.mkdir(parents=True, exist_ok=True)
                    shot = shot_dir / f"agent_{job.get('id')}_{int(time.time())}.png"
                    page.screenshot(path=str(shot))
                    self.log(f"[工作流] 已保存截图：{shot}")
                except Exception:
                    pass
                self._agent_report(job, token, False, error=str(exc))
                self.log(f"[工作流] 任务 {job.get('id')} 失败：{exc}")
                try:
                    ctx.close()
                except Exception:
                    pass
                return False
            try:
                ctx.close()
            except Exception:
                pass

        self._agent_report(job, token, True, post_url=post_url)
        self._record_agent_post(job, account, video, post_url)
        self.log(
            f"[工作流] 已发布：{job.get('ep_title') or ''} EP{ep_no:02d}"
            + (f" · {post_url}" if post_url else "")
        )
        self.ui(self.refresh_all)
        return True

    def _record_agent_post(self, job: dict, account: dict, video: Path | None,
                           post_url: str) -> None:
        with self._local_db_lock:
            self._record_agent_post_locked(job, account, video, post_url)

    def _record_agent_post_locked(self, job: dict, account: dict, video: Path | None,
                                  post_url: str) -> None:
        """把服务端任务结果落到本地库，供视频库/发布计划查看。"""
        drama = str(job.get("ep_folder") or "").strip()
        if not drama:
            return
        try:
            res = upsert_episode_local(
                drama,
                {"title": job.get("ep_title") or drama, "promo": job.get("link_url") or ""},
            )
            ep_id = int(res.get("id") or 0)
            if not ep_id:
                return
            conn = local_db()
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO posts(episode_id,account_id,part,total,platform," +
                    "caption,first_comment,link_url,video_file,status,post_url,published_at,created_at)" +
                    " VALUES(?,?,?,1,'facebook',?,?,?,?, 'published',?,?,?)",
                    (
                        ep_id, int(account.get("id") or 0), int(job.get("part") or 1),
                        job.get("caption") or "", job.get("first_comment") or "",
                        job.get("link_url") or "", video.name if video else "",
                        post_url, now_text(), now_text(),
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception as exc:
            self.log(f"[工作流] 写入本地发布记录失败：{exc}")

    # ---------- 浏览器环境修复
    @staticmethod
    def _playwright_dir_text() -> str:
        return str(PW_BROWSERS_DIR)

    def _ensure_chromium_ui(self) -> bool:
        if ensure_chromium(self.log):
            return True
        self.ui(lambda: messagebox.showerror(
            "浏览器组件未就绪",
            "Playwright Chromium 缺失或安装不完整，无法打开浏览器。\n\n"
            "请按顺序处理：\n"
            "1. 检查网络/代理后点「修复浏览器」重试；\n"
            "2. 关闭杀毒软件后重试；\n"
            f"3. 仍失败可删除该目录后重启客户端：\n{self._playwright_dir_text()}",
        ))
        return False

    def start_repair_browser(self) -> None:
        if self.busy:
            return
        self._run("修复浏览器环境", self._repair_browser_flow)

    def _repair_browser_flow(self) -> None:
        self.log("[环境] 开始修复 Chromium（将重新下载约 150MB，请稍候）…")
        if ensure_chromium(self.log, force=True):
            self.log("[环境] 修复完成，Chromium 已可用")
            self.ui(lambda: messagebox.showinfo(
                "修复完成", "Playwright Chromium 已就绪，可以重新登录。"
            ))
        else:
            self.ui(lambda: messagebox.showerror(
                "修复失败",
                "Chromium 仍未安装成功。\n\n"
                "请检查网络/代理能否访问 Playwright 下载源，"
                "或关闭杀毒软件后重试。",
            ))

    def save_settings(self) -> None:
        cfg = load_config()
        if hasattr(self, "dramas_text"):
            cfg["dramas"] = self.dramas_text.get("1.0", "end").strip()
        if hasattr(self, "auto_speed_var"):
            cfg["auto_speedtest"] = bool(self.auto_speed_var.get())
        cfg["base_url"] = (self.base_url_var.get().strip() or DEFAULT_BASE).rstrip("/")
        old_api = str(cfg.get("api_token") or "").strip()
        old_machine = str(cfg.get("machine_name") or "").strip()
        new_api = self.api_token_var.get().strip()
        new_machine = (self.machine_var.get().strip() or MACHINE_NAME)[:64]
        cfg["api_token"] = new_api
        cfg["machine_name"] = new_machine
        # 主 Token 或机器名变化后，旧机器凭证不再适用，重新注册
        if new_api != old_api or new_machine != old_machine:
            cfg.pop("client_token", None)
            cfg.pop("client_token_machine", None)
            self._client_conflict = ""
        old_pc_type = str(cfg.get("pc_type") or "")
        if self.role == "publish" and hasattr(self, "pc_type_var"):
            cfg["pc_type"] = PC_TYPE_BY_LABEL.get(
                str(self.pc_type_var.get() or "").strip(), DEFAULT_PC_TYPE
            )
        if self.role == "publish" and hasattr(self, "agent_var"):
            cfg["workflow_enabled"] = bool(self.agent_var.get())
            self._agent_enabled = cfg["workflow_enabled"]
            if hasattr(self, "auto_slots_var"):
                cfg["auto_slots"] = bool(self.auto_slots_var.get())
            if hasattr(self, "agent_slots_var") and not bool(cfg.get("auto_slots", True)):
                try:
                    cfg["agent_slots"] = max(1, min(MAX_AGENT_SLOTS, int(float(self.agent_slots_var.get() or 3))))
                except Exception:
                    cfg["agent_slots"] = 3
            if hasattr(self, "agent_headless_var"):
                cfg["agent_headless"] = bool(self.agent_headless_var.get())
        if self.role == "publish" and hasattr(self, "auto_ai_label_var"):
            cfg["auto_ai_label"] = bool(self.auto_ai_label_var.get())
        if self.role == "pull" and hasattr(self, "auto_enabled_var"):
            cfg["auto_select_enabled"] = bool(self.auto_enabled_var.get())
            if hasattr(self, "auto_dynamic_var"):
                cfg["auto_select_dynamic"] = bool(self.auto_dynamic_var.get())
            try:
                cfg["auto_select_daily"] = max(1, min(100, int(float(self.auto_daily_var.get() or 10))))
            except Exception:
                cfg["auto_select_daily"] = 10
            try:
                cfg["auto_select_cps_min"] = max(0.0, min(100.0, float(self.auto_cps_var.get() or 50)))
            except Exception:
                cfg["auto_select_cps_min"] = 50
            cfg["auto_select_exclude"] = self.auto_exclude_var.get().strip() or "DramaBox,GoodShort"
            try:
                cfg["auto_select_interval_min"] = max(5, min(1440, int(float(self.auto_interval_var.get() or 30))))
            except Exception:
                cfg["auto_select_interval_min"] = 30
            if hasattr(self, "hitlist_enabled_var"):
                cfg["auto_hitlist_enabled"] = bool(self.hitlist_enabled_var.get())
        try:
            save_config(cfg)
            self.cfg = cfg
            self.log("[设置] 已保存")
            tip = getattr(self, "_settings_save_tip_var", None)
            if tip is not None:
                try:
                    tip.set("已保存")
                except tk.TclError:
                    pass
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc))
            return
        if new_api:
            self._register_after_save()
        # 电脑类型会影响自动槽位评估（云电脑 CPU 折算不同），修改后立即重新评估
        if (
            self.role == "publish"
            and hasattr(self, "pc_type_var")
            and old_pc_type != str(cfg.get("pc_type") or "")
            and bool(cfg.get("auto_slots", True))
        ):
            try:
                self._auto_slots_update(force=True)
            except Exception as exc:
                self.log(f"[槽位] 按电脑配置评估槽位失败：{exc}")

    def refresh_local_info(self) -> None:
        try:
            info = local_summary()
        except Exception as exc:
            self.local_info_var.set(f"本地数据读取失败：{exc}")
            return
        self.local_info_var.set(
            f"账号 {info['accounts']} 个 · 剧集 {info['episodes']} 部 · "
            f"待发布 {info['pending']} 条 · 已发布 {info['published']} 条"
        )

    def refresh_all(self) -> None:
        self.refresh_local_info()
        self.refresh_videos()
        self.refresh_accounts()
        self.refresh_posts()

    def _refresh_current_tab(self) -> None:
        try:
            text = self.notebook.tab(self.notebook.select(), "text")
        except Exception:
            return
        if text == "视频库":
            self.refresh_videos()
        elif text == "FB 主页":
            self.refresh_accounts()
        elif text == "发布计划":
            self.refresh_posts()
        elif text == "上传状态":
            self.refresh_upload_tab()

    # ---------- 视频库
    def refresh_videos(self) -> None:
        if not hasattr(self, "video_tree"):
            return
        self.video_tree.delete(*self.video_tree.get_children())
        self.video_rows = list_videos_local()
        for i, row in enumerate(self.video_rows):
            self.video_tree.insert("", "end", iid=str(i), values=(
                row["drama_id"], row["title"], row["kind"], row["name"],
                human_size(row["size"]),
            ))

    def _selected_video_rows(self) -> list:
        return [self.video_rows[int(iid)] for iid in self.video_tree.selection()]

    def delete_selected_videos(self) -> None:
        rows = self._selected_video_rows()
        if not rows:
            messagebox.showinfo("未选择", "请先在视频库里选择要删除的文件。")
            return
        names = "\n".join(f"{r['title']} · {r['name']}" for r in rows[:8])
        if not messagebox.askyesno(
            "删除视频", f"确定删除以下 {len(rows)} 个本地文件？\n\n{names}\n\n删除后需重新拉取才能再发布。"
        ):
            return
        failed = []
        for row in rows:
            try:
                delete_video_local(row["path"])
            except Exception as exc:
                failed.append(f"{row['name']}: {exc}")
        self.refresh_all()
        self.log(f"[视频库] 已删除 {len(rows) - len(failed)} 个文件")
        for item in failed:
            self.log(f"[视频库] 删除失败：{item}")

    def delete_selected_episode(self) -> None:
        rows = self._selected_video_rows()
        if not rows:
            messagebox.showinfo("未选择", "请先选择该剧任意一个文件。")
            return
        episode_id = rows[0]["episode_id"]
        title = rows[0]["title"]
        if not messagebox.askyesno(
            "删除整部剧",
            f"确定删除《{title}》的本地视频、封面和发布记录？\n\n该操作不可恢复。",
        ):
            return
        deleted = delete_episode_local(episode_id)
        self.refresh_all()
        self.log(f"[视频库] 已删除整部剧：{deleted or title}")

    def open_video_folder(self) -> None:
        rows = self._selected_video_rows()
        if not rows:
            rows = self.video_rows[:1]
        if not rows:
            return
        folder = Path(rows[0]["path"]).parent
        if folder.is_dir():
            os.startfile(str(folder))

    # ---------- FB 主页
    def refresh_accounts(self) -> None:
        if not hasattr(self, "account_tree"):
            return
        self.account_tree.delete(*self.account_tree.get_children())
        self.account_rows = list_accounts_local()
        for i, row in enumerate(self.account_rows):
            self.account_tree.insert("", "end", iid=str(i), values=(
                row["id"],
                account_display_name(row["name"], row["page_url"] or ""),
                account_profile_label(row),
                PLATFORM_LABELS.get(row["platform"], row["platform"]),
                row["page_url"] or "",
                ACCOUNT_STATUS_LABELS.get(row["status"], row["status"]),
                row["last_checked"] or "",
            ))

    def refresh_accounts_with_server(self) -> None:
        """手动刷新：先立即重绘本地列表，再后台拉取服务端状态。"""
        self.refresh_accounts()
        self._sync_statuses_async()

    def _selected_account_rows(self) -> list:
        return [self.account_rows[int(iid)] for iid in self.account_tree.selection()]

    def start_add_account(self) -> None:
        form = self._ask_account_form()
        if not form:
            return
        try:
            res = upsert_account_local(
                "facebook_profile", form["name"], form["url"], form.get("handle", "")
            )
            self.refresh_all()
            action = "已新增" if res["action"] == "created" else "已更新"
            self.log(f"[FB] 主页{action}：{form['name']}")
        except Exception as exc:
            messagebox.showerror("新增失败", str(exc))

    def _ask_account_form(self) -> dict | None:
        dlg = tk.Toplevel(self.root)
        dlg.title("新增 Facebook 主页")
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.resizable(False, False)
        pad = {"padx": 10, "pady": 6}

        ttk.Label(dlg, text="名称").grid(row=0, column=0, sticky="e", **pad)
        name_var = tk.StringVar()
        ttk.Entry(dlg, textvariable=name_var, width=48).grid(row=0, column=1, sticky="we", **pad)
        ttk.Label(dlg, text="主页地址").grid(row=1, column=0, sticky="e", **pad)
        url_var = tk.StringVar(value="https://www.facebook.com/")
        ttk.Entry(dlg, textvariable=url_var, width=48).grid(row=1, column=1, sticky="we", **pad)
        ttk.Label(dlg, text="账号（可选）").grid(row=2, column=0, sticky="e", **pad)
        handle_var = tk.StringVar()
        ttk.Entry(dlg, textvariable=handle_var, width=48).grid(row=2, column=1, sticky="we", **pad)

        result = {"value": None}

        def submit():
            name = name_var.get().strip()
            url = url_var.get().strip()
            if not name or not url:
                messagebox.showwarning("缺少信息", "名称和主页地址都要填写。", parent=dlg)
                return
            if not url.lower().startswith(("http://", "https://")):
                messagebox.showwarning("地址无效", "主页地址需以 http:// 或 https:// 开头。", parent=dlg)
                return
            result["value"] = {"name": name, "url": url, "handle": handle_var.get().strip()}
            dlg.destroy()

        buttons = ttk.Frame(dlg)
        buttons.grid(row=3, column=0, columnspan=2, pady=(4, 10))
        ttk.Button(buttons, text="确定", command=submit).pack(side="left", padx=6)
        ttk.Button(buttons, text="取消", command=dlg.destroy).pack(side="left", padx=6)
        dlg.wait_window()
        return result["value"]

    def delete_selected_accounts(self) -> None:
        rows = self._selected_account_rows()
        if not rows:
            messagebox.showinfo("未选择", "请先选择要删除的主页。")
            return
        names = "、".join(r["name"] for r in rows)
        if not messagebox.askyesno(
            "删除主页", f"确定删除账号：{names}？\n\n该账号的发布计划也会一并删除。"
        ):
            return
        for row in rows:
            delete_account_local(row["id"])
        self.refresh_all()
        self.log(f"[FB] 已删除 {len(rows)} 个主页账号")

    def start_check_accounts(self) -> None:
        if self.busy:
            return
        rows = self._selected_account_rows() or list_accounts_local()
        if not rows:
            messagebox.showinfo("没有账号", "请先登录 FB 或新增主页。")
            return
        envs = [ensure_account_profile(row, create=False) for row in rows]
        if not any(path.exists() for path in envs):
            messagebox.showwarning(
                "未登录", "这些账号还没有独立的浏览器环境。\n\n请选中账号后点「FB 登录 / 登记主页」。"
            )
            return
        self._run("检查主页状态", lambda: self._check_accounts_flow(rows))

    def _check_accounts_flow(self, rows: list) -> None:
        from playwright.sync_api import sync_playwright

        bad_words = (
            "content isn't available", "content not available", "page not found",
            "目前無法查看此內容", "目前无法查看此内容", "找不到此頁面", "找不到此页面",
            "此内容目前不可用", "此內容目前無法使用",
        )
        if not self._ensure_chromium_ui():
            return
        groups: dict[str, list] = {}
        for row in rows:
            env_dir = ensure_account_profile(row, create=False)
            groups.setdefault(str(env_dir), []).append(row)

        done = 0
        with sync_playwright() as p:
            for env_dir, items in groups.items():
                if not Path(env_dir).exists():
                    for row in items:
                        done += 1
                        set_account_status(row["id"], "login_required", "浏览器环境未登录")
                        self.log(f"[检查] {row['name']}：环境 {Path(env_dir).name} 未登录")
                    continue
                self.log(f"[检查] 打开环境 {Path(env_dir).name}（{len(items)} 个账号）")
                ctx = launch_fb_context(
                    p, env_dir, items[0] if items else Path(env_dir).name,
                    headless=not self.headed_var.get(),
                )
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                for row in items:
                    done += 1
                    url = row.get("page_url") or ""
                    self.set_status(f"检查主页 {done}/{len(rows)}")
                    if not url:
                        set_account_status(row["id"], "invalid", "缺少主页地址")
                        self.log(f"[检查] {row['name']}：缺少主页地址")
                        continue
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=60000)
                        page.wait_for_timeout(3500)
                        final_url = page.url
                        body = page.locator("body").inner_text()[:5000]
                        if "/login" in final_url or "checkpoint" in final_url:
                            status, note = "login_required", "FB 登录已失效"
                        elif any(w in body for w in bad_words):
                            status, note = "invalid", "主页不可访问"
                        else:
                            status, note = "active", "正常"
                        set_account_status(row["id"], status, note)
                        self.log(f"[检查] {row['name']}：{ACCOUNT_STATUS_LABELS.get(status, status)}")
                        if status == "active":
                            try:
                                actual_name = _read_fb_actual_page_name(page, attempts=2)
                                if actual_name and actual_name != str(row.get("name") or "").strip():
                                    self._reconcile_local_page_name_by_url(url, actual_name)
                                    row["name"] = actual_name
                            except Exception as exc:
                                self.log(f"[检查] 核对真实主页名称失败：{exc}")
                    except Exception as exc:
                        set_account_status(row["id"], "invalid", str(exc))
                        self.log(f"[检查] {row['name']}：失败 {exc}")
                try:
                    ctx.close()
                except Exception:
                    pass
        self.ui(self.refresh_all)

    def open_selected_account(self) -> None:
        rows = self._selected_account_rows()
        if rows and rows[0].get("page_url"):
            webbrowser.open(rows[0]["page_url"])

    def open_account_env(self) -> None:
        rows = self._selected_account_rows()
        if not rows:
            messagebox.showinfo("未选择", "请先选择账号。")
            return
        env_dir = account_profile_path(rows[0])
        if not env_dir.exists():
            messagebox.showinfo(
                "环境未创建",
                f"该账号还没有浏览器环境目录。\n\n{env_dir}\n\n"
                "选中账号后点「FB 登录 / 登记主页」即可创建。",
            )
            return
        os.startfile(str(env_dir))

    def _pick_browser_account(self, title: str, platform: str | None = None) -> dict | None:
        """多账号时让用户选择要操作的浏览器环境。"""
        rows = [r for r in list_accounts_local() if not platform or r["platform"] == platform]
        if not rows:
            messagebox.showinfo("没有账号", "请先点「FB 登录 / 登记主页」登记账号。")
            return None
        if len(rows) == 1:
            return rows[0]
        dlg = tk.Toplevel(self.root)
        dlg.title(title)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.resizable(False, False)
        ttk.Label(dlg, text="选择要使用的账号 / 浏览器环境：").pack(
            anchor="w", padx=12, pady=(12, 4)
        )
        box = tk.Listbox(dlg, height=min(10, len(rows)), width=72)
        box.pack(fill="both", expand=True, padx=12, pady=4)
        for row in rows:
            box.insert("end", (
                f"{account_display_name(row['name'], row['page_url'] or '')}"
                f" · {account_profile_label(row)}"
            ))
        box.selection_set(0)
        result = {"value": None}

        def submit():
            sel = box.curselection()
            if sel:
                result["value"] = rows[sel[0]]
            dlg.destroy()

        btns = ttk.Frame(dlg)
        btns.pack(pady=(4, 12))
        ttk.Button(btns, text="确定", command=submit).pack(side="left", padx=6)
        ttk.Button(btns, text="取消", command=dlg.destroy).pack(side="left", padx=6)
        box.bind("<Double-1>", lambda _e: submit())
        dlg.wait_window()
        return result["value"]

    # ---------- 发布计划
    def refresh_posts(self) -> None:
        if not hasattr(self, "post_tree"):
            return
        self.post_tree.delete(*self.post_tree.get_children())
        self.post_rows = list_posts_local()
        for i, row in enumerate(self.post_rows):
            link = row.get("post_url") or row.get("account_page_url") or ""
            env_label = account_profile_label({
                "id": row.get("account_id"),
                "profile_dir": row.get("account_profile_dir") or "",
            })
            self.post_tree.insert("", "end", iid=str(i), values=(
                row["id"],
                row.get("ep_drama") or "",
                row.get("ep_title") or "",
                f"EP{int(row.get('part') or 1):02d}",
                account_display_name(row.get("account_name") or "",
                                     row.get("account_page_url") or ""),
                env_label,
                row.get("video_file") or "纯文字",
                POST_STATUS_LABELS.get(row["status"], row["status"]),
                (row.get("published_at") or "")[:16],
                link,
            ))

    def open_selected_post(self) -> None:
        sel = self.post_tree.selection()
        if not sel:
            return
        row = self.post_rows[int(sel[0])]
        url = row.get("post_url") or row.get("account_page_url") or ""
        if url:
            webbrowser.open(url)
        else:
            messagebox.showinfo("没有链接", "该条没有 Facebook 链接，请先发布或检查账号地址。")

    def show_post_detail(self) -> None:
        sel = self.post_tree.selection()
        if not sel:
            messagebox.showinfo("未选择", "请先在发布计划里选择一条记录。")
            return
        row = self.post_rows[int(sel[0])]
        ep_no = int(row.get("part") or 1)
        video_path = DOWNLOAD_DIR / (row.get("ep_drama") or "") / (row.get("video_file") or "")
        link = row.get("link_url") or ""
        fb_url = row.get("post_url") or row.get("account_page_url") or ""

        dlg = tk.Toplevel(self.root)
        dlg.title(f"发布详情 · {row.get('ep_title') or ''} EP{ep_no:02d}")
        dlg.transient(self.root)
        dlg.geometry("880x680")
        dlg.minsize(720, 560)

        account = {
            "id": row.get("account_id"),
            "profile_dir": row.get("account_profile_dir") or "",
        }
        env_dir = account_profile_path(account)

        info = ttk.Frame(dlg)
        info.pack(fill="x", padx=12, pady=(12, 6))
        info.columnconfigure(1, weight=1)
        fields = [
            ("剧集", f"{row.get('ep_title') or ''}（{row.get('ep_drama') or ''}） · EP{ep_no:02d}"),
            ("账号", account_display_name(row.get("account_name") or "",
                                         row.get("account_page_url") or "")),
            ("浏览器环境", f"{account_profile_label(account)} · {env_dir}"),
            ("状态", POST_STATUS_LABELS.get(row.get("status"), row.get("status") or "")),
            ("发布时间", row.get("published_at") or "-"),
            ("素材", str(video_path) if row.get("video_file") else "未关联视频（发布为纯文字）"),
            ("发布结果", row.get("post_url") or "尚未发布"),
            ("推广链接", link or "无"),
        ]
        for i, (label, value) in enumerate(fields):
            ttk.Label(info, text=label, foreground="#8b9bb0").grid(
                row=i, column=0, sticky="ne", padx=(0, 8), pady=2
            )
            ttk.Label(info, text=value, wraplength=680, justify="left").grid(
                row=i, column=1, sticky="w", pady=2
            )

        body = ttk.Frame(dlg)
        body.pack(fill="both", expand=True, padx=12, pady=6)

        ttk.Label(body, text="帖子文案（Caption）").pack(anchor="w")
        caption_box = scrolledtext.ScrolledText(
            body, height=13, wrap="word", font=("Segoe UI", 10)
        )
        caption_box.pack(fill="both", expand=True, pady=(2, 8))
        caption_box.insert("1.0", row.get("caption") or "")
        caption_box.configure(state="disabled")

        ttk.Label(body, text="首条评论").pack(anchor="w")
        comment_box = scrolledtext.ScrolledText(
            body, height=4, wrap="word", font=("Segoe UI", 10)
        )
        comment_box.pack(fill="x", pady=(2, 4))
        comment_box.insert("1.0", row.get("first_comment") or "")
        comment_box.configure(state="disabled")

        if row.get("error"):
            ttk.Label(body, text=f"失败原因：{row['error']}", foreground="#b23a3a",
                      wraplength=800, justify="left").pack(anchor="w", pady=(4, 0))

        buttons = ttk.Frame(dlg)
        buttons.pack(fill="x", padx=12, pady=(4, 12))

        def open_video():
            if not row.get("video_file") or not video_path.is_file():
                messagebox.showwarning(
                    "视频不存在",
                    "本地视频不存在，可能已被删除。请在「视频库」重新拉取后再发布。",
                    parent=dlg,
                )
                return
            os.startfile(str(video_path))

        def copy_caption():
            self.root.clipboard_clear()
            self.root.clipboard_append(row.get("caption") or "")
            self.status_var.set("文案已复制")

        def open_env():
            if env_dir.is_dir():
                os.startfile(str(env_dir))
            else:
                messagebox.showinfo("环境未创建", f"{env_dir}", parent=dlg)

        ttk.Button(buttons, text="播放本地视频", command=open_video).pack(side="left", padx=4)
        ttk.Button(buttons, text="打开环境目录", command=open_env).pack(side="left", padx=4)
        ttk.Button(buttons, text="复制文案", command=copy_caption).pack(side="left", padx=4)
        ttk.Button(
            buttons, text="打开 Facebook", command=lambda: webbrowser.open(fb_url)
        ).pack(side="left", padx=4)
        if link:
            ttk.Button(
                buttons, text="打开推广链接", command=lambda: webbrowser.open(link)
            ).pack(side="left", padx=4)
        ttk.Button(buttons, text="关闭", command=dlg.destroy).pack(side="right", padx=4)

        if not (row.get("video_file") and video_path.is_file()):
            ttk.Label(
                buttons,
                text="注意：该条没有可用视频，发布时会作为纯文字帖",
                foreground="#b23a3a",
            ).pack(side="right", padx=12)

    def drama_ids(self) -> list:
        raw = self.dramas_text.get("1.0", "end")
        ids, seen = [], set()
        for line in raw.splitlines():
            for token in re.split(r"[\s,，;；]+", line.strip()):
                if token and token not in seen:
                    seen.add(token)
                    ids.append(token)
        return ids

    # ---------- 推广列表
    def start_list(self) -> None:
        keyword = self.keyword_var.get().strip()
        try:
            page_no = max(1, int(self.page_var.get().strip() or "1"))
        except ValueError:
            page_no = 1
        headed = self.headed_var.get()

        def task():
            self.set_status("拉取推广列表")
            tasks = fetch_task_list(keyword, page_no, headed, log=self.log)
            self.ui(lambda: self._show_tasks(tasks, keyword, page_no))

        self._run("推广列表", task)

    def _show_tasks(self, tasks: list, keyword: str, page_no: int) -> None:
        self.tasks = tasks
        self.tree.delete(*self.tree.get_children())
        for task in tasks:
            self.tree.insert("", "end", iid=task["id"], values=(
                task["id"], task["title"], task["thread"], task["language"],
                "" if task["rate"] is None else task["rate"],
            ))
        if tasks:
            scope = f"关键词「{keyword}」" if keyword else "首页"
            self.log(f"[列表] {scope} 第 {page_no} 页：{len(tasks)} 部。双击行或选中后点「加入剧 ID 队列」")
        else:
            self.log(f"[列表] 没有取到数据（{keyword or '首页'} 第 {page_no} 页）")

    def _on_tree_double(self, event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        self.add_selected_tasks()

    def add_selected_tasks(self) -> None:
        rows = list(self.tree.selection())
        if not rows:
            messagebox.showinfo("未选择", "请先在推广列表里选中要加入的剧。")
            return
        existing = set(self.drama_ids())
        added = [iid for iid in rows if iid not in existing]
        if not added:
            self.log("[列表] 选中的剧已经在剧 ID 输入框里")
            return
        current = self.dramas_text.get("1.0", "end").strip()
        text = (current + "\n" if current else "") + "\n".join(added)
        self.dramas_text.delete("1.0", "end")
        self.dramas_text.insert("1.0", text)
        self.log(f"[列表] 已加入剧 ID：{', '.join(added)}")

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        # 两种模式的页签不同，只操作当前模式实际创建过的按钮
        for name in ("btn_login", "btn_pull", "btn_list", "btn_fb_login",
                     "btn_fb_import",
                     "btn_fb_page", "btn_gen", "btn_fb_pub",
                     "btn_video_refresh", "btn_video_del", "btn_video_del_ep",
                     "btn_video_open", "btn_account_add", "btn_account_del",
                     "btn_account_check", "btn_account_env", "btn_account_refresh",
                     "btn_post_refresh", "btn_post_open", "btn_speedtest",
                     "btn_auto_run", "btn_fix_browser", "btn_agent_sync", "btn_agent_once"):
            btn = getattr(self, name, None)
            if btn is None:
                continue
            try:
                btn.configure(state=state)
            except tk.TclError:
                pass
        if busy:
            self.progress.start(12)
        else:
            self.progress.stop()
        confirm = getattr(self, "btn_confirm", None)
        if confirm is not None:
            confirm.configure(state="disabled")

    def _run(self, label: str, fn, save: bool = True) -> None:
        if self.busy:
            return
        if self.role == "publish" and self._agent_active_slots() > 0:
            return
        if save:
            self.save_settings()
        self._set_busy(True)
        self.status_var.set(label)

        def runner():
            try:
                fn()
            except Exception as exc:
                self.log(f"[错误] {exc}")
            finally:
                self.ui(lambda: self._finish(label))

        threading.Thread(target=runner, daemon=True).start()

    def _finish(self, label: str) -> None:
        self._set_busy(False)
        self.status_var.set("完成" if "失败" not in label else "结束（有错误）")
        self.log("")
        self._report_async()

    def _on_close(self) -> None:
        if self.busy:
            if not messagebox.askyesno("正在运行", "任务还在运行，确定退出？"):
                return
        self.root.destroy()

    # ---------- 登录
    def start_login(self) -> None:
        if self.busy:
            return
        self._set_busy(True)
        self.status_var.set("等待登录")
        self.login_event.clear()

        def runner():
            try:
                self._login_flow()
            except Exception as exc:
                self.log(f"[错误] 登录失败：{exc}")
            finally:
                self.ui(lambda: self._set_busy(False))

        threading.Thread(target=runner, daemon=True).start()

    def _login_flow(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.log("未安装 Playwright。请执行：")
            self.log("  python -m pip install playwright")
            self.log("  python -m playwright install chromium")
            return

        self.log("[登录] 正在打开浏览器…")
        if not self._ensure_chromium_ui():
            return
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=False)
            context = browser.new_context(user_agent=UA, locale="en-US",
                                          extra_http_headers={"Accept-Language": "en-US,en;q=0.9"})
            apply_fb_english(context)
            page = context.new_page()
            page.goto(fb_english_url(LOGIN_URL), wait_until="domcontentloaded", timeout=60000)
            self.log("[登录] 请在浏览器完成登录，然后回本窗口点【已登录，保存登录态】")
            self.ui(lambda: self.btn_confirm.configure(state="normal"))
            ok = self.login_event.wait(timeout=900)
            if not ok:
                self.log("[登录] 等待超时，未保存登录态")
                browser.close()
                return
            STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            context.storage_state(path=str(STATE_PATH))
            self.log(f"[登录] 登录态已保存：{STATE_PATH}")
            browser.close()

    def confirm_login(self) -> None:
        self.login_event.set()
        self.btn_confirm.configure(state="disabled")
        self.status_var.set("正在保存登录态")

    # ---------- Facebook 个人主页（浏览器自动化）
    def start_batch_import_accounts(self) -> None:
        """选择买来的账号表格（xls/xlsx/csv/txt），逐个校验 Cookie 后导入。"""
        if self.busy:
            return
        if self._agent_active_slots() > 0:
            messagebox.showinfo("请先暂停", "当前有工作流任务正在执行，请先暂停自动执行后再导入账号。")
            return
        path = filedialog.askopenfilename(
            title="选择要导入的 FB 账号表格",
            filetypes=[("账号表格", "*.xls *.xlsx *.csv *.txt"), ("所有文件", "*.*")],
        )
        if not path:
            return
        self._run("批量导入 FB 账号", lambda: self._batch_import_accounts(Path(path)))

    def _batch_import_accounts(self, path: Path) -> None:
        self.log(f"[导入] 开始读取账号表格：{path.name}")
        try:
            records, errors = parse_account_export(path, self.log)
        except Exception as exc:
            self.log(f"[导入] 读取表格失败：{exc}")
            return
        self.log(f"[导入] 解析完成：有效记录 {len(records)} 条，异常行 {len(errors)} 条")
        for err in errors[:10]:
            self.log(f"[导入] 第 {err['line']} 行跳过：{err['reason']}")
        if len(errors) > 10:
            self.log(f"[导入] 另有 {len(errors) - 10} 条异常行未逐条显示")
        for rec in records:
            for warn in rec.get("warnings") or []:
                self.log(f"[导入] 第 {rec['line']} 行（uid 尾号 {rec['uid'][-4:]}）提示：{warn}")
        if not records:
            self.log("[导入] 没有可导入的记录")
            return
        if not self._ensure_chromium_ui():
            return
        verified_rows: list[dict] = []
        ok_count = fail_count = 0
        for idx, rec in enumerate(records, 1):
            tail = rec["uid"][-4:]
            self.log(f"[导入] ({idx}/{len(records)}) 校验账号 uid 尾号 {tail}…")
            try:
                ids = self._import_one_account(rec)
            except Exception as exc:
                self.log(f"[导入] uid 尾号 {tail} 导入异常：{str(exc).splitlines()[0][:180]}")
                ids = None
            if ids:
                ok_count += 1
                all_rows = {int(a["id"]): a for a in list_accounts_local()}
                for aid in ids:
                    row = all_rows.get(int(aid))
                    if row and row not in verified_rows:
                        verified_rows.append(row)
                self.log(f"[导入] uid 尾号 {tail} 校验通过，本地账号已登记")
            else:
                fail_count += 1
            self.ui(self.refresh_accounts)
        if verified_rows:
            try:
                submitted, bound = self._sync_accounts_to_server(verified_rows)
                self.log(
                    f"[导入] 已同步服务端：提交 {submitted} 个账号，绑定本机 {bound} 个"
                )
            except Exception as exc:
                self.log(f"[导入] 同步服务端失败（本地已保留）：{exc}")
            try:
                # 同步时公共主页暂与个人号共用环境，确保服务端识别来源；之后再拆成独立环境
                self._prepare_agent_profiles()
            except Exception as exc:
                self.log(f"[导入] 拆分主页独立环境失败：{exc}")
        self.ui(self.refresh_accounts)
        self.log(f"[导入] 完成：成功 {ok_count} 条，失败 {fail_count} 条")

    def _import_one_account(self, rec: dict, error_out: dict | None = None,
                            env_data: dict | None = None) -> list[int] | None:
        def _fail(kind: str, reason: str) -> None:
            if error_out is not None:
                error_out["kind"] = kind
                error_out["reason"] = reason

        uid = str(rec.get("uid") or "")
        tail = uid[-4:]
        acct = upsert_imported_account_local(uid, str(rec.get("email") or ""))
        acct_id = int(acct.get("id") or 0)
        if not acct_id:
            _fail("other", "本地账号登记失败")
            return None
        save_fb_credentials(
            acct_id, uid, str(rec.get("email") or ""),
            str(rec.get("password") or ""), str(rec.get("twofa") or ""),
            str(rec.get("cookie") or ""), state="pending",
            note="已写入本地，待校验登录态",
        )
        if isinstance(env_data, dict) and env_data.get("env_id"):
            adopt_server_env(
                acct_id, env_data,
                server_account_id=int(acct.get("server_account_id") or 0) or None,
                log=self.log,
            )
            acct = _hydrate_account({"id": acct_id})
        env_dir = ensure_account_profile(acct)
        cookie = str(rec.get("cookie") or "")
        if not cookie and str(rec.get("password") or ""):
            # 服务端导入允许不带 Cookie：用账号密码 + 2FA 自动登录，成功后回传登录态
            self.log(f"[导入] uid 尾号 {tail} 没有 Cookie，改用账号密码 + 2FA 自动登录…")
            self.set_status("自动登录 FB")
            try:
                cookie = auto_login_fb(
                    env_dir, acct, uid,
                    str(rec.get("email") or ""),
                    str(rec.get("password") or ""),
                    str(rec.get("twofa") or ""),
                    self.log,
                )
            except RuntimeError as exc:
                raw = str(exc)
                kind, _, reason = raw.partition("|")
                reason = reason.strip() or "自动登录失败"
                if kind not in ("needs_human", "invalid", "network"):
                    kind, reason = "network", raw[:150]
                status = {
                    "needs_human": "checkpoint",
                    "invalid": "invalid",
                    "network": "login_required",
                }[kind]
                set_account_status(acct_id, status, reason)
                update_fb_credential_state(acct_id, "failed", reason)
                _fail(kind, reason)
                self.log(f"[导入] uid 尾号 {tail} 自动登录失败（{kind}）：{reason}")
                return None
            rec["cookie"] = cookie
            try:
                update_fb_cookie(acct_id, cookie)
            except Exception as exc:
                self.log(f"[导入] uid 尾号 {tail} 保存自动登录 Cookie 失败：{exc}")
            push_id = int(acct.get("server_account_id") or 0)
            if push_id:
                try:
                    self._api_request(
                        "POST", f"/api/agent/accounts/{push_id}/cookie",
                        {"cookie": cookie, "fb_uid": uid},
                    )
                    self.log(f"[导入] uid 尾号 {tail} 自动登录的登录态已回传服务端")
                except Exception as exc:
                    self.log(f"[导入] uid 尾号 {tail} 登录态回传服务端失败（本次仅本机生效）：{exc}")
            self.log(f"[导入] uid 尾号 {tail} 自动登录成功，开始校验登录态…")
        ok, reason = verify_imported_cookie(env_dir, acct, uid, cookie, self.log)
        if not ok:
            status = "checkpoint" if ("验证" in reason or "checkpoint" in reason.lower()) else "login_required"
            set_account_status(acct_id, status, reason)
            update_fb_credential_state(acct_id, "failed", reason)
            _fail(status, reason)
            self.log(f"[导入] uid 尾号 {tail} 校验失败：{reason}")
            return None
        try:
            info = read_fb_profile(env_dir, self.log, fp_key=acct)
        except Exception as exc:
            reason = f"读取个人资料失败：{str(exc).splitlines()[0][:120]}"
            set_account_status(acct_id, "login_required", reason)
            update_fb_credential_state(acct_id, "failed", reason)
            _fail("login_required", reason)
            self.log(f"[导入] uid 尾号 {tail} {reason}")
            return None
        name = account_display_name(str(info.get("name") or "").strip(), str(info.get("url") or ""))
        page_url = str(info.get("url") or "").strip()
        low_url = page_url.lower()
        bad_url = (not page_url) or any(
            k in low_url for k in ("/checkpoint", "/login", "login.php", "two_step", "/recover", "/reg/")
        )
        if bad_url:
            kind = "checkpoint" if ("checkpoint" in low_url or "two_step" in low_url) else "login_required"
            reason = (
                "账号触发 Facebook 安全验证（checkpoint），需人工处理"
                if kind == "checkpoint"
                else "登录态校验未通过：跳转到登录/验证页面"
            )
            set_account_status(acct_id, kind, reason)
            update_fb_credential_state(acct_id, "failed", reason)
            _fail(kind, reason)
            self.log(f"[导入] uid 尾号 {tail} 校验未通过：{reason}")
            return None
        update_account_login(acct_id, name, page_url, str(rec.get("email") or info.get("handle") or ""))
        update_fb_credential_state(acct_id, "active", "")
        self.log(f"[导入] uid 尾号 {tail} 校验通过：{name}")
        ids = [acct_id]
        pages = info.get("pages") or []
        seen_urls: set = set()
        for entry in pages:
            if not isinstance(entry, dict) or not entry.get("url"):
                continue
            entry_url = normalize_fb_url(str(entry.get("url") or ""))
            if not entry_url or entry_url.lower() in seen_urls:
                continue
            seen_urls.add(entry_url.lower())
            entry_name = _clean_fb_name(str(entry.get("name") or "").strip())
            if not entry_name or _is_bogus_fb_name(entry_name):
                entry_name = account_display_name("", entry_url)
            res = upsert_account_local("facebook_page", entry_name, entry_url, "")
            pid = int(res.get("id") or 0)
            if pid and pid != acct_id:
                # 先指向个人号环境，便于服务端按环境识别来源；同步后会拆成独立环境
                set_account_profile_dir(pid, env_dir)
                if pid not in ids:
                    ids.append(pid)
                self.log(f"[导入] 检测到已有公共主页：{entry_name}（本地 ID {pid}）")
        return ids

    def start_fb_login(self) -> None:
        if self.busy:
            return
        rows = self._selected_account_rows()
        target = rows[0] if rows else None
        label = "登录账号环境" if target else "新建环境并登录"
        self._run(label, lambda: self._fb_login_flow(target))

    def start_fb_relogin(self) -> None:
        """对选中账号重新登录 FB：复用它的独立环境，登录成功后回传新 Cookie 到服务端。"""
        if self.busy:
            return
        rows = self._selected_account_rows()
        if not rows:
            messagebox.showinfo(
                "重新登录 FB",
                "请先在列表里选中要重新登录的账号。\n"
                "公共主页请选它所属的个人号——主页的登录态由个人号决定。",
            )
            return
        target = rows[0]
        self.log(
            f"[FB] 重新登录：{account_display_name(target.get('name') or '', target.get('page_url') or '')}"
        )
        self._run("重新登录 FB", lambda: self._fb_login_flow(target))

    def _fb_login_flow(self, target: dict | None = None) -> None:
        from playwright.sync_api import sync_playwright

        new_env = None
        if target:
            env_dir = ensure_account_profile(target)
            self.log(
                f"[FB] 使用账号「{account_display_name(target.get('name') or '', target.get('page_url') or '')}」"
                f"的独立浏览器环境：{env_dir}"
            )
        else:
            new_env = create_new_browser_env("facebook_profile", log=self.log)
            if new_env:
                env_dir = BROWSER_ENVS_DIR / str(new_env["env_id"])
                env_dir.mkdir(parents=True, exist_ok=True)
                write_env_meta(env_dir, new_env)
                self.log(f"[FB] 新建全局浏览器环境：{env_dir.name}")
            else:
                FB_PROFILES_DIR.mkdir(parents=True, exist_ok=True)
                env_dir = FB_PROFILES_DIR / f"new_{int(time.time())}"
                env_dir.mkdir(parents=True, exist_ok=True)
                self.log(f"[FB] 新建独立浏览器环境（旧模式兜底）：{env_dir}")
        self.log("[FB] 正在打开浏览器…")
        if not self._ensure_chromium_ui():
            return
        with sync_playwright() as p:
            ctx = launch_fb_context(
                p, env_dir, target if target else env_dir.name, headless=False
            )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(fb_english_url("https://www.facebook.com/"), wait_until="domcontentloaded", timeout=60000)
            self.log("[FB] 请在弹出的浏览器登录 Facebook。登录完成后直接关闭浏览器窗口即可保存登录态并自动登记主页。")
            # 关闭前抓一份最新 Cookie，用于回写本地和服务端；用户直接关窗口时上下文可能已关闭，
            # 所以循环里每 4 秒抓一次快照，保证能拿到登录态
            cookie_header = ""
            last_grab = 0.0
            try:
                while not page.is_closed():
                    page.wait_for_timeout(800)
                    if time.time() - last_grab >= 4:
                        last_grab = time.time()
                        try:
                            pairs = []
                            for ck in ctx.cookies("https://www.facebook.com"):
                                name = str(ck.get("name") or "")
                                domain = str(ck.get("domain") or "")
                                if name and domain.endswith("facebook.com"):
                                    pairs.append(f"{name}={ck.get('value')}")
                            if pairs:
                                cookie_header = "; ".join(pairs)
                        except Exception:
                            pass
            except Exception:
                pass
            try:
                ctx.close()
            except Exception:
                pass
        self.log(f"[FB] 登录态已保存：{env_dir}")

        # 识别当前登录的个人主页，并登记到本地库
        self.set_status("正在登记个人主页")
        self.log("[FB] 正在识别当前登录的个人主页…")
        try:
            info = read_fb_profile(
                env_dir, self.log, fp_key=target if target else env_dir.name
            )
        except Exception as exc:
            self.log(f"[FB] 识别主页失败：{exc}")
            return
        name = info.get("name") or ""
        page_url = info.get("url") or ""
        home_urls = ("https://www.facebook.com", "https://facebook.com", "https://m.facebook.com")
        not_logged_in = (
            not page_url
            or "login" in page_url.lower()
            or page_url.rstrip("/") in home_urls
            or any(k in name.lower() for k in ("log in", "登录", "登入", "注册", "sign up"))
        )
        if not_logged_in:
            self.log("[FB] 未能识别登录账号，请确认已在浏览器里登录成功后再关闭窗口。")
            return
        name = account_display_name(name, page_url)

        # 缓存账号主题信息，供创建主页时自动生成名称/分类/简介
        _save_profile_cache(info)

        # 重新登录成功后：新 Cookie 回写本地并同步给服务端，其他机器可直接复用
        server_cookie_pushed = False
        if cookie_header:
            m_uid = re.search(r"(?:^|;\s*)c_user=(\d+)", cookie_header)
            ck_uid = m_uid.group(1) if m_uid else ""
            local_id = 0
            server_id = 0
            if target and str(target.get("platform") or "") == "facebook_profile":
                local_id = int(target.get("id") or 0)
                server_id = int(target.get("server_account_id") or 0)
            found = find_account_by_fb_uid(ck_uid) if ck_uid else None
            if not local_id and found:
                local_id = int(found.get("id") or 0)
            if not server_id and found:
                server_id = int(found.get("server_account_id") or 0)
            if not server_id and local_id:
                try:
                    cur = next(
                        (a for a in list_accounts_local() if int(a.get("id") or 0) == local_id),
                        None,
                    )
                    if cur:
                        server_id = int(cur.get("server_account_id") or 0)
                except Exception:
                    pass
            if local_id:
                try:
                    update_fb_cookie(local_id, cookie_header)
                    set_account_status(local_id, "active", "")
                    self.log("[FB] 新登录态已保存到本地凭证")
                except Exception as exc:
                    self.log(f"[FB] 保存本地登录态失败：{exc}")
            if server_id:
                try:
                    self._api_request(
                        "POST",
                        f"/api/agent/accounts/{server_id}/cookie",
                        {"cookie": cookie_header, "fb_uid": ck_uid},
                    )
                    server_cookie_pushed = True
                    self.log("[FB] 新登录态已回传服务端，其它机器可直接复用")
                except Exception as exc:
                    self.log(f"[FB] 回传服务端失败（本次仅本机生效）：{exc}")
            elif not local_id:
                self.log("[FB] 未能匹配到本地账号记录，登录态只保存在本机浏览器环境")
            else:
                self.log("[FB] 未找到服务端账号 ID，稍后由恢复账号接口补传登录态")
        else:
            self.log("[FB] 未取到 Facebook Cookie，登录态只保存在本机浏览器环境")

        # 检测名下的公共主页：个人号自身不算公共主页，二者分别登记
        page_entries = []
        _seen_page_urls: set = set()
        for p in (info.get("pages") or []):
            if not isinstance(p, dict) or not p.get("url"):
                continue
            entry_url = normalize_fb_url(str(p.get("url") or ""))
            if not entry_url or entry_url.lower() in _seen_page_urls:
                continue
            _seen_page_urls.add(entry_url.lower())
            entry_name = _clean_fb_name(str(p.get("name") or "").strip())
            if not entry_name or _is_bogus_fb_name(entry_name):
                entry_name = _name_from_profile_url(entry_url) or account_display_name("", entry_url)
            page_entries.append({"name": entry_name, "url": entry_url})
        if page_entries:
            self.log(
                f"[FB] 检测到 {len(page_entries)} 个公共主页："
                + "、".join(p["name"] for p in page_entries[:5])
            )
        else:
            self.log("[FB] 未检测到公共主页，仅登记个人账号（个人账号可用于创建公共主页）")
            if info.get("pages_error"):
                self.log(f"[FB] 主页检测异常（已忽略）：{info['pages_error']}")

        try:
            if target:
                if target.get("platform") == "facebook_profile":
                    target_id = int(target["id"])
                    update_account_login(target_id, name, page_url, info.get("handle") or "")
                    self.log(f"[FB] 账号信息已更新：{name}（本地 ID {target_id}）")
                    # 重新登录同样要登记名下公共主页：新手工建好的主页在这里补登记到本地/服务端
                    page_ids: list = []
                    try:
                        local_pages = {}
                        for a in list_accounts_local():
                            if str(a.get("platform") or "") in ("facebook", "facebook_page"):
                                u = normalize_fb_url(str(a.get("page_url") or ""))
                                if u:
                                    local_pages[u.lower()] = a
                        for entry in page_entries:
                            entry_url = normalize_fb_url(entry["url"])
                            entry_name = entry["name"]
                            old = local_pages.get(entry_url.lower())
                            if old and not _is_usable_account_name(entry_name):
                                old_name = str(old.get("name") or "")
                                if _is_usable_account_name(old_name):
                                    entry_name = old_name
                            res = upsert_account_local("facebook_page", entry_name, entry_url, "")
                            pid = int(res.get("id") or 0)
                            if not pid or pid == target_id:
                                continue
                            if pid not in page_ids:
                                page_ids.append(pid)
                                self.log(
                                    f"[FB] 检测到公共主页并登记：{entry_name}（本地 ID {pid}）"
                                )
                            if res.get("action") == "created":
                                try:
                                    page_env = setup_page_browser_env(pid, Path(env_dir), log=self.log)
                                    if page_env:
                                        self.log(f"[FB] 新登记主页全局环境：{pid} → {page_env.name}")
                                except Exception as exc:
                                    self.log(f"[FB] 新登记主页环境创建失败，暂时共用个人号环境：{exc}")
                                    set_account_profile_dir(pid, Path(env_dir))
                    except Exception as exc:
                        self.log(f"[FB] 登记名下公共主页失败：{exc}")
                    # 人工登录处理后同步服务端并恢复账号（此前可能处于待人工处理）
                    server_id = int(target.get("server_account_id") or 0)
                    try:
                        fresh = next(
                            (a for a in list_accounts_local()
                             if int(a.get("id") or 0) == target_id),
                            None,
                        )
                        if fresh:
                            self._sync_accounts_to_server([fresh])
                        uid = str(target.get("external_id") or "").strip()
                        if not uid:
                            m = re.search(r"[?&]id=(\d+)", page_url or "")
                            uid = m.group(1) if m else ""
                        has_cred = False
                        if uid:
                            conn = local_db()
                            try:
                                has_cred = conn.execute(
                                    "SELECT 1 FROM fb_credentials WHERE account_id=?",
                                    (target_id,),
                                ).fetchone() is not None
                            except Exception:
                                has_cred = False
                            finally:
                                conn.close()
                        if uid and has_cred:
                            rec_resp = self._api_request(
                                "POST", "/api/agent/accounts/recover",
                                {
                                    "uid": uid, "name": name, "page_url": page_url,
                                    "handle": info.get("handle") or "",
                                },
                            )
                            srv_id = int((rec_resp or {}).get("account_id") or 0)
                            if srv_id:
                                server_id = srv_id
                            self.log(f"[FB] 已通知服务端恢复账号（uid 尾号 {uid[-4:]}）")
                        if not server_id:
                            cur = next(
                                (a for a in list_accounts_local()
                                 if int(a.get("id") or 0) == target_id),
                                None,
                            )
                            if cur:
                                server_id = int(cur.get("server_account_id") or 0)
                        if cookie_header and server_id and not server_cookie_pushed:
                            try:
                                self._api_request(
                                    "POST", f"/api/agent/accounts/{server_id}/cookie",
                                    {"cookie": cookie_header, "fb_uid": ""},
                                )
                                self.log("[FB] 新登录态已补传到服务端")
                            except Exception as exc:
                                self.log(f"[FB] 补传登录态到服务端失败：{exc}")
                        if page_ids:
                            try:
                                rows = [
                                    a for a in list_accounts_local()
                                    if int(a.get("id") or 0) in set([target_id] + page_ids)
                                ]
                                submitted, bound = self._sync_accounts_to_server(rows)
                                self.log(
                                    f"[FB] 已同步个人号与名下主页到服务端：提交 {submitted} 个账号，绑定本机 {bound} 个"
                                )
                            except Exception as exc:
                                self.log(f"[FB] 同步名下主页到服务端失败：{exc}（可点「同步账号并绑定本机」重试）")
                            if server_id and page_entries:
                                try:
                                    resp = self._api_request(
                                        "POST", f"/api/agent/accounts/{server_id}/pages",
                                        {"pages": page_entries},
                                    )
                                    self.log(
                                        f"[FB] 个人号名下 {len(page_entries)} 个主页，"
                                        f"服务端已关联 {int((resp or {}).get('linked') or 0)} 条"
                                    )
                                except Exception as exc:
                                    self.log(f"[FB] 回填主页归属失败：{exc}")
                    except Exception as exc:
                        self.log(f"[FB] 通知服务端恢复账号失败：{exc}")
                else:
                    set_account_status(target["id"], "active", "登录环境已更新")
                    self.log(f"[FB] 环境已更新（本地 ID {target['id']}）")
                self.log(f"[FB] 主页地址：{page_url}")
                self.ui(self.refresh_all)
                return
            # 个人账号登记为 facebook_profile（用于创建公共主页），名下公共主页登记为 facebook_page
            personal_res = upsert_account_local(
                "facebook_profile", name, page_url, info.get("handle") or ""
            )
            personal_id = int(personal_res.get("id") or 0)
            page_ids: list = []
            for entry in page_entries:
                res = upsert_account_local(
                    "facebook_page", entry["name"], entry["url"], ""
                )
                pid = int(res.get("id") or 0)
                if pid and pid not in page_ids and pid != personal_id:
                    page_ids.append(pid)
            all_ids = ([personal_id] if personal_id else []) + page_ids
            if personal_id:
                if new_env:
                    adopt_server_env(personal_id, new_env, log=self.log)
                    env_dir = BROWSER_ENVS_DIR / str(new_env["env_id"])
                else:
                    final_dir = FB_PROFILES_DIR / f"a{personal_id or (page_ids[0] if page_ids else 0)}"
                    if env_dir != final_dir and not final_dir.exists():
                        try:
                            env_dir.rename(final_dir)
                            env_dir = final_dir
                        except Exception as exc:
                            self.log(f"[FB] 环境目录改名失败，继续使用 {env_dir}：{exc}")
                    set_account_profile_dir(personal_id, env_dir)
            for pid in page_ids:
                try:
                    page_env = setup_page_browser_env(pid, Path(env_dir), log=self.log)
                    if page_env:
                        self.log(f"[FB] 主页全局环境：{pid} → {page_env.name}")
                except Exception as exc:
                    self.log(f"[FB] 主页独立环境创建失败，暂时共用个人号环境：{exc}")
                    set_account_profile_dir(pid, env_dir)
            try:
                self._prepare_agent_profiles()
            except Exception as exc:
                self.log(f"[FB] 拆分主页独立环境失败：{exc}")
            action = "已创建" if personal_res.get("action") == "created" else "已更新"
            self.log(
                f"[FB] 个人账号{action}：{name}（本地 ID {personal_id}）"
                + (f"，名下 {len(page_ids)} 个公共主页（本地 ID {', '.join(map(str, page_ids))}）" if page_ids else "")
            )
            self.log(f"[FB] 个人主页地址：{page_url}")
            self.log(f"[FB] 浏览器环境：{env_dir}")
            # 同步到服务端：个人账号可自动创建公共主页，公共主页进入发布运营计划
            try:
                rows = [
                    a for a in list_accounts_local()
                    if int(a.get("id") or 0) in set(all_ids)
                ]
                submitted, bound = self._sync_accounts_to_server(rows)
                if bound:
                    self.log(
                        f"[FB] 已同步到服务端：提交 {submitted} 个账号，绑定本机 {bound} 个"
                    )
                else:
                    self.log(
                        "[FB] 服务端暂未绑定新账号，可在「工作流」页点「同步账号并绑定本机」重试"
                    )
            except Exception as exc:
                self.log(f"[FB] 同步到服务端失败：{exc}（可点「同步账号并绑定本机」重试）")
            self.ui(self.refresh_all)
        except Exception as exc:
            self.log(f"[FB] 自动登记主页失败：{exc}")

    # ---------- Facebook 主页创建（半自动）
    def start_create_page(self) -> None:
        if self.busy:
            return
        profiles = [r for r in list_accounts_local() if r["platform"] == "facebook_profile"]
        if not profiles:
            messagebox.showwarning("没有账号", "请先点「FB 登录 / 登记主页」登录个人主页。")
            return
        rows = self._selected_account_rows()
        target = rows[0] if rows and rows[0]["platform"] == "facebook_profile" else None
        if target is None:
            target = profiles[0] if len(profiles) == 1 else self._pick_browser_account(
                "选择要创建主页的账号", "facebook_profile"
            )
        if not target:
            return
        env_dir = ensure_account_profile(target)
        form = self._ask_page_form(target, env_dir)
        if not form:
            return
        self._run("创建 FB 主页", lambda: self._create_page_flow(
            env_dir=env_dir, account=target, **form
        ))

    def _ask_page_form(self, account: dict, env_dir: Path) -> dict | None:
        dlg = tk.Toplevel(self.root)
        dlg.title(
            "创建 FB 主页 · "
            + account_display_name(account.get("name") or "", account.get("page_url") or "")
        )
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.resizable(False, False)
        pad = {"padx": 10, "pady": 6}
        profile = _load_profile_cache()
        generated = _generate_page_variants(profile)
        variants = generated["variants"]
        state = {"i": 0}

        ttk.Label(dlg, text="主页名称").grid(row=0, column=0, sticky="e", **pad)
        name_var = tk.StringVar()
        ttk.Entry(dlg, textvariable=name_var, width=44).grid(row=0, column=1, sticky="we", **pad)
        ttk.Label(dlg, text="分类").grid(row=1, column=0, sticky="e", **pad)
        cat_var = tk.StringVar()
        ttk.Entry(dlg, textvariable=cat_var, width=44).grid(row=1, column=1, sticky="we", **pad)
        ttk.Label(dlg, text="简介（可选）").grid(row=2, column=0, sticky="e", **pad)
        bio_var = tk.StringVar()
        ttk.Entry(dlg, textvariable=bio_var, width=44).grid(row=2, column=1, sticky="we", **pad)

        def apply_variant() -> None:
            v = variants[state["i"] % len(variants)]
            name_var.set(v["name"])
            cat_var.set(v["category"])
            bio_var.set(v["bio"])

        apply_variant()
        note_var = tk.StringVar(
            value="已生成英文短剧主题（名称 / 分类 / 简介），可修改或点「换一批」。"
        )
        ttk.Label(
            dlg,
            textvariable=note_var,
            foreground="#8b9bb0",
        ).grid(row=3, column=0, columnspan=2, sticky="w", padx=10)

        def refresh_theme() -> None:
            nonlocal variants
            try:
                info = read_fb_profile(env_dir, self.log, fp_key=account)
            except Exception as exc:
                self.log(f"[FB] 读取账号主题失败：{exc}")
                return
            if not info.get("name"):
                return
            _save_profile_cache(info)
            gen = _generate_page_variants(info)
            variants = gen["variants"]
            state["i"] = 0

            def update() -> None:
                name_var.set(variants[0]["name"])
                cat_var.set(variants[0]["category"])
                bio_var.set(variants[0]["bio"])
                note_var.set(
                    f"已按账号「{info.get('name')}」生成英文短剧主题，可修改或换一批。"
                )

            self.ui(update)

        if not profile:
            note_var.set("正在读取账号主题，读取完成后自动填充…")
            threading.Thread(target=refresh_theme, daemon=True).start()
        ttk.Label(
            dlg,
            text="名称和分类会提交给 Facebook；遇到验证码/身份确认会暂停，由你在浏览器完成。",
            foreground="#8b9bb0",
        ).grid(row=4, column=0, columnspan=2, sticky="w", padx=10)
        result: dict = {}

        def next_variant() -> None:
            state["i"] += 1
            apply_variant()

        def submit() -> None:
            name = name_var.get().strip()
            category = cat_var.get().strip()
            if not name or not category:
                messagebox.showwarning("信息不完整", "主页名称和分类不能为空。", parent=dlg)
                return
            result.update(name=name, category=category, bio=bio_var.get().strip())
            dlg.destroy()

        btns = ttk.Frame(dlg)
        btns.grid(row=5, column=0, columnspan=2, pady=(4, 10))
        ttk.Button(btns, text="换一批", command=next_variant).pack(side="left", padx=6)
        ttk.Button(btns, text="取消", command=dlg.destroy).pack(side="left", padx=6)
        ttk.Button(btns, text="开始创建", command=submit).pack(side="left", padx=6)
        dlg.wait_window()
        return result or None

    def _create_page_flow(self, name: str, category: str, bio: str = "",
                          env_dir: Path | None = None, account: dict | None = None) -> None:
        env = Path(env_dir) if env_dir else FB_STATE_DIR
        account_id = int(account["id"]) if account else 0
        last = 0.0
        try:
            if PAGE_CREATE_STATE.exists():
                state = json.loads(PAGE_CREATE_STATE.read_text(encoding="utf-8"))
                if not state.get("account_id") or int(state.get("account_id")) == account_id:
                    last = float(state.get("last_created") or 0)
        except Exception:
            last = 0.0
        if last and time.time() - last < 86400:
            hours = max(1, int((86400 - (time.time() - last)) / 3600) + 1)
            self.log(f"[FB] 每账号每天最多创建 1 个主页，约 {hours} 小时后再试。")
            self.ui(lambda: messagebox.showwarning(
                "创建过于频繁", f"每个 Facebook 账号每天最多创建 1 个主页。\n\n约 {hours} 小时后再试。"
            ))
            return

        from playwright.sync_api import sync_playwright

        created: dict | None = None
        before_links: list = []
        self.log(f"[FB] 准备创建主页：{name}（分类：{category}）")
        self.log(f"[FB] 使用浏览器环境：{env}")
        if not self._ensure_chromium_ui():
            return
        with sync_playwright() as p:
            ctx = launch_fb_context(
                p, env, account if account else env.name, headless=False
            )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                # 先把账号语言改成英文，避免建页表单是越南语/其它语言导致识别失败
                self._try_switch_fb_language_english(page)
                before_links = _managed_page_links(page)
                before_names = {x["name"].strip().lower() for x in before_links}
                if name.strip().lower() in before_names:
                    raise RuntimeError("同名主页已存在，请换一个名称")
                self.log(f"[FB] 当前已有 {len(before_links)} 个主页，开始创建…")

                personal_url = str((account or {}).get("page_url") or "")
                if not self._open_create_form(page, personal_url, 0, ""):
                    raise RuntimeError("建页入口不可用：当前浏览器可能停在公共主页身份，需切回绑定个人账号")
                if "login" in (page.url or "").lower():
                    raise RuntimeError("FB 登录态已失效，请重新登录")

                self.set_status("填写主页信息")
                self._fill_page_name(page, name)
                if bio:
                    self._fill_page_bio(page, bio)
                page.wait_for_timeout(800)
                self._click_create_page(page, bio=bio, category=category, name=name)
                self.log("[FB] 已点击创建，等待结果；如出现验证码/身份确认，请在浏览器完成。")
                created = self._wait_page_created(page, name, before_links, timeout=600)
            except Exception as exc:
                try:
                    shot_dir = BASE_DIR / ".state" / "screenshots"
                    shot_dir.mkdir(parents=True, exist_ok=True)
                    shot = shot_dir / f"page_create_{int(time.time())}.png"
                    page.screenshot(path=str(shot))
                    self.log(f"[FB] 已保存截图：{shot}")
                except Exception:
                    pass
                self.ui(lambda e=exc: messagebox.showerror("创建主页失败", str(e)))
                raise
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass

        if not created:
            raise RuntimeError("未确认主页创建成功，请打开 Facebook 检查")

        PAGE_CREATE_STATE.parent.mkdir(parents=True, exist_ok=True)
        PAGE_CREATE_STATE.write_text(
            json.dumps({
                "last_created": time.time(),
                "account_id": account_id,
                "name": created.get("name") or name,
                "url": created.get("url") or "",
            }, ensure_ascii=False),
            encoding="utf-8",
        )

        page_url = normalize_fb_url(created.get("url") or "")
        page_id = created.get("id") or ""
        created_name = _clean_fb_name(str(created.get("name") or "")) or name
        self.log(f"[FB] 主页已创建：{created_name}")
        self.log(f"[FB] 主页地址：{page_url or '-'}（ID {page_id or '-'}）")

        registered = False
        try:
            res = upsert_account_local(
                "facebook_page", created_name, page_url, "", page_id
            )
            if res.get("id"):
                try:
                    page_env = setup_page_browser_env(
                        int(res["id"]), Path(env), log=self.log
                    )
                    if page_env:
                        self.log(f"[FB] 新主页全局环境：{res['id']} → {page_env.name}")
                except Exception as exc:
                    self.log(f"[FB] 创建独立主页环境失败，沿用共享环境：{exc}")
                    set_account_profile_dir(int(res["id"]), env)
            action = "已创建" if res.get("action") == "created" else "已更新"
            registered = True
            self.log(f"[FB] 主页账号{action}：{created_name}（本地 ID {res.get('id')}）")
            self.log(f"[FB] 浏览器环境：{env}")
            try:
                rows = [a for a in list_accounts_local() if int(a.get("id") or 0) == int(res.get("id") or 0)]
                submitted, bound = self._sync_accounts_to_server(rows)
                if bound:
                    self.log(f"[FB] 新主页已同步到服务端并绑定本机：{created_name}")
            except Exception as exc:
                self.log(f"[FB] 新主页同步到服务端失败：{exc}（可点「同步账号并绑定本机」重试）")
            self.ui(self.refresh_all)
        except Exception as exc:
            self.log(f"[FB] 自动登记主页失败：{exc}")

        tip = "已登记到本地账号列表。" if registered else "登记失败，请检查本地数据库。"
        self.ui(lambda: messagebox.showinfo(
            "主页已创建",
            f"{created.get('name') or name}\n{page_url}\n\n{tip}",
        ))

    # ---------- 页面自动化辅助
    @staticmethod
    def _first_visible(page, selectors: list):
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    return loc
            except Exception:
                continue
        return None

    @staticmethod
    def _page_probe(page) -> str:
        """采集页面可见输入框/按钮/正文片段，写进日志上报，便于 FB 改版后快速定位。"""
        try:
            info = page.evaluate(
                """() => {
                  const vis = (el) => {
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                  };
                  const inputs = Array.from(document.querySelectorAll('input, textarea, [contenteditable="true"]'))
                    .filter(vis).slice(0, 10)
                    .map((el) => ({
                      tag: el.tagName,
                      type: el.getAttribute('type') || '',
                      aria: el.getAttribute('aria-label') || '',
                      ph: el.getAttribute('placeholder') || '',
                      name: el.getAttribute('name') || '',
                      role: el.getAttribute('role') || '',
                    }));
                  const buttons = Array.from(document.querySelectorAll('div[role="button"], button, [role="link"]'))
                    .filter(vis).map((el) => (el.innerText || '').trim())
                    .filter((t) => t && t.length < 40).slice(0, 15);
                  const topbar = Array.from(document.querySelectorAll(
                    '[role="banner"] div[role="button"], [role="banner"] a[role="button"], [role="banner"] button'))
                    .filter(vis).slice(0, 8)
                    .map((el) => ({
                      t: (el.innerText || '').trim().slice(0, 30),
                      a: el.getAttribute('aria-label') || '',
                    }));
                  return {
                    url: location.href,
                    title: document.title,
                    inputs,
                    buttons,
                    topbar,
                    text: (document.body ? document.body.innerText : '').slice(0, 400),
                  };
                }"""
            )
            try:
                cookies = page.context.cookies("https://www.facebook.com")
                info["cookies"] = {
                    c["name"]: (c.get("value", "")[:24] if c["name"] in ("c_user", "i_user") else "")
                    for c in cookies
                    if c["name"] in ("c_user", "i_user") or "user" in c["name"].lower()
                }
            except Exception:
                pass
            return json.dumps(info, ensure_ascii=False)
        except Exception as exc:
            return f"探针失败：{exc}"

    @staticmethod
    def _fb_pid(url: str) -> str:
        """从 FB URL 提取主页/个人号标识：profile.php?id=xxx 取 id，其余取第一段路径。"""
        try:
            p = urllib.parse.urlparse((url or "").strip())
        except Exception:
            return ""
        if p.path.rstrip("/") == "/profile.php":
            return (urllib.parse.parse_qs(p.query).get("id") or [""])[0]
        skip = {
            "pages", "reel", "reels", "watch", "share", "groups", "photo.php", "photo",
            "story.php", "permalink.php", "home.php", "messages", "notifications",
            "friends", "settings", "bookmarks", "events", "marketplace", "p", "search",
            "hashtag", "video.php", "login", "checkpoint", "ads", "business", "me",
        }
        segs = [s for s in p.path.split("/") if s]
        if segs and segs[0].lower() not in skip:
            return segs[0].lower()
        return ""

    def _read_personal_name(self, page, personal_url: str) -> str:
        """读取绑定个人号的显示名，用于在头像菜单里准确点中个人账号入口。"""
        if not personal_url:
            return ""
        try:
            page.goto(fb_english_url(personal_url), wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)
            title = page.title() or ""
            name = re.sub(r"^\(\d+\+?\)\s*", "", title).split("|")[0].strip()
            if name.lower() in ("facebook", "log in", "login"):
                name = ""
            if not name:
                try:
                    name = (page.evaluate(
                        "() => { const m = document.querySelector('meta[property=\"og:title\"]');"
                        " return m && m.content ? m.content : ''; }"
                    ) or "").replace("| Facebook", "").strip()
                except Exception:
                    name = ""
            if not name:
                try:
                    h1 = page.locator("h1").first
                    if h1.count():
                        name = (h1.inner_text() or "").strip()
                except Exception:
                    name = ""
            if not name:
                name = _profile_name_from_page(page)
            if not name or _is_bogus_fb_name(name):
                return ""
            return name.strip()
        except Exception:
            return ""

    def _try_switch_to_personal(self, page, personal_url: str, personal_name: str = "") -> bool:
        """通过 FB 右上角头像菜单切回个人账号：优先按个人主页 id 匹配，其次按个人号名称匹配。"""
        try:
            page.goto(fb_english_url("https://www.facebook.com/"), wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
        except Exception:
            return False
        opened = False
        for sel in (
            'div[role="button"][aria-label*="個人檔案"]',
            'div[role="button"][aria-label*="个人主页"]',
            'div[role="button"][aria-label*="Your profile"]',
            'a[role="button"][aria-label*="個人檔案"]',
            '[aria-label="你的個人檔案"]',
            '[aria-label="Your profile"]',
        ):
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=3000)
                    opened = True
                    break
            except Exception:
                continue
        if not opened:
            try:
                opened = bool(page.evaluate(
                    """() => {
                      const nodes = Array.from(document.querySelectorAll(
                        'div[role="button"], a[role="button"], button, [role="link"]'));
                      const list = [];
                      for (const el of nodes) {
                        const r = el.getBoundingClientRect();
                        if (r.width < 16 || r.height < 16) continue;
                        if (r.top > 90 || r.left < window.innerWidth * 0.6) continue;
                        list.push(el);
                      }
                      list.sort((a, b) => b.getBoundingClientRect().left - a.getBoundingClientRect().left);
                      const target = list.find((el) => el.querySelector('img, svg, image')) || list[0];
                      if (!target) return false;
                      target.click();
                      return true;
                    }"""
                ))
            except Exception:
                opened = False
        if not opened:
            return False
        page.wait_for_timeout(2200)
        target_id = self._fb_pid(personal_url)
        name_low = (personal_name or "").strip().lower()
        try:
            clicked = bool(page.evaluate(
                """([targetId, nameLow]) => {
                  const vis = (el) => {
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < window.innerHeight;
                  };
                  const clickEl = (el) => {
                    const btn = el.querySelector('div[role="button"], button, [role="link"]');
                    if (btn && btn !== el && vis(btn)) { btn.click(); return true; }
                    el.click();
                    return true;
                  };
                  const skipRe = /查看所有|view all|個人檔案|个人主页|your profile/i;
                  const nodes = Array.from(document.querySelectorAll(
                    'a[href], div[role="button"], [role="link"], [role="menuitem"], button, li, div'));
                  const id = String(targetId || '').toLowerCase();
                  if (id) {
                    for (const el of nodes) {
                      if (!vis(el)) continue;
                      const href = (el.getAttribute && el.getAttribute('href')) || '';
                      const h = href.toLowerCase();
                      if (h.includes('profile.php?id=' + id) || h === '/' + id + '/'
                          || h === '/' + id) {
                        return clickEl(el);
                      }
                    }
                  }
                  if (nameLow) {
                    let best = null;
                    for (const el of nodes) {
                      if (!vis(el)) continue;
                      const t = (el.innerText || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                      if (!t || t.length > 60) continue;
                      if (skipRe.test(t)) continue;
                      if (t === nameLow) {
                        const r = el.getBoundingClientRect();
                        if (!best || r.width * r.height > best._area) {
                          best = el;
                          best._area = r.width * r.height;
                        }
                      }
                    }
                    if (best) return clickEl(best);
                  }
                  return false;
                }""",
                [target_id, name_low],
            ))
        except Exception:
            clicked = False
        page.wait_for_timeout(3500)
        # 切换时可能弹出确认框
        for text in ("切換", "Switch", "切換身分", "切換帳號", "切換個人檔案"):
            try:
                btn = page.get_by_role("button", name=re.compile(rf"^{re.escape(text)}$", re.I)).first
                if btn.count() and btn.is_visible():
                    btn.click()
                    page.wait_for_timeout(2500)
                    break
            except Exception:
                continue
        return clicked

    def _try_switch_to_page(self, page, page_url: str, page_name: str = "") -> bool:
        """通过 FB 右上角头像菜单切换到目标公共主页身份。

        自动建页 / 新主页的浏览器环境继承的是个人号登录态，直接打开主页可能只看到
        「Manage Page」管理视图而没有发布框；切到主页身份后发布框才会出现。
        """
        if not (page_url or "").strip():
            return False
        try:
            page.goto(fb_english_url("https://www.facebook.com/"), wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)
        except Exception:
            return False
        target_id = self._fb_pid(page_url)
        name_low = (page_name or "").strip().lower()

        def click_avatar() -> bool:
            for sel in (
                'div[role="button"][aria-label*="個人檔案"]',
                'div[role="button"][aria-label*="个人主页"]',
                'div[role="button"][aria-label*="Your profile"]',
                'a[role="button"][aria-label*="個人檔案"]',
                '[aria-label="你的個人檔案"]',
                '[aria-label="Your profile"]',
            ):
                try:
                    loc = page.locator(sel).first
                    if loc.count() and loc.is_visible():
                        loc.click(timeout=3000)
                        return True
                except Exception:
                    continue
            try:
                return bool(page.evaluate(
                    """() => {
                      const nodes = Array.from(document.querySelectorAll(
                        'div[role="button"], a[role="button"], button, [role="link"]'));
                      const list = [];
                      for (const el of nodes) {
                        const r = el.getBoundingClientRect();
                        if (r.width < 16 || r.height < 16) continue;
                        if (r.top > 90 || r.left < window.innerWidth * 0.6) continue;
                        list.push(el);
                      }
                      list.sort((a, b) => b.getBoundingClientRect().left - a.getBoundingClientRect().left);
                      const target = list.find((el) => el.querySelector('img, svg, image')) || list[0];
                      if (!target) return false;
                      target.click();
                      return true;
                    }"""
                ))
            except Exception:
                return False

        def click_target() -> bool:
            try:
                return bool(page.evaluate(
                    """([targetId, nameLow]) => {
                      const vis = (el) => {
                        const r = el.getBoundingClientRect();
                        return r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < window.innerHeight;
                      };
                      const clickEl = (el) => {
                        const btn = el.querySelector('div[role="button"], button, [role="link"]');
                        if (btn && btn !== el && vis(btn)) { btn.click(); return true; }
                        el.click();
                        return true;
                      };
                      const skipRe = /see all|view all|查看所有|檢視全部|your profile|個人檔案|个人主页/i;
                      const nodes = Array.from(document.querySelectorAll(
                        'a[href], div[role="button"], [role="link"], [role="menuitem"], button, li, div'));
                      const id = String(targetId || '').toLowerCase();
                      if (id) {
                        for (const el of nodes) {
                          if (!vis(el)) continue;
                          const href = (el.getAttribute && el.getAttribute('href')) || '';
                          const h = href.toLowerCase();
                          if (h.includes('profile.php?id=' + id)) return clickEl(el);
                        }
                      }
                      if (nameLow) {
                        let best = null;
                        for (const el of nodes) {
                          if (!vis(el)) continue;
                          const t = (el.innerText || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                          if (!t || t.length > 80) continue;
                          if (skipRe.test(t)) continue;
                          if (t === nameLow) {
                            const r = el.getBoundingClientRect();
                            if (!best || r.width * r.height > best._area) {
                              best = el;
                              best._area = r.width * r.height;
                            }
                          }
                        }
                        if (best) return clickEl(best);
                      }
                      return false;
                    }""",
                    [target_id, name_low],
                ))
            except Exception:
                return False

        if not click_avatar():
            return False
        page.wait_for_timeout(2000)
        clicked = click_target()
        if not clicked:
            for text in ("See all profiles", "查看所有個人檔案", "查看所有个人档案", "查看全部"):
                try:
                    btn = page.get_by_text(text, exact=False).first
                    if btn.count() and btn.is_visible():
                        btn.click(timeout=5000)
                        page.wait_for_timeout(2000)
                        clicked = click_target()
                        if clicked:
                            break
                except Exception:
                    continue
        if not clicked:
            return False
        page.wait_for_timeout(3000)
        for text in ("Switch", "Switch Now", "切換", "切换", "切換身分", "確認", "Confirm"):
            try:
                btn = page.get_by_role("button", name=re.compile(rf"^{re.escape(text)}$", re.I)).first
                if btn.count() and btn.is_visible():
                    btn.click(timeout=5000)
                    page.wait_for_timeout(2500)
                    break
            except Exception:
                continue
        try:
            page.goto(fb_english_url(page_url), wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(4000)
        except Exception:
            pass
        return True

    def _try_switch_fb_language_english(self, page) -> bool:
        """把账号自身的 Facebook 语言设为 English (US)。

        URL 上的 locale=en_US 对已登录账号无效（账号语言优先），建页表单会变成越南语等
        其它语言，导致类目/按钮识别失败，所以这里直接改账号语言设置，改完再建页。
        """
        try:
            page.goto(fb_english_url("https://www.facebook.com/settings?tab=language"),
                      wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(4000)
        except Exception as exc:
            self.log(f"[FB] 打开语言设置失败：{exc}")
            return False
        try:
            body = page.inner_text("body")
        except Exception:
            body = ""
        if "English (US)" in body and re.search(r"Facebook language|Ngôn ngữ Facebook|Facebook 語言|Facebook 语言", body, re.I):
            self.log("[FB] 账号语言已是 English (US)，无需切换")
            return True
        # 找「Facebook language」那一行，再点旁边的编辑按钮
        row = None
        for kw in ("Facebook language", "Ngôn ngữ Facebook", "Facebook 語言", "Facebook 语言"):
            try:
                cand = page.get_by_text(kw, exact=False).first
                if cand.count() and cand.is_visible():
                    row = cand
                    break
            except Exception:
                continue
        if row is None:
            self.log("[FB] 语言设置页结构未识别，跳过自动切换（继续按多语言文案识别）")
            return False
        try:
            row.scroll_into_view_if_needed()
        except Exception:
            pass
        for pat in (r"^編輯$", r"^编辑$", r"^Chỉnh sửa$", r"^Edit$", r"Chỉnh sửa", r"Edit"):
            try:
                btn = page.get_by_role("button", name=re.compile(pat, re.I)).first
                if btn.count() and btn.is_visible():
                    btn.click(timeout=8000)
                    page.wait_for_timeout(2500)
                    break
            except Exception:
                continue
        # 在语言列表里选 English (US)
        picked = False
        for pat in (r"English \(US\)", r"English \(US\) "):
            try:
                opt = page.get_by_text(re.compile(pat)).first
                if opt.count() and opt.is_visible():
                    opt.click(timeout=8000)
                    page.wait_for_timeout(2000)
                    picked = True
                    break
            except Exception:
                continue
        if not picked:
            self.log("[FB] 未能在语言列表中选中 English (US)")
            return False
        for pat in (r"^儲存$", r"^保存$", r"^Save$", r"^Lưu$", r"Save changes", r"Lưu thay đổi"):
            try:
                btn = page.get_by_role("button", name=re.compile(pat, re.I)).first
                if btn.count() and btn.is_visible():
                    btn.click(timeout=8000)
                    page.wait_for_timeout(2500)
                    break
            except Exception:
                continue
        try:
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            body = page.inner_text("body")
        except Exception:
            body = ""
        ok = "English (US)" in body
        self.log("[FB] 账号语言已切换为 English (US)" if ok
                 else "[FB] 语言切换结果未确认，继续按多语言文案识别")
        return ok

    def _cr_handle_type_and_start(self, page) -> None:
        """类型选择屏：先选中创作者并校验，再点「开始/Get started」进入表单。"""
        try:
            cr = self._cr_pick_creator(page)
        except Exception:
            return
        if not cr.get("present"):
            return
        deadline = time.time() + 12
        while time.time() < deadline and not cr.get("picked"):
            try:
                page.wait_for_timeout(800)
                cr = self._cr_pick_creator(page)
            except Exception:
                break
        if not cr.get("picked"):
            self.log(f"[建页] 类型屏未选上「创作者」，暂不点击开始：{(cr.get('labels') or [])[:6]}")
            return
        self.log("[建页] 类型屏已确认选中「创作者」")
        for pat in (r"^开始$", r"^開始$", r"^开始使用$", r"^開始使用$", r"^Get started$",
                    r"^Start$", r"^继续$", r"^繼續$", r"^Continue$", r"^下一步$", r"^Next$",
                    r"^创建公共主页$", r"^建立公共主页$", r"^Create Page$", r"^Create a Page$"):
            btn = self._find_button(page, (pat,), enabled_only=True)
            if btn is not None:
                self._cr_click_btn(page, btn, "[建页] 类型屏点击「{text}」进入创建表单")
                try:
                    page.wait_for_timeout(2500)
                except Exception:
                    pass
                return

    def _open_create_form(self, page, personal_url: str, job_id: int, token: str) -> bool:
        """打开建页表单并等到名称输入框出现（参考爆爆龙入口流程）。

        优先直达 /pages/create；若出现类型选择屏先选「创作者」再开始；
        仍不行再走 /pages/ 列表的「+ 创建公共主页」入口；最后才尝试切回个人账号。
        """
        def try_direct() -> bool:
            try:
                page.goto(fb_english_url("https://www.facebook.com/pages/create"),
                          wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2800)
            except Exception as exc:
                self.log(f"[建页] 打开建页页失败：{exc}")
                return False
            if "login" in (page.url or "").lower():
                return False
            if self._find_page_name_input(page, wait_ms=2500) is not None:
                return True
            self._cr_handle_type_and_start(page)
            if self._find_page_name_input(page, wait_ms=6000) is not None:
                return True
            # 部分账号先落在介绍/引导页，需要点「开始使用/Get started」
            for pat in (r"^开始使用$", r"^開始使用$", r"^Get started$", r"^创建公共主页$",
                        r"^建立公共主页$", r"^Create Page$", r"^Create a Page$"):
                btn = self._find_button(page, (pat,), enabled_only=True)
                if btn is None:
                    continue
                self._cr_click_btn(page, btn, "[建页] 点击「{text}」进入建页流程")
                try:
                    page.wait_for_timeout(2500)
                except Exception:
                    pass
                self._cr_handle_type_and_start(page)
                if self._find_page_name_input(page, wait_ms=6000) is not None:
                    return True
                break
            return False

        def try_pages_list() -> bool:
            try:
                page.goto(fb_english_url("https://www.facebook.com/pages/"),
                          wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(3500)
            except Exception as exc:
                self.log(f"[建页] 打开公共主页列表失败：{exc}")
                return False
            if "login" in (page.url or "").lower():
                return False
            btn = self._find_button(page, (
                r"^(?:\+\s*)?(?:创建公共主页|建立公共主页|創建主頁|创建主页|Create Page|Create a Page|Create new Page)$",
            ), enabled_only=True)
            if btn is None:
                return False
            self._cr_click_btn(page, btn, "[建页] 列表页点击「{text}」")
            try:
                page.wait_for_timeout(2500)
            except Exception:
                pass
            if self._find_page_name_input(page, wait_ms=1500) is not None:
                return True
            self._cr_handle_type_and_start(page)
            return self._find_page_name_input(page, wait_ms=8000) is not None

        if try_direct():
            return True
        self.log("[建页] 直达建页入口未出现表单，改走公共主页列表入口…")
        if try_pages_list():
            return True
        self.log("[建页] 建页入口不可用（当前浏览器可能停在公共主页身份），尝试切回个人账号…")
        try:
            personal_name = self._read_personal_name(page, personal_url)
            if personal_name:
                self.log(f"[建页] 绑定个人号名称：{personal_name}")
            self._try_switch_to_personal(page, personal_url, personal_name)
        except Exception as exc:
            self.log(f"[建页] 自动切换身份异常：{exc}")
        if try_direct() or try_pages_list():
            self.log("[建页] 已切回个人账号身份，继续建页")
            return True
        self.log("[建页] 自动切回未成功，已上报待人工；请在浏览器里切回个人账号（最长等待 15 分钟）")
        self._report_page_job(job_id, "verify_required", token,
                              note="当前浏览器身份为主页，请在浏览器切回个人账号")
        deadline = time.time() + 15 * 60
        while time.time() < deadline:
            if page.is_closed():
                return False
            page.wait_for_timeout(5000)
            cur = (page.url or "").lower()
            if "/pages/create" in cur or "/pages/" in cur:
                if self._find_page_name_input(page, wait_ms=500) is not None:
                    self.log("[建页] 检测到已切回个人账号，继续建页")
                    return True
                # 人工切回后出现类型屏时，帮用户选中创作者并进入表单
                try:
                    cr = self._cr_pick_creator(page)
                    if cr.get("present") and cr.get("picked"):
                        self._cr_handle_type_and_start(page)
                except Exception:
                    pass
                continue
            if try_direct():
                self.log("[建页] 检测到已切回个人账号，继续建页")
                return True
        self.log(f"[FB] 页面诊断：{self._page_probe(page)[:900]}")
        return False

    def _find_page_name_input(self, page, wait_ms: int = 0):
        """按多套选择器轮询找主页名称输入框（兼容英文/繁简中文与改版后的占位文案）。"""
        label_re = re.compile(
            r"Page name|主页名称|主頁名稱|專頁名稱|主页名稱|粉絲專頁名稱|粉丝专页名称|Tên Trang", re.I
        )
        selectors = [
            'input[aria-label*="Page name" i]',
            'input[aria-label*="主页名称"]',
            'input[aria-label*="主頁名稱"]',
            'input[aria-label*="專頁名稱"]',
            'input[aria-label*="Tên Trang" i]',
            'input[aria-label*="名稱"]',
            'input[placeholder*="Page name" i]',
            'input[placeholder*="主页名称"]',
            'input[placeholder*="主頁名稱"]',
            'input[placeholder*="專頁名稱"]',
            'input[placeholder*="Tên Trang" i]',
            'input[placeholder*="名稱"]',
            'input[placeholder*="名称"]',
            'input[name="name"]',
        ]
        deadline = time.time() + (wait_ms / 1000.0 if wait_ms > 0 else 0)
        while True:
            try:
                label = page.get_by_label(label_re).first
                if label.count() and label.is_visible():
                    return label
            except Exception:
                pass
            loc = self._first_visible(page, selectors)
            if loc is not None:
                return loc
            if time.time() >= deadline:
                return None
            page.wait_for_timeout(800)

    def _fill_page_name(self, page, name: str) -> None:
        loc = self._find_page_name_input(page, wait_ms=15000)
        if loc is None:
            # 类型选择屏（创作者/商舍）先选创作者再开始，避免误点默认项
            try:
                cr = self._cr_pick_creator(page)
                if cr.get("present"):
                    self._cr_handle_type_and_start(page)
                    loc = self._find_page_name_input(page, wait_ms=8000)
            except Exception:
                pass
        if loc is None:
            # 改版后的引导页/入口按钮：尝试点开后再找
            for pat in (
                r"開始使用", r"开始使用", r"Get started",
                r"建立專頁", r"建立粉丝专页", r"建立粉絲專頁", r"建立新的專頁",
                r"Create Page", r"Create a Page", r"創建主頁", r"创建主页",
            ):
                try:
                    btn = page.get_by_role("button", name=re.compile(pat, re.I)).first
                    if btn.count() and btn.is_visible() and btn.is_enabled():
                        btn.click(timeout=3000)
                        page.wait_for_timeout(2500)
                        loc = self._find_page_name_input(page, wait_ms=8000)
                        if loc is not None:
                            break
                except Exception:
                    continue
        if loc is None:
            # 兜底：创建页里的第一个可见文本输入框
            low = (page.url or "").lower()
            try:
                body_head = (page.inner_text("body") or "")[:1500]
            except Exception:
                body_head = ""
            if ("page" in low or "/pages" in low
                    or "Create Page" in body_head or "建立專頁" in body_head or "创建主页" in body_head):
                loc = self._first_visible(page, ['input[type="text"]', 'input:not([type])'])
        if loc is None:
            self.log(f"[FB] 页面诊断：{self._page_probe(page)[:900]}")
            raise RuntimeError("未找到主页名称输入框，Facebook 页面可能已改版")
        loc.click()
        try:
            loc.fill("")
        except Exception:
            pass
        loc.fill(name)

    def _find_category_input(self, page):
        """找到建页表单里的类别搜索/下拉输入框（不同语言、不同表单结构）。"""
        return self._first_visible(page, [
            'input[placeholder*="搜尋類別"]',
            'input[placeholder*="搜索类别"]',
            'input[placeholder*="Search categories" i]',
            'input[placeholder*="hạng mục" i]',
            'input[placeholder*="danh mục" i]',
            'input[aria-label*="類別"]',
            'input[aria-label*="类别"]',
            'input[aria-label*="Category" i]',
            'input[aria-label*="hạng mục" i]',
            'div[role="combobox"] input',
            'input[role="combobox"]',
        ])

    _PAGE_CATEGORY_LABELS = (
        "Reels creator", "Reel creator", "Reels 創作者", "Reels 创作者",
        "Entertainment", "娛樂", "娱乐", "Digital creator", "數碼創作者", "数字创作者",
    )

    def _page_category_selected(self, page, category: str = "") -> bool:
        """判断类别是否已选中：兼容“选中后输入框仍为空、类别以标签展示”的新版表单。"""
        labels = list(self._PAGE_CATEGORY_LABELS)
        if category:
            labels.insert(0, str(category))
        js = r"""(labels) => {
          const S = (el) => (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
          const vis = (el) => {
            if (!el || !el.getBoundingClientRect) return false;
            const r = el.getBoundingClientRect();
            if (r.width <= 0 || r.height <= 0) return false;
            const st = getComputedStyle(el);
            return st.visibility !== 'hidden' && st.display !== 'none' && parseFloat(st.opacity || '1') > 0.05;
          };
          const norms = labels.map(x => String(x || '').replace(/\s+/g, ' ').trim().toLowerCase())
            .filter(Boolean);
          const match = (t) => {
            const v = String(t || '').replace(/\s+/g, ' ').trim().toLowerCase();
            if (!v || v.length > 90) return false;
            return norms.some(L => v === L || (v.includes(L) && v.length <= L.length + 12));
          };
          const listOpen = [...document.querySelectorAll('[role="listbox"],[role="option"]')].some(vis);
          const inputs = [...document.querySelectorAll(
            'input[placeholder*="earch categor" i],input[placeholder*="搜尋類別"],input[placeholder*="搜索类别"],' +
            'input[aria-label*="类别" i],input[aria-label*="類別" i],input[aria-label*="Category" i],' +
            'input[role="combobox"],div[role="combobox"] input')].filter(vis);
          const input = inputs[0] || null;
          if (input) {
            const val = (input.value || '').trim();
            if (val && match(val) && !listOpen) return {selected: true, reason: 'input-value'};
            // 选中后类别常显示为输入框附近的标签/按钮，而不是填回 input
            let p = input.parentElement;
            for (let d = 0; d < 6 && p; d++, p = p.parentElement) {
              const items = [...p.querySelectorAll('span,div,button,a,strong')].filter(el =>
                vis(el) && ![...el.children].some(c => S(c).length > 0) &&
                !el.closest('[role="listbox"],[role="option"],[role="menu"]'));
              for (const el of items) {
                if (match(S(el))) return {selected: true, reason: 'chip'};
                const al = el.getAttribute('aria-label') || '';
                if (al && match(al)) return {selected: true, reason: 'aria-label'};
              }
              if (p.getAttribute && p.getAttribute('role') === 'dialog') break;
            }
          } else {
            // 选中后输入框可能被隐藏/替换为类别标签：从 Category 标签所在容器里找已选标签
            const labelEl = [...document.querySelectorAll('label,span,div,legend')].find(el => {
              if (!vis(el)) return false;
              if ([...el.children].some(c => S(c).length > 0)) return false;
              const t = S(el).toLowerCase();
              return t === 'category' || t === 'category (required)' ||
                     t.startsWith('category') || t.includes('类别') || t.includes('類別');
            });
            if (labelEl) {
              let p = labelEl.parentElement;
              for (let d = 0; d < 5 && p; d++, p = p.parentElement) {
                const items = [...p.querySelectorAll('span,div,button,a,strong')].filter(el =>
                  vis(el) && ![...el.children].some(c => S(c).length > 0) &&
                  !el.closest('[role="listbox"],[role="option"],[role="menu"]'));
                for (const el of items) {
                  if (match(S(el)) || match(el.getAttribute('aria-label') || ''))
                    return {selected: true, reason: 'chip-near-label'};
                }
                if (p.getAttribute && p.getAttribute('role') === 'dialog') break;
              }
            }
          }
          const checked = [...document.querySelectorAll(
            '[aria-selected="true"],[aria-checked="true"]')].filter(vis);
          if (checked.some(el => match(S(el)) || match(el.getAttribute('aria-label') || '')))
            return {selected: true, reason: 'aria-checked'};
          return {selected: false, reason: 'none'};
        }"""
        try:
            info = page.evaluate(js, labels) or {}
        except Exception:
            return False
        return bool(info.get("selected"))

    def _pick_page_category(self, page, category: str) -> bool:
        """选择主页类别；返回是否已选中/已点击匹配项，成功一次后调用方不再重复尝试。"""
        if self._page_category_selected(page, category):
            self.log("[FB] 类别已处于选中状态，跳过重复选择")
            return True
        loc = self._find_category_input(page)
        if loc is None:
            self.log("[FB] 未找到类别搜索框，稍后可在浏览器手动选择")
            return False
        candidates = [
            category,
            "Reels creator", "Reel creator", "Reels 創作者", "Reels 创作者", "Reels",
            "Entertainment", "娛樂", "娱乐", "Giải trí",
            "Digital creator", "數碼創作者", "数字创作者", "Nhà sáng tạo Reels",
            "Người sáng tạo kỹ thuật số",
        ]

        def click_matching_option(label: str) -> bool:
            """只点文字匹配的选项；用鼠标坐标/JS 兜底，避免 locator.click 被浮层挡住超时。"""
            selectors = (
                '[role="option"]',
                'div[role="listbox"] [role="option"]',
                'ul[role="listbox"] li',
                '[role="listbox"] [role="button"]',
            )
            for sel in selectors:
                try:
                    options = page.locator(sel)
                    n = min(options.count(), 12)
                    for i in range(n):
                        opt = options.nth(i)
                        try:
                            if not opt.is_visible():
                                continue
                            txt = (opt.inner_text() or "").strip()
                            if not txt or label.lower() not in txt.lower():
                                continue
                            if self._robust_click(page, opt, timeout=3000):
                                return True
                        except Exception:
                            continue
                except Exception:
                    continue
            return False

        seen = set()
        for idx, raw_label in enumerate(candidates):
            label = (raw_label or "").strip()
            if not label or label in seen:
                continue
            seen.add(label)
            # 只对主类别做完整候选尝试；英文界面下前几个候选应很快命中
            try:
                loc.click(timeout=3000)
            except Exception:
                self._robust_click(page, loc, timeout=2500)
            try:
                page.keyboard.press("Control+A")
                page.keyboard.press("Backspace")
                loc.fill("")
            except Exception:
                pass
            try:
                loc.fill(label)
            except Exception:
                try:
                    page.keyboard.type(label, delay=45)
                except Exception:
                    continue
            picked = False
            for _ in range(5):  # 等下拉结果渲染，单候选最多约 2.5 秒
                page.wait_for_timeout(500)
                if click_matching_option(label):
                    picked = True
                    break
            if picked:
                page.wait_for_timeout(900)
                selected = self._page_category_selected(page, category)
                if selected:
                    self.log(f"[FB] 已选择类别：{label}")
                else:
                    # 已点到匹配项：不再换别的候选反复清空/重输，后续交给校验/人工补选
                    self.log(f"[FB] 已点击匹配类别选项：{label}，停止重复尝试")
                return True
            # 有精确匹配选项但点击失败时，用键盘回车兜底再核对
            try:
                page.keyboard.press("Enter")
                page.wait_for_timeout(700)
                if self._page_category_selected(page, category):
                    self.log(f"[FB] 已通过回车选择类别：{label}")
                    return True
            except Exception:
                pass
            try:
                page.keyboard.press("Escape")
                page.wait_for_timeout(200)
            except Exception:
                pass
            if idx >= 4:
                # 英文界面还没命中就直接试快捷按钮，避免无限延长卡在类别选择
                break
        # 热门类别快捷按钮/菜单项（界面语言可能是繁体/简体/英文/越南文）
        for label in ("Reels creator", "Reel creator", "Reels 創作者", "Reels 创作者",
                      "Digital creator", "數碼創作者", "数字创作者",
                      "Entertainment", "娛樂", "娱乐"):
            for role in ("button", "menuitem"):
                try:
                    chip = page.get_by_role(role, name=re.compile(re.escape(label), re.I)).first
                    if chip.count() and chip.is_visible():
                        if self._robust_click(page, chip, timeout=4000):
                            page.wait_for_timeout(800)
                            self.log(f"[FB] 已选择类别（快捷）：{label}")
                            return True
                except Exception:
                    continue
        try:
            loc.fill("")
        except Exception:
            pass
        self.log("[FB] 未能自动选中类别，等待你在浏览器手动选择或稍后补选")
        return False

    def _fill_page_bio(self, page, bio: str) -> None:
        if not bio:
            return
        if self._fill_bio_if_present(page, bio):
            return
        self.log("[FB] 未找到简介输入框，跳过简介")

    # 建页提交按钮文案：FB 在「一步建页」与「多步向导」之间改过版本，这里都覆盖。
    PAGE_SUBMIT_BUTTONS = (
        r"^建立專頁$", r"^建立粉絲專頁$", r"^建立粉丝专页$", r"^建立主頁$", r"^创建主页$",
        r"^建立新的專頁$", r"^Create Page$", r"^Create a Page$",
        r"^Tạo Trang$", r"^Tạo trang$",
        r"^完成$", r"^Done$", r"^Finish$", r"^建立$", r"^Create$", r"^Xong$", r"^Hoàn tất$",
    )
    PAGE_NEXT_BUTTONS = (
        r"^下一步$", r"^下一步驟$", r"^Next$", r"^Continue$",
        r"^繼續$", r"^继续$", r"^Tiếp tục$",
    )
    PAGE_SKIP_BUTTONS = (
        r"^Skip$", r"^Skip for now$", r"^Not now$", r"^Later$", r"^Do this later$",
        r"^略過$", r"^略过$", r"^跳過$", r"^跳过$", r"^稍後再說$", r"^暂不$", r"^之後再說$",
        r"^Bỏ qua$", r"^Để sau$",
    )

    @staticmethod
    def _button_enabled(btn) -> bool:
        try:
            if (btn.get_attribute("aria-disabled") or "").lower() == "true":
                return False
            return btn.is_enabled()
        except Exception:
            return True

    @staticmethod
    def _button_roots(page) -> list:
        """建页表单可能被放进弹窗 iframe，主文档找不到时同时搜子框架。"""
        roots = [page]
        try:
            for frame in page.frames:
                if frame != page.main_frame:
                    roots.append(frame)
        except Exception:
            pass
        return roots

    def _find_button(self, page, patterns: tuple, enabled_only: bool = False):
        """按文案正则找可见按钮（含 iframe），返回第一个匹配元素。

        只认真正可点的节点：role=button/可点击祖先。之前用裸文本匹配会命中
        表单标题（如 <h1>建立專頁</h1>），点它没有任何反应，导致向导卡在第一步。
        """
        clickable_js = (
            "(el) => !!(el.closest && el.closest("
            "'[role=\"button\"],button,a,[role=\"link\"],[role=\"menuitem\"],[role=\"option\"]'))"
        )
        for root in self._button_roots(page):
            for pat in patterns:
                rx = re.compile(pat, re.I)
                for role in ("button", "menuitem"):
                    try:
                        loc = root.get_by_role(role, name=rx)
                        for i in range(min(loc.count(), 5)):
                            cand = loc.nth(i)
                            if not cand.is_visible():
                                continue
                            if enabled_only and not self._button_enabled(cand):
                                continue
                            return cand
                    except Exception:
                        pass
                try:
                    loc = root.get_by_text(rx)
                    for i in range(min(loc.count(), 5)):
                        cand = loc.nth(i)
                        if not cand.is_visible():
                            continue
                        try:
                            if not cand.evaluate(clickable_js):
                                continue
                        except Exception:
                            continue
                        if enabled_only and not self._button_enabled(cand):
                            continue
                        return cand
                except Exception:
                    pass
        return None

    @staticmethod
    def _button_text(btn) -> str:
        """按钮可读文案，仅用于日志。"""
        try:
            text = (btn.inner_text() or "").strip()
        except Exception:
            text = ""
        if not text:
            try:
                text = (btn.get_attribute("aria-label") or "").strip()
            except Exception:
                text = ""
        return text[:20] or "按钮"

    @staticmethod
    def _on_create_form(page) -> bool:
        """是否仍停在建页表单（/pages/create、/pages/creation、/page_creation 都算）。"""
        return bool(re.search(r"/pages?[/_]?creat", (page.url or "").lower()))

    def _fill_bio_if_present(self, page, bio: str) -> bool:
        """建页向导/变体详情屏出现签名框且为空时补填；没有或已有内容返回 False。"""
        if not bio:
            return False
        try:
            loc = self._first_visible(page, [
                'textarea[aria-label*="Bio" i]',
                'textarea[aria-label*="简介"]',
                'textarea[aria-label*="簡介"]',
                'textarea[aria-label*="签名"]',
                'textarea[aria-label*="簽名"]',
                'textarea[aria-label*="Tiểu sử" i]',
                'textarea[placeholder*="Bio" i]',
                'textarea[placeholder*="简介"]',
                'textarea[placeholder*="Tiểu sử" i]',
                'div[contenteditable="true"][aria-label*="Bio" i]',
                'div[contenteditable="true"][aria-label*="简介"]',
                'div[contenteditable="true"][aria-label*="簡介"]',
            ])
            if loc is None:
                loc = self._cr_find_near_label_input(
                    page,
                    ("Bio", "简介", "簡介", "个性签名", "個性簽名", "Description", "About",
                     "Tiểu sử"),
                )
            if loc is None:
                return False
            is_ce = False
            try:
                is_ce = bool(loc.evaluate(
                    "el => el.getAttribute('contenteditable') === 'true'"
                ))
            except Exception:
                is_ce = False
            if is_ce:
                try:
                    if (loc.inner_text() or "").strip():
                        return False
                except Exception:
                    pass
                try:
                    loc.click(timeout=3000)
                except Exception:
                    self._robust_click(page, loc, timeout=3000)
                page.keyboard.press("Control+a")
                page.keyboard.press("Backspace")
                page.keyboard.insert_text(bio)
            else:
                try:
                    if (loc.input_value() or "").strip():
                        return False
                except Exception:
                    pass
                loc.click()
                loc.fill(bio)
            page.wait_for_timeout(400)
            return True
        except Exception:
            return False

    def _detect_created_page(self, page, name: str, before: list) -> dict | None:
        """建页流程被中断或人工接手后，核对主页是否其实已经创建成功。"""
        try:
            url = page.url or ""
        except Exception:
            url = ""
        token = _fb_entity_token(url)
        if token and not self._on_create_form(page):
            return {"name": name, "url": url, "id": token}
        # 直接看「你管理的主页」列表：新建的主页会出现在里面
        try:
            after = _managed_page_links(page)
        except Exception:
            after = []
        old_urls = {str(r.get("url") or "").rstrip("/") for r in before}
        for row in after:
            u = str(row.get("url") or "").rstrip("/")
            if u and u not in old_urls:
                return {"name": row.get("name") or name, "url": row.get("url"),
                        "id": row.get("id") or ""}
        for row in after:
            if (row.get("name") or "").strip().lower() == name.lower() and row.get("url"):
                return {"name": row.get("name") or name, "url": row.get("url"),
                        "id": row.get("id") or ""}
        return None

    def _wait_button(self, page, patterns: tuple, wait_ms: int = 6000, enabled_only: bool = False):
        """在限定时间内轮询等待按钮出现（界面异步渲染时用）。"""
        deadline = time.time() + wait_ms / 1000.0
        while True:
            btn = self._find_button(page, patterns, enabled_only=enabled_only)
            if btn is not None:
                return btn
            if time.time() >= deadline:
                return None
            try:
                page.wait_for_timeout(600)
            except Exception:
                return None

    def _cr_find_text_locator(self, page, labels, timeout: float = 0.0,
                              require_clickable: bool = False):
        """按可见文案找元素（参考爆爆龙 JS_MARK_TEXT）：允许“添加头像 或拖放”等后缀文案。"""
        labels = [str(x) for x in labels if str(x)]
        if not labels:
            return None
        js = r"""(args) => {
          const labels = args.labels, needClick = args.needClick;
          const S = (el) => (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
          const vis = (el) => {
            if (!el || !el.getBoundingClientRect) return false;
            const r = el.getBoundingClientRect();
            if (r.width <= 0 || r.height <= 0) return false;
            const st = getComputedStyle(el);
            return st.visibility !== 'hidden' && st.display !== 'none' && parseFloat(st.opacity || '1') > 0.05;
          };
          const norms = labels.map(x => x.replace(/\s+/g, ' ').trim().toLowerCase());
          let best = null, bestScore = 99;
          for (const el of document.querySelectorAll(
              'button,a,[role="button"],[role="link"],[role="tab"],[role="radio"],label,div,span')) {
            if (!vis(el)) continue;
            if ([...el.children].some(c => S(c).length > 0)) continue;
            const raw = S(el);
            if (!raw || raw.length > 90) continue;
            const t = raw.toLowerCase();
            for (const L of norms) {
              let score = 99;
              if (t === L) score = 0;
              else if (t.startsWith(L + ' ') || t.startsWith(L + '*') || t.startsWith(L + ' ×' ) ||
                       t.startsWith(L + ' 或') || t.startsWith(L + '或') || t.startsWith(L + '，'))
                score = 1;
              else if (raw.length <= L.length + 20 && t.includes(L)) score = 2;
              if (score < bestScore) {
                const clickable = el.closest(
                  'button,a,[role="button"],[role="link"],[role="tab"],[role="radio"],label');
                if (needClick && !clickable) continue;
                best = clickable || el;
                bestScore = score;
              }
            }
            if (bestScore === 0) break;
          }
          if (!best) return '';
          const mark = 'wpcr' + Date.now().toString(36) + Math.floor(Math.random() * 1e6).toString(36);
          best.setAttribute('data-wpcr-mark', mark);
          return mark;
        }"""
        deadline = time.time() + max(0.0, float(timeout))
        while True:
            for root in self._button_roots(page):
                try:
                    mark = root.evaluate(
                        js, {"labels": labels, "needClick": require_clickable}
                    )
                except Exception:
                    continue
                if not mark:
                    continue
                try:
                    loc = root.locator(f'[data-wpcr-mark="{mark}"]').first
                    if loc.count() and loc.is_visible():
                        return loc
                except Exception:
                    continue
            if time.time() >= deadline:
                return None
            try:
                page.wait_for_timeout(500)
            except Exception:
                return None

    def _cr_find_near_label_input(self, page, labels):
        """按可见标签文字找最近的输入框（网站/地址/城市等无 placeholder/aria 的字段）。"""
        js = r"""(args) => {
          const norms = args.labels.map(x =>
            String(x || '').replace(/\s+/g, ' ').trim().replace(/[:：*]+$/, '').trim().toLowerCase());
          const vis = (el) => {
            if (!el || !el.getBoundingClientRect) return false;
            const r = el.getBoundingClientRect();
            if (r.width <= 0 || r.height <= 0) return false;
            const st = getComputedStyle(el);
            if (st.visibility === 'hidden' || st.display === 'none') return false;
            if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') {
              if (el.disabled || el.readOnly) return false;
            }
            return true;
          };
          const isField = (el) => {
            if (!el || !vis(el)) return false;
            if (el.tagName === 'INPUT') {
              const ty = (el.type || 'text').toLowerCase();
              return !['hidden', 'checkbox', 'radio', 'file', 'submit', 'button', 'image'].includes(ty);
            }
            if (el.tagName === 'TEXTAREA') return true;
            return el.getAttribute('contenteditable') === 'true';
          };
          const markField = (el) => {
            const mark = 'wpin' + Date.now().toString(36) + Math.floor(Math.random() * 1e6).toString(36);
            el.setAttribute('data-wpcr-in', mark);
            return mark;
          };
          const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          let node;
          while ((node = walker.nextNode())) {
            const raw = (node.nodeValue || '').replace(/\s+/g, ' ').trim();
            const t = raw.replace(/[:：*]+$/, '').trim().toLowerCase();
            if (!t || !norms.includes(t)) continue;
            const el = node.parentElement;
            if (!el || !vis(el)) continue;
            // 1) 标签后面紧跟的兄弟节点里找
            let sib = el;
            for (let step = 0; step < 4 && sib; step++) {
              let cur = sib.nextElementSibling;
              for (let k = 0; k < 3 && cur; k++, cur = cur.nextElementSibling) {
                if (isField(cur)) return markField(cur);
                const nested = [...cur.querySelectorAll('input,textarea,[contenteditable="true"]')]
                  .find(f => isField(f));
                if (nested) return markField(nested);
              }
              sib = sib.parentElement;
            }
            // 2) 同一容器内最靠近标签之后的字段
            let p = el.parentElement;
            for (let depth = 0; depth < 5 && p; depth++, p = p.parentElement) {
              const fields = [...p.querySelectorAll('input,textarea,[contenteditable="true"]')]
                .filter(f => isField(f));
              if (fields.length) {
                const after = fields.find(f =>
                  (el.compareDocumentPosition(f) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0);
                return markField(after || fields[0]);
              }
            }
          }
          return '';
        }"""
        for root in self._button_roots(page):
            try:
                mark = root.evaluate(js, {"labels": [str(x) for x in labels]})
            except Exception:
                continue
            if not mark:
                continue
            try:
                loc = root.locator(f'[data-wpcr-in="{mark}"]').first
                if loc.count() and loc.is_visible():
                    return loc
            except Exception:
                continue
        return None

    def _cr_pick_first_option(self, page) -> bool:
        """联想下拉里选第一条可见选项（城市等必填自动补全）。"""
        for _ in range(6):
            for sel in ('[role="option"]', 'div[role="listbox"] [role="option"]',
                        'ul[role="listbox"] li'):
                try:
                    loc = page.locator(sel)
                    for i in range(min(loc.count(), 8)):
                        it = loc.nth(i)
                        if not it.is_visible():
                            continue
                        txt = (it.inner_text() or "").strip()
                        if not txt:
                            continue
                        if self._robust_click(page, it, timeout=2500):
                            page.wait_for_timeout(500)
                            return True
                except Exception:
                    continue
            try:
                page.wait_for_timeout(500)
            except Exception:
                break
        try:
            page.keyboard.press("ArrowDown")
            page.wait_for_timeout(250)
            page.keyboard.press("Enter")
            page.wait_for_timeout(400)
            return True
        except Exception:
            return False

    def _cr_fill_near_label(self, page, labels, value: str, timeout: float = 0.0,
                            select_option: bool = False,
                            selectors: tuple = ()) -> bool:
        """按标签文字/选择器找输入框并填值；已填过直接返回 True。"""
        if not value:
            return False
        deadline = time.time() + max(0.0, float(timeout))
        loc = None
        while True:
            loc = self._cr_find_near_label_input(page, labels)
            if loc is None and selectors:
                loc = self._first_visible(page, list(selectors))
            if loc is not None:
                break
            if time.time() >= deadline:
                return False
            page.wait_for_timeout(500)
        try:
            is_ce = False
            try:
                is_ce = bool(loc.evaluate(
                    "el => el.getAttribute('contenteditable') === 'true'"
                ))
            except Exception:
                is_ce = False
            cur = ""
            if is_ce:
                try:
                    cur = (loc.inner_text() or "").strip()
                except Exception:
                    cur = ""
            else:
                try:
                    cur = (loc.input_value() or "").strip()
                except Exception:
                    cur = ""
            if cur:
                return True
            try:
                loc.click(timeout=3000)
            except Exception:
                self._robust_click(page, loc, timeout=3000)
            if is_ce:
                page.keyboard.press("Control+a")
                page.keyboard.press("Backspace")
                page.keyboard.insert_text(value)
            else:
                try:
                    loc.fill(value)
                except Exception:
                    loc.click()
                    page.keyboard.type(value)
            page.wait_for_timeout(650)
            if select_option:
                self._cr_pick_first_option(page)
            return True
        except Exception as exc:
            self.log(f"[建页] 填写字段「{labels[0] if labels else ''}」失败：{exc}")
            return False

    def _cr_pick_creator(self, page) -> dict:
        """类型选择屏必须选中「创作者/Creator」并回读 checked 才放行（移植爆爆龙 JS_CREATOR_PICK）。

        只认视口内可见的 radio 选项或其容器，避免被 off-screen 预加载屏误判把下一步堵死。
        """
        js = r"""() => {
          const norm = s => (s || '').replace(/\s+/g, ' ').trim();
          const KEY = /创作者|創作者|Creator/i;
          const TYPE = /商舍|商家|品牌|創作者|创作者|内容创作|Business|Brand|Creator/i;
          const checked = el => {
            try { if (typeof el.checked === 'boolean' && el.checked) return true; } catch (e) {}
            return (el.getAttribute('aria-checked') || '') === 'true';
          };
          const ownText = el => {
            let t = el.getAttribute('aria-label') || '';
            if (!t) {
              try { if (el.labels && el.labels.length) t = el.labels[0].innerText || ''; } catch (e) {}
            }
            if (!t) {
              let p = el.closest('label') || el.parentElement;
              for (let i = 0; i < 4 && p; i++) {
                if (p.querySelectorAll('[role=radio], input[type=radio]').length > 1) break;
                const s = norm(p.innerText || '');
                if (s) { t = s; break; }
                p = p.parentElement;
              }
            }
            return norm(t);
          };
          const inview = el => {
            if (!el) return false;
            const r = el.getBoundingClientRect();
            if (!(r.width > 0 && r.height > 0)) return false;
            try { if (getComputedStyle(el).visibility === 'hidden') return false; } catch (e) {}
            return r.bottom > 0 && r.right > 0 &&
                   r.top < (window.innerHeight || 99999) && r.left < (window.innerWidth || 99999);
          };
          const inDialog = el => {
            const d = el.closest('[role=dialog]');
            return !!(d && d.getBoundingClientRect().width > 0);
          };
          const opts = [];
          for (const el of document.querySelectorAll('[role=radio], input[type=radio]')) {
            let vis = inview(el), clickEl = el;
            if (!vis) {
              const c = el.closest('label') || el.parentElement;
              if (c && inview(c)) { vis = true; clickEl = c; }
            }
            if (!vis) continue;
            opts.push({el, clickEl, txt: ownText(el), dlg: inDialog(el)});
          }
          let pool = opts;
          const dlgOpts = opts.filter(o => o.dlg);
          if (dlgOpts.length) pool = dlgOpts;
          const labels = pool.map(o => o.txt).filter(Boolean).slice(0, 8);
          const typeLike = pool.filter(o => TYPE.test(o.txt)).length;
          let headingType = false;
          if (pool.length >= 2) {
            for (const h of document.querySelectorAll('[role=heading], h1, h2, h3')) {
              if (!inview(h)) continue;
              const t = norm(h.innerText || '');
              if (t && /类型|類型|哪种|哪種|类别|類別|type/i.test(t)) { headingType = true; break; }
            }
          }
          const present = typeLike > 0 || headingType;
          const cands = pool.filter(o => KEY.test(o.txt));
          if (!cands.length) {
            return {present, picked: false, labels, total: pool.length, txt: ''};
          }
          const t = cands[0];
          if (!checked(t.el)) {
            try { t.clickEl.click(); } catch (e) {}
            if (!checked(t.el)) {
              const lb = t.el.closest('label');
              if (lb) { try { lb.click(); } catch (e) {} }
            }
            if (!checked(t.el)) {
              let inp = null;
              try { inp = t.el.querySelector('input[type=radio]'); } catch (e) {}
              if (inp) { try { inp.click(); } catch (e) {} }
            }
          }
          return {present: true, picked: checked(t.el), labels, total: pool.length,
                  txt: t.txt.slice(0, 60)};
        }"""
        try:
            info = page.evaluate(js) or {}
        except Exception:
            return {"present": False, "picked": False, "labels": []}
        if not info.get("present"):
            return {"present": False, "picked": False, "labels": info.get("labels") or []}
        if not info.get("picked"):
            try:
                page.wait_for_timeout(700)
                info2 = page.evaluate(js) or {}
                if info2.get("picked"):
                    info = info2
            except Exception:
                pass
        return {
            "present": bool(info.get("present")),
            "picked": bool(info.get("picked")),
            "labels": info.get("labels") or [],
        }

    def _cr_upload_card_image(self, page, labels, image: Path | None, kind: str) -> bool:
        """向导里的「添加头像/添加封面照片」卡片上传（参考爆爆龙 _cr_upload_image）。"""
        if not image or not Path(image).exists():
            return False
        loc = self._cr_find_text_locator(page, labels, timeout=0)
        if loc is None:
            return False
        label = "头像" if kind == "avatar" else "封面照片"
        self.log(f"[建页] 向导开始上传{label}…")
        picked = False
        try:
            with page.expect_file_chooser(timeout=6000) as info:
                if not self._robust_click(page, loc, timeout=3500):
                    raise RuntimeError("点击上传卡片失败")
            info.value.set_files(str(image))
            picked = True
        except Exception:
            picked = False
        if not picked:
            picked = self._fb_choose_photo_in_dialog(page, image)
        if not picked:
            self.log(f"[建页] 向导{label}卡片未弹出文件选择器（稍后建页后补设置）")
            return False
        self.log(f"[建页] 向导{label}图片已选择，等待上传生效…")
        try:
            self._fb_confirm_photo_dialog(page)
        except Exception:
            pass
        if kind == "avatar":
            hints = ("删除头像", "更换头像", "Delete profile picture", "Change profile picture")
        else:
            hints = ("删除封面照片", "更换封面照片", "Delete cover photo", "Change cover photo")
        deadline = time.time() + 30
        while time.time() < deadline:
            if self._cr_find_text_locator(page, hints, timeout=0) is not None:
                self.log(f"[建页] 向导{label}图片已生效")
                return True
            try:
                page.wait_for_timeout(800)
            except Exception:
                break
        self.log(f"[建页] 向导{label}已选择但 30 秒未见生效标记，建页后会再次核对")
        return True

    def _cr_click_btn(self, page, btn, note: str) -> bool:
        text = self._button_text(btn)
        self.log(note.format(text=text))
        try:
            btn.scroll_into_view_if_needed(timeout=3000)
        except Exception:
            pass
        try:
            btn.click(timeout=8000)
            return True
        except Exception as exc:
            self.log(f"[建页] 普通点击「{text}」失败：{exc}")
        return self._robust_click(page, btn, timeout=4000)

    # 建页按钮文案：覆盖一步建页、多步向导、繁简中英越文；「创建公共主页」是新版主按钮
    PAGE_CREATE_BUTTONS = (
        r"^创建公共主页$", r"^創建公共主页$", r"^建立公共主頁$", r"^建立公共主页$",
        r"^建立專頁$", r"^建立粉絲專頁$", r"^建立粉丝专页$", r"^建立主頁$", r"^创建主页$",
        r"^建立新的專頁$", r"^Create Page$", r"^Create a Page$",
        r"^Tạo Trang$", r"^Tạo trang$",
    )
    PAGE_SUBMIT_BUTTONS = PAGE_CREATE_BUTTONS + (
        r"^完成$", r"^Done$", r"^Finish$", r"^建立$", r"^Create$", r"^Xong$", r"^Hoàn tất$",
    )
    PAGE_NEXT_BUTTONS = (
        r"^下一步$", r"^下一步驟$", r"^下一個$", r"^下一个$", r"^Next$", r"^Continue$",
        r"^繼續$", r"^继续$", r"^Tiếp tục$",
        r"^Get started$", r"^Start$", r"^开始$", r"^開始$", r"^开始使用$", r"^開始使用$",
    )
    PAGE_SKIP_BUTTONS = (
        r"^Skip$", r"^Skip for now$", r"^Not now$", r"^Later$", r"^Do this later$",
        r"^略過$", r"^略过$", r"^跳過$", r"^跳过$", r"^稍後再說$", r"^暂不$", r"^之後再說$",
        r"^Bỏ qua$", r"^Để sau$",
    )
    PAGE_FINISH_BUTTONS = (
        r"^完成$", r"^Done$", r"^Finish$", r"^Xong$", r"^Hoàn tất$", r"^Save$",
    )

    def _click_create_page(self, page, bio: str = "", category: str = "",
                           name: str = "", avatar: Path | None = None,
                           cover: Path | None = None, city: str = "New York") -> None:
        """推进建页向导（参考爆爆龙尾部状态机）：

        提交「创建公共主页」后，类型选择 / 头像+签名 / 市镇 / 邀请好友 / 完成设置等
        屏幕会随机穿插出现。这里每轮按“当前屏幕上有什么就处理什么”：
        1) 类型屏必须先选中「创作者」并校验，否则绝不点下一步/跳过；
        2) 有城市框就填默认城市并选联想第一条；有签名框空着就补；
        3) 有头像/封面卡片就上传（每类最多试两次，避免重复）；
        4) 有「下一页/跳过/完成」才点；提交前绝不点跳过，避免漏填必填项。
        """
        started = time.time()
        deadline = started + 420
        clicked_step = 0
        submit_clicks = 0
        finish_clicks = 0
        submitted = False
        last_submit_at = 0.0
        last_action = started
        last_note = 0.0
        last_creator_log = 0.0
        creator_ok_logged = False
        name_tried_at = 0.0
        category_tried_at = 0.0
        category_done = False
        category_ok_logged = False
        category_attempts = 0
        bio_tried_at = 0.0
        city_tried_at = 0.0
        city_done = False
        avatar_tried_at = 0.0
        cover_tried_at = 0.0
        avatar_attempts = 0
        cover_attempts = 0
        avatar_done = False
        cover_done = False
        radio_tried_at = 0.0
        radio_done = False
        while time.time() < deadline:
            if not self._on_create_form(page):
                return
            now = time.time()
            # 0) 先看是否触发 FB 建页频率限制：命中后立刻停手，绝不能继续补点/重复尝试
            rate_msg = _fb_page_rate_limit_message(page)
            if rate_msg:
                self.log(f"[建页] Facebook 提示创建过于频繁，立即停止点击：{rate_msg}")
                raise PageCreateRateLimited(rate_msg)
            # 1) 类型选择屏：未真正选中创作者前不放行
            try:
                creator = self._cr_pick_creator(page)
            except Exception:
                creator = {"present": False, "picked": False, "labels": []}
            if creator.get("present"):
                if not creator.get("picked"):
                    if now - last_creator_log > 8:
                        labels = creator.get("labels") or []
                        self.log(f"[建页] 类型屏需先选「创作者」，当前选项：{labels[:6]}")
                        last_creator_log = now
                    try:
                        page.wait_for_timeout(900)
                    except Exception:
                        break
                    continue
                if not creator_ok_logged:
                    self.log("[建页] 类型屏已确认选中「创作者」")
                    creator_ok_logged = True
                    last_action = now

            progress = False
            # 2) 名称/类别（后续屏若再次出现且为空则补填）
            if name and now - name_tried_at > 3:
                try:
                    ni = self._find_page_name_input(page, wait_ms=0)
                    if ni is not None:
                        name_tried_at = now
                        try:
                            cur = (ni.input_value() or "").strip()
                        except Exception:
                            cur = ""
                        if not cur:
                            ni.fill(name)
                            progress = True
                except Exception:
                    pass
            if category:
                # 类别一旦选中（输入框清空但出现类别标签也算）不再反复尝试，避免卡死在类别选择
                if not category_done:
                    try:
                        if self._page_category_selected(page, category):
                            category_done = True
                            if not category_ok_logged:
                                self.log("[建页] 类别已选中")
                                category_ok_logged = True
                            progress = True
                    except Exception:
                        pass
                if not category_done and category_attempts < 3 and now - category_tried_at > 6:
                    try:
                        cat_input = self._find_category_input(page)
                    except Exception:
                        cat_input = None
                    if cat_input is not None:
                        try:
                            cur = (cat_input.input_value() or "").strip()
                        except Exception:
                            cur = ""
                        if cur and category.lower() in cur.lower():
                            # 输入框已是正确类别名（或用户手动输入正确）：不再清空重试
                            category_tried_at = now
                            try:
                                if self._page_category_selected(page, category):
                                    category_done = True
                                    category_ok_logged = True
                                    progress = True
                            except Exception:
                                pass
                        elif not cur:
                            category_tried_at = now
                            category_attempts += 1
                            self.log(f"[建页] 选择类别（第 {category_attempts} 次）…")
                            try:
                                if self._pick_page_category(page, category):
                                    category_done = True
                                    category_ok_logged = True
                                    progress = True
                                    # 等 FB 表单校验状态刷新后再点提交，避免选中类别后同秒点击被吞
                                    page.wait_for_timeout(900)
                                elif category_attempts >= 3:
                                    self.log("[建页] 自动选类别未成功，先等待页面/人工处理，不再反复尝试")
                            except Exception as exc:
                                self.log(f"[建页] 选择类别异常：{exc}")
            # 3) 签名（后续变体屏若出现且为空则补填）
            if bio and now - bio_tried_at > 1.5:
                bio_tried_at = now
                try:
                    if self._fill_bio_if_present(page, bio):
                        progress = True
                except Exception:
                    pass
            # 4) 「完成公共主页设置」屏：市/镇必填 + 联想第一条
            if city and not city_done and now - city_tried_at > 4:
                city_tried_at = now
                try:
                    if self._cr_fill_near_label(
                        page,
                        ("市/镇", "市鎮", "城市", "城镇", "City", "Town"),
                        city, timeout=0, select_option=True,
                        selectors=(
                            'input[aria-label*="City" i]',
                            'input[placeholder*="City" i]',
                            'input[aria-label*="Town" i]',
                            'input[aria-label*="市/镇"]',
                            'input[placeholder*="市/镇"]',
                        ),
                    ):
                        city_done = True
                        progress = True
                        self.log(f"[建页] 已填写市/镇：{city}")
                except Exception:
                    pass
            # 5) 24 小时营业（有就点，没有就跳过）
            if not radio_done and now - radio_tried_at > 3:
                radio_tried_at = now
                try:
                    radio = self._cr_find_text_locator(
                        page,
                        ("24 小时营业", "24 小時營業", "Open 24 hours",
                         "Open 24 hours a day"),
                        timeout=0,
                    )
                    if radio is not None:
                        try:
                            if (radio.get_attribute("aria-checked") or "") != "true":
                                if self._robust_click(page, radio, timeout=2500):
                                    page.wait_for_timeout(500)
                                    progress = True
                        except Exception:
                            pass
                        radio_done = True
                except Exception:
                    pass
            # 6) 头像/封面卡片
            if avatar and not avatar_done and avatar_attempts < 2 and now - avatar_tried_at > 3:
                try:
                    card = self._cr_find_text_locator(
                        page, ("添加照片", "添加头像", "Add photo", "Add profile picture"),
                        timeout=0,
                    )
                except Exception:
                    card = None
                if card is not None:
                    avatar_tried_at = now
                    avatar_attempts += 1
                    if self._cr_upload_card_image(
                        page, ("添加照片", "添加头像", "Add photo", "Add profile picture"),
                        avatar, "avatar",
                    ):
                        avatar_done = True
                        progress = True
            if cover and not cover_done and cover_attempts < 2 and now - cover_tried_at > 3:
                try:
                    card = self._cr_find_text_locator(
                        page, ("添加封面照片", "Add cover photo"), timeout=0
                    )
                except Exception:
                    card = None
                if card is not None:
                    cover_tried_at = now
                    cover_attempts += 1
                    if self._cr_upload_card_image(
                        page, ("添加封面照片", "Add cover photo"), cover, "cover"
                    ):
                        cover_done = True
                        progress = True
            if progress:
                last_action = time.time()

            # 7) 按钮推进：提交前不点跳过；提交后按 下一页 > 跳过 > 完成
            if not submitted:
                btn = self._find_button(page, self.PAGE_CREATE_BUTTONS, enabled_only=True)
                if btn is not None and submit_clicks < 3:
                    submit_clicks += 1
                    clicked_step += 1
                    submitted = True
                    last_submit_at = time.time()
                    last_action = last_submit_at
                    self._cr_click_btn(page, btn, "[建页] 点击「{text}」创建公共主页")
                    try:
                        page.wait_for_timeout(3000)
                    except Exception:
                        break
                    continue
                nav = self._find_button(page, self.PAGE_NEXT_BUTTONS, enabled_only=True)
                if nav is not None and clicked_step < 24:
                    clicked_step += 1
                    last_action = time.time()
                    self._cr_click_btn(page, nav, "[建页] 向导点击「{text}」（第 " + str(clicked_step) + " 步）")
                    try:
                        page.wait_for_timeout(2500)
                    except Exception:
                        break
                    continue
                fin = self._find_button(page, self.PAGE_FINISH_BUTTONS, enabled_only=True)
                if fin is not None and finish_clicks < 2:
                    finish_clicks += 1
                    clicked_step += 1
                    submitted = True
                    last_action = time.time()
                    self._cr_click_btn(page, fin, "[建页] 点击「{text}」提交（一步建页）")
                    try:
                        page.wait_for_timeout(3000)
                    except Exception:
                        break
                    continue
            else:
                # 已点过创建但页面仍停留在同一表单（常见于类别刚选中时点击被 React 校验吞掉）：
                # 只要「创建公共主页」按钮重新可用，隔几秒补点，最多 3 次，避免卡死
                retry_create = self._find_button(page, self.PAGE_CREATE_BUTTONS, enabled_only=True)
                if (retry_create is not None and submit_clicks < 3
                        and now - last_submit_at > 8):
                    submit_clicks += 1
                    clicked_step += 1
                    last_submit_at = time.time()
                    last_action = last_submit_at
                    self.log(
                        f"[建页] 仍停留在创建表单且按钮已可用，重新点击"
                        f"「{self._button_text(retry_create)}」（第 {submit_clicks} 次）"
                    )
                    self._cr_click_btn(page, retry_create, "[建页] 补点「{text}」创建公共主页")
                    try:
                        page.wait_for_timeout(3000)
                    except Exception:
                        break
                    continue
                nav = self._find_button(page, self.PAGE_NEXT_BUTTONS, enabled_only=True)
                if nav is not None and clicked_step < 24:
                    clicked_step += 1
                    last_action = time.time()
                    self._cr_click_btn(page, nav, "[建页] 向导点击「{text}」（第 " + str(clicked_step) + " 步）")
                    try:
                        page.wait_for_timeout(2500)
                    except Exception:
                        break
                    continue
                skip = self._find_button(page, self.PAGE_SKIP_BUTTONS, enabled_only=True)
                if skip is not None and clicked_step < 24:
                    clicked_step += 1
                    last_action = time.time()
                    self._cr_click_btn(page, skip, "[建页] 向导点击「{text}」（第 " + str(clicked_step) + " 步）")
                    try:
                        page.wait_for_timeout(2500)
                    except Exception:
                        break
                    continue
                fin = self._find_button(page, self.PAGE_FINISH_BUTTONS, enabled_only=True)
                if fin is not None and finish_clicks < 2:
                    finish_clicks += 1
                    clicked_step += 1
                    last_action = time.time()
                    self._cr_click_btn(page, fin, "[建页] 点击「{text}」完成设置")
                    try:
                        page.wait_for_timeout(3000)
                    except Exception:
                        break
                    continue

            # 8) 没有动作：等待异步渲染/表单校验，超时给出明确错误
            idle = now - last_action
            idle_limit = 90 if submitted else 180
            if idle > idle_limit:
                try:
                    self.log(f"[建页] 页面诊断：{self._page_probe(page)[:900]}")
                except Exception:
                    pass
                if submitted:
                    raise RuntimeError(
                        f"点完「创建公共主页」后 {int(idle)} 秒页面一直没推进"
                        f"（当前地址 {page.url}），可能被类目/市镇字段或风控拦住"
                    )
                raise RuntimeError(
                    f"建页表单 {int(idle)} 秒没有可推进动作（当前地址 {page.url}），"
                    "请检查类别/名称是否已正确填写"
                )
            if now - last_note > 15:
                waiting_any = (self._find_button(page, self.PAGE_SUBMIT_BUTTONS + self.PAGE_NEXT_BUTTONS)
                               or self._find_button(page, self.PAGE_SKIP_BUTTONS)
                               or self._find_button(page, self.PAGE_FINISH_BUTTONS))
                if submitted and waiting_any is not None:
                    self.log("[建页] 已点击建页按钮，等待 FB 处理/跳转；若仍停留且按钮可用会自动补点…")
                elif waiting_any is not None:
                    self.log("[建页] 建页按钮暂不可用，等待必填项/表单校验就绪（也可在浏览器手动补选）…")
                    try:
                        self.set_status("请在浏览器补选必填项")
                    except Exception:
                        pass
                else:
                    self.log("[建页] 等待建页表单渲染/跳转…")
                last_note = now
            try:
                page.wait_for_timeout(1200)
            except Exception:
                break
        if not self._on_create_form(page):
            return
        try:
            self.log(f"[建页] 页面诊断：{self._page_probe(page)[:900]}")
        except Exception:
            pass
        if clicked_step == 0:
            raise RuntimeError(
                f"未找到可用的建页按钮（当前地址 {page.url}），Facebook 建页表单可能已改版"
            )
        raise RuntimeError(
            f"建页向导 7 分钟内未完成（当前地址 {page.url}），表单仍停留在创建页"
        )

    def _wait_page_created(self, page, name: str, before_links: list,
                           timeout: int = 600) -> dict | None:
        deadline = time.time() + timeout
        last_note = 0.0
        while time.time() < deadline:
            if page.is_closed():
                raise RuntimeError("浏览器已关闭，创建未完成")
            url = page.url or ""
            low_url = url.lower()
            try:
                body = (page.inner_text("body") or "")[:4000]
            except Exception:
                body = ""
            low_body = body.lower()

            if "checkpoint" in low_url or "/login" in low_url:
                if time.time() - last_note > 30:
                    self.log("[FB] 检测到验证/登录，请在浏览器完成；最长等待 10 分钟。")
                    last_note = time.time()
                page.wait_for_timeout(2000)
                continue
            if ("captcha" in low_body or "security check" in low_body
                    or "确认身份" in body or "確認身分" in body):
                if time.time() - last_note > 30:
                    self.log("[FB] 出现安全验证，请在浏览器完成。")
                    last_note = time.time()

            page_id = _fb_entity_token(url)
            if page_id and not self._on_create_form(page):
                return {"name": name, "url": url, "id": page_id}

            success_words = (
                "your page is ready", "page created", "主页已创建", "主页创建成功",
                "專頁已建立", "已建立專頁",
            )
            if any(w in low_body for w in success_words):
                page.wait_for_timeout(1500)
                page_id = _fb_entity_token(page.url)
                if page_id:
                    return {"name": name, "url": page.url, "id": page_id}
                after = _managed_page_links(page)
                old = {x["url"].rstrip("/") for x in before_links}
                for row in after:
                    if row["url"].rstrip("/") not in old:
                        return {"name": row["name"] or name, "url": row["url"],
                                "id": row.get("id") or ""}
                for row in after:
                    if row["name"].strip().lower() == name.strip().lower():
                        return {"name": row["name"], "url": row["url"],
                                "id": row.get("id") or ""}
            page.wait_for_timeout(2000)
        raise TimeoutError("等待主页创建结果超时，请打开 Facebook 检查")

    def start_generate(self) -> None:
        if self.busy:
            return

        def task():
            self.set_status("生成本地发布队列")
            res = generate_local_posts()
            self.ui(self.refresh_all)
            self.log(f"[队列] 新生成 {res['created']} 条，跳过已存在 {res['skipped']} 条")
            if res["created"] == 0 and res["skipped"] == 0:
                self.log("[队列] 暂无素材或个人主页账号：请先拉取素材、完成 FB 登录。")
            else:
                self.log("[队列] 可点「自动发布（全部待发布）」开始发布。")

        self._run("生成发布队列", task)

    def start_fb_publish(self) -> None:
        if self.busy:
            return

        def task():
            if not list_accounts_local():
                self.log("[FB] 还没有账号，请先点「FB 登录 / 登记主页」登录一次。")
                return
            posts = [p for p in pending_local_posts() if p.get("platform") == "facebook_profile"]
            if not posts:
                self.log("[FB] 没有待发布的帖子。请先点「生成发布队列」。")
                return
            self._begin_task_log("本地发布")
            self.log(f"[FB] 待发布 {len(posts)} 条（本地队列）")
            self._fb_publish_flow(posts)
            self.ui(self.refresh_all)

        self._run("自动发布到 FB", task)

    def _fb_publish_flow(self, posts: list) -> None:
        from playwright.sync_api import sync_playwright

        if not self._ensure_chromium_ui():
            return
        # 发布节奏全部来自服务端策略
        policy = self._current_policy()
        if not policy:
            policy = (self._refresh_policy(), self._current_policy())[1]
        if not policy:
            self.log("[FB] 尚未获取服务端发布策略，本次不发布。")
            self.ui(lambda: messagebox.showinfo(
                "缺少发布策略",
                "还没有从服务端获取到发布策略。\n\n"
                "请确认服务器地址/API Token 正确，并在服务端「设置」保存发布策略。",
            ))
            return
        windows = parse_publish_windows(str(policy.get("windows") or ""))
        daily_limit = int(policy.get("daily_limit") or 2)
        interval_min = max(1, int(policy.get("interval_min") or 10))
        interval_max = max(1, int(policy.get("interval_max") or 30))
        if interval_max < interval_min:
            interval_min, interval_max = interval_max, interval_min

        def window_open() -> bool:
            return in_publish_window(windows)

        if not window_open():
            self.log(f"[FB] 当前不在发布时段（{policy.get('windows')}），本次不发布。")
            self.ui(lambda: messagebox.showinfo(
                "不在发布时段",
                f"服务端策略的发布时段为 {policy.get('windows')}。\n\n"
                "请等待下一个时段，或在服务端设置中调整策略。",
            ))
            return

        # 按账号环境分组：每个账号用自己的登录态，互不影响
        groups: dict[str, list] = {}
        for post in posts:
            env_dir = ensure_account_profile({
                "id": int(post["account_id"]),
                "profile_dir": post.get("account_profile_dir") or "",
            }, create=False)
            groups.setdefault(str(env_dir), []).append(post)

        done = 0
        stopped = False
        group_list = list(groups.items())
        with sync_playwright() as p:
            for gi, (env_dir, items) in enumerate(group_list):
                if stopped:
                    break
                if not window_open():
                    self.log("[FB] 已到发布时段结束，剩余任务保留到下一个时段。")
                    stopped = True
                    break
                if not Path(env_dir).exists():
                    for post in items:
                        self.log(
                            f"[FB] 跳过：{post.get('ep_title', '')} EP{int(post.get('part') or 1):02d}"
                            f"（账号 {post.get('account_name') or ''} 的浏览器环境未登录）"
                        )
                    continue
                account_id = int(items[0]["account_id"])
                if daily_limit:
                    today_done = count_account_published_today(account_id)
                    remain = max(0, daily_limit - today_done)
                    if remain <= 0:
                        self.log(
                            f"[FB] 跳过账号 {items[0].get('account_name') or ''}："
                            f"今日已发 {today_done} 条，达到上限 {daily_limit}。"
                        )
                        continue
                    if len(items) > remain:
                        self.log(
                            f"[FB] 账号 {items[0].get('account_name') or ''} 今日还可发 {remain} 条，"
                            f"跳过 {len(items) - remain} 条（保留到明天）。"
                        )
                        items = items[:remain]
                self.log(f"[FB] 打开环境 {Path(env_dir).name}，待发布 {len(items)} 条")
                ctx = launch_fb_context(
                    p, env_dir,
                    (items[0].get("account_page_url") if items else "") or Path(env_dir).name,
                    headless=False,
                )
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                for idx, post in enumerate(items):
                    if not window_open():
                        self.log("[FB] 已到发布时段结束，剩余任务保留到下一个时段。")
                        stopped = True
                        break
                    done += 1
                    self.set_status(f"FB 发布 {done}/{len(posts)}")
                    ep_no = int(post.get("part") or 1)
                    video = local_post_video(post)
                    if video is None:
                        if post.get("video_file"):
                            self.log(f"[FB] 警告：本地视频不存在，本条只发文字：{post.get('video_file')}")
                        else:
                            self.log("[FB] 本条没有视频，只发文字。")
                    try:
                        account_url = post.get("account_page_url") or ""
                        marker = self._caption_marker(post.get("caption") or "")
                        local_pid = int(post.get("id") or 0)
                        if video is not None:
                            if not post.get("cover_path"):
                                try:
                                    cp = self._agent_prepare_reel_cover(
                                        {"ep_folder": post.get("ep_folder") or post.get("ep_external_id")},
                                        ep_no,
                                    )
                                    if cp:
                                        post["cover_path"] = str(cp)
                                except Exception as exc:
                                    self.log(f"[封面] 准备 Reel 封面失败：{exc}")
                            if not post.get("cover_path"):
                                self.log(
                                    f"[FB] 跳过：{post.get('ep_title', '')} EP{ep_no:02d}"
                                    "（缺少封面素材，不发布）"
                                )
                                mark_local_post(int(post["id"]), "failed", "缺少封面素材，不发布")
                                continue
                            self._last_reel_url = ""
                            self._fb_post_reel(page, post, video)
                            if self._last_reel_url:
                                post_url = self._last_reel_url
                                self.log("[FB] 已确认 Reel 发布成功（已跳转到帖子页）")
                            else:
                                try:
                                    got = self._capture_post_urls_by_pids(
                                        page, account_url, [post],
                                        attempts=2, wait_ms=6000, max_open=12,
                                    )
                                    post_url = str(got.get(local_pid) or "")
                                except Exception as exc:
                                    post_url = ""
                                    self.log(f"[FB] 按 p={local_pid} 定位帖子链接异常：{exc}")
                                if post_url:
                                    self.log("[FB] 已确认 Reel 出现在主页")
                                elif marker and not self._verify_reel_post(page, account_url, marker):
                                    self.log(
                                        "[FB] Reel 已提交，但暂未在主页列表定位到（可能仍在处理），"
                                        "按已提交记录并稍后回补链接"
                                    )
                        else:
                            self._fb_post_one(page, post, None)
                            if marker and not self._verify_post_visible(
                                page, account_url, marker
                            ):
                                raise RuntimeError(
                                    f"已点「發佈」，但主页上找不到这条帖子（{marker[:20]}…）。"
                                    "可能被 Facebook 风控拦截，请在浏览器里人工确认"
                                )
                            try:
                                got = self._capture_post_urls_by_pids(
                                    page, account_url, [post],
                                    attempts=2, wait_ms=6000, max_open=12,
                                )
                                post_url = str(got.get(local_pid) or "")
                            except Exception as exc:
                                post_url = ""
                                self.log(f"[FB] 按 p={local_pid} 定位帖子链接异常：{exc}")
                        mark_local_post(int(post["id"]), "published", post_url=post_url)
                        self.log(f"[FB] 已发布：{post.get('ep_title', '')} EP{ep_no:02d}")
                        if post_url:
                            self.log(f"[FB] 帖子链接：{post_url}")
                        if str(post.get("first_comment") or "").strip():
                            self.log("[FB] 发布完成，自动发送首评…")
                            comment_ok = False
                            try:
                                comment_ok = self._fb_post_first_comment(
                                    page, post_url, str(post.get("first_comment") or ""),
                                    page_url=account_url,
                                    page_name=str(post.get("account_name") or ""),
                                )
                            except Exception as exc:
                                self.log(f"[FB] 自动首评异常（不影响主帖）：{exc}")
                            if comment_ok:
                                self.log("[FB] 首评已发布")
                            else:
                                self.log("[FB] 首评未发送成功，稍后自动重试")
                                self._agent_enqueue_first_comment(
                                    f"local:{int(post['id'])}", post,
                                    account_page_url=account_url,
                                    account_name=str(post.get("account_name") or ""),
                                    due_ts=time.time() + 180,
                                    post_url=post_url,
                                )
                    except Exception as exc:
                        mark_local_post(int(post["id"]), "failed", str(exc))
                        self.log(f"[FB] 第 {post['id']} 条失败：{exc}")
                        try:
                            shot_dir = BASE_DIR / ".state" / "screenshots"
                            shot_dir.mkdir(parents=True, exist_ok=True)
                            shot = shot_dir / f"publish_{post['id']}_{int(time.time())}.png"
                            page.screenshot(path=str(shot))
                            self.log(f"[FB] 当前页面：{page.url}")
                            self.log(f"[FB] 已保存截图：{shot}")
                        except Exception:
                            pass
                        self.log("[FB] 已标记失败，下次点发布会自动重试。")
                    if idx < len(items) - 1:
                        wait_min = random.randint(interval_min, interval_max)
                        self.log(f"[FB] 同一账号下一条间隔 {wait_min} 分钟…")
                        self.set_status(f"等待 {wait_min} 分钟")
                        time.sleep(wait_min * 60)
                try:
                    ctx.close()
                except Exception:
                    pass
                if not stopped and gi < len(group_list) - 1:
                    wait_min = random.randint(interval_min, interval_max)
                    self.log(f"[FB] 切换下一个账号，间隔 {wait_min} 分钟…")
                    self.set_status(f"等待 {wait_min} 分钟")
                    time.sleep(wait_min * 60)

    @staticmethod
    def _verify_post_visible(page, account_url: str, marker: str,
                             attempts: int = 4) -> bool:
        """发布后回主页确认这条帖子真的出现了。"""
        if not account_url or not marker:
            return True
        for i in range(attempts):
            if i:
                page.wait_for_timeout(6000)
            try:
                page.goto(fb_english_url(account_url), wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(5000)
                for _ in range(2):
                    page.mouse.wheel(0, 1200)
                    page.wait_for_timeout(1500)
                if App._marker_in_text(marker, page.inner_text("body")):
                    return True
            except Exception:
                continue
        return False

    @staticmethod
    def _extract_post_link_pids(text: str) -> list[str]:
        """从页面文本/链接中提取文案短链的 p=<post_id>，作为帖子唯一身份。"""
        raw = str(text or "")
        out: list[str] = []
        for chunk in (raw, urllib.parse.unquote(raw)):
            for m in re.finditer(r"wp\.1024byte\.net/l/[^\s?\"'<>]*\?p=(\d{1,10})", chunk, re.I):
                pid = m.group(1)
                if pid not in out:
                    out.append(pid)
        return out

    @staticmethod
    def _page_link_pids(page) -> list[str]:
        """读取当前帖子页主文案里的 p=<post_id>，严格限定当前 Reel 弹窗/主区域，避免背景卡片污染。"""
        try:
            raw = page.evaluate(
                """() => {
                  const visible = (el) => !!(el && el.getClientRects && el.getClientRects().length);
                  const anchorText = (root) => Array.from(root.querySelectorAll('a[href]'))
                    .filter(visible)
                    .map((a) => a.getAttribute('href') || '')
                    .join(' ');
                  const parts = [];
                  const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]'))
                    .filter((d) => d.querySelector('video') && visible(d));
                  if (dialogs.length) {
                    const d = dialogs[dialogs.length - 1];
                    parts.push(d.innerText || '');
                    parts.push(anchorText(d));
                  } else {
                    const main = document.querySelector('div[role="main"]');
                    if (main) {
                      parts.push(main.innerText || '');
                      parts.push(anchorText(main));
                    } else if (document.body) {
                      parts.push(document.body.innerText || '');
                    }
                  }
                  const metas = Array.from(document.querySelectorAll(
                    'meta[property="og:description"],meta[name="description"]'
                  )).map((m) => m.content || '').join('\\n');
                  parts.push(metas);
                  return parts.join('\\n');
                }"""
            )
        except Exception:
            try:
                raw = page.inner_text("body")
            except Exception:
                raw = ""
        return App._extract_post_link_pids(str(raw or ""))

    @staticmethod
    def _page_card_pid_links(page) -> list:
        """在主页卡片列表里直接把 p=<post_id> 对应到该卡片的帖子链接（优先，无需逐条打开）。"""
        try:
            rows = page.evaluate(
                """() => {
                  const isPost = (href) => {
                    const u = String(href || '');
                    const low = u.toLowerCase();
                    if (!low.includes('facebook.com')) return false;
                    if (u.includes('/comments/') || u.includes('/reels/create')) return false;
                    if (low.includes('/login') || low.includes('/help/')) return false;
                    if (/\\/reels?\\/[^/?#]+/.test(u)) return true;
                    if (/\\/share\\/[rvp]\\/[^/?#]+/.test(u)) return true;
                    if (/\\/posts\\/[^/?#]+/.test(u)) return true;
                    if (/\\/videos\\/(?:\\d+|permalink\\/)/.test(u)) return true;
                    if (/permalink\\.php\\?/.test(u) || /story\\.php\\?/.test(u)) return true;
                    if (/[?&](?:fbid|v)=\\d+/.test(u)) return true;
                    return false;
                  };
                  const pidsOf = (txt) => {
                    const out = [];
                    const re = /wp\\.1024byte\\.net\\/l\\/[^\\s?"'<>]*\\?p=(\\d{1,10})/gi;
                    let m;
                    while ((m = re.exec(txt)) && out.length < 8) {
                      if (!out.includes(m[1])) out.push(m[1]);
                    }
                    return out;
                  };
                  const out = [];
                  const seen = new Set();
                  for (const a of Array.from(document.querySelectorAll('a[href]'))) {
                    if (!isPost(a.href)) continue;
                    const href = String(a.href).split('&__cft__')[0];
                    let p = a, found = '';
                    for (let i = 0; i < 6 && p; i++, p = p.parentElement) {
                      const txt = (p.innerText || '') + ' ' + (p.getAttribute ? (p.getAttribute('aria-label') || '') : '');
                      const ids = pidsOf(txt);
                      if (ids.length === 1) { found = ids[0]; break; }
                      if (ids.length > 1) break;
                    }
                    if (found && !seen.has(found)) {
                      seen.add(found);
                      out.push([found, href]);
                    }
                  }
                  return out;
                }"""
            )
        except Exception:
            return []
        return rows if isinstance(rows, list) else []

    @staticmethod
    def _capture_post_urls_by_pids(page, account_url: str, posts: list,
                                   attempts: int = 1, wait_ms: int = 6000,
                                   max_open: int = 20, debug: dict | None = None) -> dict:
        """按每条帖文案里唯一的 ?p=<post_id> 定位永久链接。

        1) 先在主页/Reels 卡片的 DOM 内直接按 p= 匹配链接；
        2) 再打开候选 Reel，只认当前弹窗主文案里的第一个 p=，避免背景推荐帖污染；
        3) 文案折叠时先点“更多/See more”再读取；找不到不猜测、不兜底。
        """
        targets: dict[str, int] = {}
        for p in posts or []:
            try:
                pid = int(p.get("id") or p.get("post_id") or 0)
            except Exception:
                pid = 0
            if pid > 0:
                targets[str(pid)] = pid
        found: dict[int, str] = {}
        if not account_url or not targets:
            return found

        def record_pair(pid_s, url_s) -> None:
            if not url_s:
                return
            try:
                pid = int(pid_s)
            except Exception:
                return
            key = str(pid)
            if key in targets and targets[key] not in found:
                found[targets[key]] = str(url_s)

        def scan_current() -> None:
            try:
                pids = App._page_link_pids(page)
                url = permalink_of(page.url or "")
            except Exception:
                return
            if url and pids:
                record_pair(pids[0], url)

        scan_current()
        if len(found) >= len(targets):
            return found
        sep = "&" if "?" in account_url else "?"
        if "profile.php" in account_url:
            targets_urls = [f"{account_url}{sep}sk=reels_tab", account_url]
        else:
            reels_path = account_url.rstrip("/") + "/reels/"
            targets_urls = [reels_path, account_url, f"{account_url}{sep}sk=reels_tab"]
        tried_links: set = set()
        for attempt in range(max(1, int(attempts or 1))):
            if attempt and wait_ms:
                try:
                    page.wait_for_timeout(int(wait_ms) * attempt)
                except Exception:
                    pass
                scan_current()
                if len(found) >= len(targets):
                    return found
            for target in targets_urls:
                if len(found) >= len(targets):
                    return found
                try:
                    page.goto(fb_english_url(target), wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_timeout(4200)
                    for _ in range(4):
                        page.mouse.wheel(0, 1400)
                        page.wait_for_timeout(800)
                    pairs = App._page_card_pid_links(page)
                    if isinstance(pairs, list):
                        if debug is not None:
                            debug["cards"] = max(int(debug.get("cards") or 0), len(pairs))
                        for pair in pairs:
                            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                                record_pair(pair[0], pair[1])
                    if len(found) >= len(targets):
                        return found
                    links = page.evaluate(
                        """() => {
                          const isPost = (href) => {
                            const u = String(href || '');
                            const low = u.toLowerCase();
                            if (!low.includes('facebook.com')) return false;
                            if (low.includes('/comments/') || low.includes('/reels/create')) return false;
                            if (low.includes('/login') || low.includes('/help/')) return false;
                            if (low.includes('/photo/') || low.includes('/photo.php')) return false;
                            if (/\\/reels?\\/[^/?#]+/.test(u)) return true;
                            if (/\\/share\\/[rvp]\\/[^/?#]+/.test(u)) return true;
                            if (/\\/posts\\/[^/?#]+/.test(u)) return true;
                            if (/\\/videos\\/(?:\\d+|permalink\\/)/.test(u)) return true;
                            if (/permalink\\.php\\?/.test(u) || /story\\.php\\?/.test(u)) return true;
                            if (/watch\\/\\?(?:[^#]*&)?v=\\d+/.test(u)) return true;
                            return false;
                          };
                          const normKey = (href) => {
                            const u = String(href || '').split('&__cft__')[0];
                            let m = u.match(/\\/reels?\\/([^/?#]+)/i);
                            if (m) return 'reel:' + m[1];
                            m = u.match(/\\/share\\/([rvp])\\/([^/?#]+)/i);
                            if (m) return 'share:' + m[1] + ':' + m[2];
                            m = u.match(/\\/posts\\/([^/?#]+)/i);
                            if (m) return 'post:' + m[1];
                            m = u.match(/\\/videos\\/(?:permalink\\/)?(\\d+)/i);
                            if (m) return 'video:' + m[1];
                            m = u.match(/[?&](?:story_fbid|v)=(\\d+)/i);
                            if (m) return 'fbid:' + m[1];
                            return u.split('?')[0];
                          };
                          const picked = new Map();
                          for (const a of Array.from(document.querySelectorAll('a[href]'))) {
                            const href = String(a.href || '').split('&__cft__')[0];
                            if (!isPost(href)) continue;
                            const key = normKey(href);
                            if (!key || picked.has(key)) continue;
                            const pri = /\\/reels?\\//i.test(href) ? 0
                              : (/\\/share\\/r\\//i.test(href) ? 1
                              : (/\\/videos\\//i.test(href) ? 2 : 3));
                            picked.set(key, { href, pri });
                          }
                          return Array.from(picked.values())
                            .sort((a, b) => a.pri - b.pri)
                            .map((x) => x.href)
                            .slice(0, 80);
                        }"""
                    )
                except Exception:
                    continue
                if not isinstance(links, list):
                    continue
                if debug is not None:
                    if len(links) > int(debug.get("links") or 0):
                        debug["links"] = len(links)
                        debug["samples"] = [str(x)[:90] for x in links[:3]]
                opened = 0
                for link in links:
                    if len(found) >= len(targets) or opened >= max(1, int(max_open or 20)):
                        break
                    link_s = str(link or "")
                    if not link_s or link_s in tried_links:
                        continue
                    tried_links.add(link_s)
                    opened += 1
                    try:
                        page.goto(link_s, wait_until="domcontentloaded", timeout=60000)
                        page.wait_for_timeout(2400)
                        pids = App._page_link_pids(page)
                        if not pids:
                            try:
                                clicked = page.evaluate(
                                    """() => {
                                      const visible = (el) => !!(el && el.getClientRects && el.getClientRects().length);
                                      const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]'))
                                        .filter((d) => d.querySelector('video') && visible(d));
                                      const scope = dialogs.length ? dialogs[dialogs.length - 1]
                                        : (document.querySelector('div[role="main"]') || document.body);
                                      if (!scope) return false;
                                      for (const el of Array.from(scope.querySelectorAll('[role="button"],span,div'))) {
                                        if (!visible(el)) continue;
                                        const t = (el.innerText || '').trim();
                                        if (!t || t.length > 24) continue;
                                        if (/^(see more|show more|更多|顯示更多|显示更多|…\\s*更多|\\.\\.\\.\\s*更多)$/i.test(t)) {
                                          try { el.click(); return true; } catch (e) {}
                                        }
                                      }
                                      return false;
                                    }"""
                                )
                                if clicked:
                                    page.wait_for_timeout(900)
                                    pids = App._page_link_pids(page)
                            except Exception:
                                pass
                        if not pids:
                            page.wait_for_timeout(1200)
                            pids = App._page_link_pids(page)
                        perm = permalink_of(page.url or "") or link_s
                        if debug is not None and pids:
                            seen_pids = debug.setdefault("seen_pids", [])
                            for pid in pids[:2]:
                                if pid not in seen_pids and len(seen_pids) < 8:
                                    seen_pids.append(pid)
                        if pids and perm:
                            record_pair(pids[0], perm)
                    except Exception:
                        continue
        return found

    def _find_composer(self, page):
        patterns = [
            'div[role="button"]:has-text("在想些什麼")',
            'div[role="button"]:has-text("在想什麼")',
            'div[role="button"]:has-text("在想什么")',
            'div[role="button"]:has-text("分享你的想法")',
            'div[role="button"]:has-text("分享您的想法")',
            'div[role="button"]:has-text("分享想法")',
            'div[role="button"]:has-text("分享貼文")',
            'div[role="button"]:has-text("撰寫貼文")',
            'div[role="button"]:has-text("發佈貼文")',
            'div[role="button"]:has-text("建立貼文")',
            'div[role="button"]:has-text("寫些什麼")',
            'div[role="button"]:has-text("Share something")',
            'div[role="button"]:has-text("Share a thought")',
            'div[role="button"]:has-text("Share your thoughts")',
            'div[role="button"]:has-text("Write something")',
            'div[role="button"]:has-text("Create post")',
            'div[role="button"]:has-text("Create a post")',
            'div[role="button"]:has-text("有什麼新鮮事")',
            'div[role="button"]:has-text("有什么新鲜事")',
            'div[role="button"]:has-text("What\'s on your mind")',
            'div[role="button"]:has-text("Create post")',
            'div[aria-label*="What\'s on your mind" i]',
            'div[aria-label*="在想"]',
            'div[aria-label*="Create post" i]',
            'div[aria-label*="Create a post" i]',
            'div[aria-label*="Share a thought" i]',
        ]
        loc = self._first_visible(page, patterns)
        if loc is not None:
            return loc
        for text in ("在想些什麼", "在想什麼", "在想什么", "分享你的想法", "分享想法",
                     "分享貼文", "撰寫貼文", "發佈貼文", "建立貼文", "寫些什麼",
                     "What's on your mind", "Create post", "Create a post",
                     "Share something", "Share a thought", "Share your thoughts"):
            try:
                cand = page.get_by_text(text, exact=False)
                for i in range(min(cand.count(), 6)):
                    item = cand.nth(i)
                    if item.is_visible():
                        return item
            except Exception:
                continue
        return self._find_composer_shell(page)

    def _find_composer_shell(self, page):
        """结构化兜底：新版主页把发布框做成「头像 + 灰色占位文字」的宽按钮。

        文案随语言/AB 实验变化（如 Share a thought），这里按结构定位主区域里
        最宽的、带头像图的按钮壳；点击后仍需弹窗真正渲染出输入框才算成功。
        """
        try:
            found = page.evaluate(
                """() => {
                  const main = document.querySelector('[role="main"]') || document.body;
                  const nodes = Array.from(main.querySelectorAll('div[role="button"],[role="link"]'));
                  let best = null;
                  for (const el of nodes) {
                    const r = el.getBoundingClientRect();
                    if (r.width < 300 || r.height < 28 || r.height > 160) continue;
                    const st = getComputedStyle(el);
                    if (st.visibility === 'hidden' || st.display === 'none') continue;
                    const txt = (el.innerText || '').trim();
                    if (txt.length > 60) continue;
                    if (!el.querySelector('img')) continue;
                    if (!best || r.width > best.w) best = { el, w: r.width };
                  }
                  if (!best) return '';
                  best.el.setAttribute('data-wp-composer', '1');
                  return (best.el.innerText || '').trim().slice(0, 40);
                }"""
            )
        except Exception:
            return None
        if not found:
            return None
        loc = page.locator('[data-wp-composer="1"]').first
        return loc if loc.count() else None

    def _wait_composer(self, page, timeout_ms: int = 20000):
        deadline = time.time() + timeout_ms / 1000
        while time.time() < deadline:
            loc = self._find_composer(page)
            if loc is not None:
                return loc
            page.wait_for_timeout(1000)
        return None

    def _find_post_button(self, page, labels=("Post", "發佈", "發布", "发布", "貼文",
                                              "發佈貼文", "发布帖子", "Publish",
                                              "立即發佈", "立即发布")):
        # 页面上可能有多个 dialog，逐个可见 dialog 查找，最后再全页兜底
        roots = []
        try:
            dialogs = page.locator('div[role="dialog"]')
            for i in range(dialogs.count() - 1, -1, -1):
                dialog = dialogs.nth(i)
                try:
                    if dialog.is_visible():
                        roots.append(dialog)
                except Exception:
                    pass
        except Exception:
            pass
        roots.append(page)

        for root in roots:
            for label in labels:
                try:
                    loc = root.get_by_role(
                        "button", name=re.compile(rf"^\s*{re.escape(label)}\s*$", re.I)
                    )
                    for i in range(loc.count() - 1, -1, -1):
                        item = loc.nth(i)
                        if item.is_visible():
                            return item
                except Exception:
                    continue
            for text in labels:
                try:
                    cand = root.locator('div[role="button"], button').filter(
                        has_text=re.compile(rf"^\s*{re.escape(text)}\s*$", re.I)
                    )
                    for i in range(cand.count() - 1, -1, -1):
                        item = cand.nth(i)
                        if item.is_visible():
                            return item
                except Exception:
                    continue
        # 最后兜底：直接点可见文字
        for text in labels:
            try:
                cand = page.get_by_text(text, exact=True)
                for i in range(min(cand.count(), 8)):
                    item = cand.nth(i)
                    if item.is_visible():
                        return item
            except Exception:
                continue
        return None

    @staticmethod
    def _is_enabled(loc) -> bool:
        try:
            if (loc.get_attribute("aria-disabled") or "").lower() == "true":
                return False
            if loc.get_attribute("disabled") is not None:
                return False
            cls = (loc.get_attribute("class") or "").lower()
            if "disabled" in cls:
                return False
        except Exception:
            pass
        return True

    def _attach_video(self, page, attach, video: Path) -> None:
        """把本地视频交给发帖框，避免系统文件选择框卡住自动化。"""
        # 1) 直接给隐藏的 file input 赋值（最稳，不弹系统窗口）
        try:
            inputs = page.locator('div[role="dialog"] input[type="file"]')
            if inputs.count():
                inputs.first.set_input_files(str(video))
                return
        except Exception:
            pass
        # 1.5) 弹窗里没有时，整页找文件输入（新版发帖框的 input 可能挂在弹窗节点外）
        try:
            inputs = page.locator('input[type="file"]')
            if inputs.count():
                inputs.last.set_input_files(str(video))
                return
        except Exception:
            pass
        if attach is None:
            raise RuntimeError("发帖框没有可用的文件输入，无法上传视频")
        # 2) 点击附件按钮，用 expect_file_chooser 接管系统文件选择框
        try:
            with page.expect_file_chooser(timeout=15000) as chooser_info:
                attach.click(timeout=15000)
            chooser_info.value.set_files(str(video))
            return
        except Exception:
            pass
        # 3) 兜底：点击后等待 input 出现再赋值
        attach.click(timeout=15000)
        page.wait_for_timeout(1500)
        page.locator('div[role="dialog"] input[type="file"]').first.set_input_files(str(video))

    # 主页 Reels 入口与建 Reel 弹窗的多语言文案（英文/繁体/简体）
    REEL_ENTRY_TEXTS = (
        "建立 Reel",
        "建立連續短片",
        "新增 Reel",
        "创建 Reel",
        "Create reel",
        "Create Reel",
        "Create a reel",
    )
    REEL_DIALOG_TEXTS = (
        "建立 Reel",
        "建立連續短片",
        "新增影片",
        "新增视频",
        "建立短片",
        "创建 Reel",
        "Create reel",
        "Create Reel",
        "Add video",
        "New reel",
    )

    def _find_reel_entry(self, page):
        """在主页 Reels 页找建 Reel 入口，兼容英文与繁简中文界面。"""
        for text in self.REEL_ENTRY_TEXTS:
            try:
                cand = page.get_by_text(text, exact=True)
                for i in range(min(cand.count(), 10)):
                    item = cand.nth(i)
                    if item.is_visible():
                        return item
            except Exception:
                continue
        # 兼容按钮/链接带图标或文案略有差异的情况
        pattern = re.compile(
            r"(建立|創建|创建|新增|開始|开始).{0,4}(Reel|連續短片|短视频|短片)|"
            r"Create\s*(a\s*)?Reel|New\s*Reel",
            re.I,
        )
        for role in ("button", "link"):
            try:
                cand = page.get_by_role(role, name=pattern)
                for i in range(min(cand.count(), 10)):
                    item = cand.nth(i)
                    if item.is_visible():
                        return item
            except Exception:
                continue
        return None

    def _reveal_reel_entry(self, page):
        """Reels 标签页内容在首屏下方懒加载时，滚动页面后再找建立入口。

        慢网络下首屏往往只渲染出左侧栏，需要多滚动几屏并等待内容加载。
        """
        btn = self._find_reel_entry(page)
        if btn is not None:
            return btn
        # 先尝试点击「Reels / 連續短片」标签，确保停在 Reels 内容区
        try:
            tab = page.get_by_role("link", name=re.compile(r"Reels|連續短片|短片", re.I))
            for i in range(min(tab.count(), 5)):
                item = tab.nth(i)
                if item.is_visible():
                    item.click(timeout=8000)
                    page.wait_for_timeout(3000)
                    break
        except Exception:
            pass
        btn = self._find_reel_entry(page)
        if btn is not None:
            return btn
        for _ in range(6):
            try:
                page.mouse.wheel(0, 800)
            except Exception:
                try:
                    page.evaluate("window.scrollBy(0, 800)")
                except Exception:
                    break
            page.wait_for_timeout(2500)
            btn = self._find_reel_entry(page)
            if btn is not None:
                return btn
        return None

    def _find_reel_dialog(self, page):
        """在页面上找建 Reel 弹窗，兼容英文与繁简中文界面。"""
        for text in self.REEL_DIALOG_TEXTS:
            try:
                found = page.locator('div[role="dialog"]').filter(has_text=text).last
                if found.count():
                    return found
            except Exception:
                continue
        return None

    def _ensure_reel_page_identity(self, page, dialog, page_name: str) -> bool:
        """确认建 Reel 弹窗是以主页身份发布；不是则尝试切换，返回最终是否为主页身份。"""
        name = (page_name or "").strip()
        if not name:
            return False

        def dialog_has_page() -> bool:
            try:
                return name in dialog.inner_text()
            except Exception:
                return False

        if dialog_has_page():
            return True
        # 弹窗里通常有「發佈身分 / Publishing as」入口，点开后选中主页名
        for label in ("發佈身分", "发布身份", "Publishing as", "Publish as", "切換", "切换", "Switch"):
            try:
                btn = dialog.get_by_role("button", name=re.compile(label, re.I)).first
                if not btn.count() or not btn.is_visible():
                    continue
                btn.click(timeout=8000)
                page.wait_for_timeout(1500)
                opt = page.get_by_text(name, exact=False).first
                if opt.count() and opt.is_visible():
                    opt.click(timeout=8000)
                    page.wait_for_timeout(2000)
                    if dialog_has_page():
                        return True
            except Exception:
                continue
        return dialog_has_page()

    def _fb_block_problem(self, page) -> str:
        """识别 Facebook 主页/个人号被临时限制的拦截页（You're Temporarily Blocked）。"""
        try:
            text = re.sub(r"\s+", " ", page.inner_text("body") or "").strip()
        except Exception:
            text = ""
        low = text.lower()
        markers = (
            "temporarily blocked",
            "you're temporarily blocked",
            "you’re temporarily blocked",
            "going too fast",
            "misusing this feature",
            "your page has been restricted",
            "your account has been restricted",
            "we've restricted",
            "you can't post right now",
            "你已被暫時封鎖",
            "你已被暂时封锁",
            "暂时被屏蔽",
            "暂时被封禁",
            "已限制發佈",
            "已限制发布",
            "临时限制",
        )
        if any(m in low for m in markers):
            return text[:140]
        return ""

    def _fb_auth_problem(self, page) -> str:
        """识别浏览器环境是否掉登录/被风控跳转到登录、扫码或身份验证页。"""
        try:
            cur_url = str(page.url or "")
        except Exception:
            cur_url = ""
        low_url = cur_url.lower()
        if any(k in low_url for k in ("/login", "checkpoint", "two_step", "recover", "suspended")):
            return f"页面跳转到登录/验证地址 {cur_url[:120]}"
        try:
            text = re.sub(r"\s+", " ", page.inner_text("body") or "").strip()
        except Exception:
            text = ""
        low = text.lower()
        markers = (
            "logged in on your phone",
            "scan the qr code",
            "enter the code shown on your phone",
            "log in to facebook",
            "log into facebook",
            "session expired",
            "your session has ended",
            "confirm your identity",
            "we need to confirm",
            "verify it's you",
            "verify your identity",
            "security check",
            "checkpoint required",
            "your account has been suspended",
            "your account is suspended",
            "扫描二维码",
            "扫码登录",
            "登录 facebook",
            "登入 facebook",
            "确认你的身份",
            "確認你的身分",
            "我们需要确认",
            "我們需要確認",
            "安全验证",
            "安全驗證",
            "请完成验证",
            "請完成驗證",
            "身份验证",
            "身分驗證",
            "帳號已鎖定",
            "账号已锁定",
        )
        if any(m in low for m in markers):
            return f"页面停留在 Facebook 登录/验证拦截页（文案：{text[:100]}）"
        return ""

    def _fb_content_unavailable(self, page) -> str:
        """识别 FB「此内容暂时无法显示 / 找不到页面」页，通常代表主页被限制或已失效。"""
        try:
            text = re.sub(r"\s+", " ", page.inner_text("body") or "").strip()
        except Exception:
            text = ""
        low = text.lower()
        markers = (
            "this content isn't available",
            "this content is not available",
            "content isn't available right now",
            "this page isn't available",
            "此内容暂时无法显示",
            "此內容暫時無法顯示",
            "内容暂时无法显示",
            "內容暫時無法顯示",
            "页面无法显示",
            "頁面無法顯示",
            "找不到此页面",
            "找不到此頁面",
        )
        if any(m in low for m in markers):
            return text[:120]
        return ""

    def _fb_identity_problem(self, page) -> str:
        """识别主页管理身份失效：被踢回个人首页或主页内容不可见。"""
        try:
            low_url = str(page.url or "").strip().lower()
        except Exception:
            low_url = ""
        if re.search(r"facebook\.com/(home\.php|\?.*)?$", low_url) or low_url.rstrip("/") in (
            "https://www.facebook.com",
            "https://facebook.com",
            "https://m.facebook.com",
        ):
            return f"打开主页后被跳回个人首页（{low_url[:120]}）"
        unavailable = self._fb_content_unavailable(page)
        if unavailable:
            return f"主页内容不可访问（文案：{unavailable}）"
        return ""

    def _fb_verify_migrated_session(self, page, platform: str, page_url: str) -> str:
        """迁移导入后校验真实登录态：首页可访问，且目标主页不再是验证/不可用页。

        返回空字符串表示通过，否则返回具体问题描述。
        """
        try:
            page.goto("https://www.facebook.com/", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)
        except Exception as exc:
            return f"无法打开 Facebook 首页（{str(exc)[:80]}）"
        problem = self._fb_auth_problem(page) or self._fb_block_problem(page)
        if problem:
            return problem
        try:
            if not page.context.cookies("https://www.facebook.com"):
                return "浏览器环境没有有效的 Facebook Cookie"
        except Exception:
            pass
        if platform == "facebook" and page_url:
            try:
                page.goto(page_url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2500)
            except Exception as exc:
                return f"无法打开主页（{str(exc)[:80]}）"
            problem = self._fb_auth_problem(page) or self._fb_block_problem(page)
            if problem:
                return problem
            problem = self._fb_identity_problem(page)
            if problem:
                return problem
        return ""

    def _fb_assert_publish_page(self, page) -> None:
        """发布前强制健康检查：临时限制 / 身份验证 / 登录失效直接中止，绝不上传发布。"""
        block_problem = self._fb_block_problem(page)
        if block_problem:
            self.log(f"[发布前检查] 检测到主页被临时限制：{block_problem[:90]}")
            raise RuntimeError(
                f"FB 主页被临时限制（Temporarily Blocked）：{block_problem[:100]}"
            )
        auth_problem = self._fb_auth_problem(page)
        if auth_problem:
            self.log(f"[发布前检查] 检测到登录/验证异常：{auth_problem[:90]}")
            raise RuntimeError(
                f"FB 登录已失效：{auth_problem}，请在云电脑重新登录并完成验证该账号的浏览器环境"
            )

    # ---------- Reels 封面设置（封面图叠加 EPxx 标识）
    def _agent_download_cover(self, job: dict) -> Path | None:
        drama = re.sub(r"[^\w.\-]+", "_", str(job.get("ep_folder") or "unknown")).strip("._") or "unknown"
        folder = DOWNLOAD_DIR / drama
        folder.mkdir(parents=True, exist_ok=True)
        url = str(job.get("cover_url") or "").strip()
        if url:
            raw_name = urllib.parse.unquote(
                os.path.basename(urllib.parse.urlparse(url).path)
            ) or "cover.jpg"
            ext = os.path.splitext(raw_name)[1].lower()
            if ext not in IMAGE_EXT:
                ext = ".jpg"
            raw_stem = re.sub(r"[^\w\-]+", "_", os.path.splitext(raw_name)[0]).strip("._") or "cover"
            target = folder / f"server_cover_{raw_stem}{ext}"
            if target.exists() and target.stat().st_size >= 512:
                return target
            tmp = target.with_suffix(target.suffix + ".part")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as fh:
                    shutil.copyfileobj(resp, fh)
                if tmp.stat().st_size < 512:
                    raise RuntimeError("封面文件过小")
                tmp.replace(target)
                self.log(
                    f"[封面] 已下载剧集封面：{target.name}（{human_size(target.stat().st_size)}）"
                )
                return target
            except Exception as exc:
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:
                    pass
                self.log(f"[封面] 下载剧集封面失败：{exc}")
        for name in ("cover.jpg", "cover.jpeg", "cover.png", "cover.webp"):
            cand = folder / name
            if cand.is_file() and cand.stat().st_size >= 512:
                return cand
        return None

    def _agent_prepare_reel_cover(self, job: dict, part: int) -> Path | None:
        """下载剧集封面并叠加 EPxx 标识；缺失封面返回 None，由调用方放弃发布。"""
        cover = self._agent_download_cover(job)
        if not cover:
            self.log(f"[封面] 第 {part} 集缺少封面素材，取消发布")
            return None
        out = make_reel_cover_with_ep_label(cover, part)
        if out is not None and out.is_file():
            self.log(
                f"[封面] 已生成 EP{max(1, int(part)):02d} 标识封面：{out.name}"
                f"（{human_size(out.stat().st_size)}）"
            )
            return out
        self.log("[封面] 生成 EP 标识封面失败，改用原始封面（无标识）")
        return cover

    def _merge_upload_lead_video(self, drama: str, part: int,
                                 video: Path, cover: Path) -> Path:
        """上传前把封面+EP 号合成到视频首帧，结果缓存到 .state/lead_cache。"""
        num = max(1, int(part))
        cache_dir = BASE_DIR / ".state" / "lead_cache" / drama
        cache_dir.mkdir(parents=True, exist_ok=True)
        lead_img = make_reel_lead_image(Path(cover), num, out_path=cache_dir / f"ep{num:02d}_lead_v3.jpg")
        if lead_img is None or not Path(lead_img).is_file():
            raise RuntimeError("生成 9:16 封面首帧图失败")
        return prepend_cover_first_frame(
            Path(video), Path(lead_img),
            out_path=cache_dir / f"{Path(video).stem}_lead_v3{Path(video).suffix}",
            log=self.log,
        )

    def _cover_find_control(self, page, pattern: str, exclude: str = "",
                            scope: str = "", popup_only: bool = False) -> dict | None:
        try:
            res = page.evaluate(COVER_JS_FIND, {
                "pattern": pattern,
                "exclude": exclude,
                "scope": scope,
                "popupOnly": bool(popup_only),
            })
            return res if isinstance(res, dict) else None
        except Exception:
            return None

    def _cover_click_ctl(self, page, ctl: dict) -> bool:
        try:
            page.mouse.click(float(ctl["x"]), float(ctl["y"]))
            return True
        except Exception:
            try:
                page.evaluate("() => { const el = window.__wpCoverCtl; if (el) el.click(); }")
                return True
            except Exception:
                return False

    def _cover_set_input_files(self, scope, cover: Path, image_only: bool = False) -> bool:
        try:
            inputs = scope.locator('input[type="file"]')
            cnt = min(inputs.count(), 10)
        except Exception:
            return False
        for i in range(cnt - 1, -1, -1):
            it = inputs.nth(i)
            try:
                accept = str(it.get_attribute("accept") or "").lower()
                if "video" in accept and "image" not in accept:
                    continue
                if image_only and "image" not in accept:
                    continue
                it.set_input_files(str(cover), timeout=8000)
                return True
            except Exception:
                continue
        return False

    def _cover_upload_file_via_inputs(self, page, cover: Path) -> bool:
        dialogs = page.locator('[role="dialog"],[role="alertdialog"],[aria-modal="true"]')
        try:
            cnt = min(dialogs.count(), 8)
        except Exception:
            cnt = 0
        for i in range(cnt - 1, -1, -1):
            dlg = dialogs.nth(i)
            try:
                if not dlg.is_visible():
                    continue
            except Exception:
                continue
            if self._cover_set_input_files(dlg, cover, image_only=False):
                return True
        return self._cover_set_input_files(page, cover, image_only=True)

    def _cover_click_upload_button(self, page, cover: Path) -> bool:
        ctl = self._cover_find_control(
            page,
            r'upload\s*(?:photo|cover|image|picture)|上传照片|上传封面|上传图片|上传相片|上傳|'
            r'添加照片|添加封面|add\s*(?:photo|cover|image)|choose\s*(?:photo|cover|image)|'
            r'选择照片|选择封面|更换封面|更换照片|change\s*(?:photo|cover)|choose\s*file',
            exclude=r'video|视频|影片|发布|發佈|发佈|post|publish|取消|cancel|删除|delete|remove',
        )
        if not ctl:
            return False
        chooser = None
        try:
            with page.expect_file_chooser(timeout=5000) as fc:
                self._cover_click_ctl(page, ctl)
            chooser = fc.value
        except Exception:
            chooser = None
        if chooser is not None:
            try:
                chooser.set_files(str(cover))
                return True
            except Exception:
                return False
        return self._cover_upload_file_via_inputs(page, cover)

    def _cover_confirm_dialog(self, page) -> bool:
        try:
            has_dialog = bool(page.evaluate(
                """() => {
                  for (const d of document.querySelectorAll(
                      '[role="dialog"],[role="alertdialog"],[aria-modal="true"]')) {
                    const r = d.getBoundingClientRect();
                    const st = getComputedStyle(d);
                    if (r.width > 100 && r.height > 50 && st.display !== 'none' &&
                        st.visibility !== 'hidden' && parseFloat(st.opacity || '1') > 0.05) return true;
                  }
                  return false;
                }"""
            ))
        except Exception:
            has_dialog = False
        if not has_dialog:
            return False
        ctl = self._cover_find_control(
            page,
            r'\b(?:done|save|save\s*changes|apply|confirm|ok|use|finish|set\s*cover)\b|'
            r'完成|保存|应用|確認|确认|确定|使用|设置封面|完成编辑',
            exclude=r'publish|post|发布|發佈|发佈|取消|cancel|draft|草稿|删除|delete|remove|移除|放弃|discard',
        )
        if not ctl:
            return False
        self._cover_click_ctl(page, ctl)
        page.wait_for_timeout(900)
        return True

    def _cover_click_and_upload(self, page, ctl: dict, cover: Path, log) -> bool:
        uploaded = False
        chooser = None
        try:
            with page.expect_file_chooser(timeout=1800) as fc:
                self._cover_click_ctl(page, ctl)
            chooser = fc.value
        except Exception:
            chooser = None
        if chooser is not None:
            try:
                chooser.set_files(str(cover))
                uploaded = True
            except Exception as exc:
                log(f"[封面] 选择封面文件失败：{exc}")
        if not uploaded:
            page.wait_for_timeout(1200)
            uploaded = self._cover_upload_file_via_inputs(page, cover)
        if not uploaded:
            page.wait_for_timeout(500)
            uploaded = self._cover_click_upload_button(page, cover)
        if not uploaded:
            log(f"[封面] 点击「{str(ctl.get('label') or '')[:40]}」后未找到封面上传入口")
            return False
        page.wait_for_timeout(2000)
        self._cover_confirm_dialog(page)
        page.wait_for_timeout(600)
        log("[封面] 封面图片已上传")
        return True

    def _fb_set_reel_cover(self, page, cover: Path, log) -> bool:
        """在 Reel 编辑页尝试设置封面；找不到入口或失败时保持 FB 默认帧，不阻断发布。"""
        if not cover or not Path(cover).is_file():
            return False
        self.log("[封面] 尝试在 Reel 编辑页设置 EP 标识封面…")
        ctl = None
        for _ in range(6):
            ctl = self._cover_find_control(
                page,
                r'\b(?:edit\s*cover|change\s*cover|choose\s*cover|select\s*cover|'
                r'upload\s*cover|cover\s*(?:photo|image|picture))\b|'
                r'编辑封面|更改封面|选择封面|选封面|上传封面|添加封面|封面照片|封面图|封面相片|封面',
                exclude=r'删除|移除|remove|delete|cover\s*photo\s*for|主页封面|page\s*cover',
                popup_only=True,
            )
            if ctl:
                break
            page.wait_for_timeout(1000)
        if not ctl:
            self.log("[封面] Reel 编辑页未找到封面设置入口，沿用 Facebook 默认帧")
            return False
        log(f"[封面] 发现封面入口：{str(ctl.get('label') or '')[:40]}")
        if not self._cover_click_and_upload(page, ctl, cover, log):
            self.log("[封面] Reel 封面未设置成功，沿用 Facebook 默认帧（不影响发布）")
            return False
        return True

    def _mbs_set_one_cover(self, page, idx: int, cover: Path, expected_rows: int, log) -> bool:
        """在 MBS 批量上传页为第 idx 行设置封面；找不到入口返回 False，不抛异常。"""
        try:
            self._mbs_rows(page, idx)
        except Exception:
            pass
        try:
            page.evaluate(MBS_JS_TAG_ROWS)
        except Exception:
            return False
        scope = f'[data-wp-mbs-row="{idx}"]'
        cover_pat = r'cover|thumbnail|封面|縮圖|缩略图'
        cover_excl = r'删除|移除|remove|delete|主页|page\s*cover|cover\s*photo\s*for'
        changed = False

        def finish() -> bool:
            nonlocal changed
            try:
                self._mbs_wait_editors_settled(page, expected_rows, log)
            except Exception:
                page.wait_for_timeout(1200)
            try:
                self._cover_confirm_dialog(page)
            except Exception:
                pass
            changed = True
            return True

        # 1) 行内直接有封面/缩略图入口
        ctl = self._cover_find_control(page, cover_pat, exclude=cover_excl, scope=scope)
        if ctl:
            log(f"[批量] 第 {idx + 1} 行发现封面入口：{str(ctl.get('label') or '')[:40]}")
            if self._cover_click_and_upload(page, ctl, cover, log):
                return finish()

        # 2) 行内更多/编辑菜单
        menu_ctl = self._cover_find_control(
            page,
            r'\bmore\b|\boptions?\b|\bedit\b|更多|选项|選項|操作|⋯|…|\.\.\.|编辑|編輯',
            exclude=r'caption|描述|文案|查看|view|评论|comment|分享|share|删除|delete|移除|remove|隐藏|hide|举报|report',
            scope=scope,
        )
        if menu_ctl:
            log(f"[批量] 第 {idx + 1} 行尝试入口：{str(menu_ctl.get('label') or '')[:40]}")
            self._cover_click_ctl(page, menu_ctl)
            page.wait_for_timeout(900)
            item = self._cover_find_control(
                page, cover_pat, exclude=cover_excl, popup_only=True,
            )
            if item:
                log(f"[批量] 第 {idx + 1} 行菜单发现封面入口：{str(item.get('label') or '')[:40]}")
                if self._cover_click_and_upload(page, item, cover, log):
                    return finish()
            edit_item = self._cover_find_control(
                page,
                r'\bedit\b|编辑|編輯',
                exclude=r'caption|描述|文案|cover|封面|thumbnail|链接|link|删除|delete|移除|remove|详情|details',
                popup_only=True,
            )
            if edit_item:
                log(f"[批量] 第 {idx + 1} 行菜单发现编辑入口：{str(edit_item.get('label') or '')[:40]}")
                self._cover_click_ctl(page, edit_item)
                page.wait_for_timeout(1400)
                ctl2 = self._cover_find_control(page, cover_pat, exclude=cover_excl)
                if ctl2:
                    log(f"[批量] 第 {idx + 1} 行编辑页发现封面入口：{str(ctl2.get('label') or '')[:40]}")
                    if self._cover_click_and_upload(page, ctl2, cover, log):
                        return finish()
                try:
                    page.keyboard.press("Escape")
                except Exception:
                    pass
                page.wait_for_timeout(600)
            else:
                try:
                    page.keyboard.press("Escape")
                except Exception:
                    pass
                page.wait_for_timeout(300)

        # 3) 点击行内视频缩略图，看是否弹出含封面选项的编辑面板
        try:
            thumb = page.evaluate(
                """(scope) => {
                  const root = document.querySelector(scope);
                  if (!root) return null;
                  const el = root.querySelector('video, img');
                  if (!el) return null;
                  const r = el.getBoundingClientRect();
                  if (!(r.width > 20 && r.height > 20)) return null;
                  return {x: r.x + r.width / 2, y: r.y + r.height / 2};
                }""",
                scope,
            )
        except Exception:
            thumb = None
        if thumb:
            try:
                page.mouse.click(float(thumb["x"]), float(thumb["y"]))
                page.wait_for_timeout(1200)
                ctl3 = self._cover_find_control(page, cover_pat, exclude=cover_excl)
                if ctl3 and int(ctl3.get("score") or 0) >= 5:
                    if self._cover_click_and_upload(page, ctl3, cover, log):
                        return finish()
                page.keyboard.press("Escape")
                page.wait_for_timeout(400)
            except Exception:
                pass
        return changed

    def _mbs_set_row_covers(self, page, posts: list, log) -> int:
        """批量上传页逐行设置 EP 标识封面；找不到入口时沿用默认帧，绝不影响主发布流程。"""
        done = 0
        for idx, p in enumerate(posts):
            cp = str(p.get("cover_path") or "").strip()
            if not cp or not Path(cp).is_file():
                log(f"[批量] 第 {idx + 1} 行无可用封面，沿用默认帧")
                continue
            try:
                ok = self._mbs_set_one_cover(page, idx, Path(cp), len(posts), log)
            except Exception as exc:
                ok = False
                log(f"[批量] 第 {idx + 1} 行设置封面异常（不影响发布）：{exc}")
                try:
                    page.keyboard.press("Escape")
                except Exception:
                    pass
                page.wait_for_timeout(500)
            if ok:
                done += 1
                log(f"[批量] 第 {idx + 1} 行 EP{max(1, int(p.get('part') or 1)):02d} 封面已设置")
            else:
                log(f"[批量] 第 {idx + 1} 行未找到封面上传入口，沿用默认帧（不影响发布）")
        return done

    def _fb_post_reel(self, page, post: dict, video: Path) -> None:
        """通过主页的「Reel」入口发布竖版短视频。"""
        account_url = post.get("account_page_url") or ""
        sep = "&" if "?" in account_url else "?"
        page.goto(fb_english_url(f"{account_url}{sep}sk=reels_tab"), wait_until="domcontentloaded",
                  timeout=60000)
        # 不再固定等 6 秒：页面正文渲染出来就继续，后续入口查找自带滚动等待
        page.wait_for_timeout(1800)
        for _ in range(8):
            if self._fb_auth_problem(page):
                break
            try:
                if len(page.inner_text("body") or "") > 500:
                    break
            except Exception:
                pass
            page.wait_for_timeout(1000)
        # 发布前强制检查：Temporarily Blocked / 身份验证 / 登录失效一律不上传
        self._fb_assert_publish_page(page)
        # 记录提交前 Reels 页已有的卡片链接；提交后若多出新链接即可确认发布成功
        self._reel_before_links = None
        try:
            existing = page.evaluate(
                """() => {
                  const norm = (h) => {
                    try {
                      const u = new URL(h);
                      return u.origin + u.pathname.replace(/\\/+$/, '') + '/';
                    } catch (e) {
                      return String(h || '').split('?')[0];
                    }
                  };
                  return [...document.querySelectorAll('a[href*="/reel/"]')]
                    .map((a) => norm(a.href))
                    .filter((h) => h.includes('/reel/') && !h.includes('/reels/create'));
                }"""
            )
            if isinstance(existing, list):
                self._reel_before_links = set(h for h in existing if isinstance(h, str))
        except Exception:
            pass
        dialog = None
        saw_button = False
        for attempt in range(2):
            reel_btn = self._reveal_reel_entry(page)
            if reel_btn is not None:
                saw_button = True
                try:
                    reel_btn.click(timeout=15000)
                except Exception:
                    pass
                # 慢网络下弹窗可能需要较长时间加载，最多等 45 秒
                for _ in range(30):
                    page.wait_for_timeout(1500)
                    dialog = self._find_reel_dialog(page)
                    if dialog is not None:
                        break
            if dialog is not None:
                break
            if attempt == 0:
                page.keyboard.press("Escape")
                page.wait_for_timeout(2000)
                page.reload(wait_until="domcontentloaded")
                page.wait_for_timeout(6000)
        direct_fallback = False
        if dialog is None:
            # 入口没找到，或入口点不开弹窗时，都改用建立页直连（带 page_id）
            compose = page_reel_compose_url(account_url)
            if compose:
                direct_fallback = True
                self.log(
                    f"[FB] {'Reels 页入口未打开弹窗' if saw_button else 'Reels 标签页无入口'}，"
                    f"改用建立页直连：{compose}"
                )
                try:
                    page.goto(fb_english_url(compose), wait_until="domcontentloaded", timeout=60000)
                except Exception as exc:
                    self.log(f"[FB] 打开 Reels 建立页失败：{exc}")
                page.wait_for_timeout(2500)
                self._fb_assert_publish_page(page)
                for _ in range(30):
                    page.wait_for_timeout(1500)
                    dialog = self._find_reel_dialog(page)
                    if dialog is not None:
                        break
        if dialog is None:
            sample = ""
            try:
                sample = re.sub(r"\s+", " ", page.inner_text("body"))[:180]
            except Exception:
                pass
            self.log(
                f"[FB] Reels 页诊断：入口按钮{'已找到但弹窗未出现' if saw_button else '未找到'}"
                f" · 页面文案样本：{sample}"
            )
            # 重新确认是否被限制/验证：有则抛受限错误，没有才判定发布入口缺失
            self._fb_assert_publish_page(page)
            # 落到个人首页或「内容暂时无法显示」= 会话/主页身份失效，不是页面改版
            identity_problem = self._fb_identity_problem(page)
            if identity_problem:
                raise RuntimeError(
                    "FB 主页身份失效（账号可能被要求验证或主页被限制）："
                    f"{identity_problem}；请重新登录并完成验证后再启用该主页。页面文案样本：{sample[:60]}"
                )
            if saw_button:
                raise RuntimeError(
                    "未找到主页发布入口：Facebook「建立 Reel」窗口一直显示载入中，"
                    "请稍后重试或在主页 Reels 页手动创建"
                )
            raise RuntimeError(
                "未找到主页发布入口（主页 Reels 页没有「建立 Reel」入口，可能该主页暂未开放 Reels、"
                f"语言不匹配或当前浏览器不在主页管理身份）。页面文案样本：{sample[:80]}"
            )
        # 直连建立页时 FB 不会自动继承主页身份，会直接发到个人号，这里先确认再继续
        page_name = str(post.get("account_name") or "").strip()
        if direct_fallback and not self._ensure_reel_page_identity(page, dialog, page_name):
            self.log(
                f"[FB] 直连建 Reel 未出现主页身份「{page_name}」，继续发会落到个人号，改为发普通视频帖"
            )
            try:
                dialog.get_by_role(
                    "button", name=re.compile("取消|Cancel|關閉|关闭|Close", re.I)
                ).first.click(timeout=5000)
            except Exception:
                try:
                    page.keyboard.press("Escape")
                except Exception:
                    pass
            page.wait_for_timeout(2000)
            self._fb_post_one(page, post, video)
            return
        # 上传前最后一道强制检查：此时任何受限/验证页都绝不触发视频上传
        self._fb_assert_publish_page(page)
        try:
            add_btn = None
            for text in ("新增影片", "新增视频", "添加视频", "Add video", "Select video", "Upload video"):
                cand = dialog.get_by_text(text, exact=False)
                for i in range(min(cand.count(), 5)):
                    if cand.nth(i).is_visible():
                        add_btn = cand.nth(i)
                        break
                if add_btn is not None:
                    break
            if add_btn is None:
                raise RuntimeError("未找到主页发布入口：未找到新增影片按钮")
            with page.expect_file_chooser(timeout=12000) as chooser:
                add_btn.click(timeout=10000)
            chooser.value.set_files(str(video))
        except Exception:
            inputs = dialog.locator('input[type="file"]')
            if not inputs.count():
                raise RuntimeError("未找到主页发布入口：未找到 Reel 视频上传入口")
            inputs.last.set_input_files(str(video))
        self.log("[FB] Reel 上传中…")
        size_mb = max(1, video.stat().st_size // (1024 * 1024))
        slow = self._speed_mbps is not None and self._speed_mbps < 3
        if slow:
            self.log(
                f"[FB] 当前 FB 带宽约 {self._speed_mbps:.1f} Mbps，视频上传较慢，"
                "已自动延长等待时间（最长约 8 分钟）"
            )
        # 不再按体积盲等几十秒：下面轮询「繼續 / 下一頁」变为可用（上传/转码完成前按钮保持禁用）
        page.wait_for_timeout(2500)

        # 「下一頁 / Next」在上传完成前一直是禁用状态，慢网络要等更久
        wait_sec = 420 if slow else 240
        # 新版建 Reel 弹窗的按钮是「繼續 / Continue」，老版是「下一頁 / Next」，两种都要认
        next_labels = ("繼續", "继续", "Continue", "下一頁", "下一页", "下一步", "Next")
        for step in (1, 2):
            next_btn = None
            deadline = time.time() + wait_sec
            note_at = 0.0
            while time.time() < deadline:
                dlg = page.locator('div[role="dialog"]').last
                try:
                    dlg_text = dlg.inner_text()
                except Exception:
                    dlg_text = ""
                low_dlg = dlg_text.lower()
                for err_marker in (
                    "处理申请时遇到问题", "處理申請時遇到問題", "something went wrong",
                    "无法处理你的", "無法處理你的", "上传失败", "上傳失敗", "upload failed",
                ):
                    if err_marker.lower() in low_dlg:
                        snippet = re.sub(r"\s+", " ", dlg_text)[:120]
                        raise RuntimeError(f"Facebook 上传/处理 Reel 出错：{snippet}")
                for text in next_labels:
                    try:
                        cand = dlg.get_by_role("button", name=text)
                        for i in range(cand.count() - 1, -1, -1):
                            item = cand.nth(i)
                            if item.is_visible() and self._is_enabled(item):
                                next_btn = item
                                break
                    except Exception:
                        pass
                    if next_btn is not None:
                        break
                if next_btn is not None:
                    break
                if time.time() - note_at >= 30:
                    note_at = time.time()
                    try:
                        snippet = re.sub(r"\s+", " ", dlg.inner_text())[:90]
                    except Exception:
                        snippet = ""
                    self.log(f"[FB] 等待 Reel 第 {step} 步就绪…窗口文案：{snippet}")
                page.wait_for_timeout(2000)
            if next_btn is None:
                # 有些新版流程点一次「繼續」就直接进编辑页，第二步没有按钮属正常
                if self._first_visible(
                    page, ['div[role="dialog"] div[contenteditable="true"]']
                ) is not None:
                    self.log(f"[FB] Reel 第 {step} 步无需点击，已进入编辑页")
                    break
                try:
                    snippet = re.sub(
                        r"\s+", " ", page.locator('div[role="dialog"]').last.inner_text()
                    )[:160]
                except Exception:
                    snippet = ""
                raise RuntimeError(
                    f"Reel 第 {step} 步未找到可用的「繼續/下一頁」按钮（已等 {wait_sec} 秒，"
                    f"通常是上传/转码没完成或主页被限制 Reels）。窗口文案样本：{snippet[:90]}"
                )
            next_btn.click(timeout=20000)
            self.log(f"[FB] Reel 步骤 {step}/2 完成")
            if step == 1:
                page.wait_for_timeout(2000)
            else:
                # 等编辑框真正出现再填文案，快网络省掉固定等待、慢网络也不漏文案
                for _ in range(12):
                    page.wait_for_timeout(1500)
                    if self._first_visible(
                        page, ['div[role="dialog"] div[contenteditable="true"]']
                    ) is not None:
                        break

        editor = self._first_visible(page, [
            'div[role="dialog"] div[contenteditable="true"]',
        ])
        if editor is not None:
            editor.click(timeout=15000)
            lines = (post.get("caption") or "").split("\n")
            for idx, line in enumerate(lines):
                if line:
                    page.keyboard.insert_text(line)
                if idx < len(lines) - 1:
                    page.keyboard.press("Enter")
            page.wait_for_timeout(800)
            self.log(f"[FB] 已填写文案（{len([x for x in lines if x.strip()])} 行）")
        else:
            self.log("[FB] 未找到文案编辑框，本条将没有文案")

        cover_path = str(post.get("cover_path") or "").strip()
        if cover_path and Path(cover_path).is_file():
            try:
                self._fb_set_reel_cover(page, Path(cover_path), self.log)
            except Exception as exc:
                self.log(f"[封面] 设置 Reel 封面异常（不影响发布）：{exc}")

        # 等版权检查结束，否则「發佈」点了也不会生效
        for _ in range(60):
            try:
                body = page.locator('div[role="dialog"]').last.inner_text()
            except Exception:
                body = ""
            if "正在檢查" not in body:
                break
            page.wait_for_timeout(2000)

        if self._ai_label_auto_on():
            try:
                if not self._ai_label_enable(page, "", self.log, "[AI标签]"):
                    self.log("[AI标签] 注意：未找到 AI 标签开关，本条未自动标注，请检查 Facebook 发布页版式")
            except Exception as exc:
                self.log(f"[AI标签] 自动开启异常（继续发布）：{exc}")

        post_btn = None
        for _ in range(90):
            post_btn = self._find_post_button(
                page, ("發佈", "发布", "Post", "Publish")
            )
            if post_btn is not None and self._is_enabled(post_btn):
                break
            post_btn = None
            page.wait_for_timeout(2000)
        if post_btn is None:
            raise RuntimeError("未找到主页发布框：Reel 设置页未找到可用的「發佈」按钮")
        # 提交前强制复核：若已被限制/验证，绝不点击发布
        self._fb_assert_publish_page(page)
        try:
            self.log(f"[FB] 点击按钮：{(post_btn.inner_text() or '').strip()[:20]}")
        except Exception:
            pass
        try:
            post_btn.scroll_into_view_if_needed(timeout=5000)
        except Exception:
            pass
        try:
            post_btn.click(timeout=20000)
        except Exception:
            try:
                post_btn.evaluate("el => el.click()")
                self.log("[FB] 发布按钮常规点击失败，已改用元素级点击")
            except Exception as exc:
                raise RuntimeError(f"Reel 发布按钮点击失败：{exc}")
        self._wait_reel_submit_result(page, post_btn)
        self._dismiss_publish_promo(page)
        page.wait_for_timeout(1800)
        # 发布成功后 FB 常会跳到该 Reel 的永久链接；新版有时弹出成功提示框，
        # 轮询页面地址和弹窗内链接 8 秒，尽量在建页/发布当次就拿到永久链接。
        self._last_reel_url = ""
        for _ in range(8):
            try:
                current = str(page.url or "")
            except Exception:
                current = ""
            if ("/reel/" in current or "story_fbid=" in current) and "/reels/create" not in current:
                self._last_reel_url = current.split("&__cft__")[0]
                break
            try:
                href = page.evaluate(
                    """() => {
                      const ok = (h) => h && (h.includes('/reel/') || h.includes('story_fbid=')) &&
                        !h.includes('/reels/create');
                      for (const dlg of document.querySelectorAll('[role="dialog"]')) {
                        for (const a of dlg.querySelectorAll('a[href]')) {
                          const h = a.href || '';
                          if (ok(h)) return h.split('&__cft__')[0];
                        }
                      }
                      return '';
                    }"""
                )
                if isinstance(href, str) and href.startswith("http"):
                    self._last_reel_url = href
                    break
            except Exception:
                pass
            page.wait_for_timeout(1000)
        if self._last_reel_url:
            self.log(f"[FB] 发布后已捕获 Reel 链接：{self._last_reel_url[:120]}")

    def _fb_tag_comment_box(self, page) -> dict:
        """在当前帖子页标记评论输入框（contenteditable/textarea），返回查找结果。"""
        try:
            return page.evaluate(
                r"""() => {
                  document.querySelectorAll('[data-wp-comment-box]').forEach(el => el.removeAttribute('data-wp-comment-box'));
                  const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();
                  const vis = (el) => {
                    if (!el || !el.getBoundingClientRect) return false;
                    const r = el.getBoundingClientRect();
                    if (r.width < 8 || r.height < 8) return false;
                    const st = getComputedStyle(el);
                    return st.visibility !== 'hidden' && st.display !== 'none' && parseFloat(st.opacity || '1') > 0.05;
                  };
                  const labelOf = (el) => [
                    el.getAttribute('aria-label') || '',
                    el.getAttribute('placeholder') || '',
                    el.getAttribute('data-placeholder') || '',
                    el.getAttribute('aria-placeholder') || '',
                    el.getAttribute('title') || '',
                  ].filter(Boolean).join(' ');
                  const sendRe = /^(?:post|comment|reply|send|publish|發佈|发布|留言|送出|提交|評論|评论)$/i;
                  const scored = [];
                  const boxes = [...document.querySelectorAll('div[contenteditable="true"],textarea')].filter(vis);
                  for (const el of boxes) {
                    if (el.disabled || el.getAttribute('aria-disabled') === 'true' ||
                        el.getAttribute('aria-readonly') === 'true' ||
                        el.getAttribute('contenteditable') === 'false') continue;
                    const label = labelOf(el);
                    let sc = 0;
                    if (/comment|留言|評論|评论|reply|回覆|回复/i.test(label)) sc += 10;
                    let p = el.parentElement, near = false, send = false;
                    for (let i = 0; i < 6 && p; i++, p = p.parentElement) {
                      const t = clean(p.innerText || '');
                      if (!near && t.length <= 600 && /comment|留言|評論|评论/i.test(t)) near = true;
                      if (!send) {
                        const btns = [...p.querySelectorAll('button,[role="button"],[role="link"]')].filter(vis);
                        if (btns.some(b => {
                          const bt = clean(b.innerText || '') || clean(b.getAttribute('aria-label') || '');
                          const al = clean(b.getAttribute('aria-label') || '');
                          return sendRe.test(bt) ||
                            /post comment|send comment|send message|發表留言|发布评论|送出留言/i.test(bt + ' ' + al);
                        })) send = true;
                      }
                    }
                    if (near) sc += 5;
                    if (send) sc += 3;
                    if ((el.getAttribute('role') || '') === 'textbox') sc += 1;
                    if (sc >= 5) scored.push({ el, sc });
                  }
                  scored.sort((a, b) => b.sc - a.sc);
                  const box = scored.length ? scored[0].el : null;
                  if (!box) return { found: false, count: boxes.length };
                  box.setAttribute('data-wp-comment-box', '1');
                  return {
                    found: true,
                    tag: box.tagName.toLowerCase(),
                    label: clean(labelOf(box)).slice(0, 100),
                  };
                }"""
            ) or {}
        except Exception:
            return {}

    def _fb_open_comment_panel(self, page) -> bool:
        """Reel 页可能默认收起评论面板：点击评论按钮展开后再找输入框。"""
        if self._fb_tag_comment_box(page).get("found"):
            return True
        try:
            clicked = bool(page.evaluate(
                r"""() => {
                  document.querySelectorAll('[data-wp-open-comment]').forEach(el => el.removeAttribute('data-wp-open-comment'));
                  const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();
                  const vis = (el) => {
                    const r = el.getBoundingClientRect();
                    if (r.width < 8 || r.height < 8) return false;
                    const st = getComputedStyle(el);
                    return st.visibility !== 'hidden' && st.display !== 'none' && parseFloat(st.opacity || '1') > 0.05;
                  };
                  const root = document.querySelector('[role="main"]') || document;
                  const want = /^(?:comment|comments|comment on this reel|comment on this post|write a comment|add a comment|leave a comment|留言|留言…|留言\.\.\.|留言⋯|寫留言|写留言|評論|评论)$/i;
                  const nodes = [...root.querySelectorAll('[role="button"],button,[role="link"],a')].filter(vis);
                  let best = null;
                  for (const el of nodes) {
                    const txt = clean(el.innerText || '');
                    const al = clean(el.getAttribute('aria-label') || '');
                    const label = txt || al;
                    const ok = want.test(label) ||
                      /^(?:comment|comment on this (?:reel|post|video)|write a comment|add a comment)/i.test(al) ||
                      /^留言|^評論|^评论/.test(txt);
                    if (!ok) continue;
                    if (/comments?[,:·\s]+\d|\d+\s+comments?/i.test(label) &&
                        !/write|add|comment on/i.test(label)) continue;
                    const r = el.getBoundingClientRect();
                    const score = (el.tagName === 'BUTTON' ? 3 : 0) +
                      (r.width >= 24 ? 2 : 0) - (r.top < 0 ? 5 : 0);
                    if (!best || score > best.score) best = { el, score };
                  }
                  if (!best) return false;
                  best.el.setAttribute('data-wp-open-comment', '1');
                  return true;
                }"""
            ))
        except Exception:
            clicked = False
        if not clicked:
            return False
        try:
            loc = page.locator('[data-wp-open-comment="1"]').first
            if not self._robust_click(page, loc, timeout=5000):
                try:
                    loc.evaluate("el => el.click()")
                except Exception:
                    pass
            page.wait_for_timeout(1800)
        except Exception:
            pass
        try:
            page.evaluate(
                "() => document.querySelectorAll('[data-wp-open-comment]')"
                ".forEach(el => el.removeAttribute('data-wp-open-comment'))"
            )
        except Exception:
            pass
        return bool(self._fb_tag_comment_box(page).get("found"))

    def _fb_tag_comment_send(self, page) -> bool:
        """在评论框最近的容器内找发送按钮，标记为 data-wp-comment-send。"""
        try:
            return bool(page.evaluate(
                r"""() => {
                  document.querySelectorAll('[data-wp-comment-send]').forEach(el => el.removeAttribute('data-wp-comment-send'));
                  const box = document.querySelector('[data-wp-comment-box="1"]');
                  if (!box) return false;
                  const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();
                  const vis = (el) => {
                    const r = el.getBoundingClientRect();
                    if (r.width < 8 || r.height < 8) return false;
                    const st = getComputedStyle(el);
                    return st.visibility !== 'hidden' && st.display !== 'none' && parseFloat(st.opacity || '1') > 0.05;
                  };
                  const re = /^(?:post|comment|reply|send|publish|發佈|发布|留言|送出|提交|評論|评论)$/i;
                  let p = box.parentElement;
                  for (let i = 0; i < 5 && p; i++, p = p.parentElement) {
                    const btns = [...p.querySelectorAll('button,[role="button"],[aria-label]')].filter(vis);
                    for (const b of btns) {
                      if (b === box || b.contains(box) || box.contains(b)) continue;
                      if (b.getAttribute('aria-disabled') === 'true' || b.disabled) continue;
                      const t = clean(b.innerText || '');
                      const al = clean(b.getAttribute('aria-label') || '');
                      if (re.test(t || al) ||
                          /post comment|send comment|send message|發表留言|发布评论|送出留言/i.test(t + ' ' + al)) {
                        b.setAttribute('data-wp-comment-send', '1');
                        return true;
                      }
                    }
                  }
                  return false;
                }"""
            ))
        except Exception:
            return False

    def _fb_comment_identity_mismatch(self, page, page_name: str) -> str:
        """评论框若明确标注了留言身份且不是目标主页，返回该身份名；未标注返回空。"""
        name = (page_name or "").strip()
        if not name:
            return ""
        try:
            text = page.evaluate(
                r"""() => {
                  const box = document.querySelector('[data-wp-comment-box="1"]');
                  if (!box) return '';
                  const parts = [];
                  const push = (v) => { if (v) parts.push(String(v)); };
                  push(box.getAttribute('aria-label'));
                  push(box.getAttribute('placeholder'));
                  push(box.getAttribute('data-placeholder'));
                  let p = box.parentElement;
                  for (let i = 0; i < 4 && p; i++, p = p.parentElement) {
                    push(p.getAttribute && p.getAttribute('aria-label'));
                    const t = (p.innerText || '').trim();
                    if (t && t.length <= 260) push(t);
                  }
                  return parts.join(' | ');
                }"""
            )
        except Exception:
            return ""
        compact = re.sub(r"\s+", " ", str(text or ""))
        m = re.search(
            r"(?:Comment as|Commenting as|留言身分|留言身份)\s*[:：]?\s*([^|·\n]{1,60})",
            compact, re.I,
        )
        if not m:
            return ""
        actor = _clean_fb_name(m.group(1)).strip()
        if not actor:
            return ""
        ak, nk = _fb_name_key(actor), _fb_name_key(name)
        if not ak or not nk:
            return ""
        if nk in ak or ak in nk:
            return ""
        return actor

    def _fb_post_first_comment(self, page, post_url: str, comment: str,
                               page_url: str = "", page_name: str = "",
                               allow_switch: bool = True) -> bool:
        """在指定帖子下发首评：打开发布后的永久链接，定位评论框并提交。"""
        text = str(comment or "").strip()
        if not text:
            return False
        target = str(post_url or "").strip()
        if not target:
            try:
                target = permalink_of(page.url or "")
            except Exception:
                target = ""
        if not target:
            self.log("[首评] 未取得帖子永久链接，无法定位首评位置")
            return False
        try:
            page.goto(fb_english_url(target), wait_until="domcontentloaded", timeout=60000)
        except Exception as exc:
            self.log(f"[首评] 打开帖子页失败：{exc}")
            return False
        try:
            page.wait_for_selector('video, [role="main"]', timeout=12000)
        except Exception:
            pass
        page.wait_for_timeout(2200)
        auth = self._fb_auth_problem(page)
        if auth:
            self.log(f"[首评] 帖子页登录态异常：{auth}")
            return False

        def find_box():
            for _ in range(2):
                info = self._fb_tag_comment_box(page)
                if info.get("found"):
                    loc = page.locator('[data-wp-comment-box="1"]').first
                    try:
                        if loc.count() and loc.is_visible():
                            return loc
                    except Exception:
                        pass
                if self._fb_open_comment_panel(page):
                    info = self._fb_tag_comment_box(page)
                    if info.get("found"):
                        loc = page.locator('[data-wp-comment-box="1"]').first
                        try:
                            if loc.count() and loc.is_visible():
                                return loc
                        except Exception:
                            pass
                page.wait_for_timeout(1200)
            return None

        box = find_box()
        if box is None:
            self.log("[首评] 未找到评论输入框，稍后重试")
            return False
        mismatch = self._fb_comment_identity_mismatch(page, page_name)
        if mismatch and allow_switch and page_url and page_name:
            self.log(f"[首评] 当前留言身份是「{mismatch}」，切换为主页「{page_name}」后重试")
            if self._try_switch_to_page(page, page_url, page_name):
                try:
                    page.goto(fb_english_url(target), wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_timeout(2500)
                except Exception:
                    pass
                box = find_box()
                mismatch = self._fb_comment_identity_mismatch(page, page_name) if box is not None else "未找到评论框"
            else:
                self.log("[首评] 无法切换主页身份，放弃本次首评避免用个人号留言")
                return False
        if box is None or mismatch:
            self.log(f"[首评] 评论身份仍不正确：{mismatch or '未找到评论框'}")
            return False
        # 已存在同样评论时不重复发送（弱校验，仅用于避免重试造成重复）
        try:
            first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
            body_now = re.sub(r"\s+", " ", page.inner_text("body") or "")
            probe = re.sub(r"\s+", " ", first_line)[:48]
            if len(probe) >= 12 and probe in body_now:
                self.log("[首评] 页面已存在相同首评，跳过重复发送")
                return True
        except Exception:
            pass
        try:
            box.scroll_into_view_if_needed(timeout=5000)
        except Exception:
            pass
        try:
            box.click(timeout=10000)
            page.wait_for_timeout(350)
            page.keyboard.press("Control+A")
            page.keyboard.press("Backspace")
            lines = text.splitlines()
            for idx, line in enumerate(lines):
                if line:
                    page.keyboard.insert_text(line)
                if idx < len(lines) - 1:
                    page.keyboard.press("Shift+Enter")
            page.wait_for_timeout(700)
        except Exception as exc:
            self.log(f"[首评] 输入评论失败：{exc}")
            return False
        sent = False
        if self._fb_tag_comment_send(page):
            try:
                send = page.locator('[data-wp-comment-send="1"]').first
                if send.count() and send.is_visible() and self._is_enabled(send):
                    send.click(timeout=6000)
                    sent = True
            except Exception:
                try:
                    page.locator('[data-wp-comment-send="1"]').first.evaluate("el => el.click()")
                    sent = True
                except Exception:
                    pass
        if not sent:
            try:
                page.keyboard.press("Enter")
                sent = True
            except Exception as exc:
                self.log(f"[首评] 发送评论失败：{exc}")
                return False
        page.wait_for_timeout(1800)
        try:
            body_after = re.sub(r"\s+", " ", page.inner_text("body") or "")
        except Exception:
            body_after = ""
        low_after = body_after.lower()
        for err in (
            "comment couldn't be posted", "comment could not be posted",
            "unable to post comment", "something went wrong",
            "留言失敗", "留言失败", "無法留言", "无法留言",
        ):
            if err in low_after:
                self.log(f"[首评] Facebook 提示评论失败：{err}")
                return False
        try:
            box_text = re.sub(r"\s+", " ", box.inner_text() or "").strip()
        except Exception:
            box_text = ""
        if box_text and len(box_text) >= min(12, len(text)):
            self.log("[首评] 评论仍停留在输入框，可能未提交成功")
            return False
        return True

    @staticmethod
    def _marker_in_text(marker: str, text: str) -> bool:
        """marker 由多个片段用 | 拼接，全部命中才算当前帖子，避免 EP01 这类通用词误匹配。"""
        toks = [re.sub(r"\s+", " ", t).strip() for t in str(marker or "").split("|")]
        toks = [t for t in toks if t]
        if not toks:
            return True
        hay = re.sub(r"\s+", " ", str(text or ""))
        return all(t in hay for t in toks)

    @staticmethod
    def _caption_marker(caption: str) -> str:
        """生成能唯一定位当前帖子的标记：集数 + 剧集编号（缺失时退回描述片段）。"""
        text = caption or ""
        tokens: list[str] = []
        m = re.search(r"EP\s*0*(\d+)", text, re.I)
        if not m:
            m = re.search(r"第\s*0*(\d+)\s*集", text)
        if m:
            tokens.append(f"EP{int(m.group(1)):02d}")
        code_re = r"(?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]{5,}"
        m = re.search(
            r'(?:look\s+up|lookup|busca(?:r)?|cerca|cherche|suche|検索|查找|搜)'
            r'\s*["“”\'「」]?\s*(' + code_re + r')',
            text,
            re.I,
        )
        if not m:
            # 兜底识别带引号的编号，如西语文案 Busca "137912315"
            m = re.search(r'["“”\'「」]\s*(' + code_re + r')\s*["“”\'「」]', text)
        if m:
            tokens.append(m.group(1))
        else:
            # 没有剧集编号时，取最长的一行描述作为补充片段
            lines = []
            for ln in text.splitlines():
                s = re.sub(r"https?://\S+", "", ln)
                s = re.sub(r"[^\w\s]", " ", s)
                s = re.sub(r"\s+", " ", s).strip()
                if len(s) >= 16:
                    lines.append(s[:32])
            if lines:
                tokens.append(max(lines, key=len)[:32])
        if not tokens:
            first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
            cleaned = re.sub(r"[^\w\s]", "", first).strip()
            if cleaned:
                tokens.append(cleaned[:24])
        return "|".join(tokens)[:80]

    @staticmethod
    def _visible_dialog_texts(page, limit: int = 3) -> list[str]:
        texts: list[str] = []
        try:
            dlgs = page.locator('div[role="dialog"]')
            for i in range(min(dlgs.count(), limit)):
                d = dlgs.nth(i)
                try:
                    if d.is_visible():
                        texts.append(d.inner_text() or "")
                except Exception:
                    continue
        except Exception:
            pass
        return texts

    @staticmethod
    def _close_alert_dialog(page) -> None:
        for label in ("关闭", "關閉", "Close", "确定", "確定", "OK"):
            try:
                btn = page.get_by_role(
                    "button", name=re.compile(rf"^\s*{re.escape(label)}\s*$", re.I)
                )
                for i in range(min(btn.count(), 4)):
                    item = btn.nth(i)
                    if item.is_visible():
                        item.click(timeout=3000)
                        page.wait_for_timeout(500)
                        return
            except Exception:
                continue

    def _reel_submit_failure_text(self, page) -> str:
        """识别 Facebook 发布后的失败/拦截提示，避免只等到超时才发现没发成功。"""
        texts = self._visible_dialog_texts(page)
        if not texts:
            try:
                texts = [page.inner_text("body") or ""]
            except Exception:
                texts = []
        markers = (
            "无法处理你的 Reel",
            "無法處理你的 Reel",
            "以下 Reels 未处理",
            "以下 Reels 未處理",
            "Unable to process your Reel",
            "We couldn't process your Reel",
            "Couldn't post",
            "Something went wrong",
            "出了点问题",
            "无法发布",
            "無法發佈",
            "上传失败",
            "上傳失敗",
        )
        for raw in texts:
            t = re.sub(r"\s+", " ", raw or "")
            low = t.lower()
            for marker in markers:
                if marker.lower() in low:
                    idx = low.find(marker.lower())
                    return t[max(0, idx - 20): idx + 160]
        return ""

    def _wait_reel_submit_result(self, page, post_btn, timeout_sec: int = 120) -> None:
        """点发布后等待窗口关闭；识别失败弹框，长时间无反应时补点一次。"""
        started = time.time()
        deadline = started + timeout_sec
        click_at = started
        retried = False
        while time.time() < deadline:
            fail_text = self._reel_submit_failure_text(page)
            if fail_text:
                self._close_alert_dialog(page)
                raise RuntimeError(f"Facebook 未处理该 Reel：{fail_text[:160]}")
            try:
                visible = post_btn.is_visible()
            except Exception:
                visible = False
            if not visible:
                return
            try:
                if page.locator('div[role="dialog"]').count() == 0:
                    return
            except Exception:
                return
            if not retried and time.time() - click_at >= 30:
                if self._is_enabled(post_btn):
                    try:
                        post_btn.scroll_into_view_if_needed(timeout=3000)
                        post_btn.click(timeout=8000)
                        retried = True
                        click_at = time.time()
                        self.log("[FB] 发布按钮 30 秒无响应，已补点一次…")
                    except Exception:
                        pass
            page.wait_for_timeout(1500)
        raise RuntimeError("Reel 发布后窗口未关闭，可能被风控拦截或网络超时")

    def _verify_reel_post(self, page, account_url: str, marker: str) -> bool:
        """Reel 提交后：短轮询当前页，再在 Reels 标签页原地轮询新增卡片（减少刷新），最后回主页兜底。"""
        for attempt in range(4):
            try:
                body = page.inner_text("body")
                if App._marker_in_text(marker, body):
                    return True
                if any(k in body for k in (
                    "處理中", "处理中", "正在處理", "正在处理", "being processed",
                )):
                    return True
            except Exception:
                pass
            if attempt < 3:
                page.wait_for_timeout(1500)
        if not account_url:
            return True
        before = getattr(self, "_reel_before_links", None)
        sep = "&" if "?" in account_url else "?"
        targets = [f"{account_url}{sep}sk=reels_tab"]
        if "profile.php" not in account_url:
            targets.append(account_url.rstrip("/") + "/reels/")
        # 新版主页提交后停留在 Reels 页，新 Reel 以宫格卡片出现且卡片不一定带文案；
        # 对比提交前后的 Reel 链接，出现新链接即确认发布成功并顺手拿到永久链接。
        for idx, target in enumerate(targets):
            try:
                page.goto(fb_english_url(target), wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2200)
            except Exception:
                continue
            budget = 14 if idx == 0 else 7
            reloaded = False
            for attempt in range(budget):
                try:
                    body = page.inner_text("body")
                except Exception:
                    body = ""
                if marker and App._marker_in_text(marker, body):
                    return True
                if before is not None:
                    try:
                        links = page.evaluate(
                            """() => {
                              const norm = (h) => {
                                try {
                                  const u = new URL(h);
                                  return u.origin + u.pathname.replace(/\\/+$/, '') + '/';
                                } catch (e) {
                                  return String(h || '').split('?')[0];
                                }
                              };
                              return [...document.querySelectorAll('a[href*="/reel/"]')]
                                .map((a) => norm(a.href))
                                .filter((h) => h.includes('/reel/') && !h.includes('/reels/create'));
                            }"""
                        )
                        fresh = [
                            h for h in (links or [])
                            if isinstance(h, str) and h not in before
                        ]
                        if fresh:
                            self._last_reel_url = fresh[0]
                            self.log(f"[FB] Reels 标签页已出现新 Reel：{fresh[0][:120]}")
                            return True
                    except Exception:
                        pass
                if attempt and attempt % 4 == 0:
                    try:
                        page.mouse.wheel(0, 1400)
                    except Exception:
                        pass
                if idx == 0 and attempt == 7 and not reloaded:
                    reloaded = True
                    try:
                        page.reload(wait_until="domcontentloaded", timeout=60000)
                        page.wait_for_timeout(2000)
                    except Exception:
                        pass
                page.wait_for_timeout(2500)
        return self._verify_post_visible(page, account_url, marker, attempts=2)

    def _fb_post_one(self, page, post: dict, video: Path | None) -> None:
        target = post.get("account_page_url") or "https://www.facebook.com/"
        page.goto(fb_english_url(target), wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)

        # 发布前强制检查：Temporarily Blocked / 身份验证 / 登录失效一律不上传
        self._fb_assert_publish_page(page)
        composer = self._wait_composer(page, 20000)
        if composer is None:
            # 绝不改发到 facebook.com 首页：那里是个人号身份，会发错账号
            sample = ""
            try:
                sample = re.sub(r"\s+", " ", page.inner_text("body"))[:160]
            except Exception:
                pass
            self.log(f"[FB] 未找到主页发布框 · 页面文案样本：{sample}")
            block_problem = self._fb_block_problem(page)
            if block_problem:
                raise RuntimeError(
                    f"FB 主页被临时限制（Temporarily Blocked）：{block_problem[:100]}"
                )
            auth_problem = self._fb_auth_problem(page)
            if auth_problem:
                raise RuntimeError(
                    f"FB 登录已失效：{auth_problem}，请在云电脑重新登录该账号的浏览器环境"
                )
            # 继承个人号登录态的新主页可能停在个人身份，切到目标主页身份后再重试找发布框
            page_name = str(post.get("account_name") or "").strip()
            self.log(f"[FB] 尝试切换到主页身份「{page_name}」后重试…")
            if self._try_switch_to_page(page, target, page_name):
                page.wait_for_timeout(3000)
                composer = self._wait_composer(page, 20000)
                if composer is not None:
                    self.log(f"[FB] 已切换为「{page_name}」主页身份并找到发布框")
            if composer is None:
                # 切换身份后可能跳到验证/受限页，先复核再报错；绝不进入上传流程
                self._fb_assert_publish_page(page)
                cur_url = str(page.url or "")[:120]
                raise RuntimeError(
                    "未找到主页发布框（分享想法 / 在想些什麼 / Create post 都没匹配到）。"
                    f"当前页面：{cur_url} · 文案样本：{sample[:120]}"
                )
        # 主页发布框可能被引导弹窗/通知层遮住，普通 click 会一直重试到 20 秒超时；
        # 改为强制点击 + JS 点击兜底，并在被拦截时关闭遮挡后重试。
        clicked = False
        for attempt in range(3):
            try:
                composer.scroll_into_view_if_needed(timeout=3000)
            except Exception:
                pass
            if self._robust_click(page, composer, timeout=6000):
                clicked = True
                break
            self.log(f"[FB] 点击发布框失败（第 {attempt + 1} 次），尝试关闭遮挡后重试…")
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            page.wait_for_timeout(1200)
            try:
                again = self._find_composer(page)
                if again is not None:
                    composer = again
            except Exception:
                pass
        if not clicked:
            raise RuntimeError("主页发布框存在但无法点击打开（可能被弹窗/遮罩拦截）")
        # 慢网络下 dialog 壳会先出现、内容后到；等弹窗真正渲染出输入框或附件按钮，最多 45 秒
        ready_at = time.time()
        deadline = ready_at + 45
        prepared = False
        while time.time() < deadline:
            try:
                ready = page.evaluate(
                    """() => {
                      const list = document.querySelectorAll('div[role="dialog"]');
                      const dlg = list.length ? list[list.length - 1] : null;
                      if (!dlg) return false;
                      const hasEditor = !!dlg.querySelector('div[contenteditable="true"]');
                      const hasMedia = !!dlg.querySelector(
                        '[aria-label*="hoto" i],[aria-label*="ideo" i],[aria-label*="Ảnh" i]'
                      );
                      return hasEditor || hasMedia;
                    }"""
                )
            except Exception:
                ready = False
            if ready:
                prepared = True
                break
            page.wait_for_timeout(500)
        elapsed = round(time.time() - ready_at, 1)
        if prepared:
            self.log(f"[FB] 发帖弹窗就绪，耗时 {elapsed} 秒")
        else:
            self.log(f"[FB] 发帖弹窗 {elapsed} 秒内未渲染出内容，继续尝试查找控件")
        try:
            page.locator('div[role="dialog"]').last.wait_for(state="visible", timeout=15000)
        except Exception:
            pass

        try:
            page.locator('div[role="dialog"] div[contenteditable="true"]').last.wait_for(
                state="visible", timeout=15000
            )
        except Exception:
            pass
        editor = self._first_visible(page, [
            'div[role="dialog"] div[contenteditable="true"]',
            'div[contenteditable="true"][role="textbox"]',
            'div[contenteditable="true"]',
        ])
        if editor is None:
            raise RuntimeError("未找到主页发布框：未找到发帖输入框")
        self._fb_assert_publish_page(page)
        editor.click(timeout=20000)
        lines = (post.get("caption") or "").split("\n")
        for idx, line in enumerate(lines):
            if line:
                page.keyboard.insert_text(line)
            if idx < len(lines) - 1:
                page.keyboard.press("Enter")
        page.wait_for_timeout(600)

        if video:
            # 上传视频前强制复核：受限/验证页绝不上传
            self._fb_assert_publish_page(page)
            attach = self._first_visible(page, [
                'div[role="dialog"] [aria-label*="Photo/video" i]',
                'div[role="dialog"] [aria-label*="Ảnh/Video" i]',
                'div[role="dialog"] [aria-label*="Ảnh/video" i]',
                'div[role="dialog"] [aria-label*="Thêm ảnh" i]',
                'div[role="dialog"] [aria-label*="相片/影片"]',
                'div[role="dialog"] [aria-label*="照片/影片"]',
                'div[role="dialog"] [aria-label*="相片/视频"]',
                'div[role="dialog"] [aria-label*="照片/视频"]',
                'div[role="dialog"] [aria-label*="相片"]',
                'div[role="dialog"] [aria-label*="照片"]',
            ])
            if attach is None:
                # 弹窗节点未必是「最后一个」，退到整页按 aria-label 找
                attach = self._first_visible(page, [
                    '[aria-label*="Photo/video" i]',
                    '[aria-label*="Ảnh/Video" i]',
                    '[aria-label*="Ảnh/video" i]',
                    '[aria-label*="Thêm ảnh" i]',
                    '[aria-label*="相片/影片"]',
                    '[aria-label*="照片/影片"]',
                    '[aria-label*="相片/视频"]',
                    '[aria-label*="照片/视频"]',
                ])
            if attach is None:
                # 再按按钮文字找（英文/繁体/越南语）
                for role in ("button", "link"):
                    try:
                        cand = page.get_by_role(
                            role,
                            name=re.compile(
                                r"Photo/Video|Ảnh/Video|Thêm ảnh|Add Photos?|照片/影片|相片/影片|"
                                r"相片/视频|照片/视频",
                                re.I,
                            ),
                        )
                        for i in range(min(cand.count(), 12)):
                            item = cand.nth(i)
                            if item.is_visible():
                                attach = item
                                break
                    except Exception:
                        pass
                    if attach is not None:
                        break
            if attach is None:
                # 新版发帖框可能没有 aria-label，直接找隐藏的文件输入上传
                try:
                    file_inputs = page.locator('div[role="dialog"] input[type="file"]')
                    has_input = file_inputs.count() > 0
                except Exception:
                    has_input = False
                if not has_input:
                    try:
                        has_input = page.locator('input[type="file"]').count() > 0
                    except Exception:
                        has_input = False
                if has_input:
                    self.log("[FB] 未找到照片/视频按钮，改用文件输入直接上传")
                else:
                    sample = ""
                    try:
                        sample = re.sub(
                            r"\s+", " ", page.locator('div[role="dialog"]').last.inner_text()
                        )[:160]
                    except Exception:
                        sample = ""
                    html = ""
                    try:
                        html = page.locator('div[role="dialog"]').last.inner_html()[:300]
                    except Exception:
                        html = ""
                    labels = ""
                    try:
                        labels = page.evaluate(
                            "() => Array.from(document.querySelectorAll('[aria-label]'))"
                            ".map(e => e.getAttribute('aria-label'))"
                            ".filter(t => /photo|video|ảnh|照片|影片|相片/i.test(t))"
                            ".slice(0, 10).join(' | ')"
                        )
                    except Exception:
                        labels = ""
                    self.log(
                        f"[FB] 发帖框诊断：弹窗 {page.locator('div[role=\"dialog\"]').count()} 个 · "
                        f"文件输入 0 个 · 文案：{sample or '（空）'} · 相关按钮：{labels or '（无）'} · "
                        f"HTML：{html}"
                    )
                    raise RuntimeError(
                        "未找到照片/视频按钮（发帖框里也没有文件输入，可能弹窗没打开或被限制）"
                    )
            self._attach_video(page, attach, video)
            self.log("[FB] 视频上传中，等待上传完成…")
            for _ in range(30):
                page.wait_for_timeout(2000)
                try:
                    body = page.locator('div[role="dialog"]').last.inner_text()[:4000]
                except Exception:
                    body = ""
                if not any(w in body for w in ("上傳中", "上传中", "Uploading", "處理中", "处理中")):
                    break

        # 带视频发帖是两步：第一步「下一頁」，第二步才是「發佈」
        final_labels = ("Post", "發佈", "發布", "发布", "貼文", "發佈貼文",
                        "发布帖子", "Publish", "立即發佈", "立即发布")
        next_labels = ("下一頁", "下一页", "下一步", "Next", "繼續", "继续", "Continue")
        published = False
        for _ in range(4):
            post_btn = self._find_post_button(page, final_labels)
            is_final = post_btn is not None
            if post_btn is None:
                post_btn = self._find_post_button(page, next_labels)
            if post_btn is None:
                raise RuntimeError("未找到发帖按钮（Post / 發佈 / 下一頁）")
            try:
                btn_text = (post_btn.inner_text() or "").strip().replace("\n", " ")[:20]
                self.log(f"[FB] 点击按钮：{btn_text}")
            except Exception:
                pass
            for _ in range(60):
                if self._is_enabled(post_btn):
                    break
                page.wait_for_timeout(1000)
            if not is_final:
                self.log("[FB] 进入下一步，继续查找「發佈」按钮…")
            self._fb_assert_publish_page(page)
            post_btn.click(timeout=20000)
            page.wait_for_timeout(2500)
            if is_final:
                published = True
                break
        if not published:
            raise RuntimeError("多次点击「下一頁」后仍未出现「發佈」按钮")
        # 点击发佈后，Facebook 常弹「直接與用戶對話/新增按鈕」推广框，
        # 不关掉它帖子不会真正落地，必须点「稍後再說」。
        self._dismiss_publish_promo(page)
        try:
            post_btn.wait_for(state="hidden", timeout=120000)
        except Exception:
            raise RuntimeError("发布框未关闭，可能被验证码/风控拦截，请人工检查")
        self._dismiss_publish_promo(page)
        page.wait_for_timeout(2000)

    @staticmethod
    def _dismiss_publish_promo(page) -> None:
        for _ in range(3):
            clicked = False
            for label in ("稍後再說", "稍后再说", "Not now", "稍後", "以后再说"):
                try:
                    btn = page.get_by_role(
                        "button", name=re.compile(rf"^\s*{label}\s*$")
                    )
                    for i in range(btn.count() - 1, -1, -1):
                        item = btn.nth(i)
                        if item.is_visible():
                            item.click(timeout=4000)
                            clicked = True
                            break
                except Exception:
                    continue
                if clicked:
                    break
            if not clicked:
                return
            page.wait_for_timeout(1500)

    # ---------- 自动选剧
    def _refresh_auto_select_label(self) -> None:
        if not hasattr(self, "auto_progress_var"):
            return
        state = _load_auto_select_state()
        try:
            quota = int(self.cfg.get("auto_select_daily") or 10)
        except Exception:
            quota = 10
        try:
            cps = float(self.cfg.get("auto_select_cps_min") or 50)
        except Exception:
            cps = 50.0
        excl = str(self.cfg.get("auto_select_exclude") or "").strip() or "无"
        dynamic = bool(self.cfg.get("auto_select_dynamic", True))
        mode_text = "动态配额（按主页未来7天计划需求）" if dynamic else f"{len(state['daily_ids'])}/{quota} 部"
        lang_text = "按主页语言强制匹配" if dynamic else "语言不限"
        self.auto_progress_var.set(
            f"今日已自动选剧 {len(state['daily_ids'])} 部 · {mode_text} · CPS≥{cps:g}% · "
            f"排除剧场：{excl} · {lang_text}"
        )

    def _refresh_hitlist_label(self) -> None:
        if not hasattr(self, "hitlist_status_var"):
            return
        if self._hitlist_running:
            if self._hitlist_login_waiting:
                text = "爆款参考：等待企业微信登录（浏览器窗口）…"
            else:
                text = "爆款参考：正在采集…"
        else:
            snap = {}
            rows = []
            try:
                if HITLIST_CACHE_PATH.is_file():
                    cached = json.loads(HITLIST_CACHE_PATH.read_text(encoding="utf-8"))
                    snap = cached.get("snapshot") or {}
                    rows = cached.get("rows") or []
            except Exception:
                pass
            if snap:
                text = f"爆款参考：最近同步 {snap.get('fetched_at') or '-'} · {len(rows)} 部"
            elif self._hitlist_last_sync:
                text = "爆款参考：已同步"
            else:
                text = "爆款参考：尚未同步（首次请点『登录并同步』）"
            if self._hitlist_last_result == "sync_error":
                text += " · 最近同步失败"
        try:
            self.hitlist_status_var.set(text)
        except Exception:
            pass

    def _hitlist_loop(self) -> None:
        time.sleep(8)
        last_try = 0.0
        while True:
            try:
                interval_min = max(5, int(float(self.cfg.get("hitlist_interval_min") or 30)))
                if (
                    bool(self.cfg.get("auto_hitlist_enabled", False))
                    and time.time() - last_try >= interval_min * 60
                ):
                    last_try = time.time()
                    self.ui(lambda: self._start_hitlist_sync(False))
            except Exception as exc:
                self.log(f"[爆款参考] 调度异常：{exc}")
            time.sleep(15)

    def _start_hitlist_sync(self, interactive: bool = False, force_headed: bool = False) -> None:
        if self.role != "pull":
            return
        if self._hitlist_running:
            self.log("[爆款参考] 正在同步中，请稍候")
            return
        self._hitlist_running = True
        self._hitlist_login_waiting = False
        self._refresh_hitlist_label()
        threading.Thread(
            target=self._hitlist_sync_worker,
            args=(interactive, force_headed),
            daemon=True,
        ).start()

    def _hitlist_sync_worker(self, interactive: bool = False, force_headed: bool = False) -> None:
        hc = _load_hitlist_collector()

        cfg = load_config()
        base_url = str(cfg.get("base_url") or DEFAULT_BASE).rstrip("/")
        url = str(cfg.get("hitlist_url") or hc.DEFAULT_HITLIST_URL).strip()
        token = ""
        ok = False
        try:
            token = self._client_token()
            result = None
            if force_headed:
                from playwright.sync_api import sync_playwright

                if not ensure_chromium(self.log):
                    raise RuntimeError("Playwright Chromium 未就绪，请先点『修复浏览器』")
                with sync_playwright() as p:
                    self._hitlist_login_waiting = True
                    self.ui(self._refresh_hitlist_label)
                    try:
                        result = hc._launch_collect(
                            p, url, headless=False, interactive=True, debug=False
                        )
                    finally:
                        self._hitlist_login_waiting = False
                        self.ui(self._refresh_hitlist_label)
            else:
                try:
                    result = hc.collect_once(interactive=interactive, debug=False, url=url)
                except Exception as exc:
                    msg = str(exc)
                    login_issue = "登录" in msg or "login" in msg.lower()
                    if interactive or not login_issue:
                        raise
                    # 自动模式登录失效：不阻塞选剧，后台弹出浏览器等待重新登录（最多 6 小时弹一次）
                    if time.time() - self._hitlist_login_prompt_at < 6 * 3600:
                        raise RuntimeError("企业微信登录已失效，请点『登录并同步』重新登录") from exc
                    self._hitlist_login_prompt_at = time.time()
                    self._hitlist_login_waiting = True
                    self.ui(self._refresh_hitlist_label)
                    self.log(
                        "[爆款参考] 企业微信登录失效，已打开浏览器等待重新登录；"
                        "选剧继续使用上次快照，不阻塞选剧。"
                    )
                    try:
                        result = hc.collect_once(interactive=True, debug=False, url=url)
                    finally:
                        self._hitlist_login_waiting = False
                        self.ui(self._refresh_hitlist_label)
            if not result:
                raise RuntimeError("未提取到爆款表格数据")
            rows = result.get("rows") or []
            headers = result.get("headers") or []
            payload = {
                "source": "wecom_smartsheet",
                "doc_url": url,
                "fetched_at": hc.now_text(),
                "columns": headers,
                "rows": rows,
            }
            resp = hc._post_ingest(base_url, token, payload)
            self.log(
                f"[爆款参考] 同步成功：{len(rows)} 行 × {len(headers)} 列，策略={result.get('strategy')}；"
                + (
                    "内容无变化，已刷新采集时间"
                    if resp.get("unchanged")
                    else f"快照 #{resp.get('snapshot_id') or '-'}"
                )
            )
            try:
                latest = self._api_request("GET", "/api/hitlist/latest", token=token, timeout=20)
                if isinstance(latest, dict) and latest.get("ok"):
                    HITLIST_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
                    HITLIST_CACHE_PATH.write_text(
                        json.dumps(latest, ensure_ascii=False), encoding="utf-8"
                    )
            except Exception as cache_exc:
                self.log(f"[爆款参考] 更新本地缓存失败，下次选剧会从服务端拉取：{cache_exc}")
            self._hitlist_last_sync = time.time()
            self._hitlist_last_result = "sync_ok"
            ok = True
        except Exception as exc:
            self._hitlist_last_result = "sync_error"
            self.log(f"[爆款参考] 同步失败：{exc}")
            if token:
                try:
                    hc._post_ingest(
                        base_url,
                        token,
                        {
                            "source": "wecom_smartsheet",
                            "doc_url": url,
                            "fetched_at": hc.now_text(),
                            "status": "error",
                            "error": str(exc)[:350],
                        },
                        timeout=20,
                    )
                except Exception:
                    pass
        finally:
            self._hitlist_running = False
            self._hitlist_login_waiting = False
            self.ui(self._refresh_hitlist_label)
            if ok:
                self.log("[爆款参考] 自动选剧将优先使用最新快照")

    def save_auto_select_settings(self) -> None:
        self.save_settings()
        self._refresh_auto_select_label()
        self._refresh_hitlist_label()

    def start_auto_select_manual(self) -> None:
        if self.busy:
            return
        self._run("自动选剧", lambda: self._auto_select_worker(manual=True), save=True)

    def _auto_select_trigger(self) -> None:
        if self.role != "pull" or self.busy:
            return
        if not bool(self.cfg.get("auto_select_enabled", False)):
            return
        self._run("自动选剧", lambda: self._auto_select_worker(manual=False), save=False)

    def _auto_select_loop(self) -> None:
        time.sleep(15)
        while True:
            try:
                if bool(self.cfg.get("auto_select_enabled", False)):
                    self.ui(self._auto_select_trigger)
            except Exception as exc:
                self.log(f"[自动选剧] 调度异常：{exc}")
            try:
                interval = int(float(self.cfg.get("auto_select_interval_min") or 30))
            except Exception:
                interval = 30
            time.sleep(max(5, interval) * 60)

    def _auto_select_worker(self, manual: bool = False) -> None:
        # 后台正在无登录采集爆款时最多等 20 秒，让本轮选剧优先用刚采集的快照
        if not manual:
            deadline = time.time() + 20
            while (
                self._hitlist_running
                and not self._hitlist_login_waiting
                and time.time() < deadline
            ):
                self.set_status("等待爆款参考同步…")
                time.sleep(0.5)
        cfg = load_config()
        try:
            quota = max(1, min(100, int(float(str(cfg.get("auto_select_daily") or 10)))))
        except Exception:
            quota = 10
        try:
            cps_min = max(0.0, min(100.0, float(str(cfg.get("auto_select_cps_min") or 50))))
        except Exception:
            cps_min = 50.0
        excluded = parse_excluded_theaters(str(cfg.get("auto_select_exclude") or "DramaBox,GoodShort"))
        dynamic = bool(cfg.get("auto_select_dynamic", True))
        dynamic_quotas: dict = {}
        dynamic_remaining: dict = {}
        dynamic_used: dict = {}
        if dynamic:
            try:
                plan = self._api_request(
                    "GET", "/api/agent/auto-select-plan", token=self._client_token()
                )
                rows = plan.get("languages") if isinstance(plan, dict) else None
                if isinstance(rows, list):
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        lang = _normalize_drama_language(str(row.get("language") or ""))
                        q = int(row.get("quota") or 0)
                        if lang and q > 0:
                            dynamic_quotas[lang] = dynamic_quotas.get(lang, 0) + q
                            if "remaining" in row:
                                dynamic_remaining[lang] = dynamic_remaining.get(lang, 0) + max(
                                    0, int(row.get("remaining") or 0)
                                )
                            if "used_today" in row:
                                dynamic_used[lang] = dynamic_used.get(lang, 0) + max(
                                    0, int(row.get("used_today") or 0)
                                )
                if dynamic_quotas:
                    total_posts = plan.get("total_daily_posts") if isinstance(plan, dict) else ""
                    self.log(
                        "[自动选剧] 全平台统一配额："
                        + "、".join(
                            f"{k} 今日已入库 {dynamic_used.get(k, 0)}/{v} 部（剩余 {dynamic_remaining.get(k, v)} 部）"
                            for k, v in dynamic_quotas.items()
                        )
                        + f"（按全平台活跃主页未来7天计划需求换算，当前日均需求 {total_posts} 条，3集/部）"
                    )
                else:
                    self.log("[自动选剧] 当前没有活跃主页的排期需求，本轮跳过")
                    return
            except Exception as exc:
                self.log(f"[自动选剧] 获取动态配额失败，回退本地固定部数：{exc}")
                dynamic = False
        state = _load_auto_select_state()
        # 共享剧库：已有剧不再重复选为新剧，缺少本人王牌链接的剧走「补链接」只同步链接
        shared_ids: set = set()
        missing_link_ids: list = []
        try:
            lib = self._api_request("GET", "/api/agent/shared-library", token=self._client_token())
            for item in (lib.get("episodes") or []) if isinstance(lib, dict) else []:
                if not isinstance(item, dict):
                    continue
                sid = str(item.get("external_id") or "").strip()
                if not sid:
                    continue
                shared_ids.add(sid)
                if item.get("status") == "active" and not int(item.get("has_my_link") or 0):
                    missing_link_ids.append(sid)
            self.log(
                f"[自动选剧] 共享剧库共 {len(shared_ids)} 部，其中待补我的王牌链接 {len(missing_link_ids)} 部"
            )
        except Exception as exc:
            self.log(f"[自动选剧] 读取共享剧库失败（按本地规则继续）：{exc}")
        progress_used: dict = dict(dynamic_used)
        remaining_by_lang: dict = {}
        if dynamic:
            if dynamic_remaining:
                remaining_by_lang = {
                    lang: max(0, int(dynamic_remaining.get(lang, q)))
                    for lang, q in dynamic_quotas.items()
                }
            else:
                lang_done = {
                    lang: len(state["daily_lang_ids"].get(lang, [])) for lang in dynamic_quotas
                }
                remaining_by_lang = {
                    lang: max(0, q - lang_done.get(lang, 0))
                    for lang, q in dynamic_quotas.items()
                }
                progress_used = dict(lang_done)
            done = sum(remaining_by_lang.get(lang, 0) for lang in dynamic_quotas)
            remaining = sum(remaining_by_lang.values())
            quota = sum(dynamic_quotas.values())
            progress_text = "、".join(
                f"{lang} 今日已入库 {progress_used.get(lang, 0)}/{q}"
                for lang, q in dynamic_quotas.items()
            )
        else:
            done = len(state["daily_ids"])
            remaining = quota - done
            progress_text = f"{done}/{quota}"
        self.ui(self._refresh_auto_select_label)
        if remaining <= 0:
            if missing_link_ids:
                self._sync_missing_links_batch(missing_link_ids, limit=5)
            if manual:
                self.log(f"[自动选剧] 今日全平台配额已完成（{progress_text}），明天再选。")
            return
        if not STATE_PATH.exists():
            if manual or not self._auto_login_warned:
                self.log(LOGIN_HINT)
                self._auto_login_warned = True
            return
        self._auto_login_warned = False
        self.log(
            f"[自动选剧] 开始：今日 {progress_text}，本轮最多选 {remaining} 部；"
            f"排除剧场={sorted(excluded) or '无'}，CPS≥{cps_min:g}%，"
            + ("按主页语言强制配额" if dynamic else "语言不限")
        )
        try:
            tasks = fetch_task_list("", 1, headed=False, log=self.log)
        except Exception as exc:
            self.log(f"[自动选剧] 拉取推广列表失败：{exc}")
            return
        if not tasks:
            self.log("[自动选剧] 推广列表为空，本轮跳过")
            return

        # 拉取爆款参考列表（失败时降级用本地缓存）
        hit_rows: list = []
        hit_snap: dict = {}
        try:
            hit_resp = self._api_request("GET", "/api/hitlist/latest", token=self._client_token())
            if not isinstance(hit_resp, dict) or not hit_resp.get("ok"):
                raise RuntimeError(str((hit_resp or {}).get("error") or "返回无效"))
            hit_rows = hit_resp.get("rows") or []
            hit_snap = hit_resp.get("snapshot") or {}
            try:
                HITLIST_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
                HITLIST_CACHE_PATH.write_text(
                    json.dumps(hit_resp, ensure_ascii=False), encoding="utf-8"
                )
            except Exception:
                pass
            if hit_snap:
                self.log(
                    f"[自动选剧] 爆款参考已同步：{hit_snap.get('fetched_at') or '-'}，共 {len(hit_rows)} 部"
                )
            else:
                self.log("[自动选剧] 爆款参考：服务端暂无快照，按原规则选剧")
        except Exception as exc:
            cached = {}
            try:
                if HITLIST_CACHE_PATH.is_file():
                    cached = json.loads(HITLIST_CACHE_PATH.read_text(encoding="utf-8"))
            except Exception:
                cached = {}
            hit_rows = cached.get("rows") or []
            hit_snap = cached.get("snapshot") or {}
            self.log(
                f"[自动选剧] 爆款参考拉取失败，改用本地缓存（{len(hit_rows)} 部）：{exc}"
            )
        hit_index = _build_hit_index(hit_rows)

        existing_ids: set = set()
        existing_keys: set = set()
        try:
            conn = local_db()
            try:
                for r in conn.execute("SELECT external_id,title,video_file FROM episodes"):
                    tid = str(r["external_id"] or "").strip()
                    vf = str(r["video_file"] or "").strip()
                    # 只有本地确实存在视频文件才算已存在；0 集坏记录允许重新拉取
                    if not tid or not vf or not (DOWNLOAD_DIR / tid / vf).is_file():
                        continue
                    existing_ids.add(tid)
                    key = _series_key(r["title"] or "")
                    if key:
                        existing_keys.add(key)
            finally:
                conn.close()
        except Exception:
            pass
        try:
            if DOWNLOAD_DIR.is_dir():
                for folder in DOWNLOAD_DIR.iterdir():
                    if (
                        folder.is_dir()
                        and (folder / "manifest.json").is_file()
                        and self._drama_has_local_video(folder.name)
                    ):
                        existing_ids.add(folder.name)
        except Exception:
            pass

        existing_ids.update(shared_ids)
        attempted = set(state.get("attempted", {}).keys())
        batch_keys: set = set()
        candidates = []
        skipped_theater = skipped_dup = skipped_cps = skipped_lang = 0
        for item in tasks:
            tid = str(item.get("id") or "").strip()
            if not tid or tid in existing_ids or tid in attempted:
                continue
            title = str(item.get("title") or item.get("alias") or "").strip()
            thread = str(item.get("thread") or "").strip()
            icon = str(item.get("icon") or "").strip()
            icon_stem = ""
            if icon:
                try:
                    icon_stem = _norm_theater_key(Path(urllib.parse.urlparse(icon).path).stem)
                except Exception:
                    icon_stem = ""
            hay = _norm_theater_key(thread) + "|" + icon_stem
            if excluded and any(ex in hay for ex in excluded):
                skipped_theater += 1
                continue
            try:
                rate = float(item.get("rate") or 0)
            except Exception:
                rate = 0.0
            if rate < cps_min:
                skipped_cps += 1
                continue
            item_lang = _normalize_drama_language(str(item.get("language") or ""), title)
            if dynamic and remaining_by_lang.get(item_lang, 0) <= 0:
                skipped_lang += 1
                continue
            skey = _series_key(title or str(item.get("alias") or ""))
            if skey and (skey in existing_keys or skey in batch_keys):
                skipped_dup += 1
                continue
            base_score = (
                rate * 100
                + float(item.get("new") or 0) * 10
                + float(item.get("popular") or 0) * 50
                + float(item.get("top_num") or 0) * 10
            )
            try:
                base_score += (int(tid) % 100000) / 1e6
            except Exception:
                pass
            hit_conf, hit_row = (0.0, None)
            if hit_rows:
                hit_conf, hit_row = _match_hit_row(
                    title, str(item.get("alias") or ""), hit_index
                )
            if hit_row is not None:
                hp = _hit_priority(hit_row, hit_conf, hit_index["max_hot"], len(hit_rows))
                # 命中爆款的剧整体优先，命中内部按置信度/排名/热度排序
                score = 1_000_000 + hp * 1000 + min(base_score, 999) * 0.05
            else:
                score = base_score
            if skey:
                batch_keys.add(skey)
            candidates.append((score, item, thread, rate, title, hit_conf, hit_row, item_lang))

        self.log(
            f"[自动选剧] 列表 {len(tasks)} 条，排除剧场 {skipped_theater} 条、"
            f"低于 CPS {skipped_cps} 条、语言配额已满 {skipped_lang} 条、重复 {skipped_dup} 条，"
            f"候选 {len(candidates)} 部"
        )
        if not candidates:
            if missing_link_ids:
                self._sync_missing_links_batch(missing_link_ids, limit=5)
            self.log("[自动选剧] 没有符合当前语言配额且满足条件的候选剧")
            return
        candidates.sort(key=lambda x: x[0], reverse=True)
        if dynamic:
            picked = []
            lang_budget = dict(remaining_by_lang)
            for cand in candidates:
                lang = cand[7]
                if lang_budget.get(lang, 0) <= 0:
                    continue
                picked.append(cand)
                lang_budget[lang] -= 1
                if len(picked) >= remaining:
                    break
            missing = sum(v for v in lang_budget.values() if v > 0)
            if missing > 0:
                self.log(
                    f"[自动选剧] 语言配额尚有 {missing} 部缺口："
                    + "、".join(f"{k} 缺 {v} 部" for k, v in lang_budget.items() if v > 0)
                )
        else:
            picked = candidates[:remaining]
        self.log(f"[自动选剧] 本轮计划选 {len(picked)} 部")
        hit_candidates = sum(1 for c in candidates if c[6] is not None)
        if hit_rows:
            self.log(f"[自动选剧] 爆款参考匹配到候选 {hit_candidates} 部，优先选取")
        for idx, (score, item, theater, rate, title, hit_conf, hit_row, pick_lang) in enumerate(picked, 1):
            tid = str(item.get("id") or "")
            self.set_status(f"自动选剧 {idx}/{len(picked)}：{title[:16]}")
            if hit_row is not None:
                hit_note = (
                    f"爆款=是（{hit_row.get('title') or '-'} 置信={hit_conf:.2f} "
                    f"排名={hit_row.get('rank_no') or '-'} 热度={hit_row.get('hot') or '-'}）"
                )
            else:
                hit_note = "爆款=否"
            self.log(
                f"[自动选剧] {idx}/{len(picked)} 选中 #{tid}《{title}》"
                f"剧场={theater or '-'} 语言={pick_lang or '-'} "
                f"分成={rate:g}% 分数={score:.1f} {hit_note}"
            )
            try:
                try:
                    claim = self._api_request(
                        "POST", "/api/agent/auto-select-claim",
                        payload={"drama_id": tid, "language": pick_lang},
                        token=self._client_token(),
                    )
                    if isinstance(claim, dict) and not claim.get("ok"):
                        reason = str(claim.get("reason") or "")
                        note = "共享库已存在" if reason == "exists" else "其他选剧端已认领"
                        self.log(f"[自动选剧] #{tid} 跳过：{note}")
                        continue
                except Exception as claim_exc:
                    self.log(f"[自动选剧] #{tid} 认领接口异常，继续拉取：{claim_exc}")
                self._pull_one(tid, False, theater=theater, fallback_title=title)
                self._register_local_episode(tid)
            except Exception as exc:
                msg = str(exc)
                # 下载链接过期/全部下载失败属于临时问题，约 6 小时后自动重试；其余失败 2 天后重试
                if "下载失败" in msg or "403" in msg or "链接" in msg:
                    state["attempted"][tid] = time.time() - 2 * 86400 + 6 * 3600
                else:
                    state["attempted"][tid] = time.time()
                _save_auto_select_state(state)
                self.log(f"[自动选剧] #{tid} 拉取失败：{msg}")
                if "登录" in msg or "401" in msg:
                    self.log("[自动选剧] 上游登录态失效，已停止本轮；请点【登录王牌智媒】重新登录")
                    break
                continue
            if tid not in state["daily_ids"]:
                state["daily_ids"].append(tid)
            if pick_lang:
                lang_ids = state["daily_lang_ids"].setdefault(pick_lang, [])
                if tid not in lang_ids:
                    lang_ids.append(tid)
                progress_used[pick_lang] = progress_used.get(pick_lang, 0) + 1
            _save_auto_select_state(state)
            self.ui(self._refresh_auto_select_label)
            self.set_status(f"自动上传 {tid}")
            try:
                uploaded = self._upload_one_episode(tid)
                if not uploaded:
                    self.log(f"[自动选剧] #{tid} 已拉取，但上传未全部成功，请到「上传状态」查看")
            except Exception as exc:
                self.log(f"[自动选剧] #{tid} 上传异常：{exc}")
        if dynamic:
            done_text = "、".join(
                f"{lang} {progress_used.get(lang, 0)}/{q}"
                for lang, q in dynamic_quotas.items()
            )
            self.log(f"[自动选剧] 本轮结束：全平台今日各语言入库 {done_text}")
            if missing_link_ids:
                self._sync_missing_links_batch(missing_link_ids, limit=5)
        else:
            self.log(f"[自动选剧] 本轮结束：今日已自动选 {len(state['daily_ids'])}/{quota} 部")
        self.ui(self.refresh_all)
        self.ui(self._refresh_auto_select_label)

    # ---------- 拉取
    def start_pull(self) -> None:
        ids = self.drama_ids()
        if not ids:
            messagebox.showwarning("缺少剧 ID", "请先填写至少一个剧 ID。")
            return
        headed = self.headed_var.get()

        def task():
            if not STATE_PATH.exists():
                self.log(LOGIN_HINT)
                return
            for i, drama in enumerate(ids, 1):
                self.set_status(f"拉取 {drama}（{i}/{len(ids)}）")
                try:
                    shared = self._shared_episode_status(drama)
                    if shared.get("found") and shared.get("has_videos"):
                        self.log(f"[{drama}] 共享库已有该剧，仅同步我的王牌推广链接（不重复下载视频）")
                        self._pull_one(drama, headed, links_only=True)
                        self._sync_my_links_from_manifest(drama)
                        continue
                    self._pull_one(drama, headed)
                    self._register_local_episode(drama)
                    self._upload_one_episode(drama)
                except Exception as exc:
                    self.log(f"[{drama}] 失败：{exc}")
            self.ui(self.refresh_all)

        self._run("拉取素材", task)

    def _register_local_episode(self, drama: str) -> dict:
        if not self._drama_has_local_video(drama):
            self.log(f"[{drama}] 跳过入库：本地没有视频文件")
            return {"id": 0, "action": "skipped", "videos": []}
        folder = DOWNLOAD_DIR / drama
        manifest = folder / "manifest.json"
        data = {}
        if manifest.is_file():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        promos = data.get("promo_links") or []
        meta = {
            "title": (data.get("title") or "").strip(),
            "upstream": (data.get("upstream") or "").strip(),
            "language": (data.get("language") or "").strip(),
            "share": data.get("rate"),
            "promo": promos[0] if promos else "",
            "app": promos[1] if len(promos) > 1 else "",
            "copy": (data.get("promo_copy") or "").strip(),
        }
        res = upsert_episode_local(drama, meta)
        action = "已入库" if res["action"] == "created" else "已更新"
        self.log(f"[{drama}] 素材{action}：{meta['title'] or drama}（{len(res['videos'])} 集视频）")
        if not meta["promo"]:
            self.log(f"[{drama}] 提示：未识别到官方推广链接，帖子将不带链接。")
        return res

    def _shared_episode_status(self, drama: str) -> dict:
        """查询共享剧库是否已有该剧（以及是否已有视频）。"""
        try:
            q = urllib.parse.urlencode({"drama": drama})
            data = self._api_request("GET", "/api/agent/shared-library?" + q, token=self._client_token())
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _sync_my_links_from_manifest(self, drama: str) -> bool:
        """把本地 manifest 中属于当前王牌账号的推广链接同步到服务端共享库映射。"""
        folder = DOWNLOAD_DIR / drama
        manifest = folder / "manifest.json"
        data = {}
        if manifest.is_file():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        promos = [str(x).strip() for x in (data.get("promo_links") or []) if str(x).strip()]
        if not promos:
            self.log(f"[{drama}] 未读取到我的王牌推广链接，无法同步")
            return False
        payload = {
            "drama": drama,
            "title": str(data.get("title") or "").strip(),
            "upstream": str(data.get("upstream") or "").strip(),
            "language": str(data.get("language") or "").strip(),
            "share": data.get("rate"),
            "promo": promos[0],
            "app": promos[1] if len(promos) > 1 else "",
            "copy": str(data.get("promo_copy") or "").strip(),
        }
        try:
            res = self._api_request(
                "POST", "/api/episodes/sync", payload=payload, token=self._client_token()
            )
            if not isinstance(res, dict) or res.get("error"):
                raise RuntimeError(str((res or {}).get("error") or "返回无效"))
            self.log(f"[{drama}] 我的王牌推广链接已同步（共享库不重复下载视频）")
            return True
        except Exception as exc:
            self.log(f"[{drama}] 同步我的王牌链接失败：{exc}")
            return False

    def start_sync_my_links(self) -> None:
        if self.busy:
            return
        self._run("同步我的王牌链接", self._sync_my_links_worker, save=True)

    def _sync_my_links_worker(self) -> None:
        if not STATE_PATH.exists():
            self.log(LOGIN_HINT)
            return
        try:
            lib = self._api_request("GET", "/api/agent/shared-library", token=self._client_token())
        except Exception as exc:
            self.log(f"[同步我的链接] 读取共享剧库失败：{exc}")
            return
        missing = [
            str(item.get("external_id") or "").strip()
            for item in (lib.get("episodes") or [])
            if str(item.get("external_id") or "").strip()
            and item.get("status") == "active"
            and not int(item.get("has_my_link") or 0)
        ]
        if not missing:
            self.log("[同步我的链接] 共享库里所有在架剧都已有我的王牌链接")
            return
        self.log(
            f"[同步我的链接] 共享库待补我的王牌链接 {len(missing)} 部，"
            "开始逐部打开详情页同步（不下载视频）"
        )
        ok = 0
        for i, drama in enumerate(missing, 1):
            self.set_status(f"同步我的链接 {i}/{len(missing)}：{drama}")
            try:
                self._pull_one(drama, False, links_only=True)
                if self._sync_my_links_from_manifest(drama):
                    ok += 1
            except Exception as exc:
                self.log(f"[{drama}] 同步我的链接失败：{exc}")
        self.log(f"[同步我的链接] 完成：成功 {ok}/{len(missing)} 部")
        self.ui(self.refresh_all)

    def _sync_missing_links_batch(self, ids: list, limit: int = 5) -> None:
        todo = [str(x) for x in ids[:limit] if str(x).strip()]
        if not todo:
            return
        self.log(f"[自动选剧] 共享库待补我的王牌链接 {len(ids)} 部，本轮先同步 {len(todo)} 部")
        for i, drama in enumerate(todo, 1):
            self.set_status(f"补我的链接 {i}/{len(todo)}：{drama}")
            try:
                self._pull_one(drama, False, links_only=True)
                self._sync_my_links_from_manifest(drama)
            except Exception as exc:
                self.log(f"[{drama}] 补我的链接失败：{exc}")

    @staticmethod
    def _upstream_ticket(page) -> str:
        """从页面 localStorage 读取登录 ticket（接口用 ticket 请求头鉴权）。"""
        try:
            raw = page.evaluate("() => localStorage.getItem('login-info-storage')")
            if raw:
                data = json.loads(raw)
                return (data.get("state", {}).get("loginInfo", {}) or {}).get("ticket", "") or ""
        except Exception:
            pass
        return ""

    def _upstream_login_error(self, context, page, drama: str, referer: str) -> str:
        """用 ticket 请求头检测上游登录是否失效。"""
        ticket = self._upstream_ticket(page)
        if not ticket:
            return "未检测到上游登录信息，请重新点【1. 登录王牌智媒】登录并保存登录态"
        try:
            resp = context.request.get(
                f"https://api.yd126.com/merchant/abroad/task_detail?task_id={drama}",
                headers={
                    "ticket": ticket,
                    "Referer": "https://haiwai.yd126.com/",
                    "Accept": "application/json",
                },
                timeout=30000,
            )
            body = resp.text()
            if '"code":401' in body or "登录已失效" in body:
                return "上游登录已失效，请重新点【1. 登录王牌智媒】登录并保存登录态后重试"
        except Exception:
            pass
        return ""

    @staticmethod
    def _select_promo_platform(page) -> str:
        """选中第1集并切换推广平台，等待推广链接渲染；返回成功点击的平台名。"""
        for label in ("第1集", "第 1 集"):
            if _click_visible_text(page, label):
                page.wait_for_timeout(1200)
                break
        for label in ("Facebook", "TikTok", "Instagram"):
            try:
                page.get_by_text(label, exact=True).first.wait_for(state="visible", timeout=8000)
            except Exception:
                continue
            if not _click_visible_text(page, label):
                continue
            for _ in range(8):
                page.wait_for_timeout(1000)
                try:
                    if "ab_short" in page.content():
                        return label
                except Exception:
                    pass
        return ""

    def _pull_one(self, drama: str, headed: bool, theater: str = "",
                  fallback_title: str = "", links_only: bool = False) -> None:
        from playwright.sync_api import sync_playwright

        folder = DOWNLOAD_DIR / drama
        folder.mkdir(parents=True, exist_ok=True)
        url = DETAIL_URL.format(id=drama)
        collected, seen = [], set()
        promo_copy = ""

        def add(u: str) -> None:
            if not u or u.startswith(("data:", "blob:")):
                return
            if u.startswith("//"):
                u = "https:" + u
            elif u.startswith("/"):
                u = "https://haiwai.yd126.com" + u
            key = u.split("?")[0]
            if key in seen:
                return
            seen.add(key)
            if key.lower().endswith(VIDEO_EXT):
                return  # 视频按分集单独下载，避免重复
            if is_candidate(u):
                collected.append(u)

        self.log(f"[{drama}] 打开剧集页：{url}")
        if not self._ensure_chromium_ui():
            return
        with sync_playwright() as p:
            browser = launch_chromium(p, headless=not headed, log=self.log)
            context = browser.new_context(storage_state=str(STATE_PATH), user_agent=UA)
            context.add_init_script(CHAPTER_HOOK_JS)
            page = context.new_page()
            page.on("response", lambda r: add(r.url))
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2000)
            for _ in range(6):
                page.mouse.wheel(0, 1400)
                page.wait_for_timeout(500)

            if "login" in page.url or "passport" in page.url:
                browser.close()
                raise RuntimeError("登录态已失效，请重新点【登录王牌智媒】")

            err = self._upstream_login_error(context, page, drama, url)
            if err:
                browser.close()
                raise RuntimeError(err)

            # 页面数据是异步加载的，轮询等待分集数据出现（最多 45 秒）
            for _ in range(45):
                try:
                    if page.evaluate("() => (window.__chapters || []).length > 0"):
                        break
                except Exception:
                    pass
                page.wait_for_timeout(1000)
            page.wait_for_timeout(500)

            # 推广链接需要先选择剧集和平台（默认不渲染）
            platform = self._select_promo_platform(page)
            if platform:
                self.log(f"[{drama}] 已选择推广平台：{platform}")
            else:
                self.log(f"[{drama}] 未能切换到推广平台，尝试直接读取页面链接")

            dom = page.eval_on_selector_all(
                "video, video source, img",
                "els => els.map(e => e.currentSrc || e.src || e.getAttribute('src') || '').filter(Boolean)",
            )
            for u in dom:
                add(u)
            html = page.content()
            for u in media_urls_from_text(html):
                add(u)

            info = {}
            try:
                info = page.evaluate(
                    """() => {
                      const d = window.__detail || {};
                      return {title: d.title || '', cover: d.cover || '',
                              thread: d.thread_name || '', language: d.language || '',
                              rate: d.cps_subsidy_radio};
                    }"""
                ) or {}
            except Exception:
                info = {}

            title = (info.get("title") or "").strip()
            if not title:
                try:
                    title = page.evaluate(
                        """() => {
                          const og = document.querySelector('meta[property="og:title"]');
                          const h1 = document.querySelector('h1');
                          const cls = document.querySelector('[class*="title"]');
                          return ((og && og.content) || (h1 && h1.innerText) ||
                                  (cls && cls.innerText) || document.title || '').trim();
                        }"""
                    )
                except Exception:
                    title = ""
            title = (title or "").strip()
            # 详情数据没拿到时会落到站点标题，优先用推广列表里的真实剧名兜底
            if not title or "王牌智媒" in title or "海外任务中心" in title:
                fb_title = (fallback_title or "").strip()
                if fb_title:
                    title = fb_title
                elif "王牌智媒" in title or "海外任务中心" in title:
                    title = ""
            if info.get("cover"):
                cover_url = info["cover"].strip()
            else:
                cover_url = ""
            promos = promo_urls_from_text(html)
            try:
                promo_copy = page.evaluate(PROMO_COPY_JS) or ""
            except Exception:
                promo_copy = ""
            if promo_copy:
                self.log(f"[{drama}] 已拉取官方推广文案（{len(promo_copy)} 字）")

            if links_only:
                # 共享库已有该剧：只抓当前登录王牌账号自己的推广链接，不重复下载视频/封面
                meta = {
                    "drama_id": drama,
                    "page_url": url,
                    "title": title,
                    "upstream": info.get("thread") or theater or "",
                    "theater": info.get("thread") or theater or "",
                    "language": info.get("language") or "",
                    "rate": info.get("rate"),
                    "promo_links": promos,
                    "promo_copy": promo_copy,
                    "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "links_only": True,
                    "episodes": [],
                    "files": [],
                    "failed": [],
                }
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "manifest.json").write_text(
                    json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                if promos:
                    self.log(f"[{drama}] 仅同步链接：已识别到我的王牌推广链接 {promos[0]}")
                else:
                    self.log(f"[{drama}] 仅同步链接：未识别到我的王牌推广链接")
                return

            def read_episodes_from_page() -> list[tuple[int, str]]:
                chapters = []
                try:
                    chapters = page.evaluate("() => window.__chapters || []")
                except Exception:
                    chapters = []
                out: list[tuple[int, str]] = []
                for chapter in sorted(chapters or [], key=lambda c: c.get("chapter_sort") or 0):
                    try:
                        sort = int(chapter.get("chapter_sort") or 0)
                    except (TypeError, ValueError):
                        continue
                    media_url = (chapter.get("chapter_material") or "").strip()
                    if sort in EPISODES and media_url:
                        out.append((sort, media_url))
                return out

            episodes = read_episodes_from_page()

            try:
                page.screenshot(path=str(folder / "page_preview.png"))
            except Exception:
                pass
            cookie_header = "; ".join(f"{c['name']}={c['value']}" for c in context.cookies())

            files, failed = [], []
            if not episodes:
                browser.close()
                raise RuntimeError("没有取到分集视频：登录可能已失效，或该剧暂无素材")

            def fetch_episode(sort: int, media_url: str):
                if media_url.lower().split("?")[0].endswith(".m3u8"):
                    return self._hls_download(media_url, folder, url, cookie_header, name=f"ep{sort:02d}.mp4")
                return self._download(context, media_url, folder, url, name=f"ep{sort:02d}.mp4")

            for sort, media_url in episodes:
                label = f"第{sort}集"
                self.set_status(f"{drama} {label} 下载")
                if _auth_key_expired(media_url):
                    self.log(f"[{drama}] {label} 链接签名已过期（auth_key），稍后刷新详情页重试")
                else:
                    self.log(f"[{drama}] 下载{label}：{media_url[:110]}")
                got, err = fetch_episode(sort, media_url)
                if got:
                    files.append({"name": got[0], "bytes": got[1], "url": media_url,
                                  "kind": "episode", "sort": sort})
                    self.log(f"[{drama}] {label} 完成：{human_size(got[1])}")
                else:
                    failed.append({"url": media_url, "error": err, "kind": "episode", "sort": sort})
                    self.log(f"[{drama}] {label} 失败：{err}")

            # 视频链接签名过期 / 403 时重新打开详情页刷新签名，重试失败的集数一次
            failed_eps = [f for f in failed if f.get("kind") == "episode"]
            need_refresh = any(
                "403" in str(f.get("error") or "") or _auth_key_expired(str(f.get("url") or ""))
                for f in failed_eps
            )
            if failed_eps and need_refresh:
                self.log(f"[{drama}] 视频链接失效，重新打开详情页刷新签名后重试 {len(failed_eps)} 集…")
                try:
                    retry_url = url + ("&" if "?" in url else "?") + "_refresh=" + str(int(time.time()))
                    page.goto(retry_url, wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_timeout(1500)
                    for _ in range(25):
                        try:
                            if page.evaluate("() => (window.__chapters || []).length > 0"):
                                break
                        except Exception:
                            pass
                        page.wait_for_timeout(1000)
                    fresh = dict(read_episodes_from_page())
                    for old in list(failed_eps):
                        sort = int(old.get("sort") or 0)
                        new_url = fresh.get(sort) or ""
                        if not new_url:
                            continue
                        label = f"第{sort}集"
                        self.set_status(f"{drama} {label} 重试")
                        self.log(f"[{drama}] 重试{label}：{new_url[:110]}")
                        got, err = fetch_episode(sort, new_url)
                        if got:
                            files.append({"name": got[0], "bytes": got[1], "url": new_url,
                                          "kind": "episode", "sort": sort})
                            failed[:] = [
                                f for f in failed
                                if not (f.get("kind") == "episode" and int(f.get("sort") or 0) == sort)
                            ]
                            self.log(f"[{drama}] {label} 重试完成：{human_size(got[1])}")
                        else:
                            for f in failed:
                                if f.get("kind") == "episode" and int(f.get("sort") or 0) == sort:
                                    f["error"] = err
                                    f["url"] = new_url
                            self.log(f"[{drama}] {label} 重试失败：{err}")
                except Exception as exc:
                    self.log(f"[{drama}] 刷新详情页重试失败：{exc}")

            if cover_url:
                got, err = self._download(context, cover_url, folder, url, name="cover.jpg")
                if got:
                    files.append({"name": got[0], "bytes": got[1], "url": cover_url, "kind": "image"})
                    self.log(f"[{drama}] 封面完成：{human_size(got[1])}")
                else:
                    failed.append({"url": cover_url, "error": err, "kind": "image"})
                    self.log(f"[{drama}] 封面失败：{err}")
                cover_path = cover_url.split("?")[0]
                collected = [u for u in collected if u.split("?")[0] != cover_path]

            browser.close()

        episode_files = [f for f in files if f.get("kind") == "episode"]
        image_files = [f for f in files if f.get("kind") == "image"]
        if not episode_files:
            # 0 集不算成功：清理本次封面/预览与旧的 0 集坏 manifest，避免被入库或上传成 0 集剧
            old_manifest = folder / "manifest.json"
            keep_old = False
            if old_manifest.is_file():
                try:
                    old = json.loads(old_manifest.read_text(encoding="utf-8"))
                    keep_old = bool(old.get("episodes") or [])
                    if not keep_old:
                        old_manifest.unlink()
                except Exception:
                    pass
            if not keep_old:
                for name in [str(f.get("name") or "") for f in image_files] + ["cover.jpg", "page_preview.png"]:
                    if not name:
                        continue
                    try:
                        (folder / name).unlink(missing_ok=True)
                    except Exception:
                        pass
                try:
                    if folder.is_dir() and not any(folder.iterdir()):
                        folder.rmdir()
                except Exception:
                    pass
            reasons: list[str] = []
            for f in failed:
                if f.get("kind") != "episode":
                    continue
                err = str(f.get("error") or "").strip()
                if err and err not in reasons:
                    reasons.append(err)
            detail = "、".join(reasons[:3]) or "未知原因"
            if "403" in detail:
                detail += "（视频链接签名可能已过期）"
            raise RuntimeError(f"视频全部下载失败（0/{len(episodes)} 集成功）：{detail}")
        meta = {
            "drama_id": drama,
            "page_url": url,
            "title": title,
            "upstream": info.get("thread") or theater or "",
            "theater": info.get("thread") or theater or "",
            "language": info.get("language") or "",
            "rate": info.get("rate"),
            "promo_links": promos,
            "promo_copy": promo_copy,
            "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "episodes": episode_files,
            "files": files,
            "failed": failed,
        }
        (folder / "manifest.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

        self.log(f"[{drama}] 完成：{len(episode_files)}/{len(EPISODES)} 集视频 + "
                 f"{len(image_files)} 张图片，{len(failed)} 个失败 → {folder}")
        if title:
            self.log(f"[{drama}] 标题：{title}")
        if promos:
            self.log(f"[{drama}] 识别到推广链接：{promos[0]}")
        else:
            self.log(f"[{drama}] 未识别到推广链接，帖子将不带链接。")
        if len(episode_files) < len(EPISODES):
            self.log(f"[{drama}] 注意：只拿到 {len(episode_files)} 集，检查剧是否不足 3 集或登录态是否失效。")

    def _download(self, context, url: str, folder: Path, referer: str, name: str | None = None):
        try:
            resp = context.request.get(url, timeout=90000, headers={"Referer": referer, "User-Agent": UA})
            if not resp.ok:
                return None, f"HTTP {resp.status}"
            body = resp.body()
            if not body:
                return None, "空响应"
            ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
            filename = safe_name(url, f"media_{int(time.time())}")
            if name:
                filename = name
            elif filename.lower().endswith(".bin") and ctype in CT_EXT:
                filename = filename[:-4] + CT_EXT[ctype]
            if not name and (ctype.startswith("image/") or filename.lower().endswith(IMAGE_EXT)) \
                    and len(body) < MIN_IMAGE_BYTES:
                return None, "疑似图标/埋点，已跳过"
            target = folder / filename if name else unique_path(folder, filename)
            target.write_bytes(body)
            return (target.name, len(body)), None
        except Exception as exc:
            return None, str(exc)

    def _hls_download(self, url: str, folder: Path, referer: str, cookie_header: str,
                      name: str | None = None):
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            return None, "发现 m3u8，但未安装 ffmpeg"
        if name:
            target = folder / name
        else:
            stem = os.path.splitext(safe_name(url, "video"))[0]
            target = unique_path(folder, stem + ".mp4")
        headers = f"Referer: {referer}\r\nUser-Agent: {UA}\r\n"
        if cookie_header:
            headers += f"Cookie: {cookie_header}\r\n"
        cmd = [ffmpeg, "-y", "-headers", headers, "-i", url, "-c", "copy", str(target)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            last = proc.stderr.strip().splitlines()[-1] if proc.stderr else "unknown"
            return None, f"ffmpeg 失败：{last}"
        return (target.name, target.stat().st_size), None


def _apply_update_and_exit(target: str, pid: int) -> None:
    """新版 exe 以 --apply-update 启动：等旧进程退出后覆盖目标 exe 并重新启动，全程无 cmd 窗口。"""
    target_path = Path(target)
    log_path = target_path.with_name(f"update-{target_path.stem}.log")

    def log(text: str) -> None:
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(f"[{now_text()}] {text}\n")
        except Exception:
            pass

    log(f"开始升级：旧进程 {pid}，新程序 {sys.executable}")
    # 1) 等旧进程退出（最多 60 秒），超时则强制结束，避免升级卡住
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x00100001, False, int(pid)) if int(pid) > 0 else 0
        if handle:
            try:
                waited = kernel32.WaitForSingleObject(handle, 60000)
                if waited != 0:
                    log("旧进程 60 秒未退出，强制结束")
                    kernel32.TerminateProcess(handle, 1)
                    kernel32.WaitForSingleObject(handle, 5000)
            finally:
                kernel32.CloseHandle(handle)
    except Exception as exc:
        log(f"等待旧进程异常：{exc}")
    # 2) 用新文件覆盖目标 exe（旧进程已退出，不会再被占用）
    copied = False
    for i in range(30):
        try:
            shutil.copyfile(sys.executable, target_path)
            copied = True
            log(f"覆盖成功（第 {i + 1} 次尝试）")
            break
        except Exception as exc:
            if i == 0:
                log(f"覆盖失败，稍后重试：{exc}")
            time.sleep(1)
    if not copied:
        log("覆盖失败，保留旧版本")
    # 3) 启动新版本
    try:
        subprocess.Popen([str(target_path)], cwd=str(target_path.parent), close_fds=True)
        log("已启动新版本" + ("" if copied else "（旧版）"))
    except Exception as exc:
        log(f"启动失败：{exc}")


def _cleanup_update_leftovers() -> None:
    """启动时清理上次升级残留的 *.new.exe（不影响当前运行的 exe）。"""
    try:
        if not getattr(sys, "frozen", False):
            return
        me = Path(sys.executable).resolve()
        for item in me.parent.glob("*.new.exe"):
            if item.resolve() != me:
                try:
                    item.unlink()
                except OSError:
                    pass
    except Exception:
        pass


def main(role: str = "publish") -> None:
    if "--apply-update" in sys.argv:
        idx = sys.argv.index("--apply-update")
        try:
            target = sys.argv[idx + 1]
            pid = int(sys.argv[idx + 2])
        except Exception:
            return
        _apply_update_and_exit(target, pid)
        return
    if role not in ROLE_LABELS:
        role = "publish"
    _cleanup_update_leftovers()
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    root = tk.Tk()
    App(root, role)
    root.mainloop()


if __name__ == "__main__":
    main(os.environ.get("WANGPAI_ROLE", "publish"))
