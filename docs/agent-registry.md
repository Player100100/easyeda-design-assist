# 专家 Agent 注册表

本文件描述面向多客户端/多模型协作的第一步：用标准 JSON 注册专家角色、连接方式和任务路由。当前实现是**可编辑的配置与校验工具**，尚不启动客户端、调用 API 或自动分派任务。

## 初始化和查看

分两种配置位置：不带 `--project` 时，默认注册表写在助手仓库根目录的 `expert-agents.json`，适合版本管理助手级默认角色；带 `--project` 时，默认在该项目档案的目录创建独立注册表并绑定项目 ID。若设计项目有自己的 Git checkout，通过 `--path` 把注册表写入该 checkout 的根目录。注册运行锁和执行记录留在项目数据目录。初始化只创建新文件，遇到已存在的注册表会拒绝覆盖。

```powershell
python -B src/register_experts.py init
python -B src/register_experts.py init --project 'C:\Users\me\easyeda-设计助手-data\projects\project-123\project.json'
python -B src/register_experts.py init --project 'C:\Users\me\easyeda-设计助手-data\projects\project-123\project.json' --path '.\expert-agents.json'
python -B src/register_experts.py init --path 'D:\design-project\.agent\registry.json'
python -B src/register_experts.py show 'D:\design-project\.agent\registry.json'
python -B src/register_experts.py validate 'D:\design-project\.agent\registry.json'
```

`init --project` 会先校验既有项目档案，再将其 `project_id` 绑定进注册表。项目档案位于外部 data 目录时，默认注册表也会在那里；如需 Git 管理，指定 `--path <项目源码仓库>/expert-agents.json`。初始化模板包含项目主控、需求、证据、架构、原理图、PCB、验证和 CAD 操作等角色，以及工作类型到角色的初始映射。Agent 列表初始为空；尚未注册专家的路由会在 `unresolved_routes` 中提示。

## 注册或更新专家

`register` 用 Agent 的稳定 `id` 新增或更新定义。先用 `show` 读取当前 `revision`，再把它作为 `--expected-revision`；每次成功修改都会增加 revision，并记录变更对象的前后摘要。文件级互斥锁和版本比较用于防止两个注册操作互相覆盖。更新现有专家时仍使用同一个 ID。

定义文件示例：

```json
{
  "id": "codex-main",
  "name": "Codex 项目主控",
  "role_id": "project_orchestrator",
  "kind": "client_agent",
  "connection": {
    "transport": "manual",
    "adapter_id": "codex",
    "target": "当前 Codex 工作区"
  },
  "capabilities": ["project_coordination", "reasoning"],
  "tool_allowlist": ["project.read", "task.read", "task.update", "query.read"],
  "enabled": true,
  "priority": 100,
  "context_budget_tokens": 64000
}
```

```powershell
python -B src/register_experts.py register 'D:\design-project\.agent\registry.json' '.\codex-main.json' --expected-revision 0
python -B src/register_experts.py set-primary 'D:\design-project\.agent\registry.json' codex-main --expected-revision 1
```

同一角色可以注册多个 Agent。`priority` 是后续调度器可用的优先级描述；当前不会自动选择其中之一。`primary_agent_id` 是偏好的主控配置，实际活跃会话仍须由未来运行时通过租约独占领取，不能只凭配置判断哪个客户端当前持有控制权。

## 角色目录与解析

核心角色、默认工作类型和“work_type → role_id → candidate Agent”的定位规则见[专家 Agent 目录](expert-agent-catalog.md)。注册层只负责配置解析；实际运行时还要检查 adapter 在线、认证、模型、上下文预算和主控 lease。

```powershell
python -B src/register_experts.py resolve 'D:\design-project\.agent\registry.json' component_selection
```

`show`/`validate` 的 `route_resolutions` 会列出每个默认工作类型当前的候选 Agent；`status=unresolved` 表示角色尚未注册启用 Agent。没有候选时不会自动交给主控或任意模型。

PCB 专家拆分为 `pcb_layout_designer` 和 `pcb_routing_designer`，对应 `pcb_layout`/`pcb_routing` 路由；旧 `pcb_design` 工作类型保留为先进入布局阶段的兼容映射。角色可在 `knowledge_files` 中指定仓库 `docs/` 下的 Markdown 知识，`resolve` 返回这些知识文件引用。旧注册表中的 `pcb_designer` 不会静默迁移；应检查实际 Agent 职责后重新绑定到布局或布线角色。

按专家角色读取对应知识：

```powershell
python -B src/design_assist.py guide --mode pcb --role-id pcb_layout_designer
python -B src/design_assist.py guide --mode pcb --role-id pcb_routing_designer
```

PCB `new-task` brief 使用紧凑格式并默认加载布局阶段知识；使用 `--pcb-phase routing` 创建布线阶段任务，brief 只加载布线知识。查询指引时可用 `guide --mode pcb --compact-pcb` 或 `guide --mode pcb --pcb-phase routing`。完整 PCB playbook 仍说明布局与布线的阶段边界，专家知识按当前阶段加载。布局知识包含可布线性和晶振等敏感器件规则，布线知识遵守布局检查点确认的 route corridor。

## 修改任务路由

路由定义只把工作类型映射到已登记的角色。新路由和更新路由都使用同一命令；重复的 `work_type` 会更新原记录。

```json
{
  "work_type": "datasheet_research",
  "role_id": "evidence_analyst"
}
```

```powershell
python -B src/register_experts.py route 'D:\design-project\.agent\registry.json' '.\datasheet-route.json' --expected-revision 2
```

Agent 的 `tool_allowlist` 必须是对应角色模板工具的子集。所有连接参数都是描述信息：注册表拒绝 shell 命令、未知字段和密钥，不会据此执行进程或 API 请求。MCP/API 连接需要后续添加经过审核的适配器；凭据放在环境变量或操作系统凭据库中。

## 权限与验证边界

- 注册专家或设为首选主控不会授予 CAD 写入权。
- `tool_allowlist` 是待运行时执行的声明；当前注册表工具不提供任何模型调用或工具执行。
- `cad_operator` 只能标记为使用既有受限执行入口；CAD 计划仍须经过当前的方案认可、预检和写后回读。
- 专家配置和路由默认在仓库根目录由 Git 管理；运行锁、任务执行数据、模型交互记录和 CAD 快照保存在项目外数据目录。
- API 密钥、刷新令牌及密码不得保存在注册表或 Git 历史中。

下一阶段是在项目初始化中绑定注册表，为任务生成最小 `ContextPack`，并把各客户端可调用能力封装为 MCP/stdio 服务。之后再引入跨客户端任务领取/交接、活跃主控租约和模型 API 路由。分派层必须消费已有的任务与来源记录，不复制或替代 CAD 认可/执行门禁。
