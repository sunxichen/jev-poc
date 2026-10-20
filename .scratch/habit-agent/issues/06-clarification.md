# 06 反问

Status: ready-for-agent
Type: task
Blocked by: 05

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

引入反问回答方接口，提供演示回答方（剧本预填或界面输入）和模拟用户（按评测集中的真实参数用自然语言作答）两个适配器。快通道缺少必填参数时按配置反问（默认）或以 param_missing 回退；反问回答拼接到原请求后只重新填参数，已选中的技能不变。慢通道获得反问工具，使用同一个回答方（ADR-0010）。发出 clarification_asked、clarification_answered 事件，计量中统计反问次数和多余反问。

## Acceptance criteria

- [ ] 主入口 seam：缺部门的 S1 请求触发一次反问，模拟用户回答后仍走快通道并通过检查器
- [ ] 主入口 seam：配置为 fallback 时，缺参数请求以 param_missing 回退
- [ ] 主入口 seam：技能库为空时，慢通道对缺参数请求调用反问工具，得到回答后完成任务
- [ ] 对不缺参数的请求发起的反问被计为多余反问

## Blocked by

- 05 快通道命中（S1）（`05-fast-path-hit-s1.md`）

## Comments
