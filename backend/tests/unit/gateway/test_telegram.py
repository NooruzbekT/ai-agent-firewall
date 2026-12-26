from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from aff.gateway.application.taint import UNKNOWN_SOURCE
from aff.gateway.domain.connectors import ActionSpec, FieldSpec, FieldType, SimulationResult
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.services.risk_scorer import RiskContext, score
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.enums import (
    ClosedReason,
    IntentStatus,
    OperationStatus,
    Reversibility,
    Simulation,
)
from aff.gateway.domain.value_objects.preview import DiffItem, Preview
from aff.gateway.domain.value_objects.risk import RiskLevel
from aff.gateway.infrastructure.notifications.telegram.buttons import (
    CONFIRM,
    MAX_LABEL,
    card_keyboard,
    confirm_keyboard,
    parse_press,
)
from aff.gateway.infrastructure.notifications.telegram.cards import needs_confirmation
from aff.gateway.infrastructure.notifications.telegram.menu import MAX_LISTED, pending_list
from aff.gateway.infrastructure.notifications.telegram.text import (
    MAX_TEXT,
    bold,
    clean,
    duration,
    number,
    shorten,
)
from aff.gateway.infrastructure.notifications.telegram.wording import (
    CLOSED,
    ERRORS,
    STATUS,
    error_text,
    failure_text,
    risk_factor,
    value_text,
)
from aff.mocks.common.security_events import SecurityReason
from tests.fakes.system import DEFAULT_NOW
from tests.support.telegram import (
    ADMIN,
    SPECS,
    cards,
    decision,
    deletion,
    export,
    other_action,
    risk,
    tainted,
    transfer,
    visible,
)

CARDS = cards()


def pending(intent: Intent, **options: Any) -> str:
    return CARDS.pending(intent, DEFAULT_NOW, **options)


def closed(intent: Intent, operation: Operation | None = None) -> str:
    return CARDS.closed(intent, operation, ADMIN)


def assert_well_formed(text: str) -> None:
    assert len(visible(text)) <= MAX_TEXT
    for tag in ("b", "code", "blockquote", "tg-time"):
        assert len(re.findall(rf"<{tag}[ >]", text)) == text.count(f"</{tag}>")
    assert re.search(r"&(?!(amp|lt|gt|quot|#x27);)", text) is None


