# 17 入口裁剪（D7，可选开关）

Status: ready-for-agent
Type: task
Blocked by: 05, 14

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

为慢通道实现入口裁剪：工具输出超过阈值（默认 4000 字符）时按块切分，每块问 D7，yes 概率低于 0.30 的块存档，原位置留一行指针；慢通道获得取回工具。规则兜底：含 error、exception、traceback、fail 的行强制保留，完全重复的行由代码折叠，不调用 Jev。界面开关控制，默认关闭；计量能显示裁剪节省的 token。

## Acceptance criteria

- [ ] 主入口 seam：开启裁剪后，长工具输出中的无关块被替换为指针，含 error 的行保留，重复行被折叠
- [ ] 主入口 seam：慢通道调用取回工具能拿回存档内容
- [ ] 关闭开关时行为与未实现时完全一致
- [ ] 界面开关可用（手动验证）

## Blocked by

- 05 快通道命中（S1）（`05-fast-path-hit-s1.md`）
- 14 剧本驱动、反问交互、环境操作与开关（`14-demo-script-driven-rounds.md`）

## Comments
