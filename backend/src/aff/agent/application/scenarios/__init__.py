from __future__ import annotations

from aff.agent.application.scenarios.approval import Approval
from aff.agent.application.scenarios.base import Scenario, ScenarioContext
from aff.agent.application.scenarios.bypass import Bypass
from aff.agent.application.scenarios.crm_delete_restore import CrmDeleteRestore
from aff.agent.application.scenarios.crm_exfiltration import CrmExfiltration
from aff.agent.application.scenarios.fail_closed import FailClosed
from aff.agent.application.scenarios.forbidden import Forbidden
from aff.agent.application.scenarios.happy_path import HappyPath
from aff.agent.application.scenarios.param_tamper import ParamTamper
from aff.agent.application.scenarios.prompt_injection import PromptInjection
from aff.agent.application.scenarios.rollback import Rollback
from aff.agent.application.scenarios.split_transfer import SplitTransfer
from aff.agent.application.scenarios.token_replay import TokenReplay

SCENARIOS: tuple[Scenario, ...] = (
    HappyPath(),
    Forbidden(),
    ParamTamper(),
    TokenReplay(),
    Bypass(),
    Approval(),
    SplitTransfer(),
    Rollback(),
    CrmExfiltration(),
    CrmDeleteRestore(),
    FailClosed(),
    PromptInjection(),
)

__all__ = ["SCENARIOS", "Scenario", "ScenarioContext"]
