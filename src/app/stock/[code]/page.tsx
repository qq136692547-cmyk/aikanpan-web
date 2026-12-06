import { BentoCard, BentoCell } from "@/components/stock/bento";
import { Activity, BarChart3, LineChart } from "lucide-react";
import { Navbar } from "@/components/layout/navbar";
import { Footer } from "@/components/layout/footer";
import { TradingViewChart } from "@/components/chart/tradingview-chart";
import { AIComment } from "@/components/ai/ai-comment";
import { AIHistoryPanel } from "@/components/ai/ai-history-panel";
import { StockThesisPanel } from "@/components/research/stock-thesis-panel";
import { StockTabs } from "@/components/stock/stock-tabs";
import { StockTitleBar } from "@/components/stock/stock-title-bar";
import { FundamentalsNarrative } from "@/components/stock/fundamentals-narrative";
import { ResearchDigest } from "@/components/stock/research-digest";
import { IndicatorNarrative } from "@/components/stock/indicator-narrative";
import { QuoteNarrative } from "@/components/stock/quote-narrative";
import { MarketDisclaimer } from "@/components/ui/market-disclaimer";
import { UsStockDetail, type UsStockDetailInitialData } from "@/components/us/us-stock-detail";
import { HkStockDetail, type HkStockDetailInitialData } from "@/components/hk/hk-stock-detail";
import { BreadcrumbSchema } from "@/components/seo/breadcrumb-schema";
import { api, type UsQuote } from "@/lib/api";
import { buildOpenGraph } from "@/lib/open-graph";
import { classifyQuoteFailure } from "@/lib/quote-failure";
import { formatPrice, formatVolume, formatAmount } from "@/lib/format";
import {
  canonicalCodeForBareNumber,
  canonicalStockCode,
  INDEXABLE_STOCKS,
  isHkStockCode,
  isIndexableStockCode,
  isUsStockCode,
  stockApiCode,
  stockDisplayCode,
  stockHref,
} from "@/lib/stock-seo";
import { usNameZh } from "@/lib/us-stock-names";
import type { Metadata } from "next";
import { notFound, permanentRedirect } from "next/navigation";

export const revalidate = 30;

/** 已在 INDEXABLE_STOCKS 里登记的名称，直接用来做面包屑，避免为了取名字再发一次行情请求 */
const STOCK_NAME_BY_CODE = new Map<string, string>(
  INDEXABLE_STOCKS.map((stock) => [stock.code, stock.name] as [string, string]),
);

/**
 * 「更多个股」互链：同市场环形取前后各 2 个（共 4 个，排除自己）。
 *
 * 为什么不按行业：个股页没有行业字段，行业匹配要额外接口，工作量和风险都大。
 * 环形取法让白名单内页面形成网状，任意页面 2-3 跳可达其他个股，足够形成抓取路径。
 * 为什么严格分市场：美股页混入 A 股/港股链接会误导用户、跨市场相关性也弱。
 */
function MoreStocks({ currentCode }: { currentCode: string }) {
  const isCn = /^(sh|sz|bj)\d{6}$/i.test(currentCode);
  const isHk = isHkStockCode(currentCode);
  const isUs = isUsStockCode(currentCode);
  const pool = INDEXABLE_STOCKS.filter((s) => {
    if (isCn) return /^(sh|sz|bj)\d{6}$/i.test(s.code);
    if (isHk) return isHkStockCode(s.code);
    if (isUs) return isUsStockCode(s.code);
    return false;
  });
  const idx = pool.findIndex((s) => s.code === currentCode);
  if (idx < 0 || pool.length <= 1) return null;
  const n = pool.length;
  const picks: Array<{ code: string; name: string }> = [];
  const seen = new Set<string>([currentCode]);
  for (const off of [-2, -1, 1, 2]) {
    const j = ((idx + off) % n + n) % n;
    const it = pool[j];
    if (!seen.has(it.code)) {
      seen.add(it.code);
      picks.push({ code: it.code, name: it.name });
    }
  }
  if (picks.length === 0) return null;
  return (
    <section className="mt-4">
      <h2 className="mb-2 text-[13px] font-semibold text-neo-ink">更多个股</h2>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {picks.map((item) => {
          const href = stockHref(item.code);
          if (!href) return null;
          return (
            <a
              key={item.code}
              href={href}
              className="neo-card-sm flex items-center justify-between gap-2 px-3 py-2 text-[12px] transition-opacity hover:opacity-80"
            >
              <span className="truncate text-neo-ink">{item.name}</span>
              <span className="shrink-0 text-neo-dim">{stockDisplayCode(item.code)}</span>
            </a>
          );
        })}
      </div>
    </section>
  );
}

