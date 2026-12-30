"""What is around every route: limits, metrics, log line and request ID."""

import asyncio
import logging
import time
from contextlib import nullcontext
from dataclasses import dataclass

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.types import Message, Receive, Scope, Send

from service.log import LOGGER, log, request_id, request_id_from
from service.metrics import Metrics, method_label
from service.traces import end_request, request_span

# A larger body is refused with 413.
MAX_BODY_BYTES = 1024 * 1024
# A client has this long to send the body of a request.
BODY_TIMEOUT_SECS = 15

_PROBES = frozenset({"/healthz", "/readyz"})


@dataclass(slots=True)
class _Answer:
    status: int | None = None
    complete: bool = False


class Observe:
    """Counts, measures and logs every answer, also a timeout, an error and an unknown path.

    Around the whole application and not one of its middlewares: those do not see what FastAPI answers itself.
    """

    def __init__(self, app: FastAPI, metrics: Metrics, request_timeout_secs: float) -> None:
        self._app = app
        self._metrics = metrics
        self._request_timeout_secs = request_timeout_secs

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        start = time.perf_counter()
        headers = Headers(scope=scope)
        request_id.set(request_id_from(headers.get("x-request-id")))
        answer = _Answer()

        async def recorded(message: Message) -> None:
            if message["type"] == "http.response.start":
                answer.status = message["status"]
            await send(message)
            answer.complete = message["type"] == "http.response.body" and not message.get("more_body", False)

        # A probe has none. Which route it is, is not known yet.
        with (
            nullcontext()
            if scope["path"] in _PROBES
            else request_span(method_label(scope["method"]), headers) as span
        ):
            try:
                await self._answer(scope, _limited(headers, receive), recorded, answer)
            finally:
                if answer.status is not None:
                    self._observe(scope, answer.status, time.perf_counter() - start)
                    if span is not None:
                        end_request(span, method_label(scope["method"]), _route_of(scope), answer.status)

    async def _answer(self, scope: Scope, receive: Receive, send: Send, answer: _Answer) -> None:
        try:
            # Ends the handler. A `def` handler runs in a thread, which nothing can end: write `async def`.
            async with asyncio.timeout(self._request_timeout_secs) as deadline:
                await self._app(scope, receive, send)
        except Exception as error:
            if isinstance(error, TimeoutError) and deadline.expired():
                # 503, which a canary has to see.
                status, problem = 503, "timeout"
            else:
                # For the log only: the client learns nothing about the inside.
                LOGGER.exception("request failed")
                status, problem = 500, "internal error"
            if answer.status is None:
                await JSONResponse({"error": problem}, status)(scope, receive, send)
            elif not answer.complete:
                raise  # the server closes the connection: half an answer must not look like a whole one

    def _observe(self, scope: Scope, status: int, seconds: float) -> None:
        method, route = method_label(scope["method"]), _route_of(scope)
        self._metrics.count(method, route, status, seconds)
        # The path and the query are the client's and can hold secrets: only the template is logged.
        log(
            _level_of(route, status),
            "request",
            {"method": method, "route": route, "status": status, "seconds": round(seconds, 6)},
        )


def _limited(headers: Headers, receive: Receive) -> Receive:
    """`receive` for a body that is neither too large nor too slow."""
    received = 0
    deadline = asyncio.get_running_loop().time() + BODY_TIMEOUT_SECS

    async def limited() -> Message:
        nonlocal received
        # Known before a byte of it is read.
        if int(headers.get("content-length", "0")) > MAX_BODY_BYTES:
            raise HTTPException(413)
        try:
            async with asyncio.timeout_at(deadline):
                message = await receive()
        except TimeoutError as error:
            raise HTTPException(408, headers={"connection": "close"}) from error
        received += len(message.get("body", b""))
        if received > MAX_BODY_BYTES:
            raise HTTPException(413)
        return message

    return limited


def _route_of(scope: Scope) -> str:
    """The template, like /v1/notes/{id}."""
    path: str = getattr(scope.get("route"), "path", "unmatched")
    return path


def _level_of(route: str, status: int) -> int:
    if route in _PROBES:
        return logging.DEBUG
    return logging.ERROR if status >= 500 else logging.INFO  # noqa: PLR2004
