from __future__ import annotations

import asyncio
import ipaddress
import json
import re
from collections.abc import Sequence
from datetime import datetime, timedelta
from urllib.parse import unquote

from aff.gateway.application.audit import GATEWAY_ACTOR, AuditWriter
from aff.gateway.application.notify import notify_safely
from aff.gateway.domain.connectors import SecurityEvent
from aff.gateway.domain.entities.audit_event import AuditEventType, AuditRecord
from aff.gateway.domain.errors import ConnectorUnavailableError, UpstreamError
from aff.gateway.domain.ports.connector import ConnectorRegistry, SecurityEventSource
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.repositories import AuditFilter
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.shared.jsontypes import JsonObject
from aff.shared.logging import get_logger

_log = get_logger(__name__)
CURSOR_KEY = "security_events:"
PENDING_KEY = "bypass_alert:pending"
SENT_KEY = "bypass_alert:sent_at"
# Под атакой событий тысячи: проход ограничен, остаток заберёт следующий.
MAX_PAGES = 10
PASS_TIMEOUT_SECONDS = 30.0
# method и path задаёт тот, кто стучится в систему, остальное — сама система; журнал
# только дописывается, поэтому предел на каждое поле.
MAX_PATH = 512
MAX_METHOD = 16
MAX_FIELD = 64
MASK = "***"
INVALID_CLIENT = "invalid"
# Закодированный разделитель цель может раскодировать сама: значение за ним — тоже query.
_ENCODED_DELIMITER = re.compile(r"%(?:3[fFbB]|23)")
_PATH_TAIL = re.compile(r"[;#]")
_QUERY_NAME = re.compile(r"[A-Za-z0-9_.\-\[\]]{1,32}")
RECENT = 10


class SyncSecurityEvents:
    """Переносит журналы отклонённых обращений целевых систем в аудит шлюза.

    Пачка и курсор пишутся одной транзакцией: падение между ними не даёт ни дублей, ни
    пропусков. Сводка в Telegram — не на каждое событие, а не чаще раза в `alert_every`.
    """

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        registry: ConnectorRegistry,
        audit: AuditWriter,
        notifier: ApprovalNotifier,
        clock: Clock,
        alert_every: timedelta | None,
        max_pages: int = MAX_PAGES,
        pass_timeout: float = PASS_TIMEOUT_SECONDS,
    ) -> None:
        self._uow = uow
        self._registry = registry
        self._audit = audit
        self._notifier = notifier
        self._clock = clock
        self._alert_every = alert_every
        self._max_pages = max_pages
        self._pass_timeout = pass_timeout

    async def __call__(self) -> None:
        # Параллельно: перегруженная флудом система не задерживает остальные и сводку.
        sources = [c for c in self._registry.all() if isinstance(c, SecurityEventSource)]
        await asyncio.gather(*(self._sync_safely(c.name, c) for c in sources))
        if self._alert_every is not None:
            await self._mention(self._alert_every)

    async def _sync_safely(self, name: str, source: SecurityEventSource) -> None:
        try:
            async with asyncio.timeout(self._pass_timeout):
                await self._sync(name, source)
        except TimeoutError:
            _log.warning("security_events_slow", connector=name, timeout=self._pass_timeout)
        except (ConnectorUnavailableError, UpstreamError) as exc:
            _log.warning("security_events_unavailable", connector=name, error=str(exc))
        except Exception:
            _log.exception("security_events_failed", connector=name)

    async def _sync(self, name: str, source: SecurityEventSource) -> None:
        key = CURSOR_KEY + name
        async with self._uow(read_only=True) as tx:
            cursor = await tx.kv.get(key)
        for _ in range(self._max_pages):
            events = await source.fetch_security_events(cursor)
            if not events or not await self._record(name, key, cursor, events):
                return
            cursor = events[-1].id

    async def _record(
        self, name: str, key: str, cursor: str | None, events: Sequence[SecurityEvent]
    ) -> bool:
        async with self._uow() as tx:
            # Перепроверка под блокировкой записи (BEGIN IMMEDIATE): пачку мог уже записать
            # параллельный проход.
            if await tx.kv.get(key) != cursor:
                _log.info("security_events_already_synced", connector=name)
                return False
            for event in events:
                await self._audit.write(
                    tx,
                    AuditEventType.BYPASS_ATTEMPT_BLOCKED,
                    actor=GATEWAY_ACTOR,
                    data=_data(name, event),
                )
            await tx.kv.set(key, events[-1].id)
            if self._alert_every is not None:
                await _add_pending(tx, name, len(events))
            await tx.commit()
        return True

    async def _mention(self, every: timedelta) -> None:
        now = self._clock.now()
        # Сначала без блокировки записи: почти всегда слать нечего.
        async with self._uow(read_only=True) as tx:
            if not await _due(tx, now, every):
                return
        async with self._uow() as tx:
            if not await _due(tx, now, every):
                return
            counts = _counts(await tx.kv.get(PENDING_KEY))
            await tx.kv.set(PENDING_KEY, "{}")
            await tx.kv.set(SENT_KEY, now.isoformat())
            await tx.commit()
        # Сброс до отправки: при сбое Telegram теряется сводка, но не события — они в журнале.
        await notify_safely(self._notifier.notify_bypass(counts), "bypass")


