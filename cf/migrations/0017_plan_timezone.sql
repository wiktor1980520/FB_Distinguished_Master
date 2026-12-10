-- 计划模板增加发布时区：时段按该时区解释，任务时间统一存为北京时间
ALTER TABLE plan_templates ADD COLUMN timezone TEXT NOT NULL DEFAULT 'America/New_York';
