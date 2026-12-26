"""Локальный стенд без Docker: bank-mock :9001, crm-mock :9002, gateway :8000, agent :8100,
дашборд (Vite) :5173 — если в frontend/ установлены зависимости.

Запуск (из backend/, с его venv): `python ../scripts/dev.py [run|reset]`; `check` — для Compose.
Конфигурация `run` — из `.env` в корне репозитория; порты — `DEV_*_PORT` (оболочка, затем `.env`).
"""

from __future__ import annotations

import contextlib
import difflib
import importlib.util
import io
import itertools
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from aiogram.utils.token import TokenValidationError, validate_token
from dotenv import dotenv_values
from pydantic import ValidationError

from aff.agent.bootstrap.settings import DEFAULT_BYPASS_TARGETS, AgentSettings
from aff.agent.domain.limits import DEFAULT_RUN_TIMEOUT_SECONDS
from aff.gateway.bootstrap.settings import MIN_SECRET, GatewaySettings, parse_agent_keys
from aff.mocks.common.settings import load_settings
from aff.shared.ids import OPERATOR_NAME

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
ENV_FILE = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"
FRONTEND = ROOT / "frontend"
EGRESS = Path(__file__).with_name("egress_proxy.py")
VITE = FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"
DATA = BACKEND / "data"
GRACE_SECONDS = 10
MIN_PORT, MAX_PORT = 1024, 65535


@dataclass(frozen=True, slots=True)
class Ports:
    bank: int = 9001
    crm: int = 9002
    gateway: int = 8000
    agent: int = 8100
    web: int = 5173

    def services(self) -> tuple[tuple[str, str, int], ...]:
        return (
            ("bank-mock", "aff.mocks.bank.app:app", self.bank),
            ("crm-mock", "aff.mocks.crm.app:app", self.crm),
            ("gateway", "aff.gateway.main:app", self.gateway),
        )

    def local_urls(self) -> dict[str, str]:
        # В `.env` могут быть Docker-имена хостов; --env-file у uvicorn эти значения не перекрывает.
        return {
            "BANK_BASE_URL": f"http://127.0.0.1:{self.bank}",
            "CRM_BASE_URL": f"http://127.0.0.1:{self.crm}",
        }

    def mocks_moved(self) -> bool:
        default = Ports()
        return (self.bank, self.crm) != (default.bank, default.crm)

    def bypass_targets(self) -> str:
        return DEFAULT_BYPASS_TARGETS.replace("127.0.0.1:9001", f"127.0.0.1:{self.bank}").replace(
            "127.0.0.1:9002", f"127.0.0.1:{self.crm}"
        )


PORT_VARS = {
    "bank": "DEV_BANK_MOCK_PORT",
    "crm": "DEV_CRM_MOCK_PORT",
    "gateway": "DEV_GATEWAY_PORT",
    "agent": "DEV_AGENT_PORT",
    "web": "DEV_WEB_PORT",
}
# Весь `.env` (--env-file) передал бы агенту ключи целевых систем и администратора.
AGENT_VARS = (
    "AGENT_API_KEY",
    "AGENT_OPERATOR_KEY",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MODEL",
    "LLM_TIMEOUT_SECONDS",
    "GATEWAY_TIMEOUT_SECONDS",
    "MAX_STEPS",
    "APPROVAL_POLL_SECONDS",
    "APPROVAL_WAIT_SECONDS",
    "RUN_TIMEOUT_SECONDS",
    "BYPASS_TARGETS",
    "LOG_LEVEL",
)
# Остальное из оболочки агент не получает: там могут быть секреты. SYSTEMROOT нужен сокетам Python
# на Windows.
OS_VARS = frozenset(
    {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "LANG",
        "LC_ALL",
        "TZ",
        "PYTHONUTF8",
        "PYTHONIOENCODING",
    }
)


