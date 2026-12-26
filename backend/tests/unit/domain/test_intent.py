from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta

import pytest

from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.errors import (
    ApprovalPendingError,
    IntentDeniedError,
    InvalidStateError,
)
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.enums import ClosedReason
from aff.gateway.domain.value_objects.enums import IntentStatus as S
from aff.gateway.domain.value_objects.fingerprint import ParamsFingerprint
from tests.fakes.system import FixedClock
from tests.unit.domain.helpers import TRANSFER, TRANSFER_PARAMS, IntentFactory

TRANSITIONS: dict[S, set[S]] = {
    S.PENDING_APPROVAL: {S.APPROVED, S.REJECTED, S.EXPIRED, S.INVALIDATED, S.CANCELLED},
    S.APPROVED: {S.EXECUTING, S.INVALIDATED, S.EXPIRED, S.CANCELLED},
    S.EXECUTING: {S.EXECUTED, S.FAILED, S.UNKNOWN},
    S.UNKNOWN: {S.EXECUTED, S.FAILED},
    S.FAILED: {S.EXECUTED},
    S.EXECUTED: {S.ROLLED_BACK},
}

type Move = Callable[[Intent, FixedClock], None]

MOVES: dict[S, Move] = {
    S.APPROVED: lambda i, c: i.approve("admin", c.now()),
    S.REJECTED: lambda i, c: i.reject("admin", c.now()),
    S.EXPIRED: lambda i, c: i.expire(c.now()),
    S.INVALIDATED: lambda i, c: i.invalidate(c.now(), ClosedReason.POLICY_CHANGED),
    S.CANCELLED: lambda i, c: i.cancel(c.now()),
    S.EXECUTING: lambda i, c: i.start_execution(c.now()),
    S.EXECUTED: lambda i, c: i.mark_executed(c.now()),
    S.FAILED: lambda i, c: i.mark_failed(c.now()),
    S.UNKNOWN: lambda i, c: i.mark_unknown(c.now()),
    S.ROLLED_BACK: lambda i, c: i.mark_rolled_back(c.now()),
}

ALLOWED = [(src, dst) for src, dsts in TRANSITIONS.items() for dst in sorted(dsts)]
FORBIDDEN = [(src, dst) for src in S for dst in MOVES if dst not in TRANSITIONS.get(src, set())]


@pytest.mark.parametrize(
    ("effect", "status"),
    [
        (Effect.ALLOW, S.APPROVED),
        (Effect.REQUIRE_APPROVAL, S.PENDING_APPROVAL),
        (Effect.DENY, S.DENIED),
    ],
)
def test_create_sets_status_from_effect(
    make_intent: IntentFactory, effect: Effect, status: S
) -> None:
    intent = make_intent(effect)
    assert intent.status is status
    assert intent.params_hash == ParamsFingerprint.of(TRANSFER, TRANSFER_PARAMS)


@pytest.mark.parametrize(("src", "dst"), ALLOWED, ids=lambda s: str(s))
def test_allowed_transition(make_intent: IntentFactory, clock: FixedClock, src: S, dst: S) -> None:
    intent = make_intent(status=src)
    clock.advance(5)
    MOVES[dst](intent, clock)
    assert intent.status is dst
    assert intent.updated_at == clock.now()


@pytest.mark.parametrize(("src", "dst"), FORBIDDEN, ids=lambda s: str(s))
def test_forbidden_transition(
    make_intent: IntentFactory, clock: FixedClock, src: S, dst: S
) -> None:
    intent = make_intent(status=src)
    before = intent.updated_at
    clock.advance(5)
    with pytest.raises(InvalidStateError) as exc_info:
        MOVES[dst](intent, clock)
    assert intent.status is src
    assert intent.updated_at == before
    assert exc_info.value.details == {"intent_id": intent.id, "from": src, "to": dst}


def test_approve_records_who_and_when(make_intent: IntentFactory, clock: FixedClock) -> None:
    intent = make_intent(Effect.REQUIRE_APPROVAL)
    clock.advance(30)
    intent.approve("telegram:42", clock.now())
    assert (intent.decided_by, intent.decided_at) == ("telegram:42", clock.now())


def test_double_approve_rejected(make_intent: IntentFactory, clock: FixedClock) -> None:
    intent = make_intent(Effect.REQUIRE_APPROVAL)
    intent.approve("admin", clock.now())
    with pytest.raises(InvalidStateError):
        intent.approve("admin", clock.now())


def test_approved_is_executable(make_intent: IntentFactory) -> None:
    make_intent(Effect.ALLOW).assert_executable()


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (S.DENIED, IntentDeniedError),
        (S.PENDING_APPROVAL, ApprovalPendingError),
        (S.REJECTED, InvalidStateError),
        (S.EXPIRED, InvalidStateError),
        (S.INVALIDATED, InvalidStateError),
        (S.EXECUTING, InvalidStateError),
        (S.EXECUTED, InvalidStateError),
        (S.FAILED, InvalidStateError),
        (S.UNKNOWN, InvalidStateError),
        (S.CANCELLED, InvalidStateError),
        (S.ROLLED_BACK, InvalidStateError),
    ],
)
def test_assert_executable_errors(
    make_intent: IntentFactory, status: S, error: type[Exception]
) -> None:
    with pytest.raises(error):
        make_intent(status=status).assert_executable()


def test_string_status_from_storage_is_coerced(make_intent: IntentFactory) -> None:
    restored = replace(make_intent(), status="pending_approval")  # type: ignore[arg-type]
    assert restored.status is S.PENDING_APPROVAL
    with pytest.raises(ApprovalPendingError):
        restored.assert_executable()


def test_bind_token_expiry_on_approved(make_intent: IntentFactory, clock: FixedClock) -> None:
    intent = make_intent(Effect.ALLOW)
    deadline = clock.now() + timedelta(seconds=120)
    intent.bind_token_expiry(deadline)
    assert intent.expires_at == deadline


@pytest.mark.parametrize("status", [S.PENDING_APPROVAL, S.DENIED, S.EXECUTING])
def test_bind_token_expiry_requires_approved(
    make_intent: IntentFactory, clock: FixedClock, status: S
) -> None:
    with pytest.raises(InvalidStateError):
        make_intent(status=status).bind_token_expiry(clock.now())


def test_binding_code_is_short_stable_and_readable(make_intent: IntentFactory) -> None:
    first, second = make_intent(), make_intent()

    assert first.binding_code == replace(first, status=S.EXECUTED).binding_code
    assert first.binding_code != second.binding_code
    for code in (first.binding_code, second.binding_code):
        assert len(code) == 4
        assert not set(code) & set("ILOU")
