# KiCad 原理图可读性与版式 candidate

`review-kicad-schematic-readability <board.kicad_sch> [--policy <policy.json>]` 对**已保存的磁盘原理图**做只读几何筛查；`new-kicad-schematic-plan --readability-policy <policy.json>` 把同一约束绑定到隔离 candidate。candidate 仍由 `prepare-kicad-schematic-candidate` 在副本中渲染前后 SVG、导出完整 CLI 网表/ERC，并保留原有的引脚网络差分。此检查器不打开/保存 live editor，也不写原始 CAD 文件。

## 阅读原则

先根据电路职责和接口组织功能块，再确定图纸大小/分页。每个区块用简短标题表达职责，输入到输出有清楚方向，局部连接优先用短水平/垂直导线直接展示；跨区块或远距离关系才优先考虑标签，并逐个核对标签连接范围和网络域。按工程实际确定连接器、反馈、保护及测试点的位置。不同块、重复通道和字段保持一致对齐与间距。电源引入和稳压关系安排在读者容易追踪的位置，去耦/反馈应能辨认其服务对象。将连续的功能链强行塞进大单页时，先检查全尺寸打印字高；独立顶层图纸适用于并列模块，层级页适用于自然嵌套或可复用模块。

跨线中段不自动建立导电连接；导线端点才定义连接。绘图时用清楚的 T 形分支和明确节点，减少视觉上无法判断的交叉。局部标签只连当前页，全局标签跨页连接，层级标签连接父子页。绘图标题、页间接口、供电域名称都应该服务于读者判断连接的来源和范围。

以上方法结合 KiCad 10 原理图手册的导线、网格、标签及多页说明，和两份按固定版本引用的原理图可读性技能。不同读者（维修、教学、PCB 设计和审查）有不同的重点；短线和可见连接能帮助顺读，某些较大的功率/层级设计又会更适合分页。不要将任一具体风格提升为电气规则。

资料：

