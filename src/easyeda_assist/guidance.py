"""Ship engineering reasoning guidance directly in agent task packets."""
from .contracts import MODES
from .storage import PROJECT_ROOT


def _role_knowledge(role_id: str, role_templates: dict | None = None) -> str:
    if role_templates is None:
        from .agent_registry import ROLE_TEMPLATES

        role_templates = ROLE_TEMPLATES
    role = role_templates.get(role_id)
    if not isinstance(role, dict):
        raise ValueError('未知专家角色')
    entries = role.get('knowledge_files', [])
    if not isinstance(entries, list):
        raise ValueError('role knowledge_files 必须为路径数组')
    docs_root = (PROJECT_ROOT / 'docs').resolve()
    sections = []
    for entry in entries:
        if not isinstance(entry, str) or not entry.strip():
            raise ValueError('role knowledge_files 包含无效路径')
        path = (PROJECT_ROOT / entry).resolve()
        if docs_root not in path.parents or not path.is_file():
            raise ValueError('role knowledge_files 必须指向存在的仓库 docs/ 文件')
        sections.append(f"## 专家知识：{role.get('name', role_id)}\n\n" +
                        path.read_text(encoding='utf-8'))
    return '\n\n'.join(sections)


def guide(mode: str, *, role_id: str | None = None, role_templates: dict | None = None) -> str:
    if mode not in MODES:
        raise ValueError('未知任务模式')
    docs = PROJECT_ROOT / 'docs'
    content = ((docs / 'agent-guide.md').read_text(encoding='utf-8') + '\n\n' +
               (docs / 'playbooks' / (mode + '.md')).read_text(encoding='utf-8'))
    if role_id is not None:
        extra = _role_knowledge(role_id, role_templates)
    elif mode == 'pcb':
        # Until task dispatch exists, PCB task packets preload both specialist
        # playbooks. Role-specific dispatch can load only its own knowledge.
        extra = '\n\n'.join(filter(None, (
            _role_knowledge('pcb_layout_designer', role_templates),
            _role_knowledge('pcb_routing_designer', role_templates))))
    else:
        extra = ''
    return content + ('\n\n' + extra if extra else '')
