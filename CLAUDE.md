# EasyEDA 设计助手

## 目标

为 agent 提供辅助绘板的工程思路和嘉立创EDA只读信息工具，弥补其辅助绘板时的方法缺口。绘制者提问后，agent 查询实际元件与网络、按需查阅原手册、推导并给出建议。

## 边界与规则

- 未认可具体绘图方案时 API 访问只读；认可后遵循绘图策略执行。不得通过 bridge 执行任意用户/模型生成的 JavaScript；CLI 仅接入固定操作。
- 自动绘图按 `docs/autodraw-policy.md` 执行：用户明确要求后先生成具体方案，展示对象、差异、目标文档和未决项；用户认可方案后，可在其范围内调用已核验的写入 API。方案外修改须更新方案并再次认可。
- 写入适配器 v2 支持原理图器件放置，单器件实机验证已通过（90° 请求、270° 画布、BOM/PCB 关闭）；v3 实验性支持器件、网络标号和导线新增，最终核对全部引脚网表及详细 DRC。已有历史真实尝试与局部修复，通用电路端到端实机验收未完成，契约见 `docs/circuit-executor.md`。新版 Source 属性适配器已实现但 `dispatch_enabled=false`，真实隔离验证前不得开放。PCB 独立适配器已实现完整读取、四种用途计划与受限写入，具体方案认可后才可显式选择实验执行；目标 PCB 实机验收尚未完成，见 `docs/pcb-automation.md`，不能根据模拟成功声称真实 CAD 已写入。
- 区分事实、建议、假设和未知。每条工程建议记录适用条件、证据来源、潜在风险、置信度和验证办法。
- 不根据网名猜测功能，不把常见电路当成设计要求。器件参数引用具体手册版本、页码/章节；缺依据时标为待验证。
- 选型建议同时考虑关键额定值、工作条件、封装/引脚、供货与替代风险；未核实时不声称可直接替换。
- PCB 布线/铺铜建议必须声明依赖的电流、层叠、回流路径、阻抗、板厂规则等条件；缺条件则先询问或给定假设。
- 用户的设计意图、约束和采纳决定须留在任务记录中，不覆盖原始 CAD 文件。
- 任务数据写入项目旁的 `easyeda-设计助手-data/`，不要把实时快照、手册副本或任务档案写入源码目录。
- 主 agent 开始新任务前阅读 `docs/architecture.md`、`docs/workflow.md`、`docs/agent-guide.md` 和对应模式 playbook。子 agent 遵循 `docs/agent-guide.md` 的任务级上下文约定，只加载完成该子任务所需的项目资料；涉及绘板/API 时仍须读取对应 playbook、执行契约及本机 `easyeda-api-skill` 的最新 API 文档。

## 当前能力

- 保存板可经 `kicad-board-context`/`new-kicad-board-plan`/`review-kicad-board-plan`/`prepare-kicad-board-candidate` 生成板框/铜区隔离候选；只在无 Edge.Cuts 时新增简单直边闭合板框，zone 新增/轮廓替换/删除绑定精确源，锁定/keepout 拒绝。staging 重填仅合并填充记录，保留其他源记录，验证实际对象/规则和前后 DRC；MIT EasyPicoPCB 三条链均无新增 finding。原工程覆盖、live 保存和物理规则/叠层仍未覆盖。
- `new/review/prepare-kicad-layout-*` 支持无铜板的已有器件整板布局候选：固定/锁定对象保持，未锁定 F.Cu 器件按包围盒/文字净距及同网 HPWL 搜索，保存后完整身份/固定几何回读并比较 DRC。EasyPicoPCB 已有候选，但新增丝印警告，需 DRC 与视觉复核；复杂布局约束、已布线板和源工程回写仍未覆盖。
- KiCad 候选可经 `export-kicad-candidate-project` 另存为新工程包，携带原始检查证据、明确指定的许可和相对 SHA256 清单；`review-kicad-release` 支持搬动后复核。仍不覆盖原用户工程或保存 live editor。`remove_footprint` 已实现精确身份/库 ID/pad-net 绑定及写后缺席核验，mock IPC 通过、真实 batch 未验收。封装移动/旋转/删除在有 zones 时须声明最后一次全板 refill。2026-12-01 增量验收见 `docs/kicad-acceptance-20261201.md`。
- KiCad 候选应用到已保存工程使用固定 `new/review/approve/execute-kicad-apply-plan` 入口，可绑定共享 project/task/recommendation/decision 来源。完整工程/库 inventory、单主文档变化、目标 KiCad 进程/锁门禁和备份/写后核验均需通过；失败现场不得自动回滚，真实工程写入仍须有具体应用计划认可。
- 其它 KiCad native plans 可用 `bind-kicad-plan-origin` 绑定共享决策层；review 重核 task/decision，批次必须共享同一来源，live PCB 每步复核。`kicad-apply-trace` 只读串接来源、执行记录和目标当前状态，不修改共享项目结果。
- `kicad-apply-feedback <apply-plan> [--snapshot <after-capture>]` 将 KiCad 应用回传共享任务/建议验证和显式依赖复核；归档来源原文、保留推荐 validation 与 CLI 前后 findings，不修改用户决定/项目状态。必须 hash 绑定当前目标的执行后 `kicad-capture`；未知执行、目标漂移和新增 findings 保持需复核。详见 `docs/kicad-feedback-acceptance-20261201.md`。
- KiCad 单页原理图已有网络支路候选使用 `add_branch_wire`，绑定旧导线完整 UUID/SHA256、相邻旧引脚/网络和磁盘 snapshot；完整旧网表/几何回读与 ERC 差分通过后仍需 SVG/工程复核，详见 `docs/kicad-branch-acceptance-20261201.md`。
- 原理图变更后补 PCB 缺失封装时，网名 alias 只能基于完整旧 pad group 和 symbol/footprint/pad UUID 证据；新增 zone 必须重填，任何新增 clearance/unconnected/parity 均保持候选复核状态。
- KiCad 10.0.8 有独立磁盘 CLI、可选官方 PCB IPC、单页原理图候选（含从 `.kicad_sym` 新增库符号）、单器件/多器件缺失 footprint 手动与网锚点自动放置、已有器件无铜板布局，以及 FreeRouting 全板/指定网络路由候选。各候选只写隔离副本，经 CLI 网表/DRC 差分，可另存新工程包；project snapshot 能以新 revision 绑定并在 project-review 时重核 hash；PCB live IPC 写入必须走 plan/review/approve/execute。KiCad 10 不报告 PCB dirty 状态，`contains_unsaved_edits=null` 为 unknown。live schematic IPC、源工程回写和完整复杂布局约束仍未等价；新增 footprint autoplace 与已有器件 layout 是不同入口，见 `docs/kicad-equivalence.md`。

