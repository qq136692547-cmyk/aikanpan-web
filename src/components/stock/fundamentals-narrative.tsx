import type { StockFinancials } from "@/lib/api";

/**
 * 基本面概览 —— 把财务指标的数字转成可读的状态描述。
 *
 * 为什么要这个组件：个股页原来只把 ROE / 毛利率 / 营收增速以「标签 + 数字」的形式
 * 摆在 tab 里，搜索引擎读到的是数字罗列，不是内容；而且 83 个页面长得一模一样。
 * 这里不新增任何数据源、不编造任何数字，只把已有字段写成句子——因为每只股票的
 * 数值不同，生成的文字天然不同，模板同构问题随之消失。
 *
 * 必须是服务端组件：原来财务数据藏在 `"use client"` 的 StockTabs 里，且只有点开
 * 「财务数据」tab 才渲染，首屏 HTML 里根本没有。爬虫看不到的内容等于不存在。
 */

/** 后端 source 是英文代号，翻成可读来源名；未知代号原样输出，不猜。 */
const SOURCE_NAME: Record<string, string> = {
  "sina-finance": "新浪财经",
};

function fmtPct(value: number): string {
  return value.toFixed(2);
}

/** 报告期 20260930 → 「2026 年三季报（20260930）」；格式不对就不输出这半句。 */
function periodText(period: string | undefined): string | null {
  if (!period || !/^\d{8}$/.test(period)) return null;
  const year = period.slice(0, 4);
  const month = period.slice(4, 6);
  const label =
    month === "03"
      ? "一季报"
      : month === "06"
        ? "中报"
        : month === "09"
          ? "三季报"
          : month === "12"
            ? "年报"
            : null;
  return label ? `${year} 年${label}（${period}）` : `${year} 年 ${Number(month)} 月报告期（${period}）`;
}

export function FundamentalsNarrative({
  financials,
  stockName,
}: {
  financials: StockFinancials | null;
  stockName: string;
}) {
  // available:false 或整个 metrics 缺失 → 整段不输出。
  // 绝不能降级成「暂无财务数据」这种占位——那又是一个 83 页共用的模板句子。
  if (!financials || financials.available === false) return null;
  const metrics = financials.metrics;
  if (!metrics) return null;

  // 分档口径来自后端 evaluation.dimensions[].status（优秀/一般/较差）。
  // 它的 key 与 metrics 字段名一一对应（实测：revenue_yoy_pct / profit_yoy_pct / roe_pct / gross_margin_pct）。
  const statusByKey = new Map(
    (financials.evaluation?.dimensions ?? []).map((d) => [d.key, d.status] as const),
  );
  const tail = (key: string): string => {
    const status = statusByKey.get(key);
    // 「优秀/一般/较差」是本平台的分档口径，不是投资评级——文案里必须说清这点。
    return status ? `，按本平台分档口径属${status}档` : "";
  };

  const clauses: string[] = [];
  if (typeof metrics.roe_pct === "number") {
    clauses.push(`最新 ROE ${fmtPct(metrics.roe_pct)}%${tail("roe_pct")}`);
  }
  if (typeof metrics.gross_margin_pct === "number") {
    clauses.push(`销售毛利率 ${fmtPct(metrics.gross_margin_pct)}%${tail("gross_margin_pct")}`);
  }
  if (typeof metrics.revenue_yoy_pct === "number") {
    clauses.push(`营业收入同比 ${fmtPct(metrics.revenue_yoy_pct)}%${tail("revenue_yoy_pct")}`);
  }
  if (typeof metrics.profit_yoy_pct === "number") {
    clauses.push(`净利润同比 ${fmtPct(metrics.profit_yoy_pct)}%${tail("profit_yoy_pct")}`);
  }
  if (clauses.length === 0) return null;

  const period = periodText(financials.period);
  const source = financials.source ? (SOURCE_NAME[financials.source] ?? financials.source) : null;
  const caliber =
    period && source
      ? `数据口径：${period}，来源${source}。`
      : period
        ? `数据口径：${period}。`
        : source
          ? `数据来源：${source}。`
          : null;

  // 分档汇总：后端已经数好了几项优秀/一般/较差，直接引用，别自己再算一遍。
  const summary = financials.evaluation?.summary;
  const tally =
    summary && summary.total > 0
      ? `${summary.total} 项指标中，${summary.green_count} 项处于优秀档、${summary.yellow_count} 项处于一般档、${summary.red_count} 项处于较差档。`
      : null;

  return (
    <section className="mb-4 neo-card p-5 neo-fade-up">
      <h2 className="mb-2 text-[13px] font-semibold text-neo-ink">基本面概览</h2>
      <p className="text-[13px] leading-relaxed text-neo-mid">
        {stockName}
        {clauses.join("；")}。{tally}
        {caliber}
      </p>
      {financials.evaluation?.disclaimer && (
        <p className="mt-2 text-[11px] leading-relaxed text-neo-dim">
          {financials.evaluation.disclaimer}
        </p>
      )}
    </section>
  );
}
