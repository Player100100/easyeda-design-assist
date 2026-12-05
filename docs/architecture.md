# 架构

PCB 自动化接入 `pcb_api.py`、`pcb.py` 和 `pcb_execution.py`：读取完整 PCB 模型及详细 DRC，绑定已完成原理图的焊盘网络映射，提供整板、局部、建议、布局关键网络计划及固定操作的认可、执行、源差异和 DRC 回读。PCB 适配器保留实验开关，已有4.1.100局部[工具链实测](pcb-live-verification.md)，未作为通用整板验收，契约与命令见[PCB自动化](pcb-automation.md)。

## 产品边界

核心是为 agent 补充辅助绘板的工程思路与取证工具。用户提出选型/拓扑问题后，agent 查询关联元件、网络和手册，形成绘制方案。手册作为可随时访问的原件维护，按问题查询；推理和推荐由 agent 完成。

设计助手面向正在变化的当前工程和局部操作上下文，输出建议并记录设计依据。`epro2-辅助绘制及审核` 面向冻结的 `.epro2` 版本，独立检查设计并形成审核档案。设计助手的建议不等于审核结论；审核项目不得把“曾经建议/采纳”当作 PASS 证据。

## 分层

```text
交互层（当前由 agent 对话承担）
  ├─ 收集目标、选中对象、工况和约束
  ├─ 选择 datasheet / selection / topology / schematic / pcb / local-check 任务
  └─ 展示建议、依据、风险和未决问题
        ↓
任务编排层（任务档案、检查状态、用户决定）
        ↓
工程指引与查询层
  ├─ 通用指引及六类模式 playbook，自动进入新任务 brief
  ├─ 手册原件访问、按需搜索、完整页阅读及可选原页渲染
  ├─ 单次原理图网表导出及按元件/网络的局部连接查询
  └─ agent 据实执行约束分析、推导、方案比较和验证规划
        ↓
执行层 provider（backend 明确选择）
  ├─ EasyEDA provider → bridge（固定读取、受限原理图新增及实验性 PCB 操作）
  └─ KiCad provider → 磁盘快照、CLI/S-expression candidate、官方 PCB IPC、apply/feedback
        ↓
数据与证据适配层
  ├─ 静态 BOM、手册、设计约束
  └─ 可复用的 epro2 解析/审核能力（暂不直接耦合）
        ↓
证据与记录层（外部 data 目录，带来源和时间）
```

当前已提供工程工作指引、连接查询、手册访问、任务编排、只读适配、受限写入和记录校验。交互推理由 agent 执行，字段完整性不能证明工程正确性。

## 独立 CAD 执行层

`src/easyeda_assist/execution/` 是 CAD provider 边界。`execution/kicad.py` 维护固定 KiCad 操作白名单并延迟加载现有 `kicad_*.py` 实现；`execution/easyeda.py` 保留 EasyEDA bridge 的显式入口。provider 只执行后端动作，不产生选型、拓扑或用户决定。未知 backend/operation 直接失败，不会在 KiCad 不支持时回退到 EasyEDA 或任意脚本。详细契约见 [KiCad 独立执行层](kicad-execution-layer.md)。

## 首期演进接入（2026-11-17）

在原有执行器与证据目录上增量接入，入口与字段见[首期构建说明](workflow-build.md)：

