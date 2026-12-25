from __future__ import annotations

import re
from typing import Any

import pytest
import yaml

from tests.support.scripts import SCRIPTS, load_script

COMPOSE: dict[str, Any] = yaml.safe_load(
    (SCRIPTS.parent / "docker-compose.yml").read_text(encoding="utf-8")
)
SERVICES: dict[str, dict[str, Any]] = COMPOSE["services"]
NGINX = (SCRIPTS.parent / "docker/nginx/default.conf.template").read_text(encoding="utf-8")
PROVIDER = {"LLM_BASE_URL", "LLM_API_KEY"}


def test_agent_gets_only_its_variables() -> None:
    env = SERVICES["agent"]["environment"]
    assert set(env) == {*load_script("dev").AGENT_VARS, "GATEWAY_BASE_URL"}
    assert "env_file" not in SERVICES["agent"]
    assert env["LLM_API_KEY"] == "${LLM_API_KEY:+set-in-egress}"
    assert env["LLM_BASE_URL"] == "http://egress:3128"


def test_only_egress_and_agent_know_about_the_provider() -> None:
    assert SERVICES["egress"]["environment"]["LLM_API_KEY"] == "${LLM_API_KEY:-}"
    assert SERVICES["gateway"]["environment"]["LLM_API_KEY"] == ""


@pytest.mark.parametrize("name", ["OPERATOR_PASSWORD", "AGENT_API_KEY", "AGENT_OPERATOR_KEY"])
def test_gateway_does_not_get_foreign_secrets(name: str) -> None:
    assert SERVICES["gateway"]["environment"][name] == ""


@pytest.mark.parametrize("mock", ["bank-mock", "crm-mock"])
def test_gateway_and_mocks_take_keys_from_the_same_source(mock: str) -> None:
    keys = {
        name: value
        for name, value in SERVICES[mock]["environment"].items()
        if name.endswith(("_API_KEY", "_SECRET"))
    }
    assert len(keys) == 2
    assert keys.items() <= SERVICES["gateway"]["environment"].items()


def _source(value: str) -> str:
    """Переменная и умолчание: `${A:?msg}`, `${A:-}` и `${A}` при пустой A дают одно и то же."""
    return value.split(":?")[0].removesuffix("}").removesuffix(":-")


def test_config_check_sees_the_values_of_the_services() -> None:
    env = SERVICES["config-check"]["environment"]
    # У агента вместо адреса и ключа провайдера — egress и признак ключа.
    substituted = {
        (name, _source(value))
        for service, spec in SERVICES.items()
        if service != "config-check"
        for name, value in spec.get("environment", {}).items()
        if "${" in value and not (service == "agent" and name in PROVIDER)
    } - {("WEB_PORT", "${WEB_PORT:-8080")}
    assert {(name, _source(value)) for name, value in env.items()} == substituted


def test_config_check_has_no_network() -> None:
    assert SERVICES["config-check"]["network_mode"] == "none"


def test_nginx_does_not_trust_agent_answers() -> None:
    agent = NGINX.split("location /agent-api/ {")[1].split("\n    }")[0]
    assert set(re.findall(r"proxy_hide_header (\S+);", agent)) == {
        "Location",
        "Set-Cookie",
        "Clear-Site-Data",
        "Service-Worker-Allowed",
        "X-Content-Type-Options",
    }
    for directive in (
        'proxy_set_header Authorization "";',
        "proxy_ignore_headers X-Accel-Redirect;",
        "proxy_intercept_errors on;",
        "error_page 401 = @agent_401;",
    ):
        assert directive in agent


def test_networks() -> None:
    for name in ("vault", "agents"):
        network = COMPOSE["networks"][name]
        assert network["internal"] is True
        assert network["driver_opts"]["com.docker.network.bridge.inhibit_ipv4"] == "true"
    members = {name: set(service.get("networks", ())) for name, service in SERVICES.items()}
    assert members == {
        "bank-mock": {"vault"},
        "crm-mock": {"vault"},
        "config-check": set(),
        "gateway": {"vault", "agents", "public"},
        "egress": {"agents", "public"},
        "agent": {"agents"},
        "web": {"edge", "agents"},
    }


def test_only_the_dashboard_is_published_and_only_locally() -> None:
    published = {name: service["ports"] for name, service in SERVICES.items() if "ports" in service}
    assert published == {"web": ["127.0.0.1:${WEB_PORT:-8080}:8080"]}


@pytest.mark.parametrize("name", list(SERVICES))
def test_services_are_hardened(name: str) -> None:
    service = SERVICES[name]
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["init"] is True
    assert {"mem_limit", "pids_limit", "logging"} <= set(service)


def test_stack_starts_without_a_registry() -> None:
    assert {service.get("pull_policy") for service in SERVICES.values()} == {"never", None}
    assert "build" in SERVICES["web"]
