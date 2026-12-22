-- 主页资料巡检：头像/封面是否就绪、最近巡检时间与说明
ALTER TABLE accounts ADD COLUMN avatar_ok INTEGER NOT NULL DEFAULT 0;
ALTER TABLE accounts ADD COLUMN cover_ok INTEGER NOT NULL DEFAULT 0;
ALTER TABLE accounts ADD COLUMN profile_checked_at TEXT NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN profile_note TEXT NOT NULL DEFAULT '';
