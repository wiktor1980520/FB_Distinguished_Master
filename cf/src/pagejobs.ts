/** 公共主页自动创建：命名生成、任务排队、建页成功后登记与养号计划。 */
import {
  APP_URL,
  Account,
  DEFAULT_PLAN_SLOTS,
  DEFAULT_PLAN_STAGES,
  Episode,
  ensureLink,
  ensurePlanTemplates,
  normalizeLanguage,
  nowTs,
  todayStr,
} from "./data";
import {
  MAX_MACHINE_PAGES,
  MAX_PAGES_PER_PROFILE,
  checkPageJobMachineCapacity,
  listPublishMachines,
  profilePageAllowance,
} from "./machine_limits";

/** 新建主页统一使用的分类与时区。 */
export const PAGE_CATEGORY = "Reels creator";
export const PAGE_TZ = "America/New_York";

/**
 * 各语言主页创建时的本地化档案：城市、浏览器/FB locale、市场时区。
 * 建页主体（名称/简介/头像/封面）按个人号语言生成，城市等创建参数也跟着语言走；
 * 后续接入「机器所在国家 → 语言/指纹」时可直接复用这份档案。
 */
export interface PageLocaleProfile {
  city: string;
  locale: string;
  timezone: string;
}

export const PAGE_LOCALE_PROFILES: Record<string, PageLocaleProfile> = {
  英语: { city: "New York", locale: "en_US", timezone: "America/New_York" },
  繁体中文: { city: "Hong Kong", locale: "zh_TW", timezone: "Asia/Hong_Kong" },
  中文: { city: "Singapore", locale: "zh_CN", timezone: "Asia/Singapore" },
  阿拉伯语: { city: "Dubai", locale: "ar_AR", timezone: "Asia/Dubai" },
  日语: { city: "Tokyo", locale: "ja_JP", timezone: "Asia/Tokyo" },
  西班牙语: { city: "Mexico City", locale: "es_LA", timezone: "America/Mexico_City" },
  韩语: { city: "Seoul", locale: "ko_KR", timezone: "Asia/Seoul" },
  泰语: { city: "Bangkok", locale: "th_TH", timezone: "Asia/Bangkok" },
};

/** 取某语言对应的建页本地化档案；未知语言回落到英语档案。 */
export function pageLocaleFor(language: string | null | undefined): PageLocaleProfile & { language: string } {
  const lang = normalizeLanguage(language) || "英语";
  const profile = PAGE_LOCALE_PROFILES[lang] ?? PAGE_LOCALE_PROFILES["英语"];
  return { language: lang, ...profile };
}

/** 客户端/服务端临时兜底名，不是 FB 真实主页名；不能当作真实名称写库或覆盖真实名称。 */
const PLACEHOLDER_PAGE_NAME_RE =
  /^(?:个人主页|我的个人主页|FB\s*个人号|FB账号|FB账号\s*\d+|我的\s*Facebook\s*(?:个人)?主页|未识别主页(?:名)?|待识别主页名)\s*\d*$/i;

// Facebook 顶部导航/无障碍提示文案，不是主页名称
const UI_NOISE_PAGE_NAME_RE =
  /^(?:unread\s+|new\s+|other\s+)?notifications?\b|notifications?\s+on\s+other\s+profiles|未讀通知|未读通知|新通知|通知設定|通知设置/i;

export function isPlaceholderPageName(raw: string | null | undefined): boolean {
  const text = (raw ?? "").trim();
  if (!text) return true;
  return PLACEHOLDER_PAGE_NAME_RE.test(text) || UI_NOISE_PAGE_NAME_RE.test(text);
}

/** 清洗客户端回报的真实主页名；占位名/界面文案返回空串，由调用方回退到任务名。 */
export function cleanReportedPageName(raw: string | null | undefined): string {
  const text = (raw ?? "").replace(/\s+/g, " ").trim();
  if (!text || isPlaceholderPageName(text)) return "";
  if (text.startsWith("管理") || text.endsWith("專頁")) return "";
  return text.slice(0, 120);
}
// 新主页冷启动养号期：创建后先静养 24–48 小时再开始排期，避免刚建页就发内容触发风控
const WARMUP_MIN_HOURS = 24;
const WARMUP_MAX_HOURS = 48;
const MAX_ATTEMPTS = 3;
const MACHINE_DAILY_PAGES = 3;
const DAILY_PER_ACCOUNT = 1;
const MAX_AUTO_PAGES_PER_PROFILE = MAX_PAGES_PER_PROFILE;

