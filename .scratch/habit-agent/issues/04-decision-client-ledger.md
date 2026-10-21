# 04 决策客户端、账本与 D5/D6

Status: done
Type: task
Blocked by: 03

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现决策客户端：一个"提问"操作，输入状态和一组问题（Choice/Score/Noul），返回统一的答案。适配器：TypeSafe 后端（typesafe-sdk，固定 jev-1.14.0，ADR-0002）、Fake 后端（按脚本返回）。在后端外包一层按请求内容哈希的录制回放。实现决策点配置（模式、原语、阈值、帧）和按帧组装状态。实现 SQLite 账本，记录设计文档第 12 节的全部字段。把 D5（是否值得归纳）和 D6（新建/合并到 X/丢弃）接入技能工坊，作为第一个真实的 Jev 使用方；D6 判为"合并"时暂时记录意图，实际合并在 08 实现。

## Acceptance criteria

- [ ] 主入口 seam：Fake 决策后端对 D5 给出低概率时，轨迹不被归纳，账本里有这条 D5 记录且 passed 为 false
- [ ] 主入口 seam：D6 选中"丢弃"时不生成技能；概率低于阈值时默认新建并标记待复核
- [ ] 账本记录包含决策点、模式、后端、模型版本、状态摘要、问题与选项、概率、阈值、是否通过、耗时
- [ ] 状态按帧组装：未声明的字段不会出现在状态中，超长字段按声明截断
- [ ] 录制回放：同样的状态和问题第二次调用不经过后端
- [ ] TypeSafe 适配器有一条基于录制响应的契约测试和一条 `-m live` 冒烟测试

## Blocked by

- 03 技能脚本执行器、技能库与归纳入库（`03-executor-library-distill.md`）

## Comments

### 2026-10-21 Orchestrator 验收

- 实现者：worker w04（claude-opus-5-5）。
- 验收时 Orchestrator 补了一处：在 `pyproject.toml` 中显式声明 `pyyaml>=6`（之前靠 uvicorn[standard] 间接带入）。
- `make check` 由 Orchestrator 复跑通过：pytest 97 passed，4 条 live 测试被跳过。worker 已跑 `pytest -m live`，4 条全部通过。
- 真实环境验证（真实 DeepSeek 加真实 Jev，jev-1.14.0）：
  - 冷启动请求：D5 给出 yes 0.87，归纳出技能 v1 并入库。
  - 同类请求：D6 以 0.81 选择 `merge:<技能>`，结果为 `merge_pending`，技能库没有变化。
  - 账本写入 3 行，每次 Jev 调用耗时约 290 到 530 ms。
- 偏离与约定：
  - 技能库为空时不问 D6。实测发现库为空时 Jev 也会选"丢弃"，这样第一个技能永远学不到。
  - D6 的候选是全部启用技能。
  - 决策后端不可用时，按"新建并待复核"处理。
  - 决策点配置放在 `habit_agent/decision/decisions.yaml`。
  - 录制回放层不要用于演示服务（DESIGN 14.3 要求演示全部真实执行）。
- 留给后续 ticket：
  - **08**：Jev 对同类请求倾向选择 merge。在合并流程实现之前，同类请求不会产生新技能。
  - **11**：需要用账本校准 D6 的选项文本和阈值。
  - `request_id` 只在单个进程内唯一，跨进程时会重复。11 或 13 如果需要跨进程关联，要改成全局唯一的 ID。
