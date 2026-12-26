"""Share one temporary collection for the standalone property tests."""

from collections.abc import Generator

import pytest
from plugin_fixture import installed_plugin


@pytest.fixture(scope="session")
def plugin() -> Generator[None, None, None]:
    with installed_plugin():
        yield
