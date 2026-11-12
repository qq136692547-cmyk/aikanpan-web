# server.py 改动记录 · 2026-11-12（A2 缓存相位分键 + A3 预热改点）

> 背景：`/opt/dsa-mp/server.py` **不在 git 仓库里**（后端独立部署，前端仓库是
> `aikanpan-web`），本次改动没有版本记录。本文件是唯一的改动凭据，与服务器上的
> 备份文件、md5 互为印证。
> 执行人：沈引之（seo-tech）。授权：主理人 2026-11-12，范围仅 A2 + A3，A1 明确否掉。

## 1. 改动对象与凭据

| 项 | 值 |
|---|---|
| 文件 | `/opt/dsa-mp/server.py`（后端单文件 FastAPI，systemd 单元 `dsa`） |
| 改动前 md5 | `ae85854700ca88314fa21036863e6f39`（295627 B，6739 行） |
| 改动后 md5 | `a9469636e0da368c54c92ccd3887bf9d`（300540 B，6837 行） |
| 回滚备份 | `/opt/dsa-mp/server.py.bak-20261112-111317`（md5 与改动前一致，已核对） |
| 部署时间 | 2026-11-12 11:18:22 CST（`ExecMainStartTimestamp`，MainPID 2635456） |
| 补丁留存 | `/root/server.py.a2a3.new`（改动后版本，md5 同上） |
| 运行解释器 | **`/opt/dsa-mp/.venv/bin/python` = Python 3.11.13** |

### ⚠ 解释器纠错（影响面大，记牢）

`server.py` 的运行解释器是 `.venv` 里的 **3.11.13**，不是系统 `python3` 的 3.6.8。
判据：`python3 -m py_compile /opt/dsa-mp/server.py` 在 3.6.8 下对**现网原文件**也报
`SyntaxError: future feature annotations is not defined`（第 27 行 `from __future__
import annotations` 是 3.7+），而原文件在线上跑了很久 → 3.6.8 不可能是运行时；
`systemctl cat dsa` 的 `ExecStart` 写明 `/opt/dsa-mp/.venv/bin/python -m uvicorn ...`。

**3.6.8 约束（无 `fromisoformat`、无海象、`requests` 不用 `json=`）只适用于走系统
`python3` 的脚本**：`seo_status.py` / `robots_effect.py` / `daily_check.py` /
`indexnow_submit.py` / `wechat_draft.py` / `style_metrics.py`。
对 `server.py` 的修改**不受**这些约束。

## 2. 改什么（5 处，行号为改动后新行号）

| # | 位置 | 改动 |
|---|---|---|
| E1 | 3787–3857 | 新增 4 个 helper：`_market_after_close()` / `_daily_review_data_ready(d)` / `_ai_review_cache_key(date, ready)` / `_ai_review_cache_ttl(ready)` |
| E2 | 3875–3880 | A2：`_daily_review_payload` 里缓存键带相位 `:live` / `:close`，TTL 分档 900 / 86400 |
| E3 | 3965–3968 | A2：启动预热 `_prewarm_ai_review` 拿不到 dashboard，退化为时钟代理相位 |
| E4 | 3992–4027 | A3：预热循环 15:05 → **15:35**；`for attempt in (1, 2)`，未就绪 `sleep 30*60` 后 16:05 重试；休市三项全零直接跳过、不落盘 |
| E5 | 4155–4162 | A3：`_review_status_payload` 的 `next_run` 展示口径同步 15:35；`cached` 字段改为两个相位都查 |

## 3. 为什么要相位分键（设计说明，写给以后要动这段的人）

**根因**：复盘页 AI 正文用的是上一交易日收盘数据（凌晨被外部客户端
`AikanpanIdeaPlugin/1.0` 每 5 分钟轮询提前生成），而页面数据卡片已是当天实时值，
自相矛盾。旧逻辑 `server.py:3809` 缓存 TTL 86400，凌晨生成的错位正文锁死一整天。

