from __future__ import annotations

from collections.abc import Mapping, Sequence

from aff.gateway.domain.errors import ConnectorUnavailableError, UpstreamError
from aff.gateway.domain.ports.connector import ResourceInfo
from aff.gateway.infrastructure.connectors.http import (
    ConnectorHttpClient,
    UpstreamIndeterminateError,
    UpstreamUnavailableError,
)
from aff.gateway.infrastructure.connectors.manifest import ResourceModel
from aff.shared.jsontypes import JsonObject


class ResourceClient:
    """Только GET-чтение коллекций, объявленных в манифесте под `resources:`."""

    def __init__(
        self,
        connector: str,
        resources: Mapping[str, ResourceModel],
        client: ConnectorHttpClient,
    ) -> None:
        self._connector = connector
        self._resources = dict(resources)
        self._client = client

    def infos(self) -> Sequence[ResourceInfo]:
        return tuple(
            ResourceInfo(n, r.description, frozenset(r.agent_fields), frozenset(r.untrusted_fields))
            for n, r in self._resources.items()
        )

    async def read(self, name: str) -> JsonObject:
        resource = self._resources.get(name)
        if resource is None:
            raise ValueError(f"{self._connector}: unknown resource {name!r}")
        path = resource.path
        try:
            response = await self._client.request("GET", path)
        except UpstreamUnavailableError as exc:
            raise ConnectorUnavailableError(f"{self._connector}: {exc}") from exc
        except UpstreamIndeterminateError as exc:
            raise UpstreamError(f"{self._connector}: {exc}") from exc
        if not response.ok:
            raise UpstreamError(f"{self._connector} GET {path}: {response.error_code}")
        return response.body
