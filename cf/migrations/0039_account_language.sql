-- 主页语言分类：现有主页默认归为英语，后续可在后台逐个调整；排期按主页语言强制匹配剧集语言。
ALTER TABLE accounts ADD COLUMN language TEXT NOT NULL DEFAULT '英语';