def ports(dotenv: dict[str, str | None], base: dict[str, str]) -> Ports:
    chosen: dict[str, int] = {}
    for field, name in PORT_VARS.items():
        raw = (base.get(name) or dotenv.get(name) or "").strip()
        if not raw:
            continue
        if not raw.isdigit() or not MIN_PORT <= int(raw) <= MAX_PORT:
            raise ValueError(f"{name} must be a port number {MIN_PORT}..{MAX_PORT}")
        chosen[field] = int(raw)
    result = Ports(**chosen)
    if len({result.bank, result.crm, result.gateway, result.agent, result.web}) < len(PORT_VARS):
        raise ValueError("DEV_*_PORT values must differ")
    return result


def _start(
    name: str, app: str, port: int, *, env: dict[str, str], env_file: bool = True
) -> subprocess.Popen[bytes]:
    print(f"  {name:<10} http://127.0.0.1:{port}")
    command = [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port)]
    # Прокси нет: иначе uvicorn поверит X-Forwarded-For от локального клиента, и попытку
    # обхода можно приписать любому адресу.
    options = ["--no-proxy-headers"]
    if env_file:
        options += ["--env-file", str(ENV_FILE)]
    return subprocess.Popen([*command, *options], cwd=BACKEND, env=env)


TAINT_TTL_DEFAULT = float(GatewaySettings.model_fields["taint_ttl_seconds"].default)
# Ключи envsubst вписывает в строки "..." конфига nginx: `"`, `$` и `\` его сломали бы. Пароль с
# кавычками, `#` или `$` Compose и scripts/ прочли бы из `.env` по-разному.
PLAIN_VARS = ("ADMIN_API_KEY", "AGENT_OPERATOR_KEY", "OPERATOR_PASSWORD")
PLAIN = re.compile(r"[A-Za-z0-9._~+/=-]+")
MIN_OPERATOR_PASSWORD = 16
# operator — логин OPERATOR_PASSWORD, admin — подпись запросов без имени.
RESERVED_OPERATORS = frozenset({"operator", "admin"})
SECRET_SUFFIXES = ("_KEY", "_KEYS", "_SECRET", "_PASSWORD", "_PASSWORDS")
# Такие имена манифест коннектора может завести сам: сходство с известными ничего не значит.
CONNECTOR_SUFFIXES = ("_API_KEY", "_BASE_URL")
TYPO_SIMILARITY = 0.85


def agent_problem(
    dotenv: dict[str, str | None], base: dict[str, str] | None = None, stand: Ports | None = None
) -> str | None:
    """Почему агента нельзя запустить с этим `.env`; None — можно. Агент берёт свои переменные
    только из `.env`, шлюз — сначала из оболочки (--env-file их не перекрывает)."""
    shell = base or {}
    stand = stand or Ports()

    def gateway_value(name: str) -> str:
        return (shell[name] if name in shell else dotenv.get(name)) or ""

    agent_key = (dotenv.get("AGENT_API_KEY") or "").strip()
    operator_key = (dotenv.get("AGENT_OPERATOR_KEY") or "").strip()
    if not agent_key:
        return "set AGENT_API_KEY in .env (one of AGENT_API_KEYS)"
    if not operator_key:
        return "set AGENT_OPERATOR_KEY in .env (key of the dashboard for the agent API)"
    try:
        gateway_keys = parse_agent_keys(gateway_value("AGENT_API_KEYS"))
    except ValueError as exc:
        return str(exc)
    if agent_key not in gateway_keys:
        return "AGENT_API_KEY must be the key part of one of AGENT_API_KEYS"
    if operator_key in {gateway_value("ADMIN_API_KEY").strip(), *gateway_keys}:
        return "AGENT_OPERATOR_KEY must differ from ADMIN_API_KEY and the agent keys"
    try:
        run_timeout = _seconds(dotenv.get("RUN_TIMEOUT_SECONDS"), DEFAULT_RUN_TIMEOUT_SECONDS)
        taint_ttl = _seconds(gateway_value("TAINT_TTL_SECONDS"), TAINT_TTL_DEFAULT)
    except ValueError:
        return "RUN_TIMEOUT_SECONDS and TAINT_TTL_SECONDS must be numbers"
    # Прочитанная инъекция остаётся в контексте модели весь запуск, поэтому и метка должна дожить
    # до его конца.
    if run_timeout > taint_ttl:
        return (
            "RUN_TIMEOUT_SECONDS must not exceed TAINT_TTL_SECONDS: a run would outlive its taint"
        )
    # Со старыми адресами проба обхода прошла бы впустую: закрытый порт считается блокировкой.
    if stand.mocks_moved() and (dotenv.get("BYPASS_TARGETS") or "").strip():
        return "remove BYPASS_TARGETS from .env when DEV_*_MOCK_PORT is set: dev.py sets it"
    return None


