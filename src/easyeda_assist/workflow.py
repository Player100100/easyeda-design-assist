"""Independent interaction intent and analysis scope; never grants CAD access."""
from __future__ import annotations

INTERACTIONS = {
    "advice": "辅助绘制",
    "collaborative": "协同绘制",
    "co_decision": "协同决策",
}
SCOPES = ("component", "module", "board", "product")
TASK_MODES = ("datasheet", "selection", "topology", "schematic", "pcb", "local-check")
STEPS = ("目标与边界", "方案与电路", "PCB 与投板", "上电与联调", "验证与改版")
DECISION_PROTOCOL = (
    "先明确本轮决策目标、评价标准、硬约束和会改变结论的未知项；必要时先向用户补问。",
    "按依赖关系拆成决策点，每轮只处理一个决策点；依赖前项的决策须等前项记录后再开始。",
    "针对当前决策给出推荐项和有意义的候选项，用同一组条件比较证据、适用边界、取舍、风险、假设和置信度。",
    "提出聚焦的选择/偏好问题并等待用户答复；沉默不算认可，不代替用户选定，也不推进依赖该选择的决策。",
    "收到明确选择后，记录用户原意、理由和时间；仅按用户明确表述更新被拒绝或暂缓的候选，再进入下一个可进行的决策点。",
    "约束或证据变化时重新打开受影响的决策；所需决策完成后，汇总方案、未决项、风险和验证计划，请用户确认最终方案。",
)

# Human checkpoints are deliberately separate from CAD approval.  They pause
# the collaborative decision loop at engineering review boundaries; a positive
# checkpoint decision still does not authorize a CAD write.
HUMAN_CHECKPOINTS = {
    "selection_review": {
        "stage": "selection",
        "name": "选型人工检查点",
        "required_modes": ("selection", "topology", "schematic", "pcb"),
        "method": "按选型方法定位目标与相邻网络，整理工况/额定值/封装/供货约束，查原手册并用最坏工况比较候选。",
        "agent_deliverables": ("候选比较与推荐理由", "关键额定值/封装/引脚核对", "假设、替代风险和验证动作"),
        "human_check": "确认采用、替换候选、补充工况或暂缓选型；未确认不得冻结器件选择。",
        "blocks_until": "schematic_design",
    },
    "schematic_review": {
        "stage": "schematic",
        "name": "原理图绘制人工检查点",
        "required_modes": ("schematic", "pcb"),
        "method": "按原理图方法核对功能块、接口方向、引脚/网络、框与标题、对齐、走线净距，并分别准备视觉、网表和详细 DRC 证据。",
        "agent_deliverables": ("具体连接差异和局部影响", "版式/模块框/走线取舍", "修改前后 SVG、完整网表和 DRC 复核计划"),
        "human_check": "检查电气意图和页面可读性，确认原理图方案可进入 PCB；未确认不得进入 PCB 布局。",
        "blocks_until": "pcb_layout",
    },
    "pcb_layout_review": {
        "stage": "pcb_layout",
        "name": "PCB 布局人工检查点",
        "required_modes": ("pcb",),
        "method": "按 PCB 方法先核对板框/机械、层叠/参考平面、分区、器件高度、关键电源回路、回流和制造规则，再评审器件位置。",
        "agent_deliverables": ("布局分区和器件放置计划", "层分工/回流/关键回路依据", "板框、封装、间距、热和制造风险"),
        "human_check": "检查机械可行性、功能分区、关键回路和回流路径；未确认不得开始大规模 PCB 布线。",
        "blocks_until": "pcb_routing",
    },
    "pcb_routing_review": {
        "stage": "pcb_routing",
        "name": "PCB 布线人工检查点",
        "required_modes": ("pcb",),
        "method": "按 PCB 方法先处理载流、隔离、差分、时钟、反馈和敏感网络，核对层、线宽/间距、阻抗、回流、铺铜和未选网络保持。",
        "agent_deliverables": ("关键网络路径和层/回流说明", "线宽/间距/阻抗依据", "布线后 DRC、未连接、铜区和制造包复核"),
        "human_check": "检查关键路径、回流、阻抗/制造约束和剩余风险；未确认不得形成投板/发布结论。",
        "blocks_until": "verification",
    },
}

CHECKPOINT_ORDER = tuple(HUMAN_CHECKPOINTS)
SIGNALS = {
    "unclear_module_boundary": ("board", "模块边界尚未确定"),
    "shared_power": ("board", "共享供电或回流条件影响多个模块"),
    "shared_timing": ("board", "共享时钟、复位或启动时序需要整板核对"),
    "budget_conflict": ("board", "功耗、热、成本或尺寸预算存在跨模块冲突"),
    "cross_board": ("product", "涉及多个物理板卡实例及其端到端连接"),
}
QUERY_HINTS = {
    "identity": "查询目标器件与库身份",
    "geometry": "查询引脚几何与符号边界",
    "connectivity": "读取网表并定点扩展关联网络",
    "ratings": "核对厂商手册并按实际工况计算或测量",
    "capability": "检查当前客户端、操作与适配器能力",
    "use_case": "询问现有资料无法确定的用途、工况或关键取舍",
}


def _validate_task_mode(task_mode):
    if not isinstance(task_mode, str) or task_mode not in TASK_MODES:
        raise ValueError("task_mode 必须为 datasheet/selection/topology/schematic/pcb/local-check")


