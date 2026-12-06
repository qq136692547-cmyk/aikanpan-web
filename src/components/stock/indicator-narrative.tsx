import type { StockIndicators } from "@/lib/api";

/**
 * 技术指标区间解读 —— 把 MACD/KDJ/RSI/BOLL 的原始数值转成位置描述。
 *
 * 原来这一块只有「标签 + 数字」（MACD: 0.072 | K:50.8 D:55.8 J:40.6 | RSI: 54.32 …），
 * 搜索引擎读到的是数字罗列。这里只做**位置描述**，不预测方向、不评价好坏。
 *
 * 必须是服务端组件：这段文字是给爬虫读的，放进 client 组件就失去意义。
 */

/** 取数组末位有效数值；指标可能是标量也可能是序列。 */
function tail(value: number | number[] | null | undefined): number | null {
  if (value == null) return null;
  if (Array.isArray(value)) {
    for (let i = value.length - 1; i >= 0; i -= 1) {
      const v = value[i];
      if (typeof v === "number" && Number.isFinite(v)) return v;
    }
    return null;
  }
  return Number.isFinite(value) ? value : null;
}

function n2(value: number): string {
  return value.toFixed(2);
}

function n3(value: number): string {
  return value.toFixed(3);
}

export function IndicatorNarrative({
  indicators,
  price,
}: {
  indicators: StockIndicators | null;
  price: number | null;
}) {
  if (!indicators) return null;

  const sentences: string[] = [];

  // MACD：只描述 DIF / DEA 相对零轴与彼此的位置。
  const dif = tail(indicators.macd?.dif);
  const dea = tail(indicators.macd?.dea);
  const hist = tail(indicators.macd?.macd);
  if (dif !== null && dea !== null) {
    const above = dif > dea ? "高于" : "低于";
    const histText = hist !== null ? `，MACD 柱值 ${n3(hist)}` : "";
    if (dif < 0 && dea < 0 && dif > dea) {
      sentences.push(
        `MACD 的 DIF ${n3(dif)} 已上穿 DEA ${n3(dea)}，且两者仍在零轴下方，属零轴下方金叉形态${histText}`,
      );
    } else if (dif > 0) {
      sentences.push(`MACD 的 DIF ${n3(dif)} 位于零轴上方、${above} DEA ${n3(dea)}${histText}`);
    } else {
      sentences.push(`MACD 的 DIF ${n3(dif)} 与 DEA ${n3(dea)} 均在零轴下方，DIF ${above} DEA${histText}`);
    }
  }

  // RSI：按通行区间描述当前所处位置。
  const rsi = tail(indicators.rsi);
  if (rsi !== null) {
    const zone =
      rsi > 70
        ? "70 以上的强势区间"
        : rsi >= 50
          ? " 50–70 的中性偏强区间"
          : rsi >= 30
            ? " 30–50 的中性偏弱区间"
            : " 30 以下的弱势区间";
    sentences.push(`RSI(14) 报 ${n2(rsi)}，位于${zone}`);
  }

  // KDJ：J 值是否越界、K 与 D 的相对位置。
  const k = tail(indicators.kdj?.k);
  const d = tail(indicators.kdj?.d);
  const j = tail(indicators.kdj?.j);
  if (k !== null && d !== null && j !== null) {
    const extreme = j < 0 || j > 100 ? "，J 值已运行到常规区间之外" : "";
    const arrange = k > d ? "，K 值高于 D 值，呈多头排列" : "，K 值低于 D 值";
    sentences.push(`KDJ 的 K 值 ${n2(k)}、D 值 ${n2(d)}、J 值 ${n2(j)}${extreme}${arrange}`);
  }

  // BOLL：股价相对上/中/下轨的位置。
  const upper = tail(indicators.boll?.upper);
  const mid = tail(indicators.boll?.mid);
  const lower = tail(indicators.boll?.lower);
  if (price !== null && Number.isFinite(price) && upper !== null && mid !== null && lower !== null) {
    if (price >= upper) {
      sentences.push(`股价 ${n2(price)} 已运行在布林上轨 ${n2(upper)} 之上`);
    } else if (price > mid) {
      sentences.push(`股价 ${n2(price)} 位于布林中轨 ${n2(mid)} 上方、上轨 ${n2(upper)} 下方`);
    } else if (price > lower) {
      sentences.push(`股价 ${n2(price)} 位于布林中轨 ${n2(mid)} 下方、下轨 ${n2(lower)} 上方`);
    } else {
      sentences.push(`股价 ${n2(price)} 已跌破布林下轨 ${n2(lower)}`);
    }
    // 带宽：上下轨间距占中轨的比例。只报数值，不评价宽窄——评价需要阈值，这里没有。
    if (mid > 0) {
      const width = ((upper - lower) / mid) * 100;
      sentences.push(`布林上轨 ${n2(upper)}、下轨 ${n2(lower)}，带宽 ${width.toFixed(2)}%`);
    }
  }

  // 一个指标都没有就不输出——占位文案会变成所有页面共用的模板句。
  if (sentences.length === 0) return null;

  return (
    <section className="mb-4 neo-card p-5 neo-fade-up">
      <h2 className="mb-2 text-[13px] font-semibold text-neo-ink">技术面位置解读</h2>
      <p className="text-[13px] leading-relaxed text-neo-mid">{sentences.join("；")}。</p>
    </section>
  );
}