- [KiCad 10 手册：Wires、Grids and snapping](https://docs.kicad.org/10.0/en/eeschema/eeschema.html#wires)
- [KiCad 10 手册：Labels](https://docs.kicad.org/10.0/en/eeschema/eeschema.html#labels)
- [KiCad 10 手册：Multipage and hierarchical design examples](https://docs.kicad.org/10.0/en/eeschema/eeschema.html#multipage_and_hierarchical_design_examples)
- [Keitark Schematic Humanizer（固定版本）](https://github.com/Keitark/pcba-design-skills/tree/d41e9996f052016727403236cf0f7476f8f23a1b/.agents/skills/schematic-humanizer)
- [tommie readable-schematic（固定版本）](https://github.com/tommie-jp/electronics-drawing-skills/tree/af5a009b5fe4cd795f04f5cbc10c27d023c334f9/plugins/readable-schematic)

## 版式操作参数

先用 `kicad-schematic-context <board.kicad_sch>` 获取符号精确 UUID 与坐标。按方案把操作加入计划 `operations`，每项仍需唯一 `id`、操作名、`parameters`、非空 `rationale`。例如：

```json
{
  "id": "power-frame",
  "operation": "add_functional_block",
  "rationale": "给 24 V 输入保护链提供可见的阅读入口",
  "parameters": {
    "title": "24 V input and protection",
    "start": {"x_mm": 12.7, "y_mm": 19.05},
    "end": {"x_mm": 180.34, "y_mm": 139.7}
  }
}
```

| 操作 | parameters | 作用与限制 |
|---|---|---|
| `add_functional_block` | `start/end: {x_mm,y_mm}`，`title` | 同时生成 0.254 mm 无填充细框与 1.524 mm 标题；标题在左上向内偏移 (2.54, 3.81) mm。内容必须落在框内，并以报告/渲染检查框标题净距。 |
| `set_paper` | `before/after: {size,portrait}` | 前状态严格核对，目标 `size` 为 A0–A5，`portrait` 为布尔值。不缩放或重排内容，缩小纸张导致越界会进入报告。 |
| `set_symbol_field_position` | `reference`、`uuid`、`field`、`before/after: {x_mm,y_mm,rotation_deg}` | 只移动 Reference/Value 的位置和正交朝向，内容和器件引脚保持；前状态按坐标核对。 |
| `add_label/add_global_label/add_text` | 旧参数 `at/text`，可选 `rotation_deg`、`font_mm` | 朝向可选 0/90/180/270°，字高范围 0.5–5 mm，默认 1.27 mm；按策略检查可读字高。新增标签会影响电气连接，不能放进 `layout_only` 计划。 |

字段位置示例 `before={"x_mm":25.4,"y_mm":50.8,"rotation_deg":0}`，`after={"x_mm":30.48,"y_mm":50.8,"rotation_deg":0}`。小数坐标宜直接用从源读取的十进制字符串，避免浮点计算引入超过 6 位小数的误差。移动或旋转符号并不会自动移动已连接的导线；应明确规划所有连接变化，或保持原坐标仅整理字段/标题。

## 可执行报告

检查器以 S-expression 保存文件为输入，不推导导线到引脚的电气连接。它只报告可被确定或近似的情况：连接锚点偏离用户声明网格、导线很长、目标字高、图纸安全边距、显式保留区、纸张与区块规划、同源功能框/标题匹配、较密集标签及估算文字/图形包围盒冲突。文字宽度按字符类别近似；镜像、曲线、未知对象和复杂符号图形可能不支持。大工程有 1000000 对遮挡检测上限，并最多保留 2000 项细节（总数仍统计）；触顶会降低覆盖度，严格 candidate 会保持需复核。

策略只允许这些字段；可在 JSON 中仅写需要改变的默认项：

```json
{
  "mode": "strict",
  "grid_mm": 1.27,
  "min_text_height_mm": 1.0,
  "margin_mm": 10,
  "max_wire_length_mm": 50,
  "preferred_max_paper": "A3",
  "reserved_rectangles_mm": [[10, 10, 25, 18]],
  "blocks": [
    {"id": "power_in", "title": "24 V input and protection",
     "bounds_mm": [12, 18, 180, 140], "references": ["J1", "F1", "D1"]}
  ]
}
```

`bounds_mm` 格式为左、上、右、下（单位 mm）；区块互不重叠。references 是人声明的器件职责，不按位号或网名猜测。显式区块时未分配的普通符号、区块外器件、缺少配对标题/框都会进入报告。`reserved_rectangles_mm` 用于避让图框、标题栏或接口留白，需按实际 worksheet 声明。默认不猜测自定义标题栏的几何。`mode=advisory` 只报告，不作策略门禁；`strict` 对候选要求**新增发现为零**，并要求基线与候选都没有被检测上限截断。基线已有的问题会在差分中保留，不要求无关候选顺手修复；按对象身份、发现类型和位置比较，移动一个旧问题可能将其视为新问题。独立只读报告没有基线，`strict` 的 `policy_passed` 表示当页没有发现或未覆盖项；候选 `policy_passed` 表示差分门禁。几何近似仍需 SVG 复核。

建议的计划命令：

```powershell
python -B src/design_assist.py review-kicad-schematic-readability .\design\control.kicad_sch --policy .\readability.json
python -B src/design_assist.py new-kicad-schematic-plan --project .\design\control.kicad_pro --schematic .\design\control.kicad_sch --request '移动 DBUS 区并补充标题' --readability-policy .\readability.json --layout-only
python -B src/design_assist.py review-kicad-schematic-plan <plan.json>
python -B src/design_assist.py prepare-kicad-schematic-candidate <plan.json> --kicad-cli <kicad-cli.exe>
```

`--layout-only` 将计划限定为移动/旋转符号、调整纸张、移动可见文字/字段或添加无电气功能框。计划不得含电气操作或声明引脚网改变；候选仍须以完整 pin/net 网表为基线比较，因此一次意外断线会失败。普通绘图计划使用 `circuit_edit`，须继续声明预期引脚到网络变化。纸张操作限定 KiCad A0–A5，功能框固定无填充细线、左上短标题；没有全自动重排器，器件/标签位置由计划明确给出。

候选 manifest 同时记录 before/after 可读性摘要和完整 JSON 报告。报告总含 `visual_review=pending` 与 `engineering_verified=false`。即使没有候选发现，也应打开同一候选导出的整页与区块 SVG，检查实际文字、符号和标注，不把近似包围盒当成渲染测量；最后独立核对完整网表与 ERC。只整理版式时，完整网络映射、器件清单和 ERC 差分必须完全保持。同步 PCB 与原工程应用仍走各自单独入口。
