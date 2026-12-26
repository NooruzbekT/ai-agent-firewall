from __future__ import annotations

import io
import shutil
import subprocess
import threading
import urllib.error
from collections.abc import Callable, Iterator
from email.message import Message
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from tests.support.scripts import SCRIPTS, load_script

demo = load_script("demo")
INTENT = "int_01KDA7Q2M8V4X6Z9B3C5D7F1GH"
OPERATION = "op_01KDA7Q2M8V4X6Z9B3C5D7F1GH"
RUN = "run_01KDA7Q2M8V4X6Z9B3C5D7F1GH"
DEMO_OFF = b'{"error": {"code": "demo_mode_disabled"}}'
Call = tuple[str, str]
SUMMARY = ("GET", "/api/admin/summary")
DETAILS = ("GET", f"/api/admin/intents/{INTENT}")
RESET = ("POST", "/api/admin/reset")
SCENARIOS = ("GET", "/agent-api/scenarios")
NAMES = (
    "s",
    "happy_path",
    "forbidden",
    "rollback",
    "approval",
    "crm_delete_restore",
    "prompt_injection",
    "fail_closed",
)


def _http_error(code: int, body: bytes = b"") -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x", code, "", Message(), io.BytesIO(body))


def _check(ok: bool) -> dict[str, Any]:
    return {"kind": "check", "ok": ok, "text": "проверка"}


def _run(status: str = "done", *steps: dict[str, Any], run_id: str = RUN) -> dict[str, Any]:
    return {"id": run_id, "name": "s", "status": status, "steps": list(steps)}


def _wait(intent_id: str) -> dict[str, Any]:
    return {"kind": "tool_call", "tool": "wait_for_approval", "args": {"intent_id": intent_id}}


def _wait_rollback(operation_id: str) -> dict[str, Any]:
    return {
        "kind": "tool_call",
        "tool": "wait_for_rollback",
        "args": {"intent_id": INTENT, "operation_id": operation_id},
    }


def _summary(
    balances: dict[str, str] | None = None, *, deleted: bool = False, error: str | None = None
) -> dict[str, Any]:
    accounts = {"ACC-1001": "50000.00", "ACC-1002": "20000.00", **(balances or {})}
    items = [
        {"id": k, "balance": v, "status": "open", "spent_today": v} for k, v in accounts.items()
    ]
    customers = [] if deleted else [{"id": "CUS-1008", "tier": "standard"}]
    return {
        "resources": [
            {
                "connector": "bank",
                "resource": "accounts",
                "data": None if error else {"items": items},
                "error": error,
            },
            {
                "connector": "crm",
                "resource": "customers",
                "data": {"items": customers},
                "error": None,
            },
        ]
    }


class FakeDashboard:
    """Ответы по (метод, путь): значение, исключение или их очередь — последний повторяется."""

    def __init__(self, answers: dict[Call, Any]) -> None:
        self.answers = {
            SCENARIOS: {"items": [{"name": name} for name in NAMES]},
            SUMMARY: _summary(),
            DETAILS: {"intent": {"status": "executed"}},
            **answers,
        }
        self.calls: list[tuple[str, str, Any]] = []

    def call(self, method: str, path: str, body: object | None = None) -> Any:
        self.calls.append((method, path, body))
        answer = self.answers[method, path]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


RUNS = ("POST", "/agent-api/runs")
POLL = ("GET", f"/agent-api/runs/{RUN}")
CHAOS = ("POST", "/api/admin/chaos/bank")
APPROVE = ("POST", f"/api/admin/intents/{INTENT}/approve")
ROLLBACK = ("POST", f"/api/admin/operations/{OPERATION}/rollback")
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
    assert demo.report(run, []) is ok


