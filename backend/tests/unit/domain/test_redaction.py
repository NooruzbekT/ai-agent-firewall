from __future__ import annotations

from decimal import Decimal

from aff.gateway.domain.services.redaction import HIDDEN, redact, redact_object, visible_diff
from aff.gateway.domain.value_objects.preview import DiffItem
from aff.shared.jsontypes import JsonObject

VISIBLE = frozenset({"tier", "fields"})


def test_keeps_structure_and_hides_values() -> None:
    state: JsonObject = {"CUS-1": {"email": "a@b.c", "tier": "gold", "balance": Decimal("5.00")}}
    assert redact_object(state, VISIBLE) == {
        "CUS-1": {"email": HIDDEN, "tier": "gold", "balance": HIDDEN}
    }


def test_list_items_inherit_the_field_name() -> None:
    value: JsonObject = {"fields": ["id", "email"], "items": [{"tier": "gold", "name": "X"}]}
    assert redact_object(value, VISIBLE) == {
        "fields": ["id", "email"],
        "items": [{"tier": "gold", "name": HIDDEN}],
    }


def test_none_and_top_level_scalars_are_hidden() -> None:
    assert redact_object({"deleted_at": None}, VISIBLE) == {"deleted_at": HIDDEN}
    assert redact("secret", VISIBLE) == HIDDEN


def test_empty_set_hides_every_value() -> None:
    assert redact_object({"a": {"tier": 1}}, frozenset()) == {"a": {"tier": HIDDEN}}


def test_diff_keeps_only_visible_fields() -> None:
    diff = (
        DiffItem("CUS-1.tier", "standard", "gold"),
        DiffItem("CUS-1.email", "old@x", "new@x"),
        DiffItem("CUS.2.email", "a", "b"),
    )
    assert visible_diff(diff, VISIBLE) == (DiffItem("CUS-1.tier", "standard", "gold"),)


def test_hidden_field_leaves_no_trace_whether_it_changed() -> None:
    """Иначе отсутствие пункта подтверждало бы, что догадка агента совпала со значением."""
    changed = (DiffItem("CUS-1.email", "real@x", "guess@x"),)
    assert visible_diff(changed, VISIBLE) == visible_diff((), VISIBLE) == ()


def test_whole_record_in_a_diff_is_redacted_inside() -> None:
    diff = (DiffItem("ACC-9", None, {"balance": "1.00", "tier": "x"}),)
    assert visible_diff(diff, VISIBLE) == (
        DiffItem("ACC-9", None, {"balance": HIDDEN, "tier": "x"}),
    )