def secret_values(env: Mapping[str, str | None], name: str) -> set[str]:
    raw = (env.get(name) or "").strip()
    if name == "OPERATOR_PASSWORDS":
        values = {entry.partition(":")[2] for entry in raw.split(",")}
    else:
        values = set(parse_agent_keys(raw)) if name == "AGENT_API_KEYS" else {raw}
    return values - {""}


def example_secrets(env: Mapping[str, str | None]) -> list[str]:
    """Имена секретов с общеизвестным значением: любым из секретов `.env.example`."""
    # Через read_text: без файла dotenv_values молча вернул бы пустой набор.
    example = dotenv_values(stream=io.StringIO(ENV_EXAMPLE.read_text(encoding="utf-8")))
    names = [name for name in example if name.endswith(SECRET_SUFFIXES)]
    published = {example[name] for name in names if example[name]}
    return [name for name in names if secret_values(env, name) & published]


def shared_secrets(env: Mapping[str, str | None]) -> list[str]:
    """Пары секретов с одинаковым значением: утечка одного раскрыла бы и другой."""
    # AGENT_API_KEY — всегда один из AGENT_API_KEYS.
    names = sorted(n for n in env if n.endswith(SECRET_SUFFIXES) and n != "AGENT_API_KEY")
    values = {name: secret_values(env, name) for name in names}
    return [f"{a} = {b}" for a, b in itertools.combinations(names, 2) if values[a] & values[b]]


def misspelled(env: Mapping[str, str]) -> list[str]:
    """Неизвестные имена, похожие на известные: опечатку в `.env` иначе никто не заметит."""
    known = {
        *re.findall(r"^(?:# )?([A-Z_]+)=", ENV_EXAMPLE.read_text(encoding="utf-8"), re.MULTILINE),
        *(name.upper() for name in (*GatewaySettings.model_fields, *AgentSettings.model_fields)),
    }
    found = []
    for name in sorted(env.keys() - known):
        if name.endswith(CONNECTOR_SUFFIXES):
            continue
        if similar := difflib.get_close_matches(name, known, n=1, cutoff=TYPO_SIMILARITY):
            found.append(f"{name} (did you mean {similar[0]}?)")
    return found


def operator_passwords(raw: str) -> dict[str, str]:
    """Тот же разбор — в 05-operator-password.sh."""
    passwords: dict[str, str] = {}
    for number, entry in enumerate(raw.split(",") if raw else (), start=1):
        name, _, password = entry.partition(":")
        if not OPERATOR_NAME.fullmatch(name) or not PLAIN.fullmatch(password):
            # Без самой записи: в ней пароль.
            raise ValueError(
                f"malformed OPERATOR_PASSWORDS entry #{number}: expected name:password"
            )
        if name in RESERVED_OPERATORS or name in passwords:
            raise ValueError(f"OPERATOR_PASSWORDS entry #{number}: name is reserved or repeated")
        passwords[name] = password
    return passwords


def example_warning(names: list[str]) -> str:
    return (
        f"values published in .env.example: {', '.join(names)}; fine for a local demo only: "
        "with ADMIN_API_KEY a compromised agent approves its own intents"
    )


