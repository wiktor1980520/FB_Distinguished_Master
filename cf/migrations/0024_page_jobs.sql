-- 公共主页自动创建：账号主页状态 + 建页任务队列
ALTER TABLE accounts ADD COLUMN page_status TEXT NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN page_theme TEXT NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN warmup_until TEXT NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN page_block_until TEXT NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN source_account_id INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS page_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  account_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT 'Entertainment',
  bio TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'queued',
  attempts INTEGER NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '',
  page_url TEXT NOT NULL DEFAULT '',
  verify_note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- 同一账号同时只允许一条进行中的建页任务
CREATE UNIQUE INDEX IF NOT EXISTS idx_page_jobs_active
  ON page_jobs(account_id) WHERE status IN ('queued','creating','verify_required');
-- 主页名称全局唯一，避免重名导致建页失败
CREATE UNIQUE INDEX IF NOT EXISTS idx_page_jobs_name ON page_jobs(name);
CREATE INDEX IF NOT EXISTS idx_page_jobs_user ON page_jobs(user_id, status);
