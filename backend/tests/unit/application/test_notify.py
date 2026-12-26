from __future__ import annotations

from aff.gateway.application.notify import alert_once
from tests.fakes.connectors import FakeNotifier
from tests.fakes.uow import InMemoryUnitOfWorkFactory


async def test_alert_is_sent_once_per_key() -> None:
    uow = InMemoryUnitOfWorkFactory()
    notifier = FakeNotifier()

    for _ in range(2):
        await alert_once(uow, notifier, "alert:x", "Откат не выполнен", {})

    assert notifier.alerts == ["Откат не выполнен"]


async def test_alert_the_channel_refused_is_repeated() -> None:
    uow = InMemoryUnitOfWorkFactory()
    notifier = FakeNotifier()
    refusing = FakeNotifier(fail=True)

    await alert_once(uow, refusing, "alert:x", "Откат не выполнен", {})
    await alert_once(uow, notifier, "alert:x", "Откат не выполнен", {})

    assert notifier.alerts == ["Откат не выполнен"]


async def test_locked_database_does_not_swallow_the_alert() -> None:
    uow = InMemoryUnitOfWorkFactory()
    uow.failing_commits = 1
    notifier = FakeNotifier()

    await alert_once(uow, notifier, "alert:x", "Откат не выполнен", {})

    assert notifier.alerts == ["Откат не выполнен"]
