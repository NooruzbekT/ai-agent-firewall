from __future__ import annotations

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aff.gateway.infrastructure.db.models import TelegramMessageRow


class SqlTelegramMessages:
    """Какое сообщение бота показывает какую заявку в каком чате; намеренно вне домена."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def add(self, intent_id: str, chat_id: int, message_id: int) -> None:
        async with self._sessions() as session:
            await session.execute(
                insert(TelegramMessageRow),
                [{"intent_id": intent_id, "chat_id": chat_id, "message_id": message_id}],
            )
            await session.commit()

    async def for_intent(self, intent_id: str) -> list[tuple[int, int]]:
        async with self._sessions() as session:
            stmt = select(TelegramMessageRow.chat_id, TelegramMessageRow.message_id).where(
                TelegramMessageRow.intent_id == intent_id
            )
            return [(chat_id, message_id) for chat_id, message_id in await session.execute(stmt)]
