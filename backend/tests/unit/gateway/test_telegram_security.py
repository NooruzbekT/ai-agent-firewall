from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import pytest

from aff.gateway.application.security_events import RecentBypassAttempts
from aff.gateway.domain.connectors import SecurityEvent
from aff.gateway.domain.entities.audit_event import AuditRecord
from aff.gateway.infrastructure.notifications.telegram.alerts import (
    alert_text,
    bypass_details,
    bypass_text,
)
from aff.gateway.infrastructure.notifications.telegram.text import MAX_TEXT
from tests.fakes.system import DEFAULT_NOW
from tests.fakes.uow import InMemoryUnitOfWorkFactory
from tests.support.telegram import cards, transfer, visible
from tests.unit.application.test_security_events import Source, event, sync_for

TIMES = cards().times


async def records(count: int, worst: SecurityEvent | None = None) -> Sequence[AuditRecord]:
    uow = InMemoryUnitOfWorkFactory()
    log = [replace(worst, id=str(n)) if worst else event(n) for n in range(1, count + 1)]
    await sync_for(uow, Source("bank", (), log=log))()
    return await RecentBypassAttempts(uow)()


def alert(details: dict[str, object], message: str = "Откат операции не удался") -> str:
    return visible(alert_text(message, details, DEFAULT_NOW, TIMES))


class TestAlert:
    @pytest.mark.parametrize(
        ("details", "icon", "expected"),
        [
            ({"error": "connector_unavailable"}, "🚨", ("не отвечает", "повторите откат")),
            ({"error": "state_changed"}, "🚨", ("данные изменил кто-то ещё", "вручную")),
            ({"reason": "rollback_interrupted"}, "🚨", ("остановился", "повторите откат")),
            ({"reason": "late_success"}, "🚨", ("исполнить дважды", "лишнюю откатите")),
            ({"reason": "policy_blocked"}, "⚠️", ("правила теперь запрещают", "запустите сверку")),
            ({"reason": "reconcile_window_closed"}, "⚠️", ("не подтвердила", "запустите сверку")),
            (
                {"reason": "params_mismatch"},
                "🚨",
                ("не те, что были разрешены", "остановите агента"),
            ),
            ({"reason": "audit_check_failed:DatabaseError"}, "🚨", ("DatabaseError", "лог шлюза")),
            ({"reason": "audit_chain"}, "🚨", ("нельзя верить", "остановите агента")),
            ({"reason": "audit_anchor"}, "🚨", ("нельзя верить", "остановите агента")),
            ({"reason": "audit_state"}, "🚨", ("нельзя верить", "остановите агента")),
        ],
    )
    def test_says_what_happened_what_it_threatens_and_what_to_do(
        self, details: dict[str, object], icon: str, expected: tuple[str, ...]
    ) -> None:
        text = alert({**details, "operation_id": "op_1"})

        assert text.startswith(f"{icon} Откат операции не удался")
        assert text.index("Чем грозит:") < text.index("Что сделать:")
        for part in (*expected, "Операция: op_1", "Случилось: 20.12.2026 16:00 (UTC+6)"):
            assert part in text
        assert not any(str(code) in text for code in details.values())

    def test_names_the_operation_it_is_about(self) -> None:
        intent = transfer()
        details: dict[str, object] = {"reason": "late_success", "action": "bank.transfer"}
        subject = cards().subject(intent)
        rows = visible(alert_text("Тревога", details, DEFAULT_NOW, TIMES, subject)).split("\n")

        assert rows[1] == (
            f"Перевод 2 000: Operations (ACC-1001) → Payroll (ACC-1002) · код {intent.binding_code}"
        )
        assert "Действие: bank.transfer" not in rows
        assert "Действие: bank.transfer" in alert(details)

    def test_code_from_the_system_is_explained(self) -> None:
        assert "Причина: система вернула ошибку (chaos_error)" in alert({"error": "chaos_error"})

    def test_unknown_code_gets_no_invented_advice(self) -> None:
        text = alert({"reason": "something_new"}, "Новая тревога")

        assert "Причина: something_new" in text
        assert "Что сделать" not in text

    def test_values_are_escaped_and_bounded(self) -> None:
        noisy = "<b>&\n✅" * 3000
        text = alert_text(noisy, {f"{noisy}{n}": noisy for n in range(50)}, DEFAULT_NOW, TIMES)

        assert len(visible(text)) <= MAX_TEXT
        assert "&lt;b&gt;&amp;" in text
        assert "✅" not in text


class TestBypass:
    def test_summary_counts_every_system(self) -> None:
        text = bypass_text({"bank": 3, "<b>erp": 2})

        assert "Обход шлюза отклонён: 5 попыток" in visible(text)
        assert "&lt;b&gt;erp — 2, Банк — 3" in text

    def test_summary_fits_with_many_systems(self) -> None:
        text = bypass_text({f"{n:03d}{'&' * 300}": n for n in range(300)})

        assert len(visible(text)) <= MAX_TEXT
        assert "ещё систем: 280" in text

    async def test_details_escape_and_fit_the_limit(self) -> None:
        noisy = replace(
            event(1),
            path="/<script>" + "a" * 5000,
            method="X" * 300,
            reason="r" * 300,
            client="<img>" * 100,
        )
        text = bypass_details(await records(10, noisy), TIMES)

        assert "<script>" not in text
        assert "&lt;script&gt;" in text
        assert len(visible(text)) <= MAX_TEXT

    async def test_details_show_what_happened(self) -> None:
        text = visible(bypass_details(await records(1), TIMES))

        assert "Банк · " in text
        assert "запрос без ключа" in text
        assert "GET /accounts" in text

    def test_no_attempts(self) -> None:
        assert bypass_details([], TIMES) == "Попыток обхода в журнале нет."
