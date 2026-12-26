import type { Summary } from "./types";

export interface SystemState {
  text: string;
  failed: boolean;
  /** Ответила ошибкой: проверку последствий шлюз не сделает и действие запретит. */
  refuses: boolean;
}

/** Сводка ждёт системы меньше, чем проверка действий: `connector_unavailable` — ещё не запрет. */
export function systemState(error: string | null): SystemState {
  if (error === null) return { text: "отвечает", failed: false, refuses: false };
  const late = error === "connector_unavailable";
  return {
    text: late ? "не отвечает вовремя" : "отвечает ошибкой",
    failed: true,
    refuses: !late,
  };
}

/** null — система в сводке не представлена. */
export function connectorState(
  resources: Summary["resources"],
  connector: string,
): SystemState | null {
  const own = resources.filter((resource) => resource.connector === connector);
  if (own.length === 0) return null;
  return systemState(own.find((resource) => resource.error !== null)?.error ?? null);
}
