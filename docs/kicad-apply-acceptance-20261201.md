# KiCad 候选应用层验收（2026-12-01）

## 目标

把已通过固定检查的 KiCad candidate 接到目标磁盘工程的受限执行层，同时继续复用项目的 task、recommendation、decision 和 project 记录。此次实现没有把 EasyEDA bridge 扩展成任意脚本执行器，也没有把候选检查结果当作用户认可。

## 实现

`src/easyeda_assist/kicad_apply.py` 提供受限应用和只读追踪入口：

```text
new-kicad-apply-plan
review-kicad-apply-plan
approve-kicad-apply-plan
execute-kicad-apply-plan
kicad-apply-trace
bind-kicad-plan-origin
```

共享执行记录由 `traceability.make_decision_context` / `validate_decision_context` 维护。

应用计划会重核 candidate manifest、candidate release、来源 plan 链、目标 `.kicad_pro`、完整工程/库 inventory 和单文件差异。可选的 `--decision-project`、`--task`、`--recommendation-id`、`--decision-id` 会绑定既有共享决策层；project execution digest 或来源变化会阻断复核。若 native plan 已绑定决策来源，应用计划必须继承同一份来源，不能替换成另一份。

native plan 可通过 `bind-kicad-plan-origin <plan.json> --decision-project <project.json> [--task <task.json> --recommendation-id <id> ... --decision-id <id> ...]` 创建新 revision。review 对 project、任务建议和被引用决策重新校验；批次子计划必须共享相同 decision context。live PCB IPC 在每个操作前再次核对该 context，计划中途失效时停止后续步骤并保留已完成操作。

candidate manifest 和执行结果携带 `decision_context`。执行记录归档计划/认可的原始字节与摘要，并以 `execution-receipt.json` 绑定结果。`kicad-apply-trace` 可在原 candidate 或原 project 删除/变更后检查历史执行、当前目标 inventory、共享来源状态和后续动作；它不把执行标记为工程验收通过。

执行门禁包括：

- 目标与来源工程同主名，且只允许一个已有 `.kicad_pcb` 或 `.kicad_sch` 变化；`.kicad_pro`、其它原理图、库和规则文件保持相同 SHA256。
- 目标 KiCad 工程仍有可识别的 manager/PCB/原理图窗口或锁文件时拒绝写入；不终止用户进程。Windows 按活动窗口标题中的工程名识别目标；无法确认文档身份时失败关闭。
- 认可绑定展示的应用计划 SHA256，计划只允许领取一次。
- 写入前归档旧字节、计划、认可、intent 和 claim；临时文件经同目录 `os.replace` 替换后重采集完整 inventory。
- 写后不符合预期时保留锁、备份和现场，不自动回滚或重试；跨多个工程文件不声称原子性。

## 隔离夹具测试

`src/test_kicad_apply.py` 共 18 项，`src/test_kicad_plan_origin.py` 共 7 项，live PCB 执行测试共 18 项。测试覆盖：

- 正常计划复核、具体认可、备份、写后 SHA256/inventory 和单次 claim；
- KiCad 进程门禁、目标/库漂移、候选文件篡改、工程规则文件变化；
- `os.replace` 失败和替换后外部编辑，确认锁与现场保留；
- 共享 project decision 绑定及 decision 变化后的复核拒绝；
- 来源计划链归档后删除 candidate/原始 plan 仍可复核；
- CLI 固定入口不会调用 EasyEDA discovery。
- `kicad-apply-trace` 在执行前、执行后和结果被篡改时分别报告未执行、目标当前状态和拒绝原因。
- schematic/layout/board-edit/router/footprint/batch/autoplace/live-IPC provider 均在测试中通过同一失效决策阻断；live IPC operation step 之间变化会停止后续写入。

本次完整回归为 453 项通过；源码 compileall、Git diff 空白检查及验收记录 SHA256 重核通过。

## MIT 样板计划验收

样板为 [Mick3DIY/EasyPicoPCB](https://github.com/Mick3DIY/EasyPicoPCB)，MIT，commit `03c599030ffce004cf1bd5bb304d803c5797aa39`。在隔离样板 candidate 上准备并复核了一个板编辑 candidate 和一个原理图 candidate 的应用计划；两个计划均绑定共享 project execution digest，源工程主文件字节保持不变，未生成 approval、claim，也未执行真实工程替换。

机器记录位于源码树外：

`easyeda-设计助手-data/kicad-release-validation/apply-plan-acceptance-20261201-final.json`

记录 SHA256：`3408c3575fdcacf5dfc3bf83259d38f3d1ecee16e2fdd03c60df03053c0ae48f`。

样板原始 PCB SHA256 仍为 `15ff5bbcfe864983e7f72981fdbb4c113b76be263b4bad11d880a84ea4d76882`。重启后检测到的活动 manager 为 Arduino_Nano，与计划目标 EasyPicoPCB 不同；计划阶段仅复核并未进入写入，所以未生成审批或执行记录。

随后在新的隔离测试副本 `kicad-release-validation/kicad-apply-mit-isolated-20261201T032636Z-9b9d08a97b39/project/` 完成集成测试。测试夹具建立共用 project/decision，绑定板框候选，显式将模拟认可标成 `synthetic-fixture-only; no human consent asserted`，执行后状态为 `applied_and_verified`。备份与完整写后 inventory 通过，KiCad 10.0.8 CLI 再次读取应用后的 PCB，返回 2 error、17 warning、0 unconnected、80 schematic parity。原样板来源文件保持不变。

该独立集成记录为上述目录的 `acceptance.json`，SHA256 `71b5ad44a368779e937f6be09f2257f52ffc362f077de976f6b951bf6e0e5ba1`。它验证真实 KiCad 文件的磁盘执行层；不表示用户批准任何现有工程写入，也未操作 live editor。

## 共享决策来源的新增验收

`kicad-release-validation/kicad-shared-origin-20261201T040116Z-80a2db6e6e0f/acceptance.json` 保存了新增集成证据，SHA256 `60b028501739616128d902e5833b1e44c70fe52ef8bcd9e3e19c1f2fe56bed5a`。同一共享 project、task、recommendation 和 open decision 被 8 份 native plan（7 类磁盘 provider，含两个单封装计划）引用。板框和原理图属性 candidate 分别经过真实 KiCad CLI 生成与验证，candidate manifest 的 context 与 native plan 相同。

新建隔离目标工程经 apply 自动继承该 context，应用结果为 `applied_and_verified`；trace 报告 `current_target_state=matches_execution`、`needs_review=false`、`engineering_verified=false`。再次 CLI DRC 为 2 error/17 warning/0 unconnected/80 parity。源工程主文件哈希全保持。所有审批及引用决定均明确为 integration fixture 数据，没有伪称用户认可。live IPC 的来源中途变化仅经 mock 对象验证，本轮未操作用户 editor。

## 当前边界

这一层使 KiCad 原生计划、候选落盘、live PCB IPC 与应用追踪可共用 project/task/recommendation/decision。它不覆盖 KiCad 原理图 live IPC、不提供跨文件事务、不绕过用户对具体应用计划的认可，也不把文件替换等同于 ERC/DRC、视觉、机械、制造或实板通过。重新打开目标工程后仍须按覆盖矩阵复核并重新生成检查证据。
