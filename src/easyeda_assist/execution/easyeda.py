"""EasyEDA execution provider boundary.

EasyEDA keeps its existing bridge implementation.  This thin provider makes
the backend choice explicit without moving or duplicating the shared decision
layer; future EasyEDA operations can be added to this finite allow-list.
"""
from __future__ import annotations

from typing import Any

from .contracts import ProviderOperationError


class EasyedaExecutionProvider:
    backend = "easyeda"
    _OPERATIONS = {
        "discover": ("bridge", "discover"),
        "connect": ("connection", "connect"),
    }

    @property
    def operation_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._OPERATIONS))

    def invoke(self, operation: str, *args: Any, **kwargs: Any) -> Any:
        try:
            module_name, function_name = self._OPERATIONS[operation]
        except KeyError as exc:
            raise ProviderOperationError(
                f"EasyEDA execution operation 未列入白名单: {operation!r}") from exc
        from importlib import import_module
        function = getattr(import_module(f"{__package__.rsplit('.', 1)[0]}.{module_name}"), function_name, None)
        if not callable(function):
            raise ProviderOperationError(f"EasyEDA execution operation 实现缺失: {operation}")
        return function(*args, **kwargs)
