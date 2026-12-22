from __future__ import annotations

from datetime import timedelta

import pytest

from aff.gateway.domain.entities.token import IntentToken
from tests.fakes.system import FixedClock
from tests.unit.domain.helpers import IntentFactory


@pytest.fixture
def token(clock: FixedClock, make_intent: IntentFactory) -> IntentToken:
    intent = make_intent()
    return IntentToken.issue(
        jti="tok_000001",
        intent_id=intent.id,
        params_hash=intent.params_hash,
        now=clock.now(),
        expires_at=clock.now() + timedelta(seconds=120),
    )
