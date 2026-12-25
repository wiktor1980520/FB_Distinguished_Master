-- 同源风控联动暂停：记录暂停原因，暂停到期时间复用 accounts.paused_until
ALTER TABLE accounts ADD COLUMN pause_reason TEXT NOT NULL DEFAULT '';
