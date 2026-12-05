# KiCad 接入准备

## 目的与状态

为设计助手接入 KiCad 建立独立数据与执行 provider。当前 provider 边界和白名单见[KiCad 独立执行层](kicad-execution-layer.md)。主项目现已有 `kicad-capture`/`kicad-inspect` 磁盘路径、`kicad-live-capture`/`kicad-live-drc` 官方 PCB IPC 路径、`kicad-export` 固定导出和受限 `kicad-pcb-plan` 编辑入口；磁盘/IPC 快照可绑定为候选来源。完整 EasyEDA→KiCad 能力映射及差异见[覆盖矩阵](kicad-equivalence.md)。

当前官方 IPC provider 只覆盖 PCB。KiCad 10 的 `kicad-python.Schematic` API 标注文档为 KiCad 11 加入；本机 `GetOpenDocuments(SCHEMATIC)` 没有 handler。已增加 KiCad 10 单页原理图磁盘候选流程：保留 S-expression 未修改区域原始文本跨度，在独立副本上应用固定操作并经 CLI 网表/ERC/SVG 验证；候选不会写回用户工程或打开的编辑器。参见[覆盖矩阵](kicad-equivalence.md)与[验收记录](kicad-acceptance-20261130.md)。

2026-12-03 增加只读[原理图可读性报告与版式策略](kicad-schematic-readability.md)，限定纸张/功能框/字段位置改动并对无电气变化候选重核完整引脚网络，不引入自动通用重排。

## 主项目现状

- 工作流、任务、建议、用户决定和来源记录是 CAD 后端无关的，可继续复用。
- 实时连接并不后端无关：`connection.discover()`、`BridgeClient` 和 `queries.read_query()` 当前通过 EasyEDA API Gateway/bridge 采集。
- `validate_context()` 接受 EasyEDA 的 `source` 集合、项目/文档 UUID，以及 `schematic`/`pcb` 与数字 `documentType` 的固定映射。KiCad 的文件路径、项目名、板文件名和原理图 sheet path 不能伪造成这些字段。
- `operations.py` 约束的是 CAD 写操作及其验证状态，不应把“能读取 KiCad”登记成可写能力。
- 内核目前没有第三方运行依赖。`kicad-cli`、`pcbnew` 和 `kicad-python` 保持为可选的 KiCad 端工具，不能在导入核心包时成为必需依赖。
- 产物使用 `storage.external()` 写到项目源码目录之外；新接入应继续保留原始文件、SHA256、采集时间、方法和缺项，不覆盖设计决策。
- `kicad-capture` 当前按 KiCad 10.0.8 的 CLI/Python 目录进行实测。调用方明确提供 `.kicad_pro`、`.kicad_sch`、`.kicad_pcb`、`kicad-cli.exe` 和 KiCad `python.exe`；三个工程文件须同目录同主名。

## 推荐边界

KiCad 应用结果现可经 `kicad-apply-feedback <apply-plan> [--snapshot <after-capture>]` 返回共享建议 validation 和项目显式依赖复核图。新 apply plan 归档 project/task 原字节并绑定哈希；原件改版/丢失后仍保留冻结验证动作，报告当前来源漂移。写后 CLI 快照必须属于该应用的同目录完整工程版本，ERC/DRC/parity 和未知项保留；不修改决定/验收。MIT R9 样板串接 4 个显式复核对象，证据见[反馈验收](kicad-feedback-acceptance-20261201.md)。

现有 KiCad native plans 已接入共享来源：`bind-kicad-plan-origin` 绑定 project/task/recommendation/decision，创建新 revision 并保留旧计划；各原生 review 重核 context，组合计划保留子计划来源，live PCB 每步复核。候选 manifest 和结果携带 context，应用计划继承且拒绝换成另一份来源；`kicad-apply-trace` 只读追踪执行、当前目标和来源漂移。它们沿用原项目决策模型，没有再建一套 KiCad 决策层。