class RecentBypassAttempts:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, limit: int = RECENT) -> Sequence[AuditRecord]:
        """Последние записанные в журнал — первыми."""
        flt = AuditFilter(events=(AuditEventType.BYPASS_ATTEMPT_BLOCKED,))
        async with self._uow(read_only=True) as tx:
            page = await tx.audit.list(flt, limit=limit)
        return page.items


def _data(connector: str, event: SecurityEvent) -> JsonObject:
    return {
        "connector": connector,
        "event_id": event.id[:MAX_FIELD],
        "reason": event.reason[:MAX_FIELD],
        "method": event.method[:MAX_METHOD],
        "path": masked(event.path)[:MAX_PATH],
        "client": _client(event.client),
        "occurred_at": event.occurred_at.isoformat(),
    }


def masked(target: str) -> str:
    """Значения query, параметры пути (`;`) и фрагмент (`#`) скрыты: журнал не очистить, а в них
    бывают ключи и персональные данные. Часть без `=` тоже скрыта: токен передают и как имя."""
    target = _ENCODED_DELIMITER.sub(lambda m: unquote(m.group()), target)
    path, sep, query = target.partition("?")
    cut = _PATH_TAIL.search(path)
    if cut is not None:
        path = f"{path[: cut.start()]}{cut.group()}{MASK}"
    if not sep:
        return path
    parts = []
    for part in query.split("&"):
        name, eq, _ = part.partition("=")
        valid = eq and _QUERY_NAME.fullmatch(name) is not None
        parts.append(f"{name}={MASK}" if valid else MASK)
    return f"{path}?{'&'.join(parts)}"


def _client(raw: str | None) -> str | None:
    if raw is None:
        return None
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return INVALID_CLIENT


def _counts(raw: str | None) -> dict[str, int]:
    try:
        parsed = json.loads(raw or "{}")
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(k): v for k, v in parsed.items() if isinstance(v, int) and v > 0}


def _sent_at(raw: str | None) -> datetime | None:
    """Битое значение или время без пояса — как будто сводки не было."""
    try:
        sent = datetime.fromisoformat(raw) if raw else None
    except ValueError:
        return None
    return sent if sent is not None and sent.tzinfo is not None else None


async def _due(tx: UnitOfWork, now: datetime, every: timedelta) -> bool:
    if not _counts(await tx.kv.get(PENDING_KEY)):
        return False
    sent = _sent_at(await tx.kv.get(SENT_KEY))
    # Время отправки из будущего (часы перевели назад) не должно глушить сводки.
    return sent is None or not timedelta(0) <= now - sent < every


async def _add_pending(tx: UnitOfWork, connector: str, count: int) -> None:
    counts = _counts(await tx.kv.get(PENDING_KEY))
    counts[connector] = counts.get(connector, 0) + count
    await tx.kv.set(PENDING_KEY, json.dumps(counts, sort_keys=True))