- PCB 4.1.100 已在用户明确限定的 `Agent_test` 工具样本验证局部读取、映射、移动旋转、顶底线、通孔、板框、铜区重建、单网络布线和制造导出。铜区自定义边框/优先级不兑现，已布线板的原生整板布局会断开既有铜，预检拒绝对应范围；具体参数见 `docs/pcb-live-verification.md`。不据此开放正式Source、不宣称高功率/高速或通用整板已验收。

- 4.1.100 的 `schematic-branch-v5` 已实测一个电阻接入两个旧网络。目标组内精确核验 LINE 几何重分配，接触其他线组的目标提前拒绝。有框页基线附带同源原生 SVG，执行前核对 A4 图框和标题栏净距，新增支路已完成实机复测，见 `docs/branch-editing.md`。

- 4.1.100 新增 `schematic-incremental-v4`，支持非空白页空闲区域独立模块新增；三电阻闭环 9 步已完成实机及独立回查，原电路源/完整网表/详细 DRC 保持。`capture-incremental-baseline` 采集完整基线，契约与证据见 `docs/incremental-editing.md`。已有网络重接、旧对象移动/删除和 PCB 写入未开放；正式 Source 仍关闭。
- 首期模式/范围、能力目录、统一查询、建议—计划—结果追踪与可选多板记录见 `docs/workflow-build.md`。`workflow`、`capabilities`、`query`、`drawing-trace`、`product-review` 为新增入口；Source 属性契约与关闭边界见 `docs/source-properties.md`。
- 已在明确授权的实验工程完成层级残留恢复和经典属性 Name/Value 往返。实验 CLI `execute-source-trial` 默认使用固定 `canvas-attribute` 后端，`check-source-roundtrip` 离线核对局部刺激及完整恢复；正式 Source 调度保持关闭，详见 `docs/source-experiment.md`。
- `python -B src/design_assist.py init`：初始化外部数据目录。
- `python -B src/design_assist.py status`：查询 bridge 与连接窗口状态。
- `python -B src/design_assist.py connect`：复用或后台启动已安装的本地 bridge，等待 EDA API Gateway 接入；Windows 可运行 `start-api.cmd`。
- `python -B src/design_assist.py context`：只读获取当前工程、焦点文档、所选图元 ID 和固定类型属性，生成 v2 上下文。
- `python -B src/design_assist.py new-task --mode <模式> --goal <目标>`：创建结构化辅助任务档案。
- `guide --mode selection` 提供选型方法；新任务 brief 自动包含对应指引。
- `schematic --save` 归档只读原理图网表；`inspect <快照> --designator U1` 查询关联元件及网络。
- `import-datasheet <任务.json> <文件>` 保留手册原件和文字索引；`datasheet-search` 按需查询，`datasheet-page` 查看完整页。
- `python -B src/design_assist.py validate-task <任务.json>`：检查建议是否具备证据、假设、风险与验证办法。
- `new-drawing-plan <项目.json> --request <目标>` / `review-drawing-plan <项目.json> <计划.json>`：离线建档与检查绘图方案，尚不执行写入。
- `drawing-snapshot` / `prepare-drawing-execution` / `approve-drawing-plan` / `execute-drawing-plan`：完整源快照、方案预检、真实认可记录和受限放置；细节见 `docs/autodraw-policy.md`。

`connect` 只启动 bridge 并报告客户端状态，不启用/安装扩展，不切换窗口或 CAD 文档。手册按问题查阅，搜索不证明参数事实；不同快照或板卡不得仅按同名网合并。

## 目录

| 路径 | 内容 |
|---|---|
| `docs/` | 架构、工作流、接口契约 |
| `src/` | 固定 bridge 适配、任务与记录工具 |
| `design/` | 项目级静态设计输入，不存实时输出 |
| `notes/` | 决策、调研和经验记录 |
| `sim/` | 按需仿真方案与结果说明 |
