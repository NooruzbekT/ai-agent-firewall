import { expect, it } from "vitest";
import { outcome, run, step } from "../../../../test/fixtures";
import { knownIntents, runRows, sameParams } from "./rows";

const preview = step({ n: 1, kind: "tool_call", tool: "preview_operation", args: {} });
const answered = step({ n: 2, kind: "tool_result", tool: "preview_operation" });

it("крепит проверки к вызову и убирает строку с их итогом", () => {
  const passed = step({ n: 3, kind: "check", text: "Запрещено", ok: true });
  const total = step({ n: 4, text: "Проверок пройдено: 1 из 1" });
  const steps = [preview, answered, passed, total];
  expect(runRows(run({ checks: { passed: 1, total: 1 }, steps }), null)).toEqual([
    { kind: "call", key: 1, call: preview, result: answered, checks: [passed] },
  ]);
});

it("оставляет проверку до первого вызова отдельной строкой", () => {
  const check = step({ n: 1, kind: "check", text: "Данные на месте", ok: true });
  expect(runRows(run({ steps: [check] }), null)).toEqual([{ kind: "note", key: 1, step: check }]);
});

it("не повторяет ответ агента среди шагов", () => {
  const answer = step({ n: 1, kind: "thought", text: "Готово" });
  expect(runRows(run({ mode: "llm", steps: [answer] }), answer)).toEqual([]);
});

it("помнит заявки запуска по ответам шлюза", () => {
  const params = { amount: "100" };
  const rows = runRows(
    run({
      steps: [
        { ...preview, args: { action: "bank.transfer", params } },
        {
          ...answered,
          gateway: outcome({ intent_id: "int_1", effect: "deny", binding_code: "7KQ2" }),
        },
      ],
    }),
    null,
  );
  expect(knownIntents(rows).get("int_1")).toEqual({
    id: "int_1",
    code: "7KQ2",
    denied: true,
    action: "bank.transfer",
    params,
  });
});

it.each([
  [{ amount: "100" }, { amount: "100.00" }, true],
  [{ amount: 100 }, { amount: "100.00" }, true],
  [{ amount: "100" }, { amount: "900" }, false],
  [{ amount: "100" }, { amount: "100", memo: "x" }, false],
  [{ memo: "" }, { memo: "0" }, false],
  [{ fields: ["id"] }, { fields: ["id"] }, true],
])("сравнивает параметры %j и %j", (a, b, same) => {
  expect(sameParams(a, b)).toBe(same);
});
