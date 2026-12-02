# 多客户端、分层协作与模型路由路线图

## 目标

> 本对话提出的修改方向、完成状态与验收清单见[项目修改待实现清单](implementation-backlog.md)。

将 EasyEDA 设计助手从“提供工程指引与 CAD 工具，由当前 Agent 手动推进”逐步扩展为可跨客户端、跨模型协作的工程工作台。用户选择/确认工程目标、关键约束和 CAD 变更；一个活跃主控 Agent 组织任务；专家 Agent 或模型按职责完成有界工作；固定工具验证可计算事实；CAD 写入继续使用现有计划认可、预检、回读和审计机制。

本路线图规划目标架构和实施顺序，不把规划中的功能表述为当前能力。当前已落地的先决条件是可编辑的专家注册表和路由配置，见[专家注册表](agent-registry.md)。

## 设计原则

1. **项目记录是协作事实源。** task、project、决策、证据、计划、认可、执行与反馈继续使用版本化档案和来源哈希。客户端会话或模型记忆不是工程事实源。
2. **一个任务只有一个活跃主控。** 注册表中的 `primary_agent_id` 是首选角色实例，不代表某个客户端已在线或拥有当前锁。未来运行时使用带过期时间和 heartbeat 的 project/task lease 领取主控；同一目标 CAD 文档写入期间实行单写入者规则。交接须记录旧/新主控、任务 revision、上下文包摘要和未完成步骤。
3. **工程层级定义交付和门禁，不要求一层一个常驻模型。** 每层只在需要时路由到适合的专家。确定性检查优先交给工具；相互依赖的判断串行，互不依赖的只读子任务可在固定输入上并行。
4. **客户端、Agent 角色、模型 provider 和工具是四种不同对象。** Codex/Antigravity 等是交互/执行客户端；专家是职责定义；API/本地模型是推理 provider；EasyEDA/KiCad/网表/DRC 是工具或 CAD 后端。调度配置不能把它们混为一个“agent name”。
5. **最小必要上下文，证据按引用延迟读取。** 大型原始快照、网表、手册和日志保存在档案/数据目录。每次模型任务只接收上下文包：目标、约束、所需证据引用和明确输出 schema；保留证据原件及哈希以便回查。
6. **分派和权限分离。** 角色/路由只决定谁处理工作，不授予 CAD 写权。所有写入仍要求具体计划、真实用户认可、执行预检、固定 adapter 和写后回读；不能让生成该计划的 Agent 自己伪造认可。
7. **配置可版本管理，秘密与运行态不进仓库。** 项目级 Agent/角色/路由配置应放入对应设计项目的 Git checkout；调用锁、会话、prompt、token usage 和执行记录放外部 data 目录；API 凭据只从系统凭据库或环境注入。
8. **能力状态必须区分。** 已定义、适配器可用、真实执行成功和工程验收通过是不同状态。客户端/API 中断、模型 fallback、未保存 CAD 状态和未知来源应显式呈现，不静默推断。

## 目标架构

```mermaid
flowchart TD
    U[用户] <--> C[客户端适配层<br/>Codex / Antigravity / 其他入口]
    C <--> O[编排层<br/>主控租约、任务图、路由、交接]
    O <--> R[项目配置<br/>专家注册、角色、路由、策略]
    O <--> X[ContextPack 与事件记录<br/>引用、哈希、token、成本、状态]
    O <--> A[按需专家 Agent]
    O <--> M[模型 provider<br/>API / 本地 / 客户端 Agent]
    O <--> T[确定性工程工具<br/>网表、ERC/DRC、几何、哈希]
    T <--> E[固定 CAD adapter<br/>EasyEDA / KiCad]
    E <--> CAD[CAD 编辑器 / 隔离候选工程]
    O <--> D[外部数据档案<br/>证据、会话、审计与交付]
```

客户端经 MCP/stdio 或专用 adapter 调用**白名单工具接口**。不同客户端之间不假定可以互相发消息；若客户端本身不能被 headless 调用，它仍可人工承担主控入口，任务 handoff 通过项目档案完成。MCP 服务不是新的 CAD 写接口，应调用当前固定 CLI/domain service。现有 EasyEDA bridge 保持专职 CAD API transport，不与 Agent 通信 bridge 合并。

## 工程分层与人机职责

