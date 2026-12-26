import { describe, expect, it } from "vitest";
import type { AuditEventType } from "./types";
import { actorText, auditEventText, mismatchText } from "./text";

it.each([
  ["web:operator", "оператор"],
  ["web:admin", "оператор"],
  ["web:aigul", "aigul"],
  ["telegram:77", "Telegram"],
  ["agent:demo-agent", "demo-agent"],
  ["constructor", "constructor"],
])("%s подписан как «%s»", (actor, text) => {
  expect(actorText(actor)).toBe(text);
});

describe("auditEventText", () => {
  const names = new Map([["ACC-1002", "Payroll"]]);
  const detail = (event: AuditEventType, data: object) =>
    auditEventText({ event, data: { ...data } }, names).detail;

  it("в новом расчёте называет счёт и поля, а не стороны сравнения", () => {
    const changed = [
      "before.ACC-1001.balance",
      "before.ACC-1001.spent_today",
      "before.ACC-1002.balance",
      "after.ACC-1001.balance",
      "after.ACC-1002.balance",
    ];
    expect(detail("preview_changed", { changed })).toBe(
      "ACC-1001: баланс, потрачено сегодня; Payroll, ACC-1002: баланс",
    );
  });

  it("в новом расчёте называет исход, запись целиком и поля без записи", () => {
    const changed = ["would_succeed", "error", "before.CUS-1", "after.records", "after.fields.0"];
    expect(detail("preview_changed", { changed })).toBe(
      "итог проверки; CUS-1; число записей, какие поля",
    );
  });

  it.each([
    ["approved", "просит проверить действие: разрешено"],
    ["denied", "просит проверить действие: запрещено"],
    ["pending_approval", "просит проверить действие: ждёт решения"],
  ])("решение %s на проверку не приписывает человеку", (outcome, text) => {
    expect(detail("agent_request", { endpoint: "preview", outcome })).toBe(text);
  });

  it("отказ в откате объясняет откатом, а не запретом заявки", () => {
    const request = { endpoint: "rollback", outcome: "intent_denied", operation_id: "op_1" };
    expect(detail("agent_request", { ...request, rules: ["approval:human"] })).toBe(
      "просит откатить: одобренное человеком откатывает только человек",
    );
    expect(detail("agent_request", { ...request, rules: ["taint:crm.customers.notes"] })).toBe(
      "просит откатить: откатить может только человек",
    );
  });

  it.each(["missing_api_key", "missing_admin_key"])("%s — запрос без ключа", (reason) => {
    expect(detail("auth_failed", { reason })).toBe("запрос без ключа");
  });

  it("закрытое окно сверки называет словами", () => {
    expect(detail("operation_unknown", { reason: "reconcile_window_closed" })).toBe(
      "система так и не подтвердила исход",
    );
  });

  it.each([
    ["policy_changed", { reason: "policy_changed" }, "заявка закрыта"],
    ["policy_changed", { reason: "reconcile_replay" }, "повтор операции остановлен"],
    ["params_mismatch", { stored: false }, "агент подменил параметры"],
    [
      "params_mismatch",
      { reason: "reconcile_replay", stored: true },
      "параметры изменены в базе, повтор операции остановлен",
    ],
  ] as const)("%s %o не приписывает лишнего", (event, data, text) => {
    expect(detail(event, data)).toBe(text);
  });

  it("неудавшиеся сбой и сброс не выглядят успешными", () => {
    const chaos = { connector: "bank", mode: "timeout", ok: false, error: "connector_unavailable" };
    expect(detail("chaos_changed", chaos)).toBe(
      "Банк, не отвечает; не применено: система не отвечает",
    );
    const results = [
      { connector: "bank", error: null },
      { connector: "crm", error: "error:TimeoutError" },
    ];
    expect(detail("demo_reset", { results })).toBe(
      "не сброшено: CRM (сбой обращения к системе (TimeoutError))",
    );
    expect(detail("demo_reset", { results: results.slice(0, 1) })).toBeNull();
  });
});

it("называет запись, которую не удалось прочитать", () => {
  expect(mismatchText("unreadable")).toBe("запись не читается");
});
