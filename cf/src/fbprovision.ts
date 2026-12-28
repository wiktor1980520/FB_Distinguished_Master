/** 服务端导入 FB 账号：解析导出表格、校验、加密保存并分配给在线机器。 */
import * as XLSX from "xlsx";
import { Account, nowTs } from "./data";
import { encryptCred } from "./creds";
import {
  activePagesOfProfile,
  bindMachineIntakeAccount,
  checkMachineCapacity,
  claimMachineIntakeSlot,
  listPublishMachines,
  pickBestMachine,
} from "./machine_limits";
import type { Env } from "./views";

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

export interface ImportSkip {
  line: number;
  uidTail: string;
  reason: string;
}

export interface ImportAssignment {
  line: number;
  uidTail: string;
  machine: string;
  waitlisted: boolean;
}

export interface ImportResult {
  created: number;
  updated: number;
  assignments: ImportAssignment[];
  skipped: ImportSkip[];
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
  const hits = HEADER_WORDS.filter((w) => low.includes(w)).length;
  if (hits >= 2) return true;
  return /^(?:uid|账号|帐户|账户|account|用户名)[\s,|;\t]/.test(low);
}

/** 兼容供应商导出的 Base64 整段 Cookie，统一还原成 c_user/xs 明文。 */
function normalizeCookie(raw: string): string {
  let c = String(raw ?? "")
    .trim()
    .replace(/^cookie\s*[:：]\s*/i, "")
    .replace(/^["']+|["']+$/g, "")
    .trim();
  if (!c) return "";
  if (!c.includes("c_user=") || !/(?:^|;\s*)xs=/.test(c)) {
    const compact = c.replace(/\s+/g, "");
    if (/^[A-Za-z0-9+/_-]+={0,2}$/.test(compact) && compact.length >= 16) {
      try {
        const base = compact.replace(/-/g, "+").replace(/_/g, "/");
        const padded = base + "=".repeat((4 - (base.length % 4)) % 4);
        const decoded = atob(padded);
        if (decoded.includes("c_user=") && /(?:^|;\s*)xs=/.test(decoded)) {
          c = decoded;
        }
      } catch {
        // 不是合法 Base64，保留原文走后续校验
      }
    }
  }
  return c.replace(/\r?\n+/g, "; ").replace(/\s*;\s*/g, "; ").trim();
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
    if (looksLikeHeader(raw)) continue;
    if (parts.length < 2) {
      errors.push({ line, reason: `字段数不足（至少需要 uid|密码）` });
      continue;
    }
    const uid = parts[0];
    const password = parts[1];
    const twofaRaw = parts[2] ?? "";
    const cookieRaw = parts[3] ?? "";
    // 末尾字段兼容两种写法：标准 6 列（access_token 在第 5 列、邮箱在第 6 列）或省略可选列
    const extra = parts.slice(4);
    let email = "";
    for (const item of extra) {
      if (item && item.includes("@") && !email) email = item;
    }
    const tail = uid ? uid.slice(-4) : "----";
    if (!/^\d{5,20}$/.test(uid)) {
      errors.push({ line, reason: `uid 格式不正确（尾号 ${tail}）` });
      continue;
    }
    if (!password) {
      errors.push({ line, reason: `密码为空（尾号 ${tail}）` });
      continue;
    }
    const cookie = normalizeCookie(cookieRaw);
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
    const twofaClean = (twofaRaw || "").replace(/[\s-]+/g, "").trim();
    if (twofaClean && !/^[A-Z2-7]{16,64}=*$/i.test(twofaClean)) {
      warnings.push("2FA 密钥格式异常，已保留原文，登录失效时可能需要人工确认");
    } else if (twofaClean && twofaClean.length !== 16 && twofaClean.length !== 32) {
      warnings.push(`2FA 密钥长度为 ${twofaClean.length}（常见为 16 或 32 位）`);
    }
    const emailClean = (email || "").trim();
    if (emailClean && !emailClean.includes("@")) warnings.push("邮箱格式不完整");
    if (!cookie) {
      warnings.push(
        twofaClean
          ? "未提供 Cookie，客户端将用账号密码 + 2FA 自动登录"
          : "未提供 Cookie 且无 2FA 密钥，客户端自动登录可能需人工确认",
      );
    }
    records.push({ line, uid, password, twofa: twofaClean, cookie, email: emailClean, warnings });
  }
  return { records, errors };
}

/**
 * 把解析后的账号写入数据库（新建或更新已有个人号），凭证加密后落库。
 * 分配机器严格遵守：每台最多 7 个个人号/21 个活跃主页、每天最多新接 1 个个人号；
 * 自动分配无可用机器时进入待分配池（assigned_machine 为空），后续按天重试。
 */
export async function importFbAccounts(
  env: Env,
  userId: number,
  records: ParsedAccount[],
  requestedMachine: string,
): Promise<ImportResult> {
  const db = env.DB;
  const now = nowTs();
  const workingCaps = (await listPublishMachines(db, userId)).map((c) => ({ ...c }));
  const capByMachine = new Map(workingCaps.map((c) => [c.machine, c]));
  const fixed = requestedMachine.trim();
  if (fixed && !capByMachine.has(fixed)) {
    throw new Error(`机器「${fixed}」不存在或不是发布程序机器`);
  }

  let created = 0;
  let updated = 0;
  const assignments: ImportAssignment[] = [];
  const skipped: ImportSkip[] = [];
  for (const rec of records) {
    const tail = rec.uid.slice(-4);
    // 优先按凭证 uid 匹配；其次按个人号 external_id / profile.php?id= 匹配
    const account =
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

    const countedStatuses = new Set(["pending", "provisioning", "active"]);
    const currentMachine = (account?.assigned_machine ?? "").trim();
    const alreadyCounted =
      Boolean(account) &&
      countedStatuses.has(account?.status ?? "") &&
      Boolean(currentMachine) &&
      capByMachine.has(currentMachine);

    let assigned = "";
    let consumesCapacity = false;
    let placeholderIntake = false;
    let pagesOfAccount = 0;
    if (fixed) {
      if (alreadyCounted && currentMachine === fixed) {
        assigned = fixed;
      } else {
        pagesOfAccount = account ? await activePagesOfProfile(db, userId, account.id) : 0;
        const targetCap = capByMachine.get(fixed)!;
        const check = checkMachineCapacity(targetCap, { pages: pagesOfAccount });
        if (!check.ok) {
          skipped.push({ line: rec.line, uidTail: tail, reason: check.reason ?? "机器不可用" });
          continue;
        }
        const claim = await claimMachineIntakeSlot(db, userId, fixed, account?.id ?? 0, now);
        if (!claim.ok) {
          skipped.push({
            line: rec.line,
            uidTail: tail,
            reason: `机器「${fixed}」今日新接个人号额度已满（每台每天 1 个）`,
          });
          continue;
        }
        assigned = fixed;
        consumesCapacity = true;
        placeholderIntake = claim.placeholder;
      }
    } else if (alreadyCounted) {
      assigned = currentMachine;
    } else {
      pagesOfAccount = account ? await activePagesOfProfile(db, userId, account.id) : 0;
      let best = pickBestMachine(workingCaps, pagesOfAccount);
      while (best) {
        const claim = await claimMachineIntakeSlot(db, userId, best.machine, account?.id ?? 0, now);
        if (claim.ok) {
          assigned = best.machine;
          consumesCapacity = true;
          placeholderIntake = claim.placeholder;
          break;
        }
        best.intake_today = Math.max(best.intake_today, 1);
        best = pickBestMachine(workingCaps, pagesOfAccount);
      }
    }

    const passwordEnc = await encryptCred(env, rec.password);
    const twofaEnc = await encryptCred(env, rec.twofa);
    const cookieEnc = await encryptCred(env, rec.cookie);

    let accountId: number;
    if (account) {
      accountId = account.id;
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
    if (consumesCapacity && assigned) {
      if (placeholderIntake) {
        await bindMachineIntakeAccount(db, userId, assigned, accountId);
      }
      const cap = capByMachine.get(assigned);
      if (cap) {
        cap.profiles += 1;
        cap.pages += pagesOfAccount;
        cap.intake_today += 1;
      }
    }
    assignments.push({
      line: rec.line,
      uidTail: tail,
      machine: assigned,
      waitlisted: !assigned,
    });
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
  return { created, updated, assignments, skipped };
}
