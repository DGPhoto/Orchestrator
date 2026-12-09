"""Registro degli adapter. Gli adapter sono separati dal motore (orchestrator/core)."""
from .base import Adapter
from .claude_code import ClaudeCodeAdapter
from .codex import CodexAdapter

REGISTRY = {'command': Adapter, 'claude-code': ClaudeCodeAdapter, 'codex': CodexAdapter}


def make_adapter(agent_id, cfg, env_cfg, clock=None):
    kind = cfg.get('adapter', 'command')
    try:
        cls = REGISTRY[kind]
    except KeyError:
        raise ValueError(f'Adapter non supportato: {kind}')
    return cls(agent_id, cfg, env_cfg, clock)
