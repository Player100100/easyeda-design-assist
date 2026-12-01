# 专家 Agent 目录与注册定位

这个项目不需要为每个层级永久启动一个模型，而需要一组**明确的职责角色**。注册层负责把工作类型定位到角色，再把角色解析为当前已启用的 Agent 候选；运行时之后再检查客户端在线、认证、模型可用性和主控 lease。

```text
work_type
   ↓ routes[]
role_id
   ↓ agents[].role_id + enabled + priority
candidate Agent(s)
   ↓ runtime adapter/lease/health check
实际执行会话
```

当前注册表命令 `resolve <registry.json> <work_type>` 已能完成前三步的配置解析。它不启动客户端、不调用模型、不领取 lease，也不授予 CAD 写权限。

## 必要角色

以下是首期建议保留的核心角色。每个角色可以绑定多个 Agent，例如一个 Codex 客户端、一个 API 模型和一个备用客户端；注册表只负责声明和排序候选。

| role_id | 专家定位 | 主要输入 | 主要输出 | 默认工具边界 |
|---|---|---|---|---|
| `project_orchestrator` | 项目主控 | 项目档案、任务图、各专家结果 | TaskPacket、路由选择、冲突整合、用户汇报、handoff | 读项目/任务，登记结果，分派只读任务 |
| `requirements_analyst` | 需求与工况 | 用户目标、使用场景、成本/尺寸/环境约束 | 需求、验收标准、缺项和假设 | 只提议需求，不改 CAD |
| `evidence_analyst` | 证据查证 | CAD 快照、网表、手册原件、已有记录 | 带来源/修订/页码/哈希的事实记录 | 只读 query/datasheet/evidence |
| `component_selection_analyst` | 器件选型 | 工况、额定值、封装、供货和替代要求 | 候选比较、推荐、适用边界、风险 | 只读证据，提出 recommendation |
| `architecture_designer` | 架构与拓扑 | 需求、模块、接口、预算和证据 | 模块划分、电源树、拓扑候选、取舍和风险 | 读项目/任务/CAD/手册，提出方案 |
| `schematic_designer` | 原理图设计 | 已核实器件/引脚/网络、架构决定 | 原理图局部修改计划、连接差异和布局要求 | 生成 drawing plan/candidate，不直接写 |
| `pcb_layout_designer` | PCB 布局设计 | 原理图网表、板框/机械、层叠、器件手册和 route intent | 功能分区、器件相对位置、特殊器件要求、布线走廊/逃线可行性 | 继承 `docs/playbooks/pcb-layout.md`；生成布局计划，不直接写 |
| `pcb_routing_designer` | PCB 布线设计 | 通过人工布局检查的 placement map、route intent、网类/层叠/规则 | 关键网络路径、层/回流/换层建议、普通网络方案和布线报告 | 继承 `docs/playbooks/pcb-routing.md`；不能自行移动器件或改层叠 |
| `integration_reviewer` | 集成复核 | 各模块结果、共享电源/时序/接口、变更影响 | 跨模块问题、依赖影响、集成 review targets | 只读项目、查询和 audit |
| `verification_analyst` | 电气/几何验证 | 前后快照、网表、ERC/DRC、候选差异 | 差异报告、未匹配项、验证动作和风险 | 确定性 audit/report 优先 |
| `release_reviewer` | 制造与发布复核 | 冻结工程、BOM/CPL/Gerber、版本和验证记录 | 发布清单、制造复核、遗留风险和发布建议 | 只读 audit/report，提出 release review |
| `cad_operator` | CAD 受限执行 | 已认可且 hash-bound 的具体 plan | intent/reply/readback、执行状态和现场记录 | 仅固定 CAD adapter；无审批权 |

`cad_operator` 是执行角色，不是设计决策角色；`verification_analyst` 与 `release_reviewer` 不能用“CAD 写成功”替代工程验证。`simulation_analyst`、热分析、SI/PI、EMC、安规等属于可选专项角色，只有项目明确需要并注册 route 后才启用，不能把空的 `sim/` 目录当作已有能力。

## 默认工作路由

初始化模板现在包含以下工作类型。未注册对应角色 Agent 时，`show` 的 `route_resolutions` 会报告 `unresolved`；这表示缺少可用候选，不会自动降级到主控或任意模型。

