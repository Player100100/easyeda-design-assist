# KiCad 后端目标（修订版）

修订日期：**2026-12-02（Asia/Shanghai）**  
目标状态：**执行中**  
当前阶段：**P2：首组真实 KiCad 10 PCB IPC 批处理与反馈链路已验收；首期验收目标完成**

## 修订后的目标

为 `easyeda-design-assist` 建立可正常运行的 KiCad 10.0.8 执行 provider。复用现有 project/task/recommendation/decision 决策层，实现 KiCad 工程采集、网表/ERC/DRC 检查、原理图和 PCB 隔离候选、受限 PCB IPC 操作、单主文件应用、执行反馈和工程交接。

在许可明确的 MIT 开源 EasyPicoPCB 工程副本上完成端到端验证，确保命令不依赖 EasyEDA bridge、源工程不会被意外修改、对象身份和文件哈希可追踪、失败状态明确，并对不支持的 KiCad 能力返回清晰的限制状态。

“正常运行”指在声明的 KiCad 版本和支持范围内，入口可执行、后端选择明确、输入/输出证据可复核、错误不会静默切换后端；不表示已实现 EasyEDA 的全部 CAD 功能，也不表示工程设计或制造审核通过。

## 首期范围

- KiCad 10.0.8；`kicad-python 0.9.2` 仅作为可选 PCB IPC 依赖。
- 磁盘工程 capture、网表查询、ERC/DRC、固定导出和工程 inventory。
- 单页原理图隔离 candidate、缺失 footprint 放置/自动摆放、全板或指定网络路由 candidate。
- 板框/zone lifecycle candidate，以及无铜板的受限已有器件布局 candidate。
- PCB live IPC 的固定白名单操作和 `plan → review → approve → execute → readback → feedback` 链路。
- 单主 `.kicad_pcb` 或 `.kicad_sch` 的受控应用、备份、claim、intent、receipt 和写后回读。
- MIT 样板的候选、应用、反馈、许可包和 handoff/import 验收。

## 明确不纳入首期完成条件

- KiCad 10 原理图实时 IPC；该能力另评估 KiCad 11。
- 多页/层级/多单元/bus/镜像原理图和任意旧网络重连。
- 任意 footprint 图元、任意 pad-net 变更和复杂 PCB 重连。
- 多文件原子事务、自动回滚、完整自动保存和跨文件发布。
- 规则/物理叠层编辑，以及完整机械、热、装配、回流和制造审核。
- “所有 EasyEDA CAD 功能已经等价”这一表述。

## 阶段与验收

### P1：基础运行与批处理准备

- provider 白名单、延迟加载和 `execution-backends` 可运行。
- `kicad-capture`、`kicad-inspect`、候选和反馈入口不调用 EasyEDA bridge。
- 为隔离 MIT 副本生成 exact-hash PCB live plan，并完成 review、身份和进程/锁门禁检查。

P1 验收记录：[kicad-p1-acceptance-20261202.md](kicad-p1-acceptance-20261202.md)。

### P2：真实 editor 批处理验收

- 只在隔离副本执行已展示且经明确认可的具体计划。
- 保留 approval、一次 claim、逐步 intent/readback、zone refill 和前后 DRC。
- 记录 `document_saved`/`save_state` 的真实可知范围；未知不能推断为已保存。

计划 SHA256：`92aba1baedb063c78ec04933c1f9bae0463f3e1c02cd8ba45eaee63911ecd41e`；执行前 live snapshot SHA256：`dee6c2d0856b0f4c659f49c0ebd0983c15e66f1e734ac6e5edabaf745c8fe086`。计划只操作隔离 MIT 副本，新增指定网络轨迹和端点通孔，再重填全部 zone。

该 exact plan 已于 2026-12-02 获认可并在 KiCad 10.0.8 隔离 editor 执行。3 步全部回读成功；执行后 DRC 新增 1 个 `via_dangling` warning，反馈为 `needs_review=true`，工程验收仍未建立。测试 editor 已关闭且未保存，磁盘 board/project 哈希保持基线。详见[真实 editor batch 验收](kicad-live-batch-acceptance-20261202.md)。

### P3：后续独立目标

- KiCad 11 原理图 IPC。
- 多文件事务、规则/叠层和复杂布局约束。
- 更多有代表性的开源工程和完整制造审核链。

## 验收证据

- 能力范围：[kicad-equivalence.md](kicad-equivalence.md)
- 当前进度：[kicad-progress.md](kicad-progress.md)
- 执行层：[kicad-execution-layer.md](kicad-execution-layer.md)
- 样板：`Mick3DIY/EasyPicoPCB`，MIT，commit `03c599030ffce004cf1bd5bb304d803c5797aa39`
- 产物：项目源码树外 `easyeda-设计助手-data/`

