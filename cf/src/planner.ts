/** Phase 2：用大模型生成当天发布规划（主页 × 剧集 × 时段）。 */
import {
  Plan,
  allowSharedEpisodes,
  detectLanguage,
  episodeScopeSql,
  generatePost,
  normalizeLanguage,
  nowTs,
} from "./data";

interface PlanEnv {
  DB: D1Database;
  ASSETS: R2Bucket;
  AI?: Ai;
}

export interface AiPlanOptions {
  date: string;
  perAccount: number;
  windows: string;
}

export interface AiPlanItem {
  account: string;
  episode: string;
  scheduled_at: string;
  reason: string;
}

export interface AiPlanResult {
  created: number;
  usedAi: boolean;
  warning: string;
  plans: AiPlanItem[];
}

interface AiAssignment {
  account_id: number;
  episode_id: number;
  slot: string;
  reason: string;
}

type Slot = "morning" | "afternoon" | "evening";

const SLOT_ORDER: Slot[] = ["morning", "afternoon", "evening"];
const DEFAULT_WINDOWS = "09:00-12:00,18:00-22:00";
const AI_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast";
// 只有公共主页参与发布规划；个人账号只用于创建公共主页
const PUBLISHABLE = ["facebook"];

function parseWindows(text: string): Array<[number, number]> {
  const out: Array<[number, number]> = [];
  for (const part of (text || "").split(/[,，;；\s]+/)) {
    const m = /^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$/.exec(part);
    if (!m) continue;
    const [sh, sm, eh, em] = m.slice(1).map(Number);
    if (sh > 23 || eh > 24 || sm > 59 || em > 59) continue;
    const start = sh * 60 + sm;
    const end = eh * 60 + em;
    if (end > start) out.push([start, end]);
  }
  out.sort((a, b) => a[0] - b[0]);
  return out;
}

function slotWindow(slot: Slot, windows: Array<[number, number]>): [number, number] {
  if (!windows.length) return [9 * 60, 22 * 60];
  if (windows.length === 1) return windows[0];
  if (slot === "morning") return windows[0];
  if (slot === "evening") return windows[windows.length - 1];
  return windows[Math.min(1, windows.length - 1)];
}

/** 在同一时段内均匀排开，并留出至少 interval 分钟的间隔。 */
function timesInWindow(
  count: number,
  win: [number, number],
  interval: number,
  seed: number,
): number[] {
  const [start, end] = win;
  const span = Math.max(1, end - start);
  const step = count <= 1 ? 0 : Math.max(interval, Math.floor(span / count));
  const jitter = Math.abs(seed * 7) % 11;
  return Array.from({ length: count }, (_, i) => {
    const base = count <= 1 ? start + Math.floor(span / 3) + jitter : start + step * i + 8;
    return Math.min(end - 2, Math.max(start + 1, base + (i % 2 === 0 ? jitter : 0)));
  });
}

function hhmm(minute: number): string {
  return `${String(Math.floor(minute / 60)).padStart(2, "0")}:${String(
    minute % 60,
  ).padStart(2, "0")}`;
}

function extractJson(text: string): unknown {
  const cleaned = (text || "").replace(/```json/gi, "").replace(/```/g, "").trim();
  const start = cleaned.indexOf("{");
  const end = cleaned.lastIndexOf("}");
  const arrayStart = cleaned.indexOf("[");
  const arrayEnd = cleaned.lastIndexOf("]");
  const candidates = [
    start >= 0 && end > start ? cleaned.slice(start, end + 1) : "",
    arrayStart >= 0 && arrayEnd > arrayStart ? cleaned.slice(arrayStart, arrayEnd + 1) : "",
  ];
  for (const raw of candidates) {
    if (!raw) continue;
    try {
      return JSON.parse(raw);
    } catch {
      // 尝试下一个候选片段
    }
  }
  return null;
}

