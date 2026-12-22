from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final, Protocol

import httpx2

from aff.gateway.domain.ports.connector import ConnectorPort
from aff.gateway.infrastructure.connectors.auth import build_auth
from aff.gateway.infrastructure.connectors.bank import BankConnector
from aff.gateway.infrastructure.connectors.generic_http import (
    DemoGenericHttpConnector,
    GenericHttpConnector,
)
from aff.gateway.infrastructure.connectors.http import DEFAULT_TIMEOUT_SECONDS, ConnectorHttpClient
from aff.gateway.infrastructure.connectors.manifest import ConnectorManifest, ManifestError


class ClosableConnector(ConnectorPort, Protocol):
    async def aclose(self) -> None: ...


def _bank(manifest: ConnectorManifest, client: ConnectorHttpClient) -> ClosableConnector:
    return BankConnector(manifest.specs, client, resources=manifest.resources)


CODE_CONNECTORS: Final[
    Mapping[str, Callable[[ConnectorManifest, ConnectorHttpClient], ClosableConnector]]
] = {"bank": _bank}


@dataclass(frozen=True, slots=True)
class ConnectorOptions:
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    signing_secret: str | None = None
    transports: Mapping[str, httpx2.AsyncBaseTransport] | None = None
    # Имена переменных самого шлюза (в верхнем регистре): манифест не должен их читать,
    # иначе секрет шлюза уйдёт на base_url цели.
    reserved_env: frozenset[str] = frozenset()


def build_connector(
    manifest: ConnectorManifest, env: Mapping[str, str], options: ConnectorOptions
) -> ClosableConnector:
    """Кодовый коннектор, если он зарегистрирован под этим именем, иначе `http:` из манифеста."""
    code = CODE_CONNECTORS.get(manifest.name)
    if code is not None and manifest.is_generic:
        raise ManifestError(f"{manifest.name}: code connector manifest must not declare http")
    if code is None and not manifest.is_generic:
        raise ManifestError(f"{manifest.name}: no code connector and no http mapping")
    names = (manifest.base_url_env, manifest.auth.secret_env)
    taken = sorted({n for n in names if n.upper() in options.reserved_env})
    if taken:
        raise ManifestError(f"{manifest.name}: gateway settings cannot be used: {taken}")
    base_url = env.get(manifest.base_url_env)
    secret = env.get(manifest.auth.secret_env)
    if not base_url or not secret:
        missing = [k for k in (manifest.base_url_env, manifest.auth.secret_env) if not env.get(k)]
        raise ManifestError(f"{manifest.name}: environment variables not set: {missing}")
    client = ConnectorHttpClient(
        base_url,
        build_auth(
            manifest.auth, secret, service=manifest.name, signing_secret=options.signing_secret
        ),
        timeout_seconds=options.timeout_seconds,
        transport=(options.transports or {}).get(manifest.name),
    )
    if code is not None:
        return code(manifest, client)
    if manifest.demo_controls:
        return DemoGenericHttpConnector(manifest, client)
    return GenericHttpConnector(manifest, client)
