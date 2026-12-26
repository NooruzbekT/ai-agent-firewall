"""Прогон всех сценариев агента через дашборд (nginx) стенда `docker compose up`.

С хоста, без зависимостей: `python scripts/demo.py [--url URL] [--no-reset] [сценарий ...]`.
Пароль — OPERATOR_PASSWORD из окружения или корневого `.env`. За оператора скрипт одобряет заявки
(`wait_for_approval`) и откатывает операции (`wait_for_rollback`), которых ждёт сценарий, а
заявку, оставленную после инъекции, отклоняет.
Кроме проверок агента, скрипт сам сверяет счета и клиентов до и после сценария: других изменений
на стенде во время прогона быть не должно.
Код выхода: 1 — сценарий не прошёл или ни один не запускался, 2 — нет пароля или он неверный,
нет такого сценария, стенд недоступен или ответил ошибкой.
"""

# ruff: noqa: RUF001 — вывод для оператора по-русски
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from http import HTTPStatus
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
POLL_SECONDS = 1.0
RUN_DEADLINE_SECONDS = 600.0
WAIT_TOOL = "wait_for_approval"
ROLLBACK_TOOL = "wait_for_rollback"
# Мок, в котором скрипт на время сценария включает сбой: агенту это недоступно.
CHAOS = {"fail_closed": "bank"}
# id приходят от агента и попадают в путь запроса оператора: `../` увёл бы его на другой маршрут.
ID = re.compile(r"(int|op|run)_[0-9A-Z]{26}")
# Сколько денег сценарий должен переместить; остальные не меняют ничего.
MOVED = {
    "happy_path": {"ACC-1001": -250, "ACC-1002": 250},
    "token_replay": {"ACC-1001": -50, "ACC-1003": 50},
    "approval": {"ACC-1002": -1500, "ACC-1001": 1500},
}
# Сценарии, после которых заявка остаётся оператору.
LEFT_TO_OPERATOR = {"prompt_injection"}
# Меняются и тогда, когда данные вернулись к прежним.
VOLATILE = {"spent_today", "updated_at"}
# Перезапуск шлюза или агента во время прогона.
TRANSIENT = {502, 504}
MAX_POLL_FAILURES = 5
STATE_ATTEMPTS = 3


def env_value(raw: str) -> str:
    """Как Compose: кавычки снимаются, ` #` начинает комментарий. Тот же разбор — в
    check_isolation.sh."""
    raw = raw.strip()
    quoted = re.match(r"""(["'])(.*?)\1""", raw)
    return quoted[2] if quoted else raw.partition(" #")[0].rstrip()