function normalizeAssignments(raw: unknown): AiAssignment[] {
  const list = Array.isArray(raw)
    ? raw
    : raw && typeof raw === "object"
      ? (raw as { plans?: unknown }).plans
      : null;
  if (!Array.isArray(list)) return [];
  const out: AiAssignment[] = [];
  for (const item of list) {
    if (!item || typeof item !== "object") continue;
    const row = item as Record<string, unknown>;
    const accountId = Number(row.account_id);
    const episodeId = Number(row.episode_id);
    if (!Number.isFinite(accountId) || !Number.isFinite(episodeId)) continue;
    const slotRaw = String(row.slot ?? "").toLowerCase();
    const slot: Slot = SLOT_ORDER.includes(slotRaw as Slot) ? (slotRaw as Slot) : "evening";
    out.push({
      account_id: accountId,
      episode_id: episodeId,
      slot,
      reason: String(row.reason ?? "").trim().slice(0, 60),
    });
  }
  return out;
}

async function askAi(env: PlanEnv, prompt: string): Promise<string> {
  if (!env.AI) throw new Error("未绑定 Workers AI");
  const res = (await env.AI.run(AI_MODEL, {
    messages: [
      {
        role: "system",
        content:
          "You are a meticulous short-drama social media distribution planner. " +
          "You always answer with strict JSON only, no markdown and no explanation.",
      },
      { role: "user", content: prompt },
    ],
    temperature: 0.35,
    max_tokens: 2048,
  })) as unknown;
  if (typeof res === "string") return res;
  const obj = res as {
    response?: unknown;
    choices?: Array<{ message?: { content?: unknown } }>;
  };
  // Workers AI 可能返回旧版 {response}，也可能返回 OpenAI 风格 choices[].message.content
  const text =
    typeof obj.response === "string"
      ? obj.response
      : obj.choices?.[0]?.message?.content;
  return typeof text === "string" ? text : "";
}

function buildPrompt(
  date: string,
  perAccount: number,
  accounts: Array<{ id: number; name: string; platform: string; language: string }>,
  episodes: Array<{
    id: number;
    title: string;
    language: string;
    series: string;
    clicks: number;
    snippet: string;
  }>,
): string {
  const target = accounts.length * perAccount;
  const perEpisodeCap = Math.max(
    1,
    Math.ceil(accounts.length / Math.max(1, episodes.length)),
  );
  return [
    `Plan short-drama video publishing for ${date}.`,
    "",
    `Accounts (each can receive at most ${perAccount} assignments):`,
    JSON.stringify(accounts),
    "",
    "Episodes (clicks = historical link clicks; snippet = official copy):",
    JSON.stringify(episodes),
    "",
    "Rules:",
    `1. Return exactly ${target} assignments when possible.`,
    `2. Each account gets at most ${perAccount} assignments; never assign the same episode twice to one account.`,
    `3. Prefer episodes with more clicks, but assign any single episode to at most ${perEpisodeCap} accounts.`,
    "4. HARD LANGUAGE MATCH: if an account has a non-empty language, only assign episodes with the same language; unclassified accounts accept any language.",
    "5. Spread series across accounts; do not assign the same episode to all accounts.",
    '6. slot must be one of "morning", "afternoon", "evening".',
    "7. reason: at most 20 Chinese characters, explaining why this episode fits this account.",
    "",
    'Return only JSON: {"plans":[{"account_id":1,"episode_id":2,"slot":"evening","reason":"高点击剧集"}]}',
  ].join("\n");
}