本次接入按“共享决策层、独立 CAD 执行层”收敛：继续使用已有 project/task、工程方法、建议和用户决定。KiCad 的候选及 IPC 是执行层 provider；不另建一套选型/决策系统。统一候选应用入口 `new/review/approve/execute-kicad-apply-plan` 可通过 `--decision-project`、`--task`、`--recommendation-id` 和 `--decision-id` 绑定原有 `traceability.make_origin` 与 project execution digest，决策变化会使应用复核失效。应用只替换一个已存在的主 PCB 或原理图文件，源工程/库 inventory 保持，写入前须有具体计划认可、关闭目标 KiCad 工程并无锁，保留备份和写后证据。此处的“统一”是各类候选共用落盘入口，不表示 EasyEDA 与 KiCad 原始计划字段完全相同。

将 CAD 采集拆成显式 provider，而不是扩展 EasyEDA bridge 的协议：

- EasyEDA provider 保持当前 bridge 行为、字段和历史 context 校验不变。
- KiCad 磁盘采集通过显式的 `kicad-capture` 命令调用，失败时停止，不访问 EasyEDA bridge，也不隐式回退到别的来源。实时 IPC 若接入，必须另有清晰的入口和采集状态。
- 工作流和任务仍使用 `selection`、`topology`、`schematic`、`pcb` 等问题类型。CAD 后端是数据来源，不是新的分析模式。
- 返回版本化的 `backend=kicad`, `capture_state=disk_files` 快照，不把 KiCad 结构塞进现有 context v1/v2。`new-task --kicad-snapshot` 将路径、snapshot SHA256 与原始 artifact 哈希绑定为候选来源，`validate-task` 重新读取并校验；项目/native plan 来源和 apply 反馈已经接入共享模型，live IPC 批次反馈及 product 交接自动携带执行反馈仍待接入。
- 统一快照同时保存规范化字段和原始 IPC/CLI 报告引用。未支持字段进入 `missing_fields`/`limitations`，不以默认值补齐，不将 CLI 磁盘状态说成编辑器中的实时状态。

磁盘态路径由 `kicad-capture`/`kicad-inspect` 完成；IPC 路径由 `kicad-live-capture`/`kicad-live-drc` 完成。IPC 使用可选 `kicad-python>=0.9,<0.10`，按 `DocumentSpecifier` 的工程/板文件身份唯一绑定，并在采集前后比较原始 PCB 源。KiCad 10 不报告 document dirty 状态，`contains_unsaved_edits=null` 表示 unknown。live DRC 把 IPC 板源写进临时副本运行；原理图/ ERC 输入仍来自磁盘工程。

磁盘快照标记 KiCad/pcbnew 版本、采集时间、工程文件和支持文件哈希、原始网表/ERC/DRC artifact 哈希以及限制；为避免泄露磁盘位置只保存文件名和哈希。live IPC 快照另存 `DocumentSpecifier` project/board 身份、内存 PCB 源 SHA256、selection、完整封装/pad/track/via/zone、net classes 与 stackup，并再次核对采集期间 PCB 源、磁盘 project/board 与支持文件稳定。KiCad 10 dirty 状态保持 unknown。

## KiCad 数据入口

2026-12-01 已在 MIT EasyPicoPCB 的 R9 支路串接“原理图候选 → UUID/pad-net witness 补封装 → 指定网络布线 → 单 PCB 隔离应用 → CLI 重采集 → 许可包迁移复核”。未连接项 1→0，未选网络轨迹保持，KiCad DRC/parity 无新增项；既有问题保留。路由保存触发的 `.kicad_pro` 迁移只归档为 evidence，候选工程设置恢复原字节。详细范围和 acceptance hash 见[布线验收](kicad-route-acceptance-20261201.md)。

已有原理图网络支路先使用 `kicad-schematic-branch-context <snapshot.json> --schematic <file>` 获取从同源网表绑定的旧引脚/导线锚点，再以 `new-kicad-schematic-plan --connectivity-snapshot <snapshot.json>` 创建方案，列入 `add_branch_wire` 和新增器件操作。review/prepare 复用现有原理图候选入口；固定流程只允许新支路，完整旧网络与 ERC 必须保持。验收和限制见[支路记录](kicad-branch-acceptance-20261201.md)。

