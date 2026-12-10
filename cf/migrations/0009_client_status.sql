-- 客户端机器状态上报（集中看板）
CREATE TABLE IF NOT EXISTS client_status(
  machine TEXT PRIMARY KEY,
  version TEXT NOT NULL DEFAULT '',
  accounts INTEGER NOT NULL DEFAULT 0,
  pending INTEGER NOT NULL DEFAULT 0,
  published_today INTEGER NOT NULL DEFAULT 0,
  failed INTEGER NOT NULL DEFAULT 0,
  speed TEXT NOT NULL DEFAULT '',
  last_error TEXT NOT NULL DEFAULT '',
  last_publish_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL
);