export interface PageJob {
  id: number;
  user_id: number;
  account_id: number;
  name: string;
  category: string;
  bio: string;
  language: string;
  status: string;
  attempts: number;
  error: string;
  page_url: string;
  verify_note: string;
  created_at: string;
  updated_at: string;
}

export interface PageJobRow extends PageJob {
  account_name: string;
  account_page_url: string | null;
}

interface PageLanguageTemplate {
  order: "adj_noun" | "noun_adj";
  join: string;
  adj: string[];
  noun: string[];
  suffix: string[];
  bio: string[];
  watchLabel: string;
}

const PAGE_LANGUAGE_TEMPLATES: Record<string, PageLanguageTemplate> = {
  英语: {
    order: "adj_noun",
    join: " ",
    adj: [
      "Midnight",
      "Golden",
      "Velvet",
      "Neon",
      "Secret",
      "Whisper",
      "Crimson",
      "Lunar",
      "Urban",
      "Wild",
      "Silent",
      "Amber",
    ],
    noun: [
      "Drama Hub",
      "Reel Stories",
      "Short Drama",
      "Story Room",
      "Episode Box",
      "Binge Corner",
      "Series Club",
      "Drama Daily",
    ],
    suffix: ["", "", "", "TV", "Official", "HQ"],
    bio: [
      "Daily short drama clips and full episodes. New drops every day.",
      "Binge-worthy short dramas, updated daily. Full episodes inside.",
      "Romance, secrets and twists — new short drama episodes every day.",
    ],
    watchLabel: "Watch full series:",
  },
  阿拉伯语: {
    order: "noun_adj",
    join: " ",
    adj: ["الليل", "الذهبية", "السرية", "الملكية", "المثيرة", "الغامضة", "المشرقة", "الأرجوانية"],
    noun: ["دراما", "قصص", "حكايات", "مسلسلات", "مشاهد"],
    suffix: ["", " TV", " Official", " HQ"],
    bio: [
      "مقاطع دراما قصيرة يومية وحلقات كاملة. جديد كل يوم.",
      "قصص قصيرة مشوقة تُحدّث يومياً. الحلقات الكاملة بالداخل.",
      "رومانسية وأسرار ومفاجآت — حلقات دراما قصيرة جديدة كل يوم.",
    ],
    watchLabel: "شاهد المسلسل الكامل:",
  },
  繁体中文: {
    order: "adj_noun",
    join: "",
    adj: ["午夜", "黃金", "絲絨", "霓虹", "秘密", "低語", "緋紅", "月光", "都市", "野生", "寂靜", "琥珀"],
    noun: ["短劇", "劇場", "故事館", "劇集社", "追劇站", "短劇社"],
    suffix: ["", "", "TV", "Official", "HQ"],
    bio: [
      "每日精選海外短劇片段與完整劇集，天天更新。",
      "精選熱門短劇，每日更新，完整劇集都在這裡。",
      "愛情、秘密與反轉，每天都有新的短劇集數。",
    ],
    watchLabel: "觀看完整劇集：",
  },
  中文: {
    order: "adj_noun",
    join: "",
    adj: ["午夜", "黄金", "丝绒", "霓虹", "秘密", "低语", "绯红", "月光", "都市", "野生", "寂静", "琥珀"],
    noun: ["短剧", "剧场", "故事馆", "剧集社", "追剧站", "短剧社"],
    suffix: ["", "", "TV", "Official", "HQ"],
    bio: [
      "每日精选海外短剧片段与完整剧集，天天更新。",
      "精选热门短剧，每日更新，完整剧集都在这里。",
      "爱情、秘密与反转，每天都有新的短剧集数。",
    ],
    watchLabel: "观看完整剧集：",
  },
  西班牙语: {
    order: "adj_noun",
    join: " ",
    adj: ["Medianoche", "Dorado", "Terciopelo", "Neón", "Secreto", "Susurro", "Carmesí", "Lunar", "Urbano", "Salvaje"],
    noun: ["Drama Hub", "Historias", "Cortos", "Sala de Series", "Club de Series", "Drama Diario"],
    suffix: ["", "", "TV", "Official", "HQ"],
    bio: [
      "Clips diarios de dramas cortos y episodios completos. Nuevos estrenos cada día.",
      "Dramas cortos adictivos, actualizados a diario. Episodios completos dentro.",
      "Romance, secretos y giros: nuevos episodios de drama corto cada día.",
    ],
    watchLabel: "Ver serie completa:",
  },
  日语: {
    order: "adj_noun",
    join: "",
    adj: ["毎日", "厳選", "人気", "新着", "深夜", "秘密の", "ゴールデン", "ネオン"],
    noun: ["ショートドラマ", "ドラマハブ", "ストーリールーム", "シリーズクラブ", "ドラマ劇場"],
    suffix: ["", "", " TV", " Official", " HQ"],
    bio: [
      "毎日更新のショートドラマ切り抜きと完全版。新作続々配信。",
      "人気のショートドラマを毎日お届け。完全版はこちら。",
      "恋愛、秘密、どんでん返し。毎日新しいショートドラマを配信。",
    ],
    watchLabel: "完全版はこちら：",
  },
  韩语: {
    order: "adj_noun",
    join: " ",
    adj: ["자정", "골든", "벨벳", "네온", "비밀", "속삭임", "크림슨", "달빛", "도시", "와일드"],
    noun: ["드라마 허브", "숏드라마", "스토리룸", "시리즈 클럽", "에피소드 박스"],
    suffix: ["", "", " TV", " Official", " HQ"],
    bio: [
      "매일 업데이트되는 인기 숏드라마 클립과 전편. 새로운 에피소드가 매일 올라옵니다.",
      "중독성 있는 숏드라마를 매일 만나보세요. 전편은 안에 있습니다.",
      "로맨스, 비밀, 반전 — 매일 새로운 숏드라마가 올라옵니다.",
    ],
    watchLabel: "전편 보기:",
  },
  泰语: {
    order: "adj_noun",
    join: " ",
    adj: ["เที่ยงคืน", "ทองคำ", "กำมะหยี่", "นีออน", "ลับ", "กระซิบ", "แดงฉาน", "จันทรา", "เมือง", "ป่า"],
    noun: ["ดราม่าฮับ", "เรื่องสั้น", "ห้องเรื่องเล่า", "คลับซีรีส์", "กล่องตอน"],
    suffix: ["", "", " TV", " Official", " HQ"],
    bio: [
      "คลิปดราม่าสั้นและตอนเต็มอัปเดตทุกวัน เรื่องใหม่ทุกวัน",
      "ดราม่าสั้นน่าติดตาม อัปเดตทุกวัน ตอนเต็มอยู่ในนี้",
      "ความรัก ความลับ และจุดพลิกผัน ตอนใหม่ทุกวัน",
    ],
    watchLabel: "ดูเรื่องเต็ม:",
  },
};

