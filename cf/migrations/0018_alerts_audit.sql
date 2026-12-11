-- 告警配置：每个用户一条，Webhook 推送到飞书 / 钉钉 / 企业微信等群机器人
CREATE TABLE IF NOT EXISTS alert_settings(
  user_id INTEGER PRIMARY KEY,
  webhook TEXT NOT NULL DEFAULT '',
  notify_offline INTEGER NOT NULL DEFAULT 1,
  notify_fail INTEGER NOT NULL DEFAULT 1,
  offline_minutes INTEGER NOT NULL DEFAULT 20,
  updated_at TEXT NOT NULL DEFAULT ''
);

-- 离线告警去重：记录已针对哪个 last_seen_at 发过离线通知
ALTER TABLE clients ADD COLUMN offline_notified_at TEXT NOT NULL DEFAULT '';

-- 关键操作审计
CREATE TABLE IF NOT EXISTS audit_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  actor TEXT NOT NULL DEFAULT '',
  action TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '',
  ip TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_logs(user_id, id);