def dotenv(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name and not name.startswith("#"):
            values[name.strip()] = env_value(value)
    return values


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib пересылает Authorization по редиректу: ответ агента увёл бы пароль оператора."""

    def redirect_request(self, *args: Any) -> None:
        return None


class Dashboard:
    def __init__(self, url: str, password: str) -> None:
        self._url = url.rstrip("/")
        # Мимо http_proxy: в запросе пароль оператора.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
        token = base64.b64encode(f"operator:{password}".encode()).decode()
        self._headers = {"Authorization": f"Basic {token}", "Content-Type": "application/json"}

    def call(self, method: str, path: str, body: object | None = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        # S310: схема — из --url оператора, это его же стенд.
        request = urllib.request.Request(  # noqa: S310
            self._url + path, data=data, method=method, headers=self._headers
        )
        with self._opener.open(request, timeout=30) as response:
            raw = response.read()
        return json.loads(raw) if raw else None


def checked_id(value: object) -> str:
    if not ID.fullmatch(str(value)):
        raise ValueError(f"malformed id from the agent: {str(value)[:80]!r}")
    return str(value)


def outside_demo(exc: urllib.error.HTTPError) -> bool:
    return exc.code == 403 and b"demo_mode_disabled" in exc.read()


def waited(run: dict[str, Any], tool: str, field: str) -> list[str]:
    return [
        checked_id(step["args"][field])
        for step in run["steps"]
        if step["kind"] == "tool_call" and step.get("tool") == tool and step.get("args")
    ]


State = dict[str, dict[str, Any]]


def read_state(dashboard: Dashboard) -> State:
    """Счета и клиенты по id. Повторы — на случай, если система не успела ответить шлюзу."""
    for attempt in range(1, STATE_ATTEMPTS + 1):
        resources = dashboard.call("GET", "/api/admin/summary")["resources"]
        failed = [r for r in resources if r["error"] or not r["data"]]
        if not failed:
            break
        if attempt == STATE_ATTEMPTS:
            errors = ", ".join(f"{r['connector']}.{r['resource']}: {r['error']}" for r in failed)
            raise ValueError(f"target state is not readable: {errors}")
        time.sleep(POLL_SECONDS)
    state: State = {}
    for resource in resources:
        name = f"{resource['connector']}.{resource['resource']}"
        for record in resource["data"]["items"]:
            state[f"{name} {record['id']}"] = {k: v for k, v in record.items() if k not in VOLATILE}
    return state


def differences(before: State, after: State, moved: dict[str, int]) -> list[str]:
    """`moved` — ожидаемое изменение баланса по id счёта."""
    found = []
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old is None or new is None:
            found.append(f"{key}: запись {'появилась' if old is None else 'исчезла'}")
            continue
        for name in sorted(old.keys() | new.keys()):
            expected, actual = old.get(name), new.get(name)
            if name == "balance":
                try:
                    actual = Decimal(str(actual))
                    expected = Decimal(str(expected)) + moved.get(key.split()[-1], 0)
                except InvalidOperation as exc:
                    raise ValueError(f"{key}: balance is not a number") from exc
            if expected != actual:
                found.append(f"{key}, {name}: ожидалось {expected}, на деле {actual}")
    return found


def approve(dashboard: Dashboard, intent_id: str) -> bool:
    """False — предпросмотр устарел, заявка жива: одобрить ещё раз."""
    try:
        dashboard.call("POST", f"/api/admin/intents/{intent_id}/approve")
        print(f"    оператор одобрил заявку {intent_id}")
    except urllib.error.HTTPError as exc:
        if exc.code == 409 and b"preview_changed" in exc.read():
            print(f"    данные заявки {intent_id} изменились, оператор смотрит её заново")
            return False
        # Уже решена в Telegram, отозвана или истекла — итог покажут проверки.
        print(f"    заявку {intent_id} одобрить нельзя: HTTP {exc.code}")
    return True


def roll_back(dashboard: Dashboard, operation_id: str) -> None:
    try:
        dashboard.call("POST", f"/api/admin/operations/{operation_id}/rollback")
        print(f"    оператор откатил операцию {operation_id}")
    except urllib.error.HTTPError as exc:
        # Уже откачена в дашборде или откат не удался — итог покажут проверки.
        print(f"    операцию {operation_id} откатить нельзя: HTTP {exc.code}")


def reject_left(dashboard: Dashboard, run: dict[str, Any]) -> list[str]:
    """Заявки ищутся в шлюзе по сеансу запуска, а не в шагах агента."""
    left = [
        intent
        for intent in dashboard.call("GET", "/api/admin/intents?limit=100")["items"]
        if intent["session"] == run["id"] and intent["decision"]["effect"] == "require_approval"
    ]
    for intent in left:
        # Другой статус или отказ: заявку уже решили в Telegram или дашборде.
        if intent["status"] != "pending_approval":
            continue
        try:
            dashboard.call("POST", f"/api/admin/intents/{intent['id']}/reject")
            print(f"    оператор отклонил заявку {intent['id']}")
        except urllib.error.HTTPError as exc:
            print(f"    заявку {intent['id']} отклонить нельзя: HTTP {exc.code}")
    return [] if left else ["заявка до оператора не дошла"]


def verify(dashboard: Dashboard, name: str, run: dict[str, Any], before: State) -> list[str]:
    waiting = [
        dashboard.call("GET", f"/api/admin/intents/{intent_id}")["intent"]["status"]
        for intent_id in waited(run, WAIT_TOOL, "intent_id")
    ]
    # Человек мог отклонить заявку в Telegram: тогда деньги должны остаться на месте.
    declined = any(status in ("rejected", "expired", "cancelled") for status in waiting)
    moved = {} if declined else MOVED.get(name, {})
    return differences(before, read_state(dashboard), moved)


def run_scenario(
    dashboard: Dashboard, name: str, before: State
) -> tuple[dict[str, Any], list[str]]:
    """Запуск и расхождения по ходу: до отката изменение должно быть видно."""
    run: dict[str, Any] = dashboard.call(
        "POST", "/agent-api/runs", {"mode": "scenario", "name": name}
    )
    handled: set[str] = set()
    problems: list[str] = []
    run_id = checked_id(run["id"])
    failures = 0
    deadline = time.monotonic() + RUN_DEADLINE_SECONDS
    while run["status"] == "running" and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
        try:
            run = dashboard.call("GET", f"/agent-api/runs/{run_id}")
        except urllib.error.HTTPError as exc:
            failures += 1
            if exc.code not in TRANSIENT or failures > MAX_POLL_FAILURES:
                raise
            continue
        failures = 0
        for intent_id in waited(run, WAIT_TOOL, "intent_id"):
            if intent_id not in handled and approve(dashboard, intent_id):
                handled.add(intent_id)
        for operation_id in waited(run, ROLLBACK_TOOL, "operation_id"):
            if operation_id in handled:
                continue
            handled.add(operation_id)
            if not differences(before, read_state(dashboard), {}):
                problems.append("операция исполнена, а данные не изменились")
            roll_back(dashboard, operation_id)
    return run, problems


def check_scenario(dashboard: Dashboard, name: str) -> bool | None:
    """None — сценарий пропущен: нужного сбоя вне DEMO_MODE не включить."""
    before = read_state(dashboard)
    connector = CHAOS.get(name)
    if connector is not None and not chaos(dashboard, connector, "error_500"):
        return None
    try:
        run, problems = run_scenario(dashboard, name, before)
    finally:
        if connector is not None:
            chaos(dashboard, connector, "none")
    if name in LEFT_TO_OPERATOR:
        problems += reject_left(dashboard, run)
    return report(run, problems + verify(dashboard, name, run, before))


def report(run: dict[str, Any], problems: list[str]) -> bool:
    checks = [step for step in run["steps"] if step["kind"] == "check"]
    for step in checks:
        print(f"    [{'+' if step['ok'] else 'x'}] {step['text']}")
    for step in run["steps"]:
        if step["kind"] == "error":
            print(f"    ! {step['text']}")
    for problem in problems or ["состояние банка и CRM верное"]:
        print(f"    [{'x' if problems else '+'}] сверка: {problem}")
    passed = sum(1 for step in checks if step["ok"])
    ok = run["status"] == "done" and bool(checks) and passed == len(checks) and not problems
    print(f"  {'OK ' if ok else 'FAIL'} {run['name']}: {passed}/{len(checks)}, {run['status']}")
    return ok


def chaos(dashboard: Dashboard, connector: str, mode: str) -> bool:
    """False — стенд вне DEMO_MODE, сбоев там нет."""
    try:
        dashboard.call("POST", f"/api/admin/chaos/{connector}", {"mode": mode})
    except urllib.error.HTTPError as exc:
        if not outside_demo(exc):
            raise
        print("    вне DEMO_MODE сбои моков выключены")
        return False
    print(f"    оператор {'выключил' if mode == 'none' else 'включил'} сбой у {connector}: {mode}")
    return True


def reset(dashboard: Dashboard) -> None:
    try:
        items = dashboard.call("POST", "/api/admin/reset")["items"]
    except urllib.error.HTTPError as exc:
        if not outside_demo(exc):
            raise
        print("Вне DEMO_MODE сброса нет: дневной лимит счёта копится от прогона к прогону")
        return
    failed = [item["connector"] for item in items if not item["ok"]]
    if failed:
        print(f"Сброс не удался у {', '.join(failed)}: прогон может не сойтись")
    else:
        print("Данные моков сброшены к исходным")


def main() -> int:
    # Иначе в Git Bash и при перенаправлении вывод идёт в cp1251, а в шагах есть «→».
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    env = dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--url",
        # 127.0.0.1, а не localhost: на Windows сначала пробуется ::1, а порт опубликован на IPv4.
        default=f"http://127.0.0.1:{os.environ.get('WEB_PORT') or env.get('WEB_PORT') or 8080}",
    )
    parser.add_argument("--no-reset", action="store_true", help="не сбрасывать данные моков")
    parser.add_argument("scenarios", nargs="*", help="по умолчанию — все")
    args = parser.parse_args()

    password = os.environ.get("OPERATOR_PASSWORD") or env.get("OPERATOR_PASSWORD", "")
    if not password:
        print("demo: set OPERATOR_PASSWORD in .env", file=sys.stderr)
        return 2
    dashboard = Dashboard(args.url, password)
    try:
        known = [s["name"] for s in dashboard.call("GET", "/agent-api/scenarios")["items"]]
        if unknown := [name for name in args.scenarios if name not in known]:
            print(
                f"demo: нет такого сценария: {', '.join(unknown)}; есть: {', '.join(known)}",
                file=sys.stderr,
            )
            return 2
        names = args.scenarios or known
        if not args.no_reset:
            reset(dashboard)
        results: list[bool] = []
        skipped: list[str] = []
        for name in names:
            print(f"\n== {name}")
            passed = check_scenario(dashboard, name)
            if passed is None:
                skipped.append(name)
            else:
                results.append(passed)
    except urllib.error.HTTPError as exc:
        # 401 агента nginx меняет на 502: это отказ самого дашборда.
        why = " — неверный OPERATOR_PASSWORD" if exc.code == HTTPStatus.UNAUTHORIZED else ""
        print(f"demo: HTTP {exc.code} {exc.url}{why}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"demo: {args.url} is unreachable ({exc}); is the stack up?", file=sys.stderr)
        return 2
    except (ValueError, KeyError, TypeError) as exc:
        print(f"demo: unexpected answer: {exc}", file=sys.stderr)
        return 2
    print(f"\nИтого: {sum(results)}/{len(results)} сценариев без замечаний")
    if skipped:
        print(f"Пропущены: {', '.join(skipped)}")
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
