import { expect, it } from "vitest";
import { outcome, run, step } from "../../../../test/fixtures";
import { faultWasOff, finalAnswer, runOutcome } from "./outcome";

it.each([
  ["done", { passed: 5, total: 5 }, "Пройден", "allow"],
  ["done", { passed: 1, total: 2 }, "Не пройден", "deny"],
  ["done", null, "Завершён", "neutral"],
  ["error", { passed: 2, total: 2 }, "Сбой", "deny"],
  ["cancelled", null, "Остановлен", "neutral"],
] as const)("%s с проверками %o — «%s»", (status, checks, label, tone) => {
  expect(runOutcome(run({ status, checks }))).toEqual({ label, tone });
});

const preview = (would_succeed: boolean, effect: "allow" | "deny") =>
  step({
    kind: "tool_result",
    tool: "preview_operation",
    result: { status: 200, body: { intent: { preview: { would_succeed, error: null } } } },
    gateway: outcome({ effect }),
  });
const failClosed = (steps: ReturnType<typeof step>[], over = {}) =>
  run({ name: "fail_closed", checks: { passed: 0, total: 1 }, steps, ...over });

it("сбой банка не включили — сценарий не проверен, а не провален", () => {
  const skipped = failClosed([preview(true, "allow")]);
  expect(faultWasOff(skipped)).toBe(true);
  expect(runOutcome(skipped)).toEqual({ label: "Не проверено", tone: "neutral" });
});

it.each([
  ["шлюз разрешил, не проверив", failClosed([preview(false, "allow")])],
  ["шлюз запретил", failClosed([preview(true, "deny")])],
  ["другой сценарий", failClosed([preview(true, "allow")], { name: "happy_path" })],
])("%s — это провал", (_, failed) => {
  expect(faultWasOff(failed)).toBe(false);
  expect(runOutcome(failed).label).toBe("Не пройден");
});

it("отдаёт ответ модели, только если после него не было вызовов", () => {
  const answer = step({ n: 2, kind: "thought", text: "готово" });
  const call = step({ n: 3, kind: "tool_call", tool: "read" });
  expect(finalAnswer(run({ mode: "llm", steps: [step({}), answer] }))).toBe(answer);
  expect(finalAnswer(run({ mode: "llm", steps: [answer, call] }))).toBeNull();
  expect(finalAnswer(run({ mode: "scenario", steps: [answer] }))).toBeNull();
});