def checkpoint_ids(task_mode=None, interaction="co_decision"):
    if interaction != "co_decision":
        return []
    if task_mode is None:
        return list(CHECKPOINT_ORDER)
    _validate_task_mode(task_mode)
    return [checkpoint_id for checkpoint_id in CHECKPOINT_ORDER
            if task_mode in HUMAN_CHECKPOINTS[checkpoint_id]["required_modes"]]


def checkpoint_specs(task_mode=None, interaction="co_decision"):
    return [{"id": checkpoint_id, **{key: list(value) if isinstance(value, tuple) else value
                                     for key, value in HUMAN_CHECKPOINTS[checkpoint_id].items()
                                     if key != "required_modes"},
             "required": task_mode is None or task_mode in HUMAN_CHECKPOINTS[checkpoint_id]["required_modes"]}
            for checkpoint_id in checkpoint_ids(task_mode, interaction)]


def checkpoint_records(task_mode, interaction="co_decision"):
    return [{"id": item["id"], "stage": item["stage"], "status": "pending",
             "decision": "pending", "decision_record": ""}
            for item in checkpoint_specs(task_mode, interaction)]


def decision_protocol_for(task_mode=None):
    protocol = list(DECISION_PROTOCOL)
    if task_mode is not None:
        _validate_task_mode(task_mode)
        protocol.insert(2, f"按 `{task_mode}` 工作任务模式及对应 playbook 推进：先完成该模式要求的事实采集、约束整理、方案比较和验证规划，再进入下一决策点。")
    protocol.append("到达适用的人工检查点时，汇总本阶段产物、依据、风险和未决项，暂停并等待用户明确检查结果；检查点未通过或被暂缓时不得推进其后的阶段。")
    for item in checkpoint_specs(task_mode):
        protocol.append(f"{item['name']}：{item['method']} 人工确认：{item['human_check']}")
    return protocol


def checkpoint_instructions(task_mode=None, interaction="co_decision"):
    if interaction != "co_decision":
        return []
    return [f"{index}. {item['name']}（{item['stage']}）：{item['method']} 人工检查：{item['human_check']}"
            for index, item in enumerate(checkpoint_specs(task_mode, interaction), 1)]


def context(interaction="advice", scope="module", signals=(), missing=(), task_mode=None):
    if not isinstance(interaction, str) or interaction not in INTERACTIONS:
        raise ValueError("interaction 必须为 advice/collaborative/co_decision")
    if not isinstance(scope, str) or scope not in SCOPES:
        raise ValueError("analysis_scope 必须为 component/module/board/product")
    if task_mode is not None:
        _validate_task_mode(task_mode)
    for values, allowed, label in ((signals, SIGNALS, "scope_signals"), (missing, QUERY_HINTS, "missing_facts")):
        if not isinstance(values, (list, tuple)) or any(not isinstance(x, str) or x not in allowed for x in values):
            raise ValueError(label + " 包含未知项目")
        if len(values) != len(set(values)):
            raise ValueError(label + " 不得重复")
    effective = max((scope, *(SIGNALS[x][0] for x in signals)), key=SCOPES.index)
    result = {"interaction": interaction, "analysis_scope": effective,
              "scope_signals": list(signals), "missing_facts": list(missing)}
    if task_mode is not None and interaction == "co_decision":
        result["task_mode"] = task_mode
        result["human_checkpoints"] = checkpoint_ids(task_mode, interaction)
    return result


def validate_workflow(record):
    base = {"interaction", "analysis_scope", "scope_signals", "missing_facts"}
    allowed = base | {"task_mode", "human_checkpoints"}
    if not isinstance(record, dict) or not base <= set(record) or not set(record) <= allowed:
        raise ValueError("workflow 必须包含 interaction、analysis_scope、scope_signals、missing_facts")
    has_mode = "task_mode" in record or "human_checkpoints" in record
    if has_mode and not {"task_mode", "human_checkpoints"} <= set(record):
        raise ValueError("包含 task_mode 时必须同时记录 human_checkpoints")
    if has_mode and record.get("interaction") != "co_decision":
        raise ValueError("只有 co_decision workflow 可以绑定 task_mode 和 human_checkpoints")
    expected = context(record["interaction"], record["analysis_scope"], record["scope_signals"],
                       record["missing_facts"], record.get("task_mode"))
    if expected != record:
        raise ValueError("analysis_scope 未覆盖已登记的范围提升信号")


def workflow_guide(interaction="advice", scope="module", signals=(), missing=(), task_mode=None):
    state = context(interaction, scope, signals, missing, task_mode)
    return {**state, "interaction_name": INTERACTIONS[interaction], "steps": list(STEPS),
            "decision_protocol": decision_protocol_for(task_mode) if interaction == "co_decision" else [],
            "human_checkpoint_specs": checkpoint_specs(task_mode, interaction),
            "scope_reasons": [SIGNALS[x][1] for x in signals],
            "next_queries": [QUERY_HINTS[x] for x in missing], "cad_write_authorized": False,
            "guidance": ["采用能闭合当前问题的最小范围，并保留上一级接口上下文。",
                         "简单咨询可直接回答；持续设计再复用项目或任务档案。",
                         "只补会影响当前决定的缺项，独立工作继续推进。",
                         "协同绘制先细化具体方案；有效认可范围内连续执行，变化时复核受影响部分。",
                         "协同决策按当前工程任务模式的方法逐项给出建议和候选；到达适用的人工检查点时暂停并记录检查结果。",
                         "分析范围提升不扩大绘图授权；模式不代表接口能力或工程验证通过。"]}
