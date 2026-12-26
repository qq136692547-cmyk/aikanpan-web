#!/usr/bin/env python3
"""真人访客口径（B 口径）：按 visitor 去重，剔除 owner / ua_bot / 测试路径 / X11 渲染器族 / Win 精简 Chrome 漂移族。

兼容 Python 3.6.8（仅用标准库）。只读：不修改任何线上或本地数据文件。

口径 B 规则概要：

1. base_keep(r)（无条件逐条剔除）：
   剔除 owner=true、ua_bot=true、以及 path 前缀命中 /smoke、/tests、/__ 的记录。

2. 时间截断与未闭日硬约束：
   - 基准日 as_of 默认为 CST (UTC+8) 当日，支持 --as-of YYYY-MM-DD 覆写。
   - 先严格截断 day <= as_of（day 优先取字段 day，缺失时回退 ts[:10]）再计算所有门禁与指标，保证历史可复现。
   - 凡 day >= as_of 均标记为未闭日（closed=False），明细表标 * 展示，但无条件排除出所有窗口日均值。

3. 主 UA 互斥单归属：
   对每个 visitor，按 (ts, id, 行号) 升序取最早一条非空 .strip() 后的 UA 作为 primary_ua[v]，
   用于口径 B 的 X11 族与 Windows 精简 Chrome 主版本族归属，避免多 UA 访客跨族重复计入。
   （旧对照列 UV(A) / ex_R1R2 / clean 仍沿用原 A 口径 any(...) 以严丝合缝复现历史报告。）

4. X11 Linux Chrome 族（R1 + R3_B + R2_B）：
   - R1：primary_ua 前缀 "Mozilla/5.0 (X11; Linux x86_64)" 且含 "Chrome/"
   - R3_B（族级门禁，三条同过，任一不过整族不剔）：
       c1_low_interaction: inter_vis_rate <= 0.01（按有交互 visitor 占比，防单次真人点击翻盘）
       c2_single_page:     pv_per_visitor <= 1.6
       c3_schedule_or_continuous:
         c3a_scheduled_peak: peak_share_09_15 >= 0.30（09/15 整点占合法小时事件比例）
         OR
         c3b_continuous_single_page: n >= 50 and single_page_rate >= 0.90
                                     and return_rate <= 0.04 and active_hours_1pct >= 16
         （active_hours_1pct 仅作「持续覆盖防短时活动脉冲」守卫，非机器独有特征）
   - R2_B（个体判定，不加 pv<=1 以继续拦截开/收盘高速遍历多 PV 定时爬虫）：
       len(days[v]) == 1 and rv[v] == 0 and inter[v] == 0 and (fv[v] > 0 or ev_count[v] == 1)

5. 纯 Windows 桌面精简 Chrome 族（W1 + W3_B + W2_B，替代写死 Chrome/152.0.0.0）：
   - W1 正则（精确匹配 .0.0.0 精简 UA，天然排除 Edg/OPR/QQBrowser/CCleaner 与非精简老版本）：
       ^Mozilla/5\\.0 \\(Windows NT [^)]+\\) AppleWebKit/537\\.36 \\(KHTML, like Gecko\\) Chrome/(\\d+)\\.0\\.0\\.0 Safari/537\\.36$
     按主版本号互斥分族，不硬编码下限或上限。
   - W3_B（每主版本族独立门禁，五条全过）：
       n >= 30 and inter_vis_rate <= 0.02 and pv_per_visitor <= 1.6
       and single_page_rate >= 0.90 and return_rate <= 0.03
   - W2_B（个体判定，保留 pv<=1 保护单日多页浏览真人，满足 剔除PV(W) <= 剔除UV(W)）：
       len(days[v]) == 1 and rv[v] == 0 and inter[v] == 0 and pv[v] <= 1 and (fv[v] > 0 or ev_count[v] == 1)

6. 搜索来源归因（bingUV(B) / baiduUV(B) / googleUV(B)）：
   仅在口径 B 保留的 page_view 记录上，用 urllib.parse.urlparse().hostname 严格判定域名，
   按 (day, visitor) 去重，恒满足 searchUV(B) <= UV(B)。

7. 旧对照列（与 2026-12-19 / 12-26 交接报告逐字一致）：
   - UV(A)：原 A 口径（any(r1) + 原 R3 inter==0, pv/v<=1.6, peak0915>=0.30 + 原 R2 len(days)==1, fv>0, rv==0）
   - ex_R1R2：跳过 R3，仅剔原 any(r1) ∧ 原 R2
   - clean：ex_R1R2 并集无条件剔除出现过 "Windows NT" 且 "Chrome/152.0.0.0" 的 visitor（不叠加 R2）
"""
import argparse
import collections
import datetime
import io
import json
import os
import re
import sys
import urllib.parse

