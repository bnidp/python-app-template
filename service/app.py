"""All routes. /healthz and /readyz are for the kubelet; replace /v1/hello with the app's own."""

from collections.abc import Callable
from http import HTTPStatus

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException

_PROBLEMS = {
    404: "not found",
    408: "the body took too long",
    413: "the body is too large",
}


class Greeting(BaseModel):
    # Refuse what does not match instead of changing it.
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    name: str


class Message(BaseModel):
    message: str


def new_app(is_ready: Callable[[], bool]) -> FastAPI:
    # The documentation of the API would be public. Its schema is `app.openapi()`.
    # Its own spans would be a second one for every request, with the path and the address of the client.
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, telemetry={"tracing": False})
    app.add_exception_handler(RequestValidationError, _answer_invalid)
    app.add_exception_handler(HTTPException, _answer_problem)
    app.add_exception_handler(Exception, _answer_unexpected)

    @app.get("/healthz")
    async def healthz() -> Response:
        """The process answers. It asks no other system: a restart would not repair that one."""
        return Response()

    @app.get("/readyz")
    async def readyz() -> Response:
        """Fails while the app shuts down, so that the endpoint leaves the Service."""
        return Response(status_code=200 if is_ready() else 503)

    @app.get("/v1/hello")
    async def hello() -> Message:
        return Message(message="hello")

    @app.post("/v1/hello")
    async def greet(greeting: Greeting) -> Message:
        return Message(message=f"hello {greeting.name}")

    return app


async def _answer_invalid(_request: Request, _error: Exception) -> Response:
    """The client is not told the validator's error: it repeats the input and names our types."""
    return JSONResponse({"error": "the body is not the JSON this route expects"}, 400)


async def _answer_problem(_request: Request, error: Exception) -> Response:
    if not isinstance(error, HTTPException):
        raise error
    problem = _PROBLEMS.get(error.status_code, HTTPStatus(error.status_code).phrase.lower())
    return JSONResponse({"error": problem}, error.status_code, error.headers)


async def _answer_unexpected(_request: Request, _error: Exception) -> Response:
    """The error is raised again after this answer, and observe.py logs it: the client learns nothing."""
    return JSONResponse({"error": "internal error"}, 500)
