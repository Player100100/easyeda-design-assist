# 任务档案格式

`new-task` 创建 JSON 初稿。结论应在交互分析后补入 `recommendations` 和 `sources`，然后运行 `validate-task`。

2026-11-17 起新任务增加可选 `workflow`，原任务 `mode` 与 `schema_version=1` 保持兼容；旧任务无此字段仍可读取：

```json
{
  "interaction": "advice",
  "analysis_scope": "module",
  "scope_signals": [],
  "missing_facts": []
}
```

`interaction` 为 `advice/collaborative/co_decision`；`analysis_scope` 为 `component/module/board/product`。范围信号必须被所声明尺度覆盖，不允许未知或重复信号。`missing_facts` 是下一步查证提示，不能代替原有 `missing_inputs`；后者仍控制任务与所选建议是否具备生成计划所需的输入。新任务 brief 显示交互模式、有效尺度和信号。`co_decision` brief 还包含按依赖逐项给推荐、候选并等待用户决策的协议；CLI 生成指引，不驱动实时对话。

新建协同决策任务的 `workflow.task_mode` 为 `datasheet/selection/topology/schematic/pcb/local-check` 之一，并按此模式裁剪 `workflow.human_checkpoints`。选型任务设置器件候选检查，原理图任务设置选型和原理图检查，PCB 任务依次设置选型、原理图、布局和布线检查；`datasheet` 和 `local-check` 没有默认检查点。每项 `checkpoint_records` 记录 `pending/passed/rejected/deferred`、`decision` 和 `decision_record`；状态/决定必须成对，前一检查点未通过时后一项只能保持 pending，全部适用检查点通过前不能把协同决策任务标记为 `accepted`。验证器只检查档案状态，不自动暂停对话或给 CAD 授权。非协同决策和旧任务不要求这些字段。

新计划可通过 `origin.task` 保存任务绝对路径、文件原始字节 SHA256、任务 ID 和所选建议摘要，通过 `origin.decisions` 保存项目决策摘要。预检重新校验，任务文件任何字节变化或决策变化均要求复核。执行时另存原任务字节及结果来源，`drawing-trace` 返回反馈，不自动将任务或建议标为已验证/采纳。独立来源附件不会自动冻结；具体绘图方案仍需真实认可。见[首期构建](workflow-build.md)。

每条 recommendation 至少包括：

| 字段 | 含义 |
|---|---|
| `id` | 本任务内稳定 ID |
| `status` | `suggested`、`needs_input` 或 `verified` |
| `locator` | 工程对象定位；无对象时写任务范围 |
| `statement` | 明确建议或待确认事项 |
| `rationale` | 与工况/要求的联系和必要推导 |
| `evidence` | 可追溯来源；不可只写“经验” |
| `applicability` | 非空数组，说明建议适用的对象、工况和边界 |
| `assumptions` | 尚未验证的输入假设；没有则为空数组 |
| `risks` | 采用建议的风险和未覆盖项 |
| `confidence` | `low`、`medium` 或 `high`，描述证据强弱 |
| `validation` | 下一步核验动作/测量/计算 |
| `decision` | `pending`、`accepted`、`rejected` 或 `deferred` |
| `decision_record` | 决定不是 pending 时必填，记录用户明确确认及时间 |

协同决策任务将同一决策点的各候选分别记为 recommendation，使用可选 `decision_point` 字符串分组，并以 `candidate_role` 标注 `recommended` 或 `alternative`。`co_decision` 下两字段必填；每组最多一个推荐和一个 `accepted` 候选。所有候选都应使用相同的 `decision_point`，并分别填写证据、适用条件、风险和验证动作。候选被采纳/拒绝/暂缓必须有用户明确决定记录；模型的推荐本身保持 `pending`。

`validate-task` 是记录完整性校验，不验证电气/物理正确性。

`sources` 每项字段：`id`（唯一）、`kind`（如 datasheet、cad、calculation、project-requirement）、`reference`（文件或 URL）、`locator`（页码/章节/JSON 字段/对象定位）、`description`（支持的事实，包含型号与文档修订信息）。建议的 `evidence` 存来源 ID；不能引用未登记来源。

任务初稿包含 `context`（可以为 null）、`constraints`、`missing_inputs`、`sources`、`recommendations`。上下文契约支持 v1（仅选中 ID）和 v2（额外含所选图元属性）。v2 的 `selection_details_status` 为 `captured`、`unavailable`、`id_mismatch` 或 `truncated`；每个已采集对象带 `supported`、`read_errors` 和 `missing_fields`。`captured` 表示对象身份与数量匹配，不表示每个字段都成功读取；属性键保持 API 原名。最多读取 100 个对象详情，截断时仍保留全部 ID。单位为原始 API 值，未完成实板校准；不从局部对象推断完整连接关系。

手册导入派生新的任务 ID，并通过 `parent_task` 保留原任务 ID、路径和哈希；不覆盖父任务。手册页码/行号摘录可以登记为 `sources`，字段 `review_status` 为 `candidate` 或 `reviewed`。未核对候选不能用于 `verified` 建议；人工核对后 `reviewed` 必须有非空 `review_record`。手册原文、逐页文本、完整型号与修订声明、文件 SHA256 保存在外部 data 目录，任务中记录可追踪路径。`handoff` 目前只冻结 task JSON，不会自动复制原件。

初始缺项是分析提示，由 agent 根据实际证据补齐后更新，不会仅凭已输入约束自动清除。`ready_for_user`/`accepted` 不允许残留关键缺项；需要带假设讨论时使用 `analyzing` 或 `needs_input`。`verified` 仅记录这条建议的核验状态，不等于整板审核通过。

每个任务目录包含可编辑的 `task.json`、初始上下文 `initial-context.json` 和包含通用/模式指引的 `brief.md`。后续重新采集使用新任务，不覆盖初始上下文。`handoff` 每次创建新目录，保存这次记录和校验和，未归档外部证据的限制随清单列明。

原理图快照可登记为 `kind: schematic-connectivity` 来源，reference 为快照路径，locator 说明位号/网表元件键/引脚/网络与扩展范围，附原始网表哈希。不同快照单独登记；范围未核实时不写成全板证据。新导入手册只保留访问清单与索引，不生成分类摘录，旧摘录来源仍兼容。

KiCad 磁盘态快照可在 `new-task --kicad-snapshot <snapshot.json>` 时登记为 `kind: kicad_snapshot` 候选来源。记录绑定 snapshot.json SHA256 和每个原始网表/ERC/DRC artifact SHA256；`validate-task` 会重新读取引用文件并核对哈希，缺失或变化时拒绝通过。候选来源不能支撑 `verified` 建议，须由 agent 复核后记录 review_status/review_record。`handoff` 仍只冻结 task JSON，不会复制外部快照目录；接收方必须能访问该路径并重新验证。

```powershell
python -B src/design_assist.py new-task --mode pcb --goal '审阅KiCad磁盘快照中的PCB连通和DRC证据' --kicad-snapshot '<snapshot.json>'
python -B src/design_assist.py validate-task '<task.json>'
```
