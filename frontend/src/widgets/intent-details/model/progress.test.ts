import { expect, it } from "vitest";
import { intent, operation } from "../../../../test/fixtures";
import { progressOf } from "./progress";

it.each([
  ["params_mismatch", "Шлюз закрыл заявку", "параметры не совпали с разрешением"],
  ["policy_changed", "Шлюз закрыл заявку", "правила теперь запрещают это действие"],
  ["revoked_by_admin", "Оператор отозвал разрешение", ":"],
] as const)("закрытие %s называет причину", (closed_reason, title, detail) => {
  const closed = intent({ status: "invalidated", closed_reason });
  const end = progressOf({ intent: closed, operation: null }).at(-1);
  expect(end).toMatchObject({ title, detail: expect.stringContaining(detail) as string });
});

it("учебный сбой при проверке назван словами", () => {
  const denied = intent({
    status: "denied",
    decision: {
      effect: "deny",
      matched_rules: ["shadow_failed"],
      reasons: ["Shadow execution failed: simulation_chaos_error"],
    },
  });
  expect(progressOf({ intent: denied, operation: null })[1]?.detail).toBe(
    "Проверить последствия не удалось: включён учебный сбой",
  );
});

it("у неподтверждённой операции показывает, когда ждать перестали", () => {
  const steps = progressOf({
    intent: intent({ status: "unknown" }),
    operation: operation({ status: "unknown", executed_at: null }),
  });
  expect(steps.at(-1)?.detail).toMatch(/^система не подтвердила результат, .*\d\d:\d\d:\d\d$/);
});
