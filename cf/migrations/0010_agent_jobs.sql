-- Phase 1：服务端下发发布任务到云电脑客户端
-- accounts.machine：账号归属的机器名（客户端同步时绑定）
-- posts.lease_until：任务领取租约，避免多端重复发布；过期后自动回收重试
ALTER TABLE accounts ADD COLUMN machine TEXT NOT NULL DEFAULT '';
ALTER TABLE posts ADD COLUMN lease_until TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_accounts_machine ON accounts(user_id, machine);
