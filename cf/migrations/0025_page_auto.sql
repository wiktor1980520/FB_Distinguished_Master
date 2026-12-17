-- 建页自动化开关：仅对新登记的个人号开启自动排队，已有账号保持手动
ALTER TABLE accounts ADD COLUMN page_auto INTEGER NOT NULL DEFAULT 0;
