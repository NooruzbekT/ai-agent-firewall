from __future__ import annotations

import time
from bisect import bisect_left
from collections.abc import Iterable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from aff.gateway.application.metrics import Metric, Sample

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
UNMATCHED = "unmatched"


class RequestDurations:
    """Гистограмма по маршруту и коду ответа. Метка — шаблон маршрута: сырой путь и метод без
    маршрута задаёт клиент, и число рядов стало бы неограниченным."""

    def __init__(self) -> None:
        self._series: dict[tuple[str, str, str], tuple[list[int], list[float]]] = {}

    def observe(self, method: str, route: str, status: int, seconds: float) -> None:
        key = (method, route, str(status))
        counts, total = self._series.setdefault(key, ([0] * (len(BUCKETS) + 1), [0.0]))
        counts[bisect_left(BUCKETS, seconds)] += 1
        total[0] += seconds

    def metric(self) -> Metric:
        samples: list[Sample] = []
        for (method, route, status), (counts, total) in sorted(self._series.items()):
            labels = {"method": method, "route": route, "status": status}
            seen = 0
            for bound, count in zip((*map(str, BUCKETS), "+Inf"), counts, strict=True):
                seen += count
                samples.append(Sample(seen, {**labels, "le": bound}, "_bucket"))
            samples += [Sample(total[0], labels, "_sum"), Sample(seen, labels, "_count")]
        return Metric(
            "aff_http_request_duration_seconds",
            "histogram",
            "Длительность HTTP-запросов",
            tuple(samples),
        )


class RequestDurationMiddleware:
    def __init__(self, app: ASGIApp, durations: RequestDurations) -> None:
        self.app = app
        self.durations = durations

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # Ответ на необработанную ошибку отправляют снаружи этого слоя.
        status = 500

        async def watched(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        started = time.perf_counter()
        try:
            await self.app(scope, receive, watched)
        finally:
            route = getattr(scope.get("route"), "path", None)
            method = scope["method"] if route is not None else UNMATCHED
            elapsed = time.perf_counter() - started
            self.durations.observe(method, route or UNMATCHED, status, elapsed)


def render(metrics: Iterable[Metric]) -> str:
    """Текстовый формат Prometheus 0.0.4."""
    lines: list[str] = []
    for metric in metrics:
        lines += [f"# HELP {metric.name} {metric.help}", f"# TYPE {metric.name} {metric.kind}"]
        for sample in metric.samples:
            labels = ",".join(f'{k}="{_escape(v)}"' for k, v in sample.labels.items())
            suffix = f"{{{labels}}}" if labels else ""
            lines.append(f"{metric.name}{sample.suffix}{suffix} {sample.value:.15g}")
    return "\n".join(lines) + "\n"


def _escape(value: str) -> str:
    return value.replace("\\", r"\\").replace('"', r"\"").replace("\n", r"\n")
