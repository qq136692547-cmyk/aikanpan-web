#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""style_metrics.py —— 公众号文章「视觉变体」出数脚本（07 号 4.6 终裁实现）。

链路位置：
  07:00 生图 -> 07:20 wechat_draft.py 出草稿（记 drafts.jsonl）
  -> D+2 00:40 本脚本出数 -> 追加 /var/lib/aikanpan-wechat/style-log.jsonl
  -> 周一按 07 号 3.3 调变体权重

时间常量（主理人 2026-11-12 终裁）：
  T = drafts.base_date（决定 campaign = "review_" + T）
  D = drafts.publish_date = T+1（决定 48h 窗口起点）
  窗口 = D 00:00 ~ D+1 23:59:59，as_of = D+1 23:59:59
  出数 = D+2 00:40，每天 00:40 跑，只处理 publish_date + 2 == 今天 的篇

字段喂给关系（07 号 3.2，钉死）：
  campaign    只由 base_date 拼
  window_*    只由 publish_date 拼
  publish_date 绝不进 campaign；base_date 绝不进窗口三字段

守卫表（主理人方案 ② 修订版）：
  文件 5/6 缺失（image-style.json / manifest.json）
      -> 降级：params=null / params_hash="pending" / variant=null，
         仍出数，decision=record_only
  T 日行情未落定（market_updated_at < 15:05）-> 不写台账，输出「未就绪」，退出码 0
  drafts.jsonl 无对应篇 -> 不写台账，退出码 0
  今天没有 publish_date+2 == 今天 的篇 -> 输出「无到期篇，跳过」，退出码 0
  正常 -> 每篇追加 1 行，退出码 0

测试稿排除（07 号 4.6，硬要求；2026-11-12 扩 drill: 前缀）：
  key 以 "chain-test:" 或 "drill:" 开头，或 note / title 含「勿发」-> 不进台账。
  当前 drafts.jsonl 有链路测试稿（chain-test:）与生图演练稿（drill:）各一篇，
  publish_date 均为 2026-11-12；不过滤则 2026-11-14 00:40 会写出前两行假台账。

⚠ 规范矛盾点（实现取舍，需要 growth-analyst 确认）：
  07 号 3.2 给的字段值 window_end = D+1 23:59:59，而 3.3 规则 8 要求
  window_end - window_start == 48h。两者不能同时成立（差值 47h59m59s）。
  本脚本按「window_end 是含端点的最后一秒」实现：
      有效窗口 = [window_start, window_end + 1s)，恰为 48h。
  若口径要改成 window_end = D+2 00:00:00（字面 48h），只需改 WINDOW_END_INCLUSIVE。

用法：
  python3 style_metrics.py                     # 正式出数（会写台账）
  python3 style_metrics.py --dry-run           # 全流程演算，不写台账
  python3 style_metrics.py --today 2026-11-14  # 把「今天」拨到指定日期（测试用）

