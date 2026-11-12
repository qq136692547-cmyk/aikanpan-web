#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""爱看盘每日推送核验与 SEO 健康巡检。

设计原则：
  1. 只读。绝不触发推送、绝不重推 URL、绝不修改 state.json / status.json。
  2. 不输出 token / AppSecret / 任何密钥。
  3. 正常时安静：只更新看板文件，不写 ALERTS。
  4. 异常或有新提交时才写 ALERTS.log，供人/Agent 读取。

部署：/opt/aikanpan-ops/bin/daily_check.py
定时：crontab 20 0 * * *  （北京时间 00:20）

兼容性：服务器 Python 3.6.8 —— 禁用 f-string 之外的 3.7+ 特性：
  - 不用 subprocess.run(capture_output=, text=)
  - 不用 datetime.fromisoformat
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))

STATE_FILE = "/var/lib/aikanpan-baidu-push/state.json"
STATUS_FILE = "/var/lib/aikanpan-seo/status.json"
DAILY_DIR = "/var/lib/aikanpan-seo/daily"
OUT_DIR = "/var/lib/aikanpan-seo/daily-check"
ALERTS_FILE = os.path.join(OUT_DIR, "ALERTS.log")

PUSH_TIMER = "aikanpan-baidu-push.timer"
SEO_TIMER = "aikanpan-seo-status.timer"
PUSH_SERVICE = "aikanpan-baidu-push.service"

# 基线（2026-11-12 实测），用于判断偏离
BASE_SITEMAP = 181
BASE_SUBMITTED = 181
STATIC_SHARE_BASE = 0.592  # 29/49

# 观测窗口：T0 = 2026-11-12 10:01:28 北京
OBSERVE_START = datetime(2026, 11, 12, 10, 1, 28)
OBSERVE_END = datetime(2026, 11, 22, 10, 1, 28)


