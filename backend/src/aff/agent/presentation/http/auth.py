from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import Header, Request

from aff.agent.domain.errors import UnauthorizedError

OPERATOR_HEADER = "X-Operator-Key"


def require_operator(
    request: Request,
    key: Annotated[str | None, Header(alias=OPERATOR_HEADER, max_length=256)] = None,
) -> None:
    expected = request.app.state.container.settings.agent_operator_key.get_secret_value()
    if key is None or not secrets.compare_digest(key.encode(), expected.encode()):
        raise UnauthorizedError
