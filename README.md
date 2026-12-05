# EasyEDA Design Assist

维护入口：[项目进度与修改方向](进度与修改方向.md)，汇总当前能力、最近验证、后续待办及验收条件。

KiCad 原理图新增[可读性检查与版式候选策略](docs/kicad-schematic-readability.md)：`review-kicad-schematic-readability` 可独立筛查；`new-kicad-schematic-plan --readability-policy ... --layout-only` 绑定功能区、图纸和文字净距，生成候选时继续核完整网表/ERC。[验证记录](docs/kicad-schematic-readability-acceptance-20261203.md)。

原理图完成并同步 PCB 后，项目提供整板绘制、部分绘制、特定线路建议、器件布局及关键网络绘制四种计划。详见[PCB 自动化契约](docs/pcb-automation.md)。

2026-11-22 在 `Agent_test` 实测17器件/40焊盘读取与映射、局部移动/旋转、顶底走线、通孔、板框、铜区重建、单网络自动布线及制造导出；铜区自定义参数和已布线板原生整板布局保留限制。该工程仅是工具样本，记录见[PCB 实机验证](docs/pcb-live-verification.md)。

中文名：EasyEDA 设计助手。GitHub 仓库名：`easyeda-design-assist`。本目录为独立 Git 仓库，源码、文档和测试独立维护。

**定位**：为 agent 提供辅助绘板的工程思路，以及通过嘉立创 API、KiCad 磁盘快照和原始手册获取信息的工具。绘制者提出问题后，由 agent 基于元件、网络与工况给出建议。

## 目标

解决 agent 辅助绘板时方法不足、缺少工程依据的问题。手册功能保留原件访问与快速查询能力；选型和拓扑功能指导 agent 查阅关联元件与网络，提出可操作的绘制方案。与 `epro2-辅助绘制及审核` 配合：本项目服务设计过程，审核项目负责冻结版本的独立核验。

从 [Agent 指引](docs/agent-guide.md) 开始；[选型方法](docs/playbooks/selection.md) 与 [拓扑方法](docs/playbooks/topology.md) 给出具体步骤。新任务的 brief 自动附上对应指引。

原理图绘制指引覆盖模块框与标题、行列对齐、紧凑走线和标注净距。原理图方案审查及执行预览附带版式复核清单，走线预检给出计划新增导线的长度、直角折点和跨网交叉数。画后可用原生 SVG 筛查走线遮挡文字，再独立核对网表和详细 DRC。[原理图绘制指引](docs/playbooks/schematic.md) · [开源致谢](ACKNOWLEDGMENTS.md)

PCB 采用“约束先行、路径驱动、分层复查”：工况/封装与制造规则 → 机械/分区/布局 → 关键回路和普通布线 → 回流/铺铜 → 投板复核 → 样板实测与改版。个人开发者的高功率/高速板保留额定值、故障、热、阻抗、回流和适用实测要求，可将专项分析与测试委托板厂/实验室，并明确证据覆盖和未验证风险。`guide --mode pcb` 带入对应指引；完整采集、方案规划及实验性受限 PCB 操作通过 EasyEDA 客户端执行，真实验收状态见[PCB 自动化契约](docs/pcb-automation.md)。[PCB 设计方法与来源](docs/pcb-design-method.md) · [PCB 操作指引](docs/playbooks/pcb.md)

四层板及两层升四层提供独立的[四层 PCB 设计指导](docs/pcb-four-layer.md)：比较层叠方案，确定连续地参考、配电及换层返回路径，记录板厂物理层叠与逐层验收证据。核心规则随 `guide --mode pcb` 带入任务，DRC 通过与工程验收分别报告。

项目级设计框架提供离线档案、六阶段工作指引、记录缺项审查、显式依赖影响分析和可追溯修订归档：`new-project`、`project-guide`、`project-review`、`project-impact`、`project-revise`、`validate-project`。参见[项目设计方案](docs/project-design.md)与[阶段指引](docs/project-stages.md)。它不自动判定阶段通过或修改 CAD。

交互工作流提供 `advice` 辅助绘制、`collaborative` 协同绘制和 `co_decision` 协同决策三种模式。`co_decision` 为新任务 brief 注入按依赖逐项比较推荐与候选、等待并记录用户选择的协议；模式不会自行驱动对话或授予 CAD 写入权限。用法与边界见[首期构建说明](docs/workflow-build.md)。新版 [Source 属性适配器](docs/source-properties.md)已实现但保持关闭，不能把离线预览或测试通过当作实机写入验收。

已进一步接入[网表/详细 DRC 差分与独立执行反馈](docs/audit-and-feedback.md)：`query --kind audit` 采集证据，`compare-design-audits` 离线比较并归档，`drawing-feedback` 生成后续核验和受影响对象。源稳定不证明派生结果已刷新，观察一致也不自动关闭写后或工程验收。

KiCad 单主文件应用通过 `kicad-apply-feedback '<apply-plan.json>' --snapshot '<目标执行后capture/snapshot.json>'` 回传共享建议验证动作和显式依赖复核对象；实时 PCB IPC 使用 `kicad-pcb-trace`/`kicad-pcb-feedback`，明确内存状态和保存状态未知。新计划归档原 project/task，反馈保留原推荐 validation、写后 ERC/DRC/parity 与来源漂移，不修改用户决定或项目验收。`kicad-apply-trace`/`kicad-pcb-trace` 返回反馈位置。2026-12-02 完整回归为 **535 tests / OK**；首组真实 KiCad 10.0.8 隔离 editor batch 的 DRC 差分和反馈见[Live batch 验收](docs/kicad-live-batch-acceptance-20261202.md)。

[Source 单属性验证](docs/source-validation.md)提供离线准备/核对与独立单次实验入口。随后已完成[层级残留修复与经典属性接口实验](docs/source-experiment.md)：默认实验后端通过 `sch_PrimitiveAttribute.modify` 直接修改已有属性，U2 Name、C3 Value 的往返实测均保留层级；原 `zIndex` 残留已修复，最终完整源、网表与详细 DRC 均恢复最初基线。新增 `check-source-roundtrip` 区分已声明的实验响应与普通 DRC 门禁，正式 Source 调度继续关闭。