const pick = <T,>(list: T[]): T => list[Math.floor(Math.random() * list.length)];

function pageTemplateFor(language: string | null | undefined): PageLanguageTemplate {
  return PAGE_LANGUAGE_TEMPLATES[normalizeLanguage(language)] ?? PAGE_LANGUAGE_TEMPLATES["英语"];
}

/** 按主页语言生成全局唯一的名称、分类与简介（名称与历史任务、现有账号都不冲突）。 */
export async function generatePageIdentity(
  db: D1Database,
  userId: number,
  language = "英语",
): Promise<{ name: string; category: string; bio: string; language: string }> {
  const lang = normalizeLanguage(language) || "英语";
  const tpl = pageTemplateFor(lang);
  const bio = `${pick(tpl.bio)} ${tpl.watchLabel} ${APP_URL}`;
  for (let i = 0; i < 24; i++) {
    const suffix = pick(tpl.suffix);
    const a = pick(tpl.adj);
    const n = pick(tpl.noun);
    const base = tpl.order === "noun_adj" ? `${n}${tpl.join}${a}` : `${a}${tpl.join}${n}`;
    const name = `${base}${suffix ? `${tpl.join === "" ? " " : " "}${suffix.trim()}` : ""}`.trim();
    const dupJob = await db.prepare("SELECT 1 AS x FROM page_jobs WHERE name=?")
      .bind(name)
      .first();
    if (dupJob) continue;
    const dupAccount = await db
      .prepare("SELECT 1 AS x FROM accounts WHERE user_id=? AND lower(name)=lower(?)")
      .bind(userId, name)
      .first();
    if (dupAccount) continue;
    return { name, category: PAGE_CATEGORY, bio, language: lang };
  }
  const fallback = `Drama Hub ${lang === "英语" ? "" : `${lang} `}${Date.now().toString(36).slice(-4).toUpperCase()}`.trim();
  return { name: fallback, category: PAGE_CATEGORY, bio, language: lang };
}

