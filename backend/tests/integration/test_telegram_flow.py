from __future__ import annotations

from typing import Any

from aiogram.methods import (
    AnswerCallbackQuery,
    EditMessageText,
    SendMessage,
)
from pydantic import SecretStr

from aff.gateway.application.rate_limit import ANONYMOUS_BURST
from tests.fakes.telegram import BOT_TOKEN, FakeSession, Shown, button_press, command
from tests.integration.conftest import TRANSFER, Gateway, GatewayFactory
from tests.integration.test_bypass import bypass
from tests.support.telegram import ADMIN, STRANGER, visible

BIG_TRANSFER = {**TRANSFER, "amount": "2000.00"}
EXPORT: dict[str, Any] = {"destination": "s3://internal-reports", "fields": ["name", "email"]}


async def telegram_gateway(make_gateway: GatewayFactory, session: FakeSession) -> Gateway:
    return await make_gateway(
        telegram_session=session,
        telegram_bot_token=SecretStr(BOT_TOKEN),
        telegram_admin_chat_ids=str(ADMIN),
        telegram_sync_interval_seconds=0.02,
        background_jobs=True,
        expire_interval_seconds=0.02,
    )


async def pending(
    gateway: Gateway, action: str = "bank.transfer", params: dict[str, Any] | None = None
) -> str:
    body = (await gateway.preview(action, params or BIG_TRANSFER)).json()
    assert body["intent"]["status"] == "pending_approval"
    return str(body["intent"]["id"])


async def card(session: FakeSession) -> Shown:
    await session.eventually(SendMessage)
    return session.messages(ADMIN)[0]


async def press(session: FakeSession, data: str, user_id: int = ADMIN) -> AnswerCallbackQuery:
    count = len(session.of(AnswerCallbackQuery)) + 1
    await session.updates.put(button_press(count, data, user_id=user_id, message_id=101))
    answer = (await session.eventually(AnswerCallbackQuery, count=count))[-1]
    assert isinstance(answer, AnswerCallbackQuery)
    return answer


async def stored(gateway: Gateway, intent_id: str) -> tuple[str, str | None]:
    intent = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]
    return intent["status"], intent["decided_by"]


