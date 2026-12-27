/** 数据模型与业务函数（D1 版，逻辑对齐 mvp/app.py） */


/** 发布程序电脑类型：云电脑 / 云主机 / 实体电脑。 */
export const PC_TYPE_LABELS: Record<string, string> = {
  cloud_pc: "云电脑",
  cloud_host: "云主机",
  physical: "实体电脑",
};

export function pcTypeLabel(value: string | null | undefined): string {
  const key = String(value ?? "").trim();
  return PC_TYPE_LABELS[key] ?? "未设置";
}

export const PROMO_URL = "https://abroad.yd126.com/ab_short/stardusttv/3y2Ha0ZFaB";
export const APP_URL = "https://abroad.yd126.com/ab_short/stardusttv/zkqqiPk9WK";

export interface Account {
  id: number;
  user_id: number;
  platform: string;
  name: string;
  handle: string | null;
  page_url: string | null;
  external_id: string | null;
  access_token: string | null;
  status: string;
  note: string | null;
  created_at: string;
  machine?: string | null;
  page_status?: string | null;
  page_theme?: string | null;
  warmup_until?: string | null;
  page_block_until?: string | null;
  source_account_id?: number | null;
  assigned_machine?: string | null;
  last_error?: string | null;
  manual_note?: string | null;
  paused_until?: string | null;
  /** 同源风控联动暂停原因（paused_until 到期后自动恢复接任务） */
  pause_reason?: string | null;
  provision_lease_until?: string | null;
  provision_attempts?: number | null;
  avatar_ok?: number | null;
  cover_ok?: number | null;
  profile_checked_at?: string | null;
  profile_note?: string | null;
  health?: string | null;
  /** 主页语言分类（英语/繁体中文/阿拉伯语等）；排期时只匹配同语言剧集 */
  language?: string | null;
}

/** 统一主页/剧集语言标签；空值表示未分类。 */
export function normalizeLanguage(value: string | null | undefined): string {
  const s = String(value ?? "").trim();
  if (!s) return "";
  const low = s.toLowerCase();
  if (s === "英文" || low === "english" || low === "en" || low.startsWith("en-")) {
    return "英语";
  }
  if (
    s === "繁體中文" ||
    low === "traditional chinese" ||
    low === "zh-tw" ||
    low === "zh-hk"
  ) {
    return "繁体中文";
  }
  if (s === "中文简体") return "中文";
  if (low === "arabic" || low === "ar" || low.startsWith("ar-")) return "阿拉伯语";
  if (low === "japanese" || low === "ja" || low === "jp" || low.startsWith("ja-")) {
    return "日语";
  }
  if (low === "spanish" || low === "es" || low.startsWith("es-")) return "西班牙语";
  if (low === "korean" || low === "ko" || low === "kr" || low.startsWith("ko-")) {
    return "韩语";
  }
  if (low === "thai" || low === "th" || low.startsWith("th-")) return "泰语";
  if (low === "chinese" || low === "zh" || low === "cn" || low === "zh-cn") {
    return "中文";
  }
  return s;
}

export interface Episode {
  id: number;
  user_id: number;
  external_id: string | null;
  title: string;
  series_name: string | null;
  publisher_id: string | null;
  upstream: string | null;
  language: string | null;
  cover_file: string | null;
  video_file: string | null;
  promo_url: string | null;
  app_url: string | null;
  promo_copy: string | null;
  share_rate: number;
  note: string | null;
  status: string;
  /** 共享库素材目录前缀（assets/<asset_prefix>/）；存量剧为 u<上传者>/<剧ID>，新剧为 shared/<剧ID> */
  asset_prefix?: string | null;
  /** 官方文案模板：王牌链接已替换成 {{PROMO_LINK}} / {{APP_LINK}} 占位符，避免串用上传者链接 */
  copy_template?: string | null;
  /** 移入历史剧回收站的时间（status='recycled' 时有效） */
  recycled_at?: string | null;
  created_at: string;
}

export interface UserDramaLink {
  id: number;
  user_id: number;
  episode_id: number;
  promo_url: string;
  app_url: string;
  created_at: string;
  updated_at: string;
}

export interface Link {
  id: number;
  user_id: number;
  code: string;
  target_url: string;
  kind: string;
  account_id: number | null;
  episode_id: number | null;
  created_at: string;
}

export interface Plan {
  id: number;
  user_id: number;
  episode_id: number;
  account_id: number;
  platform: string;
  scheduled_at: string;
  status: string;
  note: string | null;
  created_at: string;
}

export interface Post {
  id: number;
  user_id: number;
  plan_id: number;
  part: number;
  platform: string;
  account_id: number;
  episode_id: number;
  caption: string;
  first_comment: string | null;
  link_url: string;
  video_file: string | null;
  status: string;
  adapter: string | null;
  external_post_id: string | null;
  post_url: string | null;
  published_at: string | null;
  error: string | null;
  created_at: string;
}

export interface AccountStat {
  id: number;
  platform: string;
  name: string;
  clicks: number;
  published: number;
}

export interface EpisodeStat {
  id: number;
  title: string;
  clicks: number;
  published: number;
}

/** 按帖归因的点击（短链带 ?p=<post_id>）。 */
export interface PostStat {
  id: number;
  title: string;
  part: number;
  account_name: string;
  published_at: string | null;
  scheduled_at: string | null;
  post_url: string | null;
  clicks: number;
  /** 最近一次互动快照；没有采集过为 null */
  views: number | null;
  likes: number | null;
  comments: number | null;
  shares: number | null;
}

export interface Stats {
  total_clicks: number;
  today_clicks: number;
  published_total: number;
  published_today: number;
  /** 能归属到具体帖子的点击 */
  post_clicks: number;
  /** APP 短链点击（下载意图） */
  app_clicks: number;
  by_platform: Record<string, number>;
  by_account: AccountStat[];
  by_episode: EpisodeStat[];
  by_post: PostStat[];
}

/** Cloudflare 上统一用上海时区的秒级时间字符串，和原 Python 版保持一致。 */
export function nowTs(): string {
  return new Date(Date.now() + 8 * 3600_000).toISOString().slice(0, 19);
}

export function todayStr(): string {
  return nowTs().slice(0, 10);
}

/** 上海时区偏移 N 天的日期字符串（YYYY-MM-DD）。 */
export function dateStrOffset(days: number): string {
  return new Date(Date.now() + 8 * 3600_000 + days * 86400_000).toISOString().slice(0, 10);
}

/** 解析北京时间字符串或带时区的 ISO 字符串为毫秒时间戳。 */
export function parseBeijingTsMs(value: string | null | undefined): number {
  const s = String(value ?? "").trim();
  if (!s) return NaN;
  if (/(?:Z|[+-]\d{2}:?\d{2})$/i.test(s)) return Date.parse(s);
  return Date.parse(`${s.replace(" ", "T").slice(0, 19)}+08:00`);
}

/** 可选发布时区（市场当地时间）。 */
export const PUBLISH_TIMEZONES: Array<[string, string]> = [
  ["America/New_York", "美东（纽约）"],
  ["America/Los_Angeles", "美西（洛杉矶）"],
  ["Europe/London", "英国（伦敦）"],
  ["UTC", "UTC"],
  ["Asia/Shanghai", "北京时间"],
];

/** 指定时区的日期字符串（YYYY-MM-DD），offsetDays 相对现在。 */
export function tzDateStr(tz: string, offsetDays = 0): string {
  try {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: tz || "Asia/Shanghai",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(new Date(Date.now() + offsetDays * 86400_000));
    const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
    return `${get("year")}-${get("month")}-${get("day")}`;
  } catch {
    return dateStrOffset(offsetDays);
  }
}

/** 指定日期偏移 N 天（YYYY-MM-DD）。 */
export function addDateStr(date: string, days: number): string {
  const ms = Date.parse(`${date}T00:00:00Z`);
  if (!Number.isFinite(ms)) return date;
  return new Date(ms + days * 86400_000).toISOString().slice(0, 10);
}

function tzOffsetMinutes(tz: string, utcMs: number): number {
  try {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: tz,
      hourCycle: "h23",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }).formatToParts(new Date(utcMs));
    const get = (t: string) => Number(parts.find((p) => p.type === t)?.value ?? 0);
    const asUtc = Date.UTC(get("year"), get("month") - 1, get("day"), get("hour"), get("minute"), get("second"));
    return (asUtc - utcMs) / 60000;
  } catch {
    return 480;
  }
}

/** 市场当地日期 + 时分 → 北京时间秒级字符串（与 nowTs 同格式）。 */
export function marketSlotToBeijing(date: string, hhmm: string, tz: string): string {
  const [h, m] = hhmm.split(":").map(Number);
  const [y, mo, d] = date.split("-").map(Number);
  const wall = Date.UTC(y, mo - 1, d, h || 0, m || 0, 0);
  let guess = wall;
  for (let i = 0; i < 3; i++) guess = wall - tzOffsetMinutes(tz, guess) * 60000;
  return new Date(guess + 8 * 3600_000).toISOString().slice(0, 19).replace("T", " ");
}

/** 北京时间秒级字符串 → 市场当地时间（MM-DD HH:mm）。 */
export function beijingToMarketText(beijing: string, tz: string): string {
  const ms = Date.parse(`${(beijing || "").replace(" ", "T")}+08:00`);
  if (!Number.isFinite(ms)) return "";
  try {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: tz || "Asia/Shanghai",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).formatToParts(new Date(ms));
    const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
    return `${get("month")}-${get("day")} ${get("hour")}:${get("minute")}`;
  } catch {
    return "";
  }
}

/** 北京时间字符串 → 市场当地日期（YYYY-MM-DD）。 */
export function beijingToMarketDate(beijing: string, tz: string): string {
  const ms = Date.parse(`${(beijing || "").replace(" ", "T")}+08:00`);
  if (!Number.isFinite(ms)) return (beijing || "").slice(0, 10);
  try {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: tz || "Asia/Shanghai",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(new Date(ms));
    const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
    return `${get("year")}-${get("month")}-${get("day")}`;
  } catch {
    return (beijing || "").slice(0, 10);
  }
}

/** 指定时区当前墙钟时间距 00:00 的分钟数；失败返回 -1。 */
export function tzNowMinute(tz: string, at = new Date()): number {
  try {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: tz || "Asia/Shanghai",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).formatToParts(at);
    const get = (t: string) => Number(parts.find((p) => p.type === t)?.value ?? 0);
    return get("hour") * 60 + get("minute");
  } catch {
    return -1;
  }
}

export interface PublishPolicy {
  windows: string;
  daily_limit: number;
  interval_min: number;
  interval_max: number;
  new_account_days: number;
  new_account_daily: number;
  fail_pause_count: number;
  fail_cooldown_min: number;
  report_interval_sec: number;
  /** 1=服务端强制客户端自动升级（优先于客户端本机开关） */
  auto_update: number;
}

export const DEFAULT_POLICY: PublishPolicy = {
  windows: "09:00-12:00,18:00-22:00",
  daily_limit: 2,
  interval_min: 10,
  interval_max: 30,
  new_account_days: 3,
  new_account_daily: 1,
  fail_pause_count: 3,
  fail_cooldown_min: 60,
  report_interval_sec: 300,
  auto_update: 0,
};

/** 读取用户发布策略；不存在时写入默认值。 */
export async function getPublishPolicy(db: D1Database, userId: number): Promise<PublishPolicy> {
  const row = await db
    .prepare("SELECT * FROM publish_policy WHERE user_id=?")
    .bind(userId)
    .first<PublishPolicy>();
  if (row) return row;
  await db
    .prepare(
      "INSERT OR IGNORE INTO publish_policy(user_id,windows,daily_limit,interval_min,interval_max," +
        "new_account_days,new_account_daily,fail_pause_count,fail_cooldown_min,report_interval_sec," +
        "auto_update,updated_at)" +
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
    )
    .bind(
      userId,
      DEFAULT_POLICY.windows,
      DEFAULT_POLICY.daily_limit,
      DEFAULT_POLICY.interval_min,
      DEFAULT_POLICY.interval_max,
      DEFAULT_POLICY.new_account_days,
      DEFAULT_POLICY.new_account_daily,
      DEFAULT_POLICY.fail_pause_count,
      DEFAULT_POLICY.fail_cooldown_min,
      DEFAULT_POLICY.report_interval_sec,
      DEFAULT_POLICY.auto_update,
      nowTs(),
    )
    .run();
  return { ...DEFAULT_POLICY };
}

/** 当前上海时间是否落在策略发布时段内；空时段表示不限。 */
export function inPolicyWindow(windows: string, now = nowTs()): boolean {
  const parts = (windows || "").split(/[,，;；\s]+/).filter(Boolean);
  if (!parts.length) return true;
  const minute = Number(now.slice(11, 13)) * 60 + Number(now.slice(14, 16));
  for (const part of parts) {
    const m = /^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$/.exec(part);
    if (!m) continue;
    const start = Number(m[1]) * 60 + Number(m[2]);
    let end = Number(m[3]) * 60 + Number(m[4]);
    if (end === 0) end = 1440;
    if (start < end ? minute >= start && minute < end : minute >= start || minute < end) return true;
  }
  return false;
}