| 层 | 工作内容 | Agent/工具产物 | 人类参与点 | 放行条件 |
|---|---|---|---|---|
| L0 目标与边界 | 用途、场景、范围、验收标准、关键未知 | 需求候选、问题清单和阶段草案 | 用户确认目标、边界和关键工况 | 高影响未知已确认，或明确登记为 blocker/假设 |
| L1 事实与证据 | CAD 身份、连接、器件手册、计算输入 | 带来源/哈希/范围的 evidence records | 用户补充工程意图、实测或私有资料 | 必要证据可回查；截断和缺项已标出 |
| L2 架构与模块 | 模块责任、接口、预算、拓扑、决策依赖 | alternatives、接口/预算、决策点和风险 | 用户逐项选择架构与关键取舍 | 接口兼容；决策有来源、适用条件与验证计划 |
| L3 原理图与 PCB 方案 | 器件连接、层叠、布局、关键回路、具体差异 | hash-bound drawing/CAD candidate plan | 用户确认计划范围；确认高风险布局策略 | 能力目录允许；对象、参数、源基线及未决项通过 review |
| L4 执行与局部验证 | 受限 CAD 写入/候选导出、读回、网表和详细 DRC | 逐步 intent/reply/readback、源差异、候选清单 | 写入前认可计划；异常后判断是否恢复/重规划 | 固定 adapter 成功；未匹配项、DRC 和视觉 review 已处置 |
| L5 集成、交付与实板验证 | 需求追踪、制造包、测试、发布与改版 | release manifest、验证记录和 residual risk | 用户/工程人员审核发布与实测结果 | 冻结版本和需求验证独立完成；CAD 成功不代表通过 |

上下层之间是显式依赖，不是自动批准链。底层事实或约束改变时，沿依赖重开受影响层的 review；范围/层级提升只要求扩展分析，不自动扩大 CAD 权限。建议 L0–L4 形成循环，L5 用于候选冻结后的独立验证和交付。

## 专家注册与任务路由

当前 [agent-registry.py](../src/easyeda_assist/agent_registry.py) 提供项目主控、需求、证据、架构、原理图、PCB、验证及 CAD 操作模板，以及工作类型到角色的 editable route。当前 `register_experts.py` 负责 init/show/validate/register/update/remove/set-primary/route；它不启动客户端或模型，role/tool allowlist 目前为配置声明。

建议注册模型由以下版本化对象组成：

- `agents[]`：稳定 agent ID、`kind`（client_agent/model_api/agent_service）、transport adapter ID、provider/model、能力、优先级、enabled 和 context budget。不得内嵌命令或 secret。
- `role_templates{}`：责任范围、预期输入/输出 schema、允许读取/提议/执行的工具类别、必需 review 条件。
- `routes[]`：`work_type → role_id → eligible agent IDs`；路由规则可以按层、风险、CAD backend、预算和 latency 约束筛选，但默认无候选时停止并报告，不静默调用别的 provider。
- `project_id`、配置 revision 和历史摘要：配置属于哪个设计项目、每次变更是什么。
- 未版本化运行状态：活跃主控 lease、子任务 claim、heartbeat、provider usage、调用 trace 放在外部数据目录，不写回角色注册表。

任务采用统一 packet：`task_id`、`project_id`、父子依赖、layer/work_type、输入 artifact 引用/hash、工况与禁止推断项、输出 JSON schema、允许工具、预算/截止时间、状态和 owner。专家结果以追加的 `TaskResult`/proposal 事件返回；主控核验引用、前提、冲突和缺项后再写回项目档案。并发专家不共同改同一 project/task/CAD 文件；冲突由主控串行整合。

### 主控选择与失效处理

1. 注册表可标注一个首选主控 Agent；它只表示配置偏好。
2. 运行时对项目/任务取得独占 lease，记录 `owner_agent_id`、client session、revision、claim time、expiry 和 heartbeat。
3. 过期或客户端断连后，先把未完成子任务标记为 interrupted/uncertain 并检查 CAD 执行现场；不能只因超时就重放写入。
4. 用户或系统选择新主控后写入 handoff，携带当前 task/project revision、已完成结果引用、未决点、运行锁与 CAD 状态。新主控校验摘要后领取新 lease。
5. 项目级决策、CAD plan approve/execute 和 release 均由既有明确用户认可/工程审核门禁处理。主控身份不构成用户身份或批准凭据。

