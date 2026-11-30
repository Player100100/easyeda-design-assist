# KiCad 接入准备

## 目的与状态

为设计助手接入 KiCad 建立可复用的只读数据入口。主项目现已提供显式磁盘快照命令 `kicad-capture`、连接查询命令 `kicad-inspect`，以及将快照登记为任务候选来源的 `new-task --kicad-snapshot`；`kicad-pilot` 工具栏插件和实时 IPC 尚未接入。

当前第一阶段可读取用户明确指定的 KiCad 磁盘工程、查询该版本的原理图连接、查看 ERC/DRC 证据并形成带来源的建议；它不代表当前打开的编辑器状态。绘图写入、修改工程配置、安装或启用插件均不属于第一阶段。

## 主项目现状

- 工作流、任务、建议、用户决定和来源记录是 CAD 后端无关的，可继续复用。
- 实时连接并不后端无关：`connection.discover()`、`BridgeClient` 和 `queries.read_query()` 当前通过 EasyEDA API Gateway/bridge 采集。
- `validate_context()` 接受 EasyEDA 的 `source` 集合、项目/文档 UUID，以及 `schematic`/`pcb` 与数字 `documentType` 的固定映射。KiCad 的文件路径、项目名、板文件名和原理图 sheet path 不能伪造成这些字段。
- `operations.py` 约束的是 CAD 写操作及其验证状态，不应把“能读取 KiCad”登记成可写能力。
- 内核目前没有第三方运行依赖。`kicad-cli`、`pcbnew` 和 `kicad-python` 保持为可选的 KiCad 端工具，不能在导入核心包时成为必需依赖。
- 产物使用 `storage.external()` 写到项目源码目录之外；新接入应继续保留原始文件、SHA256、采集时间、方法和缺项，不覆盖设计决策。
- `kicad-capture` 当前按 KiCad 10.0.8 的 CLI/Python 目录进行实测。调用方明确提供 `.kicad_pro`、`.kicad_sch`、`.kicad_pcb`、`kicad-cli.exe` 和 KiCad `python.exe`；三个工程文件须同目录同主名。

## 推荐边界

将 CAD 采集拆成显式 provider，而不是扩展 EasyEDA bridge 的协议：

- EasyEDA provider 保持当前 bridge 行为、字段和历史 context 校验不变。
- KiCad 磁盘采集通过显式的 `kicad-capture` 命令调用，失败时停止，不访问 EasyEDA bridge，也不隐式回退到别的来源。实时 IPC 若接入，必须另有清晰的入口和采集状态。
- 工作流和任务仍使用 `selection`、`topology`、`schematic`、`pcb` 等问题类型。CAD 后端是数据来源，不是新的分析模式。
- 返回版本化的 `backend=kicad`, `capture_state=disk_files` 快照，不把 KiCad 结构塞进现有 context v1/v2。`new-task --kicad-snapshot` 将路径、snapshot SHA256 与原始 artifact 哈希绑定为候选来源，`validate-task` 重新读取并校验；项目级决策/绘图计划来源传播仍未接入。
- 统一快照同时保存规范化字段和原始 IPC/CLI 报告引用。未支持字段进入 `missing_fields`/`limitations`，不以默认值补齐，不将 CLI 磁盘状态说成编辑器中的实时状态。

其中磁盘态路径已落地为两个显式命令：`kicad-capture` 采集项目，`kicad-inspect` 只查询该快照的原始 XML 网表并先验哈希。它不经过 `connection.discover()`、EasyEDA bridge 或 IPC，也不接入任务 `context` v1/v2。

当前磁盘快照标记后端与 KiCad/pcbnew 版本、采集时间、工程/原理图/板的文件名和 SHA256、工程目录支持文件 inventory、采集方法、网表/ERC/DRC artifact 哈希、元件/引脚/网络关系及限制。为避免把本机路径写入长期记录，快照保留文件名和摘要，不保留完整绝对路径。磁盘哈希不能代表尚未保存的编辑器状态。未来实时 IPC 才需单独记录 `DocumentSpecifier` 和窗口身份。

## KiCad 数据入口

