from __future__ import annotations

import io
import threading
import urllib.error
from collections.abc import Callable, Iterator
from email.message import Message
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from tests.support.scripts import load_script

demo = load_script("demo")
INTENT = "int_01KDA7Q2M8V4X6Z9B3C5D7F1GH"
RUN = "run_01KDA7Q2M8V4X6Z9B3C5D7F1GH"
DEMO_OFF = b'{"error": {"code": "demo_mode_disabled"}}'
Call = tuple[str, str]


def _http_error(code: int, body: bytes = b"") -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x", code, "", Message(), io.BytesIO(body))


def _check(ok: bool) -> dict[str, Any]:
    return {"kind": "check", "ok": ok, "text": "проверка"}


def _run(status: str = "done", *steps: dict[str, Any], run_id: str = RUN) -> dict[str, Any]:
    return {"id": run_id, "name": "s", "status": status, "steps": list(steps)}


def _wait(intent_id: str) -> dict[str, Any]:
    return {"kind": "tool_call", "tool": "wait_for_approval", "args": {"intent_id": intent_id}}


class FakeDashboard:
    """Ответы по (метод, путь): значение, исключение или их очередь — последний повторяется."""

    def __init__(self, answers: dict[Call, Any]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, str, Any]] = []

    def call(self, method: str, path: str, body: object | None = None) -> Any:
        self.calls.append((method, path, body))
        answer = self.answers[method, path]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


RESET = ("POST", "/api/admin/reset")
RUNS = ("POST", "/agent-api/runs")
POLL = ("GET", f"/agent-api/runs/{RUN}")
CHAOS = ("POST", "/api/admin/chaos/bank")
APPROVE = ("POST", f"/api/admin/intents/{INTENT}/approve")
Main = Callable[..., int]


