# KiCad 执行反馈与共享决策工作流验收（2026-12-01）

`kicad-apply-feedback` 将 KiCad 单主文件应用结果接回已有任务、建议验证清单和项目显式依赖图。它生成与 EasyEDA 同类的独立 `drawing-feedback` 记录，复用 `feedback.origin_review_targets`、`project.affected_objects` 与 `review_digest`；没有第二套 KiCad 决策模型。

## 使用方式

```powershell
python -B src/design_assist.py kicad-apply-feedback '<apply-plan.json>'
python -B src/design_assist.py kicad-apply-feedback '<apply-plan.json>' --snapshot '<after-capture/snapshot.json>'
python -B src/design_assist.py kicad-apply-trace '<apply-plan.json>'
```

未执行或失败的计划可不附快照，先生成检查现场、保留锁和复核来源的动作。成功应用后，对目标工程重新运行 `kicad-capture`，再以 `--snapshot` 绑定写后网表/ERC/DRC。反馈文件写入源码树外 `drawing-feedback/<apply-plan-sha256>/feedback-*.json`，`kicad-apply-trace.feedback_paths` 可发现它。

## 来源与证据边界

新建且绑定共享来源的 apply plan 现在归档 `decision-evidence/project.json` 和可选 `task.json` 原始字节，并把摘要绑定到应用计划。review/execute/trace 重核归档；项目 execution digest、具体 decision digest、任务原始 SHA256 和 recommendation digest 必须全部匹配。原任务后来改版或丢失时，反馈仍保留当时所选建议的 `validation`，同时报告来源失效。

旧 apply plan 保持兼容。它没有冻结来源时，只能在当前 project/task/hash 仍匹配的情况下还原原建议；不可读或漂移则明确报告 `origin_evidence_state=unavailable`。反馈不替换历史来源，也不推测原建议。没有绑定决策上下文的计划报告 `not_bound`。

写后快照必须满足：

- 成功应用且当前工程仍为 `matches_execution`。
- 快照属于同一个目标目录，工程/原理图/PCB 主文件及完整工程/本地库 inventory 与应用后的版本相同。
- 是执行之后取得的 `kicad-cli-and-pcbnew-temporary-copy` 磁盘采集，不能以 live 或导入 handoff 的历史快照替代。
- 原始 `netlist.xml`、`erc.json`、`drc.json` 的 SHA256 匹配，汇总与报告原件一致。
- candidate 带同版本的基线报告时计算逐 finding 的多重集差分；工具版本不同则基线比较保持未知。

反馈区分当前来源/目标漂移、执行状态、写后检查和工程验证。DRC warning/parity/ERC 与未连接项也会保留待复核。即使 CAD 反馈没有缺项，`engineering_verified=false`，视觉、机械、回流、热和原建议的实板验证仍独立进行。反馈从不修改任务选择、项目状态、approval、claim、执行结果或 CAD 文件。

## MIT 工程集成证据

输入仍为 `Mick3DIY/EasyPicoPCB`，MIT，commit `03c599030ffce004cf1bd5bb304d803c5797aa39`。这次使用 R9 支路补封装后的隔离副本，只布线 `Net-(D1-Pad1)`，再应用到新建样板副本、CLI 重采集并生成反馈；[支路到布线链路](kicad-route-acceptance-20261201.md)提供前置实现和范围。

| 验收项 | 结果 |
|---|---|
| 共享来源 | 同一 project/task/recommendation/decision；原文归档与哈希核对通过 |
| 应用与当前状态 | `applied_and_verified` / `matches_execution` |
| 原建议验证项 | 保留 `Verify source hashes, native candidate checks and post-apply CLI DRC` |
| 显式依赖复核 | decision → route-check → engineering-check → R9-check，4 个对象均保留需复核 |
| 未连接项 | 1→0，写后为 0 |
| DRC | 19 条既有 violation，2 error、17 warning，新增 0 |
| 一致性与 ERC | 81 条 parity、36 条 ERC，继续复核 |
| 共享原件 | project/task 字节保持，用户决定未改变 |
| 原隔离输入 | 完整工程 inventory 保持 |
| 反馈与 trace | trace 可发现新反馈；`needs_review=true`、`engineering_verified=false` |

外部记录：`easyeda-设计助手-data/kicad-release-validation/kicad-feedback-acceptance-20261201T060247Z-1c84701cf782/acceptance.json`。

acceptance SHA256：`627cd6ea69bb5df42169465147ff7ceef98a5e50b36de1ecc796a38e164febff`。

反馈 SHA256：`bb2813fef031fe4ff7443b0fe232ab1b63e8b8eadd9c6e1472d9f949dcd3caa4`。

项目 decision 和 apply approval 都是明确标记的 synthetic fixture，仅用于新建 MIT 隔离工程集成；不代表真实用户作出设计选择或认可应用到用户工程。

## 回归与缺口

新增 16 项磁盘反馈测试，另增加 live PCB IPC trace/feedback 的 mock editor、approval/result receipt、post-source 时间、save_state unknown、DRC 原始报告重算和磁盘基线绑定测试；本轮再增加 2 项 handoff feedback 测试，完整回归为 **522 tests / OK**；`compileall` 与 `diff --check` 通过。

live PCB 新增的单测覆盖 execution receipt、approval 原件哈希、执行后 live snapshot 的时间与 source hash、editor 内存执行和磁盘保存的区分（`document_saved=false`、`save_state=unknown`）、同一目标与磁盘 schematic/project/library inventory 的 DRC 前后摘要，以及原始 DRC 报告哈希重核和部分执行现场。

该路径的磁盘 candidate apply 已在 MIT 样板上集成；live PCB IPC 已有入口和 mock/unit 证据，但尚未完成真实 editor batch 的端到端样板验收。此前未闭合的 product/task handoff 反馈携带已补齐：`handoff --include-kicad-sources` 会按冻结 origin task 自动复制 KiCad `drawing-feedback`，导入时校验相对 manifest、SHA256、backend、plan/project 身份，并将其标记为历史 review evidence；它不授予写入权限，也不作为 live DRC 基线。通用多文件事务，以及 KiCad 10 不支持的原理图 live IPC 仍未覆盖。完整范围以[覆盖矩阵](kicad-equivalence.md)为准，不能把此验收解释为全部 CAD 能力等价。

## Handoff feedback 增量验收

新增 `test_kicad_handoff.py` 的两项验收覆盖：同一任务 origin 的 KiCad feedback 随 snapshot handoff 复制、搬动后导入并保持原始 SHA256；篡改 feedback 原件在导入前被拒绝。导入任务中的 `handoff_feedback` 只包含本机交接包路径和历史用途标记，不能直接喂给 KiCad 写入或 live DRC 入口。
