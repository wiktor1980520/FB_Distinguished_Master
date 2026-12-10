-- 账号运营计划：每个账号一套全生命周期节奏，每日自动生成次日任务
CREATE TABLE IF NOT EXISTS account_plans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  account_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  start_date TEXT NOT NULL,
  stages TEXT NOT NULL DEFAULT '3:1,7:2,14:3,0:2',
  daily_slots TEXT NOT NULL DEFAULT '10:00,20:00',
  timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
  cursor_index INTEGER NOT NULL DEFAULT 0,
  last_generated TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_account_plans_account ON account_plans(account_id);
CREATE INDEX IF NOT EXISTS idx_account_plans_user ON account_plans(user_id, status);

-- 帖子来源：manual = 人工计划，account_plan = 账号计划自动生成
ALTER TABLE posts ADD COLUMN source TEXT NOT NULL DEFAULT 'manual';

-- 同一账号每天只允许一条自动计划批次（防止并发重复生成）
CREATE UNIQUE INDEX IF NOT EXISTS idx_plans_auto_date ON plans(account_id, note) WHERE note LIKE '自动计划%';
