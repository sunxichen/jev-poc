# 09 S2 文档字段抽取场景

Status: ready-for-agent
Type: task
Blocked by: 05

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现 S2 场景：mock 合同文档目录、列文件、读文件、导出 CSV 的工具，事实提供器，参考解法，检查器，请求模板与参数采样器。技能脚本可以通过 sdk 对单份文档调用模型抽取字段，这类子调用经 Tool SDK 计量，流程顺序由脚本代码固定。多选字段列表按设计文档拆成多个 Noul。

## Acceptance criteria

- [ ] 主入口 seam：S2 冷启动走慢通道并归纳入库，之后同类请求快通道命中并通过检查器
- [ ] 技能脚本中的模型子调用出现在该请求的计量中
- [ ] 场景 seam：S2 检查器对参考解法判 pass、对缺字段或错值判 fail

## Blocked by

- 05 快通道命中（S1）（`05-fast-path-hit-s1.md`）

## Comments
