# 17 入口裁剪（D7，可选开关）

Status: done
Type: task
Blocked by: 05, 14

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

为慢通道实现入口裁剪：工具输出超过阈值（默认 4000 字符）时按块切分，每块问 D7，yes 概率低于 0.30 的块存档，原位置留一行指针；慢通道获得取回工具。规则兜底：含 error、exception、traceback、fail 的行强制保留，完全重复的行由代码折叠，不调用 Jev。界面开关控制，默认关闭；计量能显示裁剪节省的 token。

## Acceptance criteria

- [x] 主入口 seam：开启裁剪后，长工具输出中的无关块被替换为指针，含 error 的行保留，重复行被折叠
- [x] 主入口 seam：慢通道调用取回工具能拿回存档内容
- [x] 关闭开关时行为与未实现时完全一致
- [x] 界面开关可用（手动验证）

## Blocked by

- 05 快通道命中（S1）（`05-fast-path-hit-s1.md`）
- 14 剧本驱动、反问交互、环境操作与开关（`14-demo-script-driven-rounds.md`）

## Comments

验收（Orchestrator，2026-10-22，合入 efff7b1）：
- `pruning.py`：工具输出超过 4000 字符才处理；JSON 先转成一行一个元素的文本视图；完全重复的行折叠；含 error / exception / traceback / fail（及中文错误 / 异常 / 失败）的行强制保留，不问 Jev；其余按 1200 字符切块问 D7，yes < 0.30 才存档，相邻存档块合并成一个指针 `[已存档 #blob_N …，可调用 expand(blob_N) 取回]`。存档在 traces 目录的 `context/<trace_id>/`；trace 记原始输出。
- 慢通道只在开关打开时多出 `expand` 工具和系统提示说明；开关关闭时不构造裁剪器，工具列表、提示、工具消息与未实现时完全一致（有测试锁住）。D7 的 mode 改为 active，是否提问由开关控制，shadow / off 语义照旧。
- 计量：新事件 `context_pruned`（原 / 裁后字符与估算 token、saved_tokens、存档段、折叠行数、强制保留行数），开关关闭时现有事件 payload 不变。界面顶栏“入口裁剪”开关可用，慢通道轮次和计量条显示少进上下文的 token；重置演示恢复为关闭。
- 手动验证（真实 Jev + DeepSeek，8020 / 5220）：默认阈值 0.30 下两个真实用例都没有块被移出（Jev 对无关块也给 yes 0.38–0.62），界面如实显示“原样保留”；临时把阈值调到 0.50 演示存档效果，约少进 1031 token，答案正确。截图 `.scratch/habit-agent/assets/pruning-{switch-on,kept-all,archived}.png`。
- Orchestrator rebase 到 244dbfe（含 15、16、19），event_schema.py 冲突保留两边（16 的 CheckData 与 17 的 ContextPrunedData），`make gen-events`；`make check` 全绿（pytest 328 passed / 4 deselected，vitest 71 passed，pyright 0 errors）。
- 遗留给 18：D7 阈值 0.30 在真实 Jev 上基本不移出任何块，需要用账本重新标定或改问法；D7 每块问一次 Jev，单次输出的 Jev 输入 token 可能多于省下的模型 token，只有输出很长或后续轮次多时才划算；expand 只在测试里验证过。
