/** 服务端导入 FB 账号：解析导出表格、校验、加密保存并分配给在线机器。 */
import * as XLSX from "xlsx";
import { Account, nowTs } from "./data";
import { encryptCred } from "./creds";
import type { Env } from "./views";

/** 单台机器可承接的服务端导入个人号上限。 */
export const PROVISION_CAP = 25;

export interface AccountRow {
  line: number;
  text: string;
}

export interface ParsedAccount {
  line: number;
  uid: string;
  password: string;
  twofa: string;
  cookie: string;
  email: string;
  warnings: string[];
}

export interface ParseIssue {
  line: number;
  reason: string;
}

export interface ParseResult {
  records: ParsedAccount[];
  errors: ParseIssue[];
}

export interface MachineInfo {
  machine: string;
  online: boolean;
  load: number;
  last_seen_at: string;
}

function splitCsvLine(line: string): string[] {
  const out: string[] = [];
  let cur = "";
  let quoted = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (quoted) {
      if (ch === '"') {
        if (line[i + 1] === '"') {
          cur += '"';
          i += 1;
        } else {
          quoted = false;
        }
      } else {
        cur += ch;
      }
    } else if (ch === '"') {
      quoted = true;
    } else if (ch === ",") {
      out.push(cur.trim());
      cur = "";
    } else {
      cur += ch;
    }
  }
  out.push(cur.trim());
  return out;
}

/** 拆分一行账号：优先 |，其次 Tab，最后逗号 CSV。 */
export function splitAccountRow(text: string): string[] {
  const line = String(text ?? "").trim();
  if (!line) return [];
  if (line.includes("|")) return line.split("|").map((p) => p.trim());
  if (line.includes("\t")) return line.split("\t").map((p) => p.trim());
  if (line.includes(",")) return splitCsvLine(line);
  return [line];
}

export function textToAccountRows(text: string): AccountRow[] {
  const rows: AccountRow[] = [];
  String(text ?? "")
    .split(/\r?\n/)
    .forEach((line, idx) => {
      const val = line.trim();
      if (val) rows.push({ line: idx + 1, text: val });
    });
  return rows;
}

function decodeText(raw: ArrayBuffer): string {
  const bytes = new Uint8Array(raw);
  for (const label of ["utf-8", "gbk", "gb18030", "utf-16le"]) {
    try {
      return new TextDecoder(label).decode(bytes);
    } catch {
      // 尝试下一个编码
    }
  }
  return new TextDecoder("utf-8").decode(bytes);
}

/** 读取上传的账号文件（.xls/.xlsx/.csv/.txt），返回待解析的文本行。 */
export async function fileToAccountRows(file: File): Promise<AccountRow[]> {
  const name = (file.name || "").toLowerCase();
  const buf = await file.arrayBuffer();
  if (name.endsWith(".xls") || name.endsWith(".xlsx")) {
    const wb = XLSX.read(new Uint8Array(buf), { type: "array" });
    const rows: AccountRow[] = [];
    for (const sheetName of wb.SheetNames) {
      const sheet = wb.Sheets[sheetName];
      if (!sheet) continue;
      const aoa = XLSX.utils.sheet_to_json(sheet, {
        header: 1,
        raw: false,
        defval: "",
      }) as unknown[][];
      aoa.forEach((row, idx) => {
        for (const cell of row) {
          const val = String(cell ?? "").trim();
          if (val) rows.push({ line: idx + 1, text: val });
        }
      });
    }
    return rows;
  }
  return textToAccountRows(decodeText(buf));
}

const HEADER_WORDS = ["uid", "账号", "密码", "password", "cookie"];

