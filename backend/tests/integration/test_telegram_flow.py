from __future__ import annotations

from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Update, User
from pydantic import SecretStr

from tests.fakes.telegram import BOT_TOKEN, FakeSession
from tests.integration.conftest import TRANSFER, Gateway, GatewayFactory
from tests.integration.test_bypass import bypass

ADMIN = 1001
BIG_TRANSFER = {**TRANSFER, "amount": "2000.00"}


async def telegram_gateway(make_gateway: GatewayFactory, session: FakeSession) -> Gateway:
    return await make_gateway(
        telegram_session=session,
        telegram_bot_token=SecretStr(BOT_TOKEN),
        telegram_admin_chat_ids=str(ADMIN),
        background_jobs=True,
        expire_interval_seconds=0.02,
    )


async def pending(gateway: Gateway) -> str:
    body = (await gateway.preview("bank.transfer", BIG_TRANSFER)).json()
    assert body["intent"]["status"] == "pending_approval"
    return str(body["intent"]["id"])


def press(update_id: int, data: str, user_id: int = ADMIN) -> Update:
    user = User(id=user_id, is_bot=False, first_name="Admin")
    query = CallbackQuery(id=f"cb{update_id}", from_user=user, chat_instance="c", data=data)
    return Update(update_id=update_id, callback_query=query)


async def test_approval_from_the_phone(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    intent_id = await pending(gateway)

    (sent,) = await session.eventually(SendMessage)
    assert sent.chat_id == ADMIN
    assert sent.reply_markup.inline_keyboard[0][0].callback_data == f"approve:{intent_id}"

    await session.updates.put(press(1, f"approve:{intent_id}"))
    (edit,) = await session.eventually(EditMessageText)

    assert (edit.chat_id, edit.message_id) == (ADMIN, 101)
    assert "Одобрено" in edit.text
    assert edit.reply_markup is None
    (answer,) = await session.eventually(AnswerCallbackQuery)
    assert answer.text == "Одобрено"
    intent = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]
    assert (intent["status"], intent["decided_by"]) == ("approved", f"telegram:{ADMIN}")


async def test_agent_card_and_panel_show_same_binding_code(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    agent_view = (await gateway.preview("bank.transfer", BIG_TRANSFER)).json()["intent"]

    (sent,) = await session.eventually(SendMessage)
    admin = await gateway.operator.get(f"/admin/intents/{agent_view['id']}")

    code = agent_view["binding_code"]
    assert admin.json()["intent"]["binding_code"] == code
    assert f"Код заявки: <code>{code}</code>" in sent.text


async def test_background_expiry_updates_the_message(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    intent_id = await pending(gateway)
    await session.eventually(SendMessage)

    gateway.clock.advance(600)
    (edit,) = await session.eventually(EditMessageText)

    assert "Истекло без решения" in edit.text
    intent = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]
    assert intent["status"] == "expired"


async def test_rejection_from_the_phone(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    before = await gateway.mock_state(gateway.bank)
    intent_id = await pending(gateway)
    await session.eventually(SendMessage)

    await session.updates.put(press(1, f"reject:{intent_id}"))
    (edit,) = await session.eventually(EditMessageText)

    assert "Отклонено" in edit.text
    (answer,) = await session.eventually(AnswerCallbackQuery)
    assert answer.text == "Отклонено"
    intent = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]
    assert (intent["status"], intent["decided_by"]) == ("rejected", f"telegram:{ADMIN}")
    assert await gateway.mock_state(gateway.bank) == before


async def test_stranger_cannot_decide(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    intent_id = await pending(gateway)
    await session.eventually(SendMessage)

    await session.updates.put(press(1, f"approve:{intent_id}", user_id=666))
    (answer,) = await session.eventually(AnswerCallbackQuery)

    assert (answer.text, answer.show_alert) == ("Нет прав на решение", True)
    assert session.of(EditMessageText) == []
    intent = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]
    assert intent["status"] == "pending_approval"
    failure = next(r.event for r in await gateway.audit() if str(r.event.event) == "auth_failed")
    assert failure.data["reason"] == "not_admin"


async def test_press_on_overdue_request_expires_it(make_gateway: GatewayFactory) -> None:
    session = FakeSession()
    gateway = await make_gateway(
        telegram_session=session,
        telegram_bot_token=SecretStr(BOT_TOKEN),
        telegram_admin_chat_ids=str(ADMIN),
    )
    intent_id = await pending(gateway)
    await session.eventually(SendMessage)
    gateway.clock.advance(600)

    await session.updates.put(press(1, f"approve:{intent_id}"))
    (answer,) = await session.eventually(AnswerCallbackQuery)

    assert answer.text == "Заявка уже не ждёт решения (истекла)"
    (edit,) = await session.eventually(EditMessageText)
    assert "Истекло без решения" in edit.text
    intent = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]
    assert intent["status"] == "expired"


async def test_bypass_summary_is_silent_and_details_come_on_request(
    make_gateway: GatewayFactory,
) -> None:
    session = FakeSession()
    gateway = await telegram_gateway(make_gateway, session)
    await bypass(gateway.bank)

    await gateway.container.sync_security_events()
    (summary,) = await session.eventually(SendMessage)
    assert summary.disable_notification is True
    assert "Новые попытки обхода шлюза: 1" in summary.text

    await session.updates.put(press(1, "bypass:show"))
    details = (await session.eventually(SendMessage, count=2))[1]
    assert (details.chat_id, details.disable_notification) == (ADMIN, True)
    assert "missing_api_key" in details.text
    (answer,) = await session.eventually(AnswerCallbackQuery)
    assert answer.show_alert is False


async def test_details_ask_to_open_the_chat_if_the_bot_is_blocked(
    make_gateway: GatewayFactory,
) -> None:
    session = FakeSession(forbidden=frozenset({ADMIN}))
    gateway = await telegram_gateway(make_gateway, session)
    await bypass(gateway.bank)
    await gateway.container.sync_security_events()

    await session.updates.put(press(1, "bypass:show"))
    (answer,) = await session.eventually(AnswerCallbackQuery)

    assert answer.show_alert is True
    assert "/start" in answer.text