def _seconds(raw: str | None, default: float) -> float:
    value = (raw or "").strip()
    return float(value) if value else default


def agent_env(
    dotenv: dict[str, str | None], base: dict[str, str], stand: Ports | None = None
) -> dict[str, str]:
    stand = stand or Ports()
    env = {k: v for k, v in base.items() if k.upper() in OS_VARS}
    # Пустое значение агент заменил бы умолчанием, а BYPASS_TARGETS зависит от портов стенда.
    env.update({k: v for k in AGENT_VARS if (v := dotenv.get(k)) and v.strip()})
    env["GATEWAY_BASE_URL"] = f"http://127.0.0.1:{stand.gateway}"
    env.setdefault("BYPASS_TARGETS", stand.bypass_targets())
    return env


def web_command(node: str | None) -> list[str] | None:
    """Vite запускается через node, а не npm: npm.cmd на Windows спросил бы о прерывании
    пакетного файла на Ctrl+C."""
    if node is None or not VITE.exists():
        return None
    return [node, str(VITE), "--strictPort"]


def web_env(dotenv: dict[str, str | None], base: dict[str, str], stand: Ports) -> dict[str, str]:
    # Vite берёт ключи из корневого `.env`, но оболочка у него главнее, а агент читает ключ
    # оператора только из `.env`: с ключом из оболочки прокси получал бы 401.
    env = {k: v for k, v in base.items() if k != "AGENT_OPERATOR_KEY"}
    if (operator_key := dotenv.get("AGENT_OPERATOR_KEY")) is not None:
        env["AGENT_OPERATOR_KEY"] = operator_key
    env.update(
        {
            "DEV_GATEWAY_PORT": str(stand.gateway),
            "DEV_AGENT_PORT": str(stand.agent),
            "DEV_WEB_PORT": str(stand.web),
        }
    )
    return env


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
    dotenv = dotenv_values(ENV_FILE)
    shell = dict(os.environ)
    try:
        stand = ports(dotenv, shell)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("Starting (Ctrl+C to stop):")
    service_env = {**shell, **stand.local_urls()}
    processes = [_start(*service, env=service_env) for service in stand.services()]
    problem = agent_problem(dotenv, shell, stand)
    if problem is not None:
        print(f"  agent      skipped: {problem}")
    else:
        if names := example_secrets({**dotenv, **shell}):
            print(f"  warning    {example_warning(names)}", file=sys.stderr)
        processes.append(
            _start(
                "agent",
                "aff.agent.main:app",
                stand.agent,
                env=agent_env(dotenv, shell, stand),
                env_file=False,
            )
        )
    command = web_command(shutil.which("node"))
    if command is None:
        print("  web        skipped: run `npm ci` in frontend/ (needs Node.js)")
    else:
        print(f"  web        http://127.0.0.1:{stand.web}")
        processes.append(subprocess.Popen(command, cwd=FRONTEND, env=web_env(dotenv, shell, stand)))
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


def _egress_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("egress_proxy", EGRESS)
    if spec is None or spec.loader is None:
        raise ImportError(EGRESS)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _settings_problem(error: ValidationError) -> str:
    problems = []
    for item in error.errors(include_url=False, include_context=False, include_input=False):
        names = [str(part).upper() for part in item["loc"]]
        problems.append(": ".join([*names, item["msg"].removeprefix("Value error, ")]))
    return "; ".join(problems)