- `workflow.py`：独立表达 `advice`/`collaborative`/`co_decision`、四级分析尺度、显式范围提升信号和五步循环；协同决策协议由任务 brief 带入，不替代工程判断或旧六阶段，也不自行驱动对话。
- `operations.py`：统一策略操作名、适配器映射、客户端精确版本和验证边界；预检据此阻断关闭的适配器，固定写入脚本再次检查实时版本。
- `queries.py`：把旧读取和固定 Source 读取包装为带来源、目标及缺项的结果，保留原始返回，不将多次查询描述为原子快照。
- `traceability.py`：v2 计划绑定任务原始字节/建议摘要和项目决策摘要；预检检查失效，执行独立归档来源并通过 `drawing-trace` 反馈结果，不覆盖原决定。
- `product.py`：可选板型、板卡实例、修订快照摘要与显式 pin map；项目上下文变更接入保守影响传播，不提供 CAD 多板事务。
- `source_properties.py`：已有属性值的固定修改、预期状态等待和严格源差异核验；`dispatch_enabled=false`，详见[Source 契约](source-properties.md)。
- `design_audit.py`：统一审计证据、组件/引脚连接及详细 DRC 差分，归档原始输入并在加载时重算；源稳定与派生刷新证据分别记录。
- `feedback.py`：从执行及冻结建议生成独立后续动作，复用项目显式依赖传播复核对象；不覆盖决定或关闭执行锁。新增入口及验证边界见[差分与反馈](audit-and-feedback.md)。
- `kicad_feedback.py`：把 KiCad apply 结果适配为同类 `drawing-feedback`，共享 `feedback.origin_review_targets` 与 `project.affected_objects`。apply 归档的共享项目/任务原文由 `traceability.archive/load_decision_evidence` 验证，写后 CLI 快照绑定完整应用版本；保留旧建议验证项与显式依赖复核，不改变决定或工程状态。见[KiCad 反馈验收](kicad-feedback-acceptance-20261201.md)。
- `source_validation.py`：离线准备单属性试验候选，按唯一 Unique ID/位号/Device 绑定 Source 与网表，核对严格源差异与属性导出；DRC 刷新证据独立保持未知，见[验收准备](source-validation.md)。
- `source_trial.py`：对明确授权的实验目标单次执行已展示的单属性 case，复用固定实现，独立保留授权、intent/reply 和观察；历史锁不覆盖，未知状态经完整现场复核另写 resolution。4.1.100 的 U2 Name 写入/恢复已实测，正向出现 `zIndex` 副作用且严格失败，正式 Source 调度继续关闭，见[实测与恢复](source-validation.md)。
- 后续实验后端 `canvas-attribute`：在同一严格绑定/日志/源核验流程下，通过唯一 ATTR 的固定 `get/modify` 修改一个值，避开已观察的 Source 器件更新副作用；不在失败后自动切换。`source_repair.py` 仅用于完整归档约束的一条 Name 层级历史恢复，不能接收任意目标源码。`check_roundtrip` 分别核对属性刺激、详细 DRC 响应和完整恢复，原执行结果不覆盖；实测和命令见[修复与实验](source-experiment.md)。

计划格式 v1/v2 与放置 v2、电路 v3、Source v1 适配器独立版本化。新认可仅排除明确列出的进度元数据，旧认可仍绑定完整项目；旧项目缺少新增可选字段时保留历史复核摘要。当前不新增跨批次执行语义、通用编辑能力或服务依赖。

## 核心对象

2026-11-18 增加独立的已有网络支路 v5。`drawing_branch.py` 精确绑定旧线锚点，核验目标组边多重集、完整 getter 覆盖及完整旧器件网表，保留详细 DRC。目标组接触其他线组时拒绝。`drawing_frame.py` 从绑定的原生 SVG 提取内框和标题栏边界，供 v4/v5 预检和执行前复核使用。[已有网络支路和图框避让记录](branch-editing.md)

2026-11-18 增加独立 `schematic-incremental-v4`，精确支持 4.1.100：`drawing_incremental.py` 绑定非空白页完整审计、清单及引脚几何，严格保护旧记录和完整旧网表，最终详细 DRC 必须逐项保持。bridge 在创建请求返回后用独立只读请求等待器件身份补齐；不重试写入。`drawing_incremental_cleanup.py` 仅处理另行明确授权和复核的实验清理，不进入正常调度。三电阻闭环 9 步实机及独立后查通过，范围见[增量编辑](incremental-editing.md)。这不改变旧 v2/v3 版本，也不开放正式 Source。

- `project`：项目目标/范围、有来源的需求、模块职责与接口、预算、方案决策、风险、任务依赖和验证追踪。`project-guide` 提供六阶段方法，`project-review` 检查记录缺项与关联任务，`project-impact` 沿显式引用传播影响，`project-revise` 保留修订证据与待复核项。详见 [项目级设计框架](project-design.md)。这些命令离线工作，不要求 CAD 连接。
- `drawing_plan`：目标身份、输入快照、用户请求、修改前后差异、依据、未决项及回读/失败处理记录。项目的 `drawing_policy` 管理触发与范围，`review-drawing-plan` 分别报告记录完整性和策略范围，不验证用户认可或执行 CAD。详见[自动绘图策略](autodraw-policy.md)。
- `context`：工程、焦点文档、文档类型、选中图元 ID、最多 100 个所选对象的允许属性、采集时间与连接窗口。v2 为图元详情逐项记录读取错误、缺失字段和支持状态；仍可读取 v1。
- `task`：唯一 ID、模式、目标、上下文快照、用户约束、缺失信息、状态和输出建议。
- `recommendation`：建议内容、对象定位、理由、证据、假设、风险、置信度、适用条件、验证动作及用户决定。
- `evidence`：来源类型、文件/URL/器件型号、文档修订、页码/章节、摘录或计算输入。手册事实和工程假设必须可区分。

