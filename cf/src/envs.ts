/** 全局浏览器环境注册表：env_id、服务端指纹、迁移冻结与租约。 */
import { nowTs } from "./data";
import { randomToken } from "./auth";

export interface BrowserEnv {
  id: number;
  env_id: string;
  user_id: number;
  account_id: number | null;
  platform: string;
  machine_id: string;
  status: string;
  fingerprint_version: number;
  fingerprint_json: string;
  fingerprint_hash: string;
  egress_region: string;
  timezone: string;
  lease_machine: string;
  lease_token: string;
  lease_until: string;
  created_at: string;
  updated_at: string;
  last_used_at: string;
  refresh_from_source_at?: string;
}

export interface Fingerprint {
  ua: string;
  sw: number;
  sh: number;
  vw: number;
  vh: number;
  tz: string;
  locale: string;
  languages: string[];
  cores: number;
  memory: number;
  glVendor: string;
  glRenderer: string;
  canvas: number;
  color_scheme: string;
}

export interface PublicEnv {
  env_id: string;
  account_id: number | null;
  platform: string;
  machine_id: string;
  status: string;
  fingerprint_version: number;
  fingerprint_json: Fingerprint;
  egress_region: string;
  timezone: string;
  lease_machine: string;
  lease_until: string;
  refresh_from_source_at: string;
}

/** 与 nowTs 同格式（北京时间秒级字符串）偏移若干分钟。 */
export function envTsPlusMinutes(minutes: number): string {
  return new Date(Date.now() + 8 * 3600_000 + minutes * 60_000)
    .toISOString()
    .slice(0, 19)
    .replace("T", " ");
}

export function envPlatformOf(accountPlatform: string): string {
  const p = (accountPlatform || "").trim();
  if (p === "facebook_profile") return "facebook_profile";
  if (p === "facebook" || p === "facebook_page") return "facebook_page";
  return p || "facebook_profile";
}

const UAS = [
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
];
const SCREENS: Array<[number, number, number, number]> = [
  [1920, 1080, 1536, 864],
  [1536, 864, 1280, 720],
  [1440, 900, 1280, 760],
  [1600, 900, 1366, 768],
  [1366, 768, 1280, 720],
];
const WEBGL: Array<[string, string]> = [
  ["Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"],
  ["Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"],
  ["Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)"],
  ["Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"],
  ["Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 580 Series Direct3D11 vs_5_0 ps_5_0, D3D11)"],
];

const REGION_TZ: Record<string, [string, string]> = {
  US: ["US", "America/New_York"],
  "US-EAST": ["US-EAST", "America/New_York"],
  "US-WEST": ["US-WEST", "America/Los_Angeles"],
  CA: ["CA", "America/Toronto"],
  HK: ["HK", "Asia/Hong_Kong"],
  TW: ["TW", "Asia/Taipei"],
  MO: ["MO", "Asia/Macau"],
  SG: ["SG", "Asia/Singapore"],
  JP: ["JP", "Asia/Tokyo"],
  KR: ["KR", "Asia/Seoul"],
  GB: ["GB", "Europe/London"],
  AU: ["AU", "Australia/Sydney"],
  DE: ["DE", "Europe/Berlin"],
  FR: ["FR", "Europe/Paris"],
  NL: ["NL", "Europe/Amsterdam"],
};

/** 把出口地区/时区解析成 (region, timezone)。 */
export function resolveRegionTimezone(
  rawRegion?: string,
  rawTimezone?: string,
): { region: string; timezone: string } {
  const tz = (rawTimezone || "").trim();
  if (tz && /^[A-Za-z_/+-]+$/.test(tz)) {
    const region =
      (rawRegion || "").trim().toUpperCase() ||
      Object.values(REGION_TZ).find((x) => x[1] === tz)?.[0] ||
      "US";
    return { region, timezone: tz };
  }
  const key = (rawRegion || "").trim().toUpperCase().replace(/_/g, "-");
  if (key && REGION_TZ[key]) {
    return { region: REGION_TZ[key][0], timezone: REGION_TZ[key][1] };
  }
  return { region: "US", timezone: "America/New_York" };
}

const randInt = (max: number): number => {
  const buf = new Uint32Array(1);
  crypto.getRandomValues(buf);
  return buf[0] % max;
};

