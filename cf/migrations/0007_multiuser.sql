-- 多用户：用户表 + 全业务表按 user_id 隔离
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL DEFAULT 'user',
  password_hash TEXT NOT NULL,
  api_token TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL
);

ALTER TABLE accounts ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1;
ALTER TABLE episodes ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1;
ALTER TABLE links ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1;
ALTER TABLE plans ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1;
ALTER TABLE posts ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1;
ALTER TABLE clicks ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1;

CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(user_id);
CREATE INDEX IF NOT EXISTS idx_episodes_user ON episodes(user_id);
CREATE INDEX IF NOT EXISTS idx_links_user ON links(user_id);
CREATE INDEX IF NOT EXISTS idx_plans_user ON plans(user_id);
CREATE INDEX IF NOT EXISTS idx_posts_user ON posts(user_id);
CREATE INDEX IF NOT EXISTS idx_clicks_user ON clicks(user_id);