async def test_approval_and_execution_in_one_card(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    intent_id = await pending(gateway)
    shown = await card(session)

    assert (await press(session, shown.data("approve"))).text == "Одобрено"
    await session.until(lambda: "✅ Одобрено" in visible(shown.text))
    assert shown.markup is None
    assert await stored(gateway, intent_id) == ("approved", f"telegram:{ADMIN}")

    token = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["token"]
    executed = await gateway.execute(intent_id, token, "bank.transfer", BIG_TRANSFER)
    assert executed.status_code == 200, executed.text
    await session.until(lambda: "✅ Исполнено" in visible(shown.text))

    operation_id = executed.json()["operation"]["id"]
    rollback = await gateway.operator.post(f"/admin/operations/{operation_id}/rollback")
    assert rollback.status_code == 200, rollback.text
    await session.until(lambda: "Исполнено и откачено" in shown.text)
    assert len(session.of(SendMessage)) == 1


async def test_risky_action_takes_two_presses(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    intent_id = await pending(gateway, "crm.export_customers", EXPORT)
    shown = await card(session)

    await press(session, shown.data("approve"))
    assert await stored(gateway, intent_id) == ("pending_approval", None)
    assert shown.data("ok").startswith(f"ok:{intent_id}:")

    gateway.clock.advance(2)
    assert (await press(session, shown.data("ok"))).text == "Одобрено"
    assert await stored(gateway, intent_id) == ("approved", f"telegram:{ADMIN}")


async def test_approval_of_outdated_data_is_refused(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    intent_id = await pending(gateway)
    shown = await card(session)
    old_button = shown.data("approve")
    gateway.clock.advance(1)
    async with gateway.admin(gateway.bank) as direct:
        spent = {**TRANSFER, "to_account": "ACC-1003", "amount": "100.00"}
        reply = await direct.post("/transfers", json=spent, headers={"Idempotency-Key": "k"})
        assert reply.status_code < 300, reply.text

    answer = await press(session, old_button)
    assert "Данные изменились" in str(answer.text)
    await session.until(lambda: "49 900 → 47 900" in visible(shown.text))

    assert "Данные изменились" in str((await press(session, old_button)).text)
    assert await stored(gateway, intent_id) == ("pending_approval", None)
    assert (await press(session, shown.data("approve"))).text == "Одобрено"


async def test_card_names_who_closed_an_approved_request(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    intent_id = await pending(gateway)
    shown = await card(session)
    await press(session, shown.data("approve"))

    revoked = await gateway.operator.post(f"/admin/intents/{intent_id}/revoke")
    assert revoked.status_code == 200, revoked.text
    await session.until(lambda: "Закрыто после одобрения" in shown.text)

    assert "Оператор отозвал разрешение" in shown.text


async def test_executed_card_shows_what_the_bank_answered(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    intent_id = await pending(gateway)
    shown = await card(session)
    await press(session, shown.data("approve"))
    async with gateway.admin(gateway.bank) as direct:
        spent = {**TRANSFER, "to_account": "ACC-1003", "amount": "100.00"}
        reply = await direct.post("/transfers", json=spent, headers={"Idempotency-Key": "k"})
        assert reply.status_code < 300, reply.text

    token = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["token"]
    executed = await gateway.execute(intent_id, token, "bank.transfer", BIG_TRANSFER)
    assert executed.status_code == 200, executed.text
    await session.until(lambda: "✅ Исполнено" in visible(shown.text))

    assert "После операции\nACC-1001, баланс: 47 900" in visible(shown.text)


async def test_agent_card_and_panel_show_same_binding_code(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    agent_view = (await gateway.preview("bank.transfer", BIG_TRANSFER)).json()["intent"]

    shown = await card(session)
    admin = await gateway.operator.get(f"/admin/intents/{agent_view['id']}")

    code = agent_view["binding_code"]
    assert admin.json()["intent"]["binding_code"] == code
    assert f"Код <code>{code}</code>" in shown.text


async def test_background_expiry_updates_the_message(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    intent_id = await pending(gateway)
    shown = await card(session)

    gateway.clock.advance(600)
    await session.eventually(EditMessageText)

    assert "Истекло без решения" in shown.text
    assert await stored(gateway, intent_id) == ("expired", None)


async def test_rejection_from_the_phone(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    before = await gateway.mock_state(gateway.bank)
    intent_id = await pending(gateway)
    shown = await card(session)

    assert (await press(session, shown.data("reject"))).text == "Отклонено"
    await session.eventually(EditMessageText)

    assert "❌ Отклонено" in visible(shown.text)
    assert await stored(gateway, intent_id) == ("rejected", f"telegram:{ADMIN}")
    assert await gateway.mock_state(gateway.bank) == before


async def test_stranger_cannot_decide(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    intent_id = await pending(gateway)
    shown = await card(session)

    answer = await press(session, shown.data("approve"), user_id=STRANGER)

    assert (answer.text, answer.show_alert) == ("Нет прав на решение", True)
    assert session.of(EditMessageText) == []
    assert await stored(gateway, intent_id) == ("pending_approval", None)
    failure = next(r.event for r in await gateway.audit() if str(r.event.event) == "auth_failed")
    assert failure.data["reason"] == "not_admin"


async def test_press_on_overdue_request_expires_it(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await make_gateway(
        telegram_session=session,
        telegram_bot_token=SecretStr(BOT_TOKEN),
        telegram_admin_chat_ids=str(ADMIN),
        approval_reminder_seconds=0,
    )
    intent_id = await pending(gateway)
    shown = await card(session)
    gateway.clock.advance(600)

    answer = await press(session, shown.data("approve"))

    assert answer.text == "Заявка уже не ждёт решения (истекла)"
    await session.eventually(EditMessageText)
    assert "Истекло без решения" in shown.text
    assert await stored(gateway, intent_id) == ("expired", None)


async def test_commands_show_the_queue_and_the_state(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    await pending(gateway)
    first = await card(session)

    await session.updates.put(command(1, "/pending", user_id=ADMIN))
    await session.eventually(SendMessage, count=2)
    listed = session.messages(ADMIN)[-1]
    assert "1 заявка ждёт решения" in visible(listed.text)
    await press(session, listed.data("card"))
    assert first not in session.messages(ADMIN)
    assert session.messages(ADMIN)[-1].data("approve") == first.data("approve")

    await session.updates.put(command(2, "/status", user_id=ADMIN))
    await session.eventually(SendMessage, count=4)
    assert "Всё работает" in session.messages(ADMIN)[-1].text


async def test_bypass_summary_is_silent_and_details_come_on_request(
    make_gateway: GatewayFactory,
) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    await bypass(gateway.bank)

    await gateway.container.sync_security_events()
    summary = await card(session)
    assert summary.silent
    assert "Обход шлюза отклонён: 1 попытка" in visible(summary.text)

    answer = await press(session, "bypass:show")
    details = session.messages(ADMIN)[1]
    assert details.silent
    assert "запрос без ключа" in details.text
    assert not answer.show_alert


async def test_details_ask_to_open_the_chat_if_the_bot_is_blocked(
    make_gateway: GatewayFactory,
) -> None:
    session = FakeSession(forbidden=frozenset({ADMIN}))
    gateway = await telegram_gateway(make_gateway, session)
    await bypass(gateway.bank)
    await gateway.container.sync_security_events()

    answer = await press(session, "bypass:show")

    assert answer.show_alert is True
    assert "/start" in str(answer.text)


async def test_strangers_in_telegram_do_not_use_up_the_http_limit(
    make_gateway: GatewayFactory,
) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    flood = ANONYMOUS_BURST * 2
    for number in range(flood):
        await session.updates.put(command(number + 1, "/pending", user_id=STRANGER))
    await session.eventually(SendMessage, seconds=20, count=ANONYMOUS_BURST)

    reply = await gateway.client.get("/v1/intents/int_1", headers={"X-Agent-Key": "wrong"})
    assert reply.status_code == 401
    page = await gateway.operator.get("/admin/audit", params={"event": "auth_failed", "limit": 200})
    assert ANONYMOUS_BURST < len(page.json()["items"]) < flood