const pick = <T,>(list: T[]): T => list[randInt(list.length)];

const hashText = (text: string): string => {
  let h1 = 0x811c9dc5;
  let h2 = 0x01000193;
  for (let i = 0; i < text.length; i++) {
    const ch = text.charCodeAt(i);
    h1 = (h1 ^ ch) * 16777619;
    h2 = (h2 + ch * (i + 1)) * 2246822519;
    h1 >>>= 0;
    h2 >>>= 0;
  }
  return `${h1.toString(16).padStart(8, "0")}${h2.toString(16).padStart(8, "0")}`;
};

const normalizeFingerprint = (raw: unknown): Fingerprint | null => {
  if (!raw) return null;
  let obj: Record<string, unknown> | null = null;
  if (typeof raw === "string") {
    try {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") obj = parsed as Record<string, unknown>;
    } catch {
      return null;
    }
  } else if (typeof raw === "object") {
    obj = raw as Record<string, unknown>;
  }
  if (!obj) return null;
  const ua = String(obj.ua ?? "").slice(0, 300);
  const tz = String(obj.tz ?? "").slice(0, 80);
  if (!ua || !tz) return null;
  const num = (v: unknown, d: number) => {
    const n = Number(v);
    return Number.isFinite(n) && n > 0 ? Math.round(n) : d;
  };
  const locale = String(obj.locale ?? "en-US").slice(0, 20) || "en-US";
  const languages = Array.isArray(obj.languages)
    ? obj.languages.map((x) => String(x).slice(0, 20)).slice(0, 4)
    : [locale, "en"];
  return {
    ua,
    sw: num(obj.sw, 1920),
    sh: num(obj.sh, 1080),
    vw: num(obj.vw, 1536),
    vh: num(obj.vh, 864),
    tz,
    locale,
    languages,
    cores: num(obj.cores, 8),
    memory: num(obj.memory, 8),
    glVendor: String(obj.glVendor ?? "Google Inc. (Intel)").slice(0, 120),
    glRenderer: String(obj.glRenderer ?? "").slice(0, 240),
    canvas: Number.isFinite(Number(obj.canvas)) ? Number(obj.canvas) % 100000 : randInt(100000),
    color_scheme: obj.color_scheme === "dark" ? "dark" : "light",
  };
};

/** 生成或规范化服务端指纹：新环境随机生成，旧环境按客户端上传的原指纹冻结。 */
export function buildFingerprint(
  envId: string,
  region: string,
  timezone: string,
  legacy?: unknown,
): Fingerprint {
  const fixed = normalizeFingerprint(legacy);
  if (fixed) return fixed;
  const seedBuf = new TextEncoder().encode(`wangpai-env-v1:${envId}:${Date.now()}:${randInt(1e9)}`);
  void seedBuf;
  const [sw, sh, vw, vh] = pick(SCREENS);
  const [glVendor, glRenderer] = pick(WEBGL);
  void region;
  return {
    ua: pick(UAS),
    sw,
    sh,
    vw,
    vh,
    tz: timezone,
    locale: "en-US",
    languages: ["en-US", "en"],
    cores: pick([4, 8, 8, 12, 16]),
    memory: pick([8, 8, 16]),
    glVendor,
    glRenderer,
    canvas: randInt(100000),
    color_scheme: pick(["light", "light", "dark"]),
  };
}

export function parseFingerprint(raw: string): Fingerprint | null {
  return normalizeFingerprint(raw);
}

export function fingerprintHash(fp: Fingerprint): string {
  return hashText(JSON.stringify(fp));
}

export function envPublic(env: BrowserEnv): PublicEnv {
  const fp = parseFingerprint(env.fingerprint_json) ?? buildFingerprint(env.env_id, env.egress_region, env.timezone);
  return {
    env_id: env.env_id,
    account_id: env.account_id ?? null,
    platform: env.platform,
    machine_id: env.machine_id || "",
    status: env.status,
    fingerprint_version: Number(env.fingerprint_version || 1),
    fingerprint_json: fp,
    egress_region: env.egress_region || "",
    timezone: env.timezone || fp.tz,
    lease_machine: env.lease_machine || "",
    lease_until: env.lease_until || "",
    refresh_from_source_at: env.refresh_from_source_at || "",
  };
}