/**
 * 给「已登录个人号」排队建页任务。
 * 约束：全天 0-24 点自动排期、每台机器每天最多 3 个、单账号每天最多 1 个、每个个人号累计最多自动建 3 个主页（超出只能手动触发）、暂停期内不建。
 */
export async function ensurePageJobs(db: D1Database, userId: number): Promise<number> {
  const now = nowTs();
  const today = todayStr();

  const usedRows = await db
    .prepare(
      "SELECT COALESCE(a.machine,'') AS machine, COUNT(*) AS c FROM page_jobs j" +
        " JOIN accounts a ON a.id=j.account_id" +
        " WHERE j.user_id=? AND date(j.created_at)=? GROUP BY COALESCE(a.machine,'')",
    )
    .bind(userId, today)
    .all<{ machine: string; c: number }>();
  const machineUsed = new Map<string, number>();
  for (const u of usedRows.results) machineUsed.set(u.machine, Number(u.c ?? 0));

  // 每台机器有效主页 + 建页中任务占位不能超过 21
  const machineCaps = new Map(
    (await listPublishMachines(db, userId)).map((cap) => [cap.machine, cap]),
  );

  const rows = await db
    .prepare(
      "SELECT a.id, a.name, COALESCE(a.machine,'') AS machine, a.language" +
        " FROM accounts a WHERE a.user_id=? AND a.platform='facebook_profile' AND a.status='active'" +
        " AND a.page_auto=1" +
        " AND (a.page_block_until='' OR datetime(a.page_block_until)<=datetime(?))" +
        " AND NOT EXISTS (SELECT 1 FROM page_jobs j WHERE j.account_id=a.id" +
        " AND j.status IN ('queued','creating','verify_required'))" +
        " AND (SELECT COUNT(*) FROM accounts p WHERE p.user_id=a.user_id" +
        " AND p.platform IN ('facebook','facebook_page') AND p.status='active'" +
        " AND p.source_account_id=a.id)" +
        " < ?" +
        " ORDER BY a.id",
    )
    .bind(userId, now, MAX_AUTO_PAGES_PER_PROFILE)
    .all<{ id: number; name: string; machine: string; language: string | null }>();

  let created = 0;
  for (const account of rows.results) {
    const machine = account.machine || "";
    if ((machineUsed.get(machine) ?? 0) >= MACHINE_DAILY_PAGES) continue;
    const cap = machineCaps.get(machine);
    if (!cap) continue;
    if (cap.pages + cap.pending_jobs >= MAX_MACHINE_PAGES) continue;
    const mine = await db
      .prepare("SELECT COUNT(*) AS c FROM page_jobs WHERE account_id=? AND date(created_at)=?")
      .bind(account.id, today)
      .first<{ c: number }>();
    if (Number(mine?.c ?? 0) >= DAILY_PER_ACCOUNT) continue;
    const language = normalizeLanguage(account.language) || "英语";
    const identity = await generatePageIdentity(db, userId, language);
    const res = await db
      .prepare(
        "INSERT OR IGNORE INTO page_jobs(user_id,account_id,name,category,bio,language,status," +
          "attempts,error,page_url,verify_note,created_at,updated_at)" +
          " VALUES(?,?,?,?,?,?,'queued',0,'','','',?,?)",
      )
      .bind(
        userId,
        account.id,
        identity.name,
        identity.category,
        identity.bio,
        identity.language,
        now,
        now,
      )
      .run();
    if (!res.meta.changes) continue;
    await db
      .prepare("UPDATE accounts SET page_status='queued', page_theme=? WHERE user_id=? AND id=?")
      .bind(identity.name, userId, account.id)
      .run();
    machineUsed.set(machine, (machineUsed.get(machine) ?? 0) + 1);
    cap.pending_jobs += 1;
    created += 1;
  }
  return created;
}

