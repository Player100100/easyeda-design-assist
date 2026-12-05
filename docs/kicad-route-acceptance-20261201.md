# KiCad 原理图支路到指定网络布线验收（2026-12-01）

本记录验证共享决策来源下的 KiCad 执行链：原理图新增支路 → PCB 依据 UUID/pad-net witness 补封装 → 只选择新增支路所在网络布线 → KiCad 回读和 DRC 差分 → 工程包迁移复核。所有写入均发生在 `easyeda-设计助手-data/` 下新建的 MIT 样板隔离副本；没有写入上游样板、用户工程或打开的 KiCad editor。

## 固定输入

- 工程：`Mick3DIY/EasyPicoPCB`，MIT License，commit `03c599030ffce004cf1bd5bb304d803c5797aa39`。
- 样板原始 KiCad PCB SHA256：`15ff5bbcfe864983e7f72981fdbb4c113b76be263b4bad11d880a84ea4d76882`。
- KiCad：10.0.8；FreeRouting：2.6.0，GPL-3.0，SHA256 `a5ab740d1bde66baf66221ca3ad2e4bcf816c57b9e0f1f7688eef22528ee2d5f`。
- 共享来源：同一个 `project/task/recommendation/decision` context，路由 bound plan 的 `plan_sha256` 为 review 中记录的值；候选 manifest SHA256 为 `f11b3d3d051463629cb5c718442eadc190772c0832cbc17fde992401acacfe2c`。

原理图支路实验先把 R1 克隆成 R9，并以完整旧焊盘组、symbol/footprint/pad UUID 和网表 witness 建立 `Net-(D1-K) → Net-(D1-Pad1)` 的唯一别名；R9 的两个 PCB 焊盘回读为 `Net-(D1-Pad1)` 和 `GND`。该别名来自证据，不按相似网名猜测。

## 布线候选结果

只选择 `Net-(D1-Pad1)`，因为应用封装后 DRC 的唯一未连接项就是 R9.1 到 R1/D1 侧既有线段。流程为：KiCad `pcbnew` 导出 DSN，过滤未选网络定义，FreeRouting 生成 SES，在 staging 板导入，再只合并选定网络的轨迹并重填全部 zone。

| 检查 | 结果 |
|---|---|
| 计划范围 | `selected-nets`; `Net-(D1-Pad1)` |
| 未连接项 | 1 → 0 |
| KiCad DRC violations | 19 → 19；新增 0 |
| DRC errors/warnings | 2/17 → 2/17；既有项保持 |
| schematic parity | 81 → 81；新增 0 |
| pad → net | 完整回读保持 |
| 未选网络轨迹几何 | 保持；检查了 35 个未选网络 |
| zone | 全板重填，1 个 zone 保留 |
| 工程设置 | `kicad_pro` 保持原字节；KiCad/pcbnew 迁移版本另存为 evidence |
| 源工程 | `writes_original=false`，源目录/上游样板哈希保持 |

FreeRouting 日志同时报告 267 个固定轨迹 clearance finding，以及过滤未选网络后的 `net not found` 警告。它们来自 router 对筛选后 DSN 的检查，不等于 KiCad 对完整工程的 DRC；两份报告均保留。KiCad 独立 DRC 的前后差分没有新增项，因此候选仅满足这次连接和差分判据，不能解释为设计通过。

候选状态为 `candidate_selected_nets_routed_no_new_errors`，不是制造或电气验收结论。板图 PDF/PNG 已独立导出并查看；R9 到右侧板边的长线需要工程人员继续检查机械、装配、热和回流条件。

## 应用夹具与迁移交付

在另一个新建的隔离 MIT 副本上，使用 `new/review/execute-kicad-apply-plan` 验证单主 `.kicad_pcb` 应用、claim、backup、写后 inventory 和 `kicad-apply-trace`：

- apply status：`applied_and_verified`；目标 PCB tracks `202 → 207`，footprints `24`，zones `1`。
- 应用后重新采集：未连接 `0`，DRC `19` 条（2 error、17 warning），schematic parity `81`。
- 工程包含 MIT LICENSE；搬动到新目录后 `review-kicad-release` 验证 27 个文件和 1 个许可文件。
- acceptance JSON：`easyeda-设计助手-data/kicad-release-validation/kicad-branch-route-applied-isolated-20261201T053446Z-b3e1f7e140e2/acceptance.json`。
- acceptance SHA256：`7d0dbdfccf9b97250ef5ce285552654167dd10d19beefb6d7b769d7f54179e01`。

夹具中的 approval 明确标为 synthetic fixture，不能当作用户认可，也不能授权对真实用户工程执行应用。若将候选落到真实工程，仍须展示相同 exact-hash plan，取得用户对具体应用计划的认可，并经过关闭目标 editor、锁检查和写后独立复核。

## 新增实现与回归

- `kicad_routing.py` 现在在 `pcbnew` 可能迁移 `.kicad_pro` 时，把迁移字节归档到 candidate evidence 并恢复候选原工程设置；候选 manifest 显式记录 `tool_project_migration_archived` 和 `project_settings_preserved`。
- 路由候选如新增 warning/parity 也必须进入复核；全板仍有未连接项时不能报告 routed。选网模式允许未选网络保留既有未连接项，但选定网络必须布通且未选轨迹保持。
- 新增单元测试覆盖迁移归档/恢复、未布通不得报成功、新增 warning/parity 需复核；完整回归：`Ran 469 tests ... OK`。
- 还运行了 `python -B -m compileall -q src` 和 `git -c core.safecrlf=false diff --check`。

## 尚未覆盖

KiCad 原理图 live IPC、多页/层级/多单元和任意旧对象重连，已布线板的通用整板布局，规则/叠层编辑，多文件原子应用，以及真实用户工程的 editor batch 仍未形成等价路径。当前证据只证明候选执行层和共享来源链在该 MIT 样板上可重复运行；不证明样板本身的电气、机械或制造设计正确。
