-- 客户端上报的本机主页明细（JSON 数组），仅用于看板展示，不参与服务端规划/发布
ALTER TABLE client_status ADD COLUMN pages TEXT NOT NULL DEFAULT '[]';
