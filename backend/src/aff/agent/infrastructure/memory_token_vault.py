from __future__ import annotations

from collections import OrderedDict

MAX_TOKENS = 1000


class MemoryTokenVault:
    def __init__(self, max_tokens: int = MAX_TOKENS) -> None:
        self._tokens: OrderedDict[str, str] = OrderedDict()
        self._max = max_tokens

    def put(self, intent_id: str, token: str) -> None:
        self._tokens[intent_id] = token
        self._tokens.move_to_end(intent_id)
        while len(self._tokens) > self._max:
            self._tokens.popitem(last=False)

    def get(self, intent_id: str) -> str | None:
        return self._tokens.get(intent_id)
