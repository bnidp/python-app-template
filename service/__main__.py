import asyncio
import logging
import os
import sys

import uvloop
from prometheus_client import start_http_server

from service.app import new_app
from service.config import Config, ConfigError, read_config
from service.log import LOGGER, configure, log
from service.metrics import new_metrics
from service.observe import Observe
from service.server import new_server
from service.traces import start_traces


def main(arguments: list[str]) -> int:
    configure(logging.INFO, sys.stdout)
    if arguments:
        log(logging.ERROR, f"unknown arguments {arguments}", {})
        return 1
    try:
        config = read_config(os.environ)
    except ConfigError as error:
        log(logging.ERROR, str(error), {})
        return 1
    configure(config.log_level, sys.stdout)

    stop_traces = start_traces(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"))
    asyncio.run(serve(config), loop_factory=uvloop.new_event_loop)
    stop_traces()
    log(logging.INFO, "stopped", {})
    return 0


async def serve(config: Config) -> None:
    """Returns after SIGTERM, when every open request is answered."""
    metrics = new_metrics()

    def is_ready() -> bool:
        # From the moment on when uvicorn also ends every connection with its answer (`Connection: close`), so
        # that clients that keep theirs, like the gateway, are gone before the listener is.
        return not server.server_state.lame_duck

    server = new_server(Observe(new_app(is_ready), metrics, config.request_timeout_secs), config)
    # In a thread of its own, which ends with the process: scrapes need no draining.
    start_http_server(config.metrics_port, "::", metrics.registry)
    log(logging.INFO, "listening", {"port": config.port, "metrics_port": config.metrics_port})
    await server.serve()


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except Exception:  # noqa: BLE001 # the last line has to be JSON too
        LOGGER.exception("stopped")
        code = 1
    sys.exit(code)