export interface EnsureEnvOptions {
  legacyFingerprint?: unknown;
  egressRegion?: string;
  timezone?: string;
  status?: string;
}

/** 查询账号已有环境（不创建）。 */
export async function findAccountEnv(
  db: D1Database,
  userId: number,
  accountId: number,
  platform?: string,
): Promise<BrowserEnv | null> {
  const row = platform
    ? await db
        .prepare(
          "SELECT * FROM browser_envs WHERE user_id=? AND account_id=? AND platform=? ORDER BY id LIMIT 1",
        )
        .bind(userId, accountId, platform)
        .first<BrowserEnv>()
    : await db
        .prepare("SELECT * FROM browser_envs WHERE user_id=? AND account_id=? ORDER BY id LIMIT 1")
        .bind(userId, accountId)
        .first<BrowserEnv>();
  return row ?? null;
}

/** 给账号分配全平台唯一 env_id（已有直接返回），并确保指纹已生成/冻结。 */
export async function ensureBrowserEnv(
  db: D1Database,
  userId: number,
  accountId: number | null,
  platform: string,
  machineId: string,
  options: EnsureEnvOptions = {},
): Promise<BrowserEnv> {
  const plat = envPlatformOf(platform);
  const { region, timezone } = resolveRegionTimezone(options.egressRegion, options.timezone);
  let env: BrowserEnv | null = accountId
    ? await findAccountEnv(db, userId, accountId, plat)
    : null;
  if (!env && accountId) {
    // 兼容旧数据：同账号历史平台名不一致时复用已有环境，避免一号多环境
    env = await findAccountEnv(db, userId, accountId);
  }
  if (env) {
    // 已有环境：只补空字段，不覆盖已冻结的指纹
    let fp = parseFingerprint(env.fingerprint_json);
    let fpJson = env.fingerprint_json || "";
    let fpHash = env.fingerprint_hash || "";
    let fpVersion = Number(env.fingerprint_version || 1);
    let tz = env.timezone || "";
    let rg = env.egress_region || "";
    let status = env.status || "active";
    if (!fp || !fpJson) {
      if (status === "pending_migration" && !options.legacyFingerprint) {
        // 等待客户端上传旧指纹，先不随机生成
      } else {
        fp = buildFingerprint(env.env_id, rg || region, tz || timezone, options.legacyFingerprint);
        fpJson = JSON.stringify(fp);
        fpHash = fingerprintHash(fp);
        tz = fp.tz;
        rg = rg || region;
        status = status === "pending_migration" ? "active" : status;
        fpVersion = options.legacyFingerprint ? Math.max(1, fpVersion || 1) : fpVersion || 1;
      }
    }
    const machine = env.machine_id || machineId || "";
    await db
      .prepare(
        "UPDATE browser_envs SET account_id=?, platform=?, machine_id=?, status=?," +
          " fingerprint_version=?, fingerprint_json=?, fingerprint_hash=?, egress_region=?," +
          " timezone=?, updated_at=? WHERE id=?",
      )
      .bind(
        accountId ?? env.account_id ?? null,
        plat,
        machine,
        status,
        fpVersion,
        fpJson,
        fpHash,
        rg,
        tz,
        nowTs(),
        env.id,
      )
      .run();
    const updated = await db
      .prepare("SELECT * FROM browser_envs WHERE id=?")
      .bind(env.id)
      .first<BrowserEnv>();
    return updated ?? env;
  }

  // 新建：先插入临时编号拿到自增 ID，再改成全局 env_000123
  const now = nowTs();
  const tmp = `tmp_${randomToken(8)}`;
  const res = await db
    .prepare(
      "INSERT INTO browser_envs(env_id,user_id,account_id,platform,machine_id,status," +
        " fingerprint_version,fingerprint_json,fingerprint_hash,egress_region,timezone," +
        " created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
    )
    .bind(
      tmp,
      userId,
      accountId ?? null,
      plat,
      machineId || "",
      options.status || "active",
      1,
      "",
      "",
      "",
      "",
      now,
      now,
    )
    .run();
  const id = Number(res.meta.last_row_id ?? 0);
  const envId = `env_${String(id).padStart(6, "0")}`;
  const hasLegacy = Boolean(normalizeFingerprint(options.legacyFingerprint));
  const pending = !hasLegacy && options.status === "pending_migration";
  let fp: Fingerprint | null = null;
  let fpJson = "";
  let fpHash = "";
  let tz = "";
  let rg = "";
  if (!pending) {
    fp = buildFingerprint(envId, region, timezone, options.legacyFingerprint);
    // 避免同一用户完整指纹重复；重复则重抽 canvas/UA 组合
    for (let i = 0; i < 12 && fp; i++) {
      const h = fingerprintHash(fp);
      const dup = await db
        .prepare("SELECT 1 AS x FROM browser_envs WHERE user_id=? AND fingerprint_hash=? LIMIT 1")
        .bind(userId, h)
        .first();
      if (!dup) {
        fpHash = h;
        break;
      }
      fp = buildFingerprint(envId, region, timezone, undefined);
    }
    if (!fpHash && fp) fpHash = fingerprintHash(fp);
    fpJson = JSON.stringify(fp);
    tz = fp.tz;
    rg = region;
  }
  const status = pending ? "pending_migration" : options.status || "active";
  await db
    .prepare(
      "UPDATE browser_envs SET env_id=?, status=?, fingerprint_json=?, fingerprint_hash=?," +
        " egress_region=?, timezone=?, updated_at=? WHERE id=?",
    )
    .bind(envId, status, fpJson, fpHash, rg, tz, nowTs(), id)
    .run();
  const created = await db.prepare("SELECT * FROM browser_envs WHERE id=?").bind(id).first<BrowserEnv>();
  if (!created) throw new Error("环境创建失败");
  return created;
}

