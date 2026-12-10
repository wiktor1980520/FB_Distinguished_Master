INSERT INTO accounts (platform, name, handle, page_url, status, note, created_at)
SELECT 'facebook', 'Alpha King Official', '@alphaking.official',
       'https://www.facebook.com/alphaking.official', 'active', '主主页，评论区放推广链接',
       strftime('%Y-%m-%dT%H:%M:%S', 'now', '+8 hours')
WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE platform = 'facebook');

INSERT INTO accounts (platform, name, handle, page_url, status, note, created_at)
SELECT 'instagram', 'Alpha King Reels', '@alphaking.official',
       'https://www.instagram.com/alphaking.official', 'active', 'Reels 竖版，bio 放 APP 链接',
       strftime('%Y-%m-%dT%H:%M:%S', 'now', '+8 hours')
WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE platform = 'instagram');

INSERT INTO episodes (external_id, title, series_name, publisher_id, upstream,
                      cover_file, video_file, promo_url, app_url, share_rate, note, created_at)
SELECT '462421', 'Fated to Be the Alpha King''s Family', 'StardustTV 海外短剧', '28512', 'StardustTV',
       'FATED_ALPHA_EP01_cover_3x4.jpg', 'FATED_ALPHA_EP01_9x16.mp4',
       'https://abroad.yd126.com/ab_short/stardusttv/3y2Ha0ZFaB',
       'https://abroad.yd126.com/ab_short/stardusttv/zkqqiPk9WK',
       57.6, 'T+1 结算 · 提现仅限王牌智媒 APP · 口令 981146386',
       strftime('%Y-%m-%dT%H:%M:%S', 'now', '+8 hours')
WHERE NOT EXISTS (SELECT 1 FROM episodes);

INSERT OR IGNORE INTO links (code, target_url, kind, account_id, episode_id, created_at)
SELECT 'akfb1p', 'https://abroad.yd126.com/ab_short/stardusttv/3y2Ha0ZFaB', 'episode', id,
       (SELECT id FROM episodes ORDER BY id LIMIT 1), strftime('%Y-%m-%dT%H:%M:%S', 'now', '+8 hours')
FROM accounts WHERE platform = 'facebook' LIMIT 1;

INSERT OR IGNORE INTO links (code, target_url, kind, account_id, episode_id, created_at)
SELECT 'akfb1a', 'https://abroad.yd126.com/ab_short/stardusttv/zkqqiPk9WK', 'app', id,
       (SELECT id FROM episodes ORDER BY id LIMIT 1), strftime('%Y-%m-%dT%H:%M:%S', 'now', '+8 hours')
FROM accounts WHERE platform = 'facebook' LIMIT 1;

INSERT OR IGNORE INTO links (code, target_url, kind, account_id, episode_id, created_at)
SELECT 'akig2p', 'https://abroad.yd126.com/ab_short/stardusttv/3y2Ha0ZFaB', 'episode', id,
       (SELECT id FROM episodes ORDER BY id LIMIT 1), strftime('%Y-%m-%dT%H:%M:%S', 'now', '+8 hours')
FROM accounts WHERE platform = 'instagram' LIMIT 1;

INSERT OR IGNORE INTO links (code, target_url, kind, account_id, episode_id, created_at)
SELECT 'akig2a', 'https://abroad.yd126.com/ab_short/stardusttv/zkqqiPk9WK', 'app', id,
       (SELECT id FROM episodes ORDER BY id LIMIT 1), strftime('%Y-%m-%dT%H:%M:%S', 'now', '+8 hours')
FROM accounts WHERE platform = 'instagram' LIMIT 1;
