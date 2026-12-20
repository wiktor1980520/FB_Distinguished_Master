-- 全局浏览器环境注册表：一账号一环境一指纹，跨机器统一编号与租约
CREATE TABLE IF NOT EXISTS browser_envs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  env_id TEXT NOT NULL UNIQUE,
  user_id INTEGER NOT NULL,
  account_id INTEGER,
  platform TEXT NOT NULL DEFAULT 'facebook_profile',
  machine_id TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  fingerprint_version INTEGER NOT NULL DEFAULT 1,
  fingerprint_json TEXT NOT NULL DEFAULT '',
  fingerprint_hash TEXT NOT NULL DEFAULT '',
  egress_region TEXT NOT NULL DEFAULT '',
  timezone TEXT NOT NULL DEFAULT '',
  lease_machine TEXT NOT NULL DEFAULT '',
  lease_token TEXT NOT NULL DEFAULT '',
  lease_until TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT '',
  last_used_at TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_browser_envs_account
  ON browser_envs(user_id, platform, account_id);
CREATE INDEX IF NOT EXISTS idx_browser_envs_user
  ON browser_envs(user_id, env_id);
CREATE INDEX IF NOT EXISTS idx_browser_envs_machine
  ON browser_envs(user_id, machine_id);
CREATE INDEX IF NOT EXISTS idx_browser_envs_lease
  ON browser_envs(user_id, lease_until);
