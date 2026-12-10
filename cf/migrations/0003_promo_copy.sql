-- 官方推广文案（从王牌智媒详情页「推广文案」拉取）
ALTER TABLE episodes ADD COLUMN promo_copy TEXT NOT NULL DEFAULT '';
