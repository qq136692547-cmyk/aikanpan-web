#!/usr/bin/env python3
"""ops/visitor_metrics.py 口径 B 确定性单元测试（仅用 Python 3.6+ 标准库）。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import visitor_metrics as vm

X11_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
)
WIN_UA_FMT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/%d.0.0.0 Safari/537.36"
)


def make_rec(day, hour, visitor, event, ua=X11_UA, path="/market/",
             owner=False, ua_bot=False, referrer="", rec_id="r1", minute="10", second="00"):
    return {
        "id": rec_id,
        "ts": "%sT%s:%s:%s" % (day, hour, minute, second),
        "day": day,
        "visitor": visitor,
        "event": event,
        "path": path,
        "owner": owner,
        "ua_bot": ua_bot,
        "referrer": referrer,
        "ua": ua,
    }


def build_x11_continuous(n=60, day="2026-12-20"):
    """构造满足 c3b（活跃小时>=16）但 c3a=False（09/15<30%）的 X11 渲染器族。"""
    recs = []
    for i in range(n):
        hh = "%02d" % (i % 20)  # 均匀铺在 00..19 共 20 个小时 -> 每小时 5% >= 1%, 09+15 = 10% < 30%
        v = "x11_%03d" % i
        recs.append(make_rec(day, hh, v, "first_visit", rec_id="%s_fv" % v))
        recs.append(make_rec(day, hh, v, "page_view", rec_id="%s_pv" % v))
    return recs


def build_win_bots(major, n=40, day="2026-12-20"):
    ua = WIN_UA_FMT % major
    recs = []
    for i in range(n):
        v = "w%d_%03d" % (major, i)
        recs.append(make_rec(day, "14", v, "first_visit", ua=ua, rec_id="%s_fv" % v))
        recs.append(make_rec(day, "14", v, "page_view", ua=ua, rec_id="%s_pv" % v))
    return recs


class TestCaliberB(unittest.TestCase):
    def test_base_keep_filters(self):
        self.assertFalse(vm.base_keep(make_rec("2026-12-20", "10", "v1", "page_view", owner=True)))
        self.assertFalse(vm.base_keep(make_rec("2026-12-20", "10", "v2", "page_view", ua_bot=True)))
        self.assertFalse(vm.base_keep(make_rec("2026-12-20", "10", "v3", "page_view", path="/smoke/check")))
        self.assertFalse(vm.base_keep(make_rec("2026-12-20", "10", "v4", "page_view", path="/tests/a")))
        self.assertFalse(vm.base_keep(make_rec("2026-12-20", "10", "v5", "page_view", path="/__next")))
        self.assertTrue(vm.base_keep(make_rec("2026-12-20", "10", "v6", "page_view", path="/market/")))

    def test_x11_r2_b_fixes_dedup_drops_multipv_keeps_human(self):
        recs = build_x11_continuous(n=120, day="2026-12-20")
        # 1) §8① 漏剔样本：单日单事件无 first_visit -> 口径 B 必须剔除
        recs.append(make_rec("2026-12-20", "11", "x_nofv", "page_view", rec_id="x_nofv_1"))
        # 2) P1#5 定时多 PV 无交互爬虫：单日 10 PV + first_visit -> 口径 B 必须仍剔除
        recs.append(make_rec("2026-12-20", "09", "x_multipv_bot", "first_visit", rec_id="mp_fv"))
        for k in range(10):
            recs.append(make_rec("2026-12-20", "09", "x_multipv_bot", "page_view", rec_id="mp_%d" % k))
        # 3) 跨日真人
        recs.append(make_rec("2026-12-19", "10", "x_multiday", "first_visit", rec_id="md_1"))
        recs.append(make_rec("2026-12-19", "10", "x_multiday", "page_view", rec_id="md_2"))
        recs.append(make_rec("2026-12-20", "10", "x_multiday", "return_visit", rec_id="md_3"))
        recs.append(make_rec("2026-12-20", "10", "x_multiday", "page_view", rec_id="md_4"))
        # 4) 有 return_visit 真人
        recs.append(make_rec("2026-12-20", "12", "x_rv", "return_visit", rec_id="rv_1"))
        recs.append(make_rec("2026-12-20", "12", "x_rv", "page_view", rec_id="rv_2"))
        # 5) 有交互真人（1 / 125 = 0.8% <= 1%，不触发整族翻盘且个体被保留）
        recs.append(make_rec("2026-12-20", "13", "x_inter", "first_visit", rec_id="in_1"))
        recs.append(make_rec("2026-12-20", "13", "x_inter", "page_view", rec_id="in_2"))
        recs.append(make_rec("2026-12-20", "13", "x_inter", "search_use", rec_id="in_3"))

        res = vm.compute_metrics(recs, as_of="2026-12-25")
        gate = res["x11_gate_b"]
        self.assertTrue(gate["pass"])
        self.assertFalse(gate["c3a_scheduled_peak"])
        self.assertTrue(gate["c3b_continuous_single_page"])
        # 120 + x_nofv + x_multipv_bot 全部剔除 = 122；保留 x_multiday + x_rv + x_inter = 3
        self.assertEqual(gate["dropped_visitors"], 122)
        d20 = [r for r in res["daily"] if r["day"] == "2026-12-20"][0]
        self.assertEqual(d20["uv_b"], 3)
        self.assertEqual(d20["drop_uv_b"], 122)
        # X11_B 没有 pv<=1 限制，所以剔除 PV = 120 + 1 + 10 = 131
        self.assertEqual(d20["drop_pv_b"], 131)

    def test_x11_r3_b_parallel_gate(self):
        # Case A: 仅 c3a（09/15 >= 30%）通过，活跃小时只有 2 个 -> pass=True
        recs_a = []
        for i in range(10):
            hh = "09" if i < 5 else "15"
            v = "p_%d" % i
            recs_a.append(make_rec("2026-12-20", hh, v, "first_visit", rec_id="%s_1" % v))
            recs_a.append(make_rec("2026-12-20", hh, v, "page_view", rec_id="%s_2" % v))
        res_a = vm.compute_metrics(recs_a, as_of="2026-12-25")
        self.assertTrue(res_a["x11_gate_b"]["c3a_scheduled_peak"])
        self.assertFalse(res_a["x11_gate_b"]["c3b_continuous_single_page"])
        self.assertTrue(res_a["x11_gate_b"]["pass"])
        self.assertEqual(res_a["x11_gate_b"]["dropped_visitors"], 10)

        # Case B: c3a=False 且 c3b=False（仅 10 人 < 50 且非 09/15） -> pass=False，整族保留
        recs_b = []
        for i in range(10):
            v = "q_%d" % i
            recs_b.append(make_rec("2026-12-20", "11", v, "first_visit", rec_id="%s_1" % v))
            recs_b.append(make_rec("2026-12-20", "11", v, "page_view", rec_id="%s_2" % v))
        res_b = vm.compute_metrics(recs_b, as_of="2026-12-25")
        self.assertFalse(res_b["x11_gate_b"]["pass"])
        self.assertEqual(res_b["x11_gate_b"]["dropped_visitors"], 0)

        # Case C: inter_vis_rate > 1% -> pass=False
        recs_c = build_x11_continuous(n=60, day="2026-12-20")
        recs_c.append(make_rec("2026-12-20", "10", "x11_000", "feature_use", rec_id="c_inter"))
        res_c = vm.compute_metrics(recs_c, as_of="2026-12-25")
        self.assertFalse(res_c["x11_gate_b"]["c1_low_interaction"])
        self.assertFalse(res_c["x11_gate_b"]["pass"])
        self.assertEqual(res_c["x11_gate_b"]["dropped_visitors"], 0)

    def test_win_chrome_w1_regex_w3_b_w2_b_and_warnings(self):
        # 严格正则匹配测试
        self.assertEqual(vm.w1_major(WIN_UA_FMT % 120), 120)
        self.assertEqual(vm.w1_major(WIN_UA_FMT % 154), 154)
        self.assertEqual(vm.w1_major(WIN_UA_FMT % 160), 160)
        self.assertIsNone(vm.w1_major(WIN_UA_FMT % 158 + " Edg/158.0.0.0"))
        self.assertIsNone(vm.w1_major(WIN_UA_FMT % 158 + " OPR/120.0.0.0"))
        self.assertIsNone(vm.w1_major(WIN_UA_FMT % 146 + " QQBrowser/22.5.7007.400"))
        self.assertIsNone(vm.w1_major(WIN_UA_FMT % 154 + " CCleaner/154.0.0.0"))
        self.assertIsNone(vm.w1_major(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/99.0.4844.51 Safari/537.36"
        ))

        recs = []
        # 未来版本 160：40 个单页机器 -> 过门禁；再混入 1 个单日 3 PV 真人与 1 个回访真人
        recs.extend(build_win_bots(160, n=40, day="2026-12-20"))
        ua160 = WIN_UA_FMT % 160
        for k in range(3):
            recs.append(make_rec("2026-12-20", "14", "w160_multi", "page_view", ua=ua160, rec_id="m_%d" % k))
        recs.append(make_rec("2026-12-20", "14", "w160_multi", "first_visit", ua=ua160, rec_id="m_fv"))
        recs.append(make_rec("2026-12-20", "14", "w160_ret", "return_visit", ua=ua160, rec_id="r_rv"))
        recs.append(make_rec("2026-12-20", "14", "w160_ret", "page_view", ua=ua160, rec_id="r_pv"))

        # 版本 158：仅 28 人（borderline，且 < 30 不剔）
        recs.extend(build_win_bots(158, n=28, day="2026-12-20"))

        # 版本 157：35 人但 3 人有交互（8.6% > 2%）-> 整族保留
        recs.extend(build_win_bots(157, n=35, day="2026-12-20"))
        ua157 = WIN_UA_FMT % 157
        for i in range(3):
            recs.append(make_rec("2026-12-20", "14", "w157_%03d" % i, "search_use", ua=ua157, rec_id="s157_%d" % i))

        res = vm.compute_metrics(recs, as_of="2026-12-25")
        by_ver = {c["major"]: c for c in res["win_cohorts"]}
        self.assertTrue(by_ver[160]["pass"])
        self.assertEqual(by_ver[160]["dropped_visitors"], 40)
        self.assertFalse(by_ver[158]["pass"])
        self.assertEqual(by_ver[158]["dropped_visitors"], 0)
        self.assertFalse(by_ver[157]["pass"])
        self.assertEqual(by_ver[157]["dropped_visitors"], 0)

        # W2_B 不变量：剔除 PV <= 剔除 UV
        d20 = [r for r in res["daily"] if r["day"] == "2026-12-20"][0]
        self.assertEqual(d20["drop_uv_b"], 40)
        self.assertLessEqual(d20["drop_pv_b"], d20["drop_uv_b"])

        # 临界告警：158 触发 size_borderline；160 的 rv=1/42=2.38%，再+2 即 3/44=6.8%>3% 触发 return_near_threshold
        warn_pairs = {(w["cohort"], w["type"]) for w in res["near_threshold_warnings"]}
        self.assertIn(("Win_Chrome_158.0.0.0", "size_borderline"), warn_pairs)
        self.assertIn(("Win_Chrome_160.0.0.0", "return_near_threshold"), warn_pairs)

    def test_primary_ua_deterministic_no_typeerror(self):
        recs = [
            {"id": None, "ts": "2026-12-20T10:00:00", "day": "2026-12-20",
             "visitor": "v_mix", "event": "first_visit", "path": "/", "ua": WIN_UA_FMT % 154},
            {"id": 123, "ts": "2026-12-20T10:00:01", "day": "2026-12-20",
             "visitor": "v_mix", "event": "page_view", "path": "/", "ua": WIN_UA_FMT % 158},
            {"id": "abc", "ts": "2026-12-20T10:00:02", "day": "2026-12-20",
             "visitor": "v_mix", "event": "page_view", "path": "/market/", "ua": X11_UA},
        ]
        res = vm.compute_metrics(recs, as_of="2026-12-25")
        # 只归属到最早的 Win 154 单族，X11 族计数应为 0
        self.assertEqual(res["x11_gate_b"]["family_visitors"], 0)
        by_ver = {c["major"]: c for c in res["win_cohorts"]}
        self.assertEqual(by_ver[154]["visitors"], 1)
        self.assertNotIn(158, by_ver)

    def test_as_of_cutoff_unclosed_exclusion_and_zero_uv_day(self):
        recs = []
        # 12-20 全部是 X11 机器（10 人在 09/15 触发 c3a）-> UV(B) == 0，但闭日必须保留
        for i in range(10):
            v = "z_%d" % i
            recs.append(make_rec("2026-12-20", "09", v, "first_visit", rec_id="%s_1" % v))
            recs.append(make_rec("2026-12-20", "09", v, "page_view", rec_id="%s_2" % v))
        # 12-19 有 2 名真人
        recs.append(make_rec("2026-12-19", "10", "h1", "page_view", ua="iPhone", rec_id="h1"))
        recs.append(make_rec("2026-12-19", "10", "h2", "page_view", ua="iPhone", rec_id="h2"))
        # 12-21 未闭日（day == as_of）有 50 名真人，不得进入均值
        for i in range(50):
            recs.append(make_rec("2026-12-21", "10", "u_%d" % i, "page_view", ua="iPhone", rec_id="u_%d" % i))
        # 12-22 未来记录（day > as_of）必须被完全截断
        recs.append(make_rec("2026-12-22", "10", "fut_1", "page_view", ua="iPhone", rec_id="fut_1"))

        res = vm.compute_metrics(recs, as_of="2026-12-21")
        days_out = [r["day"] for r in res["daily"]]
        self.assertEqual(days_out, ["2026-12-19", "2026-12-20", "2026-12-21"])
        by_day = {r["day"]: r for r in res["daily"]}
        self.assertTrue(by_day["2026-12-19"]["closed"])
        self.assertTrue(by_day["2026-12-20"]["closed"])
        self.assertEqual(by_day["2026-12-20"]["uv_b"], 0)
        self.assertFalse(by_day["2026-12-21"]["closed"])
        w6 = [w for w in res["windows"] if w["label"] == "第6周 12-14~12-20"][0]
        # 闭日 12-19 (2) + 12-20 (0) -> 2 天均值 1.0；未漏掉 0 UV 日，也未混入 12-21
        self.assertEqual(w6["closed_days"], 2)
        self.assertEqual(w6["uv_b"], 1.0)

    def test_legacy_columns_and_search_attribution(self):
        self.assertEqual(vm.classify_search_engine("https://cn.bing.com/search?q=a"), "bing")
        self.assertEqual(vm.classify_search_engine("https://m.baidu.com/from=1"), "baidu")
        self.assertEqual(vm.classify_search_engine("https://www.google.com.hk/"), "google")
        self.assertEqual(vm.classify_search_engine("https://www.google.de/"), "google")
        self.assertIsNone(vm.classify_search_engine("https://aikanpan.top/insights/google-bing"))
        self.assertIsNone(vm.classify_search_engine("https://google.example.com/"))
        self.assertIsNone(vm.classify_search_engine("not-a-url"))

        recs = []
        # 10 个 X11 机器（09 时触发旧 R3 c3a）
        for i in range(10):
            v = "lx_%d" % i
            recs.append(make_rec("2026-12-20", "09", v, "first_visit", rec_id="%s_1" % v))
            recs.append(make_rec("2026-12-20", "09", v, "page_view", rec_id="%s_2" % v))
        # 1 个 Win 152 多页真人：旧 clean 无条件剔除 Win 152，但口径 B 不剔多页（1 人未过 W3 门禁亦保留）
        recs.append(make_rec("2026-12-20", "10", "w152_bing", "first_visit", ua=WIN_UA_FMT % 152, rec_id="wb_1"))
        recs.append(make_rec("2026-12-20", "10", "w152_bing", "page_view", ua=WIN_UA_FMT % 152,
                             referrer="https://cn.bing.com/", rec_id="wb_2"))
        recs.append(make_rec("2026-12-20", "10", "w152_bing", "page_view", ua=WIN_UA_FMT % 152,
                             path="/stock/sh600519/", rec_id="wb_3"))
        # 1 个 Google 真人与 1 个站内假引用（不应命中）
        recs.append(make_rec("2026-12-20", "11", "g_real", "page_view", ua="iPhone",
                             referrer="https://www.google.com.hk/", rec_id="gr_1"))
        recs.append(make_rec("2026-12-20", "11", "fake_ref", "page_view", ua="iPhone",
                             referrer="https://google.example.com/", rec_id="fr_1"))

        res = vm.compute_metrics(recs, as_of="2026-12-25")
        d20 = [r for r in res["daily"] if r["day"] == "2026-12-20"][0]
        # 口径 B 保留 w152_bing + g_real + fake_ref = 3
        self.assertEqual(d20["uv_b"], 3)
        # 旧 clean 无条件剔 Win 152，故只有 g_real + fake_ref = 2
        self.assertEqual(d20["uv_clean"], 2)
        self.assertEqual(d20["uv_a"], 3)
        self.assertEqual(d20["uv_ex_r1r2"], 3)
        self.assertEqual(d20["bing_uv_b"], 1)
        self.assertEqual(d20["google_uv_b"], 1)
        self.assertEqual(d20["baidu_uv_b"], 0)
        self.assertLessEqual(d20["bing_uv_b"] + d20["google_uv_b"] + d20["baidu_uv_b"], d20["uv_b"])


if __name__ == "__main__":
    unittest.main()
