-- Facebook 真实发布：主页 ID / Page Access Token；发布失败原因
ALTER TABLE accounts ADD COLUMN external_id TEXT NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN access_token TEXT NOT NULL DEFAULT '';
ALTER TABLE posts ADD COLUMN error TEXT NOT NULL DEFAULT '';