SHARD_DIR = os.getenv("ANALYTICS_DIR", "/opt/dsa-mp/analytics_shards")
CST = datetime.timezone(datetime.timedelta(hours=8))
RENDER_UA_PREFIX = "Mozilla/5.0 (X11; Linux x86_64)"
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
WIN_PURE_RE = re.compile(
    r"^Mozilla/5\.0 \(Windows NT [^)]+\) AppleWebKit/537\.36 "
    r"\(KHTML, like Gecko\) Chrome/(\d+)\.0\.0\.0 Safari/537\.36$"
)
GOOGLE_HOST_RE = re.compile(r"^(?:.+\.)?google\.(?:(?:co|com)\.)?[a-z]{2}$")
INTERACTION_EVENTS = (
    "feature_use", "daily_workflow_click", "search_use",
    "upgrade_click", "upgrade_exposure", "order_create",
)
TEST_PREFIXES = ("/smoke", "/tests", "/__")
VALID_HOURS = set("%02d" % h for h in range(24))
START_DAY = "2026-10-30"

# X11 族 R3_B 阈值
R3_MAX_INTER_VIS_RATE = 0.01
R3_MAX_PV_PER_VISITOR = 1.6
R3_MIN_PEAK_SHARE = 0.30
R3B_MIN_VISITORS = 50
R3B_MIN_SINGLE_PAGE_RATE = 0.90
R3B_MAX_RETURN_RATE = 0.04
R3B_MIN_ACTIVE_HOURS = 16
R3B_ACTIVE_HOUR_SHARE = 0.01

# Windows 精简 Chrome 族 W3_B 阈值
W3_MIN_VISITORS = 30
W3_MAX_INTER_VIS_RATE = 0.02
W3_MAX_PV_PER_VISITOR = 1.6
W3_MIN_SINGLE_PAGE_RATE = 0.90
W3_MAX_RETURN_RATE = 0.03

FIXED_WINDOWS = (
    ("基线 10-30~11-11", "2026-10-30", "2026-11-11"),
    ("第1周前 11-03~11-09", "2026-11-03", "2026-11-09"),
    ("第1周 11-10~11-16", "2026-11-10", "2026-11-16"),
    ("第2周 11-17~11-23", "2026-11-17", "2026-11-23"),
    ("第3周 11-24~11-30", "2026-11-24", "2026-11-30"),
    ("过渡 12-01~12-06", "2026-12-01", "2026-12-06"),
    ("第5周 12-07~12-13", "2026-12-07", "2026-12-13"),
    ("第6周 12-14~12-20", "2026-12-14", "2026-12-20"),
)


def _force_utf8_stdout():
    """Python 3.6 下 cron/LANG=C 默认 ascii 会导致中文 print 报错；仅安全包裹一次。"""
    try:
        enc = getattr(sys.stdout, "encoding", None) or ""
        if enc.lower().replace("-", "") == "utf8":
            return
        sys.stdout = io.TextIOWrapper(
            sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True
        )
    except Exception:
        pass


def today_cst_str():
    return datetime.datetime.now(CST).strftime("%Y-%m-%d")


def record_day(r):
    d = str(r.get("day") or "").strip()
    if DAY_RE.match(d):
        return d
    ts = str(r.get("ts") or "").strip()
    if len(ts) >= 10 and DAY_RE.match(ts[:10]):
        return ts[:10]
    return ""


def load(shard_dir=None):
    target_dir = shard_dir or os.getenv("ANALYTICS_DIR", SHARD_DIR)
    recs = []
    for name in sorted(os.listdir(target_dir)):
        if not name.endswith(".jsonl"):
            continue
        path = os.path.join(target_dir, name)
        with io.open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        recs.append(json.loads(line))
                    except ValueError:
                        pass
    return recs


def base_keep(r):
    if r.get("owner") or r.get("ua_bot"):
        return False
    return not str(r.get("path") or "").startswith(TEST_PREFIXES)


