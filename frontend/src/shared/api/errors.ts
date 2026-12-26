import { visibleLine } from "@/shared/lib";
import { errorText, systemCause } from "./error-text";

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

export function errorTitle(error: unknown): string {
  if (!(error instanceof ApiError)) return "Неожиданная ошибка";
  return errorText(error.code, error.details) ?? `Код ошибки: ${visibleLine(error.code)}`;
}

/** Код целевой системы точнее общего «Система ответила ошибкой». */
export function errorReason(error: unknown): string {
  const code = error instanceof ApiError ? error.details.error : null;
  return typeof code === "string" ? systemCause(code) : errorTitle(error);
}

/** Ответа нет: шлюз мог всё исполнить, а ответ потеряться. */
export function isUnanswered(error: unknown): boolean {
  return error instanceof ApiError && ["network_error", "service_unavailable"].includes(error.code);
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
