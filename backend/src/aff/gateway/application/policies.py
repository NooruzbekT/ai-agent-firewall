from __future__ import annotations

from aff.gateway.domain.policy.model import Policy
from aff.gateway.domain.ports.policy_source import LoadedPolicy, PolicySource


class PolicyHolder:
    """Активная политика; при reload заменяется целиком, читатели не видят смеси."""

    def __init__(self, source: PolicySource) -> None:
        self._source = source
        self._loaded: LoadedPolicy = source.load()

    @property
    def current(self) -> Policy:
        return self._loaded.policy

    @property
    def raw(self) -> str:
        """Исходный текст активной политики, а не текущее содержимое файла."""
        return self._loaded.raw

    def reload(self) -> Policy:
        """Исключения как у `PolicySource.load`; при ошибке активная политика остаётся."""
        self._loaded = self._source.load()
        return self._loaded.policy