自动绘图触发规则：明确提出辅助绘制后，先形成可审阅的操作方案；用户认可方案后，允许在方案范围内执行，不为每一步重复询问。目标文档或方案范围变化时暂停并更新方案。新项目默认 `explicit_batch`，要求方案认可、操作范围和目标快照约束。原理图器件放置执行器 v2 已实现工程 DEVICE 来源映射、API/画布角度换算和完整引脚回读检查，通过单次实机创建 R5 的独立回查（请求90°/画布270°，不镜像，BOM/PCB关闭）；其余组合尚未实测，首次 R4 的旧执行结果仍为 uncertain。

实验性 v3 执行器补充了空白原理图上的库器件导入、网络标号、正交多分支导线，以及最终逐引脚网表和详细 DRC 核对。每步检查完整源差异，部分完成、回读未知或验证失败时保留现场与目标锁。v3 已有模拟流程与固定脚本测试，也有历史真实尝试和局部修复记录，**通用电路端到端实机验收尚未完成**；不能宣称支持通用已有电路编辑或 PCB 写入。使用方法见[电路执行器契约](docs/circuit-executor.md)、[自动绘图策略](docs/autodraw-policy.md)与[实测记录](docs/live-api-verification.md)。

## 快速开始

2026-11-18 新增[非空白页增量编辑 v4](docs/incremental-editing.md)：4.1.100 实机完成三电阻闭环、三个标号和三组导线共 9 步，独立回查六个新引脚连接精确，原有源记录、8 个网表器件及 6 条详细 DRC 警告保持不变。模块保留在当前测试页，未调用保存。

非空白页新增电阻接入两个已有网络，已完成 3 步实机执行与独立复核。执行器从原生 SVG 读取 A4 内框和标题栏保留区，并在预检中核对编辑区域与新增支路线段。目标线组接触其他线组时预检拒绝。旧对象移动、删除、引脚重接和 PCB 写入不在当前实现范围内。[已有网络新增支路 v5](docs/branch-editing.md)

在项目目录运行：

```powershell
python -B src/design_assist.py connect
python -B src/design_assist.py status
python -B src/design_assist.py context
python -B src/design_assist.py guide --mode selection
python -B src/design_assist.py workflow --scope component --missing ratings
python -B src/design_assist.py capabilities --editor-version 4.1.100
python -B src/design_assist.py query --kind context
python -B src/design_assist.py query --kind audit --save
python -B src/design_assist.py schematic --save
python -B src/design_assist.py drawing-components
python -B src/design_assist.py capture-incremental-baseline --window-id '<窗口ID>'
python -B src/design_assist.py drawing-project-info
python -B src/design_assist.py drawing-pins --primitive-id '<画布器件图元ID>'
python -B src/design_assist.py inspect '<连接快照.json>' --designator U1 --depth 1
python -B src/design_assist.py new-task --mode schematic --goal '核对当前稳压器外围并指出缺失约束'
python -B src/design_assist.py new-task --mode selection --interaction co_decision --goal '与我逐项比较并确定稳压器选型'
python -B src/design_assist.py new-task --mode pcb --live --goal '分析 PCB 布局约束'
python -B src/design_assist.py new-task --mode pcb --pcb-phase routing --live --goal '复核布局后的关键网络布线'
python -B src/design_assist.py validate-task '<任务档案路径>'
python -B src/design_assist.py new-drawing-plan '<项目档案路径>' --request '为接口增加保护电路并列出连接方案'
python -B src/design_assist.py review-drawing-plan '<项目档案路径>' '<绘图计划路径>'
python -B src/design_assist.py drawing-trace '<项目档案路径>' '<绘图计划路径>'
python -B src/design_assist.py compare-design-audits '<修改前审计.json>' '<修改后审计.json>' --save
python -B src/design_assist.py drawing-feedback '<项目档案路径>' '<绘图计划路径>'
python -B src/design_assist.py handoff '<任务档案路径>'
```

项目级离线建档示例：

```powershell
python -B src/design_assist.py new-project --name '项目名称' --goal '板卡用途和目标'
python -B src/design_assist.py project-guide --stage framing
python -B src/design_assist.py project-review '<project.json>'
python -B src/design_assist.py validate-project '<project.json>'
python -B src/design_assist.py project-impact '<旧版本.json>' '<编辑版本.json>'
python -B src/design_assist.py project-revise '<旧版本.json>' '<编辑版本.json>' --reason '变更原因'
```

修订命令会保留两个输入文件的原始字节、生成修订档案和影响报告，并为归档内容生成 SHA256 清单；影响分析只沿档案中显式登记的关系传播。档案中的 `pending_reviews` 可用 `review_records` 按当前设计快照摘要关闭，项目审查报告同时列出阶段记录缺项、任务阻塞和待复核项。相对的 `task_path` 按项目 JSON 所在目录解析，关联任务须提供 `task_id` 与 `task_sha256`；任务文件变化后应更新引用并重新复核。详见项目设计文档。

可用 `bind-kicad-project-source '<project.json>' '<snapshot.json>'` 将 KiCad 磁盘或 live snapshot 绑定为新的项目修订，原 project 文件字节和上一版本会保留。修订新增 `sources/<id>` 待复核项；`project-review '<revision/project.json>'` 重核 snapshot 与 raw artifact SHA256，并报告来源仍匹配或需要复核。该绑定记录不代表项目阶段通过、CAD 被保存或设计已获认可。

Windows 可直接双击项目根目录的 `start-api.cmd`。脚本检查 Python、复用已有 bridge；需要启动时读取已安装的 `easyeda-api-skill`，检查 Node.js 18+ 和 `ws` 依赖，并在后台启动 bridge。关闭启动窗口后 bridge 继续运行。默认等待客户端 60 秒；未连接时按提示在 EDA 的 **API Gateway → 重新连接** 操作。脚本不能代替客户端安装/启用扩展。

