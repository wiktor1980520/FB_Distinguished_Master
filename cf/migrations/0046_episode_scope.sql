ALTER TABLE users ADD COLUMN allow_shared_episodes INTEGER NOT NULL DEFAULT 1;

CREATE TABLE IF NOT EXISTS user_episode_uploads (
  user_id INTEGER NOT NULL,
  episode_id INTEGER NOT NULL,
  source TEXT NOT NULL DEFAULT 'upload',
  first_uploaded_at TEXT NOT NULL,
  last_uploaded_at TEXT NOT NULL,
  PRIMARY KEY (user_id, episode_id)
);

CREATE INDEX IF NOT EXISTS idx_user_episode_uploads_episode ON user_episode_uploads(episode_id);

INSERT OR IGNORE INTO user_episode_uploads(user_id, episode_id, source, first_uploaded_at, last_uploaded_at)
SELECT user_id, id, 'legacy', created_at, created_at FROM episodes;
