# 04 决策客户端、账本与 D5/D6

Status: ready-for-agent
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
