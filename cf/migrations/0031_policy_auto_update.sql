-- 客户端自动升级：1=服务端强制自动升级（优先于客户端本机设置），0=跟随客户端设置
ALTER TABLE publish_policy ADD COLUMN auto_update INTEGER NOT NULL DEFAULT 0;
