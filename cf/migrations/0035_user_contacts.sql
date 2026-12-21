-- 注册必填联系信息：联系人、联系电话、联系邮箱
ALTER TABLE users ADD COLUMN contact_name TEXT NOT NULL DEFAULT '';
ALTER TABLE users ADD COLUMN contact_phone TEXT NOT NULL DEFAULT '';
ALTER TABLE users ADD COLUMN contact_email TEXT NOT NULL DEFAULT '';
