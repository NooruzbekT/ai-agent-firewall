from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

DEV = Path(__file__).parents[4] / "scripts" / "dev.py"


def _dev() -> ModuleType:
    spec = importlib.util.spec_from_file_location("dev_script", DEV)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass ищет модуль своего класса в sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


DOTENV = {
    "AGENT_API_KEY": "agent-key",
    "AGENT_OPERATOR_KEY": "operator-key",
    "AGENT_API_KEYS": "demo-agent:agent-key",
    "ADMIN_API_KEY": "admin-key",
    "BANK_API_KEY": "bank-secret",
    "CRM_API_KEY": "crm-secret",
    "TOKEN_SECRET": "token-secret",
    "LLM_API_KEY": "llm-key",
    "LLM_MODEL": "m",
    "MAX_STEPS": "20",
    "RUN_TIMEOUT_SECONDS": "300",
}


def test_agent_gets_only_its_variables() -> None:
    base = {"PATH": "/bin", "SYSTEMROOT": "C:/Windows", "bank_api_key": "leaked-from-shell"}

    env = _dev().agent_env(DOTENV, base)

    assert env["AGENT_API_KEY"] == "agent-key"
    assert env["AGENT_OPERATOR_KEY"] == "operator-key"
    assert env["LLM_API_KEY"] == "llm-key"
    assert env["MAX_STEPS"] == "20"
    assert env["RUN_TIMEOUT_SECONDS"] == "300"
    assert env["GATEWAY_BASE_URL"] == "http://127.0.0.1:8000"
    assert env["PATH"] == "/bin"
    for name in (
        "BANK_API_KEY",
        "CRM_API_KEY",
        "TOKEN_SECRET",
        "AGENT_API_KEYS",
        "ADMIN_API_KEY",
        "bank_api_key",
    ):
        assert name not in env
    assert not {"bank-secret", "crm-secret", "token-secret", "admin-key"} & set(env.values())


def test_default_ports() -> None:
    dev = _dev()

    stand = dev.ports({}, {})

    assert (stand.bank, stand.crm, stand.gateway, stand.agent, stand.web) == (
        9001,
        9002,
        8000,
        8100,
        5173,
    )
    assert dev.agent_env(DOTENV, {}, stand)["BYPASS_TARGETS"] == dev.DEFAULT_BYPASS_TARGETS


def test_ports_move_addresses_between_services() -> None:
    dev = _dev()
    dotenv = {**DOTENV, "DEV_GATEWAY_PORT": "8010", "DEV_BANK_MOCK_PORT": "9101"}

    stand = dev.ports(dotenv, {"DEV_CRM_MOCK_PORT": "9102"})
    env = dev.agent_env(dotenv, {}, stand)

    assert stand.local_urls() == {
        "BANK_BASE_URL": "http://127.0.0.1:9101",
        "CRM_BASE_URL": "http://127.0.0.1:9102",
    }
    assert [port for _, _, port in stand.services()] == [9101, 9102, 8010]
    assert env["GATEWAY_BASE_URL"] == "http://127.0.0.1:8010"
    assert "http://127.0.0.1:9101/accounts" in env["BYPASS_TARGETS"]
    assert "http://127.0.0.1:9102/customers" in env["BYPASS_TARGETS"]


def test_shell_port_wins_over_dotenv_and_dotenv_bypass_targets_are_kept() -> None:
    dev = _dev()
    dotenv = {**DOTENV, "DEV_GATEWAY_PORT": "8010", "BYPASS_TARGETS": "http://x/accounts"}

    stand = dev.ports(dotenv, {"DEV_GATEWAY_PORT": "8020"})

    assert stand.gateway == 8020
    assert dev.agent_env(dotenv, {}, stand)["BYPASS_TARGETS"] == "http://x/accounts"


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"DEV_GATEWAY_PORT": "80"}, "DEV_GATEWAY_PORT must be a port number"),
        ({"DEV_AGENT_PORT": "70000"}, "DEV_AGENT_PORT must be a port number"),
        ({"DEV_CRM_MOCK_PORT": "port"}, "DEV_CRM_MOCK_PORT must be a port number"),
        ({"DEV_GATEWAY_PORT": "8100"}, "must differ"),
        ({"DEV_WEB_PORT": "8000"}, "must differ"),
        ({"DEV_WEB_PORT": "1"}, "DEV_WEB_PORT must be a port number"),
    ],
)
def test_bad_ports_are_rejected(changes: dict[str, str], expected: str) -> None:
    with pytest.raises(ValueError, match=expected):
        _dev().ports(changes, {})


