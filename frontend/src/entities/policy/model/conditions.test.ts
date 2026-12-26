import { expect, it } from "vitest";
import { conditionText } from "./conditions";

it.each([
  ["email", "передано поле «почта»"],
  ["phone", "передано поле «телефон»"],
])("условие о наличии %s обходится без значения", (field, text) => {
  expect(conditionText({ field, op: "present", value: null })).toBe(text);
});
