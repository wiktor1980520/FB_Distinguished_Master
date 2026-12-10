#!/usr/bin/env python3
"""王牌智媒海外短剧分发 MVP
零依赖：Python 标准库 + SQLite + 服务端渲染。
默认 mock 发布；接入真实 Meta / IG API 只需要填环境变量并实现对应适配器。
"""
import html
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("MVP_DB", os.path.join(BASE_DIR, "data.db"))
PORT = int(os.environ.get("PORT", "8000"))
BASE_URL = os.environ.get("BASE_URL", f"http://localhost:{PORT}").rstrip("/")
TZ = ZoneInfo("Asia/Shanghai")

# ---- 收益模型参数（与 Excel 模型一致）----
SHARE_RATE = 0.576        # 分成比例（基准）
PAY_RATE = 0.03           # 点击 -> 付费转化率
ARPPU_USD = 10.0          # 每付费用户 GMV
FX = 7.1                  # 美元兑人民币
REV_PER_CLICK_CNY = PAY_RATE * ARPPU_USD * SHARE_RATE * FX

PROMO_URL = "https://abroad.yd126.com/ab_short/stardusttv/3y2Ha0ZFaB"
APP_URL = "https://abroad.yd126.com/ab_short/stardusttv/zkqqiPk9WK"

NAV = [
    ("/", "看板"),
    ("/accounts", "主页账号"),
    ("/episodes", "剧集素材"),
    ("/queue", "发布队列"),
    ("/package", "今日发布包"),
]

CSS = """
:root{--bg:#0a0e13;--panel:#111821;--panel2:#0d141c;--line:#1e2a36;--txt:#e8eef6;--muted:#8b9bb0;--gold:#e9b95c;--green:#43d9a3;--red:#ff7a7a;--blue:#6aa8ff}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(1100px 550px at 15% -10%,#16202b 0%,#0a0e13 55%) fixed;color:var(--txt);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans SC",sans-serif;font-size:14px;line-height:1.55}
a{color:inherit;text-decoration:none}
header{position:sticky;top:0;z-index:10;display:flex;align-items:center;gap:24px;padding:12px 28px;background:rgba(10,14,19,.88);backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;letter-spacing:.3px;white-space:nowrap}
.logo{width:30px;height:30px;border-radius:8px;background:linear-gradient(135deg,#e9b95c,#b97a2b);color:#1a1206;display:grid;place-items:center;font-size:12px;font-weight:800}
nav{display:flex;gap:6px;flex-wrap:wrap}
.navlink{padding:6px 12px;border-radius:999px;color:var(--muted);font-size:13px}
.navlink:hover{color:var(--txt);background:#18222e}
.navlink.active{color:#1a1206;background:var(--gold);font-weight:600}
main{max-width:1180px;margin:0 auto;padding:24px 24px 60px}
h1{font-size:22px;margin:0 0 4px}
h2{font-size:14px;margin:0 0 12px;letter-spacing:.3px}
.sub{color:var(--muted);font-size:13px;margin-bottom:18px}
.banner{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;background:linear-gradient(90deg,#2a1f0d,#141b23);border:1px solid #4a3a1c;border-radius:12px;padding:13px 18px;margin-bottom:18px}
.banner strong{color:var(--gold)}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:0 0 18px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px}
.kpi .label{color:var(--muted);font-size:12px}
.kpi .val{font-size:26px;font-weight:700;margin-top:4px;font-variant-numeric:tabular-nums}
.kpi .hint{color:var(--muted);font-size:11px;margin-top:2px}
.kpi.gold .val{color:var(--gold)}
.kpi.green .val{color:var(--green)}
.grid2{display:grid;grid-template-columns:1.55fr 1fr;gap:16px;align-items:start}
.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px;margin-bottom:16px}
.card.nopad{padding:6px 12px 8px}
table{width:100%;border-collapse:collapse}
th{text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:var(--muted);padding:8px 10px;border-bottom:1px solid var(--line);font-weight:600;white-space:nowrap}
td{padding:10px;border-bottom:1px solid #16202b;vertical-align:top}
tr:last-child td{border-bottom:none}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;border:1px solid transparent;white-space:nowrap}
.badge.facebook{background:#1877f21f;color:#8ab4ff;border-color:#1877f240}
.badge.instagram{background:#d6297620;color:#ff9ac4;border-color:#d6297640}
.badge.published{background:#43d9a31f;color:var(--green);border-color:#43d9a340}
.badge.draft{background:#e9b95c1a;color:var(--gold);border-color:#e9b95c40}
.badge.planned{background:#6aa8ff1a;color:var(--blue);border-color:#6aa8ff33}
.muted{color:var(--muted)}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;word-break:break-all}
.btn{display:inline-block;padding:7px 13px;border-radius:8px;border:1px solid var(--line);background:#18222e;color:var(--txt);cursor:pointer;font-size:13px;font-family:inherit}
.btn:hover{background:#1f2b39}
.btn.primary{background:var(--gold);color:#1a1206;border-color:var(--gold);font-weight:600}
.btn.primary:hover{filter:brightness(1.06)}
.btn.sm{padding:4px 10px;font-size:12px}
.btn:disabled{opacity:.5;cursor:not-allowed}
input,select,textarea{background:var(--panel2);border:1px solid var(--line);border-radius:8px;color:var(--txt);padding:8px 10px;font-size:13px;width:100%;font-family:inherit}
textarea{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;line-height:1.55;resize:vertical}
label{display:block;font-size:12px;color:var(--muted);margin-bottom:4px}
.formrow{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;align-items:end;margin-bottom:6px}
.formrow.wide{grid-template-columns:1.2fr 1fr 1fr .8fr}
.post{display:grid;grid-template-columns:1fr 250px;gap:18px;border-bottom:1px solid #16202b;padding:16px 0}
.post:last-child{border-bottom:none}
.post .meta{font-size:12px;color:var(--muted);margin-bottom:6px}
.post .side{font-size:12px;color:var(--muted)}
.actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.envlist{list-style:none;padding:0;margin:0}
.envlist li{display:flex;justify-content:space-between;gap:10px;padding:7px 0;border-bottom:1px solid #16202b;font-size:12px}
.envlist li:last-child{border-bottom:none}
.ok{color:var(--green)}
.miss{color:#ff9a9a}
.hr{height:1px;background:var(--line);margin:14px 0}
.tag{font-size:11px;color:var(--muted);border:1px solid var(--line);border-radius:6px;padding:1px 7px}
.tiles{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.tile{background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:12px}
.tile .k{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.5px}
.tile .v{margin-top:4px;font-size:13px;word-break:break-all}
.thumb{height:52px;border-radius:6px;border:1px solid var(--line);display:block}
footer{color:#5c6b7d;font-size:12px;text-align:center;padding:18px}
.mt0{margin-top:0}.mb0{margin-bottom:0}
@media(max-width:920px){.kpis{grid-template-columns:1fr 1fr}.grid2{grid-template-columns:1fr}.post{grid-template-columns:1fr}.formrow,.formrow.wide{grid-template-columns:1fr 1fr}.tiles{grid-template-columns:1fr}}
"""

JS = """
document.addEventListener('click', function (e) {
  var b = e.target.closest('[data-copy]');
  if (!b) return;
  var el = document.getElementById(b.getAttribute('data-copy'));
  if (!el) return;
  var text = ('value' in el && el.value !== undefined && el.value !== '') ? el.value : el.textContent;
  var done = function () {
    var old = b.getAttribute('data-label') || b.textContent;
    b.textContent = '已复制';
    setTimeout(function () { b.textContent = old; }, 1200);
  };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done, function () { el.select && el.select(); });
  } else if (el.select) { el.select(); document.execCommand('copy'); done(); }
});
"""


