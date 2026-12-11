-- 机器最近上报的接入位置（Cloudflare 边缘地理信息）
ALTER TABLE client_status ADD COLUMN last_country TEXT NOT NULL DEFAULT '';
ALTER TABLE client_status ADD COLUMN last_city TEXT NOT NULL DEFAULT '';
ALTER TABLE client_status ADD COLUMN last_colo TEXT NOT NULL DEFAULT '';
