-- 剧集发布状态：active=正常发布，offline=已下线（不再生成新任务，可重新上线）
ALTER TABLE episodes ADD COLUMN status TEXT NOT NULL DEFAULT 'active';
CREATE INDEX IF NOT EXISTS idx_episodes_user_status ON episodes(user_id, status);
