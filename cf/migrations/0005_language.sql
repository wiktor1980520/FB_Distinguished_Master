-- 剧集语言：客户端从推广列表同步；缺失时 Worker 按标题/官方文案推断
ALTER TABLE episodes ADD COLUMN language TEXT NOT NULL DEFAULT '';
