from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import timedelta

import pytest

from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.security_events import (
    CURSOR_KEY,
    MAX_FIELD,
    MAX_PATH,
    PENDING_KEY,
    SENT_KEY,
    RecentBypassAttempts,
    SyncSecurityEvents,
    masked,
)
from aff.gateway.domain.connectors import SecurityEvent
from aff.gateway.infrastructure.connectors.registry import InMemoryConnectorRegistry
from tests.fakes.connectors import FakeConnector, FakeNotifier
from tests.fakes.system import DEFAULT_NOW, FixedClock, SeqIdGenerator
from tests.fakes.uow import InMemoryUnitOfWorkFactory

PAGE = 3


def event(number: int, path: str = "/accounts") -> SecurityEvent:
    return SecurityEvent(
        id=str(number),
        connector="mock",
        occurred_at=DEFAULT_NOW,
        reason="missing_api_key",
        method="GET",
        path=path,
        client="10.0.0.1",
    )


@dataclass
class Source(FakeConnector):
    """Журнал целевой системы: страницы по PAGE событий после курсора."""

    log: list[SecurityEvent] = field(default_factory=list)
    error: Exception | None = None
    before_page: Callable[[], None] | None = None
    hang: bool = False

    async def fetch_security_events(self, after_id: str | None) -> Sequence[SecurityEvent]:
        if self.error is not None:
            raise self.error
        if self.hang:
            await asyncio.Event().wait()
        if self.before_page is not None:
            self.before_page()
        start = int(after_id) if after_id else 0
        return [e for e in self.log if int(e.id) > start][:PAGE]


def source(
    name: str,
    count: int,
    *,
    error: Exception | None = None,
    before_page: Callable[[], None] | None = None,
    hang: bool = False,
) -> Source:
    log = [event(n) for n in range(1, count + 1)]
    return Source(name, (), log=log, error=error, before_page=before_page, hang=hang)


def sync_for(
    uow: InMemoryUnitOfWorkFactory,
    *sources: FakeConnector,
    notifier: FakeNotifier | None = None,
    max_pages: int = 10,
    pass_timeout: float = 30.0,
) -> SyncSecurityEvents:
    return SyncSecurityEvents(
        uow=uow,
        registry=InMemoryConnectorRegistry(sources),
        audit=AuditWriter(FixedClock(), SeqIdGenerator()),
        notifier=notifier or FakeNotifier(),
        clock=FixedClock(),
        alert_every=timedelta(minutes=5),
        max_pages=max_pages,
        pass_timeout=pass_timeout,
    )


def synced(uow: InMemoryUnitOfWorkFactory) -> list[tuple[str, str]]:
    return [
        (str(r.event.data["connector"]), str(r.event.data["event_id"])) for r in uow.store.audit
    ]


async def test_pass_is_bounded_and_next_one_continues() -> None:
    uow = InMemoryUnitOfWorkFactory()
    sync = sync_for(uow, source("bank", 8), max_pages=2)

    await sync()
    assert [n for _, n in synced(uow)] == ["1", "2", "3", "4", "5", "6"]
    assert uow.store.kv[CURSOR_KEY + "bank"] == "6"

    await sync()
    assert [n for _, n in synced(uow)] == [str(n) for n in range(1, 9)]


async def test_batch_taken_by_another_pass_is_not_written_twice() -> None:
    uow = InMemoryUnitOfWorkFactory()

    def other_pass_wins() -> None:
        uow.store.kv[CURSOR_KEY + "bank"] = "3"

    await sync_for(uow, source("bank", 3, before_page=other_pass_wins))()

    assert synced(uow) == []
    assert uow.store.kv[CURSOR_KEY + "bank"] == "3"


async def test_unexpected_error_does_not_stop_the_others() -> None:
    uow = InMemoryUnitOfWorkFactory()
    broken = source("bank", 1, error=RuntimeError("boom"))

    await sync_for(uow, broken, source("crm", 1), FakeConnector("plain", ()))()

    assert synced(uow) == [("crm", "1")]


