/** 多用户认证：密码哈希、签名 Cookie 会话、API Token。 */
import { deleteCookie, getCookie, setCookie } from "hono/cookie";
import type { Context } from "hono";
import { nowTs } from "./data";

export interface AuthEnv {
  DB: D1Database;
  UPLOAD_TOKEN?: string;
  SESSION_SECRET?: string;
  ADMIN_EMAIL?: string;
  ADMIN_PASSWORD?: string;
}

export interface User {
  id: number;
  email: string;
  name: string;
  role: string;
  api_token: string;
  invite_code?: string | null;
  contact_name?: string;
  contact_phone?: string;
  contact_email?: string;
  status: string;
  created_at: string;
  /** 是否允许发布全平台共享剧集；0 表示只发布自己上传的剧集 */
  allow_shared_episodes?: number;
}

/** 客户端机器凭证：每台机器一条，Token 只对应一台机器。 */
export interface ClientCred {
  id: number;
  user_id: number;
  machine: string;
  instance_id: string;
  token: string;
  last_seen_at?: string;
}

const enc = new TextEncoder();
const SESSION_COOKIE = "wp_session";
const SESSION_TTL = 7 * 24 * 3600 * 1000;
// Cloudflare Workers WebCrypto 的 PBKDF2 迭代次数上限为 100000
const PBKDF2_ITER = 100000;

function toB64(buf: ArrayBuffer | Uint8Array): string {
  const bytes = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s);
}

function fromB64(text: string): Uint8Array {
  return Uint8Array.from(atob(text), (c) => c.charCodeAt(0));
}

export async function hashPassword(password: string): Promise<string> {
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const key = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, [
    "deriveBits",
  ]);
  const bits = await crypto.subtle.deriveBits(
    { name: "PBKDF2", salt, iterations: PBKDF2_ITER, hash: "SHA-256" },
    key,
    256,
  );
  return `pbkdf2$${PBKDF2_ITER}$${toB64(salt)}$${toB64(bits)}`;
}

export async function verifyPassword(password: string, stored: string): Promise<boolean> {
  const parts = stored.split("$");
  if (parts.length !== 4 || parts[0] !== "pbkdf2") return false;
  const iter = Number(parts[1]);
  const salt = fromB64(parts[2]);
  const key = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, [
    "deriveBits",
  ]);
  const bits = await crypto.subtle.deriveBits(
    { name: "PBKDF2", salt, iterations: iter, hash: "SHA-256" },
    key,
    256,
  );
  return toB64(bits) === parts[3];
}

