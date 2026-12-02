# 项目修改待实现清单

更新时间：2026-12-02
状态范围：本对话中提出的多客户端、分层协作、token 优化、多模型路由、主控选择、PCB 布局优化和专家拆分。

本文件是这些修改方向的状态总账；架构细节和分阶段设计见[多客户端、分层协作与模型路由路线图](agent-platform-roadmap.md)。完成状态按代码、测试和实际接入证据更新，只有文档设计或配置声明不算功能完成。

状态标记：`[x]` 已提交并验证；`[~]` 有初版或局部实现，仍需集成、验证或补齐；`[ ]` 待实现。

## 已完成或已有初版

- [x] **专家注册与静态路由配置。** 注册脚本可维护 Agent、专家角色、工作类型到角色的路由和首选主控；可解析候选 Agent。它目前是配置解析，不会启动 Agent、选择在线主控或执行工具权限。
- [x] **PCB 布局/布线专家拆分。** 已注册 `pcb_layout_designer` 与 `pcb_routing_designer`，新增布局与布线 playbook；布局知识覆盖布线可达性、route corridor、封装逃线、晶振和其他特殊器件要求。原厂资料及适用限制见[布局 playbook](playbooks/pcb-layout.md)，布线职责见[布线 playbook](playbooks/pcb-routing.md)。
- [x] **协作数据契约与项目绑定（P1）。** 新增版本化 `TaskPacket`、`TaskResult`、`ContextPack`、`ModelRun`、`LayerState` 与 `project-agent-binding`；通过外部 `project.json`、显式 Git checkout 根目录和项目 ID 校验建立 registry binding。命令与 hash 规则见[协作数据契约](collaboration-data-contracts.md)。
- [x] **ContextPack 精确内容和去重基础（P2 首部分）。** 任务摘要、项目摘要、点选对象、按阶段专家知识和显式文本证据可生成 hash-bound 内容包；重复正文只储存一次，完整 CAD context 默认仅哈希引用。记录字符/字节规模，不伪造 tokenizer 计数。
- [x] **ModelRun 用量记录与报告基础（P2 首部分）。** 可记录 client/provider 报告的 token、缓存、成本、时延、工具数和 fallback；报告按 task/project 和 benchmark case 汇总，unknown 不记零，损坏/未解析引用显式列出。当前须人工录入或粘贴运行方实际回执，尚无自动 usage adapter。
- [~] **MCP stdio 只读工具桥接（P3 首部分）。** 已实现固定 tool allowlist 和本地 JSON-RPC/stdio server；项目、任务、指引、ContextPack 校验、usage 与 lease status 只读可用。Codex/Antigravity 实际会话、恢复/取消能力及自动 usage 回传尚未实测。
- [~] **单一主控 lease（P4 首部分）。** 已实现注册主控校验、互斥领取、epoch、TTL、heartbeat、release、用户触发的 handoff 和 stale/expired 状态；CLI/MCP 不会后台续租或自动切换客户端，也不会调度子 Agent。
- [~] **协同决策的四个人工检查点。** 当前工作树已有按工作任务模式设置选型、原理图、PCB 布局、PCB 布线检查点的协议、记录字段和顺序校验；本轮定向工作流测试 23 项通过。当前变更仍待评审、提交，并需在运行时保证 Agent 确实暂停等待人工决定。
- [~] **PCB 分阶段知识与 brief。** 当前工作树已有 `layout/routing` 阶段选择、紧凑 PCB 指引和按阶段加载布局/布线知识；仍需验证新建任务、恢复任务、注册路由和阶段转换的一致性，并纳入正式提交。
- [~] **布局方法与候选生成基础。** 项目已有布局专家知识、KiCad 无布线/铺铜板的整板器件布局候选，以及关键 route intent 的代理评分设计；复杂约束、真实可布通验证、已布线板和 EasyEDA 通用整板闭环仍不等同于已解决。
- [~] **token 使用的流程约束。** Agent 指南已有最小 brief、按需读取、合并相近只读子任务、压缩重复结果等规则；尚无基于真实模型 usage 的测量与对照，不能据此宣称 token 已降低。

## 待实现清单

