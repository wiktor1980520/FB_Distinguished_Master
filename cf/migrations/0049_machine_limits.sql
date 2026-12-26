-- 发布机器容量与个人号接入节奏：记录机器角色、每日新接个人号次数
ALTER TABLE clients ADD COLUMN role TEXT NOT NULL DEFAULT 'publish';
UPDATE clients
SET role = COALESCE(
  (SELECT cs.role FROM client_status cs WHERE cs.client_id = clients.id),
  'publish'
);

CREATE TABLE IF NOT EXISTS machine_intake_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  machine TEXT NOT NULL,
  account_id INTEGER NOT NULL,
  intake_date TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_machine_intake_unique
  ON machine_intake_log(user_id, machine, account_id, intake_date);
CREATE INDEX IF NOT EXISTS idx_machine_intake_day
  ON machine_intake_log(user_id, machine, intake_date);

-- 同一台机器同一自然日最多新接 1 个不同个人号（由数据库兜底，防止并发绕过）
CREATE TRIGGER IF NOT EXISTS trg_machine_intake_one_per_day
BEFORE INSERT ON machine_intake_log
WHEN EXISTS (
  SELECT 1 FROM machine_intake_log
  WHERE user_id = NEW.user_id
    AND machine = NEW.machine
    AND intake_date = NEW.intake_date
    AND account_id <> NEW.account_id
)
BEGIN
  SELECT RAISE(IGNORE);
END;
