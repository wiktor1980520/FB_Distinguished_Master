-- 优化 posts / episodes 高频查询：按剧集/主页统计发布数、回收过期 processing 租约、剧集列表聚合。
CREATE INDEX IF NOT EXISTS idx_posts_episode_status ON posts(episode_id, status);
CREATE INDEX IF NOT EXISTS idx_posts_account_status ON posts(account_id, status);
CREATE INDEX IF NOT EXISTS idx_posts_user_status_lease ON posts(user_id, status, lease_until);
CREATE INDEX IF NOT EXISTS idx_posts_user_status_episode ON posts(user_id, status, episode_id);