命令行可运行 `start-api.cmd --timeout 0` 只保证 bridge 运行，或 `python -B src/design_assist.py connect --skill-dir '<技能目录>'` 指定位置；也支持 `EASYEDA_SKILL_DIR` 环境变量。默认依次查找用户目录 `.claude/skills/easyeda-api-skill`、`.codex/skills/easyeda-api-skill`。新启动日志写入外部 data 目录的 `runtime/`，每次连接状态保存到 `connections/`。多窗口时传 `--window-id`，不会改变全局活动窗口。自动化调用批处理可设置 `EASYEDA_ASSIST_NO_PAUSE=1`。退出码：0 为成功（`--timeout 0` 时仅表示 bridge 就绪），2 为运行错误，3 为客户端等待超时或需要选择窗口。

`context` 只调用固定的只读 API：当前工程、焦点文档、所选图元 ID 和按类型允许读取的属性。原理图支持元件与导线，PCB 支持元件、直线、过孔和铺铜；元件属性包括位号、制造商型号、供应商编号及自定义属性等。需要嘉立创EDA客户端及 API Gateway bridge 已连接；它不自动启动 bridge。多个窗口时用 `--window-id` 明确指定。`context --save` 会保存上下文并输出路径。

图元详情接口为 beta，每次最多读取 100 个对象的属性，完整 ID 列表保留。上下文 v2 分别记录详情不可用、ID 不一致、截断、字段缺失与读取报错；旧版 v1 上下文仍可导入。字段保留 API 原名和原始单位，单位/层映射尚未实板校准；`context` 不包含完整连接关系。

`schematic --save` 使用固定只读 API 归档原理图网表、哈希、工程/焦点身份和范围限制。`inspect` 按 `--designator`、`--component-id` 或 `--net` 查询关联元件及引脚网络。`--depth 1–3` 控制扩展轮数，`--limit 1–500` 限制返回元件数，截断显式标记。网表元件键不承诺等同画布图元 ID。详见 [连接查询](docs/connectivity.md)。

KiCad 当前支持显式指定磁盘工程文件的只读快照，不连接当前编辑器。用 KiCad 安装目录中的 `kicad-cli.exe` 与 `python.exe`（已在 10.0.8 验证）：

```powershell
python -B src/design_assist.py kicad-capture `
  --project 'D:\KiCad\Board\Board.kicad_pro' `
  --schematic 'D:\KiCad\Board\Board.kicad_sch' `
  --board 'D:\KiCad\Board\Board.kicad_pcb' `
  --kicad-cli 'D:\Kicad10.0.8\bin\kicad-cli.exe' `
  --kicad-python 'D:\Kicad10.0.8\bin\python.exe'
python -B src/design_assist.py kicad-inspect '<snapshot.json>' --designator U1 --depth 1
python -B src/design_assist.py kicad-inspect '<snapshot.json>' --net '+5V'
python -B src/design_assist.py kicad-inspect '<snapshot.json>' --designator U1 --save
python -B src/design_assist.py new-task --mode pcb --goal '审阅KiCad板的电气和布局问题' --kicad-snapshot '<snapshot.json>'
python -B src/design_assist.py handoff '<task.json>' --include-kicad-sources
python -B src/design_assist.py execution-backends
```

工程、原理图和 PCB 必须同目录且同名。采集器把工程、子目录原理图与本地 `.pretty` 库复制到临时目录，报告保存在项目旁的 `easyeda-设计助手-data/kicad-captures/`；新快照还记录工程目录及完整支持文件 inventory。`kicad-inspect` 只读快照中的网表，精确按位号或网络查连接，并验证网表哈希。`new-task --kicad-snapshot` 可将快照登记为待复核任务来源，`validate-task` 会重新核对 snapshot、artifact 和新快照绑定的工程 inventory。`handoff --include-kicad-sources` 把绑定 snapshot、原始 netlist/ERC/DRC 和 hash manifest 放进相对 `sources/` 目录；新磁盘快照与 live 来源还携带登记的工程/本地库文件，外部全局库不自动复制。旧磁盘快照没有工程目录时仅复制报告。磁盘路径与实时 PCB IPC 分开报告，编辑器未保存状态保持 unknown，详见 [KiCad 接入准备](docs/kicad-support-design.md)。

实时 PCB IPC 需要可选依赖，并且要绑定当前编辑器中的具体 PCB 工程。KiCad 10.0.8 Windows 可先读取 `%TEMP%\kicad\api.sock` 对应实例；多窗口时传入该 PCB 编辑器的 socket：

```powershell
$ipcVenv = Join-Path (Resolve-Path '..\easyeda-设计助手-data\runtime') 'kicad-ipc-venv'
python -m venv $ipcVenv
$ipcPython = Join-Path $ipcVenv 'Scripts\python.exe'
& $ipcPython -m pip install 'kicad-python>=0.9,<0.10'
& $ipcPython -B src/design_assist.py kicad-live-capture `
  --socket 'ipc://C:\Users\<用户>\AppData\Local\Temp\kicad\api.sock' `
  --project 'D:\Board\Board.kicad_pro' --board 'D:\Board\Board.kicad_pcb'
& $ipcPython -B src/design_assist.py new-task --mode pcb --goal '分析当前打开板的 DRC 和供电路径' `
  --kicad-snapshot '<live snapshot.json>'
& $ipcPython -B src/design_assist.py kicad-live-drc '<live snapshot.json>' `
  --socket '<目标 socket>' --kicad-cli 'D:\Kicad10.0.8\bin\kicad-cli.exe'
python -B src/design_assist.py kicad-export --kind pcb-gerbers `
  --project 'D:\Board\Board.kicad_pro' --board 'D:\Board\Board.kicad_pcb' `
  --kicad-cli 'D:\Kicad10.0.8\bin\kicad-cli.exe'
