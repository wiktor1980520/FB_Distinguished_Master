-- 客户端机器凭证：每台机器独立 Token，绑定用户与安装实例，并记录最近 IP
CREATE TABLE IF NOT EXISTS clients(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  machine TEXT NOT NULL,
  instance_id TEXT NOT NULL DEFAULT '',
  token TEXT NOT NULL,
  last_ip TEXT NOT NULL DEFAULT '',
  last_seen_at TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE(user_id, machine),
  UNIQUE(token)
);
CREATE INDEX IF NOT EXISTS idx_clients_token ON clients(token);

-- 状态表补充归属用户、安装实例与来源 IP
ALTER TABLE client_status ADD COLUMN user_id INTEGER NOT NULL DEFAULT 0;
ALTER TABLE client_status ADD COLUMN instance_id TEXT NOT NULL DEFAULT '';
ALTER TABLE client_status ADD COLUMN last_ip TEXT NOT NULL DEFAULT '';
