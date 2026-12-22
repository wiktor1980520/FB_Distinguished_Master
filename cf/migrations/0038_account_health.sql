-- 主页健康巡检：记录主页是否被限制发布/登录失效等异常
ALTER TABLE accounts ADD COLUMN health TEXT NOT NULL DEFAULT '';