def r1(ua):
    ua = str(ua or "")
    return ua.startswith(RENDER_UA_PREFIX) and "Chrome/" in ua


def w1_major(ua):
    ua = str(ua or "").strip()
    m = WIN_PURE_RE.match(ua)
    if not m:
        return None
    return int(m.group(1))


def classify_search_engine(ref):
    raw = str(ref or "").strip()
    if not raw:
        return None
    try:
        host = (urllib.parse.urlparse(raw).hostname or "").lower()
    except ValueError:
        return None
    if not host:
        return None
    if host == "bing.com" or host.endswith(".bing.com"):
        return "bing"
    if host == "baidu.com" or host.endswith(".baidu.com"):
        return "baidu"
    if host == "google.com" or host.endswith(".google.com") or GOOGLE_HOST_RE.match(host):
        return "google"
    return None


def _safe_rate(num, den):
    return (float(num) / float(den)) if den else 0.0


def _build_window(label, subset):
    n = len(subset)
    if n == 0:
        return None
    return {
        "label": label,
        "start": subset[0]["day"],
        "end": subset[-1]["day"],
        "closed_days": n,
        "uv_b": round(sum(r["uv_b"] for r in subset) / float(n), 1),
        "pv_b": round(sum(r["pv_b"] for r in subset) / float(n), 1),
        "uv_a": round(sum(r["uv_a"] for r in subset) / float(n), 1),
        "uv_ex_r1r2": round(sum(r["uv_ex_r1r2"] for r in subset) / float(n), 1),
        "uv_clean": round(sum(r["uv_clean"] for r in subset) / float(n), 1),
    }