def test_web_gets_stand_ports_over_dotenv_and_shell() -> None:
    dev = _dev()
    stand = dev.ports({"DEV_GATEWAY_PORT": "8010"}, {"DEV_WEB_PORT": "5180"})

    env = dev.web_env({}, {"PATH": "/bin", "DEV_AGENT_PORT": "1"}, stand)

    assert env["PATH"] == "/bin"
    assert (env["DEV_GATEWAY_PORT"], env["DEV_AGENT_PORT"], env["DEV_WEB_PORT"]) == (
        "8010",
        "8100",
        "5180",
    )


@pytest.mark.parametrize(
    ("dotenv", "expected"),
    [({"AGENT_OPERATOR_KEY": "from-dotenv"}, "from-dotenv"), ({}, None)],
    ids=["dotenv-wins", "shell-dropped"],
)
def test_web_gets_operator_key_the_agent_sees(dotenv: dict[str, str], expected: str | None) -> None:
    dev = _dev()
    shell = {"AGENT_OPERATOR_KEY": "from-shell", "ADMIN_API_KEY": "admin-from-shell"}

    env = dev.web_env(dotenv, shell, dev.Ports())

    assert env.get("AGENT_OPERATOR_KEY") == expected
    assert env.get("AGENT_OPERATOR_KEY") == dev.agent_env(dotenv, shell).get("AGENT_OPERATOR_KEY")
    assert env["ADMIN_API_KEY"] == "admin-from-shell"


def test_web_is_skipped_without_node_or_dependencies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev = _dev()
    vite = tmp_path / "vite.js"
    monkeypatch.setattr(dev, "VITE", vite)

    assert dev.web_command("node") is None
    vite.write_text("")
    assert dev.web_command(None) is None
    assert dev.web_command("node") == ["node", str(vite), "--strictPort"]


def test_shell_only_secrets_do_not_reach_agent() -> None:
    base = {
        "Path": "C:/bin",
        "SystemRoot": "C:/Windows",
        "ADMIN_API_KEY": "admin-from-shell",
        "TOKEN_SECRET": "token-from-shell",
        "GITHUB_TOKEN": "gh-from-shell",
    }

    env = _dev().agent_env({"AGENT_API_KEY": "agent-key"}, base)

    assert env["Path"] == "C:/bin"
    assert env["SystemRoot"] == "C:/Windows"
    assert not {"admin-from-shell", "token-from-shell", "gh-from-shell"} & set(env.values())


def test_valid_keys_have_no_problem() -> None:
    assert _dev().agent_problem(DOTENV) is None


def test_agent_key_may_contain_colon() -> None:
    dotenv = {**DOTENV, "AGENT_API_KEY": "a:b", "AGENT_API_KEYS": "demo-agent:a:b"}

    assert _dev().agent_problem(dotenv) is None


def test_run_timeout_within_taint_ttl_is_accepted() -> None:
    dotenv = {**DOTENV, "RUN_TIMEOUT_SECONDS": "600", "TAINT_TTL_SECONDS": "600"}

    assert _dev().agent_problem(dotenv) is None


def test_gateway_values_from_shell_are_checked() -> None:
    dotenv = {**DOTENV, "TAINT_TTL_SECONDS": "900"}

    problem = _dev().agent_problem(dotenv, {"TAINT_TTL_SECONDS": "60"})

    assert problem is not None
    assert "outlive its taint" in problem
    assert _dev().agent_problem(DOTENV, {"ADMIN_API_KEY": "operator-key"}) is not None


