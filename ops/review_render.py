# -*- coding: utf-8 -*-
"""
review_render.py —— 纯函数层（不读 env、不发网络请求、不碰文件系统以外的副作用）

输入：T 快照路径（基准日，已收盘）+ D 快照路径（发布日，只用来取 ai.content 措辞）
输出：微信 HTML 字符串 + 元信息（标题、摘要、字段溯源表）

设计约束（来自 01/02/03 号文档）：
  1. 所有数字只来自 T 的 dashboard；D 的 ai.content 只能进「盘面随笔」块，
     且必须无数字、无禁用词、无方向判断词。
  2. weak_industries / up_count / down_count 字段不存在，禁止输出「领跌板块」「涨跌家数」。
  3. 全内联样式，不用 class/id/style 标签，表格用 HTML 属性定宽。
  4. Python 3.6.8 兼容：不用 date.fromisoformat、不用海象运算符、不用 dataclasses。

命令行：
  python3 review_render.py --t <T.json> --d <D.json> --out /tmp/x.html [--trace]
  python3 review_render.py --gate-survey --data-dir /opt/dsa-mp/data/daily_reviews
"""
from __future__ import print_function

import argparse
import datetime
import glob
import io
import json
import os
import re
import sys

# ---------------------------------------------------------------- 设计令牌

C_INK = "#1A1A1A"
C_BODY = "#3F3F3F"
C_MUTED = "#8A8A8A"
C_FOOT = "#9B9B9B"
C_UP = "#C0392B"
C_DOWN = "#1F7A4D"
C_FLAT = "#8A8A8A"
C_CARD = "#F7F8FA"
C_QUOTE = "#FBF7F5"
C_QUOTE_TX = "#5A4A44"
C_BORDER = "#E8E8E8"
C_DOTS = "#D8D8D8"

DISCLAIMER = u"⚠ 本文数据来自公开行情，只做市场状态记录，不构成任何投资建议。"

BANNED = [
    u"买入", u"卖出", u"加仓", u"减仓", u"目标价", u"建议持有", u"建议关注",
    u"可关注", u"布局", u"建仓", u"抄底", u"止损", u"止盈", u"仓位",
    u"必涨", u"稳赚", u"翻倍", u"牛股", u"黑马", u"推荐",
    u"涨跌家数", u"领跌板块",
]

# 方向判断词：出现在 ai 句子里就说明它在下结论，不能进正文
DIRECTION_WORDS = [
    u"或与", u"说明", u"意味", u"表明", u"具备持续性", u"延续", u"轮动",
    u"聚焦", u"偏暖", u"偏冷", u"谨慎", u"建议", u"关注", u"警惕",
    u"赚钱效应", u"风险", u"催化", u"值得", u"有望", u"预计", u"或将",
]

WEEK_CN = [u"周一", u"周二", u"周三", u"周四", u"周五", u"周六", u"周日"]


# ---------------------------------------------------------------- 去 AI 化改写层
# 2026-11-12 用户拍板：去 AI 化从「可选优化」升级为「发布前必经工序」
# （百家号 AI 检测自动扫描正文文本特征；规则生成的叙述段 + ai.content 借句都要过这道）。
# 边界：只动措辞，不动任何数字与数据卡片；不新增推荐词（合规由 BANNED 闸门兜底）；
# 数据底线不变（全部来自 dashboard 回溯，不虚构事实）；免责声明保留在文末。

AI_CONNECTORS = {
    u"值得注意的是": [u"有一点得说，", u"说白了，"],
    u"需要注意的是": [u"有一点得说，", u"说白了，"],
    u"综上所述": [u"总的看下来", u"把这些数放到一起看"],
    u"总体来看": [u"总的看下来", u"把今天的盘面扫一遍"],
    u"整体而言": [u"总的看下来", u"盘面扫下来"],
    u"需要指出": [u"有一点得说", u"得说一句"],
    u"不难发现": [u"能看出来", u"一眼能看出"],
    u"显而易见": [u"一眼能看出"],
    u"众所周知": [u"都知道"],
}


def _pick(options, seed):
    """确定性选词：同一 seed 永远选同一个，保证幂等与可测试（不用随机数）。"""
    import hashlib
    h = hashlib.md5(seed.encode("utf-8")).hexdigest()
    return options[int(h, 16) % len(options)]


def humanize(text, seed=u""):
    """去 AI 化改写：置换 AI 高频连接词/套话。

    纯函数、幂等（seed 决定选词）。不改任何数字——写完必须过
    「数字不变」断言与 gate 四字段交叉校验（gate 数字来自 dashboard，
    本函数不碰数字，所以 gate 结果不受影响，自测里有专项断言）。
    """
    if not text:
        return text
    out = text
    for phrase, options in AI_CONNECTORS.items():
        if phrase in out:
            picked = _pick(options, seed + u"|" + phrase)
            # 审计修复 2026-11-12：替换词自带逗号，原文「值得注意的是，」的逗号
            # 若不一起消费会产出「，，」双逗号进正文（11-05 型文件实测复现）。
            # 策略：连写 phrase + 可选后随逗号 → picked（picked 自带标点）。
            out = out.replace(phrase + u"，", picked)
            out = out.replace(phrase, picked)
    # 兜底：任何路径漏网的连续逗号/句号折叠为单个
    while u"，，" in out:
        out = out.replace(u"，，", u"，")
    while u"。。" in out:
        out = out.replace(u"。。", u"。")
    return out


# ---------------------------------------------------------------- 小工具

def _load(path):
    with io.open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _d(s):
    return datetime.datetime.strptime(s, "%Y-%m-%d")


def is_closed(db):
    """是否已收盘快照。

    唯一硬判据：market_updated_at >= "15:05"。
    ★ 不要用 market_status：实测 85 个文件里 complete 49 / partial 36，
      但 11-12 文件 market_status=complete 而 market_updated_at=11:08（盘中）。
    ★ 也不要用 market_phase：只有 11/85 个文件有，覆盖率不够。
    ★ 阈值取 15:05 而不是 15:00，避开收盘那几分钟数据还没落全的窗口。
    """
    if not isinstance(db, dict):
        return False
    upd = db.get("market_updated_at") or ""
    return len(upd) >= 5 and upd >= "15:05"


def fmt_pct(v):
    if v is None:
        return u"—"
    if abs(v) < 0.005:
        return u"0.00%"
    return u"%+.2f%%" % v


def fmt_pt(v):
    return u"—" if v is None else u"%.2f" % v


def col_of(v):
    if v is None or abs(v) < 0.005:
        return C_FLAT
    return C_UP if v > 0 else C_DOWN


def dir_word(v):
    if v is None or abs(v) < 0.005:
        return u"平"
    return u"涨" if v > 0 else u"跌"


