-- 主页/浏览器环境跨机器一键迁移任务
CREATE TABLE IF NOT EXISTS env_migrations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  source_machine TEXT NOT NULL DEFAULT '',
  target_machine TEXT NOT NULL DEFAULT '',
  account_ids TEXT NOT NULL DEFAULT '[]',
  env_ids TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'pending_source',
  package_json TEXT NOT NULL DEFAULT '',
  package_bytes INTEGER NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '',
  source_cleaned_at TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_env_migrations_machine ON env_migrations(user_id, status, source_machine, target_machine);
