"""Локальный стенд без Docker: bank-mock :9001, crm-mock :9002, gateway :8000.

Запуск (из backend/, с его venv): `python ../scripts/dev.py [run|reset]`.
Конфигурация — из `.env` в корне репозитория.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
ENV_FILE = ROOT / ".env"
DATA = BACKEND / "data"
SERVICES = (
    ("bank-mock", "aff.mocks.bank.app:app", 9001),
    ("crm-mock", "aff.mocks.crm.app:app", 9002),
    ("gateway", "aff.gateway.main:app", 8000),
)


# В `.env` могут быть Docker-имена хостов; --env-file у uvicorn эти значения не перекрывает.
LOCAL_URLS = {
    "BANK_BASE_URL": "http://127.0.0.1:9001",
    "CRM_BASE_URL": "http://127.0.0.1:9002",
}
GRACE_SECONDS = 10


def _start(name: str, app: str, port: int) -> subprocess.Popen[bytes]:
    print(f"  {name:<10} http://127.0.0.1:{port}")
    command = [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port)]
    # Прокси нет: иначе uvicorn поверит X-Forwarded-For от локального клиента, и попытку
    # обхода можно приписать любому адресу.
    options = ["--env-file", str(ENV_FILE), "--no-proxy-headers"]
    return subprocess.Popen(
        [*command, *options], cwd=BACKEND, env={**os.environ, **LOCAL_URLS}
    )


def _wait(processes: list[subprocess.Popen[bytes]], seconds: float) -> None:
    deadline = time.monotonic() + seconds
    for process in processes:
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=max(deadline - time.monotonic(), 0.1))


def _stop(processes: list[subprocess.Popen[bytes]], *, interrupted: bool) -> None:
    """Ctrl+C доходит и до дочерних процессов: сначала они завершаются сами (шлюз дочищает
    очередь Telegram), и только потом terminate и kill."""
    try:
        if interrupted:
            _wait(processes, GRACE_SECONDS)
        for process in processes:
            if process.poll() is None:
                process.terminate()
        _wait(processes, GRACE_SECONDS)
    except KeyboardInterrupt:
        pass
    for process in processes:
        if process.poll() is None:
            process.kill()


def run() -> int:
    if not ENV_FILE.exists():
        print(f"{ENV_FILE} not found: copy .env.example to .env first", file=sys.stderr)
        return 1
    print("Starting (Ctrl+C to stop):")
    processes = [_start(*service) for service in SERVICES]
    try:
        while all(p.poll() is None for p in processes):
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("Stopping...")
        _stop(processes, interrupted=True)
        return 0
    print("A service exited, stopping the rest", file=sys.stderr)
    _stop(processes, interrupted=False)
    return 1


def reset() -> int:
    """Удаляет локальные файлы SQLite: история шлюза и состояние моков начинаются с нуля."""
    if not DATA.exists():
        print("Nothing to reset")
        return 0
    try:
        shutil.rmtree(DATA)
    except OSError as exc:
        print(f"Cannot delete {DATA} (is the stack still running?): {exc}", file=sys.stderr)
        return 1
    print(f"Deleted {DATA}")
    return 0


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "run"
    actions = {"run": run, "reset": reset}
    if command not in actions:
        print(f"usage: dev.py [{'|'.join(actions)}]", file=sys.stderr)
        sys.exit(2)
    sys.exit(actions[command]())
