# KiCad 后端验收记录（2026-11-30）

本页保留 11 月 30 日的验收时点；12 月 1 日封装删除实现、候选另存工程包与迁移复核见[增量验收](kicad-acceptance-20261201.md)，当前范围以[覆盖矩阵](kicad-equivalence.md)为准。

## 范围和版本

实现覆盖 Linux-independent 主 CLI 与 Windows KiCad 10.0.8 CLI/PCB IPC；KiCad IPC 使用 `kicad-python 0.9.2`。开放源项目选用 [Mick3DIY/EasyPicoPCB](https://github.com/Mick3DIY/EasyPicoPCB)，MIT 许可，固定 commit `03c599030ffce004cf1bd5bb304d803c5797aa39`。原件、许可、隔离副本和报告均在仓库外的 `easyeda-设计助手-data/open-source-pilots/`。

## 已有实现及验收

| 功能 | 接口/验收 | 结果 |
|---|---|---|
| 磁盘项目采集、网表邻接查询、ERC、PCB DRC、封装/走线/铜区摘要 | `kicad-capture`、`kicad-inspect`；EasyPicoPCB 20 个符号、42 个网、PCB 23 个封装/202 段走线/1 个铜区 | 已实测。基线 DRC 2 error/17 warning、原理图差分 80 项；均作为存量事实，不解释为设计通过。 |
| 当前 PCB editor 的 live IPC 快照、DRC | `kicad-live-capture`、`kicad-live-drc`；23 个封装、202 段线、0 通孔、1 铜区、43 个网 | 已实测。PCB 由 IPC 实时源进入 DRC 临时副本，ERC/网表一致性来自磁盘原理图。KiCad 10 dirty state 是 unknown。 |
| PCB 固定制造/文档导出 | `kicad-export` 的 10 个 kind | 试点样板 PDF、SVG、BOM、netlist、统计、Gerber、钻孔、坐标、IPC-2581 和 IPC-D-356 均运行成功并记录 SHA256。 |
| 已有封装移动/旋转和走线、过孔、铜区 IPC primitives | PCB execution 函数/测试；历史证据见外部 pilot 记录 | 隔离样板上操作、读回/恢复或丢弃成功；原样板文件摘要保持。尚未完成获具体方案认可的 live 执行 batch。 |
| PCB footprint Value 字段的受限 IPC 写后回读 | `set_footprint_property` → plan/review/approve/execute mock IPC 测试 | 新增 `value` 到现有 datasheet/description 白名单；按 KIID、reference 和 before 值绑定，fake official-client fixture 执行并回读 `LED`→`Green LED`。自动测试覆盖锁定对象/源 hash/计划审批流程；未在真实 KiCad editor 执行，仍需一条被具体认可的 live batch 验收。 |
| 原理图磁盘上下文和候选编辑 | `kicad-schematic-context`、`new-kicad-schematic-plan`、`review-kicad-schematic-plan`、`prepare-kicad-schematic-candidate` | R1.Value `47`→`47R` 的隔离候选用 CLI 重新导出 SVG、网表和 ERC；20 个器件元数据及 117 条已连接引脚网络映射符合声明，ERC 无新增/移除项。候选哈希 `fec137619884d7cd8212cd84e3da96f414e87f70fd821b8337242716fd21a96c`。原工程 schematic `2ddff5953f7e764b4f67ac158a72d10226963d06948aba28cd091fbbb95f65c4`、PCB `15ff5bbcfe864983e7f72981fdbb4c113b76be263b4bad11d880a84ea4d76882` 均未修改。视觉复核仍标为 pending。 |
| 从指定 KiCad symbol library 新增并连接电容 | `new-kicad-schematic-plan --symbol-library` → `review-kicad-schematic-plan` → `prepare-kicad-schematic-candidate` | EasyPicoPCB 隔离副本从 KiCad 10.0.8 `Device.kicad_sym` 加入 `C1:1uF`，选择 `Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P2.50mm`，并用全局标号连接 `+3V3`/`GND`。CLI 网表完整器件数 20→21、连接引脚 117→119，两个 pin-net 差分与计划相符，ERC 无新增/移除项。candidate SHA256 `909564029237eb0029e4fd5725c109e5a4b338fd1a9de95db470ae164d97e42b`，manifest SHA256 `41fd11734f34ba28641e9e825dfe8a4c2f30ce329396f5ee4f80a374f8c67e04`；源工程未修改。SVG 仍需人工视觉复核，PCB 未同步。 |
| 原理图位置编辑门禁 | 隔离候选将 R1 水平移动 0.25 mm | 候选运行正确检出 R1 与 D1 引脚网络断开、端点偏离连接网格及新增 ERC。候选判为 `needs_review`，没有写源文件。 |
| 原理图从 `.kicad_sym` 新增库符号并接入全局网 | `new-kicad-schematic-plan --symbol-library Device ...` → `review-kicad-schematic-plan` → `prepare-kicad-schematic-candidate` | EasyPicoPCB candidate 加入 `Device:C`/C1（`1uF`，explicit BOM/PCB flags）并绑定 `Device.kicad_sym` SHA256 `beff265799f83e87b41fde2d56a384e48c191e66bfbb3b06e404501cfd3fc149`；以 `+3V3`/`GND` global labels 连接 C1.1/.2。CLI 网表器件数 20→21、已连接引脚 117→119，两个 pin-net 声明精确匹配，ERC 无新增项。候选 SHA256 `909564029237eb0029e4fd5725c109e5a4b338fd1a9de95db470ae164d97e42b`，manifest SHA256 `41fd11734f34ba28641e9e825dfe8a4c2f30ce329396f5ee4f80a374f8c67e04`。视觉复核 pending，PCB 未同步，原理图源文件未改。 |
| 从 KiCad footprint library 放置原理图已有器件 | `new-kicad-footprint-plan` → `review-kicad-footprint-plan` → `prepare-kicad-footprint-candidate` | 在临时 EasyPicoPCB 副本中移除 D1，并将 D1 两个测试网名整理到原理图 netlist `Net-(D1-K)`/`Net-(D1-A)`（上游转换样板原有 80 项 schematic-parity findings）。从 KiCad 10 `LED_THT.pretty:LED_D3.0mm` 在原位恢复 D1；reference/value/footprint library ID/symbol UUID path/坐标/朝向/两个 pad→net 均精确回读，before/after DRC 无新增 error 和 unconnected item。候选板 SHA256 `e88130de1a6d226ba28643ef9bd6f2492f66955a3fb451fafa5b1850c3b051d8`，manifest SHA256 `288d07e33e343413a4f3db7ebaeb9a9801a422e38462d093ec7c5039b7859d43`。 |
| 多个缺失封装同批放置 | 多个 `new-kicad-footprint-plan` → `new-kicad-footprint-batch-plan` → `review-kicad-footprint-batch-plan` → `prepare-kicad-footprint-batch-candidate` | 从同一 MIT EasyPicoPCB 测试副本移除 D1/D2，并把这两个网络名调整到相应原理图网名；分别建单器件计划后绑定为一批。KiCad 10 `pcbnew` 在一次 candidate 写入中恢复两个 `LED_THT:LED_D3.0mm` 封装；两个 reference/value/library ID/symbol UUID path/坐标/朝向/pad→net 都回读一致。before DRC 为 2 error/20 warning、0 unconnected、72 schematic parity；after 为 2 error/15 warning、0 unconnected、70 parity。新增 DRC violations=0、unconnected=0；差分移除 5 项既有 track-dangling warning 和 2 项 missing-footprint parity，原有错误仍在。candidate SHA256 `b96177d69908b6f6f547e90b2a675159e10c40b15422ef9735b8785a6d9d89be`，批次 plan SHA256 `33f29babcb5bd367a6e9e8ba36c3d55cb94739aa63eafcab37896d0e9d3fa08d`，manifest SHA256 `f362f44ab2fb565682639ab461bc2197a7e507692d73169e4d316e3ad9061a81`。上游 `.kicad_pcb` SHA256 保持 `15ff5bbcfe864983e7f72981fdbb4c113b76be263b4bad11d880a84ea4d76882`。此功能仍要求人给精确位置，不做自动布局或写回源工程。 |
| 缺失封装网锚点自动摆放 candidate | `new-kicad-footprint-autoplace-plan` → `review-kicad-footprint-autoplace-plan` → `prepare-kicad-footprint-autoplace-candidate` | 同一 MIT EasyPicoPCB D1/D2 缺失封装批次，不提供新增坐标；2.54 mm 网格、0.5 mm bounding-box 净距、2 mm 边界留白、四种正交旋转。自动结果 D1 (136.347,133.807) mm、D2 (136.3724,123.647) mm；KiCad `pcbnew` 回读 footprint ID、reference/value、symbol UUID path、pad→net/坐标/朝向一致。before DRC 2 error/20 warning/0 unconnected/72 schematic parity；after 2 error/15 warning/0 unconnected/70 parity，新增 violation/error/warning/unconnected 均为 0，消除两个 missing-footprint parity findings。候选 SHA256 `03c83d061bf85150715d44c42a6f11c5a3603bb1d26c839c4b9ad5a226501f86`，自动布局 plan SHA256 `4aae2e85b83ce436e270e0b6a643778063101bacb27d03c9b39bd82e026a5ba9`，原批次计划 SHA256 `33f29babcb5bd367a6e9e8ba36c3d55cb94739aa63eafcab37896d0e9d3fa08d`，manifest SHA256 `b61306162a27a47382ec8c0f87b0e6c6506f83e060d20307a51422a9fb6a455b`。14 个 manifest artifacts 均逐项重算匹配；隔离输入板 SHA256 `4bf0dee8dfd46280aa320857d6c2265f6991b4be8da41536c74718d173be3f2b` 不变。该自动器只放置新增缺失封装，不调整已有组件；目标不含完整板外形、禁布、机械/装配/热规则，仍需视觉与工程复核。 |
| Specctra/FreeRouting autoroute candidate | KiCad `pcbnew` DSN export → FreeRouting CLI 2.6.0 → SES import/zone refill → KiCad CLI DRC | 另一份临时测试副本移除一段 J1.1—J2.1 连接，人为制造 1 项 unconnected。candidate 将未连接项从 1 降为 0，pad-net 图完整保持，重填全部铜区，新增 DRC error=0、unconnected=0。新增 6 条 `track_dangling` warnings（包括移除连接测试导致的其它悬空项）完整保留，未宣称工程通过。FreeRouting exe SHA256 `a5ab740d1bde66baf66221ca3ad2e4bcf816c57b9e0f1f7688eef22528ee2d5f`，下载 archive SHA256 `2a93b1521468a2c8f27dadd2ac891b831448968e1ab8d5d3cf390d73b7fec263`，candidate manifest SHA256 `e0346b1c2cf5e6d13754eb503f7a8201378d4a0d07e750e5ac6fc5d892647544`。工具为 GPL-3.0 外部依赖，不捆绑。 |
| 指定网络 autoroute candidate | `new-kicad-route-plan --net 'Net-(J1-Pad1)'` → `review-kicad-route-plan` → `prepare-kicad-route-candidate` | MIT EasyPicoPCB 的隔离测试副本人为断开 J1-Pad1 和 J1-Pad2 两个网络，各产生 1 项 unconnected；计划只选择 `Net-(J1-Pad1)`。Freerouting 只收到该网络的 DSN network 定义；SES 在 staging 板导入后，只把选定网络轨迹合并回基线候选，并重填全部 zones。最终 unconnected 2→1，选定网络剩余项为 0，未选网络保持未连接；34 个未选有线网的几何签名逐项不变，完整 pad-net 图保持。DRC 前后均为 2 error/19 warning/76 schematic-parity，新增 error/warning/unconnected 均为 0。计划 SHA256 `ff9d170b6f7ea89c9d0abd257b570e635f07df2e2ff7ecc4d84e3d63689c5afb`，候选板 SHA256 `e142e7ae8d4404ad6bf1907dc8d8f9a4adaa8fa7f2d0313fc5758b534937ef8b`，manifest SHA256 `580daa1da9a1028e943d73c51ddeec964299b01219e8106012fe487c1c4f79f8`。 |
| 项目级 KiCad 来源绑定 | `bind-kicad-project-source` → `project-review` | 在 MIT EasyPicoPCB 的原始 `disk_files` snapshot 上创建项目修订；旧 project 字节保持，新增 `sources/kicad-source-20261130T115649Z-023a8ff045dd` 且进入 `pending_reviews`。project review 重核 snapshot SHA256 `f1a7678f0e7c3fde1a25027b8f673cf534c04e807ae097cecba437ff4f8c7edf` 和所有 raw artifact，返回 `candidate_matches`；内容改变的失效门禁由单测验证。修订 project SHA256 `89b13077aa9c616e9f0ea4a8375da5b90666713c1a273d2b020ea8c31108b41f`。 |
| KiCad 来源 handoff | `handoff <task.json> --include-kicad-sources` | 用固定 snapshot/artifact fixture 创建外部任务交接包；复制 snapshot、netlist/ERC/DRC 原件和来源清单到相对 `sources/` 目录，manifest 对所有文件记录 SHA256，并从交接副本路径重新验证 snapshot 的三个 raw artifact。原任务文件字节不变。该入口不复制完整工程或外部库；接收方据清单定位副本，不依赖源机器路径。 |

原理图候选是 KiCad 10 没有 schematic IPC handler 时可重复、可审阅的离线路径，不属于打开编辑器内写回。Value 属性与新增 C1 接入已有全局网络均完成样板 CLI 验收；移动失败样例是门禁有效性证据。其余图元操作有固定代码与单元测试，不能据此声称每种图元都已经由真实板级项目验证。

## PCB live batch 的待认可计划

为保留严格的用户方案认可契约，本轮**只创建并 review 计划**，未取得/伪造认可，也没有执行。真实 live 快照位于项目外 data 目录，绑定 KiCad 10.0.8 编辑器和隔离板 `codex-kicad-easypico-pcb-plan-clean/EasyPicoPCB.kicad_pcb`；快照 SHA256 `1ce0b61af364f05ebab8afcf2cfce85a4301ba243bc34f85e7d9f40750654202`，采集板源 SHA256 `03f49d22a93ce9488e78463db072697db8e5759c38d2dce58524411415877e42`。该待认可计划与上述隔离候选执行相互独立。

待审批计划 SHA256 为 `4153051af61f393a1d85bfbfbc60fdaec32cd3a67b1e0e8df50d13d7f5f284f3`，仅含：

1. 从 D1.1 网络 `Net-(D1-Pad1)` 的现有坐标加一段 F.Cu 1.0 mm、0.25 mm 线。
2. 在线段端点添加同网 0.6/0.3 mm 通孔。
3. 重填全板现有铜区，之后对当前 PCB IPC 源运行 live DRC，并与基线比较。

目标是验证 PCB 受限执行器从认可、一次 claim、逐步写后回读到 DRC 差分的整条链。执行器不会保存板文件；计划源于临时副本。KiCad 10 dirty 状态仍 unknown。测试后需另采集，确认临时板文件 SHA256 未改变，并退出时丢弃 editor 未保存内容。只有收到对上述 exact hash/范围的明确用户认可后才执行。

## 自动化验证

- `python -B -m unittest discover -s src -p 'test_*.py'`：382 项完整回归测试通过；新增测试覆盖候选终端摘要、批量计划绑定/失效、KiCad 来源 handoff、Specctra 网络过滤与 unconnected 网络识别。
- `python -B -m compileall -q src`：通过。
- `git diff --check`：通过；现有仓库行尾配置提示按需转换为 CRLF，不是 whitespace failure。
- `prepare-kicad-*-candidate` 的 CLI 只打印状态、哈希、路径和 DRC 汇总；完整 DRC/ERC/netlist 原件保存在 manifest artifacts，避免把大型 JSON 报告写入交互终端。
- EasyPicoPCB 主样板、复制样板和原理图源均不存放在仓库内，避免把第三方项目混进源码提交。

## 仍未覆盖

KiCad live 原理图 IPC；候选安全回写/保存用户工程；hierarchical sheet 和多单元/镜像器件；已有 footprint 删除/任意对象重连；整板已有器件自动布局优化；项目/product 级统一来源和发布 manifest；面向复杂板的完整制造包/物理样板验收。单个/批量/自动缺失 footprint 放置及全板/指定网络 autoroute 都只生成差分后的隔离候选；自动摆放限制为新增缺失封装，并不取代完整已有器件布局优化；代码覆盖矩阵保留边界，不推断 KiCad/EasyEDA 已完全等价。
