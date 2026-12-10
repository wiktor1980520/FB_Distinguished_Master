-- 运营计划模板：可定义多套（阶段/时段/剧集范围），账号选择其一
CREATE TABLE IF NOT EXISTS plan_templates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  stages TEXT NOT NULL DEFAULT '3:1,7:2,14:3,0:2',
  daily_slots TEXT NOT NULL DEFAULT '10:00,20:00',
  drama_scope TEXT NOT NULL DEFAULT 'all',
  drama_ids TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_plan_templates_user ON plan_templates(user_id);

ALTER TABLE account_plans ADD COLUMN template_id INTEGER NOT NULL DEFAULT 0;

-- 已有账号计划迁移到「默认计划（全部剧集）」
INSERT INTO plan_templates(user_id,name,stages,daily_slots,drama_scope,drama_ids,created_at,updated_at)
SELECT DISTINCT user_id,'默认计划（全部剧集）',stages,daily_slots,'all','[]',
  strftime('%Y-%m-%dT%H:%M:%S','now','+8 hours'),strftime('%Y-%m-%dT%H:%M:%S','now','+8 hours')
FROM account_plans;

UPDATE account_plans SET template_id=(
  SELECT t.id FROM plan_templates t WHERE t.user_id=account_plans.user_id ORDER BY t.id LIMIT 1
) WHERE template_id=0;