服务器系统 python3 = 3.6.8：不用 fromisoformat、不用海象运算符、
不用 f-string 的 = 调试语法。datetime 一律 strptime/strftime。
"""
from __future__ import print_function

import argparse
import datetime
import glob
import hashlib
import io
import json
import os
import re
import sys

# ---------------------------------------------------------------- 路径常量
DRAFTS = "/var/lib/aikanpan-wechat/drafts.jsonl"
STYLE_LOG = "/var/lib/aikanpan-wechat/style-log.jsonl"
REVIEWS_DIR = "/opt/dsa-mp/data/daily_reviews"          # T 日行情
ANALYTICS_DIR = "/opt/dsa-mp/analytics_shards"          # 埋点事件按月分片
IMAGE_STYLE = "/opt/aikanpan-ops/etc/image-style.json"  # 文件 5：当日 params/params_hash
GENERATED_DIR = "/opt/aikanpan-ops/assets/generated"    # 文件 6：<D>/manifest.json

# 输入文件编号 ↔ 实际路径（与 growth-analyst《输入格式约定》对表用；
# 若编号对应关系有出入，改这里即可，逻辑不动）：
#   文件 1 = DRAFTS   文件 2 = REVIEWS_DIR/<T>.json   文件 3 = ANALYTICS_DIR/*.jsonl
#   文件 4 = STYLE_LOG（既有台账）  文件 5 = IMAGE_STYLE  文件 6 = GENERATED_DIR/<D>/manifest.json

WINDOW_HOURS = 48
WINDOW_END_INCLUSIVE = True   # 见文件头「规范矛盾点」；改 False 即按字面 48h 校验
DIRECTION_THRESHOLD = 0.20    # ±0.2% 分组阈值（growth-analyst 55 个内容日实测定档）
DIFF_THRESHOLD = 0.20         # 20% 无差异阈值
COLD_START_ROWS = 4           # 前 4 篇只记录
TEST_KEY_PREFIXES = ("chain-test:", "drill:")  # 2026-11-12 补 drill:（生图演练稿）
TEST_MARK = u"勿发"
METRIC = "wechat_visitors_in_group"
TIMEZONE_SUFFIX = "+08:00"    # 服务器为 CST（date 与 systemd 均验证过）


def _force_utf8_stdout():
    """3.6 下 stdout 编码随 locale，cron 环境可能是 ascii，中文会炸。

    只包一次：重复包会在旧 TextIOWrapper 被 GC 时把底层 buffer 一并关掉，
    第二次调用直接 ValueError: I/O operation on closed file（测试抓出的）。
    """
    try:
        enc = getattr(sys.stdout, "encoding", None) or ""
        if enc.lower().replace("-", "") == "utf8":
            return
        sys.stdout = io.TextIOWrapper(
            sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:
        pass


def out(msg):
    print(msg)
    try:
        sys.stdout.flush()
    except Exception:
        pass


# ---------------------------------------------------------------- 小工具
def load_json(path):
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def iter_jsonl(path):
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except Exception:
                    continue
    except Exception:
        return


def parse_dt(s):
    """'2026-11-12 00:00:00' 或 '2026-11-12T13:19:14' -> datetime。"""
    if not s:
        return None
    s = str(s).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(s[:19] if fmt != "%Y-%m-%d" else s[:10], fmt)
        except Exception:
            continue
    return None


def add_days(date_str, n):
    d = datetime.datetime.strptime(str(date_str)[:10], "%Y-%m-%d")
    return (d + datetime.timedelta(days=n)).strftime("%Y-%m-%d")


def now_ts():
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S") + TIMEZONE_SUFFIX


def parse_hhmm(value):
    """'11:12' / '2026-11-12 15:02:11' -> (h, m)。取值形态不统一，必须正则。"""
    m = re.search(r"(\d{1,2}):(\d{2})", str(value or ""))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)))


def is_test_draft(d):
    key = str(d.get("key") or "")
    blob = u"%s %s" % (d.get("note") or "", d.get("title") or "")
    if key.startswith(TEST_KEY_PREFIXES):
        return True
    return TEST_MARK in blob


def market_direction(pct):
    if pct is None:
        return None
    if pct > DIRECTION_THRESHOLD:
        return u"涨"
    if pct < -DIRECTION_THRESHOLD:
        return u"跌"
    return u"震荡"


def median(values):
    vals = sorted(values)
    n = len(vals)
    if n == 0:
        return 0
    if n % 2 == 1:
        return float(vals[n // 2])
    return (vals[n // 2 - 1] + vals[n // 2]) / 2.0


# ---------------------------------------------------------------- 数据读取
def load_drafts():
    if not os.path.exists(DRAFTS):
        return None
    rows = []
    for d in iter_jsonl(DRAFTS):
        if isinstance(d, dict):
            rows.append(d)
    return rows


def market_of(base_date):
    """T 日行情文件 -> (change_pct, market_updated_at)。"""
    path = os.path.join(REVIEWS_DIR, "%s.json" % base_date)
    data = load_json(path)
    if not isinstance(data, dict):
        return None
    dash = data.get("dashboard") or {}
    indices = dash.get("indices") or []
    pct = None
    if indices and isinstance(indices[0], dict):
        pct = indices[0].get("change_pct")
    if pct is None:  # 兜底：07 号 3.1 写明统一用 indices[0]，index 是同值旧字段
        pct = (dash.get("index") or {}).get("change_pct")
    try:
        pct = float(pct)
    except (TypeError, ValueError):
        pct = None
    return pct, str(dash.get("market_updated_at") or "")


def market_settled(updated_at):
    """判据 market_updated_at >= 15:05（07 号 3.1/4.4 步骤 0）。不用 market_status。"""
    hm = parse_hhmm(updated_at)
    return hm is not None and hm >= (15, 5)


def load_style_log():
    rows = []
    for r in iter_jsonl(STYLE_LOG):
        if isinstance(r, dict):
            rows.append(r)
    return rows


def image_style_daily(base_date):
    """文件 5：image-style.json 的 daily[<T>] -> (params, params_hash, variant_weights)。"""
    data = load_json(IMAGE_STYLE)
    if not isinstance(data, dict):
        return None, None, None
    daily = (data.get("daily") or {}).get(base_date) or {}
    return daily.get("params"), daily.get("params_hash"), daily.get("variant_weights")


def manifest_of(publish_date):
    """文件 6：assets/generated/<D>/manifest.json -> (anchor_params_hash, variant)。"""
    data = load_json(os.path.join(GENERATED_DIR, publish_date, "manifest.json"))
    if not isinstance(data, dict):
        return None, None
    return data.get("anchor_params_hash"), data.get("variant")


def collect_visitors(campaign, win_start, win_end_exclusive):
    """source=wechat、campaign 匹配的去重导流数（07 号 3.1 口径）。

    - 只数 page_view
    - 剔 owner=true / ua_bot=true / ua 以 node 开头（5.9 万次内部 404 的 UA）
    - 只数落地页那一次：utm 不跨站内跳转持久化，站内后续 page_view 的
      source 为空，天然只有落地那一次带 utm，无需额外去重逻辑
    - 按 visitor 去重
    """
    months = set()
    cur = win_start.date()
    while cur <= win_end_exclusive.date():
        months.add(cur.strftime("%Y-%m"))
        cur += datetime.timedelta(days=1)
    visitors = set()
    for month in sorted(months):
        path = os.path.join(ANALYTICS_DIR, month + ".jsonl")
        for e in iter_jsonl(path):
            if e.get("event") != "page_view":
                continue
            if str(e.get("source") or "") != "wechat":
                continue
            if str(e.get("campaign") or "") != campaign:
                continue
            if e.get("owner") or e.get("ua_bot"):
                continue
            if str(e.get("ua") or "").startswith("node"):
                continue
            ts = parse_dt(e.get("ts"))
            if ts is None or not (win_start <= ts < win_end_exclusive):
                continue
            v = str(e.get("visitor") or "")
            if v:
                visitors.add(v)
    return len(visitors)


# ---------------------------------------------------------------- 主流程
def build_row(draft, prior_count, position, run_decision_hint):
    """单篇 -> (row dict, skip_reason or None)。行情守卫在 main 里统一拦。"""
    base_date = str(draft.get("base_date") or "")
    publish_date = str(draft.get("publish_date") or "")
    campaign = "review_" + base_date                     # 只由 base_date 拼
    window_start_s = publish_date + " 00:00:00"          # 只由 publish_date 拼
    end_day = add_days(publish_date, 1)
    window_end_s = end_day + " 23:59:59"
    as_of_s = window_end_s

    ws = parse_dt(window_start_s)
    we = parse_dt(window_end_s)
    # 规范矛盾点：见文件头。WINDOW_END_INCLUSIVE=True 时 [start, end+1s) 恰 48h。
    eff_end = we + datetime.timedelta(seconds=1) if WINDOW_END_INCLUSIVE else we
    window_invalid = not (
        WINDOW_HOURS == 48
        and ws is not None and eff_end is not None
        and (eff_end - ws) == datetime.timedelta(hours=WINDOW_HOURS)
        and as_of_s == window_end_s
    )

    win_start = ws
    win_end_exclusive = eff_end

    # 文件 5/6（方案 ②）：缺失 -> 降级 null / "pending"，仍出数
    params, params_hash, _weights = image_style_daily(base_date)
    m_hash, m_variant = manifest_of(publish_date)
    variant = m_variant
    if params_hash is None:
        params_hash = m_hash
    if params is None and variant is None and (params_hash is None):
        params_hash = "pending"
    if params is None:
        params = None
    degraded = (params is None or variant is None or params_hash in (None, "pending"))

    visitors = collect_visitors(campaign, win_start, win_end_exclusive)
    pct, updated_at = run_decision_hint["pct"], run_decision_hint["updated_at"]

    row = {
        "base_date": base_date,
        "publish_date": publish_date,
        "campaign": campaign,
        "window_start": window_start_s,
        "window_end": window_end_s,
        "window_hours": WINDOW_HOURS,
        "as_of": as_of_s,
        "window_invalid": bool(window_invalid),
        "wechat_visitors": visitors,
        "metric": METRIC,
        "market_direction": run_decision_hint["direction"],
        "direction_pct": pct,
        "direction_source": "%s@%s" % (base_date, updated_at),
        "params_hash": params_hash if params_hash else "pending",
        "params": params,
        "variant": variant,
        "cold_start": (prior_count + position) <= COLD_START_ROWS,
        "decision": "record_only",   # 汇总 decision 在 main 里统一改写
        "ts": now_ts(),
    }
    return row, ("degraded" if degraded else None)


def decide(rows, prior_rows, degraded_any, window_invalid_any):
    """本轮汇总 decision（07 号 3.3 规则 1-8）。

    返回 (decision, detail)。只判定，不写权重 —— 频率规则是「每周一只调下一周」，
    且写 image-style.json 属于另一个动作，本脚本不代行（见文件头）。
    """
    if degraded_any:
        return "record_only", u"文件 5/6 缺失，降级出数（方案 ②）"
    if window_invalid_any:
        return "record_only", u"逐行窗口校验未过（规则 8），本轮不可比"
    if (len(prior_rows) + len(rows)) <= COLD_START_ROWS:
        return "record_only", u"冷启动样本不足 4 篇（规则 1 / 3.4）"
    # 分组：先 market_direction，再 variant；只在同组内比（规则 2/3）
    groups = {}
    for r in rows + prior_rows:
        v = r.get("variant")
        if not v:
            return "record_only", u"存在无 variant 的行，无法按变体分组"
        key = (str(r.get("market_direction")), json.dumps(v, sort_keys=True, ensure_ascii=False))
        groups.setdefault(key, []).append(float(r.get("wechat_visitors") or 0))
    # 每候选变体 >= 2 篇（规则 1）
    by_variant = {}
    for (direction, vjson), vals in groups.items():
        by_variant.setdefault(vjson, []).extend(vals)
    if not by_variant or min(len(v) for v in by_variant.values()) < 2:
        return "record_only", u"某候选变体样本 < 2 篇（规则 1）"
    medians = {k: median(v) for k, v in by_variant.items()}
    hi = max(medians.values())
    lo = min(medians.values())
    if hi == 0:
        return "no_difference", u"最高组中位数为 0，直接判无差异（规则 4 除零分支）"
    diff_rate = (hi - lo) / hi
    if diff_rate < DIFF_THRESHOLD:
        return "no_difference", u"差异率 %.1f%% < 20%%（规则 4）" % (diff_rate * 100)
    return "reweight", (u"差异率 %.1f%% >= 20%%，最高组 x1.3 / 最低组 x0.7，"
                        u"周一执行，本脚本不自动写权重（规则 5/6）" % (diff_rate * 100))


def main():
    _force_utf8_stdout()
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help=u"全流程演算，不写台账")
    ap.add_argument("--today", default=None, help=u"把「今天」拨到指定日期 YYYY-MM-DD（测试用）")
    args = ap.parse_args()

    today = args.today or datetime.datetime.now().strftime("%Y-%m-%d")
    if args.today:
        try:
            datetime.datetime.strptime(today, "%Y-%m-%d")
        except Exception:
            out(u"[参数错误] --today 需要 YYYY-MM-DD，收到 %r" % args.today)
            return 2
    out(u"[%s] style_metrics 出数开始 today=%s%s" % (
        now_ts(), today, u"（dry-run，不写台账）" if args.dry_run else ""))

    # ---- 守卫 3：drafts.jsonl 无对应篇
    drafts = load_drafts()
    if not drafts:
        out(u"守卫命中：drafts.jsonl 不存在或无记录 -> 不写台账")
        return 0

    due = [d for d in drafts
           if d.get("publish_date") and add_days(d["publish_date"], 2) == today]
    if not due:
        out(u"守卫命中：无 publish_date+2 == %s 的篇 -> 无到期篇，跳过" % today)
        return 0

    # ---- 测试稿排除（07 号 4.6 硬要求）
    formal, excluded = [], []
    for d in due:
        (excluded if is_test_draft(d) else formal).append(d)
    for d in excluded:
        out(u"测试稿排除：key=%s publish_date=%s（不进台账）"
            % (d.get("key"), d.get("publish_date")))
    if not formal:
        out(u"排除后无正式篇 -> 无到期篇，跳过，不写台账")
        return 0

    # ---- 守卫 2：T 日行情未落定（同一行情方向是全局口径，一篇未落定则整轮不写）
    base_dates = sorted(set(str(d.get("base_date") or "") for d in formal))
    hints = {}
    for t in base_dates:
        got = market_of(t)
        if got is None:
            out(u"守卫命中：T=%s 行情文件缺失（%s/%s.json）-> 未就绪，不写台账"
                % (t, REVIEWS_DIR, t))
            return 0
        pct, updated_at = got
        if pct is None:
            out(u"守卫命中：T=%s 行情 change_pct 取不到 -> 未就绪，不写台账" % t)
            return 0
        if not market_settled(updated_at):
            out(u"守卫命中：T=%s 行情未落定 market_updated_at=%r < 15:05 -> 未就绪，不写台账"
                % (t, updated_at))
            return 0
        hints[t] = {"pct": pct, "updated_at": updated_at,
                    "direction": market_direction(pct)}
        out(u"T=%s 行情已落定：change_pct=%s -> %s（direction_source=%s@%s）"
            % (t, pct, hints[t]["direction"], t, updated_at))

    # ---- 逐篇出数
    prior_rows = load_style_log()
    seen = set((str(r.get("campaign")), str(r.get("as_of"))) for r in prior_rows)
    rows, degraded_any, invalid_any = [], False, False
    for i, d in enumerate(formal):
        t = str(d.get("base_date") or "")
        row, flag = build_row(d, len(prior_rows), i + 1, hints[t])
        if flag == "degraded":
            degraded_any = True
        if row["window_invalid"]:
            invalid_any = True
        dup = (row["campaign"], row["as_of"]) in seen
        if dup:
            out(u"去重命中：campaign=%s as_of=%s 已在台账 -> 跳过不追加"
                % (row["campaign"], row["as_of"]))
            continue
        rows.append(row)
        out(u"出数：campaign=%s window=%s ~ %s visitors=%s cold_start=%s" % (
            row["campaign"], row["window_start"], row["window_end"],
            row["wechat_visitors"], row["cold_start"]))

    if not rows:
        out(u"全部命中去重 -> 本轮无新行，不写台账")
        return 0

    decision, detail = decide(rows, prior_rows, degraded_any, invalid_any)
    for r in rows:
        r["decision"] = decision
    out(u"本轮 decision=%s（%s）" % (decision, detail))

    if args.dry_run:
        for r in rows:
            out(u"[dry-run] 将追加 1 行：%s" % json.dumps(r, ensure_ascii=False, sort_keys=True))
        out(u"[dry-run] 台账 %s 未写" % STYLE_LOG)
        return 0

    # ---- 追加台账（append-only，600 权限）
    dirstat = os.path.dirname(STYLE_LOG)
    if not os.path.isdir(dirstat):
        os.makedirs(dirstat, 0o700)
    new_file = not os.path.exists(STYLE_LOG)
    with io.open(STYLE_LOG, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    if new_file:
        try:
            os.chmod(STYLE_LOG, 0o600)
        except Exception:
            pass
    out(u"已追加 %d 行 -> %s" % (len(rows), STYLE_LOG))
    return 0


if __name__ == "__main__":
    sys.exit(main())