## 客户端、MCP 与启动

建议先开发项目内 MCP/stdio 服务，通过稳定的 typed tools 暴露：项目/任务只读摘要、定点 CAD/手册查询、任务建议/结果登记、ContextPack 查询、能力清单、候选准备与验证。每个工具映射固定 Python service，不接受任意 shell/JavaScript，不把 API 密钥作为 tool argument。

`init --project` 可以校验 project JSON、定位/生成项目 registry、报告所需 adapter 是否已配置，并输出人工可执行的客户端接入步骤。真正“预加载客户端”应分两阶段：

1. **配置预检阶段**：检测本机 adapter/endpoint/认证是否可用，只建立连接状态与项目摘要，不读取整份工程，不抢占主控 lease。
2. **会话启动阶段**：用户选择客户端后启动/连接该 adapter，领取主控 lease，生成任务相关 ContextPack，随后按需查询证据。

自动安装 IDE 插件、编辑用户全局配置、启动 shell 命令和跨客户端自动发消息不是初始化默认动作；需要独立、明确列举的 adapter 能力与可审计授权。stdio 是首选首个客户端协议；MCP transport 仅统一工具调用，不代替任务持久化、用户决策或互不相通客户端之间的 handoff。每个客户端 adapter 应声明 discovery/availability/session/resume/cancel/streaming/schema 支持状态。

## ContextPack 与 token 用量

每次任务由项目记录构建 `ContextPack`：

- 固定加载：任务目标、当前层和 work_type、硬约束、项目内相关需求/决策摘要、用户尚未确认项、安全/能力限制、结果 schema。
- 按需提供：显式列出的元件/网络/手册页、hash-bound 快照、历史决策和相邻层结果引用；原始大文件通过 query/read artifact 再取。
- 明确排除：无关模块、全量工程文件、无关历史会话、其他客户端 token/密钥和未请求的完整手册。
- 结果记录：`context_pack_sha256`、纳入的 artifact ID/hash、压缩策略/版本、各段字符/估算 token、模型 provider/tokenizer 版本、输入/输出/缓存 token、工具调用、latency、成本及 retry/fallback 原因。

优化顺序：先采用按层 brief 和渐进式定点查询；再基于真实 usage 找出高频/高成本上下文；最后加入可版本化 evidence 摘要/缓存和内容裁剪。未经明确校验不得语义压缩 pad/net、引脚身份、禁止操作、风险、DRC 差异或认可摘要。token 估算只是 provider 报告前的预算值；不同模型 tokenizer 之间不直接比较字符比作为准确 token。

## 多模型 API 路由

客户端 Agent 与模型 API 统一由 `AgentInvoker` 协议调用，但使用不同 adapter：client adapter 管理会话和交接；provider adapter 管理模型请求、结构化输出、超时/重试和 usage。路由基于明确字段，而不是模型名称中的“强/弱”猜测：`layer`、`work_type`、工程风险、证据完整度、要求的工具、允许并行、质量等级、预算与延迟要求。

首期路由策略建议：

| 工作 | 首选处理者 | 说明 |
|---|---|---|
| 摘要、字段归一、关键词检索 | 规则/低成本模型 | 输出必须可与原文引用核对 |
| 手册证据抽取、器件交叉核对 | 证据专家或中等模型 | 必须给完整型号、修订和页码/原图定位 |
| 架构、拓扑、跨模块预算和设计审查 | 高能力模型/人工主控 | 相同工况比较并给取舍、假设、风险 |
| 网表、哈希、DRC、几何、身份一致性 | 确定性工具 | 不使用语言模型替代精确计算 |
| CAD 修改计划和任何写入 | 人类决策 + 固定 CAD adapter | 计划生成与认可分离，逐步回读；写入不做自动模型 fallback |

provider fallback 必须产生新的 `ModelRun`、记录原因和新模型；不能静默替换、继承旧模型审批或继续自动 CAD 写入。相同只读输入可多模型独立分析，但主控须汇总分歧；CAD 改写/认可/执行必须单线串行。

## 项目与仓库布局

项目研发范围内逐步采用以下逻辑分区，不为目录而整体搬迁所有现有代码：

