from __future__ import annotations

import pytest

from tests.fakes.system import FixedClock, SeqIdGenerator

pytest_plugins = ["tests.support.mocks"]


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock()


@pytest.fixture
def ids() -> SeqIdGenerator:
    return SeqIdGenerator()
