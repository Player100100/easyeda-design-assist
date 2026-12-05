# KiCad 已有网络支路验收（2026-12-01）

## 路径和范围

`kicad-schematic-branch-context <snapshot.json> --schematic <source.kicad_sch>` 将同源 CLI XML 网表中的旧引脚/网名关联到直接相邻的正交导线。创建方案时使用 `new-kicad-schematic-plan --connectivity-snapshot <snapshot.json>`，仍使用已有 `review-kicad-schematic-plan`、`prepare-kicad-schematic-candidate` 和共享决策来源绑定。

`add_branch_wire` 固定操作绑定：

- 旧导线 UUID 和完整源记录 SHA256；
- 旧引脚的位号、符号 UUID、引脚编号和 CLI 网表网名；
- 旧导线内部的 T 形锚点，以及新增符号的引脚和正交折线路径。

目标旧导线被精确拆成两段，原 UUID 保留在接到 witness 引脚的一半，另一半、新支路和 junction 创建新 UUID。其它旧 UUID 对象源记录保持。回读比较完整导线规则/几何边多重集、junction、全部器件和引脚网表及 ERC 差分。

只允许向本方案新增的单单元符号接入支路，不允许改变旧引脚网络。预检拒绝哈希漂移、错误引脚/网络 witness、导线/标签碰撞、重复/回折/自交路径、bus、层级和任意重连。镜像符号不作为可用锚点，符号本体/字体包围盒不提供自动验收；后者由 SVG 独立复核。

## MIT 工程验收

样板：[Mick3DIY/EasyPicoPCB](https://github.com/Mick3DIY/EasyPicoPCB)，MIT，commit `03c599030ffce004cf1bd5bb304d803c5797aa39`。源工程 PCB SHA256 保持 `15ff5bbcfe864983e7f72981fdbb4c113b76be263b4bad11d880a84ea4d76882`，主原理图 SHA256 保持 `2ddff5953f7e764b4f67ac158a72d10226963d06948aba28cd091fbbb95f65c4`。

隔离候选把 R1 克隆为 R9，放在 R1 上方，以两条物理支路分别连接 `Net-(D1-K)` 和 `GND`。这是 API 集成刺激，不是推荐实际调整该 LED 的电阻网络。

| 检查 | 结果 |
|---|---|
| 元件与引脚 | 器件 20→21，已连接端点 117→119；117 个旧端点网络及旧器件属性保持，新 R9 两引脚精确进入目标旧网。 |
| 几何回读 | 225 个旧 UUID 保留；113→119 条导线、2 个新增 junction，完整规则/边多重集与计划一致。 |
| ERC | 36 个存量 warning 保持，新增/消失均为 0。 |
| SVG | 已查看整页和 R1/R9 局部：新支路位于 R1 上方，两处 T 形接点可见，未见明显导线/文字遮挡。此观察只覆盖本次样板。 |
| 交付 | 候选工程、MIT 许可原件与检查证据另存为 release，16 项清单验证通过。 |
| 原工程 | 主文件哈希保持；未保存用户 editor，未写回源工程，未同步 PCB。 |

机器验收与渲染预览位于源码树外：

`easyeda-设计助手-data/kicad-release-validation/kicad-branch-acceptance-20261201T043029Z-c3491495943b/`

`acceptance.json` SHA256：`3231807bbf1d27b93fa1cc9d8b4fb2b609eb0f0719b0ff8175c69be22d7439c4`。

候选：`kicad-sch-candidate-20261201T043023Z-f11d4314aab7`。候选原理图 SHA256：`07c9c03a230b60bf8006f9053481569c4e926f35d351bfa70b327315f97b609a`；manifest SHA256：`fb259a79e11434dce40ece6e59c8201352eafb5974a4451adfbd4dd2b0df556b`。

candidate 保持 `electrical_checks_passed_visual_review_pending`；独立视觉观察随验收记录提供，不自动把 candidate 标成设计通过或允许投板。

## 应用层集成验收

在新的隔离样板副本中，使用同一共享决策 context 创建 `new-kicad-apply-plan`，以 fixture-only synthetic approval 执行单一主原理图文件替换，并运行 `kicad-apply-trace`。结果为 `applied_and_verified`、`current_target_state=matches_execution`、`needs_review=false`；原 MIT 样板工程文件和隔离目标 PCB 均保持原始 SHA256。

应用后的 KiCad 10.0.8 CLI 重采集得到 21 个原理图器件、119 个网络端点，R9.1=`Net-(D1-K)`、R9.2=`GND`，ERC 仍为 36 个既有 warning。由于本次集成只应用原理图而刻意不改 PCB，DRC parity 报告新增 1 个 `missing_footprint`，这是预期的跨文档未同步结果，不被隐藏或解释为设计通过。

机器记录位于源码树外：`easyeda-设计助手-data/kicad-release-validation/kicad-schematic-branch-apply-acceptance-20261201T044556Z-2ea729493867/acceptance.json`，SHA256 `f0fecdced8ae0205fcc53887fcba2b010d283cd685b9ea6acfd708c93b6436e7`。认可记录明确为一次性测试夹具数据，不是用户生产工程授权。

## 自动验证

`src/test_kicad_schematic_branch.py` 共 9 项，覆盖 CRLF 原字节哈希、正交符号引脚坐标、完整支路和旧记录保持、错误 witness/哈希、漏声明引脚、碰线/标签/总线/回折、独立回读发现多余导线或规则变化及固定 CLI 入口。修改后完整回归 `python -B -m unittest discover -s src -p 'test_*.py'` 为 **462 项通过**；`compileall`、`git diff --check` 和本记录中的样板源/release/预览摘要复核通过。

完整项目回归、compileall 和 diff 检查按当前 README 结果记录。本路径只补齐单页候选的已有网络支路；KiCad 10 原理图 live IPC、层级/多单元和任意旧网络重连仍未开放。

## 原理图到 PCB 的网络映射衔接

应用到隔离副本后，R9 的原理图网名和旧 PCB 网名并不完全一致：`R9.1` 的原理图网络为 `Net-(D1-K)`，旧 PCB 对应网络为 `Net-(D1-Pad1)`。新增 `kicad_net_mapping.py` 只在 D1/R1 等全部旧焊盘都通过原理图符号 UUID、footprint UUID、pad UUID、焊盘编号和网络名形成完整一致组时建立这个别名；GND 直接保持同名。4 项单元测试覆盖旧/现代 PCB 语法、缺失 UUID、混网、合网和无 witness 拒绝。

初次封装候选 `kicad-fp-candidate-20261201T050338Z-3d66b5b9082c` 的位置产生 1 个新增 clearance；该候选保留为历史失败/待复核证据。后续把 R9 放在 `(180,85) mm` 的候选 `kicad-fp-candidate-20261201T051555Z-dea32cb07229` 没有新增 violation，pad 回读为 `1=Net-(D1-Pad1), 2=GND`，mapping evidence 保留旧焊盘 witness；执行后重填全板 zone。该候选仍有 1 个未连接项，因此状态保持 `candidate_placed_drc_review_required`。

后续只路由 `Net-(D1-Pad1)`，未连接项 1→0，KiCad DRC/parity 无新增项，未选网络轨迹与完整 pad-net 保持；已在新建隔离副本完成单 PCB 应用和 CLI 重采集，并复核带 MIT 许可的 27 文件迁移包。既有 2 error、17 warning、81 parity 均保留，详见[布线链路验收](kicad-route-acceptance-20261201.md)。