def compute_metrics(recs, as_of=None):
    as_of_day = as_of or today_cst_str()
    if not DAY_RE.match(as_of_day):
        raise ValueError("Invalid --as-of date format (expected YYYY-MM-DD): %r" % (as_of_day,))

    scoped = []
    max_ts = ""
    for r in recs:
        d = record_day(r)
        if not d or d > as_of_day:
            continue
        scoped.append(r)
        ts = str(r.get("ts") or "")
        if ts > max_ts:
            max_ts = ts

    kept = [r for r in scoped if base_keep(r)]

    days = collections.defaultdict(set)
    ev_count = collections.Counter()
    pv = collections.Counter()
    fv = collections.Counter()
    rv = collections.Counter()
    inter = collections.Counter()
    uas = collections.defaultdict(set)
    primary_ua_meta = {}

    for idx, r in enumerate(kept):
        v = r.get("visitor")
        if not v:
            continue
        d = record_day(r)
        days[v].add(d)
        ev_count[v] += 1
        ev = r.get("event")
        if ev == "page_view":
            pv[v] += 1
        elif ev == "first_visit":
            fv[v] += 1
        elif ev == "return_visit":
            rv[v] += 1
        if ev in INTERACTION_EVENTS:
            inter[v] += 1
        ua_raw = str(r.get("ua") or "")
        uas[v].add(ua_raw)
        ua_clean = ua_raw.strip()
        if ua_clean:
            sort_key = (str(r.get("ts") or ""), str(r.get("id") or ""), idx)
            if v not in primary_ua_meta or sort_key < primary_ua_meta[v][0]:
                primary_ua_meta[v] = (sort_key, ua_clean)

    primary_ua = {v: meta[1] for v, meta in primary_ua_meta.items()}

    # ---------------- 口径 B：X11 Linux Chrome 族（R1 + R3_B + R2_B） ----------------
    fam_x11_b = {v for v in days if r1(primary_ua.get(v, ""))}
    ev_x11_b = [r for r in kept if r.get("visitor") in fam_x11_b]
    n_x11 = len(fam_x11_b)
    inter_ev_x11 = sum(inter[v] for v in fam_x11_b)
    inter_vis_x11 = sum(1 for v in fam_x11_b if inter[v] > 0)
    inter_vis_rate_x11 = _safe_rate(inter_vis_x11, n_x11)
    pv_per_x11 = _safe_rate(sum(pv[v] for v in fam_x11_b), n_x11)
    sp_rate_x11 = _safe_rate(sum(1 for v in fam_x11_b if pv[v] <= 1), n_x11)
    ret_vis_x11 = sum(1 for v in fam_x11_b if len(days[v]) > 1 or rv[v] > 0)
    ret_rate_x11 = _safe_rate(ret_vis_x11, n_x11)

    hours_x11 = collections.Counter()
    for r in ev_x11_b:
        ts = str(r.get("ts") or "")
        if len(ts) >= 13:
            hh = ts[11:13]
            if hh in VALID_HOURS:
                hours_x11[hh] += 1
    tot_valid_h = sum(hours_x11.values())
    peak_share_x11 = _safe_rate(hours_x11["09"] + hours_x11["15"], tot_valid_h)
    active_hours_1pct = sum(
        1 for c in hours_x11.values() if _safe_rate(c, tot_valid_h) >= R3B_ACTIVE_HOUR_SHARE
    )

    c1_low_inter = (n_x11 > 0) and (inter_vis_rate_x11 <= R3_MAX_INTER_VIS_RATE)
    c2_single_page = (n_x11 > 0) and (pv_per_x11 <= R3_MAX_PV_PER_VISITOR)
    c3a_scheduled_peak = (tot_valid_h > 0) and (peak_share_x11 >= R3_MIN_PEAK_SHARE)
    c3b_continuous_sp = (
        (n_x11 >= R3B_MIN_VISITORS)
        and (sp_rate_x11 >= R3B_MIN_SINGLE_PAGE_RATE)
        and (ret_rate_x11 <= R3B_MAX_RETURN_RATE)
        and (active_hours_1pct >= R3B_MIN_ACTIVE_HOURS)
    )
    c3_pass = c3a_scheduled_peak or c3b_continuous_sp
    x11_pass_b = c1_low_inter and c2_single_page and c3_pass

    drop_x11_b = set()
    if x11_pass_b:
        drop_x11_b = {
            v for v in fam_x11_b
            if len(days[v]) == 1 and rv[v] == 0 and inter[v] == 0 and (fv[v] > 0 or ev_count[v] == 1)
        }

    x11_gate_b = {
        "family_visitors": n_x11,
        "family_events": len(ev_x11_b),
        "valid_hour_events": tot_valid_h,
        "interaction_events": inter_ev_x11,
        "interaction_visitors": inter_vis_x11,
        "inter_vis_rate": round(inter_vis_rate_x11, 4),
        "pv_per_visitor": round(pv_per_x11, 2),
        "single_page_rate": round(sp_rate_x11, 4),
        "return_visitors": ret_vis_x11,
        "return_rate": round(ret_rate_x11, 4),
        "peak_share_09_15": round(peak_share_x11, 4),
        "active_hours_1pct": active_hours_1pct,
        "c1_low_interaction": c1_low_inter,
        "c2_single_page": c2_single_page,
        "c3a_scheduled_peak": c3a_scheduled_peak,
        "c3b_continuous_single_page": c3b_continuous_sp,
        "c3_pass": c3_pass,
        "pass": x11_pass_b,
        "dropped_visitors": len(drop_x11_b),
    }

    # ---------------- 口径 B：纯 Windows 桌面精简 Chrome 族（W1 + W3_B + W2_B） ----------------
    win_cohorts_map = collections.defaultdict(set)
    for v in days:
        ver = w1_major(primary_ua.get(v, ""))
        if ver is not None:
            win_cohorts_map[ver].add(v)

    drop_win_b = set()
    win_cohorts = []
    near_threshold_warnings = []

    if x11_pass_b and c3b_continuous_sp and not c3a_scheduled_peak:
        if _safe_rate(inter_vis_x11 + 3, n_x11 + 3) > R3_MAX_INTER_VIS_RATE:
            near_threshold_warnings.append({
                "cohort": "X11_Chrome",
                "type": "interaction_near_threshold",
                "current": "%d/%d (%.2f%%)" % (inter_vis_x11, n_x11, 100.0 * inter_vis_rate_x11),
                "threshold": "<= %.1f%%" % (100.0 * R3_MAX_INTER_VIS_RATE),
            })
        if _safe_rate(ret_vis_x11 + 3, n_x11 + 3) > R3B_MAX_RETURN_RATE:
            near_threshold_warnings.append({
                "cohort": "X11_Chrome",
                "type": "return_near_threshold",
                "current": "%d/%d (%.2f%%)" % (ret_vis_x11, n_x11, 100.0 * ret_rate_x11),
                "threshold": "<= %.1f%%" % (100.0 * R3B_MAX_RETURN_RATE),
            })

    for ver in sorted(win_cohorts_map):
        vs = win_cohorts_map[ver]
        n = len(vs)
        pv_per = _safe_rate(sum(pv[v] for v in vs), n)
        sp_rate = _safe_rate(sum(1 for v in vs if pv[v] <= 1), n)
        iv_cnt = sum(1 for v in vs if inter[v] > 0)
        iv_rate = _safe_rate(iv_cnt, n)
        rv_cnt = sum(1 for v in vs if len(days[v]) > 1 or rv[v] > 0)
        rv_rate = _safe_rate(rv_cnt, n)

        ok = (
            (n >= W3_MIN_VISITORS)
            and (iv_rate <= W3_MAX_INTER_VIS_RATE)
            and (pv_per <= W3_MAX_PV_PER_VISITOR)
            and (sp_rate >= W3_MIN_SINGLE_PAGE_RATE)
            and (rv_rate <= W3_MAX_RETURN_RATE)
        )

        dropped_here = set()
        if ok:
            dropped_here = {
                v for v in vs
                if len(days[v]) == 1 and rv[v] == 0 and inter[v] == 0
                and pv[v] <= 1 and (fv[v] > 0 or ev_count[v] == 1)
            }
            drop_win_b |= dropped_here

        win_cohorts.append({
            "major": ver,
            "visitors": n,
            "pv_per_visitor": round(pv_per, 2),
            "single_page_rate": round(sp_rate, 4),
            "interaction_visitors": iv_cnt,
            "inter_vis_rate": round(iv_rate, 4),
            "return_visitors": rv_cnt,
            "return_rate": round(rv_rate, 4),
            "pass": ok,
            "dropped_visitors": len(dropped_here),
        })

        cohort_name = "Win_Chrome_%d.0.0.0" % ver
        if 25 <= n <= 35:
            near_threshold_warnings.append({
                "cohort": cohort_name,
                "type": "size_borderline",
                "current": "n=%d" % n,
                "threshold": "min_n=%d" % W3_MIN_VISITORS,
            })
        if ok:
            if _safe_rate(iv_cnt + 2, n + 2) > W3_MAX_INTER_VIS_RATE:
                near_threshold_warnings.append({
                    "cohort": cohort_name,
                    "type": "interaction_near_threshold",
                    "current": "%d/%d (%.2f%%)" % (iv_cnt, n, 100.0 * iv_rate),
                    "threshold": "<= %.1f%%" % (100.0 * W3_MAX_INTER_VIS_RATE),
                })
            if _safe_rate(rv_cnt + 2, n + 2) > W3_MAX_RETURN_RATE:
                near_threshold_warnings.append({
                    "cohort": cohort_name,
                    "type": "return_near_threshold",
                    "current": "%d/%d (%.2f%%)" % (rv_cnt, n, 100.0 * rv_rate),
                    "threshold": "<= %.1f%%" % (100.0 * W3_MAX_RETURN_RATE),
                })

    drop_b = drop_x11_b | drop_win_b

    # ---------------- 旧对照口径（严格复现原 A 口径与 12-19/12-26 交接报告） ----------------
    fam_x11_a = {v for v in days if any(r1(u) for u in uas[v])}
    ev_a = [r for r in kept if r.get("visitor") in fam_x11_a]
    pv_a_list = [r for r in ev_a if r.get("event") == "page_view"]
    inter_a = sum(1 for r in ev_a if r.get("event") in INTERACTION_EVENTS)
    pv_per_a = _safe_rate(len(pv_a_list), len(fam_x11_a))
    hours_a = collections.Counter(str(r.get("ts") or "")[11:13] for r in ev_a)
    peak_a = sum(c for h, c in hours_a.items() if h in ("09", "15"))
    peak_share_a = _safe_rate(peak_a, len(ev_a))

    legacy_gate_a = {
        "family_visitors": len(fam_x11_a),
        "family_events": len(ev_a),
        "interaction_events": inter_a,
        "pv_per_visitor": round(pv_per_a, 2),
        "peak_share_09_15": round(peak_share_a, 3),
        "c1_interaction_zero": inter_a == 0,
        "c2_single_page": pv_per_a <= R3_MAX_PV_PER_VISITOR,
        "c3_scheduled_peak": peak_share_a >= R3_MIN_PEAK_SHARE,
    }
    legacy_gate_a["pass"] = (
        legacy_gate_a["c1_interaction_zero"]
        and legacy_gate_a["c2_single_page"]
        and legacy_gate_a["c3_scheduled_peak"]
    )

    r2_a_set = {v for v in fam_x11_a if len(days[v]) == 1 and fv[v] > 0 and rv[v] == 0}
    drop_a = r2_a_set if legacy_gate_a["pass"] else set()
    drop_ex_r1r2 = r2_a_set
    drop_win152 = {
        v for v in days if any("Windows NT" in u and "Chrome/152.0.0.0" in u for u in uas[v])
    }
    drop_clean = drop_ex_r1r2 | drop_win152

    # ---------------- 逐日聚合（按 base_keep page_view 全日期对齐，防零访客日漏日） ----------------
    all_pv_days = set()
    uv_b = collections.defaultdict(set)
    pv_b = collections.Counter()
    drop_uv_b = collections.defaultdict(set)
    drop_pv_b = collections.Counter()
    uv_a = collections.defaultdict(set)
    uv_ex = collections.defaultdict(set)
    uv_clean = collections.defaultdict(set)
    bing_b = collections.defaultdict(set)
    baidu_b = collections.defaultdict(set)
    google_b = collections.defaultdict(set)

    for r in kept:
        if r.get("event") != "page_view":
            continue
        v = r.get("visitor")
        if not v:
            continue
        d = record_day(r)
        all_pv_days.add(d)
        if v not in drop_b:
            uv_b[d].add(v)
            pv_b[d] += 1
            ref = r.get("referrer") or r.get("ref") or ""
            eng = classify_search_engine(ref)
            if eng == "bing":
                bing_b[d].add(v)
            elif eng == "baidu":
                baidu_b[d].add(v)
            elif eng == "google":
                google_b[d].add(v)
        else:
            drop_uv_b[d].add(v)
            drop_pv_b[d] += 1
        if v not in drop_a:
            uv_a[d].add(v)
        if v not in drop_ex_r1r2:
            uv_ex[d].add(v)
        if v not in drop_clean:
            uv_clean[d].add(v)

    daily_rows = []
    for d in sorted(x for x in all_pv_days if x >= START_DAY):
        daily_rows.append({
            "day": d,
            "closed": d < as_of_day,
            "uv_b": len(uv_b[d]),
            "pv_b": pv_b[d],
            "drop_uv_b": len(drop_uv_b[d]),
            "drop_pv_b": drop_pv_b[d],
            "uv_a": len(uv_a[d]),
            "uv_ex_r1r2": len(uv_ex[d]),
            "uv_clean": len(uv_clean[d]),
            "bing_uv_b": len(bing_b[d]),
            "baidu_uv_b": len(baidu_b[d]),
            "google_uv_b": len(google_b[d]),
        })

    # ---------------- 窗口日均值（强制仅含 closed=True 闭日） ----------------
    closed_rows = [row for row in daily_rows if row["closed"]]
    windows = []
    for label, start_d, end_d in FIXED_WINDOWS:
        subset = [row for row in closed_rows if start_d <= row["day"] <= end_d]
        w = _build_window(label, subset)
        if w:
            windows.append(w)

    if len(closed_rows) >= 14:
        prev7 = closed_rows[-14:-7]
        windows.append(_build_window("前7完整日 %s~%s" % (prev7[0]["day"][5:], prev7[-1]["day"][5:]), prev7))
    if len(closed_rows) >= 7:
        last7 = closed_rows[-7:]
        windows.append(_build_window("最近7完整日 %s~%s" % (last7[0]["day"][5:], last7[-1]["day"][5:]), last7))

    return {
        "schema_version": "caliber-b-v1",
        "as_of": as_of_day,
        "max_ts": max_ts,
        "total_records_scoped": len(scoped),
        "base_kept_records": len(kept),
        "x11_gate_b": x11_gate_b,
        "legacy_gate_a": legacy_gate_a,
        "win_cohorts": win_cohorts,
        "near_threshold_warnings": near_threshold_warnings,
        "drops_summary": {
            "x11_b": len(drop_x11_b),
            "win_b": len(drop_win_b),
            "total_b": len(drop_b),
            "legacy_a": len(drop_a),
            "legacy_ex_r1r2": len(drop_ex_r1r2),
            "legacy_win152": len(drop_win152),
            "legacy_clean": len(drop_clean),
        },
        "daily": daily_rows,
        "windows": windows,
    }