任务状态采用 `draft → analyzing → needs_input / ready_for_user → accepted / rejected / deferred`。只有用户明确确认的决定才写成已采纳。绘图方案认可后可在方案范围内调用受限写接口；v2 器件放置已通过单器件实测，v3 电路执行器保留实验契约，已有历史尝试与局部修复，通用电路端到端实机验收尚未完成。执行状态和锁语义见 `docs/circuit-executor.md`，实测范围见 `docs/live-api-verification.md`。

## API 边界

`kicad_schematic_branch.py` 为现有单页 schematic candidate 增加固定 `add_branch_wire`。磁盘 snapshot 的原始 CLI 网表提供旧引脚网络，原理图字节提供精确旧导线 UUID/hash 与内嵌库引脚位置；只允许向本计划新增符号接入支路。候选生成后独立核对旧 UUID 源记录、完整规则/导线边多重集、junction、全部引脚网表及 ERC，SVG 单独复核。它复用原有 schematic plan、共享决策来源和 release/apply，不产生第二套决策模型。

共享决策上下文由现有 `traceability.py` 的 `make_decision_context` / `validate_decision_context` 管理，复用 `make_origin` 和 `execution_project_digest`。`kicad_plan_origin.py` 只为源码固定的 KiCad native plan kinds 建立新 revision；原始 CAD 参数留在原 provider。各 provider 在 review 时核验同一 context，组合计划检查共同来源，live PCB IPC 每步复核。`kicad-apply-trace` 对不可变的计划/候选/执行结果作历史追踪，并单独报告当前 target 和决策状态，避免用“执行前基线已改变”掩盖已完成的应用记录。

`kicad_board_edit.py`/`kicad_board_edit_worker.py` 提供已保存工程的固定板框和铜区候选。S-expression span 编辑绑定完整目标 zone hash；KiCad staging 重填后仅合回填充记录，最终 CLI 与 `pcbnew` 独立核对范围外 footprint/pad/track/net、zone 规则和新增板框几何。候选及检查 artifacts 可进入现有 release 包。支持精确简单轮廓，不改原工程或当前 editor，详见[板框/铜区验收](kicad-board-edit-acceptance-20261201.md)。

KiCad 候选交付由 `kicad_release.py` 提供固定的 `export-kicad-candidate-project`/`review-kicad-release`：验证候选主文件、完整 artifact 和工程 inventory，复制到新目录，携带显式许可并以相对路径绑定 SHA256。正式工程与证据分别留档，路由 staging 文件只进入证据。迁移复核不读取原候选的绝对路径，导出失败保留 `incomplete.json`。这是另存新工程路径；覆盖原用户工程和 live 保存仍未实现。PCB IPC 的精确 `remove_footprint` 已加入受限计划执行器，真实 editor batch 仍待验收。

`tasks.import_handoff` 根据交接包中的相对文件/来源清单验证并复制到本机，生成继续使用原 task schema 的任务，原始包单独保存。live 来源附带原采集的磁盘 inventory；导入时保留原 snapshot，另生成本机路径衍生快照并标记 `archived_handoff`。该历史标记在 PCB 写计划及 live DRC 入口阻断，避免把交接证据当作当前编辑器基线。

KiCad 候选应用由 `kicad_apply.py` 作为独立执行层提供。它不复制 EasyEDA bridge，也不创建新的决策模型：应用计划可绑定现有 project 的 execution digest、task/recommendation 和 decision 引用，review 时重新核对这些来源。候选发布、应用计划和实际文件替换分成三个记录；只有一个同名主原理图或 PCB 文档允许变化，工程/库 inventory 必须保持，目标目录中的 KiCad 进程和锁文件会使写入失败。写入前保存旧字节和一次性 claim，写入后重采集 inventory；失败现场保留给人工恢复，不宣称跨文件原子性。

新磁盘快照也记录 `inputs.project_directory` 和递归的 `project_directory_files`，来源验证绑定主文件及完整 inventory，handoff 携带这些工程/本地库文件。磁盘导入时另建本机目录引用的 snapshot 并保留原始 artifact；可从包内工程再次调用 CLI。旧磁盘快照无目录字段时沿用报告验证，不假设原工程路径。

`schematic-connectivity` 保存一次固定 API 网表导出原文、哈希和范围；`inspect` 只在该快照内查询。具体接口、格式与范围限制见 `docs/connectivity.md`。手册索引作为查询工具，不预生成分类摘录。

