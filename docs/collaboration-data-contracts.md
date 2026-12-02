# 协作数据契约与上下文用量记录

本文件说明第一版离线协作记录。所有档案在源码仓库外的数据目录中生成；项目 Agent registry 与 `project-binding.json` 留在用户显式指定的设计项目 Git checkout 中。当前命令只验证/归档数据，不启动客户端或模型，不执行 CAD，不创建子 Agent。

## 状态和范围

- `TaskPacket`、`TaskResult`、`ContextPack`、`ModelRun`、`LayerState` 与 `project-agent-binding` 使用 `schema_version=1`，由固定 Python 校验器检查字段、关联哈希和有限状态值。
- 旧任务与项目 JSON 不需要迁移。`new-task --project` 没有加入既有 CLI；创建协作任务时可直接把已有 `project.json` 显式传给 `context-pack build`，项目 ID 和当前文件 SHA256 随包冻结。
- `TaskPacket.execution_policy` 固定为 `dispatch=manual`、`subagents_enabled=false`、`cad_write=false`。`task-packet create` 仅产生可供当前主控使用的工作包。
- `ModelRun` 可以保存 client/provider 回报或人工抄录的 usage。尚未接通 Codex、Antigravity 或模型 API 的 usage adapter；没有报告值时保存 null/unknown，不能解释为 0。
- 单一项目主控可用带互斥锁和 epoch 的 lease 明确领取；并发第二次领取会失败。lease 过期可被重领，但不会重放任何 CAD 动作；heartbeat 校验 project/registry hash，变更后不允许续租。
- 这套记录是项目 P1 和 P2 的可审计基础；实际客户端路由、自动续接、真实 tokenizer 校准和多 Agent 使用量对照仍待后续实施。

## 项目 registry 绑定

必须显式给出项目档案路径和 Git checkout 根目录：

```powershell
python -B src/collaboration_assist.py init-project-agents `
  'D:\design-project-data\projects\project-123\project.json' `
  'D:\design-project'
python -B src/collaboration_assist.py inspect-project-agents `
  'D:\design-project-data\projects\project-123\project.json' `
  'D:\design-project'
```

初始化在 checkout 的 `.design-assist/` 下创建 `expert-agents.json` 和 `project-binding.json`。绑定记录仅保存 project ID 与 checkout 内 registry 的相对路径；初始化不会覆盖已有文件。已有 registry 必须已经绑定相同 project ID，否则停止并要求人工检查。工具用只读 `git rev-parse --show-toplevel` 验证路径确实是 Git 仓库根目录，不按目录名猜测。

`inspect-project-agents` 报告 registry revision、hash、主控偏好和 `work_type → role → candidate IDs` 解析状态。候选只表示注册配置；不会确认候选在线、获得锁或适合本次运行，`dispatch_enabled` 与 `subagents_enabled` 始终为 false。

单一主控 lease 示例：

```powershell
python -B src/collaboration_assist.py primary-lease claim `
  'D:\design-project-data\projects\project-123\project.json' 'D:\design-project' `
  --agent-id codex-main --ttl-seconds 120 --client-session-id current-codex-session
python -B src/collaboration_assist.py primary-lease status `
  'D:\design-project-data\projects\project-123\project.json' 'D:\design-project'
python -B src/collaboration_assist.py primary-lease heartbeat `
  'D:\design-project-data\projects\project-123\project.json' 'D:\design-project' `
  --agent-id codex-main --lease-id primary-lease-...
python -B src/collaboration_assist.py primary-lease release `
  'D:\design-project-data\projects\project-123\project.json' 'D:\design-project' `
  --agent-id codex-main --lease-id primary-lease-...
```

只有 registry 中启用且 `role_id=project_orchestrator` 的 Agent 可领取；有 `primary_agent_id` 时必须与之匹配。若 registry 未设置首选主控，只允许唯一启用的主控候选领取。handoff 要求旧 owner 先把 registry 首选主控改为已注册的目标，再提交 handoff；目标仍须单独领取新 epoch lease。会话断开时不会自动判断成功或失败，依靠 TTL 过期 fail-closed。运行时未实现 session 检测、后台续租或自动切换。

所有 lease/event 放在外部 `primary-leases/<project_id>/`。同一项目使用 OS 文件锁串行领取/续租/释放，lease 每次修改重算记录 hash，事件按文件追加。状态工具会报告 active/expired/stale/released/handed_off；stale 表示 project/registry 内容或 revision 已漂移，当前 owner 需停止工作并重新核对。多子 Agent 不参与 lease，也不能通过 lease 获得权限。

## 构建最小 ContextPack

```powershell
python -B src/collaboration_assist.py context-pack build `
  'D:\design-project-data\tasks\task-123\task.json' `
  --project 'D:\design-project-data\projects\project-123\project.json' `
  --checkout 'D:\design-project' `
  --project-object requirements/R1 `
  --segment mcu-guide excerpt 'D:\design-project-data\evidence\mcu-guide-excerpt.txt'
```

构建器默认纳入：任务目标/约束/缺项、按任务模式加载的 playbook、项目摘要，以及 `--project-object` 和 `--segment` 明确点名的证据。PCB 任务根据 `pcb_phase` 选择布局或布线角色知识，并从项目 binding 读取相应 registry 路由快照。来源以 hash 与相对标识记录，包内不保存源文件绝对路径。

