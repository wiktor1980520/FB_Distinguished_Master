/** 爆款短剧参考列表：列名识别、数据标准化与剧名匹配键。 */

export interface HitRowInput {
  [key: string]: unknown;
}

export interface NormalizedHitRow {
  row_no: number;
  title: string;
  norm_title: string;
  series_key: string;
  alt_titles: string;
  platform: string;
  rank_no: number;
  hot: number;
  episodes: number;
  release_date: string;
  tags: string;
  raw_json: string;
}

/** 与客户端 _norm_hit_title 保持一致的匹配键：NFKC + 小写 + 仅保留字母数字和中文。 */
export function normalizeHitKey(text: unknown): string {
  return String(text ?? "")
    .normalize("NFKC")
    .toLowerCase()
    .replace(/[^a-z0-9\u4e00-\u9fff]+/g, "");
}

export function hitSeriesKey(title: string): string {
  let s = String(title ?? "")
    .normalize("NFKC")
    .toLowerCase()
    .replace(/\bseason\s*\d+\b/g, "")
    .replace(/第\s*\d+\s*[季部]/g, "")
    .replace(/[^a-z0-9\u4e00-\u9fff]+/g, "")
    .replace(/\d+$/, "");
  return s;
}

function cellText(value: unknown): string {
  if (value == null) return "";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return String(value).trim();
  }
  if (Array.isArray(value)) {
    return value
      .map((v) => cellText(v))
      .filter(Boolean)
      .join(" ")
      .trim();
  }
  if (typeof value === "object") {
    const obj = value as Record<string, unknown>;
    for (const key of ["text", "name", "value", "title", "label", "display_name", "en_name"]) {
      if (obj[key] != null) {
        const t = cellText(obj[key]);
        if (t) return t;
      }
    }
  }
  return "";
}

function pickByPatterns(
  row: HitRowInput,
  patterns: RegExp[],
  reject?: RegExp,
): { key: string; value: string } | null {
  for (const pattern of patterns) {
    for (const [key, value] of Object.entries(row)) {
      const k = key.trim();
      if (reject && reject.test(k)) continue;
      if (!pattern.test(k)) continue;
      const text = cellText(value);
      if (text) return { key: k, value: text };
    }
  }
  return null;
}

const TITLE_PATS = [
  /^(剧名|短剧名称|短剧名|剧集名称|剧目名称|任务名称|名称|短剧|剧目|标题|drama|title)$/i,
  /(剧名|短剧名|剧集名|剧目名|任务名称|title|drama)/i,
];
const TITLE_REJECT = /(剧场|平台|id$|编号|链接|url|封面|cover|logo|icon|题材|类型|标签|分类)/i;

const PLATFORM_PATS = [
  /^(平台|剧场|剧场方|供应商|来源|渠道|platform|theater|source)$/i,
  /(平台|剧场|供应商|渠道|theater|platform)/i,
];
const PLATFORM_REJECT = /(链接|url|id$|编号|账号|名称|剧名|title)/i;