```text
easyeda-设计助手/                     # 助手源码 Git 仓库
├─ config/                            # 可复用 role/schema/default routing
├─ src/easyeda_assist/                # 领域服务、编排、client/model/CAD adapters
├─ docs/                              # 架构、协议、工作流与能力边界
└─ tests/                             # 后续集中测试布局时引入

design-project/                       # 每个实际设计项目自己的 Git 仓库
└─ .design-assist/expert-agents.json  # 项目主控偏好、专家与任务 route

design-project-data/                  # 源码 checkout 外的运行数据
├─ projects/ tasks/ contexts/
├─ captures/ evidence/ datasheets/
├─ sessions/ model-runs/ usage/
├─ handoffs/ executions/ approvals/
└─ registry-locks/ leases/
```

当前已经将 `expert-agents.json` 默认初始化到助手仓库根目录，适合维护通用模板；`init --project` 默认放在 project archive 旁并绑定 project ID。要让设计项目配置进入其 Git 仓库，使用 `--path <design-project>/.design-assist/expert-agents.json`。在 project 初始化流程中自动发现“项目档案 → 项目源码根目录”的可靠映射尚未实现，不能以目录名猜测。

运行态按来源和类型拆文件/记录，但不提交运行日志、抓取的 CAD 原文、模型提示/回复或 secret。项目需要长期版本管理的设计意图、批准方案及经过审阅的 evidence manifest 根据现有 policy 进入其项目 Git；原始大文件通过相对 artifact ID + SHA256 引用并交付在独立数据包。跨项目通用 role templates 留在助手仓库。避免同一份角色默认值在 README、脚本和多个注册表中重复维护。

## 实施阶段与验收

阶段按依赖推进；每阶段保持已有 CLI/JSON 向后兼容，且只提交本阶段文件。新功能实施前更新本路线图的阶段状态和验收，历史验收记录不覆盖。

| 阶段 | 目标与范围 | 可审阅产物 | 验收条件 / 明确不做 |
|---|---|---|---|
| P0 注册配置基础（已完成） | 注册角色、Agent 声明、修改 route、偏好主控、revision 历史、敏感字段校验 | `agent_registry.py`、`register_experts.py`、schema 文档和离线测试；分支 `feat/expert-agent-registry` | 497 项全量测试在实施时通过；注册表不会启动命令、调用 API 或授权 CAD 写入。**实际 Git 提交状态以当前分支日志为准，不在文档虚构 commit id。** |
| P1 配置收敛与 ContextPack 契约 | role/config schema 版本与兼容读取；定义 TaskPacket、TaskResult、ContextPack、ModelRun 和 LayerState 记录格式；项目 archive 到项目 checkout 的显式 mapping | schema/example、reader/validator、fixtures、迁移说明 | 可由 project/task + 指定 evidence 生成同一 hash-bound pack；旧 task/project 可读取；不调用模型/客户端；未知映射不猜路径 |
| P2 使用量和分层工作流基线 | context 段统计、provider usage 事件、分层状态/依赖/影响登记；先做离线构建、估算与现有任务对照 | usage report、5–10 个代表任务的基准包、layer dependency/review report | 每次运行可重建被消费的上下文引用；至少分别覆盖 selection、schematic、PCB；不丢身份、证据或 gate；目标相对基线降低可审计的输入 token，具体目标基于实测确认 |
| P3 单一只读工具桥接 | 暴露只读 task/project/context/query/datasheet/capability/guide 工具；首个 target client 以 MCP stdio 验证 | 服务端、client setup guide、最小接入示例、工具级权限映射 | disconnect 后项目档案可恢复；工具不接收任意代码/路径逃逸；同任务可从 CLI 与首个 client 得到同一只读 evidence refs；无 CAD 写工具 |
| P4 Project init 与主控 lease/handoff | 项目绑定 registry、适配器预检、单主控租约、子任务 claim/result、显式 resume/handoff | 项目 init report、运行状态存储、lease/事件状态图、failover fixture | 并发只能一个主控；续租/过期可恢复；过期 CAD 执行被标 uncertain 并阻断 replay；init 不静默安装插件/改全局文件 |
| P5 专家任务调度与 review | role/work_type route、parallel-read-only 子任务、固定 TaskPacket、主控整合和冲突处理 | route policy、专家适配器界面、结果校验和 replayable fixture | 候选为空时停止；模型结果未经主控校验不写 project state；高风险、依赖任务和共享 CAD 写入串行；工具 allowlist 从描述变为可测试 enforced policy |
| P6 多 provider API 路由 | 两个 mock provider 后接首个真实 provider，结构化输出、usage/cost/latency、可见 retry/fallback、预算保护 | ProviderAdapter、路由记录、质量/成本基准集、secret 来源说明 | 支持按任务条件稳定路由；secret 不落盘；fallback 生成新运行；相同 case 比较结果质量与 token/成本；模型不直接获得 CAD write permission |
| P7 第二客户端与选择性扩展 | 验证第二类 client adapter 和其 MCP/会话能力；按 evidence 扩展 PCB 与产品级分层 | capability matrix、跨客户端 handoff 场景、实际延迟/恢复测量 | 不假设 IDE 支持未文档化的 session/agent invocation；用户选客户端作为主控，跨客户端 handoff 通过项目事件而非隐式消息 |
| P8 端到端试点与发布 | 选择一份获准的脱敏/测试设计，贯穿需求→证据→拓扑→具体 CAD candidate→验证→回顾 | end-to-end task archive、指标和差距清单 | 逐层查看人机选择、来源链、token、主控切换、项目 dirty/save unknown、CAD 实测边界；外部工程师复核；不以 fixture/mock/DRC=0 宣称工程正确 |

