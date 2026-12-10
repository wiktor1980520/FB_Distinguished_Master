CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform TEXT NOT NULL,
  name TEXT NOT NULL,
  handle TEXT,
  page_url TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  note TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS episodes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  external_id TEXT,
  title TEXT NOT NULL,
  series_name TEXT,
  publisher_id TEXT,
  upstream TEXT,
  cover_file TEXT,
  video_file TEXT,
  promo_url TEXT,
  app_url TEXT,
  share_rate REAL NOT NULL DEFAULT 57.6,
  note TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code TEXT UNIQUE NOT NULL,
  target_url TEXT NOT NULL,
  kind TEXT NOT NULL,
  account_id INTEGER,
  episode_id INTEGER,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  episode_id INTEGER NOT NULL,
  account_id INTEGER NOT NULL,
  platform TEXT NOT NULL,
  scheduled_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'planned',
  note TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  plan_id INTEGER UNIQUE NOT NULL,
  platform TEXT NOT NULL,
  account_id INTEGER NOT NULL,
  episode_id INTEGER NOT NULL,
  caption TEXT NOT NULL,
  first_comment TEXT,
  link_url TEXT NOT NULL,
  video_file TEXT,
  status TEXT NOT NULL DEFAULT 'draft',
  adapter TEXT,
  external_post_id TEXT,
  published_at TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clicks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  link_id INTEGER NOT NULL,
  ts TEXT NOT NULL,
  ip TEXT,
  ua TEXT,
  referer TEXT,
  country TEXT,
  city TEXT,
  colo TEXT
);

CREATE INDEX IF NOT EXISTS idx_clicks_link ON clicks(link_id);
CREATE INDEX IF NOT EXISTS idx_clicks_ts ON clicks(ts);
CREATE INDEX IF NOT EXISTS idx_links_account ON links(account_id);
CREATE INDEX IF NOT EXISTS idx_plans_scheduled ON plans(scheduled_at);