- 当前打开的 PCB：`kicad-live-capture` 通过官方 `kicad-python` IPC 读到唯一 PCB handler；`--project`/`--board` 绑定目标身份。socket 多实例仍要求显式选择和对比。
- 原理图网表：通过 `kicad-cli sch export netlist --format kicadxml` 获取，再解析器件、引脚和网络节点。
- 电气/制造检查：通过 `kicad-cli sch erc --format json`、`kicad-cli pcb drc --format json --schematic-parity` 获取，并保留原始报告。
- `pcbnew` 可用于临时磁盘副本几何摘要；实时读取单独使用官方 IPC，快照 `capture_state` 区分两种来源。
- KiCad CLI 会在输入工程旁创建 `.kicad_prl`。主项目接入必须先把必要工程文件和本地 `.pretty` 库复制到临时工作目录，再运行 CLI；报告只写到外部数据目录，并校验源工程哈希不变。

`kicad-capture` 复制工程、支持文件、层级原理图和本地 `.pretty` 库至临时目录运行 CLI/`pcbnew`，不写回源工程；`kicad-inspect` 按哈希核验查询。`kicad-live-drc` 取已绑定的当前 PCB 原始 IPC 源在临时副本运行 CLI DRC。`kicad-export` 为明确列出的 10 类 PDF/SVG/BOM/netlist/制造输出写 manifest 和 SHA256。`kicad-pcb-plan` 只调度白名单操作，用户确认具体计划后逐步执行与读取。

## 试点证据

详细过程和数据位于仓库外层的 [`kicad-pilot`](../../../kicad-pilot/README.md)。已验证 PCB action 可读取 Arduino_Nano 板（6 个封装、29 个网络、0 走线/过孔/铜区），原板 SHA256 前后不变。

另以 KiCad 随包 `multichannel_mixer` 为有实际布局的静态样例：114 个元件、576 段走线、29 个过孔、6 个铜区；CLI 导出 80 个原理图网络、280 个网络节点。ERC 有 4 error、32 warning；DRC 有 12 error、91 warning 和 0 个未连接项，另有 115 个原理图 footprint-symbol mismatch warning。样例保留在 KiCad 安装目录，收集器使用临时副本。其库缺项和既有 DRC 结果只用于验证接入和报告格式，不能视为设计通过或制造结论。

Windows 多实例 IPC 尚不稳定：曾观察到项目管理器先启动时插件令牌与 socket 实例不匹配；PCB 编辑器先单独启动、项目管理器后启动时，直接客户端曾成功读取板，但随后连接再次被拒绝。GUI action 尚未在两种启动顺序下都完成复测。生产接入前须确认目标 KiCad 实例和活动文档，并为无连接、目标歧义、版本不兼容及读取期间文档变化提供明确失败状态。

## 分阶段工作

板框/铜区候选已补入 `kicad-board-context`、`new/review-kicad-board-plan` 和 `prepare-kicad-board-candidate`。固定支持新增简单板框、zone 新增/轮廓替换/删除以及最后一次全板重填；staging 只回合填充几何，保留其他源记录，经 KiCad 独立回读和 DRC 差分。MIT EasyPicoPCB 三类候选均无新增 finding，427 项完整回归通过，详见[板框/铜区验收](kicad-board-edit-acceptance-20261201.md)。规则/物理叠层、源工程回写和 live 保存仍未覆盖。


2026-12-01 增加精确 `remove_footprint`（mock IPC 验证，真实 batch 未验收）及有 zones 时封装移动/旋转/删除后强制 refill。候选现在可用 `export-kicad-candidate-project <candidate-manifest> --destination <新目录> --license-file <许可原件>` 另存为带相对 manifest 的新 KiCad 工程，并用 `review-kicad-release <release-manifest>` 在搬动后复核；不覆盖原工程或保存 live editor。task 交接包新增 `import-handoff <搬动后的包/manifest.json>`，重核相对清单并建立本机任务；live 包携带采集时绑定的磁盘依赖，导入 snapshot 作为历史证据，必须重新采集才可进行 live 写入/DRC。整板已有器件布局 candidate 现在只对无 track/via/zone 的板开放，固定锁定器件、优化其余 F.Cu 器件并保留完整身份，仍需 DRC/视觉复核。三类 MIT EasyPicoPCB 工程包已用 KiCad CLI 重采集，414 项完整回归通过，详见[增量验收](kicad-acceptance-20261201.md)。下面 11 月 30 日阶段记录作为历史范围保留。