- 当前打开的 PCB：试验插件曾通过 KiCad 官方 IPC API 读取，但 Windows 多实例令牌/socket 仍不稳定；当前主项目命令不使用该路径。
- 原理图网表：通过 `kicad-cli sch export netlist --format kicadxml` 获取，再解析器件、引脚和网络节点。
- 电气/制造检查：通过 `kicad-cli sch erc --format json`、`kicad-cli pcb drc --format json --schematic-parity` 获取，并保留原始报告。
- `pcbnew` 可用于离线几何摘要和交叉核验；是否作为运行期采集器须另行验证，不把它与 IPC 的实时结果混为一谈。
- KiCad CLI 会在输入工程旁创建 `.kicad_prl`。主项目接入必须先把必要工程文件和本地 `.pretty` 库复制到临时工作目录，再运行 CLI；报告只写到外部数据目录，并校验源工程哈希不变。

当前实现把工程、子目录层级原理图、支持文件和本地 `.pretty` 库复制到临时目录，然后运行 `kicad-cli sch export netlist`、ERC、带 `--schematic-parity` 的 DRC 与 `pcbnew` 摘要读取。原始 XML/JSON、collector 日志和快照写入 `easyeda-设计助手-data/kicad-captures/`；副本生成的 `.kicad_prl` 随临时目录清理。成功返回前会核对快照 schema、输入身份以及 netlist/ERC/DRC 原始 artifact 文件和 SHA256。`kicad-inspect --save` 可将带 snapshot/netlist 哈希的连接查询写入 `easyeda-设计助手-data/kicad-queries/`。

## 试点证据

详细过程和数据位于仓库外层的 [`kicad-pilot`](../../../kicad-pilot/README.md)。已验证 PCB action 可读取 Arduino_Nano 板（6 个封装、29 个网络、0 走线/过孔/铜区），原板 SHA256 前后不变。

另以 KiCad 随包 `multichannel_mixer` 为有实际布局的静态样例：114 个元件、576 段走线、29 个过孔、6 个铜区；CLI 导出 80 个原理图网络、280 个网络节点。ERC 有 4 error、32 warning；DRC 有 12 error、91 warning 和 0 个未连接项，另有 115 个原理图 footprint-symbol mismatch warning。样例保留在 KiCad 安装目录，收集器使用临时副本。其库缺项和既有 DRC 结果只用于验证接入和报告格式，不能视为设计通过或制造结论。

Windows 多实例 IPC 尚不稳定：曾观察到项目管理器先启动时插件令牌与 socket 实例不匹配；PCB 编辑器先单独启动、项目管理器后启动时，直接客户端曾成功读取板，但随后连接再次被拒绝。GUI action 尚未在两种启动顺序下都完成复测。生产接入前须确认目标 KiCad 实例和活动文档，并为无连接、目标歧义、版本不兼容及读取期间文档变化提供明确失败状态。

## 分阶段工作

1. **已完成：磁盘态只读路径。** `kicad-capture` 运行 CLI/ERC/DRC 和 PCB 摘要；`kicad-inspect` 从该快照的原始网表按位号或网络查询，`--save` 可归档查询。采集与查询都不调用 EasyEDA bridge。
2. **已完成：保存与完整性检查。** 采集前后比较主设计文件哈希，并在临时目录核对工程支持文件与本地 `.pretty` 库 inventory；原始 XML/JSON、日志和快照写到源码仓库外。查询限制文件大小/深度/结果数，校验 snapshot 和 netlist 身份，不扩展空名网络。
3. **已实测：KiCad 10.0.8 示例。** `multichannel_mixer` 返回 114 个元件、80 个网络、280 个网络节点、576 段走线、29 个过孔和 6 个铜区；IC1/+12V 查询及查询归档通过。
4. **已完成：任务级证据绑定。** `new-task --kicad-snapshot` 将明确的磁盘快照登记为 candidate source；snapshot/artifact 缺失或哈希变化时 `validate-task` 失败。source 不会自动视为 reviewed，建议须引用 source ID 并先复核。
5. **待完成：项目级来源传播。** KiCad task source 尚未绑定 `new-drawing-plan` origin；handoff 不会复制外部快照目录，接收方须能访问原始 data 路径。
6. **待完成：实时编辑器 IPC。** 复测项目管理器与 PCB 编辑器不同启动顺序，确定 socket/token 与目标文档绑定；2026-11-30 当前默认 socket 能返回 KiCad 10.0.8 版本，但 `GetOpenDocuments(PCB)` 返回 `no handler available`，没有取得 PCB 文档处理器。磁盘采集不能包含未保存编辑。
7. CAD 写入、工程设置修改及插件自动安装不在当前实现或本轮授权范围内。

### 2026-11-30 主项目接入实现

