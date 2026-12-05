"""Small, dependency-free contracts shared by CAD execution providers."""
from __future__ import annotations

from typing import Any, Protocol


class ProviderOperationError(ValueError):
    """Raised when a provider or operation is not explicitly available."""


class ExecutionProvider(Protocol):
    """Backend boundary used by the command layer.

    Providers expose named operations rather than a generic script runner.
    Each implementation must keep the operation allow-list finite and
    preserve the shared plan/review/approval gates.
    """

    backend: str

    @property
    def operation_names(self) -> tuple[str, ...]:
        ...

    def invoke(self, operation: str, *args: Any, **kwargs: Any) -> Any:
        ...