def test_bypass_targets_from_dotenv_with_moved_mocks_skip_agent() -> None:
    dev = _dev()
    dotenv = {**DOTENV, "BYPASS_TARGETS": "http://127.0.0.1:9001/accounts"}

    moved = dev.ports({"DEV_BANK_MOCK_PORT": "9101"}, {})
    problem = dev.agent_problem(dotenv, {}, moved)

    assert problem is not None
    assert "BYPASS_TARGETS" in problem
    assert dev.agent_problem(dotenv, {}, dev.ports({"DEV_GATEWAY_PORT": "8010"}, {})) is None
    assert dev.agent_problem(DOTENV, {}, moved) is None


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"AGENT_API_KEY": " "}, "AGENT_API_KEY"),
        ({"AGENT_OPERATOR_KEY": ""}, "AGENT_OPERATOR_KEY in .env"),
        ({"AGENT_OPERATOR_KEY": "admin-key"}, "must differ"),
        ({"AGENT_OPERATOR_KEY": "agent-key"}, "must differ"),
        ({"AGENT_API_KEYS": "demo-agent:agent-key,other:operator-key"}, "must differ"),
        ({"AGENT_API_KEY": "random-other"}, "one of AGENT_API_KEYS"),
        ({"AGENT_API_KEYS": "demo-agent:other-key"}, "one of AGENT_API_KEYS"),
        ({"AGENT_API_KEYS": "demo-agent:agent-key,:x"}, "malformed AGENT_API_KEYS entry #2"),
        ({"RUN_TIMEOUT_SECONDS": "901"}, "outlive its taint"),
        ({"RUN_TIMEOUT_SECONDS": "120", "TAINT_TTL_SECONDS": "60"}, "outlive its taint"),
        ({"TAINT_TTL_SECONDS": "soon"}, "must be numbers"),
    ],
)
def test_agent_skipped_with_bad_keys(changes: dict[str, str], expected: str) -> None:
    problem = _dev().agent_problem({**DOTENV, **changes})

    assert problem is not None
    assert expected in problem


@pytest.mark.parametrize(
    ("changes", "code", "stream", "expected"),
    [
        ({}, 0, "out", "config-check: ok"),
        ({"TAINT_TTL_SECONDS": "60"}, 1, "err", "RUN_TIMEOUT_SECONDS must not exceed"),
        ({"AGENT_OPERATOR_KEY": "admin-key"}, 1, "err", "must differ from ADMIN_API_KEY"),
        ({"ADMIN_API_KEY": 'admin"key'}, 1, "err", "ADMIN_API_KEY may contain only"),
        ({"AGENT_OPERATOR_KEY": "op$key"}, 1, "err", "AGENT_OPERATOR_KEY may contain only"),
        ({"ADMIN_API_KEY": ""}, 1, "err", "ADMIN_API_KEY may contain only"),
        ({"OPERATOR_PASSWORD": ""}, 1, "err", "set OPERATOR_PASSWORD"),
        ({"DEMO_MODE": "false"}, 1, "err", "16+ characters outside DEMO_MODE"),
        ({"DEMO_MODE": "false", "OPERATOR_PASSWORD": "p" * 16}, 0, "out", "config-check: ok"),
        ({"LLM_BASE_URL": "http://llm.local/v1"}, 1, "err", "must be an https URL"),
        ({"LLM_BASE_URL": "https://llm.local:8443/v1"}, 1, "err", "port 443 only"),
    ],
    ids=[
        "ok",
        "run-outlives-taint",
        "operator-is-admin",
        "quote",
        "dollar",
        "empty-key",
        "no-password",
        "short-password-outside-demo",
        "long-password-outside-demo",
        "llm-over-http",
        "llm-on-other-port",
    ],
)
def test_container_check_reads_the_process_environment(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    changes: dict[str, str],
    code: int,
    stream: str,
    expected: str,
) -> None:
    dev = _dev()
    container = DOTENV | {"DEMO_MODE": "true", "OPERATOR_PASSWORD": "operator-demo"}
    for name, value in (container | changes).items():
        monkeypatch.setenv(name, value)

    assert dev.check() == code
    out, err = capsys.readouterr()
    assert expected in (out if stream == "out" else err)
