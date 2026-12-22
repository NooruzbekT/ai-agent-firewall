from __future__ import annotations

from datetime import timedelta

import pytest

from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.entities.token import IntentToken
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.gateway.domain.value_objects.enums import (
    IntentStatus,
    OperationStatus,
    Reversibility,
    Simulation,
)
from aff.gateway.domain.value_objects.preview import Preview
from aff.gateway.domain.value_objects.risk import RiskAssessment
from aff.shared.ids import IdPrefix
from tests.fakes.system import FixedClock, SeqIdGenerator
from tests.unit.domain.helpers import TRANSFER, TRANSFER_PARAMS, IntentFactory, OperationFactory


@pytest.fixture
def make_intent(clock: FixedClock, ids: SeqIdGenerator) -> IntentFactory:
    def factory(effect: Effect = Effect.ALLOW, status: IntentStatus | None = None) -> Intent:
        intent = Intent.create(
            id=ids.new(IdPrefix.INTENT),
            agent_id="agent-demo",
            action=TRANSFER,
            params=TRANSFER_PARAMS,
            decision=Decision(effect, ("rule-1",), ("because",)),
            preview=Preview(Simulation.NATIVE, Reversibility.COMPENSATABLE, would_succeed=True),
            risk=RiskAssessment.of(10),
            now=clock.now(),
        )
        if status is not None:
            intent.status = status
        return intent

    return factory


@pytest.fixture
def make_operation(clock: FixedClock, ids: SeqIdGenerator) -> OperationFactory:
    def factory(status: OperationStatus | None = None) -> Operation:
        op = Operation.start(
            id=ids.new(IdPrefix.OPERATION),
            intent_id="int_000001",
            action=TRANSFER,
            params=TRANSFER_PARAMS,
            now=clock.now(),
        )
        if status is not None:
            op.status = status
        return op

    return factory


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
