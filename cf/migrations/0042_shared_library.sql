-- 剧集全平台共享：内容一份全平台复用，王牌推广链接仍按「用户 × 剧」各自维护
-- 1) episodes 保留 user_id 作为上传者；新增共享素材前缀、文案模板、回收站字段
ALTER TABLE episodes ADD COLUMN asset_prefix TEXT NOT NULL DEFAULT '';
ALTER TABLE episodes ADD COLUMN copy_template TEXT NOT NULL DEFAULT '';
ALTER TABLE episodes ADD COLUMN recycled_at TEXT NOT NULL DEFAULT '';
UPDATE episodes
SET asset_prefix = 'u' || user_id || '/' || COALESCE(NULLIF(external_id, ''), CAST(id AS TEXT))
WHERE asset_prefix = '';
CREATE INDEX IF NOT EXISTS idx_episodes_status_created ON episodes(status, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_episodes_external_uniq
  ON episodes(external_id) WHERE external_id IS NOT NULL AND external_id <> '';

-- 2) 用户自己的王牌推广链接（原样保存，不共享、不改写）
CREATE TABLE IF NOT EXISTS user_drama_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  episode_id INTEGER NOT NULL,
  promo_url TEXT NOT NULL DEFAULT '',
  app_url TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(user_id, episode_id)
);
CREATE INDEX IF NOT EXISTS idx_user_drama_links_episode ON user_drama_links(episode_id);
-- 存量剧链接归属原上传者，已发布帖子与短链目标保持不变
INSERT OR IGNORE INTO user_drama_links(user_id,episode_id,promo_url,app_url,created_at,updated_at)
SELECT user_id, id, COALESCE(promo_url,''), COALESCE(app_url,''), created_at, created_at FROM episodes;

-- 3) 全平台选剧认领，避免多个选剧端同时重复拉取同一部新剧
CREATE TABLE IF NOT EXISTS drama_claims (
  drama_id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL DEFAULT 0,
  machine TEXT NOT NULL DEFAULT '',
  language TEXT NOT NULL DEFAULT '',
  claimed_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

-- 4) 系统定时任务节流状态（如回收站检查）
CREATE TABLE IF NOT EXISTS system_state (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL
);
