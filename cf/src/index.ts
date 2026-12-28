/** 王牌智媒海外短剧分发 MVP · Cloudflare Workers + D1 + R2 */
import { Hono } from "hono";
import type { Context } from "hono";
import {
  Account,
  AccountPlan,
  Episode,
  Link,
  Plan,
  PUBLISH_TIMEZONES,
  accountDailyLimit,
  accountDailyLimitOn,
  allowSharedEpisodes,
  assetFolder,
  canUserPublishEpisode,
  canUserPublishEpisodeId,
  episodeScopeSql,
  parseBeijingTsMs,
  recordEpisodeUpload,
  staggerGapBetweenAccounts,
  beijingToMarketDate,
  beijingToMarketText,
  tzDateStr,
  planDayNo,
  stageDaily,
  computeAutoSelectPlan,
  computeStats,
  detectLanguage,
  episodeAssetPrefix,
  episodeCopyTemplate,
  episodeVideoFiles,
  getUserDramaLink,
  maybeRecycleStaleEpisodes,
  sanitizePromoCopy,
  syncUserDramaLinkTargets,
  upsertUserDramaLink,
  ensureAccountPlans,
  ensureLink,
  generatePlanPosts,
  generatePost,
  getPublishPolicy,
  inPolicyWindowAt,
  generateTodayPosts,
  markPlanPublished,
  markPostPublished,
  maybeSyncPolicySchedule,
  normalizeLanguage,
  nowTs,
  pcTypeLabel,
  publishPost,
  publishPlan,
  purgeInactiveAccountPendingTasks,
  reschedulePendingPlans,
  syncPolicySchedule,
  todayStr,
} from "./data";
import {
  ClientCred,
  User,
  clearHumanClearance,
  clearSessionCookie,
  cookieUser,
  createSession,
  ensureBootstrapUser,
  grantHumanClearance,
  hasHumanClearance,
  hashPassword,
  randomInviteCode,
  randomToken,
  setSessionCookie,
  tokenIdentity,
  verifyPassword,
} from "./auth";
import { generateAiPlans } from "./planner";
import {
  BrowserEnv,
  acquireEnvLease,
  bindBrowserEnv,
  ensureBrowserEnv,
  envPlatformOf,
  envPublic,
  forceReleaseEnvLease,
  heartbeatEnvLease,
  releaseEnvLease,
  retireAccountEnvs,
} from "./envs";
import { fnv1a, isSuspiciousHitlistPayload, normalizeHitRows } from "./hitlist";
import { decryptCred, encryptCred } from "./creds";
import {
  fileToAccountRows,
  importFbAccounts,
  parseAccountRows,
  textToAccountRows,
} from "./fbprovision";
import {
  MAX_MACHINE_PAGES,
  MAX_MACHINE_PROFILES,
  activePagesOfProfile,
  assignPendingProfiles,
  bindMachineIntakeAccount,
  checkMachineCapacity,
  claimMachineIntakeSlot,
  getPublishMachineCapacity,
  listPublishMachines,
  pickBestMachine,
} from "./machine_limits";
import {
  PageJob,
  cancelPageJob,
  createPageJob,
  ensurePageJobs,
  generatePageIdentity,
  isPlaceholderPageName,
  pageLocaleFor,
  plusMinutes,
  requeuePageJob,
  retryPageJob,
  settlePageCreated,
  takePageJobs,
} from "./pagejobs";
import {
  Env,
  e,
  packageText,
  page,
  scanAssets,
  viewAccounts,
  viewAccountCredentials,
  viewAccountPlans,
  viewImportAccounts,
  viewAdminData,
  viewAudit,
  viewDashboard,
  viewDownload,
  viewEnvs,
  viewEpisodeDetail,
  viewEpisodes,
  viewHitlist,
  AgentCustomer,
  CloudPcWithUser,
  GrantWithAgent,
  OrderWithUser,
  viewAdminAgents,
  viewAdminCloudPcs,
  viewAdminSubscriptions,
  viewAgentPortal,
  viewCloudPcs,
  viewLogin,
  viewLogs,
  viewNewEpisode,
  viewVerify,
  viewManual,
  viewPageJobs,
  viewQueue,
  viewRecycleBin,
  viewRegister,
  viewSettings,
  viewSubscription,
  viewUsers,
} from "./views";
import {
  AgentGrantRow,
  CloudComputerRow,
  SubscriptionOrderRow,
  effectiveSubscription,
  makeOrderNo,
  quoteOrder,
  tsPlusMonths,
} from "./subscriptions";

const app = new Hono<{ Bindings: Env; Variables: { user: User; client?: ClientCred } }>();

type Ctx = Context<{ Bindings: Env; Variables: { user: User; client?: ClientCred } }>;

/** 调用方来源 IP（Cloudflare 边缘提供）。 */
const requestIp = (c: Ctx): string =>
  (c.req.header("cf-connecting-ip") ?? "").trim() ||
  (c.req.header("x-forwarded-for") ?? "").split(",")[0].trim();

/** 刷新机器凭证的最近活跃时间与 IP。同一机器 300 秒内只写一次，避免高频轮询放大 D1 写入。 */
async function touchClient(c: Ctx, client: ClientCred): Promise<void> {
  const last = Date.parse(client.last_seen_at ?? "");
  if (Number.isFinite(last) && Date.now() - last < 300_000) return;
  await c.env.DB.prepare("UPDATE clients SET last_ip=?, last_seen_at=? WHERE id=?")
    .bind(requestIp(c), new Date().toISOString(), client.id)
    .run();
}

const clampInt = (v: unknown): number => {
  const n = Number(v);
  return Number.isFinite(n) ? Math.max(0, Math.min(Math.floor(n), 1_000_000)) : 0;
};
const clipText = (v: unknown, max: number): string => String(v ?? "").trim().slice(0, max);

/** 客户端电脑类型：只接受云电脑/云主机/实体电脑，其余视为未设置。 */
const PC_TYPE_CODES = new Set(["cloud_pc", "cloud_host", "physical"]);
function normalizePcType(raw: unknown): string {
  const v = clipText(raw, 20);
  return PC_TYPE_CODES.has(v) ? v : "";
}

const round1 = (v: unknown): number => {
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? Math.round(n * 10) / 10 : 0;
};

/** 规范化客户端上报的电脑硬件/系统信息，避免任意大对象写库。 */
function sanitizePcInfo(raw: unknown): Record<string, string | number> {
  let obj: Record<string, unknown> = {};
  if (raw && typeof raw === "object") {
    obj = raw as Record<string, unknown>;
  } else if (typeof raw === "string") {
    try {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") obj = parsed as Record<string, unknown>;
    } catch {
      obj = {};
    }
  }
  const out: Record<string, string | number> = {};
  const putText = (key: string, max: number) => {
    const s = clipText(obj[key], max);
    if (s) out[key] = s;
  };
  putText("hostname", 80);
  putText("os", 120);
  putText("cpu", 160);
  putText("local_ip", 64);
  putText("arch", 40);
  const cores = clampInt(obj.cores);
  if (cores) out.cores = cores;
  for (const key of ["memory_gb", "disk_gb", "disk_free_gb"]) {
    const n = round1(obj[key]);
    if (n) out[key] = n;
  }
  return out;
}

function pcInfoJson(raw: unknown): string {
  const obj = sanitizePcInfo(raw);
  return Object.keys(obj).length ? JSON.stringify(obj).slice(0, 1200) : "";
}

/**
 * 云电脑/云主机类型的发布客户端上报时，把机器/IP/配置同步到「我的云电脑」。
 * 优先匹配已绑定同机器名的记录，其次补齐管理员预建但尚未绑定机器的空白记录，最后新建。
 */
async function syncCloudComputerFromClient(
  c: Ctx,
  userId: number,
  machine: string,
  pcType: string,
  infoJson: string,
): Promise<void> {
  if (pcType !== "cloud_pc" && pcType !== "cloud_host") return;
  if (!machine) return;
  const db = c.env.DB;
  const ip = requestIp(c);
  const now = nowTs();
  const cf = (c.req.raw as Request & { cf?: { country?: string; city?: string; colo?: string } }).cf;
  const label = pcTypeLabel(pcType);
  const existing = await db
    .prepare("SELECT id,ip FROM cloud_computers WHERE user_id=? AND machine=? ORDER BY id LIMIT 1")
    .bind(userId, machine)
    .first<{ id: number; ip: string }>();
  if (existing) {
    await db
      .prepare("UPDATE cloud_computers SET ip=?, pc_type=?, pc_info=?, updated_at=? WHERE id=?")
      .bind(ip || existing.ip || "", pcType, infoJson, now, existing.id)
      .run();
    return;
  }
  const blank = await db
    .prepare(
      "SELECT id,ip,name FROM cloud_computers WHERE user_id=? AND machine='' AND status='active'" +
        " ORDER BY id LIMIT 1",
    )
    .bind(userId)
    .first<{ id: number; ip: string; name: string }>();
  if (blank) {
    await db
      .prepare(
        "UPDATE cloud_computers SET machine=?, ip=?, pc_type=?, pc_info=?, name=?, updated_at=? WHERE id=?",
      )
      .bind(
        machine,
        ip || blank.ip || "",
        pcType,
        infoJson,
        clipText(blank.name || `${label}-${machine}`, 60),
        now,
        blank.id,
      )
      .run();
    return;
  }
  const region = clipText([cf?.country, cf?.city].filter(Boolean).join(" · ") || "香港", 30);
  await db
    .prepare(
      "INSERT INTO cloud_computers(user_id,name,region,ip,username,password_enc,machine,status,note,pc_type,pc_info,created_at,updated_at)" +
        " VALUES(?,?,?,?,'','',?,'active',?,?,?,?,?)",
    )
    .bind(
      userId,
      clipText(machine, 60) || `${label}客户端`,
      region,
      ip,
      machine,
      `发布程序自动同步（${label}）`,
      pcType,
      infoJson,
      now,
      now,
    )
    .run();
}

const originOf = (c: Ctx) => new URL(c.req.url).origin;

/** 共享素材目录前缀 -> 公网访问地址。 */
function assetPublicUrl(origin: string, prefix: string, file: string): string {
  const p = (prefix || "").trim().replace(/^\/+|\/+$/g, "");
  if (!p || !file) return "";
  return `${origin}/assets/${p.split("/").map(encodeURIComponent).join("/")}/${encodeURIComponent(file)}`;
}

/** 剧集素材前缀的 SQL 表达式（存量兼容 u<上传者>/<剧ID>）。 */
const EP_PREFIX_SQL =
  "COALESCE(NULLIF(e.asset_prefix,''), 'u' || e.user_id || '/' || COALESCE(NULLIF(e.external_id,''), CAST(e.id AS TEXT)))";

/** 出口地区：客户端显式指定优先，其次 Cloudflare 边缘国家，最后默认美东。 */
function requestRegion(c: Ctx): string {
  const explicit = (c.req.header("x-egress-region") ?? "").trim();
  if (explicit) return explicit;
  try {
    const cf = (c.req.raw as unknown as { cf?: { country?: string } }).cf;
    if (cf?.country) return cf.country;
  } catch {
    // ignore
  }
  return (c.req.header("cf-ipcountry") ?? "").trim();
}

interface AlertSettings {
  webhook: string;
  notify_offline: number;
  notify_fail: number;
  offline_minutes: number;
}

const DEFAULT_ALERT: AlertSettings = {
  webhook: "",
  notify_offline: 1,
  notify_fail: 1,
  offline_minutes: 20,
};

async function getAlertSettings(env: Env, userId: number): Promise<AlertSettings> {
  const row = await env.DB.prepare(
    "SELECT webhook,notify_offline,notify_fail,offline_minutes FROM alert_settings WHERE user_id=?",
  )
    .bind(userId)
    .first<AlertSettings>();
  return row ?? DEFAULT_ALERT;
}

/** 调用群机器人 Webhook；同时带飞书与钉钉/企微字段，兼容常见机器人。 */
async function postWebhook(webhook: string, text: string): Promise<void> {
  if (!webhook) return;
  try {
    const res = await fetch(webhook, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        msg_type: "text",
        content: { text },
        msgtype: "text",
        text: { content: text },
      }),
    });
    if (!res.ok) console.error("alert webhook failed", res.status);
  } catch (err) {
    console.error("alert webhook error", err);
  }
}

/** 按用户告警开关推送；未配置 Webhook 时静默跳过。 */
async function sendAlert(
  env: Env,
  userId: number,
  kind: "offline" | "fail",
  text: string,
): Promise<void> {
  const settings = await getAlertSettings(env, userId);
  if (!settings.webhook) return;
  if (kind === "offline" && !settings.notify_offline) return;
  if (kind === "fail" && !settings.notify_fail) return;
  await postWebhook(settings.webhook, text);
}

/** 检查超时未上报的机器并推送离线告警；同一次离线只提醒一次。 */
async function checkOfflineAlerts(env: Env, userId: number): Promise<void> {
  const settings = await getAlertSettings(env, userId);
  if (!settings.webhook || !settings.notify_offline) return;
  const cutoff = new Date(
    Date.now() - Math.max(1, settings.offline_minutes) * 60000,
  ).toISOString();
  const rows = await env.DB.prepare(
    "SELECT id,machine,last_seen_at FROM clients WHERE user_id=? AND last_seen_at<>'' AND last_seen_at<?" +
      " AND (offline_notified_at='' OR offline_notified_at<last_seen_at)",
  )
    .bind(userId, cutoff)
    .all<{ id: number; machine: string; last_seen_at: string }>();
  for (const row of rows.results) {
    await sendAlert(
      env,
      userId,
      "offline",
      `【发布客户端离线】机器 ${row.machine} 已超过 ${settings.offline_minutes} 分钟未上报，最后在线 ${row.last_seen_at}。`,
    );
    await env.DB.prepare("UPDATE clients SET offline_notified_at=last_seen_at WHERE id=?")
      .bind(row.id)
      .run();
  }
}

/** 记录关键操作审计（失败不影响主流程）。 */
async function audit(c: Ctx, action: string, target: string, detail = ""): Promise<void> {
  try {
    const user = c.get("user");
    await c.env.DB.prepare(
      "INSERT INTO audit_logs(user_id,actor,action,target,detail,ip,created_at) VALUES(?,?,?,?,?,?,?)",
    )
      .bind(
        user.id,
        user.email,
        action,
        target.slice(0, 200),
        detail.slice(0, 500),
        requestIp(c),
        new Date().toISOString(),
      )
      .run();
  } catch (err) {
    console.error("audit failed", err);
  }
}

const notFoundPage = (title: string, message: string) =>
  page(
    title,
    "",
    `<div class="card"><h1>${e(title)}</h1><p class="muted">${e(message)}</p>` +
      '<a class="btn" href="/">返回看板</a></div>',
  );

/** 把旧版公共素材 assets/<剧ID>/ 复制到管理员目录 assets/u1/（一次性）。 */
async function migrateLegacyAssets(env: Env): Promise<void> {
  const bucket = env.ASSETS;
  const pairs: Array<[string, string]> = [];
  let cursor: string | undefined;
  for (;;) {
    const listed = await bucket.list({ prefix: "assets/", cursor });
    for (const obj of listed.objects) {
      const rest = obj.key.slice("assets/".length);
      if (/^u\d+\//.test(rest)) continue;
      pairs.push([obj.key, `assets/u1/${rest}`]);
    }
    if (!listed.truncated) break;
    cursor = listed.cursor;
  }
  for (const [src, dest] of pairs) {
    try {
      if (await bucket.head(dest)) continue;
      const obj = await bucket.get(src);
      if (!obj) continue;
      await bucket.put(dest, obj.body, { httpMetadata: obj.httpMetadata });
    } catch (err) {
      console.error("migrate asset failed", src, err);
    }
  }
}

/** 为用户生成唯一的 6 位邀请码（唯一索引冲突时重试）。 */
async function assignInviteCode(db: D1Database, userId: number): Promise<string> {
  for (let i = 0; i < 12; i++) {
    const code = randomInviteCode();
    const exists = await db.prepare("SELECT 1 AS x FROM users WHERE invite_code=?")
      .bind(code)
      .first();
    if (exists) continue;
    try {
      await db.prepare("UPDATE users SET invite_code=? WHERE id=?").bind(code, userId).run();
      return code;
    } catch (err) {
      console.error("invite code collision", err);
    }
  }
  throw new Error("邀请码生成失败");
}

// 初始化管理员；除登录、短链、素材、健康检查外，页面都要求登录
app.use("*", async (c, next) => {
  const { created } = await ensureBootstrapUser(c.env);
  if (created) await migrateLegacyAssets(c.env);
  const path = new URL(c.req.url).pathname;
  if (
    path === "/login" ||
    path === "/verify" ||
    path === "/register" ||
    path === "/healthz" ||
    path === "/download" ||
    path.startsWith("/client/") ||
    path.startsWith("/l/") ||
    path.startsWith("/assets/") ||
    path.startsWith("/download/") ||
    path.startsWith("/api/")
  ) {
    return next();
  }
  const user = await cookieUser(c);
  if (!user) return c.redirect("/login", 303);
  c.set("user", user);
  // 财务角色只开放订阅收款确认/开通、财务审计与自身设置页
  if (user.role === "finance") {
    const allowed =
      path.startsWith("/admin/subscriptions") ||
      path.startsWith("/audit") ||
      path.startsWith("/settings") ||
      path === "/download" ||
      path === "/logout";
    if (!allowed) return c.redirect("/admin/subscriptions", 303);
  }
  await next();
});

const isAdmin = (c: Ctx) => c.get("user").role === "admin";
const canFinance = (c: Ctx) => {
  const role = c.get("user").role;
  return role === "admin" || role === "finance";
};

/**
 * API 鉴权：用户主 Token（注册机器、素材上传）或机器 Token（发布/上报）。
 * 机器 Token 命中时把 client 写入上下文，后续不再信任请求里的 machine。
 */
app.use("/api/*", async (c, next) => {
  const token = (c.req.header("x-api-token") ?? c.req.header("x-upload-token") ?? "").trim();
  if (!token) return c.json({ error: "缺少 API Token（Header: X-Api-Token）" }, 401);
  const identity = await tokenIdentity(c.env, token);
  if (!identity) return c.json({ error: "API Token 无效" }, 401);
  c.set("user", identity.user);
  if (identity.client) c.set("client", identity.client);
  await next();
});

async function formReader(c: Ctx): Promise<(key: string) => string> {
  const body = await c.req.parseBody();
  return (key) => {
    const v = body[key];
    return typeof v === "string" ? v : "";
  };
}

const MIME: Record<string, string> = {
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".png": "image/png",
  ".webp": "image/webp",
  ".mp4": "video/mp4",
  ".mov": "video/quicktime",
  ".webm": "video/webm",
  ".m4v": "video/mp4",
  ".m3u8": "application/vnd.apple.mpegurl",
};

function mimeOf(key: string): string {
  const dot = key.lastIndexOf(".");
  return MIME[key.slice(dot).toLowerCase()] ?? "application/octet-stream";
}

const isImage = (name: string) => /\.(jpe?g|png|webp)$/i.test(name);
const isVideo = (name: string) => /\.(mp4|mov|webm|m4v)$/i.test(name);

/** 帖子链接归一化：去掉 __cft__/__tn__ 等分享追踪参数，保留 /reel/<id> 这类稳定路径。 */
function normalizePostUrl(raw: string): string {
  const text = (raw || "").trim();
  if (!text) return "";
  try {
    const u = new URL(text);
    for (const key of [...u.searchParams.keys()]) {
      if (key.startsWith("__") || key.startsWith("utm_")) u.searchParams.delete(key);
    }
    for (const key of ["mibextid", "rdid", "share_url", "_rdr", "sfnsn", "eav", "paipv", "ref", "refid"]) {
      u.searchParams.delete(key);
    }
    u.hash = "";
    return u.toString();
  } catch {
    return text;
  }
}

/** 个人主页 URL 归一化，用于客户端登录后幂等登记。 */
function normalizeProfileUrl(raw: string): string {
  const text = (raw || "").trim();
  if (!text) return "";
  try {
    const u = new URL(text);
    u.hash = "";
    if (u.pathname === "/profile.php") {
      const id = u.searchParams.get("id");
      u.search = id ? `?id=${id}` : "";
    } else {
      u.search = "";
    }
    return u.toString().replace(/\/+$/, "");
  } catch {
    return text.replace(/\/+$/, "");
  }
}

/** 登录/安全验证页等异常链接不能当作 FB 个人主页或公共主页保存。 */
function isBadFbUrl(raw: string): boolean {
  const text = (raw || "").trim();
  if (!text) return true;
  try {
    const u = new URL(text);
    if (!/(^|\.)facebook\.com$/i.test(u.hostname)) return true;
    const path = u.pathname.replace(/\/+$/, "");
    if (!path) return true;
    return /^\/(checkpoint|login|login\.php|two[_-]?step|recover|reg|r\.php)(\/|$)/i.test(path);
  } catch {
    return true;
  }
}

const FB_BOGUS_NAMES = new Set([
  "管理專頁", "管理主页", "管理粉絲專頁", "管理粉丝专页",
  "manage pages", "manage page", "pages", "facebook", "home",
  "首頁", "首页", "通知", "notifications", "messenger", "log in", "login",
]);
const FB_TITLE_BADGE = /^\s*\(\d+\+?\)\s*/;
const FB_GENERIC_NAME = /^facebook(\s*[-–—|｜].*)?$/i;
// 顶部导航/无障碍通知文案（如 Unread notifications on other profiles）不能当主页名称
const FB_UI_NOISE_NAME = /^(?:unread\s+|new\s+|other\s+)?notifications?\b|notifications?\s+on\s+other\s+profiles|未讀通知|未读通知|新通知|通知設定|通知设置/i;
// FB 临时限制/风控拦截页的标题，绝不能当主页名称或覆盖已有真实名称
const FB_BLOCKED_NAME_RE = /temporarily\s+blocked|going\s+too\s+fast|misusing\s+this\s+feature|暂时.{0,4}(?:封锁|封禁|屏蔽|限制)|臨時限制|临时限制/i;
const FB_AVATAR_SUFFIX = /\s*(?:(?:的)|['’]s)?\s*(?:大頭貼照|大頭貼|頭像|头像|相片|個人大頭貼|profile picture|profile photo)\s*$/i;
/** 头像/相册类链接不是公共主页，登记时直接跳过。 */
const FB_AVATAR_URL = /\/photos?\/|photo\.php|[?&]sk=photos?\b|\/media\/|\/picture\//i;

/** 清理 FB 名称：去掉未读角标/站点后缀/头像链接后缀；界面文案（如「管理專頁」「(1) Facebook」）返回空。 */
function cleanFbAccountName(raw: string): string {
  let text = (raw || "").trim();
  // 浏览器标题带未读角标，如「(1) Facebook」「(20+) 首页」，不能当作主页名称
  const noBadge = text.replace(FB_TITLE_BADGE, "").trim();
  if (noBadge !== text) {
    const low0 = noBadge.toLowerCase();
    if (!noBadge || FB_BOGUS_NAMES.has(low0) || FB_GENERIC_NAME.test(noBadge)) return "";
    text = noBadge;
  }
  // 形如「主页名 | Facebook」「主页名 - Facebook」去掉站点后缀
  text = text
    .replace(/\s*[|｜]\s*Facebook\s*$/i, "")
    .replace(/\s+[-–—]\s*Facebook\s*$/i, "")
    .trim();
  for (let i = 0; i < 2; i++) {
    const stripped = text.replace(FB_AVATAR_SUFFIX, "").trim();
    if (stripped === text) break;
    text = stripped;
  }
  const low = text.toLowerCase();
  if (
    !text ||
    FB_BOGUS_NAMES.has(low) ||
    FB_GENERIC_NAME.test(text) ||
    FB_UI_NOISE_NAME.test(text) ||
    FB_BLOCKED_NAME_RE.test(text) ||
    isPlaceholderPageName(text) ||
    text.startsWith("管理") ||
    text.endsWith("專頁")
  ) {
    return "";
  }
  return text;
}

app.get("/healthz", (c) => c.json({ ok: true }));

interface EpisodeMetaInput {
  drama: string;
  title: string;
  upstream: string;
  language: string;
  publisher: string;
  promo: string;
  app: string;
  copy: string;
  series: string;
  share: number;
}

/** 删除一部共享剧的全部关联数据与 R2 素材（仅管理员/上传者，且调用前已确认全平台无待发任务）。 */
async function deleteEpisodeCascade(env: Env, episode: Episode): Promise<void> {
  const db = env.DB;
  const id = episode.id;
  await db.batch([
    db.prepare("DELETE FROM clicks WHERE link_id IN (SELECT id FROM links WHERE episode_id=?)").bind(id),
    db.prepare("DELETE FROM links WHERE episode_id=?").bind(id),
    db.prepare("DELETE FROM post_metrics WHERE post_id IN (SELECT id FROM posts WHERE episode_id=?)").bind(id),
    db.prepare("DELETE FROM posts WHERE episode_id=?").bind(id),
    db.prepare("DELETE FROM plans WHERE episode_id=?").bind(id),
    db.prepare("DELETE FROM user_drama_links WHERE episode_id=?").bind(id),
    db.prepare("DELETE FROM episodes WHERE id=?").bind(id),
    db.prepare("DELETE FROM drama_claims WHERE drama_id=?").bind(String(episode.external_id || "")),
  ]);

  const prefixes = new Set<string>();
  prefixes.add(`assets/${episodeAssetPrefix(episode)}/`);
  const folder = String(episode.external_id || episode.id);
  prefixes.add(`assets/${folder}/`);
  prefixes.add(`assets/u${episode.user_id}/${folder}/`);
  for (const prefix of prefixes) {
    const keys: string[] = [];
    let cursor: string | undefined;
    for (;;) {
      const listed = await env.ASSETS.list({ prefix, cursor });
      for (const obj of listed.objects) keys.push(obj.key);
      if (!listed.truncated) break;
      cursor = listed.cursor;
    }
    for (let i = 0; i < keys.length; i += 1000) {
      await env.ASSETS.delete(keys.slice(i, i + 1000));
    }
  }
}

/**
 * 按客户端元数据登记或补全共享剧集，并把本次上传统计到的王牌链接写入当前用户自己的映射。
 * 共享资料（标题/简介/文案模板/素材）只补空缺；任何用户都不会覆盖其他用户的王牌链接。
 */
async function applyEpisodeMeta(
  env: Env,
  origin: string,
  userId: number,
  input: EpisodeMetaInput,
) {
  const db = env.DB;
  const drama = input.drama;
  const isPlaceholder = (v: string | null) => !v || v === drama;
  let ep = await db
    .prepare("SELECT * FROM episodes WHERE external_id=? AND external_id IS NOT NULL AND external_id<>''")
    .bind(drama)
    .first<Episode>();
  let created = false;
  let changed = false;

  if (!ep && input.title) {
    const language = input.language || detectLanguage(input.title, input.copy);
    const template = sanitizePromoCopy(input.copy, input.promo, input.app);
    const res = await db
      .prepare(
        "INSERT INTO episodes(user_id,external_id,title,publisher_id,upstream,language,share_rate,cover_file,video_file," +
          "promo_url,app_url,promo_copy,copy_template,asset_prefix,series_name,note,created_at)" +
          " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
      )
      .bind(
        userId,
        drama,
        input.title,
        input.publisher,
        input.upstream,
        language,
        input.share || 57.6,
        "",
        "",
        input.promo,
        input.app,
        template,
        template,
        `shared/${drama}`,
        input.series,
        "",
        nowTs(),
      )
      .run();
    ep = await db.prepare("SELECT * FROM episodes WHERE id=?").bind(Number(res.meta.last_row_id)).first<Episode>();
    created = true;
  } else if (ep) {
    const updates: Record<string, string | number> = {};
    if (input.title && isPlaceholder(ep.title)) updates.title = input.title;
    if (input.upstream && !ep.upstream) updates.upstream = input.upstream;
    if (!ep.language) {
      const language =
        input.language || detectLanguage(input.title || ep.title, input.copy || ep.promo_copy || "");
      if (language) updates.language = language;
    }
    if (input.publisher && !ep.publisher_id) updates.publisher_id = input.publisher;
    if (input.series && !ep.series_name) updates.series_name = input.series;
    if (input.promo && isPlaceholder(ep.promo_url)) updates.promo_url = input.promo;
    if (input.app && !ep.app_url) updates.app_url = input.app;
    if (input.copy && !episodeCopyTemplate(ep)) {
      const template = sanitizePromoCopy(input.copy, input.promo || ep.promo_url, input.app || ep.app_url);
      updates.copy_template = template;
      updates.promo_copy = template;
    }
    if (input.share && ep.share_rate !== input.share && (!ep.share_rate || ep.share_rate === 57.6)) {
      updates.share_rate = input.share;
    }
    const cols = Object.keys(updates);
    if (cols.length) {
      await db
        .prepare(`UPDATE episodes SET ${cols.map((col) => `${col}=?`).join(",")} WHERE id=?`)
        .bind(...cols.map((col) => updates[col]), ep.id)
        .run();
      ep = { ...ep, ...updates } as Episode;
      changed = true;
    }
  }

  if (ep) {
    const existing = await getUserDramaLink(db, userId, ep.id);
    const promo = (input.promo || existing?.promo_url || "").trim();
    const app = (input.app || existing?.app_url || "").trim();
    if ((input.promo || input.app) && (promo || app)) {
      const prevPromo = (existing?.promo_url || "").trim();
      const prevApp = (existing?.app_url || "").trim();
      if (!existing || promo !== prevPromo || app !== prevApp) {
        await upsertUserDramaLink(db, userId, ep.id, promo, app);
        changed = true;
      }
    }
    if (promo || app) {
      // 只补当前用户自己的主页短链，不触碰其他用户的短链
      const accounts = await db
        .prepare("SELECT * FROM accounts WHERE user_id=? AND status='active'")
        .bind(userId)
        .all<Account>();
      for (const account of accounts.results) {
        await ensureLink(db, account, ep, "episode", origin);
        await ensureLink(db, account, ep, "app", origin);
      }
    }
  }

  return { episode: ep, created, changed };
}

app.get("/api/stats", async (c) => c.json(await computeStats(c.env.DB, c.get("user").id)));

/**
 * 客户端上传前查询服务端已有素材：命中且大小一致时可直接复用，跳过文件传输。
 * GET /api/assets/stat?drama=462421&name=cover.jpg
 */
app.get("/api/assets/stat", async (c) => {
  const user = c.get("user");
  const drama = (c.req.query("drama") ?? "").trim();
  const name = (c.req.query("name") ?? "").trim();
  if (!drama || !name) return c.json({ error: "缺少 drama 或 name 参数" }, 400);
  if (/[\\/]/.test(name) || name.includes("..") || /[\\/]/.test(drama) || drama.includes("..")) {
    return c.json({ error: "文件名或剧 ID 非法" }, 400);
  }
  // 共享素材：已有剧沿用其素材前缀（存量 u<上传者>/<剧ID>，新剧 shared/<剧ID>）
  const existing = await c.env.DB.prepare(
    "SELECT * FROM episodes WHERE external_id=? AND external_id IS NOT NULL AND external_id<>''",
  )
    .bind(drama)
    .first<Episode>();
  const prefix = existing ? episodeAssetPrefix(existing) : `shared/${drama}`;
  const key = `assets/${prefix}/${name}`;
  const head = await c.env.ASSETS.head(key);
  return c.json({
    ok: true,
    exists: Boolean(head),
    size: head?.size ?? 0,
    etag: head?.etag ?? "",
    shared_episode: Boolean(existing),
    asset_prefix: prefix,
  });
});

/**
 * 历史剧集首帧补合并队列：返回有封面、尚未合并封面首帧的活跃剧集及其视频地址。
 * 客户端拉取后本地合并首帧并重新上传（上传接口带 lead=1 标记完成）。
 */
app.get("/api/assets/lead-pending", async (c) => {
  const limit = Math.max(1, Math.min(Number(c.req.query("limit") ?? 10) || 10, 50));
  // 兼容旧数据：lead_merged=1 且没有任何逐文件标记的剧集视为整剧已处理（早期的整剧标记）
  const rows = await c.env.DB.prepare(
    "SELECT * FROM episodes e WHERE e.status='active' AND COALESCE(e.cover_file,'')<>''" +
      " AND (COALESCE(e.lead_merged,0)=0 OR EXISTS (SELECT 1 FROM episode_lead_files m WHERE m.episode_id=e.id))" +
      " ORDER BY e.id DESC",
  ).all<Episode>();
  const origin = originOf(c);
  const items: Array<Record<string, unknown>> = [];
  for (const ep of rows.results) {
    const files = await episodeVideoFiles(c.env.ASSETS, ep);
    if (!files.length) continue;
    const marks = await c.env.DB.prepare(
      "SELECT file_name FROM episode_lead_files WHERE episode_id=?",
    )
      .bind(ep.id)
      .all<{ file_name: string }>();
    const marked = new Set(marks.results.map((m) => m.file_name));
    if (marked.size === 0 && Number((ep as unknown as { lead_merged?: number }).lead_merged || 0) === 1) continue;
    const unmarked = files.filter((f) => !marked.has(f));
    if (!unmarked.length) continue;
    const prefix = episodeAssetPrefix(ep);
    items.push({
      id: ep.id,
      external_id: ep.external_id,
      title: ep.title,
      cover_file: ep.cover_file,
      cover_url: assetPublicUrl(origin, prefix, ep.cover_file || ""),
      videos: unmarked.map((name) => ({
        name,
        url: assetPublicUrl(origin, prefix, name),
        part: Number(/\d+/.exec(name)?.[0] ?? 0) || 1,
      })),
    });
    if (items.length >= limit) break;
  }
  return c.json({ ok: true, items });
});

/**
 * 桌面客户端上传单个素材：原始字节 + 查询参数。
 * POST /api/assets/upload?drama=462421&name=cover.jpg&primary=1&title=..&upstream=..&share=57.6&promo=..
 * Header: X-Api-Token（兼容 X-Upload-Token）
 * 带 title 时自动登记/补全剧集；primary=1 时自动写入封面/视频。
 * reuse=1 时跳过文件字节，仅复用服务端已有对象并补元数据；对象不存在或大小不一致返回 409。
 */
app.post("/api/assets/upload", async (c) => {
  const user = c.get("user");
  const drama = (c.req.query("drama") ?? "").trim();
  const name = (c.req.query("name") ?? "").trim();
  const primary = c.req.query("primary") === "1";
  const reuse = c.req.query("reuse") === "1";
  const leadMerged = c.req.query("lead") === "1";
  if (!drama || !name) return c.json({ error: "缺少 drama 或 name 参数" }, 400);
  if (/[\\/]/.test(name) || name.includes("..") || /[\\/]/.test(drama) || drama.includes("..")) {
    return c.json({ error: "文件名或剧 ID 非法" }, 400);
  }

  // 全平台共享素材只存一份：已有剧用其素材前缀，新剧统一 shared/<剧ID>
  const existingEp = await c.env.DB.prepare(
    "SELECT * FROM episodes WHERE external_id=? AND external_id IS NOT NULL AND external_id<>''",
  )
    .bind(drama)
    .first<Episode>();
  const assetPrefix = existingEp ? episodeAssetPrefix(existingEp) : `shared/${drama}`;
  const key = `assets/${assetPrefix}/${name}`;
  let bytes = 0;
  if (reuse) {
    const head = await c.env.ASSETS.head(key);
    const expected = Number.parseInt(c.req.query("size") ?? "", 10);
    if (!head || (Number.isFinite(expected) && expected > 0 && head.size !== expected)) {
      return c.json({ error: "服务端素材不存在或大小不一致，请完整上传" }, 409);
    }
    bytes = head.size;
  } else {
    const body = await c.req.arrayBuffer();
    if (!body.byteLength) return c.json({ error: "文件为空" }, 400);
    await c.env.ASSETS.put(key, body, {
      httpMetadata: { contentType: c.req.header("content-type") || mimeOf(name) },
    });
    bytes = body.byteLength;
  }

  // 客户端拉取时带上的元数据，用于登记/补全剧集
  const title = (c.req.query("title") ?? "").trim();
  const upstream = (c.req.query("upstream") ?? "").trim();
  const language = (c.req.query("language") ?? "").trim();
  const publisher = (c.req.query("publisher") ?? "").trim();
  const promo = (c.req.query("promo") ?? "").trim();
  const appUrl = (c.req.query("app") ?? "").trim();
  const copy = (c.req.query("copy") ?? "").trim();
  const series = (c.req.query("series") ?? "").trim();
  const shareRaw = Number.parseFloat(c.req.query("share") ?? "");
  const { episode: ep, created, changed } = await applyEpisodeMeta(c.env, originOf(c), user.id, {
    drama,
    title,
    upstream,
    language,
    publisher,
    promo,
    app: appUrl,
    copy,
    series,
    share: Number.isFinite(shareRaw) && shareRaw > 0 ? shareRaw : 0,
  });

  if (ep) {
    // 客户端实际上传/复用素材即记录当前租户的上传归属（同剧共享去重时也生效）
    await recordEpisodeUpload(c.env.DB, user.id, ep.id, reuse ? "upload_reuse" : "upload");
  }

  let updated = changed;
  if (primary && ep) {
    const db = c.env.DB;
    if (isImage(name)) {
      await db.prepare("UPDATE episodes SET cover_file=? WHERE id=?").bind(name, ep.id).run();
      updated = true;
    } else if (isVideo(name)) {
      await db.prepare("UPDATE episodes SET video_file=? WHERE id=?").bind(name, ep.id).run();
      updated = true;
    }
  }
  if (leadMerged && ep && isVideo(name)) {
    await c.env.DB.prepare(
      "INSERT INTO episode_lead_files(episode_id,file_name,merged_at) VALUES(?,?,?)" +
        " ON CONFLICT(episode_id,file_name) DO UPDATE SET merged_at=excluded.merged_at",
    )
      .bind(ep.id, name, nowTs())
      .run();
    await c.env.DB.prepare("UPDATE episodes SET lead_merged=1 WHERE id=?").bind(ep.id).run();
    updated = true;
  }

  return c.json({
    ok: true,
    key,
    bytes,
    reused: reuse,
    episode_id: ep?.id ?? null,
    created,
    episode_updated: updated,
  });
});

/** 客户端的“仅同步剧信息”：不传文件，只登记/补全剧名、上游、分成、推广链接。 */
app.post("/api/episodes/sync", async (c) => {
  const user = c.get("user");

  let body: Record<string, unknown>;
  try {
    body = await c.req.json<Record<string, unknown>>();
  } catch {
    return c.json({ error: "请求体不是合法 JSON" }, 400);
  }
  const drama = String(body.drama ?? "").trim();
  if (!drama) return c.json({ error: "缺少 drama" }, 400);
  if (/[\\/]/.test(drama) || drama.includes("..")) return c.json({ error: "剧 ID 非法" }, 400);

  const share = Number.parseFloat(String(body.share ?? ""));
  const { episode, created, changed } = await applyEpisodeMeta(c.env, originOf(c), user.id, {
    drama,
    title: String(body.title ?? "").trim(),
    upstream: String(body.upstream ?? "").trim(),
    language: String(body.language ?? "").trim(),
    publisher: String(body.publisher ?? "").trim(),
    promo: String(body.promo ?? "").trim(),
    app: String(body.app ?? "").trim(),
    copy: String(body.copy ?? "").trim(),
    series: String(body.series ?? "").trim(),
    share: Number.isFinite(share) && share > 0 ? share : 0,
  });

  return c.json({
    ok: true,
    episode_id: episode?.id ?? null,
    created,
    metadata_updated: changed,
  });
});

/** 客户端浏览器自动化：拉取待发布的帖子（含视频公网地址）。 */
app.get("/api/posts/pending", async (c) => {
  const user = c.get("user");
  const origin = originOf(c);
  const allowShared = await allowSharedEpisodes(c.env.DB, user.id);
  const rows = await c.env.DB.prepare(
    "SELECT p.id, p.platform, p.part, p.caption, p.first_comment, p.link_url, p.video_file, p.status," +
      " e.external_id AS ep_folder, e.title AS ep_title, COALESCE(e.cover_file,'') AS ep_cover_file," +
      ` ${EP_PREFIX_SQL} AS ep_asset_prefix,` +
      " a.name AS account_name, a.page_url AS account_page_url" +
      " FROM posts p JOIN plans pl ON p.plan_id=pl.id JOIN episodes e ON p.episode_id=e.id" +
      " JOIN accounts a ON p.account_id=a.id" +
      " WHERE p.user_id=? AND p.status IN ('draft','failed') AND COALESCE(e.cover_file,'')<>''" +
      episodeScopeSql("e") +
      " ORDER BY pl.scheduled_at, p.part",
  )
    .bind(user.id, allowShared ? 1 : 0, user.id, user.id)
    .all<{
      id: number;
      platform: string;
      part: number;
      caption: string;
      first_comment: string | null;
      link_url: string;
      video_file: string | null;
      status: string;
      ep_folder: string | null;
      ep_title: string;
      ep_cover_file: string;
      ep_asset_prefix: string;
      account_name: string;
      account_page_url: string | null;
    }>();

  const posts = rows.results.map((r) => ({
    ...r,
    video_url: r.video_file ? assetPublicUrl(origin, r.ep_asset_prefix, r.video_file) : "",
    cover_url: r.ep_cover_file ? assetPublicUrl(origin, r.ep_asset_prefix, r.ep_cover_file) : "",
  }));
  return c.json({ ok: true, count: posts.length, posts });
});

/** 客户端自动化发布成功后回写。 */
app.post("/api/posts/:id/mark-published", async (c) => {
  const id = Number(c.req.param("id"));
  const ok = Number.isFinite(id)
    ? await markPostPublished(c.env.DB, id, c.get("user").id, "playwright")
    : false;
  return c.json({ ok });
});

/**
 * 客户端 FB 登录后自动登记个人主页账号（按 page_url / 名称幂等）。
 * POST /api/accounts/upsert  {"name":"..","page_url":"..","handle":"@.."}
 */
app.post("/api/accounts/upsert", async (c) => {
  const user = c.get("user");
  const body = (await c.req.json().catch(() => ({}))) as {
    platform?: string;
    name?: string;
    handle?: string;
    page_url?: string;
    external_id?: string;
    source_account_url?: string;
    env_id?: string;
    legacy_fingerprint?: unknown;
    egress_region?: string;
  };
  // 服务端管理 Facebook 主页（Graph API）与个人主页（客户端浏览器发布）
  const rawPlatform = (body.platform ?? "").trim();
  if (
    rawPlatform !== "facebook" &&
    rawPlatform !== "facebook_page" &&
    rawPlatform !== "facebook_profile"
  ) {
    return c.json({ ok: true, skipped: true, error: "只支持 Facebook 主页或个人主页" });
  }
  const platform = rawPlatform === "facebook_profile" ? "facebook_profile" : "facebook";
  const name = cleanFbAccountName(body.name ?? "");
  const handle = (body.handle ?? "").trim();
  const externalId = (body.external_id ?? "").trim();
  const pageUrl = normalizeProfileUrl(body.page_url ?? "");
  if (FB_AVATAR_URL.test((body.page_url ?? "").trim())) {
    return c.json({ ok: true, skipped: true, error: "头像/相册链接不是公共主页" });
  }
  if (pageUrl && isBadFbUrl(pageUrl)) {
    return c.json({
      ok: true,
      skipped: true,
      error: "登录态异常（checkpoint/login），不是有效的 FB 主页链接",
    });
  }
  if (!name && !pageUrl) return c.json({ error: "缺少主页名称或 URL" }, 400);

  const db = c.env.DB;
  // 删除墓碑的身份匹配条件（个人号按 uid/链接，公共主页按链接，无链接时按名称）
  const identConds: string[] = [];
  const identBinds: Array<string | number> = [];
  if (platform === "facebook_profile" && externalId) {
    identConds.push("(fb_uid=? OR external_id=?)");
    identBinds.push(externalId, externalId);
    if (/^\d{5,20}$/.test(externalId)) {
      identConds.push("(page_url LIKE ? OR page_url LIKE ?)");
      identBinds.push(`%id=${externalId}`, `%id=${externalId}&%`);
    }
  }
  if (pageUrl) {
    identConds.push("(lower(rtrim(page_url,'/'))=lower(rtrim(?,'/')))");
    identBinds.push(pageUrl);
  }
  if (platform !== "facebook_profile" && !pageUrl && name) {
    identConds.push("(platform IN ('facebook','facebook_page') AND lower(name)=lower(?))");
    identBinds.push(name);
  }
  // 删除同步：本机尚未处理的服务端删除指令，阻止本地旧账号被重新同步回服务端
  const syncClient = c.get("client");
  if (syncClient && identConds.length) {
    const ack = await db
      .prepare("SELECT last_id FROM client_deletion_acks WHERE client_id=?")
      .bind(syncClient.id)
      .first<{ last_id: number }>();
    const after = Number(ack?.last_id ?? 0);
    const hit = await db
      .prepare(
        "SELECT id FROM fb_deleted_accounts WHERE user_id=? AND id>? AND (" +
          identConds.join(" OR ") +
          ") LIMIT 1",
      )
      .bind(user.id, after, ...identBinds)
      .first();
    if (hit) {
      return c.json({
        ok: true,
        skipped: true,
        deleted: true,
        error: "该账号已在服务端删除，本地将同步清理",
      });
    }
  }

  const rows = await db
    .prepare(
      "SELECT * FROM accounts WHERE user_id=?" +
        " AND platform IN ('facebook','facebook_page','facebook_profile') ORDER BY id",
    )
    .bind(user.id)
    .all<Account>();
  const existing = rows.results.find((a) => {
    // 服务端导入的个人号以 uid 写在 external_id，客户端同步时优先按 uid 幂等匹配
    if (platform === "facebook_profile" && externalId && (a.external_id ?? "").trim() === externalId) {
      return true;
    }
    const aUrl = normalizeProfileUrl(a.page_url ?? "");
    // 同一链接无论平台名怎么变（facebook/facebook_page/facebook_profile）都视为同一账号，
    // 避免把主页链接当成个人号再建一条重复记录（会导致一号两个环境）
    if (pageUrl && aUrl) return aUrl.toLowerCase() === pageUrl.toLowerCase();
    if (a.platform === platform && Boolean(name) && (a.name ?? "").toLowerCase() === name.toLowerCase()) {
      return true;
    }
    return false;
  });

  let account: Account | null | undefined = existing;
  if (existing) {
    // 名称保护：空/占位名不能覆盖已有真实主页名；主页链接被当成「个人号」同步时也不拿个人号名覆盖主页名
    const existingName = (existing.name ?? "").trim();
    const existingHasRealName = Boolean(cleanFbAccountName(existingName));
    const keepExistingName =
      (!name && existingHasRealName) ||
      (platform === "facebook_profile" && existing.platform !== "facebook_profile" && existingHasRealName);
    const nextName = keepExistingName ? existingName : (name || existingName);
    await db
      .prepare(
        "UPDATE accounts SET name=?, handle=?, page_url=?, external_id=?," +
          " status=CASE WHEN status IN ('pending','provisioning','manual','disabled')" +
          " THEN status ELSE 'active' END" +
          " WHERE user_id=? AND id=?",
      )
      .bind(
        nextName,
        handle || existing.handle || "",
        pageUrl || existing.page_url || "",
        externalId || existing.external_id || "",
        user.id,
        existing.id,
      )
      .run();
    account = await db
      .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
      .bind(user.id, existing.id)
      .first<Account>();
  } else {
    // 客户端同步新账号也执行机器容量硬校验，防止绕过导入分配限制
    const syncMachine = (syncClient?.machine ?? "").trim();
    if (!syncMachine) {
      return c.json({ ok: true, skipped: true, error: "缺少发布机器凭证，无法同步新账号" });
    }
    const cap = await getPublishMachineCapacity(db, user.id, syncMachine);
    if (!cap) {
      return c.json({ ok: true, skipped: true, error: "当前机器不是发布程序机器，无法同步新账号" });
    }
    let placeholderProfileIntake = false;
    if (platform === "facebook_profile") {
      const check = checkMachineCapacity(cap, { pages: 0 });
      if (!check.ok) return c.json({ ok: true, skipped: true, error: check.reason ?? "机器容量已满" });
      const claim = await claimMachineIntakeSlot(db, user.id, syncMachine, 0);
      if (!claim.ok) {
        return c.json({
          ok: true,
          skipped: true,
          error: `机器「${syncMachine}」今日新接个人号额度已满（每台每天 1 个）`,
        });
      }
      placeholderProfileIntake = claim.placeholder;
    } else {
      if (cap.pages + cap.pending_jobs + 1 > MAX_MACHINE_PAGES) {
        return c.json({
          ok: true,
          skipped: true,
          error: `机器「${syncMachine}」主页容量已满（有效 ${cap.pages} + 建页中 ${cap.pending_jobs} / ${MAX_MACHINE_PAGES}）`,
        });
      }
      const sourceUrl = normalizeProfileUrl(body.source_account_url ?? "");
      if (sourceUrl) {
        const owner = await db
          .prepare(
            "SELECT id FROM accounts WHERE user_id=? AND platform='facebook_profile' AND lower(page_url)=lower(?) LIMIT 1",
          )
          .bind(user.id, sourceUrl)
          .first<{ id: number }>();
        if (owner?.id) {
          const ownerPages = await activePagesOfProfile(db, user.id, owner.id);
          if (ownerPages >= 3) {
            return c.json({
              ok: true,
              skipped: true,
              error: `所属个人号 #${owner.id} 名下有效主页已达上限（3 个）`,
            });
          }
        }
      }
    }
    const res = await db
      .prepare(
        "INSERT INTO accounts(user_id,platform,name,handle,page_url,external_id,access_token,status,note,created_at,page_auto,machine,assigned_machine)" +
          " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
      )
      .bind(
        user.id,
        platform,
        name || (platform === "facebook_profile" ? "我的 FB 个人主页" : "我的 Facebook 主页"),
        handle,
        pageUrl,
        externalId,
        "",
        "active",
        platform === "facebook_profile" ? "客户端同步的 FB 个人主页" : "客户端同步的 Facebook 主页",
        nowTs(),
        platform === "facebook_profile" ? 1 : 0,
        syncMachine,
        platform === "facebook_profile" ? syncMachine : "",
      )
      .run();
    account = await db
      .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
      .bind(user.id, Number(res.meta.last_row_id))
      .first<Account>();
    if (account && platform === "facebook_profile" && placeholderProfileIntake) {
      await bindMachineIntakeAccount(db, user.id, syncMachine, account.id);
    }
  }
  // 账号已成功同步/重新登记：清理同一身份的历史删除墓碑，避免其他机器误删重建后的账号
  if (account && identConds.length) {
    await db
      .prepare("DELETE FROM fb_deleted_accounts WHERE user_id=? AND (" + identConds.join(" OR ") + ")")
      .bind(user.id, ...identBinds)
      .run();
  }

  // 公共主页关联到创建它的个人账号（同浏览器环境），避免个人号重复自动建页
  if (account && platform === "facebook") {
    const sourceUrl = normalizeProfileUrl(body.source_account_url ?? "");
    if (sourceUrl) {
      const owner = await db
        .prepare(
          "SELECT id FROM accounts WHERE user_id=? AND platform='facebook_profile' AND lower(page_url)=lower(?) LIMIT 1",
        )
        .bind(user.id, sourceUrl)
        .first<{ id: number }>();
      if (owner?.id) {
        await db
          .prepare("UPDATE accounts SET source_account_id=? WHERE user_id=? AND id=?")
          .bind(owner.id, user.id, account.id)
          .run();
        account.source_account_id = owner.id;
      }
    }
  }

  // 补齐该主页在共享库里「本人已配置王牌链接」的剧上的短链
  if (account) {
    const episodes = await db
      .prepare(
        "SELECT e.* FROM episodes e JOIN user_drama_links ul ON ul.episode_id=e.id AND ul.user_id=?" +
          " WHERE e.status='active' AND (COALESCE(ul.promo_url,'')<>'' OR COALESCE(ul.app_url,'')<>'') ORDER BY e.id",
      )
      .bind(user.id)
      .all<Episode>();
    for (const ep of episodes.results) {
      await ensureLink(db, account, ep, "episode", originOf(c));
      await ensureLink(db, account, ep, "app", originOf(c));
    }
    await ensureAccountPlans(db, user.id);
  }

  // 全局浏览器环境：优先绑定客户端申请的 env_id，否则按账号获取/创建（旧账号首次同步时冻结旧指纹）
  let env: BrowserEnv | null = null;
  if (account) {
    const envPlatform = envPlatformOf(platform);
    const machine = c.get("client")?.machine ?? "";
    const region = (body.egress_region ?? "").trim() || requestRegion(c);
    if ((body.env_id ?? "").trim()) {
      env = await bindBrowserEnv(
        db,
        user.id,
        (body.env_id ?? "").trim(),
        account.id,
        envPlatform,
        machine,
        { legacyFingerprint: body.legacy_fingerprint, egressRegion: region },
      );
    }
    if (!env) {
      env = await ensureBrowserEnv(db, user.id, account.id, envPlatform, machine, {
        legacyFingerprint: body.legacy_fingerprint,
        egressRegion: region,
      });
    }
  }
  return c.json({
    ok: true,
    created: !existing,
    account,
    env: env ? envPublic(env) : null,
  });
});

// ---------------------------------------------------------------- 云端下发任务（Phase 1）
/** 与 nowTs 同格式（上海时区秒级字符串）偏移若干分钟，用于任务租约。 */
function tsPlusMinutes(minutes: number): string {
  return new Date(Date.now() + 8 * 3600_000 + minutes * 60_000)
    .toISOString()
    .slice(0, 19)
    .replace("T", " ");
}

/** 客户端把本机负责的 page_url 绑定到当前机器凭证，后续只下发这些主页的任务。 */
app.post("/api/agent/bind", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请升级客户端，改用机器凭证绑定主页" }, 401);
  const body = (await c.req.json().catch(() => ({}))) as {
    page_urls?: unknown;
  };
  const machine = client.machine;
  await touchClient(c, client);
  const urls = (Array.isArray(body.page_urls) ? body.page_urls : [])
    .map((v) => normalizeProfileUrl(String(v ?? "")))
    .filter(Boolean);
  if (!urls.length) return c.json({ ok: true, machine, bound: 0 });

  const db = c.env.DB;
  const wanted = new Set(urls.map((u) => u.toLowerCase()));
  const rows = await db
    .prepare("SELECT id, page_url FROM accounts WHERE user_id=? AND platform IN ('facebook','facebook_profile')")
    .bind(user.id)
    .all<{ id: number; page_url: string | null }>();
  // 正在跨机器迁移中的账号不允许被旧机器重新绑定
  const migratingIds = new Set<number>();
  const activeMig = await db
    .prepare(
      "SELECT account_ids FROM env_migrations WHERE user_id=?" +
        " AND (status IN ('pending_source','ready_target')" +
        "   OR (status='done' AND source_cleaned_at='' AND source_machine=?))",
    )
    .bind(user.id, machine)
    .all<{ account_ids: string }>();
  for (const m of activeMig.results) {
    for (const aid of parseIdList(m.account_ids)) migratingIds.add(aid);
  }
  const bound: number[] = [];
  for (const row of rows.results) {
    const url = normalizeProfileUrl(row.page_url ?? "").toLowerCase();
    if (!url || !wanted.has(url)) continue;
    if (migratingIds.has(row.id)) continue;
    await db
      .prepare("UPDATE accounts SET machine=? WHERE user_id=? AND id=?")
      .bind(machine, user.id, row.id)
      .run();
    bound.push(row.id);
  }
  return c.json({ ok: true, machine, bound: bound.length, account_ids: bound });
});

interface EnvMigrationRow {
  id: number;
  user_id: number;
  source_machine: string;
  target_machine: string;
  account_ids: string;
  env_ids: string;
  status: string;
  package_json: string;
  package_bytes: number;
  error: string;
  source_cleaned_at: string;
  created_at: string;
  updated_at: string;
}

function parseIdList(raw: string | null | undefined): number[] {
  try {
    const arr = JSON.parse(String(raw || "[]"));
    if (!Array.isArray(arr)) return [];
    return arr.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n > 0);
  } catch {
    return [];
  }
}

function parseStrList(raw: string | null | undefined): string[] {
  try {
    const arr = JSON.parse(String(raw || "[]"));
    if (!Array.isArray(arr)) return [];
    return arr.map((v) => String(v ?? "").trim()).filter(Boolean);
  } catch {
    return [];
  }
}

/** 迁移任务涉及的账号与浏览器环境信息（不含 Cookie 迁移包）。 */
async function migrationAccountDetails(
  db: D1Database,
  userId: number,
  accountIds: number[],
): Promise<
  Array<{
    server_account_id: number;
    env_id: string;
    platform: string;
    name: string;
    handle: string;
    page_url: string;
    external_id: string;
    status: string;
    account: Record<string, unknown>;
    env: ReturnType<typeof envPublic> | null;
  }>
> {
  const out: Array<{
    server_account_id: number;
    env_id: string;
    platform: string;
    name: string;
    handle: string;
    page_url: string;
    external_id: string;
    status: string;
    account: Record<string, unknown>;
    env: ReturnType<typeof envPublic> | null;
  }> = [];
  for (const id of accountIds) {
    const account = await db
      .prepare(
        "SELECT id,platform,name,handle,page_url,external_id,status,source_account_id,machine,assigned_machine" +
          " FROM accounts WHERE user_id=? AND id=?",
      )
      .bind(userId, id)
      .first<{
        id: number;
        platform: string;
        name: string;
        handle: string | null;
        page_url: string | null;
        external_id: string | null;
        status: string;
        source_account_id: number | null;
        machine: string | null;
        assigned_machine: string | null;
      }>();
    if (!account) continue;
    const env = await db
      .prepare(
        "SELECT * FROM browser_envs WHERE user_id=? AND account_id=? AND status<>'retired' ORDER BY id DESC LIMIT 1",
      )
      .bind(userId, id)
      .first<BrowserEnv>();
    out.push({
      server_account_id: account.id,
      env_id: env?.env_id || "",
      platform: account.platform,
      name: account.name,
      handle: account.handle || "",
      page_url: account.page_url || "",
      external_id: account.external_id || "",
      status: account.status,
      account: { ...account },
      env: env ? envPublic(env) : null,
    });
  }
  return out;
}

/** 客户端轮询跨机器迁移任务：源机导出、目标机导入、源机完成后清理。 */
app.get("/api/agent/migrations", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证查询迁移任务" }, 401);
  await touchClient(c, client);
  const machine = client.machine;
  const db = c.env.DB;
  const rows = await db
    .prepare(
      "SELECT * FROM env_migrations WHERE user_id=? AND (source_machine=? OR target_machine=?)" +
        " AND (status IN ('pending_source','ready_target')" +
        "   OR (status='done' AND source_machine=? AND source_cleaned_at=''))" +
        " ORDER BY id LIMIT 20",
    )
    .bind(user.id, machine, machine, machine)
    .all<EnvMigrationRow>();
  const tasks: Array<Record<string, unknown>> = [];
  for (const m of rows.results) {
    let role = "";
    if (m.status === "pending_source" && m.source_machine === machine) role = "source";
    else if (m.status === "ready_target" && m.target_machine === machine) role = "target";
    else if (m.status === "done" && m.source_machine === machine && !m.source_cleaned_at) role = "cleanup";
    else continue;
    const accountIds = parseIdList(m.account_ids);
    const accounts =
      role === "cleanup"
        ? accountIds.map((id) => ({ server_account_id: id }))
        : await migrationAccountDetails(db, user.id, accountIds);
    tasks.push({
      id: m.id,
      role,
      status: m.status,
      source_machine: m.source_machine,
      target_machine: m.target_machine,
      accounts,
      error: m.error || "",
      created_at: m.created_at,
    });
  }
  return c.json({ ok: true, machine, tasks });
});

/** 源机器上传导出的 Cookie 迁移包（仅账号登录态，指纹仍在服务端冻结）。 */
app.post("/api/agent/migrations/:id/package", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证上传迁移包" }, 401);
  const id = Number(c.req.param("id"));
  const db = c.env.DB;
  const m = await db
    .prepare("SELECT * FROM env_migrations WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<EnvMigrationRow>();
  if (!m) return c.json({ error: "迁移任务不存在" }, 404);
  if (m.source_machine !== client.machine) return c.json({ error: "只有源机器可以上传迁移包" }, 403);
  // 允许在 ready_target 状态重复上传：上一次响应可能因网络/边缘 503 丢失，重试不应被判为冲突
  const canUpload = m.status === "pending_source" || m.status === "ready_target";
  if (!canUpload) return c.json({ error: `当前状态不可上传：${m.status}` }, 409);
  const body = (await c.req.json().catch(() => ({}))) as {
    accounts?: Array<{ server_account_id?: number; env_id?: string; cookies?: unknown }>;
  };
  const incoming = Array.isArray(body.accounts) ? body.accounts : [];
  const accountIds = parseIdList(m.account_ids);
  const details = await migrationAccountDetails(db, user.id, accountIds);
  const expected = new Map(details.map((d) => [d.server_account_id, d.env_id]));
  const packed: Array<{ server_account_id: number; env_id: string; cookies: unknown[] }> = [];
  for (const acc of incoming) {
    const sid = Number(acc.server_account_id || 0);
    const envId = String(acc.env_id || "").trim();
    const expEnv = expected.get(sid);
    if (!expEnv || !envId || expEnv !== envId) {
      return c.json({ error: `迁移账号 #${sid} 与环境不匹配` }, 400);
    }
    const cookies = Array.isArray(acc.cookies) ? acc.cookies : [];
    if (!cookies.length) return c.json({ error: `账号 #${sid} 未导出到有效登录 Cookie` }, 400);
    packed.push({ server_account_id: sid, env_id: envId, cookies });
  }
  if (packed.length !== expected.size) {
    return c.json({ error: "导出的账号不完整，请确认源机器本地数据齐全" }, 400);
  }
  const raw = JSON.stringify({ version: 1, accounts: packed });
  if (raw.length > 800_000) {
    return c.json({ error: "迁移包超过 800KB，账号过多请分批迁移" }, 413);
  }
  const now = nowTs();
  // 迁移状态与环境归属必须一起落地，避免只写了一半导致源机/目标机都认为环境归自己
  const stmts = [
    db
      .prepare(
        "UPDATE env_migrations SET package_json=?, package_bytes=?, status='ready_target', error='', updated_at=?" +
          " WHERE user_id=? AND id=? AND status IN ('pending_source','ready_target')",
      )
      .bind(raw, raw.length, now, user.id, id),
    ...packed.map((acc) =>
      db
        .prepare(
          "UPDATE browser_envs SET machine_id=?, lease_machine='', lease_token='', lease_until='', updated_at=?" +
            " WHERE user_id=? AND env_id=?",
        )
        .bind(m.target_machine, now, user.id, acc.env_id),
    ),
  ];
  const updates = await db.batch(stmts);
  if (!updates[0]?.meta.changes) return c.json({ error: "迁移状态已变化，请刷新重试" }, 409);
  await audit(c, "env_migration_exported", `migration:${id}`, `${m.source_machine} → ${m.target_machine}`);
  return c.json({ ok: true, id, status: "ready_target", accounts: packed.length });
});

/** 目标机器下载迁移包（账号信息 + 冻结环境元数据 + Cookie）。 */
app.get("/api/agent/migrations/:id/package", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证下载迁移包" }, 401);
  const id = Number(c.req.param("id"));
  const db = c.env.DB;
  const m = await db
    .prepare("SELECT * FROM env_migrations WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<EnvMigrationRow>();
  if (!m) return c.json({ error: "迁移任务不存在" }, 404);
  if (m.target_machine !== client.machine) return c.json({ error: "只有目标机器可以下载迁移包" }, 403);
  if (m.status !== "ready_target") return c.json({ error: `当前状态不可导入：${m.status}` }, 409);
  let pkg: { accounts?: Array<{ server_account_id?: number; env_id?: string; cookies?: unknown[] }> } = {};
  try {
    pkg = JSON.parse(m.package_json || "{}");
  } catch {
    return c.json({ error: "迁移包损坏" }, 500);
  }
  const cookiesByKey = new Map<string, unknown[]>();
  for (const acc of pkg.accounts || []) {
    cookiesByKey.set(`${Number(acc.server_account_id || 0)}|${String(acc.env_id || "")}`, acc.cookies || []);
  }
  const details = await migrationAccountDetails(db, user.id, parseIdList(m.account_ids));
  return c.json({
    ok: true,
    id: m.id,
    source_machine: m.source_machine,
    target_machine: m.target_machine,
    accounts: details.map((d) => ({
      ...d,
      cookies: cookiesByKey.get(`${d.server_account_id}|${d.env_id}`) || [],
    })),
  });
});

/** 目标机器导入成功：切换账号归属机器、解除迁移暂停并结束任务。 */
app.post("/api/agent/migrations/:id/target-done", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证确认迁移" }, 401);
  const id = Number(c.req.param("id"));
  const db = c.env.DB;
  const m = await db
    .prepare("SELECT * FROM env_migrations WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<EnvMigrationRow>();
  if (!m) return c.json({ error: "迁移任务不存在" }, 404);
  if (m.target_machine !== client.machine) return c.json({ error: "只有目标机器可以确认导入" }, 403);
  // 目标机已确认过（上一次响应丢失后重试）：直接返回成功，避免重复切换
  if (m.status === "done") return c.json({ ok: true, id, status: "done", repeated: true });
  if (m.status !== "ready_target") return c.json({ error: `当前状态不可确认：${m.status}` }, 409);
  const now = nowTs();
  const accountIds = parseIdList(m.account_ids);
  const accountRows = await db
    .prepare("SELECT id,platform FROM accounts WHERE user_id=?")
    .bind(user.id)
    .all<{ id: number; platform: string }>();
  const platformById = new Map(accountRows.results.map((row) => [row.id, row.platform]));
  const stmts: D1PreparedStatement[] = [];
  for (const aid of accountIds) {
    const platform = platformById.get(aid);
    if (!platform) continue;
    if (platform === "facebook_profile") {
      stmts.push(
        db
          .prepare(
            "UPDATE accounts SET machine=?, assigned_machine=?, paused_until='', pause_reason=''" +
              " WHERE user_id=? AND id=?",
          )
          .bind(m.target_machine, m.target_machine, user.id, aid),
      );
    } else {
      stmts.push(
        db
          .prepare(
            "UPDATE accounts SET machine=?, assigned_machine='', paused_until='', pause_reason=''" +
              " WHERE user_id=? AND id=?",
          )
          .bind(m.target_machine, user.id, aid),
      );
    }
  }
  for (const envId of parseStrList(m.env_ids)) {
    stmts.push(
      db
        .prepare(
          "UPDATE browser_envs SET machine_id=?, status=CASE WHEN status='pending_migration' THEN 'active' ELSE status END," +
            " lease_machine='', lease_token='', lease_until='', updated_at=?" +
            " WHERE user_id=? AND env_id=?",
        )
        .bind(m.target_machine, now, user.id, envId),
    );
  }
  stmts.push(
    db
      .prepare("UPDATE env_migrations SET status='done', error='', updated_at=? WHERE user_id=? AND id=?")
      .bind(now, user.id, id),
  );
  // 账号归属、环境归属与任务状态一次性提交，避免部分成功造成两边都记录旧机器
  await db.batch(stmts);
  await audit(
    c,
    "env_migration_done",
    `migration:${id}`,
    `账号 ${accountIds.map((x) => `#${x}`).join(",")} 已迁移 ${m.source_machine} → ${m.target_machine}`,
  );
  return c.json({ ok: true, id, status: "done" });
});

/** 迁移失败：解除迁移暂停、恢复原机器归属，保留源机本地数据。 */
app.post("/api/agent/migrations/:id/fail", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证上报迁移失败" }, 401);
  const id = Number(c.req.param("id"));
  const body = (await c.req.json().catch(() => ({}))) as { error?: string };
  const db = c.env.DB;
  const m = await db
    .prepare("SELECT * FROM env_migrations WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<EnvMigrationRow>();
  if (!m) return c.json({ error: "迁移任务不存在" }, 404);
  if (client.machine !== m.source_machine && client.machine !== m.target_machine) {
    return c.json({ error: "只有源机器或目标机器可以上报失败" }, 403);
  }
  if (!["pending_source", "ready_target"].includes(m.status)) {
    return c.json({ ok: true, status: m.status });
  }
  const now = nowTs();
  const error = String(body.error || "迁移失败").slice(0, 500);
  const stmts: D1PreparedStatement[] = [];
  for (const aid of parseIdList(m.account_ids)) {
    stmts.push(
      db
        .prepare("UPDATE accounts SET paused_until='', pause_reason='' WHERE user_id=? AND id=?")
        .bind(user.id, aid),
    );
  }
  for (const envId of parseStrList(m.env_ids)) {
    stmts.push(
      db
        .prepare(
          "UPDATE browser_envs SET machine_id=?, lease_machine='', lease_token='', lease_until='', updated_at=?" +
            " WHERE user_id=? AND env_id=?",
        )
        .bind(m.source_machine, now, user.id, envId),
    );
  }
  stmts.push(
    db
      .prepare("UPDATE env_migrations SET status='failed', error=?, updated_at=? WHERE user_id=? AND id=?")
      .bind(error, now, user.id, id),
  );
  await db.batch(stmts);
  await audit(c, "env_migration_failed", `migration:${id}`, error);
  return c.json({ ok: true, id, status: "failed" });
});

/** 源机器完成本地旧环境清理后确认。 */
app.post("/api/agent/migrations/:id/source-cleaned", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证确认清理" }, 401);
  const id = Number(c.req.param("id"));
  const db = c.env.DB;
  const m = await db
    .prepare("SELECT * FROM env_migrations WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<EnvMigrationRow>();
  if (!m) return c.json({ error: "迁移任务不存在" }, 404);
  if (m.source_machine !== client.machine) return c.json({ error: "只有源机器可以确认清理" }, 403);
  if (m.status !== "done") return c.json({ error: `当前状态不可清理：${m.status}` }, 409);
  await db
    .prepare("UPDATE env_migrations SET source_cleaned_at=?, updated_at=? WHERE user_id=? AND id=?")
    .bind(nowTs(), nowTs(), user.id, id)
    .run();
  return c.json({ ok: true, id });
});

/** 申请或复用账号的全局浏览器环境（一账号一环境）。 */
app.post("/api/agent/envs/ensure", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证申请浏览器环境" }, 401);
  await touchClient(c, client);
  const body = (await c.req.json().catch(() => ({}))) as {
    platform?: string;
    account_id?: number;
    page_url?: string;
    uid?: string;
    external_id?: string;
    name?: string;
    env_id?: string;
    legacy_fingerprint?: unknown;
    egress_region?: string;
  };
  const db = c.env.DB;
  const rawPlatform = (body.platform ?? "facebook_profile").trim() || "facebook_profile";
  let platform = envPlatformOf(rawPlatform);
  let accountId = Number(body.account_id || 0);
  const region = (body.egress_region ?? "").trim() || requestRegion(c);
  // 未指定 account_id 时，按客户端提供的 uid / 主页链接匹配服务端已有账号，
  // 让旧账号首次升级时直接绑定到已有的服务端账号，而不是生成无主环境。
  if (!accountId) {
    const pageUrl = normalizeProfileUrl(body.page_url ?? "");
    const uid = (body.uid ?? body.external_id ?? "").trim();
    let found: { id: number; platform: string } | null = null;
    if (platform === "facebook_profile" && uid) {
      found = await db
        .prepare(
          "SELECT id, platform FROM accounts WHERE user_id=? AND platform='facebook_profile'" +
            " AND (external_id=? OR page_url LIKE ? OR page_url LIKE ?) ORDER BY id LIMIT 1",
        )
        .bind(user.id, uid, `%id=${uid}`, `%id=${uid}&%`)
        .first<{ id: number; platform: string }>();
    }
    if (!found && pageUrl) {
      found = await db
        .prepare(
          "SELECT id, platform FROM accounts WHERE user_id=? AND platform IN ('facebook','facebook_page','facebook_profile')" +
            " AND lower(rtrim(COALESCE(page_url,''),'/'))=lower(rtrim(?,'/')) ORDER BY id LIMIT 1",
        )
        .bind(user.id, pageUrl)
        .first<{ id: number; platform: string }>();
    }
    if (found) {
      accountId = found.id;
      platform = envPlatformOf(found.platform);
    }
  }
  let env: BrowserEnv | null = null;
  if (accountId) {
    const acc = await db
      .prepare("SELECT id, platform FROM accounts WHERE user_id=? AND id=?")
      .bind(user.id, accountId)
      .first<{ id: number; platform: string }>();
    if (!acc) return c.json({ error: "账号不存在" }, 404);
    platform = envPlatformOf(acc.platform);
    env = await ensureBrowserEnv(db, user.id, accountId, platform, client.machine, {
      legacyFingerprint: body.legacy_fingerprint,
      egressRegion: region,
    });
  } else {
    env = await ensureBrowserEnv(db, user.id, null, platform, client.machine, {
      legacyFingerprint: body.legacy_fingerprint,
      egressRegion: region,
    });
  }
  return c.json({ ok: true, env: envPublic(env) });
});

/** 申请环境租约（同一环境同一时间只允许一台机器使用）。 */
app.post("/api/agent/envs/:env_id/lease", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证申请环境租约" }, 401);
  await touchClient(c, client);
  const envId = c.req.param("env_id");
  const res = await acquireEnvLease(c.env.DB, user.id, envId, client.machine);
  if (!res.ok) {
    return c.json(
      {
        ok: false,
        error: res.error ?? "环境正被占用",
        lease_machine: res.env?.lease_machine ?? "",
        lease_until: res.env?.lease_until ?? "",
      },
      (res.status ?? 409) as 404 | 409,
    );
  }
  return c.json({
    ok: true,
    env_id: envId,
    machine_id: client.machine,
    lease_token: res.env?.lease_token ?? "",
    lease_until: res.env?.lease_until ?? "",
  });
});

/** 环境租约续期。 */
app.post("/api/agent/envs/:env_id/heartbeat", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证续租" }, 401);
  const body = (await c.req.json().catch(() => ({}))) as { lease_token?: string };
  const res = await heartbeatEnvLease(
    c.env.DB,
    user.id,
    c.req.param("env_id"),
    client.machine,
    (body.lease_token ?? "").trim(),
  );
  if (!res.ok) return c.json({ ok: false, error: res.error ?? "租约已失效" }, (res.status ?? 409) as 404 | 409);
  return c.json({ ok: true, lease_until: res.env?.lease_until ?? "" });
});

/** 释放环境租约。 */
app.post("/api/agent/envs/:env_id/release", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证释放租约" }, 401);
  const body = (await c.req.json().catch(() => ({}))) as { lease_token?: string };
  const res = await releaseEnvLease(
    c.env.DB,
    user.id,
    c.req.param("env_id"),
    client.machine,
    (body.lease_token ?? "").trim(),
  );
  return c.json({ ok: res.ok, error: res.ok ? "" : res.error ?? "租约不存在或已失效" });
});

// ---------------------------------------------------------------- 服务端导入账号自动下发
/** 账号异常是否属于登录态/风控问题：需要转人工处理，不再自动重试。 */
const AUTH_FAIL_RE =
  /登录|登入|login|checkpoint|two[_-]?step|验证码|身份验证|账号被停用|账户被停用|被封|环境未登录|扫码|qr\s*code|scan the qr|logged in on your phone|session expired/i;
const AUTH_ERROR_KINDS = new Set([
  "checkpoint",
  "login_required",
  "cookie_invalid",
  "banned",
  "twofa_required",
  "needs_human",
  "manual",
]);
const isAuthFailureText = (text: string): boolean => Boolean(text) && AUTH_FAIL_RE.test(text);
// 发布时命中 FB 临时限制/风控提示：与登录失效一样转人工处理，停止继续下发任务
const BLOCK_FAIL_RE =
  /temporarily\s+blocked|going\s+too\s+fast|misusing\s+this\s+feature|被临时限制|临时限制|暂时.{0,4}(?:封锁|封禁|屏蔽|限制)|风控限制/i;
const isBlockFailureText = (text: string): boolean => Boolean(text) && BLOCK_FAIL_RE.test(text);
// 发布前检查找不到主页发布框/发布入口：不上传发布，主页转人工检查
const PAGE_ENTRY_FAIL_RE =
  /未找到主页发布框|找不到主页发布框|未找到主页发布入口|没有.{0,8}建立\s*Reel.{0,4}入口|未找到照片\/视频按钮|无法进入批量上传|批量上传页没有接收视频文件|未找到\s*Reel\s*视频上传入口/i;
const isPageEntryFailureText = (text: string): boolean =>
  Boolean(text) && PAGE_ENTRY_FAIL_RE.test(text);
// 迁移/换机器后会话失效：主页被踢回个人首页、内容不可访问，或 Cookie 仍在但 FB 要求重新验证
const SESSION_INVALID_RE =
  /主页身份失效|登录态校验失败|跳回个人首页|主页内容不可访问|content isn't available|this content is not available|isn't available right now/i;
const isSessionInvalidText = (text: string): boolean =>
  Boolean(text) && SESSION_INVALID_RE.test(text);
// 同源个人号风控联动暂停时长：临时限制/验证类 24 小时，普通登录失效 60 分钟
const SOURCE_RISK_PAUSE_MINUTES = 24 * 60;
const SOURCE_LOGIN_PAUSE_MINUTES = 60;
const RISK_VERIFY_RE = /验证|checkpoint|security|身份|风控|受限|停用|被封|封锁|封禁/i;

/**
 * 同来源个人号下的某个主页出现风控/登录异常时，暂停同源其他启用中主页继续接任务。
 * 返回被暂停的主页列表（供审计/告警），暂停原因写入 pause_reason 供看板展示。
 */
async function pauseSameSourcePages(
  db: D1Database,
  userId: number,
  failedAccountId: number,
  failedReason: string,
  minutes: number,
): Promise<{ sourceId: number; paused: Array<{ id: number; name: string }> }> {
  const failed = await db
    .prepare("SELECT COALESCE(source_account_id,0) AS source_account_id FROM accounts WHERE user_id=? AND id=?")
    .bind(userId, failedAccountId)
    .first<{ source_account_id: number }>();
  const sourceId = Number(failed?.source_account_id || 0);
  if (!sourceId) return { sourceId: 0, paused: [] };
  const siblings = await db
    .prepare(
      "SELECT id,name FROM accounts WHERE user_id=? AND platform='facebook' AND source_account_id=?" +
        " AND id<>? AND status='active' ORDER BY id",
    )
    .bind(userId, sourceId, failedAccountId)
    .all<{ id: number; name: string }>();
  if (!siblings.results.length) return { sourceId, paused: [] };
  const until = tsPlusMinutes(minutes);
  const reason = `同源个人号 #${sourceId} 风控联动暂停（主页 #${failedAccountId} ${failedReason}）`.slice(0, 180);
  for (const row of siblings.results) {
    await db
      .prepare(
        "UPDATE accounts SET paused_until=?, pause_reason=?" +
          " WHERE user_id=? AND id=? AND status='active'",
      )
      .bind(until, reason, userId, row.id)
      .run();
  }
  return { sourceId, paused: siblings.results };
}

/** 北京时间字符串 → 毫秒时间戳对应的北京秒级字符串。 */
function beijingTsOf(ms: number): string {
  return new Date(ms + 8 * 3600_000).toISOString().slice(0, 19).replace("T", " ");
}

/**
 * 客户端领取服务端导入的 FB 账号：只取分配给本机或未分配的待下发账号，
 * 领取后置为 provisioning 并加 15 分钟租约，凭证明文仅通过 HTTPS 返回给该机器。
 */
app.get("/api/agent/provision", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请升级客户端，改用机器凭证领取下发账号" }, 401);
  await touchClient(c, client);
  const db = c.env.DB;
  const machine = client.machine;
  const limit = Math.max(1, Math.min(Number(c.req.query("limit") ?? 1) || 1, 3));
  const now = tsPlusMinutes(0);
  const lease = tsPlusMinutes(15);

  // 回收超时未回传的下发租约；连续 3 次超时转人工处理
  const stale = await db
    .prepare(
      "SELECT id, provision_attempts FROM accounts WHERE user_id=? AND status='provisioning'" +
        " AND datetime(provision_lease_until) < datetime(?)",
    )
    .bind(user.id, now)
    .all<{ id: number; provision_attempts: number }>();
  for (const row of stale.results) {
    const attempts = Number(row.provision_attempts ?? 0);
    if (attempts >= 3) {
      await db
        .prepare(
          "UPDATE accounts SET status='manual', provision_lease_until='', last_error=?," +
            " manual_note=? WHERE user_id=? AND id=?",
        )
        .bind("客户端连续 3 次未回传下发结果", "下发超时，需人工处理", user.id, row.id)
        .run();
      await db
        .prepare(
          "UPDATE fb_credentials SET verify_state='failed', verify_note=?, updated_at=?" +
            " WHERE user_id=? AND account_id=?",
        )
        .bind("下发超时未回传", nowTs(), user.id, row.id)
        .run();
      await sendAlert(
        c.env,
        user.id,
        "fail",
        `【账号下发超时】账号 #${row.id} 连续 3 次未收到客户端回传，已转待人工处理。`,
      );
    } else {
      await db
        .prepare(
          "UPDATE accounts SET status='pending', provision_lease_until='', last_error=?" +
            " WHERE user_id=? AND id=?",
        )
        .bind("客户端超时未回传，已自动重排", user.id, row.id)
        .run();
    }
  }

  // 待分配池先按当天额度尝试分配；机器只能领取明确分配给本机的账号，不能自助抢占未分配账号
  try {
    await assignPendingProfiles(db, user.id);
  } catch (err) {
    console.error("assign pending profiles failed", user.id, err);
  }
  const candidates = await db
    .prepare(
      "SELECT a.id FROM accounts a JOIN fb_credentials cr" +
        " ON cr.account_id=a.id AND cr.user_id=a.user_id" +
        " WHERE a.user_id=? AND a.platform='facebook_profile' AND a.status='pending'" +
        " AND a.assigned_machine=? ORDER BY a.id LIMIT ?",
    )
    .bind(user.id, machine, limit)
    .all<{ id: number }>();

  const items: Array<{
    id: number;
    uid: string;
    email: string;
    password: string;
    twofa: string;
    cookie: string;
    name: string;
    env_id: string;
    fingerprint_version: number;
    fingerprint_json: unknown;
    env: unknown;
  }> = [];
  for (const cand of candidates.results) {
    const res = await db
      .prepare(
        "UPDATE accounts SET status='provisioning', assigned_machine=?, provision_lease_until=?," +
          " provision_attempts=provision_attempts+1, last_error=''" +
          " WHERE user_id=? AND id=? AND status='pending'",
      )
      .bind(machine, lease, user.id, cand.id)
      .run();
    if (!res.meta.changes) continue;
    const acc = await db
      .prepare("SELECT id, name FROM accounts WHERE user_id=? AND id=?")
      .bind(user.id, cand.id)
      .first<{ id: number; name: string }>();
    const cred = await db
      .prepare(
        "SELECT fb_uid, email, password_enc, twofa_enc, cookie_enc FROM fb_credentials" +
          " WHERE user_id=? AND account_id=?",
      )
      .bind(user.id, cand.id)
      .first<{
        fb_uid: string;
        email: string;
        password_enc: string;
        twofa_enc: string;
        cookie_enc: string;
      }>();
    if (!cred) {
      await db
        .prepare(
          "UPDATE accounts SET status='manual', provision_lease_until='', last_error=?, manual_note=?" +
            " WHERE user_id=? AND id=?",
        )
        .bind("缺少凭证记录", "请重新导入账号凭证", user.id, cand.id)
        .run();
      continue;
    }
    try {
      const [password, twofa, cookie] = await Promise.all([
        decryptCred(c.env, cred.password_enc),
        decryptCred(c.env, cred.twofa_enc),
        decryptCred(c.env, cred.cookie_enc),
      ]);
      // 没有 Cookie 时允许下发，由客户端用账号密码 + 2FA 自动登录获取登录态
      if (!cookie && !password) throw new Error("Cookie 与密码都为空，无法下发");
      const env = await ensureBrowserEnv(
        db,
        user.id,
        cand.id,
        "facebook_profile",
        machine,
        { egressRegion: requestRegion(c) },
      );
      const envInfo = envPublic(env);
      items.push({
        id: cand.id,
        uid: cred.fb_uid,
        email: cred.email || "",
        password,
        twofa,
        cookie,
        name: acc?.name || "",
        env_id: envInfo.env_id,
        fingerprint_version: envInfo.fingerprint_version,
        fingerprint_json: envInfo.fingerprint_json,
        env: envInfo,
      });
      await audit(
        c,
        "account_provision_push",
        `account:${cand.id}`,
        `uid 尾号 ${cred.fb_uid.slice(-4)} → ${machine}`,
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      await db
        .prepare(
          "UPDATE accounts SET status='manual', provision_lease_until='', last_error=?, manual_note=?" +
            " WHERE user_id=? AND id=?",
        )
        .bind(`凭证解密失败：${msg}`, "请检查服务端 CRED_KEY 或重新导入凭证", user.id, cand.id)
        .run();
      await db
        .prepare(
          "UPDATE fb_credentials SET verify_state='failed', verify_note=?, updated_at=?" +
            " WHERE user_id=? AND account_id=?",
        )
        .bind("凭证解密失败", nowTs(), user.id, cand.id)
        .run();
      await sendAlert(
        c.env,
        user.id,
        "fail",
        `【账号下发失败】账号 #${cand.id} 凭证解密失败：${msg}`,
      );
    }
  }
  return c.json({ ok: true, items });
});

/** 客户端回传服务端下发账号的校验结果：成功激活；登录/风控异常转人工；网络类最多重试 3 次。 */
app.post("/api/agent/provision/:id/result", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请升级客户端，改用机器凭证回传" }, 401);
  await touchClient(c, client);
  const machine = client.machine;
  const id = Number(c.req.param("id"));
  if (!Number.isFinite(id)) return c.json({ error: "账号 ID 无效" }, 400);
  const body = (await c.req.json().catch(() => ({}))) as {
    ok?: boolean;
    name?: string;
    page_url?: string;
    handle?: string;
    error_kind?: string;
    error?: string;
  };
  const db = c.env.DB;
  const acc = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=? AND platform='facebook_profile'")
    .bind(user.id, id)
    .first<Account>();
  if (!acc) return c.json({ error: "账号不存在" }, 404);
  const ownerMachine = (acc.assigned_machine || acc.machine || "").trim();
  if (ownerMachine && ownerMachine !== machine) {
    return c.json({ error: "该账号未分配给当前机器" }, 403);
  }
  const now = nowTs();
  if (body.ok) {
    const rawPageUrl = (body.page_url ?? "").trim();
    const pageUrl = normalizeProfileUrl(rawPageUrl);
    if (isBadFbUrl(pageUrl)) {
      const message = "登录态校验未通过：个人主页链接为登录/安全验证页（checkpoint/login）";
      await db
        .prepare(
          "UPDATE accounts SET status='manual', last_error=?, manual_note=?, provision_lease_until=''" +
            " WHERE user_id=? AND id=?",
        )
        .bind(message, `待人工处理：${message}`, user.id, id)
        .run();
      await db
        .prepare(
          "UPDATE fb_credentials SET verify_state='failed', verify_note=?, updated_at=?" +
            " WHERE user_id=? AND account_id=?",
        )
        .bind(message, now, user.id, id)
        .run();
      await audit(c, "account_manual", `account:${id}`, message);
      await sendAlert(
        c.env,
        user.id,
        "fail",
        `【账号待人工处理】账号 #${id}（${acc.name}）${message}，原始链接：${clipText(rawPageUrl, 150)}`,
      );
      return c.json({ ok: true, status: "manual" });
    }
    const name = cleanFbAccountName(body.name ?? "");
    const handle = clipText(body.handle, 200);
    await db
      .prepare(
        "UPDATE accounts SET status='active', page_auto=1, machine=?, assigned_machine=?," +
          " name=CASE WHEN ?<>'' THEN ? ELSE name END," +
          " handle=CASE WHEN ?<>'' THEN ? ELSE handle END," +
          " page_url=CASE WHEN ?<>'' THEN ? ELSE page_url END," +
          " last_error='', manual_note='', provision_lease_until='', provision_attempts=0" +
          " WHERE user_id=? AND id=?",
      )
      .bind(machine, machine, name, name, handle, handle, pageUrl, pageUrl, user.id, id)
      .run();
    await db
      .prepare(
        "UPDATE fb_credentials SET verify_state='active', verify_note='', updated_at=?" +
          " WHERE user_id=? AND account_id=?",
      )
      .bind(now, user.id, id)
      .run();
    const env = await ensureBrowserEnv(db, user.id, id, "facebook_profile", machine, {
      egressRegion: requestRegion(c),
    });
    await audit(c, "account_provisioned", `account:${id}`, `${name} ${pageUrl} @ ${machine}`);
    return c.json({ ok: true, status: "active", env: envPublic(env) });
  }
  const kind = clipText(body.error_kind, 32) || "other";
  const message = clipText(body.error, 300) || "账号校验失败";
  const attempts = Number(acc.provision_attempts ?? 0);
  if (AUTH_ERROR_KINDS.has(kind) || isAuthFailureText(message)) {
    await db
      .prepare(
        "UPDATE accounts SET status='manual', last_error=?, manual_note=?, provision_lease_until=''" +
          " WHERE user_id=? AND id=?",
      )
      .bind(message, `待人工处理：${message}`, user.id, id)
      .run();
    await db
      .prepare(
        "UPDATE fb_credentials SET verify_state='failed', verify_note=?, updated_at=?" +
          " WHERE user_id=? AND account_id=?",
      )
      .bind(message, now, user.id, id)
      .run();
    await audit(c, "account_manual", `account:${id}`, `${kind}: ${message}`);
    await sendAlert(
      c.env,
      user.id,
      "fail",
      `【账号待人工处理】账号 #${id}（${acc.name}）下发校验失败：${message}`,
    );
    return c.json({ ok: true, status: "manual" });
  }
  if (attempts >= 3) {
    await db
      .prepare(
        "UPDATE accounts SET status='manual', last_error=?, manual_note=?, provision_lease_until=''" +
          " WHERE user_id=? AND id=?",
      )
      .bind(message, `连续 ${attempts} 次下发失败：${message}`, user.id, id)
      .run();
    await db
      .prepare(
        "UPDATE fb_credentials SET verify_state='failed', verify_note=?, updated_at=?" +
          " WHERE user_id=? AND account_id=?",
      )
      .bind(message, now, user.id, id)
      .run();
    await audit(c, "account_manual", `account:${id}`, `${kind}: ${message}`);
    await sendAlert(
      c.env,
      user.id,
      "fail",
      `【账号待人工处理】账号 #${id}（${acc.name}）连续 ${attempts} 次下发失败：${message}`,
    );
    return c.json({ ok: true, status: "manual" });
  }
  await db
    .prepare(
      "UPDATE accounts SET status='pending', last_error=?, provision_lease_until=''," +
        " manual_note='' WHERE user_id=? AND id=?",
    )
    .bind(message, user.id, id)
    .run();
  await db
    .prepare(
      "UPDATE fb_credentials SET verify_state='pending', verify_note=?, updated_at=?" +
        " WHERE user_id=? AND account_id=?",
    )
    .bind(message, now, user.id, id)
    .run();
  await audit(c, "account_provision_retry", `account:${id}`, `${kind}: ${message}`);
  return c.json({ ok: true, status: "pending", attempts });
});

/** 客户端重新登录 FB 后回传新 Cookie：更新加密凭证并恢复账号可用状态。 */
app.post("/api/agent/accounts/:id/cookie", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请升级客户端，改用机器凭证回传" }, 401);
  await touchClient(c, client);
  const id = Number(c.req.param("id"));
  if (!Number.isFinite(id)) return c.json({ error: "账号 ID 无效" }, 400);
  const body = (await c.req.json().catch(() => ({}))) as {
    cookie?: string;
    fb_uid?: string;
  };
  const cookie = (body.cookie ?? "").trim();
  if (!cookie) return c.json({ error: "Cookie 为空" }, 400);
  if (!/(?:^|;\s*)c_user=\d+/.test(cookie) || !/(?:^|;\s*)xs=/.test(cookie)) {
    return c.json({ error: "Cookie 缺少 c_user 或 xs，不是有效登录态" }, 400);
  }
  const db = c.env.DB;
  const acc = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<Account>();
  if (!acc) return c.json({ error: "账号不存在" }, 404);
  const ownerMachine = (acc.assigned_machine || acc.machine || "").trim();
  if (ownerMachine && ownerMachine !== client.machine) {
    return c.json({ error: "该账号未分配给当前机器" }, 403);
  }
  const now = nowTs();
  const uid =
    (body.fb_uid ?? "").trim() ||
    (/(?:^|;\s*)c_user=(\d+)/.exec(cookie)?.[1] ?? "") ||
    (acc.external_id ?? "").trim();
  const cookieEnc = await encryptCred(c.env, cookie);
  const exists = await db
    .prepare("SELECT account_id FROM fb_credentials WHERE user_id=? AND account_id=?")
    .bind(user.id, id)
    .first<{ account_id: number }>();
  if (exists) {
    await db
      .prepare(
        "UPDATE fb_credentials SET cookie_enc=?, verify_state='ok', verify_note='', updated_at=?" +
          " WHERE user_id=? AND account_id=?",
      )
      .bind(cookieEnc, now, user.id, id)
      .run();
  } else {
    await db
      .prepare(
        "INSERT INTO fb_credentials(user_id,account_id,fb_uid,email,password_enc,twofa_enc,cookie_enc," +
          "verify_state,verify_note,created_at,updated_at) VALUES(?,?,?,'','','',?,'ok','',?,?)",
      )
      .bind(user.id, id, uid, cookieEnc, now, now)
      .run();
  }
  await db
    .prepare(
      "UPDATE accounts SET status='active', last_error='', manual_note='', fail_streak=0," +
        " paused_until='', pause_reason='' WHERE user_id=? AND id=?",
    )
    .bind(user.id, id)
    .run();
  await audit(c, "account_cookie_refresh", `account:${id}`, `机器 ${client.machine} 重新登录并回传登录态`);
  return c.json({ ok: true, account_id: id });
});

/** 客户端回填「公共主页 → 所属个人号」关联：按主页链接把账号挂到个人号下。 */
app.post("/api/agent/accounts/:id/pages", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证访问" }, 401);
  await touchClient(c, client);
  const id = Number(c.req.param("id"));
  if (!Number.isFinite(id)) return c.json({ error: "账号 ID 无效" }, 400);
  const body = (await c.req.json().catch(() => ({}))) as {
    pages?: Array<{ name?: string; url?: string }>;
  };
  const db = c.env.DB;
  const owner = await db
    .prepare("SELECT id, platform FROM accounts WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<{ id: number; platform: string }>();
  if (!owner) return c.json({ error: "账号不存在" }, 404);
  if (owner.platform !== "facebook_profile") {
    return c.json({ error: "只有个人账号可以关联名下主页" }, 400);
  }
  const pages = Array.isArray(body.pages) ? body.pages : [];
  let linked = 0;
  const missing: string[] = [];
  for (const item of pages) {
    const url = normalizeProfileUrl(item?.url ?? "");
    if (!url) continue;
    const target = await db
      .prepare(
        "SELECT id FROM accounts WHERE user_id=? AND platform IN ('facebook','facebook_page')" +
          " AND lower(rtrim(COALESCE(page_url,''),'/'))=lower(rtrim(?,'/')) ORDER BY id LIMIT 1",
      )
      .bind(user.id, url)
      .first<{ id: number }>();
    if (!target || target.id === id) {
      missing.push(url);
      continue;
    }
    await db
      .prepare("UPDATE accounts SET source_account_id=? WHERE user_id=? AND id=?")
      .bind(id, user.id, target.id)
      .run();
    linked += 1;
  }
  await audit(c, "account_page_owner_backfill", `account:${id}`, `回填 ${linked} 个主页归属`);
  return c.json({ ok: true, linked, missing });
});

/** 客户端人工登录后恢复账号：按 uid 找到服务端导入账号并重新激活。 */
app.post("/api/agent/accounts/recover", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请升级客户端，改用机器凭证访问" }, 401);
  await touchClient(c, client);
  const body = (await c.req.json().catch(() => ({}))) as {
    uid?: string;
    name?: string;
    page_url?: string;
    handle?: string;
  };
  const uid = clipText(body.uid, 32);
  if (!/^\d{5,20}$/.test(uid)) return c.json({ error: "uid 格式不正确" }, 400);
  const db = c.env.DB;
  const cred = await db
    .prepare("SELECT account_id FROM fb_credentials WHERE user_id=? AND fb_uid=?")
    .bind(user.id, uid)
    .first<{ account_id: number }>();
  if (!cred) return c.json({ error: "未找到该 uid 对应的导入账号" }, 404);
  const acc = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(user.id, cred.account_id)
    .first<Account>();
  if (!acc) return c.json({ error: "账号不存在" }, 404);
  const countedStatuses = ["pending", "provisioning", "active"];
  const currentMachine = (acc.assigned_machine || "").trim();
  const alreadyCounted =
    countedStatuses.includes(acc.status || "") &&
    (currentMachine === client.machine || (!currentMachine && (acc.machine || "").trim() === client.machine));
  if (!alreadyCounted) {
    const pages = await activePagesOfProfile(db, user.id, acc.id);
    const cap = await getPublishMachineCapacity(db, user.id, client.machine);
    if (!cap) return c.json({ error: "当前机器不是发布程序机器，无法恢复账号" }, 409);
    const check = checkMachineCapacity(cap, { pages });
    if (!check.ok) return c.json({ error: check.reason ?? "机器容量不足，无法恢复账号" }, 409);
    const claim = await claimMachineIntakeSlot(db, user.id, client.machine, acc.id);
    if (!claim.ok) {
      return c.json({ error: "当前机器今日新接个人号额度已满（每台每天 1 个），无法恢复账号" }, 409);
    }
  }
  const name = cleanFbAccountName(body.name ?? "");
  const pageUrl = normalizeProfileUrl(body.page_url ?? "");
  const handle = clipText(body.handle, 200);
  await db
    .prepare(
      "UPDATE accounts SET status='active', page_auto=1, machine=?, assigned_machine=?," +
        " name=CASE WHEN ?<>'' THEN ? ELSE name END," +
        " handle=CASE WHEN ?<>'' THEN ? ELSE handle END," +
        " page_url=CASE WHEN ?<>'' THEN ? ELSE page_url END," +
        " last_error='', manual_note='', provision_lease_until='', provision_attempts=0" +
        " WHERE user_id=? AND id=?",
    )
    .bind(
      client.machine,
      client.machine,
      name,
      name,
      handle,
      handle,
      pageUrl,
      pageUrl,
      user.id,
      cred.account_id,
    )
    .run();
  await db
    .prepare(
      "UPDATE fb_credentials SET verify_state='active', verify_note='', updated_at=?" +
        " WHERE user_id=? AND account_id=?",
    )
    .bind(nowTs(), user.id, cred.account_id)
    .run();
  await audit(
    c,
    "account_recovered",
    `account:${cred.account_id}`,
    `uid 尾号 ${uid.slice(-4)} 人工登录后恢复 @ ${client.machine}`,
  );
  return c.json({ ok: true, account_id: cred.account_id });
});

/** 客户端拉取服务端账号状态（停用/待人工处理等），用于本地列表同步显示。 */
app.get("/api/agent/account-statuses", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证访问" }, 401);
  await touchClient(c, client);
  const rows = await c.env.DB.prepare(
    "SELECT id, platform, name, status, page_url, external_id," +
      " COALESCE(last_error,'') AS last_error, COALESCE(manual_note,'') AS manual_note" +
      " FROM accounts WHERE user_id=? ORDER BY id",
  )
    .bind(user.id)
    .all<{
      id: number;
      platform: string;
      name: string;
      status: string;
      page_url: string;
      external_id: string;
      last_error: string;
      manual_note: string;
    }>();
  return c.json({ accounts: rows.results });
});

/** 客户端拉取服务端已删除账号的删除指令（按机器维度的确认游标增量返回）。 */
app.get("/api/agent/deletions", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请升级客户端，改用机器凭证同步删除" }, 401);
  await touchClient(c, client);
  const db = c.env.DB;
  const ack = await db
    .prepare("SELECT last_id FROM client_deletion_acks WHERE client_id=?")
    .bind(client.id)
    .first<{ last_id: number }>();
  const after = Number(ack?.last_id ?? 0);
  const limit = Math.max(1, Math.min(Number(c.req.query("limit") ?? 100) || 100, 200));
  const rows = await db
    .prepare(
      "SELECT id,platform,name,page_url,external_id,fb_uid,deleted_at" +
        " FROM fb_deleted_accounts WHERE user_id=? AND id>? ORDER BY id LIMIT ?",
    )
    .bind(user.id, after, limit)
    .all<{
      id: number;
      platform: string;
      name: string;
      page_url: string;
      external_id: string;
      fb_uid: string;
      deleted_at: string;
    }>();
  const cursor = rows.results.length
    ? Number(rows.results[rows.results.length - 1].id)
    : after;
  return c.json({ ok: true, items: rows.results, cursor });
});

/** 客户端处理完删除指令后确认游标；只能确认到当前用户实际存在的墓碑范围。 */
app.post("/api/agent/deletions/ack", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请升级客户端，改用机器凭证同步删除" }, 401);
  await touchClient(c, client);
  const body = (await c.req.json().catch(() => ({}))) as { cursor?: number };
  const cursor = Math.max(0, Math.floor(Number(body.cursor ?? 0) || 0));
  const maxRow = await c.env.DB.prepare(
    "SELECT COALESCE(MAX(id),0) AS m FROM fb_deleted_accounts WHERE user_id=?",
  )
    .bind(user.id)
    .first<{ m: number }>();
  const safe = Math.min(cursor, Number(maxRow?.m ?? 0));
  await c.env.DB.prepare(
    "INSERT INTO client_deletion_acks(client_id,last_id,updated_at) VALUES(?,?,?)" +
      " ON CONFLICT(client_id) DO UPDATE SET last_id=MAX(last_id, excluded.last_id)," +
      " updated_at=excluded.updated_at",
  )
    .bind(client.id, safe, nowTs())
    .run();
  return c.json({ ok: true, cursor: safe });
});

/** 本机采集器上传爆款短剧参考列表快照；内容未变化时只刷新采集时间。 */
app.post("/api/hitlist/ingest", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证上传爆款参考数据" }, 401);
  const db = c.env.DB;
  const raw = (await c.req.json().catch(() => null)) as
    | {
        status?: string;
        source?: string;
        doc_url?: string;
        fetched_at?: string;
        columns?: unknown;
        rows?: unknown;
        error?: string;
      }
    | null;
  if (!raw || typeof raw !== "object") return c.json({ error: "请求体不是有效 JSON" }, 400);
  const source = String(raw.source ?? "wecom_smartsheet").slice(0, 80);
  const docUrl = String(raw.doc_url ?? "").slice(0, 500);
  const fetchedAt = (String(raw.fetched_at ?? "").trim() || nowTs()).slice(0, 40);
  const machine = client.machine || "";

  if (raw.status === "error") {
    const errText = String(raw.error ?? "采集失败").slice(0, 400);
    await db
      .prepare(
        "INSERT INTO hit_snapshots(user_id,source,doc_url,fetched_at,row_count,checksum,status,error,machine,created_at)" +
          " VALUES(?,?,?,?,0,'','error',?,?,?)",
      )
      .bind(user.id, source, docUrl, fetchedAt, errText, machine, nowTs())
      .run();
    return c.json({ ok: true, status: "error" });
  }

  if (!Array.isArray(raw.rows) || raw.rows.length === 0) {
    return c.json({ error: "rows 不能为空" }, 400);
  }
  if (raw.rows.length > 5000) return c.json({ error: "单次最多 5000 行" }, 400);
  const columns = Array.isArray(raw.columns)
    ? raw.columns.map((x) => String(x ?? "").trim()).filter(Boolean).slice(0, 80)
    : [];
  const rawRows = raw.rows.filter(
    (r): r is Record<string, unknown> => Boolean(r) && typeof r === "object" && !Array.isArray(r),
  );
  if (isSuspiciousHitlistPayload(columns, rawRows)) {
    return c.json(
      { error: "采集结果像是企业成员/联系人列表或非爆款榜单，已拒绝写入；请更新采集程序后重试" },
      400,
    );
  }
  const normalized = normalizeHitRows(columns, rawRows);
  if (!normalized.rows.length) {
    return c.json({ error: "没有识别到有效剧名，请检查采集的列名和数据" }, 400);
  }
  const checksum = fnv1a(
    JSON.stringify(
      normalized.rows.map((r) => [
        r.title,
        r.alt_titles,
        r.platform,
        r.rank_no,
        r.hot,
        r.episodes,
        r.release_date,
        r.tags,
      ]),
    ),
  );
  const latest = await db
    .prepare(
      "SELECT id, checksum, row_count FROM hit_snapshots WHERE user_id=? AND status='ok' ORDER BY id DESC LIMIT 1",
    )
    .bind(user.id)
    .first<{ id: number; checksum: string; row_count: number }>();
  if (latest && latest.checksum === checksum) {
    await db
      .prepare("UPDATE hit_snapshots SET fetched_at=?, doc_url=?, source=?, machine=? WHERE user_id=? AND id=?")
      .bind(fetchedAt, docUrl, source, machine, user.id, latest.id)
      .run();
    return c.json({
      ok: true,
      unchanged: true,
      snapshot_id: latest.id,
      row_count: Number(latest.row_count ?? 0),
    });
  }
  // 10 分钟内已重建过快照时，即使内容有变化也只刷新采集时间，避免高频整表重插消耗写入额度
  const recent = await db
    .prepare(
      "SELECT id, row_count FROM hit_snapshots WHERE user_id=? AND status='ok'" +
        " AND created_at>=? ORDER BY id DESC LIMIT 1",
    )
    .bind(user.id, tsPlusMinutes(-10))
    .first<{ id: number; row_count: number }>();
  if (recent) {
    await db
      .prepare("UPDATE hit_snapshots SET fetched_at=?, doc_url=?, source=?, machine=? WHERE user_id=? AND id=?")
      .bind(fetchedAt, docUrl, source, machine, user.id, recent.id)
      .run();
    return c.json({
      ok: true,
      unchanged: true,
      throttled: true,
      snapshot_id: recent.id,
      row_count: Number(recent.row_count ?? 0),
    });
  }

  const created = await db
    .prepare(
      "INSERT INTO hit_snapshots(user_id,source,doc_url,fetched_at,row_count,checksum,status,error,machine,created_at)" +
        " VALUES(?,?,?,?,?,?,'ok','',?,?)",
    )
    .bind(user.id, source, docUrl, fetchedAt, normalized.rows.length, checksum, machine, nowTs())
    .run();
  const snapshotId = Number(created.meta.last_row_id ?? 0);
  for (let i = 0; i < normalized.rows.length; i += 50) {
    const chunk = normalized.rows.slice(i, i + 50);
    const stmts = chunk.map((r) =>
      db
        .prepare(
          "INSERT INTO hit_dramas(user_id,snapshot_id,row_no,title,norm_title,series_key,alt_titles,platform," +
            "rank_no,hot,episodes,release_date,tags,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        )
        .bind(
          user.id,
          snapshotId,
          r.row_no,
          r.title,
          r.norm_title,
          r.series_key,
          r.alt_titles,
          r.platform,
          r.rank_no,
          r.hot,
          r.episodes,
          r.release_date,
          r.tags,
          r.raw_json,
        ),
    );
    await db.batch(stmts);
  }
  // 只保留最近 40 个快照，控制数据库体积
  const oldSnaps = await db
    .prepare("SELECT id FROM hit_snapshots WHERE user_id=? ORDER BY id DESC LIMIT 200 OFFSET 40")
    .bind(user.id)
    .all<{ id: number }>();
  for (const old of oldSnaps.results) {
    await db.prepare("DELETE FROM hit_dramas WHERE user_id=? AND snapshot_id=?").bind(user.id, old.id).run();
    await db.prepare("DELETE FROM hit_snapshots WHERE user_id=? AND id=?").bind(user.id, old.id).run();
  }
  return c.json({
    ok: true,
    unchanged: false,
    snapshot_id: snapshotId,
    row_count: normalized.rows.length,
    skipped: normalized.skipped,
    checksum,
  });
});

/** 选剧程序拉取最新爆款参考快照。 */
app.get("/api/hitlist/latest", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请升级客户端，改用机器凭证拉取爆款参考" }, 401);
  await touchClient(c, client);
  const db = c.env.DB;
  const snap = await db
    .prepare(
      "SELECT id, source, doc_url, fetched_at, row_count, checksum, machine, created_at" +
        " FROM hit_snapshots WHERE user_id=? AND status='ok' ORDER BY id DESC LIMIT 1",
    )
    .bind(user.id)
    .first<{
      id: number;
      source: string;
      doc_url: string;
      fetched_at: string;
      row_count: number;
      checksum: string;
      machine: string;
      created_at: string;
    }>();
  const lastErr = await db
    .prepare("SELECT error, created_at FROM hit_snapshots WHERE user_id=? AND status='error' ORDER BY id DESC LIMIT 1")
    .bind(user.id)
    .first<{ error: string; created_at: string }>();
  if (!snap) {
    return c.json({ ok: true, snapshot: null, rows: [], last_error: lastErr ?? null });
  }
  const rows = await db
    .prepare(
      "SELECT row_no,title,norm_title,series_key,alt_titles,platform,rank_no,hot,episodes,release_date,tags" +
        " FROM hit_dramas WHERE user_id=? AND snapshot_id=?" +
        " ORDER BY CASE WHEN rank_no>0 THEN rank_no ELSE 1000000+row_no END, hot DESC LIMIT 1000",
    )
    .bind(user.id, snap.id)
    .all<{
      row_no: number;
      title: string;
      norm_title: string;
      series_key: string;
      alt_titles: string;
      platform: string;
      rank_no: number;
      hot: number;
      episodes: number;
      release_date: string;
      tags: string;
    }>();
  const items = rows.results.map((r) => {
    let alts: string[] = [];
    try {
      const parsed = JSON.parse(r.alt_titles || "[]");
      if (Array.isArray(parsed)) alts = parsed.map((x) => String(x)).filter(Boolean);
    } catch {
      alts = [];
    }
    return { ...r, alt_titles: alts };
  });
  return c.json({ ok: true, snapshot: snap, rows: items, last_error: lastErr ?? null });
});

app.get("/hitlist", async (c) => {
  const user = c.get("user");
  return c.html(await viewHitlist(c.env, user));
});

/**
 * 客户端领取发布任务。
 * 只返回本机账号名下待发布 / 失败可重试 / 租约过期的帖子，领取后置为 processing 并加 30 分钟租约。
 * ?machine=X&limit=1&daily=2（daily=0 表示不限每账号每日条数）
 */
const planGenCheckedAt = new Map<number, number>();

app.get("/api/agent/jobs", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请升级客户端，改用机器凭证领取任务" }, 401);
  const machine = client.machine;
  await touchClient(c, client);
  try {
    await maybeRecycleStaleEpisodes(c.env.DB);
  } catch (err) {
    console.error("recycle check failed", err);
  }
  // 普通用户与代理商必须拥有生效中的订阅授权才能领取发布任务；管理员不受限制
  if (user.role !== "admin") {
    const sub = await effectiveSubscription(c.env.DB, user.id);
    if (!sub.active) {
      return c.json({
        jobs: [],
        reason: "subscription_required",
        message: "当前账号未授权或订阅已到期，请在「订阅授权」下单并等待管理员/代理商确认授权",
      });
    }
  }
  // 计划生成不再每次轮询都跑：先用一次轻量查询判断是否真有账号计划缺任务，缺了才生成；
  // 策略同步自带 2 小时节流。两者都不再读 R2，避免高频轮询把 D1 额度打满。
  // 计划检查同样做 5 分钟内存节流，避免每次客户端轮询都扫 account_plans/accounts。
  try {
    const lastCheck = planGenCheckedAt.get(user.id) ?? 0;
    if (!lastCheck || Date.now() - lastCheck > 5 * 60_000) {
      planGenCheckedAt.set(user.id, Date.now());
      if (await needsPlanGeneration(c.env.DB, user.id)) {
        await generatePlanPosts(c.env.DB, c.env.ASSETS, originOf(c), user.id);
      }
    }
  } catch (err) {
    console.error("plan generate failed", user.id, err);
  }
  await maybeSyncPolicySchedule(c.env.DB, c.env.ASSETS, originOf(c), user.id);
  const limit = Math.max(1, Math.min(Number(c.req.query("limit") ?? 1) || 1, 8));
  const batchMode = c.req.query("batch") === "1";
  const requestedDaily = Math.max(0, Math.min(Number(c.req.query("daily") ?? 0) || 0, 50));
  const policy = await getPublishPolicy(c.env.DB, user.id);
  const daily = requestedDaily ? Math.min(requestedDaily, policy.daily_limit) : policy.daily_limit;
  const now = tsPlusMinutes(0);
  const lease = tsPlusMinutes(30);
  const db = c.env.DB;
  const allowShared = await allowSharedEpisodes(db, user.id);
  // 待客户端修复的环境（例如页面环境区域/登录态需要从来源个人号重新继承）。
  const envRefreshRows = await db
    .prepare(
      "SELECT e.*, a.source_account_id FROM browser_envs e" +
        " LEFT JOIN accounts a ON a.id=e.account_id AND a.user_id=e.user_id" +
        " WHERE e.user_id=? AND e.status='active' AND e.refresh_from_source_at<>''" +
        " AND (e.machine_id=? OR e.lease_machine=?)",
    )
    .bind(user.id, machine, machine)
    .all<BrowserEnv & { source_account_id: number | null }>();
  const envRefreshes = envRefreshRows.results.map((row) => ({
    env: envPublic(row),
    source_account_id: Number(row.source_account_id || 0),
  }));

  // 客户端异常退出会遗留「发布中」占位，租约过期 20 分钟仍无人回传则自动标记失败，
  // 避免任务长期卡在 processing 导致同账号后续帖子无法领取。
  // 直接比较时间字符串（统一 YYYY-MM-DD HH:MM:SS），避免 datetime() 包装导致索引失效
  await db
    .prepare(
      "UPDATE posts SET status='failed', error='客户端异常中断，已自动恢复', lease_until='' " +
        "WHERE user_id=? AND status='processing' AND lease_until<>'' AND lease_until<?",
    )
    .bind(user.id, tsPlusMinutes(-20))
    .run();

  const skipIds = (c.req.query("skip_accounts") ?? "")
    .split(",")
    .map((x) => Number(x.trim()))
    .filter((n) => Number.isInteger(n) && n > 0);
  const skipClause = skipIds.length
    ? ` AND a.id NOT IN (${skipIds.map(() => "?").join(",")})`
    : "";
  // 轻量探测：没有到期任务时直接返回，跳过今日统计、错峰、批量候选与任务列表等重查询，
  // 避免客户端按 next_due_at 轮询时反复扫描整批未来草稿，把 D1 行读取额度打满。
  const dueProbe = await db
    .prepare(
      "SELECT p.id FROM posts p JOIN plans pl ON pl.id=p.plan_id" +
        " JOIN accounts a ON a.id=p.account_id JOIN episodes e ON e.id=p.episode_id" +
        " WHERE p.user_id=? AND a.machine=? AND a.status='active' AND a.platform='facebook'" +
        " AND e.status='active' AND COALESCE(e.cover_file,'')<>''" +
        " AND p.status IN ('draft','failed','processing')" +
        " AND (p.status='draft' OR (p.status IN ('failed','processing') AND p.lease_until<?))" +
        " AND pl.scheduled_at<=?" +
        " AND (a.paused_until='' OR a.paused_until<=?)" +
        " AND NOT EXISTS (SELECT 1 FROM posts lk WHERE lk.user_id=p.user_id AND lk.account_id=p.account_id" +
        "   AND lk.status='processing' AND lk.id<>p.id AND lk.lease_until>?)" +
        episodeScopeSql("e") +
        skipClause +
        " LIMIT 1",
    )
    .bind(user.id, machine, now, now, now, now, allowShared ? 1 : 0, user.id, user.id, ...skipIds)
    .first<{ id: number }>();
  if (!dueProbe) {
    const nextRow = await db
      .prepare(
        "SELECT MIN(pl.scheduled_at) AS next_at FROM posts p JOIN plans pl ON pl.id=p.plan_id" +
          " JOIN accounts a ON a.id=p.account_id JOIN episodes e ON e.id=p.episode_id" +
          " WHERE p.user_id=? AND a.machine=? AND a.status='active' AND a.platform='facebook'" +
          " AND e.status='active' AND COALESCE(e.cover_file,'')<>''" +
          " AND p.status='draft' AND pl.scheduled_at>?" +
          episodeScopeSql("e"),
      )
      .bind(user.id, machine, now, allowShared ? 1 : 0, user.id, user.id)
      .first<{ next_at: string | null }>();
    return c.json({
      ok: true,
      count: 0,
      jobs: [],
      batches: [],
      reason: "no_due_jobs",
      next_due_at: nextRow?.next_at ?? "",
      env_refreshes: envRefreshes,
    });
  }
  // 今日已发布数改为一次分组聚合（走 user_id+status+published_at 索引），
  // 不再在每一行上跑相关子查询扫 posts。
  const todayKey = todayStr();
  const nextDayKey = new Date(Date.parse(`${todayKey}T00:00:00Z`) + 86400_000)
    .toISOString()
    .slice(0, 10);
  const publishedTodayRows = await db
    .prepare(
      "SELECT account_id, COUNT(*) AS c FROM posts" +
        " WHERE user_id=? AND status='published' AND published_at>=? AND published_at<?" +
        " GROUP BY account_id",
    )
    .bind(user.id, todayKey, nextDayKey)
    .all<{ account_id: number; c: number }>();
  const publishedTodayMap = new Map<number, number>();
  for (const row of publishedTodayRows.results) {
    publishedTodayMap.set(Number(row.account_id), Number(row.c ?? 0));
  }
  const origin = originOf(c);
  // 同机/同源错峰：同一机器或同一来源个人号下，不同主页发布至少间隔 30–60 分钟；
  // 近期已发布或正在发布中的主页会占用错峰窗口，其他主页需等到窗口释放后再领取任务。
  const staggerRows = await db
    .prepare(
      "SELECT p.account_id, p.status, p.published_at, a.machine," +
        " COALESCE(a.source_account_id,0) AS source_account_id" +
        " FROM posts p JOIN accounts a ON a.id=p.account_id" +
        " WHERE p.user_id=? AND a.platform='facebook'" +
        " AND ((p.status='published' AND p.published_at>=?)" +
        "   OR (p.status='processing' AND p.lease_until>?))",
    )
    .bind(user.id, tsPlusMinutes(-120), now)
    .all<{
      account_id: number;
      status: string;
      published_at: string | null;
      machine: string | null;
      source_account_id: number;
    }>();
  interface StaggerEntry {
    accountId: number;
    machine: string;
    sourceId: number;
    atMs: number;
  }
  const staggerEntries: StaggerEntry[] = [];
  for (const r of staggerRows.results) {
    const atMs = r.status === "processing" ? Date.now() : parseBeijingTsMs(r.published_at);
    if (!Number.isFinite(atMs)) continue;
    // 忽略明显异常的未来时间（历史回填/时钟漂移），避免错峰窗口被误占
    if (r.status !== "processing" && atMs > Date.now() + 60_000) continue;
    staggerEntries.push({
      accountId: Number(r.account_id),
      machine: (r.machine || "").trim(),
      sourceId: Number(r.source_account_id || 0),
      atMs,
    });
  }
  const staggerReleaseMs = (accountId: number, accountMachine: string, accountSourceId: number): number => {
    const m = (accountMachine || "").trim();
    const src = Number(accountSourceId || 0);
    const nowMs = Date.now();
    let release = 0;
    for (const e of staggerEntries) {
      if (e.accountId === accountId) continue;
      const sameMachine = Boolean(m) && e.machine === m;
      const sameSource = src > 0 && e.sourceId === src;
      if (!sameMachine && !sameSource) continue;
      const gap = staggerGapBetweenAccounts(accountId, e.accountId, todayKey);
      const until = e.atMs + gap * 60000;
      if (until > nowMs && until > release) release = until;
    }
    return release;
  };
  let staggerSkipped = 0;
  let staggerNextMs = 0;
  const staggerBlocked = (accountId: number, accountMachine: string, accountSourceId: number): boolean => {
    const release = staggerReleaseMs(accountId, accountMachine, accountSourceId);
    if (!release) return false;
    staggerSkipped += 1;
    if (!staggerNextMs || release < staggerNextMs) staggerNextMs = release;
    return true;
  };
  // 批量发集：账号当日可发上限 >=3 时，按「同一主页 + 同一部剧的 3 集」整批下发，
  // 客户端用 Meta Business Suite 批量上传页一次上传多条并按原计划时间逐行排期。
  // 旧客户端不传 batch=1，保持原来的单条领取逻辑完全不变。
  const batches: Array<Record<string, unknown>> = [];
  const batchClaimedAccounts = new Set<number>();
  if (batchMode) {
    // 批量账号的每日配额按「计划所在市场日」统计，避免跨北京时间零点的 3 集被拆成两批。
    // 只有真正出现可批量候选时才查询，避免每次轮询都读 500 行历史数据。
    type MarketPublishedRow = { account_id: number; scheduled_at: string; plan_tz: string };
    let publishedMarketCache: MarketPublishedRow[] | null = null;
    const loadPublishedMarketRows = async (): Promise<MarketPublishedRow[]> => {
      if (publishedMarketCache) return publishedMarketCache;
      const res = await db
        .prepare(
          "SELECT a.id AS account_id, pl.scheduled_at," +
            " COALESCE(t.timezone,ap.timezone,'Asia/Shanghai') AS plan_tz" +
            " FROM posts p JOIN plans pl ON p.plan_id=pl.id JOIN accounts a ON p.account_id=a.id" +
            " LEFT JOIN account_plans ap ON ap.account_id=a.id AND ap.user_id=p.user_id" +
            " LEFT JOIN plan_templates t ON t.id=ap.template_id" +
            " WHERE p.user_id=? AND a.machine=? AND p.status='published' AND pl.scheduled_at>=?" +
            " LIMIT 500",
        )
        .bind(user.id, machine, tsPlusMinutes(-3 * 1440))
        .all<MarketPublishedRow>();
      publishedMarketCache = res.results;
      return publishedMarketCache;
    };
    const batchRows = await db
      .prepare(
        "SELECT p.id, p.plan_id, p.episode_id, p.platform, p.part, p.caption, p.first_comment, p.link_url," +
          " p.video_file, p.status, pl.scheduled_at, e.external_id AS ep_folder, e.title AS ep_title," +
          " COALESCE(e.cover_file,'') AS ep_cover_file," +
          ` ${EP_PREFIX_SQL} AS ep_asset_prefix,` +
          " a.id AS account_id, a.name AS account_name, a.page_url AS account_page_url," +
          " a.created_at AS account_created_at, a.fail_streak, a.paused_until," +
          " COALESCE(a.machine,'') AS account_machine, COALESCE(a.source_account_id,0) AS account_source_id," +
          " COALESCE(t.timezone,ap.timezone,'Asia/Shanghai') AS plan_tz," +
          " COALESCE(ap.start_date,'') AS plan_start_date, COALESCE(t.stages,ap.stages,'') AS plan_stages" +
          " FROM posts p JOIN plans pl ON p.plan_id=pl.id JOIN episodes e ON p.episode_id=e.id" +
          " JOIN accounts a ON p.account_id=a.id" +
          " LEFT JOIN account_plans ap ON ap.account_id=a.id AND ap.user_id=p.user_id" +
          " LEFT JOIN plan_templates t ON t.id=ap.template_id" +
          " WHERE p.user_id=? AND a.machine=? AND a.status='active' AND e.status='active'" +
          " AND COALESCE(e.cover_file,'')<>''" +
          " AND a.platform='facebook' AND p.status='draft'" +
          " AND pl.scheduled_at<=?" +
          " AND (a.paused_until='' OR a.paused_until<=?)" +
          " AND NOT EXISTS (SELECT 1 FROM posts lk WHERE lk.user_id=p.user_id AND lk.account_id=p.account_id" +
          "   AND lk.status='processing' AND lk.lease_until>?)" +
          episodeScopeSql("e") +
          skipClause +
          " ORDER BY pl.scheduled_at, p.part LIMIT 200",
      )
      .bind(user.id, machine, now, now, now, allowShared ? 1 : 0, user.id, user.id, ...skipIds)
      .all<{
        id: number;
        plan_id: number;
        episode_id: number;
        platform: string;
        part: number;
        caption: string;
        first_comment: string | null;
        link_url: string;
        video_file: string | null;
        status: string;
        scheduled_at: string;
        ep_folder: string | null;
        ep_title: string;
        ep_cover_file: string;
        ep_asset_prefix: string;
        account_id: number;
        account_name: string;
        account_page_url: string | null;
        account_created_at: string;
        fail_streak: number;
        paused_until: string;
        account_machine: string;
        account_source_id: number;
        plan_tz: string;
        plan_start_date: string;
        plan_stages: string;
      }>();
    const groups = new Map<string, typeof batchRows.results>();
    for (const r of batchRows.results) {
      const key = `${r.account_id}:${r.episode_id}`;
      const list = groups.get(key);
      if (list) list.push(r);
      else groups.set(key, [r]);
    }
    for (const trigger of batchRows.results) {
      if (batches.length >= limit) break;
      if (trigger.scheduled_at > now) continue;
      const accountId = Number(trigger.account_id);
      if (batchClaimedAccounts.has(accountId)) continue;
      if (staggerBlocked(accountId, trigger.account_machine || "", Number(trigger.account_source_id || 0))) {
        continue;
      }
      const target = beijingToMarketDate(trigger.scheduled_at, trigger.plan_tz);
      const startDate = String(trigger.plan_start_date || trigger.account_created_at || "").slice(0, 10);
      const stages = String(trigger.plan_stages || "");
      if (!stages) continue;
      const planCap = Math.max(
        0,
        Math.min(
          stageDaily(stages, planDayNo(startDate, target)),
          accountDailyLimitOn(policy, trigger.account_created_at, target),
          daily,
        ),
      );
      // 规则：账号当天可发数量 >=3 才走批量发集，1~2 条保持单条 Reel 流程
      if (planCap < 3) continue;
      if (!inPolicyWindowAt(policy.windows, trigger.plan_tz)) continue;
      const key = `${accountId}:${trigger.episode_id}`;
      const group = groups.get(key) || [];
      if (!group.length || Number(group[0].id) !== Number(trigger.id)) continue;
      const publishedInMarketDay = (await loadPublishedMarketRows()).filter(
        (r) =>
          Number(r.account_id) === accountId &&
          beijingToMarketDate(r.scheduled_at, r.plan_tz) === target,
      ).length;
      const remaining = Math.max(0, Math.min(planCap, daily) - publishedInMarketDay);
      if (remaining < 2) continue;
      const chosen = group.slice(0, Math.min(3, remaining));
      if (chosen.length < 2) continue;
      const stmts = chosen.map((r) =>
        db
          .prepare(
            "UPDATE posts SET status='processing', lease_until=? WHERE user_id=? AND id=? AND status='draft'",
          )
          .bind(lease, user.id, r.id),
      );
      const claimed = await db.batch(stmts);
      const okAll = claimed.every((res) => Number(res.meta?.changes ?? 0) === 1);
      if (!okAll) {
        for (let i = 0; i < chosen.length; i++) {
          if (Number(claimed[i]?.meta?.changes ?? 0) === 1) {
            await db
              .prepare(
                "UPDATE posts SET status='draft', lease_until='' WHERE user_id=? AND id=? AND status='processing'",
              )
              .bind(user.id, chosen[i].id)
              .run();
          }
        }
        continue;
      }
      batchClaimedAccounts.add(accountId);
      staggerEntries.push({
        accountId,
        machine: (trigger.account_machine || "").trim(),
        sourceId: Number(trigger.account_source_id || 0),
        atMs: Date.now(),
      });
      batches.push({
        batch_id: `b${accountId}-${trigger.episode_id}`,
        account_id: accountId,
        account_name: trigger.account_name,
        account_page_url: trigger.account_page_url,
        plan_tz: trigger.plan_tz,
        daily_limit: planCap,
        episode_id: trigger.episode_id,
        episode_title: trigger.ep_title,
        episode_folder: trigger.ep_folder,
        lease_until: lease,
        posts: chosen.map((r) => ({
          id: r.id,
          plan_id: r.plan_id,
          episode_id: r.episode_id,
          part: r.part,
          caption: r.caption,
          first_comment: r.first_comment,
          link_url: r.link_url,
          video_file: r.video_file,
          status: r.status,
          scheduled_at: r.scheduled_at,
          ep_folder: r.ep_folder,
          ep_title: r.ep_title,
          account_id: r.account_id,
          account_name: r.account_name,
          account_page_url: r.account_page_url,
          plan_tz: r.plan_tz,
          ep_asset_prefix: r.ep_asset_prefix,
          video_url: r.video_file ? assetPublicUrl(origin, r.ep_asset_prefix, r.video_file) : "",
          cover_url: r.ep_cover_file
            ? assetPublicUrl(origin, r.ep_asset_prefix, r.ep_cover_file)
            : "",
          market_schedule: `${beijingToMarketDate(r.scheduled_at, r.plan_tz)} ${(
            beijingToMarketText(r.scheduled_at, r.plan_tz).split(" ")[1] || "00:00"
          )}`,
        })),
      });
    }
  }
  const rows = await db
    .prepare(
      "SELECT p.id, p.plan_id, p.platform, p.part, p.caption, p.first_comment, p.link_url, p.video_file," +
        " p.status, pl.scheduled_at, e.external_id AS ep_folder, e.title AS ep_title," +
        " COALESCE(e.cover_file,'') AS ep_cover_file," +
        ` ${EP_PREFIX_SQL} AS ep_asset_prefix,` +
        " a.id AS account_id, a.name AS account_name, a.page_url AS account_page_url," +
        " a.created_at AS account_created_at, a.fail_streak, a.paused_until," +
        " COALESCE(a.machine,'') AS account_machine, COALESCE(a.source_account_id,0) AS account_source_id," +
        " COALESCE(t.timezone,ap.timezone,'Asia/Shanghai') AS plan_tz" +
        " FROM posts p JOIN plans pl ON p.plan_id=pl.id JOIN episodes e ON p.episode_id=e.id" +
        " JOIN accounts a ON p.account_id=a.id" +
        " LEFT JOIN account_plans ap ON ap.account_id=a.id AND ap.user_id=p.user_id" +
        " LEFT JOIN plan_templates t ON t.id=ap.template_id" +
        " WHERE p.user_id=? AND a.machine=? AND a.status='active'" +
        " AND e.status='active' AND COALESCE(e.cover_file,'')<>''" +
        " AND a.platform='facebook'" +
        " AND p.status IN ('draft','failed','processing')" +
        " AND (p.status='draft' OR (p.status IN ('failed','processing') AND p.lease_until<?))" +
        " AND pl.scheduled_at<=?" +
        " AND (a.paused_until='' OR a.paused_until<=?)" +
        " AND NOT EXISTS (SELECT 1 FROM posts lk WHERE lk.user_id=p.user_id AND lk.account_id=p.account_id" +
        "   AND lk.status='processing' AND lk.id<>p.id AND lk.lease_until>?)" +
        episodeScopeSql("e") +
        skipClause +
        " ORDER BY pl.scheduled_at, p.part LIMIT 20",
    )
    .bind(user.id, machine, now, now, now, now, allowShared ? 1 : 0, user.id, user.id, ...skipIds)
    .all<{
      id: number;
      plan_id: number;
      platform: string;
      part: number;
      caption: string;
      first_comment: string | null;
      link_url: string;
      video_file: string | null;
      status: string;
      scheduled_at: string;
      ep_folder: string | null;
      ep_title: string;
      ep_cover_file: string;
      ep_asset_prefix: string;
      account_id: number;
      account_name: string;
      account_page_url: string | null;
      account_created_at: string;
      fail_streak: number;
      paused_until: string;
      account_machine: string;
      account_source_id: number;
      plan_tz: string;
    }>();

  const jobs = [];
  let windowSkipped = 0;
  for (const row of rows.results) {
    if (jobs.length + batches.length >= limit) break;
    if (batchClaimedAccounts.has(Number(row.account_id))) continue;
    if (staggerBlocked(Number(row.account_id), row.account_machine || "", Number(row.account_source_id || 0))) {
      continue;
    }
    if (!inPolicyWindowAt(policy.windows, row.plan_tz)) {
      windowSkipped++;
      continue;
    }
    const cap = Math.min(daily, accountDailyLimit(policy, row.account_created_at));
    if ((publishedTodayMap.get(Number(row.account_id)) || 0) >= cap) continue;
    const claimed = await db
      .prepare(
        "UPDATE posts SET status='processing', lease_until=? WHERE user_id=? AND id=?" +
          " AND (status='draft' OR (status IN ('failed','processing') AND lease_until<?))" +
          " AND NOT EXISTS (SELECT 1 FROM posts q WHERE q.user_id=? AND q.account_id=? AND q.id<>?" +
          "   AND q.status='processing' AND q.lease_until>?)",
      )
      .bind(lease, user.id, row.id, now, user.id, row.account_id, row.id, now)
      .run();
    if (!claimed.meta.changes) continue;
    staggerEntries.push({
      accountId: Number(row.account_id),
      machine: (row.account_machine || "").trim(),
      sourceId: Number(row.account_source_id || 0),
      atMs: Date.now(),
    });
    jobs.push({
      ...row,
      video_url: row.video_file ? assetPublicUrl(origin, row.ep_asset_prefix, row.video_file) : "",
      cover_url: row.ep_cover_file
        ? assetPublicUrl(origin, row.ep_asset_prefix, row.ep_cover_file)
        : "",
      lease_until: lease,
      daily_limit: cap,
    });
  }
  if (!jobs.length && !batches.length) {
    // 没有到期任务时把「下一条计划时间」告诉客户端，避免固定等 5 分钟才发现新任务
    const nextRow = await db
      .prepare(
        "SELECT MIN(pl.scheduled_at) AS next_at FROM posts p JOIN plans pl ON pl.id=p.plan_id" +
          " JOIN accounts a ON a.id=p.account_id JOIN episodes e ON e.id=p.episode_id" +
          " WHERE p.user_id=? AND a.machine=? AND a.status='active' AND a.platform='facebook'" +
          " AND e.status='active' AND COALESCE(e.cover_file,'')<>''" +
          " AND p.status='draft' AND pl.scheduled_at>?" +
          episodeScopeSql("e"),
      )
      .bind(user.id, machine, now, allowShared ? 1 : 0, user.id, user.id)
      .first<{ next_at: string | null }>();
    const nextAt = nextRow?.next_at ?? "";
    if (windowSkipped) {
      return c.json({
        ok: true,
        count: 0,
        jobs: [],
        batches: [],
        reason: "outside_window",
        next_due_at: nextAt,
        env_refreshes: envRefreshes,
      });
    }
    if (staggerSkipped && staggerNextMs) {
      const staggerAt = beijingTsOf(Math.max(Date.now() + 60_000, staggerNextMs + 1000));
      // 若还有更早到点的正常计划，按更早时间唤醒；已过期但被错峰拦截的计划则等错峰窗口释放
      const nextDue = nextAt && nextAt > now && nextAt < staggerAt ? nextAt : staggerAt;
      return c.json({
        ok: true,
        count: 0,
        jobs: [],
        batches: [],
        reason: "stagger_wait",
        next_due_at: nextDue,
        env_refreshes: envRefreshes,
      });
    }
    return c.json({
      ok: true,
      count: 0,
      jobs: [],
      batches: [],
      reason: "no_due_jobs",
      next_due_at: nextAt,
      env_refreshes: envRefreshes,
    });
  }
  return c.json({
    ok: true,
    count: jobs.length + batches.length,
    jobs,
    batches,
    env_refreshes: envRefreshes,
  });
});

/** 客户端回传任务结果：成功标记已发布并保存帖子链接；失败记录原因并延后重试。 */
app.post("/api/agent/jobs/:id/result", async (c) => {
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  if (!Number.isFinite(id)) return c.json({ error: "任务 ID 无效" }, 400);
  const body = (await c.req.json().catch(() => ({}))) as {
    ok?: boolean;
    post_url?: string;
    error?: string;
    publish_at?: string;
    count_fail?: boolean;
    batch?: boolean;
  };
  const db = c.env.DB;

  const post = await db
    .prepare("SELECT account_id FROM posts WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<{ account_id: number }>();

  if (body.ok) {
    const plan = await db
      .prepare("SELECT pl.scheduled_at FROM posts p JOIN plans pl ON pl.id=p.plan_id WHERE p.user_id=? AND p.id=?")
      .bind(user.id, id)
      .first<{ scheduled_at: string }>();
    const publishAt = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(String(body.publish_at || "").trim())
      ? String(body.publish_at).trim()
      : "";
    const published = await markPostPublished(
      db,
      id,
      user.id,
      body.batch ? "playwright-agent-batch" : "playwright-agent",
      publishAt,
    );
    const url = normalizePostUrl(clipText(body.post_url, 500));
    await db
      .prepare("UPDATE posts SET post_url=?, lease_until='' WHERE user_id=? AND id=?")
      .bind(url, user.id, id)
      .run();
    if (post) {
      await db
        .prepare("UPDATE accounts SET fail_streak=0, paused_until='', pause_reason='' WHERE user_id=? AND id=?")
        .bind(user.id, post.account_id)
        .run();
    }
    // 兜底：实际发布时间明显早于计划时间时告警，避免调度比较错误悄悄放大
    const scheduledMs = plan?.scheduled_at
      ? Date.parse(`${plan.scheduled_at.replace(" ", "T").slice(0, 19)}+08:00`)
      : NaN;
    const actual = nowTs();
    const actualMs = Date.parse(`${actual.replace(" ", "T").slice(0, 19)}+08:00`);
    const earlyMin = Math.round((scheduledMs - actualMs) / 60000);
    if (!publishAt && Number.isFinite(earlyMin) && earlyMin > 60) {
      await audit(
        c,
        "early_publish",
        `post:${id}`,
        `计划 ${plan?.scheduled_at}，实际 ${actual}，提前 ${earlyMin} 分钟`,
      );
      await sendAlert(
        c.env,
        user.id,
        "fail",
        `【发布提前】任务 #${id} 计划 ${plan?.scheduled_at} 发布，实际 ${actual} 已发布，提前 ${earlyMin} 分钟，请检查任务调度。`,
      );
    }
    return c.json({ ok: true, published });
  }

  const message = clipText(body.error, 500) || "客户端发布失败";
  await db
    .prepare("UPDATE posts SET status='failed', error=?, lease_until=? WHERE user_id=? AND id=?")
    .bind(message, tsPlusMinutes(15), user.id, id)
    .run();
  const authFailed = Boolean(post) && isAuthFailureText(message);
  const blockFailed = Boolean(post) && isBlockFailureText(message);
  const entryFailed = Boolean(post) && isPageEntryFailureText(message);
  const sessionInvalid = Boolean(post) && isSessionInvalidText(message);
  if (post && (authFailed || blockFailed || entryFailed || sessionInvalid)) {
    // 发布前检查到登录失效/临时限制/找不到发布框/会话失效：账号转人工处理，停止继续下发任务
    const note = blockFailed
      ? "FB 主页被临时限制/风控拦截，需人工处理"
      : sessionInvalid
        ? "登录态/主页身份失效（多为换机器或换 IP 后 FB 要求验证），请重新登录并完成验证后启用"
        : authFailed
          ? "发布时检测到登录/验证异常，需人工处理"
          : "未找到主页发布框/发布入口，已暂停待人工检查";
    const nextStatus = sessionInvalid ? "login_required" : "manual";
    await db
      .prepare(
        "UPDATE accounts SET status=?, last_error=?, manual_note=?, paused_until='', pause_reason=''" +
          " WHERE user_id=? AND id=?",
      )
      .bind(nextStatus, message, note, user.id, post.account_id)
      .run();
    let siblingText = "";
    if (blockFailed || authFailed || sessionInvalid) {
      // 同源个人号风控联动：暂停同 source_account_id 下其他启用中主页继续接任务
      const riskVerify = blockFailed || RISK_VERIFY_RE.test(message);
      const pauseMinutes = riskVerify ? SOURCE_RISK_PAUSE_MINUTES : SOURCE_LOGIN_PAUSE_MINUTES;
      const pauseReason = blockFailed ? "触发临时限制/风控" : riskVerify ? "触发验证/风控" : "登录失效";
      const pausedRes = await pauseSameSourcePages(
        db,
        user.id,
        post.account_id,
        pauseReason,
        pauseMinutes,
      );
      if (pausedRes.paused.length) {
        const ids = pausedRes.paused.map((row) => `#${row.id}`).join(",");
        siblingText = `；同源个人号 #${pausedRes.sourceId} 下 ${ids} 已联动暂停 ${Math.round(pauseMinutes / 60) || 1} 小时`;
        await audit(
          c,
          "account_siblings_paused",
          `source:${pausedRes.sourceId}`,
          `主页 #${post.account_id} ${pauseReason}，联动暂停 ${ids} 至 ${tsPlusMinutes(pauseMinutes)}`,
        );
      }
    }
    await audit(
      c,
      blockFailed
        ? "account_blocked"
        : sessionInvalid
          ? "account_login_required"
          : authFailed
            ? "account_manual"
            : "account_entry_missing",
      `account:${post.account_id}`,
      message,
    );
    await sendAlert(
      c.env,
      user.id,
      "fail",
      `【${
        blockFailed
          ? "主页被临时限制"
          : sessionInvalid
            ? "登录态/主页身份失效，需重新验证"
            : authFailed
              ? "账号待人工处理"
              : "找不到主页发布框"
      }】` + `账号 #${post.account_id} 发布失败：${message}${siblingText}`,
    );
    return c.json({ ok: true, manual: true });
  }
  if (post && body.count_fail !== false) {
    const policy = await getPublishPolicy(db, user.id);
    await db
      .prepare("UPDATE accounts SET fail_streak=fail_streak+1 WHERE user_id=? AND id=?")
      .bind(user.id, post.account_id)
      .run();
    const row = await db
      .prepare("SELECT fail_streak FROM accounts WHERE user_id=? AND id=?")
      .bind(user.id, post.account_id)
      .first<{ fail_streak: number }>();
    if (row && row.fail_streak >= policy.fail_pause_count) {
      const until = tsPlusMinutes(policy.fail_cooldown_min);
      await db
        .prepare(
          "UPDATE accounts SET paused_until=CASE WHEN paused_until>? THEN paused_until ELSE ? END," +
            " pause_reason=CASE WHEN paused_until>? THEN pause_reason ELSE '' END" +
            " WHERE user_id=? AND id=?",
        )
        .bind(until, until, until, user.id, post.account_id)
        .run();
      const account = await db
        .prepare("SELECT name FROM accounts WHERE user_id=? AND id=?")
        .bind(user.id, post.account_id)
        .first<{ name: string }>();
      await sendAlert(
        c.env,
        user.id,
        "fail",
        `【账号已暂停】${account?.name ?? "账号"} 连续 ${row.fail_streak} 次发布失败，已暂停 ${policy.fail_cooldown_min} 分钟。最近错误：${message}`,
      );
    }
  }
  return c.json({ ok: true });
});

/**
 * 互动数据采集目标：已发布且有帖子链接、属于本机主页的帖子。
 * - backfill=1：补抓 21 天内还没有 fb-reel-v5 快照的帖子（按发布时间倒序），
 *   补抓完成后自动回落到常规窗口。
 * - 常规窗口：发布 24~72 小时且最近 36 小时没有有效快照的帖子；v=5 客户端要求
 *   最近快照来自 fb-reel-v5（或已采到播放量），避免旧口径一直留着。
 * - v=3/v=4 客户端采集口径有误（评论解析/背景卡片混用/播放量取错），不再下发目标。
 * 客户端按返回的 account_page_url 找到本机登录环境，打开帖子页抓取数据。
 */
app.get("/api/agent/metrics", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  const machine = (client?.machine ?? "").trim();
  const limit = Math.max(
    1,
    Math.min(Number(c.req.query("limit") ?? 10) || 10, 30),
  );
  const backfill = ["1", "true"].includes((c.req.query("backfill") ?? "").trim().toLowerCase());
  const clientV = (c.req.query("v") ?? "").trim();
  if (clientV === "3" || clientV === "4") {
    return c.json({ ok: true, items: [], mode: "normal" });
  }
  const strictViews = clientV === "5";
  const doneSource = clientV === "5" ? "fb-reel-v5" : "fb-reel-v3";
  const skipSource = clientV === "5" ? "fb-reel-v5-skip" : "fb-reel-v3";
  const baseSelect =
    "SELECT p.id AS post_id, p.post_url, p.part, e.title, a.name AS account_name," +
    " a.page_url AS account_page_url FROM posts p" +
    " JOIN accounts a ON a.id=p.account_id JOIN episodes e ON e.id=p.episode_id" +
    " WHERE p.user_id=? AND p.status='published' AND p.post_url<>''" +
    " AND COALESCE(a.page_url,'')<>''" +
    " AND (?='' OR COALESCE(a.machine,'')='' OR a.machine=?)";
  const selectRows = async (sql: string, values: Array<string | number>) =>
    (
      await c.env.DB.prepare(sql)
        .bind(...values)
        .all<{
          post_id: number;
          post_url: string;
          part: number;
          title: string;
          account_name: string;
          account_page_url: string | null;
        }>()
    ).results;
  if (backfill) {
    const rows = await selectRows(
      baseSelect +
        " AND datetime(p.published_at)<=datetime(?)" +
        " AND datetime(p.published_at)>=datetime(?)" +
        " AND NOT EXISTS (SELECT 1 FROM post_metrics m WHERE m.post_id=p.id" +
        " AND m.source IN (?,?))" +
        " ORDER BY datetime(p.published_at) DESC LIMIT ?",
      [
        user.id,
        machine,
        machine,
        tsPlusMinutes(-30),
        tsPlusMinutes(-21 * 24 * 60),
        doneSource,
        skipSource,
        limit,
      ],
    );
    if (rows.length) {
      return c.json({ ok: true, items: rows, mode: "backfill" });
    }
  }
  const freshWhere = strictViews
    ? " AND (m.views>0 OR m.source IN (?,?))"
    : " AND (m.views+m.likes+m.comments+m.shares)>0";
  const normalValues: Array<string | number> = [
    user.id,
    machine,
    machine,
    tsPlusMinutes(-24 * 60),
    tsPlusMinutes(-72 * 60),
    tsPlusMinutes(-36 * 60),
  ];
  if (strictViews) normalValues.push(doneSource, skipSource);
  normalValues.push(limit);
  const rows = await selectRows(
    baseSelect +
      " AND datetime(p.published_at)<=datetime(?)" +
      " AND datetime(p.published_at)>=datetime(?)" +
      " AND NOT EXISTS (SELECT 1 FROM post_metrics m WHERE m.post_id=p.id" +
      " AND datetime(m.captured_at)>datetime(?)" +
      freshWhere +
      ")" +
      " ORDER BY datetime(p.published_at) ASC LIMIT ?",
    normalValues,
  );
  return c.json({ ok: true, items: rows, mode: "normal" });
});

/** 客户端回传帖子互动快照（浏览量/点赞/评论/分享）。 */
app.post("/api/agent/metrics", async (c) => {
  const user = c.get("user");
  const body = (await c.req.json().catch(() => ({}))) as {
    items?: Array<Record<string, unknown>>;
  };
  const items = Array.isArray(body.items) ? body.items.slice(0, 30) : [];
  let saved = 0;
  for (const item of items) {
    const postId = Number(item?.post_id);
    if (!Number.isInteger(postId) || postId <= 0) continue;
    const owned = await c.env.DB.prepare("SELECT 1 AS x FROM posts WHERE user_id=? AND id=?")
      .bind(user.id, postId)
      .first();
    if (!owned) continue;
    // v3/v4 互动采集口径有误（评论解析、背景卡片混用、播放量取错），已由 v5 取代
    const source = clipText(item.source, 32) || "fb-scrape";
    if (source === "fb-reel-v3" || source === "fb-reel-v4") continue;
    await c.env.DB.prepare(
      "INSERT INTO post_metrics(user_id,post_id,captured_at,views,likes,comments,shares,source,raw_text)" +
        " VALUES(?,?,?,?,?,?,?,?,?)",
    )
      .bind(
        user.id,
        postId,
        nowTs(),
        clampInt(item.views),
        clampInt(item.likes),
        clampInt(item.comments),
        clampInt(item.shares),
        source,
        clipText(item.raw_text, 1200),
      )
      .run();
    saved += 1;
  }
  return c.json({ ok: true, saved });
});

/** 客户端拉取待回补/纠错的已发布帖：缺链接或最近一次互动采集判定链接错配。 */
app.get("/api/agent/post-urls", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  const machine = (client?.machine ?? "").trim();
  const limit = Math.max(1, Math.min(Number(c.req.query("limit") ?? 10) || 10, 30));
  const rows = await c.env.DB.prepare(
    "SELECT p.id AS post_id, p.caption, p.link_url, p.post_url, p.part, p.published_at," +
      " p.post_url_tries, e.title, a.name AS account_name, a.page_url AS account_page_url" +
      " FROM posts p JOIN accounts a ON a.id=p.account_id JOIN episodes e ON e.id=p.episode_id" +
      " WHERE p.user_id=? AND p.status='published' AND COALESCE(p.caption,'')<>''" +
      " AND datetime(p.published_at)<=datetime(?)" +
      " AND (?='' OR COALESCE(a.machine,'')='' OR a.machine=?)" +
      " AND (" +
      "   COALESCE(p.post_url,'')=''" +
      "   OR EXISTS (SELECT 1 FROM post_metrics sm WHERE sm.post_id=p.id" +
      "     AND sm.source='fb-reel-v5-skip'" +
      "     AND sm.id=(SELECT MAX(sm2.id) FROM post_metrics sm2 WHERE sm2.post_id=p.id))" +
      " )" +
      " AND COALESCE(p.post_url_tries,0)<5" +
      " AND (COALESCE(p.post_url_checked_at,'')='' OR datetime(p.post_url_checked_at)<=datetime(?))" +
      " ORDER BY datetime(p.published_at) DESC LIMIT ?",
  )
    .bind(user.id, tsPlusMinutes(0), machine, machine, tsPlusMinutes(-20), limit)
    .all<{
      post_id: number;
      caption: string;
      link_url: string | null;
      post_url: string | null;
      part: number;
      published_at: string;
      post_url_tries: number;
      title: string;
      account_name: string;
      account_page_url: string | null;
    }>();
  return c.json({ ok: true, items: rows.results });
});

/** 客户端回传补齐/纠错后的帖子永久链接；force=1 时允许覆盖旧链接并清理错配快照。 */
app.post("/api/agent/post-urls", async (c) => {
  const user = c.get("user");
  const body = (await c.req.json().catch(() => ({}))) as {
    items?: Array<Record<string, unknown>>;
    unresolved?: unknown[];
  };
  const items = Array.isArray(body.items) ? body.items.slice(0, 40) : [];
  const unresolved = Array.isArray(body.unresolved) ? body.unresolved.slice(0, 40) : [];
  const now = nowTs();
  let saved = 0;
  for (const item of items) {
    const postId = Number(item?.post_id);
    const url = normalizePostUrl(clipText(item?.post_url, 500));
    const force = item?.force === true || item?.force === 1 || item?.force === "1";
    if (!Number.isInteger(postId) || postId <= 0 || !url) continue;
    const existing = await c.env.DB.prepare(
      "SELECT post_url FROM posts WHERE user_id=? AND id=?",
    )
      .bind(user.id, postId)
      .first<{ post_url: string | null }>();
    if (!existing) continue;
    const oldUrl = String(existing.post_url ?? "").trim();
    const changed = oldUrl !== url;
    if (!changed) {
      await c.env.DB.prepare(
        "UPDATE posts SET post_url_tries=0, post_url_checked_at=? WHERE user_id=? AND id=?",
      )
        .bind(now, user.id, postId)
        .run();
      if (force) {
        await c.env.DB.prepare(
          "DELETE FROM post_metrics WHERE post_id=? AND source='fb-reel-v5-skip'",
        )
          .bind(postId)
          .run();
      }
      continue;
    }
    if (oldUrl && !force) continue;
    await c.env.DB.prepare(
      "UPDATE posts SET post_url=?, post_url_tries=0, post_url_checked_at=? WHERE user_id=? AND id=?",
    )
      .bind(url, now, user.id, postId)
      .run();
    // 链接修正后删除旧的错配记录，让互动采集重新抓取这条帖
    await c.env.DB.prepare(
      "DELETE FROM post_metrics WHERE post_id=? AND source='fb-reel-v5-skip'",
    )
      .bind(postId)
      .run();
    saved += 1;
  }
  for (const raw of unresolved) {
    const postId = Number((raw as { post_id?: unknown } | null)?.post_id ?? raw);
    if (!Number.isInteger(postId) || postId <= 0) continue;
    await c.env.DB.prepare(
      "UPDATE posts SET post_url_tries=COALESCE(post_url_tries,0)+1, post_url_checked_at=?" +
        " WHERE user_id=? AND id=?",
    )
      .bind(now, user.id, postId)
      .run();
  }
  return c.json({ ok: true, saved, unresolved: unresolved.length });
});

/** 自动选剧动态配额：全平台活跃主页未来 7 天计划需求 ÷ 3集/部，今天全平台已入库的新剧消耗配额。 */
app.get("/api/agent/auto-select-plan", async (c) => {
  const user = c.get("user");
  try {
    await maybeRecycleStaleEpisodes(c.env.DB);
  } catch (err) {
    console.error("recycle check failed", err);
  }
  const plan = await computeAutoSelectPlan(c.env.DB, user.id, 7);
  return c.json({ ok: true, ...plan });
});

/** 共享剧集库：全平台已入库的剧，附当前用户是否已配置自己的王牌推广链接。 */
app.get("/api/agent/shared-library", async (c) => {
  const user = c.get("user");
  const db = c.env.DB;
  const drama = (c.req.query("drama") ?? "").trim();
  const allowShared = await allowSharedEpisodes(db, user.id);
  const baseSelect =
    "SELECT e.id, COALESCE(e.external_id,'') AS external_id, e.title, COALESCE(e.language,'') AS language," +
    " e.status, COALESCE(e.cover_file,'') AS cover_file, e.created_at," +
    " COALESCE(ul.promo_url,'') AS my_promo_url, COALESCE(ul.app_url,'') AS my_app_url," +
    " CASE WHEN COALESCE(ul.promo_url,'')<>'' THEN 1 ELSE 0 END AS has_my_link," +
    " CASE WHEN e.user_id=? OR EXISTS (SELECT 1 FROM user_episode_uploads ue" +
    "   WHERE ue.user_id=? AND ue.episode_id=e.id) THEN 1 ELSE 0 END AS owned" +
    " FROM episodes e LEFT JOIN user_drama_links ul ON ul.episode_id=e.id AND ul.user_id=?";
  if (drama) {
    const ep = await db
      .prepare(baseSelect + " WHERE e.external_id=? AND e.status IN ('active','offline') LIMIT 1")
      .bind(user.id, user.id, user.id, drama)
      .first<{
        id: number;
        external_id: string;
        title: string;
        language: string;
        status: string;
        cover_file: string;
        created_at: string;
        my_promo_url: string;
        my_app_url: string;
        has_my_link: number;
        owned: number;
      }>();
    if (!ep) return c.json({ ok: true, found: false });
    const full = await db.prepare("SELECT * FROM episodes WHERE id=?").bind(ep.id).first<Episode>();
    const files = full ? await episodeVideoFiles(c.env.ASSETS, full) : [];
    const owned = Number(ep.owned || 0) === 1;
    const hasCover = Boolean(String(ep.cover_file || "").trim());
    const episode = {
      ...ep,
      has_my_link: Number(ep.has_my_link || 0),
      owned,
      has_cover: hasCover,
      publishable: ep.status === "active" && hasCover && (allowShared || owned),
      // 不向其他用户暴露别人的王牌链接
      my_promo_url: Number(ep.has_my_link || 0) ? ep.my_promo_url : "",
      my_app_url: Number(ep.has_my_link || 0) ? ep.my_app_url : "",
    };
    return c.json({ ok: true, found: true, has_videos: files.length > 0, episode });
  }
  const rows = await db
    .prepare(baseSelect + " WHERE e.status IN ('active','offline') ORDER BY e.created_at, e.id")
    .bind(user.id, user.id, user.id)
    .all<{
      id: number;
      external_id: string;
      title: string;
      language: string;
      status: string;
      cover_file: string;
      created_at: string;
      my_promo_url: string;
      my_app_url: string;
      has_my_link: number;
      owned: number;
    }>();
  const episodes = rows.results.map((r) => {
    const owned = Number(r.owned || 0) === 1;
    const hasCover = Boolean(String(r.cover_file || "").trim());
    return {
      ...r,
      has_my_link: Number(r.has_my_link || 0),
      owned,
      has_cover: hasCover,
      publishable: r.status === "active" && hasCover && (allowShared || owned),
      language: normalizeLanguage(r.language) || detectLanguage(r.title, ""),
      // 不向其他用户暴露别人的王牌链接
      my_promo_url: r.has_my_link ? r.my_promo_url : "",
      my_app_url: r.has_my_link ? r.my_app_url : "",
    };
  });
  const missing = episodes.filter((e) => e.status === "active" && !e.has_my_link).length;
  return c.json({
    ok: true,
    count: episodes.length,
    missing_my_link: missing,
    episodes,
  });
});

/** 自动选剧认领：同一部新剧只允许一个选剧端拉取上传，20 分钟租约自动释放。 */
app.post("/api/agent/auto-select-claim", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  const body = (await c.req.json().catch(() => ({}))) as {
    drama_id?: unknown;
    language?: unknown;
  };
  const drama = String(body.drama_id ?? "").trim();
  if (!drama) return c.json({ ok: false, error: "缺少 drama_id" }, 400);
  const db = c.env.DB;
  const existing = await db
    .prepare("SELECT id FROM episodes WHERE external_id=? AND external_id IS NOT NULL AND external_id<>'' LIMIT 1")
    .bind(drama)
    .first<{ id: number }>();
  if (existing) return c.json({ ok: false, reason: "exists" });
  const now = nowTs();
  const expires = tsPlusMinutes(20);
  const language = String(body.language ?? "").trim().slice(0, 30);
  const res = await db
    .prepare(
      "INSERT INTO drama_claims(drama_id,user_id,machine,language,claimed_at,expires_at) VALUES(?,?,?,?,?,?)" +
        " ON CONFLICT(drama_id) DO UPDATE SET user_id=excluded.user_id, machine=excluded.machine," +
        " language=excluded.language, claimed_at=excluded.claimed_at, expires_at=excluded.expires_at" +
        " WHERE drama_claims.expires_at <= excluded.claimed_at",
    )
    .bind(drama, user.id, client?.machine ?? "", language, now, expires)
    .run();
  if (!Number(res.meta.changes || 0)) {
    return c.json({ ok: false, reason: "claimed" });
  }
  return c.json({ ok: true, expires_at: expires });
});

// ---------------------------------------------------------------- 公共主页自动创建
/** 各语言文化主题头像库（R2: assets/page-avatars/<slug>/<slug>_01..06.jpg）。 */
const PAGE_AVATAR_SETS: Record<string, { slug: string; count: number }> = {
  英语: { slug: "english", count: 6 },
  阿拉伯语: { slug: "arabic", count: 6 },
  繁体中文: { slug: "zh-hant", count: 6 },
  中文: { slug: "zh-hans", count: 6 },
  日语: { slug: "japanese", count: 6 },
  西班牙语: { slug: "spanish", count: 6 },
  韩语: { slug: "korean", count: 6 },
  泰语: { slug: "thai", count: 6 },
};

/** 客户端拉取待建页任务：先自动排队，再领取并置为 creating。 */
app.get("/api/agent/page-jobs", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  const limit = Math.max(1, Math.min(Number(c.req.query("limit") ?? 1) || 1, 5));
  try {
    await ensurePageJobs(c.env.DB, user.id);
  } catch (err) {
    console.error("ensure page jobs failed", err);
  }
  const rows = await takePageJobs(c.env.DB, user.id, client?.machine ?? "", limit);
  // 复用剧集封面图作为新建主页的头像和背景封面；按任务 ID 取两张不同封面
  const origin = originOf(c);
  const covers = await c.env.DB.prepare(
    "SELECT e.id, e.user_id, e.external_id, e.cover_file, e.language, COALESCE(e.asset_prefix,'') AS asset_prefix FROM episodes e" +
      " WHERE e.status='active' AND e.cover_file IS NOT NULL AND e.cover_file<>'' ORDER BY e.id DESC LIMIT 120",
  ).all<{
    id: number;
    user_id: number;
    external_id: string | null;
    cover_file: string;
    language: string | null;
    asset_prefix: string;
  }>();
  const coverUrls: string[] = [];
  const coversByLanguage = new Map<string, string[]>();
  for (const ep of covers.results) {
    const folder = ep.asset_prefix || `u${ep.user_id}/${ep.external_id || ep.id}`;
    const url = assetPublicUrl(origin, folder, ep.cover_file);
    coverUrls.push(url);
    const key = normalizeLanguage(ep.language);
    const list = coversByLanguage.get(key) ?? [];
    list.push(url);
    coversByLanguage.set(key, list);
  }
  return c.json({
    ok: true,
    items: rows.map((r) => {
      // 头像使用目标语言的文化主题头像库；封面从同语言剧集封面里取。
      const locale = pageLocaleFor(r.language);
      const pageLang = locale.language;
      const coverCandidates =
        (pageLang && coversByLanguage.get(pageLang)?.length
          ? coversByLanguage.get(pageLang)
          : undefined) ?? coverUrls;
      const n = coverCandidates.length;
      const coverIdx = n ? Math.abs(r.id) % n : 0;
      const coverUrl = n ? coverCandidates[coverIdx] : "";
      const avatarSet = PAGE_AVATAR_SETS[pageLang];
      let avatarUrl = "";
      if (avatarSet) {
        const idx = (Math.abs(r.id) % avatarSet.count) + 1;
        avatarUrl = `${origin}/assets/page-avatars/${avatarSet.slug}/${avatarSet.slug}_${String(idx).padStart(2, "0")}.jpg`;
      } else if (n) {
        // 未内置文化头像的语言，先用同语言剧集封面兜底
        avatarUrl = coverCandidates[(coverIdx + 1) % n];
      }
      return {
        id: r.id,
        account_id: r.account_id,
        account_page_url: r.account_page_url,
        account_name: r.account_name,
        name: r.name,
        category: r.category,
        bio: r.bio,
        language: pageLang,
        city: locale.city,
        locale: locale.locale,
        timezone: locale.timezone,
        attempts: r.attempts,
        page_url: r.page_url ?? "",
        avatar_url: avatarUrl,
        cover_url: coverUrl,
      };
    }),
  });
});

/** 手动提交建页任务：指定某个已登录的个人号。 */
app.post("/api/agent/page-jobs", async (c) => {
  const user = c.get("user");
  const body = (await c.req.json().catch(() => ({}))) as {
    account_id?: unknown;
    language?: unknown;
  };
  const accountId = Number(body.account_id);
  if (!Number.isInteger(accountId) || accountId <= 0) {
    return c.json({ error: "缺少 account_id" }, 400);
  }
  const db = c.env.DB;
  const account = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(user.id, accountId)
    .first<Account>();
  if (!account) return c.json({ error: "账号不存在" }, 404);
  if (account.platform !== "facebook_profile") {
    return c.json({ error: "只有个人主页账号可以创建公共主页" }, 400);
  }
  const active = await db
    .prepare(
      "SELECT 1 AS x FROM page_jobs WHERE account_id=? AND status IN ('queued','creating','verify_required')",
    )
    .bind(accountId)
    .first();
  if (active) return c.json({ ok: true, deduped: true });
  const language = typeof body.language === "string" ? body.language.trim().slice(0, 20) : "";
  const created = await createPageJob(db, user.id, accountId, language);
  if (!created.ok) return c.json({ error: created.error ?? "提交失败" }, 400);
  await audit(c, "page_job_create", `account:${accountId}`, "");
  return c.json({ ok: true, id: created.id ?? 0 });
});

/** 主页创建页：个人号建页入口与任务列表。 */
app.get("/page-jobs", async (c) => {
  const user = c.get("user");
  try {
    await ensurePageJobs(c.env.DB, user.id);
  } catch (err) {
    console.error("ensure page jobs failed", err);
  }
  return c.html(await viewPageJobs(c.env, user, c.req.query("msg") ?? ""));
});

app.post("/page-jobs", async (c) => {
  const user = c.get("user");
  const f = await formReader(c);
  const action = f("action") || "create";
  const db = c.env.DB;
  let message = "";
  if (action === "create") {
    const accountId = Number(f("account_id"));
    const res = await createPageJob(db, user.id, accountId, f("language").trim());
    if (!res.ok) message = res.error ?? "提交失败";
    else if (res.deduped) message = "该账号已有进行中的建页任务";
    else {
      message = `已排队：${res.id ? `任务 #${res.id}` : "任务已创建"}`;
      await audit(c, "page_job_create", `account:${accountId}`, "");
    }
  } else if (action === "retry") {
    message = (await requeuePageJob(db, user.id, Number(f("id")))) ? "已重新排队" : "任务不存在";
  } else if (action === "cancel") {
    message = (await cancelPageJob(db, user.id, Number(f("id")))) ? "已取消任务" : "任务不存在";
  } else {
    message = "未知操作";
  }
  return c.redirect(`/page-jobs?msg=${encodeURIComponent(message)}`, 303);
});

/** 建页结果回报：created 登记账号并挂养号计划；verify_required 停在人工；failed 换名重试。 */
app.post("/api/agent/page-jobs/:id/result", async (c) => {
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  if (!Number.isFinite(id)) return c.json({ error: "任务 ID 无效" }, 400);
  const body = (await c.req.json().catch(() => ({}))) as {
    status?: string;
    page_url?: string;
    name?: string;
    note?: string;
    cooldown_min?: unknown;
  };
  const db = c.env.DB;
  const job = await db
    .prepare("SELECT * FROM page_jobs WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<PageJob>();
  if (!job) return c.json({ error: "任务不存在" }, 404);
  const status = (body.status ?? "").trim();
  const note = clipText(body.note, 300);

  if (status === "rate_limited") {
    // FB 提示近期创建主页过多：不消耗重试次数、不改任务名称；把任务放回队列并给账号设置冷却。
    const rawMin = Number(body.cooldown_min ?? 20);
    const cooldownMin = Math.max(5, Math.min(Number.isFinite(rawMin) ? Math.round(rawMin) : 20, 180));
    const until = plusMinutes(cooldownMin);
    const now = nowTs();
    const reason = note || `FB 限制建页频率，${cooldownMin} 分钟后自动重试`;
    await db
      .prepare(
        "UPDATE page_jobs SET status='queued', error=?, verify_note='', updated_at=?" +
          " WHERE id=? AND user_id=?",
      )
      .bind(reason, now, id, user.id)
      .run();
    await db
      .prepare("UPDATE accounts SET page_status='queued', page_block_until=? WHERE user_id=? AND id=?")
      .bind(until, user.id, job.account_id)
      .run();
    await audit(c, "page_job_rate_limited", `account:${job.account_id}`, reason);
    return c.json({
      ok: true,
      rate_limited: true,
      cooldown_min: cooldownMin,
      next_attempt_at: until,
      retry_after_sec: cooldownMin * 60,
    });
  }

  if (status === "created") {
    const account = await settlePageCreated(
      db,
      user.id,
      job,
      body.page_url ?? "",
      originOf(c),
      body.name ?? "",
    );
    if (!account) return c.json({ error: "主页链接无效" }, 400);
    await db
      .prepare("UPDATE page_jobs SET status='created', page_url=?, error='', updated_at=? WHERE id=?")
      .bind(account.page_url ?? "", nowTs(), id)
      .run();
    const createdMachine =
      c.get("client")?.machine ?? (account.machine || account.assigned_machine || "");
    // 建页完成的账号自动绑定到创建它的机器，避免后台显示「未绑定机器 / 待绑定」
    if (createdMachine) {
      await db
        .prepare(
          "UPDATE accounts SET machine=?, assigned_machine=? WHERE user_id=? AND id=?" +
            " AND (machine='' OR machine IS NULL OR machine=?)",
        )
        .bind(createdMachine, createdMachine, user.id, account.id, createdMachine)
        .run();
      account.machine = createdMachine;
      account.assigned_machine = createdMachine;
    }
    // 新主页环境继承来源个人号的出口区域/时区，避免个人号 US、新主页 Environment 默认落到 HK 导致 Facebook 验证。
    const sourceEnv = await db
      .prepare(
        "SELECT egress_region, timezone FROM browser_envs WHERE user_id=? AND account_id=? AND status<>'retired' ORDER BY id LIMIT 1",
      )
      .bind(user.id, job.account_id)
      .first<{ egress_region: string; timezone: string }>();
    const env = await ensureBrowserEnv(
      db,
      user.id,
      account.id,
      envPlatformOf(account.platform),
      createdMachine,
      {
        egressRegion: sourceEnv?.egress_region || requestRegion(c),
        timezone: sourceEnv?.timezone || undefined,
      },
    );
    await audit(c, "page_job_created", `account:${account.id}`, `${job.name} ${account.page_url ?? ""}`);
    return c.json({
      ok: true,
      account_id: account.id,
      warmup_until: account.warmup_until ?? "",
      env: envPublic(env),
    });
  }

  if (status === "verify_required") {
    const attempts = Number(job.attempts ?? 0) + 1;
    await db
      .prepare("UPDATE page_jobs SET status='verify_required', attempts=?, verify_note=?, updated_at=? WHERE id=?")
      .bind(attempts, note || "触发验证码或身份确认", nowTs(), id)
      .run();
    await db
      .prepare("UPDATE accounts SET page_status='verify_required' WHERE user_id=? AND id=?")
      .bind(user.id, job.account_id)
      .run();
    await sendAlert(
      c.env,
      user.id,
      "fail",
      `【主页创建需人工】账号 #${job.account_id} 创建主页「${job.name}」时触发验证，请在客户端浏览器完成验证后继续。${note}`,
    );
    if (attempts >= 2) {
      await db
        .prepare("UPDATE accounts SET page_block_until=? WHERE user_id=? AND id=?")
        .bind(tsPlusMinutes(72 * 60), user.id, job.account_id)
        .run();
    }
    return c.json({ ok: true, attempts });
  }

  const result = await retryPageJob(db, user.id, job, note || "建页失败", 72);
  if (result.blocked) {
    await sendAlert(
      c.env,
      user.id,
      "fail",
      `【主页创建失败】账号 #${job.account_id} 连续失败 ${Number(job.attempts ?? 0) + 1} 次已暂停 72 小时：${note}`,
    );
  }
  await audit(c, "page_job_failed", `account:${job.account_id}`, note);
  return c.json({ ok: true, ...result });
});

// ---------------------------------------------------------------- 主页资料巡检（头像 / 封面）
/** 主页资料巡检已取消：头像在创建主页时处理，不再下发巡检/补全任务。 */
app.get("/api/agent/page-profile/tasks", async (c) => {
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证访问" }, 401);
  await touchClient(c, client);
  return c.json({ ok: true, items: [], disabled: true });
});

/** 客户端回报主页资料巡检/补全结果（头像/封面状态、实际主页名称）。 */
app.post("/api/agent/accounts/:id/profile", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证访问" }, 401);
  await touchClient(c, client);
  const id = Number(c.req.param("id"));
  if (!Number.isFinite(id)) return c.json({ error: "账号 ID 无效" }, 400);
  const body = (await c.req.json().catch(() => ({}))) as {
    name?: string;
    avatar_ok?: unknown;
    cover_ok?: unknown;
    note?: string;
    health?: string;
  };
  const db = c.env.DB;
  const row = await db
    .prepare("SELECT id FROM accounts WHERE user_id=? AND id=? AND (machine=? OR machine='' OR machine IS NULL)")
    .bind(user.id, id, client.machine)
    .first<{ id: number }>();
  if (!row) return c.json({ error: "账号不存在或未绑定本机" }, 404);
  const hasAvatar = body.avatar_ok !== undefined && body.avatar_ok !== null;
  const hasCover = body.cover_ok !== undefined && body.cover_ok !== null;
  const avatarOk = body.avatar_ok === true || Number(body.avatar_ok) === 1 ? 1 : 0;
  const coverOk = body.cover_ok === true || Number(body.cover_ok) === 1 ? 1 : 0;
  const note = clipText(body.note ?? "", 200);
  const cleanName = cleanFbAccountName(clipText(body.name ?? "", 120));
  const healthRaw = clipText(body.health ?? "", 20).toLowerCase();
  const health = ["ok", "restricted", "login_required", "error"].includes(healthRaw)
    ? healthRaw
    : "";
  await db
    .prepare(
      "UPDATE accounts SET avatar_ok=CASE WHEN ? THEN ? ELSE avatar_ok END," +
        " cover_ok=CASE WHEN ? THEN ? ELSE cover_ok END," +
        " profile_checked_at=?, profile_note=?," +
        " health=CASE WHEN ?<>'' THEN ? ELSE health END," +
        " name=CASE WHEN ?<>'' THEN ? ELSE name END" +
        " WHERE user_id=? AND id=?",
    )
    .bind(
      hasAvatar ? 1 : 0,
      avatarOk,
      hasCover ? 1 : 0,
      coverOk,
      nowTs(),
      note,
      health,
      health,
      cleanName,
      cleanName,
      user.id,
      id,
    )
    .run();
  if (health === "restricted") {
    // 资料巡检发现临时限制/风控：该主页转人工处理，并联动暂停同源其他主页继续接任务
    await db
      .prepare(
        "UPDATE accounts SET status='manual', last_error=?, manual_note=?," +
          " paused_until='', pause_reason='' WHERE user_id=? AND id=? AND status='active'",
      )
      .bind(
        note || "资料巡检发现主页临时限制/风控",
        "主页被临时限制/风控，需人工处理",
        user.id,
        id,
      )
      .run();
    const pausedRes = await pauseSameSourcePages(
      db,
      user.id,
      id,
      "资料巡检发现临时限制/风控",
      SOURCE_RISK_PAUSE_MINUTES,
    );
    if (pausedRes.paused.length) {
      const ids = pausedRes.paused.map((row) => `#${row.id}`).join(",");
      await audit(
        c,
        "account_siblings_paused",
        `source:${pausedRes.sourceId}`,
        `主页 #${id} 资料巡检发现受限，联动暂停 ${ids} 至 ${tsPlusMinutes(SOURCE_RISK_PAUSE_MINUTES)}`,
      );
    }
  }
  return c.json({ ok: true });
});

/**
 * 机器凭证注册：用用户主 Token 调用，每台机器换一个独立 Token。
 * 同名机器但 instance_id 不同视为冲突（409），防止两台客户端共用机器名串任务。
 */
app.post("/api/client/register", async (c) => {
  const user = c.get("user");
  const body = (await c.req.json().catch(() => ({}))) as {
    machine?: string;
    instance_id?: string;
    role?: string;
    pc_type?: string;
    pc_info?: unknown;
  };
  const machine = clipText(body.machine, 64);
  const instanceId = clipText(body.instance_id, 64);
  const clientRole = clipText(body.role, 16) || "publish";
  const pcType = normalizePcType(body.pc_type);
  const pcInfo = pcInfoJson(body.pc_info);
  if (!machine) return c.json({ error: "缺少 machine" }, 400);
  if (!instanceId) return c.json({ error: "缺少 instance_id" }, 400);
  const db = c.env.DB;
  const ip = requestIp(c);
  const seenAt = new Date().toISOString();
  const existing = await db
    .prepare("SELECT id,machine,instance_id,token FROM clients WHERE user_id=? AND machine=?")
    .bind(user.id, machine)
    .first<{ id: number; machine: string; instance_id: string; token: string }>();
  if (existing) {
    if (existing.instance_id && existing.instance_id !== instanceId) {
      return c.json(
        {
          error: "machine_taken",
          message:
            `机器名「${machine}」已被另一台机器使用，请换一个机器名（如 ${machine}-02）；` +
            "如确认是本机重装，请到服务端「设置 → 客户端机器凭证」移除旧记录。",
        },
        409,
      );
    }
    if (!existing.instance_id) {
      await db.prepare("UPDATE clients SET instance_id=? WHERE id=?")
        .bind(instanceId, existing.id)
        .run();
    }
    await db
      .prepare(
        "UPDATE clients SET last_ip=?, last_seen_at=?," +
          " role=CASE WHEN ?<>'' THEN ? ELSE role END," +
          " pc_type=CASE WHEN ?<>'' THEN ? ELSE pc_type END," +
          " pc_info=CASE WHEN ?<>'' THEN ? ELSE pc_info END WHERE id=?",
      )
      .bind(ip, seenAt, clientRole, clientRole, pcType, pcType, pcInfo, pcInfo, existing.id)
      .run();
    await syncCloudComputerFromClient(c, user.id, machine, pcType, pcInfo);
    return c.json({ ok: true, machine, token: existing.token, client_id: existing.id, reused: true });
  }
  // 新机器注册硬性校验：普通用户/代理商必须有生效订阅，且已注册机器数不能超过授权台数
  if (user.role !== "admin") {
    const sub = await effectiveSubscription(db, user.id);
    const licensed = sub.active ? sub.machines : 0;
    const countRow = await db
      .prepare("SELECT COUNT(*) AS c FROM clients WHERE user_id=?")
      .bind(user.id)
      .first<{ c: number }>();
    const registered = Number(countRow?.c ?? 0);
    if (!sub.active) {
      return c.json(
        {
          error: "subscription_required",
          message:
            "当前账号未授权或订阅已到期，无法注册客户端机器；请到「订阅授权」下单并等待管理员/代理商确认授权",
        },
        403,
      );
    }
    if (registered >= licensed) {
      return c.json(
        {
          error: "machine_limit",
          message:
            `当前账号可注册机器数为 ${licensed} 台，已注册 ${registered} 台；` +
            "请到「订阅授权」增加授权台数，或联系管理员/代理商，或在「设置」中移除不用的旧机器",
        },
        403,
      );
    }
  }
  const token = randomToken(24);
  const res = await db
    .prepare(
      "INSERT INTO clients(user_id,machine,instance_id,token,last_ip,last_seen_at,created_at,pc_type,pc_info,role)" +
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
    )
    .bind(user.id, machine, instanceId, token, ip, seenAt, seenAt, pcType, pcInfo, clientRole)
    .run();
  await syncCloudComputerFromClient(c, user.id, machine, pcType, pcInfo);
  return c.json({
    ok: true,
    machine,
    token,
    client_id: Number(res.meta.last_row_id),
    role: clipText(body.role, 16) || "publish",
    reused: false,
  });
});

/** 发布程序拉取统一下发的发布策略与账号状态（必须带机器 Token）。 */
app.get("/api/client/policy", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请升级客户端，改用机器凭证访问" }, 401);
  const machine = client.machine;
  await touchClient(c, client);
  const policy = await getPublishPolicy(c.env.DB, user.id);
  const rows = await c.env.DB.prepare(
      "SELECT id,name,page_url,fail_streak,paused_until,created_at FROM accounts" +
        " WHERE user_id=? AND machine=? AND platform='facebook' ORDER BY id",
    )
      .bind(user.id, machine)
      .all<{
        id: number;
        name: string;
        page_url: string | null;
        fail_streak: number;
        paused_until: string;
        created_at: string;
      }>();
  return c.json({
    ok: true,
    machine,
    now: nowTs(),
    policy,
    accounts: rows.results.map((a) => ({
      ...a,
      effective_daily: accountDailyLimit(policy, a.created_at),
    })),
  });
});

/**
 * 客户端日志上传：只在后台发起拉取请求（或客户端手动上传）时接收，
 * 日志片段写入 R2 临时目录供分析，不写入 D1；D1 只记录请求元数据。
 * 旧版客户端无请求 ID 的自动上传直接忽略，避免继续消耗额度。
 */
app.post("/api/client/logs", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请升级客户端，改用机器凭证上报日志" }, 401);
  const body = (await c.req.json().catch(() => ({}))) as {
    request_id?: number;
    manual?: boolean;
    role?: string;
    version?: string;
    seq?: number;
    done?: boolean;
    lines?: Array<{ ts?: string; level?: string; msg?: string }>;
  };
  const machine = client.machine;
  await touchClient(c, client);
  const role = clipText(body.role, 16) || "publish";
  const version = clipText(body.version, 32);
  const lines = (Array.isArray(body.lines) ? body.lines : [])
    .slice(0, 500)
    .map((item) => ({
      ts: clipText(item?.ts, 32) || nowTs(),
      level: clipText(item?.level, 16) || "info",
      msg: clipText(item?.msg, 8000),
    }))
    .filter((l) => l.msg);
  const db = c.env.DB;
  const now = nowTs();
  const seq = Math.max(0, Math.floor(Number(body.seq ?? 0) || 0));
  const done = body.done === true;
  let requestId = Math.max(0, Math.floor(Number(body.request_id ?? 0) || 0));
  if (!requestId) {
    if (body.manual !== true) return c.json({ ok: true, accepted: 0, ignored: true });
    if (!lines.length) return c.json({ ok: true, accepted: 0 });
    const created = await db
      .prepare(
        "INSERT INTO log_requests(user_id,machine,role,hours,keyword,status,requested_at,expires_at,created_at)" +
          " VALUES(?,?,?,24,'','uploading',?,?,?)",
      )
      .bind(user.id, machine, role, now, tsPlusMinutes(120), now)
      .run();
    requestId = Number(created.meta.last_row_id ?? 0);
  }
  const req = await db
    .prepare("SELECT id, machine, status FROM log_requests WHERE user_id=? AND id=?")
    .bind(user.id, requestId)
    .first<{ id: number; machine: string; status: string }>();
  if (!req) return c.json({ error: "日志请求不存在" }, 404);
  if (req.machine !== machine) return c.json({ error: "日志请求不属于当前机器" }, 403);
  if (req.status !== "pending" && req.status !== "uploading") {
    return c.json({ error: "该日志请求已结束" }, 409);
  }
  const prefix = `logs-tmp/u${user.id}/${requestId}/`;
  if (seq === 0) {
    // 重试时先清掉上次可能残留的分片，避免重复日志
    let cursor: string | undefined;
    for (;;) {
      const listed = await c.env.ASSETS.list({ prefix, cursor, limit: 1000 });
      if (listed.objects.length) await c.env.ASSETS.delete(listed.objects.map((o) => o.key));
      if (!listed.truncated) break;
      cursor = listed.cursor;
    }
  }
  if (lines.length) {
    const key = `${prefix}${String(seq).padStart(4, "0")}-${randomToken(4)}.jsonl`;
    await c.env.ASSETS.put(key, lines.map((l) => JSON.stringify(l)).join("\n"), {
      httpMetadata: { contentType: "application/x-ndjson; charset=utf-8" },
    });
  }
  const reset = seq === 0;
  await db
    .prepare(
      "UPDATE log_requests SET parts=CASE WHEN ? THEN ? ELSE parts+? END," +
        " lines=CASE WHEN ? THEN ? ELSE lines+? END, version=?, status=?," +
        " uploaded_at=?, expires_at=? WHERE user_id=? AND id=?",
    )
    .bind(
      reset ? 1 : 0,
      lines.length ? 1 : 0,
      lines.length ? 1 : 0,
      reset ? 1 : 0,
      lines.length,
      lines.length,
      version,
      done ? "uploaded" : "uploading",
      now,
      tsPlusMinutes(120),
      user.id,
      requestId,
    )
    .run();
  return c.json({ ok: true, accepted: lines.length, request_id: requestId });
});

/** 客户端完成环境刷新后确认；清除标记，避免每次轮询重复复制登录态（Chrome 占用目录时会失败）。 */
app.post("/api/agent/envs/:env_id/refresh-ack", async (c) => {
  const user = c.get("user");
  const client = c.get("client");
  if (!client) return c.json({ error: "请使用机器凭证访问" }, 401);
  const envId = (c.req.param("env_id") || "").trim();
  if (!envId) return c.json({ error: "环境编号无效" }, 400);
  const res = await c.env.DB.prepare(
    "UPDATE browser_envs SET refresh_from_source_at='', updated_at=?" +
      " WHERE user_id=? AND env_id=? AND (machine_id=? OR lease_machine=?)",
  )
    .bind(tsPlusMinutes(0), user.id, envId, client.machine, client.machine)
    .run();
  return c.json({ ok: true, cleared: Number(res.meta.changes || 0) });
});

// 临时诊断：确认 Workers AI 绑定与返回结构（验证后删除）
app.get("/api/ai/ping", async (c) => {
  if (!c.env.AI) return c.json({ ok: false, error: "未绑定 AI" });
  try {
    const res = await c.env.AI.run("@cf/meta/llama-3.3-70b-instruct-fp8-fast", {
      messages: [
        { role: "user", content: 'Return only JSON: {"ok":true,"n":1}' },
      ],
      max_tokens: 64,
    });
    return c.json({ ok: true, res });
  } catch (err) {
    return c.json({ ok: false, error: String(err) });
  }
});

/** 用大模型生成发布规划（API 版，便于脚本或后续自动排期调用）。 */
app.post("/api/plans/ai-generate", async (c) => {
  const user = c.get("user");
  const body = (await c.req.json().catch(() => ({}))) as {
    date?: string;
    per_account?: number;
    windows?: string;
  };
  const rawDate = String(body.date ?? "").trim();
  const date = /^\d{4}-\d{2}-\d{2}$/.test(rawDate) ? rawDate : todayStr();
  const policy = await getPublishPolicy(c.env.DB, user.id);
  const perAccount = Math.max(
    1,
    Math.min(Number(body.per_account) || policy.daily_limit || 1, 3),
  );
  const windows = String(body.windows ?? "").trim() || policy.windows;
  const res = await generateAiPlans(c.env, user.id, originOf(c), { date, perAccount, windows });
  return c.json({ ok: true, ...res });
});

app.get("/package/download", async (c) => {
  const data = await packageText(c.env.DB, c.get("user").id);
  return new Response(data, {
    headers: {
      "Content-Type": "text/plain; charset=utf-8",
      "Content-Disposition": `attachment; filename="package_${todayStr()}.txt"`,
    },
  });
});

// 客户端安装包下载（R2: downloads/wangpai-client.zip）
app.get("/download/wangpai-client.zip", async (c) => {
  const obj = await c.env.ASSETS.get("downloads/wangpai-client.zip");
  if (!obj) return c.text("客户端安装包尚未上传", 404);
  return new Response(obj.body, {
    headers: {
      "Content-Type": "application/zip",
      "Content-Disposition": 'attachment; filename="wangpai-client.zip"',
      "Cache-Control": "public, max-age=300",
    },
  });
});

// 客户端自动更新：版本清单与单文件程序
app.get("/download/version.json", async (c) => {
  const obj = await c.env.ASSETS.get("downloads/version.json");
  if (!obj) return c.json({ version: "", notes: "" }, 404);
  return new Response(obj.body, {
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
    },
  });
});

// 客户端只分发 exe，不再提供 py 源码下载
// 客户端一键安装脚本：下载发布/选剧 exe 并创建桌面快捷方式
app.get("/download/install_env.bat", async (c) => {
  const obj = await c.env.ASSETS.get("downloads/install_env.bat");
  if (!obj) return c.text("安装脚本尚未上传", 404);
  return new Response(obj.body, {
    headers: {
      "Content-Type": "application/octet-stream",
      "Content-Disposition": 'attachment; filename="install_env.bat"',
      "Content-Length": String(obj.size),
      "Cache-Control": "no-store",
    },
  });
});

// 独立 exe（自动更新下载用）；旧客户端地址指向发布版
const exeResponse = async (
  c: Ctx,
  key: string,
  filename: string,
): Promise<Response> => {
  const obj = await c.env.ASSETS.get(key);
  if (!obj) return c.text("客户端 exe 尚未上传", 404);
  return new Response(obj.body, {
    headers: {
      "Content-Type": "application/octet-stream",
      "Content-Disposition": `attachment; filename="${filename}"`,
      "Content-Length": String(obj.size),
      "Cache-Control": "no-store",
    },
  });
};

app.get("/download/wangpai-client.exe", (c) =>
  exeResponse(c, "downloads/wangpai-publish.exe", "wangpai-client.exe"),
);
app.get("/download/wangpai-publish.exe", (c) =>
  exeResponse(c, "downloads/wangpai-publish.exe", "wangpai-publish.exe"),
);
app.get("/download/wangpai-pull.exe", (c) =>
  exeResponse(c, "downloads/wangpai-pull.exe", "wangpai-pull.exe"),
);
app.get("/download/wangpai-hitlist.exe", (c) =>
  exeResponse(c, "downloads/wangpai-hitlist.exe", "wangpai-hitlist.exe"),
);
// 发布程序视频首帧封面处理组件（完整 ffmpeg，含 H.264/MP4 支持）
app.get("/download/tools/ffmpeg-win64.zip", async (c) => {
  const obj = await c.env.ASSETS.get("downloads/tools/ffmpeg-win64.zip");
  if (!obj) return c.text("视频处理组件尚未上传", 404);
  return new Response(obj.body, {
    headers: {
      "Content-Type": "application/zip",
      "Content-Length": String(obj.size),
      "Content-Disposition": 'attachment; filename="ffmpeg-win64.zip"',
      "Cache-Control": "public, max-age=86400",
    },
  });
});
// 精简模式：小型启动器、共享运行环境安装包、程序更新包与更新清单（R2: downloads/thin/*）
app.get("/download/thin/:name", async (c) => {
  const name = c.req.param("name");
  const safeName = /^(?:fastdrama|wangpai)-[a-z0-9.-]+\.(?:exe|zip)$/.test(name);
  if (!safeName && name !== "version.json") {
    return c.notFound();
  }
  const obj = await c.env.ASSETS.get(`downloads/thin/${name}`);
  if (!obj) return c.notFound();
  const contentType =
    name === "version.json"
      ? "application/json; charset=utf-8"
      : name.endsWith(".zip")
        ? "application/zip"
        : "application/octet-stream";
  return new Response(obj.body, {
    headers: {
      "Content-Type": contentType,
      "Content-Length": String(obj.size),
      "Content-Disposition": `attachment; filename="${name}"`,
      "Cache-Control": name === "version.json" ? "no-store" : "public, max-age=300",
    },
  });
});
// 下载页对未登录也开放；已登录时带上用户，右侧账号菜单才完整
app.get("/download", async (c) => c.html(viewDownload(await cookieUser(c))));

// 素材：R2 直出，支持 Range 便于拖动视频进度
app.get("/assets/*", async (c) => {
  let rel: string;
  try {
    rel = decodeURIComponent(c.req.path.slice("/assets/".length));
  } catch {
    return c.html(notFoundPage("路径无效", "素材路径无法解析"), 400);
  }
  const key = `assets/${rel}`;
  const meta = await c.env.ASSETS.head(key);
  if (!meta) return c.html(notFoundPage("素材不存在", `R2 中没有 ${key}`), 404);

  const size = meta.size;
  let start = 0;
  let end = size - 1;
  let partial = false;
  const m = /^bytes=(\d*)-(\d*)$/.exec((c.req.header("range") ?? "").trim());
  if (m && (m[1] || m[2])) {
    if (m[1]) {
      start = Number(m[1]);
      if (m[2]) end = Math.min(Number(m[2]), size - 1);
    } else {
      start = Math.max(size - Number(m[2]), 0);
    }
    if (start > end || start >= size) {
      return new Response(null, {
        status: 416,
        headers: { "Content-Range": `bytes */${size}` },
      });
    }
    partial = true;
  }

  const obj = await c.env.ASSETS.get(
    key,
    partial ? { range: { offset: start, length: end - start + 1 } } : undefined,
  );
  if (!obj) return c.html(notFoundPage("素材不存在", `R2 中没有 ${key}`), 404);

  const headers = new Headers();
  headers.set("Content-Type", meta.httpMetadata?.contentType || mimeOf(key));
  headers.set("Content-Length", String(end - start + 1));
  headers.set("Accept-Ranges", "bytes");
  headers.set("Cache-Control", "public, max-age=3600");
  if (partial) headers.set("Content-Range", `bytes ${start}-${end}/${size}`);
  return new Response(obj.body, { status: partial ? 206 : 200, headers });
});

// 短链：真实入库点击后 302 跳转
app.get("/l/:code", async (c) => {
  const link = await c.env.DB.prepare("SELECT * FROM links WHERE code=?")
    .bind(c.req.param("code"))
    .first<Link>();
  if (!link) return c.html(notFoundPage("短链不存在", "该短链没有登记"), 404);

  const cf = (c.req.raw as unknown as {
    cf?: { country?: string; city?: string; colo?: string };
  }).cf;
  // 短链按「账号 × 剧集」复用，用 ?p=<post_id> 归因到具体帖子
  const rawPost = Number(c.req.query("p") ?? "");
  const postId = Number.isInteger(rawPost) && rawPost > 0 ? rawPost : 0;
  await c.env.DB.prepare(
    "INSERT INTO clicks(user_id,link_id,post_id,ts,ip,ua,referer,country,city,colo) VALUES(?,?,?,?,?,?,?,?,?,?)",
  )
    .bind(
      link.user_id,
      link.id,
      postId,
      nowTs(),
      c.req.header("CF-Connecting-IP") ?? "",
      (c.req.header("user-agent") ?? "").slice(0, 300),
      (c.req.header("referer") ?? "").slice(0, 300),
      cf?.country ?? "",
      cf?.city ?? "",
      cf?.colo ?? "",
    )
    .run();
  return c.redirect(link.target_url, 302);
});

// ---------------------------------------------------------------- 页面
app.get("/", async (c) => {
  const user = c.get("user");
  if (user.role === "admin") return c.redirect("/admin/data", 303);
  if (user.role === "finance") return c.redirect("/admin/subscriptions", 303);
  await checkOfflineAlerts(c.env, user.id);
  return c.html(await viewDashboard(c.env, user));
});

/** 管理员全部数据总览（只读跨租户）。 */
app.get("/admin/data", async (c) => {
  if (!isAdmin(c)) return c.redirect("/", 303);
  return c.html(await viewAdminData(c.env, c.get("user"), new URL(c.req.url).searchParams));
});

app.get("/accounts", async (c) => {
  const user = c.get("user");
  try {
    await assignPendingProfiles(c.env.DB, user.id);
  } catch (err) {
    console.error("assign pending profiles failed", user.id, err);
  }
  return c.html(
    await viewAccounts(c.env, user, c.req.query("msg") ?? "", {
      q: c.req.query("q") ?? "",
      status: c.req.query("status") ?? "",
      platform: c.req.query("platform") ?? "",
      language: c.req.query("language") ?? "",
      machine: c.req.query("machine") ?? "",
      page: c.req.query("page") ?? "",
    }),
  );
});

app.get("/envs", async (c) =>
  c.html(await viewEnvs(c.env, c.get("user"), c.req.query("msg") ?? "")),
);

/** 管理后台强制释放环境租约（机器异常退出/换机时使用）。 */
app.post("/envs/:env_id/release", async (c) => {
  const user = c.get("user");
  const envId = c.req.param("env_id");
  const ok = await forceReleaseEnvLease(c.env.DB, user.id, envId);
  if (ok) await audit(c, "env_release", envId, "管理后台强制释放租约");
  return c.redirect(`/envs?msg=${encodeURIComponent(ok ? `已释放 ${envId} 的租约` : "环境不存在")}`, 303);
});

/** 服务端导入 FB 账号：上传表格或粘贴账号行，凭证加密保存并自动分配机器。 */
app.get("/accounts/import", async (c) => {
  const user = c.get("user");
  try {
    await assignPendingProfiles(c.env.DB, user.id);
  } catch (err) {
    console.error("assign pending profiles failed", user.id, err);
  }
  return c.html(await viewImportAccounts(c.env, user));
});

app.post("/accounts/import", async (c) => {
  const user = c.get("user");
  const body = await c.req.parseBody();
  const textField = typeof body.text === "string" ? body.text : "";
  const machineField = typeof body.machine === "string" ? body.machine.trim() : "";
  const fileField = body.file;
  const file = fileField && typeof fileField !== "string" ? (fileField as File) : null;

  const rows = [...textToAccountRows(textField)];
  const fileErrors: Array<{ line: number; reason: string }> = [];
  if (file && file.size > 0) {
    try {
      const fileRows = await fileToAccountRows(file);
      // 文件行号加偏移，避免与粘贴区行号混淆
      const offset = rows.length;
      rows.push(...fileRows.map((r) => ({ line: r.line + offset, text: r.text })));
    } catch (err) {
      fileErrors.push({
        line: 0,
        reason: `读取文件失败：${err instanceof Error ? err.message : String(err)}`,
      });
    }
  }
  const parsed = parseAccountRows(rows);
  const errors = [...fileErrors, ...parsed.errors];
  const warnings = parsed.records.flatMap((rec) =>
    rec.warnings.map((text) => ({ line: rec.line, text: `（uid 尾号 ${rec.uid.slice(-4)}）${text}` })),
  );
  if (!parsed.records.length) {
    return c.html(
      await viewImportAccounts(c.env, user, {
        msg: "没有可导入的有效账号行",
        errors,
        warnings,
      }),
    );
  }
  try {
    const result = await importFbAccounts(c.env, user.id, parsed.records, machineField);
    const { created, updated, assignments, skipped } = result;
    const waitlisted = assignments.filter((a) => a.waitlisted).length;
    const allErrors = [
      ...errors,
      ...skipped.map((s) => ({
        line: s.line,
        reason: `uid 尾号 ${s.uidTail}：${s.reason}`,
      })),
    ];
    const waitlistNote = waitlisted
      ? `，待分配 ${waitlisted} 条（今日新接额度已满或暂无可用机器，将按天自动重试）`
      : "";
    const summary =
      `导入完成：新建 ${created} 条，更新 ${updated} 条${waitlistNote}，跳过 ${allErrors.length} 行；` +
      "凭证已加密保存并等待客户端自动下发校验。";
    await audit(
      c,
      "fb_import",
      `accounts:${created}+${updated}`,
      `新建 ${created}，更新 ${updated}，待分配 ${waitlisted}，跳过 ${allErrors.length}，分配机器 ${machineField || "自动"}`,
    );
    if (allErrors.length || warnings.length) {
      return c.html(
        await viewImportAccounts(c.env, user, { msg: summary, errors: allErrors, warnings }),
      );
    }
    return c.redirect(`/accounts?msg=${encodeURIComponent(summary)}`, 303);
  } catch (err) {
    return c.html(
      await viewImportAccounts(c.env, user, {
        msg: `导入失败：${err instanceof Error ? err.message : String(err)}`,
        errors,
        warnings,
      }),
    );
  }
});

/** 更新服务端导入账号的凭证（表单提交或粘贴完整账号行）。 */
app.get("/accounts/:id/credentials", async (c) => {
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  const db = c.env.DB;
  const account = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<Account>();
  if (!account) return c.html(notFoundPage("账号不存在", "该账号不存在或已删除。"), 404);
  const cred = await db
    .prepare(
      "SELECT fb_uid,email,verify_state,verify_note,cred_updated_at FROM fb_credentials" +
        " WHERE user_id=? AND account_id=?",
    )
    .bind(user.id, id)
    .first<{
      fb_uid: string;
      email: string;
      verify_state: string;
      verify_note: string;
      cred_updated_at: string;
    }>();
  if (!cred) {
    return c.redirect(
      `/accounts?msg=${encodeURIComponent("该账号不是服务端导入账号，没有可更新的凭证")}`,
      303,
    );
  }
  return c.html(viewAccountCredentials(user, account, cred));
});

app.post("/accounts/:id/credentials", async (c) => {
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  const f = await formReader(c);
  const db = c.env.DB;
  const account = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<Account>();
  const cred = account
    ? await db
        .prepare("SELECT * FROM fb_credentials WHERE user_id=? AND account_id=?")
        .bind(user.id, id)
        .first<{
          fb_uid: string;
          email: string;
          password_enc: string;
          twofa_enc: string;
          cookie_enc: string;
          verify_state: string;
          verify_note: string;
          cred_updated_at: string;
        }>()
    : null;
  if (!account || !cred) {
    return c.redirect(`/accounts?msg=${encodeURIComponent("账号不存在或不是服务端导入账号")}`, 303);
  }
  const line = f("line").trim();
  let cookie = f("cookie").trim();
  let password = f("password");
  let twofa = f("twofa").trim();
  let email = f("email").trim();
  let uid = cred.fb_uid;
  if (line) {
    const parsed = parseAccountRows([{ line: 1, text: line }]);
    const rec = parsed.records[0];
    if (!rec) {
      const reason = parsed.errors[0]?.reason ?? "账号行格式不正确";
      return c.html(
        viewAccountCredentials(user, account, cred, `保存失败：${reason}`),
      );
    }
    if (rec.uid !== cred.fb_uid) {
      return c.html(
        viewAccountCredentials(
          user,
          account,
          cred,
          `保存失败：粘贴的账号 uid 尾号 ${rec.uid.slice(-4)} 与当前账号不一致`,
        ),
      );
    }
    uid = rec.uid;
    password = rec.password;
    twofa = rec.twofa;
    email = rec.email || email;
  }
  if (!cookie) {
    return c.html(viewAccountCredentials(user, account, cred, "保存失败：Cookie 不能为空"));
  }
  if (!cookie.includes(`c_user=${uid}`) || !/(?:^|;\s*)xs=/.test(cookie)) {
    return c.html(
      viewAccountCredentials(user, account, cred, "保存失败：Cookie 缺少 c_user/xs 或与 uid 不一致"),
    );
  }
  const now = nowTs();
  const passwordEnc = password ? await encryptCred(c.env, password) : cred.password_enc;
  const twofaEnc = twofa ? await encryptCred(c.env, twofa) : cred.twofa_enc;
  const cookieEnc = await encryptCred(c.env, cookie);
  await db
    .prepare(
      "UPDATE fb_credentials SET email=?, password_enc=?, twofa_enc=?, cookie_enc=?," +
        " cred_updated_at=?, verify_state='pending', verify_note='', updated_at=?" +
        " WHERE user_id=? AND account_id=?",
    )
    .bind(email || cred.email, passwordEnc, twofaEnc, cookieEnc, now, now, user.id, id)
    .run();
  await db
    .prepare(
      "UPDATE accounts SET status='pending', page_auto=1, machine='', last_error=''," +
        " manual_note='', provision_lease_until='', provision_attempts=0" +
        " WHERE user_id=? AND id=?",
    )
    .bind(user.id, id)
    .run();
  await audit(c, "fb_credentials_update", `account:${id}`, `uid 尾号 ${uid.slice(-4)} 已更新并重新下发`);
  return c.redirect(
    `/accounts?msg=${encodeURIComponent(`账号 #${id} 凭证已更新，已重新加入下发队列`)}`,
    303,
  );
});

/** 重新下发：把待人工/停用/已激活的导入账号放回待下发队列。 */
app.post("/accounts/:id/requeue", async (c) => {
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  const db = c.env.DB;
  const cred = await db
    .prepare("SELECT 1 AS x FROM fb_credentials WHERE user_id=? AND account_id=?")
    .bind(user.id, id)
    .first();
  if (!cred) return c.redirect(`/accounts?msg=${encodeURIComponent("该账号没有服务端凭证，无法重新下发")}`, 303);
  await db
    .prepare(
      "UPDATE accounts SET status='pending', machine='', last_error='', manual_note=''," +
        " provision_lease_until='', provision_attempts=0 WHERE user_id=? AND id=?",
    )
    .bind(user.id, id)
    .run();
  await db
    .prepare(
      "UPDATE fb_credentials SET verify_state='pending', verify_note='', updated_at=?" +
        " WHERE user_id=? AND account_id=?",
    )
    .bind(nowTs(), user.id, id)
    .run();
  await audit(c, "fb_requeue", `account:${id}`, "重新加入下发队列");
  return c.redirect(`/accounts?msg=${encodeURIComponent(`账号 #${id} 已重新加入下发队列`)}`, 303);
});

/** 改派机器：空值表示自动分配；手动指定和自动分配都执行容量与每日接入额度校验。 */
app.post("/accounts/:id/assign", async (c) => {
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  const f = await formReader(c);
  const requested = f("machine").trim();
  const db = c.env.DB;
  const account = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<Account>();
  if (!account) return c.redirect(`/accounts?msg=${encodeURIComponent("账号不存在")}`, 303);
  const current = (account.assigned_machine || "").trim();
  if (requested && requested === current) {
    return c.redirect(`/accounts?msg=${encodeURIComponent("机器未变化")}`, 303);
  }
  const pages = await activePagesOfProfile(db, user.id, id);
  let target = "";
  if (requested) {
    const cap = await getPublishMachineCapacity(db, user.id, requested);
    if (!cap) {
      return c.redirect(
        `/accounts?msg=${encodeURIComponent(`机器「${requested}」不存在或不是发布程序机器`)}`,
        303,
      );
    }
    const check = checkMachineCapacity(cap, { pages });
    if (!check.ok) {
      return c.redirect(
        `/accounts?msg=${encodeURIComponent(check.reason ?? "目标机器不可用")}`,
        303,
      );
    }
    target = requested;
  } else {
    const caps = await listPublishMachines(db, user.id);
    const best = pickBestMachine(caps, pages);
    target = best?.machine ?? "";
  }
  if (target && target !== current) {
    const claim = await claimMachineIntakeSlot(db, user.id, target, id);
    if (!claim.ok) {
      return c.redirect(
        `/accounts?msg=${encodeURIComponent(
          `机器「${target}」今日新接个人号额度已满（每台每天 1 个）`,
        )}`,
        303,
      );
    }
  }
  await db
    .prepare(
      "UPDATE accounts SET assigned_machine=?, status='pending', machine='', last_error=''," +
        " manual_note='', provision_lease_until='', provision_attempts=0" +
        " WHERE user_id=? AND id=?",
    )
    .bind(target, user.id, id)
    .run();
  await db
    .prepare(
      "UPDATE fb_credentials SET verify_state='pending', verify_note='', updated_at=?" +
        " WHERE user_id=? AND account_id=?",
    )
    .bind(nowTs(), user.id, id)
    .run();
  const msg = target
    ? `账号 #${id} 已${requested ? `改派到 ${target}` : `自动分配到 ${target}`}并重新下发`
    : `暂无可用机器，账号 #${id} 已进入待分配池，将在次日有额度时自动分配`;
  await audit(
    c,
    "fb_assign",
    `account:${id}`,
    requested ? `手动改派到 ${target || "待分配"}` : `自动分配 → ${target || "待分配"}`,
  );
  return c.redirect(`/accounts?msg=${encodeURIComponent(msg)}`, 303);
});

/** 跨机器一键迁移：迁移浏览器环境（冻结指纹 + 登录态）并更新账号归属机器。 */
app.post("/accounts/:id/migrate", async (c) => {
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  const f = await formReader(c);
  const target = f("machine").trim();
  const db = c.env.DB;
  const account = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<Account>();
  if (!account) return c.redirect(`/accounts?msg=${encodeURIComponent("账号不存在")}`, 303);
  if (!target) return c.redirect(`/accounts?msg=${encodeURIComponent("请选择目标机器")}`, 303);
  if (account.status !== "active") {
    return c.redirect(`/accounts?msg=${encodeURIComponent("仅启用中的账号可以迁移")}`, 303);
  }
  const targetRow = await db
    .prepare("SELECT 1 AS x FROM clients WHERE user_id=? AND machine=?")
    .bind(user.id, target)
    .first();
  if (!targetRow) {
    return c.redirect(`/accounts?msg=${encodeURIComponent(`目标机器「${target}」不存在`)}`, 303);
  }
  const group: Account[] = [account];
  if (account.platform === "facebook_profile") {
    const pages = await db
      .prepare(
        "SELECT * FROM accounts WHERE user_id=? AND platform='facebook' AND source_account_id=? AND status='active' ORDER BY id",
      )
      .bind(user.id, id)
      .all<Account>();
    group.push(...pages.results);
  }
  const envList: Array<{ accountId: number; envId: string; sourceMachine: string }> = [];
  for (const acc of group) {
    const env = await db
      .prepare(
        "SELECT * FROM browser_envs WHERE user_id=? AND account_id=? AND status<>'retired' ORDER BY id DESC LIMIT 1",
      )
      .bind(user.id, acc.id)
      .first<BrowserEnv>();
    if (!env || !env.env_id) {
      return c.redirect(
        `/accounts?msg=${encodeURIComponent(`账号 #${acc.id} 还没有浏览器环境，无法迁移`)}`,
        303,
      );
    }
    const sourceMachine =
      (env.machine_id || "").trim() ||
      (acc.platform === "facebook_profile"
        ? (acc.assigned_machine || acc.machine || "").trim()
        : (acc.machine || "").trim());
    if (!sourceMachine) {
      return c.redirect(
        `/accounts?msg=${encodeURIComponent(`账号 #${acc.id} 未绑定源机器，无法迁移`)}`,
        303,
      );
    }
    envList.push({ accountId: acc.id, envId: env.env_id, sourceMachine });
  }
  const sourceMachine = envList[0].sourceMachine;
  if (envList.some((e) => e.sourceMachine !== sourceMachine)) {
    return c.redirect(
      `/accounts?msg=${encodeURIComponent("整组账号分布在多台机器，请先在账号列表分别迁移或先统一机器")}`,
      303,
    );
  }
  if (target === sourceMachine) {
    return c.redirect(`/accounts?msg=${encodeURIComponent("目标机器与源机器相同")}`, 303);
  }
  const activeRows = await db
    .prepare("SELECT id, account_ids FROM env_migrations WHERE user_id=? AND status IN ('pending_source','ready_target')")
    .bind(user.id)
    .all<{ id: number; account_ids: string }>();
  const busyIds = new Set<number>();
  for (const row of activeRows.results) {
    for (const aid of parseIdList(row.account_ids)) busyIds.add(aid);
  }
  const conflict = group.find((acc) => busyIds.has(acc.id));
  if (conflict) {
    return c.redirect(
      `/accounts?msg=${encodeURIComponent(`账号 #${conflict.id} 已在迁移中，请等待完成或取消原任务`)}`,
      303,
    );
  }
  // 迁移不占每日新接个人号额度，但目标机器仍需满足活跃个人号 ≤7、活跃主页 ≤21 容量硬限制
  const targetCap = await getPublishMachineCapacity(db, user.id, target);
  if (!targetCap) {
    return c.redirect(
      `/accounts?msg=${encodeURIComponent(`目标机器「${target}」不存在或不是发布程序机器`)}`,
      303,
    );
  }
  const movingProfiles = group.filter((acc) => acc.platform === "facebook_profile").length;
  const movingPages = group.filter(
    (acc) => acc.platform !== "facebook_profile" && acc.status === "active",
  ).length;
  if (targetCap.profiles + movingProfiles > MAX_MACHINE_PROFILES) {
    return c.redirect(
      `/accounts?msg=${encodeURIComponent(
        `目标机器「${target}」活跃个人号将超过上限（${targetCap.profiles}/${MAX_MACHINE_PROFILES}）`,
      )}`,
      303,
    );
  }
  if (targetCap.pages + movingPages > MAX_MACHINE_PAGES) {
    return c.redirect(
      `/accounts?msg=${encodeURIComponent(
        `目标机器「${target}」活跃主页容量不足（当前 ${targetCap.pages} + 迁移 ${movingPages} > ${MAX_MACHINE_PAGES}）`,
      )}`,
      303,
    );
  }
  const now = nowTs();
  const accountIds = group.map((acc) => acc.id);
  const envIds = envList.map((e) => e.envId);
  const created = await db
    .prepare(
      "INSERT INTO env_migrations(user_id,source_machine,target_machine,account_ids,env_ids,status,created_at,updated_at)" +
        " VALUES(?,?,?,?,?,'pending_source',?,?)",
    )
    .bind(
      user.id,
      sourceMachine,
      target,
      JSON.stringify(accountIds),
      JSON.stringify(envIds),
      now,
      now,
    )
    .run();
  const pauseReason = `跨机器迁移中：${sourceMachine} → ${target}`;
  for (const acc of group) {
    await db
      .prepare("UPDATE accounts SET paused_until=?, pause_reason=? WHERE user_id=? AND id=?")
      .bind("9999-12-31 23:59:59", pauseReason, user.id, acc.id)
      .run();
  }
  const mid = Number(created.meta.last_row_id || 0);
  await audit(
    c,
    "env_migration_create",
    `migration:${mid}`,
    `账号 ${accountIds.map((x) => `#${x}`).join(",")}：${sourceMachine} → ${target}`,
  );
  return c.redirect(
    `/accounts?msg=${encodeURIComponent(
      `迁移任务 #${mid} 已创建：请保持源机器 ${sourceMachine} 与目标机器 ${target} 客户端在线；源机导出后目标机自动导入，期间账号暂停发布`,
    )}`,
    303,
  );
});

/** 取消尚未开始导出的迁移任务。 */
app.post("/accounts/migrations/:id/cancel", async (c) => {
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  const db = c.env.DB;
  const m = await db
    .prepare("SELECT * FROM env_migrations WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<EnvMigrationRow>();
  if (!m) return c.redirect(`/accounts?msg=${encodeURIComponent("迁移任务不存在")}`, 303);
  if (m.status !== "pending_source") {
    return c.redirect(
      `/accounts?msg=${encodeURIComponent("源机器已导出迁移包，无法取消；请等待目标机器导入")}`,
      303,
    );
  }
  const now = nowTs();
  for (const aid of parseIdList(m.account_ids)) {
    await db
      .prepare("UPDATE accounts SET paused_until='', pause_reason='' WHERE user_id=? AND id=?")
      .bind(user.id, aid)
      .run();
  }
  await db
    .prepare("UPDATE env_migrations SET status='failed', error='人工取消', updated_at=? WHERE user_id=? AND id=?")
    .bind(now, user.id, id)
    .run();
  await audit(c, "env_migration_cancel", `migration:${id}`, "人工取消迁移");
  return c.redirect(`/accounts?msg=${encodeURIComponent(`迁移任务 #${id} 已取消`)}`, 303);
});

/** 重试失败的迁移任务：重新排队为待源机导出，源机会重新导出最新登录态。 */
app.post("/accounts/migrations/:id/retry", async (c) => {
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  const db = c.env.DB;
  const m = await db
    .prepare("SELECT * FROM env_migrations WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<EnvMigrationRow>();
  if (!m) return c.redirect(`/accounts?msg=${encodeURIComponent("迁移任务不存在")}`, 303);
  if (m.status !== "failed") {
    return c.redirect(
      `/accounts?msg=${encodeURIComponent("只有失败的迁移任务可以重试；进行中的任务请等待完成或取消")}`,
      303,
    );
  }
  const targetRow = await db
    .prepare("SELECT 1 AS x FROM clients WHERE user_id=? AND machine=?")
    .bind(user.id, m.target_machine)
    .first();
  if (!targetRow) {
    return c.redirect(
      `/accounts?msg=${encodeURIComponent(`目标机器「${m.target_machine}」已离线或不存在，无法重试`)}`,
      303,
    );
  }
  const now = nowTs();
  const pauseReason = `跨机器迁移中：${m.source_machine} → ${m.target_machine}`;
  const accountIds = parseIdList(m.account_ids);
  const envIds = parseStrList(m.env_ids);
  const stmts: D1PreparedStatement[] = [
    ...accountIds.map((aid) =>
      db
        .prepare("UPDATE accounts SET paused_until=?, pause_reason=? WHERE user_id=? AND id=?")
        .bind("9999-12-31 23:59:59", pauseReason, user.id, aid),
    ),
    ...envIds.map((envId) =>
      db
        .prepare(
          "UPDATE browser_envs SET machine_id=?, lease_machine='', lease_token='', lease_until='', updated_at=?" +
            " WHERE user_id=? AND env_id=?",
        )
        .bind(m.source_machine, now, user.id, envId),
    ),
    db
      .prepare(
        "UPDATE env_migrations SET status='pending_source', error='', package_json='', package_bytes=0," +
          " source_cleaned_at='', updated_at=? WHERE user_id=? AND id=?",
      )
      .bind(now, user.id, id),
  ];
  await db.batch(stmts);
  await audit(c, "env_migration_retry", `migration:${id}`, `${m.source_machine} → ${m.target_machine}`);
  return c.redirect(
    `/accounts?msg=${encodeURIComponent(
      `迁移任务 #${id} 已重新排队：请保持源机器 ${m.source_machine} 与目标机器 ${m.target_machine} 客户端在线`,
    )}`,
    303,
  );
});

app.get("/account-plans", async (c) => {
  const user = c.get("user");
  await generatePlanPosts(c.env.DB, c.env.ASSETS, originOf(c), user.id);
  await maybeSyncPolicySchedule(c.env.DB, c.env.ASSETS, originOf(c), user.id);
  return c.html(await viewAccountPlans(c.env, user, c.req.query("msg") ?? ""));
});

app.post("/account-plans", async (c) => {
  const user = c.get("user");
  const f = await formReader(c);
  const action = f("action") || "save";
  const accountId = Number(f("account_id"));
  const db = c.env.DB;
  const plan = Number.isFinite(accountId)
    ? await db
        .prepare("SELECT * FROM account_plans WHERE user_id=? AND account_id=?")
        .bind(user.id, accountId)
        .first<AccountPlan>()
    : null;
  if (!plan) {
    return c.redirect(`/account-plans?msg=${encodeURIComponent("账号计划不存在，请刷新页面")}`, 303);
  }
  let message = "已保存";
  if (action === "pause" || action === "resume") {
    await db
      .prepare("UPDATE account_plans SET status=?, updated_at=? WHERE user_id=? AND id=?")
      .bind(action === "pause" ? "paused" : "active", nowTs(), user.id, plan.id)
      .run();
    message = action === "pause" ? "计划已暂停" : "计划已恢复";
  } else if (action === "generate") {
    await db
      .prepare("UPDATE account_plans SET last_generated='', updated_at=? WHERE user_id=? AND id=?")
      .bind(nowTs(), user.id, plan.id)
      .run();
    const created = await generatePlanPosts(c.env.DB, c.env.ASSETS, originOf(c), user.id);
    message = `已生成明日任务 ${created} 条`;
  } else {
    const templateId = Number(f("template_id"));
    const startDate = f("start_date").trim() || plan.start_date;
    const valid = templateId > 0
      ? await db
          .prepare("SELECT id FROM plan_templates WHERE user_id=? AND id=?")
          .bind(user.id, templateId)
          .first()
      : null;
    const nextTemplate = valid ? templateId : plan.template_id;
    // 清掉尚未发布的自动任务，让新模板立即生效
    await db
      .prepare(
        "DELETE FROM posts WHERE user_id=? AND account_id=? AND source='account_plan'" +
          " AND status IN ('draft','failed') AND plan_id IN (SELECT id FROM plans WHERE datetime(scheduled_at)>datetime(?))",
      )
      .bind(user.id, accountId, nowTs())
      .run();
    await db
      .prepare(
        "DELETE FROM plans WHERE user_id=? AND account_id=? AND note LIKE '自动计划%' AND datetime(scheduled_at)>datetime(?)" +
          " AND id NOT IN (SELECT plan_id FROM posts)",
      )
      .bind(user.id, accountId, nowTs())
      .run();
    await db
      .prepare(
        "UPDATE account_plans SET template_id=?, start_date=?, last_generated='', updated_at=?" +
          " WHERE user_id=? AND id=?",
      )
      .bind(nextTemplate, startDate, nowTs(), user.id, plan.id)
      .run();
    message = "已切换计划模板";
  }
  const actionLabel =
    action === "pause"
      ? "暂停账号计划"
      : action === "resume"
        ? "恢复账号计划"
        : action === "generate"
          ? "手动生成自动任务"
          : "切换账号计划";
  await audit(c, actionLabel, `account#${accountId}`, message);
  return c.redirect(`/account-plans?msg=${encodeURIComponent(message)}`, 303);
});

app.post("/plan-templates", async (c) => {
  const user = c.get("user");
  const body = await c.req.parseBody();
  const db = c.env.DB;
  const id = Number(body["id"] || 0);
  if (body["action"] === "delete") {
    const count = await db
      .prepare("SELECT COUNT(*) AS c FROM plan_templates WHERE user_id=?")
      .bind(user.id)
      .first<{ c: number }>();
    if ((count?.c ?? 0) <= 1) {
      return c.redirect(`/account-plans?msg=${encodeURIComponent("至少保留一个计划模板")}`, 303);
    }
    const other = await db
      .prepare("SELECT id FROM plan_templates WHERE user_id=? AND id<>? ORDER BY id LIMIT 1")
      .bind(user.id, id)
      .first<{ id: number }>();
    await db
      .prepare("UPDATE account_plans SET template_id=?, last_generated='' WHERE user_id=? AND template_id=?")
      .bind(other?.id ?? 0, user.id, id)
      .run();
    await db.prepare("DELETE FROM plan_templates WHERE user_id=? AND id=?").bind(user.id, id).run();
    await audit(c, "删除计划模板", `template#${id}`);
    return c.redirect(
      `/account-plans?msg=${encodeURIComponent("模板已删除，使用它的账号已切到其他模板")}`,
      303,
    );
  }
  const name = String(body["name"] || "").trim() || "未命名计划";
  const stages = String(body["stages"] || "").trim() || "3:1,6:2,12:3,0:9";
  const slots = String(body["daily_slots"] || "").trim() || "10:00,20:00";
  const scope = String(body["drama_scope"] || "all") === "selected" ? "selected" : "all";
  const tzRaw = String(body["timezone"] || "").trim();
  const tz = PUBLISH_TIMEZONES.some(([v]) => v === tzRaw) ? tzRaw : "America/New_York";
  const raw = body["drama_ids"];
  const ids = (Array.isArray(raw) ? raw : raw ? [raw] : [])
    .map((v) => Number(v))
    .filter((n) => Number.isFinite(n) && n > 0);
  const dramaIds = JSON.stringify([...new Set(ids)]);
  if (id) {
    await db
      .prepare(
        "UPDATE plan_templates SET name=?,stages=?,daily_slots=?,drama_scope=?,drama_ids=?,timezone=?," +
          "updated_at=? WHERE user_id=? AND id=?",
      )
      .bind(name, stages, slots, scope, dramaIds, tz, nowTs(), user.id, id)
      .run();
    await db
      .prepare("UPDATE account_plans SET last_generated='' WHERE user_id=? AND template_id=?")
      .bind(user.id, id)
      .run();
    // 清掉未发布的自动任务，让时区/时段等修改立即生效
    const affected = await db
      .prepare("SELECT account_id FROM account_plans WHERE user_id=? AND template_id=?")
      .bind(user.id, id)
      .all<{ account_id: number }>();
    for (const row of affected.results) {
      await db
        .prepare(
          "DELETE FROM posts WHERE user_id=? AND account_id=? AND source='account_plan'" +
            " AND status IN ('draft','failed') AND plan_id IN (SELECT id FROM plans WHERE datetime(scheduled_at)>datetime(?))",
        )
        .bind(user.id, row.account_id, nowTs())
        .run();
      await db
        .prepare(
          "DELETE FROM plans WHERE user_id=? AND account_id=? AND note LIKE '自动计划%' AND datetime(scheduled_at)>datetime(?)" +
            " AND id NOT IN (SELECT plan_id FROM posts)",
        )
        .bind(user.id, row.account_id, nowTs())
        .run();
    }
  } else {
    await db
      .prepare(
        "INSERT INTO plan_templates(user_id,name,stages,daily_slots,drama_scope,drama_ids,timezone,created_at,updated_at)" +
          " VALUES(?,?,?,?,?,?,?,?,?)",
      )
      .bind(user.id, name, stages, slots, scope, dramaIds, tz, nowTs(), nowTs())
      .run();
  }
  await audit(
    c,
    id ? "修改计划模板" : "新建计划模板",
    `template#${id || "new"}`,
    `${name} · 阶段 ${stages} · ${tz} · ${scope === "selected" ? "指定剧集" : "全部剧集"}`,
  );
  return c.redirect(`/account-plans?msg=${encodeURIComponent("计划模板已保存")}`, 303);
});

app.get("/episodes", async (c) =>
  c.html(await viewEpisodes(c.env, originOf(c), c.get("user"))),
);

app.get("/episodes/new", (c) => {
  const msg = c.req.query("msg") ?? "";
  return c.html(viewNewEpisode(c.get("user"), msg));
});

app.get("/episodes/:id", async (c) => {
  const id = Number.parseInt(c.req.param("id"), 10);
  if (!Number.isFinite(id)) return c.redirect("/episodes", 303);
  return c.html(
    await viewEpisodeDetail(c.env, originOf(c), id, c.get("user"), c.req.query("msg") ?? ""),
  );
});

app.get("/queue", async (c) => {
  const added = c.req.query("ai_added");
  const warn = c.req.query("ai_warn") ?? "";
  let note = c.req.query("msg") ?? "";
  if (added !== undefined) {
    note = `AI 规划完成：新增 ${Number(added) || 0} 条计划并生成文案。`;
    if (warn) note += ` ${warn}`;
  }
  return c.html(await viewQueue(c.env, c.get("user"), note, new URL(c.req.url).searchParams));
});

app.get("/package", (c) => c.redirect("/queue#package", 302));

app.get("/manual", (c) => c.html(viewManual(c.get("user"))));

app.get("/logs", async (c) =>
  c.html(await viewLogs(c.env, c.get("user"), new URL(c.req.url).searchParams)),
);

/** 发起日志拉取请求：只写请求元数据，客户端下次状态上报时按需上传日志到 R2 临时目录。 */
app.post("/logs", async (c) => {
  const user = c.get("user");
  const f = await formReader(c);
  const action = f("action") || "request";
  if (action === "request") {
    const machine = f("machine").trim();
    const role = f("role").trim() === "pull" ? "pull" : "publish";
    const hours = Math.max(1, Math.min(Number(f("hours")) || 24, 168));
    const keyword = f("keyword").trim().slice(0, 80);
    if (!machine) return c.redirect("/logs?msg=" + encodeURIComponent("请选择要拉取日志的机器"), 303);
    const owns = await c.env.DB.prepare("SELECT 1 AS x FROM clients WHERE user_id=? AND machine=?")
      .bind(user.id, machine)
      .first();
    if (!owns) {
      return c.redirect("/logs?msg=" + encodeURIComponent(`机器不存在：${machine}`), 303);
    }
    const now = nowTs();
    await c.env.DB.prepare(
      "INSERT INTO log_requests(user_id,machine,role,hours,keyword,status,requested_at,expires_at,created_at)" +
        " VALUES(?,?,?,?,?,'pending',?,?,?)",
    )
      .bind(user.id, machine, role, hours, keyword, now, tsPlusMinutes(120), now)
      .run();
    await audit(c, "log_request", `machine:${machine}`, `role=${role || "any"} hours=${hours}`);
    return c.redirect(
      "/logs?msg=" +
        encodeURIComponent(
          "已提交拉取请求：客户端下次状态上报（默认约 5 分钟内）会自动上传所选时段日志，上传完成后点「分析并清理」。",
        ),
      303,
    );
  }
  return c.redirect("/logs", 303);
});

// ---------------------------------------------------------------- 登录 / 设置 / 用户管理
/** Turnstile 站点 Key（公开）；未配置时不渲染验证组件。 */
const turnstileSiteKey = (env: Env): string => (env.TURNSTILE_SITE_KEY ?? "").trim();

/**
 * 校验 Cloudflare Turnstile 人机验证 token。
 * 未配置 TURNSTILE_SECRET_KEY 时直接放行，避免未启用时锁死后台；
 * 已配置但校验失败（含网络异常）一律拒绝。
 */
async function verifyTurnstile(c: Ctx, token: string): Promise<boolean> {
  const secret = (c.env.TURNSTILE_SECRET_KEY ?? "").trim();
  // 站点 Key 与服务端密钥需成对配置，缺任意一个时不启用，避免页面没渲染组件却强制校验
  if (!secret || !turnstileSiteKey(c.env)) return true;
  if (!token) return false;
  try {
    const body = new URLSearchParams();
    body.set("secret", secret);
    body.set("response", token);
    const ip = requestIp(c);
    if (ip) body.set("remoteip", ip);
    const res = await fetch("https://challenges.cloudflare.com/turnstile/v0/siteverify", {
      method: "POST",
      body,
    });
    const data = (await res.json().catch(() => ({}))) as { success?: boolean };
    return data.success === true;
  } catch (err) {
    console.error("turnstile verify failed", err);
    return false;
  }
}

/** Turnstile 是否真正启用：站点 Key 与服务端密钥成对配置才算启用。 */
const turnstileEnabled = (env: Env): boolean =>
  Boolean(turnstileSiteKey(env) && (env.TURNSTILE_SECRET_KEY ?? "").trim());

// 前导人机验证：验证通过写入短期签名 Cookie，再进入登录页
app.get("/verify", async (c) => {
  if (!turnstileEnabled(c.env) || (await hasHumanClearance(c))) {
    return c.redirect("/login", 303);
  }
  return c.html(viewVerify(undefined, turnstileSiteKey(c.env)));
});

app.post("/verify", async (c) => {
  if (!turnstileEnabled(c.env) || (await hasHumanClearance(c))) {
    return c.redirect("/login", 303);
  }
  const f = await formReader(c);
  const siteKey = turnstileSiteKey(c.env);
  if (!(await verifyTurnstile(c, f("cf-turnstile-response")))) {
    return c.html(viewVerify("人机验证失败，请重试", siteKey), 403);
  }
  await grantHumanClearance(c);
  return c.redirect("/login", 303);
});

app.get("/login", async (c) => {
  if (turnstileEnabled(c.env) && !(await hasHumanClearance(c))) {
    return c.redirect("/verify", 303);
  }
  return c.html(viewLogin());
});

app.post("/login", async (c) => {
  const f = await formReader(c);
  const postedEmail = f("email").trim();
  if (turnstileEnabled(c.env) && !(await hasHumanClearance(c))) {
    // 未走前导验证页时，兼容随表单提交有效 Turnstile token 的直接提交
    if (!(await verifyTurnstile(c, f("cf-turnstile-response")))) {
      return c.redirect("/verify", 303);
    }
    await grantHumanClearance(c);
  }
  const email = postedEmail.toLowerCase();
  const password = f("password");
  const user = await c.env.DB.prepare("SELECT * FROM users WHERE email=?")
    .bind(email)
    .first<User & { password_hash: string }>();
  if (!user || user.status !== "active" || !(await verifyPassword(password, user.password_hash))) {
    return c.html(viewLogin("邮箱或密码不正确", postedEmail), 401);
  }
  setSessionCookie(c, await createSession(user.id, c.env));
  clearHumanClearance(c);
  if (user.role === "finance") return c.redirect("/admin/subscriptions", 303);
  if (user.role === "admin") return c.redirect("/admin/data", 303);
  return c.redirect("/", 303);
});

app.get("/register", (c) => c.html(viewRegister(undefined, "", "", turnstileSiteKey(c.env))));

app.post("/register", async (c) => {
  const f = await formReader(c);
  const siteKey = turnstileSiteKey(c.env);
  if (!(await verifyTurnstile(c, f("cf-turnstile-response")))) {
    return c.html(viewRegister("人机验证失败，请重试", "", "", siteKey), 403);
  }
  const invite = f("invite").trim().toUpperCase();
  const email = f("email").trim().toLowerCase();
  const name = f("name").trim().slice(0, 40);
  const contactName = f("contact_name").trim().slice(0, 40);
  const contactPhone = f("contact_phone").trim().slice(0, 20);
  const contactEmail = f("contact_email").trim().toLowerCase().slice(0, 120);
  const password = f("password");
  const confirm = f("confirm");
  const keep = [email, name, siteKey, contactName, contactPhone, contactEmail] as const;
  const masterInvite = (c.env.INVITE_CODE ?? "").trim().toUpperCase();
  let inviteOk = Boolean(masterInvite) && invite === masterInvite;
  let inviterId = 0;
  if (!inviteOk && invite) {
    const owner = await c.env.DB.prepare(
      "SELECT id FROM users WHERE invite_code=? AND status='active'",
    )
      .bind(invite)
      .first<{ id: number }>();
    inviteOk = Boolean(owner);
    if (owner) inviterId = Number(owner.id);
  }
  if (!inviteOk) {
    return c.html(viewRegister("邀请码不正确或已失效", ...keep), 403);
  }
  if (!contactName) {
    return c.html(viewRegister("请填写联系人", ...keep), 400);
  }
  if (!/^[0-9+\-\s()]{5,20}$/.test(contactPhone)) {
    return c.html(viewRegister("请填写有效的联系电话（5～20 位数字，可含 + - 空格括号）", ...keep), 400);
  }
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(contactEmail)) {
    return c.html(viewRegister("请填写有效的联系邮箱", ...keep), 400);
  }
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return c.html(viewRegister("请输入有效的登录邮箱地址", ...keep), 400);
  }
  if (password.length < 8) {
    return c.html(viewRegister("密码至少需要 8 位", ...keep), 400);
  }
  if (password !== confirm) {
    return c.html(viewRegister("两次输入的密码不一致", ...keep), 400);
  }
  const exists = await c.env.DB.prepare("SELECT id FROM users WHERE email=?")
    .bind(email)
    .first();
  if (exists) {
    return c.html(viewRegister("该邮箱已注册，请直接登录", ...keep), 409);
  }
  try {
    const res = await c.env.DB.prepare(
      "INSERT INTO users(email,name,role,password_hash,api_token,status,created_at,invited_by," +
        "contact_name,contact_phone,contact_email) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
    )
      .bind(
        email,
        name || email.split("@")[0],
        "user",
        await hashPassword(password),
        randomToken(),
        "active",
        nowTs(),
        inviterId,
        contactName,
        contactPhone,
        contactEmail,
      )
      .run();
    const newUserId = Number(res.meta.last_row_id);
    await assignInviteCode(c.env.DB, newUserId);
    setSessionCookie(c, await createSession(newUserId, c.env));
  } catch (err) {
    console.error("register failed", err);
    return c.html(viewRegister("注册失败，请稍后重试", ...keep), 500);
  }
  return c.redirect("/", 303);
});

app.post("/logout", (c) => {
  clearSessionCookie(c);
  clearHumanClearance(c);
  return c.redirect("/login", 303);
});

app.get("/settings", async (c) => {
  const user = c.get("user");
  const policy = await getPublishPolicy(c.env.DB, user.id);
  const clients = await c.env.DB.prepare(
    "SELECT id,machine,instance_id,last_ip,last_seen_at,created_at,pc_type,pc_info FROM clients WHERE user_id=? ORDER BY machine",
  )
    .bind(user.id)
    .all<{
      id: number;
      machine: string;
      instance_id: string;
      last_ip: string;
      last_seen_at: string;
      created_at: string;
      pc_type: string;
      pc_info: string;
    }>();
  const alerts = await getAlertSettings(c.env, user.id);
  const summary = await effectiveSubscription(c.env.DB, user.id);
  const allowShared = await allowSharedEpisodes(c.env.DB, user.id);
  const scopeCounts = await c.env.DB.prepare(
    "SELECT COUNT(*) AS total," +
      " SUM(CASE WHEN e.user_id=? OR EXISTS (SELECT 1 FROM user_episode_uploads ue" +
      "   WHERE ue.user_id=? AND ue.episode_id=e.id) THEN 1 ELSE 0 END) AS own" +
      " FROM episodes e WHERE e.status='active'" +
      " AND EXISTS (SELECT 1 FROM user_drama_links ul WHERE ul.episode_id=e.id AND ul.user_id=?" +
      "   AND COALESCE(ul.promo_url,'')<>'')" +
      " AND COALESCE(e.cover_file,'')<>''",
  )
    .bind(user.id, user.id, user.id)
    .first<{ total: number; own: number }>();
  const ownCount = Number(scopeCounts?.own ?? 0);
  const totalCount = Number(scopeCounts?.total ?? 0);
  return c.html(
    viewSettings(
      user,
      policy,
      clients.results,
      alerts,
      summary.active,
      {
        allowShared,
        publishable: allowShared ? totalCount : ownCount,
        own: ownCount,
        total: totalCount,
      },
      c.req.query("msg") ?? "",
    ),
  );
});

/** 保存剧集发布范围：关闭共享时只保留自己上传的剧集，并撤销当前账号未发布的共享剧任务。 */
app.post("/settings/episode-scope", async (c) => {
  const f = await formReader(c);
  const user = c.get("user");
  const db = c.env.DB;
  const before = await allowSharedEpisodes(db, user.id);
  const allowShared = f("allow_shared") === "1";
  const now = nowTs();
  await db
    .prepare("UPDATE users SET allow_shared_episodes=? WHERE id=?")
    .bind(allowShared ? 1 : 0, user.id)
    .run();
  let removedPosts = 0;
  let removedPlans = 0;
  if (before && !allowShared) {
    const sharedPosts = await db
      .prepare(
        "SELECT COUNT(*) AS c FROM posts WHERE user_id=? AND status<>'published'" +
          " AND episode_id NOT IN (SELECT e.id FROM episodes e WHERE e.user_id=?" +
          "   OR EXISTS (SELECT 1 FROM user_episode_uploads ue WHERE ue.user_id=? AND ue.episode_id=e.id))",
      )
      .bind(user.id, user.id, user.id)
      .first<{ c: number }>();
    removedPosts = Number(sharedPosts?.c ?? 0);
    await db
      .prepare(
        "DELETE FROM posts WHERE user_id=? AND status<>'published'" +
          " AND episode_id NOT IN (SELECT e.id FROM episodes e WHERE e.user_id=?" +
          "   OR EXISTS (SELECT 1 FROM user_episode_uploads ue WHERE ue.user_id=? AND ue.episode_id=e.id))",
      )
      .bind(user.id, user.id, user.id)
      .run();
    const sharedPlans = await db
      .prepare(
        "SELECT COUNT(*) AS c FROM plans WHERE user_id=? AND status<>'published'" +
          " AND episode_id NOT IN (SELECT e.id FROM episodes e WHERE e.user_id=?" +
          "   OR EXISTS (SELECT 1 FROM user_episode_uploads ue WHERE ue.user_id=? AND ue.episode_id=e.id))" +
          " AND id NOT IN (SELECT plan_id FROM posts)",
      )
      .bind(user.id, user.id, user.id)
      .first<{ c: number }>();
    removedPlans = Number(sharedPlans?.c ?? 0);
    await db
      .prepare(
        "DELETE FROM plans WHERE user_id=? AND status<>'published'" +
          " AND episode_id NOT IN (SELECT e.id FROM episodes e WHERE e.user_id=?" +
          "   OR EXISTS (SELECT 1 FROM user_episode_uploads ue WHERE ue.user_id=? AND ue.episode_id=e.id))" +
          " AND id NOT IN (SELECT plan_id FROM posts)",
      )
      .bind(user.id, user.id, user.id)
      .run();
  }
  try {
    await syncPolicySchedule(db, c.env.ASSETS, originOf(c), user.id);
  } catch (err) {
    console.error("episode scope policy sync failed", err);
  }
  await audit(
    c,
    "修改剧集发布范围",
    "episode_scope",
    allowShared
      ? "允许发布共享剧集"
      : `仅发布自己上传的剧集（撤销未发布帖子 ${removedPosts} 条、计划 ${removedPlans} 条）`,
  );
  const msg = allowShared
    ? "已保存：允许发布共享剧集"
    : `已保存：仅发布自己上传的剧集${removedPosts || removedPlans ? `，已撤销未发布共享任务 ${removedPosts} 条` : ""}`;
  return c.redirect(`/settings?msg=${encodeURIComponent(msg)}`, 303);
});

/** 重置某台机器的 Token：旧 Token 立即失效，客户端下次请求会自动重新注册。 */
app.post("/settings/client-token/reset", async (c) => {
  const f = await formReader(c);
  const user = c.get("user");
  const id = Number(f("id"));
  if (Number.isFinite(id) && id > 0) {
    const row = await c.env.DB.prepare("SELECT machine FROM clients WHERE id=? AND user_id=?")
      .bind(id, user.id)
      .first<{ machine: string }>();
    await c.env.DB.prepare("UPDATE clients SET token=? WHERE id=? AND user_id=?")
      .bind(randomToken(24), id, user.id)
      .run();
    await audit(c, "重置机器凭证", row?.machine || `client#${id}`);
  }
  return c.redirect("/settings", 303);
});

/** 移除机器凭证：机器已被淘汰时使用，客户端重装后会重新注册。 */
app.post("/settings/client-token/delete", async (c) => {
  const f = await formReader(c);
  const user = c.get("user");
  const id = Number(f("id"));
  if (Number.isFinite(id) && id > 0) {
    const row = await c.env.DB.prepare("SELECT machine FROM clients WHERE id=? AND user_id=?")
      .bind(id, user.id)
      .first<{ machine: string }>();
    await c.env.DB.prepare("DELETE FROM clients WHERE id=? AND user_id=?").bind(id, user.id).run();
    await audit(c, "移除机器凭证", row?.machine || `client#${id}`);
  }
  return c.redirect("/settings", 303);
});

app.post("/settings/policy", async (c) => {
  const f = await formReader(c);
  const user = c.get("user");
  const num = (key: string, def: number, low: number, high: number) => {
    const n = Number(f(key));
    return Number.isFinite(n) ? Math.max(low, Math.min(Math.floor(n), high)) : def;
  };
  const windows = f("windows").trim() || "09:00-12:00,18:00-22:00";
  const autoUpdate = f("auto_update") === "1" ? 1 : 0;
  await c.env.DB.prepare(
    "INSERT INTO publish_policy(user_id,windows,daily_limit,interval_min,interval_max,new_account_days," +
      "new_account_daily,fail_pause_count,fail_cooldown_min,report_interval_sec,auto_update,updated_at)" +
      " VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET windows=excluded.windows," +
      " daily_limit=excluded.daily_limit, interval_min=excluded.interval_min, interval_max=excluded.interval_max," +
      " new_account_days=excluded.new_account_days, new_account_daily=excluded.new_account_daily," +
      " fail_pause_count=excluded.fail_pause_count, fail_cooldown_min=excluded.fail_cooldown_min," +
      " report_interval_sec=excluded.report_interval_sec, auto_update=excluded.auto_update," +
      " updated_at=excluded.updated_at",
  )
    .bind(
      user.id,
      windows,
      num("daily_limit", 2, 1, 50),
      num("interval_min", 10, 1, 240),
      num("interval_max", 30, 1, 240),
      num("new_account_days", 3, 0, 30),
      num("new_account_daily", 1, 1, 10),
      num("fail_pause_count", 3, 1, 20),
      num("fail_cooldown_min", 60, 5, 1440),
      num("report_interval_sec", 300, 60, 3600),
      autoUpdate,
      nowTs(),
    )
    .run();
  // 保存策略后立即补足条数并重排，不必等次日 0 点或 2 小时轮询
  await syncPolicySchedule(c.env.DB, c.env.ASSETS, originOf(c), user.id);
  await audit(
    c,
    "修改发布策略",
    "publish_policy",
    `时段 ${windows} · 每日 ${num("daily_limit", 2, 1, 50)} 条 · 间隔 ${num("interval_min", 10, 1, 240)}-${num("interval_max", 30, 1, 240)} 分钟 · 自动升级${autoUpdate ? "开" : "关"}`,
  );
  return c.redirect("/settings", 303);
});

/** 保存告警 Webhook；勾选测试时立即推送一条测试消息。 */
app.post("/settings/alerts", async (c) => {
  const f = await formReader(c);
  const user = c.get("user");
  const webhook = f("webhook").trim().slice(0, 500);
  const notifyOffline = f("notify_offline") === "1" ? 1 : 0;
  const notifyFail = f("notify_fail") === "1" ? 1 : 0;
  const minutesRaw = Number.parseInt(f("offline_minutes"), 10);
  const offlineMinutes = Number.isFinite(minutesRaw)
    ? Math.max(5, Math.min(minutesRaw, 1440))
    : 20;
  await c.env.DB.prepare(
    "INSERT INTO alert_settings(user_id,webhook,notify_offline,notify_fail,offline_minutes,updated_at)" +
      " VALUES(?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET webhook=excluded.webhook," +
      " notify_offline=excluded.notify_offline, notify_fail=excluded.notify_fail," +
      " offline_minutes=excluded.offline_minutes, updated_at=excluded.updated_at",
  )
    .bind(user.id, webhook, notifyOffline, notifyFail, offlineMinutes, nowTs())
    .run();
  if (f("test") === "1" && webhook) {
    await postWebhook(webhook, `【测试】${user.email} 的发布告警已接通，${nowTs()}。`);
  }
  await audit(
    c,
    "修改告警设置",
    "alert_settings",
    `${webhook ? "已配置 Webhook" : "未配置"} · 离线 ${offlineMinutes} 分钟 · 离线告警${notifyOffline ? "开" : "关"} · 失败告警${notifyFail ? "开" : "关"}`,
  );
  return c.redirect("/settings", 303);
});

/** 操作审计查询。 */
app.get("/audit", async (c) => {
  const user = c.get("user");
  return c.html(await viewAudit(c.env, user, new URL(c.req.url).searchParams));
});

app.post("/settings/token", async (c) => {
  const user = c.get("user");
  await c.env.DB.prepare("UPDATE users SET api_token=? WHERE id=?")
    .bind(randomToken(), user.id)
    .run();
  return c.redirect("/settings", 303);
});

app.post("/settings/invite", async (c) => {
  const user = c.get("user");
  try {
    await assignInviteCode(c.env.DB, user.id);
  } catch (err) {
    console.error("invite generate failed", err);
  }
  return c.redirect("/settings", 303);
});

app.post("/settings/password", async (c) => {
  const f = await formReader(c);
  const user = c.get("user");
  const current = f("current");
  const password = f("password");
  const confirm = f("confirm");
  const stored = await c.env.DB.prepare("SELECT password_hash FROM users WHERE id=?")
    .bind(user.id)
    .first<{ password_hash: string }>();
  if (!stored || !(await verifyPassword(current, stored.password_hash))) {
    return c.redirect("/settings", 303);
  }
  if (password.length < 8 || password !== confirm) {
    return c.redirect("/settings", 303);
  }
  await c.env.DB.prepare("UPDATE users SET password_hash=? WHERE id=?")
    .bind(await hashPassword(password), user.id)
    .run();
  return c.redirect("/settings", 303);
});

app.get("/admin/users", async (c) => {
  if (!isAdmin(c)) return c.redirect("/", 303);
  const rows = await c.env.DB.prepare(
    "SELECT u.id,u.email,u.name,u.role,u.api_token,u.status,u.created_at," +
      " u.contact_name,u.contact_phone,u.contact_email," +
      " EXISTS(SELECT 1 FROM subscription_orders o WHERE o.user_id=u.id AND o.status='active'" +
      " AND o.end_at>datetime('now','+8 hours')) AS has_active_sub" +
      " FROM users u ORDER BY u.id",
  ).all<User & { has_active_sub?: number }>();
  return c.html(viewUsers(rows.results, c.get("user"), c.env.INVITE_CODE ?? "", c.req.query("msg") ?? ""));
});

app.post("/admin/users", async (c) => {
  if (!isAdmin(c)) return c.redirect("/", 303);
  const f = await formReader(c);
  const email = f("email").trim().toLowerCase();
  const password = f("password");
  if (!email || password.length < 8) return c.redirect(backWithMsg("/admin/users", "邮箱或密码不符合要求"), 303);
  const exists = await c.env.DB.prepare("SELECT id FROM users WHERE email=?")
    .bind(email)
    .first<{ id: number }>();
  if (exists) return c.redirect(backWithMsg("/admin/users", "该邮箱已存在"), 303);
  const roleRaw = f("role").trim();
  const role = ["admin", "agent", "finance"].includes(roleRaw) ? roleRaw : "user";
  const created = await c.env.DB.prepare(
    "INSERT INTO users(email,name,role,password_hash,api_token,status,created_at) VALUES(?,?,?,?,?,?,?)",
  )
    .bind(
      email,
      f("name").trim(),
      role,
      await hashPassword(password),
      randomToken(),
      "active",
      nowTs(),
    )
    .run();
  const newId = Number(created.meta.last_row_id);
  await assignInviteCode(c.env.DB, newId);
  await audit(c, "admin_user_create", `user:${newId}`, `${email} role=${role}`);
  return c.redirect(backWithMsg("/admin/users", "用户已创建"), 303);
});

app.post("/admin/users/:id/role", async (c) => {
  if (!isAdmin(c)) return c.redirect("/", 303);
  const id = Number(c.req.param("id"));
  const f = await formReader(c);
  const role = f("role").trim();
  if (!["user", "agent", "finance", "admin"].includes(role)) {
    return c.redirect(backWithMsg("/admin/users", "无效角色"), 303);
  }
  if (id === c.get("user").id) {
    return c.redirect(backWithMsg("/admin/users", "不能修改当前登录账号的角色"), 303);
  }
  const row = await c.env.DB.prepare("SELECT id,email,role FROM users WHERE id=?")
    .bind(id)
    .first<{ id: number; email: string; role: string }>();
  if (!row) return c.redirect(backWithMsg("/admin/users", "用户不存在"), 303);
  await c.env.DB.prepare("UPDATE users SET role=? WHERE id=?").bind(role, id).run();
  await audit(c, "admin_user_role", `user:${id}`, `${row.email}: ${row.role} → ${role}`);
  return c.redirect(backWithMsg("/admin/users", `已调整 ${row.email} 的角色为 ${role}`), 303);
});

app.post("/admin/users/:id/toggle", async (c) => {
  if (!isAdmin(c)) return c.redirect("/", 303);
  const id = Number(c.req.param("id"));
  const row = await c.env.DB.prepare("SELECT status FROM users WHERE id=?")
    .bind(id)
    .first<{ status: string }>();
  if (row && id !== c.get("user").id) {
    const next = row.status === "active" ? "inactive" : "active";
    await c.env.DB.prepare("UPDATE users SET status=? WHERE id=?")
      .bind(next, id)
      .run();
    await audit(c, "admin_user_toggle", `user:${id}`, `${row.status} → ${next}`);
  }
  return c.redirect("/admin/users", 303);
});

app.post("/admin/users/:id/password", async (c) => {
  if (!isAdmin(c)) return c.redirect("/", 303);
  const f = await formReader(c);
  const id = Number(c.req.param("id"));
  const password = f("password");
  if (!Number.isFinite(id) || password.length < 8) return c.redirect("/admin/users", 303);
  await c.env.DB.prepare("UPDATE users SET password_hash=? WHERE id=?")
    .bind(await hashPassword(password), id)
    .run();
  await audit(c, "admin_user_password", `user:${id}`, "管理员重置用户密码");
  return c.redirect("/admin/users", 303);
});

// ---------------------------------------------------------------- SaaS 订阅 / 代理商 / 云电脑
const backWithMsg = (path: string, msg: string) =>
  `${path}?msg=${encodeURIComponent(msg)}`;

/** 读取云电脑记录并解密密码（只给本人或管理员查看）。 */
async function loadCloudPcs(
  env: Env,
  where: string,
  ...binds: Array<string | number>
): Promise<CloudPcWithUser[]> {
  const rows = await env.DB.prepare(
    "SELECT c.*, u.email AS user_email, u.name AS user_name FROM cloud_computers c" +
      ` LEFT JOIN users u ON u.id=c.user_id WHERE ${where} ORDER BY c.id DESC LIMIT 200`,
  )
    .bind(...binds)
    .all<CloudComputerRow & { user_email?: string; user_name?: string }>();
  const out: CloudPcWithUser[] = [];
  for (const row of rows.results) {
    let password = "";
    try {
      password = await decryptCred(env, row.password_enc);
    } catch {
      password = "（解密失败，请检查 CRED_KEY）";
    }
    out.push({ ...row, password });
  }
  return out;
}

app.get("/subscription", async (c) => {
  const user = c.get("user");
  const orders = await c.env.DB.prepare(
    "SELECT o.*, ag.email AS agent_email FROM subscription_orders o" +
      " LEFT JOIN users ag ON ag.id=o.agent_id WHERE o.user_id=? ORDER BY o.id DESC LIMIT 50",
  )
    .bind(user.id)
    .all<OrderWithUser>();
  const summary = await effectiveSubscription(c.env.DB, user.id);
  return c.html(viewSubscription(user, orders.results, summary, c.req.query("msg") ?? ""));
});

app.post("/subscription/orders", async (c) => {
  const user = c.get("user");
  const f = await formReader(c);
  const quote = quoteOrder(Number(f("machines") || 1), Number(f("cloud_pcs") || 0), Number(f("months") || 1));
  const note = clipText(f("note"), 120);
  const db = c.env.DB;
  await db
    .prepare(
      "INSERT INTO subscription_orders(order_no,user_id,agent_id,source,machines,cloud_pcs,months," +
        " cloud_monthly,software_monthly,monthly_amount,total_amount,status,note,created_at)" +
        " VALUES(?,?,?,'platform',?,?,?,?,?,?,?,'pending',?,?)",
    )
    .bind(
      makeOrderNo(),
      user.id,
      0,
      quote.machines,
      quote.cloudPcs,
      quote.months,
      quote.cloudMonthly,
      quote.softwareMonthly,
      quote.monthly,
      quote.total,
      note,
      nowTs(),
    )
    .run();
  await audit(c, "subscription_order", `user:${user.id}`, `${quote.machines}台/${quote.cloudPcs}云电脑/${quote.months}月`);
  return c.redirect(
    backWithMsg("/subscription", "订阅订单已生成，待管理员人工确认收款后授权生效"),
    303,
  );
});

app.post("/subscription/orders/:id/cancel", async (c) => {
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  if (Number.isFinite(id) && id > 0) {
    await c.env.DB.prepare(
      "UPDATE subscription_orders SET status='rejected', admin_note='用户取消' WHERE id=? AND user_id=? AND status='pending'",
    )
      .bind(id, user.id)
      .run();
  }
  return c.redirect(backWithMsg("/subscription", "订单已取消"), 303);
});

app.get("/cloud-pcs", async (c) => {
  const user = c.get("user");
  const pcs = await loadCloudPcs(c.env, "c.user_id=?", user.id);
  return c.html(viewCloudPcs(pcs, user, c.req.query("msg") ?? ""));
});

app.get("/agent", async (c) => {
  const user = c.get("user");
  if (user.role !== "agent" && user.role !== "admin") return c.redirect("/subscription", 303);
  const db = c.env.DB;
  const now = nowTs();
  const grants = await db
    .prepare("SELECT * FROM agent_grants WHERE agent_id=? ORDER BY id DESC LIMIT 100")
    .bind(user.id)
    .all<AgentGrantRow>();
  const customerRows = await db
    .prepare(
      "SELECT u.id,u.email,u.name,u.created_at,u.invite_code," +
        " COALESCE(SUM(CASE WHEN o.status='active' AND o.end_at>? THEN o.machines ELSE 0 END),0) AS machines," +
        " COALESCE(SUM(CASE WHEN o.status='active' AND o.end_at>? THEN o.cloud_pcs ELSE 0 END),0) AS cloud_pcs," +
        " COALESCE(MAX(CASE WHEN o.status='active' AND o.end_at>? THEN o.end_at ELSE '' END),'') AS expires_at," +
        " SUM(CASE WHEN o.status='active' AND o.end_at>? THEN 1 ELSE 0 END) AS active_orders" +
        " FROM users u LEFT JOIN subscription_orders o ON o.user_id=u.id" +
        " WHERE u.invited_by=? GROUP BY u.id ORDER BY u.id DESC LIMIT 200",
    )
    .bind(now, now, now, now, user.id)
    .all<{
      id: number;
      email: string;
      name: string;
      created_at: string;
      invite_code: string;
      machines: number;
      cloud_pcs: number;
      expires_at: string;
      active_orders: number;
    }>();
  const customers: AgentCustomer[] = customerRows.results.map((r) => ({
    id: r.id,
    email: r.email,
    name: r.name,
    created_at: r.created_at,
    invite_code: r.invite_code,
    summary: {
      active: Number(r.active_orders ?? 0) > 0,
      machines: Number(r.machines ?? 0),
      cloudPcs: Number(r.cloud_pcs ?? 0),
      expiresAt: r.expires_at || "",
      orderCount: Number(r.active_orders ?? 0),
    },
  }));
  const orders = await db
    .prepare(
      "SELECT o.*, u.email AS user_email, u.name AS user_name FROM subscription_orders o" +
        " LEFT JOIN users u ON u.id=o.user_id WHERE o.agent_id=? ORDER BY o.id DESC LIMIT 50",
    )
    .bind(user.id)
    .all<OrderWithUser>();
  return c.html(viewAgentPortal(user, grants.results, customers, orders.results, c.req.query("msg") ?? ""));
});

app.post("/agent/authorize", async (c) => {
  const user = c.get("user");
  if (user.role !== "agent" && user.role !== "admin") return c.redirect("/", 303);
  const f = await formReader(c);
  const grantId = Math.floor(Number(f("grant_id") || 0) || 0);
  const customerId = Math.floor(Number(f("customer_id") || 0) || 0);
  const machines = Math.max(1, Math.min(100, Math.floor(Number(f("machines") || 1) || 1)));
  const cloudPcs = Math.max(0, Math.min(machines, Math.floor(Number(f("cloud_pcs") || 0) || 0)));
  const note = clipText(f("note"), 120);
  const db = c.env.DB;
  const grant = await db
    .prepare("SELECT * FROM agent_grants WHERE id=? AND agent_id=?")
    .bind(grantId, user.id)
    .first<AgentGrantRow>();
  if (!grant) return c.redirect(backWithMsg("/agent", "授权批次不存在"), 303);
  const customer = await db
    .prepare("SELECT id,email,status FROM users WHERE id=? AND invited_by=?")
    .bind(customerId, user.id)
    .first<{ id: number; email: string; status: string }>();
  if (!customer || customer.status !== "active") {
    return c.redirect(backWithMsg("/agent", "只能授权给通过您的邀请码注册且已启用的客户"), 303);
  }
  if (grant.machines_total - grant.machines_used < machines) {
    return c.redirect(backWithMsg("/agent", "该批次剩余授权台数不足"), 303);
  }
  if (grant.cloud_pcs_total - grant.cloud_pcs_used < cloudPcs) {
    return c.redirect(backWithMsg("/agent", "该批次剩余云电脑台数不足"), 303);
  }
  const upd = await db
    .prepare(
      "UPDATE agent_grants SET machines_used=machines_used+?, cloud_pcs_used=cloud_pcs_used+?" +
        " WHERE id=? AND agent_id=? AND machines_used+?<=machines_total AND cloud_pcs_used+?<=cloud_pcs_total",
    )
    .bind(machines, cloudPcs, grant.id, user.id, machines, cloudPcs)
    .run();
  if (!upd.meta.changes) return c.redirect(backWithMsg("/agent", "额度扣减失败，请刷新后重试"), 303);
  const quote = quoteOrder(machines, cloudPcs, grant.months);
  const now = nowTs();
  const endAt = tsPlusMonths(grant.months);
  try {
    await db
      .prepare(
        "INSERT INTO subscription_orders(order_no,user_id,agent_id,grant_id,source,machines,cloud_pcs,months," +
          " cloud_monthly,software_monthly,monthly_amount,total_amount,status,note,admin_note,created_at," +
          " confirmed_at,confirmed_by,start_at,end_at)" +
          " VALUES(?,?,?,?,'agent',?,?,?,?,?,?,?,'active',?,'代理商授权',?,?,?,?,?)",
      )
      .bind(
        makeOrderNo(),
        customer.id,
        user.id,
        grant.id,
        quote.machines,
        quote.cloudPcs,
        quote.months,
        quote.cloudMonthly,
        quote.softwareMonthly,
        quote.monthly,
        quote.total,
        note,
        now,
        now,
        user.id,
        now,
        endAt,
      )
      .run();
  } catch (err) {
    await db
      .prepare("UPDATE agent_grants SET machines_used=machines_used-?, cloud_pcs_used=cloud_pcs_used-? WHERE id=?")
      .bind(machines, cloudPcs, grant.id)
      .run();
    throw err;
  }
  await audit(c, "agent_authorize", `customer:${customer.id}`, `${machines}台/${cloudPcs}云电脑/${grant.months}月`);
  return c.redirect(
    backWithMsg("/agent", `已授权客户 ${customer.email}：${machines} 台 / ${cloudPcs} 台云电脑 / ${grant.months} 个月`),
    303,
  );
});

app.get("/admin/subscriptions", async (c) => {
  if (!canFinance(c)) return c.redirect("/", 303);
  const orders = await c.env.DB.prepare(
    "SELECT o.*, u.email AS user_email, u.name AS user_name, ag.email AS agent_email" +
      " FROM subscription_orders o LEFT JOIN users u ON u.id=o.user_id" +
      " LEFT JOIN users ag ON ag.id=o.agent_id" +
      " ORDER BY CASE o.status WHEN 'pending' THEN 0 ELSE 1 END, o.id DESC LIMIT 100",
  ).all<OrderWithUser>();
  const pendingCount = orders.results.filter((o) => o.status === "pending").length;
  await audit(
    c,
    "finance_orders_view",
    "subscription_orders",
    `role=${c.get("user").role} total=${orders.results.length} pending=${pendingCount}`,
  );
  return c.html(viewAdminSubscriptions(orders.results, c.get("user"), c.req.query("msg") ?? ""));
});

app.post("/admin/subscriptions/:id/confirm", async (c) => {
  if (!canFinance(c)) return c.redirect("/", 303);
  const id = Number(c.req.param("id"));
  const f = await formReader(c);
  const note = clipText(f("admin_note"), 200);
  const row = await c.env.DB.prepare("SELECT * FROM subscription_orders WHERE id=?")
    .bind(id)
    .first<SubscriptionOrderRow>();
  if (!row) return c.redirect(backWithMsg("/admin/subscriptions", "订单不存在"), 303);
  if (row.status !== "pending") {
    return c.redirect(backWithMsg("/admin/subscriptions", "该订单不是待确认状态"), 303);
  }
  const now = nowTs();
  const endAt = tsPlusMonths(row.months);
  const upd = await c.env.DB.prepare(
    "UPDATE subscription_orders SET status='active', admin_note=?, confirmed_at=?, confirmed_by=?," +
      " start_at=?, end_at=? WHERE id=? AND status='pending'",
  )
    .bind(note, now, c.get("user").id, now, endAt, id)
    .run();
  if (!upd.meta.changes) {
    return c.redirect(backWithMsg("/admin/subscriptions", "订单状态已变化，请刷新重试"), 303);
  }
  await audit(
    c,
    "finance_order_confirm",
    `order:${row.order_no}`,
    `role=${c.get("user").role}; user_id=${row.user_id}; amount=${row.total_amount}; months=${row.months};` +
      ` machines=${row.machines}; cloud_pcs=${row.cloud_pcs}; status=pending->active; start=${now}; end=${endAt}; note=${note}`,
  );
  return c.redirect(
    backWithMsg(
      "/admin/subscriptions",
      row.cloud_pcs > 0
        ? isAdmin(c)
          ? "已确认收款并授权生效；该订单含云电脑，请到「云电脑」页登记 IP / 账号 / 密码"
          : "已确认收款并授权生效；该订单含云电脑，请联系管理员登记 IP / 账号 / 密码"
        : "已确认收款并授权生效",
    ),
    303,
  );
});

app.post("/admin/subscriptions/:id/reject", async (c) => {
  if (!canFinance(c)) return c.redirect("/", 303);
  const id = Number(c.req.param("id"));
  const f = await formReader(c);
  const note = clipText(f("admin_note"), 200);
  const row = await c.env.DB.prepare("SELECT * FROM subscription_orders WHERE id=?")
    .bind(id)
    .first<SubscriptionOrderRow>();
  if (!row) return c.redirect(backWithMsg("/admin/subscriptions", "订单不存在"), 303);
  if (row.status !== "pending") {
    return c.redirect(backWithMsg("/admin/subscriptions", "该订单不是待确认状态"), 303);
  }
  const upd = await c.env.DB.prepare(
    "UPDATE subscription_orders SET status='rejected', admin_note=?, confirmed_at=?, confirmed_by=?" +
      " WHERE id=? AND status='pending'",
  )
    .bind(note, nowTs(), c.get("user").id, id)
    .run();
  if (!upd.meta.changes) {
    return c.redirect(backWithMsg("/admin/subscriptions", "订单状态已变化，请刷新重试"), 303);
  }
  await audit(
    c,
    "finance_order_reject",
    `order:${row.order_no}`,
    `role=${c.get("user").role}; user_id=${row.user_id}; amount=${row.total_amount}; months=${row.months};` +
      ` status=pending->rejected; note=${note}`,
  );
  return c.redirect(backWithMsg("/admin/subscriptions", "已拒绝该订单"), 303);
});

app.get("/admin/agents", async (c) => {
  if (!isAdmin(c)) return c.redirect("/", 303);
  const db = c.env.DB;
  const agents = await db
    .prepare("SELECT id,email,name,role,api_token,invite_code,status,created_at FROM users WHERE role='agent' ORDER BY id")
    .all<User>();
  const grants = await db
    .prepare(
      "SELECT g.*, u.email AS agent_email, u.name AS agent_name FROM agent_grants g" +
        " LEFT JOIN users u ON u.id=g.agent_id ORDER BY g.id DESC LIMIT 100",
    )
    .all<GrantWithAgent>();
  const candidates = await db
    .prepare(
      "SELECT id,email,name,role,api_token,invite_code,status,created_at FROM users" +
        " WHERE role='user' AND status='active' ORDER BY id",
    )
    .all<User>();
  return c.html(
    viewAdminAgents(agents.results, grants.results, candidates.results, c.get("user"), c.req.query("msg") ?? ""),
  );
});

app.post("/admin/agents/grants", async (c) => {
  if (!isAdmin(c)) return c.redirect("/", 303);
  const f = await formReader(c);
  const agentId = Math.floor(Number(f("agent_id") || 0) || 0);
  const machinesTotal = Math.max(1, Math.min(1000, Math.floor(Number(f("machines_total") || 0) || 0)));
  const cloudTotal = Math.max(0, Math.min(machinesTotal, Math.floor(Number(f("cloud_pcs_total") || 0) || 0)));
  const months = Math.max(1, Math.min(36, Math.floor(Number(f("months") || 1) || 1)));
  const agent = await c.env.DB.prepare("SELECT id,role,status FROM users WHERE id=?")
    .bind(agentId)
    .first<{ id: number; role: string; status: string }>();
  if (!agent || agent.role !== "agent" || agent.status !== "active") {
    return c.redirect(backWithMsg("/admin/agents", "请选择状态正常的代理商"), 303);
  }
  await c.env.DB.prepare(
    "INSERT INTO agent_grants(agent_id,machines_total,cloud_pcs_total,months,note,created_by,created_at)" +
      " VALUES(?,?,?,?,?,?,?)",
  )
    .bind(agentId, machinesTotal, cloudTotal, months, clipText(f("note"), 120), c.get("user").id, nowTs())
    .run();
  await audit(c, "agent_grant", `agent:${agentId}`, `${machinesTotal}台/${cloudTotal}云电脑/${months}月`);
  return c.redirect(backWithMsg("/admin/agents", "批量授权已发放"), 303);
});

app.post("/admin/agents/promote", async (c) => {
  if (!isAdmin(c)) return c.redirect("/", 303);
  const f = await formReader(c);
  const userId = Math.floor(Number(f("user_id") || 0) || 0);
  const row = await c.env.DB.prepare("SELECT id,role,invite_code FROM users WHERE id=?")
    .bind(userId)
    .first<{ id: number; role: string; invite_code: string }>();
  if (!row || row.role === "admin") {
    return c.redirect(backWithMsg("/admin/agents", "该用户不能设为代理商"), 303);
  }
  await c.env.DB.prepare("UPDATE users SET role='agent' WHERE id=?").bind(userId).run();
  if (!(row.invite_code || "").trim()) await assignInviteCode(c.env.DB, userId);
  await audit(c, "agent_promote", `user:${userId}`, "");
  return c.redirect(backWithMsg("/admin/agents", "已设为代理商"), 303);
});

app.get("/admin/cloud-pcs", async (c) => {
  if (!isAdmin(c)) return c.redirect("/", 303);
  const users = await c.env.DB.prepare(
    "SELECT id,email,name,role,api_token,invite_code,status,created_at FROM users WHERE status='active' ORDER BY id",
  ).all<User>();
  const pcs = await loadCloudPcs(c.env, "1=1");
  return c.html(viewAdminCloudPcs(users.results, pcs, c.get("user"), c.req.query("msg") ?? ""));
});

app.post("/admin/cloud-pcs", async (c) => {
  if (!isAdmin(c)) return c.redirect("/", 303);
  const f = await formReader(c);
  const userId = Math.floor(Number(f("user_id") || 0) || 0);
  const ip = clipText(f("ip"), 80);
  const username = clipText(f("username"), 80);
  const password = f("password");
  if (!userId || !ip || !username || !password) {
    return c.redirect(backWithMsg("/admin/cloud-pcs", "请填写归属客户、IP、账号和密码"), 303);
  }
  const owner = await c.env.DB.prepare("SELECT id FROM users WHERE id=?").bind(userId).first();
  if (!owner) return c.redirect(backWithMsg("/admin/cloud-pcs", "归属客户不存在"), 303);
  const enc = await encryptCred(c.env, password);
  const now = nowTs();
  await c.env.DB.prepare(
    "INSERT INTO cloud_computers(user_id,name,region,ip,username,password_enc,machine,status,note,created_at,updated_at)" +
      " VALUES(?,?,?,?,?,?,?,'active',?,?,?)",
  )
    .bind(
      userId,
      clipText(f("name"), 60),
      clipText(f("region"), 30) || "香港",
      ip,
      username,
      enc,
      clipText(f("machine"), 64),
      clipText(f("note"), 120),
      now,
      now,
    )
    .run();
  await audit(c, "cloud_pc_add", `user:${userId}`, ip);
  return c.redirect(backWithMsg("/admin/cloud-pcs", "云电脑已保存"), 303);
});

app.post("/admin/cloud-pcs/:id/delete", async (c) => {
  if (!isAdmin(c)) return c.redirect("/", 303);
  const id = Math.floor(Number(c.req.param("id")) || 0);
  if (id > 0) {
    await c.env.DB.prepare("DELETE FROM cloud_computers WHERE id=?").bind(id).run();
    await audit(c, "cloud_pc_delete", `id:${id}`, "");
  }
  return c.redirect(backWithMsg("/admin/cloud-pcs", "云电脑记录已删除"), 303);
});

// ---------------------------------------------------------------- 写操作
// 主页账号主要由客户端上报或服务端导入，服务端不提供手动新增入口
/** 主页资料巡检已取消：保留旧入口并给出提示，不再下发巡检任务。 */
app.post("/accounts/:id/profile-reset", async (c) => {
  return c.redirect(
    `/accounts?msg=${encodeURIComponent("主页巡检功能已取消，头像在创建主页时处理")}`,
    303,
  );
});

/** 修改主页语言分类：排期时只匹配同语言剧集。 */
app.post("/accounts/:id/language", async (c) => {
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  const f = await formReader(c);
  const raw = f("language").trim();
  if (raw && !/^[\u4e00-\u9fffA-Za-z-]{1,20}$/.test(raw)) {
    return c.redirect(`/accounts?msg=${encodeURIComponent("语言格式不正确")}`, 303);
  }
  const acc = await c.env.DB.prepare("SELECT id, name, platform FROM accounts WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<{ id: number; name: string; platform: string }>();
  if (!acc) {
    return c.redirect(`/accounts?msg=${encodeURIComponent("账号不存在")}`, 303);
  }
  const language = raw === "英文" ? "英语" : raw === "繁體中文" ? "繁体中文" : raw;
  await c.env.DB.prepare("UPDATE accounts SET language=? WHERE user_id=? AND id=?")
    .bind(language, user.id, id)
    .run();
  await audit(
    c,
    "account_language",
    `account:${id}`,
    `${acc.name || ""} → ${language || "未分类"}`,
  );
  return c.redirect(
    `/accounts?msg=${encodeURIComponent(`主页 #${id} 语言已设为 ${language || "未分类"}`)}`,
    303,
  );
});

app.post("/accounts/:id/toggle", async (c) => {
  const id = Number(c.req.param("id"));
  const user = c.get("user");
  const db = c.env.DB;
  const account = await db
    .prepare(
      "SELECT a.*, (SELECT COUNT(*) FROM fb_credentials cr" +
        " WHERE cr.user_id=a.user_id AND cr.account_id=a.id) AS has_cred" +
        " FROM accounts a WHERE a.user_id=? AND a.id=?",
    )
    .bind(user.id, id)
    .first<Account & { has_cred: number }>();
  if (account) {
    const imported = Number(account.has_cred ?? 0) > 0;
    let next: string;
    if (account.status === "active") next = "disabled";
    else if (account.status === "manual") next = imported ? "pending" : "active";
    else if (account.status === "disabled" || account.status === "inactive") {
      next = imported ? "pending" : "active";
    } else if (account.status === "pending" || account.status === "provisioning") next = "disabled";
    else next = "active";

    const countedStatuses = ["pending", "provisioning", "active"];
    const reviving =
      !countedStatuses.includes(account.status || "") && countedStatuses.includes(next);
    if (reviving) {
      if (account.platform === "facebook_profile") {
        const targetMachine = (account.assigned_machine || account.machine || "").trim();
        if (targetMachine) {
          const cap = await getPublishMachineCapacity(db, user.id, targetMachine);
          if (!cap) {
            return c.redirect(
              `/accounts?msg=${encodeURIComponent(`机器「${targetMachine}」不存在或不是发布程序机器，无法启用`)}`,
              303,
            );
          }
          const pagesOfAccount = await activePagesOfProfile(db, user.id, id);
          const check = checkMachineCapacity(cap, {
            newProfiles: 1,
            pages: pagesOfAccount,
            requireOnline: false,
            requireIntake: false,
          });
          if (!check.ok) {
            return c.redirect(`/accounts?msg=${encodeURIComponent(check.reason ?? "机器容量不足")}`, 303);
          }
        } else if (next === "active") {
          return c.redirect(
            `/accounts?msg=${encodeURIComponent("个人号未绑定机器，请先指定机器后再启用")}`,
            303,
          );
        }
      } else if (account.platform === "facebook" || account.platform === "facebook_page") {
        const targetMachine = (account.machine || account.assigned_machine || "").trim();
        if (!targetMachine) {
          return c.redirect(`/accounts?msg=${encodeURIComponent("主页未绑定机器，无法启用")}`, 303);
        }
        const cap = await getPublishMachineCapacity(db, user.id, targetMachine);
        if (!cap) {
          return c.redirect(
            `/accounts?msg=${encodeURIComponent(`机器「${targetMachine}」不存在或不是发布程序机器，无法启用`)}`,
            303,
          );
        }
        if (cap.pages >= MAX_MACHINE_PAGES) {
          return c.redirect(
            `/accounts?msg=${encodeURIComponent(
              `机器「${targetMachine}」活跃主页已达上限（${cap.pages}/${MAX_MACHINE_PAGES}），无法再启用`,
            )}`,
            303,
          );
        }
        const ownerId = Number(account.source_account_id || 0);
        if (ownerId) {
          const ownerPages = await activePagesOfProfile(db, user.id, ownerId);
          if (ownerPages >= 3) {
            return c.redirect(
              `/accounts?msg=${encodeURIComponent(
                `所属个人号 #${ownerId} 名下有效主页已达上限（3 个），无法再启用`,
              )}`,
              303,
            );
          }
        }
      }
    }

    if (next === "pending") {
      await db
        .prepare(
          "UPDATE accounts SET status='pending', machine='', provision_lease_until=''," +
            " provision_attempts=0, last_error='', manual_note='' WHERE user_id=? AND id=?",
        )
        .bind(user.id, id)
        .run();
    } else if (next === "active") {
      await db
        .prepare(
          "UPDATE accounts SET status='active', provision_lease_until='', last_error=''," +
            " manual_note='', paused_until='', pause_reason='' WHERE user_id=? AND id=?",
        )
        .bind(user.id, id)
        .run();
    } else {
      await db
        .prepare("UPDATE accounts SET status=? WHERE user_id=? AND id=?")
        .bind(next, user.id, id)
        .run();
    }
    if (next === "disabled") {
      if (account.platform === "facebook_profile") {
        await db
          .prepare(
            "UPDATE page_jobs SET status='cancelled', updated_at=? WHERE user_id=? AND account_id=?" +
              " AND status IN ('queued','creating','verify_required')",
          )
          .bind(nowTs(), user.id, id)
          .run();
      }
      await purgeInactiveAccountPendingTasks(db, user.id, id);
    }
    await audit(
      c,
      next === "disabled" ? "account_disable" : "account_enable",
      `account:${id}`,
      next === "disabled" ? "停用并取消未发布草稿、释放机器容量" : next,
    );
  }
  return c.redirect("/accounts", 303);
});

app.post("/accounts/:id/delete", async (c) => {
  const db = c.env.DB;
  const id = Number(c.req.param("id"));
  const user = c.get("user");
  const acc = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<Account>();
  const cred = await db
    .prepare("SELECT fb_uid FROM fb_credentials WHERE user_id=? AND account_id=?")
    .bind(user.id, id)
    .first<{ fb_uid: string }>();
  if (acc) {
    // 记录删除墓碑，客户端轮询后同步清理本地账号、凭证和浏览器环境
    await db
      .prepare(
        "INSERT INTO fb_deleted_accounts(user_id,account_id,platform,name,page_url,external_id,fb_uid,deleted_at)" +
          " VALUES(?,?,?,?,?,?,?,?)",
      )
      .bind(
        user.id,
        acc.id,
        acc.platform ?? "",
        acc.name ?? "",
        acc.page_url ?? "",
        acc.external_id ?? "",
        cred?.fb_uid ?? "",
        nowTs(),
      )
      .run();
  }
  await db
    .prepare("DELETE FROM clicks WHERE user_id=? AND link_id IN (SELECT id FROM links WHERE account_id=? AND user_id=?)")
    .bind(user.id, id, user.id)
    .run();
  await retireAccountEnvs(db, user.id, id);
  await db.prepare("DELETE FROM fb_credentials WHERE user_id=? AND account_id=?").bind(user.id, id).run();
  await db.prepare("DELETE FROM links WHERE user_id=? AND account_id=?").bind(user.id, id).run();
  await db.prepare("DELETE FROM posts WHERE user_id=? AND account_id=?").bind(user.id, id).run();
  await db.prepare("DELETE FROM plans WHERE user_id=? AND account_id=?").bind(user.id, id).run();
  await db.prepare("DELETE FROM accounts WHERE user_id=? AND id=?").bind(user.id, id).run();
  if (acc) {
    await audit(c, "account_delete", `account:${id}`, `${acc.platform} ${acc.name || ""}`.trim());
  }
  return c.redirect("/accounts", 303);
});

app.post("/episodes/add", async (c) => {
  const f = await formReader(c);
  const db = c.env.DB;
  const user = c.get("user");
  const wantsJson =
    (c.req.header("accept") ?? "").toLowerCase().includes("application/json") ||
    (c.req.header("x-requested-with") ?? "").toLowerCase() === "fetch";
  const fail = (error: string) =>
    wantsJson
      ? c.json({ ok: false, error }, 400)
      : c.redirect(`/episodes/new?msg=${encodeURIComponent(error)}`, 303);

  const title = f("title").trim().slice(0, 200);
  const externalId = f("external_id").trim();
  const promo = f("promo_url").trim();
  const appUrl = f("app_url").trim();
  const rawCopy = f("promo_copy").trim();
  if (!title) return fail("请填写剧名");
  if (externalId && !/^[A-Za-z0-9_.-]{1,64}$/.test(externalId)) {
    return fail("剧 ID 仅支持字母、数字、下划线、短横线、点，且不超过 64 位");
  }
  if (!promo) return fail("请填写我的王牌推广链接");
  if (!/^https?:\/\//i.test(promo)) return fail("王牌推广链接需以 http:// 或 https:// 开头");
  if (appUrl && !/^https?:\/\//i.test(appUrl)) return fail("APP 链接需以 http:// 或 https:// 开头，或留空");
  if (rawCopy.length > 5000) return fail("内容描述过长，最多 5000 字");
  const shareInput = Number.parseFloat(f("share_rate") || "57.6");
  const shareRate = Number.isFinite(shareInput) && shareInput >= 0 && shareInput <= 100 ? shareInput : 57.6;
  const seriesInput = f("series_name").trim();
  const publisherInput = f("publisher_id").trim();
  const upstreamInput = f("upstream").trim();
  const languageInput = f("language").trim();
  const noteInput = f("note").trim();

  // 共享库：同剧 ID 已存在时不再重复建剧，只保存当前用户自己的王牌链接并补全空缺资料
  const existing = externalId
    ? await db
        .prepare(
          "SELECT * FROM episodes WHERE external_id=? AND external_id IS NOT NULL AND external_id<>''",
        )
        .bind(externalId)
        .first<Episode>()
    : null;
  if (existing) {
    await upsertUserDramaLink(db, user.id, existing.id, promo, appUrl);
    await applyEpisodeMeta(c.env, originOf(c), user.id, {
      drama: externalId,
      title,
      upstream: upstreamInput,
      language: languageInput,
      publisher: publisherInput,
      promo,
      app: appUrl,
      copy: rawCopy,
      series: seriesInput,
      share: shareRate,
    });
    const canManage = user.role === "admin" || existing.user_id === user.id;
    const message = canManage
      ? "该剧已在共享库中，已补全共享资料并更新我的王牌链接"
      : "该剧已在共享库中，已更新我的王牌链接（共享资料仅上传者或管理员可修改）";
    await audit(c, "登记剧集", `episode#${existing.id}`, `${title}（已存在，更新我的链接）`);
    if (wantsJson) return c.json({ ok: true, id: existing.id, created: false, can_manage: canManage, message });
    return c.redirect(`/episodes/${existing.id}?msg=${encodeURIComponent(message)}`, 303);
  }

  const dramaKey = externalId || `manual${Date.now()}`;
  const template = sanitizePromoCopy(rawCopy, promo, appUrl);
  const language = languageInput || detectLanguage(title, template);
  const res = await db
    .prepare(
      "INSERT INTO episodes(user_id,external_id,title,series_name,publisher_id,upstream,language,cover_file," +
        "video_file,promo_url,app_url,promo_copy,copy_template,asset_prefix,share_rate,note,status,created_at)" +
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
    )
    .bind(
      user.id,
      dramaKey,
      title,
      seriesInput,
      publisherInput,
      upstreamInput,
      language,
      "",
      "",
      promo,
      appUrl,
      template,
      template,
      `shared/${dramaKey}`,
      shareRate,
      noteInput,
      "active",
      nowTs(),
    )
    .run();
  const episode = await db
    .prepare("SELECT * FROM episodes WHERE id=?")
    .bind(Number(res.meta.last_row_id))
    .first<Episode>();
  if (episode) {
    await recordEpisodeUpload(db, user.id, episode.id, "web");
    await upsertUserDramaLink(db, user.id, episode.id, promo, appUrl);
    const accounts = await db
      .prepare("SELECT * FROM accounts WHERE user_id=? AND status='active'")
      .bind(user.id)
      .all<Account>();
    for (const account of accounts.results) {
      await ensureLink(db, account, episode, "episode", originOf(c));
      await ensureLink(db, account, episode, "app", originOf(c));
    }
    await audit(c, "登记剧集", `episode#${episode.id}`, episode.title);
  }
  const message = "新剧已登记";
  if (wantsJson) {
    return c.json({ ok: true, id: episode?.id ?? null, created: true, can_manage: true, message });
  }
  return c.redirect(episode ? `/episodes/${episode.id}?msg=${encodeURIComponent(message)}` : "/episodes", 303);
});

app.post("/episodes/:id/update", async (c) => {
  const f = await formReader(c);
  const db = c.env.DB;
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  const episode = await db.prepare("SELECT * FROM episodes WHERE id=?").bind(id).first<Episode>();
  if (!episode) return c.redirect("/episodes", 303);
  if (user.role !== "admin" && episode.user_id !== user.id) {
    return c.redirect(`/episodes/${id}?msg=${encodeURIComponent("只有上传者或管理员可以修改共享剧资料")}`, 303);
  }
  const share = Number.parseFloat(f("share_rate") || "57.6");
  const template = sanitizePromoCopy(f("promo_copy").trim(), episode.promo_url, episode.app_url);
  await db
    .prepare(
      "UPDATE episodes SET title=?, cover_file=?, video_file=?, share_rate=?, note=?, promo_copy=?," +
        " copy_template=?, series_name=?, upstream=? WHERE id=?",
    )
    .bind(
      f("title").trim() || episode.title,
      f("cover_file").trim(),
      f("video_file").trim(),
      Number.isFinite(share) ? share : 57.6,
      f("note").trim(),
      template,
      template,
      f("series_name").trim(),
      f("upstream").trim(),
      id,
    )
    .run();
  return c.redirect(`/episodes/${id}`, 303);
});

/** 保存当前用户在该共享剧上的王牌链接（原样保存，仅影响自己的任务与短链）。 */
app.post("/episodes/:id/my-links", async (c) => {
  const f = await formReader(c);
  const db = c.env.DB;
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  const episode = await db.prepare("SELECT * FROM episodes WHERE id=?").bind(id).first<Episode>();
  if (!episode) return c.redirect("/episodes", 303);
  const promo = f("promo_url").trim();
  const appUrl = f("app_url").trim();
  if (!promo || !/^https?:\/\//i.test(promo)) {
    return c.redirect(`/episodes/${id}?msg=${encodeURIComponent("请填写有效的王牌推广链接（http/https 开头）")}`, 303);
  }
  if (appUrl && !/^https?:\/\//i.test(appUrl)) {
    return c.redirect(`/episodes/${id}?msg=${encodeURIComponent("APP 链接需 http/https 开头，或留空")}`, 303);
  }
  await upsertUserDramaLink(db, user.id, id, promo, appUrl);
  const accounts = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND status='active'")
    .bind(user.id)
    .all<Account>();
  for (const account of accounts.results) {
    await ensureLink(db, account, episode, "episode", originOf(c));
    await ensureLink(db, account, episode, "app", originOf(c));
  }
  return c.redirect(`/episodes/${id}?msg=${encodeURIComponent("我的王牌链接已保存")}`, 303);
});

/** 服务端登记新剧 / 详情页上传封面与分集视频（Cookie 登录态，原始文件字节流式写入 R2）。 */
app.post("/episodes/:id/assets", async (c) => {
  const user = c.get("user");
  const db = c.env.DB;
  const id = Number(c.req.param("id"));
  const episode = await db.prepare("SELECT * FROM episodes WHERE id=?").bind(id).first<Episode>();
  if (!episode) return c.json({ ok: false, error: "剧集不存在" }, 404);
  if (user.role !== "admin" && episode.user_id !== user.id) {
    return c.json({ ok: false, error: "只有上传者或管理员可以上传素材" }, 403);
  }
  if (episode.status === "recycled") {
    return c.json({ ok: false, error: "回收站中的剧不能上传素材" }, 400);
  }
  const role = (c.req.query("role") ?? "").trim().toLowerCase();
  if (role !== "cover" && role !== "video") {
    return c.json({ ok: false, error: "role 仅支持 cover 或 video" }, 400);
  }
  const rawName = (c.req.query("name") ?? "").trim();
  const baseRaw = rawName.split(/[\\/]/).pop() ?? "";
  const extMatch = /\.([A-Za-z0-9]+)$/.exec(baseRaw);
  const ext = (extMatch?.[1] ?? "").toLowerCase();
  const allowedExt = role === "cover" ? ["jpg", "jpeg", "png", "webp"] : ["mp4", "mov", "webm", "m4v"];
  if (!allowedExt.includes(ext)) {
    return c.json(
      {
        ok: false,
        error:
          role === "cover"
            ? "封面仅支持 jpg / jpeg / png / webp 图片"
            : "视频仅支持 mp4 / mov / webm / m4v",
      },
      400,
    );
  }
  const limit = role === "cover" ? 10 * 1024 * 1024 : 90 * 1024 * 1024;
  const declared = Number.parseInt(c.req.header("content-length") ?? "", 10);
  if (!Number.isFinite(declared) || declared <= 0) {
    return c.json({ ok: false, error: "未读取到文件内容" }, 400);
  }
  if (declared > limit) {
    return c.json(
      { ok: false, error: role === "cover" ? "封面图片不能超过 10MB" : "单个视频不能超过 90MB" },
      413,
    );
  }
  const stream = c.req.raw.body;
  if (!stream) return c.json({ ok: false, error: "文件为空" }, 400);

  const prefix = assetFolder(episode, user.id);
  let name: string;
  let part = 0;
  if (role === "cover") {
    const stem =
      baseRaw
        .slice(0, -ext.length - 1)
        .replace(/[^\w.\-\u4e00-\u9fff]+/g, "_")
        .replace(/^_+|_+$/g, "")
        .slice(0, 80) || "cover";
    name = `${stem}.${ext}`;
  } else {
    const existingNames = await episodeVideoFiles(c.env.ASSETS, episode);
    let maxPart = 0;
    for (const n of existingNames) {
      const m = /^ep(\d+)\./i.exec(n);
      if (m) maxPart = Math.max(maxPart, Number.parseInt(m[1], 10) || 0);
    }
    part = maxPart + 1;
    if (part > 9999) return c.json({ ok: false, error: "分集数量已达上限" }, 400);
    name = `ep${String(part).padStart(2, "0")}.${ext}`;
  }
  const key = `assets/${prefix}/${name}`;
  await c.env.ASSETS.put(key, stream, { httpMetadata: { contentType: mimeOf(name) } });
  const head = await c.env.ASSETS.head(key);
  const size = head?.size ?? declared;
  if (size > limit) {
    await c.env.ASSETS.delete(key);
    return c.json(
      { ok: false, error: role === "cover" ? "封面图片不能超过 10MB" : "单个视频不能超过 90MB" },
      413,
    );
  }
  if (role === "cover") {
    await db.prepare("UPDATE episodes SET cover_file=? WHERE id=?").bind(name, id).run();
  } else {
    await db
      .prepare(
        "UPDATE episodes SET video_file=CASE WHEN COALESCE(video_file,'')='' THEN ? ELSE video_file END WHERE id=?",
      )
      .bind(name, id)
      .run();
  }
  await recordEpisodeUpload(db, user.id, id, role === "cover" ? "web_cover" : "web_video");
  await audit(
    c,
    role === "cover" ? "上传剧集封面" : "上传剧集视频",
    `episode#${id}`,
    `${name} (${size} bytes)`,
  );
  return c.json({
    ok: true,
    role,
    name,
    key,
    part: part || undefined,
    size,
    episode_id: id,
  });
});

app.post("/episodes/:id/scan", async (c) => {
  const id = Number(c.req.param("id"));
  const episode = await c.env.DB.prepare("SELECT * FROM episodes WHERE id=?").bind(id).first<Episode>();
  if (episode) await scanAssets(c.env, episode);
  return c.redirect(`/episodes/${id}`, 303);
});

app.post("/episodes/:id/status", async (c) => {
  const db = c.env.DB;
  const id = Number(c.req.param("id"));
  const user = c.get("user");
  const next = (await formReader(c))("status") === "offline" ? "offline" : "active";
  const episode = await db
    .prepare("SELECT id, title, status, user_id FROM episodes WHERE id=?")
    .bind(id)
    .first<{ id: number; title: string; status: string; user_id: number }>();
  if (!episode) return c.redirect("/episodes", 303);
  if (user.role !== "admin" && episode.user_id !== user.id) {
    return c.redirect(`/episodes/${id}?msg=${encodeURIComponent("只有上传者或管理员可以下线/上线共享剧")}`, 303);
  }

  if (next === "offline" && episode.status !== "offline") {
    // 共享剧下线影响全平台：取消所有用户尚未开始的自动任务；已发布内容与进行中的任务保留
    await db.batch([
      db.prepare("DELETE FROM posts WHERE episode_id=? AND status='draft'").bind(id),
      db
        .prepare(
          "DELETE FROM plans WHERE episode_id=? AND status<>'published'" +
            " AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.plan_id=plans.id)",
        )
        .bind(id),
    ]);
  }
  await db.prepare("UPDATE episodes SET status=? WHERE id=?").bind(next, id).run();
  await audit(
    c,
    next === "offline" ? "下线剧集" : "重新上线剧集",
    `episode#${id}`,
    episode.title,
  );
  return c.redirect(`/episodes/${id}`, 303);
});

async function episodePendingCount(db: D1Database, episodeId: number): Promise<number> {
  const row = await db
    .prepare(
      "SELECT" +
        " (SELECT COUNT(*) FROM posts WHERE episode_id=? AND status IN ('draft','processing','failed')) AS posts," +
        " (SELECT COUNT(*) FROM plans pl WHERE pl.episode_id=? AND pl.status<>'published'" +
        "   AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.plan_id=pl.id)) AS plans",
    )
    .bind(episodeId, episodeId)
    .first<{ posts: number; plans: number }>();
  return Number(row?.posts ?? 0) + Number(row?.plans ?? 0);
}

app.post("/episodes/:id/delete", async (c) => {
  const db = c.env.DB;
  const id = Number(c.req.param("id"));
  const user = c.get("user");
  const episode = await db.prepare("SELECT * FROM episodes WHERE id=?").bind(id).first<Episode>();
  if (!episode) return c.redirect("/episodes", 303);
  if (user.role !== "admin" && episode.user_id !== user.id) {
    return c.redirect(`/episodes/${id}?msg=${encodeURIComponent("只有上传者或管理员可以删除共享剧")}`, 303);
  }
  if ((await episodePendingCount(db, id)) > 0) {
    return c.redirect(`/episodes/${id}?msg=${encodeURIComponent("该剧在全平台还有待发布任务或计划，不能删除；可先下线或移入回收站")}`, 303);
  }
  await deleteEpisodeCascade(c.env, episode);
  await audit(c, "删除剧集", `episode#${id}`, episode.title);
  return c.redirect("/episodes", 303);
});

/** 历史剧回收站：仅管理员可查看/恢复/彻底删除。 */
app.get("/recycle-bin", async (c) => {
  const user = c.get("user");
  if (user.role !== "admin") return c.redirect("/episodes", 303);
  return c.html(await viewRecycleBin(c.env, user, c.req.query("msg") ?? ""));
});

app.post("/recycle-bin/scan", async (c) => {
  const user = c.get("user");
  if (user.role !== "admin") return c.redirect("/episodes", 303);
  const moved = await maybeRecycleStaleEpisodes(c.env.DB, true);
  await audit(c, "检查历史剧回收", "recycle", `新回收 ${moved} 部`);
  return c.redirect(`/recycle-bin?msg=${encodeURIComponent(`检查完成：新移入回收站 ${moved} 部剧`)}`, 303);
});

app.post("/recycle-bin/:id/restore", async (c) => {
  const user = c.get("user");
  if (user.role !== "admin") return c.redirect("/episodes", 303);
  const id = Number(c.req.param("id"));
  const ep = await c.env.DB.prepare("SELECT id,title,status FROM episodes WHERE id=?")
    .bind(id)
    .first<{ id: number; title: string; status: string }>();
  if (!ep || ep.status !== "recycled") return c.redirect("/recycle-bin", 303);
  await c.env.DB.prepare("UPDATE episodes SET status='active', recycled_at='' WHERE id=?").bind(id).run();
  await audit(c, "回收站恢复剧集", `episode#${id}`, ep.title);
  return c.redirect(`/recycle-bin?msg=${encodeURIComponent(`已恢复《${ep.title}》`)}`, 303);
});

app.post("/recycle-bin/:id/delete", async (c) => {
  const user = c.get("user");
  if (user.role !== "admin") return c.redirect("/episodes", 303);
  const id = Number(c.req.param("id"));
  const ep = await c.env.DB.prepare("SELECT * FROM episodes WHERE id=?").bind(id).first<Episode>();
  if (!ep || ep.status !== "recycled") return c.redirect("/recycle-bin", 303);
  await deleteEpisodeCascade(c.env, ep);
  await audit(c, "回收站彻底删除剧集", `episode#${id}`, ep.title);
  return c.redirect(`/recycle-bin?msg=${encodeURIComponent(`已彻底删除《${ep.title}》`)}`, 303);
});

app.post("/plans/ai-generate", async (c) => {
  const f = await formReader(c);
  const user = c.get("user");
  const rawDate = f("date").trim();
  const date = /^\d{4}-\d{2}-\d{2}$/.test(rawDate) ? rawDate : todayStr();
  const policy = await getPublishPolicy(c.env.DB, user.id);
  const perAccount = Math.max(
    1,
    Math.min(Number.parseInt(f("per_account"), 10) || policy.daily_limit || 1, 3),
  );
  const windows = f("windows").trim() || policy.windows;
  const res = await generateAiPlans(c.env, user.id, originOf(c), {
    date,
    perAccount,
    windows,
  });
  const params = new URLSearchParams({ ai_added: String(res.created) });
  if (res.warning) params.set("ai_warn", res.warning.slice(0, 120));
  return c.redirect(`/queue?${params.toString()}`, 303);
});

app.post("/plans/add", async (c) => {
  const f = await formReader(c);
  const db = c.env.DB;
  const user = c.get("user");
  const aid = Number.parseInt(f("account_id"), 10);
  const eid = Number.parseInt(f("episode_id"), 10);
  if (!Number.isFinite(aid) || !Number.isFinite(eid)) return c.redirect("/queue", 303);

  const account = await db
    .prepare("SELECT platform FROM accounts WHERE user_id=? AND id=?")
    .bind(user.id, aid)
    .first<{ platform: string }>();
  const allowShared = await allowSharedEpisodes(db, user.id);
  const episode = await db
    .prepare(
      "SELECT e.id FROM episodes e JOIN user_drama_links ul ON ul.episode_id=e.id AND ul.user_id=?" +
        " WHERE e.id=? AND e.status='active' AND COALESCE(e.cover_file,'')<>''" +
        " AND COALESCE(ul.promo_url,'')<>''" +
        episodeScopeSql("e"),
    )
    .bind(user.id, eid, allowShared ? 1 : 0, user.id, user.id)
    .first<{ id: number }>();
  const publishable = new Set(["facebook"]);
  if (!account || !episode || !publishable.has(account.platform)) return c.redirect("/queue", 303);

  const date = f("date").trim() || todayStr();
  const time = f("time").trim() || "20:00";
  await db
    .prepare(
      "INSERT INTO plans(user_id,episode_id,account_id,platform,scheduled_at,status,note,created_at)" +
        " VALUES(?,?,?,?,?,?,?,?)",
    )
    .bind(user.id, eid, aid, account.platform, `${date} ${time}`, "planned", "", nowTs())
    .run();
  return c.redirect("/queue", 303);
});

/** 单条计划改时间：仅允许尚未发布/发布中的计划。 */
app.post("/plans/:id/schedule", async (c) => {
  const db = c.env.DB;
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  const f = await formReader(c);
  if (!Number.isFinite(id) || id <= 0) {
    return c.redirect(`/queue?msg=${encodeURIComponent("计划 ID 无效")}`, 303);
  }
  const raw = f("scheduled_at").trim().replace("T", " ");
  const m = /^(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2})(?::(\d{2}))?$/.exec(raw);
  const when = m ? `${m[1]} ${m[2]}:${m[3]}:${m[4] ?? "00"}` : "";
  if (!m || !Number.isFinite(Date.parse(`${m[1]}T${m[2]}:${m[3]}:00+08:00`))) {
    return c.redirect(`/queue?msg=${encodeURIComponent("时间格式无效，请重新选择")}`, 303);
  }
  const plan = await db
    .prepare("SELECT * FROM plans WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<Plan>();
  if (!plan) {
    return c.redirect(`/queue?msg=${encodeURIComponent("计划不存在")}`, 303);
  }
  const locked = await db
    .prepare(
      "SELECT 1 AS x FROM posts WHERE user_id=? AND plan_id=?" +
        " AND status IN ('published','processing','duplicate') LIMIT 1",
    )
    .bind(user.id, id)
    .first();
  if (locked || plan.status === "published") {
    return c.redirect(`/queue?msg=${encodeURIComponent("已发布或发布中的计划不能改时间")}`, 303);
  }
  await db
    .prepare("UPDATE plans SET scheduled_at=? WHERE user_id=? AND id=?")
    .bind(when, user.id, id)
    .run();
  await audit(c, "修改计划时间", `plan#${id}`, `${plan.scheduled_at} → ${when}`);
  return c.redirect(
    `/queue?msg=${encodeURIComponent(`计划时间已改为 ${when.slice(0, 16)}`)}`,
    303,
  );
});

/** 把指定用户的失败帖子重置为待发布：清空错误与租约，并把计划时间改到当前。 */
async function retryFailedPosts(
  db: D1Database,
  userId: number,
  planId?: number,
): Promise<{ reset: number; plans: number }> {
  const scope = planId ? " AND plan_id=?" : "";
  const binds = planId ? [userId, planId] : [userId];
  const failed = await db
    .prepare(`SELECT DISTINCT plan_id FROM posts WHERE user_id=? AND status='failed'${scope}`)
    .bind(...binds)
    .all<{ plan_id: number }>();
  const planIds = failed.results.map((r) => Number(r.plan_id)).filter((n) => Number.isFinite(n));
  if (!planIds.length) return { reset: 0, plans: 0 };
  const reset = await db
    .prepare(
      `UPDATE posts SET status='draft', error='', lease_until='' WHERE user_id=? AND status='failed'${scope}`,
    )
    .bind(...binds)
    .run();
  const when = tsPlusMinutes(1);
  for (const id of planIds) {
    await db
      .prepare("UPDATE plans SET scheduled_at=? WHERE user_id=? AND id=? AND status<>'published'")
      .bind(when, userId, id)
      .run();
  }
  // 清除账号暂停与连续失败计数，让客户端下一轮就能领取
  const placeholders = planIds.map(() => "?").join(",");
  const accounts = await db
    .prepare(`SELECT DISTINCT account_id FROM plans WHERE user_id=? AND id IN (${placeholders})`)
    .bind(userId, ...planIds)
    .all<{ account_id: number }>();
  for (const row of accounts.results) {
    await db
      .prepare("UPDATE accounts SET paused_until='', pause_reason='', fail_streak=0 WHERE user_id=? AND id=?")
      .bind(userId, Number(row.account_id))
      .run();
  }
  return { reset: Number(reset.meta.changes ?? 0), plans: planIds.length };
}

/** 单条计划重发：仅重置该计划下失败的帖子。 */
app.post("/plans/:id/retry-failed", async (c) => {
  const db = c.env.DB;
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  if (!Number.isFinite(id) || id <= 0) {
    return c.redirect(`/queue?msg=${encodeURIComponent("计划 ID 无效")}`, 303);
  }
  const res = await retryFailedPosts(db, user.id, id);
  if (!res.reset) {
    return c.redirect(`/queue?msg=${encodeURIComponent("该计划下没有失败的帖子")}`, 303);
  }
  await audit(c, "重发失败帖子", `plan#${id}`, `${res.reset} 条`);
  return c.redirect(
    `/queue?msg=${encodeURIComponent(`已重置 ${res.reset} 条失败帖子为待发布，客户端下一轮会自动领取`)}`,
    303,
  );
});

/** 批量重发：重置当前用户全部失败帖子。 */
app.post("/plans/retry-failed-all", async (c) => {
  const db = c.env.DB;
  const user = c.get("user");
  const res = await retryFailedPosts(db, user.id);
  if (!res.reset) {
    return c.redirect(`/queue?msg=${encodeURIComponent("没有失败的帖子")}`, 303);
  }
  await audit(c, "批量重发失败帖子", `plans:${res.plans}`, `${res.reset} 条`);
  return c.redirect(
    `/queue?msg=${encodeURIComponent(
      `已重置 ${res.reset} 条失败帖子（涉及 ${res.plans} 条计划）为待发布，客户端下一轮会自动领取`,
    )}`,
    303,
  );
});

/** 一键重排：按当前发布策略窗口/间隔与各账号时区，重新分配未来未发布计划的发布时间。 */
app.post("/plans/reschedule", async (c) => {
  const db = c.env.DB;
  const user = c.get("user");
  const policy = await getPublishPolicy(db, user.id);
  const res = await reschedulePendingPlans(db, user.id, policy);
  if (!res.total) {
    return c.redirect(`/queue?msg=${encodeURIComponent("没有未来待发布的计划可重排")}`, 303);
  }
  // 手动重排后同步策略签名，避免定时检查重复处理
  await syncPolicySchedule(db, c.env.ASSETS, originOf(c), user.id);
  await audit(c, "重排待发布队列", `plans:${res.total}`, `调整 ${res.moved} 条`);
  const unchanged = res.total - res.moved;
  const msg =
    unchanged > 0
      ? `已重排 ${res.moved} 条未来待发布计划（${unchanged} 条时间不变或窗口已过）`
      : `已重排 ${res.moved} 条未来待发布计划`;
  return c.redirect(`/queue?msg=${encodeURIComponent(msg)}`, 303);
});

app.post("/plans/:id/generate", async (c) => {
  const f = await formReader(c);
  const user = c.get("user");
  const plan = await c.env.DB.prepare("SELECT * FROM plans WHERE user_id=? AND id=?")
    .bind(user.id, Number(c.req.param("id")))
    .first<Plan>();
  if (plan) await generatePost(c.env.DB, c.env.ASSETS, plan, originOf(c));
  return c.redirect(f("to") === "package" ? "/queue#package" : "/queue", 303);
});

app.post("/plans/:id/regenerate", async (c) => {
  const db = c.env.DB;
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  const plan = await db
    .prepare("SELECT * FROM plans WHERE user_id=? AND id=?")
    .bind(user.id, id)
    .first<Plan>();
  if (!plan) return c.redirect("/queue", 303);
  await db.prepare("DELETE FROM posts WHERE user_id=? AND plan_id=?").bind(user.id, id).run();
  await db.prepare("UPDATE plans SET status='planned' WHERE user_id=? AND id=?").bind(user.id, id).run();
  await generatePost(db, c.env.ASSETS, { ...plan, status: "planned" }, originOf(c));
  return c.redirect("/queue", 303);
});

app.post("/plans/:id/delete", async (c) => {
  const db = c.env.DB;
  const user = c.get("user");
  const id = Number(c.req.param("id"));
  await db.prepare("DELETE FROM posts WHERE user_id=? AND plan_id=?").bind(user.id, id).run();
  await db.prepare("DELETE FROM plans WHERE user_id=? AND id=?").bind(user.id, id).run();
  return c.redirect("/queue", 303);
});

app.post("/plans/:id/publish", async (c) => {
  const planId = Number(c.req.param("id"));
  if (Number.isFinite(planId)) {
    await publishPlan(
      c.env.DB,
      planId,
      {
        origin: originOf(c),
        ASSETS: c.env.ASSETS,
        META_PAGE_ID: c.env.META_PAGE_ID,
        META_PAGE_ACCESS_TOKEN: c.env.META_PAGE_ACCESS_TOKEN,
      },
      c.get("user").id,
    );
    await audit(c, "手动发布计划", `plan#${planId}`, "立即发布");
  }
  const origin = originOf(c);
  const referer = c.req.header("referer") ?? "";
  return c.redirect(referer.startsWith(origin) ? referer : "/queue#package", 303);
});

app.post("/posts/:id/publish", async (c) => {
  const postId = Number(c.req.param("id"));
  await publishPost(
    c.env.DB,
    postId,
    {
      origin: originOf(c),
      ASSETS: c.env.ASSETS,
      META_PAGE_ID: c.env.META_PAGE_ID,
      META_PAGE_ACCESS_TOKEN: c.env.META_PAGE_ACCESS_TOKEN,
    },
    c.get("user").id,
  );
  await audit(c, "手动发布帖子", `post#${postId}`, "立即发布");
  const origin = originOf(c);
  const referer = c.req.header("referer") ?? "";
  return c.redirect(referer.startsWith(origin) ? referer : "/queue#package", 303);
});

app.post("/plans/:id/mark-published", async (c) => {
  const planId = Number(c.req.param("id"));
  if (Number.isFinite(planId)) await markPlanPublished(c.env.DB, planId, c.get("user").id, "manual");
  const origin = originOf(c);
  const referer = c.req.header("referer") ?? "";
  return c.redirect(referer.startsWith(origin) ? referer : "/queue#package", 303);
});

app.post("/posts/:id/mark-published", async (c) => {
  await markPostPublished(c.env.DB, Number(c.req.param("id")), c.get("user").id, "manual");
  const origin = originOf(c);
  const referer = c.req.header("referer") ?? "";
  return c.redirect(referer.startsWith(origin) ? referer : "/queue#package", 303);
});

app.post("/package/generate", async (c) => {
  await generateTodayPosts(c.env.DB, c.env.ASSETS, originOf(c), c.get("user").id);
  return c.redirect("/queue#package", 303);
});

app.post("/demo/click", async (c) => {
  const user = c.get("user");
  const link = await c.env.DB.prepare(
    "SELECT id FROM links WHERE user_id=? AND kind='episode' ORDER BY id LIMIT 1",
  )
    .bind(user.id)
    .first<{ id: number }>();
  if (link) {
    await c.env.DB.prepare(
      "INSERT INTO clicks(user_id,link_id,ts,ip,ua,referer,country,city,colo) VALUES(?,?,?,?,?,?,?,?,?)",
    )
      .bind(user.id, link.id, nowTs(), "127.0.0.1", "demo-simulator (MVP)", originOf(c) + "/", "CN", "Local", "LOCAL")
      .run();
  }
  return c.redirect("/", 303);
});

// ---------------------------------------------------------------- 客户端状态上报
/** 客户端定期上报本机状态（必须带机器 Token，服务端记录来源 IP）。 */
app.post("/client/report", async (c) => {
  const token = (c.req.header("x-api-token") ?? "").trim();
  const identity = await tokenIdentity(c.env, token);
  if (!identity) return c.json({ error: "API Token 无效" }, 401);
  if (!identity.client) {
    return c.json({ error: "请升级客户端，改用机器凭证上报状态" }, 401);
  }
  const user = identity.user;
  const client = identity.client;
  const machine = client.machine;
  const ip = requestIp(c);
  let body: Record<string, unknown>;
  try {
    body = await c.req.json<Record<string, unknown>>();
  } catch {
    return c.json({ error: "请求体不是合法 JSON" }, 400);
  }
  const rawPages = Array.isArray(body.pages) ? body.pages : [];
  const pages = rawPages
    .slice(0, 200)
    .map((item) => {
      const p = (item ?? {}) as Record<string, unknown>;
      return {
        name: clipText(p.name, 80),
        url: clipText(p.url ?? p.page_url, 300),
        platform: clipText(p.platform, 30),
        status: clipText(p.status, 20),
      };
    })
    .filter((p) => p.name || p.url);
  const now = new Date().toISOString();
  const clientRole = clipText(body.role, 16) || "publish";
  const pcType = normalizePcType(body.pc_type);
  const pcInfo = pcInfoJson(body.pc_info);
  const cf = (c.req.raw as Request & { cf?: { country?: string; city?: string; colo?: string } }).cf;
  const lastCountry = clipText(cf?.country, 8);
  const lastCity = clipText(cf?.city, 80);
  const lastColo = clipText(cf?.colo, 8);
  await c.env.DB.prepare(
    "INSERT INTO client_status(client_id,machine,version,accounts,pending,published_today,failed,speed,last_error,last_publish_at,updated_at,pages,role,user_id,instance_id,last_ip,last_country,last_city,last_colo)" +
      " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)" +
      " ON CONFLICT(client_id) DO UPDATE SET machine=excluded.machine, version=excluded.version, accounts=excluded.accounts," +
      " pending=excluded.pending, published_today=excluded.published_today, failed=excluded.failed," +
      " speed=excluded.speed, last_error=excluded.last_error, last_publish_at=excluded.last_publish_at," +
      " updated_at=excluded.updated_at, pages=excluded.pages, role=excluded.role," +
      " user_id=excluded.user_id, instance_id=excluded.instance_id, last_ip=excluded.last_ip," +
      " last_country=excluded.last_country, last_city=excluded.last_city, last_colo=excluded.last_colo",
  )
    .bind(
      client.id,
      machine,
      clipText(body.version, 32),
      clampInt(body.accounts),
      clampInt(body.pending),
      clampInt(body.published_today),
      clampInt(body.failed),
      clipText(body.speed, 200),
      clipText(body.last_error, 300),
      clipText(body.last_publish_at, 32),
      now,
      JSON.stringify(pages).slice(0, 60000),
      clientRole,
      user.id,
      client.instance_id,
      ip,
      lastCountry,
      lastCity,
      lastColo,
    )
    .run();
  await c.env.DB.prepare(
    "UPDATE clients SET last_ip=?, last_seen_at=?," +
      " pc_type=CASE WHEN ?<>'' THEN ? ELSE pc_type END," +
      " pc_info=CASE WHEN ?<>'' THEN ? ELSE pc_info END WHERE id=?",
  )
    .bind(ip, now, pcType, pcType, pcInfo, pcInfo, client.id)
    .run();
  if (pcType === "cloud_pc" || pcType === "cloud_host") {
    await syncCloudComputerFromClient(c, user.id, machine, pcType, pcInfo);
  }
  // 超过 48 小时未上报的状态视为过期，直接清理
  const staleBefore = new Date(Date.now() - 48 * 3600_000).toISOString();
  await c.env.DB.prepare("DELETE FROM client_status WHERE user_id=? AND datetime(updated_at) < datetime(?)")
    .bind(user.id, staleBefore)
    .run();
  await checkOfflineAlerts(c.env, user.id);
  // 顺带捎回待处理的日志拉取请求：客户端收到后才上传本地日志，平时不上传任何日志
  const logRequest = await c.env.DB.prepare(
    "SELECT id, role, hours, keyword FROM log_requests WHERE user_id=? AND machine=?" +
      " AND status IN ('pending','uploading') AND role=? AND expires_at>?" +
      " ORDER BY id DESC LIMIT 1",
  )
    .bind(user.id, machine, clientRole, tsPlusMinutes(0))
    .first<{ id: number; role: string; hours: number; keyword: string }>();
  return c.json({ ok: true, machine, log_request: logRequest ?? null });
});

app.get("/client/reports", async (c) => {
  const user = await cookieUser(c);
  if (!user) return c.json({ error: "请先登录" }, 401);
  const rows = await c.env.DB.prepare(
    "SELECT cs.machine,cs.version,cs.accounts,cs.pending,cs.published_today,cs.failed,cs.speed,cs.last_error,cs.last_publish_at,cs.updated_at,cs.pages,cs.role,cs.last_ip,cs.instance_id," +
      " COALESCE(c.pc_type,'') AS pc_type, COALESCE(c.pc_info,'') AS pc_info" +
      " FROM client_status cs LEFT JOIN clients c ON c.id=cs.client_id WHERE cs.user_id=? ORDER BY cs.updated_at DESC LIMIT 200",
  )
    .bind(user.id)
    .all();
  return c.json({ ok: true, now: new Date().toISOString(), reports: rows.results });
});

// 旧的独立机器状态页已合并到运营看板，保留跳转兼容旧书签
app.get("/status", (c) => c.redirect("/#machines", 302));

app.notFound((c) => c.html(notFoundPage("404", "页面不存在"), 404));

app.onError((err, c) => {
  // 原始错误只进 Workers 日志，不再把异常文本返回给客户端
  console.error("request failed", c.req.method, c.req.path, err);
  if (c.req.path.startsWith("/api/")) {
    // 503 + Retry-After：客户端据此退避重试，而不是每 10 秒硬刷一次
    return c.json({ error: "服务暂时不可用，请稍后重试", retry_after: 60 }, 503, {
      "Retry-After": "60",
    });
  }
  return c.html(notFoundPage("503", "服务暂时不可用，请稍后重试"), 503, {
    "Retry-After": "60",
  });
});

/** 是否还有账号计划没生成目标日期的任务（只查库、不读 R2，成本极低）。 */
async function needsPlanGeneration(db: D1Database, userId: number): Promise<boolean> {
  const rows = await db
    .prepare(
      "SELECT COALESCE(t.timezone,'Asia/Shanghai') AS tz, COALESCE(ap.last_generated,'') AS last_generated," +
        " COALESCE(a.warmup_until,'') AS warmup_until, COALESCE(a.paused_until,'') AS paused_until" +
        " FROM account_plans ap JOIN accounts a ON a.id=ap.account_id" +
        " LEFT JOIN plan_templates t ON t.id=ap.template_id" +
        " WHERE ap.user_id=? AND ap.status='active' AND a.status='active' AND a.platform='facebook'",
    )
    .bind(userId)
    .all<{ tz: string; last_generated: string; warmup_until: string; paused_until: string }>();
  const now = nowTs();
  return rows.results.some((r) => {
    const warmup = r.warmup_until.replace(" ", "T").slice(0, 19);
    if (warmup && warmup > now) return false;
    const paused = r.paused_until.trim().replace(" ", "T").slice(0, 19);
    if (paused && paused > now) return false;
    return r.last_generated !== tzDateStr(r.tz || "Asia/Shanghai", 1);
  });
}

export default app;
