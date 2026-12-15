-- 互动采集诊断：解析为 0 时保存页面文本样本，便于修正关键词
ALTER TABLE post_metrics ADD COLUMN raw_text TEXT NOT NULL DEFAULT '';
