-- 爆款短剧参考列表：本机采集器定时上传快照，选剧程序拉取最新快照做优先选剧
CREATE TABLE IF NOT EXISTS hit_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  source TEXT NOT NULL DEFAULT '',
  doc_url TEXT NOT NULL DEFAULT '',
  fetched_at TEXT NOT NULL DEFAULT '',
  row_count INTEGER NOT NULL DEFAULT 0,
  checksum TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'ok',
  error TEXT NOT NULL DEFAULT '',
  machine TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_hit_snapshots_user ON hit_snapshots(user_id, id);

CREATE TABLE IF NOT EXISTS hit_dramas (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  snapshot_id INTEGER NOT NULL,
  row_no INTEGER NOT NULL DEFAULT 0,
  title TEXT NOT NULL DEFAULT '',
  norm_title TEXT NOT NULL DEFAULT '',
  series_key TEXT NOT NULL DEFAULT '',
  alt_titles TEXT NOT NULL DEFAULT '',
  platform TEXT NOT NULL DEFAULT '',
  rank_no INTEGER NOT NULL DEFAULT 0,
  hot REAL NOT NULL DEFAULT 0,
  episodes INTEGER NOT NULL DEFAULT 0,
  release_date TEXT NOT NULL DEFAULT '',
  tags TEXT NOT NULL DEFAULT '',
  raw_json TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_hit_dramas_snapshot ON hit_dramas(user_id, snapshot_id);
CREATE INDEX IF NOT EXISTS idx_hit_dramas_norm ON hit_dramas(user_id, norm_title);