- 新增 `kicad-capture`：显式传入同目录同主名的工程、原理图、PCB 文件及 KiCad 10.0.8 CLI/Python 路径；临时副本运行 netlist/ERC/DRC 和 PCB 摘要，哈希检查主文件与支持库，报告与原始证据写入外部数据目录。
- 新增 `kicad-inspect`：按位号或精确网络从同一份 XML 网表查询，校验 artifact 哈希、限制深度和返回量，不扩展空名网络；`--save` 保存外部查询记录。
- 在 KiCad 随包 `multichannel_mixer` 上实跑采集和 IC1/+12V 查询：114 个原理图元件、80 个网络、280 个网络节点；PCB 有 114 个封装、576 段走线、29 个过孔和 6 个铜区。ERC 为 4 error/32 warning；DRC 为 12 error/91 warning、0 个未连接项，另有 115 个 schematic parity warning。该示例含既有问题，不作设计通过结论。
- 实跑前后 `.kicad_pro`、`.kicad_sch`、`.kicad_pcb` 哈希一致，源目录未生成 `.kicad_prl`；已验证快照及连接查询均能写到项目源码树外。
- 连接查询测试覆盖位号/网络、空名网络、哈希篡改、路径越界、查询上限和 EasyEDA bridge 隔离；完整项目测试结果在 README 当前进展中记录。
- 真实任务引用验证通过：任务 `task-20261130T042957Z-266927dd6904` 绑定来源 `kicad-f1a7678f0e7c`，`validate-task` 重核 snapshot 和 3 个 artifact 后返回 valid；source 保持 candidate，等待 agent 复核。
- 本轮完整回归 `python -B -m unittest discover -s src -p 'test_*.py'`：338 项测试通过；`python -B -m compileall -q src` 和 `git diff --check` 通过。KiCad 回归覆盖源哈希变更、缺失 artifact 拒绝成功、子目录层级原理图和本地 `.pretty` 文件采集。示例快照归档 ID 为 `kicad-20261129T144515Z-dfd85dc87ff2`，SHA256 为 `f1a7678f0e7c3fde1a25027b8f673cf534c04e807ae097cecba437ff4f8c7edf`。IC1 的 `--save` 邻接查询归档 ID 为 `kicad-query-20261130T041243Z-c27a522693ce.json`，SHA256 为 `6961c421de21ae085e000ed6a89f9aaa93e0079603a339e7d6b57e3bbb8ddcb1`，绑定 snapshot/netlist 哈希并返回 30 个器件、6 个网络。
- 采集验证的源文件 SHA256：项目 `807c61189a57affdecbf94b59ce69559e3efb56abaad0ac638fdd1c27e64cb7c`，原理图 `95d79da90c27ca4600071da822b864603f1004751bf7e0e8fcfc3a2810f2a061`，PCB `6e89432d585d6870372c721c0babab2926815e4226de88a2b5d582bb75952854`；采集后重新计算仍一致。2026-11-30 实测当前 KiCad 窗口时，默认 IPC socket 拒绝连接，因此本轮结果明确为磁盘态。

## 接入验收门槛

- 无 KiCad 安装时，主项目原有导入、CLI 和测试仍可运行。
- EasyEDA 原有命令行为不变；显式调用 KiCad 命令不访问 EasyEDA bridge。
- 快照标记 `backend=kicad`、`capture_state=disk_files`，保留主文件和支持文件哈希以及原始报告。
- 磁盘快照明确不覆盖实时编辑器状态；实时 IPC 尚未实现，未来接入须核对目标窗口、文档身份及采集前后状态。
- CLI 失败、超时、文件缺失、库缺项和不支持字段均明确报告并保留诊断结果。
- 收集器不修改源 `.kicad_pro`、`.kicad_sch` 或 `.kicad_pcb`，并在测试中验证哈希不变。
- 本地 `.pretty`/库表随输入 inventory 记录哈希；采集期间支持文件变化会拒绝生成成功快照。
- `kicad-inspect` 只能读取快照目录内、哈希匹配的 `netlist.xml`，按精确位号/网络提供有界结果。
- KiCad 特定运行时和依赖不污染核心安装；写能力默认关闭。

## 待决项

- 用户主要以“当前打开的板”为入口，还是以显式 KiCad 项目路径作为入口；两者可能都需要，但必须分别定义实时性。
- 首个支持版本是否仅限 KiCad 10.0.8，还是按 IPC/API 兼容版本声明范围。
- 原理图是否首期只用 CLI 网表，或还要支持打开原理图编辑器的实时 IPC。
