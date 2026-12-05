# KiCad 增量验收记录（2026-12-01）

后续板框/铜区 lifecycle 实现与 427 项回归、三条真实候选链见[专项验收](kicad-board-edit-acceptance-20261201.md)。本文保留封装删除、交接和已有器件布局阶段的证据。

本轮接续[11 月 30 日验收](kicad-acceptance-20261130.md)，完成 PCB 封装删除的受限实现，以及把已有 KiCad 候选另存为可迁移工程包的路径。覆盖结论以[能力矩阵](kicad-equivalence.md)为准；完整 EasyEDA 等价目标仍未完成。

## 版本、样板和重启状态

使用本机 KiCad 10.0.8 CLI/Python，官方 IPC 接口签名按 `kicad-python 0.9.2` 源码核对。样板继续使用 [Mick3DIY/EasyPicoPCB](https://github.com/Mick3DIY/EasyPicoPCB) 的 MIT 工程，固定 commit `03c599030ffce004cf1bd5bb304d803c5797aa39`；根 LICENSE 与 kicad/LICENSE 均随真实工程包携带。

用户关机后，已核对源码、候选、工具路径仍在，初次检查没有 PCB editor。随后重新打开已导出的自动摆放工程用于只读尝试（PCB editor 进程 13504）：默认 IPC socket 可响应版本，但 `GetOpenDocuments(PCB)` 返回 no handler；PID socket 连接被拒绝。没有据此运行写入或声称新 live capture 成功。此轮没有执行 live 写入，不把重启前的 socket/内存板源视为当前有效连接；历史待认可计划仍未执行。所有生成物位于源码树外 `../easyeda-设计助手-data/`。

## PCB 封装删除实现

`remove_footprint` 进入固定 `new/review/approve/execute-kicad-pcb-plan` 白名单；参数来自新的 live capture：

- 目标 KIID、唯一 reference、value、`library_id`（官方 `FootprintInstance.definition.id.library/name`）。
- 位置、朝向、铜层、datasheet/description，以及所有 pad 的 KIID/编号/网络/位置。pads 按 KIID 排序，避免 API 枚举顺序引起虚假差异。
- review 拒绝锁定、身份/库/焊盘基线不符、同批先编辑再按旧基线删除、重复删除及删除后编辑。执行前从 editor 独立回读全部身份，再调用官方 `remove_items_by_id`。
- 写后独立回读确认封装 KIID、位号和所有 pad KIID 均消失；未生效或残留对象判为 partial，保留单次 claim 禁止重放。

同时补齐有 zone 时的几何门禁：封装移动/旋转/删除和走线/孔/铜区变化之后，计划必须在最后一次变化后明确安排 `refill_zones(scope=all-zones)`。填充后仍需 live DRC，不自动保存或回滚。

验证为 **mock IPC**，含成功事务、实时 library/pad-net 漂移、锁定、冲突顺序、refresh 顺序、删除无效、残留 pad/reference 和 claim 阻断。真实 KiCad editor 删除 batch 未验收，不能把这些测试描述为画布已执行。

## 候选另存与交付

新增固定入口：

```powershell
python -B src/design_assist.py export-kicad-candidate-project '<candidate/manifest.json>' --destination '<尚不存在的新目录>' --license-file '<LICENSE>'
python -B src/design_assist.py review-kicad-release '<新目录/manifest.json>'
```

支持单页原理图、单/批缺失 footprint（含自动摆放）、全板/指定网络布线候选。导出先验证候选 manifest、全部 artifact、主文件摘要与工程 inventory；目标目录已存在则拒绝。`project/` 携带可打开的工程和已归档本地库，`evidence/` 保留原候选清单及所有检查原件，`licenses/` 放调用者明确指定的许可。路由 `.ses-staging.*` 和本机偏好仅保留在 evidence。复制过程中再次核对源摘要；失败保留 `incomplete.json` 和已复制清单，不覆盖重试。

release manifest 使用相对文件路径与 SHA256。复核不访问原候选的绝对路径；原始 manifest 内的绝对路径保留为历史来源。单测把原候选删除并搬动整个包后继续复核，另覆盖篡改/重算顶层 hash 仍不能掩盖候选分歧、路径越界、重复路径、未归档工程文件、失败候选和拷贝中断。

这是“另存为新工程”的等价路径，仍不替换既有用户工程，也不保存 live editor。全局符号/封装库、绝对库表路径、外部 3D 资源未自动转为完全自包含；检查通过不表示视觉、机械、电气或制造审核通过。

## 真实工程包与 KiCad 重采集

以下路径相对于外部 data 的 `kicad-release-validation/`。每个包都保留其候选状态和两个上游许可文件。

| 包 | 清单 SHA256 / 文件数 | KiCad CLI 重采集结果 |
|---|---|---|
| `easypico-new-symbol-20261201/` | `8310e1d4dbc31359722fedd1ef971a5b9bd3997f28473874223cb8cee3d448cb` / 18 | 原理图 21 个器件、42 个网、119 个连接端点；ERC 36 warning。PCB 仍未同步 C1，2 error/17 warning/0 unconnected/81 parity，含 1 条 missing-footprint。保存包明确保留此边界。 |
| `easypico-selected-route-20261201/` | `66e40c460b1023cd7d1a6c1a5f0d626bf33cf382d738a685eca36afb341e05e0` / 26 | PCB 22 个封装、201 段线，2 error/19 warning/1 unconnected/76 parity，符合指定网路由后的候选事实；没有把未选网络的未连接项关闭。staging 工程仅在 evidence。 |
| `relocated/easypico-autoplace-20261201/` | `6e8ee2e348262e667eadb393e1e55b54c5262b309c38453719b87df3f7a5c6da` / 21 | PCB 23 个封装、202 段线，2 error/15 warning/0 unconnected/70 parity；与导出前自动摆放候选一致。导出后实际搬动目录，全部相对文件复核通过。 |

三次新采集 snapshot SHA256：

| 输入包 | 外部 `kicad-captures/` ID | snapshot SHA256 |
|---|---|---|
| 新符号 | `kicad-20261201T005751Z-a85d274e6a35` | `4c88ff37b2d60eef41e39ccef089b1eab0067ca1ffd8ba7d6f3cc47d45ec818b` |
| 指定网路由 | `kicad-20261201T005751Z-01c5e1ac1333` | `596255fc88b70014ec0f76c8d9b8a34ef31ae3fc11c78a50eb98032bdfffdc74` |
| 自动摆放（搬动前采集） | `kicad-20261201T005408Z-79e9f3f23670` | `6733d9243c5459cf504497e5a0febf0eece99346805e34f057dc362e1ec21752` |

初始工程包验收清单：`kicad-release-validation/acceptance-20261201.json`，SHA256 `09897a946ca2c3731198a8833ba245c4a1cf9aac193c813d890fd2e16e86886f`。该清单留存导出/搬动后的包路径及源板哈希。上游 PCB SHA256 保持 `15ff5bbcfe864983e7f72981fdbb4c113b76be263b4bad11d880a84ea4d76882`；自动放置输入板保持 `4bf0dee8dfd46280aa320857d6c2265f6991b4be8da41536c74718d173be3f2b`。

## 自动化与剩余范围

完整回归 `python -B -m unittest discover -s src -p 'test_*.py'`：**414 项通过**。编译检查 `python -B -m compileall -q src` 与 `git diff --check` 通过。覆盖 17 项受限 PCB execution 测试、10 项工程包测试、7 项交接导入测试及 8 项整板布局候选测试；EasyEDA 既有测试也保持通过。

仍需推进整板已有器件自动布局、已有对象任意几何编辑/重连、zone 生命周期/板框规则叠层、KiCad 11 原理图 IPC、层级/多单元原理图、覆盖原用户工程/live 保存、task/project/product 的统一来源与反馈、完整外部资源/制造包复核，以及更多简单开源样板。独立 release 以及新的 `import-handoff` 可迁移复核；旧 live 包若未携带磁盘依赖必须重新导出。

## 任务交接导入与历史 live 来源

新增 `import-handoff <包/manifest.json>`：先验证包内完整文件清单和来源映射，将原始包再复制到外部 `handoff-imports/`，然后按 source manifest 的相对路径重绑 KiCad snapshot，为接收方生成 `task.json`。冻结的交接 task 保留发送方绝对引用作为历史；导入后的本机任务经现有 `validate-task` 核验。

新 live handoff 额外携带采集时绑定的磁盘 project inventory。导入保留原始快照字节，另生成指向依赖副本的衍生 snapshot，保留旧 snapshot hash/identity 和 `archived_handoff` 标识。此类历史 live 证据不能进入 `new-kicad-pcb-plan` 或 `kicad-live-drc`，必须重新采集当前编辑器。KiCad 10 的 dirty state 继续保持 unknown。

测试搬动 mixed disk/live 包并删除发送方工程、快照和 task 后导入通过；删除接收包后，已导入任务仍可独立校验。另覆盖篡改、缺失 live 依赖、旧 live 包缺少依赖和 CLI 路径。MIT EasyPicoPCB 新符号包的 disk snapshot 也经实际 handoff → 搬动 → import → validate 验证，输入 task hash 保持。最终验收记录 `kicad-release-validation/handoff-acceptance-20261201-final.json` SHA256 为 `f2dc827f2a6fdf4b67c87c41051f429138e192fb6d5039f530ca63f60445e14b`；导入任务位于 `handoff-imports/handoff-import-20261201T012107Z-ecfa5338d105/task.json`。本轮启动的隔离 PCB editor 已在核对进程身份后关闭，三个包在关闭后再次复核通过。

## 磁盘工程 inventory 与完整交接

新 `kicad-capture` 快照在 `inputs.project_directory` 记录工程来源，`project_directory_files` 绑定工程/原理图/PCB、本地库、规则与层级子目录原理图。collector 的枚举规则已统一为递归读取，原件仍不改写。快照来源验证会复算 inventory 并核对主文件绑定，新增文件、哈希漂移和主文件记录不符均拒绝；旧快照不含目录时保持原 artifact 校验兼容。

handoff 对这种新磁盘快照复制绑定的工程 inventory，导入后保存原始快照并生成本机工程目录引用的衍生快照，同时复制并复核原始网表/ERC/DRC。新磁盘来源不冒充 live 状态，可从导入的工程继续采集。测试覆盖发送方工程/快照删除后导入、导入工程更改失效，以及未列出的子页/主文件 hash 不符。

MIT EasyPicoPCB 的新快照 `kicad-20261201T012705Z-d20c2ee444b8`，SHA256 `38013217eb0b2d573856274416d9b01c4f644a6a52c6291d0354f9668ad1bcea`，经实际携带工程的 handoff、搬动和 import 后，得到 `handoff-imports/handoff-import-20261201T012859Z-2e9d12bbd4fa/task.json`。验收记录 `kicad-release-validation/disk-project-handoff-acceptance-20261201.json` SHA256 为 `99878fcebe5d7a81b23ccae7fd225b9093fd66d9333d22cea38984795ae67427`。

再次对导入工程运行 KiCad CLI：20 个原理图器件、42 个网/117 个端点；23 个 PCB 封装、202 段线；DRC 2 error/15 warning/0 unconnected，70 parity，与保存前候选事实一致。新 snapshot SHA256 `a493d271754a148855d8eaf3e667be11ebaca9ee1b1192439914aa039dba6cd4`；重采集记录 `kicad-release-validation/disk-project-handoff-recapture-20261201.json` SHA256 `7c148aab2e03663241df447178ea84f587456af850ca2f02a7ae1b468fc2a3e7`。这仍不代表该上游样板 DRC 通过。

## 整板已有器件布局 candidate

新增入口 `new-kicad-layout-plan`、`review-kicad-layout-plan`、`prepare-kicad-layout-candidate`。计划绑定磁盘 snapshot、工程 inventory、project/schematic/board SHA256，并要求至少一个固定位号。review 从 PCB S-expression 核对 footprint 数量和固定位号；KiCad Python worker 再核对锁定状态与实际对象。

候选的前置条件是 `tracks=0`、`vias=0`、`zones=0`，不会删除既有铜来满足条件。固定/锁定器件保持位置、角度和完整身份，其余正面器件使用文本/封装包围盒净距，先按面积放置，再用同网 HPWL 做有限坐标下降；搜索有网格、候选数量和迭代上限。保存后逐个回读 KIID、reference、value、library ID、symbol path、所有 pad KIID/编号/网络/位置，并重新运行 DRC。

MIT EasyPicoPCB 隔离副本 `easyeda-设计助手-data/open-source-pilots/easypico-existing-layout-test-20261201/`：删除 202 段轨迹/1 个 zone 只发生在该副本，随后解锁 D1/D2/D3、P1/P2/P3、R1/R2/R3、S1/S2/S3 共 12 个对象；固定 J1–J4、H1–H4 及原有锁定标记等 11 个对象。candidate manifest：`kicad-layout-candidate-20261201T015340Z-b070dde08060/manifest.json`，SHA256 `503b49173676a8e25f495dbbdb961bc69e5b69b6b4dd869c218e6c87ff2970be`，candidate board SHA256 `7bc790e6ad8da33cd4e2f0ce2dda3a735723a8c06e4b6dc194afc9d18d902901`。

12 个解锁器件中 11 个移动，D2 保持原位。HPWL 从 782,753,400 nm（782.7534 mm）降到 532,869,614 nm（532.869614 mm），固定器件和全部封装/pad identity 均保持，未连接项维持 75，存量 DRC 错误维持 2，警告从 17 增为 31，parity 维持 80。净增 7 条丝印重叠和 7 条丝印压铜警告；既有库/一致性问题部分只改变了报告坐标。候选状态为 `candidate_layout_drc_review_required`，还需视觉、机械、热、装配、回流和工程 DRC 审阅。

`export-kicad-candidate-project` 已实际另存为 `kicad-release-validation/easypico-existing-layout-20261201-v2/`，19 份文件复核通过，manifest SHA256 `06203d4ffce5d7f558f896ae00a6516349da2ed0182a29291a55e41dafb04b01`，仍保留 DRC 审阅状态。整板已布线、铜区生命周期、复杂禁布/装配目标和源工程回写仍未实现。

最终 worker 为各方向创建独立封装副本，使用封装正文、可见 Reference/Value 文字与 courtyard 图形的联合包围盒；放置后核对预测/实际包围盒再保存。candidate manifest 记录 worker 和 solver 源码 SHA256。最终工程包重采集 snapshot `kicad-20261201T015639Z-4df26ef61af0`，SHA256 `424206d3be9ec54be76da9f846e850ea7cf8383d0c918d3e65455ab519fb975c`，确认 23 个封装/0 track/0 via/0 zone、2 error/31 warning/75 unconnected/80 parity，与 candidate 一致。