def pct_plain(v):
    """不带符号的百分比，用于「涨 0.46%」这种句子里，避免出现「涨 +0.46%」。"""
    if v is None:
        return u"—"
    if abs(v) < 0.005:
        return u"0.00%"
    return u"%.2f%%" % abs(v)


def cn_date(s):
    """'2026-11-11' -> '11 月 11 日'"""
    dt = _d(s)
    return u"%d 月 %d 日" % (dt.month, dt.day)


def day_word(d_date, t_date):
    """文章里指代基准日的词：昨天 / 上周五 / 11 月 11 日"""
    dd, td = _d(d_date), _d(t_date)
    gap = (dd - td).days
    if gap <= 0:
        return cn_date(t_date)
    if gap == 1:
        return u"昨天"
    if gap == 3 and td.weekday() == 4:
        return u"上周五"
    return cn_date(t_date)


# ---------------------------------------------------------------- 一致性闸门

_NEG_CTX = re.compile(u"跌|下挫|回落|走弱|下探|下跌")


def signed_pcts(narr):
    """把叙述里所有百分比抽成带符号的数值。

    ★ 必须解析中文方向词：'下跌 0.82%' 里的数字是 0.82，符号在「跌」字上。
      只抽数字会把下跌日全部误判成不通过（实测 11-04 就是这样）。
    """
    out = []
    for m in re.finditer(u"(-?\\d+(?:\\.\\d+)?)\\s*%", narr or u""):
        raw = m.group(1)
        v = float(raw)
        if v == 0:
            out.append(0.0)
            continue
        if u"-" in raw:
            out.append(v)
            continue
        ctx = (narr or u"")[max(0, m.start() - 8):m.start()]
        out.append(-v if _NEG_CTX.search(ctx) else v)
    return out


def _count_mentioned(narr, word):
    m = re.search(word + u"[^。；\\n]{0,10}?(\\d+)\\s*家", narr or u"")
    return int(m.group(1)) if m else None


def limit_up_mentioned(narr):
    return _count_mentioned(narr, u"涨停")


def limit_down_mentioned(narr):
    return _count_mentioned(narr, u"跌停")


def index_point_mentioned(narr):
    """抽 ai 正文里的指数点位，如「收于 3680.64 点」「报 3688.05 点」。"""
    m = re.search(u"(?:收于|报|收在|报于)\\s*(\\d{3,5}(?:\\.\\d+)?)\\s*点", narr or u"")
    return float(m.group(1)) if m else None


def gate(narr, dash, generated_at=None):
    """闸门：ai.content 描述的到底是不是 T 这一天。

    返回 (status, detail)
      pass          同日同向，可引用措辞
      fail_pct      涨跌幅对不上 —— 上游污染，禁止引用
      fail_lu       涨停家数对不上 —— 上游污染，禁止引用
      non_overnight ★ ai.content 不是隔夜生成的（generated_at >= 09:30），
                    可能是盘中或盘后重写版，描述的是 D 当天，不是 T —— 禁止引用
      no_narr       没有 ai 内容（老文件）—— 正常降级
      unverifiable  有内容但没有百分比可校验 —— 保守降级

    ★ 时间钉（generated_at >= 09:30）判的是「这段正文描述 T 还是 D」，
      不是判数据对错；内容级三字段交叉校验判的是「正文和 dashboard 是不是同一天」。
      两者串联双保险，不是二选一。

    ★ 09:30 这个阈值不是拍脑袋定的，来自 A2 的因果（team-lead 2026-11-12 说明）：
      沈引之当天 11:18 把 server.py:3809 的缓存 TTL 从固定 86400 改成「收盘前 900 秒」，
      目的是让 15:35 能用收盘数据重算；副作用是收盘前每 15 分钟被那个每 5 分钟
      轮询的客户端触发一次重算，隔夜正文在 11:18 就被盘中正文冲掉了。
      即「修缓存锁死」这个动作，亲手把「D 的 ai 描述 T」从全天成立变成只在 07:20 成立。
      实测同一个 2026-11-12.json 至少被写 3 次：
        ai.generated_at  00:00:31 -> 11:18:34 -> 11:38:49
        涨停数           84       -> 49       -> 52
        market_updated_at 11:08  -> 11:40
      dashboard 自己也在盘中变，所以 T 必须硬钉 market_updated_at >= "15:05"，
      且 dry-run 一律用冻结夹具，不直接读线上文件。

    ★ generated_at 两个方向都会骗人（growth-analyst 实测）：
      11-06 生成于 04:22 但正文是 11-05 的数（当日实际 -1.1%/38/17）；
      11-09 生成于 00:03 但正文是 11-07 的数（当日实际 +0.32%/68/6）；
      11-11 生成于 01:11 但正文是 11-10 的数（当日实际 +0.46%/84/7）。
      所以时间戳只做审计留痕，有效性以内容级交叉校验为准。
      根因是「生成时点错位」，不是模型幻觉。
    """
    if generated_at:
        m = re.search(u"T(\d{2}):(\d{2})", generated_at)
        if m and (int(m.group(1)) * 60 + int(m.group(2))) >= 9 * 60 + 30:
            return "non_overnight", {"generated_at": generated_at}
    narr = (narr or u"").strip()
    if not narr:
        return "no_narr", {}
    idx = (dash.get("indices") or [{}])[0]
    tp, tl = idx.get("change_pct"), dash.get("limit_up_count")
    td, tpt = dash.get("limit_down_count"), idx.get("last")
    ps = signed_pcts(narr)
    if not ps:
        return "unverifiable", {"narr_pcts": []}
    hit = [p for p in ps if abs(p - tp) < 0.005]
    ln = limit_up_mentioned(narr)
    dn = limit_down_mentioned(narr)
    pt = index_point_mentioned(narr)
    detail = {"narr_pcts": ps[:6], "narr_limit_up": ln, "narr_limit_down": dn,
              "narr_point": pt, "t_pct": tp, "t_limit_up": tl,
              "t_limit_down": td, "t_point": tpt}
    if not hit:
        return "fail_pct", detail
    if ln is not None and ln != tl:
        return "fail_lu", detail
    # 内容级三字段交叉校验：抽到的字段必须对得上，没抽到的不罚
    if dn is not None and td is not None and dn != td:
        return "fail_ld", detail
    if pt is not None and tpt is not None and abs(pt - tpt) > 0.5:
        return "fail_point", detail
    detail["content_checks"] = {
        "limit_up": "ok" if ln is not None else "absent",
        "limit_down": "ok" if dn is not None else "absent",
        "index_point": "ok" if pt is not None else "absent",
    }
    return "pass", detail


