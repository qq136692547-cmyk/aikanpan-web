const REVIEW_SEO_DAYS = 14;

function toIsoDate(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function getRecentReviewDates(days = REVIEW_SEO_DAYS): string[] {
  const dates: string[] = [];
  const today = new Date();
  today.setHours(12, 0, 0, 0);

  for (let offset = 0; offset < days; offset += 1) {
    const date = new Date(today);
    date.setDate(today.getDate() - offset);
    dates.push(toIsoDate(date));
  }
  return dates;
}

export function isReviewDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(`${value}T12:00:00`);
  return !Number.isNaN(date.getTime()) && toIsoDate(date) === value;
}

export function shiftReviewDate(value: string, days: number): string {
  const date = new Date(`${value}T12:00:00`);
  date.setDate(date.getDate() + days);
  return toIsoDate(date);
}

export function formatChineseDate(value: string): string {
  const [year, month, day] = value.split("-");
  return `${Number(year)}年${Number(month)}月${Number(day)}日`;
}

/**
 * 该日期所属「同一周最后一个工作日」的日期。
 *
 * 周起始约定：**周一为一周的第一天**（ISO-8601），所以周日（getDay() === 0）归入
 * 「上一周」那一组，它的锚点是周日往前数 2 天的周五；周六往前数 1 天。
 * 周一至周五一律返回自身（工作日不做任何 canonical 归并）。
 *
 * 纯日期运算，无网络请求 —— 后端周末照写快照（2026-10-23/24/25 三份 JSON 的
 * index.last、change_pct、limit_up 完全相同），所以周末页是周五的复制品，
 * canonical 要指回周五，让搜索引擎只收一份。
 *
 * 2026-11-22：从 `src/app/review/[date]/page.tsx` 原样搬到本文件 —— 页面要用它算
 * canonical，`src/app/sitemap.ts` 要用它剔除重复页，函数体一个字未改，只是让两个
 * 调用方共用同一份实现，避免哪天两边判据漂移。
 */
export function weekdayAnchorDate(date: string): string {
  const day = new Date(`${date}T12:00:00`).getDay(); // 0=周日, 6=周六
  if (day === 6) return shiftReviewDate(date, -1);
  if (day === 0) return shiftReviewDate(date, -2);
  return date;
}
