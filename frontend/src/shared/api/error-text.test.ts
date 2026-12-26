import { describe, expect, it } from "vitest";
import { errorText, systemErrorText } from "./error-text";
import { ApiError, errorReason } from "./errors";

// Коды моков банка и CRM и коды, которые добавляют коннекторы шлюза.
const TARGET_CODES = [
  "account_not_found",
  "account_closed",
  "same_account",
  "insufficient_funds",
  "daily_limit_exceeded",
  "transfer_not_found",
  "not_reversible",
  "already_reversed",
  "customer_not_found",
  "already_deleted",
  "not_deleted",
  "unknown_field",
  "nothing_to_update",
  "validation_error",
  "unauthorized",
  "invalid_signature",
  "idempotency_key_in_use",
  "chaos_error",
  "http_500",
  "http_429",
];
const GATEWAY_CODES = [
  "simulation_timeout",
  "simulation_malformed_response",
  "simulation_error:KeyError",
  "execute_error:KeyError",
  "compensate_error:KeyError",
  "connector_unavailable",
  "upstream_indeterminate",
  "invalid_path_value",
  "missing_compensation_data",
  "state_changed",
  "state_unverified",
  "reconcile_window_closed",
];

describe("systemErrorText", () => {
  it.each([...TARGET_CODES, ...TARGET_CODES.map((code) => `simulation_${code}`), ...GATEWAY_CODES])(
    "%s переведён",
    (code) => {
      expect(systemErrorText(code)).toMatch(/[а-я]/);
      expect(systemErrorText(code)).not.toContain("simulation_");
    },
  );

  it("код проверки называет ту же причину, что и сам сбой", () => {
    expect(systemErrorText("simulation_chaos_error")).toBe("включён учебный сбой");
    expect(systemErrorText("simulation_http_503")).toBe("система ответила ошибкой HTTP 503");
  });

  it("незнакомый код не угадывает", () => {
    expect(systemErrorText("simulation_something_new")).toBeNull();
    expect(systemErrorText("simulation_constructor")).toBeNull();
  });
});

describe("errorText", () => {
  it("отказ агенту в откате не путает с запретом заявки", () => {
    const details = { operation_id: "op_1" };
    expect(errorText("intent_denied", details)).toBe("Откатить может только человек");
    expect(errorText("intent_denied", { ...details, rules: ["approval:human"] })).toBe(
      "Одобренное человеком откатывает только человек",
    );
    expect(errorText("intent_denied")).toBe("Заявка запрещена, разрешения на неё нет");
  });
});

it("повреждённую запись не предлагает повторить, а отправляет к проверке журнала", () => {
  expect(errorText("record_damaged", { record: "intent", id: "int_1" })).toBe(
    "Запись в базе повреждена, решать по ней нельзя. Запустите проверку журнала",
  );
});

describe("errorReason", () => {
  const failed = (code: string, details = {}) => new ApiError(502, code, "Raw message", details);

  it("называет ошибку системы, а не общий ответ шлюза", () => {
    expect(errorReason(failed("upstream_error", { error: "upstream_indeterminate" }))).toBe(
      "Причина: система не подтвердила результат",
    );
    expect(errorReason(failed("upstream_error", { error: "brand_new" }))).toBe(
      "Код ошибки: brand_new",
    );
  });

  it("без ошибки системы повторяет текст кода и не показывает сырое сообщение", () => {
    expect(errorReason(failed("state_changed"))).toBe(
      "Данные после операции изменил кто-то ещё, откат затёр бы их",
    );
    expect(errorReason(failed("service_unavailable"))).toBe("Сервис не отвечает");
  });
});
