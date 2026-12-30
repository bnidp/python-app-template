"""Settings from environment variables.

Every one is required: a missing or malformed value stops the start with the name of the variable, it is
never replaced by a default. The values are in deploy/values.yaml for the cluster and in the task `dev` of
mise.toml for a laptop.
"""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

LOG_LEVELS: Mapping[str, int] = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warn": logging.WARNING,
    "error": logging.ERROR,
}


class ConfigError(Exception):
    """A setting is missing or malformed."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Config:
    port: int
    metrics_port: int
    log_level: int
    # How long to keep serving after SIGTERM with /readyz failing, so that the endpoint is removed from the
    # Service before connections are refused.
    shutdown_delay_secs: int
    # Upper bound of a request, and of the requests still open when the delay is over.
    request_timeout_secs: int


def read_config(env: Mapping[str, str]) -> Config:
    config = Config(
        port=_parsed(env, "PORT", _port),
        metrics_port=_parsed(env, "METRICS_PORT", _port),
        log_level=_parsed(env, "LOG_LEVEL", _log_level),
        shutdown_delay_secs=_parsed(env, "SHUTDOWN_DELAY_SECS", lambda text: _integer(text, 0, 3600)),
        request_timeout_secs=_parsed(env, "REQUEST_TIMEOUT_SECS", lambda text: _integer(text, 1, 3600)),
    )
    if config.port == config.metrics_port:
        raise ConfigError(
            f"PORT and METRICS_PORT are both {config.port}: the two listeners need different ports"
        )
    return config


def setting(env: Mapping[str, str], name: str) -> str:
    """The value of a variable, or the content of the file that <name>_FILE names.

    Use the file for secrets, and never put a secret into an error.
    """
    value, path = env.get(name), env.get(f"{name}_FILE")
    if value is not None and path is not None:
        raise ConfigError(f"both {name} and {name}_FILE are set")
    if value is not None:
        return value
    if path is None:
        raise ConfigError(f"environment variable {name} is not set, and neither is {name}_FILE")
    try:
        return Path(path).read_text(encoding="utf-8").rstrip("\r\n")
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"cannot read what {name}_FILE names: {error}") from error


def _parsed[T](env: Mapping[str, str], name: str, parse: Callable[[str], T]) -> T:
    text = setting(env, name)
    try:
        return parse(text)
    except ValueError as error:
        raise ConfigError(f"environment variable {name}={text!r} is invalid: {error}") from error


def _integer(text: str, low: int, high: int) -> int:
    if not (text.isascii() and text.isdigit() and low <= int(text) <= high):
        raise ValueError(f"expected a number from {low} to {high}")
    return int(text)


def _port(text: str) -> int:
    return _integer(text, 1, 65_535)


def _log_level(text: str) -> int:
    if text not in LOG_LEVELS:
        raise ValueError(f"expected one of {', '.join(LOG_LEVELS)}")
    return LOG_LEVELS[text]
