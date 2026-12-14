import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  MarketPageFrame,
  MarketPageHeader,
  MarketPageSection,
} from "@/components/market/market-page-shell";
import {
  GeoArticleSchema,
  GeoByline,
  GeoFaqSection,
  GeoReferences,
} from "@/components/seo/geo-content";
import { BreadcrumbSchema } from "@/components/seo/breadcrumb-schema";
import { buildOpenGraph } from "@/lib/open-graph";
import { INSIGHTS } from "@/lib/insights-data";

export const revalidate = 3600;
export const dynamicParams = false;

export function generateStaticParams() {
  return INSIGHTS.map((insight) => ({ slug: insight.slug }));
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ slug: string }>;
}): Promise<Metadata> {
  const { slug } = await params;
  const insight = INSIGHTS.find((item) => item.slug === slug);
  if (!insight) {
    return { title: "文章不存在", robots: { index: false, follow: false } };
  }

  return {
    title: insight.title,
    description: insight.description,
    keywords: [...insight.keywords],
    alternates: { canonical: `/insights/${slug}/` },
    openGraph: buildOpenGraph({
      title: `${insight.title} · 爱看盘`,
      description: insight.description,
      url: `/insights/${slug}/`,
    }),
  };
}

export default async function InsightDetailPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  const insight = INSIGHTS.find((item) => item.slug === slug);
  if (!insight) notFound();

  const otherInsights = INSIGHTS.filter((item) => item.slug !== insight.slug);
  const url = `https://aikanpan.top/insights/${slug}/`;

  return (
    <MarketPageFrame
      market="cn"
      scripts={
        <>
          <GeoArticleSchema
            headline={insight.title}
            description={insight.description}
            url={url}
            datePublished={insight.datePublished}
            // dateModified 写死为 datePublished 同值：禁止 new Date()。
            // 单页被同一爬虫抓 64 次的坑，就是由「每次渲染都变」的时间戳引起的。
            dateModified={insight.datePublished}
          />
          <BreadcrumbSchema
            items={[
              { name: "首页", path: "/" },
              { name: "数据解读", path: "/insights/" },
              { name: insight.title, path: `/insights/${slug}/` },
            ]}
          />
        </>
      }
    >
      <MarketPageHeader
        market="cn"
        title={insight.title}
        subtitle={`${insight.category} · ${insight.description.slice(0, 48)}…`}
        image="/images/ai-art/market-overview-decoration-v3.webp"
      />
      <GeoByline updatedAt={insight.datePublished} />

      <MarketPageSection title="正文" className="mt-4">
        <article className="neo-card p-4 text-[13px] leading-7 text-neo-ink [&_h2]:mt-5 [&_h2]:text-[15px] [&_h2]:font-semibold [&_h3]:mt-4 [&_h3]:text-[14px] [&_h3]:font-semibold [&_a]:text-neo-primary [&_a]:underline [&_a]:underline-offset-2 [&_li]:ml-5 [&_li]:list-disc [&_table]:my-3 [&_table]:w-full [&_table]:border-collapse [&_td]:border [&_td]:border-[var(--neo-edge)] [&_td]:px-2 [&_td]:py-1 [&_th]:border [&_th]:border-[var(--neo-edge)] [&_th]:px-2 [&_th]:py-1 [&_th]:text-left">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{insight.body}</ReactMarkdown>
        </article>
      </MarketPageSection>

      {insight.faq && insight.faq.length > 0 && (
        <GeoFaqSection items={[...insight.faq]} />
      )}

      {insight.references && insight.references.length > 0 && (
        <GeoReferences items={[...insight.references]} />
      )}

      {otherInsights.length > 0 && (
        <MarketPageSection title="更多数据解读" className="mt-4">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {otherInsights.map((item) => (
              <Link
                key={item.slug}
                href={`/insights/${item.slug}/`}
                className="neo-card-sm p-3 transition-all hover:-translate-y-0.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="neo-chip px-2 py-0.5 text-[10px] text-neo-mid">
                    {item.category}
                  </span>
                  <time dateTime={item.datePublished} className="text-[10px] text-neo-dim">
                    {item.datePublished.slice(0, 10)}
                  </time>
                </div>
                <h3 className="mt-1.5 text-[13px] font-semibold leading-snug text-neo-ink">
                  {item.title}
                </h3>
                <p className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-neo-mid">
                  {item.description}
                </p>
              </Link>
            ))}
          </div>
        </MarketPageSection>
      )}

      <div className="mt-4 text-[11px] text-neo-mid">
        <Link href="/insights/" className="text-neo-primary underline underline-offset-2">
          返回数据解读列表 →
        </Link>
      </div>
    </MarketPageFrame>
  );
}