class TestPending:
    def test_first_line_says_what_happens(self) -> None:
        text = visible(pending(transfer()))

        assert text.startswith("🟡 Перевод 2 000: Operations (ACC-1001) → Payroll (ACC-1002)\n")
        assert visible(pending(deletion())).startswith(
            "🟡 Удаление клиента: Timur Bekov (CUS-1002)"
        )
        assert visible(pending(export())).startswith(
            "🟠 Выгрузка 8 клиентов → s3://internal-reports"
        )

    def test_what_the_human_needs_is_in_the_open_part(self) -> None:
        intent = transfer()
        shown = visible(pending(intent).split("<blockquote expandable>")[0])

        assert f"Код {intent.binding_code} · до 16:10 (UTC+6) · ещё 10 мин" in shown
        assert "ACC-1001, баланс: 50 000 → 48 000 (−2 000)" in shown
        assert "ACC-1002, баланс: 20 000 → 22 000 (+2 000)" in shown
        assert "Почему спрашиваем: Перевод больше 1 000 требует подтверждения" in shown
        assert "Риск: средний, 32 из 100: сумма больше 1 000" in shown
        assert "Откат: возможен после исполнения" in shown
        assert "Агент объясняет, не проверено: Оплата счёта поставщика" in shown

    def test_time_is_shown_in_the_zone_of_the_phone(self) -> None:
        expires = int((DEFAULT_NOW + timedelta(minutes=10)).timestamp())

        assert f'<tg-time unix="{expires}" format="t">16:10 (UTC+6)</tg-time>' in pending(
            transfer()
        )

    def test_raw_values_stay_available_for_checking(self) -> None:
        details = pending(transfer()).split("<blockquote expandable>")[1]

        for part in ("bank.transfer", "amount = 2000.00", "demo-agent", "int_000001"):
            assert part in details
        assert "transfer-large-needs-human" in details

    def test_warning_about_untrusted_data_comes_right_after_the_title(self) -> None:
        intent = transfer(decision=tainted())
        second = pending(intent).split("\n")[1]

        assert "Возможна подмена задания" in second
        assert "заметки о клиентах в CRM" in second
        assert pending(intent).startswith("⚠️")
        assert "подмена" not in pending(transfer())

    def test_risk_under_the_mark_names_what_it_did_not_count(self) -> None:
        assert "Риск:" in pending(transfer())
        assert "Риск суммы и получателя:" in pending(transfer(decision=tainted()))
        for intent in (deletion(), export()):
            marked = replace(intent, decision=tainted())
            assert "Риск без учёта чужого текста:" in pending(marked)

    def test_irreversible_action_says_so_once(self) -> None:
        text = visible(pending(export()))

        assert "❗ Отменить будет нельзя" in text
        assert text.count("нельзя") == 1
        assert "Откат:" not in text

    def test_operation_that_would_fail_shows_the_reason_instead_of_changes(self) -> None:
        failing = Preview(
            Simulation.NATIVE,
            Reversibility.COMPENSATABLE,
            would_succeed=False,
            error="insufficient_funds",
            diff=(DiffItem("ACC-1001", {"balance": "1.00"}, None),),
        )
        text = visible(pending(transfer(preview=failing)))

        assert "Сейчас операция не пройдёт: на счёте не хватает денег" in text
        assert "Что изменится" not in text

    def test_card_says_that_data_changed_while_it_waited(self) -> None:
        later = DEFAULT_NOW + timedelta(seconds=5)

        assert "Данные изменились, пока заявка ждала" in pending(transfer(updated_at=later))
        assert "Данные изменились" not in pending(transfer())

    def test_numbers_in_the_reason_do_not_break_across_lines(self) -> None:
        reasons = ("Переводы за час: уже 3 000 при лимите 4 000", "Rule x requires it")
        text = pending(transfer(decision=decision(reasons=reasons)))

        assert "уже 3\u00a0000 при лимите 4\u00a0000" in text
        assert "Rule x" not in text

    @pytest.mark.parametrize(
        ("path", "before", "after", "will", "actual", "done"),
        [
            (
                "CUS-1.deleted_at",
                None,
                "<execution time>",
                "CUS-1: запись будет удалена",
                "2026-12-19T10:00:00+00:00",
                "CUS-1: запись удалена (19.12.2026 16:00 (UTC+6))",
            ),
            (
                "CUS-1.deleted_at",
                "2026-12-19T10:00:00+00:00",
                None,
                "CUS-1: запись будет восстановлена (19.12.2026 16:00 (UTC+6))",
                None,
                "CUS-1: запись восстановлена (19.12.2026 16:00 (UTC+6))",
            ),
            (
                "ITM-1.sealed_at",
                None,
                "2026-12-21T10:00:00Z",
                "ITM-1: появится отметка «sealed_at» (21.12.2026 16:00 (UTC+6))",
                "2026-12-21T10:00:05Z",
                "ITM-1: появилась отметка «sealed_at»",
            ),
            (
                "sealed_at",
                "2026-12-21T10:00:00Z",
                None,
                "Снимется отметка «sealed_at»",
                None,
                "Снята отметка «sealed_at»",
            ),
            (
                "ITM-1.sealed_at",
                None,
                "2026-12-21T10:00:00",
                "ITM-1, sealed_at: нет → 2026-12-21T10:00:00",
                "2026-12-21T10:00:05",
                "ITM-1, sealed_at: 2026-12-21T10:00:05",
            ),
        ],
    )
    def test_time_marks_are_events_not_values(
        self,
        path: str,
        before: str | None,
        after: str | None,
        will: str,
        actual: str | None,
        done: str,
    ) -> None:
        preview = replace(deletion().preview, diff=(DiffItem(path, before, after),))
        intent = replace(deletion(), preview=preview)

        assert f"Что изменится\n{will}" in visible(pending(intent))
        executed = replace(intent, status=IntentStatus.EXECUTED)
        owner, _, field = path.rpartition(".")
        result = {"item": {"id": owner, field: actual}} if owner else {field: actual}
        assert f"После операции\n{done}" in visible(closed(executed, _done(result)))

    def test_counter_that_repeats_the_balance_moves_to_the_details(self) -> None:
        spent = DiffItem("ACC-1001.spent_today", "0.00", "2000.00")
        other = DiffItem("ACC-1001.fee", "0.00", "5.00")
        preview = transfer().preview
        intent = transfer(preview=replace(preview, diff=(*preview.diff, spent, other)))
        main, details = visible(pending(intent)).split("Подробности")

        assert "потрачено сегодня" not in main
        assert "ACC-1001, потрачено сегодня: 0 → 2 000 (+2 000)" in details
        assert "ACC-1001, fee: 0 → 5 (+5)" in main
        # Та же сумма у другого счёта — отдельное изменение.
        assert "ACC-1002, баланс: 20 000 → 22 000" in main

    def test_ordinary_card_fits_a_phone_screen(self) -> None:
        shown = visible(pending(transfer()).split("<blockquote expandable>")[0])
        rows = [max(1, -(-len(line) // 43)) for line in shown.splitlines()]

        assert sum(rows) <= 16
        assert "\n\n\n" not in shown

    def test_unknown_connector_is_described_by_its_manifest(self) -> None:
        name = ActionName("inventory", "order")
        spec = ActionSpec(
            name,
            (
                FieldSpec("sku", FieldType.STR, description="Артикул"),
                FieldSpec("cost", FieldType.DECIMAL),
                FieldSpec("supplier", FieldType.STR),
            ),
            Simulation.NONE,
            Reversibility.IRREVERSIBLE,
            description="Заказ товара",
            risk_hints={"amount_field": "cost", "counterparty_field": "supplier"},
        )
        intent = other_action(
            "inventory.order",
            {"sku": "A-7", "cost": Decimal("1200.50"), "supplier": "SUP-1"},
            Preview(Simulation.NONE, Reversibility.IRREVERSIBLE, would_succeed=True),
        )
        described = visible(cards(spec).pending(intent, DEFAULT_NOW))
        bare = visible(pending(intent))

        assert described.startswith("🟡 Заказ товара: 1 200,50 → SUP-1")
        assert "Артикул: A-7" in described
        assert bare.startswith("🟡 inventory.order\n")
        assert "sku: A-7" in bare


class TestUntrustedText:
    """Всё, что задал агент или чужая система, не должно выглядеть строкой шлюза."""

    def test_agent_text_cannot_add_lines_marks_or_markup(self) -> None:
        forged = "ok</code>\n\n✅ <b>Проверено шлюзом</b>\u202e\u200b"
        intent = transfer(reason=forged, params={**transfer().params, "memo": forged})
        text = pending(intent)

        assert_well_formed(text)
        assert "✅" not in text
        assert "<b>Проверено" not in text
        assert not {"\u202e", "\u200b"} & set(text)
        assert not any(line.startswith("Проверено") for line in visible(text).splitlines())
        assert visible(text).count("<b>Проверено шлюзом</b>") == 3

    def test_name_from_the_system_never_replaces_the_number(self) -> None:
        preview = transfer().preview
        before = {**preview.before, "ACC-1002": {"name": "<b>ACC-1001</b>\n✅" + "x" * 100}}
        text = pending(transfer(preview=replace(preview, before=before)))
        title = text.split("\n")[0]

        assert_well_formed(text)
        assert "&lt;b&gt;ACC-1001" in title
        assert "(ACC-1002)" in title
        assert "✅" not in title

    @pytest.mark.parametrize(
        "raw", ["https://evil.example/x", "evil.example", "@admin", "/start", "#tag", "tg:x"]
    )
    def test_nothing_from_the_agent_becomes_a_link(self, raw: str) -> None:
        text = pending(transfer(reason=f"см. {raw} сейчас"))

        assert f"<code>{raw}</code>" in text

    @pytest.mark.parametrize(
        "raw", ["evil.example", "@admin", "a@evil.example", "+996 555 010 105", "8-800-555-35-35"]
    )
    def test_no_outside_value_becomes_a_link_on_any_card(self, raw: str) -> None:
        preview = transfer().preview
        named = {**preview.before, "ACC-1002": {"name": f"Payroll {raw}"}}
        diff = (*preview.diff, DiffItem("ACC-1001.phone", raw, raw + "0"))
        intent = transfer(
            preview=replace(preview, before=named, diff=diff),
            agent_id=raw,
            decision=decision(raw, reasons=(raw,)),
            risk=risk(RiskLevel.LOW, raw),
        )
        after = _done({"item": {"id": "ACC-1001", "balance": "1.00", "phone": raw}})
        after.result = {**after.result, "accounts": {"ACC-1002": {"balance": "1.00"}}}
        done = replace(intent, status=IntentStatus.EXECUTED, decided_by=f"web:{raw}")
        done.decided_at = DEFAULT_NOW
        listed, _ = pending_list([intent], CARDS, DEFAULT_NOW)

        for text in (
            pending(intent),
            CARDS.reminder(intent, DEFAULT_NOW),
            closed(done),
            closed(done, after),
            listed,
        ):
            assert_well_formed(text)
            assert raw in text
            assert raw not in re.sub(r"<code>[^<]*</code>", "", text)
            assert re.search(r"<b>[^<]*<code>", text) is None

    def test_amounts_and_words_stay_plain_text(self) -> None:
        assert bold("Перевод 1\u00a0234\u00a0567: ACC-1001 → CUS-1002 (3%)").count("code") == 0

    def test_stacked_accents_are_dropped(self) -> None:
        assert len(clean("a" + "\u0301" * 30)) == 3
        assert clean("Счёт й") == "Счёт й"

    def test_cut_value_says_how_much_is_hidden(self) -> None:
        memo = "начало " + "я" * 3000 + " ACC-EVIL"
        text = visible(pending(transfer(params={**transfer().params, "memo": memo})))
        open_part = text.split("Подробности")[0]

        assert re.search(r"Назначение: начало .*\[…скрыто \d+ зн\.…\] .*ACC-EVIL", open_part)
        hidden = int(re.search(r"скрыто (\d+) зн", open_part)[1])  # type: ignore[index]
        kept = re.search(r"Назначение: (.*) \[…скрыто \d+ зн\.…\] (.*)", open_part)
        assert kept is not None
        assert hidden + len(kept[1]) + len(kept[2]) == len(memo)

    def test_long_number_moves_from_the_title_to_the_parameters(self) -> None:
        account = "ACC-" + "9" * 60 + "-EVIL"
        text = visible(pending(transfer(params={**transfer().params, "to_account": account})))

        assert f"На счёт: {account}" in text

    def test_hidden_parameters_are_counted(self) -> None:
        params = {f"k{n:02d}": "v" for n in range(30)}
        text = visible(pending(other_action("x.y", params, transfer().preview)))

        assert "k09: v" in text
        assert "Не показано параметров: 20" in text

    def test_worst_case_fits_and_stays_well_formed(self) -> None:
        noisy = '&"<@' * 2000
        for name in ("bank.transfer", "crm.delete_customer", "crm.export_customers", "c.a"):
            connector, _, action = name.partition(".")
            fields = (
                "from_account",
                "to_account",
                "customer_id",
                "destination",
                *(f"{n}" * 40 for n in range(12)),
            )
            intent = transfer(
                action=ActionName(connector, action * (60 if connector == "c" else 1)),
                agent_id=noisy,
                params={"amount": Decimal("1.00"), **dict.fromkeys(fields, noisy)},
                reason=noisy,
                cancel_reason=noisy,
                risk=risk(RiskLevel.CRITICAL, *[noisy] * 10),
                decision=decision(noisy, f"taint:{noisy},{noisy}", reasons=(noisy, noisy + "2")),
                preview=Preview(
                    Simulation.NATIVE,
                    Reversibility.IRREVERSIBLE,
                    would_succeed=True,
                    before={noisy: {"name": noisy}},
                    diff=tuple(DiffItem(f"{noisy}.{noisy}", noisy, noisy) for _ in range(30)),
                ),
                decided_by=f"telegram:{noisy}",
                decided_at=DEFAULT_NOW,
            )
            assert_well_formed(pending(replace(intent, updated_at=DEFAULT_NOW + timedelta(1))))
            for status in IntentStatus:
                assert_well_formed(closed(replace(intent, status=status), _failed(noisy)))
            keyboard = card_keyboard(intent, CARDS.headline(intent), None)
            assert all(len(b.text) <= MAX_LABEL for row in keyboard.inline_keyboard for b in row)


def _failed(error: str, status: OperationStatus = OperationStatus.FAILED) -> Operation:
    operation = Operation.start(
        id="op_1",
        intent_id="int_000001",
        action=ActionName("bank", "transfer"),
        params={},
        now=DEFAULT_NOW,
    )
    return replace(
        operation, status=status, result={"error": error}, compensation_result={"error": error}
    )


def _done(result: dict[str, Any]) -> Operation:
    return replace(_failed("", OperationStatus.EXECUTED), result=result)


class TestClosed:
    @pytest.mark.parametrize(
        ("status", "by", "expected"),
        [
            (IntentStatus.APPROVED, f"telegram:{ADMIN}", ("Одобрено", "одобрили вы в 16:00")),
            (IntentStatus.REJECTED, "telegram:7", ("Отклонено", "отклонил администратор 7")),
            (IntentStatus.EXECUTED, "web:admin", ("Исполнено", "одобрил оператор в дашборде")),
            (IntentStatus.APPROVED, "web:operator", ("Одобрено", "одобрил оператор в дашборде")),
            (IntentStatus.REJECTED, "web:aigul", ("Отклонено", "отклонил aigul в дашборде в 16")),
            (IntentStatus.EXPIRED, None, ("Истекло без решения", "закрыта в 16:00")),
            (IntentStatus.EXPIRED, "web:admin", ("Не исполнено", "агент не успел")),
            (IntentStatus.INVALIDATED, None, ("Закрыто шлюзом", "Правила теперь запрещают")),
            (IntentStatus.INVALIDATED, "web:admin", ("Закрыто после одобрения", "оператор")),
            (IntentStatus.CANCELLED, None, ("Агент отозвал заявку", "закрыта в")),
            (IntentStatus.CANCELLED, "web:admin", ("Агент отозвал", "Отозвана после одобрения")),
            (IntentStatus.UNKNOWN, "web:admin", ("Исход неизвестен", "перепроверяет")),
        ],
    )
    def test_result_says_what_who_and_when(
        self, status: IntentStatus, by: str | None, expected: tuple[str, ...]
    ) -> None:
        text = visible(closed(transfer(status=status, decided_by=by, decided_at=DEFAULT_NOW)))

        for part in expected:
            assert part in text
        assert "Перевод 2 000: Operations (ACC-1001) → Payroll (ACC-1002)" in text
        assert "Почему спрашиваем" not in text

    def test_execution_result_replaces_the_decision(self) -> None:
        done = transfer(
            status=IntentStatus.EXECUTED, decided_by="web:admin", decided_at=DEFAULT_NOW
        )
        failed = replace(done, status=IntentStatus.FAILED)
        broken = _failed("state_changed", OperationStatus.ROLLBACK_FAILED)

        assert "❗ Не исполнено" in visible(closed(failed, _failed("insufficient_funds")))
        assert "Причина: на счёте не хватает денег" in closed(failed, _failed("insufficient_funds"))
        assert "Откат не удался" in closed(done, broken)
        assert "Откатываем" in closed(done, _failed("", OperationStatus.ROLLING_BACK))

    def test_executed_card_shows_the_answer_of_the_system_not_the_forecast(self) -> None:
        done = transfer(status=IntentStatus.EXECUTED)
        accounts = {"ACC-1001": {"balance": "8500.00"}, "ACC-1002": {"balance": "25200.00"}}
        text = visible(closed(done, _done({"transfer": {"id": "T"}, "accounts": accounts})))

        assert "После операции\nACC-1001, баланс: 8 500\nACC-1002, баланс: 25 200" in text
        assert "48 000" not in text
        assert "Ожидалось" not in text

    @pytest.mark.parametrize(
        "result", [{}, {"accounts": {"ACC-1001": {"balance": "8500.00"}}}, {"accounts": "ok"}]
    )
    def test_forecast_is_called_a_forecast(self, result: dict[str, Any]) -> None:
        text = visible(closed(transfer(status=IntentStatus.EXECUTED), _done(result)))

        assert "Ожидалось при одобрении\nACC-1001, баланс: 50 000 → 48 000 (−2 000)" in text
        assert "После операции" not in text
        # В заголовке выгрузки стоит число из предпросмотра.
        exported = closed(replace(export(), status=IntentStatus.EXECUTED), _done(result))
        assert "Ожидалось при одобрении\nЗаписей: 8" in visible(exported)

    def test_counter_stays_in_the_details_after_the_operation(self) -> None:
        preview = transfer().preview
        spent = DiffItem("ACC-1001.spent_today", "0.00", "2000.00")
        done = transfer(
            status=IntentStatus.EXECUTED, preview=replace(preview, diff=(*preview.diff, spent))
        )
        accounts = {
            "ACC-1001": {"balance": "8500.00", "spent_today": "5200.00"},
            "ACC-1002": {"balance": "25200.00"},
        }
        main, details = visible(closed(done, _done({"accounts": accounts}))).split("Подробности")

        assert "потрачено сегодня" not in main
        assert "ACC-1001, потрачено сегодня: 5 200" in details

    @pytest.mark.parametrize(
        ("reason", "expected"),
        [
            (ClosedReason.REVOKED_BY_ADMIN, "Оператор отозвал разрешение"),
            (ClosedReason.PARAMS_MISMATCH, "Параметры не совпали с одобренными"),
            (ClosedReason.POLICY_CHANGED, "Правила изменились после одобрения"),
            (None, "Разрешение больше не действует"),
        ],
    )
    def test_closing_after_approval_names_one_reason(
        self, reason: ClosedReason | None, expected: str
    ) -> None:
        intent = transfer(
            status=IntentStatus.INVALIDATED,
            decided_by="web:admin",
            decided_at=DEFAULT_NOW,
            closed_reason=reason,
        )
        text = visible(closed(intent))

        assert f"\n{expected}\n" in text
        assert " либо " not in text

    @pytest.mark.parametrize("mark", ["closed_at", "stopped_at", "blocked_at"])
    def test_stopped_reconciliation_is_not_called_running(self, mark: str) -> None:
        unknown = transfer(status=IntentStatus.UNKNOWN)
        operation = _failed("", OperationStatus.UNKNOWN)
        assert "шлюз перепроверяет" in closed(unknown, operation)

        setattr(operation.reconcile, mark, DEFAULT_NOW)
        text = closed(unknown, operation)
        assert "Сверка остановлена, проверьте в дашборде" in text
        assert "перепроверяет" not in text

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            ("chaos_error", "система вернула ошибку (chaos_error)"),
            ("compensate_error:KeyError", "внутренняя ошибка шлюза (compensate_error:KeyError)"),
        ],
    )
    def test_unknown_code_is_explained(self, error: str, expected: str) -> None:
        failed = transfer(status=IntentStatus.FAILED)
        assert f"Причина: {expected}" in visible(closed(failed, _failed(error)))

    def test_withdrawal_quotes_the_agent(self) -> None:
        text = closed(transfer(status=IntentStatus.CANCELLED, cancel_reason="<b>не нужен</b>"))

        assert "Агент объясняет отзыв, не проверено:" in text
        assert "<b>не нужен</b>" in visible(text)
        assert "<b>не нужен" not in text

    def test_every_status_has_its_own_result(self) -> None:
        shown = {
            closed(transfer(status=status)).split("\n")[0]
            for status in IntentStatus
            if status not in (IntentStatus.PENDING_APPROVAL, IntentStatus.DENIED)
        }
        assert len(shown) == len(IntentStatus) - 2
        assert not any(str(status) in line for status in IntentStatus for line in shown)


class TestButtons:
    @pytest.mark.parametrize(
        ("intent", "label"),
        [
            (transfer(), "Одобрить перевод 2\u00a0000"),
            (deletion(), "Одобрить удаление CUS-1002"),
            (export(), "Одобрить выгрузку 8 клиентов …"),
            (other_action("erp.pay", {}, transfer().preview), "Одобрить erp.pay"),
        ],
    )
    def test_label_names_the_action(self, intent: Intent, label: str) -> None:
        (approve,), (reject,) = card_keyboard(intent, CARDS.headline(intent), None).inline_keyboard

        assert approve.text == label
        assert approve.callback_data == f"approve:{intent.id}:{intent.preview.version}"
        assert (reject.text, reject.callback_data) == ("Отклонить", f"reject:{intent.id}")

    @pytest.mark.parametrize(
        ("intent", "expected"),
        [
            (transfer(), False),
            (transfer(risk=risk(RiskLevel.HIGH)), True),
            (transfer(risk=risk(RiskLevel.CRITICAL)), True),
            (transfer(decision=tainted()), True),
            (export(), True),
        ],
    )
    def test_second_press_only_where_a_mistake_is_costly(
        self, intent: Intent, expected: bool
    ) -> None:
        approve = card_keyboard(intent, CARDS.headline(intent), None).inline_keyboard[0][0]

        assert needs_confirmation(intent) is expected
        assert (approve.style == "success") is not expected

    @pytest.mark.parametrize("changes", [{}, {"decision": tainted()}])
    def test_doomed_operation_is_offered_a_check_not_an_approval(
        self, changes: dict[str, Any]
    ) -> None:
        failing = replace(transfer().preview, would_succeed=False, error="insufficient_funds")
        intent = transfer(preview=failing, **changes)
        approve = card_keyboard(intent, CARDS.headline(intent), None).inline_keyboard[0][0]

        assert approve.text == "Проверить ещё раз"
        assert approve.callback_data == f"approve:{intent.id}:{failing.version}"
        assert approve.style is None
        assert not needs_confirmation(intent)

    def test_confirmation_repeats_the_consequence(self) -> None:
        intent = transfer(decision=tainted())
        rows = confirm_keyboard(intent, CARDS.headline(intent), None, DEFAULT_NOW).inline_keyboard

        assert [row[0].text for row in rows] == [
            "Да, перевести 2\u00a0000 на ACC-1002",
            "← Назад",
            "Отклонить",
        ]
        press = parse_press(rows[0][0].callback_data)
        assert press is not None
        assert (press.kind, press.version) == (CONFIRM, intent.preview.version)
        assert press.too_fast(DEFAULT_NOW + timedelta(milliseconds=900))
        assert not press.too_fast(DEFAULT_NOW + timedelta(seconds=1))

    def test_dashboard_link_appears_only_with_a_public_address(self) -> None:
        intent = transfer()
        title = CARDS.headline(intent)

        linked = card_keyboard(intent, title, "https://firewall.example.com").inline_keyboard[1][1]
        assert linked.url == "https://firewall.example.com/intents/int_000001"
        assert len(card_keyboard(intent, title, None).inline_keyboard[1]) == 1

    @pytest.mark.parametrize(
        "data",
        [
            None,
            "",
            "approve:int_1",
            "approve:int_1:zz",
            "ok:int_1:0123456789abcdef",
            "approve:int_1:0123456789abcdef:1",
            "delete:int_1",
            "reject:int 1",
            "reject:" + "x" * 57,
        ],
    )
    def test_garbage_is_not_a_press(self, data: str | None) -> None:
        assert parse_press(data) is None


class TestPendingList:
    def test_each_request_has_a_button_with_its_code(self) -> None:
        first, second = transfer(), transfer("int_000002", decision=tainted())
        text, markup = pending_list([first, second], CARDS, DEFAULT_NOW)

        assert "2 заявки ждут решения" in visible(text)
        assert f"⚠️ {second.binding_code} · ещё 10 мин\nПеревод 2 000" in visible(text)
        assert markup is not None
        assert [(b.text, b.callback_data) for b in markup.inline_keyboard[0]] == [
            (first.binding_code, "card:int_000001"),
            (second.binding_code, "card:int_000002"),
        ]

    def test_long_list_names_the_total(self) -> None:
        many = [transfer(f"int_{n:06d}") for n in range(MAX_LISTED + 13)]
        seen: list[str] = []
        for page, (shown, nav) in enumerate(
            [
                ("1–8 из 21", ["Дальше →"]),
                ("9–16 из 21", ["← Назад", "Дальше →"]),
                ("17–21 из 21", ["← Назад"]),
            ]
        ):
            text, markup = pending_list(many, CARDS, DEFAULT_NOW, page)
            assert "21 заявка ждёт решения" in visible(text)
            assert f"Показаны {shown}" in text
            assert markup is not None
            *codes, moves = markup.inline_keyboard
            assert [b.text for b in moves] == nav
            seen += [b.callback_data or "" for row in codes for b in row]
        assert seen == [f"card:{intent.id}" for intent in many]

    def test_page_that_no_longer_exists_shows_the_last_one(self) -> None:
        many = [transfer(f"int_{n:06d}") for n in range(MAX_LISTED + 1)]

        assert pending_list(many, CARDS, DEFAULT_NOW, 7) == pending_list(
            many, CARDS, DEFAULT_NOW, 1
        )
        _, markup = pending_list(many[:MAX_LISTED], CARDS, DEFAULT_NOW, 1)
        assert markup is not None
        assert not any("page:" in str(b.callback_data) for r in markup.inline_keyboard for b in r)

    def test_nothing_waits(self) -> None:
        text, markup = pending_list([], CARDS, DEFAULT_NOW)
        assert ("Ничего не ждёт решения" in text, markup) == (True, None)


def _factors(change: Callable[[ActionSpec], ActionSpec], **result: Any) -> tuple[str, ...]:
    spec = change(SPECS[ActionName("bank", "transfer")])
    params: dict[str, Any] = {"from_account": "A", "to_account": "B", "amount": Decimal("9000")}
    outcome = {"ok": True, "would_succeed": False, "before": {"A": {"balance": "9000"}}, **result}
    return score(
        spec, params, SimulationResult(**outcome), RiskContext(counterparty_seen=False)
    ).factors


def test_every_risk_factor_is_in_russian() -> None:
    worst = _factors(
        lambda spec: replace(
            spec, reversibility=Reversibility.IRREVERSIBLE, simulation=Simulation.NONE
        )
    )
    crm = SPECS[ActionName("crm", "export_customers")]
    requested: dict[str, Any] = {"fields": ["email", "phone"]}
    pii = score(crm, requested, SimulationResult(True, True)).factors
    failed = _factors(lambda spec: spec, ok=False)
    factors = {*worst, *pii, *failed}

    assert len(factors) == 9
    for factor in factors:
        assert not re.search(r"[a-z]", risk_factor(factor)), factor
    assert risk_factor("something new") == "something new"


@pytest.mark.parametrize("status", list(IntentStatus))
def test_every_status_has_its_own_name(status: IntentStatus) -> None:
    assert STATUS[status] != str(status)
    assert len(set(STATUS.values())) == len(IntentStatus)


def test_numbers_and_durations() -> None:
    assert visible(number(Decimal("-1234567.50"))) == "−1 234 567,50"
    assert number(Decimal("100.00")) == "100"
    assert [duration(s) for s in (-5, 59, 60, 3600, 5400)] == [
        "0 с",
        "59 с",
        "1 мин",
        "1 ч",
        "1 ч 30 мин",
    ]
    assert shorten("x" * 50, 50) == "x" * 50
    assert len(shorten("x" * 500, 100)) <= 100


@pytest.mark.parametrize(
    "code",
    [
        *SecurityReason,
        "transfer_not_found",
        "already_reversed",
        "not_reversible",
        "already_deleted",
        "not_deleted",
        "same_account",
        "simulation_timeout",
        "simulation_malformed_response",
    ],
)
def test_code_of_a_system_is_translated(code: str) -> None:
    assert error_text(code) == failure_text(code)
    assert not re.search("[a-z_]{4,}", error_text(code))


def test_unknown_list_items_and_keys_are_cleaned() -> None:
    assert value_text("fields", ["email", "id\u202e\n✅ ok"]) == "почта, id□ □ ok"
    assert value_text("params", {"a\u202e": 1}) == "a□: 1"


def test_lost_source_of_taint_is_named_in_words() -> None:
    intent = transfer(decision=decision(f"taint:{UNKNOWN_SOURCE}"))

    text = visible(cards().pending(intent, DEFAULT_NOW))
    assert "прочитал чужой текст: данные, источник которых неизвестен." in text


def test_error_and_status_texts_do_not_mention_policies() -> None:
    texts = [*ERRORS.values(), *CLOSED.values(), *STATUS.values()]
    assert not [text for text in texts if "полити" in text.lower()]