/** 下发待执行的建页任务：只取本机绑定的账号，取到即置为 creating（30 分钟后可被重新领取）。 */
export async function takePageJobs(
  db: D1Database,
  userId: number,
  machine: string,
  limit: number,
): Promise<PageJobRow[]> {
  const now = nowTs();
  const stale = new Date(Date.now() + 8 * 3600_000 - 30 * 60_000)
    .toISOString()
    .slice(0, 19)
    .replace("T", " ");
  const rows = await db
    .prepare(
      "SELECT j.*, a.name AS account_name, a.page_url AS account_page_url" +
        " FROM page_jobs j JOIN accounts a ON a.id=j.account_id" +
        " WHERE j.user_id=? AND a.status='active'" +
        " AND (a.page_block_until='' OR a.page_block_until IS NULL OR datetime(a.page_block_until)<=datetime(?))" +
        " AND (a.machine=? OR (COALESCE(a.machine,'')='' AND a.assigned_machine=?))" +
        " AND (j.status='queued' OR (j.status='creating' AND datetime(j.updated_at)<datetime(?)))" +
        " ORDER BY j.id LIMIT ?",
    )
    .bind(userId, now, machine, machine, stale, limit)
    .all<PageJobRow>();
  for (const row of rows.results) {
    await db
      .prepare("UPDATE page_jobs SET status='creating', updated_at=? WHERE id=? AND user_id=?")
      .bind(now, row.id, userId)
      .run();
  }
  return rows.results;
}

/** 手动提交一条建页任务（接口与页面共用）。 */
export async function createPageJob(
  db: D1Database,
  userId: number,
  accountId: number,
  languageOverride = "",
): Promise<{ ok: boolean; id?: number; deduped?: boolean; error?: string }> {
  const account = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(userId, accountId)
    .first<Account>();
  if (!account) return { ok: false, error: "账号不存在" };
  if (account.platform !== "facebook_profile") {
    return { ok: false, error: "只有个人主页账号可以创建公共主页" };
  }
  if (account.status !== "active") {
    return { ok: false, error: "个人号未启用，不能创建主页" };
  }
  const active = await db
    .prepare(
      "SELECT 1 AS x FROM page_jobs WHERE account_id=? AND status IN ('queued','creating','verify_required')",
    )
    .bind(accountId)
    .first();
  if (active) return { ok: true, deduped: true };
  const allowance = await profilePageAllowance(db, userId, accountId);
  if (!allowance.ok) return { ok: false, error: allowance.reason ?? "已达到建页上限" };
  const accountMachine = (account.machine || account.assigned_machine || "").trim();
  const machineCheck = await checkPageJobMachineCapacity(db, userId, accountMachine);
  if (!machineCheck.ok) return { ok: false, error: machineCheck.reason ?? "机器主页容量已满" };
  // 手动建页可以选择目标语言；不选则继承个人号语言（默认英语）。
  const language =
    normalizeLanguage(languageOverride) || normalizeLanguage(account.language) || "英语";
  const identity = await generatePageIdentity(db, userId, language);
  const now = nowTs();
  const res = await db
    .prepare(
      "INSERT OR IGNORE INTO page_jobs(user_id,account_id,name,category,bio,language,status," +
        "attempts,error,page_url,verify_note,created_at,updated_at)" +
        " VALUES(?,?,?,?,?,?,'queued',0,'','','',?,?)",
    )
    .bind(
      userId,
      accountId,
      identity.name,
      identity.category,
      identity.bio,
      identity.language,
      now,
      now,
    )
    .run();
  await db
    .prepare("UPDATE accounts SET page_status='queued', page_theme=? WHERE user_id=? AND id=?")
    .bind(identity.name, userId, accountId)
    .run();
  return { ok: true, id: Number(res.meta.last_row_id ?? 0) };
}

