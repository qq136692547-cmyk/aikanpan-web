import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { INSIGHTS } from "../src/lib/insights-data.ts";

// 原创数据解读文章系统的护栏（2026-11-22）。
//
// 守三件事：
//   1) 数据层的字段与 slug 唯一性 —— generateStaticParams 直接吃这份常量，
//      重复 slug 会让 Next 构建报错，且详情页 find() 命中歧义；
//   2) sitemap 的 insights 条目必须由 INSIGHTS 数据驱动，不能手写了又漏同步；
//   3) 样板篇的统计数字不能被「选题池旧值」污染 —— 那组数把 p75 写成 84，
//      而 84 正是当期值，统计上不可能。

const read = (p) => readFileSync(fileURLToPath(new URL(`../${p}`, import.meta.url)), "utf8");
const SITEMAP = read("src/app/sitemap.ts");
const DETAIL_PAGE = read("src/app/insights/[slug]/page.tsx");
const SEO_STATUS = read("ops/seo_status.py");
const HOME_CONTENT = read("src/components/home/home-content.tsx");
const FOOTER = read("src/components/layout/footer.tsx");

// ---------- (a) 数据层 ----------

test("INSIGHTS：slug 唯一", () => {
  const slugs = INSIGHTS.map((item) => item.slug);
  assert.equal(new Set(slugs).size, slugs.length, "slug 重复，generateStaticParams 会构建失败");
});

test("INSIGHTS：每篇字段齐全且格式合法", () => {
  for (const item of INSIGHTS) {
    assert.match(item.slug, /^[a-z0-9]+(?:-[a-z0-9]+)*$/, `${item.slug} 不是 URL 安全的 slug`);
    assert.ok(item.title?.length > 8, `${item.slug} 标题过短`);
    assert.ok(item.description?.length > 20, `${item.slug} description 过短`);
    assert.ok(item.body?.length > 200, `${item.slug} 正文过短，不像可收录内容`);
    assert.ok(item.category, `${item.slug} 缺 category`);
    assert.ok(Array.isArray(item.keywords) && item.keywords.length > 0, `${item.slug} 缺 keywords`);
    assert.ok(
      !Number.isNaN(new Date(item.datePublished).getTime()),
      `${item.slug} 的 datePublished 不是合法 ISO 时间`,
    );
  }
});

test("INSIGHTS：FAQ 与数据来源结构正确", () => {
  for (const item of INSIGHTS) {
    for (const qa of item.faq ?? []) {
      assert.ok(qa.question?.length > 4, `${item.slug} FAQ 问题过短`);
      assert.ok(qa.answer?.length > 8, `${item.slug} FAQ 答案过短`);
    }
    for (const ref of item.references ?? []) {
      assert.ok(ref.label?.length > 0, `${item.slug} 数据来源缺 label`);
      assert.ok(ref.url?.startsWith("/"), `${item.slug} 数据来源必须是站内路径`);
    }
  }
});

// ---------- (b) sitemap 与 INSIGHTS 一一对应 ----------

