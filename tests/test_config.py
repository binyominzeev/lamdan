from datetime import timedelta

import pytest
from dotenv import dotenv_values

from app import create_app


def test_dotenv_persists_and_environment_overrides(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    monkeypatch.setattr("app.DOTENV_PATH", env_file)
    for key in ("SECRET_KEY", "APP_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL", "SESSION_COOKIE_SECURE", "DATABASE_URL"):
        monkeypatch.delenv(key, raising=False)

    env_file.write_text(
        "SECRET_KEY=0123456789abcdef0123456789abcdef\n"
        "APP_BASE_URL=https://lamdan.example\n"
        "OPENAI_API_KEY=example-key\n"
        "OPENAI_MODEL=example-model\n"
        "SESSION_COOKIE_SECURE=1\n",
        encoding="utf-8",
    )
    app = create_app()
    assert app.config["SECRET_KEY"] == "0123456789abcdef0123456789abcdef"
    assert app.config["APP_BASE_URL"] == "https://lamdan.example"
    assert app.config["OPENAI_API_KEY"] == "example-key"
    assert app.config["OPENAI_MODEL"] == "example-model"
    assert app.config["SESSION_COOKIE_SECURE"] is True
    assert app.config["PERMANENT_SESSION_LIFETIME"] == timedelta(days=30)

    monkeypatch.setenv("OPENAI_MODEL", "environment-model")
    env_file.write_text(env_file.read_text(encoding="utf-8").replace("example-key", "updated-key"), encoding="utf-8")
    app = create_app()
    assert app.config["OPENAI_API_KEY"] == "updated-key"
    assert app.config["OPENAI_MODEL"] == "environment-model"


def test_missing_secret_has_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr("app.DOTENV_PATH", tmp_path / ".env")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app()


def test_vapid_generation_is_persistent_and_does_not_replace_keys(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("SECRET_KEY=0123456789abcdef0123456789abcdef\n", encoding="utf-8")
    monkeypatch.setattr("app.DOTENV_PATH", env_file)
    for key in ("SECRET_KEY", "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_SUBJECT"):
        monkeypatch.delenv(key, raising=False)
    app = create_app()
    runner = app.test_cli_runner()
    result = runner.invoke(args=["generate-vapid-keys"])
    assert result.exit_code == 0
    saved = dotenv_values(env_file)
    assert saved["VAPID_PRIVATE_KEY"] not in result.output
    assert create_app().config["VAPID_PUBLIC_KEY"] == saved["VAPID_PUBLIC_KEY"]
    assert runner.invoke(args=["generate-vapid-keys"]).exit_code != 0
    assert dotenv_values(env_file) == saved
