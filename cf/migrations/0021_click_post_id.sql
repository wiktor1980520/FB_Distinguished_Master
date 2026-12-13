-- 按帖归因：短链带 ?p=<post_id> 时记录到具体帖子（0 表示未带参数的历史/合集点击）
ALTER TABLE clicks ADD COLUMN post_id INTEGER NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS idx_clicks_post ON clicks(post_id);
