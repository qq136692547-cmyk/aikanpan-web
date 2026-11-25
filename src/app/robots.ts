import type { MetadataRoute } from "next";

/**
 * ⚠️ 注意：当前线上**实际生效的是 `public/robots.txt`**
 *（Next 里 public 下的静态文件优先于本路由），本文件是后备。
 * **两份内容必须保持同步** —— 否则将来删掉 public 那份时行为会变。
 *
 * 2026-10-29（P0）：新增 Disallow `/api/` 与 `/admin/`。
 * 理由见 `public/robots.txt` 顶部注释（实测爬虫 48.7% 的请求浪费在接口上）。
 */
const DISALLOW = ["/api/", "/admin/"];

/**
 * 2026-11-25（实验 E1）：**临时放开 `/_next/static/`**，与 `public/robots.txt` 同步。
 *
 * 背景：站长平台后台上游数据显示 10-26~11-24 共 30 天里百度只抓 2 次，
 * 11-12 之后 13 天全 0；抓取异常全空、站点无惩罚。判断为"几乎不来抓"。
 * 反证：加 Disallow 之前的 17 天里也只有 2 次，基线本就接近 0，此为弱假设。
 * 实验：放开 3–5 天看 flowstat 是否回升。回滚时恢复 `Disallow: /_next/static/`。
 */
const ALLOW = ["/", "/_next/static/"];

/** 明确欢迎的 AI 爬虫 —— 与 public/robots.txt 保持同一份清单（20 个）。 */
const AI_CRAWLERS = [
  "GPTBot",
  "OAI-SearchBot",
  "ChatGPT-User",
  "ClaudeBot",
  "anthropic-ai",
  "Claude-SearchBot",
  "PerplexityBot",
  "Perplexity-User",
  "Google-Extended",
  "CCBot",
  "cohere-ai",
  "DuckAssistBot",
  "AI2Bot",
  "xAI-Bot",
  "YouBot",
  "Bytespider",
  "meta-externalagent",
  "Amazonbot",
  "Applebot-Extended",
  "PetalBot",
];

export default function robots(): MetadataRoute.Robots {
  return {
    rules: [
      { userAgent: "*", allow: ALLOW, disallow: DISALLOW },
      { userAgent: AI_CRAWLERS, allow: ALLOW, disallow: DISALLOW },
    ],
    sitemap: "https://aikanpan.top/sitemap.xml",
  };
}