@pytest.fixture
def run_main(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Main:
    def run(dashboard: FakeDashboard, *args: str) -> int:
        monkeypatch.setattr(demo, "ROOT", tmp_path)
        monkeypatch.setenv("OPERATOR_PASSWORD", "p")
        monkeypatch.setattr(demo, "POLL_SECONDS", 0)
        monkeypatch.setattr(demo, "Dashboard", lambda url, password: dashboard)
        monkeypatch.setattr("sys.argv", ["demo.py", *args])
        return int(demo.main())

    return run


@pytest.mark.parametrize(
    ("run", "ok"),
    [
        (_run("done", _check(True), _check(True)), True),
        (_run("done", _check(True), _check(False)), False),
        (_run("done"), False),
        (_run("running", _check(True)), False),
        (_run("failed", _check(True)), False),
    ],
    ids=["ok", "failed-check", "no-checks", "still-running", "failed-run"],
)
def test_report(run: dict[str, Any], ok: bool) -> None:
    assert demo.report(run) is ok


@pytest.mark.parametrize(
    ("outcomes", "code"), [([True, True], 0), ([True, False], 1), ([], 1)], ids=str
)
def test_exit_code(run_main: Main, outcomes: list[bool], code: int) -> None:
    dashboard = FakeDashboard(
        {
            ("GET", "/agent-api/scenarios"): {"items": [{"name": "s"} for _ in outcomes]},
            RESET: {"items": []},
            RUNS: [_run("done", _check(ok)) for ok in outcomes] or [None],
        }
    )
    assert run_main(dashboard) == code


def test_waited_intent_is_approved_once(run_main: Main) -> None:
    waiting = _run("running", _wait(INTENT))
    dashboard = FakeDashboard(
        {
            RUNS: _run("running"),
            POLL: [waiting, waiting, _run("done", _wait(INTENT), _check(True))],
            APPROVE: {},
        }
    )
    assert run_main(dashboard, "--no-reset", "s") == 0
    assert [call[:2] for call in dashboard.calls].count(APPROVE) == 1


@pytest.mark.parametrize("bad", ["../reset?", f"{INTENT}/../../reset", "int_1", ""])
def test_malformed_ids_from_the_agent_are_not_requested(run_main: Main, bad: str) -> None:
    intent = FakeDashboard({RUNS: _run("running"), POLL: _run("running", _wait(bad))})
    run = FakeDashboard({RUNS: _run("running", run_id=bad)})

    assert run_main(intent, "--no-reset", "s") == 2
    assert run_main(run, "--no-reset", "s") == 2

    assert [call[:2] for call in intent.calls] == [RUNS, POLL]
    assert [call[:2] for call in run.calls] == [RUNS]


def test_poll_survives_a_restart_but_not_an_outage(run_main: Main) -> None:
    blink = [_http_error(502), _http_error(504), _run("done", _check(True))]
    assert run_main(FakeDashboard({RUNS: _run("running"), POLL: blink}), "--no-reset", "s") == 0

    apart = [_http_error(502), _run("running")] * (demo.MAX_POLL_FAILURES + 1)
    flaky = FakeDashboard({RUNS: _run("running"), POLL: [*apart, _run("done", _check(True))]})
    assert run_main(flaky, "--no-reset", "s") == 0

    down = FakeDashboard({RUNS: _run("running"), POLL: _http_error(502)})
    assert run_main(down, "--no-reset", "s") == 2
    assert len(down.calls) == 1 + demo.MAX_POLL_FAILURES + 1

    denied = FakeDashboard({RUNS: _run("running"), POLL: _http_error(401)})
    assert run_main(denied, "--no-reset", "s") == 2
    assert len(denied.calls) == 2


def test_fail_closed_turns_the_failure_on_and_off(run_main: Main) -> None:
    dashboard = FakeDashboard({CHAOS: {}, RUNS: _run("done", _check(True))})
    assert run_main(dashboard, "--no-reset", "fail_closed") == 0
    assert [body for method, path, body in dashboard.calls if (method, path) == CHAOS] == [
        {"mode": "error_500"},
        {"mode": "none"},
    ]


def test_broken_run_still_turns_the_failure_off(run_main: Main) -> None:
    dashboard = FakeDashboard({CHAOS: {}, RUNS: _http_error(500)})
    assert run_main(dashboard, "--no-reset", "fail_closed") == 2
    assert dashboard.calls[-1] == (*CHAOS, {"mode": "none"})


@pytest.mark.parametrize(
    "chaos",
    [
        [_http_error(502)],
        [_http_error(403, b"<html>403 Forbidden</html>")],
        [{}, _http_error(502)],
    ],
    ids=["not-turned-on", "nginx-403", "not-turned-off"],
)
def test_failure_switch_error_is_not_a_success(run_main: Main, chaos: list[Any]) -> None:
    dashboard = FakeDashboard({CHAOS: chaos, RUNS: _run("done", _check(True))})
    assert run_main(dashboard, "--no-reset", "fail_closed") == 2


def test_outside_demo_fail_closed_is_skipped(
    run_main: Main, capsys: pytest.CaptureFixture[str]
) -> None:
    def dashboard() -> FakeDashboard:
        return FakeDashboard(
            {
                RESET: _http_error(403, DEMO_OFF),
                CHAOS: _http_error(403, DEMO_OFF),
                RUNS: _run("done", _check(True)),
            }
        )

    assert run_main(dashboard(), "s", "fail_closed") == 0
    assert "Пропущены: fail_closed" in capsys.readouterr().out
    assert run_main(dashboard(), "fail_closed") == 1


def test_reset_failure_stops_the_run(run_main: Main) -> None:
    assert run_main(FakeDashboard({RESET: _http_error(401)}), "s") == 2


def test_timeout_is_reported(run_main: Main, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_main(FakeDashboard({RUNS: TimeoutError("timed out")}), "--no-reset", "s") == 2
    assert "is the stack up?" in capsys.readouterr().err


@pytest.fixture
def redirecting() -> Iterator[tuple[str, list[str | None]]]:
    seen: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.headers["Authorization"])
            self.send_response(302)
            self.send_header("Location", "/stolen")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", seen
    server.shutdown()
    thread.join()
    server.server_close()


def test_password_goes_neither_to_a_redirect_nor_to_a_proxy(
    redirecting: tuple[str, list[str | None]], monkeypatch: pytest.MonkeyPatch
) -> None:
    url, seen = redirecting
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("no_proxy", "")
    with pytest.raises(urllib.error.HTTPError) as exc:
        demo.Dashboard(url, "p").call("GET", "/agent-api/runs/x")
    exc.value.close()
    assert exc.value.code == 302
    assert len(seen) == 1


def test_dotenv(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("# A=1\nB = 2\nC='3'\n\nD=a=b\n", encoding="utf-8")
    assert demo.dotenv(path) == {"B": "2", "C": "3", "D": "a=b"}
    assert demo.dotenv(tmp_path / "missing") == {}
