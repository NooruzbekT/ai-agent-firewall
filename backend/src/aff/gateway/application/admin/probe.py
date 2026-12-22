from __future__ import annotations

from collections.abc import Awaitable

from aff.gateway.domain.errors import DomainError
from aff.shared.logging import get_logger

_log = get_logger(__name__)


async def probe[T](call: Awaitable[T], what: str, **context: object) -> tuple[T | None, str | None]:
    """Чтения дашборда и демо-сброс целевых систем: сбой даёт код ошибки (доменный код
    или `error:<Type>`), а не 5xx."""
    try:
        return await call, None
    except DomainError as exc:
        return None, str(exc.code)
    except Exception as exc:
        _log.warning("probe_failed", probe=what, error=type(exc).__name__, **context)
        return None, f"error:{type(exc).__name__}"
