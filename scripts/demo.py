"""Прогон всех сценариев агента через дашборд (nginx) стенда `docker compose up`.

Запуск с хоста, без зависимостей: `python scripts/demo.py [--url http://localhost:8080]`.
Пароль оператора — OPERATOR_PASSWORD из окружения или корневого `.env`. Заявки, которых
сценарий ждёт (`wait_for_approval`), одобряются от имени оператора, как кнопкой в дашборде;
перед `fail_closed` оператор включает сбой bank-mock и после выключает.
Код выхода 1 — хотя бы одна проверка не прошла.
"""

# ruff: noqa: RUF001 — вывод для оператора по-русски
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
POLL_SECONDS = 1.0
RUN_DEADLINE_SECONDS = 600.0
WAIT_TOOL = "wait_for_approval"
# Сбой включает оператор, не агент: у агента нет ключа администратора.
CHAOS = {"fail_closed": "bank"}


def dotenv(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name and not name.startswith("#"):
            values[name.strip()] = value.strip().strip("'\"")
    return values


class Dashboard:
    def __init__(self, url: str, password: str) -> None:
        self._url = url.rstrip("/")
        token = base64.b64encode(f"operator:{password}".encode()).decode()
        self._headers = {"Authorization": f"Basic {token}", "Content-Type": "application/json"}

    def call(self, method: str, path: str, body: object | None = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        # S310: схема — из --url оператора, это его же стенд.
        request = urllib.request.Request(  # noqa: S310
            self._url + path, data=data, method=method, headers=self._headers
        )
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            raw = response.read()
        return json.loads(raw) if raw else None


def waited_intents(run: dict[str, Any]) -> list[str]:
    return [
        str(step["args"]["intent_id"])
        for step in run["steps"]
        if step["kind"] == "tool_call" and step.get("tool") == WAIT_TOOL and step.get("args")
    ]


def run_scenario(dashboard: Dashboard, name: str) -> dict[str, Any]:
    run: dict[str, Any] = dashboard.call(
        "POST", "/agent-api/runs", {"mode": "scenario", "name": name}
    )
    approved: set[str] = set()
    deadline = time.monotonic() + RUN_DEADLINE_SECONDS
    while run["status"] == "running" and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
        run = dashboard.call("GET", f"/agent-api/runs/{run['id']}")
        for intent_id in waited_intents(run):
            if intent_id not in approved:
                approved.add(intent_id)
                try:
                    dashboard.call("POST", f"/api/admin/intents/{intent_id}/approve")
                    print(f"    оператор одобрил заявку {intent_id}")
                except urllib.error.HTTPError as exc:
                    # Уже решена в Telegram, отозвана или истекла — итог покажут проверки.
                    print(f"    заявку {intent_id} одобрить нельзя: HTTP {exc.code}")
    return run


def report(run: dict[str, Any]) -> bool:
    checks = [step for step in run["steps"] if step["kind"] == "check"]
    for step in checks:
        print(f"    [{'+' if step['ok'] else 'x'}] {step['text']}")
    for step in run["steps"]:
        if step["kind"] == "error":
            print(f"    ! {step['text']}")
    passed = sum(1 for step in checks if step["ok"])
    ok = run["status"] == "done" and bool(checks) and passed == len(checks)
    print(f"  {'OK ' if ok else 'FAIL'} {run['name']}: {passed}/{len(checks)}, {run['status']}")
    return ok


def chaos(dashboard: Dashboard, connector: str, mode: str) -> bool:
    try:
        dashboard.call("POST", f"/api/admin/chaos/{connector}", {"mode": mode})
    except urllib.error.HTTPError as exc:
        print(f"    сбой у {connector} не переключён: HTTP {exc.code} (вне DEMO_MODE сбоев нет)")
        return False
    print(f"    оператор {'выключил' if mode == 'none' else 'включил'} сбой у {connector}: {mode}")
    return True


def reset(dashboard: Dashboard) -> None:
    try:
        items = dashboard.call("POST", "/api/admin/reset")["items"]
    except urllib.error.HTTPError as exc:
        print(f"Сброс пропущен: HTTP {exc.code} (вне DEMO_MODE сброса нет)")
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
        names = args.scenarios or [
            s["name"] for s in dashboard.call("GET", "/agent-api/scenarios")["items"]
        ]
        if not args.no_reset:
            reset(dashboard)
        results = []
        skipped = []
        for name in names:
            print(f"\n== {name}")
            connector = CHAOS.get(name)
            if connector is None:
                results.append(report(run_scenario(dashboard, name)))
                continue
            if not chaos(dashboard, connector, "error_500"):
                skipped.append(name)
                continue
            try:
                results.append(report(run_scenario(dashboard, name)))
            finally:
                chaos(dashboard, connector, "none")
    except urllib.error.HTTPError as exc:
        print(f"demo: HTTP {exc.code} {exc.url}", file=sys.stderr)
        return 2
    except urllib.error.URLError as exc:
        print(f"demo: {args.url} is unreachable ({exc.reason}); is the stack up?", file=sys.stderr)
        return 2
    print(f"\nИтого: {sum(results)}/{len(results)} сценариев без замечаний")
    if skipped:
        print(f"Пропущены: {', '.join(skipped)}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
