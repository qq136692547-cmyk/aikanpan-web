import type { StockQuote } from "@/lib/api";
import { formatVolume, formatAmount } from "@/lib/format";

/**
 * 盘口与量能 —— 把今开/最高/最低/昨收/成交量这些数字转成位置描述。
 *
 * 原来这些数字只以 Bento 卡片形式平铺。这里不新增数据源、不编造任何数字，
 * 只用已有字段算出振幅、开盘相对昨收的位置、最新价在日内区间里的位置。
 * 每只股票数值不同，生成的文字天然不同。
 *
 * 只做位置描述，不预测方向、不评价好坏。
 */
export function QuoteNarrative({ quote }: { quote: StockQuote | null }) {
  if (!quote) return null;

  const { open, high, low, prev_close: prev, last, volume, amount, change, change_pct } = quote;
  const sentences: string[] = [];

  // 涨跌额与涨跌幅：后端已给，直接引用，不自己用 last-prev 算（两者口径可能不同）。
  if (Number.isFinite(change) && Number.isFinite(change_pct) && Number.isFinite(prev) && prev > 0) {
    const dir = change > 0 ? "上涨" : change < 0 ? "下跌" : "持平";
    sentences.push(
      `最新价 ${last.toFixed(2)} 元，较昨收 ${prev.toFixed(2)} 元${dir} ${Math.abs(change).toFixed(2)} 元，涨跌幅 ${change_pct.toFixed(2)}%`,
    );
  }

  // 开盘相对昨收：只有两个价位都有效才描述。
  if (Number.isFinite(open) && Number.isFinite(prev) && open > 0 && prev > 0) {
    const gap = ((open - prev) / prev) * 100;
    if (Math.abs(gap) < 0.01) {
      sentences.push(`今开 ${open.toFixed(2)} 元，与昨收 ${prev.toFixed(2)} 元持平`);
    } else {
      sentences.push(
        `今开 ${open.toFixed(2)} 元，较昨收 ${prev.toFixed(2)} 元${gap > 0 ? "高开" : "低开"} ${Math.abs(gap).toFixed(2)}%`,
      );
    }
  }

  // 日内振幅与最新价在区间中的位置。
  if (
    Number.isFinite(high) &&
    Number.isFinite(low) &&
    Number.isFinite(prev) &&
    high > 0 &&
    low > 0 &&
    prev > 0
  ) {
    const amp = ((high - low) / prev) * 100;
    let posText = "";
    if (Number.isFinite(last) && high > low) {
      const pos = ((last - low) / (high - low)) * 100;
      const where =
        pos >= 80
          ? "接近日内最高价"
          : pos >= 50
            ? "位于日内区间中上半部"
            : pos >= 20
              ? "位于日内区间中下半部"
              : "接近日内最低价";
      posText = `，最新价 ${last.toFixed(2)} 元处在区间 ${pos.toFixed(1)}% 的位置，${where}`;
    }
    sentences.push(
      `日内最高 ${high.toFixed(2)} 元、最低 ${low.toFixed(2)} 元，振幅 ${amp.toFixed(2)}%${posText}`,
    );
    sentences.push(
      `最高价较昨收高 ${(((high - prev) / prev) * 100).toFixed(2)}%，最低价较昨收低 ${Math.abs(((low - prev) / prev) * 100).toFixed(2)}%`,
    );
  }

  // 量能：成交额后端经常返回 0，为 0 就不输出，不拿「量×价」去顶——那是估算不是数据。
  // formatVolume 只给数字不带单位，量纲是「股」，单位在这里补。
  const volParts: string[] = [];
  if (Number.isFinite(volume) && volume > 0) volParts.push(`成交量 ${formatVolume(volume)} 股`);
  if (Number.isFinite(amount) && amount > 0) volParts.push(`成交额 ${formatAmount(amount)} 元`);
  if (volParts.length > 0) sentences.push(volParts.join("，"));

  if (sentences.length === 0) return null;

  return (
    <section className="mb-4 neo-card p-5 neo-fade-up">
      <h2 className="mb-2 text-[13px] font-semibold text-neo-ink">盘口与量能</h2>
      <p className="text-[13px] leading-relaxed text-neo-mid">{sentences.join("；")}。</p>
    </section>
  );
}
