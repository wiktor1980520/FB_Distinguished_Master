/** 发布机器容量与接入节奏限制：每台最多 7 个个人号、21 个活跃主页、每天新接 1 个个人号。 */
import { nowTs, todayStr } from "./data";

export const MAX_MACHINE_PAGES = 21;
export const MAX_MACHINE_PROFILES = 7;
export const MAX_PAGES_PER_PROFILE = 3;
export const MAX_NEW_PROFILES_PER_DAY = 1;
export const MACHINE_ONLINE_MS = 10 * 60_000;

export const PROFILE_COUNTED_STATUSES = ["pending", "provisioning", "active"] as const;

export interface MachineCapacity {
  machine: string;
  online: boolean;
  last_seen_at: string;
  profiles: number;
  pages: number;
  pending_jobs: number;
  intake_today: number;
}

export interface CapacityCheckResult {
  ok: boolean;
  reason?: string;
}

/** 读取当前用户的发布机器（role=publish）及其容量占用；选剧程序不计入分配。 */
export async function listPublishMachines(
  db: D1Database,
  userId: number,
): Promise<MachineCapacity[]> {
  const clients = await db
    .prepare(
      "SELECT c.machine, c.last_seen_at, c.role AS client_role, cs.role AS status_role," +
        " cs.updated_at AS status_at" +
        " FROM clients c LEFT JOIN client_status cs ON cs.client_id=c.id" +
        " WHERE c.user_id=? ORDER BY c.machine",
    )
    .bind(userId)
    .all<{
      machine: string;
      last_seen_at: string | null;
      client_role: string | null;
      status_role: string | null;
      status_at: string | null;
    }>();

  const profiles = await db
    .prepare(
      "SELECT CASE WHEN COALESCE(assigned_machine,'')<>'' THEN assigned_machine ELSE COALESCE(machine,'') END AS m," +
        " COUNT(*) AS c FROM accounts WHERE user_id=? AND platform='facebook_profile'" +
        " AND status IN ('pending','provisioning','active') GROUP BY m",
    )
    .bind(userId)
    .all<{ m: string; c: number }>();
  const profileMap = new Map<string, number>();
  for (const row of profiles.results) {
    if (row.m) profileMap.set(row.m, Number(row.c ?? 0));
  }

  const pages = await db
    .prepare(
      "SELECT COALESCE(machine,'') AS m, COUNT(*) AS c FROM accounts" +
        " WHERE user_id=? AND platform IN ('facebook','facebook_page') AND status='active'" +
        " GROUP BY COALESCE(machine,'')",
    )
    .bind(userId)
    .all<{ m: string; c: number }>();
  const pageMap = new Map<string, number>();
  for (const row of pages.results) {
    if (row.m) pageMap.set(row.m, Number(row.c ?? 0));
  }

  const jobs = await db
    .prepare(
      "SELECT COALESCE(CASE WHEN COALESCE(a.machine,'')<>'' THEN a.machine ELSE COALESCE(a.assigned_machine,'') END,'') AS m," +
        " COUNT(*) AS c FROM page_jobs j JOIN accounts a ON a.id=j.account_id AND a.user_id=j.user_id" +
        " WHERE j.user_id=? AND j.status IN ('queued','creating','verify_required') GROUP BY m",
    )
    .bind(userId)
    .all<{ m: string; c: number }>();
  const jobMap = new Map<string, number>();
  for (const row of jobs.results) {
    if (row.m) jobMap.set(row.m, Number(row.c ?? 0));
  }

  const intake = await db
    .prepare(
      "SELECT machine, COUNT(DISTINCT account_id) AS c FROM machine_intake_log" +
        " WHERE user_id=? AND intake_date=? GROUP BY machine",
    )
    .bind(userId, todayStr())
    .all<{ machine: string; c: number }>();
  const intakeMap = new Map<string, number>();
  for (const row of intake.results) {
    intakeMap.set(row.machine, Number(row.c ?? 0));
  }

  const cutoff = Date.now() - MACHINE_ONLINE_MS;
  const out: MachineCapacity[] = [];
  for (const row of clients.results) {
    const role = (row.status_role || row.client_role || "publish").trim() || "publish";
    if (role === "pull") continue;
    const seenCandidates = [row.last_seen_at, row.status_at]
      .map((v) => Date.parse(v || ""))
      .filter((n) => Number.isFinite(n));
    const lastSeenMs = seenCandidates.length ? Math.max(...seenCandidates) : 0;
    out.push({
      machine: row.machine,
      online: lastSeenMs >= cutoff,
      last_seen_at: row.status_at || row.last_seen_at || "",
      profiles: profileMap.get(row.machine) ?? 0,
      pages: pageMap.get(row.machine) ?? 0,
      pending_jobs: jobMap.get(row.machine) ?? 0,
      intake_today: intakeMap.get(row.machine) ?? 0,
    });
  }
  return out;
}

