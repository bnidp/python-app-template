"""uvicorn, with what the platform needs and it does not do by itself."""

import asyncio
import contextlib
import logging
import signal
from asyncio.events import TimerHandle
from collections.abc import Iterator
from typing import override

import uvicorn
from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol

from service.config import Config
from service.log import log
from service.observe import Observe

# A client has this long to send its headers, and about this much room for them.
HEADERS_TIMEOUT_SECS = 5
MAX_HEADERS_BYTES = 64 * 1024
# Longer than the hour after which the gateway closes an idle connection. Whoever closes first can do so just
# when the other sends a request, which then fails.
IDLE_TIMEOUT_SECS = 65 * 60


class Protocol(HttpToolsProtocol):
    """uvicorn waits for ever for the headers of a request that has begun, and for the first one, and takes
    headers of any size."""

    _headers_timer: TimerHandle | None = None
    _headers_bytes = 0

    @override
    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override] # as uvicorn does
        super().connection_made(transport)
        self._headers_timer = self.loop.call_later(HEADERS_TIMEOUT_SECS, transport.close)

    @override
    def data_received(self, data: bytes) -> None:
        super().data_received(data)
        # It still runs: whatever has come so far are headers.
        if self._headers_timer is not None:
            self._headers_bytes += len(data)
            if self._headers_bytes > MAX_HEADERS_BYTES:
                self.transport.close()

    @override
    def on_message_begin(self) -> None:
        super().on_message_begin()
        if self._headers_timer is None:
            self._headers_timer = self.loop.call_later(HEADERS_TIMEOUT_SECS, self.transport.close)

    @override
    def on_headers_complete(self) -> None:
        self._stop_headers_timer()
        super().on_headers_complete()

    @override
    def connection_lost(self, exc: Exception | None) -> None:
        self._stop_headers_timer()
        super().connection_lost(exc)

    def _stop_headers_timer(self) -> None:
        if self._headers_timer is not None:
            self._headers_timer.cancel()
            self._headers_timer = None
            self._headers_bytes = 0


class Server(uvicorn.Server):
    """Ends with exit code 0 after a signal, when every open request is answered."""

    @override
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        # uvicorn's own raises the signal again after the shutdown, and the process would die of it.
        loop = asyncio.get_running_loop()
        for number in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(number, self._stop)
        yield

    def _stop(self) -> None:
        log(logging.INFO, "shutting down: not ready, draining", {})
        self.should_exit = True


def new_server(app: Observe, config: Config) -> Server:
    return Server(
        uvicorn.Config(
            app,
            host="",  # every address: asyncio takes "::" for IPv6 alone
            port=config.port,
            http=Protocol,
            ws="none",
            log_config=None,
            access_log=False,
            server_header=False,
            timeout_keep_alive=IDLE_TIMEOUT_SECS,
            # Keeps serving for so long after a signal, then stops listening and waits for open requests.
            timeout_lame_duck=config.shutdown_delay_secs,
            timeout_graceful_shutdown=config.request_timeout_secs,
        )
    )
