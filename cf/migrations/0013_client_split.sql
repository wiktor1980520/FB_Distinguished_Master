-- 发布策略、客户端角色、失败暂停与运行日志
CREATE TABLE IF NOT EXISTS publish_policy(
  user_id INTEGER PRIMARY KEY,
  windows TEXT NOT NULL DEFAULT '09:00-12:00,18:00-22:00',
  daily_limit INTEGER NOT NULL DEFAULT 2,
  interval_min INTEGER NOT NULL DEFAULT 10,
  interval_max INTEGER NOT NULL DEFAULT 30,
  new_account_days INTEGER NOT NULL DEFAULT 3,
  new_account_daily INTEGER NOT NULL DEFAULT 1,
  fail_pause_count INTEGER NOT NULL DEFAULT 3,
  fail_cooldown_min INTEGER NOT NULL DEFAULT 60,
  report_interval_sec INTEGER NOT NULL DEFAULT 300,
  updated_at TEXT NOT NULL DEFAULT ''
);

ALTER TABLE accounts ADD COLUMN fail_streak INTEGER NOT NULL DEFAULT 0;
ALTER TABLE accounts ADD COLUMN paused_until TEXT NOT NULL DEFAULT '';

ALTER TABLE client_status ADD COLUMN role TEXT NOT NULL DEFAULT 'publish';

CREATE TABLE IF NOT EXISTS client_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  machine TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'publish',
  version TEXT NOT NULL DEFAULT '',
  ts TEXT NOT NULL,
  level TEXT NOT NULL DEFAULT 'info',
  msg TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_client_logs_machine_ts ON client_logs(machine, ts);
CREATE INDEX IF NOT EXISTS idx_client_logs_ts ON client_logs(ts);