export async function getPublishMachineCapacity(
  db: D1Database,
  userId: number,
  machine: string,
): Promise<MachineCapacity | null> {
  const all = await listPublishMachines(db, userId);
  return all.find((m) => m.machine === machine) ?? null;
}

/** 检查机器是否还能容纳新的个人号（可按需校验在线、容量、今日新接额度）。 */
export function checkMachineCapacity(
  cap: MachineCapacity,
  opts: {
    newProfiles?: number;
    pages?: number;
    requireOnline?: boolean;
    requireIntake?: boolean;
  } = {},
): CapacityCheckResult {
  const newProfiles = opts.newProfiles ?? 1;
  const pages = opts.pages ?? 0;
  const requireOnline = opts.requireOnline ?? true;
  const requireIntake = opts.requireIntake ?? true;
  if (requireOnline && !cap.online) {
    return { ok: false, reason: `机器「${cap.machine}」不在线` };
  }
  if (requireIntake && cap.intake_today >= MAX_NEW_PROFILES_PER_DAY) {
    return {
      ok: false,
      reason: `机器「${cap.machine}」今日新接个人号额度已满（每台每天 ${MAX_NEW_PROFILES_PER_DAY} 个）`,
    };
  }
  if (cap.profiles + newProfiles > MAX_MACHINE_PROFILES) {
    return {
      ok: false,
      reason: `机器「${cap.machine}」活跃个人号已达上限（${cap.profiles}/${MAX_MACHINE_PROFILES}）`,
    };
  }
  if (cap.pages + pages > MAX_MACHINE_PAGES) {
    return {
      ok: false,
      reason: `机器「${cap.machine}」活跃主页容量不足（当前 ${cap.pages} + ${pages} > ${MAX_MACHINE_PAGES}）`,
    };
  }
  return { ok: true };
}

/** 从可用机器中按当前主页数、个人号数最少优先挑选（并列按机器名稳定排序）。 */
export function pickBestMachine(
  caps: MachineCapacity[],
  pagesOfAccount = 0,
): MachineCapacity | null {
  const eligible = caps
    .filter((cap) => checkMachineCapacity(cap, { pages: pagesOfAccount }).ok)
    .sort(
      (a, b) =>
        a.pages - b.pages ||
        a.profiles - b.profiles ||
        a.intake_today - b.intake_today ||
        a.machine.localeCompare(b.machine),
    );
  return eligible[0] ?? null;
}

/** 个人号名下仍有效（active）的主页数量；失效主页不计入容量。 */
export async function activePagesOfProfile(
  db: D1Database,
  userId: number,
  profileId: number,
): Promise<number> {
  if (!profileId) return 0;
  const row = await db
    .prepare(
      "SELECT COUNT(*) AS c FROM accounts WHERE user_id=? AND source_account_id=?" +
        " AND platform IN ('facebook','facebook_page') AND status='active'",
    )
    .bind(userId, profileId)
    .first<{ c: number }>();
  return Number(row?.c ?? 0);
}

/** 记录某台机器当天新接入的个人号；同一账号同机器同一天只记一次。返回是否成功占位。 */
export async function recordMachineIntake(
  db: D1Database,
  userId: number,
  machine: string,
  accountId: number,
  now = nowTs(),
): Promise<boolean> {
  if (!machine || !accountId) return false;
  const res = await db
    .prepare(
      "INSERT OR IGNORE INTO machine_intake_log(user_id,machine,account_id,intake_date,created_at)" +
        " VALUES(?,?,?,?,?)",
    )
    .bind(userId, machine, accountId, todayStr(), now)
    .run();
  return Number(res.meta.changes ?? 0) > 0;
}

/**
 * 原子占用「今日新接个人号」额度：数据库触发器保证同一台机器每天最多 1 个不同账号。
 * accountId 传 0 用于新账号入库前预占；入库后调用 bindMachineIntakeAccount 回填。
 */
export async function claimMachineIntakeSlot(
  db: D1Database,
  userId: number,
  machine: string,
  accountId: number,
  now = nowTs(),
): Promise<{ ok: boolean; placeholder: boolean }> {
  if (!machine) return { ok: false, placeholder: false };
  const date = todayStr();
  if (accountId > 0) {
    const existing = await db
      .prepare(
        "SELECT id FROM machine_intake_log WHERE user_id=? AND machine=? AND account_id=? AND intake_date=?",
      )
      .bind(userId, machine, accountId, date)
      .first<{ id: number }>();
    if (existing) return { ok: true, placeholder: false };
  }
  const res = await db
    .prepare(
      "INSERT OR IGNORE INTO machine_intake_log(user_id,machine,account_id,intake_date,created_at)" +
        " VALUES(?,?,?,?,?)",
    )
    .bind(userId, machine, accountId, date, now)
    .run();
  if (!Number(res.meta.changes ?? 0)) return { ok: false, placeholder: false };
  return { ok: true, placeholder: accountId === 0 };
}

