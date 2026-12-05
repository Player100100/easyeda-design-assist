# KiCad P1 运行验收（2026-12-02）

## 结论

P1 已通过：KiCad provider 可在不连接 EasyEDA bridge 的情况下运行，KiCad 10.0.8 PCB editor 的隔离 MIT 样板已完成 live IPC capture、live DRC、exact-hash 计划生成和 review。P2 真实 editor 写入与反馈链路已在[后续批处理验收](kicad-live-batch-acceptance-20261202.md)完成；本文件保留 P1 当时的基线。

## 环境与样板

- KiCad：`10.0.8`
- `kicad-python`：`0.9.2`（项目外 venv：`easyeda-设计助手-data/runtime/kicad-ipc-venv/`）
- 样板：`Mick3DIY/EasyPicoPCB`
- 许可：MIT
- 隔离副本：`easyeda-设计助手-data/open-source-pilots/easypico-board-edit-test-20261201/`
- 隔离 PCB 文件 SHA256：`78a3224d1b4bc543208a65fe72bf308b857c15f0dd82abb1f7757d43fde4848e`
- 隔离工程文件 SHA256：`08e5081f46ee7122422a6e6531bec46ec7253ad8e5b069b1ef022bc85f8299b3`

## P1 证据

| 项目 | 结果 |
|---|---|
| provider 入口 | `execution-backends` 可列出 EasyEDA/KiCad 白名单；provider 专项测试通过 |
| provider 依赖边界 | 系统 Python 保留 protobuf 7.36.2；IPC 使用项目数据目录 venv 的 `kicad-python 0.9.2` / protobuf 5.29.6；两个环境 `pip check` 均通过 |
| 磁盘 provider | 系统 Python 在未安装全局 `kicad-python` 时完成 `kicad-capture`；snapshot SHA256 `58c753a00dc77b70f407da64ab7f71f38e8341a6416fe9838c4ec98accf83368` |
| 当前 editor | KiCad 10.0.8，目标身份为隔离副本 `EasyPicoPCB.kicad_pcb` |
| live snapshot | `easyeda-设计助手-data/kicad-live-captures/kicad-live-20261201T181241Z-d2f3cdaec575/snapshot.json` |
| snapshot SHA256 | `dee6c2d0856b0f4c659f49c0ebd0983c15e66f1e734ac6e5edabaf745c8fe086` |
| live board source SHA256 | `378c5abd2518473338b563705bb6db4a07df6c32678dd00570f1838279511433` |
| live board 计数 | 23 footprints、202 tracks、0 vias、1 zone、43 nets |
| 保存状态 | `contains_unsaved_edits=null`；KiCad 10 API 无法判断 dirty 状态 |
| live DRC | 19 violations：2 error、17 warning；0 unconnected；80 schematic parity |
| DRC summary | `easyeda-设计助手-data/kicad-live-audits/kicad-live-drc-20261201T182135Z-d09da8dfe736/summary.json`，SHA256 `8d78a40c5b8ab444c6f966707f99129935b2a70f8301817306b86068c2587463` |

## P2 后续验收

本文件记录的 P1 运行基线已在 2026-12-02 延伸到真实隔离 PCB editor batch。当前结论、批准、逐步 IPC 回读、DRC 新增的 via dangling warning、feedback、关闭 editor 后磁盘基线不变以及 535 项回归见[KiCad Live IPC 批处理验收](kicad-live-batch-acceptance-20261202.md)。

工程正确性、制造、热、回流和实板验证仍未建立；该批次不构成这些验收。

