# 06 反问

Status: done
Type: task
Blocked by: 05

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

引入反问回答方接口，提供演示回答方（剧本预填或界面输入）和模拟用户（按评测集中的真实参数用自然语言作答）两个适配器。快通道缺少必填参数时按配置反问（默认）或以 param_missing 回退；反问回答拼接到原请求后只重新填参数，已选中的技能不变。慢通道获得反问工具，使用同一个回答方（ADR-0010）。发出 clarification_asked、clarification_answered 事件，计量中统计反问次数和多余反问。

## Acceptance criteria

- [x] 主入口 seam：缺部门的 S1 请求触发一次反问，模拟用户回答后仍走快通道并通过检查器
- [x] 主入口 seam：配置为 fallback 时，缺参数请求以 param_missing 回退
- [x] 主入口 seam：技能库为空时，慢通道对缺参数请求调用反问工具，得到回答后完成任务
- [x] 对不缺参数的请求发起的反问被计为多余反问

## Blocked by

- 05 快通道命中（S1）（`05-fast-path-hit-s1.md`）

## Comments

### 验收记录（Orchestrator，2026-10-21）

- 实现：w06（deepseek-v4.1-flash），commit `4b44548`（rebase 到 08 之后，agent.py docstring 冲突已手工合并）。
- `make check`：138 passed（4 个 live 用例默认跳过），前端 4 passed，构建通过。
- 四条验收标准均有主入口 seam 测试覆盖（`tests/test_clarification.py`）：缺部门反问后仍走快通道并过检查器；fallback 配置下以 param_missing 回退；空技能库时慢通道调用 ask_user 完成任务；不缺参数时的反问计为多余反问。
- 新增 `clarification.py`：`ClarificationResponder` 接口 + 剧本/界面回答方、模拟用户回答方；事件 `clarification_asked`/`clarification_answered`；计量统计反问次数与多余反问。

已知风险（交给后续 ticket）：
1. 真实 Jev 手动验证：D1 把缺参数请求判为 none-of-the-above（把握 0.99），快通道反问在真实模型下实际触发不到。需调 D1 指令，或在 forge 归纳时把 when_to_use 写得更宽、把前置条件放进参数说明。影响 10 的缺参数用例和 14 的第 4 回合。
2. deepseek-flash 慢通道不爱调 ask_user，倾向直接猜参数；10/14 需要时考虑在慢通道系统提示里强调。
3. 归纳提示应说明技能脚本不能含 ask_user（反问只在宿主层发生）。
4. “多余反问”判定为启发式（看真实参数是否已在原请求中），评测解读时注意。