### Git 工作方式

- 路线图、角色/路由配置和 schema 可提交；secret、临时 prompt、用户 CAD 快照与未审阅日志不进源码仓库。
- 每个 P 阶段在 `feat/...` 分支完成，先检查基线状态与用户已有 dirty tree，只 stage 当前阶段文件；不把其他功能的未提交变更混入 commit。
- 变更 Task/project JSON 采用可选字段/新 schema version、兼容旧 fixture，说明 reader 和迁移行为；不原位重写外部历史档案。
- 更新代码后运行相关测试与 `python -B -m unittest discover -s src -p 'test_*.py'`；记录真实测试计数、模型/客户端和 CAD backend 的实测状态。
- 高风险 capability 增加须单独 review。配置有 `allowed_tools` 不构成运行时实施；权限以真实 adapter 的 enforce code 和负例测试为准。

## 首个下一步

从 P1 开始，而不是立刻连上多个商业客户端或模型。先定义并测试 `TaskPacket`、`TaskResult`、`ContextPack`、`ModelRun`、`LayerState` 的版本化 schema；把 registry 由“可维护目录”升级为“可被项目初始化消费的明确定义”，同时明确 registry 与 design project Git checkout 的绑定。暂不改 EasyEDA/KiCad 写接口，也不触碰任何真实 CAD 文档。

## 风险和待决事项

| 项目 | 当前处理 |
|---|---|
| 目标客户端能否 headless invoke Agent、跨会话接收任务、恢复 state、提供 usage | 每个 adapter 单独实测/核对官方接口；未知能力保持未接入，不以 MCP 支持推断 |
| “Raven” 参考项目具体指向 | 用户提供仓库/官方资料后另做定点比较；当前计划不依赖对 Raven 的实现假设 |
| 设计项目源码仓库和 project JSON/data 目录的映射 | 初始化需要用户路径或受控 manifest；不能根据同名目录推断 |
| 多模型建议冲突与模型质量 | 主控保留候选和分歧；建立带专家复核的工程任务质量集，不只按 benchmark 自评 |
| CAD/制造数据隐私与托管 API | 在真实 provider 接入前标注数据外发范围、脱敏规则和用户配置；默认只读本地档案 |
| 主控 lease 中断时的 CAD 不确定状态 | 复用现有 fail-closed 执行状态；先现场核验，禁止超时盲目重试 |
| 全量 plan/feedback artifact 很大 | ContextPack 用精确摘要和引用，但保留原始可重算 artifact 与 hash |

## 相关资料

- [项目架构](architecture.md) · [当前工作流](workflow.md) · [首期交互/追踪构建](workflow-build.md)
- [Agent 工程协作约定](agent-guide.md) · [绘图授权与执行门禁](autodraw-policy.md) · [KiCad 能力边界](kicad-equivalence.md)
- [专家注册表使用](agent-registry.md) · [专家 Agent 目录](expert-agent-catalog.md) · [任务档案](task-record.md) · [项目设计档案](project-design.md)
