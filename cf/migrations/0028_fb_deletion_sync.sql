-- 服务端删除 FB 账号后通知客户端同步清理本地账号与浏览器环境
CREATE TABLE IF NOT EXISTS fb_deleted_accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  account_id INTEGER NOT NULL DEFAULT 0,
  platform TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL DEFAULT '',
  page_url TEXT NOT NULL DEFAULT '',
  external_id TEXT NOT NULL DEFAULT '',
  fb_uid TEXT NOT NULL DEFAULT '',
  deleted_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_fb_deleted_user ON fb_deleted_accounts(user_id, id);

-- 每台客户端已处理到的删除墓碑 ID，避免重复清理，也用于阻止删除前的旧数据被重新同步回来
CREATE TABLE IF NOT EXISTS client_deletion_acks (
  client_id INTEGER PRIMARY KEY,
  last_id INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL DEFAULT ''
);
