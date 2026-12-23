from __future__ import annotations

import pytest

from aff.gateway.application.admin.connectors import ConnectorStatus
from aff.gateway.presentation.http.schemas.admin import ChaosMode, ConnectorView


@pytest.mark.parametrize(
    ("reported", "shown"),
    [("error_500", ChaosMode.ERROR_500), (None, None), ("meltdown", None)],
    ids=["known", "unreachable", "unknown"],
)
def test_connector_chaos_mode_from_target(reported: str | None, shown: ChaosMode | None) -> None:
    status = ConnectorStatus("bank", True, (), (), demo_controls=True, chaos_mode=reported)

    assert ConnectorView.of(status).chaos_mode is shown
