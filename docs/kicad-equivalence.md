# KiCad 与 EasyEDA 能力覆盖矩阵

本文按主项目目前通过固定入口提供的任务盘点 KiCad 覆盖情况。这里的“等价”指相同工程目标有可追踪、可验证的后端工作流；不要求内部 API 相同。状态以本机 KiCad **10.0.8** 和 `kicad-python 0.9.2` 实测为准。

状态定义：**复用**表示任务本身与 EDA 无关；**已实现**表示有固定 KiCad 入口及自动/离线测试；**实测**表示在 KiCad 10.0.8 或隔离样板上有真实调用证据；**部分**表示只覆盖列出的子集；**未实现**表示还不能通过项目的 KiCad 后端完成。

当前接入边界是**共享决策层、独立 CAD 执行层**。project/task、工程方法、建议和用户决定继续复用；KiCad 应用计划、全部 native candidate plans 和 live PCB IPC 计划都可引用同一 `traceability` 来源。批次保留子计划的共同来源，review 重核来源 hash，live IPC 每步前复核；`kicad-apply-trace` 串接审批、执行结果和当前工程版本。没有另建决策系统，EasyEDA 与 KiCad 的原生计划参数也不强求相同。2026-12-01 应用与来源传播验收见[应用层验收](kicad-apply-acceptance-20261201.md)；下文旧阶段中的“源工程回写未实现”应按该新增子集理解。

当前状态快照见 [KiCad 后端进度](kicad-progress.md)，修订后的执行目标见 [KiCad 后端目标](kicad-target.md)（2026-12-02，目标执行中，当前阶段 P1）。

