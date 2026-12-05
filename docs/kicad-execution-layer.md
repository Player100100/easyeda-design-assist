# KiCad 独立执行层

KiCad 现在通过 `src/easyeda_assist/execution/kicad.py` 作为独立 provider 接入。共享决策层继续使用原有的 `project/task/recommendation/decision/traceability/feedback` 对象；provider 只负责 KiCad 特有的采集、候选生成、CLI/IPC 执行、应用和反馈。

## 边界

```text
共享决策层
  project / task / recommendation / decision / traceability / feedback
                         ↓
执行层 provider 选择（明确 backend）
  ├─ EasyEDA provider → 现有 bridge / API 固定入口
  └─ KiCad provider   → CLI / S-expression candidate / PCB IPC / apply
```

KiCad provider 的操作是源码固定白名单。它通过延迟导入调用现有 `kicad_*.py` 实现，因此核心安装不要求 KiCad 或 `kicad-python`；实时 IPC 只在调用对应操作时检查可选依赖。未知操作会直接失败，不会回退到 EasyEDA，也不会执行任意脚本。

CLI 保留既有 `kicad-*` 命令和输出格式，但其函数入口已经从 provider 解析。这样可以逐步把实现文件迁移到更深的 provider 子包，而不改变共享任务档案和历史命令。

## 执行状态

- 磁盘路径：复制工程到临时目录，运行 KiCad CLI/`pcbnew`，生成候选和检查证据。
- 候选应用：`new → review → approve → execute`，保留来源哈希、备份、claim、intent 和写后回读。
- Live PCB：使用官方 IPC，绑定工程和板身份；KiCad 10 的保存/dirty 状态保持 `unknown`。
- 反馈：`kicad-apply-feedback`、`kicad-pcb-feedback` 返回共享复核图，不修改用户决定或工程验收。

## 当前验证

provider 白名单、延迟加载、EasyEDA/KiCad 显式选择、`execution-backends` 命令和 CLI 兼容性由 `test_execution_provider.py` 覆盖；`kicad-pcb-feedback` CLI 也有真实调用路由的回归测试。2026-12-02 完整项目回归为 **535 tests / OK**，并通过 `compileall` 与 `git diff --check`。真实 editor 已验证 add_track/add_via/refill_zones 子集；其它白名单操作仍须单独验收。