1. **已实测：磁盘数据路径。** 随包 `multichannel_mixer`、MIT EasyPicoPCB 的网表/ERC/DRC/查询归档均可重复运行。
2. **已实测：live PCB IPC。** KiCad 10.0.8 独立 editor 返回唯一 PCB handler；当前快照绑定 project/board identity、选择、封装焊盘、线、孔、铜区、网类与叠层。
3. **已实测：live source DRC。** EasyPicoPCB 当前 PCB 原始 IPC 源写入独立临时工程后运行 KiCad 10.0.8 DRC；返回 2 error/17 warning/80 schematic parity。所用磁盘 ERC 和 schematic parity input 仍是保存版本。
4. **已实测：离线输出。** EasyPicoPCB 完成 PDF/SVG/BOM/netlist 与 PCB stats/Gerber/钻孔/坐标/IPC-2581/IPC-D-356 固定导出和哈希记录。
5. **已实测/已实现：IPC primitive。** 在隔离副本中移动并恢复封装，添加并移除 track/via，创建铜区、重填与回读。固定 plan 另支持按 KIID 修改 Value/datasheet/description；Value `LED`→`Green LED` 已通过 mock IPC 事务及写后回读测试，真实 editor batch 尚待验收。重填可能重建全部填充几何，非逐字节回滚；新线/孔/区预检强制后续 `refill_zones(scope=all-zones)`。
6. **已实现、待真实工程验收的端到端 batch：** live PCB plan 绑定快照，检查 operation/对象/网络/图层，展示 hash，真实认可后一次性 claim，并逐步记录 intent/commit/KIID readback；现在另存 approval/result receipt，可用 `kicad-pcb-trace` 追踪执行后 source 和保存状态。只支持矩阵列出的 operation，不自动保存或自动 DRC；`save_state=unknown` 继续保持。
7. **已实现/单例实测：** KiCad 10 单页原理图候选编辑与差分门禁；EasyPicoPCB R1.Value 属性候选经 CLI 输出，20 个器件元数据和 117 个已连接引脚网络映射一致，ERC 无新增项；源文件和 PCB 未修改。其它图元操作已有单测，尚未逐一做真实工程 CLI 验收。
8. **部分实现并完成样板验证：** 原理图 candidate 可从 SHA256 绑定的 `.kicad_sym` 加入单单元符号，也可对旧符号做限定编辑；新增 Device:C 连至两个全局网络后，完整器件/netlist/ERC 差分通过。为原理图已有而 PCB 缺失的器件支持单个/同源批量计划和网锚点自动布局候选；MIT EasyPicoPCB 隔离副本一次自动恢复 D1/D2，坐标与原焊盘锚点一致，UUID/pad-net 回读通过，DRC 无新增 violation。自动器只定位新增缺失封装，尚未优化整板已有器件。外部 FreeRouting 2.6.0 支持全板路由和指定网络路由；指定 J1-Pad1 时双 open-net 降至一个，未选网络几何保持且无新增 DRC 错误/警告/未连接项。`bind-kicad-project-source` 保留原 project、为新修订绑定 snapshot/artifact hashes，`project-review` 检查来源状态。详细工具 license/hash 与验收结果见[验收记录](kicad-acceptance-20261130.md)。
9. **部分完成/待扩展：** `bind-kicad-project-source` 保留原 project 字节并生成带 snapshot/artifact hash 的新 revision；`project-review` 会重核来源并显式报告 `candidate_matches`/`needs_review`。handoff 可选携带 KiCad snapshot 和 CLI artifacts；完整工程/外部库和 live object identity 尚未做统一发布 manifest。仍待 KiCad 11 原理图 IPC、候选安全回写、整板已有器件自动布局、footprint 删除/既有对象任意编辑/重连、完整制造包复核。

2026-11-30 本轮实现与样板验收证据见[验收记录](kicad-acceptance-20261130.md)。

### 2026-11-30 主项目接入实现

