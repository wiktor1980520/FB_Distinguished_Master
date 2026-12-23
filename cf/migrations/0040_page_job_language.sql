-- 建页任务语言：决定生成的公共主页语言分类、名称/简介语言，以及头像封面取材语言。
ALTER TABLE page_jobs ADD COLUMN language TEXT NOT NULL DEFAULT '英语';