function looksLikeHeader(raw: string): boolean {
  const low = raw.toLowerCase();
  if (/^https?:\/\//i.test(raw)) return true;
  return HEADER_WORDS.some((w) => low.includes(w));
}

/** 解析并校验账号行；同一批内按 uid 去重，日志与错误不包含密码/Cookie。 */
export function parseAccountRows(rows: AccountRow[]): ParseResult {
  const records: ParsedAccount[] = [];
  const errors: ParseIssue[] = [];
  const seen = new Set<string>();
  for (const { line, text } of rows) {
    const raw = text.trim();
    if (!raw) continue;
    const parts = splitAccountRow(raw);
    if (!parts.length || !parts[0]) continue;
    if (parts.length < 6) {
      if (line === 1 || looksLikeHeader(raw)) continue;
      errors.push({ line, reason: `字段数不足（${parts.length}/6）` });
      continue;
    }
    const [uid, password, twofa, cookieRaw, , email] = parts.slice(0, 6);
    const tail = uid ? uid.slice(-4) : "----";
    if (!/^\d{5,20}$/.test(uid)) {
      errors.push({ line, reason: `uid 格式不正确（尾号 ${tail}）` });
      continue;
    }
    if (!password) {
      errors.push({ line, reason: `密码为空（尾号 ${tail}）` });
      continue;
    }
    const cookie = cookieRaw.trim();
    // 允许不带 Cookie 导入：客户端会用账号密码 + 2FA 自动登录并回传登录态
    if (cookie && (!cookie.includes(`c_user=${uid}`) || !/(?:^|;\s*)xs=/.test(cookie))) {
      errors.push({ line, reason: `Cookie 缺少 c_user/xs 或与 uid 不一致（尾号 ${tail}）` });
      continue;
    }
    if (seen.has(uid)) {
      errors.push({ line, reason: `uid 重复（尾号 ${tail}）` });
      continue;
    }
    seen.add(uid);
    const warnings: string[] = [];
    const twofaClean = (twofa || "").trim();
    if (twofaClean && !/^[A-Z2-7]{16,64}=*$/i.test(twofaClean)) {
      warnings.push("2FA 密钥格式异常，已保留原文，登录失效时可能需要人工确认");
    } else if (twofaClean && twofaClean.length !== 32) {
      warnings.push(`2FA 密钥长度为 ${twofaClean.length}（常见为 32 位）`);
    }
    if (!(email || "").includes("@")) warnings.push("邮箱格式不完整");
    if (!cookie) {
      warnings.push(
        twofaClean
          ? "未提供 Cookie，客户端将用账号密码 + 2FA 自动登录"
          : "未提供 Cookie 且无 2FA 密钥，客户端自动登录可能需人工确认",
      );
    }
    records.push({ line, uid, password, twofa: twofaClean, cookie, email: (email || "").trim(), warnings });
  }
  return { records, errors };
}

/** 列出当前用户的客户端机器、在线状态与已承接的导入账号负载。 */
export async function listMachines(db: D1Database, userId: number): Promise<MachineInfo[]> {
  const clients = await db
    .prepare("SELECT machine,last_seen_at FROM clients WHERE user_id=? ORDER BY machine")
    .bind(userId)
    .all<{ machine: string; last_seen_at: string }>();
  const loads = await db
    .prepare(
      "SELECT CASE WHEN assigned_machine<>'' THEN assigned_machine ELSE machine END AS m," +
        " COUNT(*) AS c FROM accounts WHERE user_id=? AND platform='facebook_profile'" +
        " AND status IN ('pending','provisioning','active') GROUP BY m",
    )
    .bind(userId)
    .all<{ m: string; c: number }>();
  const loadMap = new Map<string, number>();
  for (const row of loads.results) {
    if (row.m) loadMap.set(row.m, Number(row.c ?? 0));
  }
  const onlineCutoff = Date.now() - 10 * 60_000;
  return clients.results.map((row) => {
    const t = Date.parse(row.last_seen_at || "");
    return {
      machine: row.machine,
      online: Number.isFinite(t) && t >= onlineCutoff,
      load: loadMap.get(row.machine) ?? 0,
      last_seen_at: row.last_seen_at || "",
    };
  });
}

/** 把解析后的账号写入数据库（新建或更新已有个人号），凭证加密后落库。 */
export async function importFbAccounts(
  env: Env,
  userId: number,
  records: ParsedAccount[],
  requestedMachine: string,
): Promise<{ created: number; updated: number }> {
  const db = env.DB;
  const now = nowTs();
  const machines = await listMachines(db, userId);
  const machineSet = new Set(machines.map((m) => m.machine));
  const fixed = requestedMachine.trim();
  if (fixed && !machineSet.has(fixed)) {
    throw new Error(`机器「${fixed}」不存在`);
  }
  const loads = new Map<string, number>();
  for (const m of machines) loads.set(m.machine, m.load);
  const autoPick = (): string => {
    let best = "";
    for (const m of machines) {
      if (!m.online) continue;
      const load = loads.get(m.machine) ?? 0;
      if (load >= PROVISION_CAP) continue;
      if (!best || load < (loads.get(best) ?? 0)) best = m.machine;
    }
    if (best) loads.set(best, (loads.get(best) ?? 0) + 1);
    return best;
  };

  let created = 0;
  let updated = 0;
  for (const rec of records) {
    const passwordEnc = await encryptCred(env, rec.password);
    const twofaEnc = await encryptCred(env, rec.twofa);
    const cookieEnc = await encryptCred(env, rec.cookie);
    // 优先按凭证 uid 匹配；其次按个人号 external_id / profile.php?id= 匹配
    let account =
      (await db
        .prepare(
          "SELECT a.* FROM accounts a JOIN fb_credentials c" +
            " ON c.account_id=a.id AND c.user_id=a.user_id" +
            " WHERE a.user_id=? AND c.fb_uid=? ORDER BY a.id LIMIT 1",
        )
        .bind(userId, rec.uid)
        .first<Account>()) ??
      (await db
        .prepare(
          "SELECT * FROM accounts WHERE user_id=? AND platform='facebook_profile'" +
            " AND (external_id=? OR page_url LIKE ? OR page_url LIKE ?) ORDER BY id LIMIT 1",
        )
        .bind(userId, rec.uid, `%id=${rec.uid}`, `%id=${rec.uid}&%`)
        .first<Account>()) ??
      null;

    let accountId: number;
    let assigned = "";
    if (account) {
      accountId = account.id;
      const current = (account.assigned_machine ?? "").trim();
      if (fixed) assigned = fixed;
      else if (current && machineSet.has(current)) assigned = current;
      else assigned = autoPick();
      await db
        .prepare(
          "UPDATE accounts SET status='pending', page_auto=1, assigned_machine=?, machine=''," +
            " last_error='', manual_note='', provision_lease_until='', provision_attempts=0," +
            " external_id=CASE WHEN external_id='' THEN ? ELSE external_id END," +
            " note=CASE WHEN note IS NULL OR note='' THEN '服务端导入' ELSE note END" +
            " WHERE user_id=? AND id=?",
        )
        .bind(assigned, rec.uid, userId, accountId)
        .run();
      updated += 1;
    } else {
      assigned = fixed || autoPick();
      const emailPrefix = (rec.email.split("@")[0] || "").trim();
      const name = emailPrefix || `FB账号${rec.uid.slice(-6)}`;
      const res = await db
        .prepare(
          "INSERT INTO accounts(user_id,platform,name,handle,page_url,external_id,access_token," +
            "status,note,created_at,page_auto,assigned_machine,last_error,manual_note," +
            "provision_lease_until,provision_attempts)" +
            " VALUES(?,?,?,?,?,?,'','pending','服务端导入',?,1,?,'','','',0)",
        )
        .bind(
          userId,
          "facebook_profile",
          name,
          rec.email,
          `https://www.facebook.com/profile.php?id=${rec.uid}`,
          rec.uid,
          now,
          assigned,
        )
        .run();
      accountId = Number(res.meta.last_row_id ?? 0);
      created += 1;
    }
    if (!accountId) continue;
    // 重新导入视为明确恢复该账号，清掉旧的删除墓碑，避免客户端清理或拦截新账号
    await db
      .prepare(
        "DELETE FROM fb_deleted_accounts WHERE user_id=? AND (fb_uid=? OR external_id=?" +
          " OR page_url=? OR page_url LIKE ? OR page_url LIKE ?)",
      )
      .bind(
        userId,
        rec.uid,
        rec.uid,
        `https://www.facebook.com/profile.php?id=${rec.uid}`,
        `%id=${rec.uid}`,
        `%id=${rec.uid}&%`,
      )
      .run();
    // 清理同一 uid 绑在其他账号上的旧凭证，避免唯一索引冲突
    await db
      .prepare("DELETE FROM fb_credentials WHERE user_id=? AND fb_uid=? AND account_id<>?")
      .bind(userId, rec.uid, accountId)
      .run();
    await db
      .prepare(
        "INSERT INTO fb_credentials(account_id,user_id,fb_uid,email,password_enc,twofa_enc," +
          "cookie_enc,cred_updated_at,verify_state,verify_note,created_at,updated_at)" +
          " VALUES(?,?,?,?,?,?,?,?,'pending','',?,?)" +
          " ON CONFLICT(account_id) DO UPDATE SET fb_uid=excluded.fb_uid,email=excluded.email," +
          " password_enc=excluded.password_enc,twofa_enc=excluded.twofa_enc," +
          " cookie_enc=excluded.cookie_enc,cred_updated_at=excluded.cred_updated_at," +
          " verify_state='pending',verify_note='',updated_at=excluded.updated_at",
      )
      .bind(
        accountId,
        userId,
        rec.uid,
        rec.email,
        passwordEnc,
        twofaEnc,
        cookieEnc,
        now,
        now,
        now,
      )
      .run();
  }
  return { created, updated };
}