/** 手动重试：把失败/待验证任务放回队列并清零尝试次数。 */
export async function requeuePageJob(
  db: D1Database,
  userId: number,
  jobId: number,
): Promise<boolean> {
  const job = await db
    .prepare("SELECT * FROM page_jobs WHERE user_id=? AND id=?")
    .bind(userId, jobId)
    .first<PageJob>();
  if (!job) return false;
  if (["queued", "creating"].includes(job.status)) return true;
  const now = nowTs();
  await db
    .prepare(
      "UPDATE page_jobs SET status='queued', attempts=0, error='', verify_note='', updated_at=?" +
        " WHERE user_id=? AND id=?",
    )
    .bind(now, userId, jobId)
    .run();
  await db
    .prepare("UPDATE accounts SET page_status='queued', page_block_until='' WHERE user_id=? AND id=?")
    .bind(userId, job.account_id)
    .run();
  return true;
}

/** 取消任务：不再执行，账号回到未建页状态。 */
export async function cancelPageJob(
  db: D1Database,
  userId: number,
  jobId: number,
): Promise<boolean> {
  const job = await db
    .prepare("SELECT * FROM page_jobs WHERE user_id=? AND id=?")
    .bind(userId, jobId)
    .first<PageJob>();
  if (!job) return false;
  await db
    .prepare("UPDATE page_jobs SET status='cancelled', updated_at=? WHERE user_id=? AND id=?")
    .bind(nowTs(), userId, jobId)
    .run();
  await db
    .prepare("UPDATE accounts SET page_status='' WHERE user_id=? AND id=?")
    .bind(userId, job.account_id)
    .run();
  return true;
}

/** 建页成功后：登记公共主页账号、按模板挂养号计划、补齐短链。 */
export async function settlePageCreated(
  db: D1Database,
  userId: number,
  job: PageJob,
  rawUrl: string,
  origin: string,
  actualName = "",
): Promise<Account | null> {
  const url = normalizePageUrl(rawUrl);
  if (!url) return null;
  // 账号显示名优先用客户端从新建 FB 主页读回的真实名称；任务名 job.name 保留，用于重试/记录
  const pageName = cleanReportedPageName(actualName) || job.name;
  const now = nowTs();
  // 新主页启动养号期随机 24–48 小时，既避免刚建页就发内容，也避免所有新页同一时刻开跑
  const warmupHours =
    WARMUP_MIN_HOURS + Math.floor(Math.random() * (WARMUP_MAX_HOURS - WARMUP_MIN_HOURS + 1));
  const warmupUntil = new Date(Date.now() + 8 * 3600_000 + warmupHours * 3600_000)
    .toISOString()
    .slice(0, 19)
    .replace("T", " ");
  const existing = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND lower(page_url)=lower(?)")
    .bind(userId, url)
    .first<Account>();
  let accountId = existing?.id ?? 0;
  if (existing) {
    await db
      .prepare(
        "UPDATE accounts SET name=?, status='active', page_status='warming', page_theme=?," +
          " warmup_until=?, source_account_id=?, language=? WHERE user_id=? AND id=?",
      )
      .bind(
        pageName,
        job.name,
        warmupUntil,
        job.account_id,
        normalizeLanguage(job.language) || "英语",
        userId,
        existing.id,
      )
      .run();
  } else {
    const res = await db
      .prepare(
        "INSERT INTO accounts(user_id,platform,name,handle,page_url,external_id,access_token," +
          "status,note,created_at,page_status,page_theme,warmup_until,source_account_id,language)" +
          " VALUES(?,'facebook',?,'',?,'','','active',?,?,'warming',?,?,?,?)",
      )
      .bind(
        userId,
        pageName,
        url,
        `自动创建于个人号 #${job.account_id}`,
        now,
        job.name,
        warmupUntil,
        job.account_id,
        normalizeLanguage(job.language) || "英语",
      )
      .run();
    accountId = Number(res.meta.last_row_id);
  }
  const account = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(userId, accountId)
    .first<Account>();
  if (!account) return null;

  const template = await defaultPlanTemplate(db, userId);
  await db
    .prepare(
      "INSERT OR IGNORE INTO account_plans(user_id,account_id,status,start_date,stages," +
        "daily_slots,timezone,template_id,cursor_index,last_generated,note,created_at,updated_at)" +
        " VALUES(?,?,'active',?,?,?,?,?,0,'','',?,?)",
    )
    .bind(
      userId,
      account.id,
      todayStr(),
      template.stages,
      template.slots,
      template.timezone,
      template.id,
      now,
      now,
    )
    .run();

  const episodes = await db
    .prepare(
      "SELECT e.* FROM episodes e JOIN user_drama_links ul ON ul.episode_id=e.id AND ul.user_id=?" +
        " WHERE e.status='active' AND (COALESCE(ul.promo_url,'')<>'' OR COALESCE(ul.app_url,'')<>'') ORDER BY e.id",
    )
    .bind(userId)
    .all<Episode>();
  for (const episode of episodes.results) {
    await ensureLink(db, account, episode, "episode", origin);
    await ensureLink(db, account, episode, "app", origin);
  }
  return account;
}