- 新增 `kicad-capture`：显式传入同目录同主名的工程、原理图、PCB 文件及 KiCad 10.0.8 CLI/Python 路径；临时副本运行 netlist/ERC/DRC 和 PCB 摘要，哈希检查主文件与支持库，报告与原始证据写入外部数据目录。
- 新增 `kicad-inspect`：按位号或精确网络从同一份 XML 网表查询，校验 artifact 哈希、限制深度和返回量，不扩展空名网络；`--save` 保存外部查询记录。
- 在 KiCad 随包 `multichannel_mixer` 上实跑采集和 IC1/+12V 查询：114 个原理图元件、80 个网络、280 个网络节点；PCB 有 114 个封装、576 段走线、29 个过孔和 6 个铜区。ERC 为 4 error/32 warning；DRC 为 12 error/91 warning、0 个未连接项，另有 115 个 schematic parity warning。该示例含既有问题，不作设计通过结论。
- 实跑前后 `.kicad_pro`、`.kicad_sch`、`.kicad_pcb` 哈希一致，源目录未生成 `.kicad_prl`；已验证快照及连接查询均能写到项目源码树外。
- 连接查询测试覆盖位号/网络、空名网络、哈希篡改、路径越界、查询上限和 EasyEDA bridge 隔离；完整项目测试结果在 README 当前进展中记录。
- 真实任务引用验证通过：任务 `task-20261130T042957Z-266927dd6904` 绑定来源 `kicad-f1a7678f0e7c`，`validate-task` 重核 snapshot 和 3 个 artifact 后返回 valid；source 保持 candidate，等待 agent 复核。
- KiCad 磁盘态接入当时的历史回归 `python -B -m unittest discover -s src -p 'test_*.py'` 为 336 项；当前覆盖面及验收结果以 [KiCad 验收记录](kicad-acceptance-20261130.md) 为准。示例快照归档 ID 为 `kicad-20261129T144515Z-dfd85dc87ff2`，SHA256 为 `f1a7678f0e7c3fde1a25027b8f673cf534c04e807ae097cecba437ff4f8c7edf`。IC1 的 `--save` 邻接查询归档 ID 为 `kicad-query-20261130T041243Z-c27a522693ce.json`，SHA256 为 `6961c421de21ae085e000ed6a89f9aaa93e0079603a339e7d6b57e3bbb8ddcb1`，绑定 snapshot/netlist 哈希并返回 30 个器件、6 个网络。
- 采集验证的源文件 SHA256：项目 `807c61189a57affdecbf94b59ce69559e3efb56abaad0ac638fdd1c27e64cb7c`，原理图 `95d79da90c27ca4600071da822b864603f1004751bf7e0e8fcfc3a2810f2a061`，PCB `6e89432d585d6870372c721c0babab2926815e4226de88a2b5d582bb75952854`；采集后重新计算仍一致。2026-11-30 实测当前 KiCad 窗口时，默认 IPC socket 拒绝连接，因此本轮结果明确为磁盘态。

## 接入验收门槛

- 无 KiCad 安装时，主项目原有导入、CLI 和测试仍可运行。
- EasyEDA 原有命令行为不变；显式调用 KiCad 命令不访问 EasyEDA bridge。
- 快照标记 `backend=kicad`、`capture_state=disk_files`，保留主文件和支持文件哈希以及原始报告。
- 磁盘快照不覆盖实时编辑器状态；当前 PCB IPC 已有独立实现和身份核对，原理图 IPC 仍受 KiCad 10 handler 限制。上文 11 月 30 日早期磁盘接入记录保留为历史。
- CLI 失败、超时、文件缺失、库缺项和不支持字段均明确报告并保留诊断结果。
- 收集器不修改源 `.kicad_pro`、`.kicad_sch` 或 `.kicad_pcb`，并在测试中验证哈希不变。
- 本地 `.pretty`/库表随输入 inventory 记录哈希；采集期间支持文件变化会拒绝生成成功快照。
- `kicad-inspect` 只能读取快照目录内、哈希匹配的 `netlist.xml`，按精确位号/网络提供有界结果。
- KiCad 特定运行时和依赖不污染核心安装；写能力默认关闭。

## 待决项

- 用户主要以“当前打开的板”为入口，还是以显式 KiCad 项目路径作为入口；两者可能都需要，但必须分别定义实时性。
- 首个支持版本是否仅限 KiCad 10.0.8，还是按 IPC/API 兼容版本声明范围。
- 原理图是否首期只用 CLI 网表，或还要支持打开原理图编辑器的实时 IPC。