| work_type | role_id | 典型触发 |
|---|---|---|
| `project_coordination` | `project_orchestrator` | 项目启动、拆任务、整合结果、交接 |
| `requirements` | `requirements_analyst` | 明确用途、工况、验收 |
| `datasheet_research` | `evidence_analyst` | 查手册、核对 CAD 事实 |
| `component_selection` | `component_selection_analyst` | 比较器件和替代 |
| `architecture` | `architecture_designer` | 模块边界、拓扑、电源预算 |
| `schematic_design` | `schematic_designer` | 原理图局部方案 |
| `pcb_design` | `pcb_layout_designer` | 兼容旧任务名；先进入 PCB 布局评审 |
| `pcb_layout` | `pcb_layout_designer` | 板框、层叠、器件特殊要求、布线可达性和布局候选 |
| `pcb_routing` | `pcb_routing_designer` | 通过布局检查后的关键网络与普通网络布线 |
| `integration_review` | `integration_reviewer` | 跨模块和变更影响复核 |
| `verification` | `verification_analyst` | 网表/ERC/DRC/候选差异 |
| `manufacturing_release` | `release_reviewer` | 制造包和发布复核 |
| `cad_execution` | `cad_operator` | 执行已经认可的固定计划 |

## 注册层如何选择具体 Agent

注册文件中，每个 Agent 只声明它承担哪个 `role_id`：

```json
{
  "id": "selection-api",
  "name": "器件选型 API 专家",
  "role_id": "component_selection_analyst",
  "kind": "model_api",
  "connection": {
    "transport": "api",
    "adapter_id": "openai",
    "target": "https://api.example.test/v1"
  },
  "model": {"provider": "openai", "model_id": "<configured-model>"},
  "capabilities": ["datasheet_search", "component_selection"],
  "tool_allowlist": ["query.read", "datasheet.read", "recommendation.propose"],
  "enabled": true,
  "priority": 700,
  "context_budget_tokens": 64000
}
```

解析 `component_selection` 时，注册层先找到 `component_selection_analyst`，再筛选 `agents[].role_id` 相同且 `enabled=true` 的 Agent，按 `priority` 从高到低返回候选：

```powershell
python -B src/register_experts.py resolve '.design-assist/expert-agents.json' component_selection
```

角色的可继承知识通过 `role_templates.<role_id>.knowledge_files` 指向仓库 `docs/` 下的相对 Markdown 文件。`resolve` 会在角色结果中返回知识文件引用；当前 `guide --mode pcb` 把两个 PCB 专家 playbook 都装入 PCB task brief，待任务运行时分派后可只加载被指派角色对应的知识。路径必须留在仓库 `docs/` 下，不能通过配置指定任意绝对路径。

解析结果中的 `candidate_agents` 只表示配置候选。运行时还必须依次检查：

1. 当前 adapter 是否已安装/可连接；
2. endpoint/认证是否可用，且没有把 secret 写进注册表；
3. Agent 是否支持本任务所需的工具和输出 schema；
4. context budget、延迟和成本是否满足任务约束；
5. 主控是否有有效 lease，子任务是否被唯一领取；
6. 结果是否带有来源、假设、风险和验证动作。

若多个候选都可用，优先级只用于排序，不自动替用户选择高风险方案；运行时应记录实际选择及原因。若没有候选，任务状态应为 `unresolved_route`，由主控注册新 Agent、改 route 或请求用户处理，不能静默调用主控代做。

## 注册建议

- 每个项目至少注册一个 `project_orchestrator`，否则项目只能生成未绑定路由的离线模板。
- 只读分析可以由一个强模型兼任多个角色，但建议在注册表中使用不同 Agent ID 或明确的 role binding，避免运行记录无法区分职责。
- `cad_operator` 最好与主控/设计专家分开注册；它的工具白名单可以包含固定执行入口，但不包含审批工具。
- 真实客户端和 API provider 都可以绑定同一个角色；客户端适合交互决策，API 适合批量只读分析。两者都要经过同一 TaskPacket/TaskResult 协议。
- 专项角色（仿真、热、SI/PI、EMC、安规）按项目需要增量注册，不为了“看起来完整”预注册不可用 Agent。

相关配置校验、revision 防覆盖、主控设置和路由修改见[专家注册表](agent-registry.md)。
