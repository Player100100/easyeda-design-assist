# KiCad 原理图可读性 candidate 验收（2026-12-03）

实现说明见[使用方法和资料](kicad-schematic-readability.md)。本轮只改设计助手 harness；原始 STM32 CAD 与 MIT 工程均保持不变。

## 基线筛查

对 STM32 控制板已保存版 `design/stm32-control.kicad_sch` 运行只读 `review-kicad-schematic-readability`。源 SHA-256 前后均为 `7da09de54f19e84838cf4dfab412f4e018db8c258aff8805791a9b6583f5c287`。报告识别到 106 个 KiCad symbol 对象（含 8 个电源 flag）、527 个可见字段/标注、313 根导线/313 个标签；原图是 A0，已有 9 个功能框和标题。

按实际矩形、标题和符号位置绑定 9 个区块，字高策略设为 1.0 mm 后，初次筛查报告 403 项：313 条 `small_text`、80 条 `text_symbol_overlap` 包围盒候选、9 个标签较密的区块及 1 项纸张超过偏好 A3 的提醒。符号几何覆盖不完整，整体为 `coverage=partial`。其中包围盒冲突是优先放大检查的近似候选；它不是 KiCad 渲染遮挡的证明。标签密度是版式提示，不能推导成连接错误。ERC/DRC 的既有 0 项结果与可读性相互独立。

## 隔离 candidate 实测

使用外部 MIT EasyPicoPCB 测试副本及 KiCad 10.0.8 CLI 测试三个新增版式操作：移动 R1 的数值字段、添加无电气功能框/标题、将图纸尺寸改为 ISO A3。计划以 `layout_only` 和 `strict` 模式绑定。该小板原有 20 个器件和 117 个已连接引脚；候选前后器件及逐引脚网络完全一致，ERC 新增/消失均为 0；strict baseline-delta 检查没有新可读性发现，报告为 `readability_policy_passed=true`。

隔离候选 SHA-256：`72ede5aadfe79a10d38aa858b16e1f7807672b673c6fca769b6b4be74c73bed7`。完整 manifest 路径位于 harness 外的 `easyeda-设计助手-data/kicad-schematic-candidates/kicad-sch-candidate-20261203T123422Z-cb5c1e3d4a5a/manifest.json`，SHA-256 为 `e568a22511d2ee0233fb47e640037f0ce75314395833c5183f94a59132026fb3`。操作只写候选副本；源工程 inventory/原理图 hash 重核一致。最终状态仍为 `electrical_checks_passed_visual_review_pending`；该压力样例故意不作为发布版式，并没有宣称通过人工 SVG 视觉审查。

## 能力边界

静态检查是保守的几何近似，不从坐标推断电气连接，也不读取未保存的编辑器内容。严格模式只拦新增发现；已存在的可读性问题保留在基线报告里。移动器件后的 pin/net 不一致仍会被完整网表比较发现。长/斜跨线、文字字宽、曲线、复杂符号和功能区接口仍须人工检查 KiCad 导出的整页与放大 SVG。候选不自动重排器件、不自动分页、不同步 PCB、不回写原工程。

自动回归：`python -B -m unittest discover -s src -p 'test_*.py'`，570 项通过。目标代码编译通过，`git diff --check` 无空白错误。实测原理图/网格/SVG只用于离线候选流程；没有启动或修改用户 KiCad 编辑器。