/** 把已存在但尚未绑定的 env 绑定到账号；已被其它账号占用时返回 null。 */
export async function bindBrowserEnv(
  db: D1Database,
  userId: number,
  envId: string,
  accountId: number,
  platform: string,
  machineId: string,
  options: EnsureEnvOptions = {},
): Promise<BrowserEnv | null> {
  const env = await db
    .prepare("SELECT * FROM browser_envs WHERE user_id=? AND env_id=? LIMIT 1")
    .bind(userId, envId)
    .first<BrowserEnv>();
  if (!env) return null;
  if (env.account_id && env.account_id !== accountId) return null;
  const plat = envPlatformOf(platform);
  const { region, timezone } = resolveRegionTimezone(options.egressRegion, options.timezone);
  const hasLegacy = Boolean(normalizeFingerprint(options.legacyFingerprint));
  let fp = parseFingerprint(env.fingerprint_json);
  let fpJson = env.fingerprint_json || "";
  let fpHash = env.fingerprint_hash || "";
  let tz = env.timezone || "";
  let rg = env.egress_region || "";
  let status = env.status || "active";
  if (!fp) {
    if (status === "pending_migration" && !hasLegacy) {
      // 仍等待旧指纹，但账号归属先绑定
    } else {
      fp = buildFingerprint(env.env_id, rg || region, tz || timezone, options.legacyFingerprint);
      fpJson = JSON.stringify(fp);
      fpHash = fingerprintHash(fp);
      tz = fp.tz;
      rg = rg || region;
      status = status === "pending_migration" ? "active" : status;
    }
  }
  await db
    .prepare(
      "UPDATE browser_envs SET account_id=?, platform=?, machine_id=CASE WHEN machine_id='' THEN ? ELSE machine_id END," +
        " status=?, fingerprint_json=?, fingerprint_hash=?, egress_region=?, timezone=?, updated_at=? WHERE id=?",
    )
    .bind(
      accountId,
      plat,
      machineId || "",
      status,
      fpJson,
      fpHash,
      rg,
      tz,
      nowTs(),
      env.id,
    )
    .run();
  const updated = await db
    .prepare("SELECT * FROM browser_envs WHERE id=?")
    .bind(env.id)
    .first<BrowserEnv>();
  return updated ?? null;
}

export async function getEnvByCode(
  db: D1Database,
  userId: number,
  envId: string,
): Promise<BrowserEnv | null> {
  return (
    (await db
      .prepare("SELECT * FROM browser_envs WHERE user_id=? AND env_id=? LIMIT 1")
      .bind(userId, envId)
      .first<BrowserEnv>()) ?? null
  );
}

export interface LeaseResult {
  ok: boolean;
  status?: number;
  error?: string;
  env?: BrowserEnv;
}

