import logging
from pathlib import Path

import pytest

from service.config import Config, ConfigError, read_config, setting

COMPLETE = {
    "PORT": "8080",
    "METRICS_PORT": "9090",
    "LOG_LEVEL": "warn",
    "SHUTDOWN_DELAY_SECS": "2",
    "REQUEST_TIMEOUT_SECS": "20",
}


def test_complete() -> None:
    assert read_config(COMPLETE) == Config(
        port=8080,
        metrics_port=9090,
        log_level=logging.WARNING,
        shutdown_delay_secs=2,
        request_timeout_secs=20,
    )


@pytest.mark.parametrize("name", COMPLETE)
def test_every_variable_is_required_and_the_error_names_it(name: str) -> None:
    with pytest.raises(ConfigError, match=f"environment variable {name} is not set"):
        read_config({key: value for key, value in COMPLETE.items() if key != name})


@pytest.mark.parametrize(
    ("name", "value"),
    [("PORT", "http"), ("METRICS_PORT", "8080"), ("LOG_LEVEL", "loud"), ("REQUEST_TIMEOUT_SECS", "0")],
)
def test_a_malformed_value_is_refused(name: str, value: str) -> None:
    with pytest.raises(ConfigError, match=name):
        read_config(COMPLETE | {name: value})


def test_a_value_can_come_from_a_file(tmp_path: Path) -> None:
    path = tmp_path / "secret"
    path.write_text("from the file\n")
    assert setting({"SECRET_FILE": str(path)}, "SECRET") == "from the file"
    with pytest.raises(ConfigError, match="both SECRET and SECRET_FILE"):
        setting({"SECRET_FILE": str(path), "SECRET": "x"}, "SECRET")
    with pytest.raises(ConfigError, match="SECRET_FILE"):
        setting({"SECRET_FILE": f"{path}-missing"}, "SECRET")