/** 新账号入库后把预占额度回填到真实账号 ID。 */
export async function bindMachineIntakeAccount(
  db: D1Database,
  userId: number,
  machine: string,
  accountId: number,
): Promise<void> {
  if (!machine || !accountId) return;
  await db
    .prepare(
      "UPDATE machine_intake_log SET account_id=? WHERE user_id=? AND machine=? AND intake_date=? AND account_id=0",
    )
    .bind(accountId, userId, machine, todayStr())
    .run();
}

/** 释放未完成入库的预占额度（例如并发冲突导致分配未落库）。 */
export async function releaseMachineIntakePlaceholder(
  db: D1Database,
  userId: number,
  machine: string,
): Promise<void> {
  if (!machine) return;
  await db
    .prepare(
      "DELETE FROM machine_intake_log WHERE user_id=? AND machine=? AND intake_date=? AND account_id=0",
    )
    .bind(userId, machine, todayStr())
    .run();
}

/** 把待分配池（assigned_machine 为空的 pending 个人号）按当天额度自动分配到可用机器。 */
export async function assignPendingProfiles(
  db: D1Database,
  userId: number,
): Promise<Array<{ accountId: number; machine: string }>> {
  const pending = await db
    .prepare(
      "SELECT a.id FROM accounts a WHERE a.user_id=? AND a.platform='facebook_profile'" +
        " AND a.status='pending' AND COALESCE(a.assigned_machine,'')=''" +
        " AND EXISTS (SELECT 1 FROM fb_credentials cr WHERE cr.user_id=a.user_id AND cr.account_id=a.id)" +
        " ORDER BY a.id",
    )
    .bind(userId)
    .all<{ id: number }>();
  if (!pending.results.length) return [];
  const caps = await listPublishMachines(db, userId);
  const assigned: Array<{ accountId: number; machine: string }> = [];
  for (const row of pending.results) {
    const pagesOfAccount = await activePagesOfProfile(db, userId, row.id);
    let best = pickBestMachine(caps, pagesOfAccount);
    let claimed = false;
    while (best) {
      const claim = await claimMachineIntakeSlot(db, userId, best.machine, row.id);
      if (claim.ok) {
        claimed = true;
        break;
      }
      // 该机器今日额度已被并发占用，标记后尝试下一台
      best.intake_today = Math.max(best.intake_today, MAX_NEW_PROFILES_PER_DAY);
      best = pickBestMachine(caps, pagesOfAccount);
    }
    if (!best || !claimed) continue;
    const res = await db
      .prepare(
        "UPDATE accounts SET assigned_machine=?, last_error='', manual_note=''" +
          " WHERE user_id=? AND id=? AND status='pending' AND COALESCE(assigned_machine,'')=''",
      )
      .bind(best.machine, userId, row.id)
      .run();
    if (!Number(res.meta.changes ?? 0)) {
      // 账号已被并发分配；释放刚占用的额度（同一账号重复占位无副作用）
      await db
        .prepare(
          "DELETE FROM machine_intake_log WHERE user_id=? AND machine=? AND account_id=? AND intake_date=?",
        )
        .bind(userId, best.machine, row.id, todayStr())
        .run();
      continue;
    }
    best.profiles += 1;
    best.pages += pagesOfAccount;
    best.intake_today += 1;
    assigned.push({ accountId: row.id, machine: best.machine });
  }
  return assigned;
}

/** 建页前检查个人号当天建页次数与名下有效主页数。 */
export async function profilePageAllowance(
  db: D1Database,
  userId: number,
  profileId: number,
): Promise<CapacityCheckResult> {
  const pages = await activePagesOfProfile(db, userId, profileId);
  if (pages >= MAX_PAGES_PER_PROFILE) {
    return {
      ok: false,
      reason: `该个人号最多创建 ${MAX_PAGES_PER_PROFILE} 个主页（当前有效 ${pages} 个）`,
    };
  }
  const createdToday = await db
    .prepare("SELECT COUNT(*) AS c FROM page_jobs WHERE user_id=? AND account_id=? AND date(created_at)=?")
    .bind(userId, profileId, todayStr())
    .first<{ c: number }>();
  if (Number(createdToday?.c ?? 0) >= 1) {
    return { ok: false, reason: "同一账号每天最多新建 1 个主页（今日已建/已尝试）" };
  }
  return { ok: true };
}

/** 机器主页容量（有效主页 + 建页中任务占位）是否还能再排一个建页任务。 */
export async function checkPageJobMachineCapacity(
  db: D1Database,
  userId: number,
  machine: string,
): Promise<CapacityCheckResult> {
  if (!machine) return { ok: false, reason: "个人号未绑定机器，无法创建主页" };
  const cap = await getPublishMachineCapacity(db, userId, machine);
  if (!cap) return { ok: false, reason: `机器「${machine}」不存在或不是发布机器` };
  if (cap.pages + cap.pending_jobs >= MAX_MACHINE_PAGES) {
    return {
      ok: false,
      reason: `机器「${machine}」主页容量已满（有效 ${cap.pages} + 建页中 ${cap.pending_jobs} / ${MAX_MACHINE_PAGES}）`,
    };
  }
  return { ok: true };
}