/** 申请环境租约：同一环境同一时间只允许一台机器使用。 */
export async function acquireEnvLease(
  db: D1Database,
  userId: number,
  envId: string,
  machineId: string,
): Promise<LeaseResult> {
  const env = await getEnvByCode(db, userId, envId);
  if (!env) return { ok: false, status: 404, error: "环境不存在" };
  if (env.status === "retired") return { ok: false, status: 409, error: "环境已停用" };
  const now = nowTs();
  const until = envTsPlusMinutes(3);
  const token = randomToken(18);
  const res = await db
    .prepare(
      "UPDATE browser_envs SET lease_machine=?, lease_token=?, lease_until=?, last_used_at=?," +
        " updated_at=? WHERE user_id=? AND env_id=? AND status IN ('active','pending_migration')" +
        " AND (lease_machine='' OR lease_until='' OR datetime(lease_until)<=datetime(?))",
    )
    .bind(machineId, token, until, now, now, userId, envId, now)
    .run();
  if (res.meta.changes) {
    const fresh = await getEnvByCode(db, userId, envId);
    if (fresh) fresh.lease_token = token;
    return { ok: true, env: fresh ?? env };
  }
  const holder = await getEnvByCode(db, userId, envId);
  if (!holder) return { ok: false, status: 404, error: "环境不存在" };
  if (holder.status === "retired") return { ok: false, status: 409, error: "环境已停用" };
  const sameMachine = (holder.lease_machine || "") === machineId;
  return {
    ok: false,
    status: 409,
    error: sameMachine
      ? `本机已有进程正在使用环境 ${envId}`
      : `环境 ${envId} 正被机器 ${holder.lease_machine || "其他机器"} 占用`,
    env: holder,
  };
}

/** 续租：只允许持有同一 lease_token 的机器续租。 */
export async function heartbeatEnvLease(
  db: D1Database,
  userId: number,
  envId: string,
  machineId: string,
  leaseToken: string,
): Promise<LeaseResult> {
  const now = nowTs();
  const until = envTsPlusMinutes(3);
  const res = await db
    .prepare(
      "UPDATE browser_envs SET lease_until=?, last_used_at=?, updated_at=?" +
        " WHERE user_id=? AND env_id=? AND lease_machine=? AND lease_token=?",
    )
    .bind(until, now, now, userId, envId, machineId, leaseToken)
    .run();
  if (!res.meta.changes) {
    const env = await getEnvByCode(db, userId, envId);
    return { ok: false, status: 409, error: "租约已失效", env: env ?? undefined };
  }
  const env = await getEnvByCode(db, userId, envId);
  return { ok: true, env: env ?? undefined };
}

/** 释放租约：校验机器与 token，防止误释放其他机器的租约。 */
export async function releaseEnvLease(
  db: D1Database,
  userId: number,
  envId: string,
  machineId: string,
  leaseToken: string,
): Promise<LeaseResult> {
  const now = nowTs();
  const res = await db
    .prepare(
      "UPDATE browser_envs SET lease_machine='', lease_token='', lease_until='', updated_at=?" +
        " WHERE user_id=? AND env_id=? AND lease_machine=? AND lease_token=?",
    )
    .bind(now, userId, envId, machineId, leaseToken)
    .run();
  if (!res.meta.changes) {
    return { ok: false, status: 409, error: "租约不存在或已失效" };
  }
  return { ok: true };
}

/** 管理后台强制释放租约。 */
export async function forceReleaseEnvLease(
  db: D1Database,
  userId: number,
  envId: string,
): Promise<boolean> {
  const res = await db
    .prepare(
      "UPDATE browser_envs SET lease_machine='', lease_token='', lease_until='', updated_at=?" +
        " WHERE user_id=? AND env_id=?",
    )
    .bind(nowTs(), userId, envId)
    .run();
  return Boolean(res.meta.changes);
}

/** 账号删除时退役其浏览器环境（不复用 env_id）。 */
export async function retireAccountEnvs(
  db: D1Database,
  userId: number,
  accountId: number,
): Promise<void> {
  await db
    .prepare(
      "UPDATE browser_envs SET status='retired', lease_machine='', lease_token='', lease_until=''," +
        " updated_at=? WHERE user_id=? AND account_id=?",
    )
    .bind(nowTs(), userId, accountId)
    .run();
}
