import type { Metadata } from "next";
import Link from "next/link";
import {
  MarketPageFrame,
  MarketPageHeader,
  MarketPageSection,
} from "@/components/market/market-page-shell";
import { BreadcrumbSchema } from "@/components/seo/breadcrumb-schema";
import { buildOpenGraph } from "@/lib/open-graph";
import { INSIGHTS } from "@/lib/insights-data";

export const revalidate = 3600;

const TITLE = "数据解读 · 爱看盘";
const DESCRIPTION =
  "用可复核的行情数据回答一个具体问题：数字放在一段时间里到底是什么位置。爱看盘原创数据解读文章列表。";

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  alternates: { canonical: "/insights/" },
  openGraph: buildOpenGraph({ title: TITLE, description: DESCRIPTION, url: "/insights/" }),
};

function formatDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(d);
}

export default function InsightsIndexPage() {
  // INSIGHTS 是 `as const` 元组，TS 会把 length 推成字面量 1，`=== 0` 会触发 TS2367。
  // 显式放宽为 number，保留「将来清空数组也能返回 200 空态」的分支。
  const articleCount: number = INSIGHTS.length;
  return (
    <MarketPageFrame
      market="cn"
      scripts={
        <BreadcrumbSchema
          items={[
            { name: "首页", path: "/" },
            { name: "数据解读", path: "/insights/" },
          ]}
        />
      }
    >
      <MarketPageHeader
        market="cn"
        title="数据解读"
        subtitle="把孤立的数字放回分布里看"
        image="/images/ai-art/market-overview-decoration-v3.webp"
      />

      <MarketPageSection
        title="全部文章"
        action={<span className="text-[11px] text-neo-dim">{articleCount} 篇</span>}
        className="mt-4"
      >
        {articleCount === 0 ? (
          <div className="neo-card-sm p-4 text-[12px] text-neo-mid">
            还没有发布数据解读文章。
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {INSIGHTS.map((insight) => (
              <Link
                key={insight.slug}
                href={`/insights/${insight.slug}/`}
                className="neo-card-sm p-3 transition-all hover:-translate-y-0.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="neo-chip px-2 py-0.5 text-[10px] text-neo-mid">
                    {insight.category}
                  </span>
                  <time dateTime={insight.datePublished} className="text-[10px] text-neo-dim">
                    {formatDate(insight.datePublished)}
                  </time>
                </div>
                <h3 className="mt-2 text-[14px] font-semibold leading-snug text-neo-ink">
                  {insight.title}
                </h3>
                <p className="mt-1 line-clamp-2 text-[12px] leading-relaxed text-neo-mid">
                  {insight.description}
                </p>
              </Link>
            ))}
          </div>
        )}
      </MarketPageSection>

      <div className="mt-4 text-[11px] text-neo-mid">
        <Link href="/review/" className="text-neo-primary underline underline-offset-2">
          返回每日复盘 →
        </Link>
      </div>
    </MarketPageFrame>
  );
}
