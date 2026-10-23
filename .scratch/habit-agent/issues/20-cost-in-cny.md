# 20 费用统一按人民币计：每条请求的费用、本场累计、评测与报告

Status: ready-for-agent
Type: task
Blocked by: 18

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

彩排中用户要求演示界面直接显示花了多少钱，并且全部统一成人民币。目前只有后台评测（回合 6）和正式报告按 `evals/pricing.py` 的**美元**单价表估算成本，演示界面的计量卡片只显示 token 和耗时。

DeepSeek 接口不返回金额，只返回 token（`prompt_tokens` 含缓存命中、`prompt_cache_hit_tokens`、`completion_tokens`），费用一律按单价表估算。

### 单价表改为人民币（元 / 百万 token）

- DeepSeek 用官方中文价格页的人民币价格（https://api-docs.deepseek.com/zh-cn/quick_start/pricing ，2026-10-23 查阅），**一律按高峰时段价**（保守，与现有口径一致；空闲时段是一半，不区分时段）：
  - `deepseek-flash`：输入缓存命中 0.04、输入缓存未命中 2、输出 8
  - `deepseek-v4-pro`：输入缓存命中 0.30、输入缓存未命中 9.0、输出 27.0
- Jev（TypeSafe）是美元计价：输入 0.042 美元 / 百万 token，输出不计费。按固定汇率换成人民币，**汇率默认 6.72**（2026-10-20 人民币中间价），放进配置（`Settings`，可用环境变量覆盖），单价表里保留美元原价和汇率，便于核对。
- 单价表的 `source` / 说明写清来源、查阅日期、高峰价、汇率。

### 演示界面

- 每条请求的「本次计量」加一张「费用」卡片：总额，副标题拆成大模型和 Jev 两项。命中快通道且有对照（慢通道参照）时，节省条除了 token、耗时，再加一条「费用」。
- 顶栏显示本场演示的累计费用（全部请求 + 技能工坊学习，学习单列一个数也可以），重置演示后清零。
- 技能工坊的学习费用：右侧"学习用了 X 秒、Y token（不计入单次成本）"处补上金额。
- 金额数量级很小（一条慢通道请求约 0.02 元，一次 Jev 调用不到 0.001 元），显示格式统一为 `¥` 加足够小数位（如不足 1 元保留 4 位小数），不要出现 `¥0.00`。
- 费用由后端按单价表算好，随事件下发（例如 `metrics_updated` 和 `forge_finished` 的 cost 里带人民币金额），前端不复制单价表。请求内的大模型 token 按 agent 模型计价、学习按 forge 模型计价，口径与评测报告一致（同一个计价函数）。

### 后台评测与报告

- 回合 6 评测面板、`report.json`、`report.md`、事件 schema 中所有美元金额改为人民币（字段名 `usd` → `cny` 等，`make gen-events` 重新生成前端事件类型），图表坐标轴 / 图例写"元"。
- 用新单价表从现有运行目录重新生成正式报告 `backend/evals/reports/default-20261022.{md,json}`（运行目录 `runtime/evals/default-formal-20261022`，用 `habit-agent eval report` 之类的离线重算，不重新调用模型）。

## Acceptance criteria

- [ ] 单价表为人民币，DeepSeek 两个模型的高峰价与上面一致；Jev 按配置的汇率（默认 6.72）从 0.042 美元换算；有单元测试固定换算
- [ ] 主入口 seam（Fake 后端）：一条慢通道请求、一条快通道命中请求，`metrics_updated` 的 cost 带人民币金额（大模型 / Jev / 合计），与单价表按 token 计算的结果一致；学习结束事件带学习费用
- [ ] 演示界面：计量卡片显示费用与拆分；命中时有费用节省条；顶栏累计费用含学习、重置后清零（前端 reducer / view 有测试）
- [ ] 评测面板、report.json、report.md 全部是人民币，代码中不再有美元金额字段（Jev 的美元原价与汇率除外）
- [ ] 正式报告已用新单价表离线重算并更新
- [ ] `make check` 通过

## Blocked by

- 18 冻结评测集、校准阈值、正式报告与彩排（`18-freeze-eval-calibrate-rehearse.md`）

## Comments
