#!/usr/bin/env python3
"""真人访客口径（A 口径）：按 visitor 去重，剔除 owner / ua_bot / 测试路径 / 渲染器族。

渲染器族（render-and-drop）判定 —— 三条必须同时满足，缺一不可：

  R1  UA 属族：ua 前缀 "Mozilla/5.0 (X11; Linux x86_64)" 且含 "Chrome/"
      （必要不充分条件；单靠 UA 会误伤真实 Linux 桌面用户）

  R2  个体零回访：该 visitor 在全库只出现在 1 天，当天有 first_visit，且全库无 return_visit

  R3  族级行为校验（不是逐 visitor，个体样本太小）：R1 族整体必须同时满足
        ① 交互事件数 == 0
           （feature_use / daily_workflow_click / search_use / upgrade_click /
             upgrade_exposure / order_create 全族合计为 0）
        ② 单页率 >= 90%（即 PV/visitor <= 1.6）
        ③ 定点双峰：09 时与 15 时两个整点的事件合计占全族 >= 30%
           （定时任务特征；真人对照族实测 15%）
      R3 任一条不通过 → 整族不剔。宁可少剔，不可错剔。

注意（2026-11-17 复盘）：先前版本把 R3③ 写成「24 小时均匀分布」，实测是本族里
ua_bot=True 的 HeadlessChrome/134 子集造成的假象；这些事件在口径 A 里本来就被
ua_bot 剔掉了。剩下非 bot 的 Chrome 族不是 24h 均匀，而是 09/15 定点双峰。
所以判据改成行为侧三条，不再引用小时均匀性。

只读：不改任何数据，只打印。
"""
import collections
import json
import os

SHARD_DIR = os.getenv("ANALYTICS_DIR", "/opt/dsa-mp/analytics_shards")
RENDER_UA_PREFIX = "Mozilla/5.0 (X11; Linux x86_64)"
INTERACTION_EVENTS = (
    "feature_use", "daily_workflow_click", "search_use",
    "upgrade_click", "upgrade_exposure", "order_create",
)
TEST_PREFIXES = ("/smoke", "/tests", "/__")
R3_MAX_PV_PER_VISITOR = 1.6
R3_MIN_PEAK_SHARE = 0.30


def load():
    recs = []
    for name in sorted(os.listdir(SHARD_DIR)):
        if not name.endswith(".jsonl"):
            continue
        with open(os.path.join(SHARD_DIR, name), encoding="utf-8") as f:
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


def select_renderers(recs):
    days = collections.defaultdict(set)
    fv = collections.Counter()
    rv = collections.Counter()
    uas = collections.defaultdict(set)
    for r in recs:
        if not base_keep(r):
            continue
        v = r.get("visitor")
        if not v:
            continue
        days[v].add(str(r.get("day") or ""))
        if r.get("event") == "first_visit":
            fv[v] += 1
        elif r.get("event") == "return_visit":
            rv[v] += 1
        uas[v].add(str(r.get("ua") or ""))

    fam = {v for v in days if any(r1(u) for u in uas[v])}
    ev = [r for r in recs if base_keep(r) and r.get("visitor") in fam]
    pv = [r for r in ev if r.get("event") == "page_view"]
    inter = sum(1 for r in ev if r.get("event") in INTERACTION_EVENTS)
    pv_per = len(pv) / len(fam) if fam else 0
    hours = collections.Counter(str(r.get("ts") or "")[11:13] for r in ev)
    peak = sum(c for h, c in hours.items() if h in ("09", "15"))
    peak_share = peak / len(ev) if ev else 0

    gate = {
        "family_visitors": len(fam),
        "family_events": len(ev),
        "interaction_events": inter,
        "pv_per_visitor": round(pv_per, 2),
        "peak_share_09_15": round(peak_share, 3),
        "c1_interaction_zero": inter == 0,
        "c2_single_page": pv_per <= R3_MAX_PV_PER_VISITOR,
        "c3_scheduled_peak": peak_share >= R3_MIN_PEAK_SHARE,
    }
    gate["pass"] = gate["c1_interaction_zero"] and gate["c2_single_page"] and gate["c3_scheduled_peak"]

    drop = set()
    if gate["pass"]:
        drop = {v for v in fam if len(days[v]) == 1 and fv[v] > 0 and rv[v] == 0}
    return drop, gate


def main():
    recs = load()
    drop, gate = select_renderers(recs)
    print("R3 族级校验:", json.dumps(gate, ensure_ascii=False))
    print("剔除渲染器族 visitor:", len(drop))
    uv = collections.defaultdict(set)
    pv_a = collections.Counter()
    pv_all = collections.Counter()
    uv_drop = collections.defaultdict(set)
    pv_drop = collections.Counter()
    for r in recs:
        if not base_keep(r) or r.get("event") != "page_view":
            continue
        d = str(r.get("day") or "")
        pv_all[d] += 1
        if r.get("visitor") not in drop:
            uv[d].add(r.get("visitor"))
            pv_a[d] += 1
        else:
            uv_drop[d].add(r.get("visitor"))
            pv_drop[d] += 1
    rows = []
    print(f"\n{'day':12s} {'UV(A)':>6s} {'PV(A)':>6s} {'剔UV':>5s} {'剔PV':>5s}")
    for d in sorted(x for x in uv if x >= "2026-10-30"):
        a = len(uv[d])
        rows.append((d, a, pv_a[d]))
        print(f"{d:12s} {a:6d} {pv_a[d]:6d} {len(uv_drop[d]):5d} {pv_drop[d]:5d}")

    def mean(a, b, i):
        s = [r[i] for r in rows if a <= r[0] <= b]
        return sum(s) / len(s) if s else 0.0

    print()
    for label, a, b in [
        ("基线 10-30~11-11 (13d)", "2026-10-30", "2026-11-11"),
        ("11-01~11-13 (13d)", "2026-11-01", "2026-11-13"),
        ("上周 11-03~11-09 (7d)", "2026-11-03", "2026-11-09"),
        ("本周 11-10~11-16 (7d)", "2026-11-10", "2026-11-16"),
    ]:
        print(f"{label:26s} UV均值 {mean(a,b,1):6.1f}   PV均值 {mean(a,b,2):6.1f}")


if __name__ == "__main__":
    main()