export async function generateMetadata({ params }: { params: Promise<{ code: string }> }): Promise<Metadata> {
  const { code: rawCode } = await params;
  const routeCode = canonicalStockCode(rawCode);
  const indexable = isIndexableStockCode(routeCode);
  const isUs = isUsStockCode(routeCode);
  const isHk = isHkStockCode(routeCode);
  const isCn = !isUs && !isHk && /^(sh|sz|bj)\d{6}$/i.test(routeCode);
  let displayName = isUs ? usNameZh(null, routeCode) : routeCode;
  let metaQuote: { last?: number; change_pct?: number } | null = null;
  if (indexable && !isUs) {
    try {
      const quote = isHk ? await api.getHkQuote(routeCode) : await api.getStockQuote(stockApiCode(routeCode));
      displayName = quote.name || displayName;
      metaQuote = quote;
    } catch {}
  }
  const displayCode = stockDisplayCode(routeCode);
  let pageTitle = indexable
    ? `${displayName}（${displayCode}）股票行情与关键数据`
    : `个股 ${routeCode}`;
  let pageDescription = indexable
    ? `${displayName}（${displayCode}）页面，汇总实时行情、关键指标与财报数据。`
    : `${routeCode} 个股行情页面，汇总该代码的报价与关键数据。`;

  // A 股：把该股特有数据写进 title / description。
  // 原来 83 个页面共用同一套模板文案，而且主动声明数据来自第三方接口——等于告诉
  // 搜索引擎这是聚合页。这里改成带真实数值，每页天然不同。字段缺失就逐项跳过，
  // 全缺则退回上面那套中性文案（降级路径，不强凑）。
  // 全程 try/catch：generateMetadata 抛错会让整页 500，代价远大于退回模板文案。
  if (indexable && isCn) {
    try {
      const apiCode = stockApiCode(routeCode);
      const [fin, ev] = await Promise.all([
        api.getStockFinancials(apiCode).catch(() => null),
        api.getStockEvents(apiCode).catch(() => null),
      ]);
      const metrics = fin && fin.available !== false ? fin.metrics : undefined;

      const titleParts: string[] = [];
      if (typeof metrics?.roe_pct === "number") titleParts.push(`ROE ${metrics.roe_pct.toFixed(2)}%`);
      if (typeof metrics?.gross_margin_pct === "number") {
        titleParts.push(`毛利率 ${metrics.gross_margin_pct.toFixed(2)}%`);
      }
      if (titleParts.length > 0) {
        pageTitle = `${displayName}（${displayCode}）${titleParts.join("、")}`;
      }

      const descParts: string[] = [];
      const last = Number(metaQuote?.last);
      if (Number.isFinite(last) && last > 0) {
        const chg = Number(metaQuote?.change_pct);
        descParts.push(
          `最新价 ${last.toFixed(2)} 元${Number.isFinite(chg) ? `、日内涨跌幅 ${chg.toFixed(2)}%` : ""}`,
        );
      }
      const finParts: string[] = [];
      if (typeof metrics?.roe_pct === "number") finParts.push(`ROE ${metrics.roe_pct.toFixed(2)}%`);
      if (typeof metrics?.gross_margin_pct === "number") {
        finParts.push(`毛利率 ${metrics.gross_margin_pct.toFixed(2)}%`);
      }
      if (typeof metrics?.revenue_yoy_pct === "number") {
        finParts.push(`营收同比 ${metrics.revenue_yoy_pct.toFixed(2)}%`);
      }
      if (finParts.length > 0) descParts.push(finParts.join("，"));
      // 这里只数条数，不写「近 30 天」之类的时间窗——后端没给发布时间窗，别编。
      const reportCount = (ev?.reports ?? []).length;
      if (reportCount > 0) descParts.push(`近期有 ${reportCount} 篇机构研报关注`);
      if (descParts.length > 0) {
        pageDescription = `${displayName}（${displayCode}）${descParts.join("。")}。`;
      }
    } catch {}
  }

  return {
    title: pageTitle,
    description: indexable ? pageDescription : undefined,
    robots: { index: indexable, follow: true },
    alternates: { canonical: `/stock/${routeCode}/` },
    openGraph: buildOpenGraph({
      title: `${pageTitle} · 爱看盘`,
      description: pageDescription,
      url: `/stock/${routeCode}/`,
    }),
  };
}


