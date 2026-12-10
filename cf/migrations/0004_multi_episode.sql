-- 一部剧的多集分别成帖：posts 增加 part（第几集），允许一部剧生成多条帖子
-- Facebook 单条动态只能挂 1 个视频，所以「3 集同发」= 一次操作发布 3 条帖子
CREATE TABLE IF NOT EXISTS posts_new (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  plan_id INTEGER NOT NULL,
  part INTEGER NOT NULL DEFAULT 1,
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

INSERT INTO posts_new(id,plan_id,part,platform,account_id,episode_id,caption,first_comment,link_url,
  video_file,status,adapter,external_post_id,published_at,created_at)
SELECT id,plan_id,1,platform,account_id,episode_id,caption,first_comment,link_url,
  video_file,status,adapter,external_post_id,published_at,created_at FROM posts;

DROP TABLE posts;
ALTER TABLE posts_new RENAME TO posts;
CREATE UNIQUE INDEX IF NOT EXISTS idx_posts_plan_part ON posts(plan_id, part);
