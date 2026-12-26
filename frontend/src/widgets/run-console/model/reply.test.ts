import { expect, it } from "vitest";
import { outcome, step } from "../../../../test/fixtures";
import { gatewayReply } from "./reply";

const context = { effects: new Map<string, string>(), settled: new Set<string>() };

function reply(tool: string, over: Parameters<typeof outcome>[0], result: unknown = null) {
  const answer = step({ kind: "tool_result", tool, result });
  return gatewayReply(step({ kind: "tool_call", tool }), answer, outcome(over), context);
}

it("незнакомые решение и статус показывает кодом, а не роняет экран", () => {
  expect(
    reply("preview_operation", { effect: "constructor", intent_status: "toString" }),
  ).toMatchObject({ gate: "unknown", title: "toString" });
});

it("объясняет, почему агенту нельзя откатить одобренное человеком", () => {
  const error = { code: "intent_denied", details: { rules: ["approval:human"] } };
  const { title, text } = reply(
    "rollback_operation",
    { http_status: 403, error_code: "intent_denied" },
    { status: 403, body: { error } },
  );
  expect(title).toBe("Отказ");
  expect(text).toMatch(/человек/i);
});

it("отвечает кодом, если ошибка незнакома", () => {
  const { text } = reply("execute_operation", { http_status: 409, error_code: "brand_new" });
  expect(text).toBe("Код ошибки: brand_new");
});

it("не зовёт решать за человека, если его не дождались", () => {
  const { gate, title } = reply("wait_for_approval", { intent_status: "pending_approval" });
  expect([gate, title]).toEqual(["wait", "Решения не было, пока агент ждал"]);
});
