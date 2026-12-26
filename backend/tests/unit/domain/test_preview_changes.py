from __future__ import annotations

from decimal import Decimal

import pytest

from aff.gateway.domain.services.preview_changes import changed_paths
from aff.gateway.domain.value_objects.enums import Reversibility, Simulation
from aff.gateway.domain.value_objects.preview import Preview
from aff.shared.jsontypes import JsonObject, JsonValue


def preview(before: JsonObject, *, would_succeed: bool = True, error: str | None = None) -> Preview:
    return Preview(
        Simulation.NATIVE,
        Reversibility.COMPENSATABLE,
        would_succeed=would_succeed,
        before=before,
        error=error,
    )


@pytest.mark.parametrize(
    ("shown", "fresh", "paths"),
    [
        ({"a": {"balance": "5.00"}}, {"a": {"balance": "4.00"}}, ("before.a.balance",)),
        ({"a": 1}, {"a": 1, "b": None}, ("before.b",)),
        ({"a": 1, "b": 2}, {"a": 1}, ("before.b",)),
        ({"tags": ["x", "y"]}, {"tags": ["x", "z"]}, ("before.tags.1",)),
        ({"tags": ["x"]}, {"tags": ["x", "z"]}, ("before.tags",)),
        ({"deleted_at": None}, {"deleted_at": "2026-12-20T10:00:00Z"}, ("before.deleted_at",)),
        ({"day": "2026-12-20"}, {"day": "2026-12-21"}, ("before.day",)),
        ({"at": "2026-12-20T10:00:00Z"}, {"at": "2026-12-20T10:00:09Z"}, ()),
        ({"n": Decimal("1.0")}, {"n": Decimal("1.00")}, ()),
        ({"tags": ("x",)}, {"tags": ["x"]}, ()),
    ],
)
def test_changed_paths(shown: JsonObject, fresh: JsonObject, paths: tuple[str, ...]) -> None:
    assert changed_paths(preview(shown), preview(fresh)) == paths


def test_outcome_is_compared() -> None:
    failed = preview({}, would_succeed=False, error="insufficient_funds")
    assert changed_paths(preview({}), failed) == ("would_succeed", "error")


@pytest.mark.parametrize("value", [Decimal("1.5"), "x", None])
def test_version_depends_on_what_is_shown(value: JsonValue) -> None:
    base = preview({"a": value, "b": 1})
    assert base.version == preview({"b": 1, "a": value}).version
    assert len(base.version) == 16
    others = [
        preview({"a": "other", "b": 1}),
        preview({"a": value, "b": 1}, would_succeed=False),
        preview({"a": value, "b": 1}, error="limit"),
    ]
    assert base.version not in {p.version for p in others}
