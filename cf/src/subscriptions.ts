/** SaaS 订阅与代理授权的价格计算和公共查询。 */
import { nowTs } from "./data";

/** 香港云电脑：元/台/月。 */
export const PRICE_CLOUD_PC_MONTHLY = 370;
/** 软件月使用费首台：元/月。 */
export const PRICE_SOFTWARE_BASE_MONTHLY = 399;
/** 增加机器：元/台/月。 */
export const PRICE_SOFTWARE_EXTRA_MONTHLY = 39.9;

export interface OrderQuote {
  machines: number;
  cloudPcs: number;
  months: number;
  cloudMonthly: number;
  softwareMonthly: number;
  monthly: number;
  total: number;
}

export interface SubscriptionOrderRow {
  id: number;
  order_no: string;
  user_id: number;
  agent_id: number;
  grant_id: number;
  source: string;
  machines: number;
  cloud_pcs: number;
  months: number;
  cloud_monthly: number;
  software_monthly: number;
  monthly_amount: number;
  total_amount: number;
  status: string;
  note: string;
  admin_note: string;
  created_at: string;
  confirmed_at: string;
  confirmed_by: number;
  start_at: string;
  end_at: string;
}

export interface AgentGrantRow {
  id: number;
  agent_id: number;
  machines_total: number;
  machines_used: number;
  cloud_pcs_total: number;
  cloud_pcs_used: number;
  months: number;
  note: string;
  created_by: number;
  created_at: string;
}

export interface CloudComputerRow {
  id: number;
  user_id: number;
  name: string;
  region: string;
  ip: string;
  username: string;
  password_enc: string;
  machine: string;
  order_id: number;
  status: string;
  note: string;
  pc_type?: string;
  pc_info?: string;
  created_at: string;
  updated_at: string;
}

export interface SubscriptionSummary {
  active: boolean;
  machines: number;
  cloudPcs: number;
  expiresAt: string;
  orderCount: number;
}

export function round2(n: number): number {
  return Math.round((Number(n) || 0) * 100) / 100;
}

/** 订单价格：云电脑按台计费；软件首台 399，第 2 台起每台 39.9；再乘以月数。 */
export function quoteOrder(machinesInput: number, cloudPcsInput: number, monthsInput: number): OrderQuote {
  const machines = Math.max(1, Math.min(100, Math.floor(Number(machinesInput) || 1)));
  const cloudPcs = Math.max(0, Math.min(machines, Math.floor(Number(cloudPcsInput) || 0)));
  const months = Math.max(1, Math.min(36, Math.floor(Number(monthsInput) || 1)));
  const cloudMonthly = round2(cloudPcs * PRICE_CLOUD_PC_MONTHLY);
  const softwareMonthly = round2(
    PRICE_SOFTWARE_BASE_MONTHLY + (machines - 1) * PRICE_SOFTWARE_EXTRA_MONTHLY,
  );
  const monthly = round2(cloudMonthly + softwareMonthly);
  return {
    machines,
    cloudPcs,
    months,
    cloudMonthly,
    softwareMonthly,
    monthly,
    total: round2(monthly * months),
  };
}

/** 生成订阅订单号：SUB + 北京时间日期 + 随机 6 位。 */
export function makeOrderNo(): string {
  const d = new Date(Date.now() + 8 * 3600_000);
  const date = d.toISOString().slice(0, 10).replace(/-/g, "");
  const rand = crypto.getRandomValues(new Uint8Array(3));
  const hex = Array.from(rand, (b) => b.toString(16).padStart(2, "0")).join("").toUpperCase();
  return `SUB${date}-${hex}`;
}

/** 当前时间加上 N 个自然月（北京时间口径），输出与 D1 统一的 YYYY-MM-DD HH:MM:SS。 */
export function tsPlusMonths(months: number): string {
  const now = new Date(Date.now() + 8 * 3600_000);
  const targetMonth = now.getUTCMonth() + Math.max(1, Math.floor(months));
  const lastDay = new Date(Date.UTC(now.getUTCFullYear(), targetMonth + 1, 0)).getUTCDate();
  const day = Math.min(now.getUTCDate(), lastDay);
  const dt = new Date(
    Date.UTC(
      now.getUTCFullYear(),
      targetMonth,
      day,
      now.getUTCHours(),
      now.getUTCMinutes(),
      now.getUTCSeconds(),
    ),
  );
  return dt.toISOString().slice(0, 19).replace("T", " ");
}

/** 用户当前生效中的授权汇总（多笔生效订单累加台数，有效期取最晚到期时间）。 */
export async function effectiveSubscription(
  db: D1Database,
  userId: number,
  now = nowTs(),
): Promise<SubscriptionSummary> {
  const rows = await db
    .prepare(
      "SELECT machines, cloud_pcs, end_at FROM subscription_orders" +
        " WHERE user_id=? AND status='active' AND end_at>? ORDER BY end_at DESC",
    )
    .bind(userId, now)
    .all<{ machines: number; cloud_pcs: number; end_at: string }>();
  let machines = 0;
  let cloudPcs = 0;
  let expiresAt = "";
  for (const row of rows.results) {
    machines += Number(row.machines ?? 0);
    cloudPcs += Number(row.cloud_pcs ?? 0);
    if (!expiresAt || row.end_at > expiresAt) expiresAt = row.end_at || "";
  }
  return {
    active: rows.results.length > 0,
    machines,
    cloudPcs,
    expiresAt,
    orderCount: rows.results.length,
  };
}

/** 订单展示状态：已生效但超过到期时间显示为已到期。 */
export function displayOrderStatus(order: { status: string; end_at?: string }, now = nowTs()): string {
  if (order.status === "active" && order.end_at && order.end_at <= now) return "expired";
  return order.status;
}

export function orderStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    pending: "待收款确认",
    active: "已授权生效",
    expired: "已到期",
    rejected: "已拒绝",
  };
  return labels[status] ?? status;
}

export function orderSourceLabel(source: string): string {
  const labels: Record<string, string> = {
    platform: "平台下单",
    agent: "代理商授权",
    admin: "管理员开通",
  };
  return labels[source] ?? source;
}

export function moneyText(n: number): string {
  return `¥${round2(n).toFixed(2)}`;
}
