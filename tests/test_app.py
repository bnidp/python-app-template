import asyncio
import io
import json
import logging
import socket
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from prometheus_client import generate_latest

from service import server
from service.app import new_app
from service.config import Config
from service.log import configure
from service.metrics import Metrics, new_metrics
from service.observe import MAX_BODY_BYTES, Observe


@dataclass(slots=True)
class Service:
    client: TestClient
    metrics: Metrics
    out: io.StringIO
    ready: bool

    def lines(self) -> list[dict[str, str | int | float]]:
        return [json.loads(line) for line in self.out.getvalue().splitlines()]


@pytest.fixture
def service() -> Iterator[Service]:
    out = io.StringIO()
    configure(logging.INFO, out)
    metrics = new_metrics()
    app = new_app(lambda: created.ready)

    @app.get("/things/{number}")
    async def thing(number: int) -> int:
        return number

    @app.get("/slow")
    async def slow() -> None:
        await asyncio.sleep(5)

    @app.get("/broken")
    async def broken() -> None:
        raise ValueError("the reason")

    created = Service(TestClient(Observe(app, metrics, 0.1)), metrics, out, ready=True)
    yield created
    logging.basicConfig(force=True)


def test_health_and_readiness(service: Service) -> None:
    assert service.client.get("/readyz").status_code == 200
    service.ready = False
    assert service.client.get("/readyz").status_code == 503
    assert service.client.get("/healthz").status_code == 200


def test_the_example_route(service: Service) -> None:
    assert service.client.get("/v1/hello").json() == {"message": "hello"}
    assert service.client.post("/v1/hello", json={"name": "Ada"}).json() == {"message": "hello Ada"}


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ('{"', 400),
        ('{"name":1}', 400),
        ('{"name":"Ada","more":1}', 400),
        ('{"name":"Ada"} {}', 400),
        ('{"name":"' + "a" * MAX_BODY_BYTES + '"}', 413),
    ],
)
def test_a_body_that_does_not_fit_is_refused(service: Service, body: str, status: int) -> None:
    answer = service.client.post("/v1/hello", content=body, headers={"content-type": "application/json"})
    assert answer.status_code == status
    assert list(answer.json()) == ["error"]


def test_a_large_body_without_a_length_is_refused(service: Service) -> None:
    parts = (b"a" * 1024 for _ in range(1025))
    assert service.client.post("/v1/hello", content=parts).status_code == 413


def test_every_answer_is_counted_by_route_template(service: Service) -> None:
    for path in ("/things/1", "/things/2", "/no-such-route"):
        service.client.get(path)
    service.client.request("BREW", "/no-such-route")
    assert service.client.get("/slow").status_code == 503
    assert service.client.get("/broken").json() == {"error": "internal error"}

    text = generate_latest(service.metrics.registry).decode()
    for sample in (
        'http_requests_total{method="GET",route="/things/{number}",status="200"} 2.0',
        'http_requests_total{method="GET",route="unmatched",status="404"} 1.0',
        'http_requests_total{method="other",route="unmatched",status="404"} 1.0',
        'http_requests_total{method="GET",route="/slow",status="503"} 1.0',
        'http_requests_total{method="GET",route="/broken",status="500"} 1.0',
        'http_request_duration_seconds_count{method="GET",route="/broken",status="500"} 1.0',
    ):
        assert sample in text
    assert "no-such-route" not in text
    assert "BREW" not in text


def test_a_request_is_logged_with_its_id_and_without_its_query(service: Service) -> None:
    service.client.get("/v1/hello?token=hidden", headers={"x-request-id": "id-1"})
    (line,) = service.lines()
    assert line.pop("timestamp")
    assert line.pop("seconds")
    assert line == {
        "level": "INFO",
        "message": "request",
        "request_id": "id-1",
        "method": "GET",
        "route": "/v1/hello",
        "status": 200,
    }


def test_the_reason_of_a_500_is_in_the_log_only(service: Service) -> None:
    service.client.get("/broken")
    assert [line["message"] for line in service.lines()] == ["request failed", "request"]
    assert "the reason" in str(service.lines()[0]["error"])


def test_a_client_that_does_not_finish_its_headers_is_cut_off(
    service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "HEADERS_TIMEOUT_SECS", 0.1)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    config = Config(
        port=port, metrics_port=1, log_level=logging.INFO, shutdown_delay_secs=0, request_timeout_secs=1
    )
    running = server.new_server(Observe(new_app(lambda: service.ready), service.metrics, 1), config)

    async def answers(*parts: bytes) -> bytes:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        for part in parts:
            writer.write(part)
            await asyncio.sleep(0.2)
        received = await asyncio.wait_for(reader.read(17), 1)
        writer.close()
        return received

    async def scenario() -> tuple[bytes, ...]:
        task = asyncio.create_task(running.serve())
        while not running.started:  # noqa: ASYNC110 # uvicorn has no event for it
            await asyncio.sleep(0.01)
        whole = b"GET /healthz HTTP/1.1\r\nhost: test\r\n\r\n"
        # More than the limit, and no end of the headers.
        long = whole[:-2] + b"x: " + b"a" * server.MAX_HEADERS_BYTES
        # The second request comes after the timeout: an idle connection is not a slow one.
        received = (
            await answers(),
            await answers(whole[:20]),
            await answers(long),
            await answers(whole, whole),
        )
        running.should_exit = True
        await task
        return received

    assert asyncio.run(scenario()) == (b"", b"", b"", b"HTTP/1.1 200 OK\r\n")