/** 主入口：生成计划、写入 plans，并直接生成文案 posts。 */
export async function generateAiPlans(
  env: PlanEnv,
  userId: number,
  origin: string,
  opts: AiPlanOptions,
): Promise<AiPlanResult> {
  const date = /^\d{4}-\d{2}-\d{2}$/.test(opts.date) ? opts.date : new Date().toISOString().slice(0, 10);
  const perAccount = Math.max(1, Math.min(Math.floor(opts.perAccount) || 1, 3));
  const windows = parseWindows(opts.windows || DEFAULT_WINDOWS);
  const db = env.DB;

  const accountRows = await db
    .prepare(
      "SELECT id, name, platform, language FROM accounts WHERE user_id=? AND status='active' ORDER BY id",
    )
    .bind(userId)
    .all<{ id: number; name: string; platform: string; language: string | null }>();
  const accounts = accountRows.results.filter((a) => PUBLISHABLE.includes(a.platform));

  const allowShared = await allowSharedEpisodes(db, userId);
  const episodeRows = await db
    .prepare(
      "SELECT e.id, e.title, e.language, e.series_name, COALESCE(NULLIF(e.copy_template,''), e.promo_copy) AS promo_copy," +
        " (SELECT COUNT(*) FROM clicks k JOIN links l ON k.link_id=l.id WHERE l.episode_id=e.id) AS clicks" +
        " FROM episodes e WHERE e.status='active'" +
        " AND COALESCE(e.cover_file,'')<>''" +
        " AND EXISTS (SELECT 1 FROM user_drama_links ul WHERE ul.episode_id=e.id AND ul.user_id=?" +
        "   AND COALESCE(ul.promo_url,'')<>'')" +
        episodeScopeSql("e") +
        " ORDER BY e.id",
    )
    .bind(userId, allowShared ? 1 : 0, userId, userId)
    .all<{
      id: number;
      title: string;
      language: string | null;
      series_name: string | null;
      promo_copy: string | null;
      clicks: number;
    }>();

  if (!accounts.length || !episodeRows.results.length) {
    return { created: 0, usedAi: false, warning: "缺少可用主页或剧集", plans: [] };
  }

  const episodes = episodeRows.results.map((ep) => ({
    id: ep.id,
    title: ep.title,
    language:
      normalizeLanguage(ep.language) ||
      normalizeLanguage(detectLanguage(ep.title, ep.promo_copy ?? "")),
    series: ep.series_name ?? "",
    clicks: ep.clicks,
    snippet: (ep.promo_copy ?? "").replace(/\s+/g, " ").slice(0, 180),
  }));
  const accountLanguage = new Map(
    accounts.map((a) => [a.id, normalizeLanguage(a.language)]),
  );
  const episodeLanguage = new Map(episodes.map((ep) => [ep.id, ep.language]));

  let warning = "";
  let usedAi = false;
  let assignments: AiAssignment[] = [];
  try {
    const text = await askAi(
      env,
      buildPrompt(
        date,
        perAccount,
        accounts.map((a) => ({
          id: a.id,
          name: a.name,
          platform: a.platform,
          language: accountLanguage.get(a.id) || "",
        })),
        episodes,
      ),
    );
    assignments = normalizeAssignments(extractJson(text));
    usedAi = assignments.length > 0;
    if (!usedAi) warning = "AI 返回格式异常，已改用均衡轮换";
  } catch (err) {
    warning = `AI 不可用，已改用均衡轮换（${String(err).slice(0, 80)}）`;
  }

  const accountIds = new Set(accounts.map((a) => a.id));
  const episodeIds = new Set(episodes.map((e) => e.id));
  const valid: AiAssignment[] = [];
  const seen = new Set<string>();
  const perAccountCount = new Map<number, number>();
  for (const item of assignments) {
    if (!accountIds.has(item.account_id) || !episodeIds.has(item.episode_id)) continue;
    const pageLang = accountLanguage.get(item.account_id) || "";
    if (pageLang && episodeLanguage.get(item.episode_id) !== pageLang) continue;
    const key = `${item.account_id}:${item.episode_id}`;
    if (seen.has(key)) continue;
    const count = perAccountCount.get(item.account_id) ?? 0;
    if (count >= perAccount) continue;
    seen.add(key);
    perAccountCount.set(item.account_id, count + 1);
    valid.push(item);
  }

  // 大模型给得不够时，用均衡轮换补齐；补齐也严格遵守主页语言分类。
  const episodeIndexById = new Map(episodes.map((ep, i) => [ep.id, i]));
  for (const account of accounts) {
    const pageLang = accountLanguage.get(account.id) || "";
    const matching = episodes.filter((ep) => !pageLang || ep.language === pageLang);
    if (!matching.length) continue;
    let count = perAccountCount.get(account.id) ?? 0;
    for (let guard = 0; count < perAccount && guard < matching.length * 3; guard++) {
      const ep = matching[(count + guard) % matching.length];
      const key = `${account.id}:${ep.id}`;
      if (seen.has(key)) continue;
      seen.add(key);
      perAccountCount.set(account.id, count + 1);
      valid.push({
        account_id: account.id,
        episode_id: ep.id,
        slot: SLOT_ORDER[(count + guard) % SLOT_ORDER.length],
        reason: "均衡轮换",
      });
      count += 1;
    }
  }

  if (!valid.length) {
    return { created: 0, usedAi, warning: warning || "没有可创建的计划", plans: [] };
  }

  // 同一天同一主页+剧集已存在计划时跳过
  const existingRows = await db
    .prepare(
      "SELECT account_id, episode_id FROM plans WHERE user_id=? AND scheduled_at LIKE ?",
    )
    .bind(userId, date + "%")
    .all<{ account_id: number; episode_id: number }>();
  const byAccount = new Map<number, AiAssignment[]>();
  for (const item of valid) {
    if (existingRows.results.some(
      (r) => r.account_id === item.account_id && r.episode_id === item.episode_id,
    )) continue;
    const list = byAccount.get(item.account_id) ?? [];
    list.push(item);
    byAccount.set(item.account_id, list);
  }

  const accountName = new Map(accounts.map((a) => [a.id, a.name]));
  const episodeTitle = new Map(episodes.map((ep) => [ep.id, ep.title]));
  const createdPlans: Array<{ plan: Plan; item: AiAssignment }> = [];

  let globalSeed = 0;
  for (const [accountId, items] of byAccount) {
    items.sort(
      (a, b) =>
        SLOT_ORDER.indexOf(a.slot as Slot) - SLOT_ORDER.indexOf(b.slot as Slot) ||
        (episodeIndexById.get(a.episode_id) ?? 0) - (episodeIndexById.get(b.episode_id) ?? 0),
    );
    const groups = new Map<Slot, AiAssignment[]>();
    for (const item of items) {
      const slot = SLOT_ORDER.includes(item.slot as Slot) ? (item.slot as Slot) : "evening";
      const list = groups.get(slot) ?? [];
      list.push(item);
      groups.set(slot, list);
    }
    for (const [slot, group] of groups) {
      const win = slotWindow(slot, windows);
      const minutes = timesInWindow(group.length, win, 30, globalSeed + accountId);
      globalSeed += 1;
      group.forEach((item, i) => {
        const scheduledAt = `${date} ${hhmm(minutes[i])}`;
        createdPlans.push({ plan: {
          id: 0,
          user_id: userId,
          episode_id: item.episode_id,
          account_id: accountId,
          platform: accounts.find((a) => a.id === accountId)?.platform ?? "facebook",
          scheduled_at: scheduledAt,
          status: "planned",
          note: item.reason,
          created_at: nowTs(),
        }, item });
      });
    }
  }

  const insert = db.prepare(
    "INSERT INTO plans(user_id,episode_id,account_id,platform,scheduled_at,status,note,created_at)" +
      " VALUES(?,?,?,?,?,?,?,?)",
  );
  const result: AiPlanItem[] = [];
  for (const entry of createdPlans) {
    const p = entry.plan;
    const res = await insert
      .bind(userId, p.episode_id, p.account_id, p.platform, p.scheduled_at, "planned", p.note, nowTs())
      .run();
    const planId = Number(res.meta.last_row_id);
    if (!Number.isFinite(planId)) continue;
    p.id = planId;
    // 立即生成文案，客户端 Agent 可以直接领取
    await generatePost(db, env.ASSETS, p, origin);
    result.push({
      account: accountName.get(p.account_id) ?? String(p.account_id),
      episode: episodeTitle.get(p.episode_id) ?? String(p.episode_id),
      scheduled_at: p.scheduled_at,
      reason: p.note ?? "",
    });
  }

  return { created: result.length, usedAi, warning, plans: result };
}
