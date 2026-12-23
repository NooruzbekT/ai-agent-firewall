from __future__ import annotations

from enum import StrEnum
from typing import ClassVar


class ErrorCode(StrEnum):
    RUN_NOT_FOUND = "run_not_found"
    UNKNOWN_SCENARIO = "unknown_scenario"
    TOO_MANY_RUNS = "too_many_runs"
    LLM_NOT_CONFIGURED = "llm_not_configured"
    UNAUTHORIZED = "unauthorized"


class AgentError(Exception):
    code: ClassVar[ErrorCode]
    default_message: ClassVar[str] = "Agent error"

    def __init__(self, message: str | None = None, details: dict[str, object] | None = None):
        self.message = message or self.default_message
        self.details = details or {}
        super().__init__(self.message)


class RunNotFoundError(AgentError):
    code = ErrorCode.RUN_NOT_FOUND
    default_message = "Run not found"


class UnknownScenarioError(AgentError):
    code = ErrorCode.UNKNOWN_SCENARIO
    default_message = "Unknown scenario"


class TooManyRunsError(AgentError):
    code = ErrorCode.TOO_MANY_RUNS
    default_message = "Too many runs in progress"


class LlmNotConfiguredError(AgentError):
    code = ErrorCode.LLM_NOT_CONFIGURED
    default_message = "LLM_API_KEY is not set: only scenario runs are available"


class UnauthorizedError(AgentError):
    code = ErrorCode.UNAUTHORIZED
    default_message = "Operator key is missing or invalid"