def sh(cmd):
    """3.6 兼容的命令执行。"""
    proc = subprocess.Popen(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = proc.communicate()[0]
    return out.decode("utf-8", "replace").strip()


def load_json(path):
    try:
        with open(path, "r") as handle:
            return json.load(handle)
    except Exception as error:  # noqa: BLE001
        return {"__read_error__": str(error)}


def parse_iso_naive(text):
    """解析 '2026-11-11T16:10:13+00:00'，忽略时区（调用方自行按 UTC 理解）。"""
    if not text or not isinstance(text, str) or len(text) < 19:
        return None
    try:
        return datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")
    except Exception:  # noqa: BLE001
        return None


def check_timers(problems):
    result = {}
    for name in (PUSH_TIMER, SEO_TIMER):
        state = sh("systemctl is-active %s" % name) or "unknown"
        result[name] = state
        if state != "active":
            problems.append("定时器 %s 状态为 %s（应为 active）" % (name, state))
    return result


def check_push_service(problems):
    raw = sh(
        "systemctl show %s -p Result -p ExecMainStatus -p ExecMainExitTimestamp"
        % PUSH_SERVICE
    )
    info = {}
    for line in raw.splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            info[key.strip()] = value.strip()
    if info.get("Result") and info["Result"] != "success":
        problems.append("推送服务 Result=%s（应为 success）" % info["Result"])
    if info.get("ExecMainStatus") and info["ExecMainStatus"] != "0":
        problems.append("推送服务 ExecMainStatus=%s（应为 0）" % info["ExecMainStatus"])
    return info


def check_push_state(problems, now_utc):
    data = load_json(STATE_FILE)
    if "__read_error__" in data:
        problems.append("state.json 读取失败：%s" % data["__read_error__"])
        return {}

    submitted = data.get("submitted") or {}
    invalid = data.get("invalid") or {}
    last_result = data.get("last_result") or {}
    last_run = data.get("last_run")
    submitted_count = last_result.get("submitted_count")
    if isinstance(submitted_count, int) is False:
        submitted_count = 0

    parsed = parse_iso_naive(last_run)
    age_hours = None
    if parsed:
        age_hours = round((now_utc - parsed).total_seconds() / 3600.0, 1)
        if age_hours > 26:
            problems.append("推送上次执行是 %.1f 小时前（last_run=%s），00:10 那次可能没跑" % (age_hours, last_run))

    if last_result.get("status") and last_result["status"] != "complete":
        problems.append("上次推送 status=%s（应为 complete）" % last_result["status"])

    response = last_result.get("last_response") or {}
    http_status = response.get("_http_status")
    remain = response.get("remain")
    if isinstance(http_status, int) and http_status != 200:
        problems.append("百度返回 HTTP %s" % http_status)
    if isinstance(remain, int) and remain <= 0:
        problems.append("百度推送配额已用尽（remain=%s）" % remain)

    if len(invalid) > 0:
        problems.append("state.json 里有 %d 条 invalid 记录" % len(invalid))

    return {
        "last_run": last_run,
        "age_hours": age_hours,
        "submitted_count": submitted_count,
        "cumulative_submitted": len(submitted),
        "invalid": len(invalid),
        "remaining_pending": last_result.get("remaining_pending"),
        "http_status": http_status,
        "remain_quota": remain,
    }


def check_status_snapshot(problems):
    data = load_json(STATUS_FILE)
    if "__read_error__" in data:
        problems.append("status.json 读取失败：%s" % data["__read_error__"])
        return {}

    if data.get("healthy") is False:
        problems.append("status.json healthy=false（站点探针有失败）")

    checks = data.get("checks") or {}
    failed = []
    for name, item in checks.items():
        if isinstance(item, dict) and item.get("status") and item["status"] != 200:
            failed.append("%s=%s" % (name, item["status"]))
    if failed:
        problems.append("探针非 200：%s" % ", ".join(failed))

    sitemap_urls = data.get("sitemap_urls")
    if isinstance(sitemap_urls, int) and sitemap_urls != BASE_SITEMAP:
        # 不是错误，只是变化，记录下来
        pass

    return {
        "checked_at": data.get("checked_at"),
        "healthy": data.get("healthy"),
        "sitemap_urls": sitemap_urls,
        "baidu_submitted": data.get("baidu_submitted"),
        "baidu_pending": data.get("baidu_pending"),
        "failed_probes": failed,
    }


def read_recent_daily(days=3):
    """读最近 N 天的抓取归档。注意：某天的文件可能只是当日 08:30 的快照，不完整。"""
    if not os.path.isdir(DAILY_DIR):
        return [], ["归档目录不存在：%s" % DAILY_DIR]

    names = sorted([n for n in os.listdir(DAILY_DIR) if n.endswith(".json")])
    problems = []
    recent = []
    for name in names[-days:]:
        path = os.path.join(DAILY_DIR, name)
        data = load_json(path)
        if "__read_error__" in data:
            problems.append("归档 %s 读取失败" % name)
            continue
        counts = data.get("counts") or {}
        bursts = data.get("bursts") or {}
        total = counts.get("total") or 0
        content = counts.get("content") or 0
        static = counts.get("static") or 0
        share = round(float(static) / total, 3) if total else None
        recent.append({
            "date": data.get("date") or name.replace(".json", ""),
            "total": total,
            "home": counts.get("home") or 0,
            "static": static,
            "content": content,
            "static_share": share,
            "bursts": bursts.get("count"),
            "incomplete_hint": total < 5,
        })
    return recent, problems


def main():
    now_utc = datetime.utcnow()
    now_cst = now_utc.replace(tzinfo=timezone.utc).astimezone(CST)
    problems = []

    timers = check_timers(problems)
    service = check_push_service(problems)
    push = check_push_state(problems, now_utc)
    snapshot = check_status_snapshot(problems)
    recent, daily_problems = read_recent_daily()
    problems.extend(daily_problems)

    # 观测窗口专项
    observations = []
    in_window = OBSERVE_START <= now_cst.replace(tzinfo=None) <= OBSERVE_END
    if in_window:
        for item in recent:
            if item["content"] > 0:
                observations.append(
                    "★ 百度抓到内容页：%s 共 %d 次（该日总请求 %d）"
                    % (item["date"], item["content"], item["total"])
                )
            if item["static_share"] is not None and item["total"] >= 5 and item["static_share"] < 0.20:
                observations.append(
                    "静态占比降至 %.1f%%（基线 59.2%%）：%s，total=%d static=%d"
                    % (item["static_share"] * 100, item["date"], item["total"], item["static"])
                )

    # 汇总
    new_today = push.get("submitted_count") or 0
    ok = not problems
    pending = snapshot.get("baidu_pending")

    lines = []
    lines.append("检查时间：%s（北京）" % now_cst.strftime("%Y-%m-%d %H:%M:%S"))
    lines.append("结论：%s" % ("正常" if ok else "异常 %d 项" % len(problems)))
    lines.append("")
    lines.append("[定时器] " + " ".join("%s=%s" % (k, v) for k, v in sorted(timers.items())))
    lines.append(
        "[推送] last_run=%s（%.1f 小时前）本次提交=%s 累计=%s invalid=%s 剩余配额=%s"
        % (
            push.get("last_run"),
            push.get("age_hours") if push.get("age_hours") is not None else -1,
            push.get("submitted_count"),
            push.get("cumulative_submitted"),
            push.get("invalid"),
            push.get("remain_quota"),
        )
    )
    lines.append(
        "[站点] healthy=%s sitemap=%s 已提交=%s 待提交=%s 快照时间=%s"
        % (
            snapshot.get("healthy"),
            snapshot.get("sitemap_urls"),
            snapshot.get("baidu_submitted"),
            pending,
            snapshot.get("checked_at"),
        )
    )
    lines.append("[抓取] 最近 %d 天：" % len(recent))
    for item in recent:
        flag = " （该日文件为 08:30 快照，数据不全）" if item["incomplete_hint"] else ""
        share = "-" if item["static_share"] is None else ("%.0f%%" % (item["static_share"] * 100))
        lines.append(
            "    %s total=%d home=%d static=%d content=%d 静态占比=%s bursts=%s%s"
            % (
                item["date"],
                item["total"],
                item["home"],
                item["static"],
                item["content"],
                share,
                item["bursts"],
                flag,
            )
        )

    if observations:
        lines.append("")
        lines.append("[观测窗口信号]")
        for line in observations:
            lines.append("    " + line)

    if problems:
        lines.append("")
        lines.append("[异常明细]")
        for line in problems:
            lines.append("    - " + line)

    report = "\n".join(lines) + "\n"

    # 看板：每天覆盖写
    if not os.path.isdir(OUT_DIR):
        try:
            os.makedirs(OUT_DIR, 0o700)
        except Exception:  # noqa: BLE001
            pass
    board_path = os.path.join(OUT_DIR, now_cst.strftime("%Y-%m-%d") + ".txt")
    try:
        with open(board_path, "w") as handle:
            handle.write(report)
    except Exception as error:  # noqa: BLE001
        print("看板写入失败：%s" % error, file=sys.stderr)

    # 有异常 or 有新提交 or 有观测信号 → 追加 ALERTS
    if problems or new_today > 0 or observations:
        try:
            with open(ALERTS_FILE, "a") as handle:
                handle.write("=" * 60 + "\n")
                handle.write(report)
        except Exception as error:  # noqa: BLE001
            print("ALERTS 写入失败：%s" % error, file=sys.stderr)

    # 正常且无新增 → 只输出一行，保持安静
    if ok and new_today == 0 and not observations:
        print("正常 %s 提交=%s 待提交=%s healthy=%s"
              % (now_cst.strftime("%Y-%m-%d"), push.get("submitted_count"), pending, snapshot.get("healthy")))
        return 0

    print(report)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
