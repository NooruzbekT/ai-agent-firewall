import { ApiError, errorTitle, isRefusal, isUnanswered, systemCause } from "@/shared/api";
import { systemWords } from "@/shared/lib";

export interface RollbackFailure {
  title: string;
  text: string;
}

const UNKNOWN = "Итог отката неизвестен";

function uncertain(action: string, cause: string): RollbackFailure {
  const { check } = systemWords(action);
  return {
    title: UNKNOWN,
    text: `${cause}. ${check} Повторить безопасно: дважды откат не выполнится.`,
  };
}

/** Записанная шлюзом неудача: `code` — `compensation.error` операции. */
export function recordedFailure(code: string | null | undefined, action: string): RollbackFailure {
  if (!code) return uncertain(action, "Причина не указана");
  if (code === "transfer_not_found")
    return {
      title: "Перевода в банке уже нет",
      text: "Так бывает после сброса демо-данных. Откатывать нечего.",
    };
  if (!isRefusal(code)) return uncertain(action, systemCause(code));
  return { title: "Откат не удался", text: `${systemCause(code)}. Действие осталось исполненным.` };
}

export function rollbackFailure(error: unknown, action: string): RollbackFailure {
  if (isUnanswered(error)) return uncertain(action, "Шлюз не ответил");
  if (!(error instanceof ApiError)) return uncertain(action, errorTitle(error));
  const { code, details, status } = error;
  if (typeof details.error === "string") return recordedFailure(details.error, action);
  if (code === "connector_unavailable" || code === "state_changed")
    return recordedFailure(code, action);
  // Остальные 4xx шлюз отдаёт до обращения к системе.
  return status < 500
    ? { title: "Откат не начался", text: `${errorTitle(error)}.` }
    : uncertain(action, errorTitle(error));
}
