-- 浏览器环境刷新标记：服务端设置后，客户端会从来源个人号重新复制登录态并更新环境元数据。
ALTER TABLE browser_envs ADD COLUMN refresh_from_source_at TEXT NOT NULL DEFAULT '';
