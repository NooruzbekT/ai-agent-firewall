from __future__ import annotations

import pytest

from aff.shared.ids import IdPrefix, new_id


@pytest.mark.parametrize("prefix", list(IdPrefix))
def test_new_id_has_prefix_and_ulid(prefix: IdPrefix) -> None:
    value = new_id(prefix)
    assert value.startswith(f"{prefix}_")
    assert len(value) == len(prefix) + 1 + 26


def test_new_ids_are_unique() -> None:
    values = [new_id(IdPrefix.EVENT) for _ in range(100)]
    assert len(set(values)) == 100