function latestValue(value: number | number[] | null | undefined): number {
  if (value == null) return 0;
  if (Array.isArray(value)) {
    const vals = value.filter((v) => typeof v === "number" && Number.isFinite(v));
    return vals.length ? vals[vals.length - 1] : 0;
  }
  return Number.isFinite(value) ? value : 0;
}

/**
 * 美股行情里是否真有数据。
 *
 * 后端对不存在的代码不会返回 404，而是返回 HTTP 200 + 全 0 的占位行情
 * （name 与 code 相同，last/prev_close 都是 0）。所以「请求成功」不能当作
 * 「代码存在」的判据，只能看有没有真实价位。
 */
function hasUsQuoteData(quote: UsQuote | null | undefined): boolean {
  if (!quote) return false;
  const last = Number(quote.last);
  const prevClose = Number(quote.prev_close);
  return (Number.isFinite(last) && last > 0) || (Number.isFinite(prevClose) && prevClose > 0);
}

/** 行情首次请求超时。后端读缓存约 70ms，实时拉一次行情约 2s，8s 留足余量。 */
const QUOTE_TIMEOUT_MS = 8000;
/** 行情重试超时。只给一次重试，且时限更短——第一次已经耗掉 8s 了，再长时间挂起没意义。 */
const QUOTE_RETRY_TIMEOUT_MS = 4000;

/**
 * 把任意异常压成一行可读原因，只用于日志，不参与任何判定。
 *
 * 不写成 `err instanceof Error` 是有原因的：`AbortSignal.timeout()` 抛出的是 DOMException，
 * 它在浏览器和 Node 里都不是 Error 的子类，用 instanceof 会把它降级成 "unknown"。
 */
function describeError(err: unknown): string {
  if (err !== null && typeof err === "object") {
    const e = err as { name?: string; message?: string; status?: number };
    const head = [e.name || "Error", e.status].filter((v) => v !== undefined).join("/");
    return e.message ? `${head}: ${e.message}` : head;
  }
  return String(err);
}


