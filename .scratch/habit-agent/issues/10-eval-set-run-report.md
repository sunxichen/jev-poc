# 10 评测集生成、评测运行与报告

Status: done
Type: task
Blocked by: 06, 08

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现评测集生成器：固定种子，按场景比例（默认 S1/S2/S3 = 20/15/15 交错）和用例类型比例（普通 64%、陷阱 16%、缺参数 10%、前置不满足 10%）采样，每个场景前两条为普通变体，可在指定位置插入环境变化，请求措辞由大模型改写后冻结为文件。实现评测运行：读取评测集，从空技能库开始逐条处理，在指定位置执行环境变化，由模拟用户回答反问，可开关快通道，支持 --repeat。实现评测报告：逐条明细（路径、回退原因、检查结果、token、耗时），汇总命中率、误匹配率、回退率、成功率、陷阱拒绝率、反问次数、多余反问、单次成本、总账、回本点，并与设计文档 2.3 节的目标对照。生成器读取已注册的全部场景，所以 S2、S3 就绪后会自动纳入。

## Acceptance criteria

- [x] 场景 seam：同一种子生成的评测集完全相同；比例与配置一致
- [x] 评测运行 seam：用 Fake 后端跑一个小评测集，报告中的命中率、误匹配率、陷阱拒绝率、总账、回本点与手算结果一致
- [x] 快通道组和基线组各自从空技能库开始，读同一份评测集
- [x] CLI 能生成评测集、运行两组、输出报告文件

## Blocked by

- 06 反问（`06-clarification.md`）
- 08 修复、棘轮与环境变化（`08-repair-ratchet-env-change.md`）

## Comments

### 验收记录（Orchestrator，2026-10-21）

- 实现：w10（Opus），commit `8500468`（rebase 到 07/13 之后，并接入 S3）。
- `make check`：ruff、pyright 0 errors，pytest 210 passed / 4 deselected，vitest 24 passed，前端构建通过。
- 验收标准：同种子同评测集、比例与配置一致（`test_eval_set.py`）；Fake 后端小评测的命中率、误匹配率、陷阱拒绝率、总账、回本点与测试中写死的手算值一致（`test_eval_run.py`）；两组各自从空技能库开始、读同一份评测集；CLI `habit-agent eval generate | run | report` 生成评测集、跑两组、写 `report.md` + `report.json`。
- 场景协议新增可选钩子 `EvalCaseSource.draft_case`、`SupportsDedupKey.dedup_key`，注册表 `scenarios/registry.py`（当前 s1、s3；S2 由 09 接入）。S3 每条用例在 `scenario_checkpoint` 初始快照中执行，用例之间不累积状态。
- 偏离：基线组同时关闭技能工坊；陷阱与前置不满足用例不判卷，只看路径；多余反问主口径按用例类型；评测集冻结在 `backend/evals/sets/`（样例 `s1-smoke.jsonl`）。

真实小评测（S1，10 条，含 1 次改名环境变化）发现：
1. 同类请求命中率 14.3%（目标 ≥ 60%）：归纳出的技能太窄（指标、格式写死），D6 每次判“新建”，10 条出现 4 个重叠技能，合并从未触发。→ 新建 ticket 19。
2. 误匹配 0%，陷阱拒绝 100%，成功率与基线持平（100%）。
3. 学习成本主导总账（快通道组 92% 耗时、96% 金额在技能工坊），10 条内未回本。
4. 缺参数用例：快通道 D1 判“都不匹配”，由慢通道 ask_user 处理；基线慢通道不问而是算出全部部门，S1 检查器判 pass（检查器对多给数据宽容，18 校准时注意）。
5. 前置不满足用例上的慢通道反问被计为多余反问，口径待 18 确认。
