-- 发布策略与已排计划的同步检查状态（每 2 小时检查一次）
CREATE TABLE IF NOT EXISTS policy_sync (
  user_id INTEGER PRIMARY KEY,
  policy_sig TEXT NOT NULL DEFAULT '',
  last_reschedule_at TEXT NOT NULL DEFAULT '',
  checked_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT ''
);