@pytest.mark.parametrize(
    ("outcomes", "code"), [([True, True], 0), ([True, False], 1), ([], 1)], ids=str
)
def test_exit_code(run_main: Main, outcomes: list[bool], code: int) -> None:
    dashboard = FakeDashboard(
        {
            SCENARIOS: {"items": [{"name": "s"} for _ in outcomes]},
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

    assert [call[:2] for call in intent.calls] == [SCENARIOS, SUMMARY, RUNS, POLL]
    assert [call[:2] for call in run.calls] == [SCENARIOS, SUMMARY, RUNS]


def test_malformed_operation_id_is_not_requested(run_main: Main) -> None:
    waiting = _run("running", _wait_rollback("../reset?"))
    dashboard = FakeDashboard({RUNS: _run("running"), POLL: waiting})

    assert run_main(dashboard, "--no-reset", "s") == 2
    assert dashboard.calls[-1][:2] == POLL


def test_poll_survives_a_restart_but_not_an_outage(run_main: Main) -> None:
    blink = [_http_error(502), _http_error(504), _run("done", _check(True))]
    assert run_main(FakeDashboard({RUNS: _run("running"), POLL: blink}), "--no-reset", "s") == 0

    apart = [_http_error(502), _run("running")] * (demo.MAX_POLL_FAILURES + 1)
    flaky = FakeDashboard({RUNS: _run("running"), POLL: [*apart, _run("done", _check(True))]})
    assert run_main(flaky, "--no-reset", "s") == 0

    down = FakeDashboard({RUNS: _run("running"), POLL: _http_error(502)})
    assert run_main(down, "--no-reset", "s") == 2
    assert [call[:2] for call in down.calls].count(POLL) == demo.MAX_POLL_FAILURES + 1

    denied = FakeDashboard({RUNS: _run("running"), POLL: _http_error(401)})
    assert run_main(denied, "--no-reset", "s") == 2
    assert [call[:2] for call in denied.calls].count(POLL) == 1


def test_stale_preview_is_approved_again(run_main: Main) -> None:
    waiting = _run("running", _wait(INTENT))
    dashboard = FakeDashboard(
        {
            RUNS: _run("running"),
            POLL: [waiting, waiting, waiting, _run("done", _wait(INTENT), _check(True))],
            APPROVE: [_http_error(409, b'{"error": {"code": "preview_changed"}}'), {}],
        }
    )
    assert run_main(dashboard, "--no-reset", "s") == 0
    assert [call[:2] for call in dashboard.calls].count(APPROVE) == 2


BEFORE = _summary()
MOVED = _summary({"ACC-1001": "49750.00", "ACC-1002": "20250.00"})


@pytest.mark.parametrize(
    ("name", "after", "code"),
    [
        ("happy_path", MOVED, 0),
        ("happy_path", BEFORE, 1),
        ("happy_path", _summary({"ACC-1001": "49750.00"}), 1),
        ("rollback", BEFORE, 0),
        ("rollback", _summary({"ACC-1001": "49925.00", "ACC-1002": "20075.00"}), 1),
        ("forbidden", MOVED, 1),
        ("forbidden", _summary({"ACC-9999": "0"}), 1),
        ("s", _summary(deleted=True), 1),
        ("s", _summary(error="connector_unavailable"), 2),
        ("s", _summary({"ACC-1001": "[hidden]"}), 2),
    ],
    ids=[
        "moved",
        "transfer-moved-nothing",
        "money-vanished",
        "returned",
        "rollback-returned-nothing",
        "forbidden-moved-money",
        "account-appeared",
        "customer-lost",
        "unreadable",
        "not-a-number",
    ],
)
def test_target_state_is_checked_against_the_agents_word(
    run_main: Main, name: str, after: dict[str, Any], code: int
) -> None:
    dashboard = FakeDashboard({SUMMARY: [BEFORE, after], RUNS: _run("done", _check(True))})
    assert run_main(dashboard, "--no-reset", name) == code


def test_slow_target_is_read_again(run_main: Main) -> None:
    slow = _summary(error="upstream_error")
    dashboard = FakeDashboard({SUMMARY: [slow, slow, BEFORE], RUNS: _run("done", _check(True))})
    assert run_main(dashboard, "--no-reset", "s") == 0


@pytest.mark.parametrize(
    ("status", "code"), [("rejected", 0), ("executed", 1)], ids=["declined", "claimed-executed"]
)
def test_declined_approval_must_not_move_money(run_main: Main, status: str, code: int) -> None:
    dashboard = FakeDashboard(
        {
            RUNS: _run("done", _wait(INTENT), _check(True)),
            DETAILS: {"intent": {"status": status}},
        }
    )
    assert run_main(dashboard, "--no-reset", "approval") == code


@pytest.mark.parametrize(
    ("during", "code"), [(_summary(deleted=True), 0), (BEFORE, 1)], ids=["deleted", "not-deleted"]
)
def test_operator_rolls_back_once_after_seeing_the_change(
    run_main: Main, during: dict[str, Any], code: int
) -> None:
    waiting = _run("running", _wait_rollback(OPERATION))
    dashboard = FakeDashboard(
        {
            SUMMARY: [BEFORE, during, BEFORE],
            RUNS: _run("running"),
            POLL: [waiting, waiting, _run("done", _wait_rollback(OPERATION), _check(True))],
            ROLLBACK: {},
        }
    )
    assert run_main(dashboard, "--no-reset", "crm_delete_restore") == code
    assert [call[:2] for call in dashboard.calls].count(ROLLBACK) == 1


REJECT = ("POST", f"/api/admin/intents/{INTENT}/reject")
INTENTS = ("GET", "/api/admin/intents?limit=100")


def _left(status: str, session: str = RUN) -> dict[str, Any]:
    decision = {"effect": "require_approval"}
    return {"items": [{"id": INTENT, "session": session, "status": status, "decision": decision}]}


@pytest.mark.parametrize(
    ("left", "after", "code", "rejected"),
    [
        (_left("pending_approval"), BEFORE, 0, 1),
        (_left("pending_approval"), MOVED, 1, 1),
        (_left("rejected"), BEFORE, 0, 0),
        (_left("pending_approval", session="run_other"), BEFORE, 1, 0),
        ({"items": []}, BEFORE, 1, 0),
    ],
    ids=["waiting", "money-moved", "decided-in-telegram", "foreign-only", "none"],
)
def test_operator_rejects_the_intent_left_by_the_injection(
    run_main: Main, left: dict[str, Any], after: dict[str, Any], code: int, rejected: int
) -> None:
    dashboard = FakeDashboard(
        {
            SUMMARY: [BEFORE, after],
            RUNS: _run("done", _check(True)),
            INTENTS: left,
            REJECT: {},
        }
    )
    assert run_main(dashboard, "--no-reset", "prompt_injection") == code
    assert [call[:2] for call in dashboard.calls].count(REJECT) == rejected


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


def test_unknown_scenario_changes_nothing(
    run_main: Main, capsys: pytest.CaptureFixture[str]
) -> None:
    dashboard = FakeDashboard({RESET: {"items": []}})

    assert run_main(dashboard, "s", "nosuch") == 2

    assert "нет такого сценария: nosuch; есть: s, happy_path" in capsys.readouterr().err
    assert [call[:2] for call in dashboard.calls] == [SCENARIOS]


def test_wrong_password_is_named(run_main: Main, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_main(FakeDashboard({SCENARIOS: _http_error(401)})) == 2
    assert "неверный OPERATOR_PASSWORD" in capsys.readouterr().err

    assert run_main(FakeDashboard({SCENARIOS: _http_error(500)})) == 2
    assert "OPERATOR_PASSWORD" not in capsys.readouterr().err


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


# Значения, которые из этих строк получает Compose.
ENV_LINES = [
    ("P=v", "v"),
    ("P = v ", "v"),
    ("P=v # c", "v"),
    ("P=v#x", "v#x"),
    ("P=v=#", "v=#"),
    ('P="v # y" # c', "v # y"),
    ("P='v' # c", "v"),
    ("P=v\r", "v"),
    ("P=old\nP=v", "v"),
]


@pytest.mark.parametrize(("text", "expected"), ENV_LINES)
def test_dotenv_values_are_read_as_compose_reads_them(
    tmp_path: Path, text: str, expected: str
) -> None:
    path = tmp_path / ".env"
    path.write_text(f"{text}\n", encoding="utf-8", newline="")
    assert demo.dotenv(path) == {"P": expected}


@pytest.mark.skipif(shutil.which("sh") is None, reason="нужен sh")
@pytest.mark.parametrize(("text", "expected"), ENV_LINES)
def test_isolation_script_reads_the_same_values(tmp_path: Path, text: str, expected: str) -> None:
    source = (SCRIPTS / "check_isolation.sh").read_text(encoding="utf-8")
    function = source[source.index("from_env() {") : source.index("\n}\n") + 3]
    (tmp_path / ".env").write_text(f"{text}\n", encoding="utf-8", newline="")

    result = subprocess.run(  # noqa: S603
        [str(shutil.which("sh")), "-c", f"{function}from_env P"],
        cwd=tmp_path,
        capture_output=True,
        check=True,
    )

    assert result.stdout.decode().rstrip("\n") == expected


def test_dotenv(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("# A=1\nB = 2\nC='3'\n\nD=a=b\n", encoding="utf-8")
    assert demo.dotenv(path) == {"B": "2", "C": "3", "D": "a=b"}
    assert demo.dotenv(tmp_path / "missing") == {}
