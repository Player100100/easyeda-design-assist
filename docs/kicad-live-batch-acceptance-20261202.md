# KiCad PCB Live IPC 批处理验收（2026-12-02）

## 结论

在 MIT EasyPicoPCB 的隔离副本和 KiCad 10.0.8 PCB editor 上完成一次真实 IPC 批处理。3 个计划步骤均成功回读：新增指定网络轨迹、新增通孔、重填 1 个 zone。IPC 执行结果为 `operations_verified`，`document_saved=false`；KiCad 10 dirty 状态不可用，`save_state=unknown`。执行后 DRC 新增 1 条 `via_dangling` warning，反馈记录 `needs_review=true`、`engineering_verified=false`。测试 editor 已关闭且未保存，隔离工程的磁盘 PCB/project 哈希保持基线。

这是执行链路验收，不是设计/制造验收。该孤立通孔被 KiCad 正确报告为 dangling，不能把 DRC 差分称为无回归。

## 目标与基线

- 样板：`Mick3DIY/EasyPicoPCB`，MIT，commit `03c599030ffce004cf1bd5bb304d803c5797aa39`
- KiCad：10.0.8；PCB IPC 客户端：`kicad-python 0.9.2`
- 目标：`easyeda-设计助手-data/open-source-pilots/easypico-board-edit-test-20261201/EasyPicoPCB.kicad_pcb`
- 基线 live snapshot SHA256：`dee6c2d0856b0f4c659f49c0ebd0983c15e66f1e734ac6e5edabaf745c8fe086`
- 基线 live source SHA256：`378c5abd2518473338b563705bb6db4a07df6c32678dd00570f1838279511433`
- 基线 DRC：19 violations（2 error、17 warning）、0 unconnected、80 schematic parity
- 用户认可：`认可并执行`，绑定 plan SHA256 `92aba1baedb063c78ec04933c1f9bae0463f3e1c02cd8ba45eaee63911ecd41e`
- approval SHA256：`9c196df20aea451bbbebf3f9d9cc2e010bf17195a6d551c4915ec52fc365a942`

## 执行结果

- 执行目录：`easyeda-设计助手-data/kicad-pcb-executions/kicad-pcb-20261202T003957Z-a35f619ce5c6/`
- 执行结果 SHA256：`8c67a8864d144a2961efc5f9c4bb5f66adbbc9b69902127c4c456b312cef57cf`
- receipt SHA256：`2e972ca4246353f89f4233a649f9578bfbea39b204ef01753ec664d9545f1dec`
- 执行状态：`operations_verified`
- step 1：F.Cu、`Net-(D1-Pad1)`、1 mm、250 µm；回读 KIID `bdf0a89e-de0b-4a9d-a6df-90cdd500d632`
- step 2：同网通孔，直径 600 µm、钻孔 300 µm；回读 KIID `2823d049-e144-442e-97ec-4865314663f5`
- step 3：`refill_zones(scope=all-zones)`，1/1 zone 有 filled polygons
- 执行后 live snapshot SHA256：`2d2bc126c00b72f57bf5e6c97941a1cda6dd90cc16ec71b12ed3171346947c18`
- 执行后 source SHA256：`dbc70b094ad36c8b542f108e732cc5f907724d0996894f555ef9885df16757db`
- `document_saved=false`；`save_state=unknown`

## DRC 与反馈

执行后 live DRC summary：`easyeda-设计助手-data/kicad-live-audits/kicad-live-drc-20261202T004056Z-eb554c5a4d22/summary.json`，SHA256 `820df8d257914d967f7c02b755cc8f117f29c3cf102348ed141f492557e07006`。

结果为 20 violations：2 error、18 warning；0 unconnected；80 parity。与基线比较新增 1 条 warning：

```text
type: via_dangling
description: Via is not connected or connected on only one layer
position: 137.3472 mm, 133.8072 mm
net: Net-(D1-Pad1)
```

DRC difference：`easyeda-设计助手-data/kicad-live-drc-diffs/kicad-live-drc-diff-20261202T004152Z-0f889839729e/difference.json`，SHA256 `03ae329942abe764bbce4194ff39618933407059d9603ce22896b67f2cbf64c5`；没有新增 unconnected 或 schematic parity finding。

`kicad-pcb-feedback` CLI 生成 feedback：`easyeda-设计助手-data/drawing-feedback/92aba1baedb063c78ec04933c1f9bae0463f3e1c02cd8ba45eaee63911ecd41e/feedback-20261202T005233Z-10327f23bc91.json`，SHA256 `06c618faa6f104a126119bd2496f24b77281cf81329943067e15efc86bde5bb2`。Feedback 保留 `needs_review=true`、`save_state=unknown` 和 `engineering_verified=false`。

## 持久化与恢复

计划执行器没有保存 PCB editor 文档。执行后关闭的是本轮启动且命令行绑定上述隔离副本的 `pcbnew.exe` PID 37064；关闭后验证隔离副本磁盘文件仍为：

- PCB SHA256：`78a3224d1b4bc543208a65fe72bf308b857c15f0dd82abb1f7757d43fde4848e`
- project SHA256：`08e5081f46ee7122422a6e6531bec46ec7253ad8e5b069b1ef022bc85f8299b3`

关闭后再次运行 `kicad-capture`，磁盘 PCB 回到基线计数（23 footprints、202 tracks、0 vias、1 zone、43 nets），DRC 19 violations/0 unconnected/80 parity；snapshot SHA256 `a02bb48afb8a4885c1a95136920c5bdc13e1a8889261655823f442cc55990e84`。因此 IPC 修改只存在于 editor 内存，没有保存到磁盘。

## CLI 回归修复

本轮发现 `main()` 内的 argparse parser 变量 `kicad_pcb_feedback` 遮蔽同名 provider 函数，导致 `kicad-pcb-feedback` CLI 报 `'ArgumentParser' object is not callable`。已将局部 parser 重命名为 `kicad_pcb_feedback_parser`，并在 `test_kicad_live_feedback.py` 增加 CLI 路由回归测试。

本轮完整回归：**535 tests / OK**。`compileall`、`git diff --check`、系统 Python 与 KiCad IPC venv 的 `pip check` 均通过。

## 限制

- KiCad 10 的 live document dirty/save 状态保持 unknown；不能由 IPC snapshot 推断文件已保存。
- 新增 dangling via 是计划测试项的真实 DRC finding，需在工程使用前移除或接入有效的另一层铜线，并重新验证。
- 既有 DRC/ERC/parity 问题保留；本验收不代表电气、机械、热、回流或制造通过。
- 其他白名单写操作（如 footprint 删除、属性修改）尚未因此获得真实 editor batch 实测。