/** 指定时区当前时间是否落在策略发布时段内；空时段表示不限。 */
export function inPolicyWindowAt(windows: string, tz: string, at = new Date()): boolean {
  const parts = (windows || "").split(/[,，;；\s]+/).filter(Boolean);
  if (!parts.length) return true;
  let minute = 0;
  try {
    const formatted = new Intl.DateTimeFormat("en-US", {
      timeZone: tz || "Asia/Shanghai",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).formatToParts(at);
    const get = (t: string) => Number(formatted.find((p) => p.type === t)?.value ?? 0);
    minute = get("hour") * 60 + get("minute");
  } catch {
    return inPolicyWindow(windows);
  }
  for (const part of parts) {
    const m = /^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$/.exec(part);
    if (!m) continue;
    const start = Number(m[1]) * 60 + Number(m[2]);
    let end = Number(m[3]) * 60 + Number(m[4]);
    if (end === 0) end = 1440;
    if (start < end ? minute >= start && minute < end : minute >= start || minute < end) return true;
  }
  return false;
}

/**
 * 主页年龄阶梯日发上限（冷启动保护）：
 * 创建当天（<24h）只养号不发帖；第 2–3 天每天最多 1 条；
 * 第 4–6 天每天最多 2 条；第 7–12 天每天最多 3 条；
 * 第 13 天起进入成熟期，年龄阶梯不再限制，由模板阶段与发布策略决定
 * （默认模板与策略为每天 9 条）。
 */
export function accountAgeDailyLimitOn(accountCreatedAt: string, date: string): number {
  const created = (accountCreatedAt || "").slice(0, 10);
  if (!created) return 3;
  const dayNo = planDayNo(created, date);
  if (dayNo <= 1) return 0;
  if (dayNo <= 3) return 1;
  if (dayNo <= 6) return 2;
  if (dayNo <= 12) return 3;
  return 999;
}

/** 账号当日可发上限：策略上限、养号期限额与主页年龄阶梯三者取最小。 */
export function accountDailyLimit(
  policy: PublishPolicy,
  accountCreatedAt: string,
): number {
  const created = (accountCreatedAt || "").slice(0, 10);
  if (!created) return policy.daily_limit;
  const threshold = dateStrOffset(-Math.max(0, policy.new_account_days));
  const policyCap = created >= threshold
    ? Math.min(policy.daily_limit, policy.new_account_daily)
    : policy.daily_limit;
  return Math.min(policyCap, accountAgeDailyLimitOn(created, todayStr()));
}

export function randomHex(bytes: number): string {
  const buf = new Uint8Array(bytes);
  crypto.getRandomValues(buf);
  return Array.from(buf, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function fmtOrDash(value: string | null | undefined): string {
  if (!value) return "-";
  // 带时区的 ISO 时间（客户端上报、点击记录）统一换算为北京时间展示
  if (/T.*(Z|[+-]\d{2}:\d{2})$/.test(value)) {
    const ms = Date.parse(value);
    if (!Number.isNaN(ms)) {
      const d = new Date(ms + 8 * 3600 * 1000);
      const pad = (n: number) => String(n).padStart(2, "0");
      return `${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
    }
  }
  return value.replace("T", " ").slice(5, 16);
}

/** 推断剧集语言：先看文字特征，再按常用词打分；纯拉丁字母默认英语。 */
export function detectLanguage(title: string, copy = ""): string {
  const text = `${title}\n${copy}`.trim();
  if (!text) return "";
  if (/[\u3040-\u30ff]/.test(text)) return "日语";
  if (/[\uac00-\ud7af]/.test(text)) return "韩语";
  if (/[\u4e00-\u9fff]/.test(text)) return "中文";
  if (/[\u0400-\u04ff]/.test(text)) return "俄语";
  if (/[\u0600-\u06ff]/.test(text)) return "阿拉伯语";
  if (/[\u0e00-\u0e7f]/.test(text)) return "泰语";
  if (/[\u0900-\u097f]/.test(text)) return "印地语";
  if (/[\u0590-\u05ff]/.test(text)) return "希伯来语";
  if (/[\u1ea0-\u1ef9]/.test(text)) return "越南语";
  if (/[ğışİ]/.test(text)) return "土耳其语";
  if (/[ßäöü]/i.test(text)) return "德语";
  if (/[ãõ]/i.test(text)) return "葡萄牙语";
  if (/[ñ¿¡]/i.test(text)) return "西班牙语";

  const scores: Array<[string, RegExp]> = [
    ["法语", /\b(le|les|une|des|pour|avec|est|dans|qui)\b/gi],
    ["西班牙语", /\b(el|los|las|una|que|del|para|con|por|pero)\b/gi],
    ["葡萄牙语", /\b(não|uma|você|para|com|do|da|mais)\b/gi],
    ["意大利语", /\b(il|una|che|per|con|della|sono)\b/gi],
    ["德语", /\b(der|die|das|und|ein|eine|mit|für|nicht)\b/gi],
    ["印尼语", /\b(yang|dan|tidak|untuk|dengan|dari)\b/gi],
    ["英语", /\b(the|and|she|he|you|that|with|his|her)\b/gi],
  ];
  let best = "";
  let bestScore = 1; // 至少命中 2 个词才采信，避免单词误判
  for (const [name, re] of scores) {
    const n = (text.match(re) ?? []).length;
    if (n > bestScore) {
      best = name;
      bestScore = n;
    }
  }
  return best || "英语";
}

export const PROMO_LINK_TOKEN = "{{PROMO_LINK}}";
export const APP_LINK_TOKEN = "{{APP_LINK}}";

/** 清洗官方文案里的王牌短链：上传者的链接统一变占位符，绝不带到其他用户任务里。 */
export function sanitizePromoCopy(copy: string, promo?: string | null, app?: string | null): string {
  let s = String(copy ?? "").trim();
  if (!s) return "";
  const promoUrl = String(promo ?? "").trim();
  const appUrl = String(app ?? "").trim();
  if (appUrl && appUrl !== promoUrl) s = s.split(appUrl).join(APP_LINK_TOKEN);
  if (promoUrl) s = s.split(promoUrl).join(PROMO_LINK_TOKEN);
  if (appUrl && appUrl === promoUrl) s = s.split(appUrl).join(PROMO_LINK_TOKEN);
  // 兼容官方文案里带的是别的 ab_short 链接（例如官方公共链接）
  s = s.replace(/https?:\/\/abroad\.yd126\.com\/ab_short\/[A-Za-z0-9/_\-.?=&%]+/g, (raw) => {
    const hitApp = appUrl && raw === appUrl;
    return hitApp ? APP_LINK_TOKEN : PROMO_LINK_TOKEN;
  });
  return s;
}

/** 读取共享剧文案模板；存量剧没有 copy_template 时按字段即时清洗。 */
export function episodeCopyTemplate(
  ep: Pick<Episode, "copy_template" | "promo_copy" | "promo_url" | "app_url">,
): string {
  const tpl = String(ep.copy_template ?? "").trim();
  if (tpl) return tpl;
  return sanitizePromoCopy(ep.promo_copy ?? "", ep.promo_url, ep.app_url);
}

export function episodeAssetPrefix(
  ep: Pick<Episode, "asset_prefix" | "user_id" | "external_id" | "id">,
): string {
  const saved = String(ep.asset_prefix ?? "").trim();
  if (saved) return saved;
  return `u${ep.user_id}/${ep.external_id || ep.id}`;
}

/** 读取租户的剧集发布范围：默认允许共享剧集；关闭后只能发布自己上传的剧集。 */
export async function allowSharedEpisodes(db: D1Database, userId: number): Promise<boolean> {
  const row = await db
    .prepare("SELECT COALESCE(allow_shared_episodes,1) AS allow_shared_episodes FROM users WHERE id=?")
    .bind(userId)
    .first<{ allow_shared_episodes: number }>();
  return Number(row?.allow_shared_episodes ?? 1) !== 0;
}

/** 统一剧集发布范围 SQL 片段（调用方需在绑定参数末尾追加 [allow?1:0, userId, userId]）。 */
export function episodeScopeSql(alias = "e"): string {
  return (
    ` AND (?=1 OR ${alias}.user_id=? OR EXISTS (` +
    `SELECT 1 FROM user_episode_uploads ue WHERE ue.user_id=? AND ue.episode_id=${alias}.id))`
  );
}

/** 记录某用户上传/入库了一部剧（共享库按剧去重时也记录上传归属）。 */
export async function recordEpisodeUpload(
  db: D1Database,
  userId: number,
  episodeId: number,
  source = "upload",
): Promise<void> {
  const now = nowTs();
  await db
    .prepare(
      "INSERT INTO user_episode_uploads(user_id,episode_id,source,first_uploaded_at,last_uploaded_at)" +
        " VALUES(?,?,?,?,?) ON CONFLICT(user_id,episode_id) DO UPDATE SET" +
        " source=CASE WHEN excluded.source<>'' THEN excluded.source ELSE source END," +
        " last_uploaded_at=excluded.last_uploaded_at",
    )
    .bind(userId, episodeId, String(source || "upload").slice(0, 30), now, now)
    .run();
}

/** 判断某用户当前是否能发布某部剧。 */
export async function canUserPublishEpisode(
  db: D1Database,
  userId: number,
  ep: Pick<Episode, "id" | "user_id">,
): Promise<boolean> {
  if (await allowSharedEpisodes(db, userId)) return true;
  if (Number(ep.user_id) === Number(userId)) return true;
  const row = await db
    .prepare("SELECT 1 AS x FROM user_episode_uploads WHERE user_id=? AND episode_id=? LIMIT 1")
    .bind(userId, ep.id)
    .first();
  return Boolean(row);
}

/** 判断某用户当前是否能发布某部剧（直接按 episode id 查询）。 */
export async function canUserPublishEpisodeId(
  db: D1Database,
  userId: number,
  episodeId: number,
): Promise<boolean> {
  const ep = await db
    .prepare("SELECT id,user_id FROM episodes WHERE id=? AND status='active'")
    .bind(episodeId)
    .first<{ id: number; user_id: number }>();
  return ep ? canUserPublishEpisode(db, userId, ep) : false;
}

/** 读取某用户在某部剧上的王牌推广链接（原样保存，不做改写）。 */
export async function getUserDramaLink(
  db: D1Database,
  userId: number,
  episodeId: number,
): Promise<UserDramaLink | null> {
  return db
    .prepare("SELECT * FROM user_drama_links WHERE user_id=? AND episode_id=?")
    .bind(userId, episodeId)
    .first<UserDramaLink>();
}

/** 同步该用户在某部剧上的全部平台短链目标（切换王牌链接后历史帖子短链同步生效）。 */
export async function syncUserDramaLinkTargets(
  db: D1Database,
  userId: number,
  episodeId: number,
  promoUrl: string,
  appUrl: string,
): Promise<void> {
  await db.batch([
    db
      .prepare("UPDATE links SET target_url=? WHERE user_id=? AND episode_id=? AND kind='episode'")
      .bind(promoUrl, userId, episodeId),
    db
      .prepare("UPDATE links SET target_url=? WHERE user_id=? AND episode_id=? AND kind='app'")
      .bind(appUrl, userId, episodeId),
  ]);
}

/** 维护「用户 × 剧」自己的王牌链接；原样保存，不改写链接。 */
export async function upsertUserDramaLink(
  db: D1Database,
  userId: number,
  episodeId: number,
  promoUrl: string,
  appUrl: string,
): Promise<void> {
  const now = nowTs();
  await db
    .prepare(
      "INSERT INTO user_drama_links(user_id,episode_id,promo_url,app_url,created_at,updated_at)" +
        " VALUES(?,?,?,?,?,?)" +
        " ON CONFLICT(user_id,episode_id) DO UPDATE SET promo_url=excluded.promo_url," +
        " app_url=excluded.app_url, updated_at=excluded.updated_at",
    )
    .bind(userId, episodeId, promoUrl.trim(), appUrl.trim(), now, now)
    .run();
  await syncUserDramaLinkTargets(db, userId, episodeId, promoUrl.trim(), appUrl.trim());
}

/** 按「账号 × 剧」确保短链存在，目标取该主页所属用户自己的王牌链接。 */
export async function ensureLink(
  db: D1Database,
  account: Account,
  episode: Episode,
  kind: "episode" | "app",
  origin: string,
  ownLink?: UserDramaLink | null,
): Promise<string> {
  const mapping = ownLink !== undefined ? ownLink : await getUserDramaLink(db, account.user_id, episode.id);
  const target = kind === "episode" ? (mapping?.promo_url || "").trim() : (mapping?.app_url || "").trim();
  const row = await db
    .prepare("SELECT code, target_url FROM links WHERE account_id=? AND episode_id=? AND kind=?")
    .bind(account.id, episode.id, kind)
    .first<{ code: string; target_url: string }>();
  if (row) {
    if (target && row.target_url !== target) {
      await db.prepare("UPDATE links SET target_url=? WHERE code=?").bind(target, row.code).run();
    }
    return `${origin}/l/${row.code}`;
  }
  if (!target) return "";

  const abbr = account.platform === "facebook" ? "fb" : account.platform === "instagram" ? "ig" : "ot";
  const code = `ak${abbr}${account.id}e${episode.id}${kind === "episode" ? "p" : "a"}`;
  await db
    .prepare(
      "INSERT OR IGNORE INTO links(user_id,code,target_url,kind,account_id,episode_id,created_at)" +
        " VALUES(?,?,?,?,?,?,?)",
    )
    .bind(account.user_id, code, target, kind, account.id, episode.id, nowTs())
    .run();
  return `${origin}/l/${code}`;
}

export interface Copy {
  caption: string;
  first_comment: string;
  link: string;
  cta: string;
}

export function makeCopy(
  platform: string,
  episode: Episode,
  account: Account,
  promo: string,
  appLink: string,
  part = 1,
  total = 1,
): Copy {
  const title = episode.title;
  const epLabel = `EP${String(part).padStart(2, "0")}`;
  const multi = total > 1;
  const epText = multi ? `Episode ${part} of ${total}` : "Episode 1";
  const official = episodeCopyTemplate(episode);
  // 官方文案模板里的占位符换成该主页的归因短链（最终跳转到该用户自己的王牌链接）
  const renderTemplate = (link: string, app: string, fallbackLink: string) => {
    if (!official) return "";
    let body = official;
    const hadPromo = body.includes(PROMO_LINK_TOKEN);
    const hadApp = body.includes(APP_LINK_TOKEN);
    body = body.split(PROMO_LINK_TOKEN).join(link || fallbackLink);
    body = body.split(APP_LINK_TOKEN).join(app || "");
    if (!hadPromo && link) body += `\n\n🔗${link}`;
    if (!hadApp && app && !body.includes(app)) body += `\n📲 Get the app: ${app}`;
    return multi ? `📺 ${epLabel}\n\n${body}` : body;
  };
  if (platform === "facebook" || platform === "facebook_profile") {
    let caption = renderTemplate(promo, appLink, promo) ||
      "She was never supposed to survive the night the Alpha King found her.\n\n" +
      `"${title}" - a werewolf romance about a fated bond that should not exist, ` +
      "and a family that will do anything to break it.\n\n" +
      `${epText} is out now. Watch free in the app.\n\n` +
      "#AlphaKing #WerewolfRomance #FatedMates #ShortDrama #StardustTV";
    // 客户端自动发布只发正文、不发首评，链接必须进正文，否则帖子没有任何可点击入口
    if (promo && !caption.includes(promo)) caption += `\n\n🔗 Full episodes: ${promo}`;
    if (appLink && !caption.includes(appLink)) caption += `\n📲 Get the app: ${appLink}`;
    const comment = [
      promo ? `Watch "${title}"${multi ? ` ${epLabel}` : ""}: ${promo}` : "",
      appLink ? `📲 Get the app: ${appLink}` : "",
    ]
      .filter(Boolean)
      .join("\n");
    return {
      caption,
      first_comment: comment,
      link: promo,
      cta: "link in post",
    };
  }
  if (platform === "instagram") {
    const stripped = official
      ? official
          .split(PROMO_LINK_TOKEN)
          .join("link in bio")
          .split(APP_LINK_TOKEN)
          .join("link in bio")
      : "";
    const caption = (multi && stripped ? `📺 ${epLabel}\n\n${stripped}` : stripped) ||
      "One glance from the Alpha King and her whole life changed.\n\n" +
        `"${title}" - secrets, power, and a bond neither of them can escape. ` +
        `New episodes daily${multi ? ` (${epText})` : ""}.\n\n` +
        "Start watching now - link in bio.\n\n" +
        "#AlphaKing #WerewolfRomance #FatedMates #ShortDrama #StardustTV";
    return {
      caption,
      first_comment: multi ? `${epLabel} · App: ${appLink}` : `App: ${appLink}`,
      link: appLink,
      cta: "link in bio",
    };
  }
  const caption = renderTemplate(promo, appLink, promo) ||
    `"${title}" - ${epText} is live. Werewolf romance, new episodes daily.\n\n${promo}`;
  return { caption, first_comment: "", link: promo, cta: "link in post" };
}

/** 给短链追加帖子追踪参数；点击时据此归因到具体帖子。 */
export function trackLink(link: string, postId: number): string {
  if (!link || postId <= 0) return link;
  return `${link}${link.includes("?") ? "&" : "?"}p=${postId}`;
}

interface PostTrackingInput {
  postId: number;
  userId: number;
  platform: string;
  episode: Episode;
  account: Account;
  promo: string;
  appLink: string;
  part: number;
  total: number;
}

/** 建帖拿到 ID 后重写文案：把正文/首评里的短链换成带 ?p=<post_id> 的地址。 */
async function applyPostTracking(db: D1Database, input: PostTrackingInput): Promise<void> {
  if (input.postId <= 0) return;
  const copy = makeCopy(
    input.platform,
    input.episode,
    input.account,
    trackLink(input.promo, input.postId),
    trackLink(input.appLink, input.postId),
    input.part,
    input.total,
  );
  await db
    .prepare("UPDATE posts SET caption=?,first_comment=?,link_url=? WHERE user_id=? AND id=?")
    .bind(copy.caption, copy.first_comment, copy.link, input.userId, input.postId)
    .run();
}

interface DraftFixRow {
  id: number;
  caption: string;
  first_comment: string | null;
  link_code: string;
  app_code: string | null;
}

/**
 * 历史草稿补齐：正文/首评短链补 ?p=<post_id>，并把 APP 下载入口加进正文。
 * 只处理未发布的帖子，幂等；用于升级前已排期、但文案还是旧格式的草稿。
 */
export async function backfillDraftCopy(
  db: D1Database,
  userId: number,
  origin: string,
): Promise<number> {
  const rows = await db
    .prepare(
      "SELECT p.id,p.caption,p.first_comment,l.code AS link_code,la.code AS app_code" +
        " FROM posts p" +
        " JOIN links l ON l.account_id=p.account_id AND l.episode_id=p.episode_id AND l.kind='episode'" +
        " LEFT JOIN links la ON la.account_id=p.account_id AND la.episode_id=p.episode_id AND la.kind='app'" +
        " WHERE p.user_id=? AND p.status='draft' AND instr(p.link_url,'?p=')=0",
    )
    .bind(userId)
    .all<DraftFixRow>();
  let fixed = 0;
  for (const row of rows.results) {
    const promo = `${origin}/l/${row.link_code}`;
    const app = row.app_code ? `${origin}/l/${row.app_code}` : "";
    const trackedPromo = trackLink(promo, row.id);
    const trackedApp = trackLink(app, row.id);
    let caption = row.caption.includes(promo)
      ? row.caption.split(promo).join(trackedPromo)
      : `${row.caption}\n\n🔗 Full episodes: ${trackedPromo}`;
    if (app && !caption.includes(app)) caption += `\n📲 Get the app: ${trackedApp}`;
    let comment = (row.first_comment ?? "").split(promo).join(trackedPromo);
    if (app && !comment.includes(app)) {
      comment = [comment, `📲 Get the app: ${trackedApp}`].filter(Boolean).join("\n");
    }
    await db
      .prepare("UPDATE posts SET caption=?,first_comment=?,link_url=? WHERE user_id=? AND id=?")
      .bind(caption, comment, trackedPromo, userId, row.id)
      .run();
    fixed += 1;
  }
  return fixed;
}

/** R2 里该剧的分集视频（ep01.mp4 / ep02.mp4 / ep03.mp4）；没有分集时退回登记的单个视频。 */
/** 共享素材目录按 asset_prefix 取；存量剧保留 u<上传者>/<剧ID>，新剧为 shared/<剧ID>。 */
export function assetFolder(episode: Episode, _userId?: number): string {
  return episodeAssetPrefix(episode);
}

export function assetKey(episode: Episode, _userId: number | undefined, name: string): string {
  return `assets/${assetFolder(episode)}/${name}`;
}

export async function episodeVideoFiles(
  bucket: R2Bucket,
  episode: Episode,
  _userId?: number,
): Promise<string[]> {
  const listNames = async (prefix: string): Promise<string[]> => {
    const names: string[] = [];
    let cursor: string | undefined;
    for (;;) {
      const listed = await bucket.list({ prefix, cursor });
      for (const obj of listed.objects) {
        const name = obj.key.slice(prefix.length);
        if (name && !name.includes("/") && /^ep\d+\.(mp4|mov|webm|m4v)$/i.test(name)) names.push(name);
      }
      if (!listed.truncated) break;
      cursor = listed.cursor;
    }
    return names;
  };

  let names = await listNames(`assets/${assetFolder(episode)}/`);
  // 兼容迁移前的公共目录 assets/<剧ID>/
  if (!names.length && episode.external_id) {
    names = await listNames(`assets/${String(episode.external_id)}/`);
  }
  names.sort(
    (a, b) => Number(/\d+/.exec(a)?.[0] ?? 0) - Number(/\d+/.exec(b)?.[0] ?? 0) || a.localeCompare(b),
  );
  if (names.length) return names;
  return episode.video_file ? [episode.video_file] : [];
}

export async function generatePost(
  db: D1Database,
  bucket: R2Bucket,
  plan: Plan,
  origin: string,
): Promise<number> {
  const existing = await db
    .prepare("SELECT COUNT(*) AS c FROM posts WHERE user_id=? AND plan_id=?")
    .bind(plan.user_id, plan.id)
    .first<{ c: number }>();
  if ((existing?.c ?? 0) > 0) return 0;

  const episode = await db
    .prepare("SELECT * FROM episodes WHERE id=? AND status='active'")
    .bind(plan.episode_id)
    .first<Episode>();
  const account = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(plan.user_id, plan.account_id)
    .first<Account>();
  if (!episode || !account) return 0;
  if (!String(episode.cover_file ?? "").trim()) return 0;
  if (!(await canUserPublishEpisode(db, plan.user_id, episode))) return 0;

  const promo = await ensureLink(db, account, episode, "episode", origin);
  // 共享库剧集必须已配置本人王牌推广链接，缺链接不生成任务，杜绝发出别人的链接
  if (!promo) return 0;
  const appLink = await ensureLink(db, account, episode, "app", origin);
  const videos = await episodeVideoFiles(bucket, episode);
  const parts = videos.length ? videos : [null];
  const total = parts.length;

  const insert = db.prepare(
    "INSERT INTO posts(user_id,plan_id,part,platform,account_id,episode_id,caption,first_comment,link_url," +
      "video_file,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
  );
  for (let i = 0; i < parts.length; i++) {
    const copy = makeCopy(plan.platform, episode, account, promo, appLink, i + 1, total);
    const res = await insert
      .bind(
        plan.user_id,
        plan.id,
        i + 1,
        plan.platform,
        account.id,
        episode.id,
        copy.caption,
        copy.first_comment,
        copy.link,
        parts[i],
        "draft",
        nowTs(),
      )
      .run();
    await applyPostTracking(db, {
      postId: Number(res.meta.last_row_id ?? 0),
      userId: plan.user_id,
      platform: plan.platform,
      episode,
      account,
      promo,
      appLink,
      part: i + 1,
      total,
    });
  }
  await db.prepare("UPDATE plans SET status='generated' WHERE user_id=? AND id=?").bind(plan.user_id, plan.id).run();
  return total;
}

export async function generateTodayPosts(
  db: D1Database,
  bucket: R2Bucket,
  origin: string,
  userId: number,
): Promise<number> {
  const plans = await db
    .prepare("SELECT * FROM plans WHERE user_id=? AND scheduled_at LIKE ? ORDER BY scheduled_at")
    .bind(userId, todayStr() + "%")
    .all<Plan>();
  let created = 0;
  for (const p of plans.results) {
    created += await generatePost(db, bucket, p, origin);
  }
  return created;
}

export interface PublishEnv {
  origin: string;
  META_PAGE_ID?: string;
  META_PAGE_ACCESS_TOKEN?: string;
  ASSETS?: R2Bucket;
}

const GRAPH = "https://graph.facebook.com/v21.0";

async function graphPost(url: string, params: Record<string, string>): Promise<{ id: string }> {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams(params),
  });
  let data: { id?: string; error?: { message?: string } } | null = null;
  try {
    data = (await res.json()) as { id?: string; error?: { message?: string } };
  } catch {
    // 非 JSON 响应
  }
  if (!res.ok || data?.error) {
    throw new Error(data?.error?.message || `Facebook API HTTP ${res.status}`);
  }
  return { id: data?.id ?? "" };
}

async function markPostFailed(
  db: D1Database,
  postId: number,
  userId: number,
  message: string,
): Promise<void> {
  await db
    .prepare("UPDATE posts SET status='failed', error=?, adapter='facebook' WHERE user_id=? AND id=?")
    .bind(message.slice(0, 500), userId, postId)
    .run();
}

/** 人工发布或浏览器自动化完成后，回写已发布状态。 */
export async function markPostPublished(
  db: D1Database,
  postId: number,
  userId: number,
  adapter = "manual",
  publishedAt = "",
): Promise<boolean> {
  const post = await db
    .prepare("SELECT * FROM posts WHERE user_id=? AND id=?")
    .bind(userId, postId)
    .first<Post>();
  if (!post || post.status === "published") return false;
  const at = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(publishedAt) ? publishedAt : nowTs();
  await db.batch([
    db
      .prepare(
        "UPDATE posts SET status='published', adapter=?, external_post_id='', error='', published_at=?" +
          " WHERE user_id=? AND id=?",
      )
      .bind(adapter, at, userId, postId),
    db.prepare("UPDATE plans SET status='published' WHERE user_id=? AND id=?").bind(userId, post.plan_id),
  ]);
  return true;
}

/** 批量回写一个计划的全部集数。 */
export async function markPlanPublished(
  db: D1Database,
  planId: number,
  userId: number,
  adapter = "manual",
): Promise<number> {
  const rows = await db
    .prepare("SELECT id FROM posts WHERE user_id=? AND plan_id=? AND status!='published' ORDER BY part")
    .bind(userId, planId)
    .all<{ id: number }>();
  let n = 0;
  for (const r of rows.results) {
    if (await markPostPublished(db, r.id, userId, adapter)) n += 1;
  }
  return n;
}

/**
 * 发布单条帖子。
 * Facebook：有视频时走 graph-video 的 /{page-id}/videos（file_url 由 Worker 公开直出），
 * 没有视频时退化为 /{page-id}/feed 带链接；首评单独发到 /{post-id}/comments。
 * Instagram 仍走 mock，接入需另配 IG 商业账号与容器发布流程。
 */
export async function publishPost(
  db: D1Database,
  postId: number,
  env: PublishEnv,
  userId: number,
): Promise<boolean> {
  const post = await db
    .prepare("SELECT * FROM posts WHERE user_id=? AND id=?")
    .bind(userId, postId)
    .first<Post>();
  if (!post || post.status === "published") return false;

  // 已下线的剧、缺少封面的剧不再发布（含手动发布）
  const episodeStatus = await db
    .prepare("SELECT status, COALESCE(cover_file,'') AS cover_file FROM episodes WHERE id=?")
    .bind(post.episode_id)
    .first<{ status: string; cover_file: string }>();
  if (episodeStatus?.status === "offline") return false;
  if (!String(episodeStatus?.cover_file ?? "").trim()) {
    await markPostFailed(db, postId, userId, "该剧缺少封面素材，已禁止发布");
    return false;
  }
  if (!(await canUserPublishEpisodeId(db, userId, post.episode_id))) {
    await markPostFailed(db, postId, userId, "当前账号已设置为仅发布自己上传的剧集，已拦截该共享剧任务");
    return false;
  }

  // 个人主页没有发帖 API，只能人工或浏览器自动化，这里直接按人工发布处理
  if (post.platform === "facebook_profile") {
    return markPostPublished(db, postId, userId, "manual");
  }

  if (post.platform !== "facebook") {
    const externalId = `mock_${post.platform}_${randomHex(3)}`;
    await db.batch([
      db
        .prepare(
          "UPDATE posts SET status='published', adapter='mock', external_post_id=?, error='', published_at=?" +
            " WHERE user_id=? AND id=?",
        )
        .bind(externalId, nowTs(), userId, postId),
      db.prepare("UPDATE plans SET status='published' WHERE user_id=? AND id=?").bind(userId, post.plan_id),
    ]);
    return true;
  }

  const account = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(userId, post.account_id)
    .first<Account>();
  const episode = await db
    .prepare("SELECT * FROM episodes WHERE id=?")
    .bind(post.episode_id)
    .first<Episode>();
  const pageId = (account?.external_id || env.META_PAGE_ID || "").trim();
  const token = (account?.access_token || env.META_PAGE_ACCESS_TOKEN || "").trim();
  if (!pageId || !token) {
    await markPostFailed(
      db,
      postId,
      userId,
      "未配置 Facebook 主页 ID 或 Page Access Token（到「主页账号」填写发布授权）",
    );
    return false;
  }

  try {
    let videoUrl = "";
    if (post.video_file && episode) {
      let key = assetKey(episode, userId, post.video_file);
      if (env.ASSETS && !(await env.ASSETS.head(key))) {
        const legacy = `assets/${String(episode.external_id || episode.id)}/${post.video_file}`;
        if (await env.ASSETS.head(legacy)) key = legacy;
      }
      videoUrl = `${env.origin}/${key}`;
    }
    let externalId: string;
    if (videoUrl) {
      const video = await graphPost(`https://graph-video.facebook.com/v21.0/${pageId}/videos`, {
        file_url: videoUrl,
        description: post.caption,
        access_token: token,
      });
      externalId = video.id;
      if (post.first_comment) {
        try {
          await graphPost(`${GRAPH}/${externalId}/comments`, {
            message: post.first_comment,
            access_token: token,
          });
        } catch {
          // 首评失败不影响主帖
        }
      }
    } else {
      const feed = await graphPost(`${GRAPH}/${pageId}/feed`, {
        message: post.caption,
        link: post.link_url,
        access_token: token,
      });
      externalId = feed.id;
    }
    await db.batch([
      db
        .prepare(
          "UPDATE posts SET status='published', adapter='facebook', external_post_id=?, error='', published_at=?" +
            " WHERE user_id=? AND id=?",
        )
        .bind(externalId, nowTs(), userId, postId),
      db.prepare("UPDATE plans SET status='published' WHERE user_id=? AND id=?").bind(userId, post.plan_id),
    ]);
    return true;
  } catch (err) {
    await markPostFailed(db, postId, userId, err instanceof Error ? err.message : String(err));
    return false;
  }
}

/** 一次发布该计划下所有未发布的分集帖子（Facebook 单条只能挂 1 个视频，所以逐集发帖）。 */
export async function publishPlan(
  db: D1Database,
  planId: number,
  env: PublishEnv,
  userId: number,
): Promise<number> {
  const rows = await db
    .prepare("SELECT id FROM posts WHERE user_id=? AND plan_id=? AND status!='published' ORDER BY part")
    .bind(userId, planId)
    .all<{ id: number }>();
  let n = 0;
  for (const r of rows.results) {
    if (await publishPost(db, r.id, env, userId)) n += 1;
  }
  return n;
}

export async function computeStats(db: D1Database, userId: number): Promise<Stats> {
  const d = todayStr();
  const nextDay = new Date(Date.parse(`${d}T00:00:00Z`) + 86400_000).toISOString().slice(0, 10);
  const one = async (sql: string, ...args: unknown[]) =>
    (await db.prepare(sql).bind(...args).first<{ c: number }>())?.c ?? 0;

  const totalClicks = await one("SELECT COUNT(*) AS c FROM clicks WHERE user_id=?", userId);
  const todayClicks = await one(
    "SELECT COUNT(*) AS c FROM clicks WHERE user_id=? AND ts>=? AND ts<?",
    userId,
    d,
    nextDay,
  );
  const publishedTotal = await one(
    "SELECT COUNT(*) AS c FROM posts WHERE user_id=? AND status='published'",
    userId,
  );
  const publishedToday = await one(
    "SELECT COUNT(*) AS c FROM posts WHERE user_id=? AND status='published'" +
      " AND published_at>=? AND published_at<?",
    userId,
    d,
    nextDay,
  );

  const byPlatform = await db
    .prepare(
      "SELECT a.platform AS platform, COUNT(*) AS c FROM clicks k" +
        " JOIN links l ON k.link_id=l.id LEFT JOIN accounts a ON l.account_id=a.id" +
        " WHERE k.user_id=? GROUP BY a.platform",
    )
    .bind(userId)
    .all<{ platform: string | null; c: number }>();

  // 账号/剧集统计改为先分组聚合再 LEFT JOIN，避免逐账号、逐剧重复扫描 links/clicks/posts
  const accountRows = await db
    .prepare(
      "SELECT a.id, a.platform, a.name," +
        " COALESCE(lc.c,0) AS clicks, COALESCE(pc.c,0) AS published" +
        " FROM accounts a" +
        " LEFT JOIN (SELECT l.account_id AS aid, COUNT(*) AS c FROM clicks k" +
        "   JOIN links l ON l.id=k.link_id WHERE k.user_id=? GROUP BY l.account_id) lc ON lc.aid=a.id" +
        " LEFT JOIN (SELECT account_id AS aid, COUNT(*) AS c FROM posts" +
        "   WHERE user_id=? AND status='published' GROUP BY account_id) pc ON pc.aid=a.id" +
        " WHERE a.user_id=? AND a.platform IN ('facebook','facebook_profile')" +
        " ORDER BY clicks DESC, a.id",
    )
    .bind(userId, userId, userId)
    .all<{ id: number; platform: string; name: string; clicks: number; published: number }>();

  // 共享剧集：按剧汇总全平台点击与已发布量，沉淀全平台选剧经验
  const episodeRows = await db
    .prepare(
      "SELECT e.id, e.title," +
        " (SELECT COUNT(*) FROM clicks k JOIN links l ON l.id=k.link_id WHERE l.episode_id=e.id) AS clicks," +
        " (SELECT COUNT(*) FROM posts p WHERE p.episode_id=e.id AND p.status='published') AS published" +
        " FROM episodes e WHERE e.status<>'recycled' ORDER BY e.id",
    )
    .all<{ id: number; title: string; clicks: number; published: number }>();

  const postClicks = await one(
    "SELECT COUNT(*) AS c FROM clicks WHERE user_id=? AND post_id>0",
    userId,
  );
  const appClicks = await one(
    "SELECT COUNT(*) AS c FROM clicks WHERE user_id=? AND link_id IN" +
      " (SELECT id FROM links WHERE user_id=? AND kind='app')",
    userId,
    userId,
  );
  const postRows = await db
    .prepare(
      "WITH ca AS (SELECT post_id, COUNT(*) AS c FROM clicks" +
        "   WHERE user_id=? AND post_id>0 GROUP BY post_id)," +
        // 仅展示 v5 口径：旧 fb-scrape / v2 / v4 曾混入背景 Reel 卡片与错误播放量，只保留作历史备份
        " ma AS (SELECT post_id, MAX(id) AS mid FROM post_metrics WHERE user_id=? AND source='fb-reel-v5' GROUP BY post_id)" +
        " SELECT p.id, e.title, p.part, a.name AS account_name, p.published_at, pl.scheduled_at, p.post_url," +
        " COALESCE(ca.c,0) AS clicks, m.views, m.likes, m.comments, m.shares" +
        " FROM posts p" +
        " JOIN episodes e ON e.id=p.episode_id JOIN accounts a ON a.id=p.account_id" +
        " LEFT JOIN plans pl ON pl.id=p.plan_id" +
        " LEFT JOIN ca ON ca.post_id=p.id" +
        " LEFT JOIN ma ON ma.post_id=p.id" +
        " LEFT JOIN post_metrics m ON m.id=ma.mid" +
        " WHERE p.user_id=? AND (COALESCE(ca.c,0)>0 OR ma.post_id IS NOT NULL)" +
        " ORDER BY clicks DESC, p.id DESC LIMIT 12",
    )
    .bind(userId, userId, userId)
    .all<{
      id: number;
      title: string;
      part: number;
      account_name: string;
      published_at: string | null;
      scheduled_at: string | null;
      post_url: string | null;
      clicks: number;
      views: number | null;
      likes: number | null;
      comments: number | null;
      shares: number | null;
    }>();

  return {
    total_clicks: totalClicks,
    today_clicks: todayClicks,
    published_total: publishedTotal,
    published_today: publishedToday,
    post_clicks: postClicks,
    app_clicks: appClicks,
    by_platform: Object.fromEntries(byPlatform.results.map((r) => [r.platform ?? "unknown", r.c])),
    by_account: accountRows.results,
    by_episode: episodeRows.results,
    by_post: postRows.results.map((r) => ({
      id: r.id,
      title: r.title,
      part: r.part,
      account_name: r.account_name,
      published_at: r.published_at,
      scheduled_at: r.scheduled_at,
      post_url: r.post_url,
      clicks: r.clicks,
      views: r.views,
      likes: r.likes,
      comments: r.comments,
      shares: r.shares,
    })),
  };
}

// ---------------------------------------------------------------- 账号运营计划
export interface AccountPlan {
  id: number;
  user_id: number;
  account_id: number;
  status: string;
  start_date: string;
  stages: string;
  daily_slots: string;
  timezone: string;
  template_id: number;
  cursor_index: number;
  last_generated: string;
  note: string;
  created_at: string;
  updated_at: string;
}

export interface PlanTemplate {
  id: number;
  user_id: number;
  name: string;
  stages: string;
  daily_slots: string;
  drama_scope: string;
  drama_ids: string;
  created_at: string;
  updated_at: string;
}

export const DEFAULT_PLAN_STAGES = "3:1,6:2,12:3,0:9";
export const DEFAULT_PLAN_SLOTS = "10:00,20:00";

/** 解析「3:1,7:2,14:3,0:2」：第 1–3 天每天 1 条，4–7 天 2 条……0 表示之后长期。 */
export function parsePlanStages(text: string): Array<{ until: number; daily: number }> {
  const rows: Array<{ until: number; daily: number }> = [];
  for (const part of (text || "").split(/[,，;；\s]+/)) {
    const m = /^(\d+):(\d+)$/.exec(part);
    if (!m) continue;
    rows.push({ until: Number(m[1]), daily: Number(m[2]) });
  }
  rows.sort((a, b) => (a.until === 0 ? 1 : b.until === 0 ? -1 : a.until - b.until));
  return rows;
}

/** 计划第 N 天（从 1 开始）对应的每日条数。 */
export function stageDaily(stagesText: string, dayNo: number): number {
  const stages = parsePlanStages(stagesText);
  if (!stages.length) return 0;
  for (const s of stages) {
    if (s.until === 0 || dayNo <= s.until) return Math.max(0, s.daily);
  }
  return Math.max(0, stages[stages.length - 1].daily);
}

export function planDayNo(startDate: string, date: string): number {
  const a = Date.parse(`${startDate}T00:00:00Z`);
  const b = Date.parse(`${date}T00:00:00Z`);
  if (!Number.isFinite(a) || !Number.isFinite(b)) return 1;
  return Math.max(1, Math.floor((b - a) / 86400_000) + 1);
}

/** 指定日期该账号可发上限：策略上限、养号期限额与主页年龄阶梯三者取最小。 */
export function accountDailyLimitOn(
  policy: PublishPolicy,
  accountCreatedAt: string,
  date: string,
): number {
  const created = (accountCreatedAt || "").slice(0, 10);
  if (!created) return policy.daily_limit;
  const policyCap = planDayNo(created, date) <= policy.new_account_days
    ? Math.min(policy.daily_limit, policy.new_account_daily)
    : policy.daily_limit;
  return Math.min(policyCap, accountAgeDailyLimitOn(created, date));
}

export interface BusySlot {
  accountId: number;
  machine: string;
  sourceId: number;
  /** 绝对时间分钟数（epoch 毫秒 / 60000） */
  minute: number;
}

/** 同一机器或同一来源个人号下，两主页之间的最小错峰间隔：30–60 分钟（按日期/账号对稳定随机）。 */
export function staggerGapBetweenAccounts(a: number, b: number, date: string): number {
  const lo = Math.min(a, b);
  const hi = Math.max(a, b);
  return 30 + (stableOrderScore(`${date}|${lo}|${hi}`) % 31);
}

function clockMinuteValue(hhmm: string): number {
  const m = /^(\d{1,2}):(\d{2})$/.exec((hhmm || "").trim());
  return m ? Number(m[1]) * 60 + Number(m[2]) : -1;
}

function marketMinuteAbs(date: string, minute: number, tz: string): number {
  const hh = String(Math.floor(minute / 60) % 24).padStart(2, "0");
  const mm = String(minute % 60).padStart(2, "0");
  const ms = parseBeijingTsMs(marketSlotToBeijing(date, `${hh}:${mm}`, tz));
  return Number.isFinite(ms) ? Math.floor(ms / 60000) : NaN;
}

/** 读取用户现有待发布计划占用的时段（供同机/同源错峰避让）。 */
export async function loadBusySlots(db: D1Database, userId: number): Promise<BusySlot[]> {
  const from = new Date(Date.now() + 8 * 3600_000 - 60 * 60_000)
    .toISOString()
    .slice(0, 19)
    .replace("T", " ");
  const to = new Date(Date.now() + 8 * 3600_000 + 4 * 86400_000)
    .toISOString()
    .slice(0, 19)
    .replace("T", " ");
  const rows = await db
    .prepare(
      "SELECT p.account_id, pl.scheduled_at, a.machine, COALESCE(a.source_account_id,0) AS source_account_id" +
        " FROM posts p JOIN plans pl ON pl.id=p.plan_id JOIN accounts a ON a.id=p.account_id" +
        " WHERE p.user_id=? AND a.platform='facebook' AND p.status IN ('draft','processing')" +
        " AND pl.scheduled_at>=? AND pl.scheduled_at<=?",
    )
    .bind(userId, from, to)
    .all<{
      account_id: number;
      scheduled_at: string;
      machine: string | null;
      source_account_id: number;
    }>();
  const out: BusySlot[] = [];
  for (const row of rows.results) {
    const minute = Math.floor(parseBeijingTsMs(row.scheduled_at) / 60000);
    if (!Number.isFinite(minute)) continue;
    out.push({
      accountId: Number(row.account_id),
      machine: (row.machine || "").trim(),
      sourceId: Number(row.source_account_id || 0),
      minute,
    });
  }
  return out;
}

/**
 * 同机/同源错峰选时：
 * 1) 在基础时段上叠加 0–15 分钟稳定随机偏移，避免所有主页整点同时发；
 * 2) 若与同机器或同来源个人号下其他主页的计划间隔小于 30–60 分钟，就近换到首个空档；
 * 3) 选中的时间写入 busy，同轮后续主页继续避让。
 */
export function staggerSlotsForAccount(opts: {
  windows: string;
  slots: string[];
  date: string;
  tz: string;
  accountId: number;
  machine: string;
  sourceId: number;
  minSingleGap: number;
  notBeforeMinute: number;
  busy: BusySlot[];
}): string[] {
  const { windows, slots, date, tz, accountId, minSingleGap, notBeforeMinute, busy } = opts;
  const machine = (opts.machine || "").trim();
  const sourceId = Number(opts.sourceId || 0);
  let segs = windowSegments(windows);
  if (!segs.length) segs = [{ start: 0, end: 1440 }];
  if (notBeforeMinute > 0) {
    segs = segs
      .map((s) => ({ start: Math.max(s.start, notBeforeMinute), end: s.end }))
      .filter((s) => s.end - s.start >= 5);
  }
  if (!segs.length) return slots;
  const grid: number[] = [];
  for (const seg of segs) {
    const start = Math.ceil(seg.start / 5) * 5;
    const end = Math.min(1439, seg.end - 1);
    for (let m = start; m <= end; m += 5) grid.push(m);
  }
  if (!grid.length) grid.push(Math.max(0, Math.min(1439, segs[0].start)));
  const conflict = (absMinute: number): boolean => {
    if (!Number.isFinite(absMinute)) return false;
    for (const e of busy) {
      const dist = Math.abs(absMinute - e.minute);
      if (e.accountId === accountId) {
        if (dist < minSingleGap) return true;
      } else if ((machine && e.machine === machine) || (sourceId > 0 && e.sourceId === sourceId)) {
        if (dist < staggerGapBetweenAccounts(accountId, e.accountId, date)) return true;
      }
    }
    return false;
  };
  const chosen: string[] = [];
  for (let i = 0; i < slots.length; i++) {
    const base = clockMinuteValue(slots[i]);
    let picked = -1;
    if (base >= 0) {
      const jitter = stableOrderScore(`${date}|${accountId}|${i}|${slots[i]}`) % 16;
      const desired = base + jitter;
      const order = grid
        .map((m) => ({ m, d: Math.abs(m - desired) + (m < desired ? 0.1 : 0) }))
        .sort((a, b) => a.d - b.d);
      for (const item of order) {
        const abs = marketMinuteAbs(date, item.m, tz);
        if (!conflict(abs)) {
          picked = item.m;
          break;
        }
      }
    }
    if (picked < 0) picked = base >= 0 ? base : grid[0];
    const abs = marketMinuteAbs(date, picked, tz);
    if (Number.isFinite(abs)) busy.push({ accountId, machine, sourceId, minute: abs });
    chosen.push(fmtMinuteClock(picked));
  }
  return chosen;
}

/** 读取用户的计划模板；没有时创建「默认计划（全部剧集）」。 */
export async function ensurePlanTemplates(db: D1Database, userId: number): Promise<PlanTemplate[]> {
  let rows = await db
    .prepare("SELECT * FROM plan_templates WHERE user_id=? ORDER BY id")
    .bind(userId)
    .all<PlanTemplate>();
  if (!rows.results.length) {
    await db
      .prepare(
        "INSERT INTO plan_templates(user_id,name,stages,daily_slots,drama_scope,drama_ids,created_at,updated_at)" +
          " VALUES(?,?,?,?,'all','[]',?,?)",
      )
      .bind(userId, "默认计划（全部剧集）", DEFAULT_PLAN_STAGES, DEFAULT_PLAN_SLOTS, nowTs(), nowTs())
      .run();
    rows = await db
      .prepare("SELECT * FROM plan_templates WHERE user_id=? ORDER BY id")
      .bind(userId)
      .all<PlanTemplate>();
  }
  return rows.results;
}

/** 为还没有运营计划的活动账号补建默认计划（幂等）。 */
export async function ensureAccountPlans(db: D1Database, userId: number): Promise<void> {
  const templates = await ensurePlanTemplates(db, userId);
  const defaultTemplate = templates[0]?.id ?? 0;
  const accounts = await db
    .prepare(
      "SELECT id, created_at FROM accounts WHERE user_id=? AND status='active'" +
        " AND platform='facebook'",
    )
    .bind(userId)
    .all<{ id: number; created_at: string }>();
  if (!accounts.results.length) return;
  const have = new Set(
    (
      await db
        .prepare("SELECT account_id FROM account_plans WHERE user_id=?")
        .bind(userId)
        .all<{ account_id: number }>()
    ).results.map((r) => r.account_id),
  );
  const insert = db.prepare(
    "INSERT OR IGNORE INTO account_plans(user_id,account_id,status,start_date,stages,daily_slots," +
      "timezone,template_id,cursor_index,last_generated,note,created_at,updated_at)" +
      " VALUES(?,?,'active',?,?,?,'Asia/Shanghai',?,0,'','',?,?)",
  );
  for (const account of accounts.results) {
    if (have.has(account.id)) continue;
    const start = (account.created_at || todayStr()).slice(0, 10);
    await insert
      .bind(
        userId,
        account.id,
        start,
        DEFAULT_PLAN_STAGES,
        DEFAULT_PLAN_SLOTS,
        defaultTemplate,
        nowTs(),
        nowTs(),
      )
      .run();
  }
}

/** 解析发布窗口 → 模板时区下的墙钟分钟区间（跨午夜自动拆成两段）。 */
function windowSegments(windows: string): Array<{ start: number; end: number }> {
  const segs: Array<{ start: number; end: number }> = [];
  for (const part of (windows || "").split(/[,，;；\s]+/).filter(Boolean)) {
    const m = /^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$/.exec(part);
    if (!m) continue;
    const start = Number(m[1]) * 60 + Number(m[2]);
    let end = Number(m[3]) * 60 + Number(m[4]);
    if (end === 0) end = 1440;
    if (start === end) continue;
    if (start < end) segs.push({ start, end });
    else {
      segs.push({ start, end: 1440 });
      segs.push({ start: 0, end });
    }
  }
  segs.sort((a, b) => a.start - b.start);
  return segs;
}

/**
 * 按当日条数动态生成发布时段（模板时区的 HH:MM）：
 * 条数按各发布窗口长度比例分配，窗口内均匀分布并取整到 5 分钟，
 * 相邻间隔不小于 minGap；窗口容量不足时按容量截断。
 */
export function dynamicPlanSlots(windows: string, count: number, minGap = 10): string[] {
  if (count <= 0) return [];
  let segs = windowSegments(windows);
  if (!segs.length) segs = [{ start: 8 * 60, end: 23 * 60 }];
  const gap = Math.max(5, Math.floor(minGap) || 10);
  // 取整到 5 分钟后仍要保留间隔余量，窗口容量按 gap+5 估算
  const caps = segs.map((s) => {
    const len = s.end - s.start;
    if (len < 5) return 0;
    return Math.max(1, Math.floor(len / (gap + 5)));
  });
  const total = caps.reduce((a, b) => a + b, 0);
  if (total <= 0) return [];
  const target = Math.min(count, total);
  const ks = segs.map(() => 0);
  for (let left = target; left > 0; left--) {
    let best = -1;
    let bestScore = Infinity;
    for (let i = 0; i < segs.length; i++) {
      if (ks[i] >= caps[i]) continue;
      const score = (ks[i] + 1) / Math.max(1, segs[i].end - segs[i].start);
      if (score < bestScore) {
        bestScore = score;
        best = i;
      }
    }
    if (best < 0) break;
    ks[best] += 1;
  }
  const minutes: number[] = [];
  segs.forEach((s, i) => {
    const k = ks[i];
    if (!k) return;
    const len = s.end - s.start;
    for (let j = 0; j < k; j++) {
      const pos = s.start + (len * (2 * j + 1)) / (2 * k);
      const snapped = Math.min(1435, Math.max(0, Math.round(pos / 5) * 5));
      minutes.push(snapped);
    }
  });
  minutes.sort((a, b) => a - b);
  const picked: number[] = [];
  for (const m of minutes) {
    if (picked.length && m - picked[picked.length - 1] < gap) continue;
    picked.push(m);
  }
  return picked.map((m) => {
    const h = Math.floor(m / 60) % 24;
    const mm = m % 60;
    return `${String(h).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
  });
}

const fmtMinuteClock = (m: number): string => {
  const total = Math.max(0, Math.min(1440, Math.round(m)));
  const h = Math.floor(total / 60);
  const mm = total % 60;
  return `${String(h).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
};

/** 按窗口长度比例把 count 条均匀铺开（极端容量不足时允许同分钟）。 */
function evenWindowSlots(windows: string, count: number): string[] {
  let segs = windowSegments(windows);
  if (!segs.length) segs = [{ start: 8 * 60, end: 23 * 60 }];
  const lens = segs.map((s) => Math.max(0, s.end - s.start));
  const total = lens.reduce((a, b) => a + b, 0);
  if (total <= 0 || count <= 0) return [];
  const raw = lens.map((len) => (len * count) / total);
  const ks = raw.map((v) => Math.floor(v));
  let left = count - ks.reduce((a, b) => a + b, 0);
  const order = raw
    .map((v, i) => ({ i, frac: v - Math.floor(v) }))
    .sort((a, b) => b.frac - a.frac);
  for (let j = 0; left > 0; j++, left--) ks[order[j % order.length].i] += 1;
  const minutes: number[] = [];
  segs.forEach((s, i) => {
    const k = ks[i];
    if (!k) return;
    const len = s.end - s.start;
    for (let j = 0; j < k; j++) {
      minutes.push(Math.min(1439, Math.max(0, Math.round(s.start + (len * (j + 0.5)) / k))));
    }
  });
  minutes.sort((a, b) => a - b);
  return minutes.map(fmtMinuteClock);
}

/**
 * 重排队列用：在发布窗口内为 count 条待发计划生成时间（HH:MM）。
 * notBeforeMinute 用于「当天」场景，只使用当前时刻之后的剩余窗口；
 * 容量不足时逐级放宽最小间隔，极端情况均匀铺开，保证条数不丢。
 */
export function planSlotsForCount(
  windows: string,
  count: number,
  minGap = 10,
  notBeforeMinute = 0,
): string[] {
  if (count <= 0) return [];
  let segs = windowSegments(windows);
  if (!segs.length) segs = [{ start: 8 * 60, end: 23 * 60 }];
  if (notBeforeMinute > 0) {
    segs = segs
      .map((s) => ({ start: Math.max(s.start, notBeforeMinute), end: s.end }))
      .filter((s) => s.end - s.start >= 5);
  }
  const usable = segs.map((s) => `${fmtMinuteClock(s.start)}-${fmtMinuteClock(s.end)}`).join(",");
  if (!usable) return [];
  for (const gap of [minGap, Math.max(1, Math.floor(minGap / 2)), 1]) {
    const slots = dynamicPlanSlots(usable, count, gap);
    if (slots.length >= count) return slots.slice(0, count);
  }
  return evenWindowSlots(usable, count);
}

/** 影响自动排期的时间/数量策略签名；签名变化即视为需要重排。 */
export function policyScheduleSignature(policy: PublishPolicy): string {
  return JSON.stringify([
    policy.windows,
    policy.daily_limit,
    policy.interval_min,
    policy.new_account_days,
    policy.new_account_daily,
    "age-ladder-v1",
    "stagger-30-60-v1",
    "cover-required-v1",
  ]);
}

const clockMinuteOf = (hhmm: string): number => {
  const m = /^(\d{1,2}):(\d{2})$/.exec((hhmm || "").trim());
  return m ? Number(m[1]) * 60 + Number(m[2]) : -1;
};

/** 判断市场墙钟时间是否落在发布策略窗口内。 */
export function clockInPolicyWindows(windows: string, minute: number): boolean {
  const segs = windowSegments(windows);
  if (!segs.length) return true;
  return segs.some((s) => minute >= s.start && minute < s.end);
}

/** 未来待发布计划（未发布/发布中/重复）的查询，供重排与策略差异检查复用。 */
async function futurePendingPlans(db: D1Database, userId: number, now: string) {
  return db
    .prepare(
      "SELECT pl.id, pl.account_id, pl.scheduled_at," +
        " COALESCE(t.timezone, ap.timezone, 'Asia/Shanghai') AS tz," +
        " COALESCE(a.machine,'') AS machine, COALESCE(a.source_account_id,0) AS source_account_id" +
        " FROM plans pl" +
        " JOIN accounts a ON a.id=pl.account_id AND a.user_id=pl.user_id" +
        " LEFT JOIN account_plans ap ON ap.account_id=pl.account_id AND ap.user_id=pl.user_id" +
        " LEFT JOIN plan_templates t ON t.id=ap.template_id" +
        " WHERE pl.user_id=? AND pl.status<>'published'" +
        " AND datetime(pl.scheduled_at)>datetime(?)" +
        " AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.user_id=pl.user_id AND p.plan_id=pl.id" +
        "   AND p.status IN ('published','processing','duplicate'))" +
        " ORDER BY pl.scheduled_at, pl.id",
    )
    .bind(userId, now)
    .all<{
      id: number;
      account_id: number;
      scheduled_at: string;
      tz: string;
      machine: string;
      source_account_id: number;
    }>();
}

/** 按当前策略重排未来未发布计划的发布时间（保持账号、日期和条数不变），并做同机/同源错峰。 */
export async function reschedulePendingPlans(
  db: D1Database,
  userId: number,
  policy: PublishPolicy,
): Promise<{ total: number; moved: number }> {
  const now = nowTs();
  const gap = Math.max(1, Number(policy.interval_min) || 10);
  const rows = await futurePendingPlans(db, userId, now);
  if (!rows.results.length) return { total: 0, moved: 0 };
  interface RescheduleAccount {
    machine: string;
    sourceId: number;
    items: Array<{ id: number; scheduled_at: string }>;
  }
  interface RescheduleDay {
    tz: string;
    date: string;
    accounts: Map<number, RescheduleAccount>;
  }
  const days = new Map<string, RescheduleDay>();
  for (const row of rows.results) {
    const tz = row.tz || "Asia/Shanghai";
    const date = beijingToMarketDate(row.scheduled_at, tz);
    const key = `${tz}|${date}`;
    let day = days.get(key);
    if (!day) {
      day = { tz, date, accounts: new Map() };
      days.set(key, day);
    }
    const accountId = Number(row.account_id);
    let acc = day.accounts.get(accountId);
    if (!acc) {
      acc = {
        machine: (row.machine || "").trim(),
        sourceId: Number(row.source_account_id || 0),
        items: [],
      };
      day.accounts.set(accountId, acc);
    }
    acc.items.push({ id: row.id, scheduled_at: row.scheduled_at });
  }
  let moved = 0;
  for (const day of days.values()) {
    const marketToday = tzDateStr(day.tz, 0);
    if (day.date < marketToday) continue;
    let notBefore = 0;
    if (day.date === marketToday) {
      const nowMinute = tzNowMinute(day.tz);
      if (nowMinute < 0) continue;
      // 当天只使用当前时刻之后的窗口，并留 5 分钟余量
      notBefore = Math.ceil((nowMinute + 5) / 5) * 5;
    }
    const busy: BusySlot[] = [];
    const accountIds = [...day.accounts.keys()].sort((a, b) => a - b);
    for (const accountId of accountIds) {
      const acc = day.accounts.get(accountId)!;
      const baseSlots = planSlotsForCount(policy.windows, acc.items.length, gap, notBefore);
      if (!baseSlots.length) {
        for (const item of acc.items) {
          const m = Math.floor(parseBeijingTsMs(item.scheduled_at) / 60000);
          if (Number.isFinite(m)) {
            busy.push({ accountId, machine: acc.machine, sourceId: acc.sourceId, minute: m });
          }
        }
        continue;
      }
      const slots = staggerSlotsForAccount({
        windows: policy.windows,
        slots: baseSlots,
        date: day.date,
        tz: day.tz,
        accountId,
        machine: acc.machine,
        sourceId: acc.sourceId,
        minSingleGap: gap,
        notBeforeMinute: notBefore,
        busy,
      });
      for (let i = 0; i < acc.items.length && i < slots.length; i++) {
        const item = acc.items[i];
        const when = marketSlotToBeijing(day.date, slots[i], day.tz);
        if (!when) continue;
        if ((item.scheduled_at || "").slice(0, 16) === when.slice(0, 16)) continue;
        await db
          .prepare("UPDATE plans SET scheduled_at=? WHERE user_id=? AND id=?")
          .bind(when, userId, item.id)
          .run();
        moved += 1;
      }
    }
  }
  return { total: rows.results.length, moved };
}

/** 检查未来待发布计划是否已偏离当前策略（时间在窗口外、同账号间隔不足或同机/同源未错峰）。 */
async function pendingPlansDifferFromPolicy(
  db: D1Database,
  userId: number,
  policy: PublishPolicy,
): Promise<boolean> {
  const rows = await futurePendingPlans(db, userId, nowTs());
  if (!rows.results.length) return false;
  const gap = Math.max(1, Number(policy.interval_min) || 10);
  const byGroup = new Map<string, number[]>();
  const staggerRows: Array<{
    accountId: number;
    machine: string;
    sourceId: number;
    minute: number;
    date: string;
  }> = [];
  for (const row of rows.results) {
    const tz = row.tz || "Asia/Shanghai";
    const date = beijingToMarketDate(row.scheduled_at, tz);
    const text = beijingToMarketText(row.scheduled_at, tz);
    const minute = clockMinuteOf(text.slice(6));
    if (minute < 0 || !clockInPolicyWindows(policy.windows, minute)) return true;
    const key = `${row.account_id}|${tz}|${date}`;
    let list = byGroup.get(key);
    if (!list) {
      list = [];
      byGroup.set(key, list);
    }
    list.push(minute);
    staggerRows.push({
      accountId: Number(row.account_id),
      machine: (row.machine || "").trim(),
      sourceId: Number(row.source_account_id || 0),
      minute: Math.floor(parseBeijingTsMs(row.scheduled_at) / 60000),
      date,
    });
  }
  for (const list of byGroup.values()) {
    list.sort((a, b) => a - b);
    for (let i = 1; i < list.length; i++) {
      if (list[i] - list[i - 1] < gap) return true;
    }
  }
  for (let i = 0; i < staggerRows.length; i++) {
    for (let j = i + 1; j < staggerRows.length; j++) {
      const a = staggerRows[i];
      const b = staggerRows[j];
      if (a.accountId === b.accountId) continue;
      const sameMachine = Boolean(a.machine) && a.machine === b.machine;
      const sameSource = a.sourceId > 0 && a.sourceId === b.sourceId;
      if (!sameMachine && !sameSource) continue;
      if (!Number.isFinite(a.minute) || !Number.isFinite(b.minute)) continue;
      const need = staggerGapBetweenAccounts(a.accountId, b.accountId, a.date);
      if (Math.abs(a.minute - b.minute) < need) return true;
    }
  }
  return false;
}

/**
 * 清理超出当前日限额的账号自动排期草稿（仅 source='account_plan' 且未发布）：
 * 按账号/市场日上限（阶段 × 策略 × 主页年龄阶梯）保留最早的 N 条，多余草稿删除，
 * 避免旧计划超发或未完成计划跨天堆积。
 */
export async function trimExcessAutoPlans(
  db: D1Database,
  userId: number,
  policy: PublishPolicy,
): Promise<number> {
  const plans = await db
    .prepare(
      "SELECT ap.account_id, ap.start_date, ap.stages AS plan_stages," +
        " a.created_at AS account_created_at," +
        " t.stages AS t_stages, t.timezone AS t_timezone" +
        " FROM account_plans ap JOIN accounts a ON a.id=ap.account_id" +
        " LEFT JOIN plan_templates t ON t.id=ap.template_id" +
        " WHERE ap.user_id=? AND ap.status='active' AND a.status='active' AND a.platform='facebook'",
    )
    .bind(userId)
    .all<{
      account_id: number;
      start_date: string;
      plan_stages: string | null;
      account_created_at: string;
      t_stages: string | null;
      t_timezone: string | null;
    }>();
  let removed = 0;
  for (const plan of plans.results) {
    const tz = plan.t_timezone || "Asia/Shanghai";
    const stages = plan.t_stages || plan.plan_stages || DEFAULT_PLAN_STAGES;
    const rows = await db
      .prepare(
        "SELECT p.id, p.plan_id, p.status, pl.scheduled_at" +
          " FROM posts p JOIN plans pl ON pl.id=p.plan_id" +
          " WHERE p.user_id=? AND p.account_id=? AND p.source='account_plan'" +
          " AND p.status IN ('draft','failed','processing','published','duplicate')" +
          " ORDER BY pl.scheduled_at, p.id",
      )
      .bind(userId, plan.account_id)
      .all<{ id: number; plan_id: number; status: string; scheduled_at: string }>();
    if (!rows.results.length) continue;
    const byDate = new Map<string, typeof rows.results>();
    for (const row of rows.results) {
      const date = beijingToMarketDate(row.scheduled_at, tz);
      let list = byDate.get(date);
      if (!list) {
        list = [];
        byDate.set(date, list);
      }
      list.push(row);
    }
    for (const [date, list] of byDate) {
      const cap = Math.min(
        stageDaily(stages, planDayNo(plan.start_date, date)),
        accountDailyLimitOn(policy, plan.account_created_at, date),
      );
      const occupied = list.filter((r) => r.status !== "draft").length;
      let keepDrafts = Math.max(0, cap - occupied);
      for (const row of list) {
        if (row.status !== "draft") continue;
        if (keepDrafts > 0) {
          keepDrafts -= 1;
          continue;
        }
        const del = await db
          .prepare("DELETE FROM posts WHERE user_id=? AND id=? AND status='draft' AND source='account_plan'")
          .bind(userId, row.id)
          .run();
        if (Number(del.meta.changes ?? 0) > 0) {
          removed += 1;
          await db
            .prepare(
              "DELETE FROM plans WHERE user_id=? AND id=? AND NOT EXISTS (SELECT 1 FROM posts WHERE plan_id=plans.id)",
            )
            .bind(userId, row.plan_id)
            .run();
        }
      }
    }
  }
  return removed;
}

/** 清理缺少封面的剧对应的未发布任务，避免缺失封面的剧继续占用队列。 */
async function purgeNoCoverPendingTasks(db: D1Database, userId: number): Promise<number> {
  const row = await db
    .prepare(
      "SELECT COUNT(*) AS c FROM posts WHERE user_id=? AND status IN ('draft','failed','processing')" +
        " AND episode_id IN (SELECT id FROM episodes WHERE COALESCE(cover_file,'')='')",
    )
    .bind(userId)
    .first<{ c: number }>();
  const removed = Number(row?.c ?? 0);
  if (removed > 0) {
    await db
      .prepare(
        "DELETE FROM posts WHERE user_id=? AND status IN ('draft','failed','processing')" +
          " AND episode_id IN (SELECT id FROM episodes WHERE COALESCE(cover_file,'')='')",
      )
      .bind(userId)
      .run();
  }
  await db
    .prepare(
      "DELETE FROM plans WHERE user_id=? AND status<>'published'" +
        " AND episode_id IN (SELECT id FROM episodes WHERE COALESCE(cover_file,'')='')" +
        " AND id NOT IN (SELECT plan_id FROM posts)",
    )
    .bind(userId)
    .run();
  return removed;
}

/**
 * 清理失效主页（非 active 的公共主页）的未发布任务与空计划：
 * 失效主页不再发布、不占机器主页容量。返回删除的任务数量。
 */
export async function purgeInactiveAccountPendingTasks(
  db: D1Database,
  userId: number,
  accountId = 0,
): Promise<number> {
  let removed = 0;
  if (accountId > 0) {
    const row = await db
      .prepare(
        "SELECT COUNT(*) AS c FROM posts p JOIN accounts a ON a.id=p.account_id AND a.user_id=p.user_id" +
          " WHERE p.user_id=? AND p.account_id=? AND a.status<>'active'" +
          " AND p.status IN ('draft','failed')",
      )
      .bind(userId, accountId)
      .first<{ c: number }>();
    removed = Number(row?.c ?? 0);
    if (removed > 0) {
      await db
        .prepare(
          "DELETE FROM posts WHERE user_id=? AND account_id=? AND status IN ('draft','failed')" +
            " AND EXISTS (SELECT 1 FROM accounts a WHERE a.id=posts.account_id AND a.user_id=posts.user_id AND a.status<>'active')",
        )
        .bind(userId, accountId)
        .run();
    }
    await db
      .prepare(
        "DELETE FROM plans WHERE user_id=? AND account_id=?" +
          " AND NOT EXISTS (SELECT 1 FROM posts WHERE plan_id=plans.id)",
      )
      .bind(userId, accountId)
      .run();
    return removed;
  }
  const row = await db
    .prepare(
      "SELECT COUNT(*) AS c FROM posts p JOIN accounts a ON a.id=p.account_id AND a.user_id=p.user_id" +
        " WHERE p.user_id=? AND a.platform IN ('facebook','facebook_page') AND a.status<>'active'" +
        " AND p.status IN ('draft','failed')",
    )
    .bind(userId)
    .first<{ c: number }>();
  removed = Number(row?.c ?? 0);
  if (removed > 0) {
    await db
      .prepare(
        "DELETE FROM posts WHERE user_id=? AND status IN ('draft','failed')" +
          " AND account_id IN (SELECT id FROM accounts WHERE user_id=? AND platform IN ('facebook','facebook_page') AND status<>'active')",
      )
      .bind(userId, userId)
      .run();
  }
  await db
    .prepare(
      "DELETE FROM plans WHERE user_id=? AND account_id IN" +
        " (SELECT id FROM accounts WHERE user_id=? AND platform IN ('facebook','facebook_page') AND status<>'active')" +
        " AND NOT EXISTS (SELECT 1 FROM posts WHERE plan_id=plans.id)",
    )
    .bind(userId, userId)
    .run();
  return removed;
}

/**
 * 每 2 小时执行一次的策略同步：策略签名变化或现有计划偏离策略时，按当前策略重排未来待发布计划。
 * 计划数量仍由每日自动排期按阶段生成，这里只调整时间分布。
 */
export async function syncPolicySchedule(
  db: D1Database,
  bucket: R2Bucket,
  origin: string,
  userId: number,
): Promise<{ changed: boolean; moved: number; added: number; trimmed: number; reason: string }> {
  const now = nowTs();
  const policy = await getPublishPolicy(db, userId);
  const sig = policyScheduleSignature(policy);
  const state = await db
    .prepare("SELECT policy_sig FROM policy_sync WHERE user_id=?")
    .bind(userId)
    .first<{ policy_sig: string }>();
  let reason = "";
  if (!state || state.policy_sig !== sig) {
    reason = "策略已变更";
  } else if (await pendingPlansDifferFromPolicy(db, userId, policy)) {
    reason = "计划偏离策略";
  }
  const noCoverRemoved = await purgeNoCoverPendingTasks(db, userId);
  const inactiveRemoved = await purgeInactiveAccountPendingTasks(db, userId);
  if (!reason && inactiveRemoved > 0) reason = "清理失效主页待发任务";
  if (!reason && noCoverRemoved > 0) reason = "清理缺少封面的待发任务";
  if (!reason) {
    await db.prepare("UPDATE policy_sync SET checked_at=? WHERE user_id=?").bind(now, userId).run();
    return { changed: false, moved: 0, added: 0, trimmed: 0, reason: "" };
  }
  // 先清理超额旧草稿，再按最新策略补足今天剩余 + 次日条数，最后统一重排并错峰
  const trimmed =
    (await trimExcessAutoPlans(db, userId, policy)) + noCoverRemoved + inactiveRemoved;
  const added = await topUpPlanQuotas(db, bucket, origin, userId, policy);
  const res = await reschedulePendingPlans(db, userId, policy);
  await db
    .prepare(
      "INSERT INTO policy_sync(user_id,policy_sig,last_reschedule_at,checked_at,updated_at)" +
        " VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET policy_sig=excluded.policy_sig," +
        " last_reschedule_at=excluded.last_reschedule_at, checked_at=excluded.checked_at, updated_at=excluded.updated_at",
    )
    .bind(userId, sig, now, now, now)
    .run();
  return { changed: true, moved: res.moved, added, trimmed, reason };
}

/**
 * 每 2 小时检查一次策略与计划的差异（由客户端轮询/打开运营计划页触发，无独立定时器）。
 * 未到检查间隔时直接返回，最多每 2 小时执行一次重排检查。
 */
export async function maybeSyncPolicySchedule(
  db: D1Database,
  bucket: R2Bucket,
  origin: string,
  userId: number,
): Promise<void> {
  const row = await db
    .prepare("SELECT checked_at FROM policy_sync WHERE user_id=?")
    .bind(userId)
    .first<{ checked_at: string }>();
  const lastMs = row?.checked_at
    ? Date.parse(`${row.checked_at.replace(" ", "T")}+08:00`)
    : 0;
  if (Number.isFinite(lastMs) && lastMs > 0 && Date.now() - lastMs < 2 * 3600_000) return;
  try {
    const res = await syncPolicySchedule(db, bucket, origin, userId);
    if (res.changed) {
      console.log("policy schedule synced", userId, res.reason, res.moved, res.added, res.trimmed);
    }
  } catch (err) {
    console.error("policy schedule sync failed", userId, err);
  }
}

interface PlanContentItem {
  episode: Episode;
  file: string;
  epNo: number;
  total: number;
  epOrder: number;
}

async function loadAutoPlanContent(
  db: D1Database,
  bucket: R2Bucket,
  userId: number,
): Promise<PlanContentItem[]> {
  const content: PlanContentItem[] = [];
  const allowShared = await allowSharedEpisodes(db, userId);
  // 共享剧集：只排该用户已配置本人王牌推广链接的剧，避免发出别人的链接；仅自己上传模式再限本人上传
  const episodes = await db
    .prepare(
      "SELECT e.* FROM episodes e WHERE e.status='active'" +
        " AND COALESCE(e.cover_file,'')<>''" +
        " AND EXISTS (SELECT 1 FROM user_drama_links ul WHERE ul.episode_id=e.id AND ul.user_id=?" +
        "   AND COALESCE(ul.promo_url,'')<>'')" +
        episodeScopeSql("e") +
        " ORDER BY e.created_at, e.id",
    )
    .bind(userId, allowShared ? 1 : 0, userId, userId)
    .all<Episode>();
  let epOrder = 0;
  for (const ep of episodes.results) {
    const files = await episodeVideoFiles(bucket, ep);
    files.forEach((file, i) => {
      content.push({
        episode: ep,
        file,
        epNo: Number(/\d+/.exec(file)?.[0] ?? i + 1),
        total: files.length,
        epOrder,
      });
    });
    epOrder += 1;
  }
  return content;
}

interface PlanAccountRow extends AccountPlan {
  account_name: string;
  account_platform: string;
  account_page_url: string | null;
  account_created_at: string;
  account_warmup_until: string | null;
  account_machine: string | null;
  account_source_id: number;
  account_paused_until: string | null;
  t_stages: string | null;
  t_scope: string | null;
  t_drama_ids: string | null;
  t_timezone: string | null;
}

/**
 * 按当前策略补足「今天剩余时段 + 次日」的自动计划数量：
 * 每日上限 = min(阶段条数, 策略每日上限/新号限额)，不会动已发布/发布中计划。
 */
export async function topUpPlanQuotas(
  db: D1Database,
  bucket: R2Bucket,
  origin: string,
  userId: number,
  policy?: PublishPolicy,
): Promise<number> {
  const pol = policy ?? (await getPublishPolicy(db, userId));
  const plans = await db
    .prepare(
      "SELECT ap.*, a.name AS account_name, a.platform AS account_platform, a.page_url AS account_page_url," +
        " a.created_at AS account_created_at, a.warmup_until AS account_warmup_until," +
        " COALESCE(a.machine,'') AS account_machine, COALESCE(a.source_account_id,0) AS account_source_id," +
        " COALESCE(a.paused_until,'') AS account_paused_until, a.language AS account_language," +
        " t.stages AS t_stages, t.drama_scope AS t_scope, t.drama_ids AS t_drama_ids, t.timezone AS t_timezone" +
        " FROM account_plans ap" +
        " JOIN accounts a ON a.id=ap.account_id" +
        " LEFT JOIN plan_templates t ON t.id=ap.template_id" +
        " WHERE ap.user_id=? AND ap.status='active' AND a.status='active'" +
        " AND a.platform='facebook'",
    )
    .bind(userId)
    .all<PlanAccountRow>();
  if (!plans.results.length) return 0;

  let content: PlanContentItem[] | null = null;
  let busy: BusySlot[] | null = null;
  let created = 0;
  const now = nowTs();
  const gap = Math.max(1, Number(pol.interval_min) || 10);

  for (const plan of plans.results) {
    const warmup = (plan.account_warmup_until || "").replace(" ", "T").slice(0, 19);
    if (warmup && Date.parse(`${warmup}+08:00`) > Date.now()) continue;
    const pausedUntil = (plan.account_paused_until || "").trim();
    if (pausedUntil && pausedUntil > now) continue;
    const tz = plan.template_id ? plan.t_timezone || "Asia/Shanghai" : "Asia/Shanghai";
    const stages = plan.template_id ? plan.t_stages || plan.stages : plan.stages;
    const scope = plan.template_id ? plan.t_scope || "all" : "all";
    let dramaIds: number[] = [];
    if (scope === "selected") {
      try {
        const parsed = JSON.parse(plan.template_id ? plan.t_drama_ids || "[]" : "[]");
        if (Array.isArray(parsed)) dramaIds = parsed.map((v) => Number(v)).filter(Number.isFinite);
      } catch {
        dramaIds = [];
      }
    }
    const account: Account = {
      id: plan.account_id,
      user_id: userId,
      platform: plan.account_platform,
      name: plan.account_name,
      handle: null,
      page_url: plan.account_page_url,
      status: "active",
      note: null,
      created_at: plan.account_created_at,
    } as Account;
    const marketToday = tzDateStr(tz, 0);
    const dates = [tzDateStr(tz, 1), marketToday];
    let usedSet: Set<string> | null = null;
    let pool: PlanContentItem[] | null = null;
    let lastPostedId: number | null | undefined = undefined;

    for (const target of dates) {
      const cap = Math.min(
        stageDaily(stages, planDayNo(plan.start_date, target)),
        accountDailyLimitOn(pol, plan.account_created_at, target),
      );
      if (cap <= 0) continue;
      const dayStart = marketSlotToBeijing(target, "00:00", tz);
      const dayEnd = marketSlotToBeijing(addDateStr(target, 1), "00:00", tz);
      const existingRow = await db
        .prepare(
          "SELECT COUNT(*) AS c FROM posts p JOIN plans pl ON p.plan_id=pl.id" +
            " WHERE p.user_id=? AND p.account_id=? AND datetime(pl.scheduled_at)>=datetime(?) AND datetime(pl.scheduled_at)<datetime(?)",
        )
        .bind(userId, plan.account_id, dayStart, dayEnd)
        .first<{ c: number }>();
      let need = cap - Number(existingRow?.c ?? 0);
      if (need <= 0) continue;
      let notBefore = 0;
      if (target === marketToday) {
        const nowMinute = tzNowMinute(tz);
        if (nowMinute < 0) continue;
        notBefore = Math.ceil((nowMinute + 5) / 5) * 5;
      }
      const baseSlots = planSlotsForCount(pol.windows, need, gap, notBefore);
      if (!baseSlots.length) continue;
      if (!busy) busy = await loadBusySlots(db, userId);
      const slots = staggerSlotsForAccount({
        windows: pol.windows,
        slots: baseSlots,
        date: target,
        tz,
        accountId: plan.account_id,
        machine: plan.account_machine || "",
        sourceId: Number(plan.account_source_id || 0),
        minSingleGap: gap,
        notBeforeMinute: notBefore,
        busy,
      });
      const pickSlots = slots.slice(0, need);
      if (!pickSlots.length) continue;
      need = Math.min(need, pickSlots.length);

      if (!content) content = await loadAutoPlanContent(db, bucket, userId);
      if (!usedSet) {
        const usedRows = await db
          .prepare("SELECT episode_id, video_file FROM posts WHERE user_id=? AND account_id=?")
          .bind(userId, plan.account_id)
          .all<{ episode_id: number; video_file: string | null }>();
        usedSet = new Set(usedRows.results.map((r) => `${r.episode_id}|${r.video_file ?? ""}`));
      }
      if (lastPostedId === undefined) {
        const lastPosted = await db
          .prepare("SELECT episode_id FROM posts WHERE user_id=? AND account_id=? ORDER BY id DESC LIMIT 1")
          .bind(userId, plan.account_id)
          .first<{ episode_id: number }>();
        lastPostedId = lastPosted?.episode_id ?? null;
      }
      if (!pool) {
        pool = scope === "selected"
          ? content.filter((item) => dramaIds.includes(item.episode.id))
          : content;
      }
      const ordered = lastPostedId
        ? [...pool].sort((a, b) => {
            const aLast = a.episode.id === lastPostedId ? 0 : 1;
            const bLast = b.episode.id === lastPostedId ? 0 : 1;
            return aLast - bLast || a.epOrder - b.epOrder || a.epNo - b.epNo;
          })
        : pool;
      let added = 0;
      for (const item of ordered) {
        if (need <= 0) break;
        if (usedSet.has(`${item.episode.id}|${item.file}`)) continue;
        const slot = pickSlots[added];
        if (!slot) break;
        const scheduled = marketSlotToBeijing(target, slot, tz);
        const note = `自动计划 ${target} ${slot}`;
        const inserted = await db
          .prepare(
            "INSERT OR IGNORE INTO plans(user_id,episode_id,account_id,platform,scheduled_at,status,note,created_at)" +
              " VALUES(?,?,?,?,?,'generated',?,?)",
          )
          .bind(userId, item.episode.id, plan.account_id, account.platform, scheduled, note, nowTs())
          .run();
        if (!inserted.meta.changes) continue;
        const planId = Number(inserted.meta.last_row_id);
        const promo = await ensureLink(db, account, item.episode, "episode", origin);
        const appLink = await ensureLink(db, account, item.episode, "app", origin);
        const copy = makeCopy(account.platform, item.episode, account, promo, appLink, item.epNo, item.total);
        const postRes = await db
          .prepare(
            "INSERT INTO posts(user_id,plan_id,part,platform,account_id,episode_id,caption,first_comment," +
              "link_url,video_file,status,source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,'draft','account_plan',?)",
          )
          .bind(
            userId,
            planId,
            item.epNo,
            account.platform,
            plan.account_id,
            item.episode.id,
            copy.caption,
            copy.first_comment,
            copy.link,
            item.file,
            nowTs(),
          )
          .run();
        await applyPostTracking(db, {
          postId: Number(postRes.meta.last_row_id ?? 0),
          userId,
          platform: account.platform,
          episode: item.episode,
          account,
          promo,
          appLink,
          part: item.epNo,
          total: item.total,
        });
        usedSet.add(`${item.episode.id}|${item.file}`);
        created += 1;
        added += 1;
        need -= 1;
      }
    }
  }
  return created;
}

/**
 * 为每个启用中的账号计划生成「次日」任务：按剧集顺序追更，定额受阶段与策略双重约束。
 * 通过 last_generated 保证每个计划每天只生成一次；帖子 source='account_plan'。
 */
/** FNV-1a 稳定哈希：用于让不同主页、不同日期打散素材顺序，避免内容聚集。 */
function stableOrderScore(input: string): number {
  let h = 2166136261;
  for (let i = 0; i < input.length; i++) {
    h ^= input.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

export async function generatePlanPosts(
  db: D1Database,
  bucket: R2Bucket,
  origin: string,
  userId: number,
): Promise<number> {
  await ensureAccountPlans(db, userId);
  const policy = await getPublishPolicy(db, userId);
  // 升级前已排期的草稿不会经过新逻辑，这里统一补齐追踪参数与 APP 入口
  try {
    await backfillDraftCopy(db, userId, origin);
  } catch (err) {
    console.error("backfill draft copy failed", err);
  }

  const plans = await db
    .prepare(
      "SELECT ap.*, a.name AS account_name, a.platform AS account_platform, a.page_url AS account_page_url," +
        " a.created_at AS account_created_at, a.warmup_until AS account_warmup_until," +
        " COALESCE(a.machine,'') AS account_machine, COALESCE(a.source_account_id,0) AS account_source_id," +
        " COALESCE(a.paused_until,'') AS account_paused_until, a.language AS account_language," +
        " t.name AS template_name, t.stages AS t_stages, t.daily_slots AS t_slots," +
        " t.drama_scope AS t_scope, t.drama_ids AS t_drama_ids, t.timezone AS t_timezone" +
        " FROM account_plans ap" +
        " JOIN accounts a ON a.id=ap.account_id" +
        " LEFT JOIN plan_templates t ON t.id=ap.template_id" +
        " WHERE ap.user_id=? AND ap.status='active' AND a.status='active'" +
        " AND a.platform='facebook'",
    )
    .bind(userId)
    .all<
      AccountPlan & {
        account_name: string;
        account_platform: string;
        account_page_url: string | null;
        account_created_at: string;
        account_warmup_until: string | null;
        account_machine: string | null;
        account_source_id: number;
        account_paused_until: string | null;
        account_language: string | null;
        template_name: string | null;
        t_stages: string | null;
        t_slots: string | null;
        t_scope: string | null;
        t_drama_ids: string | null;
        t_timezone: string | null;
      }
    >();
  if (!plans.results.length) return 0;

  let content:
    | Array<{
        episode: Episode;
        file: string;
        epNo: number;
        total: number;
        epOrder: number;
        lang: string;
      }>
    | null = null;
  let busy: BusySlot[] | null = null;
  const now = nowTs();
  let created = 0;

  // 全平台已排/已发素材统计（按账号去重，跨用户）：共享库优先从未被任何主页使用过的素材，
  // 让新剧被不同主页逐步测试，避免内容过度聚集。
  const globalUseRows = await db
    .prepare(
      "SELECT episode_id, COALESCE(video_file,'') AS video_file, COUNT(DISTINCT account_id) AS c" +
        " FROM posts GROUP BY episode_id, COALESCE(video_file,'')",
    )
    .all<{ episode_id: number; video_file: string; c: number }>();
  const globalUse = new Map<string, number>();
  for (const row of globalUseRows.results) {
    globalUse.set(`${row.episode_id}|${row.video_file || ""}`, Number(row.c ?? 0));
  }
  const itemKey = (episodeId: number, file: string | null | undefined) =>
    `${episodeId}|${file ?? ""}`;

  for (const plan of plans.results) {
    // 新建主页的冷启动养号期（24–48 小时）内不排任何帖子
    const warmup = (plan.account_warmup_until || "").replace(" ", "T").slice(0, 19);
    if (warmup && Date.parse(`${warmup}+08:00`) > Date.now()) continue;
    const pausedUntil = (plan.account_paused_until || "").trim();
    if (pausedUntil && pausedUntil > now) continue;
    const tz = plan.template_id ? plan.t_timezone || "Asia/Shanghai" : "Asia/Shanghai";
    const target = tzDateStr(tz, 1);
    if ((plan.last_generated || "") === target) continue;
    const stages = plan.template_id ? plan.t_stages || plan.stages : plan.stages;
    const scope = plan.template_id ? plan.t_scope || "all" : "all";
    let dramaIds: number[] = [];
    if (scope === "selected") {
      try {
        const parsed = JSON.parse(plan.template_id ? plan.t_drama_ids || "[]" : "[]");
        if (Array.isArray(parsed)) dramaIds = parsed.map((v) => Number(v)).filter(Number.isFinite);
      } catch {
        dramaIds = [];
      }
    }
    const cap = Math.min(
      stageDaily(stages, planDayNo(plan.start_date, target)),
      accountDailyLimitOn(policy, plan.account_created_at, target),
    );
    // 每日时段由系统按发布策略窗口与当日条数动态排布，不再读取模板里的固定时段
    const gap = Math.max(1, Number(policy.interval_min) || 10);
    let slots = dynamicPlanSlots(policy.windows, cap, gap);
    const dayStart = marketSlotToBeijing(target, "00:00", tz);
    const dayEnd = marketSlotToBeijing(addDateStr(target, 1), "00:00", tz);
    const existing = await db
      .prepare(
        "SELECT COUNT(*) AS c FROM posts p JOIN plans pl ON p.plan_id=pl.id" +
          " WHERE p.user_id=? AND p.account_id=? AND datetime(pl.scheduled_at)>=datetime(?) AND datetime(pl.scheduled_at)<datetime(?)",
      )
      .bind(userId, plan.account_id, dayStart, dayEnd)
      .first<{ c: number }>();
    let need = Math.min(cap, slots.length) - (existing?.c ?? 0);

    if (need > 0) {
      if (!busy) busy = await loadBusySlots(db, userId);
      slots = staggerSlotsForAccount({
        windows: policy.windows,
        slots: slots.slice(0, Math.max(0, need)),
        date: target,
        tz,
        accountId: plan.account_id,
        machine: plan.account_machine || "",
        sourceId: Number(plan.account_source_id || 0),
        minSingleGap: gap,
        notBeforeMinute: 0,
        busy,
      });
      if (!content) {
        content = [];
        const allowShared = await allowSharedEpisodes(db, userId);
        const episodes = await db
          .prepare(
            "SELECT e.* FROM episodes e WHERE e.status='active'" +
              " AND COALESCE(e.cover_file,'')<>''" +
              " AND EXISTS (SELECT 1 FROM user_drama_links ul WHERE ul.episode_id=e.id AND ul.user_id=?" +
              "   AND COALESCE(ul.promo_url,'')<>'')" +
              episodeScopeSql("e") +
              " ORDER BY e.created_at, e.id",
          )
          .bind(userId, allowShared ? 1 : 0, userId, userId)
          .all<Episode>();
        let epOrder = 0;
        for (const ep of episodes.results) {
          const files = await episodeVideoFiles(bucket, ep);
          const lang =
            normalizeLanguage(ep.language) ||
            normalizeLanguage(detectLanguage(ep.title, ep.promo_copy ?? ""));
          files.forEach((file, i) => {
            content!.push({
              episode: ep,
              file,
              epNo: Number(/\d+/.exec(file)?.[0] ?? i + 1),
              total: files.length,
              epOrder,
              lang,
            });
          });
          epOrder += 1;
        }
      }
      const used = new Set(
        (
          await db
            .prepare("SELECT episode_id, video_file FROM posts WHERE user_id=? AND account_id=?")
            .bind(userId, plan.account_id)
            .all<{ episode_id: number; video_file: string | null }>()
        ).results.map((r) => itemKey(r.episode_id, r.video_file)),
      );
      // 主页语言强制匹配：已分类主页只排同语言剧集；未分类主页不限制。
      const pageLanguage = normalizeLanguage(plan.account_language);
      const pool = content.filter((item) => {
        if (scope === "selected" && !dramaIds.includes(item.episode.id)) return false;
        if (pageLanguage && item.lang !== pageLanguage) return false;
        return true;
      });
      // 排剧规则：
      // 1) 先过滤该主页已经排过/发过的素材（同账号不重复）；
      // 2) 优先选全平台使用次数最少的素材，没人排过的（次数 0）最先发布；
      // 3) 使用次数相同时按「日期 + 主页账号 + 剧集」做稳定打散，不再按素材库顺序，
      //    不同主页用不同顺序，避免多主页内容一致聚集；同一部剧内仍按集号升序。
      const seedBase = `${target}|${plan.account_id}`;
      const ordered = pool
        .filter((item) => !used.has(itemKey(item.episode.id, item.file)))
        .sort((a, b) => {
          const ua = globalUse.get(itemKey(a.episode.id, a.file)) ?? 0;
          const ub = globalUse.get(itemKey(b.episode.id, b.file)) ?? 0;
          if (ua !== ub) return ua - ub;
          const sa = stableOrderScore(`${seedBase}|${a.episode.id}`);
          const sb = stableOrderScore(`${seedBase}|${b.episode.id}`);
          if (sa !== sb) return sa - sb;
          return a.epNo - b.epNo || a.episode.id - b.episode.id || a.file.localeCompare(b.file);
        });
      const account: Account = {
        id: plan.account_id,
        user_id: userId,
        platform: plan.account_platform,
        name: plan.account_name,
        handle: null,
        page_url: plan.account_page_url,
        status: "active",
        note: null,
        created_at: plan.account_created_at,
      } as Account;
      let slotIndex = 0;
      for (const item of ordered) {
        if (need <= 0) break;
        if (used.has(`${item.episode.id}|${item.file}`)) continue;
        if (slotIndex >= slots.length) break;
        const slot = slots[slotIndex];
        slotIndex += 1;
        const scheduled = marketSlotToBeijing(target, slot, tz);
        const note = `自动计划 ${target} ${slot}`;
        const inserted = await db
          .prepare(
            "INSERT OR IGNORE INTO plans(user_id,episode_id,account_id,platform,scheduled_at,status,note,created_at)" +
              " VALUES(?,?,?,?,?,'generated',?,?)",
          )
          .bind(userId, item.episode.id, plan.account_id, account.platform, scheduled, note, nowTs())
          .run();
        if (!inserted.meta.changes) continue;
        const planId = Number(inserted.meta.last_row_id);
        const promo = await ensureLink(db, account, item.episode, "episode", origin);
        const appLink = await ensureLink(db, account, item.episode, "app", origin);
        const copy = makeCopy(account.platform, item.episode, account, promo, appLink, item.epNo, item.total);
        const postRes = await db
          .prepare(
            "INSERT INTO posts(user_id,plan_id,part,platform,account_id,episode_id,caption,first_comment," +
              "link_url,video_file,status,source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,'draft','account_plan',?)",
          )
          .bind(
            userId,
            planId,
            item.epNo,
            account.platform,
            plan.account_id,
            item.episode.id,
            copy.caption,
            copy.first_comment,
            copy.link,
            item.file,
            nowTs(),
          )
          .run();
        await applyPostTracking(db, {
          postId: Number(postRes.meta.last_row_id ?? 0),
          userId,
          platform: account.platform,
          episode: item.episode,
          account,
          promo,
          appLink,
          part: item.epNo,
          total: item.total,
        });
        // 立即累计使用次数，保证同一轮里后续主页能错开本次刚排过的素材
        const key = itemKey(item.episode.id, item.file);
        globalUse.set(key, (globalUse.get(key) ?? 0) + 1);
        created += 1;
        need -= 1;
      }
    }

    await db
      .prepare("UPDATE account_plans SET last_generated=?, updated_at=? WHERE user_id=? AND id=?")
      .bind(target, nowTs(), userId, plan.id)
      .run();
  }

  return created;
}

export interface MaterialGap {
  account_id: number;
  account_name: string;
  machine: string;
  /** 该账号按当前模板范围还剩多少条可追更素材 */
  remaining: number;
  /** 未来 7 天按阶段与策略需要发布的条数 */
  need: number;
}

/**
 * 计算各账号的素材缺口：可追更集数 vs 未来 N 天计划需求。
 * 复用运营计划同一套范围、阶段与实际文件口径，避免看板与真实排期不一致。
 */
export async function computeMaterialGaps(
  db: D1Database,
  bucket: R2Bucket,
  userId: number,
  days = 7,
): Promise<MaterialGap[]> {
  const policy = await getPublishPolicy(db, userId);
  const plans = await db
    .prepare(
      "SELECT ap.account_id, ap.start_date, ap.stages AS plan_stages, ap.daily_slots AS plan_slots," +
        " a.name AS account_name, a.machine, a.created_at AS account_created_at, a.language AS account_language," +
        " t.stages AS t_stages, t.daily_slots AS t_slots, t.drama_scope AS t_scope, t.drama_ids AS t_drama_ids" +
        " FROM account_plans ap JOIN accounts a ON a.id=ap.account_id" +
        " LEFT JOIN plan_templates t ON t.id=ap.template_id" +
        " WHERE ap.user_id=? AND ap.status='active' AND a.status='active'" +
        " AND a.platform='facebook'",
    )
    .bind(userId)
    .all<{
      account_id: number;
      start_date: string;
      plan_stages: string | null;
      plan_slots: string | null;
      account_name: string;
      machine: string | null;
      account_created_at: string;
      account_language: string | null;
      t_stages: string | null;
      t_slots: string | null;
      t_scope: string | null;
      t_drama_ids: string | null;
    }>();
  if (!plans.results.length) return [];

  const allowShared = await allowSharedEpisodes(db, userId);
  const episodes = await db
    .prepare(
      "SELECT e.* FROM episodes e WHERE e.status='active'" +
        " AND COALESCE(e.cover_file,'')<>''" +
        " AND EXISTS (SELECT 1 FROM user_drama_links ul WHERE ul.episode_id=e.id AND ul.user_id=?" +
        "   AND COALESCE(ul.promo_url,'')<>'')" +
        episodeScopeSql("e") +
        " ORDER BY e.created_at, e.id",
    )
    .bind(userId, allowShared ? 1 : 0, userId, userId)
    .all<Episode>();
  const content: Array<{ episodeId: number; file: string; lang: string }> = [];
  for (const ep of episodes.results) {
    const files = await episodeVideoFiles(bucket, ep);
    const lang =
      normalizeLanguage(ep.language) ||
      normalizeLanguage(detectLanguage(ep.title, ep.promo_copy ?? ""));
    for (const file of files) content.push({ episodeId: ep.id, file, lang });
  }

  const today = todayStr();
  const gaps: MaterialGap[] = [];
  for (const plan of plans.results) {
    let scopeIds: number[] | null = null;
    if ((plan.t_scope || "all") === "selected") {
      try {
        const parsed = JSON.parse(plan.t_drama_ids || "[]");
        if (Array.isArray(parsed)) scopeIds = parsed.map((v) => Number(v)).filter(Number.isFinite);
      } catch {
        scopeIds = [];
      }
    }
    const pageLanguage = normalizeLanguage(plan.account_language);
    const pool = content.filter((item) => {
      if (scopeIds && !scopeIds.includes(item.episodeId)) return false;
      if (pageLanguage && item.lang !== pageLanguage) return false;
      return true;
    });
    const usedRows = await db
      .prepare("SELECT episode_id, video_file FROM posts WHERE user_id=? AND account_id=?")
      .bind(userId, plan.account_id)
      .all<{ episode_id: number; video_file: string | null }>();
    const used = new Set(usedRows.results.map((r) => `${r.episode_id}|${r.video_file ?? ""}`));
    const remaining = pool.filter((item) => !used.has(`${item.episodeId}|${item.file}`)).length;

    const stages = plan.t_stages || plan.plan_stages || DEFAULT_PLAN_STAGES;
    const gap = Math.max(1, Number(policy.interval_min) || 10);
    const capacity = dynamicPlanSlots(policy.windows, 1000, gap).length || 1;
    let need = 0;
    for (let i = 1; i <= days; i++) {
      const date = addDateStr(today, i);
      need += Math.max(
        0,
        Math.min(
          stageDaily(stages, planDayNo(plan.start_date, date)),
          accountDailyLimitOn(policy, plan.account_created_at, date),
          capacity,
        ),
      );
    }
    gaps.push({
      account_id: plan.account_id,
      account_name: plan.account_name,
      machine: plan.machine || "",
      remaining,
      need,
    });
  }
  return gaps.sort((a, b) => a.remaining - a.need - (b.remaining - b.need));
}

export interface AutoSelectLanguageQuota {
  language: string;
  pages: number;
  seven_day_posts: number;
  daily_posts: number;
  quota: number;
  /** 全平台今天已入库的该语言新剧数 */
  used_today: number;
  /** 今天还剩多少部新剧配额 */
  remaining: number;
}

export interface AutoSelectQuotaPlan {
  window_days: number;
  episodes_per_drama: number;
  total_daily_posts: number;
  total_quota: number;
  languages: AutoSelectLanguageQuota[];
}

/**
 * 动态选剧配额：按各语言主页未来 7 天的计划发布条数（阶段 × 每日上限）换算。
 * 保持 3 集/部的模式，每部剧可提供 3 条内容，因此每日新增剧数 = ceil(7天发布需求 / 7 / 3)。
 */
export async function computeAutoSelectPlan(
  db: D1Database,
  userId: number,
  days = 7,
): Promise<AutoSelectQuotaPlan> {
  const fallbackPolicy = await getPublishPolicy(db, userId);
  const policyRows = await db
    .prepare("SELECT * FROM publish_policy")
    .all<PublishPolicy & { user_id: number }>();
  const policyByUser = new Map<number, PublishPolicy>(
    policyRows.results.map((p) => [Number(p.user_id), p]),
  );
  // 全平台统一配额：汇总所有用户活跃主页的未来需求（管理员/财务无主页时不参与）
  const plans = await db
    .prepare(
      "SELECT ap.user_id AS owner_user_id, ap.account_id, ap.start_date, ap.stages AS plan_stages," +
        " a.created_at AS account_created_at, a.language AS account_language," +
        " t.stages AS t_stages, t.timezone AS t_timezone" +
        " FROM account_plans ap JOIN accounts a ON a.id=ap.account_id" +
        " LEFT JOIN plan_templates t ON t.id=ap.template_id" +
        " WHERE ap.status='active' AND a.status='active'" +
        " AND a.platform='facebook'",
    )
    .all<{
      owner_user_id: number;
      account_id: number;
      start_date: string;
      plan_stages: string | null;
      account_created_at: string;
      account_language: string | null;
      t_stages: string | null;
      t_timezone: string | null;
    }>();

  const byLanguage = new Map<string, { pages: Set<number>; posts: number }>();
  for (const plan of plans.results) {
    const policy = policyByUser.get(Number(plan.owner_user_id)) ?? fallbackPolicy;
    const gap = Math.max(1, Number(policy.interval_min) || 10);
    const language = normalizeLanguage(plan.account_language) || "英语";
    const entry = byLanguage.get(language) ?? {
      pages: new Set<number>(),
      posts: 0,
    };
    entry.pages.add(plan.account_id);
    const stages = plan.t_stages || plan.plan_stages || DEFAULT_PLAN_STAGES;
    const tz = plan.t_timezone || "Asia/Shanghai";
    for (let i = 1; i <= days; i++) {
      const target = tzDateStr(tz, i);
      const cap = Math.max(
        0,
        Math.min(
          stageDaily(stages, planDayNo(plan.start_date, target)),
          accountDailyLimitOn(policy, plan.account_created_at, target),
        ),
      );
      if (cap <= 0) continue;
      const slots = dynamicPlanSlots(policy.windows, cap, gap).length;
      entry.posts += Math.min(cap, slots);
    }
    byLanguage.set(language, entry);
  }

  // 今日已消耗配额：共享库今天新增的剧（全平台任意用户拉取入库都算）
  const today = todayStr();
  const usedByLang = new Map<string, number>();
  const todayEps = await db
    .prepare(
      "SELECT language, title, COALESCE(promo_copy,'') AS promo_copy, COALESCE(copy_template,'') AS copy_template" +
        " FROM episodes WHERE substr(created_at,1,10)=? AND status<>'recycled'" +
        " AND COALESCE(cover_file,'')<>''",
    )
    .bind(today)
    .all<{ language: string | null; title: string; promo_copy: string; copy_template: string }>();
  for (const ep of todayEps.results) {
    const lang =
      normalizeLanguage(ep.language) ||
      normalizeLanguage(detectLanguage(ep.title, ep.copy_template || ep.promo_copy || ""));
    usedByLang.set(lang, (usedByLang.get(lang) ?? 0) + 1);
  }

  const languages: AutoSelectLanguageQuota[] = Array.from(byLanguage.entries())
    .map(([language, entry]) => {
      const dailyPosts = Math.round((entry.posts / days) * 10) / 10;
      const quota = entry.posts > 0 ? Math.max(1, Math.ceil(entry.posts / days / 3)) : 0;
      const usedToday = usedByLang.get(language) ?? 0;
      return {
        language,
        pages: entry.pages.size,
        seven_day_posts: entry.posts,
        daily_posts: dailyPosts,
        quota,
        used_today: usedToday,
        remaining: Math.max(0, quota - usedToday),
      };
    })
    .sort((a, b) => b.pages - a.pages || a.language.localeCompare(b.language));

  const totalSevenDayPosts = languages.reduce((sum, x) => sum + x.seven_day_posts, 0);
  return {
    window_days: days,
    episodes_per_drama: 3,
    total_daily_posts: Math.round((totalSevenDayPosts / days) * 10) / 10,
    total_quota: languages.reduce((sum, x) => sum + x.quota, 0),
    languages,
  };
}

/** 历史剧回收站：入库超过 3 个月、全平台无点击/无互动、且没有待发任务或计划的剧自动移入回收站。 */
export async function recycleStaleEpisodes(db: D1Database, minAgeDays = 90): Promise<number> {
  const cutoff = new Date(Date.now() + 8 * 3600_000 - minAgeDays * 86400_000)
    .toISOString()
    .slice(0, 19);
  const rows = await db
    .prepare(
      "SELECT e.id FROM episodes e WHERE e.status='active' AND e.created_at < ?" +
        " AND NOT EXISTS (SELECT 1 FROM clicks k JOIN links l ON l.id=k.link_id WHERE l.episode_id=e.id)" +
        " AND NOT EXISTS (SELECT 1 FROM post_metrics m JOIN posts p ON p.id=m.post_id" +
        "   WHERE p.episode_id=e.id AND (m.views>0 OR m.likes>0 OR m.comments>0 OR m.shares>0))" +
        " AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.episode_id=e.id" +
        "   AND p.status IN ('draft','processing','failed'))" +
        " AND NOT EXISTS (SELECT 1 FROM plans pl WHERE pl.episode_id=e.id AND pl.status<>'published')",
    )
    .bind(cutoff)
    .all<{ id: number }>();
  if (!rows.results.length) return 0;
  const now = nowTs();
  const stmts = rows.results.map((r) =>
    db.prepare("UPDATE episodes SET status='recycled', recycled_at=? WHERE id=? AND status='active'").bind(now, r.id),
  );
  await db.batch(stmts);
  return stmts.length;
}

/** 每 6 小时最多自动检查一次回收站；管理员手动检查时传 force。 */
export async function maybeRecycleStaleEpisodes(db: D1Database, force = false): Promise<number> {
  const key = "recycle_check";
  const now = Date.now();
  if (!force) {
    const row = await db
      .prepare("SELECT value FROM system_state WHERE key=?")
      .bind(key)
      .first<{ value: string }>();
    const last = Number(row?.value ?? 0);
    if (Number.isFinite(last) && last > 0 && now - last < 6 * 3600_000) return 0;
  }
  const moved = await recycleStaleEpisodes(db);
  await db
    .prepare(
      "INSERT INTO system_state(key,value,updated_at) VALUES(?,?,?)" +
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
    )
    .bind(key, String(now), nowTs())
    .run();
  return moved;
}

