# KiCad 板框与铜区候选验收（2026-12-01）

本轮为 EasyEDA 的新增板框、铜区创建/重建提供 KiCad 磁盘工程等价路径，并保留隔离候选、逐对象回读和前后 DRC。现有 IPC 路径保持独立；本轮没有编辑或保存 live editor。完整覆盖以[矩阵](kicad-equivalence.md)为准。

## 固定入口和操作

```powershell
python -B src/design_assist.py kicad-board-context '<Board.kicad_pcb>'
python -B src/design_assist.py new-kicad-board-plan '<disk-snapshot.json>' --project '<Board.kicad_pro>' --schematic '<Board.kicad_sch>' --board '<Board.kicad_pcb>' --request '<具体目的>'
python -B src/design_assist.py review-kicad-board-plan '<plan.json>'
python -B src/design_assist.py prepare-kicad-board-candidate '<plan.json>' --kicad-cli '<kicad-cli.exe>' --kicad-python '<KiCad/python.exe>'
```

`new` 创建待填计划，agent 根据 context 中的真实 UUID/hash 填操作，程序不接受任意脚本。支持：

| operation | 绑定参数与边界 |
|---|---|
| `add_board_outline` | 显式整数纳米顶点、每条边 UUID、线宽。要求源板和封装内没有 Edge.Cuts，生成闭合简单直边多边形；拒绝重复点、自交、非相邻边接触、退化/共线连续边；不支持圆弧、孔槽或替换旧板框。 |
| `add_copper_zone` | 新 UUID、name、精确 net/layers、轮廓、clearance、最小厚度、热焊盘间距及桥宽。要求已有板框和已定义网络，只能用启用铜层。 |
| `replace_zone_outline` | 指定 zone UUID、完整原记录 SHA256 和新轮廓；其余 zone 参数保持。只支持一个外边界、无孔洞；锁定或 keepout 对象拒绝。旧填充移除并在后续明确重填。 |
| `remove_copper_zone` | 指定 zone UUID 和完整原记录 SHA256，拒绝锁定或 keepout。删除后若仍有 zone，必须再明确重填。 |
| `refill_zones` | 参数固定为 `scope=all-zones`，只能放最后，必须确实有剩余 zone。全板所有填充几何都可能变化。 |

计划绑定磁盘 snapshot、原始 project/schematic/board hash 和支持文件 inventory，review 顺序模拟各项操作并重核输入。旧文件采用 numeric net/net_name、tstamp 和填充厚度标记，新版文件支持 net 名称；不能把新旧格式混合视为兼容。

## 候选与范围外保持

生成三个工程副本：baseline、candidate 和 refill staging。计划只修改 candidate 中声明的板框/zone。KiCad CLI `pcb drc --refill-zones --save-board` 只运行在 staging；程序仅抽取其 `filled_polygon`/`fill_segments`，合并回 candidate 的同 UUID zone，其他非填充记录与计划预期做结构等价检查，保留原文件的其余记录字节。

随后对最终 candidate 运行 CLI DRC，以先发现文件格式错误；独立 `pcbnew` 再核对全部 footprint UUID/reference/value/library/symbol path、pad UUID/number/net/位置、轨迹 UUID/逐网几何和网络代码表保持。zone 回读检查 UUID 清单、轮廓、网络/层、name、锁定/keepout、clearance/min-thickness 和 thermal gap/bridge。新增板框边还核对 UUID、端点和线宽。原理图及工程配置仅复制。

CLI/worker 均有超时。最终回读限 45 秒，失败返回 `status=failed`、CLI 退出 3，保留 candidate 和前后 DRC。候选摘要不会把完整填充多边形或大型报告输出到终端；完整 artifacts 和实现脚本 SHA256 留在 manifest。

## MIT EasyPicoPCB 实测