export function randomToken(bytes = 24): string {
  const buf = crypto.getRandomValues(new Uint8Array(bytes));
  return Array.from(buf, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** 6 位邀请码（去掉易混淆字符）。 */
export function randomInviteCode(length = 6): string {
  const chars = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  let out = "";
  while (out.length < length) {
    const b = crypto.getRandomValues(new Uint8Array(1))[0];
    if (b < Math.floor(256 / chars.length) * chars.length) out += chars[b % chars.length];
  }
  return out;
}

function secretOf(env: AuthEnv): string {
  return env.SESSION_SECRET || env.UPLOAD_TOKEN || "wp-dev-session-secret";
}

async function sign(secret: string, payload: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    enc.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const sig = await crypto.subtle.sign("HMAC", key, enc.encode(payload));
  return toB64(sig).replace(/=+$/, "").replace(/\+/g, "-").replace(/\//g, "_");
}

export async function createSession(userId: number, env: AuthEnv): Promise<string> {
  const payload = `${userId}.${Date.now() + SESSION_TTL}`;
  return `${payload}.${await sign(secretOf(env), payload)}`;
}

async function readSession(value: string | undefined, env: AuthEnv): Promise<number | null> {
  if (!value) return null;
  const idx = value.lastIndexOf(".");
  if (idx <= 0) return null;
  const payload = value.slice(0, idx);
  const sig = value.slice(idx + 1);
  if ((await sign(secretOf(env), payload)) !== sig) return null;
  const [uidText, expText] = payload.split(".");
  const uid = Number(uidText);
  const exp = Number(expText);
  if (!Number.isFinite(uid) || !Number.isFinite(exp) || exp < Date.now()) return null;
  return uid;
}

export function setSessionCookie(c: Context, token: string): void {
  const secure = new URL(c.req.url).protocol === "https:";
  setCookie(c, SESSION_COOKIE, token, {
    path: "/",
    httpOnly: true,
    sameSite: "Lax",
    secure,
    maxAge: SESSION_TTL / 1000,
  });
}

export function clearSessionCookie(c: Context): void {
  deleteCookie(c, SESSION_COOKIE, { path: "/" });
}

/** 登录前导人机验证通过凭证：签名 Cookie，30 分钟内有效，仅用于放行登录页。 */
const HUMAN_COOKIE = "wp_human";
const HUMAN_TTL = 30 * 60 * 1000;

export async function grantHumanClearance(c: Context): Promise<void> {
  const env = c.env as unknown as AuthEnv;
  const payload = `human.${Date.now() + HUMAN_TTL}`;
  const token = `${payload}.${await sign(secretOf(env), payload)}`;
  const secure = new URL(c.req.url).protocol === "https:";
  setCookie(c, HUMAN_COOKIE, token, {
    path: "/",
    httpOnly: true,
    sameSite: "Lax",
    secure,
  });
}

export async function hasHumanClearance(c: Context): Promise<boolean> {
  const value = getCookie(c, HUMAN_COOKIE);
  if (!value) return false;
  const idx = value.lastIndexOf(".");
  if (idx <= 0) return false;
  const payload = value.slice(0, idx);
  const sig = value.slice(idx + 1);
  const env = c.env as unknown as AuthEnv;
  if ((await sign(secretOf(env), payload)) !== sig) return false;
  const [tag, expText] = payload.split(".");
  const exp = Number(expText);
  return tag === "human" && Number.isFinite(exp) && exp > Date.now();
}

export function clearHumanClearance(c: Context): void {
  deleteCookie(c, HUMAN_COOKIE, { path: "/" });
}

/** 当前登录用户（面板 Cookie）。 */
export async function cookieUser(c: Context): Promise<User | null> {
  const uid = await readSession(getCookie(c, SESSION_COOKIE), c.env as unknown as AuthEnv);
  if (!uid) return null;
  return await (c.env as unknown as AuthEnv).DB.prepare(
    "SELECT id,email,name,role,api_token,invite_code,status,created_at,COALESCE(allow_shared_episodes,1) AS allow_shared_episodes" +
      " FROM users WHERE id=? AND status='active'",
  )
    .bind(uid)
    .first<User>();
}

/** 客户端 API Token 对应用户（兼容旧的 X-Upload-Token）。 */
export async function tokenUser(env: AuthEnv, token: string): Promise<User | null> {
  if (!token) return null;
  return await env.DB.prepare(
    "SELECT id,email,name,role,api_token,invite_code,status,created_at,COALESCE(allow_shared_episodes,1) AS allow_shared_episodes" +
      " FROM users WHERE api_token=? AND status='active'",
  )
    .bind(token)
    .first<User>();
}

/**
 * 解析调用方身份：先按用户主 Token，再按机器 Token。
 * 机器 Token 命中时同时返回 client，调用方据此确定机器名，不再信任请求里的 machine。
 */
export async function tokenIdentity(
  env: AuthEnv,
  token: string,
): Promise<{ user: User; client: ClientCred | null } | null> {
  if (!token) return null;
  const user = await tokenUser(env, token);
  if (user) return { user, client: null };
  const client = await env.DB.prepare(
    "SELECT id,user_id,machine,instance_id,token,last_seen_at FROM clients WHERE token=?",
  )
    .bind(token)
    .first<ClientCred>();
  if (!client) return null;
  const owner = await env.DB.prepare(
    "SELECT id,email,name,role,api_token,invite_code,status,created_at,COALESCE(allow_shared_episodes,1) AS allow_shared_episodes" +
      " FROM users WHERE id=? AND status='active'",
  )
    .bind(client.user_id)
    .first<User>();
  return owner ? { user: owner, client } : null;
}

let bootstrapped = false;

/**
 * 首次启动创建管理员：邮箱/密码取 ADMIN_EMAIL / ADMIN_PASSWORD，
 * API Token 沿用现有 UPLOAD_TOKEN，保证旧客户端无需改配置。
 */
export async function ensureBootstrapUser(env: AuthEnv): Promise<{ created: boolean }> {
  if (bootstrapped) return { created: false };
  try {
    const row = await env.DB.prepare("SELECT COUNT(*) AS c FROM users").first<{ c: number }>();
    if ((row?.c ?? 0) > 0) {
      bootstrapped = true;
      return { created: false };
    }
    const email = (env.ADMIN_EMAIL || "admin@wp.local").toLowerCase();
    const password = env.ADMIN_PASSWORD || env.UPLOAD_TOKEN || "admin123456";
    const token = env.UPLOAD_TOKEN || randomToken();
    await env.DB.prepare(
      "INSERT OR IGNORE INTO users(email,name,role,password_hash,api_token,status,created_at)" +
        " VALUES(?,?,?,?,?,?,?)",
    )
      .bind(email, "管理员", "admin", await hashPassword(password), token, "active", nowTs())
      .run();
    bootstrapped = true;
    return { created: true };
  } catch (err) {
    // D1 额度超限或暂时不可用时，不阻塞静态下载/短链等不依赖登录的请求；
    // 依赖数据库的页面会各自报错，额度恢复后本函数自动重试。
    console.error("ensureBootstrapUser skipped", err);
    return { created: false };
  }
}