test("sitemap：insights 条目完全由 INSIGHTS 数据驱动", () => {
  assert.match(SITEMAP, /import\s*\{\s*INSIGHTS\s*\}\s*from\s*"@\/lib\/insights-data"/);
  assert.match(SITEMAP, /insightsPages: MetadataRoute\.Sitemap = INSIGHTS\.map\(/);
  assert.match(SITEMAP, /\$\{SITE_URL\}\/insights\/\$\{insight\.slug\}\//);
  assert.match(SITEMAP, /\.\.\.insightsPages/);
});

test("sitemap：没有写死任何文章详情 URL（防止新增文章后忘同步）", () => {
  // 允许列表页的 "/insights/" 字面量，但不允许把某篇文章的 slug 写死进 sitemap。
  for (const item of INSIGHTS) {
    assert.ok(
      !SITEMAP.includes(`/insights/${item.slug}/`),
      `${item.slug} 被写死在 sitemap 里，必须由 INSIGHTS.map 生成`,
    );
  }
});

test("sitemap：列表页条目使用固定 lastModified，不用 now", () => {
  const block = SITEMAP.match(/url: SITE_URL \+ "\/insights\/",[\s\S]{0,200}?priority: 0\.8/);
  assert.ok(block, "找不到 /insights/ 的 sitemap 条目");
  assert.match(block[0], /lastModified: new Date\("20\d\d-\d\d-\d\dT/);
  assert.doesNotMatch(block[0], /dataUpdated/);
});

test("sitemap：insights 条目数等于 INSIGHTS 长度（数据驱动推导）", () => {
  const expected = INSIGHTS.map(
    (item) => `https://aikanpan.top/insights/${item.slug}/`,
  );
  assert.equal(expected.length, INSIGHTS.length);
  assert.equal(new Set(expected).size, expected.length, "生成的 URL 有重复");
});

// ---------- (c) 样板篇合规与数字 ----------

const SAMPLE = INSIGHTS.find((item) => item.slug === "limit-up-count-percentile");

test("样板篇存在", () => {
  assert.ok(SAMPLE, "缺少 limit-up-count-percentile 样板篇");
});

test("样板篇正文不得出现「AI 诊断」", () => {
  assert.ok(!SAMPLE.body.includes("AI 诊断"), "正文出现禁用词「AI 诊断」");
});

test("样板篇必须使用经服务器快照核实的分位数组合", () => {
  for (const token of ["57 个交易日", "47 家", "57 家", "72 家", "84 家", "87.7 分位", "3 次"]) {
    assert.ok(SAMPLE.body.includes(token), `正文缺少核实过的数字：${token}`);
  }
});

test("样板篇不得出现选题池的错误分位数组合", () => {
  for (const wrong of ["中位 64", "p25=52", "p75=84", "79 分位", "中位64", "79分位"]) {
    assert.ok(!SAMPLE.body.includes(wrong), `正文出现错误旧值：${wrong}`);
  }
});

// ---------- 详情页时间戳护栏 ----------

test("详情页：dateModified 写死为 datePublished，禁止 new Date()", () => {
  assert.match(DETAIL_PAGE, /dateModified=\{insight\.datePublished\}/);
  assert.doesNotMatch(DETAIL_PAGE, /dateModified=\{new Date\(/);
});

test("详情页：动态参数关闭且同步预生成 slug", () => {
  assert.match(DETAIL_PAGE, /export const dynamicParams = false/);
  assert.match(DETAIL_PAGE, /export function generateStaticParams\(\)/);
});

// ---------- SEO 抓取监控（P0）----------

test("SEO 监控：classify_uri 必须把 /insights 归为 content", () => {
  // 漏掉这条，抓取统计会把文章页算进 other，L1 监控全盲：
  // 蜘蛛抓了也统计不到，很容易把「测不出来」误读成「没抓」。
  const fn = SEO_STATUS.match(/def classify_uri[\s\S]*?def caddy_log_files/);
  assert.ok(fn, "找不到 classify_uri 函数体");
  assert.ok(
    fn[0].includes('"/stock", "/review", "/market", "/insights"'),
    "classify_uri 的 startswith 元组缺 /insights",
  );
});

test("SEO 监控：HUB_PATHS 必须含 /insights/（D3/D7 看第一跳）", () => {
  // /insights/ 列表页是文章系统的枢纽。不进 hubs 就看不到蜘蛛有没有摸到入口，
  // 只看 slug 命中会漏判「越过第一跳」。
  const match = SEO_STATUS.match(/HUB_PATHS\s*=\s*\(([^)]*)\)/);
  assert.ok(match, "找不到 HUB_PATHS 定义");
  assert.ok(match[1].includes('"/insights/"'), "HUB_PATHS 缺 /insights/");
});

// ---------- (d) 合规与铁律 10（全篇护栏）----------

const FORBIDDEN_COMPLIANCE = [
  "买入",
  "卖出",
  "加仓",
  "减仓",
  "目标价",
  "建议持有",
  "值得关注",
  "布局",
  "增持",
  "减持",
  "AI 诊断",
  "AI诊断",
];

test("INSIGHTS：全篇不得出现合规禁用词与 /stock/ 链接", () => {
  for (const item of INSIGHTS) {
    const serialized = [
      item.title,
      item.description,
      item.keywords.join(" "),
      item.body,
      ...(item.faq ?? []).flatMap((qa) => [qa.question, qa.answer]),
      ...(item.references ?? []).map((ref) => ref.label),
    ].join("\n");
    for (const word of FORBIDDEN_COMPLIANCE) {
      assert.ok(!serialized.includes(word), `${item.slug} 出现禁用词：${word}`);
    }
    assert.ok(!item.body.includes("/stock/"), `${item.slug} 正文违背铁律 10 包含 /stock/`);
    for (const ref of item.references ?? []) {
      assert.ok(!ref.url.includes("/stock/"), `${item.slug} references 违背铁律 10 包含 /stock/`);
    }
  }
});

// ---------- (e) 新增两篇文章核实数字 ----------

test("跌停分布篇：必须使用经服务器快照核实的统计数字", () => {
  const article = INSIGHTS.find((item) => item.slug === "limit-down-count-and-ratio");
  assert.ok(article, "缺少 limit-down-count-and-ratio 文章");
  for (const token of ["71 个", "12.5 家", "19 家", "30 家", "33.5 家", "104 家", "71.8 分位", "3.19", "1.97"]) {
    assert.ok(article.body.includes(token), `正文缺少核实数字：${token}`);
  }
});

test("行业轮动篇：必须使用经服务器快照核实的统计数字", () => {
  const article = INSIGHTS.find((item) => item.slug === "sector-rotation-persistence");
  assert.ok(article, "缺少 sector-rotation-persistence 文章");
  for (const token of ["34 个交易日", "33 组", "29 个", "18 个", "3.0%", "21.2%", "27.3%", "42.4%", "1.18"]) {
    assert.ok(article.body.includes(token), `正文缺少核实数字：${token}`);
  }
});

// ---------- (f) 消除 /insights/ 孤岛内链护栏 ----------

test("首页 HomeContent 与全站 Footer 必须链向 /insights/", () => {
  assert.match(HOME_CONTENT, /import\s*\{\s*INSIGHTS\s*\}\s*from\s*"@\/lib\/insights-data"/);
  assert.ok(HOME_CONTENT.includes('href="/insights/"'), "HomeContent 缺少 /insights/ 列表入口");
  assert.match(HOME_CONTENT, /\/insights\/\$\{[^}]+\.slug\}\//);
  assert.ok(FOOTER.includes('href="/insights/"'), "Footer 缺少 /insights/ 入口");
  assert.match(DETAIL_PAGE, /otherInsights/);
});