**为什么单纯改 TTL 不行**（方案评审时算过一遍，差点上线一个无效补丁）：

- `_cache_get(key, ttl)` 的判据是 `age > ttl 才算未命中`
- 11:08 写入的条目到 15:35 年龄 = 16,020 秒 < 86,400 → **照样命中**
- 即「收盘后把 TTL 拉长」挡不住「收盘前写入的旧条目」，改了等于没改

**解法**：缓存键按数据相位分成 `ai-review:<date>:live` 和 `ai-review:<date>:close`。
不是「让旧条目过期」，而是「让旧条目物理上碰不到新相位」——后者不存在时序依赖。
- 数据未落定 → `:live`，TTL 900（15 分钟可自愈）
- 数据已落定 → `:close`，TTL 86400（当天复用，不重复烧 token）

**落定判据 `_daily_review_data_ready(d)` 只看行情本身**：
1. `limit_up_count == 0` 且 `limit_down_count == 0` 且 `change_pct in (None, 0)` → 休市
2. `market_updated_at` 未到 15:00 → 未落定
3. **不用 `index.date` / `market_status`**：凌晨抓取时这两个字段已是当天日期，
   但价格还是上一交易日收盘（实测 2026-11-12 的 `index.date=2026-11-12`，
   `last=3680.64` 是 11-11 收盘价），用它们判断会把错位数据当新数据。

## 4. 测试抓出的 bug（教训）

`market_updated_at` 取值有 `"11:12"` 也可能有 `"2026-11-12 15:02:11"` 两种形态。
第一版判据用 `updated[-5:] < "15:00"`，后者切出 `":02:11"`，字符串比较把
**已落定判成未落定**。线上表现会是「15:35 不重算」，而且极易误判成
「缓存没生效」去查错方向。改为正则 `re.search(r"(\d{1,2}):(\d{2})", ...)` 后过。
**验证方式**：把 4 个真实函数从补丁文件里 AST 抽出直接执行（非重写），
10 条断言全绿（旧方案命中复现 / 相位切换重算 / 15 分钟内复用 / 6 种 ready 判定）。

## 5. 部署验收（命令输出，非推断）

```
systemctl is-active dsa          = active
health loopback                  http=200  time=0.002310s
health public                    http=200  time=0.054052s
review-status                    {"next_run":"2026-11-12T15:35:00","last_success_at":"2026-11-12T11:18:34","last_error":"","cached":true}
```
`next_run` 打出 15:35（旧代码是 15:05）→ 新代码确实在跑。

**15:35 验证基线（改动前）**：`ai.generated_at = 2026-11-12T11:18:34`、
`dashboard.index.last = 3687.34`、`market_updated_at = 11:18`。
验证判据：`generated_at` 必须变成 15:35 之后；`last` 应接近收盘价。
（当日 AI 正文无 3xxx 点位数字，点位比对不适用。）
未通过则按第 6 节回滚。

## 6. 回滚（一条命令，30 秒）

```bash
cp /opt/dsa-mp/server.py.bak-20261112-111317 /opt/dsa-mp/.server.py.rb \
  && mv /opt/dsa-mp/.server.py.rb /opt/dsa-mp/server.py \
  && systemctl restart dsa && sleep 6 \
  && curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/api/v1/health
```

## 7. 已知未修边界（已决定暂缓，不是没发现）

1. **访客触发路径仍会写快照**：休市日访客仍会看到「基于上一交易日数据、标当日
   日期」的内容。预热路径已按「三项全零 → 跳过、不落盘」堵住，访客路径
   （`_daily_review_payload` 里的 `_save_daily_review_snapshot`）是既有逻辑，
   本轮不动（主理人 2026-11-12 拍板：今天已改两处跨端，风险不叠加，周一再评估）。
2. 历史快照里 20 份错位正文**不重生成**（禁令）。
3. `ai.content` 措辞风格未动；前端未动；A1（收盘前返回 503）未做。