任务中的完整实时 CAD context 默认只按 hash 引用，不复制进 prompt；若任务确实需要整份所选对象属性，可以显式加 `--include-task-context`。完整 CAD snapshot、整本手册和无关历史记录不会自动装入。二进制 PDF 不当作文本读入；先用现有手册工具选出需要的页/片段，再显式加入文本证据，原件仍由既有 artifact 流程保存。

完全相同的正文只在包里保存一次，后续 segment 保留原文 ID 和哈希引用。每段以及整个包都重核来源哈希、字符数、UTF-8 字节数和内容 SHA256。包使用确定性的 `content_sha256`；不同 `pack_id` 可以指向同一内容版本。字符数和字节数是内容规模指标，不伪装成 token 计数。

```powershell
python -B src/collaboration_assist.py context-pack validate `
  'D:\design-project-data\context-packs\task-123\context-pack-....json'
```

用 ContextPack 创建人工任务包并记录结果：

```powershell
python -B src/collaboration_assist.py task-packet create `
  'D:\design-project-data\tasks\task-123\task.json' `
  'D:\design-project-data\context-packs\task-123\context-pack-....json'
python -B src/collaboration_assist.py task-result create `
  'D:\design-project-data\task-packets\task-123\packet-....json' `
  --status needs_input --summary '缺少目标工作温度' --unknown '目标环境温度范围'
```

结果与原包分开追加，必须引用 packet hash；它不会自动修改 task/project 决定，也不会推动下一阶段。LayerState 只记录状态、依赖和 checkpoint 引用，写成 `complete` 时有检查点必须是 `passed`。

## ModelRun 与 usage report

```powershell
python -B src/collaboration_assist.py model-run record `
  'D:\design-project-data\context-packs\task-123\context-pack-....json' `
  --executor-kind client_agent --executor-id codex-main `
  --provider codex --model-id '实际模型标识' --usage-source client_reported `
  --input-tokens 12000 --output-tokens 1800 --cached-input-tokens 4000 `
  --latency-ms 54000 --tool-calls 8 --benchmark-case-id pcb-layout-01
python -B src/collaboration_assist.py model-run report --task-id task-123
```

`input_tokens`、`output_tokens`、`cached_input_tokens`、工具数、时延与费用分别记录；provider/client 未提供的数字必须省略，`usage_source=unknown` 时不能填写 token 数。费用用十进制字符串存储。fallback 必须新建 ModelRun 并同时给出前序 run ID 和原因。报告按可观测值求和，给出每个字段的观测次数、未知记录、丢失/损坏的引用、重复 ContextPack segment 字节量和 benchmark case 分组；缺值不折成 0。

当前 `ModelRun` 需要通过 `model-run record` 从客户端/API 回执手动归档，尚无自动捕获。P2 实际达成情况应在 Codex/其他客户端接入后用相同 benchmark case 采集单一主控的输入/输出 token、内容质量、任务耗时和工具次数。此报告可以建立基线，不能单独证明 token 优化成功。

## MCP stdio 只读工具

可启动 `src/mcp_readonly.py` 作为固定 MCP tools 的 stdio server；服务通过环境变量读取现有外部 data 目录：

```powershell
$env:EASYEDA_ASSIST_DATA_DIR = 'D:\design-project-data'
python -B 'D:\easyeda-design-assist\src\mcp_readonly.py'
```

在支持 MCP stdio 的客户端中，可按客户端自己的 MCP 配置格式登记该 command/args 和 `EASYEDA_ASSIST_DATA_DIR` 环境变量。服务实现 JSON-RPC `initialize`、`tools/list`、`tools/call`、`ping` 与单行 JSON 消息；运行配置由用户在所选客户端本地维护，本项目不会修改 IDE 全局设置或安装插件。

当前发布 `list_modes`、`get_guide`、`read_task`、`read_project`、`validate_context_pack` 和 `usage_report` 六个固定只读工具。任务和项目只能按安全 ID 从外部 data 目录定位；不接受任意文件路径、shell 命令、模型 prompt、CAD backend 选择或写操作。工具清单不含 `agent.dispatch`，服务也没有子 Agent 调度入口。主控 lease 由独立 CLI 显式管理，MCP server 不替 client 自动领取/续租。

本地 JSON-RPC 握手、工具发现、摘要读取和 usage 调用有自动测试；尚未针对实际 Codex、Antigravity 会话逐一验证连接、恢复、取消和 `ModelRun` 自动回传。因此当前完成的是 MCP server 协议层原型；client capability matrix 和真实 usage adapter 仍待实测。

## 记录关联图

```text
project.json ──project_id── .design-assist/project-binding.json ──relative path── expert-agents.json
    │                                                                              │
    └──task/project SHA256── task.json ──task SHA256── ContextPack ──content SHA256── ModelRun
                                                        │                              │
                                                        └──hash refs── TaskPacket ──packet SHA256── TaskResult
project/task ─────────────────────────────────────────────────────────────────────── LayerState
```

各记录上的 `record_sha256` 用 canonical JSON 重算；artifact 文件本身另有文件 SHA256。修改 registry 后 binding 路径仍有效，但新的 ContextPack 会捕获当时的 registry SHA256/revision/candidate 列表；旧包不会自动更新。

## 明确暂停项

注册表虽含角色和 `agent.dispatch` 等声明性描述，当前没有调度器执行它们。为避免各子 Agent 携带重复、过期或不充分上下文，本阶段不实现多子 Agent 自动启用、并行派发或自动工具路由。只有形成并用代表任务验证一套可复用上下文隔离/引用/复核方案后，才重新评估这一项。CAD 仍走各自现有计划认可、预检和读回门禁。