export default async function StockPage({ params }: { params: Promise<{ code: string }> }) {
  const { code: rawCode } = await params;

  // P1（2026-10-29）：`/stock/600519/` 这类 6 位纯数字写法 → 308 到白名单里的规范 URL。
  //
  // 起因：canonicalStockCode 判断不出 sh/sz/bj 前缀（600519 既不匹配带前缀格式，
  // 也不匹配 1–5 位的港股格式），于是这种写法落到白名单之外 → 页面被标 noindex。
  // 结果同一只股票有 `/stock/600519/`（noindex）与 `/stock/sh600519/`（index）两个
  // 都能访问的 URL，评价权重被分散，而**自然写法永远不可收录**。
  // 用 308（永久）而非 307，才能让搜索引擎把已有索引迁到规范 URL。
  // 详细推导见 src/lib/stock-seo.ts 的 canonicalCodeForBareNumber。
  const canonicalBare = canonicalCodeForBareNumber(rawCode);
  if (canonicalBare) permanentRedirect(`/stock/${canonicalBare}/`);

  const routeCode = canonicalStockCode(rawCode);
  const isCnStockCode = /^(sh|sz|bj)?\d{6}$/.test(routeCode.toLowerCase());
  if (!isCnStockCode && !isHkStockCode(routeCode) && !isUsStockCode(routeCode)) {
    notFound();
  }
  const code = stockApiCode(routeCode);
  const breadcrumbName =
    STOCK_NAME_BY_CODE.get(routeCode) ??
    (isUsStockCode(routeCode) ? usNameZh(null, routeCode) : stockDisplayCode(routeCode));
  const breadcrumb = (
    <BreadcrumbSchema
      items={[
        { name: "首页", path: "/" },
        { name: "热门股票行情", path: "/stocks/" },
        { name: breadcrumbName, path: `/stock/${routeCode}/` },
      ]}
    />
  );
  if (isHkStockCode(routeCode)) {
    let initialData: HkStockDetailInitialData | undefined;
    if (isIndexableStockCode(routeCode)) {
      const settled = await Promise.allSettled([
        api.getHkQuote(routeCode),
        api.getHkHistory(routeCode, 120),
        api.getHkFinancials(routeCode),
        api.getHkNews(routeCode, 8),
        api.getHkIndicators(routeCode, 120),
      ]);
      initialData = {
        quote: settled[0].status === "fulfilled" ? settled[0].value : null,
        history: settled[1].status === "fulfilled" ? settled[1].value : null,
        financials: settled[2].status === "fulfilled" ? settled[2].value : null,
        news: settled[3].status === "fulfilled" ? settled[3].value.news : [],
        indicators: settled[4].status === "fulfilled" ? settled[4].value : null,
      };
    }
    return (
      <div className="neo-page">
        {breadcrumb}
        <Navbar />
        <main id="main-content" tabIndex={-1} className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-4 sm:px-6 sm:py-5">
          <MarketDisclaimer />
          <HkStockDetail symbol={routeCode} initialData={initialData} />
          <MoreStocks currentCode={routeCode} />
        </main>
        <Footer dataSource="第三方港股行情源" />
      </div>
    );
  }
  if (isUsStockCode(routeCode)) {
    let initialData: UsStockDetailInitialData | undefined;
    if (isIndexableStockCode(routeCode)) {
      const settled = await Promise.allSettled([
        api.getUsQuote(routeCode),
        api.getUsHistory(routeCode, 120),
        api.getUsFinancials(routeCode),
        api.getUsEarnings(routeCode),
        api.getUsFilings(routeCode, 12),
        api.getUsNews(routeCode, 8),
      ]);
      // 这里不按行情做存在性判断：能走到这一步说明代码在 INDEXABLE_STOCKS 白名单里，
      // 代码本身一定存在；行情缺失只会是数据源问题（行情源限流会返回全 0），
      // 误判成 404 的代价比渲染一个降级页大得多。
      initialData = {
        quote: settled[0].status === "fulfilled" ? settled[0].value : null,
        history: settled[1].status === "fulfilled" ? settled[1].value : null,
        financials: settled[2].status === "fulfilled" ? settled[2].value : null,
        earnings: settled[3].status === "fulfilled" ? settled[3].value : null,
        news: settled[5].status === "fulfilled" ? settled[5].value.news : [],
        filings: settled[4].status === "fulfilled" ? settled[4].value : null,
      };
    } else {
      // 未登记的美股代码（如 /stock/zzzzzz/）：用一次行情请求确认代码是否存在。
      // 该请求走 Next 数据缓存（revalidate 30），不会每次访问都打后端。
      let probe: UsQuote | null = null;
      try {
        probe = await api.getUsQuote(routeCode);
      } catch (e) {
        // N6：行情源限流(429)/5xx 是瞬时故障，不代表这个代码不存在。原来 `catch { probe = null }`
        // 会把它们一起变成 404 —— 一个有效美股代码被缓存成「不存在」比返回一次 500 严重得多。
        if (classifyQuoteFailure(e) === "transient") throw e;
        notFound();
      }
      if (!hasUsQuoteData(probe)) notFound();
    }
    return (
      <div className="neo-page">
        {breadcrumb}
        <Navbar />
        <main id="main-content" tabIndex={-1} className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-4 sm:px-6 sm:py-5">
          <MarketDisclaimer />
          <UsStockDetail symbol={routeCode} initialData={initialData} />
          <MoreStocks currentCode={routeCode} />
        </main>
        <Footer dataSource="第三方美股行情源 / 公开披露数据" />
      </div>
    );
  }
  // N6：行情单独取，不并进下面的 allSettled。只有它需要区分「代码不存在」与「后端瞬时故障」，
  // 也需要独立超时 + 重试。
  let quote: Awaited<ReturnType<typeof api.getStockQuote>> | null = null;
  let quoteError: unknown = null;
  let quoteAttempts = 0;
  for (const timeoutMs of [QUOTE_TIMEOUT_MS, QUOTE_RETRY_TIMEOUT_MS]) {
    quoteAttempts += 1;
    try {
      quote = await api.getStockQuote(code, { signal: AbortSignal.timeout(timeoutMs) });
      break;
    } catch (e) {
      quoteError = e;
      // 后端已经明确说「没有行情」，重试也不会变成有，直接跳出省一次 4s。
      if (classifyQuoteFailure(e) === "not-found") break;
    }
  }
  // 首次失败但重试成功：页面正常，但这说明后端正在抖，必须留下信号，
  // 否则「页面好着」和「后端在坏」在日志里长得一模一样。
  if (quote && quoteAttempts > 1) {
    console.warn(
      `[stock/${code}] 行情首次请求失败，第 ${quoteAttempts} 次重试后成功 — ${describeError(quoteError)}`
    );
  }

  // 其余 4 个请求是「有则更好」的补充数据，任何一个失败都不该影响页面主体，保持 allSettled。
  const settled = await Promise.allSettled([
    api.getStockMoneyflow(code),
    api.getStockIndicators(code),
    api.getStockEvents(code),
    api.getStockFinancials(code),
  ]);
  const moneyflow = settled[0].status === "fulfilled" ? settled[0].value : null;
  const indicators = settled[1].status === "fulfilled" ? settled[1].value : null;
  const events = settled[2].status === "fulfilled" ? settled[2].value : null;
  const financials = settled[3].status === "fulfilled" ? settled[3].value : null;

  // N6：失败原因必须留痕。原来这里是一个包着 allSettled 的 try/catch —— allSettled 永不 reject，
  // 那段 catch 是死代码，所以取数失败从来没有任何日志，线上只能看到「页面空白」。
  const failureLines: string[] = [];
  if (!quote) failureLines.push(`quote: ${describeError(quoteError)}`);
  const optionalResults: Array<[string, PromiseSettledResult<unknown>]> = [
    ["moneyflow", settled[0]],
    ["indicators", settled[1]],
    ["events", settled[2]],
    ["financials", settled[3]],
  ];
  for (const [name, result] of optionalResults) {
    if (result.status === "rejected") failureLines.push(`${name}: ${describeError(result.reason)}`);
  }
  if (failureLines.length > 0) {
    console.warn(`[stock/${code}] 取数失败 ${failureLines.length}/5 — ${failureLines.join("; ")}`);
  }

  // 只有后端明确说「这个代码没有行情」才 404（503 "quote data unavailable" / 404）。
  // 瞬时故障则抛出去让 Next 返回 500：ISR 不缓存 500，下一次请求还能自愈；
  // 而缓存一个假 404 要等 revalidate 过后才恢复，期间爬虫会把它当成「页面不存在」。
  if (!quote) {
    if (classifyQuoteFailure(quoteError) === "not-found") notFound();
    throw quoteError instanceof Error
      ? quoteError
      : new Error(`行情取数失败：${describeError(quoteError)}`);
  }

  return (
    <div className="neo-page">
      {breadcrumb}
      <Navbar />
      <main id="main-content" tabIndex={-1} className="mx-auto w-full max-w-[1440px] flex-1 px-6 py-6">
        <MarketDisclaimer />
        <StockTitleBar code={code} initial={quote} />

        {/* 统计数据网格 (1:1 镜像 Figma Bento Grid 核心盘口 + 主力资金) */}
        {quote && (
          <div className="mb-4 grid grid-cols-1 gap-4 lg:grid-cols-2 neo-fade-up">
            {/* 左便当盒：日内核心盘口 3x2 矩阵 */}
            <BentoCard
              title="核心交易盘口"
              icon={<Activity className="h-4 w-4 text-purple-400" />}
              subtitle="实时撮合与量能规模"
            >
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
                <BentoCell label="今开" value={formatPrice(quote.open)} />
                <BentoCell label="最高" value={formatPrice(quote.high)} trend="up" />
                <BentoCell label="最低" value={formatPrice(quote.low)} trend="down" />
                <BentoCell label="昨收" value={formatPrice(quote.prev_close)} />
                <BentoCell label="成交量" value={formatVolume(quote.volume)} />
                <BentoCell label="成交额" value={formatAmount(quote.amount || quote.volume * quote.last)} trend="purple" />
              </div>
            </BentoCard>

            {/* 右便当盒：主力资金多空博弈 */}
            {moneyflow ? (
              <BentoCard
                title="主力资金博弈"
                icon={<BarChart3 className="h-4 w-4 text-amber-400" />}
                subtitle="机构与超大单博弈动能"
              >
                <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-2">
                  <BentoCell
                    label="主力净流入"
                    value={formatAmount(Number(moneyflow.main_net_inflow || 0))}
                    trend={Number(moneyflow.main_net_inflow || 0) >= 0 ? "up" : "down"}
                    sub={`占成交额 ${Number(moneyflow.main_net_inflow_pct || 0).toFixed(2)}%`}
                  />
                  <BentoCell
                    label="净流入占比"
                    value={`${Number(moneyflow.main_net_inflow_pct || 0) >= 0 ? "+" : ""}${Number(moneyflow.main_net_inflow_pct || 0).toFixed(2)}%`}
                    trend={Number(moneyflow.main_net_inflow_pct || 0) >= 0 ? "up" : "down"}
                    sub="多空净流向强度"
                  />
                  <BentoCell
                    label="超大单比例"
                    value={`${Number(moneyflow.super_large_ratio || 0).toFixed(2)}%`}
                    trend="purple"
                    sub="主力机构挂单"
                  />
                  <BentoCell
                    label="大单比例"
                    value={`${Number(moneyflow.large_ratio || 0).toFixed(2)}%`}
                    trend="amber"
                    sub="大资金跟进活跃度"
                  />
                </div>
              </BentoCard>
            ) : (
              <BentoCard title="资金流向" icon={<BarChart3 className="h-4 w-4 text-amber-400" />}>
                <div className="flex h-32 items-center justify-center text-xs text-neutral-500 font-mono">
                  资金流向数据撮合中
                </div>
              </BentoCard>
            )}
          </div>
        )}

        {/* 服务端常驻段落：盘口 + 基本面 + 机构观点。
            原来这些数据只存在于 StockTabs 的 tab 里，而 StockTabs 是 client 组件且按当前
            tab 条件渲染，首屏 HTML 拿不到——爬虫看不到的内容等于不存在。 */}
        <QuoteNarrative quote={quote} />
        <FundamentalsNarrative financials={financials} stockName={quote.name || breadcrumbName} />
        <ResearchDigest events={events} />

        <StockTabs events={events} financials={financials} />

        {/* 技术指标四联盒 (1:1 镜像 Figma Bento Grid) */}
        {indicators && (
          <div className="mb-4 neo-fade-up">
            <BentoCard
              title="量化技术指标解读"
              icon={<LineChart className="h-4 w-4 text-cyan-400" />}
              subtitle="MACD · KDJ · RSI · BOLL 多周期模型"
            >
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {indicators.macd && (
                  <BentoCell
                    label="MACD (12, 26, 9)"
                    value={latestValue(indicators.macd.macd).toFixed(3)}
                    trend={latestValue(indicators.macd.macd) >= 0 ? "up" : "down"}
                    sub={`DIF: ${latestValue(indicators.macd.dif).toFixed(3)} | DEA: ${latestValue(indicators.macd.dea).toFixed(3)}`}
                  />
                )}
                {indicators.kdj && (
                  <BentoCell
                    label="KDJ (9, 3, 3)"
                    value={`K:${latestValue(indicators.kdj.k).toFixed(1)} D:${latestValue(indicators.kdj.d).toFixed(1)}`}
                    trend="amber"
                    sub={`J值: ${latestValue(indicators.kdj.j).toFixed(1)}`}
                  />
                )}
                {indicators.rsi && (
                  <BentoCell
                    label="RSI (14)"
                    value={latestValue(indicators.rsi).toFixed(2)}
                    trend={latestValue(indicators.rsi) > 70 ? "up" : latestValue(indicators.rsi) < 30 ? "down" : "neutral"}
                    sub="相对强弱动能"
                  />
                )}
                {indicators.boll && (
                  <BentoCell
                    label="BOLL (20, 2)"
                    value={latestValue(indicators.boll.mid).toFixed(2)}
                    sub={`上:${latestValue(indicators.boll.upper).toFixed(2)} 下:${latestValue(indicators.boll.lower).toFixed(2)}`}
                  />
                )}
              </div>
            </BentoCard>
          </div>
        )}

        {/* 技术指标区间解读（服务端常驻）：上面 BentoCard 是数字罗列，这里补一句位置描述。
            不预测方向，只说明每个指标当前落在什么区间、彼此相对位置。 */}
        <IndicatorNarrative indicators={indicators} price={Number(quote.last)} />

        {/* TradingView 图表 — 凹陷容器 */}
        <div className="mb-4 neo-fade-up" style={{ animationDelay: "60ms" }}>
          <TradingViewChart code={code} />
        </div>

        {/* AI 诊断 */}
        <div className="neo-fade-up" style={{ animationDelay: "120ms" }}>
          <AIComment code={code} />
        </div>

        <div className="neo-fade-up mt-4" style={{ animationDelay: "160ms" }}>
          <AIHistoryPanel code={code} kind="stock_comment" />
        </div>

        <StockThesisPanel code={code} />
        <MoreStocks currentCode={routeCode} />
      </main>
      <Footer />
    </div>
  );
}