def borrow_sentence(narr):
    """从 ai.content 里挑一句「纯措辞」：无数字、无禁用词、无方向判断词、8–40 字。"""
    if not narr:
        return None
    txt = re.sub(u"[#*>`]", u"", narr)
    txt = txt.replace(u"**", u"")
    for seg in re.split(u"[。；\\n]", txt):
        s = seg.strip().strip(u"：:，, ")
        if not (8 <= len(s) <= 40):
            continue
        if re.search(u"\\d", s):
            continue
        if any(w in s for w in BANNED):
            continue
        if any(w in s for w in DIRECTION_WORDS):
            continue
        return s
    return None


# ---------------------------------------------------------------- 历史统计

def _dedupe(rows):
    """周末文件是周五数据的原样复制，必须去重（81 个文件里 28 个是复制品）。"""
    out = []
    for r in rows:
        if out:
            p = out[-1]
            if (r["pct"] == p["pct"] and r["up"] == p["up"]
                    and r["dn"] == p["dn"]
                    and round(r["last"] or 0, 2) == round(p["last"] or 0, 2)):
                continue
        out.append(r)
    return out


def load_history(data_dir, end_date):
    """读取 <= end_date 的全部真实交易日，返回去重后的列表。"""
    rows = []
    for p in sorted(glob.glob(os.path.join(data_dir, "*.json"))):
        d = os.path.basename(p)[:10]
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", d) or d > end_date:
            continue
        try:
            j = _load(p)
        except Exception:
            continue
        db = j.get("dashboard") or {}
        idx = (db.get("indices") or [{}])[0]
        if idx.get("change_pct") is None:
            continue
        rows.append({"date": d, "pct": idx.get("change_pct"),
                     "up": db.get("limit_up_count"), "dn": db.get("limit_down_count"),
                     "last": idx.get("last")})
    return _dedupe(rows)


def _pctile(sorted_vals, v):
    n = sum(1 for x in sorted_vals if x <= v)
    return int(round(100.0 * n / len(sorted_vals))), n


