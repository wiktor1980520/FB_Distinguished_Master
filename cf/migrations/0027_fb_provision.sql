-- 服务端导入 FB 账号并自动分发给客户端（凭证 AES-GCM 加密，D1 只存密文）
ALTER TABLE accounts ADD COLUMN assigned_machine TEXT NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN last_error TEXT NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN manual_note TEXT NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN provision_lease_until TEXT NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN provision_attempts INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS fb_credentials (
  account_id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL,
  fb_uid TEXT NOT NULL,
  email TEXT NOT NULL DEFAULT '',
  password_enc TEXT NOT NULL DEFAULT '',
  twofa_enc TEXT NOT NULL DEFAULT '',
  cookie_enc TEXT NOT NULL DEFAULT '',
  cred_updated_at TEXT NOT NULL DEFAULT '',
  verify_state TEXT NOT NULL DEFAULT 'pending',
  verify_note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_fb_credentials_uid ON fb_credentials(user_id, fb_uid);
CREATE INDEX IF NOT EXISTS idx_fb_credentials_account ON fb_credentials(account_id);
