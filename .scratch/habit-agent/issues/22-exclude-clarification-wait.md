# 22 计量扣除反问时等待用户回答的时间

Status: done
Type: bug
Blocked by: 18

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

彩排回合 4 发现（21 第 10 条）：单次成本里的端到端耗时 `total_ms` 是请求开始到结束的墙钟时间，包含了反问时等演示者输入回答的时间。回合 4 快通道显示 18.9 秒，其中约 18 秒是人在打字；对照的冷启动慢通道只有 4.6 秒，于是耗时节省条显示快通道"更慢"。用户判定这是计量 bug，演示前修复。

口径：**`total_ms` 只计 agent 自己的处理时间，不含等待用户的时间**；等待时间单独记录为新字段（如 `wait_ms`），界面上作为附注显示，不参与耗时对比、节省条和回本计算。

- 计量（`backend/habit_agent/metering.py`）：`Meter` 记录每次等待用户的时长（反问拿到回答时一并记录），`PerRequestCost` 新增等待字段，`total_ms` = 墙钟耗时 − 等待时长。旧数据（没有该字段的 `report.json` / 账本 / 运行目录）读回时等待记为 0。
- 等待发生的位置：快通道反问 `fast_path/fast_path.py` `_clarify_missing`、慢通道 `slow_path.py` `_ask_user`。如果还有其他请求内阻塞等人的地方（例如确认执行），同样处理。计时用注入的时钟。
- 事件：`CostData` 带上等待字段，`make gen-events` 重新生成前端类型。
- 演示界面：耗时卡片和节省条用扣除后的 `total_ms`；有等待时在耗时卡片的副标题（或类似位置）注明"另等待用户 X 秒"。
- 评测：评测里模拟用户即时回答，等待同样扣除（模拟用户如果调用模型，这段耗时也属于"用户"而不是 agent）。正式报告不重算（旧运行目录没有等待数据，影响很小），在报告说明或本 ticket 备注里写一句即可。

## Acceptance criteria

- [x] 主入口 seam（Fake 后端 + 假时钟）：一条需要反问的快通道请求、一条慢通道中反问的请求，`metrics_updated` 的 cost 中 `total_ms` 不含回答耗时，等待字段等于回答耗时；不反问的请求等待为 0
- [x] 旧格式的 cost（无等待字段）可以读回
- [x] 演示界面耗时卡片 / 节省条用扣除后的耗时，有等待时显示附注（前端 view 有测试）
- [x] `make check` 通过

## Blocked by

- 18 冻结评测集、校准阈值、正式报告与彩排（`18-freeze-eval-calibrate-rehearse.md`）

## Comments

验收（Orchestrator，2026-10-24，合入 3288d8a）：
- `PerRequestCost` 新增 `wait_ms`（默认 0，旧数据读回为 0）；`Meter.snapshot(wall_ms)` 中 `total_ms = wall_ms − wait_ms`。`agent.handle` 把回答方包成 `WaitMeteredResponder`，快通道 `_clarify_missing` 和慢通道 `_ask_user` 的等待都由它计时（用注入的时钟）；被取消或超时也算等待。请求内没有别的阻塞等人的地方。
- `CostData.wait_ms` 已加入事件 schema 并重新生成前端类型；界面耗时卡片在有等待时显示附注"另等待用户 X 秒"；节省条、结论条、评测和回本都用扣除后的 `total_ms`；CLI 的总耗时附上等待。
- 正式报告没有重算（旧运行目录读回时 `wait_ms = 0`；评测中模拟用户即时作答），`report.py` 的口径说明已注明。
- `make check` 在 main 上全绿（pytest 347 passed / 4 deselected，vitest 79 passed）。没有做浏览器自检，下次彩排回合 4 时看一眼耗时卡片。
