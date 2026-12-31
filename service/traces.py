"""Spans, sent to where OTEL_EXPORTER_OTLP_ENDPOINT says, which the platform sets. Without it, as on a
laptop, there are none. The SDK reads the variables OTEL_* itself. A trace is never a reason to fail: what
goes wrong is logged by the SDK, and the app goes on without."""

import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.exporter.otlp.json.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, SpanKind, Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

# How long the last spans may hold up the end of the app.
LAST_SPANS_TIMEOUT_SECS = 1

_TRACER = trace.get_tracer("service")
_TRACE_CONTEXT = TraceContextTextMapPropagator()


def start_traces(endpoint: str | None) -> Callable[[], None]:
    """Returns what sends the last ones."""
    if endpoint is None:
        return lambda: None
    provider = TracerProvider(shutdown_on_exit=False)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)

    def stop() -> None:
        last = threading.Thread(target=provider.shutdown, daemon=True)
        last.start()
        last.join(LAST_SPANS_TIMEOUT_SECS)

    return stop


@contextmanager
def request_span(method: str, headers: Mapping[str, str]) -> Iterator[Span]:
    """The span of a request, which continues the trace of who calls. `end_request` gives it its name."""
    with _TRACER.start_as_current_span(
        method,
        context=_TRACE_CONTEXT.extract(headers),
        kind=SpanKind.SERVER,
        attributes={"http.request.method": method},
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        yield span


def end_request(span: Span, method: str, route: str, status: int) -> None:
    """The path and the query are the client's and can hold secrets: only the template is in a span."""
    span.update_name(f"{method} {route}")
    span.set_attributes({"http.route": route, "http.response.status_code": status})
    if status >= 500:  # noqa: PLR2004
        span.set_status(Status(StatusCode.ERROR))


def trace_id() -> str | None:
    """That of the request that is being served."""
    context = trace.get_current_span().get_span_context()
    return trace.format_trace_id(context.trace_id) if context.is_valid else None
