-- SaaS 商业化：推荐关系、订阅订单、代理商批量授权、云电脑登录信息
ALTER TABLE users ADD COLUMN invited_by INTEGER NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS idx_users_invited_by ON users(invited_by);

CREATE TABLE IF NOT EXISTS subscription_orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  order_no TEXT NOT NULL UNIQUE,
  user_id INTEGER NOT NULL,
  agent_id INTEGER NOT NULL DEFAULT 0,
  grant_id INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL DEFAULT 'platform',
  machines INTEGER NOT NULL DEFAULT 1,
  cloud_pcs INTEGER NOT NULL DEFAULT 0,
  months INTEGER NOT NULL DEFAULT 1,
  cloud_monthly REAL NOT NULL DEFAULT 0,
  software_monthly REAL NOT NULL DEFAULT 0,
  monthly_amount REAL NOT NULL DEFAULT 0,
  total_amount REAL NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'pending',
  note TEXT NOT NULL DEFAULT '',
  admin_note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  confirmed_at TEXT NOT NULL DEFAULT '',
  confirmed_by INTEGER NOT NULL DEFAULT 0,
  start_at TEXT NOT NULL DEFAULT '',
  end_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sub_orders_user ON subscription_orders(user_id, id);
CREATE INDEX IF NOT EXISTS idx_sub_orders_status ON subscription_orders(status, id);
CREATE INDEX IF NOT EXISTS idx_sub_orders_agent ON subscription_orders(agent_id, id);

CREATE TABLE IF NOT EXISTS agent_grants (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  agent_id INTEGER NOT NULL,
  machines_total INTEGER NOT NULL DEFAULT 0,
  machines_used INTEGER NOT NULL DEFAULT 0,
  cloud_pcs_total INTEGER NOT NULL DEFAULT 0,
  cloud_pcs_used INTEGER NOT NULL DEFAULT 0,
  months INTEGER NOT NULL DEFAULT 1,
  note TEXT NOT NULL DEFAULT '',
  created_by INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_grants_agent ON agent_grants(agent_id, id);

CREATE TABLE IF NOT EXISTS cloud_computers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  region TEXT NOT NULL DEFAULT '香港',
  ip TEXT NOT NULL DEFAULT '',
  username TEXT NOT NULL DEFAULT '',
  password_enc TEXT NOT NULL DEFAULT '',
  machine TEXT NOT NULL DEFAULT '',
  order_id INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'active',
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_cloud_pcs_user ON cloud_computers(user_id, id);
