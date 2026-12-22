/** 公共主页自动创建：命名生成、任务排队、建页成功后登记与养号计划。 */
import {
  APP_URL,
  Account,
  DEFAULT_PLAN_SLOTS,
  DEFAULT_PLAN_STAGES,
  Episode,
  ensureLink,
  ensurePlanTemplates,
  nowTs,
  todayStr,
} from "./data";

/** 新建主页统一使用的分类与时区。 */
export const PAGE_CATEGORY = "Reels creator";
export const PAGE_TZ = "America/New_York";
const WARMUP_MIN_HOURS = 4;
const WARMUP_MAX_HOURS = 8;
const MAX_ATTEMPTS = 3;
const MACHINE_DAILY_PAGES = 3;
const DAILY_PER_ACCOUNT = 1;
const MAX_AUTO_PAGES_PER_PROFILE = 3;

export interface PageJob {
  id: number;
  user_id: number;
  account_id: number;
  name: string;
  category: string;
  bio: string;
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

const PAGE_ADJ = [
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
];
const PAGE_NOUN = [
  "Drama Hub",
  "Reel Stories",
  "Short Drama",
  "Story Room",
  "Episode Box",
  "Binge Corner",
  "Series Club",
  "Drama Daily",
];
const PAGE_SUFFIX = ["", "", "", "TV", "Official", "HQ"];
const PAGE_BIO = [
  "Daily short drama clips and full episodes. New drops every day.",
  "Binge-worthy short dramas, updated daily. Full episodes inside.",
  "Romance, secrets and twists — new short drama episodes every day.",
];

const pick = <T,>(list: T[]): T => list[Math.floor(Math.random() * list.length)];

/** 生成全局唯一的主页名称、分类与简介（名称与历史任务、现有账号都不冲突）。 */
export async function generatePageIdentity(
  db: D1Database,
  userId: number,
): Promise<{ name: string; category: string; bio: string }> {
  const bio = `${pick(PAGE_BIO)} Watch full series: ${APP_URL}`;
  for (let i = 0; i < 20; i++) {
    const suffix = pick(PAGE_SUFFIX);
    const name = `${pick(PAGE_ADJ)} ${pick(PAGE_NOUN)}${suffix ? ` ${suffix}` : ""}`;
    const dupJob = await db.prepare("SELECT 1 AS x FROM page_jobs WHERE name=?")
      .bind(name)
      .first();
    if (dupJob) continue;
    const dupAccount = await db
      .prepare("SELECT 1 AS x FROM accounts WHERE user_id=? AND lower(name)=lower(?)")
      .bind(userId, name)
      .first();
    if (dupAccount) continue;
    return { name, category: PAGE_CATEGORY, bio };
  }
  const fallback = `Drama Hub ${Date.now().toString(36).slice(-4).toUpperCase()}`;
  return { name: fallback, category: PAGE_CATEGORY, bio };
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

  const rows = await db
    .prepare(
      "SELECT a.id, a.name, COALESCE(a.machine,'') AS machine FROM accounts a" +
        " WHERE a.user_id=? AND a.platform='facebook_profile' AND a.status='active'" +
        " AND a.page_auto=1" +
        " AND (a.page_block_until='' OR datetime(a.page_block_until)<=datetime(?))" +
        " AND NOT EXISTS (SELECT 1 FROM page_jobs j WHERE j.account_id=a.id" +
        " AND j.status IN ('queued','creating','verify_required'))" +
        " AND (SELECT COUNT(*) FROM accounts p WHERE p.user_id=a.user_id" +
        " AND p.platform IN ('facebook','facebook_page') AND p.source_account_id=a.id)" +
        " < ?" +
        " ORDER BY a.id",
    )
    .bind(userId, now, MAX_AUTO_PAGES_PER_PROFILE)
    .all<{ id: number; name: string; machine: string }>();

  let created = 0;
  for (const account of rows.results) {
    const machine = account.machine || "";
    if ((machineUsed.get(machine) ?? 0) >= MACHINE_DAILY_PAGES) continue;
    const mine = await db
      .prepare("SELECT COUNT(*) AS c FROM page_jobs WHERE account_id=? AND date(created_at)=?")
      .bind(account.id, today)
      .first<{ c: number }>();
    if (Number(mine?.c ?? 0) >= DAILY_PER_ACCOUNT) continue;
    const identity = await generatePageIdentity(db, userId);
    const res = await db
      .prepare(
        "INSERT OR IGNORE INTO page_jobs(user_id,account_id,name,category,bio,status," +
          "attempts,error,page_url,verify_note,created_at,updated_at)" +
          " VALUES(?,?,?,?,?,'queued',0,'','','',?,?)",
      )
      .bind(
        userId,
        account.id,
        identity.name,
        identity.category,
        identity.bio,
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
        " AND (a.machine=? OR a.machine IS NULL OR a.machine='')" +
        " AND (j.status='queued' OR (j.status='creating' AND datetime(j.updated_at)<datetime(?)))" +
        " ORDER BY j.id LIMIT ?",
    )
    .bind(userId, machine, stale, limit)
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
): Promise<{ ok: boolean; id?: number; deduped?: boolean; error?: string }> {
  const account = await db
    .prepare("SELECT * FROM accounts WHERE user_id=? AND id=?")
    .bind(userId, accountId)
    .first<Account>();
  if (!account) return { ok: false, error: "账号不存在" };
  if (account.platform !== "facebook_profile") {
    return { ok: false, error: "只有个人主页账号可以创建公共主页" };
  }
  const active = await db
    .prepare(
      "SELECT 1 AS x FROM page_jobs WHERE account_id=? AND status IN ('queued','creating','verify_required')",
    )
    .bind(accountId)
    .first();
  if (active) return { ok: true, deduped: true };
  const identity = await generatePageIdentity(db, userId);
  const now = nowTs();
  const res = await db
    .prepare(
      "INSERT OR IGNORE INTO page_jobs(user_id,account_id,name,category,bio,status," +
        "attempts,error,page_url,verify_note,created_at,updated_at)" +
        " VALUES(?,?,?,?,?,'queued',0,'','','',?,?)",
    )
    .bind(userId, accountId, identity.name, identity.category, identity.bio, now, now)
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
): Promise<Account | null> {
  const url = normalizePageUrl(rawUrl);
  if (!url) return null;
  const now = nowTs();
  // 新主页启动冷却随机 4–8 小时，避免所有新页同一时刻开跑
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
        "UPDATE accounts SET status='active', page_status='warming', page_theme=?," +
          " warmup_until=?, source_account_id=? WHERE user_id=? AND id=?",
      )
      .bind(job.name, warmupUntil, job.account_id, userId, existing.id)
      .run();
  } else {
    const res = await db
      .prepare(
        "INSERT INTO accounts(user_id,platform,name,handle,page_url,external_id,access_token," +
          "status,note,created_at,page_status,page_theme,warmup_until,source_account_id)" +
          " VALUES(?,'facebook',?,'',?,'','','active',?,?,'warming',?,?,?)",
      )
      .bind(
        userId,
        job.name,
        url,
        `自动创建于个人号 #${job.account_id}`,
        now,
        job.name,
        warmupUntil,
        job.account_id,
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
    .prepare("SELECT * FROM episodes WHERE user_id=? ORDER BY id")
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

/** 建页失败/验证后的处理：可重试则换名重排，超限则暂停该账号建页。 */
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
  const identity = await generatePageIdentity(db, userId);
  await db
    .prepare(
      "UPDATE page_jobs SET status='queued', attempts=?, error=?, name=?, bio=?," +
        " verify_note='', updated_at=? WHERE id=? AND user_id=?",
    )
    .bind(attempts, reason.slice(0, 300), identity.name, identity.bio, now, job.id, userId)
    .run();
  await db
    .prepare("UPDATE accounts SET page_status='queued', page_theme=? WHERE user_id=? AND id=?")
    .bind(identity.name, userId, job.account_id)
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
