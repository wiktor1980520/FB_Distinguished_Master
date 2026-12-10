-- 客户端自动发布抓到的帖子链接（服务端记录，便于看板核对）
ALTER TABLE posts ADD COLUMN post_url TEXT NOT NULL DEFAULT '';
