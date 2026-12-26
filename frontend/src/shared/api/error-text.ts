import { lookup, systemWords, visibleLine } from "@/shared/lib";
import type { ErrorDetails } from "./errors";

const HUMAN_APPROVED_RULE = "approval:human";

const ERRORS: Record<string, string> = {
  network_error: "Нет связи с сервером",
  service_unavailable: "Сервис не отвечает",
  unauthorized: "Нет доступа: неверный ключ",
  forbidden: "Запрос отклонён",
  validation_error: "Неверные данные запроса",
  invalid_arguments: "Неверные данные запроса",
  payload_too_large: "Слишком большой запрос",
  not_found: "Такого адреса нет",
  method_not_allowed: "Запрос не принят",
  http_error: "Запрос не принят",
  internal_error: "Внутренняя ошибка сервиса",
  unknown_action: "Такого действия нет",
  unknown_tool: "Такого действия нет",
  intent_not_found: "Заявка не найдена",
  operation_not_found: "Операция не найдена",
  connector_not_found: "Система или данные не найдены",
  resource_not_found: "Система или данные не найдены",
  intent_denied: "Заявка запрещена, разрешения на неё нет",
  read_denied: "Правила не разрешают читать эти данные",
  approval_pending: "Заявка ещё ждёт человека",
  token_missing: "Нет разрешения шлюза",
  token_invalid: "Разрешение не подходит к заявке",
  token_intent_mismatch: "Разрешение не подходит к заявке",
  token_expired: "Срок разрешения истёк",
  token_already_used: "Разрешение уже использовано",
  token_revoked: "Разрешение отозвано",
  params_mismatch: "Параметры не совпали с заявкой",
  policy_changed: "Правила изменились после решения",
  preview_changed: "Данные изменились, пока заявка ждала",
  invalid_state: "Действие уже недоступно",
  irreversible: "Операцию нельзя откатить",
  state_changed: "Данные после операции изменил кто-то ещё, откат затёр бы их",
  record_damaged: "Запись в базе повреждена, решать по ней нельзя. Запустите проверку журнала",
  storage_busy: "Шлюз занят, повторите через несколько секунд",
  too_many_pending:
    "Агент открыл слишком много заявок подряд, места освободятся, когда истечёт их срок",
  demo_mode_disabled: "Демо-управление выключено",
  gateway_unavailable: "Шлюз не отвечает",
  upstream_error: "Система ответила ошибкой",
  run_not_found: "Запуск не найден",
  unknown_scenario: "Сценарий не найден",
  too_many_runs: "Уже идёт слишком много запусков",
  llm_not_configured: "Модель не настроена",
  too_many_tool_calls: "Модель запросила слишком много вызовов за раз",
};

function connectorOf(details: ErrorDetails): string | null {
  return typeof details.connector === "string" ? details.connector : null;
}

/** null — код незнаком. */
export function errorText(code: string, details: ErrorDetails = {}): string | null {
  if (code === "rate_limited") {
    const wait = details.retry_after_seconds;
    return typeof wait === "number"
      ? `Слишком много запросов, повторите через ${Math.ceil(wait)} с`
      : "Слишком много запросов, повторите позже";
  }
  if (code === "connector_unavailable")
    return `${systemWords(connectorOf(details)).name} не отвечает`;
  if (code === "intent_denied") {
    const rules = Array.isArray(details.rules) ? details.rules : details.matched_rules;
    if (Array.isArray(rules) && rules.includes(HUMAN_APPROVED_RULE))
      return "Одобренное человеком откатывает только человек";
    if (typeof details.operation_id === "string") return "Откатить может только человек";
  }
  if (/^http_\d+$/.test(code)) return "Запрос не принят";
  return lookup(ERRORS, code) ?? null;
}

// Строчными: встают после двоеточия.
const SYSTEM_ERRORS: Record<string, string> = {
  connector_unavailable: "система не отвечает",
  insufficient_funds: "на счёте не хватает денег",
  daily_limit_exceeded: "превышен дневной лимит счёта",
  account_closed: "счёт закрыт",
  account_not_found: "счёт не найден",
  same_account: "счета совпадают",
  customer_not_found: "клиент не найден",
  already_deleted: "клиент уже удалён",
  not_deleted: "клиент не удалён",
  nothing_to_update: "менять нечего",
  unknown_field: "неизвестное поле",
  transfer_not_found: "такого перевода в банке уже нет, например после сброса демо-данных",
  not_reversible: "перевод нельзя вернуть",
  already_reversed: "перевод уже возвращён",
  chaos_error: "включён учебный сбой",
  simulation_timeout: "проверка не уложилась во время",
  simulation_malformed_response: "система ответила на проверку непонятно",
  validation_error: "система не приняла данные запроса",
  unauthorized: "система не приняла ключ шлюза",
  upstream_indeterminate: "система не подтвердила результат",
  idempotency_key_in_use: "запрос уже выполняется",
  state_changed: "данные после операции изменил кто-то ещё, откат затёр бы их",
  state_unverified: "не удалось прочитать текущее состояние",
  missing_compensation_data: "нет данных для отката",
  rollback_interrupted: "шлюз остановился во время отката",
  late_success: "система исполнила операцию позже, чем шлюз её закрыл",
  policy_blocked: "правила теперь запрещают это действие",
  reconcile_window_closed: "система так и не подтвердила исход",
  invalid_path_value: "недопустимый ID",
  invalid_signature: "неверная подпись",
};
const CALL_ERROR = /^(?:(?:simulation|execute|compensate)_)?error:(.+)$/;
const HTTP_ERROR = /^http_(\d+)$/;
// Коннектор ставит его перед кодом системы, если отказ пришёл на пробный запрос.
const SIMULATION_PREFIX = "simulation_";

// После этих кодов действие могло и состояться.
const UNCERTAIN = new Set([
  "upstream_indeterminate",
  "idempotency_key_in_use",
  "rollback_interrupted",
  "reconcile_window_closed",
  "policy_blocked",
  "late_success",
  "already_reversed",
  "not_deleted",
]);

/** Ошибка целевой системы; null — код незнаком. */
export function systemErrorText(code: string): string | null {
  const known = lookup(SYSTEM_ERRORS, code);
  if (known) return known;
  const call = CALL_ERROR.exec(code)?.[1];
  if (call) return `сбой обращения к системе (${visibleLine(call)})`;
  const status = HTTP_ERROR.exec(code)?.[1];
  if (status) return `система ответила ошибкой HTTP ${status}`;
  return code.startsWith(SIMULATION_PREFIX)
    ? systemErrorText(code.slice(SIMULATION_PREFIX.length))
    : null;
}

/** То же для середины фразы: незнакомый код назван кодом. */
export function systemFailure(code: string): string {
  return systemErrorText(code) ?? `код ошибки ${visibleLine(code)}`;
}

/** То же отдельной фразой, без точки. */
export function systemCause(code: string): string {
  const text = systemErrorText(code);
  return text ? `Причина: ${text}` : `Код ошибки: ${visibleLine(code)}`;
}

/** Система точно ничего не сделала; незнакомый код этого не доказывает. */
export function isRefusal(code: string): boolean {
  return (
    /^http_4\d\d$/.test(code) || (lookup(SYSTEM_ERRORS, code) !== undefined && !UNCERTAIN.has(code))
  );
}