/** 新主页沿用账号默认运营计划模板（「默认计划（全部剧集）」），没有模板时自动补建。 */
async function defaultPlanTemplate(
  db: D1Database,
  userId: number,
): Promise<{ id: number; stages: string; slots: string; timezone: string }> {
  const templates = await ensurePlanTemplates(db, userId);
  const first = templates[0];
  if (!first) {
    return { id: 0, stages: DEFAULT_PLAN_STAGES, slots: DEFAULT_PLAN_SLOTS, timezone: PAGE_TZ };
  }
  const row = await db
    .prepare("SELECT id,stages,daily_slots,timezone FROM plan_templates WHERE user_id=? AND id=?")
    .bind(userId, first.id)
    .first<{ id: number; stages: string; daily_slots: string; timezone: string }>();
  return {
    id: row?.id ?? first.id,
    stages: row?.stages ?? first.stages,
    slots: row?.daily_slots ?? first.daily_slots,
    timezone: row?.timezone || PAGE_TZ,
  };
}

/** 主页 URL 归一化：profile.php 只保留 id，其余去掉查询串。 */
export function normalizePageUrl(raw: string): string {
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

/** 建页失败/验证后的处理：可重试则保持原主页名称重排，超限则暂停该账号建页。 */
export async function retryPageJob(
  db: D1Database,
  userId: number,
  job: PageJob,
  reason: string,
  blockHours: number,
): Promise<{ retried: boolean; blocked: boolean }> {
  const now = nowTs();
  const attempts = Number(job.attempts ?? 0) + 1;
  if (attempts >= MAX_ATTEMPTS) {
    await db
      .prepare("UPDATE page_jobs SET status='failed', attempts=?, error=?, updated_at=? WHERE id=?")
      .bind(attempts, reason.slice(0, 300), now, job.id)
      .run();
    await db
      .prepare("UPDATE accounts SET page_status='paused', page_block_until=? WHERE user_id=? AND id=?")
      .bind(plusHours(blockHours), userId, job.account_id)
      .run();
    return { retried: false, blocked: true };
  }
  // 重试保持原主页名称/简介/语言，不再重新随机名称，避免重试后名称漂移
  await db
    .prepare(
      "UPDATE page_jobs SET status='queued', attempts=?, error=?," +
        " verify_note='', updated_at=? WHERE id=? AND user_id=?",
    )
    .bind(attempts, reason.slice(0, 300), now, job.id, userId)
    .run();
  await db
    .prepare("UPDATE accounts SET page_status='queued', page_theme=? WHERE user_id=? AND id=?")
    .bind(job.name, userId, job.account_id)
    .run();
  return { retried: true, blocked: false };
}

/** 北京时间字符串偏移若干小时。 */
function plusHours(hours: number): string {
  return new Date(Date.now() + 8 * 3600_000 + hours * 3600_000)
    .toISOString()
    .slice(0, 19)
    .replace("T", " ");
}

/** 北京时间字符串偏移若干分钟（建页频率限制冷却用）。 */
export function plusMinutes(minutes: number): string {
  return new Date(Date.now() + 8 * 3600_000 + minutes * 60_000)
    .toISOString()
    .slice(0, 19)
    .replace("T", " ");
}
