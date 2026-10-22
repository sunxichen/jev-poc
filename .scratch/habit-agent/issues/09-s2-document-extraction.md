# 09 S2 文档字段抽取场景

Status: done
Type: task
Blocked by: 05

## Parent

Parent: `.scratch/habit-agent/PRD.md`

## What to build

实现 S2 场景：mock 合同文档目录、列文件、读文件、导出 CSV 的工具，事实提供器，参考解法，检查器，请求模板与参数采样器。技能脚本可以通过 sdk 对单份文档调用模型抽取字段，这类子调用经 Tool SDK 计量，流程顺序由脚本代码固定。多选字段列表按设计文档拆成多个 Noul。

## Acceptance criteria

- [x] 主入口 seam：S2 冷启动走慢通道并归纳入库，之后同类请求快通道命中并通过检查器
- [x] 技能脚本中的模型子调用出现在该请求的计量中
- [x] 场景 seam：S2 检查器对参考解法判 pass、对缺字段或错值判 fail

## Blocked by

- 05 快通道命中（S1）（`05-fast-path-hit-s1.md`）

## Comments

验收（Orchestrator，2026-10-22，合入 1909ca1）：
- S2 场景 `scenarios/s2_documents/`：16 份散文体文档（contracts / archive / invoices），工具 list_files / read_file / write_csv（只读 + 产物，不声明副作用）；检查器按字段集合 + 逐行判卷，金额 0.05% 容差、日期与货币词归一化。
- 技能脚本模型子调用：`ToolHost` 注册 `llm` 工具（`sdk.llm(prompt=...)`），走宿主计量，计入该请求单次成本；重放验证的子调用计入技能工坊成本。新增 `ModelsConfig.script`（默认 deepseek-flash）。
- 多选字段：D3 的原语改为 `[choice, noul]`，多选枚举逐候选值一个 Noul；任一候选值落在没把握区间时整个参数交给 param_filler，避免静默漏字段。
- 评测注册：`scenarios/registry.py` 注册 s1/s2/s3，S2 实现 `draft_case`（normal / missing_param / precondition_unmet 用空组合 / trap 5 种），未实现 `dedup_key`（参数空间够大）。
- 真实运行（deepseek + jev-1.14.0）：两条冷启动后归纳出 `folder_doc_fields_to_table` v1，第三条换文件夹与文档类型 fast_hit 并判卷 pass。
- 合并时我解决了与 14 的冲突：`forge/distill_system_prompt.md` 同时保留 14 的“缺参数仍属于本技能 / 前置写至多一个”和 09 的“按步骤形状写、不写死取值、枚举列全、array 多选、sdk.llm”；`tests/support/harness.py` 两边字段都保留。复跑 `make check`：pytest 264 passed（4 live 跳过），vitest 36 passed，pyright 0 错误。
- 遗留：归纳偶尔返回空内容靠重试；慢通道能看到全部场景的工具；导出表可能多列（检查器宽松）；多选候选值多时 D3 输入 token 线性增长。