| 优先级 | 修改项 | 要实现的内容 | 完成判据 |
|---|---|---|---|
| P1 | 协作契约与项目绑定（已完成） | 版本化记录、确定性 ContextPack、task/project hash、显式 Git checkout/registry binding。 | 13 项协作记录定向测试及全量测试；旧 Task/Project v1 不迁移；默认不调用模型、客户端、子 Agent 或 CAD。 |
| P2 | token 与成本度量、优化（记录基础已完成，真实基线待做） | 自动接收 client/provider usage，记录 task/context/模型/调用/重试/fallback，建立 selection、schematic、PCB 同任务可比较的单一主控基线；报告重复上下文和实际 token/成本/时延。 | P1 的 usage 报告已落地；仍需至少一个真实 client/provider adapter，以及代表任务的实测结果/质量复核。只按实测优化，不预设多 Agent 一定更省 token。多子 Agent 自动调度暂停，不作为此阶段的优化方法。 |
| P3 | 客户端适配与只读工具接入（MCP server 已有初版） | 建立统一 client adapter 能力描述，接入 MCP/stdio 固定只读工具；验证至少一个具体 client 的连接和生命周期。 | MCP JSON-RPC/tools 调用有本地测试；仍需实际 client 可发现/连接/恢复同一任务，并记录取消、结构化输出和 usage 支持情况；工具不执行任意 shell/脚本，也不提供 CAD 写入口。 |
| P4 | 项目初始化与唯一主控（lease 基础已实现） | 初始化时显式绑定项目 registry，展示各层候选；以 lease/heartbeat 防止两个主控同时领取；记录客户端 session ID 与用户发起的显式 handoff。 | 并发领取测试仅一方成功；project/registry hash 漂移阻断续租；过期 takeover 增加 epoch 且不重放 CAD；仍需真实客户端断线/恢复与 adapter 可用性检测。 |
| P5 | 分层专家路由与权限执行（多子 Agent 调度暂停） | 单一当前主控按阶段生成上下文包、人工指定或选择一个适配器；记录结果并校验工具权限。后续可评估多子 Agent，但先找到并验证上下文共享/复用/裁剪方案。 | 当前无自动并行派发；阶段切换遵守四个人工检查点；无候选或 adapter 不可用时停止；CAD 仍要求独立认可和受限执行。多子 Agent 自动启用必须等用户重新确认目标且上下文方案通过代表任务验证。 |
| P6 | 多模型 API 路由 | 支持以 API provider 注册专家，并与客户端形态的 Agent 并列选择；按任务类型、风险、证据充分度、工具需求、质量/时延/成本预算分派，不按模型名称猜能力。验证结构化结果、usage/cost 记录、限额、重试和显式 fallback。 | 同一任务可按注册配置选择“客户端 Agent”或“API 模型”；每次调用保留 provider/model、输入证据 hash、输出、usage 和 fallback 原因；密钥不进入 registry/Git；API 模型不能获得 CAD 写权限。先确认用户所指的 Raven 项目/资料，再完成对照并记录采用与未采用的设计。 |
| P7 | 第二客户端和跨客户端交接 | 在首个客户端验证后接入 Antigravity 或另一种客户端，明确其 session/task invocation 能力；通过项目任务与 handoff 记录跨客户端转交，不假设客户端间可以直接互发消息。 | 两种客户端均通过能力矩阵和同任务恢复/交接测试；新旧主控、revision、上下文摘要、未决项和执行状态可追溯。 |
| P8 | PCB 布局—布线闭环优化 | 将布局 Agent 的 placement map、关键网络、逃线空间、层/回流和特殊器件限制结构化传给布线 Agent；布线受阻时返回带证据的布局变更请求。逐步增加按板厂规则的扇出/走廊/冲突评估和真实候选检查，不把 HPWL 或 ratsnest 当作可布通证明。 | 布局审查能指出关键网络路径与未验证通道；布线阶段只能在通过的布局约束内工作；阻塞可回到布局检查点重审；候选保留源身份、网表/DRC 差异和适用层叠/制造规则。覆盖目标后再扩大到已布线板或 EasyEDA 实板，并分别记录实测边界。 |
| P9 | 端到端试点 | 选择获准的测试项目，贯穿初始化、主控选择、分层路由、人工检查点、客户端/API 调用、PCB 布局/布线反馈、CAD 候选验证与 handoff。 | 形成可复查任务档案和真实 usage/时延/失败恢复数据；逐层确认用户决定、证据来源、路由、模型调用和 CAD 保存状态；由工程人员复核，mock、DRC=0 或单次 API 成功不能单独作为工程通过。 |

## 推荐实施顺序

P1 已完成；P2 已有可审计记录基础，继续建立真实 client/provider usage 与代表任务基线。之后优先接入一个只读客户端桥接并完善项目主控续接。P5 中自动并行子 Agent 调度保持暂停，直到真实代表任务验证上下文方案。P8 的 PCB 专业工作可先做只读评估；每次开始阶段前核对现有测试和 Git dirty tree，只提交本阶段文件。

## 来源与未决事项

- 本表汇总对话提出的客户端支持（Codex、Antigravity 等）、项目初始化/桥接预加载、主控 Agent、注册层专家定位、分层合作、token 优化、多模型 API 路由、PCB 布局优化、协同决策人工检查点及布局/布线专家拆分。
- “Raven”尚无唯一仓库地址或版本信息；在确认具体参考对象前，只列为待调研输入，不据此声称已经复刻其 API 路由方案。
- 该清单记录目标和验收，不代表已获得真实 CAD 写入、客户端全局配置或第三方 API 的额外授权；既有方案认可和固定执行门禁继续适用。