| EasyEDA 项目能力/任务 | KiCad 路径 | 状态与边界 |
|---|---|---|
| 工程方法、选型/拓扑/电气分析、BOM/手册阅读 | 共用 playbook、datasheet、task/project 记录 | **复用**。读取到的 CAD 属性仍不能代替工况与器件手册。 |
| 创建需求/架构/设计/验证/发布档案、影响分析、用户决定追踪 | 共用离线 project/task/trace 工具；`bind-kicad-project-source` | **复用/实测**。KiCad snapshot 可绑定项目源并生成保留旧版本的 revision；`project-review` 重核 snapshot/artifact 哈希并保留候选来源状态。 |
| 将任务建议/项目决策绑定到 CAD 操作、追踪执行结果 | `bind-kicad-plan-origin`；`kicad-apply-trace` | **已实现**。native schematic/layout/router/footprint/batch/autoplace/board-edit/live PCB plan 引用同一 project/task/recommendation/decision 模型；失效时阻断 review，live IPC 在每步操作前检查。apply 继承来源且拒绝替换另一份上下文；trace 分开报告历史执行、当前决策/目标漂移和工程验收待办。 |
| 将 CAD 执行结果回传建议验证和受影响任务复核 | `kicad-apply-feedback <apply-plan> [--snapshot <after-capture>]`；`kicad-apply-trace` | **部分/样板实测**。复用同一个 `drawing-feedback` 记录及项目显式依赖传播；新 apply plan 冻结共享 project/task 原文，保留原建议 validation。可绑定执行后、同目录、完整 inventory/hash 匹配的 CLI 磁盘快照，记录 ERC/DRC/parity 及版本兼容的原始差分。失败/漂移/新增 finding 保持需复核；不修改用户选择或项目验收。MIT R9 案例保留 4 个复核对象、36 ERC/19 DRC/81 parity。`handoff --include-kicad-sources` 自动携带同一任务来源的 KiCad feedback 并标记为历史 evidence；live PCB feedback 已由真实 editor batch 验证 CLI 路径，新增 DRC finding 时保留需复核，见[反馈验收](kicad-feedback-acceptance-20261201.md)与[真实 batch 验收](kicad-live-batch-acceptance-20261202.md)。 |
| 将 live PCB IPC 执行结果回传建议验证和受影响任务复核 | `kicad-pcb-trace <plan> [--snapshot]`；`kicad-pcb-feedback <plan> --snapshot <live-snapshot> [--drc-difference <difference.json>]` | **部分/真实隔离 editor batch 实测**。live plan 归档 approval、执行目录和 result receipt；trace 明确内存文档源、执行后的 IPC source、`document_saved=false` 与 `save_state=unknown`。反馈重算原始 DRC 报告、绑定同一目标与磁盘 schematic/project/library 基线并逐 finding 比较。MIT 批次新增 1 条 `via_dangling` warning，feedback 返回 `needs_review=true`、`engineering_verified=false`；不把内存修改解释为磁盘保存或工程通过。其他 PCB 操作类别仍需逐项实测。 |
| KiCad 磁盘工程、网表、ERC、DRC、PCB 计数 | `kicad-capture` | **实测**。KiCad CLI 与 `pcbnew` 处理临时副本，不覆盖输入文件。 |
| 磁盘工程完整 inventory 和搬动后的任务继续工作 | 新 `kicad-capture` → `handoff --include-kicad-sources` → `import-handoff` | **部分/样板实测**。新快照登记工程目录、全部支持文件 hash 和主文件映射，递归携带本地库/子目录原理图；导入后重新绑定本机目录，原快照与原始报告保留。MIT EasyPicoPCB 导入工程再次 CLI 采集保持 2 error/15 warning/0 unconnected。全局库/外部资源仍不自动收齐；旧磁盘快照无目录时仅带报告。 |
| 按位号/网络查邻接连接 | `kicad-inspect` | **实测**。查询 XML 网表，限制深度/返回量并核验哈希。 |
| 当前 PCB 工程、选择集、器件/焊盘/网络、走线/过孔/铜区、叠层/网类 | `kicad-live-capture` | **实测**。官方 IPC；通过 `--project`/`--board` 身份绑定，采集前后核对原始板源。KiCad 10 不报告文档 dirty 状态，字段为 `null/unknown`。 |
| 实时 PCB ERC/DRC 类检查 | `kicad-live-drc` | **实测**。以 IPC 获取的 PCB 原始源放到临时工程副本运行 CLI DRC；原理图一致性/ ERC 仍来自磁盘版本。 |
| 编辑现有 PCB 封装 Value/datasheet/description 字段 | `set_footprint_property`（经 PCB plan/review/approve/execute） | **已实现/单测**。按 KIID/位号及 before 字符串绑定更新单个允许字段，并写后回读；Value 已补入白名单和 mock IPC 往返测试，真实 KiCad editor batch 仍需验收。 |
| 删除明确指定的 PCB 封装 | `remove_footprint`（同一 PCB plan/review/approve/execute） | **已实现/mock 验证**。绑定 KIID、唯一位号、值、library ID、坐标/角度/层、有限属性和全部 pad KIID/number/net/坐标；锁定、同批先编辑再按旧基线删除、重复删除及删除后编辑在 review 拒绝。执行前再次核验，写后确认对象/位号/所有焊盘均消失；有 zone 时强制后续全板 refill。可断开网络，须重新 DRC；真实 editor batch 尚未验收。 |
| 将原理图/封装放置/布线候选保存并交接为 KiCad 工程 | `export-kicad-candidate-project` → `review-kicad-release` | **部分/样板实测**。另存到尚不存在的新目录，携带候选工程/本地库、完整检查证据、原始 manifest 和显式许可，使用相对 SHA256 清单；搬动后可复核。MIT EasyPicoPCB 原理图/自动摆放/指定网络布线包经 KiCad CLI 重采集，检查状态保留。全局库、绝对库路径、外部 3D 资源仍需补齐；不覆盖原用户工程或保存 live editor，不表示投板通过。 |
| 将已审阅候选应用到目标 KiCad 工程 | `new-kicad-apply-plan` → `review-kicad-apply-plan` → `approve-kicad-apply-plan` → `execute-kicad-apply-plan` | **部分/隔离 MIT 样板实测**。应用计划复用可选的 project/task/recommendation/decision 来源哈希；只允许同名工程中一个主 `.kicad_pcb`/`.kicad_sch` 发生绑定差异，完整 inventory、写前 hash、目标 editor 进程/锁均通过后才可写。保留旧字节备份、单次 claim、intent、写后 inventory；失败不自动回滚且不提供跨文件事务。MIT 新建测试副本完成应用和 CLI 复核，2 error/17 warning/0 unconnected/80 parity；模拟认可仅为夹具数据，未改用户原工程。 |
| 原理图 PDF/SVG、BOM、网表；PCB 统计、Gerber、钻孔、坐标、IPC-2581、IPC-D-356 | `kicad-export --kind ...` | **部分/实测**。提供十种固定离线导出，均绑定输入哈希和输出 manifest；当前只导出磁盘版本，不含未保存编辑。 |
| PCB 移动/旋转现有封装、修改其 Value/datasheet/description、添加/删除指定 track/via/图形、建局部铜区 | `new-kicad-pcb-plan` → `review-kicad-pcb-plan` → `approve-kicad-pcb-plan` → `execute-kicad-pcb-plan` | **部分/真实 editor batch 子集实测**。添加指定 track、添加 via、all-zone refill 已在隔离 MIT editor 中完成 exact-hash plan/真实 approval/逐步 readback；`document_saved=false`，关闭隔离 editor 后磁盘源 hash 不变。该测试 via 产生 1 条 `via_dangling` warning 并被反馈保留为需复核。footprint 删除/属性修改及其他白名单写操作仍未真实 batch 验收；执行器不自动保存/回滚。 |
| 原理图元件位置、属性、UUID 和内嵌库符号查询 | `kicad-schematic-context` | **实测**。读取磁盘 S-expression；不含未保存状态，也不从几何推断网络。 |
| KiCad 原理图版式/可读性筛查和隔离候选约束 | `review-kicad-schematic-readability`；`new-kicad-schematic-plan --readability-policy ... --layout-only` | **已实现/自动化测试**。检查声明的功能框、页边、保留区、纸张、锚点网格、长线、文字字高和估算遮挡；严格候选仅要求不引入新 findings，并独立核完整 pin/net 与 ERC。线宽/字形估计覆盖有限，渲染 SVG 仍需人工复核。 |
| 在已有原理图网络上新增受限支路 | `kicad-schematic-branch-context` → `new-kicad-schematic-plan --connectivity-snapshot` → `review-kicad-schematic-plan` → `prepare-kicad-schematic-candidate` → `new/review/approve/execute-kicad-apply-plan` | **部分/隔离样板实测**。旧导线 UUID、完整源 SHA256、旧引脚 UUID/编号/网名和同源 XML 网表共同绑定；旧引脚网络保持，完整旧 UUID、导线规则/几何边多重集、junction、网表和 ERC 差分回读。MIT EasyPicoPCB 新增 R9 接入 R1 两条旧网，20→21 器件、117→119 端点，ERC 新增/消失均为 0；SVG、许可 release、隔离副本 apply/trace/CLI 重采集均实测。后续已接入 R9 缺失封装候选与指定网络布线，未连接项 1→0；通用 PCB 同步、总线、层级、多单元、镜像、任意旧对象重连和设计正确性未覆盖。见[支路验收](kicad-branch-acceptance-20261201.md)及[布线验收](kicad-route-acceptance-20261201.md)。 |
| 在原理图新增库符号/克隆/移动/旋转/改属性/添加正交线及局部/全局标号、节点、文字、矩形 | `new-kicad-schematic-plan --symbol-library <nickname> <.kicad_sym>` → `review-kicad-schematic-plan` → `prepare-kicad-schematic-candidate` | **部分/样板实测**。在隔离单页副本缓存库 symbol、创建 UUID、pin instance 和 global labels；CLI 重导 SVG、XML 网表、ERC，对比完整器件及全部声明引脚网。EasyPicoPCB 上新增 Device:C 并接至两个全局网络的样例通过，20→21 个器件、117→119 个已连接引脚、ERC 无新增项。仍不写回用户工程/编辑器，不同步 PCB；多页/多单元/镜像器件拒绝。 |
| KiCad live 原理图 IPC、选择与属性读写 | KiCad 官方 Schematic IPC | **未覆盖本机 KiCad 10**。本机 `kipy.Schematic` API 标注 KiCad 11 加入；KiCad 10 的 `GetOpenDocuments(SCHEMATIC)` 返回 no handler。候选路径读取保存文件，不含编辑器未保存状态。 |
| 为原理图已有但 PCB 缺失的器件从 `.pretty` 库放置封装 | 单器件：`new-kicad-footprint-plan` → `review-kicad-footprint-plan` → `prepare-kicad-footprint-candidate`；批次：多个单器件计划 → `new-kicad-footprint-batch-plan` → `review-kicad-footprint-batch-plan` → `prepare-kicad-footprint-batch-candidate`；同源批次也可进入自动放置路径 | **部分/样板实测**。单器件/批次按 schematic UUID/reference 和完整 pad→net 图写入隔离副本；原理图与旧 PCB 网名不同则按完整旧焊盘组、符号/footprint/pad UUID 建立一对一 alias，名称猜测/合网拒绝。已有 zone 时自动全板重填，并保留 DRC/unconnected/parity 增量；MIT R9 最终位置无新增 violation，补封装时有 1 个未连接项，故仍为 review required；后续指定网络布线使未连接项归零，见[布线验收](kicad-route-acceptance-20261201.md)。手动计划接受精确坐标；独立自动布局候选见下行。不移动已有封装，也不写回源工程/编辑器。 |
| 为缺失封装自动建议摆放位置 | `new-kicad-footprint-autoplace-plan` → `review-kicad-footprint-autoplace-plan` → `prepare-kicad-footprint-autoplace-candidate` | **部分/样板实测**。确定性网格搜索在板框包围盒内枚举位置和 0/90/180/270°方向，避开已有/候选封装包围盒，并最小化新增焊盘到同网现有焊盘/走线端点的最近距离。MIT EasyPicoPCB D1/D2 自动结果分别为 (136.347,133.807) mm 和 (136.3724,123.647) mm；回读 pad→net 一致，DRC 为 2 error/15 warning/0 unconnected，无新增 violation，两个缺失封装 parity 消失。当前只自动放置新增缺失封装，不优化/移动现有器件；机械、禁布、复杂板外形、热和装配条件未进入目标函数，结果必须继续审阅。候选不写源板。 |
| 整板已有器件布局优化（源工程/复杂约束） | EasyEDA `auto_place` 的 KiCad 后续路径 | **未实现**。candidate 只处理无铜、固定项明确的隔离副本；尚未覆盖已布线板、源工程安全回写、复杂机械/禁布/热/装配/回流约束和全局布局最优性。 |
| 整板已有器件布局优化（隔离候选） | `new-kicad-layout-plan` → `review-kicad-layout-plan` → `prepare-kicad-layout-candidate` | **部分/样板实测**。仅处理无走线/过孔/铜区的板；其余 F.Cu 器件用包围盒净距、正交角和全网 HPWL 搜索，保存后核对封装/焊盘身份并跑 DRC。可选 `route_intents` 将 UUID 绑定的关键端点、铜层、优先级和两端线束顺序加入层感知的正交路径估算、封装障碍、交叉/重叠与顺序反转评分。估算输出为 routeability proxy，仍需详细布线与 DRC。EasyPicoPCB 的旧基线结果为 HPWL 782.75→532.87 mm、未连接项 75→75、存量 DRC 错误 2、新增 14 条丝印警告；该样板结果未重新运行，候选仍需人工复核。 |
| PCB 自动布通剩余连接 | `new-kicad-route-plan` → `review-kicad-route-plan` → `prepare-kicad-route-candidate`；可重复传 `--net <网络名>` | **部分/样板实测**。KiCad `pcbnew` 导出 Specctra DSN，外部 Freerouting 2.6.0（GPL-3.0）生成 SES，再导入隔离候选、重填全部 zone、比较 DRC/unconnected 与完整 pad-net 图。默认全板路由；指定网络时先筛 DSN，再在 staging 副本导入 SES，只把选定网络的线合并回候选，按网络逐项核对未选网络的轨迹几何不变。MIT EasyPicoPCB 的 R9 支路验证中选中 `Net-(D1-Pad1)` 后 unconnected 1→0，未选网络轨迹保持，新增 DRC violation/error/warning/unconnected/parity 均为 0；候选已另存为带 MIT 许可的 27 文件包并迁移复核。KiCad 的既有 2 error、17 warning、81 parity 和 FreeRouting 报告的既有固定轨迹冲突仍保留，不能称为设计通过。可能重排已选网络已有线路；源板不变。详见[布线验收](kicad-route-acceptance-20261201.md)。 |
| 编辑已有 footprint 任意图元或按目标重新接线 | EasyEDA 对应 PCB 执行器 | **部分**。有限属性和精确 footprint 删除已有路径；任意封装图元/任意 pad-net 修改和重连仍未实现。 |
| 新增闭合板框、铜区新增/轮廓重建/删除和全板重填 | `kicad-board-context` → `new-kicad-board-plan` → `review-kicad-board-plan` → `prepare-kicad-board-candidate` | **部分/样板实测**。隔离工程副本执行固定操作，板框仅在原板和封装均无 Edge.Cuts 时新增简单直边闭合多边形；zone 变更绑定完整源 UUID/SHA256，锁定/keepout 拒绝。KiCad 在 staging 重填，只合回填充记录，逐对象回读 footprint/pad/track/net、边端点/线宽、zone 轮廓/网络/层/规则，比较前后 DRC。MIT EasyPicoPCB 三条路径均无新增 finding，板框恢复消除 1 个 missing-outline 错误。原工程保持，仍需机械/回流/热与制造审核。 |
| 规则/物理叠层编辑、覆盖源工程、实时保存及发布制造包审核 | EasyEDA PCB executor/export 的后续 KiCad 路径 | **部分**。固定 CLI 制造导出、候选另存及受限单主文档应用已有入口；物理规则/叠层、live 保存、多文件联合应用和完整制造审核仍未形成等价路径。 |
| 多板产品关系、资料 handoff、后续反馈 | 共用 product/task 工具；`handoff --include-kicad-sources` → `import-handoff`；候选用独立 release | **部分复用/实测**。接收方按相对 manifest 重核并导入为本机 task；live 来源携带绑定的磁盘 inventory，保留原始快照并生成本机路径衍生副本，标记历史证据，拒绝作为 live 写入/DRC 基线。与任务 origin 绑定的 KiCad `drawing-feedback` 自动进入交接包，导入时保留原始字节、哈希和历史证据标记，不能直接激活写入或 DRC 基线。混合 disk/live fixture 在发送方文件删除后通过；MIT 样板 disk 包搬动后导入验收通过。candidate release 独立工程/证据/许可包可迁移复核；project/product 统一来源、完整外部库/手册仍待接入。 |

