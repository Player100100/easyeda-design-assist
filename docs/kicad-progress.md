# KiCad 后端进度

项目维护总览见[进度与修改方向](../进度与修改方向.md)。本页主要保留 2026-12-02 的阶段快照；之后的原理图可读性进展见[2026-12-03 验收](kicad-schematic-readability-acceptance-20261203.md)，最新已记录完整回归为 570 项通过。

更新时间：**2026-12-02（Asia/Shanghai）**  
目标状态：**执行中**  
当前阶段：**首期目标完成；首组真实 KiCad 10 PCB IPC 批处理与反馈链路已验收**
修订后的目标见 [KiCad 后端目标](kicad-target.md)。

这份文档记录当前状态快照。详细操作契约和逐项证据仍以[能力覆盖矩阵](kicad-equivalence.md)及各专项验收记录为准。

## 当前结论

项目已经具备可用的 KiCad 独立执行层：共享 project/task/recommendation/decision 决策记录，KiCad 单独负责采集、候选生成、CLI/IPC 操作、应用和反馈。它适合分析已保存工程、生成隔离候选、执行受限 PCB 操作和保存可迁移证据包。

当前不能称为 EasyEDA 的完整 KiCad 等价实现。首期目标改为可运行的 KiCad 10.0.8 provider 和明确支持范围；第一组真实 editor batch 已验证 add_track/add_via/refill_zones，其他 PCB 写操作类别及 KiCad 10 原理图实时 IPC、任意复杂原理图/PCB 编辑、多文件事务、规则/叠层编辑和完整工程制造审核仍未覆盖。

## 已完成并验证

| 范围 | 当前状态 | 证据 |
|---|---|---|
| 共享决策层与 KiCad 执行层边界 | 已实现 | [kicad-execution-layer.md](kicad-execution-layer.md)、`execution-backends`、`test_execution_provider.py` |
| 磁盘工程采集 | 已实测 | `kicad-capture`：工程、原理图网表、ERC、PCB DRC、摘要、文件 inventory 和 SHA256 |
| KiCad PCB 官方 IPC 只读采集 | 已实测 | `kicad-live-capture`、KiCad 10.0.8 / `kicad-python 0.9.2` |
| PCB live DRC 派生检查 | 已实测 | `kicad-live-drc`；原理图/ERC 仍来自磁盘版本 |
| 单页原理图候选 | 部分完成 | 新增符号、属性、正交线、标号、受限支路；隔离副本 CLI/ERC/SVG 回读 |
| 缺失 footprint 单个/批量/自动摆放 | 部分完成 | MIT EasyPicoPCB 隔离样板，保留 pad→net 和 DRC 差分 |
| 全板/指定网络自动布线候选 | 部分完成 | KiCad DSN/SES + FreeRouting 2.6.0；未选网络几何保持检查 |
| 板框/zone lifecycle 候选 | 部分完成 | 隔离副本新增、重建、删除、重填及 DRC 回读 |
| 无铜板已有器件布局候选 | 部分完成 | 固定器件保护、HPWL 优化、完整 footprint/pad 身份回读 |
| 单主文件候选应用 | 已实现，样板实测 | `new/review/approve/execute-kicad-apply-plan`，含 backup/claim/intent/receipt/写后回读 |
| KiCad 执行反馈 | 已实现，样板/mock/真实 IPC batch 实测 | 磁盘 apply feedback、live PCB trace/feedback、handoff 携带历史 feedback；真实 batch 新增 via DRC warning 后保留 needs-review |
| 候选工程发布和 handoff/import | 已实测 | 相对 manifest、许可原件、工程/local library inventory、迁移后复核 |

## 当前明确限制

### 尚未覆盖

- KiCad 10 原理图实时 IPC、编辑器内未保存原理图操作。
- 多页、层级、多单元、bus、镜像器件和任意旧网络重连。
- 任意 footprint 图元编辑、任意 pad-net 修改和复杂 PCB 重连。
- 规则/物理叠层编辑、完整机械/热/装配/回流约束。
- 多文件原子事务、自动回滚和完整自动保存流程。
- 全局库、外部 3D 资源和完整产品级制造审核自动收集。

### 已有入口但仍需真实工程复核

- footprint 删除、有限属性修改和其他白名单 live PCB 写操作的真实 editor batch；本轮仅验证了添加轨迹/过孔和 zone refill。
- 候选应用到用户真实工程；目前样板应用使用隔离副本，夹具 approval 不代表用户授权。
- 自动布局候选的视觉、机械、热和装配质量；当前算法只覆盖明确约束的简单板。

### 结果解释边界

- DRC/ERC、网表一致、文件应用成功和 CAD 回读成功不等于工程设计通过。
- KiCad 10 dirty/save 状态保持 `unknown`；live IPC 内存状态不能推断为已保存文件。
- 许可包可迁移不等于外部库、制造参数和投板审核已经完整。

## 验证基线

- 样板：[`Mick3DIY/EasyPicoPCB`](https://github.com/Mick3DIY/EasyPicoPCB)
- 许可：MIT
- 固定 commit：`03c599030ffce004cf1bd5bb304d803c5797aa39`
- KiCad：10.0.8
- `kicad-python`：0.9.2
- 产物目录：项目源码树外的 `easyeda-设计助手-data/`
- 最新完整回归：**535 tests / OK**（2026-12-02）
- 额外检查：`python -B -m compileall -q src`、`git diff --check`

样板本身保留既有 ERC/DRC/parity 问题，专用于接口和证据链验证，不作为设计通过样板。

## 后续独立工作（不阻塞首期完成）

1. 对 `remove_footprint`、footprint 属性和 track/via 删除等 live 白名单操作分别验收真实 editor batch。
2. 若后续测试要求 DRC clean，应使用新的 exact-hash 计划将 test via 继续接至有效目标或在内存中移除后再验证；当前记录的 dangling-via warning 不回写磁盘。
3. KiCad 11 原理图 IPC、多文件事务、规则/叠层和复杂布局仍属后续独立目标。

P1 验收见 [kicad-p1-acceptance-20261202.md](kicad-p1-acceptance-20261202.md)；真实 editor batch 见 [kicad-live-batch-acceptance-20261202.md](kicad-live-batch-acceptance-20261202.md)。

修订后的首期目标已完成：KiCad 10.0.8 独立 provider、MIT 样板磁盘/candidate/apply/handoff 路径及首组真实 PCB editor batch 均有验收记录。高级等价能力保持显式限制，不阻塞首期完成。