`src/design_assist.py` 提供固定读取和受约束的器件、网络标号及导线新增调用，不接受 JavaScript 参数；方案中的结构化数据作为 JSON 传入固定代码。`drawing_circuit.py` 负责 v3 库归档几何核验、计划连接预检、固定调用及独立 Python 回读/网表/DRC 核对；`drawing_source.py` 检查旧图元保持不变，仅新增本步骤图元和其属性。API 的焦点文档和选中对象方法部分为 beta，调用失败时报告未取得上下文，不回退到不受约束的写接口。bridge 仅监听本机端口；多个窗口时明确指定窗口。

KiCad provider 不复用 EasyEDA bridge，也不伪造现有 context schema：`kicad-capture`/`kicad-inspect` 读取显式磁盘快照；`kicad-live-capture`/`kicad-live-drc` 通过可选官方 IPC 客户端读取当前 PCB 源并对临时副本做派生 DRC；`kicad-export` 处理固定原理图/制造输出。`bind-kicad-project-source` 将快照登记为新 project revision 的候选来源，`project-review` 重核 raw artifact 哈希。`kicad-pcb-*plan` 将有限 IPC 写操作绑定基线、具体认可与逐步回读。`kicad-schematic-*plan` 生成 KiCad 10 单页原理图候选，版式约束和保守可读性报告见[原理图可读性](kicad-schematic-readability.md)；`kicad-footprint-*plan` 按网表/库绑定生成单封装放置候选，可合并为同源多封装批次，或用 `kicad-footprint-autoplace-*plan` 为新缺失封装生成网锚点自动布局候选；`kicad-route-*plan` 经 Specctra/外部 FreeRouting 生成全板或指定网络的隔离路由候选，选网模式只合并所选网络的轨迹。CAD 候选均只写隔离项目副本，不操作源编辑器或回写用户工程。整板已有组件布局、原理图 IPC/覆盖原工程、任意旧图元编辑与通用重连仍未覆盖；精确 footprint 删除有 mock IPC 路径，候选另存与迁移复核已实现。边界与证据见 [KiCad 能力矩阵](kicad-equivalence.md)。

图元属性使用按文档类型和图元类型固定列出的 getter；详情接口为 beta，至多读取 100 个对象的属性，采集前后校验工程、焦点文档及选择集合。上下文保存 API 原字段名和原值，已知文档单位暂未实板校准，层字段保留原始编号。采集失败、ID 不一致和截断均写入版本化状态。API 连接不等于完整设计数据：连接关系、器件手册、板层叠层、工作电流、对端设备和工况仍需独立证据或用户输入；这些数据也不代表自动工程分析。

当前 `context` 在采集前后比对工程和焦点文档，多个已连接窗口必须指定 `--window-id`，请求始终携带窗口 ID，不修改 bridge 的全局活动窗口。它不能检测文档内部同时进行的编辑，因此只是一次读取记录，不能作为冻结的设计版本。

## 与审核项目的连接

两项目通过版本化文件格式交换，不共享运行状态或隐式结论。`handoff` 导出当前任务记录及其 SHA256；审核项目将其作为设计意图声明，仍需自行验证连接、器件限制和几何事实。当前不会自动复制外部来源文件，也不会绑定 `.epro2` 哈希，这些限制随清单明确记录。

暂不新建公共库：当前复用的是已有 bridge 的 HTTP 协议，不导入审核项目的脚本。`connect` 复用已有 bridge，缺失时启动已安装技能的后台服务；日志独立存放，不终止共享 bridge。待图元/网表模型在两个项目实际复用时，再抽出 `easyeda-common`，避免复制两套解析器。

## 后续演进顺序

1. 用真实绘制问题验证选型/拓扑指引，改进缺项识别、连接追踪和输出方案。
2. 完善手册来源发现和原页访问体验，保持型号、修订与工况可追溯。
3. 在明确测试PCB上验证完整采集、单位、旋转和层映射，完成单器件和单段关键线的实机核对。
4. 用可追溯案例实机验证 PCB 布局、布线、过孔、板框、铺铜和详细 DRC 闭环；数值结论仍要求具体证据。
5. 基于已实测的[非空白页独立增量 v4](incremental-editing.md)扩展器件/角度和几何样本，再按需求评估接入既有网络、多页协同与已有对象编辑；v3 历史版本的通用验收独立保留。属性修改、PCB 自动布局/布线和 UI 扩展仍按实际需求验证。
