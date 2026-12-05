import pytest


@pytest.fixture(autouse=True)
def offline_test_environment(monkeypatch):
    """An interactive model session must not opt the regression suite into billable calls."""
    monkeypatch.setenv("EGRA_AGENT_MODE", "offline")
    monkeypatch.delenv("EGRA_AGENT_MODEL", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
