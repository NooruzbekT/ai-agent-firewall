from __future__ import annotations

import asyncio
from collections.abc import Awaitable

from aff.gateway.domain.errors import DomainError, ErrorCode
from aff.gateway.domain.ports.connector import ConnectorPort, ResourceReader
from aff.shared.jsontypes import JsonObject
from aff.shared.logging import get_logger

_log = get_logger(__name__)


# Оператор ждёт сводку, поэтому срок короче, чем у операций, но длиннее задержки `slow` у моков:
# медленная система работает.
READ_TIMEOUT = 2.5


async def probe[T](
    call: Awaitable[T], what: str, *, within: float | None = None, **context: object
) -> tuple[T | None, str | None]:
    """Сбой даёт код ошибки (доменный или `error:<Type>`), а не исключение."""
    try:
        async with asyncio.timeout(within):
            return await call, None
    except TimeoutError:
        return None, str(ErrorCode.CONNECTOR_UNAVAILABLE)
    except DomainError as exc:
        return None, str(exc.code)
    except Exception as exc:
        _log.warning("probe_failed", probe=what, error=type(exc).__name__, **context)
        return None, f"error:{type(exc).__name__}"


async def read_all(connector: ConnectorPort) -> list[tuple[str, JsonObject | None, str | None]]:
    """Имя, данные и код ошибки каждого ресурса."""
    if not isinstance(connector, ResourceReader):
        return []
    names = [r.name for r in connector.resources()]
    results = await asyncio.gather(
        *(
            probe(
                connector.read_resource(name),
                "resource",
                within=READ_TIMEOUT,
                connector=connector.name,
                resource=name,
            )
            for name in names
        )
    )
    return [(name, data, error) for name, (data, error) in zip(names, results, strict=True)]
