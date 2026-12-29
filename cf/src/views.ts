/** 服务端渲染页面（视觉与原 Python MVP 保持一致） */
import {
  APP_URL,
  PROMO_URL,
  Account,
  PublishPolicy,
  Episode,
  Plan,
  Post,
  accountDailyLimitOn,
  allowSharedEpisodes,
  assetFolder,
  computeMaterialGaps,
  computeStats,
  DEFAULT_PLAN_SLOTS,
  DEFAULT_PLAN_STAGES,
  PUBLISH_TIMEZONES,
  beijingToMarketText,
  dateStrOffset,
  detectLanguage,
  episodeCopyTemplate,
  episodeScopeSql,
  fmtOrDash,
  getPublishPolicy,
  getUserDramaLink,
  maybeRecycleStaleEpisodes,
  nowTs,
  pcTypeLabel,
  planDayNo,
  stageDaily,
  todayStr,
} from "./data";

import type { User } from "./auth";
import { hitSeriesKey, normalizeHitKey } from "./hitlist";
import {
  MAX_MACHINE_PAGES,
  MAX_MACHINE_PROFILES,
  MAX_NEW_PROFILES_PER_DAY,
  MachineCapacity,
  checkMachineCapacity,
  listPublishMachines,
} from "./machine_limits";
import { WANGPAI_ZHIMEI_QR_DATA_URI, WHATSAPP_SUPPORT_QR_DATA_URI } from "./qr_assets";
import {
  AgentGrantRow,
  CloudComputerRow,
  SubscriptionOrderRow,
  SubscriptionSummary,
  displayOrderStatus,
  moneyText,
  orderSourceLabel,
  orderStatusLabel,
} from "./subscriptions";

export interface OrderWithUser extends SubscriptionOrderRow {
  user_email?: string;
  user_name?: string;
  agent_email?: string;
}

export interface GrantWithAgent extends AgentGrantRow {
  agent_email?: string;
  agent_name?: string;
}

export interface CloudPcWithUser extends CloudComputerRow {
  user_email?: string;
  user_name?: string;
  password?: string;
}

export interface AgentCustomer {
  id: number;
  email: string;
  name: string;
  created_at: string;
  invite_code?: string;
  summary: SubscriptionSummary;
}

export interface Env {
  DB: D1Database;
  ASSETS: R2Bucket;
  UPLOAD_TOKEN?: string;
  SESSION_SECRET?: string;
  ADMIN_EMAIL?: string;
  ADMIN_PASSWORD?: string;
  INVITE_CODE?: string;
  META_PAGE_ID?: string;
  META_PAGE_ACCESS_TOKEN?: string;
  TURNSTILE_SITE_KEY?: string;
  TURNSTILE_SECRET_KEY?: string;
  META_APP_ID?: string;
  META_APP_SECRET?: string;
  IG_BUSINESS_ACCOUNT_ID?: string;
  YD_ACCOUNT?: string;
  CRED_KEY?: string;
  AI?: Ai;
}

const NAV: Array<[string, string]> = [
  ["/", "看板"],
  ["/accounts", "主页账号"],
  ["/account-plans", "运营计划"],
  ["/page-jobs", "主页创建"],
  ["/episodes", "剧集素材"],
  ["/queue", "发布队列"],
  ["/logs", "运行日志"],
  ["/manual", "操作手册"],
  ["/manual#support-group", "WhatsApp 技术支持群"],
];

const IMG_EXT = [".jpg", ".jpeg", ".png", ".webp"];
const VIDEO_EXT = [".mp4", ".mov", ".webm", ".m4v"];

interface ClientPcInfo {
  hostname?: string;
  os?: string;
  cpu?: string;
  cores?: number;
  memory_gb?: number;
  disk_gb?: number;
  disk_free_gb?: number;
  local_ip?: string;
  arch?: string;
}

function parsePcInfo(raw: string | undefined | null): ClientPcInfo {
  if (!raw) return {};
  try {
    const obj = JSON.parse(raw);
    return obj && typeof obj === "object" ? (obj as ClientPcInfo) : {};
  } catch {
    return {};
  }
}

function pcSpecText(raw: string | undefined | null, withHost = false): string {
  const info = parsePcInfo(raw);
  const parts: string[] = [];
  if (withHost && info.hostname) parts.push(`主机 ${info.hostname}`);
  if (info.os) parts.push(info.os);
  if (info.cpu) parts.push(info.cpu + (info.cores ? `（${info.cores}核）` : ""));
  else if (info.cores) parts.push(`${info.cores} 核`);
  if (info.memory_gb) parts.push(`${info.memory_gb}GB 内存`);
  if (info.disk_gb) parts.push(`${info.disk_gb}GB 磁盘`);
  if (withHost && info.local_ip) parts.push(`内网 ${info.local_ip}`);
  return parts.join(" · ");
}

function pcTypeBadge(raw: string | undefined | null): string {
  const code = String(raw ?? "").trim();
  const label = pcTypeLabel(code);
  if (code === "cloud_pc") return `<span class="badge planned">${e(label)}</span>`;
  if (code === "cloud_host") return `<span class="badge published">${e(label)}</span>`;
  if (code === "physical") return `<span class="badge">${e(label)}</span>`;
  return `<span class="muted">${e(label)}</span>`;
}

const CSS = `
:root{--bg:#0a0e13;--panel:#111821;--panel2:#0d141c;--line:#1e2a36;--txt:#e8eef6;--muted:#8b9bb0;--gold:#e9b95c;--green:#43d9a3;--red:#ff7a7a;--blue:#6aa8ff}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(1100px 550px at 15% -10%,#16202b 0%,#0a0e13 55%) fixed;color:var(--txt);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans SC",sans-serif;font-size:14px;line-height:1.55}
a{color:inherit;text-decoration:none}
header{position:sticky;top:0;z-index:10;display:flex;align-items:center;gap:24px;padding:12px 28px;background:rgba(10,14,19,.88);backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;letter-spacing:.3px;white-space:nowrap}
.acct{margin-left:auto;display:flex;align-items:center;gap:8px;white-space:nowrap}
.logo{width:30px;height:30px;border-radius:8px;background:linear-gradient(135deg,#e9b95c,#b97a2b);color:#1a1206;display:grid;place-items:center;font-size:16px;font-weight:800}
nav{display:flex;gap:6px;flex-wrap:wrap}
.navlink{padding:6px 12px;border-radius:999px;color:var(--muted);font-size:13px}
.navlink:hover{color:var(--txt);background:#18222e}
.navlink.active{color:#1a1206;background:var(--gold);font-weight:600}
main{max-width:none;margin:0;padding:20px 28px 48px}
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
.badge.facebook_profile{background:#1877f21f;color:#8ab4ff;border-color:#1877f240}
.badge.facebook_page{background:#43d9a31f;color:var(--green);border-color:#43d9a340}
.badge.instagram{background:#d6297620;color:#ff9ac4;border-color:#d6297640}
.badge.published{background:#43d9a31f;color:var(--green);border-color:#43d9a340}
.badge.draft{background:#e9b95c1a;color:var(--gold);border-color:#e9b95c40}
.badge.planned{background:#6aa8ff1a;color:var(--blue);border-color:#6aa8ff33}
.badge.failed{background:#ff7a7a1a;color:var(--red);border-color:#ff7a7a40}
.badge.pending{background:#e9b95c1a;color:var(--gold);border-color:#e9b95c40}
.badge.provisioning{background:#6aa8ff1a;color:var(--blue);border-color:#6aa8ff33}
.badge.manual{background:#ff7a7a1a;color:var(--red);border-color:#ff7a7a40}
.badge.disabled{background:#64748b22;color:var(--muted);border-color:#64748b44}
.badge.inactive{background:#64748b22;color:var(--muted);border-color:#64748b44}
.badge.active{background:#43d9a31f;color:var(--green);border-color:#43d9a340}
.actions{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;background:#64748b}
.dot.on{background:#22c55e}.dot.warn{background:#f59e0b}.dot.off{background:#ef4444}
.muted{color:var(--muted)}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;word-break:break-all}
.btn{display:inline-block;padding:7px 13px;border-radius:8px;border:1px solid var(--line);background:#18222e;color:var(--txt);cursor:pointer;font-size:13px;font-family:inherit}
.btn:hover{background:#1f2b39}
.btn.primary{background:var(--gold);color:#1a1206;border-color:var(--gold);font-weight:600}
.btn.primary:hover{filter:brightness(1.06)}
.btn.sm{padding:4px 10px;font-size:12px}
.btn.danger{background:#3a1a1e;color:var(--red);border-color:#5a2530}
.btn.danger:hover{background:#4a2026}
.btn:disabled{opacity:.5;cursor:not-allowed}
.dramagrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(208px,1fr));gap:16px;margin-bottom:20px}
.dramacard{position:relative;display:flex;flex-direction:column;background:var(--panel);border:1px solid var(--line);border-radius:14px;overflow:hidden;transition:transform .16s,border-color .16s,box-shadow .16s;color:inherit}
.dramacard:hover{transform:translateY(-2px);border-color:#4a3a1c;box-shadow:0 12px 28px #0007}
.poster{position:relative;aspect-ratio:3/4;background:#0e151d;overflow:hidden}
.poster img{position:relative;z-index:1;width:100%;height:100%;object-fit:cover;display:block}
.poster .ph{position:absolute;inset:0;display:grid;place-items:center;font-size:30px;font-weight:800;color:#3b4a5c;background:radial-gradient(circle at 30% 20%,#243140,#0d141b 72%)}
.poster .share{position:absolute;z-index:2;top:8px;left:8px;background:#0b1016cc;border:1px solid #e9b95c55;color:var(--gold);font-size:11px;font-weight:700;padding:2px 7px;border-radius:999px}
.poster .up{position:absolute;z-index:2;top:8px;right:8px;max-width:96px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;background:#0b1016cc;border:1px solid var(--line);color:var(--muted);font-size:10px;padding:2px 7px;border-radius:999px}
.dramacard .body{padding:10px 12px 12px}
.dramacard .name{font-weight:600;font-size:13px;line-height:1.35;height:2.7em;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.dramacard .sub{color:var(--muted);font-size:11px;margin:4px 0 0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dramacard .foot{display:flex;gap:10px;align-items:center;margin-top:9px;font-size:11px;color:var(--muted)}
.dramacard .foot b{color:var(--txt);font-weight:600}
.detailhead{display:grid;grid-template-columns:196px 1fr;gap:22px;align-items:start;margin:6px 0 18px}
.detailhead .poster{border-radius:12px;border:1px solid var(--line)}
.detailhead h1{margin:0 0 6px;font-size:21px}
.detailhead .pills{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 0}
.pill{font-size:11px;color:var(--muted);border:1px solid var(--line);background:var(--panel2);padding:3px 9px;border-radius:999px}
.searchbar{display:flex;gap:10px;align-items:center;margin-bottom:14px;flex-wrap:wrap}
.searchbar input{max-width:300px}
@media (max-width:720px){.detailhead{grid-template-columns:1fr}.detailhead .poster{max-width:220px}}
input,select,textarea{background:var(--panel2);border:1px solid var(--line);border-radius:8px;color:var(--txt);padding:8px 10px;font-size:13px;width:100%;font-family:inherit}
textarea{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;line-height:1.55;resize:vertical}
label{display:block;font-size:12px;color:var(--muted);margin-bottom:4px}
.formrow{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;align-items:end;margin-bottom:6px}
.formrow.wide{grid-template-columns:1.2fr 1fr 1fr .8fr}
.progress{height:8px;border-radius:999px;background:#0d141c;border:1px solid var(--line);overflow:hidden}
.progress>span{display:block;height:100%;width:0;background:linear-gradient(90deg,#e9b95c,#ffd36e);transition:width .15s}
.filelist{font-size:12px;color:var(--muted);margin-top:6px;line-height:1.7;word-break:break-all}
.uploadbox{margin-top:12px}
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
.hitmark{display:inline-block;margin-left:4px;padding:0 6px;border-radius:999px;font-size:10px;font-weight:700;line-height:16px;color:#1a1206;background:linear-gradient(135deg,#ffd36e,#e9b95c);vertical-align:1px;white-space:nowrap}
.hitpill{color:#1a1206 !important;background:linear-gradient(135deg,#ffd36e,#e9b95c);border-color:transparent !important;font-weight:700}
.tiles{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.tile{background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:12px}
.tile .k{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.5px}
.tile .v{margin-top:4px;font-size:13px;word-break:break-all}
.thumb{height:52px;border-radius:6px;border:1px solid var(--line);display:block}
.mt0{margin-top:0}.mb0{margin-bottom:0}
.livebar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:-4px 0 14px}
.livebar .tag{font-variant-numeric:tabular-nums}
.scope-head{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap;margin-bottom:14px}
.scope-status{font-size:12px;color:var(--gold);border:1px solid #4a3a1c;background:#1b1710;border-radius:999px;padding:4px 12px;white-space:nowrap}
.scope-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.scope-card{display:flex;gap:12px;align-items:flex-start;margin:0;padding:14px 16px;border:1px solid var(--line);border-radius:12px;background:var(--panel2);cursor:pointer;text-transform:none;transition:border-color .15s,background .15s}
.scope-card:hover{border-color:#30445a;background:#101a24}
.scope-card input[type="radio"]{appearance:none;-webkit-appearance:none;flex:0 0 auto;width:18px;height:18px;margin:1px 0 0;padding:0;border:1.5px solid #41566b;border-radius:50%;background:#0a1118;cursor:pointer;position:relative}
.scope-card input[type="radio"]:checked{border-color:var(--gold);background:radial-gradient(circle,var(--gold) 0 5px,#0a1118 5.5px)}
.scope-card:has(input[type="radio"]:checked){border-color:#8f6b2c;background:linear-gradient(135deg,rgba(233,185,92,.10),rgba(13,20,28,.7))}
.scope-body{min-width:0}
.scope-title{display:flex;align-items:center;gap:8px;font-size:14px;font-weight:600;color:var(--txt);line-height:1.4}
.scope-default{color:var(--gold);border-color:#4a3a1c;background:rgba(233,185,92,.08)}
.scope-desc{font-size:12px;color:var(--muted);line-height:1.65;margin-top:5px}
.scope-stats{font-size:11px;color:#a9b8c9;margin-top:9px;font-variant-numeric:tabular-nums}
.scope-stats b{color:var(--txt)}
.scope-foot{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-top:14px;padding-top:12px;border-top:1px solid #16202b}
.scope-foot .muted{font-size:12px}
@media(max-width:760px){.scope-grid{grid-template-columns:1fr}}
html:fullscreen header{display:none}
html:fullscreen main{max-width:none;padding:18px 22px 48px}
html:fullscreen body{background:var(--bg)}
@media(max-width:920px){.kpis{grid-template-columns:1fr 1fr}.grid2{grid-template-columns:1fr}.post{grid-template-columns:1fr}.formrow,.formrow.wide{grid-template-columns:1fr 1fr}.tiles{grid-template-columns:1fr}}
.ms{position:relative;display:inline-block;min-width:220px;vertical-align:bottom}
.ms>summary{list-style:none;cursor:pointer;background:var(--panel2);border:1px solid var(--line);border-radius:8px;padding:8px 10px;color:var(--txt);font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ms>summary::-webkit-details-marker{display:none}
.ms[open]>summary{border-color:var(--gold)}
.ms .ms-panel{position:absolute;z-index:30;top:calc(100% + 6px);left:0;min-width:100%;max-height:240px;overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:8px 10px;box-shadow:0 10px 30px rgba(0,0,0,.45)}
.ms label{display:flex;align-items:center;gap:8px;padding:4px 2px;font-size:13px;white-space:nowrap}
`;

const JS = `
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

if (location.hash === '#package') {
  var pkg = document.getElementById('package');
  if (pkg && pkg.tagName === 'DETAILS') pkg.open = true;
}

(function () {
  var KEY = 'wp_dash_autorefresh';
  var ZKEY = 'wp_dash_zoom_v2';
  var LEVELS = [1, 1.25, 1.5, 1.75, 2, 2.5, 3];
  var zoom = parseFloat(localStorage.getItem(ZKEY) || '1');
  if (LEVELS.indexOf(zoom) < 0) zoom = 1;
  var on = localStorage.getItem(KEY) !== '0';
  var total = 600;
  var left = 600;
  function bar() { return document.querySelector('[data-autorefresh]'); }
  function applyZoom() {
    var m = document.querySelector('main');
    if (m) {
      m.style.zoom = zoom;
      m.style.maxWidth = zoom > 1 ? 'none' : '';
      if (m.classList.contains('dash-main')) {
        var hd = document.querySelector('header');
        var hh = hd ? hd.offsetHeight : 60;
        m.style.height = Math.max(320, (window.innerHeight - hh) / zoom) + 'px';
      }
    }
    var b = bar();
    var lb = b && b.querySelector('[data-zoom-label]');
    if (lb) lb.textContent = Math.round(zoom * 100) + '%';
  }
  function paint() {
    var b = bar();
    if (!b) return;
    var label = b.querySelector('[data-af-label]');
    var toggle = b.querySelector('[data-af-toggle]');
    if (label) label.textContent = on ? (left + ' 秒后自动刷新') : '自动刷新已暂停';
    if (toggle) toggle.textContent = on ? '暂停刷新' : '开启刷新';
  }
  var pageIdx = 0;
  var pagerGo = null;
  function bindPager() {
    var track = document.querySelector('[data-dash-track]');
    if (!track) { pagerGo = null; return; }
    var screens = track.children.length || 1;
    var label = document.querySelector('[data-dash-label]');
    var prev = document.querySelector('[data-dash-prev]');
    var next = document.querySelector('[data-dash-next]');
    function go(i) {
      pageIdx = Math.max(0, Math.min(screens - 1, i));
      track.style.transform = 'translateX(-' + (pageIdx * 100) + '%)';
      if (label) label.textContent = (pageIdx + 1) + ' / ' + screens;
      if (prev) prev.disabled = pageIdx === 0;
      if (next) next.disabled = pageIdx >= screens - 1;
    }
    if (prev) prev.onclick = function () { go(pageIdx - 1); };
    if (next) next.onclick = function () { go(pageIdx + 1); };
    pagerGo = function (delta) { go(pageIdx + delta); };
    go(pageIdx);
  }
  function bind() {
    var b = bar();
    if (!b) return;
    total = parseInt(b.getAttribute('data-autorefresh'), 10) || 600;
    var toggle = b.querySelector('[data-af-toggle]');
    var fsBtn = b.querySelector('[data-fs]');
    if (toggle) toggle.onclick = function () {
      on = !on;
      localStorage.setItem(KEY, on ? '1' : '0');
      left = total;
      paint();
    };
    if (fsBtn) fsBtn.onclick = function () {
      if (document.fullscreenElement) { document.exitFullscreen(); }
      else if (document.documentElement.requestFullscreen) { document.documentElement.requestFullscreen(); }
    };
    var zoomOut = b.querySelector('[data-zoom-out]');
    var zoomIn = b.querySelector('[data-zoom-in]');
    function step(d) {
      var i = LEVELS.indexOf(zoom);
      if (i < 0) i = LEVELS.indexOf(2);
      i = Math.min(LEVELS.length - 1, Math.max(0, i + d));
      zoom = LEVELS[i];
      localStorage.setItem(ZKEY, String(zoom));
      applyZoom();
    }
    if (zoomOut) zoomOut.onclick = function () { step(-1); };
    if (zoomIn) zoomIn.onclick = function () { step(1); };
    applyZoom();
    paint();
    bindPager();
  }
  // 局部刷新，避免整页 reload 导致全屏退出
  function refresh() {
    fetch(location.href, { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.text() : ''; })
      .then(function (html) {
        if (!html) return;
        var doc = new DOMParser().parseFromString(html, 'text/html');
        var next = doc.querySelector('main');
        var cur = document.querySelector('main');
        if (next && cur) { cur.innerHTML = next.innerHTML; bind(); }
      })
      .catch(function () { location.reload(); });
  }
  setInterval(function () {
    if (!on || document.hidden) return;
    left -= 1;
    if (left > 0) { paint(); return; }
    left = total;
    refresh();
  }, 1000);
  window.addEventListener('resize', applyZoom);
  document.addEventListener('keydown', function (ev) {
    var tag = document.activeElement && document.activeElement.tagName;
    if (!pagerGo || tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
    if (ev.key === 'ArrowRight') { ev.preventDefault(); pagerGo(1); }
    else if (ev.key === 'ArrowLeft') { ev.preventDefault(); pagerGo(-1); }
  });
  bind();
})();
`;

/** 服务端登记新剧 / 剧集详情页共用的素材上传脚本。 */
const EPISODE_UPLOAD_JS = `
var WP_VIDEO_RE = /\\.(mp4|mov|webm|m4v)$/i;
var WP_IMAGE_RE = /\\.(jpg|jpeg|png|webp)$/i;
var WP_MAX_COVER = 10 * 1024 * 1024;
var WP_MAX_VIDEO = 90 * 1024 * 1024;
function wpBytes(n) {
  if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
  if (n >= 1024) return (n / 1024).toFixed(0) + ' KB';
  return n + ' B';
}
function wpEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function (ch) {
    return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch];
  });
}
function wpSortFiles(files) {
  return Array.prototype.slice.call(files || []).sort(function (a, b) {
    return String(a.name || '').localeCompare(String(b.name || ''), 'zh-CN', { numeric: true, sensitivity: 'base' });
  });
}
function wpUploadAsset(episodeId, role, file, onProgress) {
  return new Promise(function (resolve, reject) {
    var url = '/episodes/' + episodeId + '/assets?role=' + encodeURIComponent(role) +
      '&name=' + encodeURIComponent(file.name || '');
    var xhr = new XMLHttpRequest();
    xhr.open('POST', url);
    xhr.setRequestHeader('Content-Type', file.type || 'application/octet-stream');
    if (xhr.upload) {
      xhr.upload.onprogress = function (ev) {
        if (ev.lengthComputable && onProgress) onProgress(ev.loaded, ev.total);
      };
    }
    xhr.onload = function () {
      var data = null;
      try { data = JSON.parse(xhr.responseText || '{}'); } catch (err) { data = null; }
      if (xhr.status >= 200 && xhr.status < 300 && data && data.ok) return resolve(data);
      var msg = data && data.error ? data.error : ('上传失败（HTTP ' + xhr.status + '）');
      if (xhr.status === 413) msg = '文件过大，超过服务器单次上传限制（单文件请控制在 90MB 以内）';
      reject(new Error(msg));
    };
    xhr.onerror = function () { reject(new Error('上传中断，请检查网络后重试')); };
    xhr.ontimeout = function () { reject(new Error('上传超时，请重试')); };
    xhr.send(file);
  });
}
function wpValidatePicked(cover, videos) {
  if (cover) {
    if (!WP_IMAGE_RE.test(cover.name)) throw new Error('封面仅支持 JPG / PNG / WebP 图片');
    if (cover.size > WP_MAX_COVER) throw new Error('封面图片不能超过 10MB');
  }
  for (var i = 0; i < videos.length; i++) {
    var f = videos[i];
    if (!WP_VIDEO_RE.test(f.name)) throw new Error('不支持的视频格式：' + f.name + '（仅支持 mp4 / mov / webm / m4v）');
    if (f.size > WP_MAX_VIDEO) throw new Error('视频 ' + f.name + ' 超过 90MB，请压缩后再上传');
  }
}
`;

export function e(value: unknown): string {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function platformBadge(platform: string): string {
  const labels: Record<string, string> = {
    facebook: "FB 公共主页",
    facebook_profile: "FB 个人（仅建页）",
    facebook_page: "FB 主页（已建）",
    instagram: "Instagram",
  };
  return `<span class="badge ${e(platform)}">${e(labels[platform] ?? platform)}</span>`;
}

export function statusBadge(status: string): string {
  const labels: Record<string, string> = {
    planned: "待生成",
    generated: "已生成",
    draft: "待发布",
    published: "已发布",
    duplicate: "重复视频（待删除）",
    failed: "发布失败",
  };
  return `<span class="badge ${e(status)}">${e(labels[status] ?? status)}</span>`;
}

export function humanSize(n: number): string {
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`;
  if (n >= 1024 ** 2) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${n} B`;
}

export function page(title: string, active: string, body: string, user?: User | null): string {
  const isAdmin = user?.role === "admin";
  const isFinance = user?.role === "finance";
  const nav = isFinance
    ? ""
    : NAV.map(
        ([href, label]) =>
          `<a class="navlink${href === active ? " active" : ""}" href="${href}">${label}</a>`,
      ).join("");
  const roleLinks = isAdmin
      ? `<a class="navlink${active === "/admin/data" ? " active" : ""}" href="/admin/data">全部数据</a>` +
        `<a class="navlink${active === "/admin/users" ? " active" : ""}" href="/admin/users">用户</a>` +
        `<a class="navlink${active === "/admin/subscriptions" ? " active" : ""}" href="/admin/subscriptions">订阅订单</a>` +
        `<a class="navlink${active === "/admin/agents" ? " active" : ""}" href="/admin/agents">代理商</a>` +
        `<a class="navlink${active === "/admin/cloud-pcs" ? " active" : ""}" href="/admin/cloud-pcs">云电脑</a>` +
        `<a class="navlink${active === "/audit" ? " active" : ""}" href="/audit">操作审计</a>` +
        `<a class="navlink${active === "/recycle-bin" ? " active" : ""}" href="/recycle-bin">回收站</a>`
      : isFinance
        ? `<a class="navlink${active === "/admin/subscriptions" ? " active" : ""}" href="/admin/subscriptions">订阅订单</a>` +
          `<a class="navlink${active === "/audit" ? " active" : ""}" href="/audit">财务审计</a>`
        : user && user.role === "agent"
          ? '<a class="navlink" href="/agent">代理中心</a>'
          : "";
  const account = user
    ? `<div class="acct"><span class="tag">${e(user.name || user.email)}</span>` +
      `<a class="navlink" href="/download">客户端下载</a>` +
      (isFinance
        ? ""
        : `<a class="navlink${active === "/subscription" ? " active" : ""}" href="/subscription">订阅授权</a>` +
          `<a class="navlink${active === "/cloud-pcs" ? " active" : ""}" href="/cloud-pcs">我的云电脑</a>`) +
      `<a class="navlink${active === "/settings" ? " active" : ""}" href="/settings">设置</a>` +
      roleLinks +
      '<form method="post" action="/logout" style="display:inline">' +
      '<button class="btn sm" type="submit">退出</button></form></div>'
    : "";
  const adminHint =
    isAdmin && active !== "/admin/data" && active !== "/audit" && !active.startsWith("/admin/")
      ? `<div class="card" style="padding:10px 14px;border-color:#4a3a1c;background:#1a1710;margin-bottom:14px">` +
        `管理员账号：当前页面仅展示本人名下数据；` +
        `<a href="/admin/data" style="color:var(--gold);font-weight:600">前往「全部数据」查看所有租户</a>。` +
        `</div>`
      : "";
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${e(title)} · 海外短剧分发</title>
<style>${CSS}</style>
</head>
<body>
<header>
  <a class="brand" href="/"><span class="logo">發</span><span>海外短剧分发</span></a>
  <nav>${nav}</nav>
  ${account}
</header>
<main${active === "/" ? ' class="dash-main"' : ""}>
${adminHint}
${body}
</main>
<script>${JS}</script>
</body>
</html>`;
}

function envStatus(env: Env): Array<[string, boolean]> {
  const items: Array<[string, string]> = [
    ["META_PAGE_ID", "Facebook 主页 ID"],
    ["META_PAGE_ACCESS_TOKEN", "Facebook 主页令牌"],
    ["META_APP_ID", "Meta 应用 ID"],
    ["META_APP_SECRET", "Meta 应用密钥"],
    ["IG_BUSINESS_ACCOUNT_ID", "Instagram 商业账户 ID"],
    ["YD_ACCOUNT", "王牌智媒账号"],
  ];
  const raw = env as unknown as Record<string, unknown>;
  return items.map(([key]) => [key, Boolean(raw[key])]);
}

// ---------------------------------------------------------------- 看板
export async function viewDashboard(env: Env, user: User): Promise<string> {
  const db = env.DB;
  const userId = user.id;
  const s = await computeStats(db, userId);
  const d = todayStr();
  const recent = await db
    .prepare(
      "SELECT k.ts, k.ua, k.country, k.city, k.colo, l.code, a.platform, a.name AS account_name FROM clicks k" +
        " JOIN links l ON k.link_id=l.id LEFT JOIN accounts a ON l.account_id=a.id" +
        " WHERE k.user_id=? ORDER BY k.id DESC LIMIT 8",
    )
    .bind(userId)
    .all<{
      ts: string;
      ua: string | null;
      country: string | null;
      city: string | null;
      colo: string | null;
      code: string;
      platform: string | null;
      account_name: string | null;
    }>();
  const plans = await db
    .prepare(
      "SELECT p.*, a.name AS account_name FROM plans p JOIN accounts a ON p.account_id=a.id" +
        " WHERE p.user_id=? AND p.scheduled_at LIKE ? ORDER BY p.scheduled_at",
    )
    .bind(userId, d + "%")
    .all<Plan & { account_name: string }>();
  const posts = await db
    .prepare("SELECT plan_id, status FROM posts WHERE user_id=?")
    .bind(userId)
    .all<{ plan_id: number; status: string }>();
  const links = await db
    .prepare(
      "SELECT l.*, a.name AS account_name, (SELECT COUNT(*) FROM clicks k WHERE k.link_id=l.id) AS clicks," +
        " (SELECT COUNT(*) FROM clicks k WHERE k.link_id=l.id AND substr(k.ts,1,10)=?) AS today_clicks" +
        " FROM links l LEFT JOIN accounts a ON l.account_id=a.id WHERE l.user_id=?" +
        " ORDER BY clicks DESC, l.id DESC LIMIT 20",
    )
    .bind(d, userId)
    .all<{ code: string; kind: string; account_name: string | null; clicks: number; today_clicks: number }>();
  const machines = await db
    .prepare(
      "SELECT cs.machine, cs.version, cs.speed, cs.last_error, cs.last_publish_at," +
        " cs.updated_at, cs.pages, cs.role, cs.last_ip, cs.last_country, cs.last_city, cs.last_colo," +
        " COALESCE(c.pc_type,'') AS pc_type, COALESCE(c.pc_info,'') AS pc_info," +
        " (SELECT COUNT(*) FROM accounts a WHERE a.user_id=cs.user_id AND a.machine=cs.machine" +
        "   AND a.status='active' AND a.platform IN ('facebook','facebook_page')) AS accounts," +
        " (SELECT COUNT(*) FROM posts p JOIN accounts a ON p.account_id=a.id" +
        "   WHERE p.user_id=cs.user_id AND a.machine=cs.machine" +
        "   AND p.status IN ('draft','failed')) AS pending," +
        " (SELECT COUNT(*) FROM posts p JOIN accounts a ON p.account_id=a.id" +
        "   WHERE p.user_id=cs.user_id AND a.machine=cs.machine AND p.status='published'" +
        "   AND substr(p.published_at,1,10)=?) AS published_today," +
        " (SELECT COUNT(*) FROM posts p JOIN accounts a ON p.account_id=a.id" +
        "   WHERE p.user_id=cs.user_id AND a.machine=cs.machine AND p.status='failed') AS failed" +
        " FROM client_status cs LEFT JOIN clients c ON c.id=cs.client_id" +
        " WHERE cs.user_id=? ORDER BY cs.updated_at DESC LIMIT 100",
    )
    .bind(d, userId)
    .all<{
      machine: string;
      version: string;
      accounts: number;
      pending: number;
      published_today: number;
      failed: number;
      speed: string;
      last_error: string;
      last_publish_at: string;
      updated_at: string;
      pages: string;
      role: string;
      last_ip: string;
      last_country: string;
      last_city: string;
      last_colo: string;
      pc_type: string;
      pc_info: string;
    }>();
  const machineAgeMin = (iso: string): number => {
    const t = new Date(iso).getTime();
    return Number.isFinite(t) ? (Date.now() - t) / 60000 : 99999;
  };
  const shownMachines = machines.results.filter((r) => machineAgeMin(r.updated_at) <= 48 * 60);
  const onlineMachines = shownMachines.filter((r) => machineAgeMin(r.updated_at) <= 10).length;

  const postStatus = new Map(posts.results.map((r) => [r.plan_id, r.status]));
  const gaps = await computeMaterialGaps(db, env.ASSETS, userId);
  const gapAlerts = gaps.filter((g) => g.remaining < g.need);

  const pageJobList = await db
    .prepare(
      "SELECT j.id,j.name,j.status,j.attempts,j.error,j.verify_note,j.created_at,j.page_url," +
        " a.name AS account_name FROM page_jobs j JOIN accounts a ON a.id=j.account_id" +
        " WHERE j.user_id=? ORDER BY j.id DESC LIMIT 8",
    )
    .bind(userId)
    .all<{
      id: number;
      name: string;
      status: string;
      attempts: number;
      error: string;
      verify_note: string;
      created_at: string;
      page_url: string;
      account_name: string;
    }>();
  const pagePendingRow = await db
    .prepare(
      "SELECT COUNT(*) AS c FROM page_jobs WHERE user_id=? AND status IN ('queued','creating','verify_required')",
    )
    .bind(userId)
    .first<{ c: number }>();
  const pagePending = Number(pagePendingRow?.c ?? 0);
  const pageStatusText = (status: string): string => {
    const map: Record<string, string> = {
      queued: "排队中",
      creating: "建页中",
      verify_required: "待人工验证",
      created: "已创建",
      failed: "失败",
    };
    const color =
      status === "created"
        ? "var(--green)"
        : status === "queued" || status === "creating"
          ? "var(--gold)"
          : "var(--red)";
    return `<span style="color:${color}">${e(map[status] ?? status)}</span>`;
  };
  const pageJobRows =
    pageJobList.results
      .map(
        (r) =>
          `<tr><td>${e(r.account_name)}</td><td>${e(r.name)}</td>` +
          `<td>${pageStatusText(r.status)}</td><td>${r.attempts}</td>` +
          `<td class="mono">${e(fmtOrDash(r.created_at))}</td>` +
          `<td class="muted" style="max-width:240px">${e(
            r.error || r.verify_note || (r.page_url ? r.page_url : "-"),
          )}</td></tr>`,
      )
      .join("") ||
    '<tr><td colspan="6" class="muted">还没有建页任务。个人号绑定本机并激活后，服务端全天自动排队建页。</td></tr>';

  const rows =
    recent.results
      .map(
        (r) =>
          `<tr><td>${platformBadge(r.platform ?? "")}</td><td>${e(r.account_name ?? "-")}</td>` +
          `<td class="mono">${e(fmtOrDash(r.ts))}</td>` +
          `<td class="mono">${e([r.country, r.city, r.colo].filter(Boolean).join(" · ") || "-")}</td>` +
          `<td class="muted" style="max-width:220px">${e((r.ua ?? "").slice(0, 60))}</td></tr>`,
      )
      .join("") || '<tr><td colspan="5" class="muted">还没有点击。可点下方「模拟一次点击」查看数据链路。</td></tr>';

  const planRows =
    plans.results
      .map(
        (p) =>
          `<tr><td class="mono">${e(p.scheduled_at.slice(11, 16))}</td><td>${platformBadge(p.platform)}</td>` +
          `<td>${e(p.account_name)}</td><td>${statusBadge(postStatus.get(p.id) ?? "planned")}</td></tr>`,
      )
      .join("") || '<tr><td colspan="4" class="muted">今日没有计划。</td></tr>';

  const linkRows = links.results
    .map(
      (l) =>
        `<tr><td class="mono">${e(l.code)}</td><td>${e(l.kind === "episode" ? "推广" : "APP")}</td>` +
        `<td>${e(l.account_name ?? "-")}</td><td class="mono muted">/l/${e(l.code)}</td>` +
        `<td><strong>${l.clicks}</strong></td><td>${l.today_clicks}</td>` +
        `<td><a class="btn sm" href="/l/${e(l.code)}" target="_blank" rel="noopener">打开</a></td></tr>`,
    )
    .join("");

  const accRows =
    s.by_account
      .map(
        (r) =>
          `<tr><td>${platformBadge(r.platform)}</td><td>${e(r.name)}</td>` +
          `<td>${r.published}</td><td>${r.clicks}</td></tr>`,
      )
      .join("") || '<tr><td colspan="4" class="muted">还没有主页。</td></tr>';

  const epRows =
    s.by_episode
      .map(
        (r) =>
          `<tr><td>${e(r.title)}</td>` +
          `<td>${r.published}</td><td>${r.clicks}</td></tr>`,
      )
      .join("") || '<tr><td colspan="3" class="muted">还没有登记剧集。</td></tr>';

  const metricText = (v: number | null) =>
    v == null ? '<span class="muted">-</span>' : String(v);
  const postRows =
    s.by_post
      .map(
        (p) =>
          `<tr><td>${e(p.title)}<div class="muted mono">EP${String(p.part).padStart(2, "0")}</div></td>` +
          `<td>${e(p.account_name)}</td>` +
          `<td class="mono">${e(fmtOrDash(p.published_at || p.scheduled_at || ""))}</td>` +
          `<td><strong>${p.clicks}</strong></td>` +
          `<td>${metricText(p.likes)}</td><td>${metricText(p.comments)}</td>` +
          `<td>${metricText(p.shares)}</td><td>${metricText(p.views)}</td>` +
          `<td>${
            p.post_url
              ? `<a class="btn sm" href="${e(p.post_url)}" target="_blank" rel="noopener">帖子</a>`
              : '<span class="muted">-</span>'
          }</td></tr>`,
      )
      .join("") ||
    '<tr><td colspan="9" class="muted">还没有按帖归因的点击或互动数据；新发布的帖子会自动采集。</td></tr>';
  const unattributedClicks = Math.max(0, s.total_clicks - s.post_clicks);

  const machineRows =
    shownMachines
      .map((r) => {
        const age = machineAgeMin(r.updated_at);
        const state = age <= 10 ? ["on", "在线"] : age <= 30 ? ["warn", "延迟"] : ["off", "离线"];
        const offline = age > 30;
        const stale = "机器已离线，过期上报信息已清空";
        const speed = offline ? "" : r.speed;
        const err = offline ? "" : r.last_error;
        const place = [r.last_country, r.last_city].filter(Boolean).join(" · ");
        const location = offline
          ? ""
          : `${place}${place && r.last_colo ? " / " : ""}${r.last_colo}`;
        return (
          `<tr><td>${e(r.machine)}<div class="muted mono">${e(r.role || "publish")}</div></td>` +
          `<td><span class="dot ${state[0]}"></span>${state[1]}</td>` +
          `<td class="mono">${e(r.version || "-")}</td>` +
          `<td>${pcTypeBadge(r.pc_type)}<div class="muted" style="font-size:11px;max-width:240px" title="${e(
            pcSpecText(r.pc_info, true) || "客户端尚未上报电脑配置",
          )}">${e(pcSpecText(r.pc_info) || "未上报")}</div></td>` +
          `<td class="mono">${e(r.last_ip || "-")}${
            location
              ? `<div style="font-size:12px;color:#b9c7d8;margin-top:2px">${e(location)}</div>`
              : ""
          }</td>` +
          `<td>${r.accounts}</td><td>${r.pending}</td><td>${r.published_today}</td>` +
          `<td>${r.failed}</td>` +
          `<td class="muted" style="max-width:220px" title="${e(speed || stale)}">${e(speed || (offline ? "已清空" : "-"))}</td>` +
          `<td class="muted" style="max-width:260px" title="${e(err || stale)}">${e(err ? err.slice(0, 50) : offline ? "已清空" : "-")}</td>` +
          `<td class="mono">${e(fmtOrDash(r.updated_at))}</td></tr>`
        );
      })
      .join("") ||
    '<tr><td colspan="12" class="muted">还没有客户端上报，启动客户端后约 10 秒出现。</td></tr>';

  const clientPageRows =
    shownMachines
      .flatMap((m) => {
        if (machineAgeMin(m.updated_at) > 30) return [];
        let list: Array<{ name?: string; url?: string; platform?: string; status?: string }> = [];
        try {
          const parsed = JSON.parse(m.pages || "[]");
          if (Array.isArray(parsed)) list = parsed;
        } catch {
          list = [];
        }
        const platformText = (p: string) =>
          p === "facebook_profile" ? "FB 个人主页" : p === "facebook_page" ? "FB 主页" : p || "-";
        return list.map(
          (p) =>
            `<tr><td>${e(m.machine)}</td><td>${e(p.name || "-")}</td>` +
            `<td class="mono" style="max-width:260px">${e(p.url || "-")}</td>` +
            `<td>${e(platformText(p.platform || ""))}</td>` +
            `<td>${e(p.status || "-")}</td>` +
            `<td class="mono">${e(fmtOrDash(m.updated_at))}</td></tr>`,
        );
      })
      .join("") || '<tr><td colspan="6" class="muted">还没有客户端上报主页信息。</td></tr>';

  const envRows = envStatus(env)
    .map(
      ([key, ok]) =>
        `<li><span class="mono">${e(key)}</span>` +
        `<span class="${ok ? "ok" : "miss"}">${ok ? "已配置" : "未配置"}</span></li>`,
    )
    .join("");

  const todayPlanIds = new Set(plans.results.map((p) => p.id));
  const planPosts = posts.results.filter((p) => todayPlanIds.has(p.plan_id));
  const postStatusCount = (status: string) => planPosts.filter((p) => p.status === status).length;
  const planStat = {
    total: plans.results.length,
    waiting: plans.results.filter((p) => p.status === "planned").length,
    generated: plans.results.filter((p) => p.status === "generated").length,
    published: plans.results.filter((p) => p.status === "published").length,
    draft: postStatusCount("draft"),
    failed: postStatusCount("failed"),
  };

  const body = `
<style>
body{overflow:hidden}
main.dash-main{max-width:none;padding:8px 16px 6px;display:flex;flex-direction:column;gap:8px;height:calc(100vh - 64px);font-size:18px}
main.dash-main th,main.dash-main .tag,main.dash-main .badge,main.dash-main .kpi .hint,main.dash-main .tile .k{font-size:14px}
main.dash-main .mono,main.dash-main .kpi .label,main.dash-main .btn.sm,main.dash-main .envlist li{font-size:15px}
main.dash-main .sub,main.dash-main .tile .v{font-size:16px}
main.dash-main h1{font-size:28px}
main.dash-main h2{font-size:18px}
main.dash-main .kpi .val{font-size:26px;color:var(--txt)}
main.dash-main .kpis{grid-template-columns:repeat(12,1fr);gap:8px}
main.dash-main .kpi{padding:10px 12px}
main.dash-main .kpi.plan{background:var(--panel2)}
main.dash-main .kpi.plan .val{font-size:24px}
main.dash-main .kpi .val.warn{color:var(--gold)}
main.dash-main .kpi .val.ok{color:var(--green)}
main.dash-main .kpi .val.bad{color:var(--red)}
main.dash-main .kpi .val.zero{color:var(--muted)}
main.dash-main [style*="font-size:11px"]{font-size:14px!important}
main.dash-main [style*="font-size:12px"]{font-size:15px!important}
.dash-top{display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.dash-top h1{margin:0}
.dash-top .sub{margin:0}
.dash-top .livebar{margin:0 0 0 auto}
.dash-view{flex:1;min-height:0;overflow:hidden}
.dash-track{display:flex;height:100%;transition:transform .35s ease;will-change:transform}
.dash-screen{flex:0 0 100%;height:100%;overflow-y:auto;padding-right:4px;display:grid;gap:10px;align-content:start}
.dash-main .card{margin:0}
.dash-main td{padding:6px 8px}
.dash-main .kpis{margin:0}
.dash-grid{display:grid;gap:10px;grid-template-columns:repeat(3,1fr);align-items:start}
.dash-grid .span2{grid-column:span 2}
.dash-grid .span3{grid-column:span 3}
.dash-nav{display:flex;align-items:center;justify-content:center;gap:10px;padding:2px 0 0}
.dash-nav .tag{min-width:60px;text-align:center}
@media(max-width:1100px){.dash-grid{grid-template-columns:1fr}.dash-grid .span2,.dash-grid .span3{grid-column:auto}}
</style>
<div class="dash-top">
  <h1>运营看板</h1>
  <div class="sub">多剧分发 · 短链按「主页 × 剧」归因 · 数值颜色：白=常规 金=待处理 绿=正常 红=异常</div>
  <div class="livebar" data-autorefresh="600">
    <span class="tag" data-af-label>600 秒后自动刷新</span>
    <button class="btn sm" type="button" data-af-toggle>暂停刷新</button>
    <button class="btn sm" type="button" data-fs>全屏查看</button>
    <span style="display:inline-flex;gap:6px;align-items:center">
      <button class="btn sm" type="button" data-zoom-out>A−</button>
      <span class="tag" data-zoom-label>100%</span>
      <button class="btn sm" type="button" data-zoom-in>A+</button>
    </span>
  </div>
</div>
<div class="dash-view">
<div class="dash-track" data-dash-track>
<section class="dash-screen">
<div class="kpis">
  <div class="kpi"><div class="label">今日点击</div><div class="val">${s.today_clicks}</div>
    <div class="hint">短链真实入库</div></div>
  <div class="kpi"><div class="label">累计点击</div><div class="val">${s.total_clicks}</div>
    <div class="hint">全部主页合计</div></div>
  <div class="kpi"><div class="label">已发布内容</div><div class="val">${s.published_total}</div>
    <div class="hint">今日 ${s.published_today} 条</div></div>
  <div class="kpi"><div class="label">在线客户端</div><div class="val ${onlineMachines ? "ok" : "bad"}">${onlineMachines}</div>
    <div class="hint">共 ${machines.results.length} 台</div></div>
  <div class="kpi plan"><div class="label">今日计划</div><div class="val">${planStat.total}</div></div>
  <div class="kpi plan"><div class="label">待生成文案</div><div class="val ${planStat.waiting ? "warn" : "zero"}">${planStat.waiting}</div></div>
  <div class="kpi plan"><div class="label">已生成</div><div class="val">${planStat.generated}</div></div>
  <div class="kpi plan"><div class="label">待发布</div><div class="val ${planStat.draft ? "warn" : "zero"}">${planStat.draft}</div></div>
  <div class="kpi plan"><div class="label">今日已发</div><div class="val ${planStat.published ? "ok" : "zero"}">${planStat.published}</div></div>
  <div class="kpi plan"><div class="label">失败</div><div class="val ${planStat.failed ? "bad" : "zero"}">${planStat.failed}</div></div>
  <div class="kpi plan"><div class="label">素材缺口</div><div class="val ${gapAlerts.length ? "bad" : "zero"}">${gapAlerts.length}</div></div>
  <div class="kpi plan"><div class="label">待建主页</div><div class="val ${pagePending ? "warn" : "zero"}">${pagePending}</div></div>
</div>
<div class="card">
  <h2>转化漏斗（按帖归因）</h2>
  <div class="tiles" style="grid-template-columns:repeat(4,1fr)">
    <div class="tile"><div class="k">已发布内容</div><div class="v">${s.published_total}</div></div>
    <div class="tile"><div class="k">帖子点击</div><div class="v">${s.post_clicks}</div>
      <div class="meta muted">带 ?p= 的短链点击</div></div>
    <div class="tile"><div class="k">APP 点击</div><div class="v">${s.app_clicks}</div>
      <div class="meta muted">正文里的下载短链</div></div>
    <div class="tile"><div class="k">未归因点击</div><div class="v">${unattributedClicks}</div>
      <div class="meta muted">历史帖与合集链接</div></div>
  </div>
  <div class="actions" style="margin-top:8px"><a class="btn sm" href="/queue">去发布队列</a><a class="btn sm" href="/account-plans">查看运营计划</a></div>
</div>
<div class="card" id="machines">
  <h2>客户端机器</h2>
  <div class="muted" style="font-size:12px;margin-bottom:8px">主页 / 待发 / 今日已发 / 失败由服务端实时统计（主页只计可用于发布的公共主页）；版本、FB 网络、最近错误与在线状态来自客户端上报（5 分钟一次，10 分钟内算在线）。</div>
  <div style="overflow-x:auto">
  <table><thead><tr><th>机器</th><th>状态</th><th>版本</th><th>电脑类型 / 配置</th><th>IP / 位置</th><th>主页</th><th>待发</th><th>今日已发</th><th>失败</th><th>FB 网络</th><th>最近错误</th><th>更新时间</th></tr></thead>
  <tbody>${machineRows}</tbody></table>
  </div>
  <div class="muted" style="font-size:11px;margin-top:6px">离线超过 30 分钟的机器不再展示旧的网络与错误信息；超过 48 小时未上报的机器自动隐藏。</div>
  <div class="hr"></div>
  <h2>素材状态</h2>
  ${gapAlerts.length
    ? `<div class="muted" style="font-size:12px;margin-bottom:8px">未来 7 天需求超过可追更集数，需尽快补素材或调整模板。</div>
  <table><thead><tr><th>账号</th><th>可追更</th><th>7 天需求</th><th>缺口</th></tr></thead><tbody>` +
      gapAlerts
        .map(
          (g) =>
            `<tr><td>${e(g.account_name)}<div class="muted mono" style="font-size:11px">${e(g.machine || "-")}</div></td>` +
            `<td>${g.remaining}</td><td>${g.need}</td>` +
            `<td style="color:var(--red)">${Math.max(0, g.need - g.remaining)}</td></tr>`,
        )
        .join("") +
      `</tbody></table>`
    : '<div class="muted" style="font-size:12px">未来 7 天素材充足，无缺口。</div>'}
</div>
</section>
<section class="dash-screen">
<div class="dash-grid">
<div class="card span3">
  <h2>客户端主页（本机登记）</h2>
  <div class="muted" style="font-size:12px;margin-bottom:8px">仅展示各客户端本机登录/创建的主页；要参与服务端规划与发布，需在客户端点「同步账号并绑定本机」。</div>
  <div style="overflow-x:auto">
  <table><thead><tr><th>机器</th><th>主页名称</th><th>主页链接</th><th>类型</th><th>本地状态</th><th>上报时间</th></tr></thead>
  <tbody>${clientPageRows}</tbody></table>
  </div>
</div>
<div class="card span2">
  <h2>最近点击</h2>
  <table><thead><tr><th>平台</th><th>主页</th><th>时间</th><th>地区 / 节点</th><th>User-Agent</th></tr></thead>
  <tbody>${rows}</tbody></table>
  <div class="actions">
    <form method="post" action="/demo/click"><button class="btn sm" type="submit">模拟一次点击</button></form>
  </div>
</div>
<div class="card">
  <h2>今日发布计划</h2>
  <table><thead><tr><th>时间</th><th>平台</th><th>主页</th><th>状态</th></tr></thead>
  <tbody>${planRows}</tbody></table>
  <div class="actions"><a class="btn sm" href="/queue">去发布队列</a><a class="btn sm" href="/queue#package">查看发布包</a></div>
</div>
<div class="card">
  <h2>按主页归因</h2>
  <table><thead><tr><th>平台</th><th>主页</th><th>已发布</th><th>点击</th></tr></thead>
  <tbody>${accRows}</tbody></table>
</div>
<div class="card span2">
  <h2>短链点击排行</h2>
  <table><thead><tr><th>代码</th><th>类型</th><th>归属主页</th><th>路径</th><th>累计点击</th><th>今日</th><th></th></tr></thead>
  <tbody>${linkRows}</tbody></table>
</div>
<div class="card">
  <h2>分剧表现</h2>
  <table><thead><tr><th>剧集</th><th>已发布</th><th>点击</th></tr></thead>
  <tbody>${epRows}</tbody></table>
</div>
<div class="card">
  <h2>按帖归因</h2>
  <div class="muted" style="font-size:12px;margin-bottom:8px">点击数来自带 ?p= 的短链；赞/评/享/看在客户端采集到帖子链接后抓取（每 6 小时最多一次）。</div>
  <table><thead><tr><th>剧集</th><th>主页</th><th>时间</th><th>点击</th><th>赞</th><th>评</th><th>享</th><th>看</th><th></th></tr></thead>
  <tbody>${postRows}</tbody></table>
</div>
<div class="card">
  <h2>主页创建</h2>
  <div class="muted" style="font-size:12px;margin-bottom:8px">个人号绑定本机后自动排队建公共主页；触发验证码会停下等人工，建页成功后自动挂默认运营计划模板并静养 24–48 小时，之后按主页年龄阶梯逐步放量。</div>
  <table><thead><tr><th>个人号</th><th>目标主页</th><th>状态</th><th>尝试</th><th>时间</th><th>说明</th></tr></thead>
  <tbody>${pageJobRows}</tbody></table>
</div>
<div class="card">
  <h2>平台 API 接入状态</h2>
  <ul class="envlist">${envRows}</ul>
</div>
<div class="card">
  <h2>真实素材与链接</h2>
  <div class="meta muted" style="font-size:12px;line-height:1.9">
    推广短链：<span class="mono">${e(PROMO_URL)}</span><br>
    APP 链接：<span class="mono">${e(APP_URL)}</span><br>
    口令：981146386 · 剧方 28512 · 上游 StardustTV
  </div>
</div>
</div>
</section>
</div>
</div>
<div class="dash-nav">
  <button class="btn sm" type="button" data-dash-prev>← 上一屏</button>
  <span class="tag" data-dash-label>1 / 2</span>
  <button class="btn sm" type="button" data-dash-next>下一屏 →</button>
</div>
`;
  return page("运营看板", "/", body, user);
}

// ---------------------------------------------------------------- 主页账号
interface CredentialRowView {
  account_id: number;
  fb_uid: string;
  email: string;
  verify_state: string;
  verify_note: string;
  cred_updated_at: string;
}

export interface CredentialView {
  fb_uid: string;
  email: string;
  verify_state: string;
  verify_note: string;
  cred_updated_at: string;
}

export interface ImportViewState {
  msg?: string;
  errors?: Array<{ line: number; reason: string }>;
  warnings?: Array<{ line: number; text: string }>;
}

const PAGE_LANGUAGE_OPTIONS = [
  "英语",
  "繁体中文",
  "中文",
  "阿拉伯语",
  "日语",
  "西班牙语",
  "韩语",
  "泰语",
];

const ACCOUNT_STATE: Record<string, [string, string]> = {
  active: ["active", "启用"],
  pending: ["pending", "待下发"],
  provisioning: ["provisioning", "下发中"],
  manual: ["manual", "待人工处理"],
  disabled: ["disabled", "已停用"],
  inactive: ["inactive", "已停用"],
};

function accountStateMeta(status: string): [string, string] {
  return ACCOUNT_STATE[status] ?? ["disabled", status || "未知"];
}

export interface AccountListFilters {
  q?: string;
  status?: string;
  platform?: string;
  language?: string;
  machine?: string;
  page?: string;
}

/** 发布机器容量卡片：展示每台机器个人号/活跃主页/建页占位与今日新接额度。 */
function machineCapacityCard(caps: MachineCapacity[], waitlisted = 0): string {
  const rows = caps
    .map((cap) => {
      const check = checkMachineCapacity(cap, { pages: 0 });
      const state = check.ok
        ? '<span class="badge published">可接新号</span>'
        : `<span class="muted" style="font-size:11px">${e(check.reason ?? "不可用")}</span>`;
      return (
        `<tr><td class="mono">${e(cap.machine)}</td>` +
        `<td>${cap.online ? '<span class="dot on"></span>在线' : '<span class="dot off"></span>离线'}</td>` +
        `<td>${cap.profiles}/${MAX_MACHINE_PROFILES}</td>` +
        `<td>${cap.pages}/${MAX_MACHINE_PAGES}` +
        `${cap.pending_jobs ? `<span class="muted" style="font-size:11px">（建页中 ${cap.pending_jobs}）</span>` : ""}</td>` +
        `<td>${cap.intake_today}/${MAX_NEW_PROFILES_PER_DAY}</td>` +
        `<td>${state}</td></tr>`
      );
    })
    .join("");
  const waitNote = waitlisted
    ? `<span class="badge" style="background:#fef3c7;color:#92400e">待分配账号 ${waitlisted} 个</span> ` +
      '<span class="muted" style="font-size:11px">每天 00:00 重置额度后自动分配</span>'
    : "";
  return (
    '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">' +
    `<strong>发布机器容量</strong><span class="muted" style="font-size:12px">每台最多 ${MAX_MACHINE_PROFILES} 个个人号 / ${MAX_MACHINE_PAGES} 个活跃主页 / 每天新接 ${MAX_NEW_PROFILES_PER_DAY} 个个人号（失效主页不计入、不发布）</span>${waitNote}</div>` +
    '<div class="card nopad" style="margin-bottom:10px"><table><thead><tr><th>机器</th><th>状态</th><th>活跃个人号</th><th>活跃主页</th><th>今日新接</th><th>分配状态</th></tr></thead><tbody>' +
    (rows ||
      '<tr><td colspan="6" class="muted">暂无发布机器；注册发布客户端后这里会显示容量与今日额度。</td></tr>') +
    "</tbody></table></div>"
  );
}

export async function viewAccounts(
  env: Env,
  user: User,
  msg = "",
  filters: AccountListFilters = {},
): Promise<string> {
  const PAGE_SIZE = 20;
  const q = (filters.q ?? "").trim();
  const fStatus = (filters.status ?? "").trim();
  const fPlatform = (filters.platform ?? "").trim();
  const fLanguage = (filters.language ?? "").trim();
  const fMachine = (filters.machine ?? "").trim();
  const requestedPage = Math.max(1, Number.parseInt(filters.page ?? "1", 10) || 1);

  const where: string[] = ["a.user_id=?", "a.platform IN ('facebook','facebook_profile')"];
  const params: Array<string | number> = [user.id];
  if (q) {
    const like = `%${q}%`;
    where.push(
      "(a.name LIKE ? OR COALESCE(a.handle,'') LIKE ? OR COALESCE(a.page_url,'') LIKE ? OR CAST(a.id AS TEXT)=?)",
    );
    params.push(like, like, like, q);
  }
  if (fStatus) {
    where.push("COALESCE(a.status,'')=?");
    params.push(fStatus);
  }
  if (fPlatform === "facebook" || fPlatform === "facebook_profile") {
    where.push("a.platform=?");
    params.push(fPlatform);
  }
  if (fLanguage === "未分类") {
    where.push("COALESCE(a.language,'')=''");
  } else if (fLanguage) {
    where.push("a.language=?");
    params.push(fLanguage);
  }
  const effectiveMachineSql =
    "COALESCE(NULLIF(TRIM(CASE WHEN a.platform='facebook_profile' THEN COALESCE(NULLIF(a.assigned_machine,''), a.machine) ELSE a.machine END),''),'')";
  if (fMachine === "未绑定") {
    where.push(`${effectiveMachineSql}=''`);
  } else if (fMachine) {
    where.push(`${effectiveMachineSql}=?`);
    params.push(fMachine);
  }
  const whereSql = where.join(" AND ");
  const countRow = await env.DB.prepare(`SELECT COUNT(*) AS c FROM accounts a WHERE ${whereSql}`)
    .bind(...params)
    .first<{ c: number }>();
  const filteredTotal = Number(countRow?.c ?? 0);
  const totalPages = Math.max(1, Math.ceil(filteredTotal / PAGE_SIZE));
  const currentPage = Math.min(requestedPage, totalPages);
  const rows = await env.DB.prepare(
    "SELECT a.*, (SELECT COUNT(*) FROM clicks k JOIN links l ON k.link_id=l.id WHERE l.account_id=a.id) AS clicks," +
      " (SELECT COUNT(*) FROM posts p WHERE p.account_id=a.id AND p.status='published') AS published" +
      ` FROM accounts a WHERE ${whereSql}` +
      " ORDER BY CASE COALESCE(a.status,'')" +
      " WHEN 'active' THEN 0 WHEN 'manual' THEN 1 WHEN 'login_required' THEN 2" +
      " WHEN 'checkpoint' THEN 3 WHEN 'pending' THEN 4 WHEN 'disabled' THEN 5" +
      " WHEN 'inactive' THEN 6 WHEN 'invalid' THEN 7 ELSE 8 END," +
      " a.created_at DESC, a.id DESC LIMIT ? OFFSET ?",
  )
    .bind(...params, PAGE_SIZE, (currentPage - 1) * PAGE_SIZE)
    .all<Account & { clicks: number; published: number }>();
  const credRows = await env.DB.prepare(
    "SELECT account_id,fb_uid,email,verify_state,verify_note,cred_updated_at" +
      " FROM fb_credentials WHERE user_id=?",
  )
    .bind(user.id)
    .all<CredentialRowView>();
  const credMap = new Map<number, CredentialRowView>(
    credRows.results.map((row) => [row.account_id, row]),
  );
  const envRows = await env.DB.prepare(
    "SELECT account_id, env_id, status, machine_id, lease_machine, lease_until, fingerprint_json" +
      " FROM browser_envs WHERE user_id=? AND account_id IS NOT NULL",
  )
    .bind(user.id)
    .all<{
      account_id: number;
      env_id: string;
      status: string;
      machine_id: string;
      lease_machine: string;
      lease_until: string;
      fingerprint_json: string;
    }>();
  const envMap = new Map(envRows.results.map((row) => [row.account_id, row]));
  const migRows = await env.DB.prepare(
    "SELECT id, source_machine, target_machine, account_ids, status FROM env_migrations" +
      " WHERE user_id=? AND status IN ('pending_source','ready_target') ORDER BY id DESC",
  )
    .bind(user.id)
    .all<{
      id: number;
      source_machine: string;
      target_machine: string;
      account_ids: string;
      status: string;
    }>();
  // 近期失败的迁移任务：账号已恢复原机器，提供一键重试
  const failedMigRows = await env.DB.prepare(
    "SELECT id, source_machine, target_machine, account_ids, error, updated_at FROM env_migrations" +
      " WHERE user_id=? AND status='failed' AND error<>'人工取消' ORDER BY id DESC LIMIT 5",
  )
    .bind(user.id)
    .all<{
      id: number;
      source_machine: string;
      target_machine: string;
      account_ids: string;
      error: string | null;
      updated_at: string;
    }>();
  const failedMigCard = failedMigRows.results.length
    ? `<div class="card" style="border-color:#e7b4b4">
  <h2>迁移未完成</h2>
  <div class="sub" style="margin-top:0">以下迁移任务未完成，相关账号已恢复原机器并解除暂停。确认源机器与目标机器客户端都在线后点「重试」，会重新导出最新登录态再迁移一次。</div>
  ${failedMigRows.results
    .map((mig) => {
      const ids = (() => {
        try {
          const arr = JSON.parse(mig.account_ids || "[]");
          return Array.isArray(arr) ? arr.map((x) => `#${Number(x)}`).join(" ") : "";
        } catch {
          return "";
        }
      })();
      return (
        `<div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;padding:8px 0;border-top:1px solid var(--line)">` +
        `<div style="flex:1;min-width:240px"><strong>任务 #${mig.id}</strong> ` +
        `<span class="mono muted" style="font-size:12px">${e(mig.source_machine)} → ${e(mig.target_machine)}</span>` +
        `<div class="muted" style="font-size:12px;margin-top:3px">账号 ${e(ids)} · 失败原因：${e(String(mig.error || "未知"))} · ${e(fmtOrDash(mig.updated_at))}</div></div>` +
        `<form method="post" action="/accounts/migrations/${mig.id}/retry" style="display:inline">` +
        `<button class="btn sm primary" type="submit">重试迁移</button></form>` +
        `</div>`
      );
    })
    .join("")}
</div>`
    : "";
  const migByAccount = new Map<
    number,
    { id: number; source_machine: string; target_machine: string; status: string }
  >();
  for (const row of migRows.results) {
    try {
      const ids = JSON.parse(row.account_ids || "[]");
      if (Array.isArray(ids)) {
        for (const aid of ids) {
          const n = Number(aid);
          if (n > 0) migByAccount.set(n, row);
        }
      }
    } catch {
      // ignore malformed migration payload
    }
  }
  // 按主页维度汇总发布与互动数据（每条帖子取最新一次互动指标）
  const opsRows = await env.DB.prepare(
    "SELECT p.account_id," +
      " SUM(CASE WHEN p.status='published' AND datetime(p.published_at)>=datetime('now','-7 days') THEN 1 ELSE 0 END) AS week_published," +
      " SUM(CASE WHEN p.status='published' THEN 1 ELSE 0 END) AS total_published," +
      " SUM(CASE WHEN p.status='failed' THEN 1 ELSE 0 END) AS failed_published," +
      " MAX(CASE WHEN p.status='published' THEN p.published_at END) AS last_published," +
      " COUNT(m.post_id) AS metric_posts," +
      " AVG(m.views) AS avg_views," +
      " SUM(m.likes) AS sum_likes," +
      " SUM(m.comments) AS sum_comments," +
      " SUM(m.shares) AS sum_shares" +
      " FROM posts p LEFT JOIN (" +
      " SELECT pm.* FROM post_metrics pm JOIN (" +
      " SELECT post_id, MAX(id) AS mid FROM post_metrics WHERE user_id=? GROUP BY post_id" +
      " ) t ON t.mid=pm.id" +
      " ) m ON m.post_id=p.id" +
      " WHERE p.user_id=? AND p.account_id IS NOT NULL GROUP BY p.account_id",
  )
    .bind(user.id, user.id)
    .all<{
      account_id: number;
      week_published: number;
      total_published: number;
      failed_published: number;
      last_published: string | null;
      metric_posts: number;
      avg_views: number | null;
      sum_likes: number | null;
      sum_comments: number | null;
      sum_shares: number | null;
    }>();
  const opsMap = new Map(opsRows.results.map((row) => [row.account_id, row]));
  const pagesByOwner = new Map<number, number>();
  const nameById = new Map<number, string>();
  // 关联展示需要全量账号映射，不能用当前分页/筛选后的行，否则跨页时所属个人号会显示未关联。
  const allAccounts = await env.DB.prepare(
    "SELECT id,name,platform,source_account_id,machine,assigned_machine FROM accounts" +
      " WHERE user_id=? AND platform IN ('facebook','facebook_profile')",
  )
    .bind(user.id)
    .all<{
      id: number;
      name: string;
      platform: string;
      source_account_id: number | null;
      machine: string | null;
      assigned_machine: string | null;
    }>();
  const accountMachineSet = new Set<string>();
  for (const row of allAccounts.results) {
    nameById.set(row.id, row.name);
    const ownerId = Number(row.source_account_id || 0);
    if (row.platform !== "facebook_profile" && ownerId) {
      pagesByOwner.set(ownerId, (pagesByOwner.get(ownerId) ?? 0) + 1);
    }
    const shown =
      row.platform === "facebook_profile"
        ? (row.assigned_machine || row.machine || "").trim()
        : (row.machine || "").trim();
    if (shown) accountMachineSet.add(shown);
  }
  const accountMachines = [...accountMachineSet].sort((a, b) => a.localeCompare(b));
  const summaryRow = await env.DB.prepare(
    "SELECT" +
      " SUM(CASE WHEN platform='facebook_profile' THEN 1 ELSE 0 END) AS prof_count," +
      " SUM(CASE WHEN platform='facebook' THEN 1 ELSE 0 END) AS page_count," +
      " SUM(CASE WHEN platform='facebook' AND COALESCE(source_account_id,0)>0 THEN 1 ELSE 0 END) AS linked_count" +
      " FROM accounts WHERE user_id=?",
  )
    .bind(user.id)
    .first<{ prof_count: number | null; page_count: number | null; linked_count: number | null }>();
  const profCount = Number(summaryRow?.prof_count ?? 0);
  const pageCount = Number(summaryRow?.page_count ?? 0);
  const linkedCount = Number(summaryRow?.linked_count ?? 0);
  const machineRows = await env.DB.prepare(
    "SELECT machine FROM clients WHERE user_id=? ORDER BY machine",
  )
    .bind(user.id)
    .all<{ machine: string }>();
  const machines = machineRows.results.map((r) => r.machine);
  const verifyLabel: Record<string, string> = {
    active: "凭证已校验",
    pending: "凭证待校验",
    failed: "凭证校验失败",
  };
  const machineCaps = await listPublishMachines(env.DB, user.id);
  const waitlistedRow = await env.DB.prepare(
    "SELECT COUNT(*) AS c FROM accounts a WHERE a.user_id=? AND a.platform='facebook_profile'" +
      " AND a.status='pending' AND COALESCE(a.assigned_machine,'')=''" +
      " AND EXISTS (SELECT 1 FROM fb_credentials cr WHERE cr.user_id=a.user_id AND cr.account_id=a.id)",
  )
    .bind(user.id)
    .first<{ c: number }>();
  const waitlisted = Number(waitlistedRow?.c ?? 0);

  const trs = rows.results
    .map((r) => {
      const cred = credMap.get(r.id);
      const [stateCls, stateLabel] = accountStateMeta(r.status);
      const assigned = (r.assigned_machine || "").trim();
      const machineShown =
        r.platform === "facebook_profile" ? assigned || r.machine || "" : r.machine || "";
      const envRow = envMap.get(r.id);
      const envCell = envRow
        ? `<div class="mono" style="color:var(--gold);font-size:11px">${e(envRow.env_id)}</div>` +
          (envRow.lease_machine
            ? `<div class="muted" style="font-size:11px">租用中：${e(envRow.lease_machine)}</div>`
            : "") +
          (envRow.status === "retired"
            ? '<div class="muted" style="font-size:11px">环境已退役</div>'
            : "")
        : '<div class="muted" style="font-size:11px">环境待分配</div>';
      let authCell: string;
      if (r.platform === "facebook_profile") {
        if (cred) {
          const vState = cred.verify_state || "pending";
          authCell =
            `<span class="badge ${e(vState)}">${e(
              vState === "active" ? "服务端导入" : verifyLabel[vState] ?? vState,
            )}</span>` +
            `<div class="mono muted">uid 尾号 ${e(cred.fb_uid.slice(-4))}` +
            `${cred.email ? ` · ${e(cred.email)}` : ""}</div>` +
            `<div class="muted">${e(verifyLabel[vState] ?? vState)}` +
            `${cred.verify_note ? `：${e(cred.verify_note)}` : ""}</div>`;
        } else {
          authCell =
            '<span class="badge">仅建页</span><div class="mono muted">个人账号只用于创建公共主页，不参与发布</div>';
        }
      } else {
        authCell =
          (r.machine
            ? '<span class="badge published">客户端发布</span>'
            : '<span class="badge draft">客户端发布 · 未绑定机器</span>') +
          `<div class="mono muted">浏览器自动发布 · ${e(r.machine || "待绑定")}</div>`;
      }
      const pauseActive = Boolean(r.pause_reason) && String(r.paused_until || "") > nowTs();
      const errText = [
        r.last_error,
        r.manual_note,
        pauseActive ? `${r.pause_reason}（至 ${fmtOrDash(r.paused_until)}）` : "",
      ]
        .filter(Boolean)
        .join(" · ");
      const ownerId = Number(r.source_account_id || 0);
      const relCell =
        r.platform === "facebook_profile"
          ? `<div class="mono" style="font-size:12px">个人账号 · 名下主页 × ${pagesByOwner.get(r.id) ?? 0}</div>` +
            '<div class="muted" style="font-size:11px">仅用于建页，不参与发布</div>'
          : ownerId && nameById.get(ownerId)
            ? `<div class="mono" style="font-size:12px">所属个人号：#${ownerId} ${e(nameById.get(ownerId) ?? "")}</div>`
            : '<div class="muted" style="font-size:11px">所属个人号未关联 · 客户端同步后自动回填</div>';

      const healthBadge: Record<string, string> = {
        restricted: '<span class="badge" style="background:#fee2e2;color:#b91c1c">主页受限</span>',
        login_required: '<span class="badge" style="background:#fef3c7;color:#92400e">登录失效</span>',
        error: '<span class="badge" style="background:#fef3c7;color:#92400e">账号异常</span>',
      };
      const fmtCount = (v: unknown) => {
        const n = Number(v || 0);
        if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
        if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
        return String(Math.round(n));
      };
      const profileCell =
        r.platform === "facebook_profile"
          ? ""
          : (() => {
              const parts: string[] = [];
              const hb = r.health ? healthBadge[r.health] : "";
              if (hb) parts.push(hb);
              const ops = opsMap.get(r.id);
              if (ops) {
                const bits = [
                  `近7日发 ${Number(ops.week_published || 0)}`,
                  `累计 ${Number(ops.total_published || 0)}`,
                  Number(ops.failed_published || 0) ? `失败 ${Number(ops.failed_published)}` : "",
                  Number(ops.metric_posts || 0) ? `均播 ${fmtCount(ops.avg_views)}` : "",
                  Number(ops.metric_posts || 0) ? `赞 ${fmtCount(ops.sum_likes)}` : "",
                  Number(ops.metric_posts || 0) ? `评 ${fmtCount(ops.sum_comments)}` : "",
                  ops.last_published ? `最近发布 ${fmtOrDash(ops.last_published)}` : "",
                ].filter(Boolean);
                parts.push(
                  `<div class="muted" style="font-size:11px;margin-top:3px">${e(bits.join(" · "))}</div>`,
                );
              }
              // 主页巡检已取消：不再展示历史巡检的头像/封面补全结果与备注
              return parts.join("");
            })();

      const mig = migByAccount.get(r.id);
      const actions: string[] = [];
      if (cred && !mig) {
        actions.push(`<a class="btn sm" href="/accounts/${r.id}/credentials">更新凭证</a>`);
        actions.push(
          `<form method="post" action="/accounts/${r.id}/requeue" style="display:inline">` +
            '<button class="btn sm" type="submit">重新下发</button></form>',
        );
        const options = Array.from(new Set([...machines, assigned].filter(Boolean)))
          .map(
            (m) =>
              `<option value="${e(m)}"${m === assigned ? " selected" : ""}>${e(m)}</option>`,
          )
          .join("");
        actions.push(
          `<form method="post" action="/accounts/${r.id}/assign" style="display:inline-flex;gap:4px;align-items:center">` +
            `<select name="machine" style="width:auto;padding:3px 6px;font-size:12px">` +
            `<option value="">自动分配</option>${options}</select>` +
            '<button class="btn sm" type="submit">改派</button></form>',
        );
      }
      if (mig) {
        const phase = mig.status === "pending_source" ? "待源机导出" : "待新机导入";
        actions.push(
          `<span class="muted mono" style="font-size:11px">迁移 ${e(mig.source_machine)} → ${e(mig.target_machine)}（${phase}）</span>`,
        );
        if (mig.status === "pending_source") {
          actions.push(
            `<form method="post" action="/accounts/migrations/${mig.id}/cancel" style="display:inline">` +
              '<button class="btn sm" type="submit">取消迁移</button></form>',
          );
        }
      } else if (envRow && envRow.status !== "retired" && r.status === "active") {
        const sourceMachine = (envRow.machine_id || machineShown || "").trim();
        const targets = Array.from(new Set(machines.filter((m) => m && m !== sourceMachine)));
        if (targets.length) {
          const opts = targets
            .map((m) => `<option value="${e(m)}">${e(m)}</option>`)
            .join("");
          const label = r.platform === "facebook_profile" ? "整组迁移" : "迁移";
          const confirmText =
            r.platform === "facebook_profile"
              ? "将个人号及其名下主页整组迁移到目标机器？迁移期间暂停发布，源机与目标机客户端需保持在线。"
              : "将该主页迁移到目标机器？迁移期间暂停发布，源机与目标机客户端需保持在线。";
          actions.push(
            `<form method="post" action="/accounts/${r.id}/migrate" style="display:inline-flex;gap:4px;align-items:center"` +
              ` onsubmit="return confirm('${confirmText}')">` +
              `<select name="machine" style="width:auto;padding:3px 6px;font-size:12px">${opts}</select>` +
              `<button class="btn sm" type="submit">${label}</button></form>`,
          );
        }
      }
      actions.push(
        `<form method="post" action="/accounts/${r.id}/toggle" style="display:inline">` +
          `<button class="btn sm" type="submit">${
            ["disabled", "inactive", "manual"].includes(r.status) ? "启用" : "停用"
          }</button></form>`,
      );
      actions.push(
        `<form method="post" action="/accounts/${r.id}/delete" style="display:inline"` +
          ` onsubmit="return confirm('删除该主页？它的短链、点击记录、计划和文案都会一并删除。')">` +
          `<button class="btn sm danger" type="submit">删除</button></form>`,
      );

      const langValue = (r.language || "").trim();
      const langOptions = Array.from(
        new Set([...PAGE_LANGUAGE_OPTIONS, ...(langValue ? [langValue] : [])]),
      );
      const languageCell =
        `<form method="post" action="/accounts/${r.id}/language" title="${
          r.platform === "facebook_profile" ? "个人号语言：自动建页默认语言" : "主页语言：排期强制匹配同语言剧集"
        }" style="display:flex;gap:4px;align-items:center;flex-wrap:wrap">` +
        '<select name="language" style="width:auto;padding:3px 6px;font-size:12px">' +
        `<option value=""${langValue ? "" : " selected"}>未分类（不限）</option>` +
        langOptions
          .map(
            (lang) =>
              `<option value="${e(lang)}"${lang === langValue ? " selected" : ""}>${e(lang)}</option>`,
          )
          .join("") +
        '</select><button class="btn sm" type="submit">保存</button></form>';

      return (
        `<tr><td>${platformBadge(r.platform)}</td><td>${relCell}</td><td><strong>${e(r.name)}</strong>` +
        `<div class="muted mono">${e(r.handle ?? "")}</div></td>` +
        `<td>${languageCell}</td>` +
        `<td class="mono">${e(machineShown || "-")}${envCell}</td>` +
        `<td>${authCell}</td>` +
        `<td class="mono muted" style="max-width:200px">${e(r.page_url ?? "")}</td>` +
        `<td>${r.published}</td><td>${r.clicks}</td>` +
        `<td><span class="badge ${stateCls}">${e(stateLabel)}</span>` +
        profileCell +
        `${errText ? `<div class="muted" style="max-width:200px;font-size:11px;margin-top:4px">${e(errText)}</div>` : ""}` +
        `${cred && cred.cred_updated_at ? `<div class="muted mono" style="font-size:11px">凭证更新 ${e(fmtOrDash(cred.cred_updated_at))}</div>` : ""}</td>` +
        `<td><div class="actions">${actions.join("")}</div></td></tr>`
      );
    })
    .join("");

  const hasFilter = Boolean(q || fStatus || fPlatform || fLanguage || fMachine);
  const statusOptions: Array<[string, string]> = [
    ["active", "启用"],
    ["pending", "待下发"],
    ["provisioning", "下发中"],
    ["manual", "待人工处理"],
    ["disabled", "已停用"],
    ["inactive", "已停用"],
    ["login_required", "登录失效"],
    ["checkpoint", "需验证"],
    ["invalid", "失效"],
  ];
  const selectOptions = (pairs: Array<[string, string]>, selected: string) =>
    pairs
      .map(
        ([value, label]) =>
          `<option value="${e(value)}"${value === selected ? " selected" : ""}>${e(label)}</option>`,
      )
      .join("");
  const machinePairs: Array<[string, string]> = [["", "全部机器"]];
  for (const m of accountMachines) machinePairs.push([m, m]);
  machinePairs.push(["未绑定", "未绑定"]);
  if (fMachine && fMachine !== "未绑定" && !accountMachines.includes(fMachine)) {
    machinePairs.push([fMachine, fMachine]);
  }
  const filterForm = `
<form method="get" action="/accounts" class="card" style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end;padding:12px 14px;margin-bottom:10px">
  <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--muted);min-width:220px;flex:1">关键词
    <input name="q" value="${e(q)}" placeholder="名称 / 账号 / 链接 / ID" style="width:100%">
  </label>
  <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--muted)">状态
    <select name="status" style="width:auto">${selectOptions([["", "全部状态"], ...statusOptions], fStatus)}</select>
  </label>
  <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--muted)">类型
    <select name="platform" style="width:auto">${selectOptions([["", "全部类型"], ["facebook", "公共主页"], ["facebook_profile", "个人账号"]], fPlatform)}</select>
  </label>
  <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--muted)">语言
    <select name="language" style="width:auto">${selectOptions([["", "全部语言"], ["未分类", "未分类（不限）"], ...PAGE_LANGUAGE_OPTIONS.map((l): [string, string] => [l, l])], fLanguage)}</select>
  </label>
  <label style="display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--muted)">机器
    <select name="machine" style="width:auto">${selectOptions(machinePairs, fMachine)}</select>
  </label>
  <button class="btn primary" type="submit">查询</button>
  ${hasFilter ? '<a class="btn" href="/accounts">重置</a>' : ""}
</form>`;
  const listUrl = (pageNo: number) => {
    const sp = new URLSearchParams();
    if (q) sp.set("q", q);
    if (fStatus) sp.set("status", fStatus);
    if (fPlatform) sp.set("platform", fPlatform);
    if (fLanguage) sp.set("language", fLanguage);
    if (fMachine) sp.set("machine", fMachine);
    if (pageNo > 1) sp.set("page", String(pageNo));
    const query = sp.toString();
    return `/accounts${query ? `?${query}` : ""}`;
  };
  const pageLink = (pageNo: number, label = String(pageNo)) =>
    `<a class="btn sm" style="${
      pageNo === currentPage ? "background:var(--gold);color:#1a1206;border-color:var(--gold)" : ""
    }" href="${e(listUrl(pageNo))}">${e(label)}</a>`;
  const pagerParts: string[] = [];
  if (totalPages > 1) {
    if (currentPage > 1) pagerParts.push(pageLink(currentPage - 1, "上一页"));
    const start = Math.max(1, currentPage - 2);
    const end = Math.min(totalPages, currentPage + 2);
    if (start > 1) {
      pagerParts.push(pageLink(1));
      if (start > 2) pagerParts.push('<span class="muted">…</span>');
    }
    for (let i = start; i <= end; i++) pagerParts.push(pageLink(i));
    if (end < totalPages) {
      if (end < totalPages - 1) pagerParts.push('<span class="muted">…</span>');
      pagerParts.push(pageLink(totalPages));
    }
    if (currentPage < totalPages) pagerParts.push(pageLink(currentPage + 1, "下一页"));
  }
  const listSummary =
    `<div class="muted" style="font-size:12px">共 ${filteredTotal} 条` +
    `${hasFilter ? `（全部 ${profCount + pageCount} 条）` : ""} · 第 ${currentPage}/${totalPages} 页</div>` +
    (pagerParts.length
      ? `<div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">${pagerParts.join("")}</div>`
      : "");

  const body = `
<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:4px">
  <h1>主页账号</h1>
  <div class="actions"><a class="btn" href="/envs">浏览器环境</a><a class="btn primary" href="/accounts/import">导入 FB 账号</a></div>
</div>
<div class="sub">个人账号 ${profCount} 个 · 公共主页 ${pageCount} 个 · 已关联所属个人号 ${linkedCount}/${pageCount}。服务端导入的 FB 账号会加密保存并自动下发给在线客户端校验 Cookie、登记主页；校验失败或登录异常会转为「待人工处理」并停止分发。公共主页仍由绑定机器的客户端浏览器自动发布；个人账号只用于创建公共主页，不参与发布。每个账号 1 条独立短链，点击自动归因。</div>
${msg ? `<div class="banner"><div><strong>${e(msg)}</strong></div></div>` : ""}
${machineCapacityCard(machineCaps, waitlisted)}
${failedMigCard}
${filterForm}
<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:8px">${listSummary}</div>
<div class="card nopad">
<table><thead><tr><th>平台</th><th>类型 / 关联</th><th>主页</th><th>语言</th><th>机器</th><th>凭证 / 分发</th><th>链接</th><th>已发布</th><th>点击</th><th>状态</th><th>操作</th></tr></thead>
<tbody>${trs || `<tr><td colspan="11" class="muted">${hasFilter ? "没有符合筛选条件的主页账号。" : "还没有主页账号。可以点右上角「导入 FB 账号」从服务端导入，或在客户端登录后同步上报。"}</td></tr>`}</tbody></table>
</div>
<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-top:10px">${listSummary}</div>
`;
  return page("主页账号", "/accounts", body, user);
}

/** 全局浏览器环境列表：env_id、账号、绑定机器、租约与指纹摘要。 */
export async function viewEnvs(env: Env, user: User, msg = ""): Promise<string> {
  const rows = await env.DB.prepare(
    "SELECT e.*, a.name AS account_name, a.page_url AS account_page_url, a.platform AS account_platform" +
      " FROM browser_envs e LEFT JOIN accounts a ON a.id=e.account_id AND a.user_id=e.user_id" +
      " WHERE e.user_id=? ORDER BY e.id DESC",
  )
    .bind(user.id)
    .all<{
      env_id: string;
      user_id: number;
      account_id: number | null;
      platform: string;
      machine_id: string;
      status: string;
      fingerprint_version: number;
      fingerprint_json: string;
      egress_region: string;
      timezone: string;
      lease_machine: string;
      lease_token: string;
      lease_until: string;
      last_used_at: string;
      account_name: string | null;
      account_page_url: string | null;
      account_platform: string | null;
    }>();
  const platformLabel = (p: string): string => {
    if (p === "facebook_profile") return "FB 个人号";
    if (p === "facebook_page") return "FB 公共主页";
    if (p === "instagram") return "Instagram";
    if (p === "youtube") return "YouTube";
    if (p === "pinterest") return "Pinterest";
    return p || "-";
  };
  const stateCls: Record<string, string> = {
    active: "active",
    pending_migration: "pending",
    retired: "disabled",
  };
  const stateLabel: Record<string, string> = {
    active: "启用",
    pending_migration: "等待旧指纹",
    retired: "已停用",
  };
  const sum = (raw: string) => {
    try {
      const fp = JSON.parse(raw || "{}") as Record<string, unknown>;
      const ua = String(fp.ua ?? "");
      const ver = ua.match(/Chrome\/[\d.]+/)?.[0] ?? "";
      const screen = `${fp.sw ?? "-"}×${fp.sh ?? "-"}`;
      return {
        title: `${fp.tz ?? "-"} · ${fp.locale ?? "-"} · ${screen} · ${ver}`,
        ua,
        extra: `${fp.glVendor ?? ""} / ${fp.glRenderer ?? ""}`,
      };
    } catch {
      return { title: "-", ua: "", extra: "" };
    }
  };
  const trs = rows.results
    .map((r) => {
      const fp = sum(r.fingerprint_json);
      const lease = r.lease_machine
        ? `${r.lease_machine}<div class="muted" style="font-size:11px">至 ${e(fmtOrDash(r.lease_until))}</div>`
        : '<span class="muted">空闲</span>';
      const account = r.account_id
        ? `<strong>${e(r.account_name || "(已删除账号)")}</strong>` +
          `<div class="mono muted" style="font-size:11px">#${r.account_id} · ${e(platformLabel(r.platform))}</div>` +
          (r.account_page_url
            ? `<div class="muted mono" style="font-size:11px;max-width:260px;overflow-wrap:anywhere">${e(r.account_page_url)}</div>`
            : "")
        : '<span class="muted">未绑定账号</span>';
      const releaseForm = r.lease_machine
        ? `<form method="post" action="/envs/${encodeURIComponent(r.env_id)}/release" style="display:inline">` +
          '<button class="btn sm" type="submit">释放租约</button></form>'
        : "";
      return (
        `<tr><td class="mono" style="color:var(--gold)">${e(r.env_id)}</td>` +
        `<td>${e(platformLabel(r.platform))}</td>` +
        `<td>${account}</td>` +
        `<td class="mono">${e(r.machine_id || "-")}</td>` +
        `<td><span class="badge ${stateCls[r.status] ?? "disabled"}">${e(stateLabel[r.status] ?? r.status)}</span></td>` +
        `<td>${lease}</td>` +
        `<td><div style="font-size:12px">${e(fp.title)}</div>` +
        `<div class="muted mono" style="font-size:11px;max-width:260px;overflow-wrap:anywhere">${e(fp.ua)}</div>` +
        `<div class="muted" style="font-size:11px;max-width:260px;overflow-wrap:anywhere">${e(fp.extra)}</div>` +
        `<div class="muted" style="font-size:11px">指纹 v${r.fingerprint_version} · 出口 ${e(r.egress_region || "-")}</div></td>` +
        `<td class="mono muted" style="font-size:12px">${e(fmtOrDash(r.last_used_at))}</td>` +
        `<td><div class="actions">${releaseForm}</div></td></tr>`
      );
    })
    .join("");
  const body = `
<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:4px">
  <h1>浏览器环境</h1>
  <div class="actions"><a class="btn" href="/accounts">返回主页账号</a></div>
</div>
<div class="sub">全平台统一环境编号：一账号一环境一指纹。客户端按 <span class="mono">.state/browser_envs/&lt;env_id&gt;</span> 存放本地环境；同一环境同一时间只允许一台机器租用。旧账号升级后首次同步会冻结原来的指纹参数，不会突然更换指纹。</div>
${msg ? `<div class="banner"><div><strong>${e(msg)}</strong></div></div>` : ""}
<div class="card nopad">
<table><thead><tr><th>环境编号</th><th>平台</th><th>账号</th><th>绑定机器</th><th>状态</th><th>租约</th><th>指纹摘要</th><th>最后使用</th><th>操作</th></tr></thead>
<tbody>${trs || '<tr><td colspan="9" class="muted">还没有浏览器环境。客户端同步账号、导入下发账号或创建主页后会自动分配全局环境。</td></tr>'}</tbody></table>
</div>
`;
  return page("浏览器环境", "/accounts", body, user);
}

/** 服务端导入 FB 账号页面：上传表格或粘贴账号行，自动分配给在线机器。 */
export async function viewImportAccounts(
  env: Env,
  user: User,
  state: ImportViewState = {},
): Promise<string> {
  const machineCaps = await listPublishMachines(env.DB, user.id);
  const waitRow = await env.DB.prepare(
    "SELECT COUNT(*) AS c FROM accounts a WHERE a.user_id=? AND a.platform='facebook_profile'" +
      " AND a.status='pending' AND COALESCE(a.assigned_machine,'')=''" +
      " AND EXISTS (SELECT 1 FROM fb_credentials cr WHERE cr.user_id=a.user_id AND cr.account_id=a.id)",
  )
    .bind(user.id)
    .first<{ c: number }>();
  const waitlisted = Number(waitRow?.c ?? 0);
  const options = machineCaps
    .map((cap) => {
      const check = checkMachineCapacity(cap, { pages: 0 });
      const stateText = check.ok ? "可接新号" : check.reason ?? "不可用";
      return (
        `<option value="${e(cap.machine)}">${e(cap.machine)}（${cap.online ? "在线" : "离线"}` +
        ` · 个人号 ${cap.profiles}/${MAX_MACHINE_PROFILES} · 活跃主页 ${cap.pages}/${MAX_MACHINE_PAGES}` +
        ` · 今日新接 ${cap.intake_today}/${MAX_NEW_PROFILES_PER_DAY} · ${e(stateText)}）</option>`
      );
    })
    .join("");
  const msg = state.msg
    ? `<div class="banner"><div><strong>${e(state.msg)}</strong></div></div>`
    : "";
  const errors = state.errors ?? [];
  const warnings = state.warnings ?? [];
  const issueList = (title: string, items: string[]): string => {
    if (!items.length) return "";
    const head = items.slice(0, 50).map((x) => `<li>${x}</li>`).join("");
    const more =
      items.length > 50 ? `<div class="muted">另有 ${items.length - 50} 条未显示</div>` : "";
    return `<div class="card"><h2>${e(title)}</h2><ul class="muted" style="margin:0;padding-left:18px;line-height:1.9">${head}</ul>${more}</div>`;
  };
  const errorHtml = issueList(
    "跳过 / 异常行",
    errors.map((x) => `第 ${x.line} 行：${e(x.reason)}`),
  );
  const warnHtml = issueList(
    "提示",
    warnings.map((x) => `第 ${x.line} 行：${e(x.text)}`),
  );
  const body = `
<div class="card">
  <h1>导入 FB 账号</h1>
  <div class="sub">支持上传供应商表格（.xls / .xlsx / .csv / .txt）或直接粘贴账号行。每行格式：uid|密码|2FA密钥|Cookie|access_token|邮箱；最后的 access_token 和邮箱可留空，Cookie 支持 Base64 编码。</div>
  <div class="muted" style="font-size:12px;line-height:1.9">
    · access_token 只占位不会保存；Cookie 会注入客户端独立浏览器环境校验登录态。<br>
    · 密码、2FA、Cookie 使用 AES-GCM 加密存入 D1，仅下发给被分配的机器，页面不回显明文。<br>
    · 每台发布机最多 ${MAX_MACHINE_PROFILES} 个个人号 / ${MAX_MACHINE_PAGES} 个活跃主页，每天最多新接 ${MAX_NEW_PROFILES_PER_DAY} 个个人号；每个个人号最多 3 个有效主页、每天最多新建 1 个主页。<br>
    · 自动分配选择在线且容量、今日额度均满足的机器（主页/个人号少者优先）；无可用机器时进入待分配池，次日按额度自动重试；手动指定机器不满足条件会直接拒绝。<br>
    · 失效/停用主页不再发布、不计入容量，其未发布草稿会被取消；校验失败会进入「待人工处理」。
  </div>
</div>
${msg}
${machineCapacityCard(machineCaps, waitlisted)}
${errorHtml}
${warnHtml}
<div class="card">
  <form method="post" action="/accounts/import" enctype="multipart/form-data">
    <div class="formrow" style="grid-template-columns:1.4fr 1fr">
      <div><label>上传账号表格</label><input type="file" name="file" accept=".xls,.xlsx,.csv,.txt"></div>
      <div><label>分配给机器</label><select name="machine"><option value="">自动判断（在线且容量/今日额度可用，主页少者优先）</option>${options}</select></div>
    </div>
    <div style="margin-top:10px"><label>或粘贴账号行（每行一条）</label><textarea name="text" rows="12" placeholder="uid|密码|2FA密钥|Cookie（可 Base64）|access_token（可空）|邮箱（可空）"></textarea></div>
    <div class="actions" style="margin-top:10px">
      <button class="btn primary" type="submit">开始导入</button>
      <a class="btn" href="/accounts">返回主页账号</a>
    </div>
  </form>
</div>
`;
  return page("导入 FB 账号", "/accounts", body, user);
}

/** 更新某个服务端导入账号的凭证（页面不回显密码、2FA、Cookie）。 */
export function viewAccountCredentials(
  user: User,
  account: Account,
  cred: CredentialView,
  msg = "",
): string {
  const [, stateLabel] = accountStateMeta(account.status);
  const verifyLabel: Record<string, string> = {
    active: "凭证已校验",
    pending: "凭证待校验",
    failed: "凭证校验失败",
  };
  const body = `
<div class="card">
  <h1>更新账号凭证</h1>
  <div class="sub">账号 #${account.id} ${e(account.name)} · uid 尾号 ${e(cred.fb_uid.slice(-4))} · 当前状态：${e(stateLabel)}</div>
  ${msg ? `<div class="banner"><div><strong>${e(msg)}</strong></div></div>` : ""}
  <div class="muted" style="font-size:12px;margin-bottom:12px">校验状态：${e(
    verifyLabel[cred.verify_state] ?? cred.verify_state,
  )}${cred.verify_note ? ` · ${e(cred.verify_note)}` : ""}</div>
  <form method="post" action="/accounts/${account.id}/credentials">
    <label>粘贴完整账号行（可选，格式：uid|密码|2FA密钥|Cookie|access_token|邮箱；留空则使用下方字段）</label>
    <textarea name="line" rows="4" placeholder="uid|密码|2FA密钥|Cookie|access_token|邮箱"></textarea>
    <div class="formrow" style="grid-template-columns:repeat(3,1fr);margin-top:10px">
      <div><label>邮箱</label><input name="email" value="${e(cred.email ?? "")}"></div>
      <div><label>密码（留空不修改）</label><input name="password" type="password" autocomplete="off"></div>
      <div><label>2FA 密钥（留空不修改）</label><input name="twofa" autocomplete="off"></div>
    </div>
    <div style="margin-top:10px"><label>Cookie（必填，保存后自动重新下发校验）</label><textarea name="cookie" rows="5"></textarea></div>
    <div class="actions" style="margin-top:10px">
      <button class="btn primary" type="submit">保存并重新下发</button>
      <a class="btn" href="/accounts">返回主页账号</a>
    </div>
  </form>
</div>
`;
  return page("更新账号凭证", "/accounts", body, user);
}

// ---------------------------------------------------------------- 剧集素材
interface AssetItem {
  name: string;
  size: number;
}

export async function listAssets(
  bucket: R2Bucket,
  episode: Episode,
  _userId?: number,
): Promise<AssetItem[]> {
  const listPrefix = async (prefix: string): Promise<AssetItem[]> => {
    const out: AssetItem[] = [];
    let cursor: string | undefined;
    for (;;) {
      const listed = await bucket.list({ prefix, cursor });
      for (const obj of listed.objects) {
        const name = obj.key.slice(prefix.length);
        if (name && !name.includes("/")) out.push({ name, size: obj.size });
      }
      if (!listed.truncated) break;
      cursor = listed.cursor;
    }
    return out;
  };

  let out = await listPrefix(`assets/${assetFolder(episode)}/`);
  // 兼容迁移前的公共目录 assets/<剧ID>/
  if (!out.length && episode.external_id) {
    out = await listPrefix(`assets/${String(episode.external_id)}/`);
  }
  return out.sort((a, b) => a.name.localeCompare(b.name));
}

export async function scanAssets(env: Env, episode: Episode, _user?: User): Promise<void> {
  const files = await listAssets(env.ASSETS, episode);
  const imgs = files.filter((f) => IMG_EXT.some((ext) => f.name.toLowerCase().endsWith(ext)));
  const vids = files.filter((f) => VIDEO_EXT.some((ext) => f.name.toLowerCase().endsWith(ext)));
  const largest = (list: AssetItem[]) => list.reduce((a, b) => (b.size > a.size ? b : a)).name;
  const cover = imgs.length ? largest(imgs) : episode.cover_file;
  const video = vids.length ? largest(vids) : episode.video_file;
  await env.DB.prepare("UPDATE episodes SET cover_file=?, video_file=? WHERE id=?")
    .bind(cover, video, episode.id)
    .run();
}

/** 统计共享库各剧 R2 目录里的分集视频数量（按集号去重，兼容旧公共目录）。 */
async function episodeVideoCounts(bucket: R2Bucket): Promise<Map<string, Set<string>>> {
  const counts = new Map<string, Set<string>>();
  const mark = (folder: string, name: string) => {
    const key = name.toLowerCase();
    const set = counts.get(folder);
    if (set) set.add(key);
    else counts.set(folder, new Set([key]));
  };
  let cursor: string | undefined;
  for (;;) {
    const listed = await bucket.list({ prefix: "assets/", cursor });
    for (const obj of listed.objects) {
      const rest = obj.key.slice("assets/".length);
      const parts = rest.split("/");
      let folder = "";
      let name = "";
      if (parts.length === 3 && (parts[0] === "shared" || /^u\d+$/.test(parts[0]))) {
        folder = parts[1];
        name = parts[2];
      } else if (parts.length === 2) {
        folder = parts[0];
        name = parts[1];
      } else {
        continue;
      }
      if (!folder || folder === "page-avatars" || folder === "downloads") continue;
      if (!/^ep\d+\.(mp4|mov|webm|m4v)$/i.test(name)) continue;
      mark(folder, name);
    }
    if (!listed.truncated) break;
    cursor = listed.cursor;
  }
  return counts;
}

/** 剧封面：R2 直出；没有封面时由卡片里的占位层兜底。 */
function posterUrl(ep: Episode, userId: number): string {
  if (!ep.cover_file) return "";
  return `/assets/${assetFolder(ep, userId).split("/").map(encodeURIComponent).join("/")}/${encodeURIComponent(ep.cover_file)}`;
}

function posterBlock(ep: Episode, userId: number): string {
  const url = posterUrl(ep, userId);
  const initial = (ep.title || "剧").trim().slice(0, 1).toUpperCase() || "剧";
  return (
    '<div class="poster">' +
    (url ? `<img src="${e(url)}" alt="${e(ep.title)}" loading="lazy">` : "") +
    `<div class="ph">${e(initial)}</div>` +
    (ep.share_rate ? `<span class="share">${e(ep.share_rate)}%</span>` : "") +
    (ep.upstream ? `<span class="up">${e(ep.upstream)}</span>` : "") +
    "</div>"
  );
}

interface HitMatchInfo {
  title: string;
  rank_no: number;
  hot: number;
  snapshot_at: string;
  season: number;
}

const hitSeasonOf = (text: string): number => {
  const s = String(text || "").normalize("NFKC").toLowerCase();
  const m = s.match(/\bseason\s*(\d+)\b/) || s.match(/第\s*(\d+)\s*[季部]/);
  return m ? Number(m[1]) : 0;
};

/** 读取最新爆款快照，生成按剧名/别名/系列匹配的索引。 */
async function loadHitMatcher(env: Env, userId: number) {
  const snap = await env.DB.prepare(
    "SELECT id, fetched_at FROM hit_snapshots WHERE user_id=? AND status='ok' ORDER BY id DESC LIMIT 1",
  )
    .bind(userId)
    .first<{ id: number; fetched_at: string }>();
  const exact = new Map<string, HitMatchInfo>();
  const series = new Map<string, HitMatchInfo>();
  let count = 0;
  if (snap) {
    const hits = await env.DB.prepare(
      "SELECT title, norm_title, series_key, alt_titles, rank_no, hot FROM hit_dramas" +
        " WHERE user_id=? AND snapshot_id=?",
    )
      .bind(userId, snap.id)
      .all<{
        title: string;
        norm_title: string;
        series_key: string;
        alt_titles: string;
        rank_no: number;
        hot: number;
      }>();
    count = hits.results.length;
    for (const h of hits.results) {
      const info: HitMatchInfo = {
        title: h.title,
        rank_no: Number(h.rank_no || 0),
        hot: Number(h.hot || 0),
        snapshot_at: snap.fetched_at || "",
        season: hitSeasonOf(h.title),
      };
      const names = [h.title];
      try {
        const alts = JSON.parse(h.alt_titles || "[]");
        if (Array.isArray(alts)) names.push(...alts.map((x) => String(x)));
      } catch {
        // ignore
      }
      for (const name of names) {
        const key = normalizeHitKey(name);
        if (key && !exact.has(key)) exact.set(key, info);
      }
      const sk = h.series_key || hitSeriesKey(h.title);
      if (sk && !series.has(sk)) series.set(sk, info);
    }
  }
  const match = (title: string): HitMatchInfo | null => {
    const nk = normalizeHitKey(title);
    if (nk) {
      const hit = exact.get(nk);
      if (hit) return hit;
    }
    const sk = hitSeriesKey(title);
    if (!sk) return null;
    const hit = series.get(sk);
    if (!hit) return null;
    const season = hitSeasonOf(title);
    if (season && hit.season && season !== hit.season) return null;
    return hit;
  };
  return { snap, count, match };
}

const fmtHitHot = (n: number): string => {
  const v = Number(n || 0);
  if (v >= 1e8) return `${(v / 1e8).toFixed(1)}亿`;
  if (v >= 1e4) return `${(v / 1e4).toFixed(1)}万`;
  return v ? String(Math.round(v)) : "";
};

export async function viewEpisodes(env: Env, origin: string, user: User): Promise<string> {
  try {
    await maybeRecycleStaleEpisodes(env.DB);
  } catch {
    // 回收检查失败不影响页面
  }
  // 全平台共享剧库（回收站中的剧不在列表展示）
  const eps = await env.DB.prepare("SELECT * FROM episodes WHERE status<>'recycled' ORDER BY id DESC").all<Episode>();
  const allowShared = await allowSharedEpisodes(env.DB, user.id);
  const ownedRows = await env.DB.prepare("SELECT episode_id FROM user_episode_uploads WHERE user_id=?")
    .bind(user.id)
    .all<{ episode_id: number }>();
  const uploadedByMe = new Set(ownedRows.results.map((r) => Number(r.episode_id)));
  const hitData = await loadHitMatcher(env, user.id);
  const myLinkRows = await env.DB.prepare(
    "SELECT episode_id, promo_url, app_url FROM user_drama_links WHERE user_id=?",
  )
    .bind(user.id)
    .all<{ episode_id: number; promo_url: string; app_url: string }>();
  const myLinkMap = new Map(myLinkRows.results.map((r) => [r.episode_id, r]));
  const linkCounts = await env.DB.prepare(
    "SELECT episode_id AS id, COUNT(*) AS n FROM links WHERE user_id=? GROUP BY episode_id",
  )
    .bind(user.id)
    .all<{ id: number; n: number }>();
  const linkMap = new Map(linkCounts.results.map((r) => [r.id, r.n]));
  const globalClickRows = await env.DB.prepare(
    "SELECT l.episode_id AS id, COUNT(*) AS c FROM clicks k JOIN links l ON l.id=k.link_id GROUP BY l.episode_id",
  ).all<{ id: number; c: number }>();
  const globalClickMap = new Map(globalClickRows.results.map((r) => [r.id, Number(r.c || 0)]));
  const videoCounts = await episodeVideoCounts(env.ASSETS);
  const videoCountFor = (ep: Episode) => {
    const set = videoCounts.get(String(ep.external_id || ep.id));
    return set ? set.size : ep.video_file ? 1 : 0;
  };

  const missingMyLink = eps.results.filter((ep) => {
    const my = myLinkMap.get(ep.id);
    return ep.status === "active" && !(my && (my.promo_url || "").trim());
  }).length;

  const cards = eps.results
    .map((ep) => {
      const q = [ep.title, ep.external_id, ep.upstream, ep.series_name]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      const hasCopy = Boolean(episodeCopyTemplate(ep));
      const myLink = Boolean((myLinkMap.get(ep.id)?.promo_url || "").trim());
      const parts = videoCountFor(ep);
      const lang = ep.language || detectLanguage(ep.title, ep.promo_copy ?? "");
      const offline = ep.status === "offline";
      const missingCover = !offline && ep.status === "active" && !String(ep.cover_file || "").trim();
      const owned = ep.user_id === user.id || uploadedByMe.has(Number(ep.id));
      const blockedByScope = !offline && ep.status === "active" && !allowShared && !owned;
      const scopeMark = offline
        ? ""
        : missingCover
          ? ' <span class="tag" style="color:var(--red);border-color:var(--red)">缺封面不可发</span>'
          : blockedByScope
            ? ' <span class="tag" style="color:var(--red);border-color:var(--red)">当前范围不可发</span>'
            : owned
              ? ' <span class="tag" style="color:var(--green);border-color:var(--green)">我的上传</span>'
              : "";
      const hit = hitData.match(ep.title);
      const hitMark = hit
        ? `<span class="hitmark" title="${e(
            `官方爆款${hit.rank_no > 0 ? ` · 排名 #${hit.rank_no}` : ""}${
              hit.hot > 0 ? ` · 热度 ${fmtHitHot(hit.hot)}` : ""
            }${hit.snapshot_at ? ` · 同步 ${hit.snapshot_at}` : ""}`,
          )}">爆款${hit.rank_no > 0 ? ` #${e(String(hit.rank_no))}` : ""}</span>`
        : "";
      return (
        `<a class="dramacard" data-ep href="/episodes/${ep.id}" data-q="${e(q)}"${offline ? ' style="opacity:.66"' : ""}>` +
        posterBlock(ep, user.id) +
        '<div class="body">' +
        `<div class="name">${e(ep.title)}${hitMark}${offline ? ' <span class="tag" style="color:var(--red);border-color:var(--red)">已下线</span>' : scopeMark}</div>` +
        `<div class="sub">ID ${e(ep.external_id || "-")}${lang ? ` · ${e(lang)}` : ""}${ep.series_name ? ` · ${e(ep.series_name)}` : ""}</div>` +
        '<div class="foot">' +
        `<span><b>${parts}</b> 集</span>` +
        `<span>全平台点击 <b>${globalClickMap.get(ep.id) ?? 0}</b></span>` +
        `<span class="${myLink ? "ok" : "miss"}">${myLink ? "我的链接 ✓" : "缺我的链接"}</span>` +
        `<span class="${hasCopy ? "ok" : "miss"}">${offline ? "暂停发布" : hasCopy ? "文案 ✓" : "缺文案"}</span>` +
        "</div></div></a>"
      );
    })
    .join("");

  const body = `
<h1>选剧与素材（全平台共享剧库）</h1>
<div class="sub">全平台共用一份剧集资料与 R2 素材；每个用户使用自己的王牌推广链接，短链按「主页 × 剧」自动生成。无流量且入库超过 3 个月的剧会自动移入历史剧回收站，由管理员处理。</div>
<div class="sub">当前发布范围：<b>${allowShared ? "共享剧集 + 我上传的剧集" : "仅我上传的剧集（共享剧不参与排期）"}</b>；缺少封面的剧不会进入排期和发布，可在 <a href="/settings#episode-scope" style="color:var(--gold)">账号设置</a> 修改发布范围。</div>
<div class="searchbar">
  <input id="epq" placeholder="搜索剧名 / 剧 ID / 上游" autocomplete="off">
  <span class="tag">共享库共 ${eps.results.length} 部剧</span>
  ${missingMyLink ? `<span class="tag" style="color:var(--red);border-color:var(--red)">待补我的链接 ${missingMyLink} 部</span>` : ""}
  ${
    hitData.count
      ? `<span class="tag" style="color:var(--gold);border-color:#4a3a1c">官方爆款标记 · ${hitData.count} 部 · 同步 ${e(hitData.snap?.fetched_at || "-")}</span>`
      : ""
  }
</div>
<div class="dramagrid">${cards}</div>
<div id="eppager" class="card" style="display:none;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding:10px 14px;margin-bottom:12px">
  <span id="eppagerInfo" class="muted" style="font-size:13px"></span>
  <div id="eppagerBtns" style="display:flex;gap:6px;align-items:center;flex-wrap:wrap"></div>
</div>
<div id="epempty" class="card" style="display:none"><span class="muted">没有匹配的剧，换个关键词试试。</span></div>
<div class="card" id="register-new">
  <h2>登记新剧</h2>
  <div class="sub" style="margin-bottom:12px">完整登记共享剧资料：剧名、剧 ID、上游、剧方、分成、内容描述 / 推广文案、我的王牌链接与 APP 链接，并可同时上传封面图和多集视频（自动编号 EP01、EP02…）。</div>
  <div class="actions" style="margin-top:0">
    <a class="btn primary" href="/episodes/new">进入登记新剧 →</a>
    <span class="tag">剧 ID 已存在时只保存我的王牌链接，不会重复建剧</span>
  </div>
</div>
${
  eps.results.length
    ? ""
    : '<div class="card"><span class="muted">还没有登记剧。用下方表单登记，或运行桌面客户端拉取上传后自动登记。</span></div>'
}
<script>
(function () {
  var grid = document.querySelector('.dramagrid');
  if (!grid) return;
  var all = Array.prototype.slice.call(grid.querySelectorAll('[data-ep]'));
  var q = document.getElementById('epq');
  var empty = document.getElementById('epempty');
  var pager = document.getElementById('eppager');
  var pagerInfo = document.getElementById('eppagerInfo');
  var pagerBtns = document.getElementById('eppagerBtns');
  var ROWS_PER_PAGE = 3;
  var currentPage = 1;
  var pageSize = 0;
  var matched = all.slice();

  function columnCount() {
    var cols = getComputedStyle(grid).gridTemplateColumns || '';
    var count = cols.trim() ? cols.trim().split(/\\s+/).length : 1;
    return Math.max(1, count);
  }
  function totalPages() {
    return Math.max(1, Math.ceil(matched.length / Math.max(1, pageSize)));
  }
  function pageBtn(page, label, active, disabled) {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn sm';
    b.textContent = label;
    if (active) b.style.cssText = 'background:var(--gold);color:#1a1206;border-color:var(--gold)';
    if (disabled) {
      b.disabled = true;
      b.style.opacity = '.4';
      b.style.pointerEvents = 'none';
    } else {
      b.setAttribute('data-eppage', String(page));
    }
    return b;
  }
  function renderPager() {
    if (!pager) return;
    var tp = totalPages();
    currentPage = Math.max(1, Math.min(currentPage, tp));
    pager.style.display = matched.length ? 'flex' : 'none';
    if (pagerInfo) {
      var filtering = q && q.value.trim();
      var totalText = filtering
        ? '匹配 ' + matched.length + ' 部 / 共 ' + all.length + ' 部'
        : '共 ' + all.length + ' 部';
      pagerInfo.textContent =
        totalText + ' · 第 ' + currentPage + '/' + tp + ' 页（每页 ' + ROWS_PER_PAGE +
        ' 行 · 当前每页 ' + pageSize + ' 部）';
    }
    if (!pagerBtns) return;
    pagerBtns.innerHTML = '';
    if (!matched.length) return;
    var frag = document.createDocumentFragment();
    frag.appendChild(pageBtn(currentPage - 1, '上一页', false, currentPage <= 1));
    var start = Math.max(1, currentPage - 2);
    var end = Math.min(tp, currentPage + 2);
    if (start > 1) {
      frag.appendChild(pageBtn(1, '1', currentPage === 1));
      if (start > 2) {
        var dots1 = document.createElement('span');
        dots1.className = 'muted';
        dots1.textContent = '…';
        frag.appendChild(dots1);
      }
    }
    for (var i = start; i <= end; i++) frag.appendChild(pageBtn(i, String(i), i === currentPage));
    if (end < tp) {
      if (end < tp - 1) {
        var dots2 = document.createElement('span');
        dots2.className = 'muted';
        dots2.textContent = '…';
        frag.appendChild(dots2);
      }
      frag.appendChild(pageBtn(tp, String(tp), currentPage === tp));
    }
    frag.appendChild(pageBtn(currentPage + 1, '下一页', false, currentPage >= tp));
    pagerBtns.appendChild(frag);
  }
  function render(keepAnchor) {
    var nextSize = columnCount() * ROWS_PER_PAGE;
    if (!pageSize) pageSize = nextSize;
    var anchor = keepAnchor && pageSize ? (currentPage - 1) * pageSize : 0;
    pageSize = nextSize;
    var tp = totalPages();
    currentPage = keepAnchor
      ? Math.floor(anchor / pageSize) + 1
      : Math.min(currentPage, tp);
    currentPage = Math.max(1, Math.min(currentPage, tp));
    var startIdx = (currentPage - 1) * pageSize;
    var endIdx = startIdx + pageSize;
    var matchedIndex = 0;
    all.forEach(function (card) {
      if (matched.indexOf(card) < 0) {
        card.style.display = 'none';
        return;
      }
      var idx = matchedIndex++;
      card.style.display = idx >= startIdx && idx < endIdx ? '' : 'none';
    });
    if (empty) empty.style.display = all.length > 0 && !matched.length ? 'block' : 'none';
    renderPager();
  }
  function applyFilter() {
    var v = q ? q.value.trim().toLowerCase() : '';
    matched = all.filter(function (card) {
      return !v || (card.getAttribute('data-q') || '').indexOf(v) >= 0;
    });
    currentPage = 1;
    render(false);
  }
  if (q) q.addEventListener('input', applyFilter);
  if (pagerBtns) {
    pagerBtns.addEventListener('click', function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest('[data-eppage]') : null;
      if (!btn) return;
      var target = parseInt(btn.getAttribute('data-eppage'), 10);
      if (!target || target === currentPage) return;
      currentPage = target;
      render(false);
      var top = grid.getBoundingClientRect().top + window.scrollY - 80;
      if (window.scrollY > top) window.scrollTo({ top: top, behavior: 'smooth' });
    });
  }
  var resizeTimer = null;
  window.addEventListener('resize', function () {
    if (resizeTimer) clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () { render(true); }, 150);
  });
  applyFilter();
})();
</script>
`;
  return page("选剧与素材", "/episodes", body, user);
}

// ---------------------------------------------------------------- 服务端登记新剧（完整资料 + 素材上传）
export function viewNewEpisode(user: User, msg = ""): string {
  const languageOptions = ["英语", "繁体中文", "中文", "阿拉伯语", "日语", "西班牙语", "韩语", "泰语"]
    .map((x) => `<option value="${e(x)}"></option>`)
    .join("");
  const body = `
<div style="margin-bottom:14px"><a class="btn sm" href="/episodes">← 返回剧列表</a></div>
<h1>登记新剧</h1>
<div class="sub">在服务端完整登记一部共享剧：填写基础资料、内容描述 / 推广文案与链接，并直接上传封面图和多集视频。素材上传到全平台共享 R2 目录，发布程序会自动按 EP 编号取用。剧 ID 已存在时不会重复建剧，只保存你的王牌链接；修改已有剧共享资料请进入详情页。</div>
${msg ? `<div class="card" style="color:var(--gold)">${e(msg)}</div>` : ""}
<form id="newEpisodeForm" method="post" action="/episodes/add">
  <div class="card">
    <h2>基础信息</h2>
    <div class="formrow">
      <div><label>剧 ID（上游剧集 ID，可选）</label><input name="external_id" placeholder="462421" pattern="[A-Za-z0-9_.\\-]{1,64}" title="仅支持字母、数字、下划线、短横线、点，最长 64 位"></div>
      <div><label>剧名（必填）</label><input name="title" required maxlength="200" placeholder="Fated to Be the Alpha King's Family"></div>
      <div><label>剧方 ID</label><input name="publisher_id" placeholder="28512"></div>
      <div><label>上游平台</label><input name="upstream" placeholder="StardustTV"></div>
    </div>
    <div class="formrow">
      <div><label>系列 / 来源</label><input name="series_name" placeholder="例如：官方短剧 / 翻译剧"></div>
      <div><label>语言（留空自动识别）</label><input name="language" list="wp-langs" placeholder="英语 / 繁体中文 / 中文…"></div>
      <div><label>分成 %</label><input name="share_rate" type="number" step="0.1" min="0" max="100" value="57.6"></div>
      <div><label>内部备注</label><input name="note" placeholder="可选"></div>
    </div>
    <datalist id="wp-langs">${languageOptions}</datalist>
  </div>
  <div class="card">
    <h2>内容描述与链接</h2>
    <div class="formrow">
      <div style="grid-column:1 / span 2"><label>我的王牌推广链接（必填）</label><input name="promo_url" type="url" required placeholder="https://abroad.yd126.com/ab_short/..."></div>
      <div style="grid-column:3 / span 2"><label>我的 APP 链接（可选）</label><input name="app_url" type="url" placeholder="https://abroad.yd126.com/ab_short/..."></div>
    </div>
    <div>
      <label>内容描述 / 官方推广文案模板</label>
      <textarea name="promo_copy" rows="8" maxlength="5000" placeholder="填写剧情简介或发帖文案；可带王牌推广链接和 APP 链接，系统会自动替换为占位符。"></textarea>
      <div class="muted" style="font-size:12px;margin-top:6px">发布时作为帖子内容描述使用；文中的王牌推广链接和 APP 链接会自动替换为当前账号各主页的归因短链（模板占位符 {{PROMO_LINK}} / {{APP_LINK}}）。留空则使用系统默认文案。最多 5000 字。</div>
    </div>
  </div>
  <div class="card">
    <h2>上传封面与剧集</h2>
    <div class="scope-grid">
      <div>
        <label>封面图片（JPG / PNG / WebP，≤10MB）</label>
        <input id="coverInput" type="file" accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp">
        <div id="coverPicked" class="filelist"></div>
      </div>
      <div>
        <label>分集视频（可多选，MP4 / MOV / WebM / M4V，单文件≤90MB）</label>
        <input id="videosInput" type="file" multiple accept=".mp4,.mov,.webm,.m4v,video/mp4,video/quicktime,video/webm,video/x-m4v">
        <div id="videosPicked" class="filelist"></div>
      </div>
    </div>
    <div class="muted" style="font-size:12px;margin-top:8px">视频会按文件名自然顺序自动编号为 ep01、ep02…；已有分集时自动接着编号。封面会写入共享剧的 cover_file，发布前请确保已上传封面。</div>
    <div id="newUploadBox" class="uploadbox" style="display:none">
      <div style="display:flex;justify-content:space-between;gap:12px;align-items:center;margin-bottom:6px">
        <span id="newUploadStatus" class="muted" style="font-size:12px"></span>
        <span id="newUploadPct" class="tag">0%</span>
      </div>
      <div class="progress"><span id="newUploadBar"></span></div>
    </div>
  </div>
  <div class="actions">
    <button id="newEpSubmit" class="btn primary" type="submit">登记新剧并上传素材</button>
    <span class="tag">登记完成后自动进入剧集详情页，可继续补传或修改资料</span>
  </div>
</form>
<script>${EPISODE_UPLOAD_JS}
(function () {
  var form = document.getElementById('newEpisodeForm');
  if (!form) return;
  var coverInput = document.getElementById('coverInput');
  var videosInput = document.getElementById('videosInput');
  var coverPicked = document.getElementById('coverPicked');
  var videosPicked = document.getElementById('videosPicked');
  var box = document.getElementById('newUploadBox');
  var statusEl = document.getElementById('newUploadStatus');
  var pctEl = document.getElementById('newUploadPct');
  var bar = document.getElementById('newUploadBar');
  var submitBtn = document.getElementById('newEpSubmit');
  function show(pct, text, isErr) {
    box.style.display = 'block';
    var p = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
    bar.style.width = p + '%';
    pctEl.textContent = p + '%';
    statusEl.textContent = text || '';
    statusEl.style.color = isErr ? 'var(--red)' : '';
  }
  function renderPicked() {
    var cover = coverInput.files && coverInput.files[0];
    var videos = wpSortFiles(videosInput.files);
    coverPicked.innerHTML = cover ? '已选封面：' + wpEsc(cover.name) + '（' + wpBytes(cover.size) + '）' : '';
    if (!videos.length) {
      videosPicked.innerHTML = '';
    } else {
      videosPicked.innerHTML = '已选 ' + videos.length + ' 个视频，将按以下顺序上传：<br>' +
        videos.map(function (f, i) {
          return (i + 1) + '. ' + wpEsc(f.name) + '（' + wpBytes(f.size) + '）';
        }).join('<br>');
    }
  }
  coverInput.addEventListener('change', renderPicked);
  videosInput.addEventListener('change', renderPicked);
  form.addEventListener('submit', async function (ev) {
    ev.preventDefault();
    if (!form.reportValidity()) return;
    var cover = coverInput.files && coverInput.files[0];
    var videos = wpSortFiles(videosInput.files);
    try {
      wpValidatePicked(cover, videos);
    } catch (err) {
      show(0, err && err.message ? err.message : String(err), true);
      return;
    }
    submitBtn.disabled = true;
    try {
      var params = new URLSearchParams();
      for (var i = 0; i < form.elements.length; i++) {
        var el = form.elements[i];
        if (!el.name || el.disabled || el.type === 'file' || el.type === 'submit' || el.type === 'button') continue;
        params.append(el.name, el.value);
      }
      show(0, '正在登记剧集资料…', false);
      var resp = await fetch('/episodes/add', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/x-www-form-urlencoded',
          'Accept': 'application/json',
          'X-Requested-With': 'fetch'
        },
        body: params.toString()
      });
      var data = null;
      try { data = await resp.json(); } catch (err) { data = null; }
      if (!resp.ok || !data || !data.ok) {
        throw new Error((data && data.error) || ('登记失败（HTTP ' + resp.status + '），如登录已过期请刷新页面后重试'));
      }
      var id = data.id;
      if (!id) throw new Error('登记成功但未返回剧集 ID，请返回剧集列表查看');
      if (data.can_manage === false) {
        var m = data.message || '已保存我的王牌链接';
        if (cover || videos.length) m += '；当前账号不是该剧上传者或管理员，所选素材未上传';
        window.location.href = '/episodes/' + id + '?msg=' + encodeURIComponent(m);
        return;
      }
      var total = (cover ? cover.size : 0) + videos.reduce(function (s, f) { return s + f.size; }, 0);
      var done = 0;
      var uploaded = 0;
      var names = [];
      var errors = [];
      function pctFor(loaded) {
        if (!total) return 0;
        return Math.min(99, Math.round(((done + loaded) / total) * 100));
      }
      if (cover) {
        show(0, '正在上传封面：' + cover.name + '（' + wpBytes(cover.size) + '）', false);
        try {
          var cr = await wpUploadAsset(id, 'cover', cover, function (loaded, t) {
            show(pctFor(loaded), '正在上传封面：' + cover.name + '（' + wpBytes(loaded) + ' / ' + wpBytes(t) + '）', false);
          });
          uploaded += 1;
          names.push(cr.name || cover.name);
        } catch (err) {
          errors.push('封面 ' + cover.name + '：' + err.message);
        }
        done += cover.size;
      }
      for (var j = 0; j < videos.length; j++) {
        var f = videos[j];
        var label = '第 ' + (j + 1) + '/' + videos.length + ' 个视频：' + f.name;
        show(pctFor(0), '正在上传' + label + '（' + wpBytes(f.size) + '）', false);
        try {
          var vr = await wpUploadAsset(id, 'video', f, function (loaded, t) {
            show(pctFor(loaded), '正在上传' + label + '（' + wpBytes(loaded) + ' / ' + wpBytes(t) + '）', false);
          });
          uploaded += 1;
          names.push(vr.name || f.name);
        } catch (err2) {
          errors.push('视频 ' + f.name + '：' + err2.message);
        }
        done += f.size;
        show(pctFor(0), '已处理 ' + (j + 1) + '/' + videos.length + ' 个视频', false);
      }
      var summary = data.created ? '新剧已登记' : (data.message || '已更新剧集资料');
      if (uploaded) summary += '，已上传 ' + uploaded + ' 个素材（' + names.join('、') + '）';
      if (errors.length) summary += '；部分素材上传失败：' + errors.join('；');
      show(100, summary, errors.length > 0);
      window.location.href = '/episodes/' + id + '?msg=' + encodeURIComponent(summary);
    } catch (err) {
      show(0, (err && err.message ? err.message : String(err)), true);
      submitBtn.disabled = false;
    }
  });
})();
</script>`;
  return page("登记新剧", "/episodes", body, user);
}

// ---------------------------------------------------------------- 剧内容（单剧详情）
export async function viewEpisodeDetail(
  env: Env,
  origin: string,
  id: number,
  user: User,
  msg = "",
): Promise<string> {
  const ep = await env.DB.prepare("SELECT * FROM episodes WHERE id=?").bind(id).first<Episode>();
  if (!ep) {
    return page(
      "剧集不存在",
      "/episodes",
      '<div class="card"><h1>剧集不存在</h1><p class="muted">该剧可能已被删除。</p>' +
        '<a class="btn" href="/episodes">返回剧列表</a></div>',
      user,
    );
  }

  const myLink = await getUserDramaLink(env.DB, user.id, id);
  const myPromo = (myLink?.promo_url || "").trim();
  const myApp = (myLink?.app_url || "").trim();
  const uploader = await env.DB.prepare("SELECT id,email,name FROM users WHERE id=?")
    .bind(ep.user_id)
    .first<{ id: number; email: string; name: string }>();
  const canManage = user.role === "admin" || ep.user_id === user.id;
  const assetDir = assetFolder(ep, user.id);
  const offline = ep.status === "offline";
  const recycled = ep.status === "recycled";
  const hitData = await loadHitMatcher(env, user.id);
  const hit = hitData.match(ep.title);
  const links = await env.DB.prepare(
    "SELECT l.*, a.platform, a.name, (SELECT COUNT(*) FROM clicks k WHERE k.link_id=l.id) AS clicks" +
      " FROM links l LEFT JOIN accounts a ON l.account_id=a.id WHERE l.user_id=? AND l.episode_id=? ORDER BY l.id",
  )
    .bind(user.id, ep.id)
    .all<{
      code: string;
      kind: string;
      platform: string | null;
      name: string | null;
      clicks: number;
    }>();
  const globalStat = await env.DB.prepare(
    "SELECT" +
      " (SELECT COUNT(*) FROM clicks k JOIN links l ON l.id=k.link_id WHERE l.episode_id=?) AS clicks," +
      " (SELECT COUNT(*) FROM posts p WHERE p.episode_id=? AND p.status='published') AS published," +
      " (SELECT COUNT(*) FROM user_drama_links ul WHERE ul.episode_id=? AND COALESCE(ul.promo_url,'')<>'') AS link_users",
  )
    .bind(id, id, id)
    .first<{ clicks: number; published: number; link_users: number }>();

  const linkRows = links.results
    .map(
      (r) =>
        `<tr><td>${platformBadge(r.platform ?? "")}</td><td>${e(r.name ?? "-")}</td>` +
        `<td>${e(r.kind === "episode" ? "推广" : "APP")}</td>` +
        `<td class="mono muted">/l/${e(r.code)}</td><td>${r.clicks}</td>` +
        `<td><button class="btn sm" data-copy="copy-${e(r.code)}" data-label="复制短链">复制短链</button>` +
        `<span id="copy-${e(r.code)}" hidden>${e(origin)}/l/${e(r.code)}</span></td></tr>`,
    )
    .join("");

  const assets = await listAssets(env.ASSETS, ep, user.id);
  const parts =
    assets.filter((a) => /^ep\d+\.(mp4|mov|webm|m4v)$/i.test(a.name)).length || (ep.video_file ? 1 : 0);
  const lang = ep.language || detectLanguage(ep.title, ep.promo_copy ?? "");
  const template = episodeCopyTemplate(ep);
  let assetHtml: string;
  if (assets.length) {
    const assetRows = assets
      .map(({ name, size }) => {
        const src = `/assets/${assetDir.split("/").map(encodeURIComponent).join("/")}/${encodeURIComponent(name)}`;
        const low = name.toLowerCase();
        const kind = VIDEO_EXT.some((x) => low.endsWith(x))
          ? "视频"
          : IMG_EXT.some((x) => low.endsWith(x))
            ? "图片"
            : "其他";
        const preview =
          kind === "图片"
            ? `<img class="thumb" src="${e(src)}" alt="${e(name)}" loading="lazy">`
            : kind === "视频"
              ? `<a class="btn sm" href="${e(src)}" target="_blank" rel="noopener">播放</a>`
              : '<span class="muted">-</span>';
        return `<tr><td>${preview}</td><td class="mono">${e(name)}</td><td>${humanSize(size)}</td><td>${kind}</td></tr>`;
      })
      .join("");
    assetHtml = `<table><thead><tr><th>预览</th><th>文件</th><th>大小</th><th>类型</th></tr></thead><tbody>${assetRows}</tbody></table>`;
  } else {
    assetHtml = `<div class="muted" style="font-size:12px">R2 目录 <span class="mono">assets/${e(assetDir)}/</span> 下暂无文件。
      用桌面客户端拉取并上传会自动登记整部剧（剧名 / 上游 / 分成 / 推广链接 / 封面 / 视频），也可运行
      <span class="mono">npm run assets:upload</span> 后点「扫描 R2 素材」。</div>`;
  }

  const uploadCard =
    canManage && !recycled
      ? `<div class="card" id="ep-upload">
  <h2>上传封面 / 分集视频</h2>
  <div class="sub" style="margin-top:0">上传文件会保存到当前剧的共享 R2 素材目录。视频按文件名自然顺序自动接着已有最大分集编号追加（当前 ${parts} 集）；单文件不超过 90MB。</div>
  <div class="scope-grid">
    <div>
      <label>封面图片（JPG / PNG / WebP，≤10MB，上传后替换当前封面）</label>
      <input id="detailCoverInput" type="file" accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp">
      <div id="detailCoverPicked" class="filelist"></div>
    </div>
    <div>
      <label>分集视频（可多选，MP4 / MOV / WebM / M4V，单文件≤90MB）</label>
      <input id="detailVideosInput" type="file" multiple accept=".mp4,.mov,.webm,.m4v,video/mp4,video/quicktime,video/webm,video/x-m4v">
      <div id="detailVideosPicked" class="filelist"></div>
    </div>
  </div>
  <div class="actions">
    <button id="detailUploadBtn" class="btn primary" type="button">上传所选素材</button>
    <span class="tag">已有分集 ${parts} 集；新视频自动接着已有最大编号追加</span>
  </div>
  <div id="detailUploadBox" class="uploadbox" style="display:none">
    <div style="display:flex;justify-content:space-between;gap:12px;align-items:center;margin-bottom:6px">
      <span id="detailUploadStatus" class="muted" style="font-size:12px"></span>
      <span id="detailUploadPct" class="tag">0%</span>
    </div>
    <div class="progress"><span id="detailUploadBar"></span></div>
  </div>
</div>`
      : "";
  const uploadScript =
    canManage && !recycled
      ? `<script>${EPISODE_UPLOAD_JS}
(function () {
  var btn = document.getElementById('detailUploadBtn');
  if (!btn) return;
  var coverInput = document.getElementById('detailCoverInput');
  var videosInput = document.getElementById('detailVideosInput');
  var coverPicked = document.getElementById('detailCoverPicked');
  var videosPicked = document.getElementById('detailVideosPicked');
  var box = document.getElementById('detailUploadBox');
  var statusEl = document.getElementById('detailUploadStatus');
  var pctEl = document.getElementById('detailUploadPct');
  var bar = document.getElementById('detailUploadBar');
  function show(pct, text, isErr) {
    box.style.display = 'block';
    var p = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
    bar.style.width = p + '%';
    pctEl.textContent = p + '%';
    statusEl.textContent = text || '';
    statusEl.style.color = isErr ? 'var(--red)' : '';
  }
  function renderPicked() {
    var cover = coverInput.files && coverInput.files[0];
    var videos = wpSortFiles(videosInput.files);
    coverPicked.innerHTML = cover ? '已选封面：' + wpEsc(cover.name) + '（' + wpBytes(cover.size) + '）' : '';
    if (!videos.length) {
      videosPicked.innerHTML = '';
    } else {
      videosPicked.innerHTML = '已选 ' + videos.length + ' 个视频，将按以下顺序上传：<br>' +
        videos.map(function (f, i) {
          return (i + 1) + '. ' + wpEsc(f.name) + '（' + wpBytes(f.size) + '）';
        }).join('<br>');
    }
  }
  coverInput.addEventListener('change', renderPicked);
  videosInput.addEventListener('change', renderPicked);
  btn.addEventListener('click', async function () {
    var cover = coverInput.files && coverInput.files[0];
    var videos = wpSortFiles(videosInput.files);
    if (!cover && !videos.length) {
      show(0, '请先选择封面图片或分集视频', true);
      return;
    }
    try {
      wpValidatePicked(cover, videos);
    } catch (err) {
      show(0, err && err.message ? err.message : String(err), true);
      return;
    }
    btn.disabled = true;
    var total = (cover ? cover.size : 0) + videos.reduce(function (s, f) { return s + f.size; }, 0);
    var done = 0;
    var uploaded = 0;
    var errors = [];
    function pctFor(loaded) {
      if (!total) return 0;
      return Math.min(99, Math.round(((done + loaded) / total) * 100));
    }
    if (cover) {
      show(0, '正在上传封面：' + cover.name + '（' + wpBytes(cover.size) + '）', false);
      try {
        await wpUploadAsset(${ep.id}, 'cover', cover, function (loaded, t) {
          show(pctFor(loaded), '正在上传封面：' + cover.name + '（' + wpBytes(loaded) + ' / ' + wpBytes(t) + '）', false);
        });
        uploaded += 1;
      } catch (err) {
        errors.push('封面 ' + cover.name + '：' + err.message);
      }
      done += cover.size;
    }
    for (var j = 0; j < videos.length; j++) {
      var f = videos[j];
      var label = '第 ' + (j + 1) + '/' + videos.length + ' 个视频：' + f.name;
      show(pctFor(0), '正在上传' + label + '（' + wpBytes(f.size) + '）', false);
      try {
        await wpUploadAsset(${ep.id}, 'video', f, function (loaded, t) {
          show(pctFor(loaded), '正在上传' + label + '（' + wpBytes(loaded) + ' / ' + wpBytes(t) + '）', false);
        });
        uploaded += 1;
      } catch (err2) {
        errors.push('视频 ' + f.name + '：' + err2.message);
      }
      done += f.size;
      show(pctFor(0), '已处理 ' + (j + 1) + '/' + videos.length + ' 个视频', false);
    }
    if (uploaded > 0) {
      var msg = '已上传 ' + uploaded + ' 个素材';
      if (errors.length) msg += '；部分失败：' + errors.join('；');
      show(100, msg, errors.length > 0);
      setTimeout(function () {
        window.location.href = '/episodes/${ep.id}?msg=' + encodeURIComponent(msg);
      }, 600);
    } else {
      show(0, errors.join('；') || '上传失败', true);
      btn.disabled = false;
    }
  });
})();
</script>`
      : "";

  const statusText = recycled ? "回收站中" : offline ? "已下线" : "发布中";
  const statusColor = recycled || offline ? "var(--red)" : "var(--green)";
  const manageActions =
    canManage && !recycled
      ? `<form method="post" action="/episodes/${ep.id}/status" style="display:inline"
        onsubmit="return confirm('${offline ? "重新上线后，全平台自动计划会重新纳入这部剧。确定上线？" : "下线会影响全平台：所有用户未开始的任务会被取消；已发布内容保留。确定下线？"}')">
        <input type="hidden" name="status" value="${offline ? "active" : "offline"}">
        <button class="btn sm ${offline ? "primary" : "danger"}" type="submit">${offline ? "重新上线" : "下线剧集"}</button>
      </form>
      <form method="post" action="/episodes/${ep.id}/scan" style="display:inline">
        <button class="btn sm" type="submit">扫描 R2 素材</button>
      </form>
      <form method="post" action="/episodes/${ep.id}/delete" style="display:inline"
        onsubmit="return confirm('确定彻底删除这部共享剧？全平台的短链、记录、文案以及 R2 素材会一并删除，无法恢复。')">
        <button class="btn sm danger" type="submit">删除剧</button>
      </form>`
      : "";
  const metadataHtml = canManage
    ? `<form method="post" action="/episodes/${ep.id}/update">
    <div class="formrow">
      <div><label>剧名</label><input name="title" value="${e(ep.title)}"></div>
      <div><label>封面文件名</label><input name="cover_file" value="${e(ep.cover_file)}"></div>
      <div><label>视频文件名</label><input name="video_file" value="${e(ep.video_file)}"></div>
      <div><label>分成 %</label><input name="share_rate" type="number" step="0.1" value="${e(ep.share_rate)}"></div>
    </div>
    <div class="formrow">
      <div><label>系列 / 来源</label><input name="series_name" value="${e(ep.series_name)}"></div>
      <div><label>上游</label><input name="upstream" value="${e(ep.upstream)}"></div>
      <div><label>备注</label><input name="note" value="${e(ep.note)}"></div>
    </div>
    <div class="formrow">
      <div style="grid-column:1/-1"><label>官方推广文案模板（{{PROMO_LINK}} / {{APP_LINK}} 生成任务时替换成各用户自己的平台短链）</label>
        <textarea name="promo_copy" rows="6" placeholder="从推广列表拉取时自动填充">${e(template)}</textarea></div>
    </div>
    <div class="actions">
      <button class="btn primary" type="submit">保存共享资料</button>
      <span class="tag">只有上传者和管理员可以修改；不会改动任何用户的王牌链接</span>
    </div>
  </form>`
    : `<div class="muted" style="font-size:12px">只有上传者（${e(uploader?.name || uploader?.email || `#${ep.user_id}`)}）和管理员可以修改共享剧资料。</div>
    <div class="formrow" style="margin-top:8px">
      <div><label>剧名</label><input value="${e(ep.title)}" readonly></div>
      <div><label>系列 / 来源</label><input value="${e(ep.series_name || "")}" readonly></div>
      <div><label>上游</label><input value="${e(ep.upstream || "")}" readonly></div>
      <div><label>分成 %</label><input value="${e(ep.share_rate)}" readonly></div>
    </div>
    <div class="formrow">
      <div style="grid-column:1/-1"><label>官方推广文案模板</label>
        <textarea rows="6" readonly>${e(template)}</textarea></div>
    </div>`;

  const body = `
<div style="margin-bottom:14px"><a class="btn sm" href="/episodes">← 返回剧列表</a>
  ${recycled && user.role === "admin" ? ' <a class="btn sm" href="/recycle-bin">去回收站</a>' : ""}</div>
${msg ? `<div class="card" style="color:var(--gold)">${e(msg)}</div>` : ""}
<div class="detailhead">
  ${posterBlock(ep, user.id)}
  <div>
    <h1>${e(ep.title)}</h1>
    <div class="sub" style="margin-bottom:0">${e(ep.series_name || "未填写系列 / 来源")}</div>
    <div class="pills">
      ${hit ? `<span class="pill hitpill">官方爆款${hit.rank_no > 0 ? ` #${e(String(hit.rank_no))}` : ""}${hit.hot > 0 ? ` · 热度 ${e(fmtHitHot(hit.hot))}` : ""}</span>` : ""}
      <span class="pill" style="color:${statusColor};border-color:${statusColor}">${statusText}</span>
      <span class="pill">剧 ID ${e(ep.external_id || "-")}</span>
      <span class="pill">语言 ${e(lang || "未识别")}</span>
      <span class="pill">剧方 ${e(ep.publisher_id || "-")}</span>
      <span class="pill">上游 ${e(ep.upstream || "-")}</span>
      <span class="pill">分成 ${e(ep.share_rate)}%</span>
      <span class="pill">分集 ${parts}</span>
      <span class="pill">全平台点击 ${globalStat?.clicks ?? 0}</span>
      <span class="pill">全平台已发 ${globalStat?.published ?? 0}</span>
      <span class="pill">已配链接用户 ${globalStat?.link_users ?? 0}</span>
      <span class="pill">上传者 ${e(uploader?.name || uploader?.email || `#${ep.user_id}`)}</span>
      ${recycled && ep.recycled_at ? `<span class="pill">回收时间 ${e(ep.recycled_at)}</span>` : ""}
    </div>
    <div class="actions">
      ${manageActions}
      ${!myPromo && !recycled ? '<span class="tag" style="color:var(--red);border-color:var(--red)">待补我的王牌链接：缺链接不会排入我的任务</span>' : ""}
    </div>
  </div>
</div>

<div class="card">
  <h2>我的王牌链接</h2>
  <div class="sub" style="margin-top:0">每部剧在王牌侧都有独立推广链接；这里只保存并用于当前账号自己的主页和任务。链接原样保存、原样跳转，不追加参数、不改写，王牌归因不受影响。</div>
  ${myPromo ? "" : '<div class="miss" style="margin-bottom:8px">还没有填写我的王牌推广链接，该剧不会进入当前账号的排期。</div>'}
  <form method="post" action="/episodes/${ep.id}/my-links">
    <div class="formrow">
      <div><label>我的王牌推广链接</label><input name="promo_url" required value="${e(myPromo)}" placeholder="https://abroad.yd126.com/ab_short/..."></div>
      <div><label>我的 APP 链接（可选）</label><input name="app_url" value="${e(myApp)}" placeholder="https://abroad.yd126.com/ab_short/..."></div>
    </div>
    <div class="actions">
      <button class="btn primary" type="submit">保存我的王牌链接</button>
      <span class="tag">保存后自动更新当前账号所有主页的 /l/ 短链目标，历史帖子短链同步生效</span>
    </div>
  </form>
</div>

<div class="card">
  <h2>共享剧资料与推广文案模板</h2>
  ${metadataHtml}
</div>

${uploadCard}

<div class="card">
  <h2>R2 素材目录（全平台共享）</h2>
  ${assetHtml}
</div>

<div class="card">
  <h2>我的分发短链</h2>
  <table><thead><tr><th>平台</th><th>主页</th><th>类型</th><th>路径</th><th>点击</th><th></th></tr></thead>
  <tbody>${linkRows || '<tr><td colspan="6" class="muted">还没有短链。新增主页或保存我的王牌链接后会自动生成。</td></tr>'}</tbody></table>
</div>
${uploadScript}
`;
  return page(ep.title, "/episodes", body, user);
}

/** 历史剧回收站（仅管理员）：展示自动回收的剧，可恢复上线或彻底删除。 */
export async function viewRecycleBin(env: Env, user: User, msg = ""): Promise<string> {
  const rows = await env.DB.prepare(
    "SELECT e.*," +
      " (SELECT COUNT(*) FROM clicks k JOIN links l ON l.id=k.link_id WHERE l.episode_id=e.id) AS clicks," +
      " (SELECT COUNT(*) FROM posts p WHERE p.episode_id=e.id AND p.status='published') AS published" +
      " FROM episodes e WHERE e.status='recycled' ORDER BY e.recycled_at DESC, e.id DESC",
  ).all<Episode & { clicks: number; published: number }>();
  const items = rows.results
    .map(
      (ep) =>
        `<tr><td><a href="/episodes/${ep.id}">${e(ep.title)}</a></td>` +
        `<td class="mono">${e(ep.external_id || "-")}</td>` +
        `<td>${e(ep.language || "-")}</td>` +
        `<td>${e(ep.created_at)}</td>` +
        `<td>${e(ep.recycled_at || "-")}</td>` +
        `<td>${Number(ep.clicks || 0)}</td>` +
        `<td>${Number(ep.published || 0)}</td>` +
        `<td><form method="post" action="/recycle-bin/${ep.id}/restore" style="display:inline">` +
        '<button class="btn sm primary" type="submit">恢复上线</button></form> ' +
        `<form method="post" action="/recycle-bin/${ep.id}/delete" style="display:inline"` +
        ` onsubmit="return confirm('彻底删除《${e(ep.title)}》？全平台关联记录与 R2 素材将永久删除。')">` +
        '<button class="btn sm danger" type="submit">彻底删除</button></form></td></tr>',
    )
    .join("");
  const body = `
<h1>历史剧回收站</h1>
<div class="sub">入库超过 3 个月、全平台无点击且无互动数据、并且没有待发任务或计划的共享剧，会自动移入这里；不会因为单个用户超过 100 部而删除共享剧。管理员可恢复上线或彻底删除，系统每 6 小时最多自动检查一次。</div>
${msg ? `<div class="card" style="color:var(--gold)">${e(msg)}</div>` : ""}
<div class="actions" style="margin-bottom:12px">
  <form method="post" action="/recycle-bin/scan" style="display:inline">
    <button class="btn primary" type="submit">立即检查可回收剧</button>
  </form>
  <span class="tag">回收站中共 ${rows.results.length} 部剧</span>
</div>
<div class="card">
<table><thead><tr><th>剧名</th><th>剧 ID</th><th>语言</th><th>入库时间</th><th>回收时间</th><th>全平台点击</th><th>已发布</th><th>操作</th></tr></thead>
<tbody>${items || '<tr><td colspan="8" class="muted">回收站为空。</td></tr>'}</tbody></table>
</div>`;
  return page("历史剧回收站", "/recycle-bin", body, user);
}

// ---------------------------------------------------------------- 发布队列
function datetimeLocalValue(ts: string): string {
  const m = /^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})/.exec(ts || "");
  return m ? `${m[1]}T${m[2]}` : "";
}

export async function viewQueue(
  env: Env,
  user: User,
  note = "",
  params?: URLSearchParams,
): Promise<string> {
  const q = (params?.get("q") ?? "").trim().slice(0, 80);
  const statusRaw = (params?.get("status") ?? "").trim();
  const status = ["pending", "processing", "published", "failed", "duplicate"].includes(statusRaw)
    ? statusRaw
    : "";
  const fromRaw = (params?.get("from") ?? "").trim();
  const toRaw = (params?.get("to") ?? "").trim();
  const from = /^\d{4}-\d{2}-\d{2}$/.test(fromRaw) ? fromRaw : "";
  const to = /^\d{4}-\d{2}-\d{2}$/.test(toRaw) ? toRaw : "";
  const pageSize = 50;
  const pageReq = Math.max(1, Number(params?.get("page") ?? 1) || 1);

  // 计划状态口径与列表展示一致：有帖子时取第一帖状态，否则取计划状态
  const effStatus = "COALESCE((SELECT x.status FROM posts x WHERE x.plan_id=p.id ORDER BY x.id LIMIT 1), p.status)";
  const where: string[] = ["p.user_id=?"];
  const whereBinds: Array<string | number> = [user.id];
  if (q) {
    where.push("(a.name LIKE ? OR e.title LIKE ? OR COALESCE(p.note,'') LIKE ?)");
    whereBinds.push(`%${q}%`, `%${q}%`, `%${q}%`);
  }
  if (status === "pending") {
    where.push(`${effStatus} IN ('draft','planned','generated')`);
  } else if (status) {
    where.push(`${effStatus}=?`);
    whereBinds.push(status);
  }
  if (from) {
    where.push("substr(p.scheduled_at,1,10)>=?");
    whereBinds.push(from);
  }
  if (to) {
    where.push("substr(p.scheduled_at,1,10)<=?");
    whereBinds.push(to);
  }
  const whereSql = where.join(" AND ");
  const totalRow = await env.DB.prepare(
    "SELECT COUNT(*) AS c FROM plans p JOIN accounts a ON p.account_id=a.id" +
      " JOIN episodes e ON p.episode_id=e.id WHERE " +
      whereSql,
  )
    .bind(...whereBinds)
    .first<{ c: number }>();
  const total = Number(totalRow?.c ?? 0);
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const currentPage = Math.min(pageReq, totalPages);
  const offset = (currentPage - 1) * pageSize;
  const plans = await env.DB.prepare(
    "SELECT p.*, a.name AS account_name, COALESCE(a.machine,'') AS account_machine, e.title AS ep_title" +
      " FROM plans p JOIN accounts a ON p.account_id=a.id JOIN episodes e ON p.episode_id=e.id" +
      " WHERE " +
      whereSql +
      " ORDER BY p.scheduled_at DESC, p.id DESC LIMIT ? OFFSET ?",
  )
    .bind(...whereBinds, pageSize, offset)
    .all<Plan & { account_name: string; account_machine: string; ep_title: string }>();

  // 只为当前页计划聚合帖子状态，避免整表逐行相关子查询
  interface QueueAgg {
    post_id: number | null;
    post_status: string | null;
    post_parts: number;
    locked_parts: number;
    failed_parts: number;
    post_files: string | null;
  }
  const aggByPlan = new Map<number, QueueAgg>();
  const pageIds = plans.results.map((p) => p.id);
  if (pageIds.length) {
    const postRows = await env.DB.prepare(
      "SELECT id,plan_id,status,video_file FROM posts WHERE user_id=? AND plan_id IN (" +
        pageIds.map(() => "?").join(",") +
        ") ORDER BY id",
    )
      .bind(user.id, ...pageIds)
      .all<{ id: number; plan_id: number; status: string; video_file: string | null }>();
    for (const pr of postRows.results) {
      let agg = aggByPlan.get(pr.plan_id);
      if (!agg) {
        agg = {
          post_id: pr.id,
          post_status: pr.status,
          post_parts: 0,
          locked_parts: 0,
          failed_parts: 0,
          post_files: null,
        };
        aggByPlan.set(pr.plan_id, agg);
      }
      agg.post_parts += 1;
      if (pr.status === "published" || pr.status === "processing" || pr.status === "duplicate") {
        agg.locked_parts += 1;
      }
      if (pr.status === "failed") agg.failed_parts += 1;
      agg.post_files = agg.post_files ? `${agg.post_files},${pr.video_file ?? ""}` : pr.video_file ?? "";
    }
  }

  let rows = "";
  for (const row of plans.results) {
    const agg = aggByPlan.get(row.id) ?? {
      post_id: null,
      post_status: null,
      post_parts: 0,
      locked_parts: 0,
      failed_parts: 0,
      post_files: null,
    };
    const p = { ...row, ...agg };
    const del = `<form method="post" action="/plans/${p.id}/delete" style="display:inline"` +
      ` onsubmit="return confirm('删除该发布计划及其文案？')">` +
      `<button class="btn sm danger" type="submit">删除</button></form>`;
    const markAll = `<form method="post" action="/plans/${p.id}/mark-published" style="display:inline">` +
      `<button class="btn sm primary" type="submit">标记全部 ${p.post_parts} 集已发布</button></form>`;
    const markOne = `<form method="post" action="/posts/${p.post_id}/mark-published" style="display:inline">` +
      `<button class="btn sm primary" type="submit">标记已发布</button></form>`;
    const locked = Number(p.locked_parts || 0) > 0 || p.status === "published";
    const editTime = locked
      ? ""
      : `<form method="post" action="/plans/${p.id}/schedule" style="display:inline-flex;gap:4px;align-items:center">` +
        `<input type="datetime-local" name="scheduled_at" value="${e(datetimeLocalValue(p.scheduled_at))}" style="width:186px" required>` +
        `<button class="btn sm" type="submit">改时间</button></form> `;
    const retryFailed =
      Number(p.failed_parts || 0) > 0
        ? `<form method="post" action="/plans/${p.id}/retry-failed" style="display:inline"` +
          ` onsubmit="return confirm('立即重发这条计划下失败的帖子？计划时间会改为当前时间。')">` +
          `<button class="btn sm danger" type="submit">重发失败 ${p.failed_parts} 条</button></form> `
        : "";
    const action = retryFailed + (p.post_status
      ? `<a class="btn sm" href="/queue#package">查看文案</a> ` +
        `<form method="post" action="/plans/${p.id}/regenerate" style="display:inline">` +
        `<button class="btn sm" type="submit">重新生成</button></form> ` +
        (p.post_parts > 1 ? markAll : markOne)
      : `<form method="post" action="/plans/${p.id}/generate" style="display:inline">` +
        `<button class="btn sm" type="submit">生成文案</button></form>`) + " " + editTime + del;
    const epNumbers = [
      ...new Set(
        (p.post_files || "")
          .split(",")
          .map((file) => Number(/ep(\d+)/i.exec(file)?.[1]))
          .filter((n) => Number.isFinite(n) && n > 0),
      ),
    ].sort((a, b) => a - b);
    const epLabel = epNumbers.length
      ? `EP${String(epNumbers[0]).padStart(2, "0")}` +
        (epNumbers.length > 1
          ? `–EP${String(epNumbers[epNumbers.length - 1]).padStart(2, "0")}`
          : "")
      : "";
    rows +=
      `<tr><td class="mono">${e(p.scheduled_at)}</td><td>${platformBadge(p.platform)}</td>` +
      `<td>${e(p.account_name)}</td>` +
      `<td class="mono">${p.account_machine ? e(p.account_machine) : '<span class="muted">未绑定</span>'}</td>` +
      `<td class="muted" style="max-width:260px">` +
      `${epLabel ? `<span class="tag" style="margin-right:6px">${epLabel}</span>` : ""}` +
      `${e(p.ep_title)}${p.post_parts > 1 ? ` · ${p.post_parts} 集` : ""}</td>` +
      `<td>${statusBadge(p.post_status ?? p.status)}</td><td>${action}</td></tr>`;
  }
  if (!rows) {
    rows = `<tr><td colspan="7" class="muted">${
      q || status || from || to ? "没有符合条件的计划。" : "暂无计划。"
    }</td></tr>`;
  }
  const failedRow = await env.DB.prepare(
    "SELECT COUNT(*) AS c FROM posts WHERE user_id=? AND status='failed'",
  )
    .bind(user.id)
    .first<{ c: number }>();
  const failedTotal = Number(failedRow?.c ?? 0);
  const retryAllBtn =
    failedTotal > 0
      ? `<form method="post" action="/plans/retry-failed-all" onsubmit="return confirm('立即重发全部失败的帖子？相关计划时间会改为当前时间。')">` +
        `<button class="btn danger" type="submit">重发全部失败（${failedTotal} 条）</button></form>`
      : "";
  const makePageLink = (targetPage: number): string => {
    const sp = new URLSearchParams();
    if (q) sp.set("q", q);
    if (status) sp.set("status", status);
    if (from) sp.set("from", from);
    if (to) sp.set("to", to);
    if (targetPage > 1) sp.set("page", String(targetPage));
    const s = sp.toString();
    return s ? `/queue?${s}` : "/queue";
  };
  const prevPage =
    currentPage > 1
      ? `<a class="btn sm" href="${makePageLink(currentPage - 1)}">上一页</a>`
      : '<span class="btn sm" style="opacity:.4;pointer-events:none">上一页</span>';
  const nextPage =
    currentPage < totalPages
      ? `<a class="btn sm" href="${makePageLink(currentPage + 1)}">下一页</a>`
      : '<span class="btn sm" style="opacity:.4;pointer-events:none">下一页</span>';
  const pagerBar =
    `<div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding:10px 12px">` +
    `<span class="muted" style="font-size:13px">共 ${total} 条 · 第 ${currentPage}/${totalPages} 页（每页 ${pageSize} 条）</span>` +
    `<div style="display:flex;gap:8px;align-items:center">${prevPage}${nextPage}</div></div>`;
  const statusOpts = [
    ["", "全部状态"],
    ["pending", "待发布"],
    ["processing", "发布中"],
    ["published", "已发布"],
    ["failed", "发布失败"],
    ["duplicate", "重复视频"],
  ]
    .map(
      ([value, label]) =>
        `<option value="${value}"${status === value ? " selected" : ""}>${label}</option>`,
    )
    .join("");

  const accounts = await env.DB.prepare(
    "SELECT id, platform, name FROM accounts WHERE user_id=? AND status='active'" +
      " AND platform='facebook' ORDER BY id",
  )
    .bind(user.id)
    .all<{ id: number; platform: string; name: string }>();
  const allowShared = await allowSharedEpisodes(env.DB, user.id);
  const episodes = await env.DB.prepare(
    "SELECT e.id, e.title FROM episodes e WHERE e.status='active'" +
      " AND COALESCE(e.cover_file,'')<>''" +
      " AND EXISTS (SELECT 1 FROM user_drama_links ul WHERE ul.episode_id=e.id AND ul.user_id=?" +
      "   AND COALESCE(ul.promo_url,'')<>'')" +
      episodeScopeSql("e") +
      " ORDER BY e.id",
  )
    .bind(user.id, allowShared ? 1 : 0, user.id, user.id)
    .all<{
    id: number;
    title: string;
  }>();
  const accOpts = accounts.results
    .map((a) => `<option value="${a.id}">${e(a.name)} · 公共主页</option>`)
    .join("");
  const epOpts = episodes.results.map((ep) => `<option value="${ep.id}">${e(ep.title)}</option>`).join("");

  const aiNote = note
    ? `<div class="card" style="border-color:#2f6f4f"><strong>${e(note)}</strong></div>`
    : "";
  const body = `
<h1>发布队列</h1>
<div class="sub">生成文案 → 检查链接 → 由绑定机器的客户端浏览器自动发布。</div>
${aiNote}
${await packageSection(env, user)}
<div class="card" style="display:flex;gap:12px;align-items:center;flex-wrap:wrap">
  <form method="post" action="/plans/reschedule" onsubmit="return confirm('按当前发布窗口、间隔和各账号时区重新编排未来未发布计划的发布时间？已发布、发布中计划不受影响。')">
    <button class="btn primary" type="submit">重排待发布队列</button>
  </form>
  ${retryAllBtn}
  <span class="muted" style="font-size:13px">保持每条计划原有日期和数量，按发布窗口、间隔与账号时区重新分配当天时间；已发布、发布中计划不参与。</span>
</div>
<div class="card">
  <h2>AI 智能规划</h2>
  <div class="sub">大模型根据剧集点击表现、语言和系列，自动把剧集分配到主页并排好发布时段；生成后可直接被客户端领取。</div>
  <form method="post" action="/plans/ai-generate">
    <div class="formrow wide">
      <div><label>日期</label><input type="date" name="date" value="${todayStr()}"></div>
      <div><label>每主页计划数</label>
        <select name="per_account">
          <option value="1">1 条</option>
          <option value="2">2 条</option>
          <option value="3">3 条</option>
        </select>
      </div>
      <div><label>发布时段</label><input name="windows" value="09:00-12:00,18:00-22:00"></div>
    </div>
    <div class="actions"><button class="btn primary" type="submit">AI 生成规划</button></div>
  </form>
</div>
<div class="card">
  <h2>查询计划</h2>
  <form method="get" action="/queue">
    <div class="formrow wide">
      <div><label>关键词（主页 / 剧集 / 备注）</label>
        <input name="q" value="${e(q)}" placeholder="输入主页名、剧名等"></div>
      <div><label>状态</label><select name="status">${statusOpts}</select></div>
      <div><label>开始日期</label><input type="date" name="from" value="${e(from)}"></div>
      <div><label>结束日期</label><input type="date" name="to" value="${e(to)}"></div>
    </div>
    <div class="actions"><button class="btn primary" type="submit">查询</button>
      <a class="btn" href="/queue">重置</a></div>
  </form>
</div>
<div class="card nopad">
${pagerBar}
<div style="overflow-x:auto">
<table><thead><tr><th>计划时间</th><th>平台</th><th>主页</th><th>机器</th><th>剧集</th><th>状态</th><th>操作</th></tr></thead>
<tbody>${rows}</tbody></table>
</div>
${pagerBar}
</div>
<div class="card">
  <h2>新增发布计划</h2>
  <form method="post" action="/plans/add">
    <div class="formrow wide">
      <div><label>主页</label><select name="account_id">${accOpts}</select></div>
      <div><label>剧集</label><select name="episode_id">${epOpts}</select></div>
      <div><label>日期（默认今天）</label><input type="date" name="date" value="${todayStr()}"></div>
      <div><label>时间</label><input type="time" name="time" value="20:00"></div>
    </div>
    <div class="actions"><button class="btn primary" type="submit">加入队列</button></div>
  </form>
</div>
`;
  return page("发布队列", "/queue", body, user);
}

// ---------------------------------------------------------------- 今日发布包
export interface PackagePost extends Post {
  account_name: string;
  account_page_url: string | null;
  ep_title: string;
  ep_language: string | null;
  ep_external_id: string | null;
  scheduled_at: string;
  parts: number;
  /** 按帖归因的短链点击（?p=<post_id>） */
  clicks: number;
}

export async function packagePosts(db: D1Database, userId: number): Promise<PackagePost[]> {
  const rows = await db
    .prepare(
      "SELECT p.*, a.name AS account_name, a.page_url AS account_page_url," +
        " e.title AS ep_title, e.language AS ep_language, e.external_id AS ep_external_id," +
        " pl.scheduled_at AS scheduled_at," +
        " (SELECT COUNT(*) FROM posts x WHERE x.plan_id=p.plan_id) AS parts," +
        " (SELECT COUNT(*) FROM clicks k WHERE k.post_id=p.id) AS clicks FROM posts p" +
        " JOIN plans pl ON p.plan_id=pl.id JOIN accounts a ON p.account_id=a.id JOIN episodes e ON p.episode_id=e.id" +
        " WHERE p.user_id=? AND pl.scheduled_at LIKE ? ORDER BY pl.scheduled_at, p.part",
    )
    .bind(userId, todayStr() + "%")
    .all<PackagePost>();
  return rows.results;
}

/** 今日发布包：已合并进「发布队列」页，用可折叠区块承载。 */
export async function packageSection(env: Env, user: User): Promise<string> {
  const posts = await packagePosts(env.DB, user.id);
  const published = posts.filter((p) => p.status === "published").length;
  let cards = "";
  for (const p of posts) {
    const epLabel = `EP${String(p.part).padStart(2, "0")}`;
    const fbPage = p.platform === "facebook";
    const fbProfile = p.platform === "facebook_profile";
    const pub =
      p.status === "published"
        ? '<span class="badge published">已发布</span>'
        : p.parts > 1
          ? `<form method="post" action="/plans/${p.plan_id}/mark-published">` +
            `<button class="btn sm primary" type="submit">标记全部 ${p.parts} 集已发布</button></form>`
          : `<form method="post" action="/posts/${p.id}/mark-published">` +
            '<button class="btn sm primary" type="submit">标记已发布</button></form>';
    const videoUrl =
      p.video_file && p.ep_external_id
        ? `/assets/u${p.user_id}/${encodeURIComponent(p.ep_external_id)}/${encodeURIComponent(p.video_file)}`
        : "";
    const manualTools =
      (videoUrl
        ? `<a class="btn sm" href="${videoUrl}" download="${e(p.video_file ?? "video.mp4")}">下载视频</a>`
        : "") +
      (fbPage || fbProfile
        ? `<a class="btn sm" href="${e(p.account_page_url || "https://www.facebook.com/")}"` +
          ' target="_blank" rel="noopener">打开 Facebook</a>'
        : "");
    const fcLabel =
      p.platform === "facebook" || p.platform === "facebook_profile"
        ? "首评（发布后置顶 · 放推广链接）"
        : "Bio 链接（写入主页简介）";
    const fc = p.first_comment ?? "";
    const fcBlock = fc
      ? `<div class="meta" style="margin-top:8px">${e(fcLabel)}：</div>` +
        `<textarea id="fc-${p.id}" rows="2" readonly>${e(fc)}</textarea>`
      : "";
    const fcCopy = fc
      ? `<button class="btn sm" data-copy="fc-${p.id}" data-label="复制首评">复制首评</button>`
      : "";

    const postLink =
      p.status === "published" && p.post_url
        ? `<div class="meta">已发布帖子：<a class="mono" href="${e(p.post_url)}"` +
          ` target="_blank" rel="noopener">${e(p.post_url)}</a></div>`
        : p.status === "published" &&
            p.platform === "facebook" &&
            p.external_post_id &&
            !p.external_post_id.startsWith("mock_")
          ? `<div class="meta">FB 帖子：<a class="mono" href="https://www.facebook.com/${encodeURIComponent(p.external_post_id)}"` +
            ` target="_blank" rel="noopener">${e(p.external_post_id)}</a></div>`
          : "";
    const errLine =
      p.status === "failed" && p.error
        ? `<div class="miss" style="font-size:12px;margin-top:4px">发布失败：${e(p.error)}</div>`
        : "";
    cards += `
<div class="post">
  <div>
    <div class="meta">${platformBadge(p.platform)} <strong>${e(p.account_name)}</strong>
      · ${p.parts > 1 ? `${epLabel} / 共 ${p.parts} 集 · ` : ""}计划 ${e(fmtOrDash(p.scheduled_at))} · ${statusBadge(p.status)}</div>
    ${errLine}${postLink}
    <textarea id="cap-${p.id}" rows="9" readonly>${e(p.caption)}</textarea>
    ${fcBlock}
    <div class="meta" style="margin-top:8px">链接：<span class="mono">${e(p.link_url)}</span></div>
  </div>
  <div class="side">
    <div class="tile" style="margin-bottom:10px"><div class="k">剧集</div>
      <div class="v">${e(p.ep_title)}${p.parts > 1 ? ` · ${epLabel}` : ""}</div></div>
    <div class="tile" style="margin-bottom:10px"><div class="k">语言</div>
      <div class="v">${e(p.ep_language || detectLanguage(p.ep_title, p.caption))}</div></div>
    <div class="tile" style="margin-bottom:10px"><div class="k">${p.parts > 1 ? "本集视频" : "视频文件"}</div>
      <div class="v mono">${e(p.video_file ?? "-")}</div></div>
    <div class="tile" style="margin-bottom:10px"><div class="k">短链</div>
      <div class="v mono"><a href="${e(p.link_url)}" target="_blank" rel="noopener">${e(p.link_url)}</a></div>
      <div class="meta">按帖点击 ${p.clicks || 0} 次</div></div>
    <div class="tile" style="margin-bottom:10px"><div class="k">依据</div>
      <div class="v">${p.platform === "facebook" || p.platform === "facebook_profile" ? "评论区置顶推广链接" : "bio 放 APP 链接"}</div></div>
    <div class="actions">
      <button class="btn sm" data-copy="cap-${p.id}" data-label="复制文案">复制文案</button>
      ${fcCopy}
      ${manualTools}
      ${pub}
    </div>
  </div>
</div>`;
  }

  if (!posts.length) {
    cards =
      '<div class="card"><div class="muted">今天还没有生成发布包。' +
      "点上方「一键生成今日发布包」按今日计划生成 Facebook / Instagram 文案。</div></div>";
  }

  return `<details class="card" id="package">
<summary style="cursor:pointer;font-weight:600;font-size:15px">今日发布包 · ${e(todayStr())}（${posts.length} 条 · 已发布 ${published} 条）</summary>
<div class="sub">下载后可交给发布执行人直接使用；也可在这里复制文案、打开 Facebook 手动补发。</div>
<div class="actions" style="margin-top:12px">
  <form method="post" action="/package/generate"><button class="btn primary" type="submit">一键生成 / 补充今日发布包</button></form>
  <a class="btn" href="/package/download">下载发布包 (.txt)</a>
</div>
${cards}
</details>`;
}

export async function packageText(db: D1Database, userId: number): Promise<string> {
  const posts = await packagePosts(db, userId);
  const titles: string[] = [];
  for (const p of posts) if (!titles.includes(p.ep_title)) titles.push(p.ep_title);

  const lines = [
    `海外短剧分发 · 今日发布包 ${todayStr()}`,
    `剧集：${titles.length ? titles.join("、") : "-"}`,
    "",
  ];
  for (const p of posts) {
    const epLabel = `EP${String(p.part).padStart(2, "0")}`;
    lines.push(
      "=".repeat(48),
      `平台：${p.platform}  主页：${p.account_name}`,
      `剧集：${p.ep_title}${p.parts > 1 ? `  ${epLabel} / 共 ${p.parts} 集` : ""}`,
      `语言：${p.ep_language || detectLanguage(p.ep_title, p.caption)}`,
      `视频：${p.video_file || "-"}`,
      `链接：${p.link_url}`,
      `状态：${p.status}`,
      "",
      p.caption,
      "",
    );
    if (p.first_comment) {
      const label = p.platform === "facebook" ? "首评（发布后置顶）" : "Bio 链接";
      lines.push(`${label}：${p.first_comment}`, "");
    }
  }
  return lines.join("\n");
}

// ---------------------------------------------------------------- 爆款短剧参考
export async function viewHitlist(env: Env, user: User): Promise<string> {
  const db = env.DB;
  const snap = await db
    .prepare(
      "SELECT id, source, doc_url, fetched_at, row_count, machine, created_at" +
        " FROM hit_snapshots WHERE user_id=? AND status='ok' ORDER BY id DESC LIMIT 1",
    )
    .bind(user.id)
    .first<{
      id: number;
      source: string;
      doc_url: string;
      fetched_at: string;
      row_count: number;
      machine: string;
      created_at: string;
    }>();
  const lastErr = await db
    .prepare("SELECT error, fetched_at, created_at FROM hit_snapshots WHERE user_id=? AND status='error' ORDER BY id DESC LIMIT 1")
    .bind(user.id)
    .first<{ error: string; fetched_at: string; created_at: string }>();
  const snaps = await db
    .prepare(
      "SELECT id, status, fetched_at, row_count, error, created_at FROM hit_snapshots" +
        " WHERE user_id=? ORDER BY fetched_at DESC, id DESC LIMIT 10",
    )
    .bind(user.id)
    .all<{
      id: number;
      status: string;
      fetched_at: string;
      row_count: number;
      error: string;
      created_at: string;
    }>();
  const rows = snap
    ? await db
        .prepare(
          "SELECT row_no, title, platform, rank_no, hot, episodes, release_date, tags FROM hit_dramas" +
            " WHERE user_id=? AND snapshot_id=?" +
            " ORDER BY CASE WHEN rank_no>0 THEN rank_no ELSE 1000000+row_no END, hot DESC LIMIT 100",
        )
        .bind(user.id, snap.id)
        .all<{
          row_no: number;
          title: string;
          platform: string;
          rank_no: number;
          hot: number;
          episodes: number;
          release_date: string;
          tags: string;
        }>()
    : { results: [] };
  const fmtHot = (n: number): string => {
    const v = Number(n || 0);
    if (v >= 1e8) return `${(v / 1e8).toFixed(1)}亿`;
    if (v >= 1e4) return `${(v / 1e4).toFixed(1)}万`;
    return v ? String(Math.round(v)) : "-";
  };
  const rowHtml = rows.results
    .map((r, i) => {
      const rank = Number(r.rank_no || 0) > 0 ? `#${r.rank_no}` : String(i + 1);
      return (
        `<tr><td class="mono">${e(rank)}</td>` +
        `<td><strong>${e(r.title)}</strong></td>` +
        `<td>${e(r.platform || "-")}</td>` +
        `<td class="mono">${e(fmtHot(r.hot))}</td>` +
        `<td class="mono">${r.episodes ? e(String(r.episodes)) : "-"}</td>` +
        `<td>${e(r.release_date || "-")}</td>` +
        `<td>${e(r.tags || "-")}</td></tr>`
      );
    })
    .join("");
  const snapHtml = snaps.results
    .map(
      (s) =>
        `<tr><td class="mono">#${s.id}</td><td>${s.status === "ok" ? '<span class="badge ok">成功</span>' : '<span class="badge fail">失败</span>'}</td>` +
        `<td>${e(s.fetched_at || s.created_at || "-")}</td><td class="mono">${Number(s.row_count || 0)}</td>` +
        `<td>${e((s.error || "").slice(0, 120) || "-")}</td></tr>`,
    )
    .join("");
  const tsNorm = (v?: string): string => String(v || "").trim().replace("T", " ").slice(0, 19);
  const showLastErr = Boolean(
    lastErr &&
      (!snap ||
        tsNorm(lastErr.fetched_at || lastErr.created_at) >
          tsNorm(snap.fetched_at || snap.created_at)),
  );
  const body = `
<h1>爆款参考</h1>
<div class="sub">本机采集器每 30 分钟读取一次王牌官方爆款短剧列表并上传；选剧程序会自动优先选择匹配到的爆款剧。</div>
${
  showLastErr && lastErr
    ? `<div class="miss" style="margin-bottom:14px">最近一次采集异常：${e(lastErr.error)}（${e(lastErr.created_at || "")}）</div>`
    : ""
}
<div class="card">
  <h2>最新快照</h2>
  ${
    snap
      ? `<div class="grid2" style="grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:14px">` +
        `<div><div class="muted" style="font-size:12px">采集时间</div><div class="mono">${e(snap.fetched_at || "-")}</div></div>` +
        `<div><div class="muted" style="font-size:12px">有效剧集</div><div class="mono">${Number(snap.row_count || 0)} 部</div></div>` +
        `<div><div class="muted" style="font-size:12px">采集机器</div><div class="mono">${e(snap.machine || "-")}</div></div>` +
        `<div><div class="muted" style="font-size:12px">来源</div><div>${e(snap.source || "-")}</div></div></div>`
      : '<p class="muted">还没有采集到爆款列表。请更新选剧程序到最新版，在「爆款参考」区域点「登录并同步」，首次登录企业微信后会自动采集并上传，之后每 30 分钟自动同步。</p>'
  }
</div>
${
  snap
    ? `<div class="card nopad"><table><thead><tr><th>排名</th><th>剧名</th><th>平台/剧场</th><th>热度</th><th>集数</th><th>上线日期</th><th>标签</th></tr></thead>` +
      `<tbody>${rowHtml || '<tr><td colspan="7" class="muted">暂无数据</td></tr>'}</tbody></table></div>`
    : ""
}
${
  snaps.results.length
    ? `<div class="card nopad"><h2 style="padding:12px 10px 0">采集记录</h2><table><thead><tr><th>快照</th><th>状态</th><th>采集时间</th><th>行数</th><th>错误</th></tr></thead><tbody>${snapHtml}</tbody></table></div>`
    : ""
}
<div class="card">
  <h3>采集器使用说明</h3>
  <ul class="bullets">
    <li>更新选剧程序到最新版，在自动选剧区域下方的「爆款参考」里点「登录并同步」，首次登录企业微信即可。</li>
    <li>之后选剧程序每 30 分钟自动采集并上传，不需要单独运行采集器；选剧前会优先使用刚同步的快照。</li>
    <li>如果登录态过期，后台会自动弹出浏览器等待重新登录，选剧继续使用上一次有效快照，不阻塞。</li>
    <li>选剧时精确命中或高相似命中的爆款剧会优先拉取，剩余名额再按原规则补足。</li>
    <li>独立版 <span class="mono">wangpai-hitlist.exe</span> 仅作为应急备用保留。</li>
  </ul>
  <div class="actions"><a class="btn" href="/hitlist">刷新</a><a class="btn" href="/download/wangpai-hitlist.exe">下载独立应急版</a></div>
</div>`;
  return page("爆款参考", "/hitlist", body, user);
}

export function viewDownload(user?: User | null): string {
  const body = `
<div class="hero">
  <div>
    <div class="eyebrow">FASTDRAMA CLIENT DOWNLOAD · 精简运行环境版 v2026-12-25.51</div>
    <h1>桌面客户端下载</h1>
    <div class="sub">选剧程序与发布程序已拆分为独立程序：选剧装在中心机器，发布装在云电脑。共享运行环境每台机器只安装一次，后续程序更新只下载约 195KB。</div>
  </div>
</div>
<div class="card" style="border-color:var(--gold)">
  <div class="eyebrow" style="color:var(--gold)">第一步 · 每台机器只需安装一次</div>
  <h2>共享运行环境安装包（63.5MB）</h2>
  <p class="muted">运行 <span class="mono">fastdrama-runtime-setup.exe</span>，默认安装到 <span class="mono">D:\\fastdrama-runtime</span>（D 盘不可用时自动改到 <span class="mono">%LOCALAPPDATA%\\fastdrama-runtime</span>）。安装包已包含 Python、tkinter、Playwright 驱动与 Pillow，机器上不需要单独安装 Python。</p>
  <ul class="bullets">
    <li>同一版本重复运行会自动跳过，不会重复安装。</li>
    <li>如果把它和启动器放在同一个运营目录，启动器找不到运行环境时会自动调用它安装。</li>
  </ul>
  <div class="actions"><a class="btn primary" href="/download/thin/fastdrama-runtime-setup.exe">下载 fastdrama-runtime-setup.exe</a></div>
</div>
<div class="grid2">
  <div class="card">
    <div class="eyebrow">第二步 · 选剧机器（5.7MB）</div>
    <h2>选剧启动器 fastdrama-pull.exe</h2>
    <p class="muted">放到原来的选剧运营目录，覆盖旧的 <span class="mono">fastdrama-pull.exe</span>；原来的 <span class="mono">.state</span>、<span class="mono">downloads</span>、<span class="mono">local_dramas</span>、<span class="mono">config.json</span> 保留不动。</p>
    <p class="muted">首次启动自动下载约 195KB 的最新程序脚本，保留「同步我的王牌链接」和共享剧库同步能力。</p>
    <a class="btn primary" href="/download/thin/fastdrama-pull.exe">下载 fastdrama-pull.exe</a>
  </div>
  <div class="card">
    <div class="eyebrow">第二步 · 发布机器（5.7MB）</div>
    <h2>发布启动器 fastdrama-publish.exe</h2>
    <p class="muted">放到原来的发布运营目录，覆盖旧的 <span class="mono">fastdrama-publish.exe</span>；原有数据目录、FB 登录态和机器配置全部保留。</p>
    <p class="muted">首次启动自动下载约 195KB 的最新程序脚本，支持共享剧库、各自王牌链接与 EP 标识封面。</p>
    <a class="btn primary" href="/download/thin/fastdrama-publish.exe">下载 fastdrama-publish.exe</a>
  </div>
</div>
<div class="card" style="border-color:var(--gold)">
  <h2>操作指导（每台机器只需做一次）</h2>
  <ul class="bullets">
    <li><b>第 1 步：</b>下载并运行 <span class="mono">fastdrama-runtime-setup.exe</span>，看到“运行环境安装完成”即可，默认装到 <span class="mono">D:\\fastdrama-runtime</span>。</li>
    <li><b>第 2 步：</b>下载对应角色的启动器（<span class="mono">fastdrama-pull.exe</span> 或 <span class="mono">fastdrama-publish.exe</span>），放到原运营目录替换旧 exe；如果启动器和运行环境安装包在同一目录，也可以直接双击启动器，它会自动调用安装程序。</li>
    <li><b>第 3 步：</b>双击新启动器，首次会自动下载最新程序脚本（约 195KB）并打开程序，标题栏版本应为 <span class="mono">2026-12-25.51</span>。</li>
    <li><b>之后：</b>程序内「检查更新」/自动更新只下载约 195KB 的 app zip，通过启动器重启，不再下载 75MB 的完整 exe。</li>
  </ul>
  <p class="muted">旧版完整 exe（v2026-12-24.49）不会自动迁移到精简模式，需要按上述步骤手动替换一次；数据目录保持原处即可。只有 Python/浏览器驱动等运行环境变化时才需要重新运行运行环境安装包。</p>
</div>
<div class="card">
  <h3>补充说明</h3>
  <ul class="bullets">
    <li>选剧机器请登录当前用户的王牌智媒账号，并在「素材拉取 → 自动选剧」点「同步我的王牌链接」补齐本人链接。</li>
    <li>发布机器首次启动会自动准备或沿用 Playwright 浏览器（优先程序目录 <span class="mono">.state\\ms-playwright</span>，兼容旧的 <span class="mono">%LOCALAPPDATA%\\ms-playwright</span>）。</li>
    <li>每台机器首次运行会用主 Token 注册独立机器 Token；机器名请按 PC-01、PC-02 区分，避免重复。</li>
    <li>独立爆款采集器仅作应急备用：<a href="/download/wangpai-hitlist.exe">下载 wangpai-hitlist.exe</a>（新版选剧程序已内置爆款参考同步）。</li>
  </ul>
</div>
`;
  return page("客户端下载", "/download", body, user ?? null);
}

// ---------------------------------------------------------------- 登录 / 账号 / 用户管理
/** Turnstile 人机验证组件：配置了站点 Key 才渲染，未配置时保持原有表单可用。 */
function turnstileField(siteKey = ""): string {
  const key = siteKey.trim();
  if (!key) return "";
  return (
    `<div class="cf-turnstile" data-sitekey="${e(key)}" data-language="zh-cn"` +
    ' style="margin:0 0 12px"></div>' +
    '<script src="https://challenges.cloudflare.com/turnstile/v0/api.js" async defer></script>'
  );
}

/** 登录与前导验证共用样式（午夜金枢主题）。 */
const AUTH_CSS = `
  :root{
    --ink:#07090c;--ink-2:#0d1117;--gold:#e3b767;--gold-2:#f4d79c;
    --line:rgba(227,183,103,.22);--txt:#f2ece0;--muted:#8e8b84;--danger:#ff8080;
    --serif:"Cormorant Garamond","Bodoni MT","Songti SC","STSong","Noto Serif SC",serif;
    --sans:"PingFang SC","Microsoft YaHei","Noto Sans SC",sans-serif;
  }
  *{box-sizing:border-box}
  html,body{min-height:100%}
  body{margin:0;background:var(--ink);color:var(--txt);font-family:var(--sans);-webkit-font-smoothing:antialiased;overflow-x:hidden}
  a{color:inherit;text-decoration:none}
  .stage{min-height:100vh;min-height:100dvh;display:grid;grid-template-columns:minmax(420px,46%) 1fr}

  /* 左侧品牌视觉 */
  .visual{
    position:relative;overflow:hidden;padding:44px 52px;display:flex;flex-direction:column;justify-content:space-between;
    background:
      radial-gradient(70% 55% at 22% 18%,rgba(227,183,103,.20),transparent 62%),
      radial-gradient(90% 70% at 85% 100%,rgba(117,62,18,.42),transparent 60%),
      linear-gradient(152deg,#0d1015 0%,#0a0c10 46%,#120d08 100%);
    border-right:1px solid var(--line);
  }
  .visual::before{
    content:"";position:absolute;inset:0;pointer-events:none;opacity:.5;mix-blend-mode:overlay;
    background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='140' height='140'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.9' numOctaves='3' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)' opacity='.22'/%3E%3C/svg%3E");
  }
  .beam{position:absolute;width:150%;height:420px;left:-30%;top:16%;pointer-events:none;filter:blur(6px);
    background:linear-gradient(180deg,transparent,rgba(227,183,103,.09) 45%,transparent);transform:rotate(-24deg)}
  .beam.b2{top:48%;transform:rotate(18deg);opacity:.55}
  .brand{position:relative;z-index:2;display:flex;align-items:center;gap:13px}
  .logo{width:44px;height:44px;border-radius:11px;background:linear-gradient(135deg,#e9b95c,#b97a2b);color:#1a1206;
    display:grid;place-items:center;font-size:24px;font-weight:800;line-height:1;box-shadow:0 6px 18px rgba(0,0,0,.28)}
  .brand b{font-weight:700;letter-spacing:.02em;font-size:22px;line-height:1.1}
  .brand .brand-sub{display:block;font-size:12px;letter-spacing:.22em;color:#c8beac;margin-top:5px;font-weight:500}

  .poster-wrap{position:relative;z-index:2;margin:12px 0 0}
  .kicker{display:inline-flex;align-items:center;gap:10px;font-size:10px;letter-spacing:.4em;
    color:var(--gold);text-transform:uppercase;margin-bottom:22px}
  .kicker::before{content:"";width:34px;height:1px;background:var(--gold)}
  .visual h1{font-family:var(--serif);font-weight:500;font-size:clamp(34px,4.2vw,62px);
    line-height:1.12;letter-spacing:.02em;margin:0 0 24px}
  .visual h1 em{font-style:normal;color:var(--gold-2)}
  .lead{max-width:430px;color:#b9b2a4;font-size:14px;line-height:2;margin:0;font-weight:300;letter-spacing:.04em}
  .lead strong{display:block;color:#e6dcc8;font-weight:400;font-size:15px;letter-spacing:.06em;margin-bottom:8px}

  .cards{position:absolute;right:-38px;bottom:-36px;display:flex;gap:14px;z-index:1;opacity:.9}
  .poster{width:108px;height:192px;border:1px solid rgba(227,183,103,.3);border-radius:8px;
    background:linear-gradient(160deg,rgba(227,183,103,.2),rgba(13,17,23,.85) 55%,#090b0f);
    box-shadow:0 24px 60px rgba(0,0,0,.55);position:relative;overflow:hidden;transform:rotate(7deg)}
  .poster:nth-child(2){transform:rotate(-3deg) translateY(22px)}
  .poster:nth-child(3){transform:rotate(12deg) translateY(8px)}
  .poster::after{content:"";position:absolute;left:10px;bottom:10px;width:34px;height:16px;
    background:var(--gold);opacity:.55;border-radius:3px}

  .visual-foot{position:relative;z-index:2;display:flex;gap:28px;color:#a8a092;font-size:12px;letter-spacing:.06em}
  .visual-foot b{display:block;color:var(--txt);font-family:var(--serif);font-size:25px;letter-spacing:0;font-weight:500;margin-bottom:3px}

  /* 右侧登录 / 验证区 */
  .panel{position:relative;display:flex;align-items:center;justify-content:center;padding:48px 32px;background:
    radial-gradient(700px 420px at 78% 8%,rgba(227,183,103,.07),transparent 65%),var(--ink-2)}
  .panel::after{content:"";position:absolute;inset:24px;border:1px solid rgba(227,183,103,.10);pointer-events:none}
  .form-box{width:100%;max-width:390px;position:relative;z-index:2;animation:rise .55s ease both}
  @keyframes rise{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}
  .eyebrow{font-size:10px;letter-spacing:.42em;color:var(--gold);text-transform:uppercase;margin-bottom:14px}
  .form-box h2{font-family:var(--serif);font-weight:500;font-size:36px;margin:0 0 8px;letter-spacing:.04em}
  .sub{color:var(--muted);font-size:13px;margin:0 0 34px;line-height:1.8}

  .alert{border:1px solid rgba(255,128,128,.42);background:rgba(255,128,128,.08);color:var(--danger);
    font-size:12px;padding:11px 13px;margin-bottom:18px;border-radius:4px;line-height:1.6}

  .field{position:relative;margin-bottom:24px}
  .field label{display:block;font-size:10px;letter-spacing:.24em;color:var(--muted);text-transform:uppercase;margin-bottom:9px}
  .field input{width:100%;background:transparent;border:0;border-bottom:1px solid rgba(242,236,224,.18);
    color:var(--txt);font-size:15px;font-family:var(--sans);padding:8px 34px 11px 0;outline:none;
    transition:border-color .25s,box-shadow .25s;border-radius:0}
  .field input::placeholder{color:#565b62}
  .field input:focus{border-color:var(--gold);box-shadow:0 1px 0 0 var(--gold)}
  .field input:-webkit-autofill{-webkit-text-fill-color:var(--txt);-webkit-box-shadow:0 0 0 1000px #0d1117 inset;transition:background-color 9999s}
  .toggle{position:absolute;right:0;bottom:11px;background:none;border:0;color:var(--muted);cursor:pointer;
    font-size:11px;padding:4px;letter-spacing:.08em;font-family:var(--sans)}
  .toggle:hover{color:var(--gold)}

  /* 前导验证框 */
  .verify-frame{position:relative;overflow:hidden;border:1px solid rgba(242,236,224,.14);border-radius:6px;
    background:linear-gradient(155deg,rgba(227,183,103,.09),rgba(255,255,255,.015) 55%);
    padding:16px 18px 18px;margin-bottom:14px}
  .verify-frame::before{content:"";position:absolute;left:0;top:0;width:42px;height:1px;background:var(--gold)}
  .verify-frame::after{content:"";position:absolute;left:0;top:0;width:1px;height:42px;background:var(--gold)}
  .verify-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:14px;
    font-size:9px;letter-spacing:.22em;color:var(--muted);text-transform:uppercase}
  .verify-head b{font-weight:500;color:var(--gold);letter-spacing:.2em}
  .turnstile-host{display:flex;align-items:center;justify-content:center;min-height:72px}
  .verify-loading{font-size:11px;letter-spacing:.14em;color:#6f7279;animation:pulse 1.6s ease-in-out infinite}
  @keyframes pulse{50%{opacity:.45}}
  .verify-status{display:flex;align-items:center;gap:8px;margin:0 0 22px;font-size:11px;line-height:1.6;
    letter-spacing:.04em;color:var(--muted)}
  .verify-status::before{content:"";flex:none;width:6px;height:6px;border-radius:50%;background:var(--gold);
    box-shadow:0 0 8px rgba(227,183,103,.7)}
  .verify-status.ok{color:#9fd9b8}
  .verify-status.ok::before{background:#5fbf8f;box-shadow:0 0 8px #5fbf8f}
  .verify-status.err{color:var(--danger)}
  .verify-status.err::before{background:var(--danger);box-shadow:none}
  .verify-box .sub{margin-bottom:26px}

  .submit{width:100%;border:1px solid var(--gold);border-radius:3px;cursor:pointer;padding:15px 16px;
    background:linear-gradient(100deg,#d9a955,#f3d597 55%,#d9a955);color:#1b1307;
    font-family:var(--sans);font-weight:600;font-size:14px;letter-spacing:.26em;
    display:flex;align-items:center;justify-content:center;gap:12px;transition:transform .2s,filter .2s,opacity .2s}
  .submit:hover{filter:brightness(1.07);transform:translateY(-1px)}
  .submit:focus-visible{outline:2px solid var(--gold-2);outline-offset:3px}
  .submit[disabled]{opacity:.42;cursor:not-allowed;filter:none;transform:none}
  .submit span{letter-spacing:0;font-size:16px;font-weight:400}

  .foot{margin-top:30px;padding-top:22px;border-top:1px solid rgba(242,236,224,.08);font-size:12px;
    color:var(--muted);display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}
  .foot a{color:var(--gold-2);border-bottom:1px solid rgba(227,183,103,.35);padding-bottom:1px}
  .foot a:hover{color:var(--gold)}
  .secure{display:flex;align-items:center;gap:6px;font-size:10px;letter-spacing:.12em;color:#666a6f;margin-top:26px}
  .secure i{width:6px;height:6px;border-radius:50%;background:#5fbf8f;box-shadow:0 0 8px #5fbf8f;display:inline-block}

  @media(min-width:901px) and (max-width:1100px){
    .kicker{font-size:9px;letter-spacing:.26em;white-space:nowrap}
  }
  @media(max-width:900px){
    .stage{grid-template-columns:1fr}
    .visual{min-height:0;padding:26px 24px;border-right:0;border-bottom:1px solid var(--line);gap:20px}
    .kicker,.lead,.cards,.visual-foot{display:none}
    .visual h1{font-size:32px;line-height:1.12;margin:0}
    .panel{align-items:flex-start;padding:34px 24px 42px}
    .panel::after{inset:12px}
    .form-box h2{font-size:30px}
    .sub{margin-bottom:26px}
  }
  @media(prefers-reduced-motion:reduce){
    *{animation:none!important;transition:none!important}
  }
`;

/** 登录 / 前导验证共用左侧品牌区。 */
function authVisual(): string {
  return `  <section class="visual">
    <div class="beam"></div><div class="beam b2"></div>
    <div class="brand">
      <span class="logo">發</span>
      <div><b>fastdrama</b><span class="brand-sub">海外短剧分发</span></div>
    </div>

    <div class="poster-wrap">
      <div class="kicker">Fastdrama · Overseas Console</div>
      <h1>让每一部剧，<br>按计划<em>抵达观众</em>。</h1>
      <p class="lead"><strong>把短剧分发，装进一块清晰的看板。</strong>从剧集素材、主页矩阵到定时发布，一个账号，调度你的全部海外短剧分发。</p>
    </div>

    <div class="cards" aria-hidden="true">
      <div class="poster"></div><div class="poster"></div><div class="poster"></div>
    </div>

    <div class="visual-foot">
      <div><b>7×24</b>自动定时发布</div>
      <div><b>多主页</b>矩阵统一排期</div>
      <div><b>每一步</b>发布进度可查</div>
    </div>
  </section>`;
}

/** 独立认证页外壳（不套后台导航）。 */
function authPage(title: string, panel: string, script: string): string {
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<meta name="theme-color" content="#07090c">
<title>${e(title)}</title>
<style>${AUTH_CSS}</style>
</head>
<body>
<div class="stage">
${authVisual()}
  <section class="panel">
${panel}
  </section>
</div>
<script>${script}</script>
</body>
</html>`;
}

export function viewLogin(error?: string, email = ""): string {
  const alert = error ? `<div class="alert" role="alert">${e(error)}</div>` : "";
  const panel = `    <div class="form-box">
      <div class="eyebrow">Access Portal</div>
      <h2>欢迎回来</h2>
      <p class="sub">登录分发后台，继续管理你的剧集与主页。</p>
      ${alert}
      <form method="post" action="/login">
        <div class="field">
          <label for="email">邮箱地址</label>
          <input id="email" name="email" type="email" autocomplete="username" placeholder="请输入邮箱"
            value="${e(email)}" required autofocus>
        </div>
        <div class="field">
          <label for="password">密码</label>
          <input id="password" name="password" type="password" autocomplete="current-password"
            placeholder="请输入登录密码" required>
          <button class="toggle" type="button" id="togglePwd" aria-label="显示或隐藏密码">显示</button>
        </div>
        <button class="submit" type="submit">登 录 <span>→</span></button>
      </form>

      <div class="foot">
        <span>还没有账号？</span>
        <a href="/register">使用邀请码注册 →</a>
      </div>
      <div class="secure"><i></i> 连接已加密 · 数据按账号完全隔离</div>
    </div>`;
  const script = `  var pwd = document.getElementById('password');
  var toggle = document.getElementById('togglePwd');
  toggle.addEventListener('click', function () {
    var shown = pwd.type === 'text';
    pwd.type = shown ? 'password' : 'text';
    toggle.textContent = shown ? '显示' : '隐藏';
    toggle.setAttribute('aria-label', shown ? '显示或隐藏密码' : '隐藏密码');
    pwd.focus();
  });`;
  return authPage("登录 · fastdrama", panel, script);
}

/** 前导安全验证页：通过后写入短期凭证并跳转登录页。 */
export function viewVerify(error?: string, siteKey = ""): string {
  const key = siteKey.trim();
  if (!key) return viewLogin(error);
  const alert = error ? `<div class="alert" role="alert">${e(error)}</div>` : "";
  const panel = `    <div class="form-box verify-box">
      <div class="eyebrow">Security Check</div>
      <h2>安全验证</h2>
      <p class="sub">完成人机验证后，将自动进入登录页面。</p>
      ${alert}
      <form method="post" action="/verify" id="verifyForm">
        <input type="hidden" name="cf-turnstile-response" id="cf-turnstile-response">
        <div class="verify-frame">
          <div class="verify-head"><span>Cloudflare Turnstile</span><b>Human Check</b></div>
          <div class="turnstile-host" id="turnstile-host">
            <span class="verify-loading" id="verifyLoading">正在加载安全验证…</span>
          </div>
        </div>
        <div class="verify-status" id="verifyStatus" role="status">等待完成上方安全验证</div>
        <button class="submit" type="submit" id="verifySubmit" disabled>进入登录 <span>→</span></button>
      </form>
      <div class="secure"><i></i> 由 Cloudflare 提供安全验证 · 不读取登录信息</div>
    </div>`;
  const script = `  (function () {
    var siteKey = ${JSON.stringify(key)};
    var form = document.getElementById('verifyForm');
    var tokenInput = document.getElementById('cf-turnstile-response');
    var submit = document.getElementById('verifySubmit');
    var status = document.getElementById('verifyStatus');
    var loading = document.getElementById('verifyLoading');
    var widgetId = null;
    function setStatus(text, cls) {
      status.textContent = text;
      status.className = 'verify-status' + (cls ? ' ' + cls : '');
    }
    function onSuccess(token) {
      tokenInput.value = token || '';
      submit.disabled = false;
      setStatus('验证通过，正在进入登录…', 'ok');
      window.setTimeout(function () { form.submit(); }, 280);
    }
    function onError() {
      tokenInput.value = '';
      submit.disabled = true;
      setStatus('验证失败，请稍后重试或刷新页面', 'err');
    }
    function onExpired() {
      tokenInput.value = '';
      submit.disabled = true;
      setStatus('验证已过期，请重新完成验证', 'err');
      if (window.turnstile && widgetId !== null) window.turnstile.reset(widgetId);
    }
    function renderWidget() {
      if (!window.turnstile) return;
      if (loading) loading.style.display = 'none';
      try {
        widgetId = window.turnstile.render('#turnstile-host', {
          sitekey: siteKey,
          theme: 'dark',
          language: 'zh-cn',
          callback: onSuccess,
          'error-callback': onError,
          'expired-callback': onExpired,
          'timeout-callback': onExpired
        });
      } catch (err) {
        onError();
      }
    }
    var script = document.createElement('script');
    script.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
    script.async = true;
    script.defer = true;
    script.onload = renderWidget;
    script.onerror = function () {
      if (loading) loading.style.display = 'none';
      setStatus('安全验证加载失败，请检查网络后刷新重试', 'err');
    };
    document.head.appendChild(script);
    form.addEventListener('submit', function (ev) {
      if (!tokenInput.value) {
        ev.preventDefault();
        setStatus('请先完成上方安全验证', 'err');
      }
    });
  })();`;
  return authPage("安全验证 · fastdrama", panel, script);
}

export function viewRegister(
  error?: string,
  email = "",
  name = "",
  siteKey = "",
  contactName = "",
  contactPhone = "",
  contactEmail = "",
): string {
  const body = `
<div class="card" style="max-width:420px;margin:60px auto">
  <h1 style="font-size:20px">注册新用户</h1>
  <div class="sub" style="margin-bottom:14px">仅限邀请注册；注册后自动登录，数据按账号完全隔离。</div>
  ${error ? `<div class="miss" style="margin-bottom:12px">${e(error)}</div>` : ""}
  <form method="post" action="/register">
    <div style="margin-bottom:10px"><label>邀请码（6 位）</label>
      <input name="invite" required maxlength="32" autocomplete="off" placeholder="填写 6 位邀请码"></div>
    <div style="margin-bottom:10px"><label>联系人（必填）</label>
      <input name="contact_name" required maxlength="40" autocomplete="name"
        value="${e(contactName)}" placeholder="联系人姓名"></div>
    <div style="margin-bottom:10px"><label>联系电话（必填）</label>
      <input name="contact_phone" type="tel" required maxlength="20" autocomplete="tel"
        value="${e(contactPhone)}" placeholder="手机号或固定电话"></div>
    <div style="margin-bottom:10px"><label>联系邮箱（必填）</label>
      <input name="contact_email" type="email" required maxlength="120" autocomplete="email"
        value="${e(contactEmail)}" placeholder="contact@example.com"></div>
    <div style="margin-bottom:10px"><label>登录邮箱（必填，用于登录系统）</label>
      <input name="email" type="email" required autocomplete="username"
        value="${e(email)}" placeholder="you@example.com"></div>
    <div style="margin-bottom:10px"><label>名称（可选）</label>
      <input name="name" autocomplete="nickname" value="${e(name)}" placeholder="显示名称"></div>
    <div style="margin-bottom:10px"><label>密码（至少 8 位）</label>
      <input name="password" type="password" required minlength="8" autocomplete="new-password"></div>
    <div style="margin-bottom:14px"><label>确认密码</label>
      <input name="confirm" type="password" required minlength="8" autocomplete="new-password"></div>
    ${turnstileField(siteKey)}
    <button class="btn primary" type="submit" style="width:100%">注册并登录</button>
  </form>
  <div class="sub" style="margin:14px 0 0;font-size:12px">
    已有账号？<a href="/login" style="color:var(--gold)">返回登录</a>
  </div>
</div>`;
  return page("注册", "", body, null);
}

/** 用户身份展示：新注册为普通用户，有生效订阅后显示为订阅用户。 */
function userRoleLabel(role: string, hasActiveSub = false): string {
  if (role === "admin") return "管理员";
  if (role === "finance") return "财务";
  if (role === "agent") return "代理商";
  return hasActiveSub ? "订阅用户" : "普通用户";
}

export function viewSettings(
  user: User,
  policy: PublishPolicy,
  clients: Array<{
    id: number;
    machine: string;
    instance_id: string;
    last_ip: string;
    last_seen_at: string;
    created_at: string;
    pc_type?: string;
    pc_info?: string;
  }> = [],
  alerts: {
    webhook: string;
    notify_offline: number;
    notify_fail: number;
    offline_minutes: number;
  } = { webhook: "", notify_offline: 1, notify_fail: 1, offline_minutes: 20 },
  subscribed = false,
  episodeScope: { allowShared: boolean; publishable: number; own: number; total: number } = {
    allowShared: true,
    publishable: 0,
    own: 0,
    total: 0,
  },
  msg = "",
): string {
  const body = `
<h1>账号设置</h1>
<div class="sub">${e(user.email)} · ${userRoleLabel(user.role, subscribed)}</div>
${msg ? `<div class="card" style="border-color:#2f6f4f"><strong>${e(msg)}</strong></div>` : ""}
<div class="card" id="episode-scope">
  <div class="scope-head">
    <div>
      <h2 style="margin-bottom:4px">剧集发布范围</h2>
      <div class="sub" style="margin-bottom:0">控制当前账号能排期、生成计划和发布哪些剧集；新租户默认允许共享剧集。</div>
    </div>
    <span class="scope-status">当前：${episodeScope.allowShared ? "允许共享剧集" : "仅我上传的剧集"}</span>
  </div>
  <form method="post" action="/settings/episode-scope"${
    episodeScope.allowShared
      ? ` onsubmit="return confirm('切换为「只发布自己上传的剧集」后，当前账号未发布的共享剧草稿和计划会被自动撤销，已发布历史保留。继续？')"`
      : ""
  }>
    <div class="scope-grid">
      <label class="scope-card">
        <input type="radio" name="allow_shared" value="1"${episodeScope.allowShared ? " checked" : ""}>
        <div class="scope-body">
          <div class="scope-title">允许发布共享剧集 <span class="tag scope-default">默认</span></div>
          <div class="scope-desc">共享剧库 + 我上传的剧集都能进入自动排期、AI 规划和手动发布。</div>
          <div class="scope-stats">共享库可用 <b>${episodeScope.total}</b> 部 · 我上传 <b>${episodeScope.own}</b> 部</div>
        </div>
      </label>
      <label class="scope-card">
        <input type="radio" name="allow_shared" value="0"${episodeScope.allowShared ? "" : " checked"}>
        <div class="scope-body">
          <div class="scope-title">只发布我上传的剧集</div>
          <div class="scope-desc">共享剧只可查看和补链接，不会生成发布任务；切换后撤销未发布的共享剧草稿和计划，已发布历史保留。</div>
          <div class="scope-stats">仅我上传 <b>${episodeScope.own}</b> 部可发布</div>
        </div>
      </label>
    </div>
    <div class="scope-foot">
      <span class="muted">当前可发布 <b style="color:var(--txt)">${episodeScope.publishable}</b> 部</span>
      <button class="btn primary" type="submit">保存发布范围</button>
    </div>
  </form>
</div>
<div class="card">
  <h2>客户端主 Token（注册机器用）</h2>
  <div class="sub">客户端首次连接时用这个 Token 注册，服务端会给每台机器发一个独立 Token；主 Token 不要填到日常发布机器上共用。</div>
  <div class="formrow">
    <div style="grid-column:1/3"><label>主 Token</label>
      <input id="api-token" readonly value="${e(user.api_token)}"></div>
    <div><button class="btn" type="button" data-copy="api-token" data-label="复制 Token">复制 Token</button></div>
    <div><form method="post" action="/settings/token"
      onsubmit="return confirm('重新生成后旧主 Token 立即失效；各机器还需重新填写主 Token 注册。继续？')">
      <button class="btn danger" type="submit">重新生成</button></form></div>
  </div>
  <div class="sub" style="margin:10px 0 0">
    客户端 config.json：<span class="mono">"api_token": "${e(user.api_token)}"</span>
  </div>
</div>
<div class="card">
  <h2>客户端机器凭证</h2>
  <div class="sub">每台机器一条独立 Token，并记录最近上报 IP、电脑类型与硬件配置。同一机器名来自不同安装实例会被拒绝，需要换一个机器名。</div>
  ${clients.length
    ? `<div style="overflow-x:auto"><table><thead><tr><th>机器名</th><th>电脑类型</th><th>电脑信息</th><th>最近 IP</th><th>安装实例</th><th>最近上报</th><th>注册时间</th><th>操作</th></tr></thead><tbody>` +
      clients
        .map(
          (m) =>
            `<tr><td><strong>${e(m.machine)}</strong></td>` +
            `<td>${pcTypeBadge(m.pc_type)}</td>` +
            `<td class="muted" style="max-width:260px" title="${e(pcSpecText(m.pc_info, true) || "未上报")}">${e(pcSpecText(m.pc_info) || "未上报")}</td>` +
            `<td class="mono">${e(m.last_ip || "-")}</td>` +
            `<td class="mono muted">${e((m.instance_id || "").slice(0, 10) || "-")}</td>` +
            `<td class="mono">${e(fmtOrDash(m.last_seen_at))}</td>` +
            `<td class="mono">${e(fmtOrDash(m.created_at))}</td>` +
            `<td><form method="post" action="/settings/client-token/reset" style="display:inline"` +
            ` onsubmit="return confirm('重置后该机器旧 Token 立即失效，客户端会自动重新注册。继续？')">` +
            `<input type="hidden" name="id" value="${m.id}">` +
            `<button class="btn sm" type="submit">重置 Token</button></form> ` +
            `<form method="post" action="/settings/client-token/delete" style="display:inline"` +
            ` onsubmit="return confirm('移除后该机器需重新注册才能发布。继续？')">` +
            `<input type="hidden" name="id" value="${m.id}">` +
            `<button class="btn sm danger" type="submit">移除</button></form></td></tr>`,
        )
        .join("") +
      `</tbody></table></div>`
    : `<div class="muted">还没有客户端注册。客户端填好主 Token 和机器名后启动即可。</div>`}
</div>
<div class="card">
  <h2>发布策略（统一下发客户端）</h2>
  <div class="sub">发布程序启动、每 10 分钟和每次发布前拉取此策略；客户端不再本地配置节奏。</div>
  <form method="post" action="/settings/policy">
    <div class="formrow">
      <div><label>发布时段</label><input name="windows" value="${e(policy.windows)}" placeholder="09:00-12:00,18:00-22:00"></div>
      <div><label>每账号每日上限</label><input name="daily_limit" type="number" min="1" max="50" value="${policy.daily_limit}"></div>
      <div><label>最小间隔（分钟）</label><input name="interval_min" type="number" min="1" max="240" value="${policy.interval_min}"></div>
      <div><label>最大间隔（分钟）</label><input name="interval_max" type="number" min="1" max="240" value="${policy.interval_max}"></div>
    </div>
    <div class="formrow">
      <div><label>新号养号天数</label><input name="new_account_days" type="number" min="0" max="30" value="${policy.new_account_days}"></div>
      <div><label>新号每日上限</label><input name="new_account_daily" type="number" min="1" max="10" value="${policy.new_account_daily}"></div>
      <div><label>连续失败暂停阈值</label><input name="fail_pause_count" type="number" min="1" max="20" value="${policy.fail_pause_count}"></div>
      <div><label>暂停冷却（分钟）</label><input name="fail_cooldown_min" type="number" min="5" max="1440" value="${policy.fail_cooldown_min}"></div>
    </div>
    <div class="formrow">
      <div><label>状态上报间隔（秒）</label><input name="report_interval_sec" type="number" min="60" max="3600" value="${policy.report_interval_sec}"></div>
      <div style="display:flex;align-items:center;padding-top:18px">
        <label style="margin:0;text-transform:none;color:var(--txt)">
          <input type="checkbox" name="auto_update" value="1"${policy.auto_update ? " checked" : ""}>
          客户端自动升级（服务端强制，优先于客户端本机开关）</label>
      </div>
    </div>
    <div class="actions"><button class="btn primary" type="submit">保存策略</button></div>
  </form>
</div>
<div class="card">
  <h2>告警通知（Webhook）</h2>
  <div class="sub">支持飞书 / 钉钉 / 企业微信群机器人地址。机器超时未上报、账号连续失败被暂停时会推送一条文本消息。</div>
  <form method="post" action="/settings/alerts">
    <div class="formrow">
      <div style="grid-column:1/3"><label>群机器人 Webhook</label>
        <input name="webhook" value="${e(alerts.webhook)}" placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..."></div>
      <div><label>离线判定（分钟）</label>
        <input name="offline_minutes" type="number" min="5" max="1440" value="${alerts.offline_minutes}"></div>
    </div>
    <div class="formrow">
      <div style="grid-column:1/3;display:flex;gap:24px;align-items:center">
        <label style="margin:0;text-transform:none;color:var(--txt)">
          <input type="checkbox" name="notify_offline" value="1"${alerts.notify_offline ? " checked" : ""}> 机器离线告警</label>
        <label style="margin:0;text-transform:none;color:var(--txt)">
          <input type="checkbox" name="notify_fail" value="1"${alerts.notify_fail ? " checked" : ""}> 账号连续失败 / 暂停告警</label>
      </div>
    </div>
    <div class="actions">
      <button class="btn primary" type="submit">保存告警设置</button>
      <button class="btn" type="submit" name="test" value="1">保存并发送测试</button>
    </div>
  </form>
</div>
<div class="card">
  <h2>我的邀请码</h2>
  <div class="sub">6 位邀请码，可分享给新用户注册；重新生成后旧码立即失效。</div>
  ${user.invite_code
    ? `<div class="formrow">
    <div style="grid-column:1/3"><label>当前邀请码</label>
      <input id="invite-code" readonly value="${e(user.invite_code)}"></div>
    <div><button class="btn" type="button" data-copy="invite-code" data-label="复制邀请码">复制邀请码</button></div>
    <div><form method="post" action="/settings/invite"
      onsubmit="return confirm('重新生成后旧邀请码立即失效，继续？')">
      <button class="btn danger" type="submit">重新生成</button></form></div>
  </div>`
    : `<form method="post" action="/settings/invite">
      <button class="btn primary" type="submit">生成邀请码</button></form>`}
</div>
<div class="card">
  <h2>修改密码</h2>
  <form method="post" action="/settings/password">
    <div class="formrow">
      <div><label>当前密码</label><input name="current" type="password" required></div>
      <div><label>新密码（至少 8 位）</label><input name="password" type="password" minlength="8" required></div>
      <div><label>确认新密码</label><input name="confirm" type="password" minlength="8" required></div>
      <div><button class="btn primary" type="submit">更新密码</button></div>
    </div>
  </form>
</div>
<div class="card">
  <h2>操作审计</h2>
  <div class="sub">记录策略修改、计划模板增删改、账号计划暂停/恢复、手动发布、机器凭证管理等关键操作。</div>
  <a class="btn" href="/audit">查看操作审计</a>
</div>
<div class="card">
  <h2>当前数据范围</h2>
  <div class="tiles">
    <div class="tile"><div class="k">用户 ID</div><div class="v">${user.id}</div></div>
    <div class="tile"><div class="k">角色</div><div class="v">${e(userRoleLabel(user.role, subscribed))}</div></div>
    <div class="tile"><div class="k">R2 素材目录</div><div class="v mono">assets/u${user.id}/</div></div>
    <div class="tile"><div class="k">短链</div><div class="v">/l/&lt;code&gt;（全局唯一，点击按用户归因）</div></div>
  </div>
</div>`;
  return page("账号设置", "/settings", body, user);
}

export function viewUsers(
  users: Array<User & { has_active_sub?: number }>,
  me: User,
  inviteCode = "",
  msg = "",
): string {
  const roleBadge = (u: User & { has_active_sub?: number }): string =>
    u.role === "admin"
      ? '<span class="badge published">管理员</span>'
      : u.role === "finance"
        ? '<span class="badge draft">财务</span>'
        : u.role === "agent"
          ? '<span class="badge draft">代理商</span>'
          : u.has_active_sub
            ? '<span class="badge published">订阅用户</span>'
            : '<span class="badge planned">普通用户</span>';
  const roleSelect = (u: User, current: string): string =>
    `<form method="post" action="/admin/users/${u.id}/role" style="display:inline">` +
    '<select name="role" style="width:96px;display:inline-block">' +
    [
      ["user", "普通用户"],
      ["agent", "代理商"],
      ["finance", "财务"],
      ["admin", "管理员"],
    ]
      .map(
        ([val, label]) =>
          `<option value="${val}"${current === val ? " selected" : ""}>${label}</option>`,
      )
      .join("") +
    "</select> " +
    '<button class="btn sm" type="submit">保存</button></form>';
  const rows = users
    .map(
      (u) =>
        `<tr><td>${u.id}</td><td><strong>${e(u.name || "-")}</strong>` +
        `<div class="muted mono">${e(u.email)}</div>` +
        `<div class="muted" style="font-size:12px">联系人：${e(u.contact_name || "-")} · 电话：${e(u.contact_phone || "-")} · 联系邮箱：${e(u.contact_email || "-")}</div></td>` +
        `<td>${roleBadge(u)}</td>` +
        `<td>${u.id === me.id ? '<span class="tag">当前账号</span>' : roleSelect(u, u.role)}</td>` +
        `<td class="mono muted">${e(u.api_token.slice(0, 8))}…${e(u.api_token.slice(-4))}</td>` +
        `<td>${u.status === "active" ? '<span class="badge published">启用</span>' : '<span class="badge failed">停用</span>'}</td>` +
        `<td>${u.id === me.id ? '<span class="tag">当前账号</span>' :
          `<form method="post" action="/admin/users/${u.id}/toggle" style="display:inline">` +
          `<button class="btn sm" type="submit">${u.status === "active" ? "停用" : "启用"}</button></form>`}</td>` +
        `<td><form method="post" action="/admin/users/${u.id}/password" style="display:inline">` +
        `<input name="password" type="password" minlength="8" placeholder="新密码" style="width:120px;display:inline-block"> ` +
        `<button class="btn sm" type="submit">重置</button></form></td></tr>`,
    )
    .join("");
  const body = `
<h1>用户管理</h1>
<div class="sub">新用户的数据完全独立：剧、主页、短链、计划、发布包互不可见。管理员可查看全部租户数据并处理订阅订单；财务角色只能处理订阅收款确认/开通及查看财务审计。</div>
${msg ? `<div class="card" style="border-color:#2f6f4f"><strong>${e(msg)}</strong></div>` : ""}
<div class="card nopad">
<table><thead><tr><th>ID</th><th>用户</th><th>角色</th><th>调整角色</th><th>API Token</th><th>状态</th><th></th><th>重置密码</th></tr></thead>
<tbody>${rows || '<tr><td colspan="8" class="muted">暂无用户。</td></tr>'}</tbody></table>
</div>
<div class="card">
  <h2>邀请码</h2>
  <div class="sub">注册页需要填写邀请码。每个用户可在「设置」页生成自己的 6 位邀请码，下面的全局码作为兜底。</div>
  <div class="formrow">
    <div style="grid-column:1/3"><label>当前邀请码</label>
      <input id="invite-code" readonly value="${e(inviteCode)}" placeholder="未配置，注册已关闭"></div>
    <div><button class="btn" type="button" data-copy="invite-code" data-label="复制邀请码">复制邀请码</button></div>
  </div>
</div>
<div class="card">
  <h2>新增用户</h2>
  <form method="post" action="/admin/users">
    <div class="formrow">
      <div><label>邮箱</label><input name="email" type="email" required placeholder="user@example.com"></div>
      <div><label>名称</label><input name="name" placeholder="运营 A"></div>
      <div><label>初始密码</label><input name="password" type="password" minlength="8" required></div>
      <div><label>角色</label><select name="role">
        <option value="user">普通用户</option><option value="agent">代理商</option><option value="finance">财务</option><option value="admin">管理员</option></select></div>
    </div>
    <div class="actions"><button class="btn primary" type="submit">创建用户</button>
      <span class="tag">创建后把 API Token 交给对方填进客户端</span></div>
  </form>
</div>`;
  return page("用户管理", "/admin/users", body, me);
}

// ---------------------------------------------------------------- SaaS 订阅 / 代理 / 云电脑
function orderStatusBadge(status: string): string {
  const cls = status === "active" ? "published" : status === "pending" ? "planned" : "failed";
  return `<span class="badge ${cls}">${e(orderStatusLabel(status))}</span>`;
}

export function viewSubscription(
  user: User,
  orders: OrderWithUser[],
  summary: SubscriptionSummary,
  msg = "",
): string {
  const now = nowTs();
  const orderRows =
    orders
      .map((o) => {
        const st = displayOrderStatus(o, now);
        const canCancel = o.status === "pending";
        const source = orderSourceLabel(o.source) + (o.agent_email ? `（${o.agent_email}）` : "");
        const action = canCancel
          ? `<form method="post" action="/subscription/orders/${o.id}/cancel" style="display:inline"` +
            ' onsubmit="return confirm(\'确定取消这笔待确认订单？\')">' +
            '<button class="btn sm" type="submit">取消</button></form>'
          : '<span class="muted">—</span>';
        return (
          `<tr><td class="mono">${e(o.order_no)}</td><td>${e(source)}</td>` +
          `<td>${o.machines} 台</td><td>${o.cloud_pcs} 台</td><td>${o.months} 个月</td>` +
          `<td>${moneyText(o.monthly_amount)}<div class="muted" style="font-size:12px">` +
          `云 ${moneyText(o.cloud_monthly)} + 软件 ${moneyText(o.software_monthly)}</div></td>` +
          `<td><strong>${moneyText(o.total_amount)}</strong></td><td>${orderStatusBadge(st)}</td>` +
          `<td class="mono">${e(o.created_at)}</td>` +
          `<td class="mono">${e(o.start_at && o.end_at ? `${o.start_at.slice(0, 10)} ~ ${o.end_at.slice(0, 10)}` : "—")}</td>` +
          `<td>${action}</td></tr>`
        );
      })
      .join("") || '<tr><td colspan="10" class="muted">还没有订阅订单。</td></tr>';

  const authCard = summary.active
    ? `<div class="card"><h2>当前授权</h2>
        <div class="tiles">
          <div class="tile"><div class="k">授权机器</div><div class="v">${summary.machines} 台</div></div>
          <div class="tile"><div class="k">云电脑</div><div class="v">${summary.cloudPcs} 台</div></div>
          <div class="tile"><div class="k">有效期至</div><div class="v mono" style="font-size:16px">${e(summary.expiresAt.slice(0, 10))}</div></div>
          <div class="tile"><div class="k">生效订单</div><div class="v">${summary.orderCount} 笔</div></div>
        </div></div>`
    : `<div class="card"><h2>当前授权</h2>
        <div class="miss">当前没有生效中的订阅授权${user.role === "admin" ? "（管理员账号不受发布限制，此处仅作订单展示）" : "，客户端将无法领取发布任务；请先下单并由管理员人工确认收款授权"}。</div></div>`;

  const body = `
<h1>订阅授权</h1>
<div class="sub">软件与云电脑均按月订阅；平台只生成订阅订单，收款和确认授权由人工处理，确认后授权立即生效。</div>
${msg ? `<div class="card"><b>${e(msg)}</b></div>` : ""}
${authCard}
<div class="card">
  <h2>资费标准</h2>
  <div class="tiles">
    <div class="tile"><div class="k">香港区域云电脑</div><div class="v">¥370 / 台 / 月</div></div>
    <div class="tile"><div class="k">软件月使用费</div><div class="v">¥399 / 月（首台）</div></div>
    <div class="tile"><div class="k">增加机器</div><div class="v">¥39.9 / 台 / 月</div></div>
    <div class="tile"><div class="k">生效规则</div><div class="v" style="font-size:15px">人工确认后按自然月计算</div></div>
  </div>
  <div class="sub" style="margin-top:8px">个人账号、成品主页、技术服务不在平台内下单，按需线下处理。</div>
</div>
<div class="card">
  <h2>新建订阅订单</h2>
  <form method="post" action="/subscription/orders">
    <div class="formrow">
      <div><label>授权机器数（台）</label>
        <input name="machines" type="number" min="1" max="100" value="3" required></div>
      <div><label>香港云电脑（台，可不选）</label>
        <input name="cloud_pcs" type="number" min="0" max="100" value="3"></div>
      <div><label>订阅时长</label><select name="months">
        <option value="1">1 个月</option><option value="3">3 个月</option>
        <option value="6">6 个月</option><option value="12">12 个月</option>
      </select></div>
      <div><label>备注（可选）</label><input name="note" maxlength="120" placeholder="公司名 / 联系方式 / 需求说明"></div>
    </div>
    <div class="actions">
      <button class="btn primary" type="submit">提交订阅订单</button>
      <span id="quote-preview" class="tag"></span>
    </div>
    <div class="sub">云电脑台数不能超过授权机器数；授权台数同时是本账号可注册客户端机器数的上限（未授权或超过上限时客户端无法注册新机器）。提交后订单为「待收款确认」，联系管理员完成收款后由管理员点击确认授权。</div>
  </form>
</div>
<div class="card nopad">
  <div style="padding:10px 12px" class="muted">我的订阅订单</div>
  <table><thead><tr><th>订单号</th><th>来源</th><th>授权机器</th><th>云电脑</th><th>时长</th>
    <th>月费</th><th>总额</th><th>状态</th><th>提交时间</th><th>有效期</th><th>操作</th></tr></thead>
  <tbody>${orderRows}</tbody></table>
</div>
<script>
(function(){
  var f=document.querySelector('form[action="/subscription/orders"]');
  if(!f) return;
  function num(name){var el=f.querySelector('[name="'+name+'"]');var v=parseInt(el&&el.value,10);return isFinite(v)?v:0;}
  function calc(){
    var n=Math.max(1,Math.min(100,num('machines')||1));
    var pc=Math.max(0,Math.min(n,num('cloud_pcs')||0));
    var m=Math.max(1,Math.min(36,num('months')||1));
    var cloud=pc*370, soft=399+(n-1)*39.9, monthly=cloud+soft;
    var el=document.getElementById('quote-preview');
    if(el) el.textContent='预计：云电脑 ¥'+cloud.toFixed(2)+' + 软件 ¥'+soft.toFixed(2)+' = ¥'+monthly.toFixed(2)+'/月 × '+m+' 个月 = ¥'+(monthly*m).toFixed(2);
  }
  f.addEventListener('input',calc); f.addEventListener('change',calc); calc();
})();
</script>`;
  return page("订阅授权", "/subscription", body, user);
}

export function viewCloudPcs(
  pcs: CloudPcWithUser[],
  user: User,
  msg = "",
): string {
  const rows =
    pcs
      .map(
        (p) =>
          `<tr><td>${p.id}</td><td>${e(p.name || "—")}</td><td>${pcTypeBadge(p.pc_type)}</td>` +
          `<td class="muted" style="max-width:260px" title="${e(pcSpecText(p.pc_info, true) || "客户端尚未同步电脑信息")}">${e(pcSpecText(p.pc_info, true) || "—")}</td>` +
          `<td>${e(p.region || "香港")}</td>` +
          `<td class="mono" style="user-select:all">${e(p.ip || "—")}</td>` +
          `<td class="mono" style="user-select:all">${e(p.username || "—")}</td>` +
          `<td class="mono" style="user-select:all">${e(p.password || "（未设置）")}</td>` +
          `<td class="mono">${e(p.machine || "—")}</td>` +
          `<td>${p.status === "active" ? '<span class="badge published">可用</span>' : '<span class="badge failed">停用</span>'}</td>` +
          `<td>${e(p.note || "—")}</td><td class="mono">${e(p.created_at)}</td></tr>`,
      )
      .join("") || '<tr><td colspan="12" class="muted">暂无分配给您的云电脑。</td></tr>';
  const body = `
<h1>我的云电脑</h1>
<div class="sub">这里显示管理员分配给当前账号的香港云电脑登录信息；在发布程序中选择「云电脑」或「云主机」的客户端会自动把机器名、IP 和电脑配置同步到本页。密码在服务端加密存储，仅本页对您本人显示，请勿外泄。</div>
${msg ? `<div class="card"><b>${e(msg)}</b></div>` : ""}
<div class="card nopad">
  <table><thead><tr><th>ID</th><th>名称</th><th>类型</th><th>电脑信息</th><th>区域</th><th>IP</th><th>账号</th><th>密码</th>
    <th>绑定机器名</th><th>状态</th><th>备注</th><th>分配时间</th></tr></thead>
  <tbody>${rows}</tbody></table>
</div>`;
  return page("我的云电脑", "/cloud-pcs", body, user);
}

export function viewAgentPortal(
  user: User,
  grants: AgentGrantRow[],
  customers: AgentCustomer[],
  orders: OrderWithUser[],
  msg = "",
): string {
  const grantRows =
    grants
      .map((g) => {
        const mLeft = Math.max(0, g.machines_total - g.machines_used);
        const cLeft = Math.max(0, g.cloud_pcs_total - g.cloud_pcs_used);
        return (
          `<tr><td>#${g.id}</td><td>${g.months} 个月</td>` +
          `<td>${g.machines_used} / ${g.machines_total}<div class="muted" style="font-size:12px">剩余 ${mLeft} 台</div></td>` +
          `<td>${g.cloud_pcs_used} / ${g.cloud_pcs_total}<div class="muted" style="font-size:12px">剩余 ${cLeft} 台</div></td>` +
          `<td>${e(g.note || "—")}</td><td class="mono">${e(g.created_at)}</td></tr>`
        );
      })
      .join("") || '<tr><td colspan="6" class="muted">还没有获得批量授权，请联系管理员发放。</td></tr>';
  const grantOptions = grants
    .filter((g) => g.machines_total - g.machines_used > 0)
    .map((g) => {
      const mLeft = Math.max(0, g.machines_total - g.machines_used);
      const cLeft = Math.max(0, g.cloud_pcs_total - g.cloud_pcs_used);
      return (
        `<option value="${g.id}">批次 #${g.id} · ${g.months} 个月 · 剩余 ${mLeft} 台授权 / ${cLeft} 台云电脑` +
        `${g.note ? ` · ${e(g.note)}` : ""}</option>`
      );
    })
    .join("");
  const customerRows =
    customers
      .map((c) => {
        const s = c.summary;
        const auth = s.active
          ? `<span class="badge published">已授权</span> ${s.machines} 台 / ${s.cloudPcs} 云电脑<div class="muted" style="font-size:12px">至 ${e(s.expiresAt.slice(0, 10))}</div>`
          : '<span class="badge planned">未授权</span>';
        return (
          `<tr><td>${c.id}</td><td><strong>${e(c.name || "-")}</strong><div class="muted mono">${e(c.email)}</div></td>` +
          `<td class="mono">${e(c.created_at)}</td><td>${auth}</td></tr>`
        );
      })
      .join("") || '<tr><td colspan="4" class="muted">还没有通过您的邀请码注册的客户。</td></tr>';
  const customerOptions = customers
    .map((c) => `<option value="${c.id}">${e(c.email)}${c.name ? `（${e(c.name)}）` : ""}</option>`)
    .join("");
  const orderRows =
    orders
      .map(
        (o) =>
          `<tr><td class="mono">${e(o.order_no)}</td><td>${e(o.user_email || o.user_name || `#${o.user_id}`)}</td>` +
          `<td>${o.machines} 台 / ${o.cloud_pcs} 云电脑 / ${o.months} 个月</td>` +
          `<td>${moneyText(o.total_amount)}</td><td>${orderStatusBadge(displayOrderStatus(o))}</td>` +
          `<td class="mono">${e(o.end_at ? o.end_at.slice(0, 10) : "—")}</td><td class="mono">${e(o.created_at)}</td></tr>`,
      )
      .join("") || '<tr><td colspan="7" class="muted">还没有授权记录。</td></tr>';

  const body = `
<h1>代理中心</h1>
<div class="sub">使用您的邀请码注册的客户会出现在下方；管理员发放批量授权后，您可以直接把授权台数与云电脑分配给这些客户，授权立即生效并生成订阅订单。</div>
${msg ? `<div class="card"><b>${e(msg)}</b></div>` : ""}
<div class="card">
  <h2>我的邀请码</h2>
  <div class="sub">客户注册时填写此邀请码即归属到您的名下。</div>
  ${user.invite_code
    ? `<div class="formrow"><div style="grid-column:1/3"><label>邀请码</label>
        <input id="agent-invite-code" readonly value="${e(user.invite_code)}"></div>
        <div><button class="btn" type="button" data-copy="agent-invite-code" data-label="复制邀请码">复制邀请码</button></div></div>`
    : '<div class="miss">当前账号还没有邀请码，请到「设置」页生成。</div>'}
</div>
<div class="card">
  <h2>批量授权客户</h2>
  ${grantOptions && customerOptions
    ? `<form method="post" action="/agent/authorize">
        <div class="formrow">
          <div style="grid-column:1/2"><label>授权批次</label><select name="grant_id" required>${grantOptions}</select></div>
          <div><label>客户（我的邀请码注册）</label><select name="customer_id" required>${customerOptions}</select></div>
          <div><label>授权机器数（台）</label><input name="machines" type="number" min="1" max="100" value="1" required></div>
          <div><label>云电脑（台）</label><input name="cloud_pcs" type="number" min="0" max="100" value="0"></div>
          <div><label>备注（可选）</label><input name="note" maxlength="120" placeholder="客户名称 / 合同号"></div>
        </div>
        <div class="actions"><button class="btn primary" type="submit">授权给客户</button>
          <span class="tag">从所选批次扣减台数，授权月数按批次，立即生效</span></div>
      </form>`
    : `<div class="miss">${!grantOptions ? "暂无可用的批量授权额度，请联系管理员发放。" : "还没有邀请注册的客户，请先把邀请码发给客户注册。"}</div>`}
</div>
<div class="card nopad">
  <div style="padding:10px 12px" class="muted">我的授权批次</div>
  <table><thead><tr><th>批次</th><th>授权月数</th><th>授权台数（已用/总量）</th><th>云电脑（已用/总量）</th><th>备注</th><th>发放时间</th></tr></thead>
  <tbody>${grantRows}</tbody></table>
</div>
<div class="card nopad">
  <div style="padding:10px 12px" class="muted">我的邀请客户</div>
  <table><thead><tr><th>客户ID</th><th>客户</th><th>注册时间</th><th>当前授权</th></tr></thead>
  <tbody>${customerRows}</tbody></table>
</div>
<div class="card nopad">
  <div style="padding:10px 12px" class="muted">最近授权订单</div>
  <table><thead><tr><th>订单号</th><th>客户</th><th>授权内容</th><th>金额</th><th>状态</th><th>有效期至</th><th>时间</th></tr></thead>
  <tbody>${orderRows}</tbody></table>
</div>`;
  return page("代理中心", "/agent", body, user);
}

export function viewAdminSubscriptions(
  orders: OrderWithUser[],
  me: User,
  msg = "",
): string {
  const now = nowTs();
  const rows =
    orders
      .map((o) => {
        const st = displayOrderStatus(o, now);
        const who = `${o.user_name || "-"}<div class="muted mono">${e(o.user_email || `#${o.user_id}`)}</div>`;
        const source = orderSourceLabel(o.source) + (o.agent_email ? `（${o.agent_email}）` : "");
        let action = '<span class="muted">—</span>';
        if (o.status === "pending") {
          action =
            `<form method="post" action="/admin/subscriptions/${o.id}/confirm" style="display:inline">` +
            '<input name="admin_note" placeholder="备注" style="width:90px;display:inline-block"> ' +
            '<button class="btn primary sm" type="submit">确认收款并授权</button></form> ' +
            `<form method="post" action="/admin/subscriptions/${o.id}/reject" style="display:inline">` +
            '<button class="btn sm danger" type="submit">拒绝</button></form>';
        }
        return (
          `<tr><td class="mono">${e(o.order_no)}<div class="muted">${e(o.created_at)}</div></td>` +
          `<td>${who}</td><td>${e(source)}</td>` +
          `<td>${o.machines} 台 / ${o.cloud_pcs} 云电脑 / ${o.months} 个月</td>` +
          `<td><strong>${moneyText(o.total_amount)}</strong><div class="muted" style="font-size:12px">` +
          `月费 ${moneyText(o.monthly_amount)}（云 ${moneyText(o.cloud_monthly)} + 软件 ${moneyText(o.software_monthly)}）</div></td>` +
          `<td>${e(o.note || "—")}</td><td>${orderStatusBadge(st)}</td>` +
          `<td class="mono">${e(o.start_at && o.end_at ? `${o.start_at.slice(0, 10)} ~ ${o.end_at.slice(0, 10)}` : "—")}</td>` +
          `<td>${action}</td></tr>`
        );
      })
      .join("") || '<tr><td colspan="8" class="muted">还没有订阅订单。</td></tr>';
  const body = `
<h1>订阅订单</h1>
<div class="sub">客户在「订阅授权」提交订单后出现在这里；线下确认收款后点击「确认收款并授权」即生效。平台不接入在线支付。含云电脑的订单确认后，请到「云电脑」页登记 IP / 账号 / 密码。</div>
${msg ? `<div class="card"><b>${e(msg)}</b></div>` : ""}
<div class="card nopad">
  <table><thead><tr><th>订单</th><th>客户</th><th>来源</th><th>授权内容</th><th>金额</th><th>客户备注</th><th>状态</th><th>有效期</th><th>操作</th></tr></thead>
  <tbody>${rows}</tbody></table>
</div>`;
  return page("订阅订单", "/admin/subscriptions", body, me);
}

export function viewAdminAgents(
  agents: User[],
  grants: GrantWithAgent[],
  candidates: User[],
  me: User,
  msg = "",
): string {
  const agentRows =
    agents
      .map(
        (a) =>
          `<tr><td>${a.id}</td><td><strong>${e(a.name || "-")}</strong><div class="muted mono">${e(a.email)}</div></td>` +
          `<td class="mono">${e(a.invite_code || "未生成")}</td>` +
          `<td>${a.status === "active" ? '<span class="badge published">启用</span>' : '<span class="badge failed">停用</span>'}</td></tr>`,
      )
      .join("") || '<tr><td colspan="4" class="muted">还没有代理商，可在下方把已有用户设为代理商或新建代理商账号。</td></tr>';
  const agentOptions = agents
    .filter((a) => a.status === "active")
    .map((a) => `<option value="${a.id}">${e(a.email)}（${e(a.name || "未命名")}）</option>`)
    .join("");
  const candidateOptions = candidates
    .map((u) => `<option value="${u.id}">${e(u.email)}（${e(u.name || "未命名")}）</option>`)
    .join("");
  const grantRows =
    grants
      .map((g) => {
        const mLeft = Math.max(0, g.machines_total - g.machines_used);
        const cLeft = Math.max(0, g.cloud_pcs_total - g.cloud_pcs_used);
        return (
          `<tr><td>#${g.id}</td><td>${e(g.agent_email || g.agent_name || `#${g.agent_id}`)}</td>` +
          `<td>${g.months} 个月</td>` +
          `<td>${g.machines_used} / ${g.machines_total}<div class="muted" style="font-size:12px">剩余 ${mLeft} 台</div></td>` +
          `<td>${g.cloud_pcs_used} / ${g.cloud_pcs_total}<div class="muted" style="font-size:12px">剩余 ${cLeft} 台</div></td>` +
          `<td>${e(g.note || "—")}</td><td class="mono">${e(g.created_at)}</td></tr>`
        );
      })
      .join("") || '<tr><td colspan="7" class="muted">还没有发放过批量授权。</td></tr>';
  const body = `
<h1>代理商管理</h1>
<div class="sub">给代理商发放「授权台数 + 云电脑台数 + 授权月数」的批量授权；代理商在代理中心把额度分配给用其邀请码注册的客户，分配后立即生成生效的订阅订单。代理商的邀请码在「用户管理 / 设置」中可见。</div>
${msg ? `<div class="card"><b>${e(msg)}</b></div>` : ""}
<div class="card nopad">
  <div style="padding:10px 12px" class="muted">代理商列表</div>
  <table><thead><tr><th>ID</th><th>代理商</th><th>邀请码</th><th>状态</th></tr></thead>
  <tbody>${agentRows}</tbody></table>
</div>
<div class="card">
  <h2>发放批量授权</h2>
  ${agentOptions
    ? `<form method="post" action="/admin/agents/grants">
        <div class="formrow">
          <div style="grid-column:1/2"><label>代理商</label><select name="agent_id" required>${agentOptions}</select></div>
          <div><label>授权台数</label><input name="machines_total" type="number" min="1" max="1000" value="5" required></div>
          <div><label>云电脑台数</label><input name="cloud_pcs_total" type="number" min="0" max="1000" value="5"></div>
          <div><label>授权月数</label><select name="months">
            <option value="1">1 个月</option><option value="3">3 个月</option>
            <option value="6">6 个月</option><option value="12">12 个月</option>
          </select></div>
          <div><label>备注（可选）</label><input name="note" maxlength="120" placeholder="批次说明 / 合同号"></div>
        </div>
        <div class="actions"><button class="btn primary" type="submit">发放批量授权</button></div>
      </form>`
    : '<div class="miss">还没有代理商账号，请先在「用户」页创建角色为代理商的账号，或在下方把现有用户设为代理商。</div>'}
</div>
<div class="card">
  <h2>把已有用户设为代理商</h2>
  ${candidateOptions
    ? `<form method="post" action="/admin/agents/promote">
        <div class="formrow">
          <div style="grid-column:1/2"><label>用户</label><select name="user_id" required>${candidateOptions}</select></div>
          <div><button class="btn" type="submit">设为代理商</button></div>
        </div>
      </form>`
    : '<div class="muted">没有可设置的用户。</div>'}
</div>
<div class="card nopad">
  <div style="padding:10px 12px" class="muted">批量发放记录</div>
  <table><thead><tr><th>批次</th><th>代理商</th><th>授权月数</th><th>授权台数（已用/总量）</th><th>云电脑（已用/总量）</th><th>备注</th><th>发放时间</th></tr></thead>
  <tbody>${grantRows}</tbody></table>
</div>`;
  return page("代理商管理", "/admin/agents", body, me);
}

export function viewAdminCloudPcs(
  users: User[],
  pcs: CloudPcWithUser[],
  me: User,
  msg = "",
): string {
  const userOptions = users
    .map((u) => `<option value="${u.id}">${e(u.email)}（${e(u.name || "未命名")}，#${u.id}）</option>`)
    .join("");
  const rows =
    pcs
      .map(
        (p) =>
          `<tr><td>${p.id}</td><td>${e(p.user_name || "-")}<div class="muted mono">${e(p.user_email || `#${p.user_id}`)}</div></td>` +
          `<td>${e(p.name || "—")}<div class="muted">${e(p.region || "香港")}</div></td>` +
          `<td>${pcTypeBadge(p.pc_type)}</td>` +
          `<td class="muted" style="max-width:240px" title="${e(pcSpecText(p.pc_info, true) || "未同步")}">${e(pcSpecText(p.pc_info, true) || "—")}</td>` +
          `<td class="mono" style="user-select:all">${e(p.ip || "—")}</td>` +
          `<td class="mono" style="user-select:all">${e(p.username || "—")}</td>` +
          `<td class="mono" style="user-select:all">${e(p.password || "（未设置）")}</td>` +
          `<td class="mono">${e(p.machine || "—")}</td>` +
          `<td>${p.status === "active" ? '<span class="badge published">可用</span>' : '<span class="badge failed">停用</span>'}</td>` +
          `<td>${e(p.note || "—")}</td><td class="mono">${e(p.created_at)}</td>` +
          `<td><form method="post" action="/admin/cloud-pcs/${p.id}/delete" style="display:inline"` +
          ' onsubmit="return confirm(\'确定删除这台云电脑记录？\')"><button class="btn sm danger">删除</button></form></td></tr>',
      )
      .join("") || '<tr><td colspan="13" class="muted">还没有云电脑记录。</td></tr>';
  const body = `
<h1>云电脑管理</h1>
<div class="sub">登记分配给客户的香港区域云电脑；密码在服务端用 CRED_KEY 加密保存，客户在「我的云电脑」页查看自己的 IP / 账号 / 密码。请仅在确认收款/授权后分配。</div>
${msg ? `<div class="card"><b>${e(msg)}</b></div>` : ""}
<div class="card">
  <h2>新增云电脑</h2>
  ${userOptions
    ? `<form method="post" action="/admin/cloud-pcs">
        <div class="formrow">
          <div style="grid-column:1/2"><label>归属客户</label><select name="user_id" required>${userOptions}</select></div>
          <div><label>名称（可选）</label><input name="name" maxlength="60" placeholder="客户A-云电脑1"></div>
          <div><label>区域</label><input name="region" value="香港" maxlength="30"></div>
          <div><label>IP</label><input name="ip" required maxlength="80" placeholder="1.2.3.4"></div>
          <div><label>账号</label><input name="username" required maxlength="80" placeholder="Administrator"></div>
          <div><label>密码</label><input name="password" type="text" required maxlength="200" autocomplete="off"></div>
          <div><label>绑定机器名（可选）</label><input name="machine" maxlength="64" placeholder="DESKTOP-XXXX"></div>
          <div><label>备注（可选）</label><input name="note" maxlength="120"></div>
        </div>
        <div class="actions"><button class="btn primary" type="submit">保存云电脑</button></div>
      </form>`
    : '<div class="muted">没有可用用户。</div>'}
</div>
<div class="card nopad">
  <div style="padding:10px 12px" class="muted">全部云电脑</div>
  <table><thead><tr><th>ID</th><th>归属客户</th><th>名称/区域</th><th>类型</th><th>电脑信息</th><th>IP</th><th>账号</th><th>密码</th>
    <th>绑定机器</th><th>状态</th><th>备注</th><th>创建时间</th><th>操作</th></tr></thead>
  <tbody>${rows}</tbody></table>
</div>`;
  return page("云电脑管理", "/admin/cloud-pcs", body, me);
}

// ---------------------------------------------------------------- 操作手册 / 运营方案 / 养号规范
const DOC_CSS = `
.docs{display:grid;grid-template-columns:216px minmax(0,1fr);gap:22px;align-items:start}
.docs .toc{position:sticky;top:76px;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 12px}
.docs .toc .t{font-size:11px;letter-spacing:.6px;text-transform:uppercase;color:var(--muted);margin:0 0 8px 6px}
.docs .toc a{display:block;padding:5px 8px;border-radius:7px;color:var(--muted);font-size:12.5px;line-height:1.4}
.docs .toc a:hover{color:var(--txt);background:#18222e}
.docs .toc a.lv2{padding-left:20px;font-size:12px}
.docsec{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:20px 22px;margin-bottom:16px;scroll-margin-top:80px}
.docsec h2{font-size:17px;margin:0 0 4px;letter-spacing:0}
.docsec h3{font-size:13.5px;margin:20px 0 8px;color:var(--gold)}
.docsec p{color:#c8d4e3;margin:6px 0;font-size:13px}
.docsec ul,.docsec ol{margin:6px 0;padding-left:20px;color:#c8d4e3;font-size:13px}
.docsec li{margin:5px 0}
.docsec .lead{color:var(--muted);font-size:12.5px;margin:0 0 14px}
.docsec strong{color:#f0e2c4;font-weight:600}
.docsec table{margin:8px 0 4px}
.docsec td{font-size:12.5px;color:#c8d4e3}
.docnote{border:1px solid #4a3a1c;background:#2a1f0d55;border-radius:10px;padding:10px 14px;font-size:12.5px;color:#e7d3ab;margin:12px 0}
.docwarn{border:1px solid #5a2530;background:#3a1a1e55;border-radius:10px;padding:10px 14px;font-size:12.5px;color:#ffc9c9;margin:12px 0}
.docok{border:1px solid #1f5c45;background:#12352a55;border-radius:10px;padding:10px 14px;font-size:12.5px;color:#a9f0d4;margin:12px 0}
.steps{counter-reset:s;list-style:none;margin:10px 0 0;padding:0}
.steps li{position:relative;padding:9px 0 9px 36px;border-bottom:1px dashed #22303e;font-size:13px;color:#c8d4e3}
.steps li:last-child{border-bottom:none}
.steps li::before{counter-increment:s;content:counter(s);position:absolute;left:0;top:9px;width:22px;height:22px;border-radius:50%;background:#1d2a38;border:1px solid #34485e;color:var(--gold);display:grid;place-items:center;font-size:11px;font-weight:700}
@media(max-width:900px){.docs{grid-template-columns:1fr}.docs .toc{position:static}}
`;

export function viewManual(user: User): string {
  const body = `
<style>${DOC_CSS}</style>
<div class="docs">
  <aside class="toc">
    <div class="t">目录</div>
    <a href="#overview">一、系统概览</a>
    <a href="#quickstart">二、快速开始</a>
    <a href="#manual">三、操作手册</a>
    <a class="lv2" href="#m-account">主页账号</a>
    <a class="lv2" href="#m-episode">剧集素材</a>
    <a class="lv2" href="#m-queue">发布队列</a>
    <a class="lv2" href="#m-package">今日发布包</a>
    <a class="lv2" href="#m-link">短链与数据</a>
    <a class="lv2" href="#m-policy">运营计划与策略</a>
    <a class="lv2" href="#m-client">客户端</a>
    <a class="lv2" href="#m-faq">故障排查</a>
    <a class="lv2" href="#support-group">WhatsApp 技术支持群</a>
    <a href="#ops">四、运营方案</a>
    <a href="#notice">五、注意事项</a>
    <a href="#fb">六、Facebook 养号规范</a>
    <a href="#checklist">七、检查清单</a>
    <a href="#products">八、日常消耗产品与授权平台推荐</a>
    <a href="#license">九、开源协议与版权</a>
  </aside>
  <div>
    <div class="docsec" id="overview">
      <h2>一、系统概览</h2>
      <p class="lead">面向海外短剧的 Facebook 矩阵分发平台：拉取素材、生成文案与短链、多账号发布、点击归因一体化。服务端统一管理 Facebook 主页与个人主页，发布节奏由服务端策略下发。本手册适用于管理员与运营人员。</p>
      <h3>模块与入口</h3>
      <table>
        <thead><tr><th>模块</th><th>路径</th><th>用途</th></tr></thead>
        <tbody>
          <tr><td>运营看板</td><td class="mono">/</td><td>点击与发布数据、发布计划概览、客户端机器状态（含 IP/位置与离线清理）；全屏宽度左右两屏翻页，支持自动刷新、全屏与字号缩放</td></tr>
          <tr><td>主页账号</td><td class="mono">/accounts</td><td>登记 Facebook 主页与个人主页，查看所属机器与账号短链</td></tr>
          <tr><td>剧集素材</td><td class="mono">/episodes</td><td>管理剧集、封面、视频、语言、官方推广文案与素材扫描</td></tr>
          <tr><td>发布队列</td><td class="mono">/queue</td><td>为「账号 × 剧集」建计划、生成文案、发布或标记；页面内折叠区「今日发布包」集中下载视频、复制文案、打开 Facebook，用于人工补发与备份</td></tr>
          <tr><td>设置</td><td class="mono">/settings</td><td>API Token、发布策略、客户端机器凭证、邀请码与密码</td></tr>
          <tr><td>运行日志</td><td class="mono">/logs</td><td>客户端日志全量存本地数据库，按需发起拉取到 R2 临时分析，分析后立即删除</td></tr>
          <tr><td>操作审计</td><td class="mono">/audit</td><td>关键操作留痕：策略、模板、账号计划、手动发布、机器凭证</td></tr>
          <tr><td>用户管理</td><td class="mono">/admin/users</td><td>仅管理员：创建/停用用户、重置密码、查看全局邀请码</td></tr>
          <tr><td>客户端下载</td><td class="mono">/download</td><td>选剧程序（拉取+上传素材）与发布程序（发布+日志）</td></tr>
        </tbody>
      </table>
      <h3>数据链路</h3>
      <ol>
        <li>选剧程序（1 台中心机器）登录王牌智媒，拉取每部剧第 1–3 集与封面，自动上传服务端并登记剧集。</li>
        <li>系统为「账号 × 剧集」生成推广短链与文案，短链格式为 /l/&lt;code&gt;。</li>
        <li>发布程序（多台云电脑）用同一账号的不同机器凭证领取任务，所有公共主页均由客户端浏览器自动发布；个人账号只用于创建公共主页，不参与发布。</li>
        <li>发布时段、每日上限、发布间隔、新号限额与失败暂停全部由服务端策略下发，客户端不可本地修改。</li>
        <li>用户点击短链后 302 跳转并入库，记录地区、User-Agent 与来源，点击按账号与剧集归因。</li>
        <li>看板按账号与剧集展示发布量和点击，用于判断素材与账号效率；不做收入估算。</li>
      </ol>
      <h3>账号类型</h3>
      <table>
        <thead><tr><th>类型</th><th>发布方式</th><th>说明</th></tr></thead>
        <tbody>
          <tr><td>Facebook 公共主页</td><td>客户端浏览器</td><td>填写名称与主页 URL 后由绑定机器的客户端浏览器自动发布；当前没有走 API 发布的公共主页</td></tr>
          <tr><td>Facebook 个人账号</td><td>仅建页</td><td>不参与发布，只用于自动创建公共主页；创建出的公共主页进入发布计划</td></tr>
        </tbody>
      </table>
      <div class="docnote">Facebook 主页与个人主页都会进入服务端账号列表、AI 规划与发布队列；Instagram 不进入。</div>
    </div>

    <div class="docsec" id="quickstart">
      <h2>二、快速开始</h2>
      <p class="lead">从零到发出第一条内容的完整流程。</p>
      <ol class="steps">
        <li>打开 <span class="mono">https://wp.1024byte.net/login</span> 登录。管理员账号为 <span class="mono">admin@wp.local</span>，初始密码由交付方提供，首次登录后请在设置页修改。</li>
        <li>主页账号不需要在服务端添加或编辑：在发布程序的「FB 主页」用浏览器登录，或点「同步账号并绑定本机」，客户端会自动把个人账号与公共主页上报到服务端。公共主页由客户端浏览器自动发布；个人账号只用于创建公共主页，不参与发布。</li>
        <li>在「设置 → 发布策略」确认发布时段、每日上限、发布间隔与新号限额；默认策略可直接使用，后续按风险调整。</li>
        <li>在「运营计划」页按需创建计划模板（可限定全部或指定剧集），为每个账号选择模板并设置开始日期；不需要自动排期的账号可暂停。</li>
        <li>在中心机器运行选剧程序：填服务器地址与 API Token，登录王牌智媒后拉取剧集、封面与前 3 集，自动上传服务端并登记剧集。</li>
        <li>在「发布队列」为账号和剧集建计划并生成文案，检查每条短链可以正常打开。</li>
        <li>在云电脑运行发布程序：服务器地址与 API Token 相同、机器名各不相同；登录 FB 后点「同步账号并绑定本机」，再开启 Agent 自动领取任务。</li>
        <li>次日看看板与运行日志：点击是否入库、任务是否按策略执行，按结果调整排期与账号。</li>
      </ol>
    </div>

    <div class="docsec" id="manual">
      <h2>三、操作手册</h2>

      <h3 id="m-account">3.1 主页账号</h3>
      <ul>
        <li>账号类型由客户端同步时按真实情况登记：个人账号为「FB 个人（仅建页）」，公共主页为「FB 公共主页」，系统为每个账号生成独立短链。</li>
        <li>Facebook 主页发布授权需要 <span class="mono">pages_manage_posts</span>、<span class="mono">pages_read_engagement</span>、<span class="mono">pages_show_list</span> 权限；令牌只保存在数据库，页面仅展示后 4 位，留空表示不修改。</li>
        <li>停用账号后该账号不再出现在可选计划中；删除账号会连带删除它的短链、点击记录、计划与文案，操作前请确认。</li>
        <li>客户端同步的账号会自动记录所属机器；同一账号也可由人工在页面补建，重复 URL 会幂等复用。</li>
        <li>公共主页全部由绑定机器的客户端领取任务并在浏览器中完成发布；个人账号只用于创建公共主页，不生成发布任务。</li>
      </ul>

      <h3 id="m-episode">3.2 剧集素材</h3>
      <ul>
        <li>选剧程序固定拉取每部剧的第 1、2、3 集，统一命名为 <span class="mono">ep01.mp4 / ep02.mp4 / ep03.mp4</span>，封面固定为 <span class="mono">cover.jpg</span>，避免重复文件。</li>
        <li>素材存储路径为 <span class="mono">assets/u&lt;用户ID&gt;/&lt;剧ID&gt;/</span>，不同用户互相不可见。</li>
        <li>系统会自动识别剧集语言并写入语言字段，剧卡片、详情页、发布包与导出文本都会带上语言。</li>
        <li>官方推广文案随拉取自动写入，作为生成帖文文案的基础；可在剧集详情页人工修订。</li>
        <li>在页面手动上传或扫描素材时，上传接口必须携带有效的 <span class="mono">X-Api-Token</span> 请求头。</li>
        <li>上传去重：客户端先查询服务端是否已有同名同大小文件，命中时只补元数据、不再传输文件；服务端返回对象大小不一致时会自动回退完整上传。</li>
        <li>剧集支持下线：在剧集详情页点「下线剧集」后不再生成新任务，未开始的草稿计划会取消，已发布内容保留；需要恢复时点「重新上线」。</li>
      </ul>

      <h3 id="m-queue">3.3 发布队列</h3>
      <ul>
        <li>新增计划：选择主页、剧集、日期与时间；多集的剧会为每集生成独立帖子。</li>
        <li>生成文案后可单条或整套重新生成；确认短链、语言与标签无误后再发布。</li>
        <li>公共主页统一由客户端领取任务用浏览器发布并回传结果；个人账号只用于创建公共主页，不参与发布。</li>
        <li>计划到点后是否下发由服务端策略决定：需在发布时段内、到达计划时间、账号未达当日上限、未被暂停。</li>
        <li>计划状态依次为：待生成 → 待发布 → 已发布。发布失败会保留记录，请人工核对主页后再标记。</li>
      </ul>

      <h3 id="m-package">3.4 今日发布包</h3>
      <ul>
        <li>点击「一键生成今日发布包」汇总当天全部待发布内容（发布包页可随时重新生成）。</li>
        <li>每张卡片包含封面、剧名、语言、集数、短链与完整文案，可直接下载视频、复制文案、打开 Facebook。</li>
        <li>导出 txt 会包含语言字段，便于交接给其他运营人员执行。</li>
        <li>发布完成后务必回到系统标记，避免重复发布与数据失真。</li>
      </ul>

      <h3 id="m-link">3.5 短链与数据</h3>
      <ul>
        <li>短链使用 <span class="mono">/l/&lt;code&gt;</span> 形式，访问后 302 跳转并记录地区、城市、节点、User-Agent 与来源页。</li>
        <li>看板核心指标：今日点击、累计点击、已发布内容、发布计划概览（待生成/已生成/待发布/已发布/失败）与在线客户端；并分账号、分剧集展示发布量与点击。</li>
        <li>看板支持 600 秒（10 分钟）自动刷新（可暂停）、全屏查看与字号缩放；账号/待发/今日已发/失败由服务端统计，版本与在线状态来自客户端上报。</li>
        <li>短链按「主页 × 剧」归因，是判断素材质量与账号效率的主要依据。</li>
        <li>投放时建议把短链放在主页简介、置顶评论与视频描述中，保持每条内容对应正确短链。</li>
      </ul>

      <h3 id="m-policy">3.6 账号运营计划与发布策略</h3>
      <ul>
        <li>模板可选择「发布时区」（美东、美西、英国、UTC、北京）：每日时段与策略时段都按该时区解释，任务页同时显示市场时间与北京时间。</li>
        <li>支持多套「计划模板」：每套定义名称、阶段、发布时区与剧集范围（全部剧集或指定多部），同一模板可被多个账号复用；每日时段由系统按发布策略窗口与当日条数自动排布，无需手工填写。</li>
        <li>时区切换：每套模板可独立选择发布时区（美东、美西、英国、UTC、北京，默认美东）。每日时段、策略发布窗口与「次日」都按该时区解释；任务写入数据库时统一转成北京时间，运营计划页同时显示市场时间与北京时间。</li>
        <li>修改模板（包括开始日期、时段、时区、剧集范围）会清掉使用该模板账号尚未发布的自动任务，并按新设置立即重排；修改账号所选模板同理。已发布内容不受影响。</li>
        <li>账号上线后在「运营计划」页选择模板并设置开始日期（决定当前阶段）；没有手动选择的账号默认使用「默认计划（全部剧集）」。</li>
        <li>默认阶段 <span class="mono">3:1,6:2,12:3,0:9</span>：前 3 天每天 1 条、4–6 天 2 条、7–12 天 3 条、之后每天 9 条。</li>
        <li>每日时段不再手工配置：系统把当日条数按比例分配到发布策略的各个窗口内（模板时区墙钟时间），窗口内均匀分布并取整到 5 分钟，相邻间隔不小于策略的「最小间隔」；窗口容量不够时按容量截断。</li>
        <li>系统每天自动生成次日任务：按剧集拉取顺序追更（EP01→EP02→EP03→下一部），已发布过的集自动跳过；素材不足时当日少排。</li>
        <li>每日条数 = min(阶段条数, 策略每日上限, 新号限额, 主页年龄阶梯)；年龄阶梯：创建当天只养号 0 条、第 2–3 天每天 1 条、第 4–6 天每天 2 条、第 7–12 天每天 3 条、第 13 天起进入成熟期按模板与策略放量（默认每天 9 条）。人工在发布队列建的计划优先占当日名额，自动计划自动扣减。</li>
        <li>发布策略在「设置 → 发布策略」统一维护，客户端每 5 分钟同步一次，本地不可修改。包含：发布时段、每账号每日上限、发布间隔区间、新号前 N 天每天上限、连续失败 N 次暂停与冷却分钟、状态上报间隔。</li>
        <li>同机/同源错峰：同一机器或同一来源个人号下的不同主页，排期与领取任务至少错开 30–60 分钟并带随机偏移；同一来源个人号下某主页触发临时限制/验证/风控时，同源其他启用中主页自动联动暂停 24 小时。</li>
        <li>发布前强制检查主页是否受限：遇到 Temporarily Blocked、身份验证或找不到发布框/发布入口时直接中止，不上传视频也不发布，并将该主页转为待人工处理。</li>
        <li>保存发布策略后立即按新策略补足「今天剩余时段 + 次日」的计划条数并重排；之后每 2 小时检查一次策略与已排计划的差异，不一致自动补足并重排。</li>
        <li>发布时段按账号模板所选时区判断；不在时段内时任务接口返回 <span class="mono">outside_window</span>，客户端只上报状态，不领取任务。</li>
        <li>每日上限按账号统计当天已发布条数；新号判定依据账号创建时间，前 N 天内每天最多 N 条，同时叠加主页年龄阶梯（首日 0 条、第 2–3 天 1 条、第 4–6 天 2 条、第 7–12 天 3 条、第 13 天起成熟主页按模板与策略上限放量，默认 9 条/天）。</li>
        <li>连续失败达到阈值后账号自动暂停到冷却结束；任意一次发布成功即清零失败计数。</li>
        <li>运行日志：客户端日志全量写入本机 SQLite 数据库，平时不上传；服务端 <span class="mono">/logs</span> 发起拉取请求后，客户端按所选时段上传到 R2 临时目录，点击「分析并清理」后立即删除临时文件，服务端数据库不保存日志正文。</li>
        <li>状态上报始终开启、不可关闭，上报间隔由策略控制（默认 300 秒）。</li>
      </ul>

      <h3>3.7 设置与用户</h3>
      <ul>
        <li>API Token 用于客户端登录，重新生成后旧令牌立即失效，需要同步更新客户端配置。</li>
        <li>API Token 与邀请码均属敏感信息，不要发到公开群聊或截图外传。</li>
        <li>邀请码为 6 位，重新生成后旧邀请码立即失效；注册页需填写有效邀请码，未配置邀请码时注册关闭。</li>
        <li>管理员可创建子用户、停用账号、重置密码；所有业务数据按用户完全隔离，子用户看不到他人数据。</li>
        <li>「客户端机器凭证」列出每台机器的机器名、最近 IP、实例 ID 与最近上报时间；可重置单台机器 Token（客户端会自动重新注册）或移除记录。</li>
        <li>多台客户端共用同一个 API Token，靠机器名区分。机器名必须唯一，同名不同实例会注册失败（409）。</li>
        <li>告警通知：在「设置 → 告警通知」填写飞书/钉钉/企业微信群机器人 Webhook，可设置机器离线判定分钟；机器超过该时长未上报、账号连续失败被暂停时会推送消息。首次可点「保存并发送测试」验证。</li>
        <li>操作审计：<span class="mono">/audit</span> 记录策略修改、计划模板增删改、账号计划暂停/恢复、手动发布、机器凭证重置等关键操作，含操作人、对象、详情与 IP。</li>
      </ul>

      <h3 id="m-client">3.8 客户端（选剧程序 / 发布程序）</h3>
      <p class="lead" style="margin-bottom:8px">客户端拆成两个独立程序，共用同一服务器地址与 API Token。</p>
      <table>
        <thead><tr><th>程序</th><th>部署</th><th>主要功能</th></tr></thead>
        <tbody>
          <tr><td>选剧程序 <span class="mono">fastdrama-pull.exe</span></td><td>1 台中心机器</td><td>登录王牌智媒，拉取剧集、封面与前 3 集，自动上传服务端并登记剧集；含「上传状态」与运行日志</td></tr>
          <tr><td>发布程序 <span class="mono">fastdrama-publish.exe</span></td><td>多台云电脑</td><td>本地视频库、FB 主页管理、发布计划、本机设置、Agent 自动发布、状态上报、运行日志</td></tr>
        </tbody>
      </table>
      <ul>
        <li>首次运行自动生成实例 ID，填好服务器地址与 API Token 保存后自动注册，换取该机器独立凭证；后续请求只用机器凭证，主 Token 不再随请求传输。</li>
        <li>机器名默认取计算机名，建议按 <span class="mono">PC-01…PC-08</span> 规划；同名冲突会提示并拒绝注册，必须改为唯一名称。</li>
        <li>发布程序登录 FB 后自动检测名下主页：有主页按主页登记，无主页登记为个人主页；点「同步账号并绑定本机」后服务端即可给该机器分配任务。</li>
        <li>每个 Facebook 账号使用独立浏览器环境目录，避免串号；发布失败截图保存在 <span class="mono">.state/screenshots/</span>。</li>
        <li>同一账号两条任务之间按策略随机等待；新号限额、每日上限与失败暂停由服务端拦截，客户端无法绕过。</li>
        <li>手动发布窗口：客户端「手动发布」用云电脑本机时区判断（通常为北京时间），与服务端自动任务的市场时区可能不同。自动任务不受影响；手动发布前请以运营计划页显示的市场时间/北京时间为准。</li>
        <li>程序目录内的 <span class="mono">config.json</span>、<span class="mono">.state</span> 与 <span class="mono">downloads</span> 需整体备份与迁移，不要只拷 exe。</li>
        <li>自动更新按角色读取 <span class="mono">version.json</span> 的 <span class="mono">publish</span> / <span class="mono">pull</span> 条目，各自替换并重启；两个程序都从「客户端下载」页获取。</li>
      </ul>

      <h3 id="m-faq">3.9 故障排查</h3>
      <table>
        <thead><tr><th>现象</th><th>常见原因</th><th>处理方式</th></tr></thead>
        <tbody>
          <tr><td>点登录王牌智媒后浏览器启动失败，提示 executable doesn't exist</td><td>系统环境变量 PLAYWRIGHT_BROWSERS_PATH 被设为 0</td><td>升级到最新客户端；或删除该环境变量并点「修复浏览器」</td></tr>
          <tr><td>识别主页失败：name 'log' is not defined</td><td>旧版本缺陷</td><td>升级到 2026-12-09.7 及以上版本</td></tr>
          <tr><td>账号同步后看不到主页</td><td>账号没有创建过公共主页</td><td>无主页会自动登记为个人主页；在发布程序重新登录 FB 后点「同步账号并绑定本机」</td></tr>
          <tr><td>Reel 创建窗口一直显示载入</td><td>短时间内频繁创建/删除触发平台临时限制</td><td>停止操作 30–60 分钟，降低当日发布量</td></tr>
          <tr><td>程序显示发布成功但主页没有内容</td><td>发布后的推广弹窗未关闭</td><td>点击「稍後再說」关闭弹窗；新版客户端已自动处理</td></tr>
          <tr><td>客户端接口返回 401</td><td>主 Token 被重置，或机器 Token 在设置页被重置</td><td>升级到 2026-12-10.3 及以上，客户端会自动重新注册；仍失败则重新保存主 Token</td></tr>
          <tr><td>提示「机器名已被其他实例占用」</td><td>两台机器用了同一个机器名</td><td>改成唯一机器名（如 PC-01…PC-08）后保存，会自动重新注册</td></tr>
          <tr><td>点【登录王牌智媒】没有反应</td><td>旧版按钮状态缺陷</td><td>升级到 2026-12-10.4 及以上</td></tr>
          <tr><td>计划到点但客户端不领任务</td><td>不在发布时段、未到计划时间、达到每日/新号上限，或账号被暂停</td><td>核对设置页策略与运行日志；新号前 3 天每天 1 条属正常</td></tr>
          <tr><td>运营计划没有生成明日任务</td><td>计划被暂停、账号无可用素材、时段不在策略窗口内</td><td>在「运营计划」页恢复计划、补充素材或调整时段；可手动点「生成明日」</td></tr>
          <tr><td>改了模板时区，明天的任务时间没变</td><td>保存模板会清掉未发布的自动任务并重排，但页面/客户端有缓存</td><td>刷新运营计划页确认；仍未更新时点一次「生成明日」</td></tr>
          <tr><td>手动发布提示不在发布时段</td><td>手动发布按云电脑本机时区判断，不是模板的市场时区</td><td>核对本机时区与策略时段；以运营计划页显示的市场时间为准，或改用自动任务</td></tr>
          <tr><td>看板机器数据与客户端不一致</td><td>旧版看板显示客户端本地上报值</td><td>服务端升级后账号/待发/已发/失败均由服务端统计，刷新即可</td></tr>
          <tr><td>大视频上传失败</td><td>单次请求体上限约 100MB</td><td>压缩视频或使用客户端本地上传与发布</td></tr>
          <tr><td>重复上传同一部剧很慢</td><td>旧客户端不做去重</td><td>升级到 2026-12-11.1 及以上；服务端已有同大小文件时会跳过传输</td></tr>
          <tr><td>收不到离线/失败告警</td><td>未配置 Webhook、开关关闭，或机器一直在正常上报</td><td>在「设置 → 告警通知」填写 Webhook 并勾选对应开关，点「保存并发送测试」验证</td></tr>
          <tr><td>发布后账号被限流或要求验证</td><td>操作频率过高或环境异常</td><td>立即暂停自动化，按养号规范降频并人工完成验证</td></tr>
        </tbody>
      </table>
      <h3 id="support-group">WhatsApp 技术支持群</h3>
      <div style="display:flex;align-items:center;gap:16px;flex-wrap:wrap;margin:10px 0 6px">
        <img src="${WHATSAPP_SUPPORT_QR_DATA_URI}" alt="fastdrama支持 WhatsApp 群二维码" width="220" height="220" style="width:220px;height:220px;flex:0 0 auto;background:#fff;border-radius:10px;padding:6px;box-sizing:border-box;border:1px solid #4a3a1c">
        <div style="min-width:240px;flex:1">
          <p style="margin:0 0 6px"><strong>群组：</strong>fastdrama支持（WhatsApp 群组）</p>
          <p style="margin:0 0 6px">遇到 Facebook 账号、公共主页、商务管理平台或发布限制等技术问题时，可使用 WhatsApp 扫描左侧二维码加入群组交流。</p>
          <p style="margin:0;color:#e7d3ab">保存二维码后，在 WhatsApp 中打开「扫描二维码」即可加入群组。</p>
        </div>
      </div>
      <div class="docnote">群内信息为交流参考，账号安全、平台规则与具体处理结果以对应平台官方为准。</div>
    </div>

    <div class="docsec" id="ops">
      <h2>四、运营方案</h2>
      <p class="lead">以「有效点击」为北极星指标，用账号矩阵放大内容供给，用短链归因持续淘汰低效素材。</p>

      <h3>4.1 目标与指标</h3>
      <table>
        <thead><tr><th>层级</th><th>指标</th><th>参考目标</th></tr></thead>
        <tbody>
          <tr><td>北极星</td><td>有效点击（短链入库且停留符合预期）</td><td>按周环比增长 10%–20%</td></tr>
          <tr><td>供给</td><td>日发布条数、账号活跃率</td><td>活跃账号占比 ≥ 80%</td></tr>
          <tr><td>质量</td><td>发布成功率、点击率（点击/曝光）</td><td>发布成功率 ≥ 95%</td></tr>
          <tr><td>风险</td><td>限流率、封号率、验证触发次数</td><td>周封号率 &lt; 5%</td></tr>
        </tbody>
      </table>

      <h3>4.2 账号矩阵</h3>
      <ul>
        <li>起步阶段一部主推剧配 1–2 个账号，验证内容与发布时间后再横向复制。</li>
        <li>服务端统一管理 FB 主页与个人主页：主页有授权走 API，未授权与个人主页由客户端浏览器自动化发布。</li>
        <li>一个账号一套独立浏览器环境与网络地区，避免同 IP 批量注册、批量发布。</li>
        <li>账号定位区分：主号做全集追更，辅号做单集切片、混剪或同类型剧合集，避免内容完全同质。</li>
      </ul>

      <h3>4.3 内容排期</h3>
      <table>
        <thead><tr><th>时段（目标市场当地）</th><th>动作</th></tr></thead>
        <tbody>
          <tr><td>08:00–10:00</td><td>发布 1 条轻量内容，测试当日流量与账号状态</td></tr>
          <tr><td>12:00–14:00</td><td>发布主推剧第 1 集钩子内容，重点维护评论</td></tr>
          <tr><td>19:00–23:00</td><td>黄金时段，发布 1–2 条追更或高潮片段，投放短链</td></tr>
          <tr><td>次日</td><td>复盘点击与评论，淘汰低于基准的素材</td></tr>
        </tbody>
      </table>

      <h3>4.4 内容与文案</h3>
      <ul>
        <li>前 3 秒必须出现冲突、反转或强情绪钩子，封面统一风格并保留剧名信息。</li>
        <li>前 3 集可连发建立追更预期，之后按日更或隔日更节奏推进。</li>
        <li>文案语言与剧集语言一致：首行钩子，中间 2–3 行剧情，结尾引导点击主页短链，附 3–5 个相关话题。</li>
        <li>避免夸大收益、虚假承诺与敏感题材；不同账号不要复制粘贴完全相同的文案。</li>
      </ul>

      <h3>4.5 转化与复盘</h3>
      <ul>
        <li>转化路径：短视频 → 主页/个人主页 → 简介或置顶评论短链 → 落地页 → 付费。</li>
        <li>每条内容使用对应账号与剧集的短链，避免混用导致归因失真。</li>
        <li>日检查：发布是否成功、短链是否可打开、评论是否有负面反馈。</li>
        <li>周复盘：按账号与剧集对比点击，连续 7 天零点击的素材或账号暂停并整改。</li>
        <li>月评估：核算单账号产出与风险，决定扩号、换剧或收缩。</li>
      </ul>

      <h3>4.6 阶段目标</h3>
      <table>
        <thead><tr><th>阶段</th><th>重点</th><th>产出</th></tr></thead>
        <tbody>
          <tr><td>第 1–30 天</td><td>跑通流程、完成养号、沉淀首批素材</td><td>3–5 个稳定账号，发布成功率 ≥ 90%</td></tr>
          <tr><td>第 31–60 天</td><td>放大有效素材，建立日更排期</td><td>单账号日均 2–3 条，点击周环比增长</td></tr>
          <tr><td>第 61–90 天</td><td>矩阵复制与风险控制</td><td>账号梯队稳定，形成可复用的素材库与文案模板</td></tr>
        </tbody>
      </table>
    </div>

    <div class="docsec" id="notice">
      <h2>五、注意事项</h2>
      <div class="docwarn"><strong>合规红线：</strong>仅使用获得授权的剧集素材与推广链接，不发布违规、侵权、虚假或诱导性内容。账号因违规被封无法通过技术手段恢复。</div>
      <ul>
        <li><strong>账号安全：</strong>使用强密码并开启二次验证；不在公共电脑登录；API Token 与邀请码仅限内部传递，人员离职及时修改密码与重置 Token。</li>
        <li><strong>操作节奏：</strong>新主页创建后先静养 24–48 小时，前 3 天每天最多 1 条、4–6 天每天 2 条、7–12 天每天 3 条，第 13 天起进入成熟期按模板与策略放量（默认每天 9 条）；同机/同源主页自动错峰 30–60 分钟；发布间隔、每日上限与失败暂停以服务端策略为准；避免短时间大量关注、点赞、建主页或反复删除内容。</li>
        <li><strong>技术边界：</strong>单次上传请求体上限约 100MB，超大视频请压缩或走客户端；Facebook Reel 时长上限 3 分钟；触发临时限制需等待 30–60 分钟。</li>
        <li><strong>发布质检：</strong>系统状态不能替代真实校验，发布后抽查主页是否真实存在内容，尤其是客户端自动化发布的任务。</li>
        <li><strong>数据管理：</strong>主管理员账号只用于管理与授权，日常运营使用子用户；不同用户数据相互隔离，不要共用账号。</li>
        <li><strong>对外口径：</strong>页面与对外材料不展示底层技术栈信息，不承诺具体收益。</li>
        <li><strong>版本更新：</strong>选剧程序、发布程序与网页端都保持最新版本；旧版本可能存在已修复的登录无响应、机器凭证与主页识别问题。</li>
      </ul>
    </div>

    <div class="docsec" id="fb">
      <h2>六、Facebook 养号规范</h2>
      <p class="lead">养号的核心是「像真人一样稳定使用」：环境固定、资料完整、行为渐进、内容合规。</p>

      <h3>6.1 环境与设备</h3>
      <ul>
        <li>一个 Facebook 账号对应一个独立浏览器环境（profile）与固定网络地区，不与其他账号混用。</li>
        <li>尽量固定设备与登录地点，避免频繁切换 IP、时区或语言；不要频繁清理 Cookie 导致反复触发验证。</li>
        <li>同一账号避免多设备同时在线；确需切换时先退出旧设备。</li>
      </ul>

      <h3>6.2 资料完善</h3>
      <ul>
        <li>头像、封面、简介、分类完整，名称与内容定位一致；主页名称与简介使用该主页的目标语言。</li>
        <li>自动创建主页时继承个人号的语言设置（个人号语言在「主页账号」修改），名称与简介按目标语言生成，头像使用对应语言的文化主题头像库，封面优先取同语言剧集，分类固定为 Reel creator。</li>
        <li>每个 Facebook 账号每天最多创建 1 个主页；遇到验证码、手机验证或身份确认时暂停，等待人工完成，不自动重试。</li>
      </ul>

      <h3>6.3 分阶段养号</h3>
      <table>
        <thead><tr><th>阶段</th><th>时间</th><th>每日动作</th><th>发布量</th></tr></thead>
        <tbody>
          <tr><td>冷启动</td><td>第 1–3 天</td><td>登录浏览 10–15 分钟，完善资料，不发布</td><td>0 条</td></tr>
          <tr><td>适应期</td><td>第 4–7 天</td><td>浏览同领域内容，点赞/关注 3–5 个，发布 1 条低风险内容</td><td>1 条</td></tr>
          <tr><td>成长期</td><td>第 2–3 周</td><td>正常互动 10–15 次，稳定发布 Reel</td><td>1–2 条</td></tr>
          <tr><td>稳定期</td><td>第 4 周起</td><td>维持互动，按排期放量，周增幅不超过 30%</td><td>2–3 条</td></tr>
        </tbody>
      </table>

      <h3>6.4 行为配额（单账号每日参考）</h3>
      <table>
        <thead><tr><th>动作</th><th>建议上限</th><th>说明</th></tr></thead>
        <tbody>
          <tr><td>点赞 / 表情</td><td>20–30 次</td><td>分散在不同时段，不集中刷</td></tr>
          <tr><td>评论</td><td>5–10 条</td><td>与内容相关，避免模板化复制</td></tr>
          <tr><td>关注</td><td>5–10 个</td><td>优先同领域账号</td></tr>
          <tr><td>发布 Reel / 帖子</td><td>2–3 条</td><td>间隔 2 小时以上</td></tr>
          <tr><td>创建主页</td><td>1 个</td><td>仅在确有需要时创建</td></tr>
          <tr><td>修改资料</td><td>尽量不修改</td><td>频繁改名改图易触发审核</td></tr>
        </tbody>
      </table>

      <h3>6.5 内容规范</h3>
      <ul>
        <li>使用已授权素材，竖屏 9:16，单条 3 分钟以内，封面清晰、字幕完整。</li>
        <li>文案使用目标市场语言，钩子明确，话题标签 3–5 个，外链不超过 1 条。</li>
        <li>同一素材在不同账号间调整封面、剪辑顺序与文案，避免被判定为重复内容。</li>
        <li>不发布政治、暴力、色情、赌博等敏感内容，不使用误导性标题与虚假承诺。</li>
      </ul>

      <h3>6.6 红线行为</h3>
      <ul>
        <li>不购买来源不明或违反平台条款的账号、不买卖粉丝、不使用刷量或群控工具制造虚假互动。</li>
        <li>不在同一环境登录多个账号，不频繁切换 IP 或设备指纹。</li>
        <li>不批量复制相同文案、相同视频、相同链接进行刷屏。</li>
        <li>不短时间内大量建主页、删内容、改资料或重复提交验证。</li>
      </ul>

      <h3>6.7 风险信号与处置</h3>
      <table>
        <thead><tr><th>信号</th><th>处置</th></tr></thead>
        <tbody>
          <tr><td>出现验证码、手机验证、身份确认</td><td>立即暂停自动化，人工完成验证，当天不再批量操作</td></tr>
          <tr><td>内容触达骤降、Reel 无法创建</td><td>降频 3–7 天，仅浏览与轻度互动，暂停新主页创建</td></tr>
          <tr><td>主页消失或被下架</td><td>通过 Meta Business Suite 核查管理员权限与违规通知，不反复重建</td></tr>
          <tr><td>账号被限制或封禁</td><td>通过官方渠道申诉；同一环境不立即登录其他账号</td></tr>
        </tbody>
      </table>
      <div class="docok">低风险测试建议：单账号固定环境与 IP，每日登录检查不超过 1–2 次，操作间隔 10–30 分钟，避免频繁重建浏览器环境。</div>
    </div>

    <div class="docsec" id="checklist">
      <h2>七、检查清单</h2>
      <h3>每日</h3>
      <ul>
        <li>账号是否全部正常登录，是否有验证/限流提示。</li>
        <li>今日发布包是否生成，视频、文案、短链是否齐全。</li>
        <li>发布后抽查主页是否真实出现内容，失败任务是否补发或标记。</li>
        <li>看板今日点击是否入库，异常账号是否暂停。</li>
      </ul>
      <h3>每周</h3>
      <ul>
        <li>按账号与剧集对比点击，淘汰连续 7 天零点击的素材。</li>
        <li>检查客户端版本、浏览器环境与日志截图，清理失败任务。</li>
        <li>复核账号安全：密码强度、二次验证、Token 使用范围。</li>
      </ul>
      <h3>每月</h3>
      <ul>
        <li>核算单账号产出与风险，制定扩号或收缩计划。</li>
        <li>备份素材与文案模板，更新剧集库与推广链接。</li>
        <li>回顾违规记录与封号原因，修订养号与发布节奏。</li>
      </ul>
      <div class="docnote">本手册随系统功能更新而调整；遇到未覆盖的问题，先保证账号安全，再排查素材、网络与版本因素。</div>
    </div>

    <div class="docsec" id="products">
      <h2>八、日常消耗产品与授权平台推荐</h2>
      <p class="lead">运营过程中需要的日常消耗品（测试账号、备用账号、注册与接码耗材等）与短剧授权渠道推荐。统一原则：按需选用，先少量测试再放量，具体规则以各平台实际条款为准。</p>

      <h3>账号鸭（Zhang Hao Ya）</h3>
      <p><strong>网址：</strong><a href="https://www.zhanghaoya.com/" target="_blank" rel="noopener">https://www.zhanghaoya.com/</a></p>
      <ul>
        <li><strong>介绍：</strong>账号鸭是一家经营 10 年的成品账号与注册耗材供应商，品类覆盖 Instagram、Telegram、Discord、Facebook、Google、TikTok 等常用海外平台账号，全部商品支持 1 个起发，付款后即时秒发卡密，提供自下单起 24 小时内售后。</li>
        <li><strong>适合场景：</strong>测试号、备用号、注册与环境验证等一次性消耗；核心发布账号仍建议使用自有账号并做好资料完善与养号。</li>
        <li><strong>购买提示：</strong>务必先少量购买测试后再批量；建议注册网站会员下单（会员订单更安全）；卡密服务器仅保留 7 天，请及时下载备份；有质量问题时在 24 小时内联系客服处理。</li>
        <li><strong>风险提示：</strong>成品账号存在来源、平台条款与封号风险，请勿用于刷量、虚假互动或违规内容；购买与使用前请自行评估合规性与业务适配度。</li>
      </ul>
      <h3>王牌智媒（AI 短剧授权结佣平台）</h3>
      <div style="display:flex;align-items:center;gap:16px;flex-wrap:wrap;margin:10px 0 6px">
        <img src="${WANGPAI_ZHIMEI_QR_DATA_URI}" alt="王牌智媒扫码入口" width="164" height="164" style="width:164px;height:164px;flex:0 0 auto;background:#fff;border-radius:10px;padding:6px;box-sizing:border-box;border:1px solid #4a3a1c">
        <div>
          <p style="margin:0 0 4px"><strong>扫码查看详情：</strong>长按识别或扫码了解王牌智媒短剧出海项目及注册详情。</p>
          <p style="margin:0;color:#e7d3ab">邀请码：<strong class="mono">4SX804</strong></p>
        </div>
      </div>
      <ul>
        <li><strong>介绍：</strong>面向海外市场的 AI 短剧授权与推广结佣平台，聚合 TouchShort、NetShort 等短剧平台的剧集（含小程序引入剧与海外本土剧），提供英语等语种的授权素材与推广链接，按用户充值分成结算；剧目列表展示语种、题材、所属平台与最高分佣比例（页面可见 76.8%、67.2% 等档位），选中剧集后可「去推广赚钱」。</li>
        <li><strong>适合场景：</strong>补充可推广的授权剧目与切片素材，按 CPS 充值分成变现；可与自有剧库、主页矩阵和短链归因配合，用于测试不同平台剧目的转化表现。</li>
        <li><strong>使用提示：</strong>注册后先确认具体剧集的分佣比例、结算周期、提现门槛与授权范围；只使用平台提供的授权素材与专属推广链接，先小规模测试单剧转化再放量。</li>
        <li><strong>风险提示：</strong>分佣比例与结算规则以平台条款为准且可能调整；请勿超授权范围搬运或二次分发素材，按平台要求标识推广内容并遵守各社媒平台规则。</li>
      </ul>
      <div class="docnote">后续如有其他日常消耗品或授权渠道，将继续在本节按「入口二维码/网址 + 介绍」的形式补充。</div>
    </div>

    <div class="docsec" id="license">
      <h2>九、开源协议与版权</h2>
      <p class="lead">本项目采用 GNU Affero General Public License v3.0（AGPL-3.0-only）。</p>
      <p><strong>版权信息：</strong>Copyright (C) 2026 wiktor1980520。</p>
      <h3>使用权利</h3>
      <ul>
        <li>可以自由使用、修改和分发本项目源代码，包括商业用途。</li>
        <li>分发时必须保留 AGPL-3.0 协议文本、版权声明与许可证声明。</li>
      </ul>
      <h3>主要义务</h3>
      <ul>
        <li>修改后的作品继续按 AGPL-3.0 授权，分发时需附完整对应源代码。</li>
        <li>如果修改后的程序以网络服务方式提供给用户，必须向这些用户提供对应源代码。</li>
        <li>不得移除或伪造版权、许可证与来源说明。</li>
      </ul>
      <h3>免责声明</h3>
      <p>本软件按“现状”提供，不附带任何明示或默示担保；因使用本软件产生的风险与损失由使用者自行承担。</p>
      <div class="docnote">完整协议文本见仓库根目录 LICENSE 文件。对外分发或提供在线服务时，请同时保留本页的版权与协议说明。</div>
    </div>
  </div>
</div>
`;
  return page("操作手册", "/manual", body, user);
}

// ---------------------------------------------------------------- 账号运营计划
// ---------------------------------------------------------------- 主页创建
export async function viewPageJobs(env: Env, user: User, msg = ""): Promise<string> {
  const db = env.DB;
  const jobs = await db
    .prepare(
      "SELECT j.*, a.name AS account_name FROM page_jobs j JOIN accounts a ON a.id=j.account_id" +
        " WHERE j.user_id=? ORDER BY j.id DESC LIMIT 100",
    )
    .bind(user.id)
    .all<{
      id: number;
      account_id: number;
      name: string;
      language: string | null;
      status: string;
      attempts: number;
      error: string;
      verify_note: string;
      page_url: string;
      created_at: string;
      account_name: string;
    }>();
  const profiles = await db
    .prepare(
      "SELECT a.id,a.name,a.page_url,a.page_auto,a.page_status,a.language," +
        " (SELECT COUNT(*) FROM page_jobs j WHERE j.account_id=a.id AND j.status IN ('queued','creating','verify_required')) AS active_jobs," +
        " (SELECT COUNT(*) FROM accounts p WHERE p.user_id=a.user_id AND p.source_account_id=a.id AND p.status='active') AS pages" +
        " FROM accounts a WHERE a.user_id=? AND a.platform='facebook_profile' AND a.status='active' ORDER BY a.id",
    )
    .bind(user.id)
    .all<{
      id: number;
      name: string;
      page_url: string | null;
      page_auto: number;
      page_status: string;
      language: string | null;
      active_jobs: number;
      pages: number;
    }>();

  const statusText = (status: string): string => {
    const map: Record<string, string> = {
      queued: "排队中",
      creating: "建页中",
      verify_required: "待人工验证",
      created: "已创建",
      failed: "失败",
      cancelled: "已取消",
    };
    const color =
      status === "created"
        ? "var(--green)"
        : status === "queued" || status === "creating"
          ? "var(--gold)"
          : status === "cancelled"
            ? "var(--muted)"
            : "var(--red)";
    return `<span style="color:${color}">${e(map[status] ?? status)}</span>`;
  };

  const profileRows =
    profiles.results
      .map((p) => {
        const profileLang = (p.language || "英语").trim();
        const action =
          Number(p.active_jobs) > 0
            ? '<span class="muted">进行中</span>'
            : '<form method="post" action="/page-jobs" style="display:inline-flex;gap:4px;align-items:center">' +
              '<input type="hidden" name="action" value="create">' +
              `<input type="hidden" name="account_id" value="${p.id}">` +
              '<select name="language" style="width:auto;padding:3px 6px;font-size:12px">' +
              PAGE_LANGUAGE_OPTIONS.map(
                (lang) =>
                  `<option value="${e(lang)}"${lang === profileLang ? " selected" : ""}>${e(lang)}</option>`,
              ).join("") +
              '</select>' +
              '<button class="btn sm" type="submit">创建公共主页</button></form>';
        return (
          `<tr><td>#${p.id} ${e(p.name)}<div class="muted mono" style="font-size:11px">${e(p.page_url || "-")}</div></td>` +
          `<td>${e(profileLang || "英语")}<div class="muted" style="font-size:11px">在「主页账号」修改</div></td>` +
          `<td>${p.page_auto ? "自动排队" : "手动"}</td>` +
          `<td>${e(p.page_status || "-")}</td><td>${Number(p.pages)}</td>` +
          `<td>${action}</td></tr>`
        );
      })
      .join("") ||
    '<tr><td colspan="6" class="muted">还没有个人主页账号：请先在客户端完成 FB 登录并同步账号。</td></tr>';

  const jobRows =
    jobs.results
      .map((j) => {
        const canRetry = ["failed", "verify_required", "cancelled"].includes(j.status);
        const canCancel = ["queued", "creating", "verify_required", "failed"].includes(j.status);
        const retry = canRetry
          ? '<form method="post" action="/page-jobs" style="display:inline">' +
            '<input type="hidden" name="action" value="retry">' +
            `<input type="hidden" name="id" value="${j.id}">` +
            '<button class="btn sm" type="submit">重试</button></form>'
          : "";
        const cancel = canCancel
          ? '<form method="post" action="/page-jobs" style="display:inline">' +
            '<input type="hidden" name="action" value="cancel">' +
            `<input type="hidden" name="id" value="${j.id}">` +
            '<button class="btn sm" type="submit">取消</button></form>'
          : "";
        return (
          `<tr><td>#${j.id}</td><td>${e(j.account_name)}</td><td>${e(j.name)}</td>` +
          `<td>${e(j.language || "英语")}</td>` +
          `<td>${statusText(j.status)}</td><td>${j.attempts}</td>` +
          `<td class="mono">${e(fmtOrDash(j.created_at))}</td>` +
          `<td class="muted" style="max-width:260px">${e(
            j.error || j.verify_note || j.page_url || "-",
          )}</td>` +
          `<td><div class="actions" style="margin:0">${retry}${cancel}</div></td></tr>`
        );
      })
      .join("") ||
    '<tr><td colspan="9" class="muted">还没有建页任务。</td></tr>';

  const pending = jobs.results.filter((j) =>
    ["queued", "creating", "verify_required"].includes(j.status),
  ).length;
  const createdCount = jobs.results.filter((j) => j.status === "created").length;
  const failedCount = jobs.results.filter((j) => j.status === "failed").length;

  const body =
    `<div class="card">
  <h1>主页创建</h1>
  <div class="sub">个人号 → 按个人号语言自动创建对应语言公共主页（名称/简介本地化、头像使用该语言文化主题头像库、封面取同语言剧集）→ 自动挂默认运营计划模板 → 静养 24–48 小时后按年龄阶梯开始发布。</div>
  ${msg ? `<div class="tag" style="margin-top:8px">${e(msg)}</div>` : ""}
  <div class="kpis" style="margin-top:12px">
    <div class="kpi"><div class="label">进行中</div><div class="val${pending ? " warn" : " zero"}">${pending}</div></div>
    <div class="kpi"><div class="label">已创建</div><div class="val">${createdCount}</div></div>
    <div class="kpi"><div class="label">失败</div><div class="val${failedCount ? " bad" : " zero"}">${failedCount}</div></div>
  </div>
  <div class="muted" style="font-size:12px;margin-top:8px">
    自动建页全天 0-24 点执行，每台机器每天最多 3 个、单号每天最多 1 个；每个个人号最多 3 个有效主页（自动与手动共用上限，失效主页不计入、其未发布草稿会自动取消）；每台机器活跃主页 + 建页中占位最多 21 个；个人号在客户端激活后 30 分钟内即可开始建页，需要发布客户端在线。
  </div>
</div>
<div class="card">
  <h2>个人号</h2>
  <div class="muted" style="font-size:12px;margin-bottom:8px">自动建页继承个人号的语言设置；个人号语言在「主页账号」列表修改。手动点「创建公共主页」时可临时选择目标语言，不必等自动窗口。已有公共主页的个人号会显示已建数量。</div>
  <table><thead><tr><th>账号</th><th>建页语言</th><th>建页方式</th><th>主页状态</th><th>有效主页（上限 3）</th><th>操作</th></tr></thead>
  <tbody>${profileRows}</tbody></table>
</div>
<div class="card">
  <h2>建页任务</h2>
  <table><thead><tr><th>#</th><th>个人号</th><th>目标主页</th><th>语言</th><th>状态</th><th>尝试</th><th>创建时间</th><th>说明</th><th>操作</th></tr></thead>
  <tbody>${jobRows}</tbody></table>
</div>`;
  return page("主页创建", "/page-jobs", body, user);
}

export async function viewAccountPlans(env: Env, user: User, note = ""): Promise<string> {
  const db = env.DB;
  const today = todayStr();
  const policy = await getPublishPolicy(db, user.id);
  const templates = await db
    .prepare("SELECT * FROM plan_templates WHERE user_id=? ORDER BY id")
    .bind(user.id)
    .all<{
      id: number;
      name: string;
      stages: string;
      daily_slots: string;
      drama_scope: string;
      drama_ids: string;
      timezone: string;
    }>();
  const allowShared = await allowSharedEpisodes(db, user.id);
  const episodes = await db
    .prepare(
      "SELECT e.id, e.title, e.external_id FROM episodes e WHERE e.status='active'" +
        " AND COALESCE(e.cover_file,'')<>''" +
        " AND EXISTS (SELECT 1 FROM user_drama_links ul WHERE ul.episode_id=e.id AND ul.user_id=?" +
        "   AND COALESCE(ul.promo_url,'')<>'')" +
        episodeScopeSql("e") +
        " ORDER BY e.created_at, e.id",
    )
    .bind(user.id, allowShared ? 1 : 0, user.id, user.id)
    .all<{ id: number; title: string; external_id: string | null }>();
  const templateIds = new Map(templates.results.map((t) => [t.id, t]));

  const dramaBoxes = (t: { drama_ids: string }, key: string) => {
    let picked: number[] = [];
    try {
      const parsed = JSON.parse(t.drama_ids || "[]");
      if (Array.isArray(parsed)) picked = parsed.map((v) => Number(v));
    } catch {
      picked = [];
    }
    const items = episodes.results
      .map(
        (ep) =>
          `<label><input type="checkbox" name="drama_ids" value="${ep.id}"${picked.includes(ep.id) ? " checked" : ""}>` +
          `${e(ep.title)} <span class="muted mono" style="font-size:11px">${e(ep.external_id || "")}</span></label>`,
      )
      .join("");
    return (
      `<details class="ms" id="${key}" data-ms><summary data-ms-summary>` +
      `${picked.length ? `已选 ${picked.length} 部剧` : "选择剧集"}</summary>` +
      `<div class="ms-panel">${items || '<span class="muted">还没有剧集素材</span>'}</div></details>`
    );
  };

  const templateForms =
    templates.results
      .map(
        (t) =>
          `<form method="post" action="/plan-templates" class="card" style="margin-bottom:12px">` +
          `<input type="hidden" name="id" value="${t.id}">` +
          `<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end">` +
          `<div><label>模板名称</label><input name="name" value="${e(t.name)}" style="width:200px" required></div>` +
          `<div><label>阶段</label><input name="stages" value="${e(t.stages)}" style="width:170px"></div>` +
          `<div><label>每日时段</label><span class="muted" style="font-size:12px;display:inline-block;padding:6px 0">系统按发布窗口自动排布</span></div>` +
          `<div><label>发布时区</label><select name="timezone">` +
          PUBLISH_TIMEZONES.map(
            ([v, label]) =>
              `<option value="${v}"${(t.timezone || "America/New_York") === v ? " selected" : ""}>${label}</option>`,
          ).join("") +
          `</select></div>` +
          `<div><label>剧集范围</label><select name="drama_scope" data-scope="ms-${t.id}">` +
          `<option value="all"${t.drama_scope === "selected" ? "" : " selected"}>全部剧集</option>` +
          `<option value="selected"${t.drama_scope === "selected" ? " selected" : ""}>指定剧集</option>` +
          `</select></div>` +
          `<button class="btn sm" type="submit">保存模板</button>` +
          `<button class="btn sm" type="submit" name="action" value="delete">删除</button>` +
          `</div><div style="margin-top:8px;display:flex;gap:10px;align-items:center">` +
          `<span class="muted" style="font-size:12px">指定剧集</span>${dramaBoxes(t, `ms-${t.id}`)}</div></form>`,
      )
      .join("") || "";
  const createForm =
    `<form method="post" action="/plan-templates" class="card" style="border-style:dashed">` +
    `<h2>新建计划模板</h2>` +
    `<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end">` +
    `<div><label>模板名称</label><input name="name" placeholder="如 新号养号计划" style="width:200px" required></div>` +
    `<div><label>阶段</label><input name="stages" value="${e(DEFAULT_PLAN_STAGES)}" style="width:170px"></div>` +
    `<div><label>每日时段</label><span class="muted" style="font-size:12px;display:inline-block;padding:6px 0">系统按发布窗口自动排布</span></div>` +
    `<div><label>发布时区</label><select name="timezone">` +
    PUBLISH_TIMEZONES.map(
      ([v, label]) => `<option value="${v}"${v === "America/New_York" ? " selected" : ""}>${label}</option>`,
    ).join("") +
    `</select></div>` +
    `<div><label>剧集范围</label><select name="drama_scope" data-scope="ms-new"><option value="all">全部剧集</option>` +
    `<option value="selected">指定剧集</option></select></div>` +
    `<button class="btn sm" type="submit">创建模板</button>` +
    `</div><div style="margin-top:8px;display:flex;gap:10px;align-items:center">` +
    `<span class="muted" style="font-size:12px">指定剧集</span>${dramaBoxes({ drama_ids: "[]" }, "ms-new")}</div></form>`;

  const accounts = await db
    .prepare(
      "SELECT a.id, a.name, a.machine, a.created_at, ap.status AS plan_status, ap.start_date," +
        " ap.template_id, ap.last_generated, COALESCE(NULLIF(t.stages,''),ap.stages) AS stages," +
        " t.timezone AS template_tz," +
        " (SELECT MIN(pl.scheduled_at) FROM plans pl WHERE pl.account_id=a.id" +
        "   AND pl.note LIKE '自动计划%' AND datetime(pl.scheduled_at)>datetime(?)) AS next_auto_at" +
        " FROM accounts a LEFT JOIN account_plans ap ON ap.account_id=a.id AND ap.user_id=a.user_id" +
        " LEFT JOIN plan_templates t ON t.id=ap.template_id" +
        " WHERE a.user_id=? AND a.status='active' AND a.platform='facebook'" +
        " ORDER BY a.id",
    )
    .bind(nowTs(), user.id)
    .all<{
      id: number;
      name: string;
      machine: string;
      created_at: string;
      plan_status: string | null;
      start_date: string | null;
      template_id: number | null;
      last_generated: string | null;
      stages: string | null;
      template_tz: string | null;
      next_auto_at: string | null;
    }>();
  const published = await db
    .prepare(
      "SELECT account_id, COUNT(*) AS c FROM posts WHERE user_id=? AND status='published'" +
        " AND substr(published_at,1,10)=? GROUP BY account_id",
    )
    .bind(user.id, today)
    .all<{ account_id: number; c: number }>();
  const publishedMap = new Map(published.results.map((r) => [r.account_id, r.c]));
  const gapMap = new Map(
    (await computeMaterialGaps(db, env.ASSETS, user.id)).map((g) => [g.account_id, g]),
  );

  const tzNames = new Map(PUBLISH_TIMEZONES);
  const rows =
    accounts.results
      .map((a) => {
        const start = (a.start_date || a.created_at.slice(0, 10)).slice(0, 10);
        const active = (a.plan_status || "active") === "active";
        const tpl = a.template_id ? templateIds.get(a.template_id) : undefined;
        const stages = tpl?.stages || a.stages || DEFAULT_PLAN_STAGES;
        const target = Math.min(
          stageDaily(stages, planDayNo(start, today)),
          accountDailyLimitOn(policy, a.created_at, today),
        );
        const done = publishedMap.get(a.id) ?? 0;
        const gap = gapMap.get(a.id);
        const tz = a.template_tz || "Asia/Shanghai";
        const nextBj = a.next_auto_at || "";
        const nextMarket = nextBj ? beijingToMarketText(nextBj, tz) : "";
        const options = templates.results
          .map(
            (t) =>
              `<option value="${t.id}"${t.id === a.template_id ? " selected" : ""}>` +
              `${e(t.name)} · ${e(tzNames.get(t.timezone) || t.timezone)}</option>`,
          )
          .join("");
        return (
          `<tr id="acc${a.id}"><td>${e(a.name)}<div class="muted" style="font-size:12px">${e(a.machine || "未绑定机器")}</div></td>` +
          `<td>${active ? '<span class="dot on"></span>启用' : '<span class="dot off"></span>暂停'}</td>` +
          `<td><form method="post" action="/account-plans" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">` +
          `<input type="hidden" name="account_id" value="${a.id}">` +
          `<select name="template_id" style="min-width:180px">${options}</select>` +
          `<input name="start_date" type="date" value="${e(start)}" style="width:140px">` +
          `<button class="btn sm" type="submit" name="action" value="save">应用</button>` +
          `<button class="btn sm" type="submit" name="action" value="${active ? "pause" : "resume"}">${active ? "暂停" : "恢复"}</button>` +
          `<button class="btn sm" type="submit" name="action" value="generate">生成明日</button>` +
          `</form></td>` +
          `<td class="mono">${done}/${Math.max(0, target)}<div class="muted" style="font-size:11px">第 ${planDayNo(start, today)} 天</div></td>` +
          `<td class="mono">${nextBj ? `${e(nextMarket)}<div class="muted" style="font-size:11px">北京 ${e(nextBj.replace("T", " ").slice(5, 16))}</div>` : "待生成"}</td>` +
          `<td class="mono"${gap && gap.remaining < gap.need ? ' style="color:var(--red)"' : ""}>` +
          `${gap ? `${gap.remaining}/${gap.need}` : "-"}` +
          `${gap && gap.remaining < gap.need ? '<div class="muted" style="font-size:11px;color:var(--red)">需补素材</div>' : ""}</td></tr>`
        );
      })
      .join("") ||
    '<tr><td colspan="6" class="muted">还没有客户端上报的公共主页，请在发布程序登录 FB 并点「同步账号并绑定本机」。</td></tr>';

  const body = `
<h1>账号运营计划</h1>
<div class="sub">多套计划模板按阶段自动排期；每个账号选择一套，剧集可限定全部或指定几部</div>
${note ? `<div class="card" style="border-color:var(--gold)">${e(note)}</div>` : ""}
<div class="card">
  <h2>计划模板</h2>
  <div class="muted" style="font-size:12px;margin-bottom:8px">
    阶段格式 <span class="mono">3:1,6:2,12:3,0:9</span>（第 1–3 天每天 1 条、4–6 天 2 条、7–12 天 3 条、之后每天 9 条）；
    每日时段由系统按发布策略窗口与当日条数自动排布，无需填写。勾选指定剧集后才按所选范围追更。
  </div>
  ${templateForms}
  ${createForm}
</div>
<div class="card">
  <h2>账号计划</h2>
  <div style="overflow-x:auto">
  <table><thead><tr><th>账号</th><th>状态</th><th>计划模板 / 开始日期</th><th>今日完成/目标</th><th>下一条自动任务</th><th>素材（剩余/7天需求）</th></tr></thead>
  <tbody>${rows}</tbody></table>
  </div>
</div>
<div class="card">
  <h2>规则说明</h2>
  <ul class="muted" style="font-size:13px;line-height:1.8">
    <li>每日条数 = min(阶段条数, 策略每日上限, 新号限额, 主页年龄阶梯)；年龄阶梯：创建当天只养号 0 条、第 2–3 天每天 1 条、第 4–6 天每天 2 条、第 7–12 天每天 3 条、第 13 天起进入成熟期按模板与策略放量（默认每天 9 条）；新号天数与上限在「设置 → 发布策略」。时段由系统按发布策略窗口与当日条数自动生成，同机/同源主页自动错峰 30–60 分钟。</li>
    <li>时段按模板选择的「发布时区」解释，任务列表同时显示市场时间与北京时间；策略时段也按该时区生效。</li>
    <li>排剧不固定按素材库顺序：优先选择全平台没有主页排过/发过的素材（使用次数最少的先排），同一部剧内按集号升序；使用次数相同时按「日期 + 主页账号」打散，让不同主页内容错开、避免一致聚集。该账号已排过/发过的集自动跳过。</li>
    <li>模板选「指定剧集」时只在勾选的剧内追更；切换模板会清掉尚未发布的自动任务并立即重排。</li>
    <li>账号在策略中被暂停时，计划仍会排期但不下发；失败任务保持待重试。</li>
    <li>人工在「发布队列」建的计划优先占用当日名额，自动计划会自动扣减，避免超发。</li>
    <li>「素材」列显示剩余可追更条数 / 未来 7 天计划需求；标红表示素材不足，需要及时补剧或调整模板。</li>
  </ul>
</div>
<script>
(function(){
  function sync(ms){
    var n=ms.querySelectorAll('input[type=checkbox]:checked').length;
    var s=ms.querySelector('[data-ms-summary]');
    if(s) s.textContent=n?('已选 '+n+' 部剧'):'选择剧集';
  }
  document.querySelectorAll('[data-ms]').forEach(function(ms){
    sync(ms);
    ms.addEventListener('change',function(){sync(ms);});
    ms.addEventListener('toggle',function(){sync(ms);});
    document.addEventListener('click',function(ev){ if(ms.open && !ms.contains(ev.target)) ms.open=false; });
  });
  document.querySelectorAll('select[data-scope]').forEach(function(sel){
    var target=document.getElementById(sel.getAttribute('data-scope'));
    function toggle(){ if(target) target.style.display=sel.value==='selected'?'':'none'; }
    sel.addEventListener('change',toggle); toggle();
  });
})();
</script>`;
  return page("账号运营计划", "/account-plans", body, user);
}

// ---------------------------------------------------------------- 运行日志
interface LogRequestRow {
  id: number;
  user_id: number;
  machine: string;
  role: string;
  hours: number;
  keyword: string;
  version: string;
  status: string;
  parts: number;
  lines: number;
  requested_at: string;
  uploaded_at: string;
  analyzed_at: string;
  expires_at: string;
  created_at: string;
}

interface LogLine {
  ts: string;
  level: string;
  msg: string;
}

const LOG_REQUEST_STATUS: Record<string, string> = {
  pending: "等待客户端上传",
  uploading: "上传中",
  uploaded: "已上传，待分析",
  analyzed: "已分析并清理",
  expired: "已过期并清理",
};

/** 删除 R2 指定前缀下的所有临时日志分片。 */
async function deleteR2Prefix(bucket: R2Bucket, prefix: string): Promise<number> {
  let removed = 0;
  let cursor: string | undefined;
  for (;;) {
    const listed = await bucket.list({ prefix, cursor, limit: 1000 });
    const keys = listed.objects.map((o) => o.key);
    if (keys.length) {
      await bucket.delete(keys);
      removed += keys.length;
    }
    if (!listed.truncated) break;
    cursor = listed.cursor;
  }
  return removed;
}

/** 读取本次请求上传到 R2 的临时日志分片并立即删除，返回解析后的日志行。 */
async function takeTempLogLines(env: Env, userId: number, requestId: number): Promise<LogLine[]> {
  const bucket = env.ASSETS;
  const prefix = `logs-tmp/u${userId}/${requestId}/`;
  const keys: string[] = [];
  let cursor: string | undefined;
  for (;;) {
    const listed = await bucket.list({ prefix, cursor, limit: 1000 });
    for (const obj of listed.objects) keys.push(obj.key);
    if (!listed.truncated) break;
    cursor = listed.cursor;
  }
  if (!keys.length) return [];
  keys.sort();
  const lines: LogLine[] = [];
  for (const key of keys) {
    const obj = await bucket.get(key);
    if (!obj) continue;
    const text = await obj.text();
    for (const raw of text.split("\n")) {
      const trimmed = raw.trim();
      if (!trimmed) continue;
      try {
        const parsed = JSON.parse(trimmed) as Record<string, unknown>;
        const msg = String(parsed.msg ?? "");
        if (!msg) continue;
        lines.push({
          ts: String(parsed.ts ?? ""),
          level: String(parsed.level ?? "info").slice(0, 16),
          msg,
        });
      } catch {
        // 跳过无法解析的坏行
      }
    }
  }
  // 分析所需内容已全部在内存中，立即清理 R2 临时文件
  for (let i = 0; i < keys.length; i += 500) {
    await bucket.delete(keys.slice(i, i + 500));
  }
  return lines;
}

/** 分析某次拉取请求的临时日志并立即清理 R2 分片（用完即删）。 */
async function renderLogAnalysis(env: Env, user: User, requestId: number): Promise<string> {
  const req = await env.DB.prepare("SELECT * FROM log_requests WHERE user_id=? AND id=?")
    .bind(user.id, requestId)
    .first<LogRequestRow>();
  if (!req) {
    return page(
      "日志分析",
      "/logs",
      `<div class="card"><h1>日志分析</h1><p class="muted">请求 #${requestId} 不存在。</p>` +
        '<a class="btn" href="/logs">返回运行日志</a></div>',
      user,
    );
  }
  if (req.status === "pending" || req.status === "uploading") {
    return page(
      "日志分析",
      "/logs",
      `<div class="card"><h1>日志分析</h1><p class="muted">请求 #${req.id} 尚未上传完成` +
        `（客户端每 5 分钟上报状态时会收到拉取请求并开始上传）。</p>` +
        '<a class="btn" href="/logs">返回刷新</a></div>',
      user,
    );
  }
  if (req.status !== "uploaded") {
    return page(
      "日志分析",
      "/logs",
      `<div class="card"><h1>日志分析</h1><p class="muted">请求 #${req.id} 的临时日志已清理或已过期，` +
        "如需再次查看请重新发起拉取请求。</p>" +
        '<a class="btn" href="/logs">返回运行日志</a></div>',
      user,
    );
  }
  const lines = await takeTempLogLines(env, user.id, req.id);
  const analyzedAt = nowTs();
  await env.DB.prepare(
    "UPDATE log_requests SET status='analyzed', analyzed_at=?, lines=? WHERE user_id=? AND id=?",
  )
    .bind(analyzedAt, lines.length, user.id, req.id)
    .run();
  if (!lines.length) {
    return page(
      "日志分析",
      "/logs",
      `<div class="card"><h1>日志分析</h1><p class="muted">请求 #${req.id} 没有读到临时日志片段` +
        "（可能已过期或客户端所选时段无日志），临时目录已清理。</p>" +
        '<a class="btn" href="/logs">返回运行日志</a></div>',
      user,
    );
  }
  const byLevel: Record<string, number> = {};
  const repeat = new Map<string, { sample: string; count: number }>();
  for (const line of lines) {
    byLevel[line.level] = (byLevel[line.level] || 0) + 1;
    const key = line.msg.replace(/\d+/g, "#").slice(0, 100);
    const cur = repeat.get(key);
    if (cur) cur.count += 1;
    else repeat.set(key, { sample: line.msg.slice(0, 160), count: 1 });
  }
  const topRepeats = [...repeat.values()].sort((a, b) => b.count - a.count).slice(0, 12);
  const keyword = (req.keyword || "").trim();
  const kw = keyword.toLowerCase();
  const matched = kw
    ? lines.filter((l) => l.msg.toLowerCase().includes(kw) || l.ts.toLowerCase().includes(kw))
    : lines;
  const shown = matched.slice(-300).reverse();
  const levelText =
    Object.entries(byLevel)
      .map(([k, v]) => `${k} ${v}`)
      .join(" · ") || "—";
  const repeatRows =
    topRepeats
      .map(
        (r) =>
          `<tr><td>${r.count}</td><td class="mono" style="white-space:pre-wrap;max-width:760px">${e(r.sample)}</td></tr>`,
      )
      .join("") || '<tr><td colspan="2" class="muted">—</td></tr>';
  const lineRows =
    shown
      .map(
        (l) =>
          `<tr><td class="mono">${e(l.ts)}</td><td>${e(l.level)}</td>` +
          `<td class="mono" style="white-space:pre-wrap;max-width:760px">${e(l.msg)}</td></tr>`,
      )
      .join("") || '<tr><td colspan="3" class="muted">没有符合条件的日志。</td></tr>';
  const body = `
<h1>日志分析 · 请求 #${req.id}</h1>
<div class="sub">
  机器 <b class="mono">${e(req.machine)}</b> · 程序 ${e(req.role || "全部")} · 最近 ${e(String(req.hours))} 小时` +
    ` · 版本 ${e(req.version || "—")} · 分析时间 ${e(analyzedAt)}<br>
  <b>临时日志已从 R2 立即删除</b>，服务端数据库不保存日志正文；如需再次查看请重新发起拉取。
</div>
<div class="card">
  <div class="formrow">
    <div><label>总行数</label><div style="font-size:22px;font-weight:600">${lines.length}</div></div>
    <div><label>各级别数量</label><div>${e(levelText)}</div></div>
    <div><label>关键词筛选</label><div>${keyword ? `「${e(keyword)}」命中 ${matched.length} 条` : "未设置"}</div></div>
  </div>
  <div class="actions"><a class="btn" href="/logs">返回运行日志</a></div>
</div>
<div class="card nopad">
  <div style="padding:10px 12px" class="muted">重复最多的日志（数字归一后聚合，Top 12）</div>
  <table><thead><tr><th style="width:80px">次数</th><th>样例内容</th></tr></thead><tbody>${repeatRows}</tbody></table>
</div>
<div class="card nopad">
  <div style="padding:10px 12px" class="muted">日志明细（按时间倒序展示最近 ${shown.length} 条${matched.length > shown.length ? "，共 " + matched.length + " 条" : ""}）</div>
  <table><thead><tr><th style="width:170px">时间</th><th style="width:70px">级别</th><th>内容</th></tr></thead>
  <tbody>${lineRows}</tbody></table>
</div>
`;
  return page("日志分析", "/logs", body, user);
}

export async function viewLogs(
  env: Env,
  user: User,
  params: URLSearchParams,
): Promise<string> {
  const msg = (params.get("msg") ?? "").trim();
  const now = nowTs();
  // 超时无人处理：清理 R2 临时分片并标记过期
  const stale = await env.DB.prepare(
    "SELECT id FROM log_requests WHERE user_id=? AND status IN ('pending','uploading','uploaded')" +
      " AND expires_at<>'' AND expires_at<?",
  )
    .bind(user.id, now)
    .all<{ id: number }>();
  for (const row of stale.results) {
    await deleteR2Prefix(env.ASSETS, `logs-tmp/u${user.id}/${row.id}/`);
    await env.DB.prepare("UPDATE log_requests SET status='expired' WHERE user_id=? AND id=?")
      .bind(user.id, row.id)
      .run();
  }
  // 已结束请求的元数据保留 7 天
  const oldCutoff = new Date(Date.now() + 8 * 3600_000 - 7 * 86400_000)
    .toISOString()
    .slice(0, 19)
    .replace("T", " ");
  await env.DB.prepare(
    "DELETE FROM log_requests WHERE user_id=? AND status IN ('analyzed','expired') AND requested_at<?",
  )
    .bind(user.id, oldCutoff)
    .run();

  const requestId = Math.max(0, Math.floor(Number(params.get("request") ?? 0) || 0));
  if (requestId) return renderLogAnalysis(env, user, requestId);

  const machines = await env.DB.prepare("SELECT machine FROM clients WHERE user_id=? ORDER BY machine")
    .bind(user.id)
    .all<{ machine: string }>();
  const requests = await env.DB.prepare(
    "SELECT * FROM log_requests WHERE user_id=? ORDER BY id DESC LIMIT 20",
  )
    .bind(user.id)
    .all<LogRequestRow>();
  const machineOptions = machines.results
    .map((m) => `<option value="${e(m.machine)}">${e(m.machine)}</option>`)
    .join("");
  const machineField = machineOptions
    ? `<select name="machine" required>${machineOptions}</select>`
    : '<input name="machine" required placeholder="当前没有在线机器记录，请填写机器名">';
  const trs =
    requests.results
      .map((r) => {
        const st = LOG_REQUEST_STATUS[r.status] ?? r.status;
        const action =
          r.status === "uploaded"
            ? `<a class="btn primary sm" href="/logs?request=${r.id}">分析并清理</a>`
            : r.status === "analyzed"
              ? `<span class="muted">已清理 ${e(r.analyzed_at)}</span>`
              : r.status === "expired"
                ? '<span class="muted">—</span>'
                : '<span class="muted">等待客户端下次上报</span>';
        return (
          `<tr><td>#${r.id}</td><td class="mono">${e(r.machine)}</td><td>${e(r.role || "全部")}</td>` +
          `<td>最近 ${e(String(r.hours))} 小时${r.keyword ? ` · 关键词「${e(r.keyword)}」` : ""}</td>` +
          `<td>${e(st)}</td><td class="mono">${e(r.requested_at)}</td>` +
          `<td class="mono">${e(r.uploaded_at || "—")}</td><td>${r.lines || 0}</td><td>${action}</td></tr>`
        );
      })
      .join("") || '<tr><td colspan="9" class="muted">还没有拉取请求。</td></tr>';

  const body = `
<h1>运行日志</h1>
<div class="sub">客户端日志全量保存在客户端本机 SQLite 数据库，平时不上传；服务端数据库不存储日志正文。
需要排查时在这里发起拉取，客户端下次状态上报（约 5 分钟内）会按所选时段上传到 R2 临时目录，点「分析并清理」后立即删除临时文件。</div>
${msg ? `<div class="card"><b>${e(msg)}</b></div>` : ""}
<div class="card">
  <form method="post" action="/logs">
    <input type="hidden" name="action" value="request">
    <div class="formrow">
      <div><label>机器</label>${machineField}</div>
      <div><label>程序</label><select name="role">
        <option value="publish">发布程序</option>
        <option value="pull">选剧程序</option>
      </select></div>
      <div><label>拉取最近（小时）</label><input name="hours" type="number" min="1" max="168" value="24"></div>
      <div><label>分析关键词（可选）</label><input name="keyword" placeholder="留空查看全部统计"></div>
    </div>
    <div class="actions"><button class="btn primary" type="submit">请求客户端上传日志</button></div>
  </form>
</div>
<div class="card nopad">
  <table><thead><tr><th>请求</th><th>机器</th><th>程序</th><th>范围</th><th>状态</th>
    <th>请求时间</th><th>上传时间</th><th>行数</th><th>操作</th></tr></thead>
  <tbody>${trs}</tbody></table>
</div>
`;
  return page("运行日志", "/logs", body, user);
}

// ---------------------------------------------------------------- 操作审计
export async function viewAudit(
  env: Env,
  user: User,
  params: URLSearchParams,
): Promise<string> {
  const q = (params.get("q") ?? "").trim();
  const where: string[] = [];
  const binds: unknown[] = [];
  let scopeDesc = "记录策略修改、计划模板增删改、账号计划暂停/恢复、手动发布、机器凭证管理等关键操作，最多展示最近 300 条。";
  let title = "操作审计";
  if (user.role === "admin") {
    scopeDesc = "管理员视图：显示全部租户与全部操作人的审计记录（含财务收款确认/拒绝、用户管理、环境迁移等），最多展示最近 300 条。";
  } else if (user.role === "finance") {
    title = "财务审计";
    where.push(
      "(action LIKE 'finance_%' OR action LIKE 'subscription_%' OR action IN ('agent_grant','agent_authorize','cloud_pc_add','cloud_pc_delete'))",
    );
    scopeDesc = "财务视图：显示全部财务相关操作审计记录（收款确认、拒绝、订单、授权与云电脑登记），最多展示最近 300 条。";
  } else {
    where.push("user_id=?");
    binds.push(user.id);
  }
  if (q) {
    where.push("(action LIKE ? OR target LIKE ? OR detail LIKE ? OR actor LIKE ?)");
    binds.push(`%${q}%`, `%${q}%`, `%${q}%`, `%${q}%`);
  }
  const clause = where.length ? `WHERE ${where.join(" AND ")}` : "";
  const rows = await env.DB.prepare(
    `SELECT actor,action,target,detail,ip,created_at FROM audit_logs ${clause}` +
      " ORDER BY id DESC LIMIT 300",
  )
    .bind(...binds)
    .all<{
      actor: string;
      action: string;
      target: string;
      detail: string;
      ip: string;
      created_at: string;
    }>();

  const trs =
    rows.results
      .map(
        (r) =>
          `<tr><td class="mono">${e(fmtOrDash(r.created_at.replace("T", " ").slice(0, 19)))}</td>` +
          `<td>${e(r.actor || "-")}</td><td><strong>${e(r.action)}</strong></td>` +
          `<td class="mono">${e(r.target || "-")}</td>` +
          `<td class="muted" style="max-width:420px">${e(r.detail || "-")}</td>` +
          `<td class="mono">${e(r.ip || "-")}</td></tr>`,
      )
      .join("") || '<tr><td colspan="6" class="muted">还没有审计记录。</td></tr>';

  const backHref = user.role === "finance" ? "/admin/subscriptions" : user.role === "admin" ? "/admin/data" : "/settings";
  const backLabel = user.role === "finance" ? "返回订阅订单" : user.role === "admin" ? "返回全部数据" : "返回设置";
  const body = `
<h1>${e(title)} <a class="btn sm" href="${backHref}" style="margin-left:8px;vertical-align:middle">${backLabel}</a></h1>
<div class="sub">${e(scopeDesc)}</div>
<div class="card">
  <form method="get" action="/audit">
    <div class="formrow">
      <div style="grid-column:1/4"><label>关键词</label><input name="q" value="${e(q)}" placeholder="动作 / 订单号 / 操作人 / 详情"></div>
    </div>
    <div class="actions"><button class="btn primary" type="submit">查询</button>
      <a class="btn" href="/audit">重置</a></div>
  </form>
</div>
<div class="card nopad">
  <table><thead><tr><th>时间</th><th>操作人</th><th>动作</th><th>对象</th><th>详情</th><th>IP</th></tr></thead>
  <tbody>${trs}</tbody></table>
</div>`;
  return page(title, "/audit", body, user);
}

// ---------------------------------------------------------------- 管理员全部数据
export async function viewAdminData(
  env: Env,
  me: User,
  params: URLSearchParams,
): Promise<string> {
  const db = env.DB;
  const tRaw = Number(params.get("tenant") && params.get("tenant") !== "all" ? params.get("tenant") : 0);
  const tenantId = Number.isFinite(tRaw) && tRaw > 0 ? Math.floor(tRaw) : 0;
  const tenantBinds = (): Array<string | number> => (tenantId ? [tenantId] : []);
  const cutoff = new Date(Date.now() - 10 * 60000).toISOString();

  const summary =
    (await db
      .prepare(
        "SELECT" +
          " (SELECT COUNT(*) FROM users) AS users," +
          " (SELECT COUNT(*) FROM users WHERE status='active') AS active_users," +
          " (SELECT COUNT(*) FROM accounts) AS accounts," +
          " (SELECT COUNT(*) FROM accounts WHERE status='active') AS active_accounts," +
          " (SELECT COUNT(*) FROM episodes) AS episodes," +
          " (SELECT COUNT(*) FROM episodes WHERE status='active') AS active_episodes," +
          " (SELECT COUNT(*) FROM clients) AS clients," +
          " (SELECT COUNT(*) FROM client_status WHERE updated_at>=?) AS clients_online," +
          " (SELECT COUNT(*) FROM posts WHERE status='published') AS published_posts," +
          " (SELECT COUNT(*) FROM posts WHERE status IN ('draft','processing')) AS pending_posts," +
          " (SELECT COUNT(*) FROM subscription_orders WHERE status='pending') AS pending_orders," +
          " (SELECT COALESCE(SUM(total_amount),0) FROM subscription_orders WHERE status='active') AS active_amount",
      )
      .bind(cutoff)
      .first<Record<string, number | null>>()) ?? {};
  const n = (key: string): number => Number(summary[key] ?? 0);

  const tenants = await db
    .prepare("SELECT id,email,name,role,status FROM users ORDER BY id")
    .all<{ id: number; email: string; name: string; role: string; status: string }>();

  const userRows = await db
    .prepare(
      "SELECT u.id,u.email,u.name,u.role,u.status," +
        " (SELECT COUNT(*) FROM accounts a WHERE a.user_id=u.id) AS accounts," +
        " (SELECT COUNT(*) FROM episodes e WHERE e.user_id=u.id) AS episodes," +
        " (SELECT COUNT(*) FROM clients c WHERE c.user_id=u.id) AS clients," +
        " (SELECT COUNT(*) FROM posts p WHERE p.user_id=u.id AND p.status='published') AS published," +
        " (SELECT o.end_at FROM subscription_orders o WHERE o.user_id=u.id AND o.status='active'" +
        "   ORDER BY o.end_at DESC LIMIT 1) AS sub_end" +
        " FROM users u ORDER BY u.id",
    )
    .all<{
      id: number;
      email: string;
      name: string;
      role: string;
      status: string;
      accounts: number;
      episodes: number;
      clients: number;
      published: number;
      sub_end: string | null;
    }>();

  let accountsSql =
    "SELECT a.id,a.user_id,a.platform,a.name,a.handle,a.page_url,a.status,a.machine," +
    " a.assigned_machine,a.language,a.created_at,u.email AS user_email" +
    " FROM accounts a LEFT JOIN users u ON u.id=a.user_id";
  if (tenantId) accountsSql += " WHERE a.user_id=?";
  accountsSql += " ORDER BY a.id DESC LIMIT 300";
  const accounts = await db
    .prepare(accountsSql)
    .bind(...tenantBinds())
    .all<{
      id: number;
      user_id: number;
      platform: string;
      name: string;
      handle: string | null;
      page_url: string | null;
      status: string;
      machine: string | null;
      assigned_machine: string | null;
      language: string | null;
      created_at: string;
      user_email: string | null;
    }>();

  let episodesSql =
    "SELECT e.id,e.user_id,e.external_id,e.title,e.language,e.cover_file,e.status," +
    " COALESCE(e.lead_merged,0) AS lead_merged,e.created_at,u.email AS user_email" +
    " FROM episodes e LEFT JOIN users u ON u.id=e.user_id";
  if (tenantId) episodesSql += " WHERE e.user_id=?";
  episodesSql += " ORDER BY e.id DESC LIMIT 200";
  const episodes = await db
    .prepare(episodesSql)
    .bind(...tenantBinds())
    .all<{
      id: number;
      user_id: number;
      external_id: string | null;
      title: string;
      language: string | null;
      cover_file: string | null;
      status: string;
      lead_merged: number;
      created_at: string;
      user_email: string | null;
    }>();

  let clientsSql =
    "SELECT c.id,c.user_id,c.machine,c.last_ip,c.last_seen_at,c.pc_type,c.pc_info," +
    " cs.role AS client_role, cs.version AS version, cs.updated_at AS status_updated_at," +
    " u.email AS user_email" +
    " FROM clients c LEFT JOIN users u ON u.id=c.user_id" +
    " LEFT JOIN client_status cs ON cs.client_id=c.id";
  if (tenantId) clientsSql += " WHERE c.user_id=?";
  clientsSql += " ORDER BY c.last_seen_at DESC LIMIT 200";
  const clients = await db
    .prepare(clientsSql)
    .bind(...tenantBinds())
    .all<{
      id: number;
      user_id: number;
      machine: string;
      last_ip: string;
      last_seen_at: string;
      pc_type: string | null;
      pc_info: string | null;
      client_role: string | null;
      version: string | null;
      status_updated_at: string | null;
      user_email: string | null;
    }>();

  let postsSql =
    "SELECT p.user_id,u.email AS user_email,COUNT(*) AS total," +
    " SUM(CASE WHEN p.status='published' THEN 1 ELSE 0 END) AS published," +
    " SUM(CASE WHEN p.status='draft' THEN 1 ELSE 0 END) AS draft," +
    " SUM(CASE WHEN p.status='processing' THEN 1 ELSE 0 END) AS processing," +
    " SUM(CASE WHEN p.status='failed' THEN 1 ELSE 0 END) AS failed" +
    " FROM posts p LEFT JOIN users u ON u.id=p.user_id";
  if (tenantId) postsSql += " WHERE p.user_id=?";
  postsSql += " GROUP BY p.user_id,u.email ORDER BY total DESC LIMIT 100";
  const postSummary = await db
    .prepare(postsSql)
    .bind(...tenantBinds())
    .all<{
      user_id: number;
      user_email: string | null;
      total: number;
      published: number;
      draft: number;
      processing: number;
      failed: number;
    }>();

  let ordersSql =
    "SELECT o.id,o.order_no,o.user_id,o.machines,o.cloud_pcs,o.months,o.total_amount," +
    " o.status,o.created_at,o.end_at,o.confirmed_by,u.email AS user_email" +
    " FROM subscription_orders o LEFT JOIN users u ON u.id=o.user_id";
  if (tenantId) ordersSql += " WHERE o.user_id=?";
  ordersSql += " ORDER BY o.id DESC LIMIT 100";
  const orders = await db
    .prepare(ordersSql)
    .bind(...tenantBinds())
    .all<{
      id: number;
      order_no: string;
      user_id: number;
      machines: number;
      cloud_pcs: number;
      months: number;
      total_amount: number;
      status: string;
      created_at: string;
      end_at: string;
      confirmed_by: number;
      user_email: string | null;
    }>();

  let auditSql =
    "SELECT actor,action,target,detail,ip,created_at FROM audit_logs";
  if (tenantId) auditSql += " WHERE user_id=?";
  auditSql += " ORDER BY id DESC LIMIT 50";
  const audits = await db
    .prepare(auditSql)
    .bind(...tenantBinds())
    .all<{
      actor: string;
      action: string;
      target: string;
      detail: string;
      ip: string;
      created_at: string;
    }>();

  const now = nowTs();
  const tenantOptions =
    '<option value="all">全部租户</option>' +
    tenants.results
      .map(
        (t) =>
          `<option value="${t.id}"${tenantId === t.id ? " selected" : ""}>#${t.id} ${e(t.email)}${t.role !== "user" ? `（${e(userRoleLabel(t.role))}）` : ""}</option>`,
      )
      .join("");

  const userTrs =
    userRows.results
      .map(
        (u) =>
          `<tr><td>${u.id}</td><td><strong>${e(u.name || "-")}</strong><div class="muted mono">${e(u.email)}</div></td>` +
          `<td>${e(userRoleLabel(u.role))}</td>` +
          `<td>${u.status === "active" ? '<span class="badge published">启用</span>' : '<span class="badge failed">停用</span>'}</td>` +
          `<td>${Number(u.accounts) || 0}</td><td>${Number(u.episodes) || 0}</td><td>${Number(u.clients) || 0}</td>` +
          `<td>${Number(u.published) || 0}</td><td class="mono">${e(u.sub_end ? u.sub_end.slice(0, 19) : "-")}</td></tr>`,
      )
      .join("") || '<tr><td colspan="9" class="muted">暂无用户。</td></tr>';

  const accountTrs =
    accounts.results
      .map(
        (a) =>
          `<tr><td class="mono">#${a.id}</td>` +
          `<td>${e(a.user_email || `#${a.user_id}`)}<div class="muted">uid ${a.user_id}</div></td>` +
          `<td>${e(a.platform === "facebook_profile" ? "个人主页" : "公共主页")}</td>` +
          `<td><strong>${e(a.name || "-")}</strong><div class="muted mono" style="font-size:11px">${e(a.page_url || "")}</div></td>` +
          `<td>${e(a.status || "-")}</td>` +
          `<td class="mono">${e((a.platform === "facebook_profile" ? a.assigned_machine || a.machine : a.machine) || "-")}</td>` +
          `<td>${e(a.language || "-")}</td><td class="mono">${e(fmtOrDash(a.created_at))}</td></tr>`,
      )
      .join("") || '<tr><td colspan="8" class="muted">暂无主页账号。</td></tr>';

  const episodeTrs =
    episodes.results
      .map(
        (ep) =>
          `<tr><td class="mono">#${ep.id}</td>` +
          `<td>${e(ep.user_email || `#${ep.user_id}`)}</td>` +
          `<td class="mono">${e(ep.external_id || "-")}</td>` +
          `<td><strong>${e(ep.title || "-")}</strong><div class="muted">${e(ep.language || "未分类")}</div></td>` +
          `<td>${ep.cover_file ? '<span class="badge published">有封面</span>' : '<span class="badge failed">缺封面</span>'}` +
          ` ${Number(ep.lead_merged) ? '<span class="badge published">首帧已合并</span>' : '<span class="badge planned">未合并</span>'}</td>` +
          `<td>${e(ep.status || "-")}</td><td class="mono">${e(fmtOrDash(ep.created_at))}</td></tr>`,
      )
      .join("") || '<tr><td colspan="7" class="muted">暂无剧集。</td></tr>';

  const clientTrs =
    clients.results
      .map(
        (c) =>
          `<tr><td class="mono">#${c.id}</td>` +
          `<td>${e(c.user_email || `#${c.user_id}`)}</td>` +
          `<td class="mono">${e(c.machine)}</td>` +
          `<td>${e(c.client_role || "-")} ${e(c.version || "")}</td>` +
          `<td>${e(pcTypeLabel(c.pc_type))}<div class="muted" style="font-size:11px">${e(c.pc_info || "-")}</div></td>` +
          `<td class="mono">${e(c.last_ip || "-")}</td>` +
          `<td class="mono">${e(fmtOrDash(c.last_seen_at))}</td></tr>`,
      )
      .join("") || '<tr><td colspan="7" class="muted">暂无客户端机器。</td></tr>';

  const postTrs =
    postSummary.results
      .map(
        (p) =>
          `<tr><td>${e(p.user_email || `#${p.user_id}`)}</td>` +
          `<td>${Number(p.total) || 0}</td><td>${Number(p.published) || 0}</td>` +
          `<td>${Number(p.draft) || 0}</td><td>${Number(p.processing) || 0}</td>` +
          `<td>${Number(p.failed) || 0}</td></tr>`,
      )
      .join("") || '<tr><td colspan="6" class="muted">暂无发布任务。</td></tr>';

  const orderTrs =
    orders.results
      .map(
        (o) =>
          `<tr><td class="mono">${e(o.order_no)}</td><td>${e(o.user_email || `#${o.user_id}`)}</td>` +
          `<td>${o.machines} 台 / ${o.cloud_pcs} 云电脑 / ${o.months} 月</td>` +
          `<td><strong>${moneyText(o.total_amount)}</strong></td>` +
          `<td>${orderStatusLabel(displayOrderStatus(o, now))}</td>` +
          `<td class="mono">${e(o.end_at ? o.end_at.slice(0, 10) : "-")}</td>` +
          `<td class="mono">${e(fmtOrDash(o.created_at))}</td></tr>`,
      )
      .join("") || '<tr><td colspan="7" class="muted">暂无订阅订单。</td></tr>';

  const auditTrs =
    audits.results
      .map(
        (r) =>
          `<tr><td class="mono">${e(fmtOrDash(r.created_at.replace("T", " ").slice(0, 19)))}</td>` +
          `<td>${e(r.actor || "-")}</td><td><strong>${e(r.action)}</strong></td>` +
          `<td class="mono">${e(r.target || "-")}</td><td class="muted">${e(r.detail || "-")}</td></tr>`,
      )
      .join("") || '<tr><td colspan="5" class="muted">暂无审计记录。</td></tr>';

  const scopeLabel = tenantId ? `租户 #${tenantId}` : "全部租户";
  const body = `
<h1>全部数据</h1>
<div class="sub">管理员全局视图：查看所有租户的用户、主页、剧集、客户端机器、发布任务、订阅订单与审计日志。当前范围：<b>${e(scopeLabel)}</b>。本页为只读聚览，具体操作请进入对应的管理页面。</div>
<div class="card">
  <form method="get" action="/admin/data">
    <div class="formrow">
      <div><label>租户范围</label><select name="tenant">${tenantOptions}</select></div>
    </div>
    <div class="actions"><button class="btn primary" type="submit">筛选</button>
      <a class="btn" href="/admin/data">查看全部</a>
      <a class="btn" href="/admin/users">用户管理</a>
      <a class="btn" href="/admin/subscriptions">订阅订单</a>
      <a class="btn" href="/audit">操作审计</a></div>
  </form>
</div>
<div class="kpis">
  <div class="kpi"><div class="label">用户</div><div class="val">${n("users")}</div><div class="hint">启用 ${n("active_users")} 个</div></div>
  <div class="kpi gold"><div class="label">主页账号</div><div class="val">${n("active_accounts")}</div><div class="hint">共 ${n("accounts")} 个</div></div>
  <div class="kpi green"><div class="label">剧集</div><div class="val">${n("active_episodes")}</div><div class="hint">共 ${n("episodes")} 部</div></div>
  <div class="kpi"><div class="label">客户端机器</div><div class="val">${n("clients_online")}</div><div class="hint">10 分钟内在线 / 共 ${n("clients")} 台</div></div>
  <div class="kpi"><div class="label">已发布帖子</div><div class="val">${n("published_posts")}</div><div class="hint">待发/进行中 ${n("pending_posts")} 条</div></div>
  <div class="kpi gold"><div class="label">待确认订单</div><div class="val">${n("pending_orders")}</div><div class="hint"><a href="/admin/subscriptions" style="color:var(--gold)">去处理 →</a></div></div>
  <div class="kpi green"><div class="label">生效订阅金额</div><div class="val">${e(moneyText(n("active_amount")))}</div><div class="hint">已确认收款订单合计</div></div>
  <div class="kpi"><div class="label">审计记录</div><div class="val">${audits.results.length}</div><div class="hint"><a href="/audit" style="color:var(--gold)">查看全部 →</a></div></div>
</div>
<div class="card nopad">
  <h2 style="padding:12px 12px 0">租户汇总</h2>
  <table><thead><tr><th>ID</th><th>用户</th><th>角色</th><th>状态</th><th>主页</th><th>剧集</th><th>机器</th><th>已发布</th><th>订阅到期</th></tr></thead>
  <tbody>${userTrs}</tbody></table>
</div>
<div class="card nopad">
  <h2 style="padding:12px 12px 0">全部主页账号（最多 300 条）</h2>
  <table><thead><tr><th>ID</th><th>归属用户</th><th>平台</th><th>名称 / 链接</th><th>状态</th><th>机器</th><th>语言</th><th>创建时间</th></tr></thead>
  <tbody>${accountTrs}</tbody></table>
</div>
<div class="card nopad">
  <h2 style="padding:12px 12px 0">全部剧集（最多 200 条）</h2>
  <table><thead><tr><th>ID</th><th>归属用户</th><th>外部 ID</th><th>标题 / 语言</th><th>素材状态</th><th>状态</th><th>创建时间</th></tr></thead>
  <tbody>${episodeTrs}</tbody></table>
</div>
<div class="card nopad">
  <h2 style="padding:12px 12px 0">全部客户端机器（最多 200 台）</h2>
  <table><thead><tr><th>ID</th><th>归属用户</th><th>机器名</th><th>程序 / 版本</th><th>电脑类型 / 配置</th><th>最近 IP</th><th>最近在线</th></tr></thead>
  <tbody>${clientTrs}</tbody></table>
</div>
<div class="card nopad">
  <h2 style="padding:12px 12px 0">发布任务汇总</h2>
  <table><thead><tr><th>归属用户</th><th>总任务</th><th>已发布</th><th>待发布</th><th>进行中</th><th>失败</th></tr></thead>
  <tbody>${postTrs}</tbody></table>
</div>
<div class="card nopad">
  <h2 style="padding:12px 12px 0">全部订阅订单（最近 100 条）</h2>
  <table><thead><tr><th>订单号</th><th>客户</th><th>授权内容</th><th>金额</th><th>状态</th><th>到期</th><th>创建时间</th></tr></thead>
  <tbody>${orderTrs}</tbody></table>
</div>
<div class="card nopad">
  <h2 style="padding:12px 12px 0">最近审计日志（最近 50 条）</h2>
  <table><thead><tr><th>时间</th><th>操作人</th><th>动作</th><th>对象</th><th>详情</th></tr></thead>
  <tbody>${auditTrs}</tbody></table>
</div>`;
  return page("全部数据", "/admin/data", body, me);
}
