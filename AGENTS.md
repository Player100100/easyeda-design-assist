# 项目执行约定

主 agent 开始新任务前先阅读 `CLAUDE.md`、`docs/architecture.md`、`docs/workflow.md` 与 `docs/agent-guide.md`。子 agent 按 `docs/agent-guide.md` 的上下文最小化约定读取任务必需的项目资料，并遵守本文件中适用于该任务的边界；涉及绘板时仍须阅读对应 `docs/playbooks/<模式>.md` 和相关执行契约。

- 用户明确提出辅助绘制时，按 `docs/autodraw-policy.md` 先生成具体方案；用户认可后允许在方案范围内调用受约束的 CAD 写接口，无需逐步重复确认。超范围或目标改变先更新方案。v2 器件放置已通过单器件实测；v3 保留实验契约，已有历史真实尝试和局部修复，通用端到端实机验收未完成，见 `docs/circuit-executor.md` 与 `docs/live-api-verification.md`。
- 原理图绘制和重排遵循 `docs/playbooks/schematic.md`：多模块用框和功能标题分区，先对齐再压缩走线，避开标题栏并给文字留净距。记录版式取舍，画后分别复核 SVG、完整网表和详细 DRC。
- 非空白页独立增量新增采用 `schematic-incremental-v4`，4.1.100 三电阻闭环 9 步已实测；原电路全部记录、完整网表和详细 DRC 须保持，见 `docs/incremental-editing.md`。用户明确委托自行设计/执行实验时记录真实委托与前瞻方案，在该范围继续，无需重复询问。独立实验清理不接入正常执行器；不得据此开放旧对象删除或正式 Source。
- 已有网络新增支路使用独立 `schematic-branch-v5`，4.1.100 一个电阻接入两条旧网络的实验已通过。目标线组接触其他线组时预检拒绝，目标组允许在线段与样式精确核验下重分配 LINE 几何。完整旧网表和详细 DRC 须保持。v4/v5 有框页使用同源原生 SVG 核对内框与标题栏净距，实测范围及旧基线兼容性见 `docs/branch-editing.md`。
- 交互模式/分析范围、能力清单、来源追踪与可选多板记录见 `docs/workflow-build.md`。`co_decision` 任务按决策依赖逐步给出推荐与候选、等待并记录用户选择；交互模式不授予写入权限。Source 属性适配器当前关闭，真实隔离验证前不得开放，见 `docs/source-properties.md`。
- 当前实验工程已获用户明确测试授权；独立实验 CLI 默认 `canvas-attribute`，已完成 Name/Value 往返和历史层级恢复，边界与证据见 `docs/source-experiment.md`。后端须显式留档，不在失败后自动换接口；局部实验完成不开放正式 Source 调度。
- 项目为 agent 提供工程思路和只读信息工具；手册按问题查阅，选型/拓扑建议应先查询关联元件和网络。
- 入口为 `python -B src/design_assist.py`；`guide` 返回工作指引，`schematic`/`inspect` 提供原理图连接查询。
- 四层板及两层升四层遵循 `docs/pcb-four-layer.md`：先确定板厂物理叠层、层分工和换层回流，保护指定的连续 GND 层，普通布线不能为解拥塞占用参考面。层数、直流连通及 DRC=0 与工程验收分别记录；具体叠层按工况比较，不固定套用。
- bridge 仅执行源码固定的读取、受限原理图操作及实验性 PCB 操作；新增 API 调用先查本机 `easyeda-api-skill` 的签名与返回类型。PCB 按 `docs/pcb-automation.md` 绑定已完成原理图及完整 PCB 基线，选择整板、部分、建议或布局/关键网络范围；实际写入须具体方案认可、显式实验选择和逐步回读，不能把离线通过当作实机验收。
- KiCad 有独立磁盘后端、可选官方 PCB IPC 后端，以及原理图/PCB 隔离候选后端。候选支持单页原理图编辑、单个或批量缺失器件封装放置、限定范围的网锚点自动放置、全板或指定网络 autoroute，并保留输入/库/router hash、pad-net 映射和前后 DRC；候选不写回原工程。自动放置只定位新增缺失封装，基于板框包围盒/封装包围盒和同网锚点，不构成整板自动布局，仍需 DRC 与人工复核。选网布线必须在 staging 导入 SES，并核对未选网络轨迹几何保持。PCB IPC 写入只能经绑定具体计划认可的固定 plan/review/approve/execute 入口。不得任意 Python/JS 写入。`contains_unsaved_edits=null` 必须描述为 unknown。每次处理 KiCad 任务阅读 `docs/kicad-equivalence.md` 与 `docs/kicad-support-design.md`；缺项以覆盖矩阵为准。
- `connect` 仅管理本地 bridge 进程，不通过 bridge 执行任意脚本。手册原件保持可访问，搜索只用于定位，不预生成分类摘录或认定参数。
- KiCad 候选可经 `export-kicad-candidate-project` 另存到尚不存在的新目录，`review-kicad-release` 用相对清单重核工程与证据；不覆盖已有用户工程，不保存 live editor，不把包可复核解释为工程通过。封装删除仅有 mock IPC 验证，必须绑定 library ID、完整几何和 pad-net 清单；有铜区时封装移动/旋转/删除后须明确重填。
- KiCad 候选如需落到已保存工程，必须走 `new/review/approve/execute-kicad-apply-plan`。应用计划可绑定共用 project 的 task/recommendation/decision 摘要；只允许完整 inventory 不变且一个同名主 `.kicad_pcb`/`.kicad_sch` 差异，写前检查目标 KiCad 进程/锁，保留备份、claim、intent、写后清单。失败不自动回滚，不提供跨文件事务；用户未认可具体应用计划时只准备/复核，不执行真实工程写入。
- KiCad native plan 来源使用 `bind-kicad-plan-origin` 引用共享 project/task/recommendation/decision；候选/批次须保留来源，review 重核哈希，live PCB IPC 每步检查来源是否变化。用 `kicad-apply-trace` 查看单主文件应用历史和当前目标状态，不把 CAD 写成功当作工程验收通过。
- `kicad-apply-feedback <apply-plan> [--snapshot <after-capture>]` 将 KiCad 单主文件应用结果送回同一共享任务/建议验证和显式依赖复核图；计划归档原 project/task 字节，反馈保留推荐 validation、CLI ERC/DRC/parity 和 hash-bound 写后快照，不修改建议决定/项目验收。只有当前应用版本的 post-apply `kicad-capture` 能作为写后证据，未知执行、目标漂移或新增 findings 必须保留 review_required；无决策来源的旧 plan 明确报告 unavailable，绝不能猜补。详见 `docs/kicad-feedback-acceptance-20261201.md`。
- `handoff --include-kicad-sources` 会按冻结 origin task 自动携带同一任务的 KiCad `drawing-feedback`；`import-handoff` 重核相对清单、SHA256 和 plan/project/task 身份，并将导入项标记为历史 review evidence。反馈中的旧绝对路径不能作为 live 写入或 DRC 基线。
- live PCB IPC 计划另用 `kicad-pcb-trace`/`kicad-pcb-feedback`；回读只证明 editor 内存状态，`document_saved=false`、`save_state=unknown` 必须保留。live DRC feedback 需绑定同一计划 before/after IPC source、相同磁盘 schematic/project/library inventory 和可重算的原始 DRC 报告；不得把 live 内存改变推断为已保存工程。
- KiCad 原理图 `add_branch_wire` 只接受绑定磁盘 snapshot 的旧导线 UUID/完整 SHA256、直接相邻旧引脚/网名 witness 和新增符号引脚；禁止旧引脚网络变化。回读完整旧 UUID、导线规则/边多重集、junction、CLI 网表和 ERC，SVG 独立检查。bus/层级/多单元/镜像锚点和任意重连拒绝，见 `docs/kicad-branch-acceptance-20261201.md`。
- KiCad 原理图 candidate 应用到 PCB 缺失封装时，如果原理图/PCB 网名不一致，只能由完整旧 pad group 与 symbol/footprint/pad UUID witness 建立一对一映射；名称猜测、合网和无 witness 均拒绝。新增 zone 自动重填，clearance/unconnected/parity 增量须保持 review_required。
- `kicad-layout-*plan` 是独立的整板已有器件布局 candidate：必须为无 track/via/zone 板，明确固定参考，锁定/固定器件保持；只移动 F.Cu 正交器件，优化包围盒与 HPWL，并核对完整封装/pad 身份、固定几何、实际包围盒与 DRC。它与“只摆放新增缺失封装”的 autoplace 入口分开；有新 DRC 项时明确 needs review，不能宣称通用整板布局通过。task handoff 可经 `import-handoff` 重绑本机来源；导入 live 证据不得直接作为 live 写入/DRC 基线。
- KiCad 布局可选 `--route-intents <json>` 把关键路径纳入候选评分。每项须用精确网络、源/目标位号、焊盘号和 pad KIID、优先级与铜层；线束另带同一源/目标连接器及两端唯一 pin order。route intent 被计划 hash 绑定，并在 KiCad 完整板源中复核 pad 身份和网络。估分只用两个正交路径、包围盒障碍和顺序/交叉风险，是布局筛选代理指标，必须继续详细路由与 DRC，不能描述为布通或 clearance 验证。
- `kicad-board-*plan` 只在隔离副本做板框/zone lifecycle：无 Edge.Cuts 方可新增简单直边闭合板框；目标 zone 必须精确 UUID/完整源 SHA256 绑定，锁定/keepout 拒绝。几何编辑后若剩余 zone，最后须明确 all-zone refill。staging 只提供填充记录，原非填充源保持；最终经 KiCad 回读 footprint/pad/track、zone 轮廓/规则及 DRC，不将候选通过解释为物理/制造验收。
- 核心代码使用 Python 标准库。运行产物写在外部数据目录，原始上下文与交接记录不覆盖。
- CAD 后端执行通过 `src/easyeda_assist/execution/` 的明确 provider 边界；KiCad 操作必须来自固定白名单，不能因 KiCad 不支持而回退 EasyEDA 或执行任意脚本。共享 project/task/recommendation/decision 仍在 provider 之上复用。
- 建议引用来源 ID，并保留适用条件、风险、验证动作和用户确认记录；字段完整性不等于工程正确性。
- 修改代码后运行 `python -B -m unittest discover -s src -p 'test_*.py'`。
