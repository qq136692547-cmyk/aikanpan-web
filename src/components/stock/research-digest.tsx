import type { StockEvents } from "@/lib/api";
import { hasBlockedTerm } from "@/lib/compliance-terms";

/**
 * 近期机构观点 —— 摘录公开研报的机构名与标题。
 *
 * 必须是服务端组件：研报原来只在 StockTabs 的「研报」tab 里，而 StockTabs 是
 * `"use client"` 且按当前 tab 条件渲染，首屏 HTML 里没有研报，爬虫拿不到。
 *
 * 合规红线（重要）：券商评级字段是「看多/看空」方向性表述，**绝对不能渲染**。
 * 这个组件只读机构名、标题、发布日期三个字段，评级字段在代码里连引用都没有。
 * 另外标题是外部内容，个别标题会自带评级用语，用 hasBlockedTerm 兜一道。
 */

const MAX_ITEMS = 5;

export function ResearchDigest({ events }: { events: StockEvents | null }) {
  if (!events) return null;

  const items = (events.reports ?? [])
    // 只有评级没有标题的条目直接跳过——没有可展示的信息。
    .filter((r) => typeof r.title === "string" && r.title.trim().length > 0)
    .filter((r) => !hasBlockedTerm(r.title))
    .slice(0, MAX_ITEMS);
  if (items.length === 0) return null;

  // 发布时间跨度：后端给了 publish_at，取已展示条目里的最早/最晚即可，不编时间窗。
  const dates = items
    .map((r) => r.publish_at || r.time)
    .filter((v): v is string => typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v))
    .sort();
  const orgs = new Set(items.map((r) => r.org_name || r.source).filter(Boolean));
  const span =
    dates.length === 0
      ? null
      : dates[0] === dates[dates.length - 1]
        ? `以上 ${items.length} 篇研报来自 ${orgs.size} 家机构，均发布于 ${dates[0]}。`
        : `以上 ${items.length} 篇研报来自 ${orgs.size} 家机构，发布于 ${dates[0]} 至 ${dates[dates.length - 1]}。`;

  return (
    <section className="mb-4 neo-card p-5 neo-fade-up">
      <h2 className="mb-3 text-[13px] font-semibold text-neo-ink">近期机构观点</h2>
      <ul className="space-y-2">
        {items.map((r, i) => {
          const org = r.org_name || r.source;
          const date = r.publish_at || r.time;
          return (
            <li key={r.id || `${i}-${r.title}`} className="text-[13px] leading-relaxed text-neo-mid">
              {org && <span className="font-medium text-neo-ink">{org}</span>}
              {date && <span className="text-neo-dim">（{date}）</span>}
              <span>：{r.title}</span>
            </li>
          );
        })}
      </ul>
      <p className="mt-3 text-[11px] leading-relaxed text-neo-dim">
        {span}
        以上为公开研报标题摘录，仅作信息参考，不构成投资建议。
      </p>
    </section>
  );
}
