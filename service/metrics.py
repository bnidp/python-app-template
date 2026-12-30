"""Metrics, served on METRICS_PORT only: the port http never serves them, so they are not reachable through
the Gateway. Register the app's own ones in the same registry."""

from dataclasses import dataclass

from prometheus_client import (
    CollectorRegistry,
    Counter,
    GCCollector,
    Histogram,
    PlatformCollector,
    ProcessCollector,
    disable_created_metrics,
)

_LABELS = ("method", "route", "status")
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


@dataclass(frozen=True, slots=True)
class Metrics:
    registry: CollectorRegistry
    requests: Counter
    duration: Histogram

    def count(self, method: str, route: str, status: int, seconds: float) -> None:
        """Takes the route template, never the path: a client must not be able to make up label values."""
        labels = (method, route, str(status))
        self.requests.labels(*labels).inc()
        self.duration.labels(*labels).observe(seconds)


def new_metrics() -> Metrics:
    disable_created_metrics()  # type: ignore[no-untyped-call]
    registry = CollectorRegistry()
    ProcessCollector(registry=registry)
    PlatformCollector(registry=registry)
    GCCollector(registry=registry)
    return Metrics(
        registry=registry,
        requests=Counter("http_requests_total", "Answered requests.", _LABELS, registry=registry),
        duration=Histogram(
            "http_request_duration_seconds",
            "Time to answer a request.",
            _LABELS,
            registry=registry,
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
        ),
    )


def method_label(method: str) -> str:
    """HTTP allows any word as a method."""
    return method if method in _METHODS else "other"