# ---------------------------------------------------------------- 时间与数据库
def now() -> datetime:
    return datetime.now(TZ)


def ts() -> str:
    return now().strftime("%Y-%m-%dT%H:%M:%S")


def today() -> str:
    return now().strftime("%Y-%m-%d")


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT NOT NULL,
  name TEXT NOT NULL,
  handle TEXT,
  page_url TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  note TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS episodes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  external_id TEXT,
  title TEXT NOT NULL,
  series_name TEXT,
  publisher_id TEXT,
  upstream TEXT,
  cover_file TEXT,
  video_file TEXT,
  promo_url TEXT,
  app_url TEXT,
  share_rate REAL NOT NULL DEFAULT 57.6,
  note TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS links(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code TEXT UNIQUE NOT NULL,
  target_url TEXT NOT NULL,
  kind TEXT NOT NULL,
  account_id INTEGER,
  episode_id INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plans(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  episode_id INTEGER NOT NULL,
  account_id INTEGER NOT NULL,
  platform TEXT NOT NULL,
  scheduled_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'planned',
  note TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  plan_id INTEGER UNIQUE NOT NULL,
  platform TEXT NOT NULL,
  account_id INTEGER NOT NULL,
  episode_id INTEGER NOT NULL,
  caption TEXT NOT NULL,
  link_url TEXT NOT NULL,
  video_file TEXT,
  status TEXT NOT NULL DEFAULT 'draft',
  adapter TEXT,
  external_post_id TEXT,
  published_at TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS clicks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  link_id INTEGER NOT NULL,
  ts TEXT NOT NULL,
  ip TEXT,
  ua TEXT,
  referer TEXT
);
CREATE INDEX IF NOT EXISTS idx_clicks_link ON clicks(link_id);
CREATE INDEX IF NOT EXISTS idx_clicks_ts ON clicks(ts);
"""


def init_db() -> None:
    conn = db()
    conn.executescript(SCHEMA)
    migrate(conn)
    conn.commit()
    remove_x(conn)
    seed(conn)
    conn.close()


def migrate(conn: sqlite3.Connection) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(episodes)").fetchall()}
    for name, ddl in (
        ("promo_url", "ALTER TABLE episodes ADD COLUMN promo_url TEXT"),
        ("app_url", "ALTER TABLE episodes ADD COLUMN app_url TEXT"),
        ("share_rate", "ALTER TABLE episodes ADD COLUMN share_rate REAL NOT NULL DEFAULT 57.6"),
    ):
        if name not in cols:
            conn.execute(ddl)
    conn.execute(
        "UPDATE episodes SET promo_url=? WHERE promo_url IS NULL OR promo_url=''", (PROMO_URL,)
    )
    conn.execute(
        "UPDATE episodes SET app_url=? WHERE app_url IS NULL OR app_url=''", (APP_URL,)
    )
    pcols = {r["name"] for r in conn.execute("PRAGMA table_info(posts)").fetchall()}
    if "first_comment" not in pcols:
        conn.execute("ALTER TABLE posts ADD COLUMN first_comment TEXT")
    conn.commit()


def remove_x(conn: sqlite3.Connection) -> None:
    """移除历史数据中的 X 平台账号及其短链、计划、内容与点击。"""
    ids = [r["id"] for r in conn.execute("SELECT id FROM accounts WHERE platform='x'").fetchall()]
    if not ids:
        return
    marks = ",".join("?" * len(ids))
    conn.execute(
        f"DELETE FROM clicks WHERE link_id IN (SELECT id FROM links WHERE account_id IN ({marks}))", ids
    )
    conn.execute(f"DELETE FROM posts WHERE account_id IN ({marks})", ids)
    conn.execute(f"DELETE FROM plans WHERE account_id IN ({marks})", ids)
    conn.execute(f"DELETE FROM links WHERE account_id IN ({marks})", ids)
    conn.execute(f"DELETE FROM accounts WHERE id IN ({marks})", ids)
    conn.commit()


def seed(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"] == 0:
        accounts = [
            ("facebook", "Alpha King Official", "@alphaking.official",
             "https://www.facebook.com/alphaking.official", "active", "主主页，评论区放推广链接"),
            ("instagram", "Alpha King Reels", "@alphaking.official",
             "https://www.instagram.com/alphaking.official", "active", "Reels 竖版，bio 放 APP 链接"),
        ]
        for platform, name, handle, page_url, status, note in accounts:
            conn.execute(
                "INSERT INTO accounts(platform,name,handle,page_url,status,note,created_at) VALUES(?,?,?,?,?,?,?)",
                (platform, name, handle, page_url, status, note, ts()),
            )
        conn.execute(
            "INSERT INTO episodes(external_id,title,series_name,publisher_id,upstream,cover_file,video_file,"
            "promo_url,app_url,share_rate,note,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            ("462421", "Fated to Be the Alpha King's Family", "StardustTV 海外短剧", "28512", "StardustTV",
             "FATED_ALPHA_EP01_cover_3x4.jpg", "FATED_ALPHA_EP01_9x16.mp4", PROMO_URL, APP_URL, 57.6,
             "T+1 结算 · 提现仅限王牌智媒 APP · 口令 981146386", ts()),
        )
        accts = conn.execute("SELECT id, platform FROM accounts ORDER BY id").fetchall()
        for a in accts:
            abbr = {"facebook": "fb", "instagram": "ig"}.get(a["platform"], "ot")
            conn.execute(
                "INSERT INTO links(code,target_url,kind,account_id,episode_id,created_at) VALUES(?,?,?,?,?,?)",
                (f"ak{abbr}{a['id']}p", PROMO_URL, "episode", a["id"], 1, ts()),
            )
            conn.execute(
                "INSERT INTO links(code,target_url,kind,account_id,episode_id,created_at) VALUES(?,?,?,?,?,?)",
                (f"ak{abbr}{a['id']}a", APP_URL, "app", a["id"], 1, ts()),
            )
        conn.commit()
    ensure_today_plans(conn)


def ensure_today_plans(conn: sqlite3.Connection) -> None:
    d = today()
    if conn.execute("SELECT COUNT(*) AS c FROM plans WHERE scheduled_at LIKE ?", (d + "%",)).fetchone()["c"]:
        return
    accts = conn.execute("SELECT id, platform FROM accounts WHERE status='active' ORDER BY id").fetchall()
    ep = conn.execute("SELECT id FROM episodes ORDER BY id LIMIT 1").fetchone()
    if not ep:
        return
    slots = {"facebook": "10:00", "instagram": "15:00"}
    for a in accts:
        conn.execute(
            "INSERT INTO plans(episode_id,account_id,platform,scheduled_at,status,note,created_at) VALUES(?,?,?,?,?,?,?)",
            (ep["id"], a["id"], a["platform"], f"{d} {slots.get(a['platform'],'12:00')}", "planned", "EP01 首播", ts()),
        )
    conn.commit()


# ---------------------------------------------------------------- 文案与发布
def ensure_link(conn: sqlite3.Connection, account: sqlite3.Row, episode: sqlite3.Row, kind: str) -> str:
    """按账号+剧确保短链存在（首次生成时创建），返回本地短链。"""
    row = conn.execute(
        "SELECT code FROM links WHERE account_id=? AND episode_id=? AND kind=?",
        (account["id"], episode["id"], kind),
    ).fetchone()
    if row:
        return f"{BASE_URL}/l/{row['code']}"
    target = episode["promo_url"] if kind == "episode" else episode["app_url"]
    if not target:
        return ""
    abbr = {"facebook": "fb", "instagram": "ig"}.get(account["platform"], "ot")
    suffix = "p" if kind == "episode" else "a"
    code = f"ak{abbr}{account['id']}e{episode['id']}{suffix}"
    conn.execute(
        "INSERT OR IGNORE INTO links(code,target_url,kind,account_id,episode_id,created_at) VALUES(?,?,?,?,?,?)",
        (code, target, kind, account["id"], episode["id"], ts()),
    )
    return f"{BASE_URL}/l/{code}"


def make_copy(platform: str, episode: sqlite3.Row, account: sqlite3.Row, promo: str, app_link: str) -> dict:
    title = episode["title"]
    if platform == "facebook":
        caption = (
            f"She was never supposed to survive the night the Alpha King found her.\n\n"
            f"\"{title}\" - a werewolf romance about a fated bond that should not exist, "
            f"and a family that will do anything to break it.\n\n"
            f"Episode 1 is out now. Watch free in the app - full link in the first comment.\n\n"
            f"#AlphaKing #WerewolfRomance #FatedMates #ShortDrama #StardustTV"
        )
        comment = f"Watch \"{title}\": {promo}"
        return {"caption": caption, "first_comment": comment, "link": promo, "cta": "full link in the first comment"}
    if platform == "instagram":
        caption = (
            f"One glance from the Alpha King and her whole life changed.\n\n"
            f"\"{title}\" - secrets, power, and a bond neither of them can escape. "
            f"New episodes daily.\n\n"
            f"Start watching now - link in bio.\n\n"
            f"#AlphaKing #WerewolfRomance #FatedMates #ShortDrama #StardustTV"
        )
        return {"caption": caption, "first_comment": f"App: {app_link}", "link": app_link, "cta": "link in bio"}
    caption = (
        f"\"{title}\" - Episode 1 is live. Werewolf romance, new episodes daily.\n\n"
        f"{promo}"
    )
    return {"caption": caption, "first_comment": "", "link": promo, "cta": "link in post"}


def generate_post(conn: sqlite3.Connection, plan: sqlite3.Row) -> int | None:
    if conn.execute("SELECT id FROM posts WHERE plan_id=?", (plan["id"],)).fetchone():
        return None
    episode = conn.execute("SELECT * FROM episodes WHERE id=?", (plan["episode_id"],)).fetchone()
    account = conn.execute("SELECT * FROM accounts WHERE id=?", (plan["account_id"],)).fetchone()
    if not episode or not account:
        return None
    promo = ensure_link(conn, account, episode, "episode")
    app_link = ensure_link(conn, account, episode, "app")
    copy = make_copy(plan["platform"], episode, account, promo, app_link)
    cur = conn.execute(
        "INSERT INTO posts(plan_id,platform,account_id,episode_id,caption,first_comment,link_url,"
        "video_file,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (plan["id"], plan["platform"], account["id"], episode["id"], copy["caption"],
         copy["first_comment"], copy["link"], episode["video_file"], "draft", ts()),
    )
    conn.execute("UPDATE plans SET status='generated' WHERE id=?", (plan["id"],))
    return cur.lastrowid


def generate_today_posts(conn: sqlite3.Connection) -> int:
    plans = conn.execute("SELECT * FROM plans WHERE scheduled_at LIKE ? ORDER BY scheduled_at", (today() + "%",)).fetchall()
    created = 0
    for p in plans:
        if generate_post(conn, p):
            created += 1
    conn.commit()
    return created


def publish_post(conn: sqlite3.Connection, post_id: int) -> bool:
    post = conn.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
    if not post or post["status"] == "published":
        return False
    # 真实接入点：按 platform 调用 Meta Graph / IG Content Publishing，
    # 成功返回 external_post_id。当前 MVP 统一走 mock。
    external_id = f"mock_{post['platform']}_{secrets.token_hex(3)}"
    conn.execute(
        "UPDATE posts SET status='published', adapter='mock', external_post_id=?, published_at=? WHERE id=?",
        (external_id, ts(), post_id),
    )
    conn.execute("UPDATE plans SET status='published' WHERE id=?", (post["plan_id"],))
    conn.commit()
    return True


# ---------------------------------------------------------------- HTML 渲染
def e(value) -> str:
    return html.escape("" if value is None else str(value))


def platform_badge(platform: str) -> str:
    labels = {"facebook": "Facebook", "instagram": "Instagram"}
    return f'<span class="badge {e(platform)}">{e(labels.get(platform, platform))}</span>'


def status_badge(status: str) -> str:
    labels = {"planned": "待生成", "generated": "已生成", "draft": "待发布", "published": "已发布"}
    return f'<span class="badge {e(status)}">{e(labels.get(status, status))}</span>'


def fmt_dt(value: str) -> str:
    if not value:
        return "-"
    try:
        return value.replace("T", " ")[5:16]
    except Exception:
        return value


def page(title: str, active: str, body: str) -> str:
    nav = "".join(
        f'<a class="navlink{" active" if href == active else ""}" href="{href}">{label}</a>'
        for href, label in NAV
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)} · 王牌智媒分发 MVP</title>
<style>{CSS}</style>
</head>
<body>
<header>
  <a class="brand" href="/"><span class="logo">AK</span><span>王牌智媒 · 海外短剧分发</span></a>
  <nav>{nav}</nav>
</header>
<main>
{body}
</main>
<footer>本地 MVP · SQLite · Demo 模式 · {e(now().strftime("%Y-%m-%d %H:%M"))} Asia/Shanghai</footer>
<script>{JS}</script>
</body>
</html>"""


def env_status() -> list:
    items = [
        ("META_PAGE_ID", "Facebook 主页 ID"),
        ("META_PAGE_ACCESS_TOKEN", "Facebook 主页令牌"),
        ("META_APP_ID", "Meta 应用 ID"),
        ("META_APP_SECRET", "Meta 应用密钥"),
        ("IG_BUSINESS_ACCOUNT_ID", "Instagram 商业账户 ID"),
        ("YD_ACCOUNT", "王牌智媒账号"),
    ]
    return [(key, label, bool(os.environ.get(key))) for key, label in items]


def compute_stats(conn: sqlite3.Connection) -> dict:
    d = today()
    total_clicks = conn.execute("SELECT COUNT(*) AS c FROM clicks").fetchone()["c"]
    today_clicks = conn.execute("SELECT COUNT(*) AS c FROM clicks WHERE ts LIKE ?", (d + "%",)).fetchone()["c"]
    published_total = conn.execute("SELECT COUNT(*) AS c FROM posts WHERE status='published'").fetchone()["c"]
    published_today = conn.execute(
        "SELECT COUNT(*) AS c FROM posts WHERE status='published' AND published_at LIKE ?", (d + "%",)
    ).fetchone()["c"]
    by_platform = conn.execute(
        "SELECT a.platform AS platform, COUNT(*) AS c FROM clicks k"
        " JOIN links l ON k.link_id=l.id LEFT JOIN accounts a ON l.account_id=a.id GROUP BY a.platform"
    ).fetchall()
    rate_rows = conn.execute(
        "SELECT COALESCE(SUM(e.share_rate), 0) AS rate_sum, COUNT(e.id) AS matched FROM clicks k"
        " JOIN links l ON k.link_id=l.id LEFT JOIN episodes e ON l.episode_id=e.id"
    ).fetchone()
    weighted_share = (rate_rows["rate_sum"] or 0) / 100 + (total_clicks - rate_rows["matched"]) * SHARE_RATE
    rev_cny = weighted_share * PAY_RATE * ARPPU_USD * FX
    by_account = conn.execute(
        "SELECT a.id, a.platform, a.name, COUNT(k.id) AS clicks,"
        " COALESCE(SUM(COALESCE(e.share_rate, ?)), 0) / 100.0 AS share_sum,"
        " (SELECT COUNT(*) FROM posts p WHERE p.account_id=a.id AND p.status='published') AS published"
        " FROM accounts a LEFT JOIN links l ON l.account_id=a.id"
        " LEFT JOIN clicks k ON k.link_id=l.id LEFT JOIN episodes e ON l.episode_id=e.id"
        " GROUP BY a.id ORDER BY clicks DESC, a.id",
        (SHARE_RATE * 100,),
    ).fetchall()
    by_episode = conn.execute(
        "SELECT e.id, e.title, e.share_rate,"
        " (SELECT COUNT(*) FROM clicks k JOIN links l ON k.link_id=l.id WHERE l.episode_id=e.id) AS clicks,"
        " (SELECT COUNT(*) FROM posts p WHERE p.episode_id=e.id AND p.status='published') AS published"
        " FROM episodes e ORDER BY e.id"
    ).fetchall()
    return {
        "total_clicks": total_clicks,
        "today_clicks": today_clicks,
        "published_total": published_total,
        "published_today": published_today,
        "rev_cny": rev_cny,
        "rev_usd": rev_cny / FX,
        "by_platform": {r["platform"] or "unknown": r["c"] for r in by_platform},
        "by_account": [
            dict(r, rev_cny=(r["share_sum"] or 0) * PAY_RATE * ARPPU_USD * FX) for r in by_account
        ],
        "by_episode": [
            dict(r, rev_cny=(r["clicks"] or 0) * (r["share_rate"] or SHARE_RATE * 100) / 100
                 * PAY_RATE * ARPPU_USD * FX)
            for r in by_episode
        ],
    }


def banner() -> str:
    return (
        '<div class="banner">'
        '<div><strong>Demo 模式</strong> <span class="muted">发布动作走 mock 适配器，真实 API 未接入；'
        "短链点击为真实入库数据。</span></div>"
        '<form method="post" action="/package/generate">'
        '<button class="btn primary" type="submit">一键生成今日发布包</button></form>'
        "</div>"
    )


def view_dashboard(conn: sqlite3.Connection) -> str:
    s = compute_stats(conn)
    d = today()
    recent = conn.execute(
        "SELECT k.ts, k.ua, l.code, a.platform, a.name AS account_name FROM clicks k"
        " JOIN links l ON k.link_id=l.id LEFT JOIN accounts a ON l.account_id=a.id"
        " ORDER BY k.id DESC LIMIT 8"
    ).fetchall()
    plans = conn.execute(
        "SELECT p.*, a.name AS account_name FROM plans p JOIN accounts a ON p.account_id=a.id"
        " WHERE p.scheduled_at LIKE ? ORDER BY p.scheduled_at", (d + "%",),
    ).fetchall()
    posts = {r["plan_id"]: r["status"] for r in conn.execute("SELECT plan_id, status FROM posts").fetchall()}
    links = conn.execute(
        "SELECT l.*, a.name AS account_name, (SELECT COUNT(*) FROM clicks k WHERE k.link_id=l.id) AS clicks"
        " FROM links l LEFT JOIN accounts a ON l.account_id=a.id ORDER BY l.kind, l.id"
    ).fetchall()

    rows = "".join(
        f'<tr><td>{platform_badge(r["platform"] or "")}</td><td>{e(r["account_name"] or "-")}</td>'
        f'<td class="mono">{e(fmt_dt(r["ts"]))}</td>'
        f'<td class="muted" style="max-width:280px">{e((r["ua"] or "")[:60])}</td></tr>'
        for r in recent
    ) or '<tr><td colspan="4" class="muted">还没有点击。可点下方「模拟一次点击」查看数据链路。</td></tr>'

    plan_rows = "".join(
        f'<tr><td class="mono">{e(p["scheduled_at"][11:16])}</td><td>{platform_badge(p["platform"])}</td>'
        f'<td>{e(p["account_name"])}</td><td>{status_badge(posts.get(p["id"], "planned"))}</td></tr>'
        for p in plans
    ) or '<tr><td colspan="4" class="muted">今日没有计划。</td></tr>'

    link_rows = "".join(
        f'<tr><td class="mono">{e(l["code"])}</td><td>{e("推广" if l["kind"] == "episode" else "APP")}</td>'
        f'<td>{e(l["account_name"] or "-")}</td><td class="mono muted">/{e(l["code"])}</td>'
        f'<td>{l["clicks"]}</td>'
        f'<td><a class="btn sm" href="/l/{e(l["code"])}" target="_blank" rel="noopener">打开</a></td></tr>'
        for l in links
    )

    acc_rows = "".join(
        f'<tr><td>{platform_badge(r["platform"])}</td><td>{e(r["name"])}</td>'
        f'<td>{r["published"]}</td><td>{r["clicks"]}</td>'
        f'<td class="mono">¥{r["rev_cny"]:,.2f}</td></tr>'
        for r in s["by_account"]
    ) or '<tr><td colspan="5" class="muted">还没有主页。</td></tr>'

    ep_rows = "".join(
        f'<tr><td>{e(r["title"])}</td><td>{e(r["share_rate"])}%</td>'
        f'<td>{r["published"]}</td><td>{r["clicks"]}</td>'
        f'<td class="mono">¥{r["rev_cny"]:,.2f}</td></tr>'
        for r in s["by_episode"]
    ) or '<tr><td colspan="5" class="muted">还没有登记剧集。</td></tr>'

    env_rows = "".join(
        f'<li><span class="mono">{e(k)}</span>'
        f'<span class="{"ok" if ok else "miss"}">{"已配置" if ok else "未配置"}</span></li>'
        for k, label, ok in env_status()
    )

    body = f"""
{banner()}
<h1>运营看板</h1>
<div class="sub">多剧分发 · 短链按「主页 × 剧」归因 · 收入按各剧登记的分成比例估算</div>
<div class="kpis">
  <div class="kpi"><div class="label">今日点击</div><div class="val">{s["today_clicks"]}</div>
    <div class="hint">短链真实入库</div></div>
  <div class="kpi"><div class="label">累计点击</div><div class="val">{s["total_clicks"]}</div>
    <div class="hint">全部主页合计</div></div>
  <div class="kpi"><div class="label">已发布内容</div><div class="val">{s["published_total"]}</div>
    <div class="hint">今日 {s["published_today"]} 条</div></div>
  <div class="kpi gold"><div class="label">预估分成收入</div><div class="val">¥{s["rev_cny"]:,.2f}</div>
    <div class="hint">${s["rev_usd"]:,.2f} · 按各剧登记分成加权</div></div>
</div>
<div class="grid2">
  <div>
    <div class="card">
      <h2>最近点击</h2>
      <table><thead><tr><th>平台</th><th>主页</th><th>时间</th><th>User-Agent</th></tr></thead>
      <tbody>{rows}</tbody></table>
      <div class="actions">
        <form method="post" action="/demo/click"><button class="btn" type="submit">模拟一次点击</button></form>
      </div>
    </div>
    <div class="card">
      <h2>今日发布计划</h2>
      <table><thead><tr><th>时间</th><th>平台</th><th>主页</th><th>状态</th></tr></thead>
      <tbody>{plan_rows}</tbody></table>
      <div class="actions"><a class="btn" href="/queue">去发布队列</a><a class="btn" href="/package">查看今日发布包</a></div>
    </div>
    <div class="card">
      <h2>按主页归因</h2>
      <table><thead><tr><th>平台</th><th>主页</th><th>已发布</th><th>点击</th><th>预估分成</th></tr></thead>
      <tbody>{acc_rows}</tbody></table>
      <div class="muted" style="font-size:12px;margin-top:8px">每主页独立短链，点击按该剧登记的分成比例折算分成。</div>
    </div>
    <div class="card">
      <h2>短链（点击归因）</h2>
      <table><thead><tr><th>代码</th><th>类型</th><th>归属主页</th><th>路径</th><th>点击</th><th></th></tr></thead>
      <tbody>{link_rows}</tbody></table>
    </div>
  </div>
  <div>
    <div class="card">
      <h2>收益模型口径</h2>
      <div class="tiles">
        <div class="tile"><div class="k">分成比例</div><div class="v">57.6%</div></div>
        <div class="tile"><div class="k">点击→付费</div><div class="v">3%</div></div>
        <div class="tile"><div class="k">ARPPU</div><div class="v">$10</div></div>
        <div class="tile"><div class="k">汇率</div><div class="v">7.1</div></div>
      </div>
      <div class="hr"></div>
      <div class="muted" style="font-size:12px">公式：点击 × 3% 付费 × $10 ARPPU × 该剧分成 × 7.1。
      57.6% 基准下每点击约 ¥{REV_PER_CLICK_CNY:.4f}；实际以王牌智媒后台 T+1 结算为准。</div>
    </div>
    <div class="card">
      <h2>分剧收益</h2>
      <table><thead><tr><th>剧集</th><th>分成</th><th>已发布</th><th>点击</th><th>预估分成</th></tr></thead>
      <tbody>{ep_rows}</tbody></table>
    </div>
    <div class="card">
      <h2>平台 API 接入状态</h2>
      <ul class="envlist">{env_rows}</ul>
      <div class="hr"></div>
      <div class="muted" style="font-size:12px">填入环境变量后重启即读取；当前发布仍走 mock，
      需要按 Meta Graph / IG Content Publishing 实现适配器调用。</div>
    </div>
    <div class="card">
      <h2>真实素材与链接</h2>
      <div class="meta muted" style="font-size:12px;line-height:1.9">
        推广短链：<span class="mono">{e(PROMO_URL)}</span><br>
        APP 链接：<span class="mono">{e(APP_URL)}</span><br>
        口令：981146386 · 剧方 28512 · 上游 StardustTV
      </div>
    </div>
  </div>
</div>
"""
    return page("运营看板", "/", body)


def view_accounts(conn: sqlite3.Connection) -> str:
    rows = conn.execute(
        "SELECT a.*, (SELECT COUNT(*) FROM clicks k JOIN links l ON k.link_id=l.id WHERE l.account_id=a.id) AS clicks,"
        " (SELECT COUNT(*) FROM posts p WHERE p.account_id=a.id AND p.status='published') AS published"
        " FROM accounts a ORDER BY a.id"
    ).fetchall()
    trs = "".join(
        f'<tr><td>{platform_badge(r["platform"])}</td><td><strong>{e(r["name"])}</strong>'
        f'<div class="muted mono">{e(r["handle"] or "")}</div></td>'
        f'<td class="mono muted" style="max-width:230px">{e(r["page_url"] or "")}</td>'
        f'<td>{r["published"]}</td><td>{r["clicks"]}</td>'
        f'<td>{status_badge("published" if r["status"] == "active" else "planned").replace("已发布", "启用").replace("待生成", "停用")}</td>'
        f'<td><form method="post" action="/accounts/{r["id"]}/toggle">'
        f'<button class="btn sm" type="submit">{"停用" if r["status"] == "active" else "启用"}</button></form></td></tr>'
        for r in rows
    )
    body = f"""
{banner()}
<h1>主页账号</h1>
<div class="sub">每个主页 1 条独立短链，点击自动归因到账号；真实发布需要对应平台 API 授权。</div>
<div class="card nopad">
<table><thead><tr><th>平台</th><th>主页</th><th>链接</th><th>已发布</th><th>点击</th><th>状态</th><th></th></tr></thead>
<tbody>{trs}</tbody></table>
</div>
<div class="card">
  <h2>新增主页</h2>
  <form method="post" action="/accounts/add">
    <div class="formrow">
      <div><label>平台</label><select name="platform">
        <option value="facebook">Facebook</option>
        <option value="instagram">Instagram</option></select></div>
      <div><label>主页名称</label><input name="name" required placeholder="Alpha King Official"></div>
      <div><label>Handle</label><input name="handle" placeholder="@alphaking.official"></div>
      <div><label>主页 URL</label><input name="page_url" placeholder="https://facebook.com/..."></div>
    </div>
    <div class="actions"><button class="btn primary" type="submit">添加主页并生成短链</button></div>
  </form>
</div>
"""
    return page("主页账号", "/accounts", body)


ASSETS_DIR = os.path.join(BASE_DIR, "assets")
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")
VIDEO_EXT = (".mp4", ".mov", ".webm", ".m4v")


def episode_asset_dir(episode) -> str:
    return os.path.join(ASSETS_DIR, str(episode["external_id"] or episode["id"]))


def list_assets(episode) -> list:
    folder = episode_asset_dir(episode)
    if not os.path.isdir(folder):
        return []
    out = []
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            out.append((name, os.path.getsize(path)))
    return out


def human_size(n: int) -> str:
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.1f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


def scan_assets(conn: sqlite3.Connection, episode) -> tuple:
    """扫描 assets/<剧ID>/，自动把最大的封面图与视频登记到剧集。"""
    files = list_assets(episode)
    imgs = [f for f in files if f[0].lower().endswith(IMG_EXT)]
    vids = [f for f in files if f[0].lower().endswith(VIDEO_EXT)]
    cover = max(imgs, key=lambda x: x[1])[0] if imgs else episode["cover_file"]
    video = max(vids, key=lambda x: x[1])[0] if vids else episode["video_file"]
    conn.execute("UPDATE episodes SET cover_file=?, video_file=? WHERE id=?", (cover, video, episode["id"]))
    conn.commit()
    return cover, video


def view_episodes(conn: sqlite3.Connection) -> str:
    eps = conn.execute("SELECT * FROM episodes ORDER BY id").fetchall()
    cards = ""
    for ep in eps:
        links = conn.execute(
            "SELECT l.*, a.platform, a.name FROM links l LEFT JOIN accounts a ON l.account_id=a.id"
            " WHERE l.episode_id=? ORDER BY l.id", (ep["id"],),
        ).fetchall()
        link_rows = "".join(
            f'<tr><td>{platform_badge(r["platform"])}</td><td>{e(r["name"])}</td>'
            f'<td class="mono">{e("推广" if r["kind"] == "episode" else "APP")}</td>'
            f'<td class="mono muted">/l/{e(r["code"])}</td>'
            f'<td><button class="btn sm" data-copy="copy-{e(r["code"])}" data-label="复制短链">复制短链</button>'
            f'<span id="copy-{e(r["code"])}" hidden>{e(BASE_URL)}/l/{e(r["code"])}</span></td></tr>'
            for r in links
        )
        assets = list_assets(ep)
        if assets:
            asset_rows = "".join(
                f'<tr><td class="mono">{e(name)}</td><td>{e(human_size(size))}</td>'
                f'<td>{e("视频" if name.lower().endswith(VIDEO_EXT) else ("图片" if name.lower().endswith(IMG_EXT) else "其他"))}</td></tr>'
                for name, size in assets
            )
            asset_html = (
                '<table><thead><tr><th>文件</th><th>大小</th><th>类型</th></tr></thead>'
                f"<tbody>{asset_rows}</tbody></table>"
            )
        else:
            asset_html = (
                f'<div class="muted" style="font-size:12px">目录 <span class="mono">assets/{e(ep["external_id"] or ep["id"])}/</span> 下暂无文件。'
                "运行 <span class=\"mono\">python3 yd_export.py export "
                f'{e(ep["external_id"] or ep["id"])}</span> 自动下载，或手动放入后点「扫描素材目录」。</div>'
            )
        cards += f"""
<div class="card">
  <h2>{e(ep["title"])}</h2>
  <div class="tiles">
    <div class="tile"><div class="k">剧集 ID</div><div class="v mono">{e(ep["external_id"])}</div></div>
    <div class="tile"><div class="k">剧方 / 上游</div><div class="v">{e(ep["publisher_id"])} · {e(ep["upstream"])}</div></div>
    <div class="tile"><div class="k">分成比例</div><div class="v">{e(ep["share_rate"])}%</div></div>
    <div class="tile"><div class="k">已登记素材</div><div class="v mono">{e(ep["cover_file"])}<br>{e(ep["video_file"])}</div></div>
  </div>
  <div class="hr"></div>
  <form method="post" action="/episodes/{ep["id"]}/update">
    <div class="formrow">
      <div><label>封面文件名</label><input name="cover_file" value="{e(ep["cover_file"])}"></div>
      <div><label>视频文件名</label><input name="video_file" value="{e(ep["video_file"])}"></div>
      <div><label>分成 %</label><input name="share_rate" type="number" step="0.1" value="{e(ep["share_rate"])}"></div>
      <div><label>备注</label><input name="note" value="{e(ep["note"])}"></div>
    </div>
    <div class="formrow">
      <div><label>推广短链（官方）</label><input name="promo_url" value="{e(ep["promo_url"])}"></div>
      <div><label>APP 链接（官方）</label><input name="app_url" value="{e(ep["app_url"])}"></div>
      <div><label>系列 / 来源</label><input name="series_name" value="{e(ep["series_name"])}"></div>
      <div><label>上游</label><input name="upstream" value="{e(ep["upstream"])}"></div>
    </div>
    <div class="actions">
      <button class="btn primary" type="submit">保存素材与链接</button>
      <span class="tag">保存后新计划才会使用新链接</span>
    </div>
  </form>
  <div class="hr"></div>
  <h2>本地素材目录</h2>
  {asset_html}
  <div class="actions">
    <form method="post" action="/episodes/{ep["id"]}/scan">
      <button class="btn sm" type="submit">扫描素材目录并自动登记</button>
    </form>
    <span class="tag">导出命令：python3 yd_export.py export {e(ep["external_id"] or ep["id"])}</span>
  </div>
  <div class="hr"></div>
  <h2>分发短链</h2>
  <table><thead><tr><th>平台</th><th>主页</th><th>类型</th><th>路径</th><th></th></tr></thead>
  <tbody>{link_rows or '<tr><td colspan="5" class="muted">新剧会在首次生成文案时自动创建短链。</td></tr>'}</tbody></table>
</div>"""

    body = f"""
{banner()}
<h1>选剧与素材</h1>
<div class="sub">在王牌智媒后台选好剧后，把剧信息、官方推广链接和素材文件名登记到这里；素材下载用 yd_export.py。</div>
<div class="card">
  <h2>登记新剧</h2>
  <form method="post" action="/episodes/add">
    <div class="formrow">
      <div><label>剧 ID</label><input name="external_id" placeholder="462421"></div>
      <div><label>剧名</label><input name="title" required placeholder="Fated to Be the Alpha King's Family"></div>
      <div><label>剧方 ID</label><input name="publisher_id" placeholder="28512"></div>
      <div><label>上游平台</label><input name="upstream" placeholder="StardustTV"></div>
    </div>
    <div class="formrow">
      <div><label>推广短链（官方）</label><input name="promo_url" required placeholder="https://abroad.yd126.com/ab_short/..."></div>
      <div><label>APP 链接（官方）</label><input name="app_url" placeholder="https://abroad.yd126.com/ab_short/..."></div>
      <div><label>分成 %</label><input name="share_rate" type="number" step="0.1" value="57.6"></div>
      <div><label>封面文件名</label><input name="cover_file" placeholder="cover_3x4.jpg"></div>
    </div>
    <div class="actions">
      <button class="btn primary" type="submit">登记剧集</button>
      <span class="tag">短链会按「主页 × 剧」自动生成</span>
    </div>
  </form>
</div>
{cards}
"""
    return page("选剧与素材", "/episodes", body)


def view_queue(conn: sqlite3.Connection) -> str:
    plans = conn.execute(
        "SELECT p.*, a.name AS account_name, e.title AS ep_title,"
        " (SELECT id FROM posts x WHERE x.plan_id=p.id) AS post_id,"
        " (SELECT status FROM posts x WHERE x.plan_id=p.id) AS post_status"
        " FROM plans p JOIN accounts a ON p.account_id=a.id JOIN episodes e ON p.episode_id=e.id"
        " ORDER BY p.scheduled_at DESC, p.id DESC"
    ).fetchall()
    rows = ""
    for p in plans:
        if p["post_status"]:
            action = (
                f'<a class="btn sm" href="/package">查看文案</a> '
                f'<form method="post" action="/posts/{p["post_id"]}/publish" style="display:inline">'
                f'<button class="btn sm primary" type="submit">模拟发布</button></form>'
            )
        else:
            action = (
                f'<form method="post" action="/plans/{p["id"]}/generate" style="display:inline">'
                f'<button class="btn sm" type="submit">生成文案</button></form>'
            )
        rows += (
            f'<tr><td class="mono">{e(p["scheduled_at"])}</td><td>{platform_badge(p["platform"])}</td>'
            f'<td>{e(p["account_name"])}</td><td class="muted" style="max-width:260px">{e(p["ep_title"])}</td>'
            f'<td>{status_badge(p["post_status"] or p["status"])}</td><td>{action}</td></tr>'
        )
    if not rows:
        rows = '<tr><td colspan="6" class="muted">暂无计划。</td></tr>'
    accounts = conn.execute("SELECT id, platform, name FROM accounts WHERE status='active' ORDER BY id").fetchall()
    episodes = conn.execute("SELECT id, title FROM episodes ORDER BY id").fetchall()
    acc_opts = "".join(f'<option value="{a["id"]}">{e(a["name"])} · {e(a["platform"])}</option>' for a in accounts)
    ep_opts = "".join(f'<option value="{ep["id"]}">{e(ep["title"])}</option>' for ep in episodes)
    body = f"""
{banner()}
<h1>发布队列</h1>
<div class="sub">生成 Facebook / Instagram 文案 → 检查链接 → mock 发布。定时发布需要接入平台 API 后启用。</div>
<div class="card nopad">
<table><thead><tr><th>计划时间</th><th>平台</th><th>主页</th><th>剧集</th><th>状态</th><th>操作</th></tr></thead>
<tbody>{rows}</tbody></table>
</div>
<div class="card">
  <h2>新增发布计划</h2>
  <form method="post" action="/plans/add">
    <div class="formrow wide">
      <div><label>主页</label><select name="account_id">{acc_opts}</select></div>
      <div><label>剧集</label><select name="episode_id">{ep_opts}</select></div>
      <div><label>日期（默认今天）</label><input type="date" name="date" value="{today()}"></div>
      <div><label>时间</label><input type="time" name="time" value="20:00"></div>
    </div>
    <div class="actions"><button class="btn primary" type="submit">加入队列</button></div>
  </form>
</div>
"""
    return page("发布队列", "/queue", body)


def view_package(conn: sqlite3.Connection) -> str:
    s = compute_stats(conn)
    posts = conn.execute(
        "SELECT p.*, a.name AS account_name, e.title AS ep_title,"
        " pl.scheduled_at AS scheduled_at FROM posts p"
        " JOIN plans pl ON p.plan_id=pl.id JOIN accounts a ON p.account_id=a.id JOIN episodes e ON p.episode_id=e.id"
        " WHERE pl.scheduled_at LIKE ? ORDER BY pl.scheduled_at", (today() + "%",),
    ).fetchall()

    cards = ""
    for p in posts:
        pub = f'<button class="btn sm primary" type="submit">模拟发布</button>' if p["status"] != "published" \
            else f'<span class="badge published">已发布</span>'
        fc_label = "首评（发布后置顶 · 放推广链接）" if p["platform"] == "facebook" else "Bio 链接（写入主页简介）"
        fc = p["first_comment"] or ""
        fc_block = (
            f'<div class="meta" style="margin-top:8px">{e(fc_label)}：</div>'
            f'<textarea id="fc-{p["id"]}" rows="2" readonly>{e(fc)}</textarea>'
        ) if fc else ""
        fc_copy = f'<button class="btn sm" data-copy="fc-{p["id"]}" data-label="复制首评">复制首评</button>' if fc else ""
        cards += f"""
<div class="post">
  <div>
    <div class="meta">{platform_badge(p["platform"])} <strong>{e(p["account_name"])}</strong>
      · 计划 {e(fmt_dt(p["scheduled_at"]))} · {status_badge(p["status"])}</div>
    <textarea id="cap-{p["id"]}" rows="9" readonly>{e(p["caption"])}</textarea>
    {fc_block}
    <div class="meta" style="margin-top:8px">链接：<span class="mono">{e(p["link_url"])}</span></div>
  </div>
  <div class="side">
    <div class="tile" style="margin-bottom:10px"><div class="k">剧集</div>
      <div class="v">{e(p["ep_title"])}</div></div>
    <div class="tile" style="margin-bottom:10px"><div class="k">视频文件</div>
      <div class="v mono">{e(p["video_file"] or "-")}</div></div>
    <div class="tile" style="margin-bottom:10px"><div class="k">短链</div>
      <div class="v mono"><a href="{e(p["link_url"])}" target="_blank" rel="noopener">{e(p["link_url"])}</a></div></div>
    <div class="tile" style="margin-bottom:10px"><div class="k">依据</div>
      <div class="v">{"评论区置顶推广链接" if p["platform"] == "facebook" else "bio 放 APP 链接"}</div></div>
    <div class="actions">
      <button class="btn sm" data-copy="cap-{p["id"]}" data-label="复制文案">复制文案</button>
      {fc_copy}
      <form method="post" action="/posts/{p["id"]}/publish">{pub}</form>
    </div>
  </div>
</div>"""

    if not posts:
        cards = (
            '<div class="card"><div class="muted">今天还没有生成发布包。'
            '点上方「一键生成今日发布包」按今日计划生成 Facebook / Instagram 文案。</div></div>'
        )

    body = f"""
{banner()}
<h1>今日发布包 · {e(today())}</h1>
<div class="sub">共 {len(posts)} 条 · 已发布 {s["published_today"]} 条 · 下载后可交给任何发布执行人直接使用</div>
<div class="card">
  <div class="actions" style="margin-top:0">
    <form method="post" action="/package/generate"><button class="btn primary" type="submit">一键生成 / 补充今日发布包</button></form>
    <a class="btn" href="/package/download">下载发布包 (.txt)</a>
  </div>
</div>
<div class="card">{cards}</div>
"""
    return page("今日发布包", "/package", body)


def package_text(conn: sqlite3.Connection) -> str:
    posts = conn.execute(
        "SELECT p.*, a.name AS account_name, e.title AS ep_title FROM posts p"
        " JOIN plans pl ON p.plan_id=pl.id JOIN accounts a ON p.account_id=a.id"
        " JOIN episodes e ON p.episode_id=e.id"
        " WHERE pl.scheduled_at LIKE ? ORDER BY pl.scheduled_at", (today() + "%",),
    ).fetchall()
    titles = []
    for p in posts:
        if p["ep_title"] not in titles:
            titles.append(p["ep_title"])
    lines = [
        f"王牌智媒 · 今日发布包 {today()}",
        "剧集：" + ("、".join(titles) if titles else "-"),
        "",
    ]
    for p in posts:
        lines += [
            "=" * 48,
            f"平台：{p['platform']}  主页：{p['account_name']}",
            f"剧集：{p['ep_title']}",
            f"视频：{p['video_file'] or '-'}",
            f"链接：{p['link_url']}",
            f"状态：{p['status']}",
            "",
            p["caption"],
            "",
        ]
        if p["first_comment"]:
            label = "首评（发布后置顶）" if p["platform"] == "facebook" else "Bio 链接"
            lines += [f"{label}：{p['first_comment']}", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- HTTP 处理
class Handler(BaseHTTPRequestHandler):
    server_version = "AlphaKingMVP/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print("[%s] %s" % (now().strftime("%H:%M:%S"), fmt % args))

    # -------- 基础输出
    def _send(self, body: bytes, status=200, ctype="text/html; charset=utf-8", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or []):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def html(self, body, status=200):
        self._send(body.encode("utf-8"), status)

    def redirect(self, url, status=303):
        self.send_response(status)
        self.send_header("Location", url)
        self.send_header("Content-Length", "0")
        self.end_headers()

    # -------- 路由
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def _dispatch(self, method):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        form = urllib.parse.parse_qs(raw.decode("utf-8", "replace"))
        try:
            self._route(method, path, qs, form)
        except Exception as exc:  # 便于本地排查
            self.html(f"<h1>500</h1><pre>{e(repr(exc))}</pre>", 500)

    def _route(self, method, path, qs, form):
        conn = db()
        try:
            if path == "/healthz":
                return self._send(b'{"ok":true}', ctype="application/json")
            if path == "/api/stats":
                s = compute_stats(conn)
                return self._send(json.dumps(s, ensure_ascii=False).encode(), ctype="application/json")
            if path == "/package/download":
                data = package_text(conn).encode("utf-8")
                return self._send(
                    data, ctype="text/plain; charset=utf-8",
                    headers=[("Content-Disposition", f'attachment; filename="package_{today()}.txt"')],
                )
            if path.startswith("/assets/") and method == "GET":
                return self._serve_asset(path)
            m = re.fullmatch(r"/l/([A-Za-z0-9_-]+)", path)
            if m and method == "GET":
                return self._click(conn, m.group(1))
            if method == "GET":
                if path in ("/", "/index.html"):
                    return self.html(view_dashboard(conn))
                if path == "/accounts":
                    return self.html(view_accounts(conn))
                if path == "/episodes":
                    return self.html(view_episodes(conn))
                if path == "/queue":
                    return self.html(view_queue(conn))
                if path == "/package":
                    return self.html(view_package(conn))
                return self.html(page("404", "", '<div class="card"><h1>404</h1><a class="btn" href="/">返回看板</a></div>'), 404)

            if method == "POST":
                if path == "/accounts/add":
                    platform = (form.get("platform", ["facebook"])[0] or "facebook").strip()
                    name = (form.get("name", [""])[0] or "").strip()
                    if not name:
                        return self.redirect("/accounts")
                    handle = (form.get("handle", [""])[0] or "").strip()
                    page_url = (form.get("page_url", [""])[0] or "").strip()
                    cur = conn.execute(
                        "INSERT INTO accounts(platform,name,handle,page_url,status,note,created_at) VALUES(?,?,?,?,?,?,?)",
                        (platform, name, handle, page_url, "active", "", ts()),
                    )
                    aid = cur.lastrowid
                    account = conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
                    for ep in conn.execute("SELECT * FROM episodes ORDER BY id").fetchall():
                        ensure_link(conn, account, ep, "episode")
                        ensure_link(conn, account, ep, "app")
                    conn.commit()
                    return self.redirect("/accounts")
                if path == "/episodes/add":
                    title = (form.get("title", [""])[0] or "").strip()
                    promo = (form.get("promo_url", [""])[0] or "").strip()
                    if not title or not promo:
                        return self.redirect("/episodes")
                    try:
                        share = float(form.get("share_rate", ["57.6"])[0] or 57.6)
                    except ValueError:
                        share = 57.6
                    cur = conn.execute(
                        "INSERT INTO episodes(external_id,title,series_name,publisher_id,upstream,cover_file,"
                        "video_file,promo_url,app_url,share_rate,note,created_at)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        ((form.get("external_id", [""])[0] or "").strip(), title,
                         (form.get("series_name", [""])[0] or "").strip(),
                         (form.get("publisher_id", [""])[0] or "").strip(),
                         (form.get("upstream", [""])[0] or "").strip(),
                         (form.get("cover_file", [""])[0] or "").strip(),
                         (form.get("video_file", [""])[0] or "").strip(),
                         promo, (form.get("app_url", [""])[0] or "").strip(), share,
                         (form.get("note", [""])[0] or "").strip(), ts()),
                    )
                    episode = conn.execute("SELECT * FROM episodes WHERE id=?", (cur.lastrowid,)).fetchone()
                    for account in conn.execute("SELECT * FROM accounts WHERE status='active'").fetchall():
                        ensure_link(conn, account, episode, "episode")
                        ensure_link(conn, account, episode, "app")
                    conn.commit()
                    return self.redirect("/episodes")
                m = re.fullmatch(r"/episodes/(\d+)/update", path)
                if m:
                    eid = int(m.group(1))
                    try:
                        share = float(form.get("share_rate", ["57.6"])[0] or 57.6)
                    except ValueError:
                        share = 57.6
                    promo = (form.get("promo_url", [""])[0] or "").strip()
                    app_url = (form.get("app_url", [""])[0] or "").strip()
                    conn.execute(
                        "UPDATE episodes SET cover_file=?, video_file=?, share_rate=?, note=?, promo_url=?,"
                        " app_url=?, series_name=?, upstream=? WHERE id=?",
                        ((form.get("cover_file", [""])[0] or "").strip(),
                         (form.get("video_file", [""])[0] or "").strip(), share,
                         (form.get("note", [""])[0] or "").strip(), promo, app_url,
                         (form.get("series_name", [""])[0] or "").strip(),
                         (form.get("upstream", [""])[0] or "").strip(), eid),
                    )
                    conn.execute(
                        "UPDATE links SET target_url=? WHERE episode_id=? AND kind='episode'", (promo, eid)
                    )
                    conn.execute(
                        "UPDATE links SET target_url=? WHERE episode_id=? AND kind='app'", (app_url, eid)
                    )
                    conn.commit()
                    return self.redirect("/episodes")
                m = re.fullmatch(r"/episodes/(\d+)/scan", path)
                if m:
                    episode = conn.execute("SELECT * FROM episodes WHERE id=?", (int(m.group(1)),)).fetchone()
                    if episode:
                        scan_assets(conn, episode)
                    return self.redirect("/episodes")
                m = re.fullmatch(r"/accounts/(\d+)/toggle", path)
                if m:
                    row = conn.execute("SELECT status FROM accounts WHERE id=?", (int(m.group(1)),)).fetchone()
                    if row:
                        new = "inactive" if row["status"] == "active" else "active"
                        conn.execute("UPDATE accounts SET status=? WHERE id=?", (new, int(m.group(1))))
                        conn.commit()
                    return self.redirect("/accounts")
                if path == "/plans/add":
                    try:
                        aid = int(form.get("account_id", ["0"])[0])
                        eid = int(form.get("episode_id", ["0"])[0])
                    except ValueError:
                        return self.redirect("/queue")
                    date = (form.get("date", [today()])[0] or today()).strip()
                    time = (form.get("time", ["20:00"])[0] or "20:00").strip()
                    acc = conn.execute("SELECT platform FROM accounts WHERE id=?", (aid,)).fetchone()
                    if not acc:
                        return self.redirect("/queue")
                    conn.execute(
                        "INSERT INTO plans(episode_id,account_id,platform,scheduled_at,status,note,created_at)"
                        " VALUES(?,?,?,?,?,?,?)",
                        (eid, aid, acc["platform"], f"{date} {time}", "planned", "", ts()),
                    )
                    conn.commit()
                    return self.redirect("/queue")
                m = re.fullmatch(r"/plans/(\d+)/generate", path)
                if m:
                    plan = conn.execute("SELECT * FROM plans WHERE id=?", (int(m.group(1)),)).fetchone()
                    if plan:
                        generate_post(conn, plan)
                        conn.commit()
                    return self.redirect("/package" if (form.get("to", [""])[0] == "package") else "/queue")
                m = re.fullmatch(r"/posts/(\d+)/publish", path)
                if m:
                    publish_post(conn, int(m.group(1)))
                    ref = self.headers.get("Referer") or "/"
                    if not ref.startswith(BASE_URL):
                        ref = "/package"
                    return self.redirect(ref)
                if path == "/package/generate":
                    generate_today_posts(conn)
                    return self.redirect("/package")
                if path == "/demo/click":
                    link = conn.execute("SELECT id FROM links WHERE kind='episode' ORDER BY id LIMIT 1").fetchone()
                    if link:
                        conn.execute(
                            "INSERT INTO clicks(link_id,ts,ip,ua,referer) VALUES(?,?,?,?,?)",
                            (link["id"], ts(), "127.0.0.1", "demo-simulator (MVP)", BASE_URL + "/"),
                        )
                        conn.commit()
                    return self.redirect("/")
                return self.html(page("404", "", '<div class="card"><h1>404</h1><a class="btn" href="/">返回看板</a></div>'), 404)
        finally:
            conn.close()

    def _click(self, conn, code):
        link = conn.execute("SELECT * FROM links WHERE code=?", (code,)).fetchone()
        if not link:
            return self.html(page("404", "", '<div class="card"><h1>短链不存在</h1><a class="btn" href="/">返回看板</a></div>'), 404)
        conn.execute(
            "INSERT INTO clicks(link_id,ts,ip,ua,referer) VALUES(?,?,?,?,?)",
            (link["id"], ts(), self.client_address[0], (self.headers.get("User-Agent") or "")[:300],
             (self.headers.get("Referer") or "")[:300]),
        )
        conn.commit()
        # 302 保留真实跳转；归因来自王牌智媒推广 UID
        return self.redirect(link["target_url"], 302)

    def _serve_asset(self, path):
        """提供本地素材预览，支持 Range 以便浏览器拖动视频进度。"""
        rel = urllib.parse.unquote(path[len("/assets/"):])
        root = os.path.abspath(ASSETS_DIR)
        full = os.path.abspath(os.path.join(root, rel))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self.html(page("404", "", '<div class="card"><h1>素材不存在</h1>'
                                             '<a class="btn" href="/episodes">返回素材页</a></div>'), 404)
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        size = os.path.getsize(full)
        start, end = 0, size - 1
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
        partial = False
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
            else:
                start = max(size - int(m.group(2)), 0)
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            partial = True
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(full, "rb") as f:
            f.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = f.read(min(65536, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)


def main():
    init_db()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"MVP running on http://localhost:{PORT}  (db={DB_PATH})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
