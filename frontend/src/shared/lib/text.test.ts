import { expect, it } from "vitest";
import { isKeyOf, lookup, plural } from "./dictionary";
import { escapeHidden, visibleLine, visibleText } from "./text";

it.each([
  ["перевернуть\u202e", "перевернуть□"],
  ["нулевая\u200b\u200b\u200bширина", "нулевая□ширина"],
  ["пусто\u3164", "пусто□"],
  ["\u0007сигнал", "□сигнал"],
  ["две\r\nстроки", "две\nстроки"],
])("делает скрытое видимым: %j", (value, expected) => {
  expect(visibleText(value)).toBe(expected);
});

it("ограничивает знаки над буквой, которые рисуются поверх соседних строк", () => {
  expect(visibleText(`а${"\u0336".repeat(50)}`)).toBe("а\u0336\u0336□");
});

it("укладывает текст в одну строку", () => {
  expect(visibleLine("  a\n\n b\t c ")).toBe("a b c");
});

it("оставляет JSON разбираемым", () => {
  const json = JSON.stringify({ a: "x\u202ey" }, null, 2);
  expect(escapeHidden(json)).toContain("x\\u202ey");
  expect(JSON.parse(escapeHidden(json))).toEqual({ a: "x\u202ey" });
});

it.each(["constructor", "__proto__", "toString"])("не находит %s в словаре", (key) => {
  expect(isKeyOf({ a: 1 }, key)).toBe(false);
  expect(lookup({ a: "x" }, key)).toBeUndefined();
});

it.each([
  [1, "заявка"],
  [3, "заявки"],
  [11, "заявок"],
  [21, "заявка"],
  [112, "заявок"],
])("склоняет %i", (count, word) => {
  expect(plural(count, "заявка", "заявки", "заявок")).toBe(word);
});
