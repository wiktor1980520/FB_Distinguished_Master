-- 运行日志改为：客户端本地数据库全量保存，按需上传 R2 临时分析，用完即删
-- 服务端不再存储日志正文，只保存拉取请求的元数据
CREATE TABLE IF NOT EXISTS log_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  machine TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT '',
  hours REAL NOT NULL DEFAULT 24,
  keyword TEXT NOT NULL DEFAULT '',
  version TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  parts INTEGER NOT NULL DEFAULT 0,
  lines INTEGER NOT NULL DEFAULT 0,
  requested_at TEXT NOT NULL,
  uploaded_at TEXT NOT NULL DEFAULT '',
  analyzed_at TEXT NOT NULL DEFAULT '',
  expires_at TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_log_requests_user ON log_requests(user_id, id);
CREATE INDEX IF NOT EXISTS idx_log_requests_pending ON log_requests(user_id, machine, status, id);

-- 清理旧的服务端日志表（历史数据不再保留，日志正文只存在客户端本机）
DROP TABLE IF EXISTS client_logs;
