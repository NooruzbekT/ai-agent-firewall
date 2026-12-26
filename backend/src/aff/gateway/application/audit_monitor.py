from __future__ import annotations

from datetime import timedelta

from aff.gateway.application.audit_integrity import AuditIntegrity
from aff.gateway.application.notify import alert_once
from aff.gateway.domain.entities.audit_event import AuditProblem, ChainVerification
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.shared.crypto import fingerprint
from aff.shared.logging import get_logger

_log = get_logger(__name__)
ALERT_KEY = "alert:audit:"
_MESSAGES = {
    AuditProblem.CHAIN: "Журнал нарушен: запись изменена или удалена",
    AuditProblem.ANCHOR: "Журнал нарушен: якорь не совпадает, журнал обрезан или подменён",
    AuditProblem.STATE: "Журнал и база расходятся: строку заявки изменили в обход шлюза",
    AuditProblem.NOT_CONFIRMED: "Проверка журнала не выполнилась: целостность не подтверждена",
}


class AuditMonitor:
    """Фоновая проверка: новые записи — каждый запуск, всё целиком — раз в `full_every`."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        integrity: AuditIntegrity,
        notifier: ApprovalNotifier,
        clock: Clock,
        full_every: timedelta,
    ) -> None:
        self._uow = uow
        self._integrity = integrity
        self._notifier = notifier
        self._clock = clock
        self._full_every = full_every

    async def __call__(self) -> ChainVerification:
        last = self._integrity.verified_at
        overdue = last is None or self._clock.now() - last >= self._full_every
        full = overdue or self._integrity.failed
        try:
            result = await (self._integrity.verify() if full else self._integrity.check())
        except Exception as exc:
            error = type(exc).__name__
            await alert_once(
                self._uow,
                self._notifier,
                f"{ALERT_KEY}failed:{error}",
                _MESSAGES[AuditProblem.NOT_CONFIRMED],
                {"reason": f"audit_check_failed:{error}"},
            )
            raise
        if result.problem is not None:
            await self._report(result, result.problem)
        return result

    async def _report(self, result: ChainVerification, problem: AuditProblem) -> None:
        mismatches = {m.intent_id: str(m.reason) for m in result.mismatches}
        _log.error(
            "audit_violation",
            problem=str(problem),
            broken_at=result.broken_at,
            mismatches=mismatches,
        )
        # Одна тревога на вердикт: новое расхождение меняет ключ, прежнее не повторяется.
        verdict = {
            "problem": str(problem),
            "broken_at": result.broken_at,
            "intents": sorted(mismatches),
        }
        details: dict[str, object] = {"reason": f"audit_{problem}"}
        if result.broken_at is not None:
            details["seq"] = result.broken_at
        if mismatches:
            details["intent_id"] = next(iter(mismatches))
            details["mismatched"] = len(mismatches)
        await alert_once(
            self._uow,
            self._notifier,
            ALERT_KEY + fingerprint(verdict)[:16],
            _MESSAGES[problem],
            details,
        )
