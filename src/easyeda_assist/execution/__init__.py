"""CAD execution providers.

Decision records and engineering guidance live above this package.  Providers
only perform backend-specific capture, candidate preparation, execution and
feedback; they do not choose designs or grant write permission.
"""
from __future__ import annotations

from .contracts import ExecutionProvider, ProviderOperationError
from .easyeda import EasyedaExecutionProvider
from .kicad import KicadExecutionProvider, provider as kicad_provider


_PROVIDERS = {
    "kicad": kicad_provider,
    "easyeda": EasyedaExecutionProvider(),
}


def get_provider(backend: str) -> ExecutionProvider:
    """Return an explicitly selected backend provider.

    Backend selection is deliberately explicit.  A file suffix, quoted user
    text, or a CAD window label must not silently switch execution providers.
    """
    try:
        return _PROVIDERS[backend]
    except KeyError as exc:
        raise ProviderOperationError(f"不支持的 CAD execution backend: {backend!r}") from exc


__all__ = [
    "ExecutionProvider", "ProviderOperationError", "EasyedaExecutionProvider",
    "KicadExecutionProvider", "get_provider", "kicad_provider",
]