python -B src/design_assist.py kicad-capabilities
```

KiCad IPC 的实时快照包括活动 PCB 编辑器的内存画布源和选择集；KiCad 10 不报告文档是否 dirty，因此 `contains_unsaved_edits` 为 unknown。`kicad-live-drc` 把该内存板源写入独立临时工程副本运行 CLI；ERC/原理图一致性使用磁盘原理图。KiCad 输出与受限编辑计划不自动保存当前编辑器或代表工程验收。`kicad-export` 支持 `schematic-pdf/svg/bom/netlist` 和 `pcb-stats/gerbers/drill/position/ipc2581/ipcd356`，均绑定输入与输出 SHA256。

KiCad 原理图可用 `kicad-schematic-context '<Board.kicad_sch>'` 读取位号/UUID/位置/属性；`new-kicad-schematic-plan --project ... --schematic ... --request ... --symbol-library Device 'D:\Kicad10.0.8\share\kicad\symbols\Device.kicad_sym'` 创建候选计划并绑定外部 symbol 库文件 SHA256，`review-kicad-schematic-plan` 检查绑定和固定操作，`prepare-kicad-schematic-candidate` 在源工程隔离副本中改写并重导 SVG、XML 网表和 ERC，比较器件/属性、逐引脚网络映射与 ERC 新增项。首期支持单页及单单元 library symbol 放置/克隆、有限属性编辑、移动/旋转、正交线、局部/全局标号、节点、文字和矩形；需要通过明确 `expected_pin_net_changes` 声明改网。当前流程不写回源工程/编辑器，不包含未保存状态，不同步 PCB；子页和多单元/镜像符号会拒绝。候选审核输出不取代人工看图与电气复核。

若原理图已有 footprint 属性、PCB 尚缺器件封装，可用 `new-kicad-footprint-plan '<disk snapshot.json>' --project ... --schematic ... --board ... --library-path 'D:\Kicad10.0.8\share\kicad\footprints\LED_THT.pretty' --library-nickname LED_THT --footprint LED_D3.0mm --reference D4 --x-mm 40 --y-mm 30` 创建单器件计划；`review-kicad-footprint-plan` 核对工程/网表/库 hash，`prepare-kicad-footprint-candidate` 使用 KiCad 10 `pcbnew` 在隔离副本放置封装，校验原理图 UUID、位号、值、坐标和完整 pad→net，再运行 DRC 差分。同一工程/快照上有多个单器件计划时，可用 `new-kicad-footprint-batch-plan '<plan-1.json>' '<plan-2.json>' ...`、`review-kicad-footprint-batch-plan`、`prepare-kicad-footprint-batch-candidate` 合为一批，一次回读并运行 DRC 差分；手动路径要求每个封装明确给出位置。若要为整批新增器件自动建议位置，可用 `new-kicad-footprint-autoplace-plan '<batch-plan.json>'`、`review-kicad-footprint-autoplace-plan`、`prepare-kicad-footprint-autoplace-candidate`；其网格搜索避开现有封装包围盒并贴近同网焊盘/轨迹端点。自动候选仅限新增缺失封装，不移动已有器件；仍须看 DRC 差分并人工复核板边、禁布、机械、热和装配条件。所有 `prepare-kicad-*-candidate` 命令终端只显示摘要；完整 DRC/ERC/netlist 与差分保存在 `manifest.json` 及其哈希绑定的 artifacts 中。

当 KiCad 磁盘快照有未连接项时，`new-kicad-route-plan '<disk snapshot.json>' --project ... --schematic ... --board ... --router '<freerouting-cli.exe>'` 可建立全板剩余连接计划；重复使用 `--net '<精确网络名>'` 则只路由指定未连接网络。`review-kicad-route-plan` 核对输入和 router 摘要，`prepare-kicad-route-candidate` 运行 KiCad Specctra DSN → 外部 FreeRouting → SES → `pcbnew` staging 导入并合并选定网络 → 重填全板铜区 → DRC 差分。部分网络模式逐网检查未选网络走线几何保持不变；已选网络可能调整既有走线。新增 DRC 警告/错误全部留档，候选不写原工程。FreeRouting 是 GPL-3.0 外部工具，本项目不捆绑。

候选可以用固定入口另存为新工程包，并在搬动目录后复核：

```powershell
python -B src/design_assist.py export-kicad-candidate-project '<candidate/manifest.json>' --destination 'D:\KiCad\ReviewedCandidate' --license-file '<upstream/LICENSE>'
python -B src/design_assist.py review-kicad-release 'D:\KiCad\ReviewedCandidate\manifest.json'
```

目标目录必须尚不存在。包内 `project/` 是可打开的工程，`evidence/` 保留候选原始清单与全部检查证据，`licenses/` 携带显式传入的许可；manifest 用相对路径绑定 SHA256。支持原理图、单/批封装与自动放置、全板/指定网络布线候选。另存不修改原工程或编辑器；保留原有 DRC/ERC 状态，仍需看图和工程复核。全局库、绝对库路径和 3D 等外部资源可能还需补齐。

已认可的候选若要应用到新的隔离工程副本，可用 `new-kicad-apply-plan`、`review-kicad-apply-plan`、`approve-kicad-apply-plan` 与 `execute-kicad-apply-plan`。真实用户工程只能在展示 exact-hash 应用计划并取得明确认可后执行；应用后用 `kicad-apply-feedback '<apply-plan.json>' --snapshot '<after-capture/snapshot.json>'` 回传原建议验证项和显式依赖复核。未知执行不得自动重试；反馈不代表 CAD 或工程验收通过。详见[共享决策与反馈验收](docs/kicad-feedback-acceptance-20261201.md)。

任务证据交接使用 `handoff '<task.json>' --include-kicad-sources`，接收方运行 `import-handoff '<搬动后的包/manifest.json>'` 生成本机任务，再用 `validate-task` 检查。导入重核所有文件摘要、按相对清单绑定本机来源，保留原 task/snapshot；同一共享任务来源的 KiCad `drawing-feedback` 也会自动随包携带，导入后只作为历史复核证据。live 来源会携带已绑定的磁盘依赖，导入后标记为历史证据，不能直接用于 editor 写入或 live DRC 基线。老 live 包缺少依赖时明确要求重新导出；外部手册等仍需另行提供。

已有器件的整板布局候选使用 `new-kicad-layout-plan`、`review-kicad-layout-plan`、`prepare-kicad-layout-candidate`。计划必须明确至少一个固定器件；有任何 track/via/zone 的板直接拒绝。可选 `--route-intents <route-intents.json>` 声明关键网络端点、优先级、目标铜层，以及线束在两端的焊盘顺序。端点绑定位号、焊盘号和 KIID，网络名必须精确匹配快照；计划哈希包含完整 route intent。启用该项后，布局候选将同网 HPWL、两个正交路径估计、封装包围盒阻挡、同层路径交叉/重叠和线束顺序反转纳入评分，并在输出中标明详细布线仍待复核。该估计不建模扇出、差分规则、真实线宽/间距、回流或过孔路径。候选在隔离副本内处理，只移动未锁定 F.Cu 器件并逐封装/焊盘身份回读，不写回源工程。

线束意图示例中的 `pad_kiid` 应替换为本板实际焊盘 UUID。为简单网络省略线束字段：

```json
[
  {
    "net": "N_DATA_P",
    "source": {"reference": "J1", "pad": "1", "pad_kiid": "<J1-pad-1-kiid>"},
    "target": {"reference": "U1", "pad": "3", "pad_kiid": "<U1-pad-3-kiid>"},
    "priority": 100,
    "layer": "F.Cu",
    "bundle": "DATA",
    "source_order": 0,
    "target_order": 0
  }
]
```

创建计划时传入 `--route-intents '<route-intents.json>'`。线束成员必须使用一致的源/目标位号，并在两端分别使用唯一顺序号。候选评分只是布局筛选信号，最终路径仍由 FreeRouting/人工布线和 DRC 核实。

保存板的板框/铜区上下文可用 `kicad-board-context '<Board.kicad_pcb>'` 读取，输出 zone UUID、完整源 hash、网络/层、轮廓与锁定状态。`new-kicad-board-plan '<disk-snapshot.json>' --project ... --schematic ... --board ... --request ...` 创建固定计划，支持 `add_board_outline`、`add_copper_zone`、`replace_zone_outline`、`remove_copper_zone` 和 `refill_zones(scope=all-zones)`；之后用 `review-kicad-board-plan` 与 `prepare-kicad-board-candidate --kicad-cli ... --kicad-python ...` 在隔离副本执行。新增板框要求原板/封装都没有 Edge.Cuts，只开放简单直边闭合轮廓；锁定/keepout zone 拒绝修改。有剩余铜区时最后必须声明全板重填。staging 填充后仅合回填充多边形，其他源记录保持；KiCad 独立回读封装/焊盘/走线、板框和 zone 规则，再比较完整 DRC。可另存为新工程包；不覆盖源工程，不改变 editor。真实样板与失败诊断见[板框/铜区验收](docs/kicad-board-edit-acceptance-20261201.md)。

当前受限 PCB 编辑入口为 `new-kicad-pcb-plan`、`review-kicad-pcb-plan`、`approve-kicad-pcb-plan` 与 `execute-kicad-pcb-plan`。它要求实时 IPC 快照、具体操作计划和真实认可，每步按 KIID/网络/几何回读。2026-12-02 在隔离 MIT EasyPicoPCB 上真实 editor 验收了 `add_track`、`add_via` 和 `refill_zones`；回读成功，但测试 via 造成 1 条 `via_dangling` warning，反馈保持需复核。`remove_footprint` 按 KIID/位号/library ID/完整位置/全部 pad-net 清单绑定删除，已通过 mock IPC 测试，尚未真实 editor batch 验收。删除可能断开网络，必须另跑 `kicad-live-drc`；有 zone 时，封装/track/via/zone 几何变化要求最后补 `refill_zones(scope=all-zones)`。文档不自动保存或回滚，KiCad 10 save state 保持 unknown。详见[真实 batch 验收](docs/kicad-live-batch-acceptance-20261202.md)和[覆盖矩阵](docs/kicad-equivalence.md)。

`drawing-components` 提供当前页画布器件 ID。`drawing-pins --primitive-id '<画布ID>'` 固定只读查询该器件的引脚 ID、编号、名称、原始坐标、方向、长度和未连接标记，并归档目标身份与完整源。最多返回 500 个引脚，报告总数和截断；读不到器件/引脚、字段不兼容或读取期间编辑时失败。引脚坐标不表示网络连接，网表键不可直接代作画布 ID。2026-11-13 已在测试页验证 U1/R1/R2 共 20 个引脚；详见[实机验证记录](docs/live-api-verification.md)。

`new-task` 默认离线创建初稿；`--live` 会读取客户端，`--context <JSON>` 可导入之前的上下文。任务档案生成到项目旁的 `easyeda-设计助手-data/`；可设置绝对路径 `EASYEDA_ASSIST_DATA_DIR`。`handoff` 冻结当前记录并生成 SHA256 清单，作为设计意图输入交给审核项目；引用的外部资料尚不自动复制，审核方仍需补齐版本与原始证据。

## 交互模式、分析尺度与工程问题

`--interaction` 选择 agent 与用户如何协作，`--mode` 选择工程问题类型，`--scope` 选择分析范围；三者彼此独立。交互模式和分析范围可用于 `workflow`、`new-task` 和 `new-project`。`workflow`/`new-task` 还可用 `--signal` 登记跨模块或跨板耦合，`--missing` 指定需查证的事实。旧项目六阶段保持兼容。

| 交互模式 | 适用场景 | Agent 的工作方式 |
|---|---|---|
| `advice` | 一般咨询、快速检查或希望 agent 先给建议 | 直接分析并给出结论、依据、假设、风险和待确认项；默认模式 |
| `collaborative` | 用户明确要求共同准备绘图方案 | 收集目标和约束，形成具体可审阅方案；实际 CAD 写入仍须经过绘图方案认可和执行预检 |
| `co_decision` | 选型、拓扑、架构或其他需要用户逐项取舍的决策 | 按依赖拆分决策点；每轮给出推荐项和候选项，以相同条件比较依据、取舍、适用边界和风险；提出当前需要用户回答的问题，等待明确决定、记录后再推进依赖步骤 |

工程问题类型 `--mode` 继续从 `datasheet`、`selection`、`topology`、`schematic`、`pcb`、`local-check` 中选择。例如“共同决定选哪颗稳压器”应组合 `--mode selection --interaction co_decision`；“共同制定整板架构”可用 `--mode topology --interaction co_decision --scope board`。若涉及共享电源、时序、预算或多板关系，用 `--signal` 提升分析范围。

一般咨询可不建档，直接让 agent 按输出的指引回答：

```powershell
python -B src/design_assist.py workflow --interaction advice --scope component
```

用户明确要求共同准备绘图方案时，可创建协同绘图任务；将命令返回的 brief 交给当前 agent，补齐设计输入后由 agent 建立具体绘图计划。计划必须单独展示并取得用户认可，之后才可进入受限执行流程：

```powershell
python -B src/design_assist.py new-task --mode topology --interaction collaborative --scope module --goal '协助为接口保护模块制定并绘制方案'
```

### 启动逐步协同决策

简单咨询可先查看不建档的流程提示：

```powershell
python -B src/design_assist.py workflow --interaction co_decision --scope component --missing use_case --missing ratings
```

需要保留依据和用户选择时，创建任务档案：

```powershell
python -B src/design_assist.py new-task --mode selection --interaction co_decision --scope component --missing use_case --missing ratings --goal '与我逐项比较并确定稳压器选型'
```

命令会返回任务路径。让当前 agent 读取该目录的 `brief.md` 和 `task.json`，然后按 brief 与你逐轮讨论；需要当前 CAD 上下文时，在 EasyEDA 已连接的情况下加 `--live`。每轮只处理一个决策点：agent 先补问会改变选择的关键工况，再展示推荐和有意义的备选及证据，等待你明确选择、拒绝、暂缓或要求增加候选。你做出决定后，agent 将原话与理由写入对应建议，再继续相关的下一项；不会替你默认选择。讨论结束后可运行：

```powershell
python -B src/design_assist.py validate-task '<任务档案路径>'
```

长期或跨模块决策可创建项目档案，使协议写入生成的项目 `README.md`：

```powershell
python -B src/design_assist.py new-project --name '项目名称' --goal '与用户逐项比较并确定设计方案' --interaction co_decision --scope board
```

`co_decision` 是 agent 的交互流程配置，不是 CLI 对话状态机；CLI 生成指引与记录校验，实际问答由当前 agent 执行。该模式和任何 `--scope` 都不授予 CAD 写入权限；进入绘图时仍要单独走绘图方案认可流程。

下面六种 `--mode` 继续作为工程问题类型，不承担绘图授权：

| 模式 | 目的 |
|---|---|
| `datasheet` | 按具体问题快速查阅原手册、参数、引脚或应用图 |
| `selection` | 引导 agent 查关联元件/网络并按工况比较选型 |
| `topology` | 引导 agent 结合现有连接提供局部绘制方案 |
| `schematic` | 检查当前原理图局部连接、保护与外围 |
| `pcb` | 给出布线、回流、铺铜和局部布局建议 |
| `local-check` | 对用户指定的修改范围做影响分析与核对 |

这些模式提供工作指引与任务组织；工程推理、计算和建议由 agent 完成。

## 保留手册并按需查询

先创建 `datasheet` 任务，再导入本地 PDF 或 UTF-8 文本：

```powershell
python -B src/design_assist.py new-task --mode datasheet --goal '核对目标器件工作条件和外围要求'
python -B src/design_assist.py import-datasheet '<任务.json>' '<手册.pdf>' --mpn '<完整型号>' --manufacturer '<厂商>' --revision '<修订>'
python -B src/design_assist.py datasheets '<导入后任务.json>'
python -B src/design_assist.py datasheet-search '<访问清单 datasheet.json>' --query 'recommended operating'
python -B src/design_assist.py datasheet-page '<访问清单 datasheet.json>' --page 5
```

PDF 导入需可选依赖 `python -m pip install 'pypdf>=5,<7'`；纯文本导入仅使用标准库。含多个所选元件时用 `--primitive-id` 定位。导入生成新任务版本，保留原件、SHA256 和逐页搜索索引。扫描 PDF 保留原页访问，目前不做 OCR。

搜索按关键词返回页码及邻近文字；需结合完整页、型号和工况，必要时查看原图。导入不预生成分类摘录或参数结论。CAD 库中的手册链接可供 agent 的网页/PDF 工具访问，CLI 本身不联网下载。详见 [手册访问流程](docs/datasheets.md)。

## 当前进展

当前状态快照见 [KiCad 后端进度](docs/kicad-progress.md)，修订后的目标边界见 [KiCad 后端目标](docs/kicad-target.md)。截至 2026-12-02，首期 KiCad 10.0.8 provider 与第一组隔离 PCB editor batch 已完成验收；新增 via DRC finding 已保留为待复核，其他写操作类别、复杂编辑和完整工程等价仍未覆盖。

- 2026-12-01 将共享决策来源接入 KiCad 执行层：`bind-kicad-plan-origin` 为所有现有 KiCad native plan providers 绑定 project/task/recommendation/decision，`kicad-apply-trace` 串接来源、执行记录和目标当前版本。组合计划保留共同来源，live PCB IPC 每步前复核，来源变化时停止后续写入。MIT 样板 8 份计划记录引用同一来源，新板候选、原理图候选及隔离应用/追踪链均实测。完整回归 462 项通过，详见[应用与来源验收](docs/kicad-apply-acceptance-20261201.md)。
- 2026-12-01 增加 KiCad 原理图已有网络支路候选：精确绑定旧导线 UUID/完整源哈希、旧引脚/网表 witness，回读完整旧 UUID、导线规则/边多重集、junction、网表和 ERC。MIT EasyPicoPCB 隔离样板新增 R9 接入 R1 两条旧网，20→21 器件、117→119 连接端点，ERC 新增/消失均为 0；整页/局部 SVG 和带 MIT 许可 release 已复核，候选仍需工程审核。见[支路验收](docs/kicad-branch-acceptance-20261201.md)。
- 2026-12-01 支路 candidate 又在新建 MIT 样板副本完成 apply/trace/CLI 重采集集成；21 个原理图器件、119 个端点、R9 网络正确，源与 PCB 哈希保持。仅应用原理图造成的 1 个预期 `missing_footprint` parity 已记录，未被隐藏。
- 2026-12-01 完成 R9 链路的指定网络路由候选：只选 `Net-(D1-Pad1)`，未连接项 1→0；未选网络轨迹和 pad-net 保持，KiCad DRC 差分无新增项。候选已在新建 MIT 隔离副本应用、重采集并另存为 27 文件许可包；既有 2 error、17 warning、81 parity 仍明确保留。见[布线验收](docs/kicad-route-acceptance-20261201.md)。
- 2026-12-01/02 KiCad feedback 链路新增真实 editor 验收：live trace 保留 `document_saved=false`、`save_state=unknown`；执行后 DRC 原始报告及磁盘 schematic/project/library baseline 可重算。MIT 隔离批次新增 1 条 via dangling warning，feedback 标记需复核，engineering validation 保持 false。`kicad-pcb-feedback` CLI 的 parser/function 遮蔽已修复并加入回归测试。见[反馈验收](docs/kicad-feedback-acceptance-20261201.md)和[真实 batch 验收](docs/kicad-live-batch-acceptance-20261202.md)。
- 2026-12-01 补齐原理图→PCB 缺失封装衔接：原理图和旧 PCB 网名不同时，必须通过完整旧焊盘组及符号/封装/焊盘 UUID 证据建立一对一映射，禁止按名称猜测或合网；新增封装后有 zone 自动重填。R9 最终位置无新增 violation，补封装时的 1 个 unconnected 保留为 `review_required`；后续路由使其归零，初次 clearance 候选作为历史证据保留。
- KiCad 原理图支路候选新增 9 个测试；完整回归现为 462 项通过。

- 2026-12-01 新增板框与铜区 lifecycle 候选。MIT EasyPicoPCB 独立副本验证铜区轮廓重建、缺失板框恢复、删除/重建 zone 三条链，23 个封装及 202 段轨迹保持，均无新增 DRC finding；新增子进程超时和旧版/新版 zone 文件语法门禁。完整回归 427 项通过，详见[验收记录](docs/kicad-board-edit-acceptance-20261201.md)。
- 2026-12-01 收敛 KiCad 执行层：`new/review/approve/execute-kicad-apply-plan` 将已检查候选应用到关闭的同源磁盘工程。应用计划可绑定共用 project 的任务、建议和决策摘要；写入前核对完整 inventory、目标哈希、KiCad 进程/锁和一次性认可，保留备份、claim、intent、写后清单。只允许一个主 `.kicad_pcb`/`.kicad_sch` 差异，不提供跨文件事务或自动回滚。13 个隔离夹具测试、440 项完整回归通过；MIT 样板的新建隔离测试副本完成应用和 CLI 复核，DRC 为 2 error/17 warning/0 unconnected。测试数据中的模拟认可不等于真实工程认可，见[应用层验收](docs/kicad-apply-acceptance-20261201.md)。
- 2026-12-01/02 增加独立 `execution` provider 层：`execution/kicad.py` 维护 KiCad 操作白名单并延迟加载采集、候选、IPC、apply 和反馈实现；CLI 的 KiCad 入口经 provider 解析，EasyEDA bridge 保持独立。共享决策层不复制，未知操作不回退到另一 CAD 后端。2026-12-02 首次真实 KiCad 10 editor batch 已在 MIT 隔离样板验证 add_track/add_via/refill_zones、回读、DRC 差分和 feedback；新增 via dangling finding 保留为需复核。provider 契约见[KiCad 独立执行层](docs/kicad-execution-layer.md)，真实批次见[验收文档](docs/kicad-live-batch-acceptance-20261202.md)，完整回归为 535 tests / OK。
- 2026-12-01 完成精确身份绑定的 footprint 删除与铜区刷新门禁，补齐执行/回读和异常测试；新增候选另存工程包、迁移复核和任务交接导入。MIT EasyPicoPCB 原理图新增符号、自动摆放、指定网络布线三类候选已打包并由 KiCad CLI 重采集；新快照支持携带工程 inventory，完整工程交接导入后再次 CLI 采集保持 DRC 结果。406 项完整回归通过。保存为新目录已有路径，覆盖用户原工程和 live 保存仍未开放。见[12 月 1 日验收](docs/kicad-acceptance-20261201.md)。
- 2026-12-01 增加整板已有器件布局候选：仅处理无走线/过孔/铜区的隔离板，保留固定/锁定的连接器和机械件，以包围盒净距和全网 HPWL 优化，并逐对象回读。EasyPicoPCB 的 12 个可移动器件中有 11 个重新摆放，11 个固定器件保持；HPWL 782.75→532.87 mm，未连接项维持 75。候选新增丝印警告，仍需 DRC 与视觉复核。完整回归 414 项通过。
- 2026-11-30 KiCad 后端增加原理图单页候选（含外部符号库新增）、缺失 footprint 手动/批量/自动摆放候选、FreeRouting 全板/指定网络 autoroute candidate、KiCad 来源 handoff 和项目级 snapshot source revision。开源样板副本上新建 C1 后网表/ERC 门禁通过；D1/D2 批量与自动放置均经 pad→net/DRC 差分通过；FreeRouting 的全板和指定网络测试都无新增 DRC 错误；project-review 重核来源 raw artifact hash。CAD 候选均不写回源工程。PCB live batch 仍待确切计划认可，整板已有器件自动布局和安全候选回写尚未覆盖。见[覆盖矩阵](docs/kicad-equivalence.md)与[验收记录](docs/kicad-acceptance-20261130.md)。
- 2026-11-30 首期 KiCad 磁盘态接入之后，增加了 live PCB IPC/DRC/固定导出/受限计划，以及 KiCad 10 单页原理图隔离候选计划。R1.Value 候选用官方 CLI 导出 SVG、网表及 ERC，并通过已有器件和逐引脚网络保持检查；原项目不变。细节、边界和待认可的 exact PCB batch 见 [KiCad 验收记录](docs/kicad-acceptance-20261130.md)。

- 2026-11-18 完成 v4 非空白页实机增量实验和跨请求器件身份补齐修复；每步严格保护原对象，最终比对完整旧网表与详细 DRC。两电阻样本因新增 DRC 严格失败，清理后修订为三电阻闭环并完成 9 步验收，251 项回归全通过，历史失败结果和锁保留；见[增量编辑契约与证据](docs/incremental-editing.md)。
- 2026-11-17 完成历史 `zIndex` 残留恢复，经典属性后端的 U2 Name 与 C3 Value 往返及 C3 事先声明的确认实验，230 项回归全通过。完整源摘要、所有源记录、网表字节和详细 DRC 回到最初基线，无残留差异；原失败结果和四份历史锁保留。用法及实测边界见[修复与实验记录](docs/source-experiment.md)。
- 2026-11-17 在获明确授权的当前实验工程完成 U2 Name 单次写入、现场复核与独立恢复。新增单次实验日志、历史锁清单绑定和完整状态复核，212 项测试全通过；正向 `zIndex` 副作用使严格源验收失败，恢复后 Name/完整网表/详细 DRC 回到原基线但保留该源差异。正式 Source 调度保持关闭，见[实测记录](docs/source-validation.md)。
- 2026-11-17 前序迭代增加离线 Source 单属性候选、原始基线归档及证据核对；真实只读准备和旧数据负例通过，当时完整回归 199 项全通过。后续实测见上一条。
- 2026-11-17 完成独立网表/详细 DRC 比较、原始字节归档与结果重算、执行反馈和显式依赖复核清单；187 项测试全通过。客户端 4.1.100 两次只读实测获得一致连接及 6 条未变化的详细 DRC 警告，刷新证据仍未知；见[差分与反馈](docs/audit-and-feedback.md)。
- 2026-11-17 完成首期模式/范围、统一目录/查询、任务与决策来源追踪、多板显式端点记录和关闭状态下的 Source 属性适配器；v1/v2 计划认可语义分别保留，见[首期构建](docs/workflow-build.md)。
- 确立设计期建议与独立审核的项目边界。
- 提供固定读取与受限原理图新增操作的 API bridge 客户端。
- 提供任务记录格式和建议完整性检查。
- 已将所选图元的有限属性接入版本化上下文，并保留缺失与错误信息。
- 已提供六类任务的 agent 工作指引，新任务自动携带对应方法。
- 已支持原理图网表采集与局部连接查询；2026-11-13 实测导出 77 个元件，按 LED1 查询返回 4 个网络和 23 个元件（含目标），未截断。
- 已支持本地手册原件访问、按需搜索、完整页读取及可选原页渲染。
- 已提供项目级离线档案、六阶段指引、记录审查、显式依赖影响传播与修订归档；阶段是否通过和工程是否正确仍需人工/专项核验。
- 已实现“明确绘制请求 → 方案 → 用户认可 → 方案范围内写入”的受限执行链路；2026-11-14 v2 单器件创建及独立回查通过。首次 R4 的旧执行结果仍保留为 uncertain，其他参数组合及连线写入仍待验证。
- v3 已补充库归档/引脚几何预检、器件/标号/导线新增、旧图元保护及最终网表/DRC 核对；模拟测试覆盖成功、断连、DRC 警告、超时及日志写入失败，真实电路写入仍待验证。
- 2026-11-13 在辅助画图测试工程实测完整源、61 个器件图元、31 个网表元件、库搜索/详情及 20 个引脚；只读查询前后规范化源一致。新增 `drawing-pins`，90 项回归测试通过。次日获批放置测试新增 R4；原有图元与完整网表未变，测试器件与失败记录保留。
- 当前尚无 CLI 联网下载、OCR、实时库存或 UI 扩展。PCB 受限绘制已有4.1.100局部工具链实测，通用整板及真实电气性能验收仍待完成。工作指引不保证工程正确性，建议仍需证据与验证。

架构和流程见 [docs/architecture.md](docs/architecture.md) 与 [docs/workflow.md](docs/workflow.md)。KiCad 当前的磁盘态只读命令、实测证据和未完成范围见 [docs/kicad-support-design.md](docs/kicad-support-design.md)。

无客户端也可验证任务流程（输入为明确标注的虚构样例）：

```powershell
python -B src/design_assist.py new-task --mode schematic --context design/context.example.json --goal '演示稳压器局部检查任务'
```

源码直接运行使用 Python 3.11+，无第三方运行依赖。`pyproject.toml` 提供包元数据和预留命令入口；当前推荐源码运行，输出路径按源码项目位置计算。

运行基础测试：

```powershell
python -B -m unittest discover -s src -p 'test_*.py'
```

查询脚本集成测试需要 Node.js，通过模拟 API 执行实际 JavaScript；未安装 Node.js 时这组测试会跳过。Python CLI 本身不依赖 Node.js。