工具 KiCad **10.0.8** CLI 与安装包 Python。样板 [Mick3DIY/EasyPicoPCB](https://github.com/Mick3DIY/EasyPicoPCB)，MIT，固定 commit `03c599030ffce004cf1bd5bb304d803c5797aa39`。仅在外部 data 的独立副本上解锁测试 zone 或删除板框；上游原件 SHA256 保持 `15ff5bbcfe864983e7f72981fdbb4c113b76be263b4bad11d880a84ea4d76882`。所有最终候选和工程包都位于源码目录外，根 LICENSE 与 kicad/LICENSE 随包携带。

| 场景 | 结果与源板保持 |
|---|---|
| 原 B.Cu GND zone 右边界向内缩 1 mm，重填全板 | 23 footprint、202 track、zone UUID 和规则回读一致，3 个填充多边形；DRC 2 error/17 warning/0 unconnected/80 parity 保持，无新增 finding。隔离输入板 SHA256 `78a3224d1b4bc543208a65fe72bf308b857c15f0dd82abb1f7757d43fde4848e` 保持。 |
| 缺失板框副本新增 100×100 mm 四条 Edge.Cuts 并重填 | 端点范围 (95,45)–(195,145) mm，线宽 0.05 mm，4 个 UUID 与实际端点回读一致；footprint/pad/202 track 保持。DRC 3→2 error，17 warning、0 unconnected、80 parity 保持，消除缺板框 finding，无新增项。输入板 SHA256 `744a05a8dc8e421359d6accf491bdb869d44a74400ed379271d06bf6ef3eb755` 保持。 |
| 删除旧 GND zone，新建 `GND candidate` B.Cu zone 并重填 | 新 UUID `00000000-0000-4000-8000-000000000030`，clearance/thermal gap/bridge 0.508 mm、min thickness 0.254 mm，5 个填充多边形；23 footprint/pad、202 track/net 保持，DRC 2 error/17 warning/0 unconnected/80 parity 保持，无新增 finding。 |

以上都保留原有 courtyard 错误及原理图一致性问题，不能称为工程设计通过。1 mm 铜区退让和 100 mm 方板仅为接口测试输入，不能作为机械边界或载流/回流建议。

最终外部 candidate 清单（位于 `kicad-board-candidates/`）：

| 场景 | candidate ID / manifest SHA256 | PCB SHA256 |
|---|---|---|
| 轮廓重建 | `kicad-board-candidate-20261201T024013Z-dc4e21151143` / `4cfba35dd39cfd05f6f0d9d2c7b33b57f1b7d88db022a47e550e6a9ad8e87e52` | `3c16096a18a5c8baab6c6024dacaa4e3354530fdf5f5b531d32ca99ec9029dc3` |
| 板框恢复 | `kicad-board-candidate-20261201T024022Z-7d6c548ffa25` / `d4b6533ffbae1ab41c9b84286c99164b37892ef0d14630131ae151709364aeb7` | `6e837c41761e621d1b5a7f0d4dcfa7b42cd5a2baf3b2da0070c67e36ced06c4b` |
| 删除/重建 | `kicad-board-candidate-20261201T024032Z-26ec89ee6228` / `29014e4c7e44e6b32c8cb1f73cf67900ec2244818bcbbf7358c616b290f4f4c2` | `daf12465c4f930b693f6fa2fc6750d2a7010b91e8cb34fc2466154e026f97741` |

三个最终包均有 23 个绑定文件，位于外部 `kicad-release-validation/`：

| 工程包目录 | release manifest SHA256 |
|---|---|
| `easypico-zone-outline-20261201-final/` | `c152485776be3e7dc0c1ddb1f01c107fe135c0a79fcfaeb1fbe383cf4d9d37ec` |
| `easypico-board-outline-20261201-final/` | `63727c2e2f27a328412717c3e6c17f63944a656dbcbeba28ed39a822ee86a0dc` |
| `easypico-zone-recreate-20261201-final/` | `040d723a70a5f58112452c7d238121ff5bc9f22a9e0b6511e15db9639c2973b9` |

机器可核验验收清单为 `kicad-release-validation/board-edit-acceptance-20261201.json`，SHA256 `dc794d5aeee53f05d12b0f3fdbc7a4d61acd27bc64fda893dd443c4ec3c8f7d7`。

删除/重建 zone 的最终工程包已独立再次采集，仍为 23 footprint/202 track/1 zone、DRC 2 error/17 warning/0 unconnected/80 parity。重采集 snapshot SHA256 `00bd2ee780c14fbf31d1c6f731adb4dfe9276910a4ad44a5ce8a2026567f46ef`，记录 `kicad-release-validation/board-edit-recapture-20261201.json` SHA256 `5342141df2b08a787fc251b925aedc034066534a1a485c63b5743245acc42b20`。

另用 KiCad 10 原生保存的 `version=20260206` 工程副本验证新版名称 net/uuid 语法。新建 `GND modern candidate`，规则与 pad/net/track 回读保持，无新增 finding；候选 `kicad-board-candidate-20261201T024706Z-dc50d8d3a74d`，manifest SHA256 `739b7e4315a9a831aa0fa025cbfa504d86349a84685c0c24077e26d1b708618c`，PCB SHA256 `6af09e74d5b85cdf01676ddcd500f515e0547044f341959d28cc3b16010092c5`。记录 `kicad-release-validation/board-edit-modern-acceptance-20261201.json` SHA256 `facbddef8178bc9ec8d4411571fd03fa475ba5a367963db3d352015d667b76e1`。

## 失败现场与验证

早期新 zone 在旧版 PCB 中混用了新版 layers/uuid 及缺失填充厚度标记，CLI 能保存 staging，但最终 `pcbnew.LoadBoard` 停在隐藏错误对话。原失败 manifest `kicad-board-candidate-20261201T021600Z-07fea1d20395` 和 300 秒超时记录保留。修复时为旧版单层生成 `layer`、`tstamp`、`filled_areas_thickness no`，新版保持名称 net/uuid；增加对应格式回归测试，并先运行最终 CLI DRC，将独立回读超时收敛至 45 秒。没有对 live editor 执行写入；诊断 loader 进程已关闭。

完整回归 `python -B -m unittest discover -s src -p 'test_*.py'`：**427 项通过**。本轮新增 13 项板框/铜区测试覆盖精确 zone 身份、锁定/keepout、简单多边形、既有板框/封装 Edge.Cuts、网络/层、旧新版格式、重填顺序、staging 非填充变化隔离、失败/超时归档及 CLI 输出；release 测试覆盖新 candidate kind。编译和差异检查通过。

尚未覆盖源工程安全回写、live 保存、圆弧/孔槽板框、复杂多边形 zone 编辑、物理叠层和规则统一编辑；制造包及视觉/物理验证独立进行。
