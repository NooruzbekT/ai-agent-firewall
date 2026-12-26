import { expect, it } from "vitest";
import { intent } from "../../../../test/fixtures";
import { deciderText, settledText } from "./settled";

it.each([
  ["web:operator", "с дашборда"],
  ["web:admin", "с дашборда"],
  ["web:aigul", "с дашборда (aigul)"],
  ["telegram:77", "в Telegram"],
  ["cli:root", "(cli:root)"],
])("%s решил %s", (actor, text) => {
  expect(deciderText(actor)).toBe(text);
});

it.each([
  ["params_mismatch", "параметры не совпали с разрешением"],
  ["policy_changed", "правила теперь запрещают это действие"],
  ["revoked_by_admin", "оператор отозвал разрешение"],
] as const)("закрытая шлюзом заявка (%s): %s", (closed_reason, text) => {
  const closed = intent({ status: "invalidated", closed_reason });
  expect(settledText(closed, { object: "перевод 300,00" })).toBe(
    `Заявка 3HV1 на перевод 300,00 закрыта: ${text}.`,
  );
});
