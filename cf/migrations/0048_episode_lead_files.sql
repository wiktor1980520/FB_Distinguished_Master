CREATE TABLE IF NOT EXISTS episode_lead_files (
  episode_id INTEGER NOT NULL,
  file_name TEXT NOT NULL,
  merged_at TEXT NOT NULL,
  PRIMARY KEY (episode_id, file_name)
);