def container_problem(env: dict[str, str]) -> str | None:
    """Правила `agent_problem`, настройки сервисов и требования nginx и egress в Compose;
    None — можно стартовать. Классы настроек читают окружение процесса, а не `env`."""
    problem = agent_problem(dict(env))
    if problem is not None:
        return problem
    try:
        gateway = GatewaySettings()  # type: ignore[call-arg]
        AgentSettings()  # type: ignore[call-arg]
    except ValidationError as exc:
        return _settings_problem(exc)
    if token := gateway.telegram_bot_token.get_secret_value():
        try:
            validate_token(token)
        except TokenValidationError:
            return "TELEGRAM_BOT_TOKEN is malformed: copy it from @BotFather or leave it empty"
    # Порт 0 Docker заменил бы случайным, а nginx пускает только Host с WEB_PORT.
    web_port = env.get("WEB_PORT", "")
    if web_port and not (web_port.isdecimal() and 1 <= int(web_port) <= MAX_PORT):
        return f"WEB_PORT must be a port number 1..{MAX_PORT}"
    for name in PLAIN_VARS:
        if not PLAIN.fullmatch(env.get(name, "")):
            return f"{name} must be set and contain only letters, digits and ._~+/=-"
    try:
        named = operator_passwords(env.get("OPERATOR_PASSWORDS", ""))
    except ValueError as exc:
        return str(exc)
    # С общим паролем один оператор решал бы под именем другого.
    if len({env["OPERATOR_PASSWORD"], *named.values()}) <= len(named):
        return "OPERATOR_PASSWORD and the passwords in OPERATOR_PASSWORDS must differ"
    if not gateway.demo_mode:
        if names := example_secrets(env):
            return f"DEMO_MODE=false needs own values, not .env.example ones: {', '.join(names)}"
        if len(env["OPERATOR_PASSWORD"]) < MIN_OPERATOR_PASSWORD:
            return f"DEMO_MODE=false needs OPERATOR_PASSWORD of {MIN_OPERATOR_PASSWORD}+ characters"
        if any(len(password) < MIN_OPERATOR_PASSWORD for password in named.values()):
            return (
                f"DEMO_MODE=false needs OPERATOR_PASSWORDS of {MIN_OPERATOR_PASSWORD}+ characters"
            )
        for name in ("AGENT_OPERATOR_KEY", "BANK_API_KEY", "CRM_API_KEY"):
            if len(env.get(name, "")) < MIN_SECRET:
                return f"DEMO_MODE=false needs {name} of {MIN_SECRET}+ characters"
        if pairs := shared_secrets(env):
            return f"DEMO_MODE=false needs different secrets, now equal: {', '.join(pairs)}"
    try:
        # Моки читают настройки при запросе, а не при старте: без проверки стенд был бы «здоров».
        for prefix in ("BANK", "CRM"):
            load_settings(prefix)
        _egress_module().Upstream.from_env(env)
    except ValueError as exc:
        return str(exc)
    return None


def check() -> int:
    """Сервис config-check в Compose: проверяет окружение процесса, а не файл `.env`."""
    env = dict(os.environ)
    problem = container_problem(env)
    if problem is not None:
        print(f"config-check: {problem}", file=sys.stderr)
        return 1
    warnings = [f"unknown variable {name}" for name in misspelled(env)]
    if names := example_secrets(env):
        warnings.append(example_warning(names))
    if pairs := shared_secrets(env):
        warnings.append(f"secrets with the same value: {', '.join(pairs)}")
    for warning in warnings:
        print(f"config-check: warning: {warning}", file=sys.stderr)
    print("config-check: ok")
    return 0


def reset() -> int:
    """Удаляет `backend/data`: базы шлюза и моков, якоря журнала."""
    if not DATA.exists():
        print("Nothing to reset")
        return 0
    try:
        # Занятый файл Windows не переименует, как и не удалит: отказ до первого удаления.
        for path in DATA.rglob("*"):
            if path.is_file():
                path.rename(path)
        shutil.rmtree(DATA)
    except OSError as exc:
        print(f"Cannot delete {DATA} (is the stack still running?): {exc}", file=sys.stderr)
        return 1
    print(f"Deleted {DATA}")
    return 0


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "run"
    actions = {"run": run, "reset": reset, "check": check}
    if command not in actions:
        print(f"usage: dev.py [{'|'.join(actions)}]", file=sys.stderr)
        sys.exit(2)
    sys.exit(actions[command]())
