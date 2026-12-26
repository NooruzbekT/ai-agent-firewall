from __future__ import annotations

import re
from enum import StrEnum
from typing import Final

from ulid import ULID


class IdPrefix(StrEnum):
    INTENT = "int"
    TOKEN = "tok"
    OPERATION = "op"
    EVENT = "evt"
    RUN = "run"
    REQUEST = "req"
    MCP = "mcp"


# Логин дашборда: попадает в htpasswd и в подписи решений в журнале.
OPERATOR_NAME: Final = re.compile(r"[a-z][a-z0-9._-]{0,31}")


def new_id(prefix: IdPrefix) -> str:
    return f"{prefix}_{ULID()}"