def build_stats(hist, t_date):
    """涨停家数的历史位置。只统计 <= T 的交易日。"""
    ups = [r["up"] for r in hist if r.get("up") is not None]
    if len(ups) < 20:
        return None
    s = sorted(ups)
    n = len(s)
    cur = None
    for r in hist:
        if r["date"] == t_date:
            cur = r["up"]
    if cur is None:
        return None
    pctile, rank = _pctile(s, cur)
    hi = max(hist, key=lambda r: r["up"])
    lo = min(hist, key=lambda r: r["up"])
    return {
        "n": n,
        "median": s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) // 2,
        "p25": s[n // 4],
        "p75": s[(3 * n) // 4],
        "cur": cur,
        "rank": rank,
        "pctile": pctile,
        "hi": (hi["date"], hi["up"]),
        "lo": (lo["date"], lo["up"]),
    }


# ---------------------------------------------------------------- 结构计算

def limit_up_structure(lu):
    """按 tag 拆分涨停结构。tag ∈ limit10/limit20/limit30/st。"""
    st = {"limit10": 0, "limit20": 0, "limit30": 0, "st": 0, "other": 0}
    for x in lu or []:
        tag = x.get("tag") or "other"
        st[tag if tag in st else "other"] += 1
    total = sum(st.values())
    return st, total


def price_layers(lu):
    ps = [x.get("price") for x in lu or [] if x.get("price") is not None]
    if not ps:
        return None
    cheap = [x for x in lu if (x.get("price") or 0) < 5]
    rich = sorted([x for x in lu if x.get("price") is not None],
                  key=lambda x: -x["price"])[:5]
    return {"cheap_n": len(cheap), "total": len(ps),
            "cheap_pct": 100.0 * len(cheap) / len(ps), "rich": rich}


def st_share_of_limit_down(ld):
    n = len(ld or [])
    if n == 0:
        return 0, 0
    return sum(1 for x in ld if (x.get("tag") == "st")), n


# ---------------------------------------------------------------- HTML 片段

def _p(text, first=False):
    c = C_INK if first else C_BODY
    mb = u"22px" if first else u"20px"
    return (u'<p style="margin:0 0 %s;font-size:16px;line-height:1.75;color:%s;'
            u'letter-spacing:0.5px;">%s</p>' % (mb, c, text))


def _h(text):
    return (u'<p style="margin:34px 0 14px;font-size:18px;font-weight:700;'
            u'line-height:1.4;color:%s;letter-spacing:0.3px;">'
            u'<span style="display:inline-block;width:4px;height:16px;background:%s;'
            u'vertical-align:-2px;margin-right:8px;"></span>%s</p>' % (C_INK, C_UP, text))


def _dots():
    return (u'<p style="margin:26px 0;text-align:center;font-size:12px;line-height:1;'
            u'color:%s;letter-spacing:8px;">· · ·</p>' % C_DOTS)


def _strong(v, color=None):
    return u'<strong style="color:%s;">%s</strong>' % (color or C_UP, v)


def _card3(items):
    """三列指数卡。用 HTML width 属性定宽，微信对 style 百分比偶发不生效。"""
    tds = []
    for i, it in enumerate(items):
        br = u"" if i == len(items) - 1 else u"border-right:1px solid %s;" % C_BORDER
        c = col_of(it["pct"])
        tds.append(
            u'<td width="%d%%" style="padding:14px 0;text-align:center;%s">'
            u'<p style="margin:0 0 6px;font-size:12px;line-height:1.4;color:%s;">%s</p>'
            u'<p style="margin:0 0 4px;font-size:17px;font-weight:700;line-height:1.3;color:%s;">%s</p>'
            u'<p style="margin:0;font-size:13px;line-height:1.3;color:%s;">%s</p></td>'
            % (100 // len(items), br, C_MUTED, it["name"], c, fmt_pt(it["pt"]),
               c, fmt_pct(it["pct"])))
    return (u'<table style="width:100%%;table-layout:fixed;border-collapse:collapse;margin:4px 0 24px;'
            u'background:%s;border-radius:8px;"><tbody><tr>%s</tr></tbody></table>'
            % (C_CARD, u"".join(tds)))


def _card2(left, right):
    def cell(label, val, c, br):
        return (u'<td width="50%%" style="padding:16px 0;text-align:center;%s">'
                u'<p style="margin:0 0 6px;font-size:12px;line-height:1.4;color:%s;">%s</p>'
                u'<p style="margin:0;font-size:22px;font-weight:700;line-height:1.2;color:%s;">%s</p></td>'
                % (br, C_MUTED, label, c, val))
    return (u'<table style="width:100%%;table-layout:fixed;border-collapse:collapse;margin:4px 0 24px;'
            u'background:%s;border-radius:8px;"><tbody><tr>%s%s</tr></tbody></table>'
            % (C_CARD, cell(left[0], left[1], left[2], u"border-right:1px solid %s;" % C_BORDER),
               cell(right[0], right[1], right[2], u"")))


def _quote(html):
    return (u'<section style="margin:24px 0;padding:16px;background:%s;'
            u'border-left:3px solid %s;border-radius:0 6px 6px 0;">'
            u'<p style="margin:0;font-size:15px;line-height:1.7;color:%s;'
            u'letter-spacing:0.3px;">%s</p></section>' % (C_QUOTE, C_UP, C_QUOTE_TX, html))


def _num_item(n, body):
    return (u'<p style="margin:0 0 18px;font-size:16px;line-height:1.75;color:%s;'
            u'letter-spacing:0.5px;"><span style="color:%s;font-weight:700;">%d.</span> %s</p>'
            % (C_BODY, C_UP, n, body))


def _funnel(t_summary, t_call):
    return (u'<section style="margin:34px 0 0;padding:18px 16px;background:#F5F6F8;'
            u'border-radius:8px;">'
            u'<p style="margin:0 0 12px;font-size:15px;line-height:1.7;color:%s;'
            u'letter-spacing:0.3px;">%s</p>'
            u'<p style="margin:0;font-size:15px;line-height:1.7;color:%s;'
            u'letter-spacing:0.3px;">%s</p></section>'
            % (C_BODY, t_summary, C_INK, t_call))


def _disclaimer():
    return (u'<p style="margin:22px 0 0;font-size:12px;line-height:1.6;color:%s;">%s</p>'
            % (C_FOOT, DISCLAIMER))


# ---------------------------------------------------------------- 正文生成

def build_article(t_path, d_path, data_dir=None, link_base="https://aikanpan.top/review/"):
    T = _load(t_path)
    D = _load(d_path)
    dash = T.get("dashboard") or {}
    t_date = T.get("date") or os.path.basename(t_path)[:10]
    d_date = D.get("date") or os.path.basename(d_path)[:10]
    ai_meta = D.get("ai") or {}
    narr = (ai_meta.get("content") or u"").strip()

    idx = dash.get("indices") or []
    if len(idx) < 3:
        raise ValueError(u"A1 失败：indices 不足 3 条")
    sh, sz, cy = idx[0], idx[1], idx[2]
    up_n = dash.get("limit_up_count")
    dn_n = dash.get("limit_down_count")
    if not up_n or not is_closed(dash):
        raise ValueError(u"A2 失败：limit_up_count 为空或快照未收盘")

    lu = dash.get("limit_up") or []
    ld = dash.get("limit_down") or []
    si = dash.get("strong_industries") or []

    status, gdetail = gate(narr, dash, ai_meta.get("generated_at"))
    hist = []
    stats = None
    if data_dir:
        hist = load_history(data_dir, t_date)
        stats = build_stats(hist, t_date)

    st, lu_total = limit_up_structure(lu)
    pl = price_layers(lu)
    st_n, ld_n = st_share_of_limit_down(ld)
    nonzero = [x for x in ld if (x.get("pct") or 0) < -9.5 and x.get("tag") != "st"]

    trace = []
    # 所有派生数字也进溯源表：口径是「原字段 + 纯计算」，不引入外部数据
    for k, formula in [(u"limit10", u"count(tag=limit10)"),
                       (u"limit20", u"count(tag=limit20)"),
                       (u"limit30", u"count(tag=limit30)"),
                       (u"st", u"count(tag=st)")]:
        trace.append((u"涨停-%s" % k, st[k], u"dashboard.limit_up[].tag / %s" % formula))
    if pl:
        trace.append((u"5元以下涨停", pl["cheap_n"], u"dashboard.limit_up[].price < 5"))
        for x in pl["rich"][:4]:
            trace.append((u"高价涨停-%s" % x["name"], x["price"],
                          u"dashboard.limit_up[].price / .pct"))
    for x in ld[:6]:
        trace.append((u"跌停-%s" % x.get("name"), fmt_pct(x.get("pct")),
                      u"dashboard.limit_down[].pct / .tag"))
    trace.append((u"跌停中ST数", st_n, u"dashboard.limit_down[].tag / count(tag=st)"))
    for i, x in enumerate(si[:5]):
        trace.append((u"板块%d-%s" % (i + 1, x["name"]), fmt_pct(x.get("change_pct")),
                      u"dashboard.strong_industries[%d].name/.change_pct" % i))
    if stats:
        trace.append((u"中位数/分位", u"%s/%s/%s" % (stats["median"], stats["p25"], stats["p75"]),
                      u"daily_reviews/*.json 去重后 limit_up_count（<=T）"))
        trace.append((u"历史最高/最低", u"%s / %s" % (stats["hi"][1], stats["lo"][1]),
                      u"同上，max/min(limit_up_count)"))
    dw = day_word(d_date, t_date)

    def use(label, value, z):
        trace.append((label, value, z))
        return value

    # ---------------- 数据卡
    cards = _card3([{"name": sh["name"], "pt": use(u"上证点位", sh["last"], "dashboard.indices[0].last"),
                     "pct": use(u"上证涨跌幅", sh["change_pct"], "dashboard.indices[0].change_pct")},
                    {"name": sz["name"], "pt": use(u"深成点位", sz["last"], "dashboard.indices[1].last"),
                     "pct": use(u"深成涨跌幅", sz["change_pct"], "dashboard.indices[1].change_pct")},
                    {"name": cy["name"], "pt": use(u"创业点位", cy["last"], "dashboard.indices[2].last"),
                     "pct": use(u"创业涨跌幅", cy["change_pct"], "dashboard.indices[2].change_pct")}])
    cards += _card2((u"涨停家数", use(u"涨停家数", up_n, "dashboard.limit_up_count"), C_UP),
                    (u"跌停家数", use(u"跌停家数", dn_n, "dashboard.limit_down_count"), C_DOWN))

    # ---------------- 开篇
    lead = (u"%s先给三个数：上证指数 %s 点，%s %s；创业板指 %s 点，%s %s；"
            u"全市场涨停 %s 家，跌停 %s 家。"
            % (dw,
               _strong(fmt_pt(sh["last"]), col_of(sh["change_pct"])),
               dir_word(sh["change_pct"]), _strong(pct_plain(sh["change_pct"]), col_of(sh["change_pct"])),
               _strong(fmt_pt(cy["last"]), col_of(cy["change_pct"])),
               dir_word(cy["change_pct"]), _strong(pct_plain(cy["change_pct"]), col_of(cy["change_pct"])),
               _strong(up_n), _strong(dn_n, C_DOWN)))

    # ---------------- ① 指数
    gap = (cy["change_pct"] or 0) - (sh["change_pct"] or 0)
    sec1 = [u"%s收 %s 点，%s %s 点，%s %s。%s收 %s 点，%s %s。%s收 %s 点，%s %s。"
            % (sh["name"], fmt_pt(sh["last"]), dir_word(sh["change"]),
               u"%.2f" % abs(sh["change"]), dir_word(sh["change_pct"]), pct_plain(sh["change_pct"]),
               sz["name"], fmt_pt(sz["last"]), dir_word(sz["change_pct"]), pct_plain(sz["change_pct"]),
               cy["name"], fmt_pt(cy["last"]), dir_word(cy["change_pct"]), pct_plain(cy["change_pct"]))]
    if abs(gap) >= 0.3:
        sec1.append(u"三个指数里最强的是 %s（%s），最弱的是 %s（%s），两者差 %s 个百分点。"
                    u"这个差值的含义很直白：%s。"
                    % (cy["name"] if gap > 0 else sh["name"],
                       fmt_pct(max(cy["change_pct"], sh["change_pct"])),
                       sh["name"] if gap > 0 else cy["name"],
                       fmt_pct(min(cy["change_pct"], sh["change_pct"])),
                       u"%.2f" % abs(gap),
                       u"钱在成长股，不在权重股" if gap > 0 else u"钱在权重股，不在成长股"))
    else:
        sec1.append(u"三个指数的涨跌幅都挤在 %s 到 %s 之间，最大差 %s 个百分点。"
                    u"这种日子指数没有方向，判断不了任何东西，只能往结构里看。"
                    % (fmt_pct(min(sh["change_pct"], sz["change_pct"], cy["change_pct"])),
                       fmt_pct(max(sh["change_pct"], sz["change_pct"], cy["change_pct"])),
                       u"%.2f" % abs(gap)))

    # ---------------- ② 涨跌停
    ratio = (float(up_n) / dn_n) if dn_n else None
    sec2 = []
    if dn_n:
        sec2.append(u"涨停 %s 家，跌停 %s 家，比值 %s。"
                    % (_strong(up_n), _strong(dn_n, C_DOWN),
                       u"%.1f 比 1" % ratio if ratio else u"—"))
    else:
        sec2.append(u"涨停 %s 家，跌停 %s 家。零跌停的日子不多，先记下来。"
                    % (_strong(up_n), _strong(dn_n, C_DOWN)))
    if ld_n:
        names = u"、".join(u"%s %s" % (x.get("name"), fmt_pct(x.get("pct"))) for x in ld[:6])
        sec2.append(u"跌停那 %d 家是谁：%s。%d 家里 %d 家带 ST。"
                    % (ld_n, names, ld_n, st_n))
        if st_n * 2 >= ld_n:
            sec2.append(u"也就是说，当天的跌停不是普跌，是 ST 板块自己的事。"
                        u"真正跌 10%% 的非 ST 股只有 %d 家。这个结构比「跌停 %d 家」"
                        u"这个数字本身有用得多。" % (len(nonzero), ld_n))
        else:
            sec2.append(u"%d 家里只有 %d 家带 ST，剩下 %d 家是非 ST。"
                        u"这就不是 ST 的事了，是普遍的卖压——同样叫「跌停 %d 家」，"
                        u"和 ST 占多数的那种日子完全不是一回事。"
                        % (ld_n, st_n, ld_n - st_n, ld_n))

    # ---------------- ③ 涨停结构
    sec3 = []
    if lu_total:
        sec3.append(u"%d 家涨停按交易制度分类：主板（10%% 涨跌幅）%d 家，占 %.1f%%；"
                    u"创业板和科创板（20%%）%d 家；北交所（30%%）%d 家；ST 股 %d 家。"
                    % (lu_total, st["limit10"], 100.0 * st["limit10"] / lu_total,
                       st["limit20"], st["limit30"], st["st"]))
        if st["limit10"] * 10 >= lu_total * 8:
            sec3.append(u"主板占八成以上，说明这是「面宽」，不是靠几只 20cm 的高弹性票拉出来的。")
        elif st["limit10"] * 10 <= lu_total * 5:
            sec3.append(u"主板不到一半，双创和北交所占了多数，这是「弹性驱动」的结构，"
                        u"涨的时候快，回头也快。")
    if pl:
        sec3.append(u"再看价格：5 元以下涨停 %d 家，占 %.1f%%。最贵的那几只——%s。"
                    % (pl["cheap_n"], pl["cheap_pct"],
                       u"、".join(u"%s %s 元（%s）" % (x["name"], u"%.2f" % x["price"], fmt_pct(x["pct"]))
                                 for x in pl["rich"][:4])))
        if pl["cheap_pct"] >= 12 and pl["rich"] and (pl["rich"][0].get("price") or 0) >= 100:
            sec3.append(u"100 块以上的和 5 块以下的同时在涨，中间价格带反而没什么票。"
                        u"这是资金分层的典型形态。")
        elif pl["cheap_pct"] >= 20:
            sec3.append(u"低价股占了两成以上，通常出现在行情的中段——不是启动初期。")
        elif pl["cheap_pct"] <= 5:
            sec3.append(u"低价股几乎没有，涨停集中在中高价，说明这波是机构地盘，不是游资票。")

    # ---------------- ④ 板块
    sec4 = []
    if si:
        top5 = si[:5]
        all_neg = all((x.get("change_pct") or 0) < 0 for x in si)
        head = u"抗跌的是" if all_neg else u"领涨的是"
        sec4.append(u"%s%s。前五名：%s。"
                    % (head, _strong(top5[0]["name"], col_of(top5[0]["change_pct"])),
                       u"、".join(u"%s %s" % (x["name"], fmt_pct(x["change_pct"])) for x in top5)))
        d12 = (top5[0]["change_pct"] or 0) - (top5[1]["change_pct"] or 0) if len(top5) > 1 else 0
        if abs(d12) >= 2:
            sec4.append(u"第一名和第二名差 %s 个百分点，这是断层第一。单一主线，"
                        u"没有第二个方向接力。" % (u"%.2f" % abs(d12)))
        else:
            sec4.append(u"第一名和第二名只差 %s 个百分点，说明资金分散在几个方向上，"
                        u"没有形成唯一主线。" % (u"%.2f" % abs(d12)))
        if len(si) > 5:
            sec4.append(u"第五名 %s 只有 %s，第一名比它高 %s 个百分点。"
                        % (top5[4]["name"], fmt_pct(top5[4]["change_pct"]),
                           u"%.2f" % abs((top5[0]["change_pct"] or 0) - (top5[4]["change_pct"] or 0))))

    # ---------------- ⑤ 历史分位
    sec5 = []
    if stats:
        sec5.append(u"我拉了近 %d 个交易日的涨停家数：中位数 %d 家，25 分位 %d 家，"
                    u"75 分位 %d 家。" % (stats["n"], stats["median"], stats["p25"], stats["p75"]))
        rel = (u"正好压在 75 分位上" if stats["cur"] == stats["p75"]
               else (u"高于 75 分位" if stats["cur"] > stats["p75"]
                     else (u"低于 25 分位" if stats["cur"] < stats["p25"] else u"落在 25 到 75 分位之间")))
        sec5.append(u"今天的 %d 家%s，排在第 %d 位，%d 分位。最高是%s的 %d 家，"
                    u"最低是%s的 %d 家。"
                    % (stats["cur"], rel, stats["rank"], stats["pctile"],
                       cn_date(stats["hi"][0]), stats["hi"][1],
                       cn_date(stats["lo"][0]), stats["lo"][1]))
        # 找一个「指数与涨停背离」的历史例子，教读者别只看一个数
        div = None
        for r in reversed(hist):
            if r["date"] >= t_date:
                continue
            if r["pct"] is not None and r["pct"] >= 1.0 and r["up"] is not None and r["up"] <= stats["median"]:
                div = r
                break
        if div:
            sec5.append(u"顺带说一个反例：%s那天上证涨 %s，可涨停只有 %d 家，低于中位数。"
                        u"指数大涨、涨停极少，这是权重行情，钱都进了大票。"
                        u"所以「涨停家数」和「指数涨幅」这两个数经常是反的，"
                        u"看单个数字会判断错。" % (cn_date(div["date"]), fmt_pct(div["pct"]), div["up"]))

    # ---------------- ⑥ 明天盯三个数
    sec6 = [u"不预测方向，只列三个能算出来的观察项。"]
    th1 = stats["median"] if stats else 60
    sec6.append(u"涨停家数能不能站住 %s 家。今天是 %d 家%s。"
                % (_strong(u"%d" % th1), up_n,
                   u"，已经在中位数以上，掉下来就是情绪退潮" if up_n >= th1
                   else u"，本来就在中位数以下，站不上去说明还没回暖"))
    if si:
        sec6.append(u"%s还能不能排第一。今天 %s，第二名 %s %s，差 %s 个百分点。"
                    u"掉到第三名之后，主线就断了。"
                    % (si[0]["name"], fmt_pct(si[0]["change_pct"]),
                       si[1]["name"] if len(si) > 1 else u"—",
                       fmt_pct(si[1]["change_pct"]) if len(si) > 1 else u"—",
                       u"%.2f" % abs((si[0]["change_pct"] or 0) - (si[1]["change_pct"] or 0))
                       if len(si) > 1 else u"0"))
    elif pl:
        sec6.append(u"5 元以下的涨停还能不能占住两成。今天是 %d 家，占 %.1f%%。"
                    u"低价股一少，说明接力的钱在退。"
                    % (pl["cheap_n"], pl["cheap_pct"]))
    else:
        sec6.append(u"主板涨停能不能维持住 %d 家。今天是 %d 家。主板一缩，"
                    u"行情就只剩几只高弹性票在撑，那是另一种局面。"
                    % (st["limit10"], st["limit10"]))
    sec6.append(u"非 ST 跌停会不会变多。今天非 ST 跌停 %d 家（跌停 %d 家里 %d 家带 ST）。"
                u"这个数上到 5 家以上，性质就不一样了。"
                % (len(nonzero), ld_n, st_n))

    # ---------------- 收尾定性
    strong_flags = sum([1 if (sh["change_pct"] or 0) > 0 else 0,
                        1 if up_n >= th1 else 0,
                        1 if si and (si[0].get("change_pct") or 0) >= 2 else 0,
                        1 if st_n * 2 >= ld_n or ld_n == 0 else 0])
    if strong_flags >= 3:
        verdict = u"结构性偏强"
    elif strong_flags <= 1:
        verdict = u"结构性偏弱"
    else:
        verdict = u"方向没定"
    third = (u"主线%s" % si[0]["name"]) if si else (u"主板涨停 %d 家" % st["limit10"])
    tail = (u"上证 %s、涨停 %d 家、%s——三个数放一起，是「%s」，不是「全面转强」。"
            u"区别在：前者只有一条线有戏，后者是普遍性回暖。"
            % (fmt_pct(sh["change_pct"]), up_n, third, verdict))

    # ---------------- 盘面随笔（ai 措辞的唯一落点）
    # 借句前先过 humanize：ai.content 里的「值得注意的是」这类连接词被置换掉，
    # 否则 borrow_sentence 会把整句丢掉（DIRECTION_WORDS 含「值得」直接过滤）
    aside = None
    if status == "pass":
        s = borrow_sentence(humanize(narr, t_date + u"|borrow"))
        if s:
            aside = humanize(s, t_date + u"|aside")

    # ---------------- 作者视角短段（去 AI 化：一句话独立成段，数据有锚不虚构）
    view = None
    if stats:
        if stats["pctile"] >= 70:
            view = (u"说实话，我盯着这几个数的时候第一反应是「今天不冷」——"
                    u"涨停 %d 家，放在近 %d 个交易日里排得上号。" % (up_n, stats["n"]))
        elif stats["pctile"] <= 30:
            view = (u"说实话，这几个数扫下来第一感觉就是退潮没停——"
                    u"涨停 %d 家，在近 %d 个交易日里排得很靠后。" % (up_n, stats["n"]))
        else:
            view = (u"说实话，这几个数扫下来没什么戏剧性——涨停 %d 家，"
                    u"放在近 %d 个交易日里就是个中不溜的位置，看点全在结构里。"
                    % (up_n, stats["n"]))

    # ---------------- 拼装（动态编号：板块段可能整体缺失）
    CN = u"一二三四五六七八九十"

    def _plain(s):
        return re.sub(r"<[^>]+>", u"", s)

    if abs(gap) >= 0.3:
        h1 = u"指数：%s %s，%s %s" % (short_name(sh["name"]), fmt_pct(sh["change_pct"]),
                                     short_name(cy["name"]), fmt_pct(cy["change_pct"]))
    else:
        h1 = u"指数：三个指数挤在 %s 到 %s 之间" % (
            fmt_pct(min(sh["change_pct"], sz["change_pct"], cy["change_pct"])),
            fmt_pct(max(sh["change_pct"], sz["change_pct"], cy["change_pct"])))

    blocks = [[h1, sec1],
              [u"涨跌停：%d 比 %d" % (up_n, dn_n), sec2],
              [u"涨停拆开看：%d 家在主板" % st["limit10"], sec3]]
    if sec4:
        blocks.append([u"板块：%s %s" % (si[0]["name"], fmt_pct(si[0]["change_pct"])), sec4])
    if sec5:
        blocks.append([u"%d 家涨停算什么水平" % up_n, sec5])
    blocks.append([u"明天盯这三个数", sec6])

    # 字数兜底：降级日（无板块段、无 ai 措辞）容易掉到 1500 以下，用 5 日走势补
    fillers = []
    if len(hist) >= 5:
        last5 = [r for r in hist[-5:] if r.get("up") is not None]
        if len(last5) == 5:
            downs = all(last5[i]["up"] >= last5[i + 1]["up"] for i in range(4))
            fillers.append(u"最近 5 个交易日的涨停家数是 %s。%s"
                           % (u" → ".join(u"%d" % r["up"] for r in last5),
                              u"一天下一个台阶，退潮是渐进的，不是一次砸下来。"
                              if downs else
                              u"上下摆动，没有单边趋势——这种时候单个数字最不可靠，要看三天的方向。"))
            base, tail5 = last5[0], last5[-1]
            if base.get("last") and tail5.get("last"):
                cum = 100.0 * (tail5["last"] / base["last"] - 1)
                same_dir = (cum > 0) == ((tail5["up"] or 0) >= (base["up"] or 0))
                fillers.append(u"这 5 天上证累计 %s，涨停从 %d 家变到 %d 家，跌停从 %d 家变到 %d 家。%s"
                               % (fmt_pct(cum), base["up"] or 0, tail5["up"] or 0,
                                  base["dn"] or 0, tail5["dn"] or 0,
                                  u"指数和涨停数同向，情绪跟着指数走，这种时候看指数就够了。"
                                  if same_dir else
                                  u"指数和涨停数不同向——指数涨了但涨停没跟上（或者反过来），"
                                  u"这才是最该盯的那几天，单看指数会漏掉结构的变化。"))
            if lu_total:
                fillers.append(u"再把今天的 %d 家涨停按交易制度拆一遍：主板 %d 家、双创 %d 家、"
                               u"北交所 %d 家、ST %d 家，主板占 %.0f%%。"
                               u"主板占比越高，说明涨的面越宽；占比越低，越是少数高弹性票在撑。"
                               % (lu_total, st["limit10"], st["limit20"], st["limit30"], st["st"],
                                  100.0 * st["limit10"] / lu_total))

    def assemble(bl):
        out = [u'<section style="font-size:16px;color:%s;letter-spacing:0.5px;">' % C_BODY,
               _p(humanize(lead, t_date + u"|lead"), first=True), cards]
        if view:
            # 作者视角短段：一句话独立成段（去 AI 化的长短段交错）
            out.append(_p(view))
        for i, (h, ts) in enumerate(bl):
            out.append(_h(u"%s、%s" % (CN[i], h)))
            if h == u"明天盯这三个数":
                out.append(_p(humanize(ts[0], t_date + u"|" + h)))
                for j, t in enumerate(ts[1:], 1):
                    out.append(_num_item(j, t))
            else:
                for t in ts:
                    out.append(_p(humanize(t, t_date + u"|" + h)))
            if i == 1:
                out.append(_dots())
        out.append(_quote(humanize(tail, t_date + u"|tail")))
        if aside:
            out.append(_dots())
            out.append(_p(u"%s，盘面上还有一句话值得记下来：%s。"
                          % (dw, humanize(aside, t_date + u"|aside").rstrip(u"。"))))
        out.append(_funnel(
            u"这几组数（三大指数、涨跌停家数、板块强弱%s）我全放在站上了，逐日可查、可自己对。"
            % (u"、近 %d 个交易日的涨停分位" % stats["n"] if stats else u""),
            u"想看 %s 完整涨停名单和板块明细，%s。"
            % (cn_date(t_date), _strong(u"点下方「阅读原文」"))))
        out.append(_disclaimer())
        out.append(u"</section>")
        return u"".join(out)

    html = assemble(blocks)
    fi = 0
    while len(_plain(html)) < 1500 and fi < len(fillers):
        hit = [k for k, b in enumerate(blocks) if u"算什么水平" in b[0]]
        if hit:
            blocks[hit[0]][1].append(fillers[fi])
        else:
            blocks.insert(len(blocks) - 1, [u"%d 家涨停算什么水平" % up_n, [fillers[fi]]])
        html = assemble(blocks)
        fi += 1

    titles = make_titles(sh, cy, up_n, dn_n, st, si, pl)
    meta = {
        "t_date": t_date, "d_date": d_date, "day_word": dw,
        "gate": status, "gate_detail": gdetail,
        "narr_chars": len(narr), "aside": aside,
        "stats": stats, "chars": len(re.sub(r"<[^>]+>", u"", html)),
        "trace": trace,
        "title": titles[0],
        "title_alt": titles,
        "digest": make_digest(sh, cy, up_n, dn_n, st_n, ld_n, si, stats),
        "source_url": make_source_url(link_base, t_date),
    }
    return html, meta


def make_source_url(link_base, t_date, campaign=None, column="review"):
    """阅读原文落地页（team-lead 2026-11-12 定稿，不再来回）。

    ★ 归因只用 utm 三参数（src/lib/analytics.ts:34-37 原生采集）。
      path 不含 query，'?from=wechat' / '?src=mp' 一律不被记录。
    ★ campaign 按篇/按栏目，不用固定 daily：
        review  -> review_<T>
        lesson  -> lesson_<主题>
        weekly  -> weekly_<周>
      理由：周六新手课、周日一周回顾的「阅读原文」不落在 /review/<日期>/ 路径上，
      按 path 归因会整段丢数据；campaign 全渠道统一，覆盖面更宽。
    ★ 所有变体必须带 utm_source=wechat —— 少带一个，那一类就不进日导流。
      这条是硬约束，函数在这里拼死，不给调用方漏掉的机会。
    ★ utm 不跨站内跳转持久化，只数落地页那一次；按篇拆分用 campaign，
      复盘页再拿 path 交叉验证。
    """
    if campaign is None:
        campaign = u"review_%s" % t_date
    return (u"%s%s/?utm_source=wechat&utm_medium=mp&utm_campaign=%s"
            % (link_base, t_date, campaign))


# ---------------------------------------------------------------- 标题 / 摘要

def short_name(n):
    """标题里省字用：上证指数→上证，创业板指→创业板。"""
    return (n or u"").replace(u"指数", u"").replace(u"指", u"")


def make_titles(sh, cy, up_n, dn_n, st, si, pl):
    """3 个候选。规则：数字 + 反差 + 不给结论。长度目标 16–26 字。"""
    t0 = si[0]["name"] if si else (u"主板 %d 家" % st["limit10"])
    sp = sh["change_pct"] or 0
    cp = cy["change_pct"] or 0
    s_sh, s_cy = short_name(sh["name"]), short_name(cy["name"])
    out = []
    if sp > 0.05:
        out.append(u"三大指数%s，涨停 %d 家，钱去了%s"
                   % (u"全红" if cp > 0 else u"分化", up_n, t0))
        out.append(u"%s涨 %s，%d 家涨停 %d 家在主板"
                   % (s_cy, fmt_pct(cp).replace(u"+", u""), up_n, st["limit10"]))
        out.append(u"A股复盘：%s涨 %s，%s涨 %s"
                   % (s_sh, fmt_pct(sp).replace(u"+", u""),
                      s_cy, fmt_pct(cp).replace(u"+", u"")))
    elif sp < -0.05:
        if dn_n > up_n:
            out.append(u"%s跌 %s，跌停 %d 家反超涨停 %d 家"
                       % (s_sh, fmt_pct(sp).replace(u"-", u""), dn_n, up_n))
        else:
            out.append(u"%s跌 %s，涨停 %d 家跌停 %d 家"
                       % (s_sh, fmt_pct(sp).replace(u"-", u""), up_n, dn_n))
        out.append(u"%s跌 %s：%d 家跌停，主线是%s"
                   % (s_cy, fmt_pct(cp).replace(u"-", u""), dn_n, t0))
        out.append(u"指数回落，涨停 %d 家：这一天的主线是%s" % (up_n, t0))
    else:
        max_abs = max(abs(sp), abs(cp), abs(cy["change_pct"] or 0))
        out.append(u"%s涨 %s，涨停 %d 家：指数不动，个股在动"
                   % (s_sh, fmt_pct(sp).replace(u"+", u""), up_n))
        out.append(u"三大指数涨跌都在 %s 以内，涨停 %d 家说明什么"
                   % (u"%.1f%%" % max_abs, up_n))
        out.append(u"涨停 %d 家、跌停 %d 家，方向还没定" % (up_n, dn_n))
    return out


def make_digest(sh, cy, up_n, dn_n, st_n, ld_n, si, stats):
    head = (u"%s %s、%s %s，涨停 %d 家跌停 %d 家。"
            % (sh["name"], fmt_pct(sh["change_pct"]).replace(u"+", u""),
               cy["name"], fmt_pct(cy["change_pct"]).replace(u"+", u""), up_n, dn_n))
    if stats:
        body = u"这个数在近 %d 个交易日里排 %d 分位" % (stats["n"], stats["pctile"])
    else:
        body = u"跌停 %d 家里 %d 家带 ST" % (ld_n, st_n)
    if si:
        body += u"，主线只有%s一条。" % si[0]["name"]
    else:
        body += u"。"
    d = head + body
    if len(d) > 54:
        d = head + (u"近 %d 日 %d 分位。" % (stats["n"], stats["pctile"]) if stats else u"")
    return d[:54]


# ---------------------------------------------------------------- 合规检查

def check_html(html):
    errs = []
    for bad, why in [(u"<style", u"style 标签会被微信剥离"),
                     (u"class=", u"class 会被剥离"),
                     (u"position:fixed", u"fixed 会错位"),
                     (u"float:", u"float 会错位"),
                     (u"background-image", u"背景图会被剥离")]:
        if bad in html:
            errs.append(why)
    for w in BANNED:
        if w in html:
            errs.append(u"禁用词/不存在字段：%s" % w)
    for m in re.finditer(r'https?://[^"\'<> ]+', html):
        u = m.group(0)
        # 站内链接 + 微信素材库图片域名是允许的，其余一律不许出现在正文
        if u.startswith(u"https://aikanpan.top"):
            continue
        if (u"mmbiz.qpic.cn" in u) or (u"mmbiz.qlogo.cn" in u):
            continue
        errs.append(u"正文出现非站内 URL：%s" % u)
    if DISCLAIMER not in html:
        errs.append(u"缺免责声明")
    if u"阅读原文" not in html:
        errs.append(u"缺「阅读原文」引导")
    return errs


# ---------------------------------------------------------------- 命令行

def _gate_survey(data_dir):
    files = sorted(glob.glob(os.path.join(data_dir, "*.json")))
    dates = [os.path.basename(p)[:10] for p in files]
    byd = {}
    for p, d in zip(files, dates):
        try:
            byd[d] = _load(p)
        except Exception:
            pass
    from collections import Counter
    c = Counter()
    for i in range(1, len(dates)):
        d, prev = dates[i], dates[i - 1]
        dash = (byd.get(prev) or {}).get("dashboard") or {}
        if not is_closed(dash) or not dash.get("indices"):
            continue
        am = (byd.get(d) or {}).get("ai") or {}
        st, det = gate(am.get("content"), dash, am.get("generated_at"))
        c[st] += 1
        if st in ("fail_pct", "fail_lu"):
            print(u"D=%s T=%s  实际 %s%% / %s 家  |  narr %s / %s 家  -> %s"
                  % (d, prev, det["t_pct"], det["t_limit_up"],
                     det["narr_pcts"], det["narr_limit_up"], st))
    print(u"汇总: %s" % dict(c))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--t")
    ap.add_argument("--d")
    ap.add_argument("--out")
    ap.add_argument("--data-dir", default="/opt/dsa-mp/data/daily_reviews")
    ap.add_argument("--trace", action="store_true")
    ap.add_argument("--gate-survey", action="store_true")
    a = ap.parse_args(argv)

    if a.gate_survey:
        _gate_survey(a.data_dir)
        return 0
    if not (a.t and a.d):
        print(u"需要 --t 和 --d")
        return 2

    html, meta = build_article(a.t, a.d, data_dir=a.data_dir)
    errs = check_html(html)

    print(u"基准日 T=%s  发布日 D=%s  指代=%s" % (meta["t_date"], meta["d_date"], meta["day_word"]))
    print(u"闸门: %s %s" % (meta["gate"], meta["gate_detail"] or ""))
    print(u"ai 措辞: %s" % (u"采用了「%s」" % meta["aside"] if meta["aside"] else u"未采用（纯规则生成）"))
    print(u"正文 %d 字（去标签）" % meta["chars"])
    print(u"标题: %s" % meta["title"])
    for i, t in enumerate(meta["title_alt"], 1):
        print(u"  候选%d (%d字): %s" % (i, len(t), t))
    print(u"摘要 (%d字): %s" % (len(meta["digest"]), meta["digest"]))
    print(u"阅读原文: %s" % meta["source_url"])
    if meta["stats"]:
        s = meta["stats"]
        print(u"分位: %d 个交易日, 中位 %d, p25 %d, p75 %d, 今日 %d 家 = 第 %d 位 / %d 分位"
              % (s["n"], s["median"], s["p25"], s["p75"], s["cur"], s["rank"], s["pctile"]))
    if a.trace:
        print(u"\n—— 字段溯源（正文每个数字 ← JSON 字段）——")
        for label, val, z in meta["trace"]:
            print(u"  %-10s %12s  <-  %s" % (label, val, z))
    if errs:
        print(u"\n[合规断言 未通过]")
        for e in errs:
            print(u"  ✗ %s" % e)
    else:
        print(u"\n[合规断言 A4 通过]")

    if a.out:
        with io.open(a.out, "w", encoding="utf-8") as f:
            f.write(html)
        print(u"HTML 已写入 %s (%d 字节)" % (a.out, len(html.encode("utf-8"))))
    return 0 if not errs else 7


if __name__ == "__main__":
    sys.exit(main())
