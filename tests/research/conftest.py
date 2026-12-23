import threading

import pytest


@pytest.fixture
def release():
    """Holds a stub request open. Set at teardown, so no abandoned worker stays blocked."""
    event = threading.Event()
    yield event
    event.set()
