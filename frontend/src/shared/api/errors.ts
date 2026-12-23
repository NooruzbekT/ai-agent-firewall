export type ErrorDetails = Record<string, unknown>;

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: ErrorDetails;
  readonly requestId: string | null;

  constructor(
    status: number,
    code: string,
    message: string,
    details: ErrorDetails = {},
    requestId: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }
}

const LABELS: Record<string, string> = {
  network_error: "Нет связи с сервером",
  service_unavailable: "Сервис не отвечает",
  unauthorized: "Нет доступа: проверьте ключи в .env",
  forbidden: "Запрос отклонён",
  validation_error: "Неверные данные запроса",
  invalid_state: "Действие недоступно в текущем состоянии",
  irreversible: "Операция необратима",
  state_changed: "Данные в целевой системе уже изменились",
  connector_unavailable: "Целевая система недоступна",
  upstream_error: "Целевая система вернула ошибку",
  policy_changed: "Политика изменилась после решения",
  demo_mode_disabled: "Демо-управление выключено",
  intent_not_found: "Заявка не найдена",
  operation_not_found: "Операция не найдена",
  run_not_found: "Запуск не найден",
  unknown_scenario: "Сценарий не найден",
  too_many_runs: "Слишком много одновременных запусков",
  llm_not_configured: "LLM не настроена: задайте LLM_* в .env",
};

export function errorTitle(error: unknown): string {
  if (error instanceof ApiError) return LABELS[error.code] ?? error.message;
  return "Неожиданная ошибка";
}

interface ErrorBody {
  error: { code: string; message: string; details: ErrorDetails; request_id: string | null };
}

function isErrorBody(body: unknown): body is ErrorBody {
  if (typeof body !== "object" || body === null || !("error" in body)) return false;
  const inner = body.error;
  return typeof inner === "object" && inner !== null && "code" in inner && "message" in inner;
}

export function toApiError(status: number, body: unknown): ApiError {
  if (isErrorBody(body)) {
    const { code, message, details, request_id } = body.error;
    return new ApiError(status, code, message, details ?? {}, request_id ?? null);
  }
  // Тело не от сервиса: прокси Vite или сеть (сервис не запущен).
  if (status >= 500) return new ApiError(status, "service_unavailable", `HTTP ${status}`);
  if (status === 403) return new ApiError(status, "forbidden", "Forbidden");
  return new ApiError(status, `http_${status}`, `HTTP ${status}`);
}
