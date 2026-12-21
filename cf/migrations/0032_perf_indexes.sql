-- D1 额度优化：补齐高频查询缺失的索引，避免全表扫描放大行读
-- 领取任务：按用户+账号+状态+租约（含 NOT EXISTS 判断 processing）
CREATE INDEX IF NOT EXISTS idx_posts_user_account_status ON posts(user_id, account_id, status, lease_until);
-- 领取任务：按用户+状态过滤待发布/失败任务与异常恢复
CREATE INDEX IF NOT EXISTS idx_posts_user_status ON posts(user_id, status);
-- 统计今日已发布：按用户+状态+发布时间范围（替代 substr 全扫）
CREATE INDEX IF NOT EXISTS idx_posts_user_status_pub ON posts(user_id, status, published_at);
-- 看板剧集统计：按剧聚合已发布帖子
CREATE INDEX IF NOT EXISTS idx_posts_user_episode_status ON posts(user_id, episode_id, status);
-- 按用户+计划时间取未来待发布计划
CREATE INDEX IF NOT EXISTS idx_plans_user_sched ON plans(user_id, scheduled_at);
-- 领取任务：按用户+平台+状态+归属机器筛账号
CREATE INDEX IF NOT EXISTS idx_accounts_user_platform ON accounts(user_id, platform, status, machine);
-- 链接查询：按账号+剧+类型取短链；按剧聚合点击
CREATE INDEX IF NOT EXISTS idx_links_acc_ep_kind ON links(account_id, episode_id, kind);
CREATE INDEX IF NOT EXISTS idx_links_episode ON links(episode_id);
-- 点击统计：按链接+时间统计今日点击
CREATE INDEX IF NOT EXISTS idx_clicks_link_ts ON clicks(link_id, ts);
-- 看板帖子互动：取每个帖子最新一条快照
CREATE INDEX IF NOT EXISTS idx_post_metrics_post_id ON post_metrics(post_id, id);