## 本轮验证样板

选择 [Mick3DIY/EasyPicoPCB](https://github.com/Mick3DIY/EasyPicoPCB)，MIT License（上游 `LICENSE`；KiCad 子目录另附许可），固定 Git commit `03c599030ffce004cf1bd5bb304d803c5797aa39`。工程是 Raspberry Pi Pico 扩展板，含 LED、按键、电位器和 THT 排针，复杂度适合验证原理图与 PCB 数据链。克隆和运行副本保存在项目外 `easyeda-设计助手-data/open-source-pilots/`。

磁盘基线：20 个原理图器件、42 个原理图网络、117 个网络端点；PCB 23 个封装、202 段走线、0 个过孔、1 个铜区、43 个网。ERC 为 36 warning；PCB DRC 为 2 error/17 warning，原理图一致性 80 项，0 个未连接项。该样板适合接口验收，已有封装/网络/丝印问题，不能作为设计通过样板。

| 样板动作 | 证据 |
|---|---|
| 磁盘快照、XML 网表、ERC、PCB DRC 与摘要 | `kicad-capture` 实跑，源工程主文件 hash 不变。 |
| 网表局部查询与 `--save` | 查询 J1 返回 17 个邻接器件、17 个网络，未截断。 |
| 任务来源绑定 | 磁盘快照及 IPC 快照都经 `new-task --kicad-snapshot` 与 `validate-task` 重核 hash。 |
| 官方 KiCad 10 PCB IPC | 独立启动 `pcbnew`，获取 1 个目标 PCB handler，实时读取计数/选择/叠层/规则。 |
| 可逆 PCB 编辑 primitives | 在临时副本里事务移动 D1 0.25 mm 后读回并恢复；添加一段走线和一个过孔后分别删除，全部对象计数/原始源恢复。原文件 SHA256 始终不变。 |
| 实时 PCB DRC | 使用 `kicad-live-drc` 对 IPC 板源的临时副本运行 DRC，与磁盘基线同为 2 error/17 warning。 |
| 图纸/制造输出 | `schematic-netlist`、`schematic-svg`、`pcb-stats`、`pcb-ipcd356` 实跑；额外导出入口覆盖 BOM/PDF、Gerber、钻孔、贴片坐标、IPC-2581。 |

## 当前开发顺序

1. **已完成/部分验收：** 磁盘/IPC 只读采集、网表/ERC/DRC、十类固定导出、受限 PCB primitives、单页原理图候选、单/批/网锚点新增 footprint、无铜板已有器件布局、全板/指定网络路由、板框/铜区 lifecycle 候选，以及带来源/许可的工程另存和 handoff/import。
2. **已完成子集验收：** 隔离 MIT 副本真实执行 exact-hash live PCB batch，添加 track/via、重填 zone、逐步回读并比较前后 DRC；新增 dangling-via warning 已保留为需复核。验收见[真实 batch 记录](kicad-live-batch-acceptance-20261202.md)。
3. **部分完成：** KiCad snapshot 可绑定 task/project revision，handoff 可按需打包 snapshot/raw artifacts，`project-review` 重核 snapshot/artifact hash；继续把 source/object identity 传播到 drawing plans、execution trace、feedback、product handoff，并保持现有 JSON 格式兼容。
4. **部分推进/后续实现：** 精确 footprint 删除已通过 mock 测试，尚未真实 editor batch 验收；candidate 可另存为带证据的可迁移新工程。仍待 KiCad 11 原理图 IPC、覆盖原工程/live 保存、更多既有图元编辑/重连、物理规则/叠层及更完整的布局约束；已有布局候选需继续消除新增丝印问题。
5. **继续验收：** 增加工程及 KiCad 版本样本，补充制造包、zone lifecycle 与复杂 board DRC 差分；新增警告/错误、视觉和电气结果仍需工程人员逐项审查。

在这些工作逐条验收前，产品不能称为 KiCad 与 EasyEDA 功能等价。2026-12-02 的状态汇总见[KiCad 后端进度](kicad-progress.md)；2026-12-01 的删除实现和工程包样板证据见[增量验收](kicad-acceptance-20261201.md)，具体命令见 [KiCad 接入说明](kicad-support-design.md)。

## 官方 API 来源

- [KiCad IPC API 文档](https://dev-docs.kicad.org/en/apis-and-binding/ipc-api/)：IPC 的边界、handler、事务和对象请求。
- [KiCad `kicad-python`](https://gitlab.com/kicad/code/kicad-python)：官方 Python IPC 客户端；本机子进程探测为 0.9.2。
- [KiCad CLI 文档](https://docs.kicad.org/10.0/en/cli/cli.html)：netlist/ERC/DRC、SVG/PDF/BOM、Gerber/钻孔/坐标/IPC 输出。
- 本机 `kicad-python 0.9.2` 的 `kipy.schematic.Schematic` docstring 标明 KiCad 11；这是本机版本覆盖结论，不代表未来版本不能向后移植或用文件编辑替代。