async def test_untrusted_fields_are_clipped() -> None:
    uow = InMemoryUnitOfWorkFactory()
    noisy = replace(event(1), path="/" + "a" * 5000, reason="r" * 5000)

    await sync_for(uow, Source("bank", (), log=[noisy]))()

    data = uow.store.audit[0].event.data
    assert (len(str(data["path"])), len(str(data["reason"]))) == (MAX_PATH, MAX_FIELD)


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("/accounts", "/accounts"),
        ("/accounts?api_key=secret&page=2", "/accounts?api_key=***&page=***"),
        ("/accounts?flag&empty=", "/accounts?***&empty=***"),
        ("/accounts?eyJhbGciOi%3D%3D", "/accounts?***"),
        ("/accounts?ghp_" + "a1" * 20, "/accounts?***"),
        ("/accounts?a%5Fb=1", "/accounts?***"),
        ("/accounts?sk_live_" + "a1" * 16 + "=1", "/accounts?***"),
        ("/accounts;api_key=secret?page=2", "/accounts;***?page=***"),
        ("/accounts;jsessionid=abc", "/accounts;***"),
        ("/accounts%3Fapi_key=secret", "/accounts?api_key=***"),
        ("/accounts%3bjsessionid=abc", "/accounts;***"),
        ("/accounts%23token", "/accounts#***"),
        ("/accounts#token?x=1", "/accounts#***?x=***"),
    ],
    ids=[
        "no-query",
        "values",
        "bare-names",
        "token-as-name",
        "plain-token-as-name",
        "encoded-name",
        "token-as-long-name",
        "path-params",
        "path-params-only",
        "encoded-question",
        "encoded-semicolon",
        "encoded-hash",
        "fragment",
    ],
)
def test_query_values_are_masked(target: str, expected: str) -> None:
    assert masked(target) == expected


@pytest.mark.parametrize(
    ("client", "expected"),
    [("10.0.0.1", "10.0.0.1"), ("2001:DB8:0:0::0001", "2001:db8::1"), ("x" * 900, "invalid")],
    ids=["ipv4", "ipv6-normalized", "forged"],
)
async def test_client_must_be_an_address(client: str, expected: str) -> None:
    uow = InMemoryUnitOfWorkFactory()

    await sync_for(uow, Source("bank", (), log=[replace(event(1), client=client)]))()

    assert uow.store.audit[0].event.data["client"] == expected


async def test_hanging_target_does_not_hold_the_others() -> None:
    uow = InMemoryUnitOfWorkFactory()

    await sync_for(uow, source("bank", 1, hang=True), source("crm", 1), pass_timeout=0.05)()

    assert synced(uow) == [("crm", "1")]


@pytest.mark.parametrize(
    "sent_at", ["not-a-date", "2026-12-22T10:00:00", "2099-01-01T00:00:00+00:00"]
)
async def test_broken_or_future_send_time_does_not_mute_summaries(sent_at: str) -> None:
    uow = InMemoryUnitOfWorkFactory()
    uow.store.kv[SENT_KEY] = sent_at
    notifier = FakeNotifier()

    await sync_for(uow, source("bank", 1), notifier=notifier)()

    assert notifier.bypass == [{"bank": 1}]
    assert uow.store.kv[PENDING_KEY] == "{}"


async def test_nothing_pending_takes_no_write_lock() -> None:
    uow = InMemoryUnitOfWorkFactory()

    await sync_for(uow, source("bank", 0))()

    assert uow.write_opens == 0


async def test_notifier_failure_keeps_events_and_cursor() -> None:
    uow = InMemoryUnitOfWorkFactory()
    notifier = FakeNotifier(fail=True)

    await sync_for(uow, source("bank", 2), notifier=notifier)()

    assert len(synced(uow)) == 2
    assert uow.store.kv[CURSOR_KEY + "bank"] == "2"


async def test_recent_attempts_are_newest_first() -> None:
    uow = InMemoryUnitOfWorkFactory()
    await sync_for(uow, source("bank", 5))()

    recent = await RecentBypassAttempts(uow)(limit=2)

    assert [r.event.data["event_id"] for r in recent] == ["5", "4"]
