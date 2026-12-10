-- 状态表改为按机器凭证（client_id）唯一：不同用户同名机器不再互相覆盖
DROP TABLE IF EXISTS client_status;
CREATE TABLE client_status(
  client_id INTEGER PRIMARY KEY,
  machine TEXT NOT NULL,
  user_id INTEGER NOT NULL,
  instance_id TEXT NOT NULL DEFAULT '',
  last_ip TEXT NOT NULL DEFAULT '',
  version TEXT NOT NULL DEFAULT '',
  accounts INTEGER NOT NULL DEFAULT 0,
  pending INTEGER NOT NULL DEFAULT 0,
  published_today INTEGER NOT NULL DEFAULT 0,
  failed INTEGER NOT NULL DEFAULT 0,
  speed TEXT NOT NULL DEFAULT '',
  last_error TEXT NOT NULL DEFAULT '',
  last_publish_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  pages TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL DEFAULT 'publish'
);
CREATE INDEX IF NOT EXISTS idx_client_status_user ON client_status(user_id, updated_at);