const RANK_PATS = [
  /^(排名|榜位|名次|榜单排名|rank|rank_no|no\.?|#)$/i,
  /(排名|名次|榜位|rank)/i,
];
const RANK_REJECT = /(变化|趋势|升降|涨跌|环比|同比|率|占比)/;

const HOT_PATS = [
  /^(热度|热度值|热度指数|综合指数|综合热度|综合评分|播放量|播放次数|曝光量|曝光|消耗量|消耗|gmv|流水|营收|销售额|指数|分数|heat|hot|score|views|plays|impressions)$/i,
  /(热度|播放量|曝光量|消耗|gmv|heat|score|views|plays|指数)/i,
];
const HOT_REJECT = /(变化|趋势|升降|涨跌|环比|同比|率|占比|人数|uv|排名)/;

const EPISODE_PATS = [
  /^(集数|总集数|总集|集|episodes?|episode_count)$/i,
  /(集数|总集|episodes?)/i,
];
const EPISODE_REJECT = /(变化|更新|集均)/;

const DATE_PATS = [
  /^(上线日期|上线时间|首播日期|首播时间|日期|时间|上线|release_date|release|date|online_date)$/i,
  /(上线|首播|release|date)/i,
];
const DATE_REJECT = /(更新|抓取|采集|创建|变化)/;

const TAGS_PATS = [
  /^(题材|类型|标签|分类|剧情类型|语言|genre|tags?|language)$/i,
  /(题材|类型|标签|分类|genre|tag|语言|language)/i,
];
const TAGS_REJECT = /(链接|url|id$)/;

const ALT_TITLE_PATS = [
  /(别名|又名|英文名|中文名|外文名|其他名称|其他译名|alias|aka|english)/i,
  /(剧名|短剧名|剧集名|title)/i,
];
const ALT_TITLE_REJECT = TITLE_REJECT;

const CONTACT_COL_RE =
  /^(vid|s_vid|openid|unionid|corp_id|corp_name|userid|user_id|external_userid|uid|xid|drive_uin|user_type|avatar|extern_avatar|mobile|phone|email)$/i;
const RANKING_COL_RE =
  /(剧名|短剧|剧集|剧目|任务名称|剧场|平台|综合指数|充值指数|广告指数|热度|排名|上线时间|指数|播放量|名称|标题|title|drama|platform|score|rank|heat|views)/i;

/** 识别企业成员/联系人列表或没有榜单特征的 JSON，避免被误当作爆款短剧榜单入库。 */
export function isSuspiciousHitlistPayload(columns: string[], rows: Record<string, unknown>[]): boolean {
  const cols = columns.length
    ? columns
    : Array.from(new Set(rows.slice(0, 5).flatMap((r) => Object.keys(r))));
  if (!cols.length) return true;
  const contactCols = cols.filter((c) => CONTACT_COL_RE.test(String(c).trim())).length;
  if (contactCols >= 2) return true;
  return !cols.some((c) => RANKING_COL_RE.test(String(c)));
}

export function parseLooseNumber(raw: unknown): number {
  const s = cellText(raw).normalize("NFKC").replace(/,/g, "");
  const m = s.match(/-?\d+(?:\.\d+)?/);
  if (!m || m.index == null) return 0;
  let n = Number(m[0]);
  if (!Number.isFinite(n)) return 0;
  const tail = s.slice(m.index + m[0].length).trim();
  if (/亿/.test(tail)) n *= 1e8;
  else if (/万|w/i.test(tail)) n *= 1e4;
  else if (/千|k/i.test(tail)) n *= 1e3;
  else if (/m/i.test(tail)) n *= 1e6;
  return Math.round(n * 100) / 100;
}

export function normalizeHitRows(
  columns: string[],
  rows: HitRowInput[],
): { rows: NormalizedHitRow[]; skipped: number } {
  const out: NormalizedHitRow[] = [];
  let skipped = 0;
  let serial = 0;
  for (const row of rows) {
    if (!row || typeof row !== "object" || Array.isArray(row)) {
      skipped++;
      continue;
    }
    serial++;
    const pickedTitle = pickByPatterns(row, TITLE_PATS, TITLE_REJECT);
    let title = pickedTitle?.value ?? "";
    if (!title && columns.length) {
      // 有些表头不在自动识别范围内：逐列扫描找最像剧名的列
      for (const col of columns) {
        if (TITLE_REJECT.test(col)) continue;
        const text = cellText(row[col]);
        if (text && !/^\d+$/.test(text)) {
          title = text;
          break;
        }
      }
    }
    title = title.replace(/\s+/g, " ").trim();
    const norm = normalizeHitKey(title);
    if (!title || !norm) {
      skipped++;
      continue;
    }
    const altSet = new Set<string>();
    for (const pattern of ALT_TITLE_PATS) {
      for (const [k, v] of Object.entries(row)) {
        if (ALT_TITLE_REJECT.test(k) || !pattern.test(k)) continue;
        const t = cellText(v).replace(/\s+/g, " ").trim();
        if (t && t !== title) altSet.add(t);
      }
    }
    const platform = pickByPatterns(row, PLATFORM_PATS, PLATFORM_REJECT)?.value ?? "";
    const rankText = pickByPatterns(row, RANK_PATS, RANK_REJECT)?.value ?? "";
    const hotText = pickByPatterns(row, HOT_PATS, HOT_REJECT)?.value ?? "";
    const episodeText = pickByPatterns(row, EPISODE_PATS, EPISODE_REJECT)?.value ?? "";
    const release = pickByPatterns(row, DATE_PATS, DATE_REJECT)?.value ?? "";
    const tags = pickByPatterns(row, TAGS_PATS, TAGS_REJECT)?.value ?? "";
    let rank = Math.floor(parseLooseNumber(rankText));
    if (rank < 0) rank = 0;
    let rawRank = rank;
    if (!rawRank) {
      // 没提供排名时用原始行顺序作为展示顺序
      rawRank = serial;
    }
    out.push({
      row_no: serial,
      title,
      norm_title: norm,
      series_key: hitSeriesKey(title),
      alt_titles: JSON.stringify(Array.from(altSet).slice(0, 6)),
      platform: platform.slice(0, 120),
      rank_no: Math.min(rank, 1_000_000),
      hot: parseLooseNumber(hotText),
      episodes: Math.max(0, Math.floor(parseLooseNumber(episodeText))),
      release_date: release.slice(0, 80),
      tags: tags.slice(0, 200),
      raw_json: JSON.stringify(row).slice(0, 2000),
    });
    // rawRank 暂不输出，保留变量提示列识别已覆盖序号场景
    void rawRank;
  }
  return { rows: out, skipped };
}

/** 简单稳定的字符串校验和，用于判断采集内容是否变化（FNV-1a 32 位）。 */
export function fnv1a(text: string): string {
  let hash = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return hash.toString(16).padStart(8, "0");
}
