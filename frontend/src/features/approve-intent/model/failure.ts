import type { ActionDescription } from "@/entities/intent";
import { ApiError, errorReason, errorTitle, isUnanswered } from "@/shared/api";
import { systemWords } from "@/shared/lib";

const STILL_WAITS = "Заявка по-прежнему ждёт решения.";

export function hasCode(error: unknown, code: string): boolean {
  return error instanceof ApiError && error.code === code;
}

interface Failure {
  title: string;
  text: string;
}

export function approveFailure(
  error: unknown,
  action: string,
  { notApproved }: Pick<ActionDescription, "notApproved">,
): Failure {
  const system = systemWords(action);
  if (hasCode(error, "connector_unavailable")) {
    return {
      title: `${system.name} не отвечает, ${notApproved}`,
      text: `${STILL_WAITS} Попробуйте ещё раз через несколько секунд.`,
    };
  }
  if (error instanceof ApiError && error.details.error === "simulation_timeout") {
    return {
      title: `${system.name} не ${system.answered} вовремя, ${notApproved}`,
      text: `${STILL_WAITS} Попробуйте ещё раз через несколько секунд.`,
    };
  }
  if (hasCode(error, "upstream_error")) {
    return {
      title: `${system.name} ${system.answered} ошибкой, ${notApproved}`,
      text: `${errorReason(error)}. ${STILL_WAITS}`,
    };
  }
  if (isUnanswered(error)) {
    return {
      title: "Шлюз не ответил",
      text: "Решение могло не сохраниться. Повторить безопасно: дважды заявка не одобрится.",
    };
  }
  return { title: "Решение не сохранено", text: `${errorTitle(error)}.` };
}
