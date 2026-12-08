import pytest

from fha import config
from fha.app import create_app

REQUIRED = {
    "LLM_API_KEY": "k", "LLM_MODEL": "m", "EMBEDDING_MODEL": "e", "TELEGRAM_BOT_TOKEN": "t",
    "EXPORTS_DIR": "x", "COMPANY_DIR": "c", "APP_SECRET_KEY": "s",
    "VAULT_KEY": "zR5x0lD3PZ0b8l2Hc9K1QyvL3u0yXQ1rYJm4tW6sF2E=",
}


def test_missing_setting_is_reported(monkeypatch):
    for name in REQUIRED:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        config.load(env_file=None)


def test_settings_repr_hides_secrets(monkeypatch):
    for name, value in REQUIRED.items():
        monkeypatch.setenv(name, value + "-SECRET")
    s = config.load(env_file=None)
    assert "SECRET" not in repr(s).replace("m-SECRET", "")  # model name may show; keys may not
    assert s.review_reminder_minutes == 120


def test_health(monkeypatch):
    for name, value in REQUIRED.items():
        monkeypatch.setenv(name, value)
    client = create_app(config.load(env_file=None)).test_client()
    assert client.get("/health").json["status"] == "ok"
