/** Facebook 导入凭证加解密：密钥来自 Worker Secret CRED_KEY（base64，建议 32 字节随机）。 */

export interface CredEnv {
  CRED_KEY?: string;
}

const enc = new TextEncoder();
const dec = new TextDecoder();

function bytesToB64(bytes: Uint8Array): string {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s);
}

function b64ToBytes(text: string): Uint8Array {
  return Uint8Array.from(atob(text), (c) => c.charCodeAt(0));
}

/** 解析密钥：优先按 base64 解码，不足 32 字节时用 SHA-256 派生，避免配置长度受限。 */
async function importKey(env: CredEnv): Promise<CryptoKey> {
  const raw = (env.CRED_KEY ?? "").trim();
  if (!raw) throw new Error("服务端未配置凭证密钥 CRED_KEY");
  let bytes: Uint8Array;
  try {
    bytes = b64ToBytes(raw);
  } catch {
    throw new Error("CRED_KEY 格式不正确（需 base64 编码）");
  }
  let keyBytes: Uint8Array = bytes;
  if (bytes.length < 32) {
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    keyBytes = new Uint8Array(digest);
  } else {
    keyBytes = bytes.slice(0, 32);
  }
  return crypto.subtle.importKey("raw", keyBytes, { name: "AES-GCM" }, false, [
    "encrypt",
    "decrypt",
  ]);
}

/** 加密敏感字段，输出 `v1:<iv+cipher base64>`；空字符串保持为空。 */
export async function encryptCred(env: CredEnv, plain: string): Promise<string> {
  if (!plain) return "";
  const key = await importKey(env);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const cipher = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, enc.encode(plain));
  const out = new Uint8Array(iv.length + cipher.byteLength);
  out.set(iv, 0);
  out.set(new Uint8Array(cipher), iv.length);
  return "v1:" + bytesToB64(out);
}

/** 解密凭证字段，返回明文；密文损坏或密钥不一致会抛错。 */
export async function decryptCred(env: CredEnv, stored: string): Promise<string> {
  if (!stored) return "";
  if (!stored.startsWith("v1:")) throw new Error("凭证密文格式不支持");
  const raw = b64ToBytes(stored.slice(3));
  if (raw.length < 13) throw new Error("凭证密文损坏");
  const key = await importKey(env);
  const iv = raw.slice(0, 12);
  const data = raw.slice(12);
  const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv }, key, data);
  return dec.decode(plain);
}
