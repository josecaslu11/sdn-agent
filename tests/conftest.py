
import pytest

from sdnctl import changes


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    """Las verificaciones reintentan con espera; en las pruebas no se espera de verdad."""
    sleeps = []
    monkeypatch.setattr(changes, "_sleep", lambda s: sleeps.append(s))
    return sleeps
