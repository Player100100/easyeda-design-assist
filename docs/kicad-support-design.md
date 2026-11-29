# KiCad 接入准备

## 目的与状态

为设计助手后续支持 KiCad 建立可复用的只读数据入口。当前是设计准备，不代表主项目已经支持 KiCad；`kicad-pilot` 中的插件和报告尚未接入主项目 CLI、任务数据或调度。

第一阶段只需让 agent 能读取当前工程事实、查询原理图连接、查看 ERC/DRC 证据并形成带来源的建议。绘图写入、修改工程配置、安装或启用插件均不属于第一阶段。

## 主项目现状

- 工作流、任务、建议、用户决定和来源记录是 CAD 后端无关的，可继续复用。
- 实时连接并不后端无关：`connection.discover()`、`BridgeClient` 和 `queries.read_query()` 当前通过 EasyEDA API Gateway/bridge 采集。
- `validate_context()` 接受 EasyEDA 的 `source` 集合、项目/文档 UUID，以及 `schematic`/`pcb` 与数字 `documentType` 的固定映射。KiCad 的文件路径、项目名、板文件名和原理图 sheet path 不能伪造成这些字段。
- `operations.py` 约束的是 CAD 写操作及其验证状态，不应把“能读取 KiCad”登记成可写能力。
- 内核目前没有第三方运行依赖。`kicad-cli`、`pcbnew` 和 `kicad-python` 应保持为可选的 KiCad 端工具，不能在导入核心包时成为必需依赖。
- 产物使用 `storage.external()` 写到项目源码目录之外；新接入应继续保留原始文件、SHA256、采集时间、方法和缺项，不覆盖设计决策。

## 推荐边界

将 CAD 采集拆成显式 provider，而不是扩展 EasyEDA bridge 的协议：

- EasyEDA provider 保持当前 bridge 行为、字段和历史 context 校验不变。
- KiCad provider 独立实现发现、只读采集和错误报告；调用方明确指定 `--backend kicad`，失败时停止，不自动切换到 EasyEDA 或静态文件读取。
- 工作流和任务仍使用 `selection`、`topology`、`schematic`、`pcb` 等问题类型。CAD 后端是数据来源，不是新的分析模式。
- 初期返回新的版本化 `design-snapshot`，不要直接把 KiCad 结构塞进现有 context v1/v2。稳定后再设计兼容的共用上下文版本，并保留旧快照读取能力。
- 统一快照同时保存规范化字段和原始 IPC/CLI 报告引用。未支持字段进入 `missing_fields`/`limitations`，不以默认值补齐，不将 CLI 磁盘状态说成编辑器中的实时状态。

快照至少要标记：后端与工具版本、采集时间、project/document 原生身份、原理图/板文件名及磁盘哈希、采集传输方法、实时或磁盘来源、连贯性状态、元件/引脚/网络关系、ERC/DRC 结果、未取得的字段和限制。KiCad IPC 的 `DocumentSpecifier` 提供项目路径及 PCB 文件名或原理图 sheet path；这些原生身份应原样保留。磁盘哈希不能单独代表尚未保存的编辑器状态。

## KiCad 数据入口

- 当前打开的 PCB：通过 KiCad 官方 IPC 插件 API 在 PCB 编辑器进程内读取；试验使用 KiCad 10.0.8 和 `kicad-python 0.9.2`。插件 action 只写外部 JSON 报告，不调用保存 PCB 的 API。
- 原理图网表：通过 `kicad-cli sch export netlist --format kicadxml` 获取，再解析器件、引脚和网络节点。
- 电气/制造检查：通过 `kicad-cli sch erc --format json`、`kicad-cli pcb drc --format json --schematic-parity` 获取，并保留原始报告。
- `pcbnew` 可用于离线几何摘要和交叉核验；是否作为运行期采集器须另行验证，不把它与 IPC 的实时结果混为一谈。
- KiCad CLI 会在输入工程旁创建 `.kicad_prl`。主项目接入必须先把必要工程文件和本地 `.pretty` 库复制到临时工作目录，再运行 CLI；报告只写到外部数据目录，并校验源工程哈希不变。

## 试点证据

详细过程和数据位于仓库外层的 [`kicad-pilot`](../../../kicad-pilot/README.md)。已验证 PCB action 可读取 Arduino_Nano 板（6 个封装、29 个网络、0 走线/过孔/铜区），原板 SHA256 前后不变。

另以 KiCad 随包 `multichannel_mixer` 为有实际布局的静态样例：114 个元件、576 段走线、29 个过孔、6 个铜区；CLI 导出 80 个原理图网络、280 个网络节点。ERC 有 4 error、32 warning；DRC 有 12 error、91 warning 和 0 个未连接项，另有 115 个原理图 footprint-symbol mismatch warning。样例保留在 KiCad 安装目录，收集器使用临时副本。其库缺项和既有 DRC 结果只用于验证接入和报告格式，不能视为设计通过或制造结论。

Windows 多实例 IPC 尚不稳定：曾观察到项目管理器先启动时插件令牌与 socket 实例不匹配；PCB 编辑器先单独启动、项目管理器后启动时，直接客户端曾成功读取板，但随后连接再次被拒绝。GUI action 尚未在两种启动顺序下都完成复测。生产接入前须确认目标 KiCad 实例和活动文档，并为无连接、目标歧义、版本不兼容及读取期间文档变化提供明确失败状态。

## 分阶段工作

1. 完成 IPC 生命周期验证：分别测试项目管理器先启和 PCB 编辑器先启，核对返回的项目路径、文档选择器、PCB 文件名及插件注入令牌；记录可支持的启动方式。多窗口或身份不明时拒绝采集。
2. 实现独立的 KiCad 只读 provider 和新快照契约；先覆盖打开 PCB 的 IPC 摘要、原理图网表与 CLI ERC/DRC。对 CLI 在隔离副本执行，并区分 live、disk、derived-check 三类证据。
3. 将 provider 显式接到只读查询 CLI 和外部任务数据目录；既有 EasyEDA 默认行为、context v1/v2、方案认可和写入调度均不变。
4. 用 Arduino_Nano 做连接冒烟，用 `multichannel_mixer` 做非空布局与报告基准；验证身份、哈希、缺项、单位、网络节点映射和报告保留。原始错误和 warning 都应保留，不只输出计数。
5. 只读路径稳定后，再按具体需求评估任何 CAD 写能力。每种写操作需独立接口、版本、用户认可、快照绑定、单步回读、失败锁和真实版本验证；本说明不授予该能力。

## 接入验收门槛

- 无 KiCad 安装时，主项目原有导入、CLI 和测试仍可运行。
- 不指定 backend 时行为不变；指定 KiCad 时不访问 EasyEDA bridge。
- 快照能区分项目/文档、实时状态与磁盘文件，保留原始报告及来源哈希。
- 每次读取核对前后文档身份；IPC 启动冲突、CLI 失败、文件缺失、库缺项及不支持字段都明确报告。
- 收集器不修改源 `.kicad_pro`、`.kicad_sch` 或 `.kicad_pcb`，并在测试中验证哈希不变。
- KiCad 特定运行时和依赖不污染核心安装；写能力默认关闭。

## 待决项

- 用户主要以“当前打开的板”为入口，还是以显式 KiCad 项目路径作为入口；两者可能都需要，但必须分别定义实时性。
- 首个支持版本是否仅限 KiCad 10.0.8，还是按 IPC/API 兼容版本声明范围。
- 原理图是否首期只用 CLI 网表，或还要支持打开原理图编辑器的实时 IPC。