def format_report(result):
    lines = []
    lines.append("口径 B（caliber-b-v1） | as_of=%s | 截止ts=%s | scoped=%d | base_keep=%d" % (
        result["as_of"], result["max_ts"], result["total_records_scoped"], result["base_kept_records"]
    ))
    lines.append("X11 R3_B 门禁: %s" % json.dumps(result["x11_gate_b"], ensure_ascii=False))
    lines.append("旧 A R3 门禁:  %s" % json.dumps(result["legacy_gate_a"], ensure_ascii=False))
    ds = result["drops_summary"]
    lines.append(
        "全库剔除 visitor: B合计=%d (X11_B=%d, Win_B=%d) | 旧A=%d | ex_R1R2=%d | clean=%d (win152=%d)" % (
            ds["total_b"], ds["x11_b"], ds["win_b"],
            ds["legacy_a"], ds["legacy_ex_r1r2"], ds["legacy_clean"], ds["legacy_win152"],
        )
    )

    lines.append("\nWin 精简 Chrome 主版本门禁（.0.0.0，n>=10）:")
    lines.append("  %-6s %5s %5s %7s %7s %7s %6s %5s" % ("ver", "n", "pv/v", "sp%", "iv%", "rv%", "pass", "drop"))
    for c in result["win_cohorts"]:
        if c["visitors"] < 10:
            continue
        lines.append("  %-6d %5d %5.2f %6.1f%% %6.1f%% %6.1f%% %6s %5d" % (
            c["major"], c["visitors"], c["pv_per_visitor"],
            100.0 * c["single_page_rate"], 100.0 * c["inter_vis_rate"],
            100.0 * c["return_rate"], str(c["pass"]), c["dropped_visitors"],
        ))

    if result["near_threshold_warnings"]:
        lines.append("\n临界翻转预警 (%d):" % len(result["near_threshold_warnings"]))
        for w in result["near_threshold_warnings"]:
            lines.append("  [WARN] %s %s: %s (threshold %s)" % (
                w["cohort"], w["type"], w["current"], w["threshold"]
            ))

    lines.append("\n%-12s %5s %5s %5s %5s %7s %6s %5s %5s %5s" % (
        "day", "UV(B)", "PV(B)", "剔UV", "UV(A)", "exR1R2", "clean", "bing", "baidu", "goog"
    ))
    for row in result["daily"]:
        label = row["day"] + ("" if row["closed"] else "*")
        lines.append("%-12s %5d %5d %5d %5d %7d %6d %5d %5d %5d" % (
            label, row["uv_b"], row["pv_b"], row["drop_uv_b"],
            row["uv_a"], row["uv_ex_r1r2"], row["uv_clean"],
            row["bing_uv_b"], row["baidu_uv_b"], row["google_uv_b"],
        ))
    lines.append("注：标 * 为未闭日（day >= as_of），已强制排除出下方所有窗口日均值。")

    lines.append("\n%-24s %4s %6s %6s %6s %7s %6s" % (
        "window (closed only)", "days", "UV(B)", "PV(B)", "UV(A)", "exR1R2", "clean"
    ))
    for w in result["windows"]:
        lines.append("%-24s %4d %6.1f %6.1f %6.1f %7.1f %6.1f" % (
            w["label"], w["closed_days"], w["uv_b"], w["pv_b"],
            w["uv_a"], w["uv_ex_r1r2"], w["uv_clean"],
        ))
    return "\n".join(lines)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="爱看盘真人访客统计（口径 B，只读）"
    )
    parser.add_argument(
        "--dir", dest="shard_dir", default=None,
        help="分片目录（默认 ANALYTICS_DIR 或 /opt/dsa-mp/analytics_shards）"
    )
    parser.add_argument(
        "--as-of", dest="as_of", default=None,
        help="截断与未闭日基准日 YYYY-MM-DD（默认 CST 当日；day>=as_of 排除出均值）"
    )
    parser.add_argument(
        "--json", dest="as_json", action="store_true",
        help="以 JSON 格式输出完整结果"
    )
    return parser.parse_args(argv)


def main(argv=None):
    _force_utf8_stdout()
    args = parse_args(argv)
    recs = load(args.shard_dir)
    result = compute_metrics(recs, as_of=args.as_of)
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_report(result))


if __name__ == "__main__":
    main()
